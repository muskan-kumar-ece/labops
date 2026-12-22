"""RBAC permission evaluation (Redis-cached by permission_version) & ScopeResolver."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from django.core.cache import cache
from django.db import transaction
from django.db.models import Model, Q, QuerySet
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from apps.accounts.models import User, UserStatus
from apps.core.exceptions import LabOpsAPIError, PermissionDeniedDomainError
from apps.core.middleware import (
    VerifiedRequestTenantContext,
    get_verified_request_context,
)
from apps.organizations.models import Membership, MembershipStatus, ScopeLevel
from apps.permissions.catalog import MANDATORY_MFA_ROLE_SLUGS
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    Permission,
    PermissionNamespace,
    PermissionOverrideEffect,
    PlatformUserPermission,
    Role,
)
from config.db_routers import platform_admin_db_context

logger = logging.getLogger("labops.rbac")

PERM_CACHE_TTL_SECONDS = 300


@dataclass(frozen=True, slots=True)
class EvaluatedRBAC:
    """Cached effective RBAC resolution for one membership version."""

    roles: tuple[str, ...]
    permissions: frozenset[str]
    requires_mfa: bool


def _cache_key(
    tenant_id: uuid.UUID, membership_id: uuid.UUID, permission_version: int
) -> str:
    return f"labops:v1:t:{tenant_id}:perm:m:{membership_id}:v{permission_version}"


def evaluate_membership_rbac(membership: Membership) -> EvaluatedRBAC:
    """Evaluate `(Union(Active Roles) U GRANT) - DENY` cached by version."""
    key = _cache_key(
        membership.tenant_id, membership.id, int(membership.permission_version)
    )
    try:
        cached = cache.get(key)
        if isinstance(cached, dict) and "permissions" in cached and "roles" in cached:
            roles_tuple = tuple(str(r) for r in cached["roles"])
            perms_set = frozenset(str(p) for p in cached["permissions"])
            return EvaluatedRBAC(
                roles=roles_tuple,
                permissions=perms_set,
                requires_mfa=bool(cached.get("requires_mfa", False)),
            )
    except Exception:
        logger.warning("Permission cache read failed for membership=%s", membership.id)

    assigned_role_ids = list(
        MembershipRole.objects.filter(
            tenant_id=membership.tenant_id,
            membership_id=membership.id,
        ).values_list("role_id", flat=True)
    )
    active_roles = list(
        Role.objects.filter(
            tenant_id=membership.tenant_id,
            id__in=assigned_role_ids,
            is_active=True,
        )
    )
    active_role_ids = [role.id for role in active_roles]
    role_slugs = tuple(sorted(role.slug for role in active_roles))
    requires_mfa = any(slug in MANDATORY_MFA_ROLE_SLUGS for slug in role_slugs)

    effective: set[str] = set()
    if active_role_ids:
        from apps.permissions.models import RolePermission

        role_perm_codes = RolePermission.objects.filter(
            tenant_id=membership.tenant_id,
            role_id__in=active_role_ids,
            permission__is_platform_only=False,
        ).values_list("permission__code", flat=True)
        effective.update(str(code) for code in role_perm_codes)

    overrides = list(
        MembershipPermission.objects.filter(
            tenant_id=membership.tenant_id,
            membership_id=membership.id,
            permission__is_platform_only=False,
        ).select_related("permission")
    )
    grants = {
        ov.permission.code
        for ov in overrides
        if ov.effect == PermissionOverrideEffect.GRANT
    }
    denies = {
        ov.permission.code
        for ov in overrides
        if ov.effect == PermissionOverrideEffect.DENY
    }
    effective.update(grants)
    effective.difference_update(denies)

    frozen_perms = frozenset(sorted(effective))
    try:
        cache.set(
            key,
            {
                "roles": list(role_slugs),
                "permissions": sorted(frozen_perms),
                "requires_mfa": requires_mfa,
            },
            timeout=PERM_CACHE_TTL_SECONDS,
        )
    except Exception:
        logger.warning("Permission cache write failed for membership=%s", membership.id)

    return EvaluatedRBAC(
        roles=role_slugs,
        permissions=frozen_perms,
        requires_mfa=requires_mfa,
    )


def invalidate_membership_permission_cache(membership_id: uuid.UUID) -> None:
    """Bump permission_version atomically so old Redis entries immediately miss."""
    from django.db.models import F

    Membership.objects.filter(id=membership_id).update(
        permission_version=F("permission_version") + 1
    )


class ScopeResolver:
    """Apply hierarchical institutional scope ceilings (`TENANT` -> `OWNED_ONLY`)."""

    def __init__(self, membership: Membership) -> None:
        self.membership = membership
        self.scope_level = membership.scope_level
        self.campus_ids: tuple[str, ...] = tuple(
            str(cid)
            for cid in (
                membership.scoped_campus_ids
                or (
                    [str(membership.primary_campus_id)]
                    if membership.primary_campus_id
                    else []
                )
            )
        )
        self.department_ids: tuple[str, ...] = tuple(
            str(did)
            for did in (
                membership.scoped_department_ids
                or (
                    [str(membership.primary_department_id)]
                    if membership.primary_department_id
                    else []
                )
            )
        )

    def filter_queryset(
        self,
        qs: QuerySet[Any],
        *,
        campus_field: str | None = "campus_id",
        department_field: str | None = "department_id",
        owner_fields: tuple[str, ...] = ("created_by_membership_id",),
    ) -> QuerySet[Any]:
        """Restrict queryset rows strictly inside caller's institutional scope."""
        if self.scope_level == ScopeLevel.TENANT:
            return qs
        if self.scope_level == ScopeLevel.CAMPUS:
            clean_campus_field = (
                campus_field.strip() if isinstance(campus_field, str) else ""
            )
            if not clean_campus_field or not self.campus_ids:
                return qs.none()
            return qs.filter(**{f"{clean_campus_field}__in": self.campus_ids})
        if self.scope_level == ScopeLevel.DEPARTMENT:
            clean_department_field = (
                department_field.strip() if isinstance(department_field, str) else ""
            )
            if not clean_department_field or not self.department_ids:
                return qs.none()
            return qs.filter(**{f"{clean_department_field}__in": self.department_ids})
        if self.scope_level == ScopeLevel.OWNED_ONLY:
            q_filter = Q()
            matched_any = False
            for field_name in owner_fields:
                clean_owner_field = (
                    field_name.strip() if isinstance(field_name, str) else ""
                )
                if not clean_owner_field:
                    continue
                matched_any = True
                q_filter |= Q(**{clean_owner_field: self.membership.id})
            return qs.filter(q_filter) if matched_any else qs.none()
        return qs.none()

    def allows_location(
        self,
        *,
        campus_id: uuid.UUID | str | None = None,
        department_id: uuid.UUID | str | None = None,
        owner_membership_id: uuid.UUID | str | None = None,
    ) -> bool:
        """Check whether a specific target entity/location lies inside scope."""
        if self.scope_level == ScopeLevel.TENANT:
            return True
        if self.scope_level == ScopeLevel.CAMPUS:
            return campus_id is not None and str(campus_id) in self.campus_ids
        if self.scope_level == ScopeLevel.DEPARTMENT:
            return (
                department_id is not None and str(department_id) in self.department_ids
            )
        return owner_membership_id is not None and str(owner_membership_id) == str(
            self.membership.id
        )

    def allows_object(
        self,
        obj: Model,
        *,
        campus_attr: str | None = "campus_id",
        department_attr: str | None = "department_id",
        owner_attrs: tuple[str, ...] = ("created_by_membership_id",),
    ) -> bool:
        matched_owner: uuid.UUID | str | None = None
        for attr in owner_attrs:
            cand = getattr(obj, attr, None)
            if cand is not None and str(cand) == str(self.membership.id):
                matched_owner = cand
                break
        if matched_owner is None and owner_attrs:
            for attr in owner_attrs:
                cand = getattr(obj, attr, None)
                if cand is not None:
                    matched_owner = cand
                    break
        return self.allows_location(
            campus_id=getattr(obj, campus_attr, None) if campus_attr else None,
            department_id=(
                getattr(obj, department_attr, None) if department_attr else None
            ),
            owner_membership_id=matched_owner,
        )


