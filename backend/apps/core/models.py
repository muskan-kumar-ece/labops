"""Core UUIDv7 primary keys and fail-closed TenantScopedModel base classes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from django.db import models
from uuid_utils import uuid7 as _raw_uuid7

from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from config.db_routers import is_platform_admin_db_context


def generate_uuid7() -> uuid.UUID:
    """Generate RFC 9562 time-ordered UUIDv7 as stdlib uuid.UUID (GOV-035)."""
    return uuid.UUID(bytes=_raw_uuid7().bytes)


class UUID7Field(models.UUIDField):  # type: ignore[type-arg]
    """UUID primary key field defaulting to Python-generated UUIDv7."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("default", generate_uuid7)
        kwargs.setdefault("editable", False)
        super().__init__(*args, **kwargs)


class TenantScopedQuerySet(models.QuerySet[Any]):
    """QuerySet bound strictly to a verified tenant_id."""

    def for_tenant(self, tenant_id: uuid.UUID | str) -> TenantScopedQuerySet:
        validated = coerce_uuid(tenant_id)
        return self.filter(tenant_id=validated)


class TenantScopedManager(models.Manager[Any]):
    """Fail-closed manager forbidding unscoped reads without active tenant_context."""

    def get_queryset(self) -> TenantScopedQuerySet:
        qs = TenantScopedQuerySet(self.model, using=self._db)
        bound = active_tenant_id()
        if bound is None:
            if is_platform_admin_db_context():
                return qs
            raise TenantContextMissingError(
                f"{self.model.__name__} accessed outside "
                "tenant_context() or for_tenant()."
            )
        return qs.filter(tenant_id=bound)

    def for_tenant(self, tenant_id: uuid.UUID | str) -> TenantScopedQuerySet:
        """Explicitly scope query to a validated tenant UUID inside active context."""
        validated = coerce_uuid(tenant_id)
        bound = active_tenant_id()
        if bound is not None and bound != validated:
            raise TenantContextMissingError(
                "Requested tenant_id does not match active tenant_context()."
            )
        return TenantScopedQuerySet(self.model, using=self._db).for_tenant(validated)

    def unscoped_for_admin(self) -> TenantScopedQuerySet:
        """Control-plane queryset strictly requiring platform_admin_db_context()."""
        if not is_platform_admin_db_context():
            raise PermissionError(
                "unscoped_for_admin() requires active platform_admin_db_context()."
            )
        return TenantScopedQuerySet(self.model, using="platform_admin")


class TenantScopedModel(models.Model):
    """Abstract base model for Tier 2/3 tenant-owned tables (Phase 1+ entities)."""

    id = UUID7Field(primary_key=True)
    tenant_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField(
        db_index=True, editable=False
    )
    created_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        auto_now_add=True
    )
    updated_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        auto_now=True
    )

    objects = TenantScopedManager()

    class Meta:
        abstract = True
