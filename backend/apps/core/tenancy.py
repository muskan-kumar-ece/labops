"""Transaction-local PostgreSQL tenant context binding (MULTI_TENANCY §9, §11)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from django.db import connection, transaction

_CURRENT_TENANT_ID: ContextVar[uuid.UUID | None] = ContextVar(
    "labops_current_tenant_id",
    default=None,
)


class TenantContextMissingError(RuntimeError):
    """Raised fail-closed when tenant-scoped queries run outside tenant_context."""


def active_tenant_id() -> uuid.UUID | None:
    """Return current thread/async-task active tenant UUID if bound."""
    return _CURRENT_TENANT_ID.get()


def coerce_uuid(value: uuid.UUID | str) -> uuid.UUID:
    """Validate and coerce UUID cleanly without SQL string interpolation."""
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


@contextmanager
def tenant_context(tenant_id: uuid.UUID | str) -> Iterator[uuid.UUID]:
    """Bind transaction-local PostgreSQL RLS GUC safely (PgBouncer-compatible)."""
    validated_id = coerce_uuid(tenant_id)
    token = _CURRENT_TENANT_ID.set(validated_id)
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT set_config('app.current_tenant_id', %s, true);",
                    [str(validated_id)],
                )
            yield validated_id
    finally:
        _CURRENT_TENANT_ID.reset(token)