def _get_verified_ctx(request: Request) -> VerifiedRequestTenantContext | None:
    raw_req = getattr(request, "_request", request)
    return get_verified_request_context(raw_req)


def check_mfa_gate_for_context(
    ctx: VerifiedRequestTenantContext,
) -> EvaluatedRBAC | None:
    """Enforce mandatory MFA gate for privileged admins and MFA-enabled accounts."""
    membership = ctx.membership
    if membership is None or membership.status != MembershipStatus.ACTIVE:
        return None
    rbac = evaluate_membership_rbac(membership)
    must_verify_mfa = (
        rbac.requires_mfa
        or bool(getattr(ctx.user, "is_platform_admin", False))
        or bool(getattr(ctx.user, "mfa_enabled", False))
    )
    if must_verify_mfa and not ctx.mfa_verified:
        raise LabOpsAPIError(
            "Multi-factor authentication verification is required "
            "before accessing this workspace.",
            code="MFA_ENROLLMENT_REQUIRED",
            status_code=403,
            details={"mfa_enrollment_required": not bool(ctx.user.mfa_enabled)},
        )
    return rbac


class TenantWorkspaceMemberRequired(BasePermission):
    """Require active verified tenant membership + satisfied mandatory MFA gate."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        del view
        ctx = _get_verified_ctx(request)
        if ctx is None or ctx.user is None or not ctx.user.is_authenticated:
            return False
        if ctx.user.status != UserStatus.ACTIVE or ctx.membership is None:
            return False
        if ctx.membership.status != MembershipStatus.ACTIVE or ctx.tenant_id is None:
            return False
        rbac = check_mfa_gate_for_context(ctx)
        request.labops_rbac = rbac  # type: ignore[attr-defined]
        request.labops_membership = ctx.membership  # type: ignore[attr-defined]
        request.labops_scope = ScopeResolver(ctx.membership)  # type: ignore[attr-defined]
        return True


def require_tenant_permissions(
    *,
    read: tuple[str, ...] = (),
    write: tuple[str, ...] = (),
) -> type[BasePermission]:
    """Factory creating DRF permission class enforcing read/write RBAC & MFA."""

    class _DynamicTenantRBACPermission(TenantWorkspaceMemberRequired):
        def has_permission(self, request: Request, view: APIView) -> bool:
            if not super().has_permission(request, view):
                return False
            rbac: EvaluatedRBAC | None = getattr(request, "labops_rbac", None)
            if rbac is None:
                return False
            required = read if request.method in {"GET", "HEAD", "OPTIONS"} else write
            if not required:
                return True
            if any(perm in rbac.permissions for perm in required):
                return True
            raise PermissionDeniedDomainError(
                "You do not hold the required permission for this action."
            )

    return _DynamicTenantRBACPermission


class PlatformAdminMFARequired(BasePermission):
    """Isolate Control Plane exclusively to MFA-verified Platform Super Admins."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        del view
        ctx = _get_verified_ctx(request)
        if ctx is None or ctx.user is None or not ctx.user.is_authenticated:
            return False
        if ctx.user.status != UserStatus.ACTIVE or not bool(
            getattr(ctx.user, "is_platform_admin", False)
        ):
            raise PermissionDeniedDomainError(
                "Platform Super Admin privileges are required."
            )
        if not ctx.mfa_verified:
            raise LabOpsAPIError(
                "Platform Control Plane access requires verified TOTP MFA.",
                code="MFA_ENROLLMENT_REQUIRED",
                status_code=403,
                details={"mfa_enrollment_required": not bool(ctx.user.mfa_enabled)},
            )
        return True


