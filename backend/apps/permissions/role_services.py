"""Tenant RBAC seeding, custom role CRUD, membership role/override services."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.accounts.models import User, UserSession
from apps.audit.services import AuditService
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ValidationDomainError,
)
from apps.core.quotas import assert_entitlement_quota
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.organizations.models import (
    Campus,
    Department,
    Membership,
    MembershipStatus,
    ScopeLevel,
)
from apps.permissions.catalog import (
    CANONICAL_PERMISSIONS,
    DEFAULT_ROLE_DEFINITIONS,
    PROPOSED_PERMISSIONS_GOV_015,
)
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    Permission,
    PermissionOverrideEffect,
    Role,
    RolePermission,
    assert_not_platform_only_permission,
)
from apps.permissions.services import (
    assign_membership_permission_override,
    bulk_assign_permissions_to_role,
)

_SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{1,79}$")
_PROPOSED_GOV_015_CODES = frozenset(p.code for p in PROPOSED_PERMISSIONS_GOV_015)
_PROTECTED_ADMIN_ROLE_SLUGS = frozenset(
    {"institution_owner", "institution_admin", "university_admin"}
)
_SCOPE_RANK: dict[str, int] = {
    ScopeLevel.OWNED_ONLY: 1,
    ScopeLevel.DEPARTMENT: 2,
    ScopeLevel.CAMPUS: 3,
    ScopeLevel.TENANT: 4,
}

if TYPE_CHECKING:
    from apps.permissions.evaluator import ScopeResolver


def _is_caller_owner(caller_roles: frozenset[str] | set[str] | None) -> bool:
    return "institution_owner" in (caller_roles or ())


def _assert_scope_within_caller(
    *,
    target_scope: str,
    caller_scope: ScopeResolver | None,
    caller_roles: frozenset[str] | set[str] | None,
) -> None:
    if caller_scope is None or _is_caller_owner(caller_roles):
        return
    if _SCOPE_RANK.get(target_scope, 0) > _SCOPE_RANK.get(caller_scope.scope_level, 0):
        raise PermissionDeniedDomainError(
            f"Cannot assign scope '{target_scope}' broader than your own "
            f"scope ('{caller_scope.scope_level}')."
        )


def _assert_permissions_within_caller(
    *,
    permission_codes: list[str],
    caller_permissions: frozenset[str] | set[str] | None,
    caller_roles: frozenset[str] | set[str] | None,
) -> None:
    if caller_permissions is None or _is_caller_owner(caller_roles):
        return
    disallowed = [code for code in permission_codes if code not in caller_permissions]
    if disallowed:
        raise PermissionDeniedDomainError(
            f"Cannot assign permissions you do not hold: {', '.join(disallowed)}."
        )


def _parse_uuid_list(values: list[str], field_name: str) -> list[str]:
    parsed: list[str] = []
    for raw in values:
        try:
            parsed.append(str(coerce_uuid(raw)))
        except ValueError as exc:
            raise ValidationDomainError(
                f"Invalid UUID in {field_name}: '{raw}'."
            ) from exc
    return parsed


@dataclass(frozen=True, slots=True)
class SeededRolesResult:
    """Summary returned after seeding 15 tenant roles + inactive portal role."""

    roles_by_slug: dict[str, Role]
    owner_role: Role


def ensure_permissions_catalog_seeded(*, include_proposed: bool = False) -> int:
    """Idempotently ensure canonical global Permission rows exist."""
    specs = list(CANONICAL_PERMISSIONS)
    if include_proposed:
        specs.extend(PROPOSED_PERMISSIONS_GOV_015)

    created_or_updated = 0
    existing = {p.code: p for p in Permission.objects.all()}
    to_create: list[Permission] = []
    for spec in specs:
        if spec.code in existing:
            continue
        to_create.append(
            Permission(
                code=spec.code,
                module_namespace=spec.namespace,
                resource=spec.resource,
                action=spec.action,
                description=spec.description,
                is_platform_only=spec.is_platform_only,
            )
        )
    if to_create:
        Permission.objects.bulk_create(to_create, ignore_conflicts=True)
        created_or_updated = len(to_create)
    return created_or_updated


def seed_tenant_default_roles(tenant_id: uuid.UUID | str) -> SeededRolesResult:
    """Seed all 15 active predefined roles + inactive student_portal_user."""
    validated_tenant = coerce_uuid(tenant_id)
    bound = active_tenant_id()
    if bound != validated_tenant:
        raise TenantContextMissingError(
            "seed_tenant_default_roles() requires matching active tenant_context()."
        )

    ensure_permissions_catalog_seeded(include_proposed=False)
    perm_by_code = {
        p.code: p
        for p in Permission.objects.filter(is_platform_only=False).exclude(
            module_namespace="platform"
        )
    }

    roles_by_slug: dict[str, Role] = {}
    with transaction.atomic():
        for role_def in DEFAULT_ROLE_DEFINITIONS:
            role, created = Role.objects.get_or_create(
                tenant_id=validated_tenant,
                slug=role_def.slug,
                defaults={
                    "name": role_def.name,
                    "description": role_def.description,
                    "default_scope": role_def.default_scope,
                    "is_system_role": role_def.is_system_role,
                    "is_portal_role": role_def.is_portal_role,
                    "is_active": role_def.is_active,
                },
            )
            roles_by_slug[role_def.slug] = role
            if created and role_def.permission_codes:
                perms = [
                    perm_by_code[code]
                    for code in role_def.permission_codes
                    if code in perm_by_code
                ]
                if perms:
                    bulk_assign_permissions_to_role(
                        tenant_id=validated_tenant,
                        role=role,
                        permissions=perms,
                    )
    return SeededRolesResult(
        roles_by_slug=roles_by_slug,
        owner_role=roles_by_slug["institution_owner"],
    )


def _resolve_assignable_permissions(permission_codes: list[str]) -> list[Permission]:
    unique_codes = list(
        dict.fromkeys(code.strip() for code in permission_codes if code.strip())
    )
    include_proposed = bool(
        getattr(settings, "LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS", False)
    )
    if not include_proposed:
        blocked_proposed = [c for c in unique_codes if c in _PROPOSED_GOV_015_CODES]
        if blocked_proposed:
            raise PermissionDeniedDomainError(
                "Proposed GOV-015 permissions require Security Owner approval: "
                f"{', '.join(blocked_proposed)}."
            )
    perms = list(Permission.objects.filter(code__in=unique_codes))
    by_code = {p.code: p for p in perms}
    missing = [code for code in unique_codes if code not in by_code]
    if missing:
        raise ValidationDomainError(f"Unknown permission code(s): {', '.join(missing)}")
    ordered: list[Permission] = []
    for code in unique_codes:
        perm = by_code[code]
        assert_not_platform_only_permission(perm)
        ordered.append(perm)
    return ordered


def create_custom_role(
    *,
    tenant_id: uuid.UUID | str,
    name: str,
    slug: str,
    description: str = "",
    default_scope: str = ScopeLevel.DEPARTMENT,
    permission_codes: list[str],
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    caller_roles: frozenset[str] | set[str] | None = None,
    caller_permissions: frozenset[str] | set[str] | None = None,
    caller_scope: ScopeResolver | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Role:
    """Create a custom tenant role and bind non-platform permissions cleanly."""
    clean_name = name.strip()
    if not clean_name:
        raise ValidationDomainError("Role name cannot be blank.")
    clean_slug = slug.strip().lower()
    if not _SLUG_PATTERN.match(clean_slug):
        raise ValidationDomainError(
            "Role slug must be lowercase alphanumeric/underscore/hyphen (2..80 chars)."
        )
    if default_scope not in ScopeLevel.values:
        raise ValidationDomainError(f"Unsupported default_scope '{default_scope}'.")
    _assert_scope_within_caller(
        target_scope=default_scope,
        caller_scope=caller_scope,
        caller_roles=caller_roles,
    )
    if Role.objects.filter(tenant_id=tenant_id, slug=clean_slug).exists():
        raise LabOpsAPIError(
            f"A role with slug '{clean_slug}' already exists.",
            code="DUPLICATE_RESOURCE",
            status_code=409,
        )
    perms = _resolve_assignable_permissions(permission_codes)
    _assert_permissions_within_caller(
        permission_codes=[p.code for p in perms],
        caller_permissions=caller_permissions,
        caller_roles=caller_roles,
    )
    with transaction.atomic():
        role = cast(
            Role,
            Role.objects.create(
                tenant_id=tenant_id,
                name=clean_name,
                slug=clean_slug,
                description=description.strip(),
                default_scope=default_scope,
                is_system_role=False,
                is_portal_role=False,
                is_active=True,
            ),
        )
        if perms:
            bulk_assign_permissions_to_role(
                tenant_id=tenant_id, role=role, permissions=perms
            )
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="rbac.role_created",
            resource_type="role",
            resource_id=role.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"slug": role.slug, "permission_codes": [p.code for p in perms]},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return role


def update_custom_or_system_role(
    *,
    tenant_id: uuid.UUID | str,
    role: Role,
    name: str | None = None,
    description: str | None = None,
    default_scope: str | None = None,
    is_active: bool | None = None,
    permission_codes: list[str] | None = None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    caller_roles: frozenset[str] | set[str] | None = None,
    caller_permissions: frozenset[str] | set[str] | None = None,
    caller_scope: ScopeResolver | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Role:
    """Update role metadata/permissions and bump permission_version."""
    if role.is_portal_role:
        raise LabOpsAPIError(
            "Predefined portal roles cannot be modified.",
            code="CONFLICT",
            status_code=409,
        )
    non_owner_caller = caller_roles is not None and not _is_caller_owner(caller_roles)
    if non_owner_caller and role.slug in _PROTECTED_ADMIN_ROLE_SLUGS:
        raise PermissionDeniedDomainError(
            f"Only an Institution Owner may modify the '{role.slug}' role."
        )
    if role.is_system_role and is_active is False and role.slug == "institution_owner":
        raise LabOpsAPIError(
            "The predefined institution_owner role cannot be deactivated.",
            code="CONFLICT",
            status_code=409,
        )
    if non_owner_caller and role.is_system_role and is_active is False:
        raise PermissionDeniedDomainError(
            "Only an Institution Owner may deactivate predefined system roles."
        )
    _assert_scope_within_caller(
        target_scope=role.default_scope,
        caller_scope=caller_scope,
        caller_roles=caller_roles,
    )
    if non_owner_caller and caller_permissions is not None:
        existing_role_perms = list(
            RolePermission.objects.filter(
                tenant_id=tenant_id, role_id=role.id
            ).values_list("permission__code", flat=True)
        )
        _assert_permissions_within_caller(
            permission_codes=existing_role_perms,
            caller_permissions=caller_permissions,
            caller_roles=caller_roles,
        )
    if default_scope is not None:
        if default_scope not in ScopeLevel.values:
            raise ValidationDomainError(f"Unsupported default_scope '{default_scope}'.")
        _assert_scope_within_caller(
            target_scope=default_scope,
            caller_scope=caller_scope,
            caller_roles=caller_roles,
        )
    perms: list[Permission] | None = None
    if permission_codes is not None:
        perms = _resolve_assignable_permissions(permission_codes)
        _assert_permissions_within_caller(
            permission_codes=[p.code for p in perms],
            caller_permissions=caller_permissions,
            caller_roles=caller_roles,
        )

    with transaction.atomic():
        if name is not None:
            clean_name = name.strip()
            if not clean_name:
                raise ValidationDomainError("Role name cannot be blank.")
            role.name = clean_name
        if description is not None:
            role.description = description.strip()
        if default_scope is not None:
            role.default_scope = default_scope
        if is_active is not None:
            role.is_active = bool(is_active)
        role.save()

        assigned_codes: list[str] | None = None
        if perms is not None:
            RolePermission.objects.filter(tenant_id=tenant_id, role_id=role.id).delete()
            if perms:
                bulk_assign_permissions_to_role(
                    tenant_id=tenant_id, role=role, permissions=perms
                )
            assigned_codes = [p.code for p in perms]

        affected_member_ids = list(
            MembershipRole.objects.filter(
                tenant_id=tenant_id, role_id=role.id
            ).values_list("membership_id", flat=True)
        )
        if affected_member_ids:
            Membership.objects.filter(
                tenant_id=tenant_id, id__in=affected_member_ids
            ).update(permission_version=F("permission_version") + 1)

        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="rbac.role_updated",
            resource_type="role",
            resource_id=role.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"slug": role.slug, "permission_codes": assigned_codes},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return role


def delete_custom_role(
    *,
    tenant_id: uuid.UUID | str,
    role: Role,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    caller_roles: frozenset[str] | set[str] | None = None,
    caller_permissions: frozenset[str] | set[str] | None = None,
    caller_scope: ScopeResolver | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> None:
    """Delete a custom role only when unused, non-system, and within caller scope."""
    if role.is_system_role or role.is_portal_role:
        raise LabOpsAPIError(
            "Predefined system roles cannot be deleted.",
            code="CONFLICT",
            status_code=409,
        )
    _assert_scope_within_caller(
        target_scope=role.default_scope,
        caller_scope=caller_scope,
        caller_roles=caller_roles,
    )
    non_owner_caller = caller_roles is not None and not _is_caller_owner(caller_roles)
    if non_owner_caller and caller_permissions is not None:
        existing_role_perms = list(
            RolePermission.objects.filter(
                tenant_id=tenant_id, role_id=role.id
            ).values_list("permission__code", flat=True)
        )
        _assert_permissions_within_caller(
            permission_codes=existing_role_perms,
            caller_permissions=caller_permissions,
            caller_roles=caller_roles,
        )
    in_use = MembershipRole.objects.filter(
        tenant_id=tenant_id, role_id=role.id
    ).exists()
    if in_use:
        raise LabOpsAPIError(
            "Cannot delete a role currently assigned to institutional memberships.",
            code="CONFLICT",
            status_code=409,
        )
    with transaction.atomic():
        role_id = role.id
        slug = role.slug
        RolePermission.objects.filter(tenant_id=tenant_id, role_id=role_id).delete()
        role.delete()
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="rbac.role_deleted",
            resource_type="role",
            resource_id=role_id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"slug": slug},
            ip_address=ip_address,
            user_agent=user_agent,
        )


def _count_other_active_owners(
    tenant_id: uuid.UUID | str, membership_id: uuid.UUID
) -> int:
    owner_role = Role.objects.filter(
        tenant_id=tenant_id, slug="institution_owner", is_active=True
    ).first()
    if owner_role is None:
        return 0
    owner_member_ids = list(
        MembershipRole.objects.filter(tenant_id=tenant_id, role_id=owner_role.id)
        .exclude(membership_id=membership_id)
        .values_list("membership_id", flat=True)
    )
    if not owner_member_ids:
        return 0
    return (
        Membership.objects.select_for_update()
        .filter(
            tenant_id=tenant_id,
            id__in=owner_member_ids,
            status=MembershipStatus.ACTIVE,
        )
        .count()
    )


def update_membership_access(
    *,
    tenant_id: uuid.UUID | str,
    membership: Membership,
    status_value: str | None = None,
    scope_level: str | None = None,
    scoped_campus_ids: list[str] | None = None,
    scoped_department_ids: list[str] | None = None,
    role_ids: list[uuid.UUID] | None = None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    caller_roles: frozenset[str] | set[str] | None = None,
    caller_permissions: frozenset[str] | set[str] | None = None,
    caller_scope: ScopeResolver | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Membership:
    """Update membership status/scope/roles; protect sole owner & revoke sessions."""
    non_owner_caller = caller_roles is not None and not _is_caller_owner(caller_roles)
    if (
        non_owner_caller
        and actor_membership_id is not None
        and membership.id == actor_membership_id
    ):
        raise PermissionDeniedDomainError(
            "Only an Institution Owner may modify their own access or status."
        )
    _assert_scope_within_caller(
        target_scope=membership.scope_level,
        caller_scope=caller_scope,
        caller_roles=caller_roles,
    )

    parsed_campuses = (
        _parse_uuid_list(scoped_campus_ids, "scoped_campus_ids")
        if scoped_campus_ids is not None
        else None
    )
    parsed_departments = (
        _parse_uuid_list(scoped_department_ids, "scoped_department_ids")
        if scoped_department_ids is not None
        else None
    )
    if parsed_campuses:
        existing_campuses = {
            str(cid)
            for cid in Campus.objects.filter(
                tenant_id=tenant_id, id__in=parsed_campuses
            ).values_list("id", flat=True)
        }
        missing_campuses = [
            cid for cid in parsed_campuses if cid not in existing_campuses
        ]
        if missing_campuses:
            raise ValidationDomainError(
                "One or more scoped_campus_ids were not found in this institution."
            )
    dept_campus_map: dict[str, str] = {}
    if parsed_departments:
        dept_rows = list(
            Department.objects.filter(
                tenant_id=tenant_id, id__in=parsed_departments
            ).values_list("id", "campus_id")
        )
        dept_campus_map = {str(did): str(cid) for did, cid in dept_rows}
        missing_depts = [
            did for did in parsed_departments if did not in dept_campus_map
        ]
        if missing_depts:
            raise ValidationDomainError(
                "One or more scoped_department_ids were not found in this institution."
            )

    if status_value is not None and status_value not in MembershipStatus.values:
        raise ValidationDomainError(f"Invalid membership status '{status_value}'.")
    if scope_level is not None:
        if scope_level not in ScopeLevel.values:
            raise ValidationDomainError(f"Invalid scope_level '{scope_level}'.")
        _assert_scope_within_caller(
            target_scope=scope_level,
            caller_scope=caller_scope,
            caller_roles=caller_roles,
        )
    if (
        caller_scope is not None
        and non_owner_caller
        and caller_scope.scope_level != ScopeLevel.TENANT
    ):
        if parsed_campuses is not None and not set(parsed_campuses).issubset(
            caller_scope.campus_ids
        ):
            raise PermissionDeniedDomainError(
                "Cannot assign campuses outside your institutional scope."
            )
        if parsed_departments is not None:
            if caller_scope.scope_level == ScopeLevel.CAMPUS:
                foreign_depts = [
                    did
                    for did in parsed_departments
                    if dept_campus_map.get(did) not in caller_scope.campus_ids
                ]
                if foreign_depts:
                    raise PermissionDeniedDomainError(
                        "Cannot assign departments belonging to external campuses."
                    )
            elif caller_scope.scope_level in {
                ScopeLevel.DEPARTMENT,
                ScopeLevel.OWNED_ONLY,
            } and not set(parsed_departments).issubset(caller_scope.department_ids):
                raise PermissionDeniedDomainError(
                    "Cannot assign departments outside your institutional scope."
                )

    valid_roles: list[Role] | None = None
    if role_ids is not None:
        effective_status = status_value or membership.status
        valid_roles = list(
            Role.objects.filter(
                tenant_id=tenant_id,
                id__in=role_ids,
                is_active=True,
                is_portal_role=False,
            )
        )
        if len(valid_roles) != len(set(role_ids)):
            raise ValidationDomainError("One or more role_ids are invalid or inactive.")
        if effective_status == MembershipStatus.ACTIVE and len(valid_roles) == 0:
            raise ValidationDomainError(
                "An active institutional membership must retain at least one role."
            )
        if non_owner_caller:
            if any(r.slug == "institution_owner" for r in valid_roles):
                raise PermissionDeniedDomainError(
                    "Only an Institution Owner may assign the institution_owner role."
                )
            for assigned_role in valid_roles:
                _assert_scope_within_caller(
                    target_scope=assigned_role.default_scope,
                    caller_scope=caller_scope,
                    caller_roles=caller_roles,
                )
            if caller_permissions is not None and valid_roles:
                role_perm_codes = set(
                    RolePermission.objects.filter(
                        tenant_id=tenant_id, role_id__in=[r.id for r in valid_roles]
                    ).values_list("permission__code", flat=True)
                )
                exceeded = sorted(role_perm_codes - set(caller_permissions))
                if exceeded:
                    raise PermissionDeniedDomainError(
                        "Cannot assign roles containing permissions you do not hold: "
                        f"{', '.join(exceeded)}."
                    )

    with transaction.atomic():
        locked_target = (
            Membership.objects.filter(tenant_id=tenant_id, id=membership.id)
            .select_for_update()
            .first()
        )
        if locked_target is not None:
            membership = locked_target
        owner_role = Role.objects.filter(
            tenant_id=tenant_id, slug="institution_owner"
        ).first()
        currently_holds_owner = (
            owner_role is not None
            and MembershipRole.objects.filter(
                tenant_id=tenant_id, membership_id=membership.id, role_id=owner_role.id
            ).exists()
        )
        if non_owner_caller and currently_holds_owner:
            raise PermissionDeniedDomainError(
                "Only an Institution Owner may modify an Institution Owner membership."
            )
        target_role_slugs = _membership_role_slugs(tenant_id, membership.id)
        if non_owner_caller and (target_role_slugs & _PROTECTED_ADMIN_ROLE_SLUGS):
            raise PermissionDeniedDomainError(
                "Only an Institution Owner may modify an Administrator membership."
            )

        if currently_holds_owner:
            removing_owner = role_ids is not None and (
                owner_role is None or owner_role.id not in role_ids
            )
            deactivating_owner = (
                status_value is not None and status_value != MembershipStatus.ACTIVE
            )
            if (removing_owner or deactivating_owner) and _count_other_active_owners(
                tenant_id, membership.id
            ) == 0:
                raise LabOpsAPIError(
                    "Institution must retain at least one active Institution Owner.",
                    code="CONFLICT",
                    status_code=409,
                )

        if status_value is not None:
            prev_counted = membership.status in {
                MembershipStatus.ACTIVE,
                MembershipStatus.INVITED,
            } and bool(membership.counts_toward_seat_limit)
            next_counted = status_value in {
                MembershipStatus.ACTIVE,
                MembershipStatus.INVITED,
            } and bool(membership.counts_toward_seat_limit)
            if not prev_counted and next_counted:
                assert_entitlement_quota(
                    tenant_id=coerce_uuid(tenant_id),
                    entitlement_key="max_staff_users",
                    requested_delta=1,
                    lock_for_update=True,
                )
            membership.status = status_value
        if scope_level is not None:
            membership.scope_level = scope_level
        if parsed_campuses is not None:
            membership.scoped_campus_ids = parsed_campuses
        if parsed_departments is not None:
            membership.scoped_department_ids = parsed_departments

        if valid_roles is not None:
            MembershipRole.objects.filter(
                tenant_id=tenant_id, membership_id=membership.id
            ).delete()
            MembershipRole.objects.bulk_create(
                [
                    MembershipRole(
                        tenant_id=tenant_id,
                        membership_id=membership.id,
                        role_id=r.id,
                        assigned_by_membership_id=actor_membership_id,
                    )
                    for r in valid_roles
                ]
            )

        membership.permission_version = int(membership.permission_version) + 1
        membership.save(
            update_fields=[
                "status",
                "scope_level",
                "scoped_campus_ids",
                "scoped_department_ids",
                "updated_at",
            ]
        )
        Membership.objects.filter(tenant_id=tenant_id, id=membership.id).update(
            permission_version=F("permission_version") + 1
        )

        # Immediately revoke active sessions if membership leaves ACTIVE status
        if membership.status in {
            MembershipStatus.SUSPENDED,
            MembershipStatus.REVOKED,
            MembershipStatus.INVITED,
        }:
            UserSession.objects.filter(
                user_id=cast(User, membership.user).id,
                active_tenant_id=membership.tenant_id,
                revoked_at__isnull=True,
            ).update(
                revoked_at=timezone.now(),
                revoked_reason=f"MEMBERSHIP_{membership.status}",
            )

        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="rbac.membership_updated",
            resource_type="membership",
            resource_id=membership.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "status": membership.status,
                "scope_level": membership.scope_level,
                "permission_version": membership.permission_version,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return membership


def _membership_role_slugs(
    tenant_id: uuid.UUID | str, membership_id: uuid.UUID
) -> set[str]:
    role_ids = list(
        MembershipRole.objects.filter(
            tenant_id=tenant_id, membership_id=membership_id
        ).values_list("role_id", flat=True)
    )
    if not role_ids:
        return set()
    return set(
        Role.objects.filter(tenant_id=tenant_id, id__in=role_ids).values_list(
            "slug", flat=True
        )
    )


def replace_membership_overrides(
    *,
    tenant_id: uuid.UUID | str,
    membership: Membership,
    overrides: list[dict[str, str]],
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    caller_roles: frozenset[str] | set[str] | None = None,
    caller_permissions: frozenset[str] | set[str] | None = None,
    caller_scope: ScopeResolver | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> list[MembershipPermission]:
    """Replace per-membership GRANT/DENY overrides atomically and bump version."""
    non_owner_caller = caller_roles is not None and not _is_caller_owner(caller_roles)
    _assert_scope_within_caller(
        target_scope=membership.scope_level,
        caller_scope=caller_scope,
        caller_roles=caller_roles,
    )
    if (
        non_owner_caller
        and actor_membership_id is not None
        and membership.id == actor_membership_id
    ):
        raise PermissionDeniedDomainError(
            "Only an Institution Owner may modify their own permission overrides."
        )
    if non_owner_caller and (
        _membership_role_slugs(tenant_id, membership.id) & _PROTECTED_ADMIN_ROLE_SLUGS
    ):
        raise PermissionDeniedDomainError(
            "Only an Institution Owner may modify an Administrator's "
            "permission overrides."
        )

    codes = [item["permission_code"].strip() for item in overrides]
    include_proposed = bool(
        getattr(settings, "LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS", False)
    )
    if not include_proposed:
        blocked = [code for code in codes if code in _PROPOSED_GOV_015_CODES]
        if blocked:
            raise PermissionDeniedDomainError(
                "Proposed GOV-015 permissions require Security Owner approval: "
                f"{', '.join(blocked)}."
            )
    perms = {p.code: p for p in Permission.objects.filter(code__in=codes)}
    missing = [code for code in codes if code not in perms]
    if missing:
        raise ValidationDomainError(f"Unknown permission code(s): {', '.join(missing)}")

    seen_precheck: set[str] = set()
    validated_items: list[tuple[str, str, str]] = []
    for item in overrides:
        code = item["permission_code"].strip()
        if code in seen_precheck:
            continue
        seen_precheck.add(code)
        perm = perms[code]
        if perm.is_platform_only or perm.module_namespace == "platform":
            raise PermissionDeniedDomainError(
                f"Platform-only permission '{perm.code}' cannot be tenant-assigned."
            )
        effect = item["effect"].strip().upper()
        if effect not in PermissionOverrideEffect.values:
            raise ValidationDomainError(f"Invalid override effect '{effect}'.")
        if (
            non_owner_caller
            and caller_permissions is not None
            and effect == PermissionOverrideEffect.GRANT
            and code not in caller_permissions
        ):
            raise PermissionDeniedDomainError(
                f"Cannot grant permission override '{code}' that you do not hold."
            )
        validated_items.append((code, effect, item.get("reason", "")))

    with transaction.atomic():
        locked_target = (
            Membership.objects.filter(tenant_id=tenant_id, id=membership.id)
            .select_for_update()
            .first()
        )
        if locked_target is not None:
            membership = locked_target
        if non_owner_caller and (
            _membership_role_slugs(tenant_id, membership.id)
            & _PROTECTED_ADMIN_ROLE_SLUGS
        ):
            raise PermissionDeniedDomainError(
                "Only an Institution Owner may modify an Administrator's "
                "permission overrides."
            )
        if non_owner_caller and caller_permissions is not None:
            existing_deny_codes = {
                str(code)
                for code in MembershipPermission.objects.filter(
                    tenant_id=tenant_id,
                    membership_id=membership.id,
                    effect=PermissionOverrideEffect.DENY,
                ).values_list("permission__code", flat=True)
            }
            next_deny_codes = {
                code
                for code, effect, _reason in validated_items
                if effect == PermissionOverrideEffect.DENY
            }
            removed_deny_codes = sorted(
                (existing_deny_codes - next_deny_codes) - set(caller_permissions)
            )
            if removed_deny_codes:
                raise PermissionDeniedDomainError(
                    "Cannot remove DENY overrides for permissions you do not hold: "
                    f"{', '.join(removed_deny_codes)}."
                )

        MembershipPermission.objects.filter(
            tenant_id=tenant_id, membership_id=membership.id
        ).delete()
        created: list[MembershipPermission] = []
        for code, effect, reason_text in validated_items:
            created.append(
                assign_membership_permission_override(
                    tenant_id=tenant_id,
                    membership=membership,
                    permission=perms[code],
                    effect=effect,
                    reason=reason_text,
                    granted_by_membership_id=actor_membership_id,
                )
            )
        membership.permission_version = int(membership.permission_version) + 1
        Membership.objects.filter(tenant_id=tenant_id, id=membership.id).update(
            permission_version=F("permission_version") + 1,
            updated_at=timezone.now(),
        )

        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="rbac.overrides_updated",
            resource_type="membership",
            resource_id=membership.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "overrides": [
                    {"code": c.permission.code, "effect": c.effect} for c in created
                ],
                "permission_version": membership.permission_version,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return created
