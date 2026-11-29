"""Transaction-local PostgreSQL tenant context binding (MULTI_TENANCY §9, §11)."""

from __future__ import annotations

import sys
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
    previous_id = _CURRENT_TENANT_ID.get()
    if previous_id is not None and previous_id != validated_id:
        raise TenantContextMissingError(
            "Cannot switch tenant_context inside an already-bound tenant transaction."
        )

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
        # When nested inside an outer atomic block (e.g. pytest @django_db),
        # savepoint commit leaves SET LOCAL active unless restored explicitly.
        if bool(getattr(connection, "in_atomic_block", False)) and not bool(
            getattr(connection, "needs_rollback", False)
        ):
            restore_val = str(previous_id) if previous_id is not None else ""
            unwinding = sys.exc_info()[0] is not None
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT set_config('app.current_tenant_id', %s, true);",
                        [restore_val],
                    )
            except Exception:
                if not unwinding:
                    raise