def seed_platform_user_permissions(
    *,
    user_id: uuid.UUID,
    permission_codes: Iterable[str] | None = None,
    granted_by_user_id: uuid.UUID | None = None,
    reason: str = "Bootstrap platform admin operator",
) -> list[PlatformUserPermission]:
    """Assign explicit platform.* permissions (None seeds full canonical set)."""
    qs = Permission.objects.filter(
        is_platform_only=True,
        module_namespace=PermissionNamespace.PLATFORM,
    )
    if permission_codes is not None:
        requested = {
            str(code).strip() for code in permission_codes if str(code).strip()
        }
        if not requested:
            return []
        perms = list(qs.filter(code__in=requested))
        found_codes = {p.code for p in perms}
        missing = sorted(requested - found_codes)
        if missing:
            raise PermissionDeniedDomainError(
                f"Unknown or non-platform permissions: {', '.join(missing)}."
            )
    else:
        perms = list(qs)
        if not perms:
            return []

    created: list[PlatformUserPermission] = []
    with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
        for perm in perms:
            grant, _ = PlatformUserPermission.objects.get_or_create(
                user_id=user_id,
                permission=perm,
                defaults={
                    "granted_by_user_id": granted_by_user_id,
                    "reason": reason[:500],
                },
            )
            created.append(grant)
    return created


