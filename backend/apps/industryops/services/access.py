"""Shared IndustryOps tenant, concurrency, RBAC, scope & hygiene contracts."""

from __future__ import annotations

import uuid
from collections.abc import Set as AbstractSet
from datetime import datetime
from typing import Any, Final, cast

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import models
from django.db.models import Q, QuerySet, Subquery

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    SubscriptionExpiredError,
    ValidationDomainError,
)
from apps.core.quotas import resolve_subscription_state
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.industryops.models import Company, MouAgreement
from apps.organizations.models import (
    Campus,
    Department,
    Membership,
    MembershipStatus,
    ScopeLevel,
)
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    PermissionOverrideEffect,
    Role,
    RolePermission,
)

COMPANY_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.companies.view",
    "industryops.companies.manage",
)
COMPANY_WRITE_PERMISSIONS: Final[tuple[str, ...]] = ("industryops.companies.manage",)
COMPANY_DOCUMENT_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.companies.view",
    "industryops.companies.manage",
    "industryops.mous.manage",
    "industryops.sponsored_projects.manage",
)
COMPANY_DOCUMENT_WRITE_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.companies.manage",
    "industryops.mous.manage",
    "industryops.sponsored_projects.manage",
)
MOU_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.mous.manage",
    "industryops.companies.view",
)
MOU_WRITE_PERMISSIONS: Final[tuple[str, ...]] = ("industryops.mous.manage",)
MOU_DOCUMENT_MANAGE_PERMISSIONS: Final[tuple[str, ...]] = ("industryops.mous.manage",)

__all__ = [
    "COMPANY_DOCUMENT_VIEW_PERMISSIONS",
    "COMPANY_DOCUMENT_WRITE_PERMISSIONS",
    "COMPANY_VIEW_PERMISSIONS",
    "COMPANY_WRITE_PERMISSIONS",
    "MOU_DOCUMENT_MANAGE_PERMISSIONS",
    "MOU_VIEW_PERMISSIONS",
    "MOU_WRITE_PERMISSIONS",
    "assert_company_in_scope",
    "assert_expected_updated_at",
    "assert_has_any_permission",
    "assert_mou_in_scope",
    "build_member_scope_filter",
    "company_allowed_in_scope",
    "filter_companies_by_scope",
    "filter_members_owned_scope_placement",
    "filter_mous_by_scope",
    "get_company_for_scope",
    "get_mou_for_scope",
    "mask_contact_audit_changes",
    "mou_allowed_in_scope",
    "require_active_membership",
    "require_matching_tenant",
    "require_writable_subscription",
    "resolve_and_validate_mou_hierarchy",
    "resolve_and_validate_owner_membership",
    "resolve_industryops_members_with_any_permission",
    "run_model_clean",
]


def require_matching_tenant(tenant_id: uuid.UUID | str) -> uuid.UUID:
    """Fail-closed guard requiring active tenant_context matching `tenant_id`."""
    expected = coerce_uuid(tenant_id)
    current = active_tenant_id()
    if current is None:
        raise TenantContextMissingError(
            "IndustryOps operations require an active tenant_context()."
        )
    if current != expected:
        raise TenantContextMissingError(
            "Active tenant_context() does not match target IndustryOps tenant_id."
        )
    return expected


def assert_has_any_permission(
    caller_permissions: AbstractSet[str] | None,
    required: tuple[str, ...],
    *,
    detail: str,
    trusted_internal: bool = False,
) -> None:
    """Require at least one canonical permission code unless explicitly trusted."""
    if trusted_internal:
        return
    if caller_permissions is None or not any(
        code in caller_permissions for code in required
    ):
        raise PermissionDeniedDomainError(detail)


