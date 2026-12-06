"""Core UUIDv7 primary keys and fail-closed tenant-scoped model base classes."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import TYPE_CHECKING, Any

from django.db import models
from uuid_utils import uuid7 as _raw_uuid7

from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from config.db_routers import is_platform_admin_db_context


def generate_uuid7() -> uuid.UUID:
    """Generate RFC 9562 time-ordered UUIDv7 as stdlib uuid.UUID (GOV-035)."""
    return uuid.UUID(bytes=_raw_uuid7().bytes)


if TYPE_CHECKING:

    class UUID7Field(models.UUIDField[str | uuid.UUID, uuid.UUID]):
        """UUID primary key field defaulting to Python-generated UUIDv7."""

        def __init__(self, *args: Any, **kwargs: Any) -> None: ...

else:

    class UUID7Field(models.UUIDField):
        """UUID primary key field defaulting to Python-generated UUIDv7."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs.setdefault("default", generate_uuid7)
            kwargs.setdefault("editable", False)
            super().__init__(*args, **kwargs)


def extract_save_flags(
    args: tuple[Any, ...], kwargs: dict[str, Any]
) -> tuple[bool, set[str] | None]:
    """Extract force_update and update_fields from positional or keyword save args."""
    force_update = bool(kwargs.get("force_update", False)) or (
        len(args) >= 2 and bool(args[1])
    )
    raw_fields = kwargs.get("update_fields")
    if raw_fields is None and len(args) >= 4:
        raw_fields = args[3]
    fields = set(raw_fields) if raw_fields is not None else None
    return force_update, fields


def _bind_tenant_for_bulk_create(
    model_cls: type[models.Model],
    objs: Iterable[Any],
    kwargs: dict[str, Any],
) -> list[Any]:
    """Validate active tenant_context(), bind tenant_id, & block tenant upsert."""
    bound = active_tenant_id()
    if bound is None:
        raise TenantContextMissingError(
            f"{model_cls.__name__}.objects.bulk_create() requires "
            "active tenant_context()."
        )
    if kwargs.get("update_conflicts"):
        update_fields = kwargs.get("update_fields") or ()
        if "tenant_id" in update_fields:
            raise TenantContextMissingError(
                f"bulk_create({model_cls.__name__}) cannot reassign tenant_id."
            )
    items = list(objs)
    for obj in items:
        raw_tid = getattr(obj, "tenant_id", None)
        if raw_tid is None:
            obj.tenant_id = bound
        elif coerce_uuid(raw_tid) != bound:
            raise TenantContextMissingError(
                f"bulk_create {model_cls.__name__}.tenant_id conflicts "
                "with active tenant_context()."
            )
    return items


class TenantScopedQuerySet(models.QuerySet[Any]):
    """QuerySet bound strictly to a verified tenant_id."""

    def for_tenant(self, tenant_id: uuid.UUID | str) -> TenantScopedQuerySet:
        validated = coerce_uuid(tenant_id)
        return self.filter(tenant_id=validated)

    def bulk_create(
        self,
        objs: Iterable[Any],
        *args: Any,
        **kwargs: Any,
    ) -> list[Any]:
        """Validate/bind tenant_id even when called via QuerySet chains."""
        items = _bind_tenant_for_bulk_create(self.model, objs, kwargs)
        return list(super().bulk_create(items, *args, **kwargs))

    def update(self, **kwargs: Any) -> int:
        if "tenant_id" in kwargs:
            raise TenantContextMissingError(
                f"Updating {self.model.__name__}.tenant_id is prohibited."
            )
        return super().update(**kwargs)

    def bulk_update(
        self,
        objs: Iterable[Any],
        fields: Iterable[str],
        batch_size: int | None = None,
    ) -> int:
        field_list = list(fields)
        if "tenant_id" in field_list:
            raise TenantContextMissingError(
                f"Bulk updating {self.model.__name__}.tenant_id is prohibited."
            )
        return super().bulk_update(objs, field_list, batch_size=batch_size)


class TenantScopedManager(models.Manager[Any]):
    """Fail-closed manager forbidding unscoped reads/writes outside tenant_context."""

    def get_queryset(self) -> TenantScopedQuerySet:
        qs = TenantScopedQuerySet(self.model, using=self._db)
        bound = active_tenant_id()
        if bound is None:
            raise TenantContextMissingError(
                f"{self.model.__name__} accessed outside tenant_context()."
            )
        return qs.filter(tenant_id=bound)

    def for_tenant(self, tenant_id: uuid.UUID | str) -> TenantScopedQuerySet:
        """Explicitly scope query inside an already matching active tenant_context."""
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
        return TenantScopedQuerySet(self.model, using=self._db).for_tenant(validated)

    def bulk_create(
        self,
        objs: Iterable[Any],
        *args: Any,
        **kwargs: Any,
    ) -> list[Any]:
        """Validate/bind tenant_id on every object prior to bulk INSERT."""
        items = _bind_tenant_for_bulk_create(self.model, objs, kwargs)
        return list(super().bulk_create(items, *args, **kwargs))

    def unscoped_for_admin(self) -> TenantScopedQuerySet:
        """Control-plane read restricted to explicitly opted-in governance models."""
        if not is_platform_admin_db_context():
            raise PermissionError(
                "unscoped_for_admin() requires active platform_admin_db_context()."
            )
        if not bool(getattr(self.model, "allow_platform_admin_read", False)):
            raise PermissionError(
                f"{self.model.__name__} prohibits unscoped cross-tenant admin reads; "
                "use tenant_context(target_tenant_id)."
            )
        return TenantScopedQuerySet(self.model, using="platform_admin")


class TenantBaseModel(models.Model):
    """Abstract base for Tier 3 tenant-owned tables binding tenant_context()."""

    requires_platform_admin_db = False
    allow_platform_admin_read = False

    id = UUID7Field(primary_key=True)
    tenant_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField(
        db_index=True, editable=False
    )

    objects = TenantScopedManager()

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        self._validate_tenant_binding("save")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        self._validate_tenant_binding("delete")
        return super().delete(*args, **kwargs)

    def _validate_tenant_binding(self, operation: str) -> None:
        bound = active_tenant_id()
        if bound is None:
            raise TenantContextMissingError(
                f"{self.__class__.__name__}.{operation}() requires active "
                "tenant_context()."
            )
        if self.tenant_id is None:
            self.tenant_id = bound
        elif coerce_uuid(self.tenant_id) != bound:
            raise TenantContextMissingError(
                f"{self.__class__.__name__}.tenant_id conflicts with active "
                "tenant_context()."
            )


class TenantCreatedModel(TenantBaseModel):
    """Abstract base for append/create-only Tier 3 tables lacking updated_at."""

    created_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        abstract = True


class TenantScopedModel(TenantCreatedModel):
    """Abstract base model for mutable Tier 3 tenant-owned tables."""

    updated_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        abstract = True