def evaluate_platform_rbac(user: Any) -> frozenset[str]:
    """Fail-closed evaluation of explicit platform.* Control Plane grants (C06)."""
    if user is None or getattr(user, "status", None) != UserStatus.ACTIVE:
        return frozenset()
    if not bool(getattr(user, "is_platform_admin", False)):
        return frozenset()
    uid = getattr(user, "id", None)
    if uid is None:
        return frozenset()
    with platform_admin_db_context():
        codes = PlatformUserPermission.objects.filter(
            user_id=uid,
            permission__is_platform_only=True,
            permission__module_namespace=PermissionNamespace.PLATFORM,
        ).values_list("permission__code", flat=True)
        return frozenset(str(code) for code in codes)


def assert_platform_permission(
    *, actor_user_id: uuid.UUID, permission_code: str
) -> None:
    """Service-layer fail-closed enforcement of granular platform.* privileges."""
    with platform_admin_db_context():
        actor = User.objects.using("platform_admin").filter(id=actor_user_id).first()
        if (
            actor is None
            or actor.status != UserStatus.ACTIVE
            or not bool(actor.is_platform_admin)
        ):
            raise PermissionDeniedDomainError(
                "Platform Control Plane privileges are required."
            )
        granted = evaluate_platform_rbac(actor)
    if permission_code not in granted:
        raise PermissionDeniedDomainError(
            f"Missing required platform permission '{permission_code}'."
        )


def require_platform_permissions(
    *,
    read: tuple[str, ...] = (),
    write: tuple[str, ...] = (),
    resolver: Callable[[Request], tuple[str, ...]] | None = None,
) -> type[BasePermission]:
    """Return DRF permission class enforcing MFA + granular platform.* RBAC."""

    class _DynamicPlatformRBACPermission(PlatformAdminMFARequired):
        def has_permission(self, request: Request, view: APIView) -> bool:
            if not super().has_permission(request, view):
                return False
            ctx = _get_verified_ctx(request)
            assert ctx is not None and ctx.user is not None
            granted = evaluate_platform_rbac(ctx.user)
            request.labops_platform_permissions = granted  # type: ignore[attr-defined]
            required = (
                resolver(request)
                if resolver is not None
                else (read if request.method in {"GET", "HEAD", "OPTIONS"} else write)
            )
            if not required:
                return bool(granted)
            if any(code in granted for code in required):
                return True
            raise PermissionDeniedDomainError(
                "You do not hold the required platform permission for this action."
            )

    return _DynamicPlatformRBACPermission


def get_assignable_permissions(*, include_proposed: bool | None = None) -> Any:
    """Return non-platform permissions eligible for tenant role assignment."""
    from django.conf import settings

    enable_proposed = (
        bool(getattr(settings, "LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS", False))
        if include_proposed is None
        else include_proposed
    )
    qs = Permission.objects.filter(is_platform_only=False).exclude(
        module_namespace="platform"
    )
    if not enable_proposed:
        from apps.permissions.catalog import PROPOSED_PERMISSIONS_GOV_015

        qs = qs.exclude(code__in=[p.code for p in PROPOSED_PERMISSIONS_GOV_015])
    return qs.order_by("module_namespace", "resource", "action")
