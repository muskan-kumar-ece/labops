"""Django AppConfig for permissions registering Layer-0 platform RBAC seeder."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from django.apps import AppConfig


class PermissionsConfig(AppConfig):
    """Phase-0 module boundary configuration for permissions."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.permissions"
    verbose_name = "RBAC Permissions, Roles and Overrides"

    def ready(self) -> None:
        from apps.core.platform_rbac import register_platform_admin_seeder
        from apps.permissions.evaluator import seed_platform_user_permissions

        class _ORMPlatformRBACSeeder:
            def seed_platform_admin_permissions(
                self,
                *,
                user_id: uuid.UUID,
                permission_codes: Iterable[str] | None = None,
                granted_by_user_id: uuid.UUID | None = None,
                reason: str = "Bootstrap platform admin operator",
            ) -> None:
                seed_platform_user_permissions(
                    user_id=user_id,
                    permission_codes=permission_codes,
                    granted_by_user_id=granted_by_user_id,
                    reason=reason,
                )

        register_platform_admin_seeder(_ORMPlatformRBACSeeder())
