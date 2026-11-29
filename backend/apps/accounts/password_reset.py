"""Password reset single-use hashed tokens stored safely outside tenant RLS."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.auth_crypto import generate_opaque_token, hash_token
from apps.accounts.models import User, UserSession, UserStatus
from apps.core.exceptions import ValidationDomainError

logger = logging.getLogger("labops.auth")

PASSWORD_RESET_TTL_SECONDS = 1800  # 30 minutes (AUTHENTICATION_AUTHORIZATION §11)


def _reset_cache_key(token_hash: str) -> str:
    return f"auth:pwreset:{token_hash}"


def create_password_reset_token(user: User) -> str | None:
    """Issue a single-use 256-bit reset token for ACTIVE users only."""
    if user.status != UserStatus.ACTIVE:
        return None
    raw_token = generate_opaque_token(32)
    token_hash = hash_token(raw_token)
    payload: dict[str, Any] = {
        "user_id": str(user.id),
        "password_changed_at": user.password_changed_at.isoformat(),
    }
    ttl = int(
        getattr(settings, "AUTH_PASSWORD_RESET_TTL_SECONDS", PASSWORD_RESET_TTL_SECONDS)
    )
    cache.set(_reset_cache_key(token_hash), payload, timeout=max(60, ttl))
    return raw_token


def consume_password_reset_token(
    *,
    raw_token: str,
    new_password: str,
) -> User | None:
    """Validate and consume single-use reset token, revoking active sessions."""
    cleaned = (raw_token or "").strip()
    if len(cleaned) < 20:
        return None
    key = _reset_cache_key(hash_token(cleaned))
    payload = cache.get(key)
    if not isinstance(payload, dict):
        return None

    raw_uid = payload.get("user_id")
    recorded_ts = str(payload.get("password_changed_at") or "")
    if not raw_uid:
        cache.delete(key)
        return None
    try:
        user_uuid = uuid.UUID(str(raw_uid))
    except ValueError:
        cache.delete(key)
        return None

    with transaction.atomic():
        user = (
            User.objects.select_for_update()
            .filter(id=user_uuid, status=UserStatus.ACTIVE)
            .first()
        )
        if user is None or user.password_changed_at.isoformat() != recorded_ts:
            cache.delete(key)
            return None
        try:
            validate_password(new_password, user=user)
        except DjangoValidationError as exc:
            raise ValidationDomainError(
                "New password does not meet security policy requirements.",
                field_errors={
                    "new_password": [
                        {"code": "WEAK_PASSWORD", "message": msg}
                        for msg in exc.messages
                    ]
                },
            ) from exc

        # Commit DB update before removing Redis token so DB rollbacks don't burn
        # valid reset links; select_for_update() + password_changed_at prevents replay.
        user.set_password(new_password)
        user.save(update_fields=["password", "password_changed_at", "updated_at"])

        now = timezone.now()
        UserSession.objects.filter(user_id=user.id, revoked_at__isnull=True).update(
            revoked_at=now,
            revoked_reason="PASSWORD_RESET",
        )
        transaction.on_commit(lambda: cache.delete(key))
        logger.info("Password reset completed for user=%s", user.id)
        return user
