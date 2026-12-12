"""Structured JSON logging and sensitive field redaction (CODING_STANDARDS §1)."""

from __future__ import annotations

import json
import logging
import re
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

_REQUEST_ID_CTX: ContextVar[str] = ContextVar("labops_request_id", default="")
_TENANT_ID_CTX: ContextVar[str] = ContextVar("labops_log_tenant_id", default="")
_USER_ID_CTX: ContextVar[str] = ContextVar("labops_log_user_id", default="")

REDACTED = "[REDACTED]"
SENSITIVE_KEY_TOKENS = (
    "password",
    "passwd",
    "token",
    "cookie",
    "secret",
    "mfa_",
    "authorization",
    "csrf",
    "private_key",
    "signing_key",
    "api_key",
    "apikey",
    "recovery_code",
    "backup_code",
    "passcode",
    "credential",
    "bearer",
    "session_id",
    "session_key",
    "totp",
    "dsn",
)
# Short markers matched on segment boundaries so benign words stay intact
_WORD_BOUNDARY_KEY_PATTERN = re.compile(r"(?:^|[^a-z0-9])(otp|pin|jwt)(?:$|[^a-z0-9])")

_BEARER_PATTERN = re.compile(r"(?i)\b(Bearer)\s+(?!\[REDACTED\])[A-Za-z0-9\-._~+/]+=*")
_URL_CREDS_PATTERN = re.compile(
    r"(https?|postgres(?:ql)?|rediss?|smtps?)://"
    r"([^\s/?#:@]+(?:@[^\s/?#:@]+)?):(?!\[REDACTED\])([^\s/?#@]+)@"
)
_EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_PHONE_VALUE_PATTERN = re.compile(
    r"(?:\+\d{1,3}[\s.-]?(?:\(\d{1,5}\)[\s.-]?)?\d[\d\s().-]{4,}\d"
    r"|\(\d{3,5}\)[\s.-]?\d{3,5}[\s.-]?\d{3,5})"
)
_INLINE_PII_KV_PATTERN = re.compile(
    r"(?i)\b(email|student_email|phone|student_phone|mobile|phone_number)"
    r"(\s*[:=]\s*)(?!\[REDACTED\])(?:\"[^\"]*\"|'[^']*'|[^\s,;\}\]]+)"
)
_LOG_PII_KEY_PATTERN = re.compile(
    r"(?:^|_)(?:email|phone|mobile)(?:$|_)", re.IGNORECASE
)
_LOG_PII_KEYS = frozenset(
    {
        "email",
        "student_email",
        "phone",
        "student_phone",
        "mobile",
        "phone_number",
    }
)
_QUERY_SECRET_PATTERN = re.compile(
    r"(?i)([?&](?:token|password|passwd|secret|api_key|apikey|signing_key|"
    r"session_id|session_key|otp|totp|recovery_code|backup_code|csrf)=)"
    r"(?!\[REDACTED\])[^&\s#]+"
)
_INLINE_KV_PATTERN = re.compile(
    r"(?i)\b(password|passwd|secret|token|refresh_token|access_token|api_key|"
    r"apikey|signing_key|otp|totp|recovery_code|recovery_codes|backup_code|"
    r"backup_codes|session_id|session_key|csrf|cookie|mfa_secret|credential)"
    r"(\s*[:=]\s*)(?!\[REDACTED\])(?:\"[^\"]*\"|'[^']*'|[^\s,;\}\]]+)"
)


def set_log_context(
    *,
    request_id: str | None = None,
    tenant_id: str | None = None,
    user_id: str | None = None,
) -> None:
    """Bind request correlation UUIDs for structured stdout JSON logs."""
    if request_id is not None:
        _REQUEST_ID_CTX.set(request_id)
    if tenant_id is not None:
        _TENANT_ID_CTX.set(tenant_id)
    if user_id is not None:
        _USER_ID_CTX.set(user_id)


def clear_log_context() -> None:
    """Reset per-request logging correlation context."""
    _REQUEST_ID_CTX.set("")
    _TENANT_ID_CTX.set("")
    _USER_ID_CTX.set("")


def get_current_request_id() -> str:
    """Return active correlation request_id or empty string."""
    return _REQUEST_ID_CTX.get()


def _is_log_pii_key(key: str) -> bool:
    """Return True if key name identifies contact PII for stdout log scrubbing."""
    lower = key.lower()
    return lower in _LOG_PII_KEYS or bool(_LOG_PII_KEY_PATTERN.search(lower))