def require_writable_subscription(*, tenant_id: uuid.UUID) -> None:
    """Block IndustryOps mutations during grace period or expired restriction."""
    validated_tenant = require_matching_tenant(tenant_id)
    state = resolve_subscription_state(tenant_id=validated_tenant)
    if state is not None and state.is_write_restricted:
        raise SubscriptionExpiredError(
            "Your institution's operational write access is disabled "
            "under grace or expiry."
        )


def require_active_membership(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    field_label: str = "Membership",
) -> Membership:
    """Verify target membership exists in the same tenant, is ACTIVE, & user ACTIVE."""
    validated_tenant = require_matching_tenant(tenant_id)
    member_uuid = coerce_uuid(membership_id)
    member = (
        Membership.objects.select_related("user")
        .filter(tenant_id=validated_tenant, id=member_uuid)
        .first()
    )
    if member is None:
        raise ValidationDomainError(
            f"{field_label} does not belong to this institution."
        )
    if member.status != MembershipStatus.ACTIVE:
        raise ValidationDomainError(f"{field_label} membership is not active.")
    if member.user.status != UserStatus.ACTIVE:
        raise ValidationDomainError(f"{field_label} user account is not active.")
    return cast(Membership, member)


def assert_expected_updated_at(
    *,
    actual: datetime,
    expected: datetime | None,
    resource_label: str = "Record",
) -> None:
    """Reject stale concurrent mutations with HTTP 409 Conflict."""
    if expected is not None and actual != expected:
        raise LabOpsAPIError(
            f"{resource_label} was modified concurrently; refresh and retry.",
            code="CONFLICT",
            status_code=409,
        )


def _membership_in_scope(*, member: Membership | None, scope: ScopeResolver) -> bool:
    """Check whether a membership falls within caller's ScopeResolver boundaries."""
    if scope.scope_level == ScopeLevel.TENANT:
        return True
    if member is None:
        return False
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        return str(member.id) == str(scope.membership.id)
    if scope.scope_level == ScopeLevel.CAMPUS:
        if not scope.campus_ids:
            return False
        return (
            member.primary_campus_id is not None
            and str(member.primary_campus_id) in scope.campus_ids
        )
    if scope.scope_level == ScopeLevel.DEPARTMENT:
        if not scope.department_ids:
            return False
        return (
            member.primary_department_id is not None
            and str(member.primary_department_id) in scope.department_ids
        )
    return False


def filter_members_owned_scope_placement(
    qs: QuerySet[Membership], *, scope: ScopeResolver
) -> QuerySet[Membership]:
    """Fail-closed campus/department placement filter when scope is OWNED_ONLY."""
    if scope.campus_ids:
        qs = qs.filter(primary_campus_id__in=scope.campus_ids)
    if scope.department_ids:
        qs = qs.filter(primary_department_id__in=scope.department_ids)
    return qs


def filter_companies_by_scope(
    *,
    tenant_id: uuid.UUID,
    queryset: QuerySet[Company],
    scope: ScopeResolver | None,
    trusted_internal: bool = False,
) -> QuerySet[Company]:
    """Apply indirect fail-closed ScopeResolver filtering to partner companies.

    Companies have no campus_id or department_id columns (DD §6.1). Under
    `TENANT`, all tenant companies are visible. Under `OWNED_ONLY`, only
    `owner_membership_id == caller_membership_id` is visible. Under `CAMPUS` or
    `DEPARTMENT`, visibility resolves via `owner_membership_id -> Membership`
    campus/department placement and excludes unscoped `NULL`-owner records
    fail-closed (M6_0_PHASE_6_READINESS_AUDIT.md §5).
    """
    validated_tenant = require_matching_tenant(tenant_id)
    if trusted_internal:
        return queryset
    if scope is None:
        raise PermissionDeniedDomainError(
            "Institutional workspace scope is required for accessing partner companies."
        )
    if scope.scope_level == ScopeLevel.TENANT:
        return queryset
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        return queryset.filter(owner_membership_id=scope.membership.id)
    if scope.scope_level == ScopeLevel.CAMPUS:
        if not scope.campus_ids:
            return queryset.none()
        scoped_member_ids = Membership.objects.filter(
            tenant_id=validated_tenant,
            primary_campus_id__in=scope.campus_ids,
        ).values("id")
        return queryset.filter(owner_membership_id__in=Subquery(scoped_member_ids))
    if scope.scope_level == ScopeLevel.DEPARTMENT:
        if not scope.department_ids:
            return queryset.none()
        scoped_member_ids = Membership.objects.filter(
            tenant_id=validated_tenant,
            primary_department_id__in=scope.department_ids,
        ).values("id")
        return queryset.filter(owner_membership_id__in=Subquery(scoped_member_ids))
    return queryset.none()


