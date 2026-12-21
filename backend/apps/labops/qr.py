"""Controlled QR URL construction, validation, and scan-code extraction."""

from __future__ import annotations

import logging
from urllib.parse import quote, unquote, urlparse

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger("labops.qr")


def normalize_qr_base_url(raw_url: str | None) -> str | None:
    """Validate HTTP(S) application origin without credentials or query params."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return None
    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return None
    scheme = (parsed.scheme or "").strip().lower()
    if scheme not in {"http", "https"} or not parsed.netloc:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if parsed.params or parsed.query or parsed.fragment:
        return None
    path = (parsed.path or "").rstrip("/")
    return f"{scheme}://{parsed.netloc}{path}"


def resolve_controlled_qr_base_url() -> str:
    """Resolve validated public app base URL for generated asset QR SVGs."""
    strict_mode = bool(getattr(settings, "LABOPS_STRICT_ENV_VALIDATION", False))
    configured_qr_base = getattr(settings, "LABOPS_PUBLIC_APP_URL", None)
    configured_fe_origin = getattr(settings, "FRONTEND_ORIGIN", None)

    for label, candidate in (
        ("LABOPS_PUBLIC_APP_URL", configured_qr_base),
        ("FRONTEND_ORIGIN", configured_fe_origin),
    ):
        raw = str(candidate or "").strip()
        if not raw:
            continue
        normalized = normalize_qr_base_url(raw)
        if normalized is not None:
            return normalized
        logger.warning("Invalid %s value ignored when building QR URL.", label)
        if strict_mode:
            raise ImproperlyConfigured(
                f"{label} must be a valid HTTP(S) base URL without "
                "credentials or query parameters."
            )

    if strict_mode:
        raise ImproperlyConfigured(
            "FRONTEND_ORIGIN or LABOPS_PUBLIC_APP_URL must be configured "
            "cleanly in strict environments."
        )
    return "http://localhost:3000"


def build_asset_qr_url(qr_identifier: str) -> str:
    """Build canonical scannable `/q/{qr_identifier}` application URL."""
    clean = (qr_identifier or "").strip()
    if not clean:
        return ""
    base_url = resolve_controlled_qr_base_url()
    encoded_identifier = quote(clean, safe="-._~")
    return f"{base_url}/q/{encoded_identifier}"


def extract_qr_lookup_code(raw_code: str) -> str:
    """Extract raw QR token or asset code from scanned `/q/` URLs cleanly."""
    clean = (raw_code or "").strip()
    if not clean:
        return ""
    lowered = clean.lower()
    if lowered.startswith(("http://", "https://")) or clean.startswith("/"):
        parsed = urlparse(clean)
        path = (parsed.path or "").strip()
        if path.startswith("/q/"):
            tail = path[len("/q/") :].strip("/")
            if tail:
                first_segment = tail.split("/", 1)[0]
                return unquote(first_segment).strip()
        segments = [seg for seg in path.split("/") if seg]
        if len(segments) >= 2 and segments[-2] == "q":
            return unquote(segments[-1]).strip()
    return clean