def is_sensitive_key(key: str) -> bool:
    """Return True if key name matches sensitive credential/secret/auth patterns."""
    lower = key.lower()
    if any(marker in lower for marker in SENSITIVE_KEY_TOKENS):
        return True
    return bool(_WORD_BOUNDARY_KEY_PATTERN.search(lower))


def redact_text(text: str, *, mask_emails: bool = False) -> str:
    """Scrub bearer tokens, URL creds, query secrets, KV pairs & contact PII."""
    if not text:
        return text
    scrubbed = _BEARER_PATTERN.sub(rf"\1 {REDACTED}", text)
    scrubbed = _URL_CREDS_PATTERN.sub(rf"\1://\2:{REDACTED}@", scrubbed)
    scrubbed = _QUERY_SECRET_PATTERN.sub(rf"\1{REDACTED}", scrubbed)
    scrubbed = _INLINE_KV_PATTERN.sub(rf"\1\2{REDACTED}", scrubbed)
    if mask_emails:
        scrubbed = _EMAIL_PATTERN.sub(REDACTED, scrubbed)
        scrubbed = _PHONE_VALUE_PATTERN.sub(REDACTED, scrubbed)
        scrubbed = _INLINE_PII_KV_PATTERN.sub(rf"\1\2{REDACTED}", scrubbed)
    return scrubbed


def redact_value(value: Any, *, mask_emails: bool = False) -> Any:
    """Recursively scrub sensitive dict, list, or string values."""
    if isinstance(value, dict):
        return {
            str(k): (
                REDACTED
                if is_sensitive_key(str(k)) or (mask_emails and _is_log_pii_key(str(k)))
                else redact_value(v, mask_emails=mask_emails)
            )
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_value(item, mask_emails=mask_emails) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_value(item, mask_emails=mask_emails) for item in value)
    if isinstance(value, str):
        return redact_text(value, mask_emails=mask_emails)
    return value


def sanitize_audit_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and recursively redact JSON audit payload dicts."""
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise ValueError("Audit payload must serialize to a JSON object.")
    redacted = redact_value(payload)
    if not isinstance(redacted, dict):
        raise ValueError("Audit payload must serialize to a JSON object.")
    return redacted


class RequestContextLogFilter(logging.Filter):
    """Attach correlation IDs safely to every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = getattr(record, "request_id", "") or _REQUEST_ID_CTX.get()
        record.tenant_id = getattr(record, "tenant_id", "") or _TENANT_ID_CTX.get()
        record.user_id = getattr(record, "user_id", "") or _USER_ID_CTX.get()
        return True


class SensitiveDataRedactionFilter(logging.Filter):
    """Redact credentials, tokens & emails across log messages and extra_data."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            try:
                formatted = record.getMessage()
            except (TypeError, ValueError):
                formatted = (
                    f"{record.msg} {redact_value(record.args, mask_emails=True)}"
                )
            record.msg = redact_text(formatted, mask_emails=True)
            record.args = ()
        elif isinstance(record.msg, str):
            record.msg = redact_text(record.msg, mask_emails=True)
        if isinstance(record.exc_text, str):
            record.exc_text = redact_text(record.exc_text, mask_emails=True)
        extra_data = getattr(record, "extra_data", None)
        if isinstance(extra_data, dict):
            record.extra_data = redact_value(extra_data, mask_emails=True)
        return True


class StructuredJSONFormatter(logging.Formatter):
    """Emit compact stdout JSON log entries per SYSTEM_ARCHITECTURE.md §17."""

    def format(self, record: logging.LogRecord) -> str:
        raw_message = record.getMessage()
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(raw_message, mask_emails=True),
            "request_id": getattr(record, "request_id", ""),
            "tenant_id": getattr(record, "tenant_id", ""),
            "user_id": getattr(record, "user_id", ""),
        }
        for attr in ("path", "method", "status_code", "duration_ms", "error_code"):
            val = getattr(record, attr, None)
            if val is not None:
                payload[attr] = val
        extra_data = getattr(record, "extra_data", None)
        if extra_data is not None:
            payload["details"] = redact_value(extra_data, mask_emails=True)
        if record.exc_info:
            exc_rendered = self.formatException(record.exc_info)
            payload["exception"] = redact_text(exc_rendered, mask_emails=True)
        return json.dumps(payload, default=str)