def company_allowed_in_scope(
    *,
    tenant_id: uuid.UUID,
    company: Company,
    scope: ScopeResolver,
) -> bool:
    """Return True iff `company` lies within `scope`'s institutional boundary."""
    validated_tenant = require_matching_tenant(tenant_id)
    if scope.scope_level == ScopeLevel.TENANT:
        return True
    if company.owner_membership_id is None:
        return False
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        return str(company.owner_membership_id) == str(scope.membership.id)
    owner_member = Membership.objects.filter(
        tenant_id=validated_tenant, id=company.owner_membership_id
    ).first()
    return _membership_in_scope(member=owner_member, scope=scope)


def assert_company_in_scope(
    *,
    tenant_id: uuid.UUID,
    company: Company,
    scope: ScopeResolver | None,
    action_label: str,
    trusted_internal: bool = False,
) -> None:
    """Enforce fail-closed ScopeResolver access on a partner Company."""
    if trusted_internal:
        return
    if scope is None:
        raise PermissionDeniedDomainError(
            f"Institutional workspace scope is required for {action_label}."
        )
    if not company_allowed_in_scope(
        tenant_id=tenant_id,
        company=company,
        scope=scope,
    ):
        raise PermissionDeniedDomainError(
            f"{action_label} lies outside your institutional scope."
        )


