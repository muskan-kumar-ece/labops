"""Cryptographic tokens, TOTP MFA, backup codes & HttpOnly cookie helpers."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import logging
import secrets
import struct
import time
import uuid
from datetime import timedelta
from typing import Any
from urllib.parse import quote

import jwt
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse
from django.middleware.csrf import get_token
from django.utils import timezone

logger = logging.getLogger("labops.auth")

ACCESS_COOKIE_NAME = "labops_access"
REFRESH_COOKIE_NAME = "labops_refresh"
SESSION_HINT_COOKIE_NAME = "labops_session"
REFRESH_COOKIE_PATH = "/api/v1/auth/"
CSRF_COOKIE_NAME = "csrftoken"
CHALLENGE_TTL_SECONDS = 300
TOTP_DIGITS = 6
TOTP_STEP_SECONDS = 30
BACKUP_CODE_COUNT = 10


def hash_token(raw_token: str) -> str:
    """Return lowercase 64-char SHA-256 hex digest for stored high-entropy secrets."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_opaque_token(nbytes: int = 32) -> str:
    """Return cryptographically random URL-safe secret (default 256 bits)."""
    return secrets.token_urlsafe(nbytes)


def _derive_fernet() -> Fernet:
    """Derive a valid 32-byte URL-safe Fernet key from MFA_ENCRYPTION_KEY."""
    raw = str(getattr(settings, "MFA_ENCRYPTION_KEY", "") or "").strip()
    if not raw:
        raise RuntimeError("MFA_ENCRYPTION_KEY must be configured for TOTP encryption.")
    # Reject well-known insecure all-A placeholder only in strict staging/prod
    if bool(getattr(settings, "LABOPS_STRICT_ENV_VALIDATION", False)) and (
        raw == "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
    ):
        raise RuntimeError("Insecure placeholder MFA_ENCRYPTION_KEY in strict env.")
    digest = hashlib.sha256(f"labops-mfa-v1:{raw}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_totp_secret(secret_b32: str) -> str:
    """Encrypt Base32 TOTP secret at rest using MFA_ENCRYPTION_KEY."""
    return (
        _derive_fernet()
        .encrypt(secret_b32.strip().upper().encode("ascii"))
        .decode("ascii")
    )


def decrypt_totp_secret(ciphertext: str) -> str:
    """Decrypt Base32 TOTP secret from User.mfa_secret_encrypted."""
    try:
        plain = _derive_fernet().decrypt(ciphertext.encode("ascii")).decode("ascii")
        return plain.strip().upper()
    except (InvalidToken, UnicodeError, ValueError) as exc:
        raise ValueError("Unable to decrypt stored MFA secret.") from exc


def generate_totp_secret() -> str:
    """Generate a 160-bit Base32 RFC 6238 TOTP shared secret without padding."""
    raw = secrets.token_bytes(20)
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def build_otpauth_uri(*, secret_b32: str, email: str, issuer: str = "LabOps") -> str:
    """Build standard otpauth:// TOTP provisioning URI for authenticator apps."""
    label = f"{quote(issuer)}:{quote(email)}"
    return (
        f"otpauth://totp/{label}"
        f"?secret={secret_b32}&issuer={quote(issuer)}"
        f"&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_STEP_SECONDS}"
    )


def _hotp(secret_b32: str, counter: int) -> str:
    padded = secret_b32.strip().upper()
    rem = len(padded) % 8
    if rem:
        padded += "=" * (8 - rem)
    key = base64.b32decode(padded, casefold=True)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (
        10**TOTP_DIGITS
    )
    return f"{code_int:0{TOTP_DIGITS}d}"


def generate_totp_code(secret_b32: str, *, for_time: float | None = None) -> str:
    """Compute current 6-digit RFC 6238 TOTP code (for tests & verification)."""
    ts = time.time() if for_time is None else for_time
    return _hotp(secret_b32, int(ts // TOTP_STEP_SECONDS))


def verify_totp_code(
    secret_b32: str,
    code: str,
    *,
    for_time: float | None = None,
    valid_window: int = 1,
) -> bool:
    """Verify 6-digit RFC 6238 TOTP code in constant time across valid_window."""
    return (
        match_totp_step(secret_b32, code, for_time=for_time, valid_window=valid_window)
        is not None
    )


def match_totp_step(
    secret_b32: str,
    code: str,
    *,
    for_time: float | None = None,
    valid_window: int = 1,
) -> int | None:
    """Return matched RFC 6238 counter step if valid in constant time, else None."""
    cleaned = "".join(ch for ch in (code or "").strip() if ch.isdigit())
    if len(cleaned) != TOTP_DIGITS:
        return None
    ts = time.time() if for_time is None else for_time
    current_counter = int(ts // TOTP_STEP_SECONDS)
    matched_step: int | None = None
    for delta in range(-valid_window, valid_window + 1):
        step = current_counter + delta
        if step < 0:
            continue
        try:
            candidate = _hotp(secret_b32, step)
        except (ValueError, binascii.Error):
            return None
        if hmac.compare_digest(candidate, cleaned):
            matched_step = step
    return matched_step


def verify_and_consume_totp_code(
    *,
    user_id: uuid.UUID,
    secret_b32: str,
    code: str,
    for_time: float | None = None,
    valid_window: int = 1,
) -> bool:
    """Verify TOTP code and enforce fail-closed single-use replay rejection."""
    step = match_totp_step(
        secret_b32, code, for_time=for_time, valid_window=valid_window
    )
    if step is None:
        return False
    replay_key = f"auth:totp_used:{user_id}:{step}"
    ttl = TOTP_STEP_SECONDS * (2 * valid_window + 2)
    try:
        accepted = bool(cache.add(replay_key, 1, timeout=ttl))
    except Exception:
        logger.error(
            "TOTP replay cache unavailable; failing closed for user=%s", user_id
        )
        return False
    return accepted


def generate_backup_codes(
    count: int = BACKUP_CODE_COUNT,
) -> tuple[list[str], list[str]]:
    """Return (plaintext_codes, sha256_hashes) for single-use MFA recovery."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    plain_codes: list[str] = []
    hashed_codes: list[str] = []
    for _ in range(count):
        part_a = "".join(secrets.choice(alphabet) for _ in range(4))
        part_b = "".join(secrets.choice(alphabet) for _ in range(4))
        code = f"{part_a}-{part_b}"
        plain_codes.append(code)
        hashed_codes.append(hash_token(normalize_backup_code(code)))
    return plain_codes, hashed_codes


def normalize_backup_code(raw_code: str) -> str:
    """Normalize backup code formatting before constant-time hash comparison."""
    return "".join(ch for ch in (raw_code or "").upper() if ch.isalnum())


def consume_backup_code(
    stored_hashes: list[str], raw_code: str
) -> tuple[bool, list[str]]:
    """Verify & consume a single-use backup code hash in constant time."""
    normalized = normalize_backup_code(raw_code)
    if len(normalized) < 8:
        return False, list(stored_hashes)
    candidate_hash = hash_token(normalized)
    matched_idx: int | None = None
    for idx, stored in enumerate(stored_hashes):
        if hmac.compare_digest(str(stored), candidate_hash):
            matched_idx = idx
    if matched_idx is None:
        return False, list(stored_hashes)
    remaining = [h for i, h in enumerate(stored_hashes) if i != matched_idx]
    return True, remaining


def _jwt_config() -> tuple[str, str]:
    secret = str(getattr(settings, "JWT_SIGNING_KEY", "") or "")
    alg = str(getattr(settings, "JWT_SIGNING_ALGORITHM", "HS256") or "HS256")
    if not secret:
        raise RuntimeError("JWT_SIGNING_KEY must be configured.")
    return secret, alg


def access_token_ttl() -> timedelta:
    minutes = int(getattr(settings, "AUTH_ACCESS_TOKEN_TTL_MINUTES", 15))
    return timedelta(minutes=max(1, minutes))


def refresh_token_ttl() -> timedelta:
    days = int(getattr(settings, "AUTH_REFRESH_TOKEN_TTL_DAYS", 7))
    return timedelta(days=max(1, days))


def issue_access_jwt(
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    membership_id: uuid.UUID | None,
    mfa: bool,
) -> str:
    """Sign short-lived Access JWT matching VerifiedSessionTenantMiddleware claims."""
    secret, alg = _jwt_config()
    now = timezone.now()
    exp = now + access_token_ttl()
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "sid": str(session_id),
        "tid": str(tenant_id) if tenant_id is not None else None,
        "mid": str(membership_id) if membership_id is not None else None,
        "mfa": bool(mfa),
        "purpose": "access",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "jti": secrets.token_hex(16),
    }
    return str(jwt.encode(payload, secret, algorithm=alg))


def issue_mfa_challenge_token(
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    purpose: str = "mfa_challenge",
) -> str:
    """Sign short-lived 5-minute MFA verification challenge token."""
    secret, alg = _jwt_config()
    now = timezone.now()
    exp = now + timedelta(seconds=CHALLENGE_TTL_SECONDS)
    payload = {
        "sub": str(user_id),
        "sid": str(session_id),
        "purpose": purpose,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "jti": secrets.token_hex(12),
    }
    return str(jwt.encode(payload, secret, algorithm=alg))


def decode_mfa_challenge_token(token: str) -> dict[str, Any]:
    """Verify and decode a 5-minute MFA challenge JWT."""
    secret, alg = _jwt_config()
    payload = jwt.decode(
        token,
        secret,
        algorithms=[alg],
        options={"require": ["sub", "sid", "purpose", "exp"]},
    )
    if payload.get("purpose") != "mfa_challenge":
        raise jwt.InvalidTokenError("Invalid MFA challenge purpose.")
    return dict(payload)


def set_access_cookie(response: HttpResponse, *, access_jwt: str) -> None:
    """Set HttpOnly short-lived Access JWT cookie with consistent security flags."""
    secure = bool(getattr(settings, "COOKIE_SECURE", True))
    samesite = str(getattr(settings, "COOKIE_SAMESITE", "Lax") or "Lax")
    access_max_age = int(access_token_ttl().total_seconds())
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=access_jwt,
        max_age=access_max_age,
        path="/",
        secure=secure,
        httponly=True,
        samesite=samesite,  # type: ignore[arg-type]
    )


def set_csrf_cookie(response: HttpResponse, request: HttpRequest) -> str:
    """Emit fresh JS-readable CSRF cookie synced with Django middleware."""
    secure = bool(getattr(settings, "COOKIE_SECURE", True))
    samesite = str(getattr(settings, "COOKIE_SAMESITE", "Lax") or "Lax")
    refresh_max_age = int(refresh_token_ttl().total_seconds())
    csrf_token = get_token(request)
    csrf_name = str(
        getattr(settings, "CSRF_COOKIE_NAME", CSRF_COOKIE_NAME) or CSRF_COOKIE_NAME
    )
    response.set_cookie(
        key=csrf_name,
        value=csrf_token,
        max_age=refresh_max_age,
        path="/",
        secure=bool(getattr(settings, "CSRF_COOKIE_SECURE", secure)),
        httponly=bool(getattr(settings, "CSRF_COOKIE_HTTPONLY", False)),
        samesite=samesite,  # type: ignore[arg-type]
    )
    return str(csrf_token)


def set_auth_cookies(
    response: HttpResponse,
    request: HttpRequest,
    *,
    access_jwt: str,
    refresh_token: str,
) -> None:
    """Set HttpOnly access/refresh/hint cookies plus JS-readable CSRF cookie."""
    secure = bool(getattr(settings, "COOKIE_SECURE", True))
    samesite = str(getattr(settings, "COOKIE_SAMESITE", "Lax") or "Lax")
    refresh_max_age = int(refresh_token_ttl().total_seconds())

    set_access_cookie(response, access_jwt=access_jwt)
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        max_age=refresh_max_age,
        path=REFRESH_COOKIE_PATH,
        secure=secure,
        httponly=True,
        samesite=samesite,  # type: ignore[arg-type]
    )
    response.set_cookie(
        key=SESSION_HINT_COOKIE_NAME,
        value="1",
        max_age=refresh_max_age,
        path="/",
        secure=secure,
        httponly=True,
        samesite=samesite,  # type: ignore[arg-type]
    )
    set_csrf_cookie(response, request)


def clear_auth_cookies(response: HttpResponse) -> None:
    """Clear HttpOnly access, refresh and session-hint cookies on logout/revocation."""
    samesite = str(getattr(settings, "COOKIE_SAMESITE", "Lax") or "Lax")
    response.delete_cookie(ACCESS_COOKIE_NAME, path="/", samesite=samesite)  # type: ignore[arg-type]
    response.delete_cookie(SESSION_HINT_COOKIE_NAME, path="/", samesite=samesite)  # type: ignore[arg-type]
    response.delete_cookie(
        REFRESH_COOKIE_NAME,
        path=REFRESH_COOKIE_PATH,
        samesite=samesite,  # type: ignore[arg-type]
    )
