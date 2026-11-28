"""Structured JSON logging and sensitive field redaction (CODING_STANDARDS §1)."""

from __future__ import annotations

import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

_REQUEST_ID_CTX: ContextVar[str] = ContextVar("labops_request_id", default="")
_TENANT_ID_CTX: ContextVar[str] = ContextVar("labops_log_tenant_id", default="")
_USER_ID_CTX: ContextVar[str] = ContextVar("labops_log_user_id", default="")

REDACTED = "[REDACTED]"
SENSITIVE_KEY_TOKENS = (
    "password",
    "token",
    "cookie",
    "secret",
    "mfa_",
    "authorization",
    "csrf",
    "private_key",
    "dsn",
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


def is_sensitive_key(key: str) -> bool:
    """Return True if key name matches sensitive credential/PII patterns."""
    lower = key.lower()
    return any(marker in lower for marker in SENSITIVE_KEY_TOKENS)


def redact_value(value: Any) -> Any:
    """Recursively scrub sensitive dict/list values prior to logging."""
    if isinstance(value, dict):
        return {
            str(k): (REDACTED if is_sensitive_key(str(k)) else redact_value(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_value(item) for item in value)
    return value


class RequestContextLogFilter(logging.Filter):
    """Attach correlation IDs safely to every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = getattr(record, "request_id", "") or _REQUEST_ID_CTX.get()
        record.tenant_id = getattr(record, "tenant_id", "") or _TENANT_ID_CTX.get()
        record.user_id = getattr(record, "user_id", "") or _USER_ID_CTX.get()
        return True


class SensitiveDataRedactionFilter(logging.Filter):
    """Redact credential/token/cookie attributes attached to log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        extra_data = getattr(record, "extra_data", None)
        if isinstance(extra_data, dict):
            record.extra_data = redact_value(extra_data)
        return True


class StructuredJSONFormatter(logging.Formatter):
    """Emit compact stdout JSON log entries per SYSTEM_ARCHITECTURE.md §17."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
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
            payload["details"] = redact_value(extra_data)
        return json.dumps(payload, default=str)
