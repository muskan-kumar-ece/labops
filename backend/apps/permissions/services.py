"""Tenant RBAC assignment services enforcing tenant isolation & H-04 guards."""

from __future__ import annotations

import uuid

from django.core.exceptions import PermissionDenied, ValidationError

from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.organizations.models import Membership
from apps.permissions.models import (
    MembershipPermission,
    Permission,
    PermissionOverrideEffect,
    Role,
    RolePermission,
    assert_not_platform_only_permission,
)


def _require_matching_tenant_context(tenant_id: uuid.UUID | str) -> uuid.UUID:
    validated = coerce_uuid(tenant_id)
    bound = active_tenant_id()
    if bound is None:
        raise TenantContextMissingError(
            "RBAC permission assignment requires active tenant_context()."
        )
    if bound != validated:
        raise TenantContextMissingError(
            "RBAC assignment tenant_id conflicts with active tenant_context()."
        )
    return validated


def assign_permission_to_role(
    *,
    tenant_id: uuid.UUID | str,
    role: Role,
    permission: Permission,
) -> RolePermission:
    """Bind a non-platform permission onto a tenant-owned role."""
    validated_tenant = _require_matching_tenant_context(tenant_id)
    if role.tenant_id != validated_tenant:
        raise PermissionDenied("Target role does not belong to active tenant.")
    assert_not_platform_only_permission(permission)
    mapping = RolePermission(
        tenant_id=validated_tenant,
        role_id=role.id,
        permission=permission,
    )
    mapping.save()
    return mapping


def bulk_assign_permissions_to_role(
    *,
    tenant_id: uuid.UUID | str,
    role: Role,
    permissions: list[Permission],
) -> list[RolePermission]:
    """Bulk-bind non-platform permissions cleanly without bypassing H-04 checks."""
    validated_tenant = _require_matching_tenant_context(tenant_id)
    if role.tenant_id != validated_tenant:
        raise PermissionDenied("Target role does not belong to active tenant.")
    for perm in permissions:
        assert_not_platform_only_permission(perm)
    mappings = [
        RolePermission(
            tenant_id=validated_tenant,
            role_id=role.id,
            permission=perm,
        )
        for perm in permissions
    ]
    return list(RolePermission.objects.bulk_create(mappings))


def assign_membership_permission_override(
    *,
    tenant_id: uuid.UUID | str,
    membership: Membership,
    permission: Permission,
    effect: str,
    reason: str = "",
    granted_by_membership_id: uuid.UUID | None = None,
) -> MembershipPermission:
    """Create a GRANT/DENY override while prohibiting platform.* permissions."""
    validated_tenant = _require_matching_tenant_context(tenant_id)
    if membership.tenant_id != validated_tenant:
        raise PermissionDenied("Target membership does not belong to active tenant.")
    if effect not in PermissionOverrideEffect.values:
        raise ValidationError(f"Unsupported permission override effect: {effect}")
    assert_not_platform_only_permission(permission)
    override = MembershipPermission(
        tenant_id=validated_tenant,
        membership_id=membership.id,
        permission=permission,
        effect=effect,
        reason=reason[:255],
        granted_by_membership_id=granted_by_membership_id,
    )
    override.save()
    return override
