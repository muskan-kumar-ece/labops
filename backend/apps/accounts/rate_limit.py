"""Configurable Redis/cache rate limiter & trusted-proxy IP extraction (GOV-018)."""

from __future__ import annotations

import hashlib
import ipaddress
import logging

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest
from rest_framework.exceptions import Throttled

from apps.core.exceptions import LabOpsAPIError

logger = logging.getLogger("labops.throttle")


def _parse_ip(raw: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    candidate = (raw or "").strip()
    if candidate.startswith("[") and "]" in candidate:
        candidate = candidate[1 : candidate.index("]")]
    elif candidate.count(":") == 1 and "." in candidate:
        candidate = candidate.split(":", 1)[0]
    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        return None


def _is_trusted_proxy(
    remote_ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    trusted_entries = getattr(settings, "TRUSTED_PROXY_IPS", ()) or ()
    for entry in trusted_entries:
        clean = str(entry or "").strip()
        if not clean:
            continue
        try:
            network = ipaddress.ip_network(clean, strict=False)
        except ValueError:
            continue
        if remote_ip in network:
            return True
    return False


def extract_client_ip(request: HttpRequest) -> str:
    """Extract validated IP; trust X-Forwarded-For only via trusted proxies."""
    raw_remote = str(request.META.get("REMOTE_ADDR", "") or "").strip()
    remote_ip = _parse_ip(raw_remote)
    if remote_ip is not None and _is_trusted_proxy(remote_ip):
        forwarded = str(request.META.get("HTTP_X_FORWARDED_FOR", "") or "").strip()
        if forwarded:
            hops = [h.strip() for h in forwarded.split(",") if h.strip()]
            for hop in reversed(hops):
                parsed = _parse_ip(hop)
                if parsed is None:
                    break
                if not _is_trusted_proxy(parsed):
                    return str(parsed)
    return str(remote_ip) if remote_ip is not None else (raw_remote[:64] or "unknown")


def enforce_rate_limit(
    *,
    scope: str,
    identifier: str,
    max_attempts: int,
    window_seconds: int,
    fail_closed: bool | None = None,
) -> None:
    """Enforce cache-backed rate limit safely without expiry race or prod fail-open."""
    limit = max(1, int(max_attempts))
    window = max(1, int(window_seconds))
    ident_hash = hashlib.sha256(f"{scope}:{identifier}".encode()).hexdigest()[:32]
    cache_key = f"rl:{scope}:{ident_hash}"
    env_name = str(getattr(settings, "LABOPS_ENVIRONMENT", "") or "").strip().lower()
    strict_fail_closed = (
        bool(getattr(settings, "LABOPS_STRICT_ENV_VALIDATION", False))
        or env_name in {"staging", "production"}
        if fail_closed is None
        else fail_closed
    )

    count: int | None = None
    try:
        for _ in range(3):
            if cache.add(cache_key, 1, timeout=window):
                count = 1
                break
            try:
                count = int(cache.incr(cache_key))
                break
            except ValueError:
                # Key expired between add() and incr(); retry atomic add().
                continue
        if count is None:
            count = 1
    except Exception as exc:
        logger.warning("Rate-limiter backend unavailable for scope=%s", scope)
        if strict_fail_closed:
            raise LabOpsAPIError(
                "Authentication security service temporarily unavailable.",
                code="SERVICE_UNAVAILABLE",
                status_code=503,
            ) from exc
        return

    if count > limit:
        raise Throttled(wait=window)


def check_login_rate_limit(request: HttpRequest, email: str) -> None:
    """Enforce GOV-018 login limit across IP and IP-independent account keys."""
    limit = int(getattr(settings, "AUTH_LOGIN_RATE_LIMIT_MAX", 5))
    window = int(getattr(settings, "AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS", 300))
    ip = extract_client_ip(request)
    normalized_email = (email or "").strip().lower()
    enforce_rate_limit(
        scope="login_ip",
        identifier=ip,
        max_attempts=limit * 4,
        window_seconds=window,
    )
    if normalized_email:
        enforce_rate_limit(
            scope="login_account_ip",
            identifier=f"{normalized_email}:{ip}",
            max_attempts=limit,
            window_seconds=window,
        )
        enforce_rate_limit(
            scope="login_account",
            identifier=normalized_email,
            max_attempts=limit * 2,
            window_seconds=window,
        )


def check_mfa_rate_limit(request: HttpRequest, user_id: str) -> None:
    """Enforce strict IP-independent MFA rate limit plus IP throttle (GOV-018)."""
    limit = int(getattr(settings, "AUTH_MFA_RATE_LIMIT_MAX", 5))
    window = int(getattr(settings, "AUTH_MFA_RATE_LIMIT_WINDOW_SECONDS", 300))
    ip = extract_client_ip(request)
    enforce_rate_limit(
        scope="mfa_verify_user",
        identifier=str(user_id),
        max_attempts=limit,
        window_seconds=window,
    )
    enforce_rate_limit(
        scope="mfa_verify_ip",
        identifier=ip,
        max_attempts=limit * 4,
        window_seconds=window,
    )


def check_password_reset_rate_limit(request: HttpRequest, email: str) -> None:
    """Enforce IP-independent email reset cap plus IP cap (GOV-018)."""
    limit = int(getattr(settings, "AUTH_PASSWORD_RESET_RATE_LIMIT_MAX", 3))
    window = int(
        getattr(settings, "AUTH_PASSWORD_RESET_RATE_LIMIT_WINDOW_SECONDS", 900)
    )
    ip = extract_client_ip(request)
    normalized_email = (email or "").strip().lower()
    enforce_rate_limit(
        scope="pw_reset_ip",
        identifier=ip,
        max_attempts=limit * 4,
        window_seconds=window,
    )
    if normalized_email:
        enforce_rate_limit(
            scope="pw_reset_email",
            identifier=normalized_email,
            max_attempts=limit,
            window_seconds=window,
        )


def check_password_reset_confirm_rate_limit(
    request: HttpRequest, raw_token: str
) -> None:
    """Throttle password-reset confirm attempts by client IP and token prefix."""
    limit = int(getattr(settings, "AUTH_PASSWORD_RESET_CONFIRM_RATE_LIMIT_MAX", 5))
    window = int(
        getattr(settings, "AUTH_PASSWORD_RESET_RATE_LIMIT_WINDOW_SECONDS", 900)
    )
    ip = extract_client_ip(request)
    token_prefix = hashlib.sha256((raw_token or "").encode()).hexdigest()[:16]
    enforce_rate_limit(
        scope="pw_reset_confirm",
        identifier=f"{token_prefix}:{ip}",
        max_attempts=limit,
        window_seconds=window,
    )


def check_invitation_verify_rate_limit(request: HttpRequest) -> None:
    """Prevent brute-force enumeration against public invitation token lookup."""
    limit = int(getattr(settings, "AUTH_INVITATION_RATE_LIMIT_MAX", 20))
    window = int(getattr(settings, "AUTH_INVITATION_RATE_LIMIT_WINDOW_SECONDS", 300))
    ip = extract_client_ip(request)
    enforce_rate_limit(
        scope="invite_verify",
        identifier=ip,
        max_attempts=limit,
        window_seconds=window,
    )
