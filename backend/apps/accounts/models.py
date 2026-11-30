"""Global user identity and session models (Tier 1, DATA_DICTIONARY §2.1-2.2)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.utils import timezone

from apps.core.models import UUID7Field
from apps.core.platform_rbac import seed_platform_admin_permissions


class UserStatus(models.TextChoices):
    """Account lifecycle status enum."""

    ACTIVE = "ACTIVE", "Active"
    LOCKED = "LOCKED", "Locked"
    DISABLED = "DISABLED", "Disabled"


class UserManager(BaseUserManager["User"]):
    """Custom identity manager normalizing emails for case-insensitive login."""

    @classmethod
    def normalize_email(cls, email: str | None) -> str:
        return super().normalize_email(email or "").strip().lower()

    def create_user(
        self,
        email: str,
        password: str | None = None,
        *,
        full_name: str,
        **extra_fields: Any,
    ) -> User:
        if not email or not email.strip():
            raise ValueError("Users must have a valid email address.")
        clean_email = self.normalize_email(email)
        user = self.model(
            email=clean_email,
            full_name=full_name.strip(),
            **extra_fields,
        )
        if password is not None:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_platform_admin(
        self,
        email: str,
        password: str,
        *,
        full_name: str,
        platform_permissions: Iterable[str] | None = None,
        granted_by_user_id: uuid.UUID | None = None,
        **extra_fields: Any,
    ) -> User:
        """Create a LabOps Platform Control Plane user & seed platform.* grants."""
        extra_fields["is_platform_admin"] = True
        extra_fields.setdefault("status", UserStatus.ACTIVE)
        user = self.create_user(
            email=email,
            password=password,
            full_name=full_name,
            **extra_fields,
        )
        if not user._state.adding:
            seed_platform_admin_permissions(
                user_id=user.id,
                permission_codes=platform_permissions,
                granted_by_user_id=granted_by_user_id,
            )
        return user


class User(AbstractBaseUser):
    """Global human authentication identity shared across institutional memberships."""

    id = UUID7Field(primary_key=True)
    email: models.EmailField[str, str] = models.EmailField(max_length=254)
    password: models.CharField[str, str] = models.CharField(
        max_length=255,
        db_column="password_hash",
    )
    full_name: models.CharField[str, str] = models.CharField(max_length=150)
    phone: models.CharField[str | None, str | None] = models.CharField(  # noqa: DJ001
        max_length=24, null=True, blank=True
    )
    is_platform_admin: models.BooleanField[bool, bool] = models.BooleanField(
        default=False
    )
    mfa_enabled: models.BooleanField[bool, bool] = models.BooleanField(default=False)
    mfa_secret_encrypted: models.TextField[str | None, str | None] = models.TextField(  # noqa: DJ001
        null=True, blank=True
    )
    mfa_recovery_hashes: models.JSONField[list[str], list[str]] = models.JSONField(
        default=list
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=UserStatus.choices,
        default=UserStatus.ACTIVE,
    )
    last_login: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(
            null=True,
            blank=True,
            db_column="last_login_at",
        )
    )
    password_changed_at: models.DateTimeField[datetime, datetime] = (
        models.DateTimeField(default=timezone.now)
    )
    created_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        auto_now_add=True
    )
    updated_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        auto_now=True
    )

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    class Meta:
        db_table = "users"
        constraints = [
            models.UniqueConstraint(
                Lower("email"),
                name="uq_users_email_lower",
            ),
            models.CheckConstraint(
                condition=Q(status__in=UserStatus.values),
                name="chk_users_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["is_platform_admin"],
                condition=Q(is_platform_admin=True),
                name="idx_users_platform_admin",
            ),
        ]

    @property
    def is_active(self) -> bool:
        return self.status == UserStatus.ACTIVE

    @is_active.setter
    def is_active(self, value: bool) -> None:
        self.status = UserStatus.ACTIVE if value else UserStatus.DISABLED

    @property
    def is_staff(self) -> bool:
        return self.is_platform_admin

    @property
    def password_hash(self) -> str:
        """Canonical schema alias exposing underlying password_hash column."""
        return self.password

    @property
    def last_login_at(self) -> datetime | None:
        """Canonical schema alias exposing underlying last_login_at column."""
        return self.last_login

    def set_password(self, raw_password: str | None) -> None:
        super().set_password(raw_password)
        self.password_changed_at = timezone.now()

    def __str__(self) -> str:
        return f"{self.full_name} <{self.email}>"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.email:
            self.email = UserManager.normalize_email(self.email)
        super().save(*args, **kwargs)


class UserSession(models.Model):
    """Rotating refresh-token family and active workspace state (Tier 1)."""

    user_id: uuid.UUID
    id = UUID7Field(primary_key=True)
    user: models.ForeignKey[User, User] = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="sessions",
        db_column="user_id",
    )
    active_tenant_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    token_family_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    refresh_token_hash: models.CharField[str, str] = models.CharField(max_length=128)
    mfa_verified_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )
    ip_address: models.GenericIPAddressField[str | None, str | None] = (
        models.GenericIPAddressField(null=True, blank=True)
    )
    user_agent: models.CharField[str, str] = models.CharField(
        max_length=512, default="", blank=True
    )
    last_used_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now
    )
    expires_at: models.DateTimeField[datetime, datetime] = models.DateTimeField()
    revoked_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )
    revoked_reason: models.CharField[str | None, str | None] = models.CharField(  # noqa: DJ001
        max_length=64, null=True, blank=True
    )
    created_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        db_table = "user_sessions"
        constraints = [
            models.UniqueConstraint(
                fields=["refresh_token_hash"],
                name="uq_user_sessions_refresh_hash",
            ),
            models.CheckConstraint(
                condition=Q(expires_at__gt=F("created_at")),
                name="chk_user_sessions_expiry",
            ),
        ]
        indexes = [
            models.Index(
                fields=["user", "revoked_at", "expires_at"],
                name="idx_user_sessions_user_active",
            ),
            models.Index(
                fields=["token_family_id"],
                name="idx_user_sessions_family",
            ),
        ]

    def __str__(self) -> str:
        return f"Session {self.id} for {self.user_id}"

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None
