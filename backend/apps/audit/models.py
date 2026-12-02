"""Immutable tenant and platform audit log models (DATA_DICTIONARY §8.3-8.4)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from django.db import models

from apps.core.logging import sanitize_audit_payload
from apps.core.models import (
    TenantCreatedModel,
    TenantScopedManager,
    TenantScopedQuerySet,
    UUID7Field,
    extract_save_flags,
)
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from config.db_routers import is_platform_admin_db_context


class AppendOnlyViolationError(PermissionError):
    """Raised when application code tries to update or delete audit rows."""


def _prepare_append_only_bulk_create(
    model_cls: type[models.Model],
    objs: Iterable[Any],
    kwargs: dict[str, Any],
    *,
    sanitize_audit: bool = False,
) -> list[Any]:
    if kwargs.get("update_conflicts"):
        raise AppendOnlyViolationError(
            f"{model_cls.__name__} is append-only; bulk upsert "
            "(update_conflicts) is prohibited."
        )
    items = list(objs)
    if sanitize_audit:
        for obj in items:
            if isinstance(obj, AuditLog):
                obj.changes = sanitize_audit_payload(obj.changes)
    return items


class AppendOnlyTenantQuerySet(TenantScopedQuerySet):
    """Append-only QuerySet prohibiting bulk updates and deletes."""

    def for_tenant(self, tenant_id: uuid.UUID | str) -> AppendOnlyTenantQuerySet:
        validated = coerce_uuid(tenant_id)
        return self.filter(tenant_id=validated)

    def bulk_create(
        self,
        objs: Iterable[Any],
        *args: Any,
        **kwargs: Any,
    ) -> list[Any]:
        items = _prepare_append_only_bulk_create(
            self.model, objs, kwargs, sanitize_audit=True
        )
        return super().bulk_create(items, *args, **kwargs)

    def update(self, **kwargs: Any) -> int:
        raise AppendOnlyViolationError(
            f"{self.model.__name__} is append-only; bulk UPDATE is prohibited."
        )

    def bulk_update(
        self,
        objs: Iterable[Any],
        fields: Iterable[str],
        batch_size: int | None = None,
    ) -> int:
        raise AppendOnlyViolationError(
            f"{self.model.__name__} is append-only; bulk UPDATE is prohibited."
        )

    def delete(self) -> tuple[int, dict[str, int]]:
        raise AppendOnlyViolationError(
            f"{self.model.__name__} is append-only; bulk DELETE is prohibited."
        )


class AppendOnlyTenantManager(TenantScopedManager):
    """Fail-closed tenant manager enforcing redaction & tenant binding."""

    def get_queryset(self) -> AppendOnlyTenantQuerySet:
        qs = AppendOnlyTenantQuerySet(self.model, using=self._db)
        bound = active_tenant_id()
        if bound is None:
            raise TenantContextMissingError(
                f"{self.model.__name__} accessed outside tenant_context()."
            )
        return qs.filter(tenant_id=bound)

    def for_tenant(self, tenant_id: uuid.UUID | str) -> AppendOnlyTenantQuerySet:
        validated = coerce_uuid(tenant_id)
        bound = active_tenant_id()
        if bound is None:
            raise TenantContextMissingError(
                f"{self.model.__name__}.objects.for_tenant() requires "
                "active tenant_context()."
            )
        if bound != validated:
            raise TenantContextMissingError(
                "Requested tenant_id does not match active tenant_context()."
            )
        return AppendOnlyTenantQuerySet(self.model, using=self._db).for_tenant(
            validated
        )

    def bulk_create(
        self,
        objs: Iterable[Any],
        *args: Any,
        **kwargs: Any,
    ) -> list[Any]:
        items = _prepare_append_only_bulk_create(
            self.model, objs, kwargs, sanitize_audit=True
        )
        return super().bulk_create(items, *args, **kwargs)

    def update(self, **kwargs: Any) -> int:
        raise AppendOnlyViolationError(
            f"{self.model.__name__} is append-only; bulk UPDATE is prohibited."
        )

    def bulk_update(
        self,
        objs: Iterable[Any],
        fields: Iterable[str],
        batch_size: int | None = None,
    ) -> int:
        raise AppendOnlyViolationError(
            f"{self.model.__name__} is append-only; bulk UPDATE is prohibited."
        )

    def delete(self) -> tuple[int, dict[str, int]]:
        raise AppendOnlyViolationError(
            f"{self.model.__name__} is append-only; bulk DELETE is prohibited."
        )


class AppendOnlyPlatformQuerySet(models.QuerySet["PlatformAuditLog"]):
    """Append-only control-plane QuerySet prohibiting bulk mutations."""

    def bulk_create(
        self,
        objs: Iterable[PlatformAuditLog],
        *args: Any,
        **kwargs: Any,
    ) -> list[PlatformAuditLog]:
        if not is_platform_admin_db_context():
            raise PermissionError(
                "PlatformAuditLog writes require platform_admin_db_context()."
            )
        items = _prepare_append_only_bulk_create(self.model, objs, kwargs)
        for obj in items:
            obj.metadata = sanitize_audit_payload(obj.metadata)
        return super().bulk_create(items, *args, **kwargs)

    def update(self, **kwargs: Any) -> int:
        raise AppendOnlyViolationError(
            "PlatformAuditLog is append-only; bulk UPDATE is prohibited."
        )

    def bulk_update(
        self,
        objs: Iterable[PlatformAuditLog],
        fields: Iterable[str],
        batch_size: int | None = None,
    ) -> int:
        raise AppendOnlyViolationError(
            "PlatformAuditLog is append-only; bulk UPDATE is prohibited."
        )

    def delete(self) -> tuple[int, dict[str, int]]:
        raise AppendOnlyViolationError(
            "PlatformAuditLog is append-only; bulk DELETE is prohibited."
        )


class AppendOnlyPlatformManager(models.Manager["PlatformAuditLog"]):
    """Control-plane manager for PlatformAuditLog enforcing context & redaction."""

    def get_queryset(self) -> AppendOnlyPlatformQuerySet:
        if not is_platform_admin_db_context():
            raise PermissionError(
                "PlatformAuditLog queries require platform_admin_db_context()."
            )
        return AppendOnlyPlatformQuerySet(self.model, using=self._db)

    def bulk_create(
        self,
        objs: Iterable[PlatformAuditLog],
        *args: Any,
        **kwargs: Any,
    ) -> list[PlatformAuditLog]:
        if not is_platform_admin_db_context():
            raise PermissionError(
                "PlatformAuditLog writes require platform_admin_db_context()."
            )
        items = _prepare_append_only_bulk_create(self.model, objs, kwargs)
        for obj in items:
            obj.metadata = sanitize_audit_payload(obj.metadata)
        return super().bulk_create(items, *args, **kwargs)

    def update(self, **kwargs: Any) -> int:
        raise AppendOnlyViolationError(
            "PlatformAuditLog is append-only; bulk UPDATE is prohibited."
        )

    def bulk_update(
        self,
        objs: Iterable[PlatformAuditLog],
        fields: Iterable[str],
        batch_size: int | None = None,
    ) -> int:
        raise AppendOnlyViolationError(
            "PlatformAuditLog is append-only; bulk UPDATE is prohibited."
        )

    def delete(self) -> tuple[int, dict[str, int]]:
        raise AppendOnlyViolationError(
            "PlatformAuditLog is append-only; bulk DELETE is prohibited."
        )


class AuditLog(TenantCreatedModel):
    """Immutable append-only tenant security and operational change ledger."""

    actor_user_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    actor_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    action: models.CharField[str, str] = models.CharField(max_length=100)
    resource_type: models.CharField[str, str] = models.CharField(max_length=64)
    resource_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    changes: models.JSONField[dict[str, Any], dict[str, Any]] = models.JSONField(
        default=dict
    )
    ip_address: models.GenericIPAddressField[str | None, str | None] = (
        models.GenericIPAddressField(null=True, blank=True)
    )
    user_agent: models.CharField[str, str] = models.CharField(
        max_length=512, default="", blank=True
    )
    request_id: models.CharField[str, str] = models.CharField(
        max_length=64, default="", blank=True
    )

    objects = AppendOnlyTenantManager()

    class Meta:
        db_table = "audit_logs"
        indexes = [
            models.Index(
                fields=["tenant_id", "-created_at"],
                name="idx_audit_logs_tenant_created",
            ),
            models.Index(
                fields=["tenant_id", "resource_type", "resource_id", "-created_at"],
                name="idx_audit_logs_resource",
            ),
            models.Index(
                fields=["tenant_id", "actor_user_id"],
                name="idx_audit_logs_actor",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.action} ({self.resource_type})"

    def save(self, *args: Any, **kwargs: Any) -> None:
        force_update, _ = extract_save_flags(args, kwargs)
        if not self._state.adding or force_update:
            raise AppendOnlyViolationError(
                "audit_logs is append-only; UPDATE is prohibited."
            )
        # Guarantee mandatory redaction even when created outside AuditService.
        self.changes = sanitize_audit_payload(self.changes)
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise AppendOnlyViolationError(
            "audit_logs is append-only; DELETE is prohibited."
        )


class PlatformAuditLog(models.Model):
    """Immutable Tier 1 control-plane audit trail for Platform Super Admins."""

    requires_platform_admin_db = True

    id = UUID7Field(primary_key=True)
    actor_user_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    target_tenant_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    action: models.CharField[str, str] = models.CharField(max_length=100)
    reason: models.TextField[str, str] = models.TextField()
    metadata: models.JSONField[dict[str, Any], dict[str, Any]] = models.JSONField(
        default=dict
    )
    ip_address: models.GenericIPAddressField[str | None, str | None] = (
        models.GenericIPAddressField(null=True, blank=True)
    )
    request_id: models.CharField[str, str] = models.CharField(
        max_length=64, default="", blank=True
    )
    created_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        auto_now_add=True
    )

    objects = AppendOnlyPlatformManager()

    class Meta:
        db_table = "platform_audit_logs"
        indexes = [
            models.Index(
                fields=["target_tenant_id", "-created_at"],
                name="idx_plat_audit_tenant",
            ),
            models.Index(
                fields=["actor_user_id", "-created_at"],
                name="idx_plat_audit_actor",
            ),
        ]

    def __str__(self) -> str:
        return f"platform:{self.action}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        force_update, _ = extract_save_flags(args, kwargs)
        if not self._state.adding or force_update:
            raise AppendOnlyViolationError(
                "platform_audit_logs is append-only; UPDATE is prohibited."
            )
        if not is_platform_admin_db_context():
            raise PermissionError(
                "PlatformAuditLog writes require platform_admin_db_context()."
            )
        self.metadata = sanitize_audit_payload(self.metadata)
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise AppendOnlyViolationError(
            "platform_audit_logs is append-only; DELETE is prohibited."
        )
