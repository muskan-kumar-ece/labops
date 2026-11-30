"""RBAC catalog, tenant roles, and per-membership override models (DD §2.3-2.7)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.models import (
    TenantCreatedModel,
    TenantScopedManager,
    TenantScopedModel,
    UUID7Field,
)
from apps.core.tenancy import active_tenant_id
from apps.organizations.models import ScopeLevel
from config.db_routers import is_platform_admin_db_context


class PermissionNamespace(models.TextChoices):
    """Canonical RBAC permission namespaces."""

    PLATFORM = "platform", "Platform"
    ORGANIZATION = "organization", "Organization"
    LABOPS = "labops", "LabOps"
    RESEARCHOPS = "researchops", "ResearchOps"
    INDUSTRYOPS = "industryops", "IndustryOps"
    BILLING = "billing", "Billing"
    ANALYTICS = "analytics", "Analytics"


class PermissionOverrideEffect(models.TextChoices):
    """Explicit override effect (`DENY` takes precedence over role grants)."""

    GRANT = "GRANT", "Grant"
    DENY = "DENY", "Deny"


class Permission(models.Model):
    """Global canonical RBAC permission catalog (<module>.<resource>.<action>)."""

    id = UUID7Field(primary_key=True)
    code: models.CharField[str, str] = models.CharField(max_length=100)
    module_namespace: models.CharField[str, str] = models.CharField(
        max_length=32,
        choices=PermissionNamespace.choices,
    )
    resource: models.CharField[str, str] = models.CharField(max_length=48)
    action: models.CharField[str, str] = models.CharField(max_length=32)
    description: models.CharField[str, str] = models.CharField(max_length=255)
    is_platform_only: models.BooleanField[bool, bool] = models.BooleanField(
        default=False
    )

    class Meta:
        db_table = "permissions"
        constraints = [
            models.UniqueConstraint(
                fields=["code"],
                name="uq_permissions_code",
            ),
            models.CheckConstraint(
                condition=Q(module_namespace__in=PermissionNamespace.values),
                name="chk_permissions_scope",
            ),
        ]
        indexes = [
            models.Index(
                fields=["module_namespace"],
                name="idx_permissions_module",
            ),
        ]

    def __str__(self) -> str:
        return self.code


def assert_not_platform_only_permission(permission: Permission) -> None:
    """Reject assigning platform.* / is_platform_only permissions to tenant RBAC."""
    if (
        permission.is_platform_only
        or permission.module_namespace == PermissionNamespace.PLATFORM
    ):
        raise PermissionDenied(
            f"Platform-only permission '{permission.code}' cannot be assigned "
            "to tenant roles or memberships."
        )


def _get_cached_permission(instance: Any) -> Permission | None:
    fields_cache = getattr(getattr(instance, "_state", None), "fields_cache", None)
    if isinstance(fields_cache, dict):
        cached = fields_cache.get("permission")
        if isinstance(cached, Permission):
            return cached
    return None


def _validate_tenant_rbac_permission_instance(instance: Any) -> None:
    cached_perm = _get_cached_permission(instance)
    if cached_perm is not None:
        assert_not_platform_only_permission(cached_perm)
        return
    perm_id = getattr(instance, "permission_id", None)
    if perm_id is not None:
        perm = Permission.objects.filter(id=perm_id).first()
        if perm is not None:
            assert_not_platform_only_permission(perm)


class TenantRBACPermissionManager(TenantScopedManager):
    """TenantScopedManager rejecting platform-only permissions on bulk_create."""

    def bulk_create(
        self,
        objs: Iterable[Any],
        *args: Any,
        **kwargs: Any,
    ) -> list[Any]:
        bound = active_tenant_id()
        if bound is None:
            return super().bulk_create(objs, *args, **kwargs)
        items = list(objs)
        perm_ids: set[uuid.UUID] = set()
        for item in items:
            cached = _get_cached_permission(item)
            if cached is not None:
                assert_not_platform_only_permission(cached)
            elif getattr(item, "permission_id", None) is not None:
                perm_ids.add(item.permission_id)
        if perm_ids:
            for perm in Permission.objects.filter(id__in=perm_ids):
                assert_not_platform_only_permission(perm)
        return super().bulk_create(items, *args, **kwargs)


class Role(TenantScopedModel):
    """Predefined seeded or custom tenant-scoped RBAC role (Tier 3)."""

    name: models.CharField[str, str] = models.CharField(max_length=80)
    slug: models.CharField[str, str] = models.CharField(max_length=80)
    description: models.TextField[str, str] = models.TextField(default="", blank=True)
    default_scope: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=ScopeLevel.choices,
        default=ScopeLevel.DEPARTMENT,
    )
    is_system_role: models.BooleanField[bool, bool] = models.BooleanField(default=False)
    is_portal_role: models.BooleanField[bool, bool] = models.BooleanField(default=False)
    is_active: models.BooleanField[bool, bool] = models.BooleanField(default=True)

    class Meta:
        db_table = "roles"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_roles_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "slug"],
                name="uq_roles_tenant_slug",
            ),
            models.CheckConstraint(
                condition=Q(default_scope__in=ScopeLevel.values),
                name="chk_roles_scope",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant_id", "is_active"], name="idx_roles_tenant"),
        ]

    def __str__(self) -> str:
        return f"{self.slug} ({self.tenant_id})"


class RolePermission(TenantCreatedModel):
    """Maps non-platform permissions onto tenant-scoped roles (Tier 3)."""

    permission_id: uuid.UUID
    role_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    permission: models.ForeignKey[Permission, Permission] = models.ForeignKey(
        Permission,
        on_delete=models.CASCADE,
        related_name="role_mappings",
        db_column="permission_id",
    )

    objects = TenantRBACPermissionManager()

    class Meta:
        db_table = "role_permissions"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "role_id", "permission"],
                name="uq_role_permissions_pair",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "role_id"],
                name="idx_role_permissions_role",
            ),
        ]

    def __str__(self) -> str:
        return f"Role {self.role_id} -> {self.permission_id}"

    def clean(self) -> None:
        super().clean()
        _validate_tenant_rbac_permission_instance(self)

    def save(self, *args: Any, **kwargs: Any) -> None:
        _validate_tenant_rbac_permission_instance(self)
        super().save(*args, **kwargs)


class MembershipRole(TenantCreatedModel):
    """Assigns one or more tenant roles to a staff membership (Tier 3)."""

    membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    role_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    assigned_by_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )

    class Meta:
        db_table = "membership_roles"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "membership_id", "role_id"],
                name="uq_membership_roles_pair",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "membership_id"],
                name="idx_membership_roles_membership",
            ),
        ]

    def __str__(self) -> str:
        return f"Membership {self.membership_id} -> Role {self.role_id}"


class MembershipPermission(TenantCreatedModel):
    """Granular GRANT / DENY non-platform overrides per membership (Tier 3)."""

    permission_id: uuid.UUID
    membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    permission: models.ForeignKey[Permission, Permission] = models.ForeignKey(
        Permission,
        on_delete=models.CASCADE,
        related_name="membership_overrides",
        db_column="permission_id",
    )
    effect: models.CharField[str, str] = models.CharField(
        max_length=10,
        choices=PermissionOverrideEffect.choices,
    )
    reason: models.CharField[str, str] = models.CharField(
        max_length=255, default="", blank=True
    )
    granted_by_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )

    objects = TenantRBACPermissionManager()

    class Meta:
        db_table = "membership_permissions"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "membership_id", "permission"],
                name="uq_membership_permissions_pair",
            ),
            models.CheckConstraint(
                condition=Q(effect__in=PermissionOverrideEffect.values),
                name="chk_membership_perm_effect",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "membership_id"],
                name="idx_membership_permissions_member",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.effect} {self.permission_id} on {self.membership_id}"

    def clean(self) -> None:
        super().clean()
        _validate_tenant_rbac_permission_instance(self)

    def save(self, *args: Any, **kwargs: Any) -> None:
        _validate_tenant_rbac_permission_instance(self)
        super().save(*args, **kwargs)


class PlatformUserPermissionManager(models.Manager["PlatformUserPermission"]):
    """Fail-closed manager restricting Control Plane RBAC strictly to admin DB."""

    def get_queryset(self) -> models.QuerySet[PlatformUserPermission]:
        if not is_platform_admin_db_context():
            raise PermissionError(
                "PlatformUserPermission requires platform_admin_db_context()."
            )
        return models.QuerySet(self.model, using="platform_admin")


class PlatformUserPermission(models.Model):
    """Explicit platform.* capability grant for a Platform Control Plane user (C06)."""

    requires_platform_admin_db = True

    permission_id: uuid.UUID
    user_id: uuid.UUID
    id = UUID7Field(primary_key=True)
    user: models.ForeignKey[Any, Any] = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="platform_permission_grants",
        db_column="user_id",
    )
    permission: models.ForeignKey[Permission, Permission] = models.ForeignKey(
        Permission,
        on_delete=models.CASCADE,
        related_name="platform_user_grants",
        db_column="permission_id",
    )
    granted_by_user: models.ForeignKey[Any, Any] = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="granted_platform_permissions",
        db_column="granted_by_user_id",
    )
    reason: models.TextField[str, str] = models.TextField(default="", blank=True)
    created_at: models.DateTimeField[Any, Any] = models.DateTimeField(
        default=timezone.now, editable=False
    )

    objects = PlatformUserPermissionManager()

    class Meta:
        db_table = "platform_user_permissions"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "permission"],
                name="uq_platform_user_permission",
            ),
        ]
        indexes = [
            models.Index(
                fields=["user"],
                name="idx_platform_user_perm_user",
            ),
        ]

    def __str__(self) -> str:
        return f"PlatformGrant user={self.user_id} perm={self.permission_id}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not is_platform_admin_db_context():
            raise PermissionError(
                "PlatformUserPermission writes require platform_admin_db_context()."
            )
        self.clean()
        kwargs.setdefault("using", "platform_admin")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        if not is_platform_admin_db_context():
            raise PermissionError(
                "PlatformUserPermission deletes require platform_admin_db_context()."
            )
        kwargs.setdefault("using", "platform_admin")
        return super().delete(*args, **kwargs)

    def clean(self) -> None:
        super().clean()
        cached_perm = _get_cached_permission(self)
        perm = cached_perm
        if perm is None and getattr(self, "permission_id", None) is not None:
            perm = Permission.objects.filter(id=self.permission_id).first()
        if perm is not None and (
            not perm.is_platform_only
            or perm.module_namespace != PermissionNamespace.PLATFORM
        ):
            raise PermissionDenied(
                f"Only platform.* permissions can be granted on Control Plane "
                f"(got '{perm.code}')."
            )
