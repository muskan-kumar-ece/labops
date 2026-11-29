"""Database router enforcing control-plane alias isolation (ADR-005)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

_PLATFORM_ADMIN_ALIAS_ACTIVE: ContextVar[bool] = ContextVar(
    "labops_platform_admin_alias_active",
    default=False,
)


@contextmanager
def platform_admin_db_context() -> Iterator[None]:
    """Explicit opt-in scope for audited Platform Control Plane operations."""
    token = _PLATFORM_ADMIN_ALIAS_ACTIVE.set(True)
    try:
        yield
    finally:
        _PLATFORM_ADMIN_ALIAS_ACTIVE.reset(token)


def is_platform_admin_db_context() -> bool:
    """Return whether caller explicitly opted into platform_admin DB context."""
    return _PLATFORM_ADMIN_ALIAS_ACTIVE.get()


def _is_control_plane_model(model: type[Any]) -> bool:
    meta = getattr(model, "_meta", None)
    if meta is not None and getattr(meta, "app_label", None) == "platform_admin":
        return True
    return bool(getattr(model, "requires_platform_admin_db", False))


class PlatformControlPlaneRouter:
    """Isolate ordinary runtime tenant models from platform_admin credentials."""

    def db_for_read(self, model: type[Any], **hints: Any) -> str | None:
        if _is_control_plane_model(model):
            return "platform_admin" if is_platform_admin_db_context() else "default"
        return "default"

    def db_for_write(self, model: type[Any], **hints: Any) -> str | None:
        if _is_control_plane_model(model):
            if not is_platform_admin_db_context():
                raise PermissionError(
                    "Platform control-plane writes require platform_admin_db_context()."
                )
            return "platform_admin"
        return "default"

    def allow_relation(self, obj1: Any, obj2: Any, **hints: Any) -> bool | None:
        return True

    def allow_migrate(
        self,
        db: str,
        app_label: str,
        model_name: str | None = None,
        **hints: Any,
    ) -> bool | None:
        # Schema migrations execute exclusively against default under labops_migrator.
        return db == "default"