def get_company_for_scope(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    scope: ScopeResolver | None,
    action_label: str = "Accessing this partner company",
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> Company:
    """Fetch tenant Company, optionally row-locked, enforcing institutional scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    if scope is None and not trusted_internal:
        raise PermissionDeniedDomainError(
            f"Institutional workspace scope is required for {action_label}."
        )
    qs = Company.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    company = qs.filter(id=coerce_uuid(company_id)).first()
    if company is None:
        raise ResourceNotFoundDomainError("Referenced partner company was not found.")
    assert_company_in_scope(
        tenant_id=validated_tenant,
        company=company,
        scope=scope,
        action_label=action_label,
        trusted_internal=trusted_internal,
    )
    return cast(Company, company)


def filter_mous_by_scope(
    *,
    tenant_id: uuid.UUID,
    queryset: QuerySet[MouAgreement],
    scope: ScopeResolver | None,
    trusted_internal: bool = False,
) -> QuerySet[MouAgreement]:
    """Apply strict fail-closed D-07 ScopeResolver filtering to MoU agreements.

    - TENANT: institution-wide `(NULL, NULL)`, campus, and department MoUs.
    - CAMPUS: `campus_id IN scope.campus_ids` (`NULL` never visible).
    - DEPARTMENT: `department_id IN scope.department_ids` (+ campus check if set).
    - OWNED_ONLY: self-created non-NULL-campus MoUs matching assigned org bounds.
    """
    require_matching_tenant(tenant_id)
    if trusted_internal:
        return queryset
    if scope is None:
        raise PermissionDeniedDomainError(
            "Institutional workspace scope is required for accessing MoU agreements."
        )
    if scope.scope_level == ScopeLevel.TENANT:
        return queryset
    if scope.scope_level == ScopeLevel.CAMPUS:
        if not scope.campus_ids:
            return queryset.none()
        return queryset.filter(campus_id__in=scope.campus_ids)
    if scope.scope_level == ScopeLevel.DEPARTMENT:
        if not scope.department_ids:
            return queryset.none()
        qs = queryset.filter(department_id__in=scope.department_ids)
        if scope.campus_ids:
            qs = qs.filter(campus_id__in=scope.campus_ids)
        return qs
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        qs = queryset.filter(
            created_by_membership_id=scope.membership.id,
            campus_id__isnull=False,
        )
        if scope.campus_ids:
            qs = qs.filter(campus_id__in=scope.campus_ids)
        if scope.department_ids:
            qs = qs.filter(department_id__in=scope.department_ids)
        return qs
    return queryset.none()


def mou_allowed_in_scope(*, mou: MouAgreement, scope: ScopeResolver) -> bool:
    """Return True iff `mou` satisfies strict fail-closed D-07 scope rules."""
    if scope.scope_level == ScopeLevel.TENANT:
        return True
    if scope.scope_level == ScopeLevel.CAMPUS:
        return (
            bool(scope.campus_ids)
            and mou.campus_id is not None
            and str(mou.campus_id) in scope.campus_ids
        )
    if scope.scope_level == ScopeLevel.DEPARTMENT:
        if not scope.department_ids or mou.department_id is None:
            return False
        if str(mou.department_id) not in scope.department_ids:
            return False
        return not (
            scope.campus_ids
            and (mou.campus_id is None or str(mou.campus_id) not in scope.campus_ids)
        )
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        if str(mou.created_by_membership_id) != str(scope.membership.id):
            return False
        if mou.campus_id is None:
            return False
        if scope.campus_ids and str(mou.campus_id) not in scope.campus_ids:
            return False
        return not (
            scope.department_ids
            and (
                mou.department_id is None
                or str(mou.department_id) not in scope.department_ids
            )
        )
    return False


def assert_mou_in_scope(
    *,
    tenant_id: uuid.UUID,
    mou: MouAgreement,
    scope: ScopeResolver | None,
    action_label: str = "This MoU agreement",
    trusted_internal: bool = False,
) -> None:
    """Enforce tenant equality and D-07 fail-closed organizational scope on an MoU."""
    validated_tenant = require_matching_tenant(tenant_id)
    if coerce_uuid(mou.tenant_id) != validated_tenant:
        raise ResourceNotFoundDomainError("Referenced MoU agreement was not found.")
    if trusted_internal:
        return
    if scope is None:
        raise PermissionDeniedDomainError(
            f"Institutional workspace scope is required: {action_label}."
        )
    if not mou_allowed_in_scope(mou=mou, scope=scope):
        raise PermissionDeniedDomainError(
            f"{action_label} lies outside your institutional organizational scope."
        )


def get_mou_for_scope(
    *,
    tenant_id: uuid.UUID,
    mou_id: uuid.UUID,
    scope: ScopeResolver | None,
    action_label: str = "This MoU agreement",
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> MouAgreement:
    """Load tenant MoU (optionally SELECT FOR UPDATE) and enforce D-07 scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    target_id = coerce_uuid(mou_id)
    qs = MouAgreement.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    mou = qs.filter(id=target_id).first()
    if mou is None:
        raise ResourceNotFoundDomainError("Referenced MoU agreement was not found.")
    assert_mou_in_scope(
        tenant_id=validated_tenant,
        mou=mou,
        scope=scope,
        action_label=action_label,
        trusted_internal=trusted_internal,
    )
    return cast(MouAgreement, mou)


def _auto_default_mou_hierarchy(
    *,
    validated_tenant: uuid.UUID,
    campus_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
    scope: ScopeResolver,
) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """Fill unambiguous caller org placement when omitted on create."""
    cid = campus_id
    did = department_id
    if scope.scope_level == ScopeLevel.CAMPUS:
        if cid is None and did is None and len(scope.campus_ids) == 1:
            cid = coerce_uuid(scope.campus_ids[0])
    elif scope.scope_level == ScopeLevel.DEPARTMENT:
        if did is None and len(scope.department_ids) == 1:
            did = coerce_uuid(scope.department_ids[0])
            dept = (
                Department.objects.for_tenant(validated_tenant).filter(id=did).first()
            )
            if dept is None:
                raise ValidationDomainError(
                    "Referenced department does not belong to this institution.",
                    field_errors={
                        "department_id": [
                            {
                                "code": "NOT_FOUND",
                                "message": "Department not found in tenant.",
                            }
                        ]
                    },
                )
            if cid is not None and dept.campus_id != cid:
                raise ValidationDomainError(
                    "Selected department does not belong to the specified campus.",
                    field_errors={
                        "department_id": [
                            {
                                "code": "INVALID",
                                "message": (
                                    "Department does not belong to the given campus."
                                ),
                            }
                        ]
                    },
                )
            cid = dept.campus_id
    elif scope.scope_level == ScopeLevel.OWNED_ONLY:
        if did is None and len(scope.department_ids) == 1:
            cand_did = coerce_uuid(scope.department_ids[0])
            dept = (
                Department.objects.for_tenant(validated_tenant)
                .filter(id=cand_did)
                .first()
            )
            if dept is not None and (cid is None or dept.campus_id == cid):
                did = dept.id
                cid = dept.campus_id
        if cid is None and did is None and len(scope.campus_ids) == 1:
            cid = coerce_uuid(scope.campus_ids[0])
    return cid, did


def resolve_and_validate_mou_hierarchy(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
    scope: ScopeResolver | None,
    trusted_internal: bool = False,
    auto_default_from_scope: bool = True,
) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """Validate `(campus_id, department_id)` consistency, auto-resolve campus & D-07."""
    validated_tenant = require_matching_tenant(tenant_id)
    cid = coerce_uuid(campus_id) if campus_id is not None else None
    did = coerce_uuid(department_id) if department_id is not None else None

    if did is not None:
        dept = Department.objects.for_tenant(validated_tenant).filter(id=did).first()
        if dept is None:
            raise ValidationDomainError(
                "Referenced department does not belong to this institution.",
                field_errors={
                    "department_id": [
                        {
                            "code": "NOT_FOUND",
                            "message": "Department was not found in this institution.",
                        }
                    ]
                },
            )
        if cid is not None and dept.campus_id != cid:
            raise ValidationDomainError(
                "Selected department does not belong to the specified campus.",
                field_errors={
                    "department_id": [
                        {
                            "code": "INVALID",
                            "message": "Department belongs to a different campus.",
                        }
                    ]
                },
            )
        if cid is None:
            cid = dept.campus_id

    if (
        auto_default_from_scope
        and not trusted_internal
        and scope is not None
        and (
            cid is None or (scope.scope_level == ScopeLevel.DEPARTMENT and did is None)
        )
    ):
        cid, did = _auto_default_mou_hierarchy(
            validated_tenant=validated_tenant,
            campus_id=cid,
            department_id=did,
            scope=scope,
        )

    if cid is not None:
        campus_exists = (
            Campus.objects.for_tenant(validated_tenant).filter(id=cid).exists()
        )
        if not campus_exists:
            raise ValidationDomainError(
                "Referenced campus does not belong to this institution.",
                field_errors={
                    "campus_id": [
                        {
                            "code": "NOT_FOUND",
                            "message": "Campus was not found in this institution.",
                        }
                    ]
                },
            )

    if did is not None and cid is None:
        raise ValidationDomainError(
            "campus_id is required when department_id is specified.",
            field_errors={
                "campus_id": [
                    {
                        "code": "REQUIRED",
                        "message": "Campus is required when department is specified.",
                    }
                ]
            },
        )

    if not trusted_internal:
        if scope is None:
            raise PermissionDeniedDomainError(
                "Institutional workspace scope is required for MoU placement."
            )
        if scope.scope_level == ScopeLevel.CAMPUS:
            if not scope.campus_ids or cid is None or str(cid) not in scope.campus_ids:
                raise PermissionDeniedDomainError(
                    "Campus-scoped officers must place MoUs inside "
                    "their authorized campus."
                )
        elif scope.scope_level == ScopeLevel.DEPARTMENT:
            if (
                not scope.department_ids
                or did is None
                or str(did) not in scope.department_ids
                or (
                    scope.campus_ids
                    and (cid is None or str(cid) not in scope.campus_ids)
                )
            ):
                raise PermissionDeniedDomainError(
                    "Department-scoped officers must place MoUs inside "
                    "their authorized department."
                )
        elif scope.scope_level == ScopeLevel.OWNED_ONLY:
            if cid is None:
                raise PermissionDeniedDomainError(
                    "Institution-wide (NULL campus) MoUs can only be managed "
                    "with TENANT scope."
                )
            if scope.campus_ids and str(cid) not in scope.campus_ids:
                raise PermissionDeniedDomainError(
                    "Selected campus lies outside your organizational scope."
                )
            if scope.department_ids and (
                did is None or str(did) not in scope.department_ids
            ):
                raise PermissionDeniedDomainError(
                    "Selected department lies outside your organizational scope."
                )

    return cid, did


def resolve_industryops_members_with_any_permission(
    *,
    tenant_id: uuid.UUID,
    membership_ids: AbstractSet[uuid.UUID],
    permission_codes: tuple[str, ...],
) -> set[uuid.UUID]:
    """Evaluate `(Union(Active Roles) U GRANT) - DENY` per `(member, code)` pair."""
    validated_tenant = require_matching_tenant(tenant_id)
    if not membership_ids or not permission_codes:
        return set()

    active_role_ids = list(
        Role.objects.filter(
            tenant_id=validated_tenant,
            is_active=True,
            is_portal_role=False,
        ).values_list("id", flat=True)
    )
    role_perms_by_role: dict[uuid.UUID, set[str]] = {}
    if active_role_ids:
        for role_id, code in RolePermission.objects.filter(
            tenant_id=validated_tenant,
            role_id__in=active_role_ids,
            permission__code__in=permission_codes,
            permission__is_platform_only=False,
        ).values_list("role_id", "permission__code"):
            role_perms_by_role.setdefault(role_id, set()).add(str(code))

    perms_by_member: dict[uuid.UUID, set[str]] = {}
    if role_perms_by_role:
        for member_id, role_id in MembershipRole.objects.filter(
            tenant_id=validated_tenant,
            membership_id__in=membership_ids,
            role_id__in=list(role_perms_by_role.keys()),
        ).values_list("membership_id", "role_id"):
            perms_by_member.setdefault(member_id, set()).update(
                role_perms_by_role[role_id]
            )

    for member_id, code in MembershipPermission.objects.filter(
        tenant_id=validated_tenant,
        membership_id__in=membership_ids,
        permission__code__in=permission_codes,
        permission__is_platform_only=False,
        effect=PermissionOverrideEffect.GRANT,
    ).values_list("membership_id", "permission__code"):
        perms_by_member.setdefault(member_id, set()).add(str(code))

    for member_id, code in MembershipPermission.objects.filter(
        tenant_id=validated_tenant,
        membership_id__in=membership_ids,
        permission__code__in=permission_codes,
        permission__is_platform_only=False,
        effect=PermissionOverrideEffect.DENY,
    ).values_list("membership_id", "permission__code"):
        if member_id in perms_by_member:
            perms_by_member[member_id].discard(str(code))

    return {member_id for member_id, codes in perms_by_member.items() if codes}


def resolve_and_validate_owner_membership(
    *,
    tenant_id: uuid.UUID,
    requested_owner_id: uuid.UUID | None,
    owner_provided: bool,
    actor_membership: Membership,
    scope: ScopeResolver | None,
    trusted_internal: bool = False,
    is_create: bool = False,
) -> uuid.UUID | None:
    """Validate optional owner_membership_id respecting active membership & scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    effective_owner_id: uuid.UUID | None
    if owner_provided:
        effective_owner_id = (
            coerce_uuid(requested_owner_id) if requested_owner_id is not None else None
        )
    elif (
        is_create
        and not trusted_internal
        and scope is not None
        and scope.scope_level != ScopeLevel.TENANT
    ):
        # Non-TENANT creators default ownership to themselves so newly registered
        # partners remain within their campus/department/self scope.
        effective_owner_id = actor_membership.id
    else:
        effective_owner_id = None if is_create else requested_owner_id

    if effective_owner_id is None:
        if (
            not trusted_internal
            and scope is not None
            and scope.scope_level != ScopeLevel.TENANT
        ):
            raise PermissionDeniedDomainError(
                "Non-tenant scoped officers must assign an "
                "in-scope partner owner membership."
            )
        return None

    owner_member = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=effective_owner_id,
        field_label="Company owner membership",
    )
    if not trusted_internal:
        if scope is None:
            raise PermissionDeniedDomainError(
                "Institutional workspace scope is required for "
                "assigning company owners."
            )
        if not _membership_in_scope(member=owner_member, scope=scope):
            raise PermissionDeniedDomainError(
                "Selected company owner lies outside your institutional scope."
            )
    return owner_member.id


def mask_contact_audit_changes(
    *,
    raw_changes: dict[str, Any],
    email_updated: bool | None = None,
    phone_updated: bool | None = None,
    has_email: bool | None = None,
    has_phone: bool | None = None,
) -> dict[str, Any]:
    """Build B2B contact audit diff excluding raw email/phone (SECURITY_SPEC §26)."""
    sanitized = {k: v for k, v in raw_changes.items() if k not in {"email", "phone"}}
    if email_updated is not None:
        sanitized["email_updated"] = email_updated
    if phone_updated is not None:
        sanitized["phone_updated"] = phone_updated
    if has_email is not None:
        sanitized["has_email"] = has_email
    if has_phone is not None:
        sanitized["has_phone"] = has_phone
    return sanitized


def build_member_scope_filter(*, scope: ScopeResolver) -> Q | None:
    """Return optional Membership Q filter matching caller ScopeResolver."""
    if scope.scope_level == ScopeLevel.TENANT:
        return Q()
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        q = Q(id=scope.membership.id)
        if scope.campus_ids:
            q &= Q(primary_campus_id__in=scope.campus_ids)
        if scope.department_ids:
            q &= Q(primary_department_id__in=scope.department_ids)
        return q
    if scope.scope_level == ScopeLevel.CAMPUS:
        return Q(primary_campus_id__in=scope.campus_ids) if scope.campus_ids else None
    if scope.scope_level == ScopeLevel.DEPARTMENT:
        return (
            Q(primary_department_id__in=scope.department_ids)
            if scope.department_ids
            else None
        )
    return None


def run_model_clean(instance: models.Model) -> None:
    """Execute Django model clean() and raise ValidationDomainError on failure."""
    try:
        instance.clean()
    except DjangoValidationError as exc:
        if hasattr(exc, "message_dict"):
            field_errors = {
                str(field): [{"code": "INVALID", "message": str(msg)} for msg in msgs]
                for field, msgs in exc.message_dict.items()
            }
            first_msg = next(
                (str(m) for msgs in exc.message_dict.values() for m in msgs),
                "Validation failed.",
            )
            raise ValidationDomainError(first_msg, field_errors=field_errors) from exc
        raise ValidationDomainError(
            "; ".join(str(m) for m in exc.messages) or "Validation failed."
        ) from exc
