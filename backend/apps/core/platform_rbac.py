"""Layer-0 callback hook for platform control-plane operator RBAC seeding."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Protocol


class PlatformAdminPermissionSeeder(Protocol):
    """Port implemented by apps.permissions to assign platform.* grants safely."""

    def seed_platform_admin_permissions(
        self,
        *,
        user_id: uuid.UUID,
        permission_codes: Iterable[str] | None = None,
        granted_by_user_id: uuid.UUID | None = None,
        reason: str = "Bootstrap platform admin operator",
    ) -> None:
        """Assign explicit platform.* permissions (None => full Super Admin set)."""
        ...


_active_seeder: PlatformAdminPermissionSeeder | None = None


def register_platform_admin_seeder(
    seeder: PlatformAdminPermissionSeeder | None,
) -> None:
    """Register or clear the Layer-0 platform permission seeder cleanly."""
    global _active_seeder
    _active_seeder = seeder


def seed_platform_admin_permissions(
    *,
    user_id: uuid.UUID,
    permission_codes: Iterable[str] | None = None,
    granted_by_user_id: uuid.UUID | None = None,
    reason: str = "Bootstrap platform admin operator",
) -> None:
    """Delegate platform permission assignment cleanly without circular imports."""
    if _active_seeder is None:
        return
    _active_seeder.seed_platform_admin_permissions(
        user_id=user_id,
        permission_codes=permission_codes,
        granted_by_user_id=granted_by_user_id,
        reason=reason,
    )
