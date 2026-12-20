"""Shared IndustryOps tenant, concurrency, RBAC, scope & hygiene contracts."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from datetime import datetime
from typing import Any, Final, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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
from apps.industryops.exceptions import GovernanceBlockerError
from apps.industryops.models import (
    CollaborationOutcome,
    Company,
    ExpertSession,
    FacultyIndustryVisit,
    InternshipApplication,
    InternshipOpportunity,
    MouAgreement,
    SponsoredProject,
    StudentInternship,
)
from apps.organizations.models import (
    Campus,
    Department,
    Membership,
    MembershipStatus,
    ScopeLevel,
    Tenant,
)
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    PermissionOverrideEffect,
    Role,
    RolePermission,
)
from apps.researchops.selectors import map_student_profiles_scope_info_for_industryops
from config.db_routers import platform_admin_db_context

COMPANY_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.companies.view",
    "industryops.companies.manage",
)
COMPANY_WRITE_PERMISSIONS: Final[tuple[str, ...]] = ("industryops.companies.manage",)
COMPANY_DOCUMENT_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.companies.view",
    "industryops.companies.manage",
    "industryops.mous.manage",
)
COMPANY_DOCUMENT_WRITE_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.companies.manage",
    "industryops.mous.manage",
)
SPONSORED_PROJECT_MANAGE_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.sponsored_projects.manage",
)
OUTCOME_WRITE_PERMISSIONS: Final[tuple[str, ...]] = ("industryops.outcomes.manage",)
OUTCOME_COMPOSITE_READ_ANCHOR_PERMISSION: Final[str] = "analytics.dashboard.view"
OUTCOME_COMPOSITE_READ_SECONDARY_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.publications.verify",
    "researchops.patents.verify",
    "organization.audit.view",
)
INDUSTRYOPS_DASHBOARD_ANCHOR_PERMISSION: Final[str] = "analytics.dashboard.view"
INDUSTRYOPS_DASHBOARD_ANY_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.companies.view",
    "industryops.companies.manage",
    "industryops.mous.manage",
    "industryops.internships.manage",
    "industryops.sponsored_projects.manage",
    "industryops.visits.manage",
    "industryops.outcomes.manage",
)
MAX_DASHBOARD_SECTOR_LENGTH: Final[int] = 100
MOU_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.mous.manage",
    "industryops.companies.view",
)
MOU_WRITE_PERMISSIONS: Final[tuple[str, ...]] = ("industryops.mous.manage",)
MOU_DOCUMENT_MANAGE_PERMISSIONS: Final[tuple[str, ...]] = ("industryops.mous.manage",)
INTERNSHIP_MANAGE_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.internships.manage",
)
INTERNSHIP_DOCUMENT_MANAGE_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.internships.manage",
)
COMPANY_OPTIONS_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.visits.manage",
    "industryops.companies.manage",
    "industryops.companies.view",
)
MEMBER_SELECTOR_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.companies.view",
    "industryops.companies.manage",
    "industryops.visits.manage",
)
VISIT_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.visits.manage",
    "industryops.companies.view",
)
VISIT_WRITE_PERMISSIONS: Final[tuple[str, ...]] = ("industryops.visits.manage",)
EXPERT_SESSION_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.visits.manage",
    "industryops.companies.manage",
    "industryops.companies.view",
)
EXPERT_SESSION_WRITE_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.visits.manage",
    "industryops.companies.manage",
)
FACULTY_SELF_ONLY_ROLE_SLUG: Final[str] = "faculty_member"
VISIT_SESSION_OVERSIGHT_ROLE_SLUGS: Final[frozenset[str]] = frozenset(
    {
        "institution_owner",
        "institution_admin",
        "university_admin",
        "campus_admin",
        "department_head",
        "industry_relations_officer",
        "placement_officer",
    }
)
VISIT_SESSION_OVERSIGHT_PERMISSIONS: Final[frozenset[str]] = frozenset(
    {
        "industryops.companies.manage",
        "organization.departments.manage",
    }
)
PROHIBITED_GOV024_INPUT_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "email",
        "phone",
        "dob",
        "date_of_birth",
        "age",
        "is_minor",
        "age_verified",
        "adult_verified",
        "age_verification",
        "adult_eligibility_confirmed",
        "minor_consent",
        "guardian_consent",
        "aadhaar",
        "address",
        "home_address",
    }
)

__all__ = [
    "COMPANY_DOCUMENT_VIEW_PERMISSIONS",
    "COMPANY_DOCUMENT_WRITE_PERMISSIONS",
    "COMPANY_OPTIONS_VIEW_PERMISSIONS",
    "COMPANY_VIEW_PERMISSIONS",
    "COMPANY_WRITE_PERMISSIONS",
    "EXPERT_SESSION_VIEW_PERMISSIONS",
    "EXPERT_SESSION_WRITE_PERMISSIONS",
    "FACULTY_SELF_ONLY_ROLE_SLUG",
    "INTERNSHIP_DOCUMENT_MANAGE_PERMISSIONS",
    "INTERNSHIP_MANAGE_PERMISSIONS",
    "MEMBER_SELECTOR_VIEW_PERMISSIONS",
    "MOU_DOCUMENT_MANAGE_PERMISSIONS",
    "MOU_VIEW_PERMISSIONS",
    "MOU_WRITE_PERMISSIONS",
    "OUTCOME_COMPOSITE_READ_ANCHOR_PERMISSION",
    "OUTCOME_COMPOSITE_READ_SECONDARY_PERMISSIONS",
    "OUTCOME_WRITE_PERMISSIONS",
    "PROHIBITED_GOV024_INPUT_FIELDS",
    "SPONSORED_PROJECT_MANAGE_PERMISSIONS",
    "VISIT_SESSION_OVERSIGHT_PERMISSIONS",
    "VISIT_SESSION_OVERSIGHT_ROLE_SLUGS",
    "VISIT_VIEW_PERMISSIONS",
    "VISIT_WRITE_PERMISSIONS",
    "assert_can_read_outcomes",
    "assert_company_in_scope",
    "assert_expected_updated_at",
    "assert_expert_session_in_scope",
    "assert_gov024_internship_onboarding_cleared",
    "assert_has_any_permission",
    "assert_internship_application_in_scope",
    "assert_internship_opportunity_in_scope",
    "assert_mou_in_scope",
    "assert_no_owned_only_internship_scope",
    "assert_no_owned_only_outcome_scope",
    "assert_no_owned_only_sponsored_project_scope",
    "assert_outcome_in_scope",
    "assert_sponsored_project_in_scope",
    "assert_student_internship_in_scope",
    "assert_visit_in_scope",
    "build_member_scope_filter",
    "company_allowed_in_scope",
    "expert_session_allowed_in_scope",
    "filter_companies_by_scope",
    "filter_expert_sessions_by_scope",
    "filter_internship_applications_by_scope",
    "filter_internship_opportunities_by_scope",
    "filter_members_owned_scope_placement",
    "filter_mous_by_scope",
    "filter_outcomes_by_scope",
    "filter_sponsored_projects_by_scope",
    "filter_student_internships_by_scope",
    "filter_visits_by_scope",
    "get_company_for_scope",
    "get_expert_session_for_scope",
    "get_internship_application_for_scope",
    "get_internship_opportunity_for_scope",
    "get_mou_for_scope",
    "get_outcome_for_scope",
    "get_sponsored_project_for_scope",
    "get_student_internship_for_scope",
    "get_visit_for_scope",
    "has_outcome_read_permission",
    "internship_opportunity_allowed_in_scope",
    "is_visit_or_session_self_only",
    "mask_contact_audit_changes",
    "mou_allowed_in_scope",
    "outcome_allowed_in_scope",
    "require_active_membership",
    "require_matching_tenant",
    "require_writable_subscription",
    "resolve_and_validate_internship_department",
    "resolve_and_validate_mou_hierarchy",
    "resolve_and_validate_non_inactive_company",
    "resolve_and_validate_outcome_hierarchy",
    "resolve_and_validate_owner_membership",
    "resolve_and_validate_sponsored_project_hierarchy",
    "resolve_and_validate_visit_session_department",
    "resolve_and_validate_visit_session_member",
    "resolve_effective_caller_roles",
    "resolve_industryops_members_with_any_permission",
    "resolve_tenant_timezone",
    "run_model_clean",
    "sponsored_project_allowed_in_scope",
    "validate_mou_encloses_org_scope",
    "validate_mou_encloses_outcome_scope",
    "validate_mou_encloses_sponsored_project_scope",
    "validate_outcome_link_scope_match",
    "validate_sponsored_project_research_project_scope_match",
    "visit_allowed_in_scope",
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


def _filter_hybrid_org_queryset(
    *,
    queryset: QuerySet[Any],
    scope: ScopeResolver,
    allow_owned_only: bool,
) -> QuerySet[Any]:
    """Filter a `(campus_id, department_id)` queryset via D-07 fail-closed rules."""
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
    if scope.scope_level == ScopeLevel.OWNED_ONLY and allow_owned_only:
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


def _hybrid_org_allowed_in_scope(
    *,
    campus_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
    scope: ScopeResolver,
    allow_owned_only: bool,
    created_by_membership_id: uuid.UUID | None = None,
) -> bool:
    """Return True iff `(campus_id, department_id)` satisfies D-07 scope rules."""
    if scope.scope_level == ScopeLevel.TENANT:
        return True
    if scope.scope_level == ScopeLevel.CAMPUS:
        return (
            bool(scope.campus_ids)
            and campus_id is not None
            and str(campus_id) in scope.campus_ids
        )
    if scope.scope_level == ScopeLevel.DEPARTMENT:
        if not scope.department_ids or department_id is None:
            return False
        if str(department_id) not in scope.department_ids:
            return False
        return not (
            scope.campus_ids
            and (campus_id is None or str(campus_id) not in scope.campus_ids)
        )
    if scope.scope_level == ScopeLevel.OWNED_ONLY and allow_owned_only:
        if created_by_membership_id is None or str(created_by_membership_id) != str(
            scope.membership.id
        ):
            return False
        if campus_id is None:
            return False
        if scope.campus_ids and str(campus_id) not in scope.campus_ids:
            return False
        return not (
            scope.department_ids
            and (
                department_id is None or str(department_id) not in scope.department_ids
            )
        )
    return False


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
    return _filter_hybrid_org_queryset(
        queryset=queryset,
        scope=scope,
        allow_owned_only=True,
    )


def mou_allowed_in_scope(*, mou: MouAgreement, scope: ScopeResolver) -> bool:
    """Return True iff `mou` satisfies strict fail-closed D-07 scope rules."""
    return _hybrid_org_allowed_in_scope(
        campus_id=mou.campus_id,
        department_id=mou.department_id,
        scope=scope,
        allow_owned_only=True,
        created_by_membership_id=getattr(mou, "created_by_membership_id", None),
    )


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


def _resolve_and_validate_hybrid_org_hierarchy(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
    scope: ScopeResolver | None,
    entity_singular: str,
    entity_plural: str,
    deny_owned_only: bool,
    trusted_internal: bool = False,
    auto_default_from_scope: bool = True,
) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """Validate `(campus_id, department_id)` consistency, auto-resolve campus & D-07."""
    validated_tenant = require_matching_tenant(tenant_id)
    if not trusted_internal and deny_owned_only:
        assert_no_owned_only_sponsored_project_scope(
            scope=scope,
            action_label=f"{entity_singular.capitalize()} management",
        )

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
                f"Institutional workspace scope is required for {entity_singular} "
                "placement."
            )
        if scope.scope_level == ScopeLevel.CAMPUS:
            if not scope.campus_ids or cid is None or str(cid) not in scope.campus_ids:
                raise PermissionDeniedDomainError(
                    f"Campus-scoped officers must place {entity_plural} inside "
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
                    f"Department-scoped officers must place {entity_plural} inside "
                    "their authorized department."
                )
        elif scope.scope_level == ScopeLevel.OWNED_ONLY:
            if cid is None:
                raise PermissionDeniedDomainError(
                    f"Institution-wide (NULL campus) {entity_plural} can only be "
                    "managed with TENANT scope."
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
    return _resolve_and_validate_hybrid_org_hierarchy(
        tenant_id=tenant_id,
        campus_id=campus_id,
        department_id=department_id,
        scope=scope,
        entity_singular="MoU",
        entity_plural="MoUs",
        deny_owned_only=False,
        trusted_internal=trusted_internal,
        auto_default_from_scope=auto_default_from_scope,
    )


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


def resolve_effective_caller_roles(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    caller_roles: Iterable[str] | None = None,
) -> tuple[str, ...]:
    """Return canonical caller role slugs, querying MembershipRole when omitted."""
    if caller_roles is not None:
        return tuple(str(r) for r in caller_roles)
    role_ids = list(
        MembershipRole.objects.for_tenant(tenant_id)
        .filter(membership_id=membership_id)
        .values_list("role_id", flat=True)
    )
    if not role_ids:
        return ()
    return tuple(
        Role.objects.for_tenant(tenant_id)
        .filter(id__in=role_ids)
        .values_list("slug", flat=True)
    )


def _resolve_effective_caller_permissions_for_oversight(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    caller_permissions: AbstractSet[str] | None = None,
) -> frozenset[str]:
    if caller_permissions is not None:
        return frozenset(caller_permissions)
    role_ids = list(
        MembershipRole.objects.for_tenant(tenant_id)
        .filter(membership_id=membership_id)
        .values_list("role_id", flat=True)
    )
    granted: set[str] = set()
    if role_ids:
        granted.update(
            RolePermission.objects.for_tenant(tenant_id)
            .filter(role_id__in=role_ids)
            .select_related("permission")
            .values_list("permission__code", flat=True)
        )
    overrides = (
        MembershipPermission.objects.for_tenant(tenant_id)
        .filter(membership_id=membership_id)
        .select_related("permission")
        .values_list("permission__code", "effect")
    )
    for perm_code, effect in overrides:
        if effect == PermissionOverrideEffect.GRANT:
            granted.add(perm_code)
        elif effect == PermissionOverrideEffect.DENY:
            granted.discard(perm_code)
    return frozenset(granted)


def is_visit_or_session_self_only(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_roles: Iterable[str] | None = None,
    caller_permissions: AbstractSet[str] | None = None,
    trusted_internal: bool = False,
) -> bool:
    """Enforce self-led mode for OWNED_ONLY or non-oversight faculty."""
    if trusted_internal:
        return False
    if scope is None:
        return True
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        return True
    member_state = getattr(scope.membership, "_state", None)
    is_persisted_member = member_state is not None and not bool(
        getattr(member_state, "adding", True)
    )
    if caller_roles is None and not is_persisted_member:
        return False
    effective_roles = frozenset(
        resolve_effective_caller_roles(
            tenant_id=tenant_id,
            membership_id=scope.membership.id,
            caller_roles=caller_roles,
        )
    )
    if FACULTY_SELF_ONLY_ROLE_SLUG not in effective_roles:
        return False
    if effective_roles & VISIT_SESSION_OVERSIGHT_ROLE_SLUGS:
        return False
    if caller_permissions is None and not is_persisted_member:
        return True
    effective_perms = _resolve_effective_caller_permissions_for_oversight(
        tenant_id=tenant_id,
        membership_id=scope.membership.id,
        caller_permissions=caller_permissions,
    )
    return not any(
        perm in effective_perms for perm in VISIT_SESSION_OVERSIGHT_PERMISSIONS
    )


def resolve_tenant_timezone(*, tenant_id: uuid.UUID) -> ZoneInfo:
    """Return configured IANA ZoneInfo from active tenant metadata."""
    validated_tenant = require_matching_tenant(tenant_id)
    with platform_admin_db_context():
        tz_raw = (
            Tenant.objects.filter(id=validated_tenant)
            .values_list("timezone", flat=True)
            .first()
        )
    tz_name = str(tz_raw or "Asia/Kolkata").strip() or "Asia/Kolkata"
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def build_member_scope_filter(
    *,
    scope: ScopeResolver,
    caller_roles: Iterable[str] | None = None,
    caller_permissions: AbstractSet[str] | None = None,
) -> Q | None:
    """Return Membership Q filter matching ScopeResolver & faculty self-only."""
    if is_visit_or_session_self_only(
        tenant_id=scope.membership.tenant_id,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
    ):
        q = Q(id=scope.membership.id)
        if scope.campus_ids:
            q &= Q(primary_campus_id__in=scope.campus_ids)
        if scope.department_ids:
            q &= Q(primary_department_id__in=scope.department_ids)
        if (
            not scope.campus_ids
            and not scope.department_ids
            and scope.scope_level == ScopeLevel.OWNED_ONLY
        ):
            return None
        return q
    if scope.scope_level == ScopeLevel.TENANT:
        return Q()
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


def assert_gov024_internship_onboarding_cleared(*, operation_label: str) -> None:
    """Fail closed on student nomination and internship onboarding pending GOV-024."""
    raise GovernanceBlockerError(
        f"{operation_label} is blocked fail-closed until a legally approved non-DOB "
        "adult-eligibility verification mechanism is established under GOV-024.",
        code="GOVERNANCE_POLICY_PENDING",
        details={
            "governance_id": "GOV-024",
            "decision": "M6-PO-08-A",
            "status": "PENDING SPECIALIST REVIEW",
        },
    )


def assert_no_owned_only_internship_scope(
    *,
    scope: ScopeResolver | None,
    action_label: str,
    trusted_internal: bool = False,
) -> None:
    """Enforce fail-closed non-OWNED_ONLY scope rule across M6.4 endpoints."""
    if trusted_internal:
        return
    if scope is None:
        raise PermissionDeniedDomainError(
            f"{action_label} requires an institutional workspace scope."
        )
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        raise PermissionDeniedDomainError(
            f"{action_label} is denied for OWNED_ONLY callers under M6-PO-08-C."
        )


def _opportunity_department_campus_map(
    *, tenant_id: uuid.UUID, department_ids: set[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    if not department_ids:
        return {}
    return {
        did: cid
        for did, cid in Department.objects.for_tenant(tenant_id)
        .filter(id__in=department_ids)
        .values_list("id", "campus_id")
    }


def _campus_department_subquery(
    *, tenant_id: uuid.UUID, campus_ids: tuple[str, ...]
) -> Subquery:
    return Subquery(
        Department.objects.for_tenant(tenant_id)
        .filter(campus_id__in=campus_ids)
        .values("id")
    )


def filter_internship_opportunities_by_scope(
    *,
    tenant_id: uuid.UUID,
    queryset: QuerySet[InternshipOpportunity],
    scope: ScopeResolver | None,
    trusted_internal: bool = False,
) -> QuerySet[InternshipOpportunity]:
    """Apply fail-closed M6-PO-08-C ScopeResolver filtering on opportunities."""
    validated_tenant = require_matching_tenant(tenant_id)
    if trusted_internal:
        return queryset
    assert_no_owned_only_internship_scope(
        scope=scope, action_label="Accessing internship opportunities"
    )
    assert scope is not None
    if scope.scope_level == ScopeLevel.TENANT:
        return queryset
    if scope.scope_level == ScopeLevel.CAMPUS:
        if not scope.campus_ids:
            return queryset.none()
        return queryset.filter(
            department_id__isnull=False,
            department_id__in=_campus_department_subquery(
                tenant_id=validated_tenant, campus_ids=scope.campus_ids
            ),
        )
    if scope.scope_level == ScopeLevel.DEPARTMENT:
        if not scope.department_ids:
            return queryset.none()
        return queryset.filter(
            department_id__isnull=False,
            department_id__in=scope.department_ids,
        )
    return queryset.none()


def internship_opportunity_allowed_in_scope(
    *,
    tenant_id: uuid.UUID,
    opportunity: InternshipOpportunity,
    scope: ScopeResolver,
) -> bool:
    """Return True iff `opportunity` lies inside caller organizational scope."""
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        return False
    if scope.scope_level == ScopeLevel.TENANT:
        return True
    if opportunity.department_id is None:
        return False
    if scope.scope_level == ScopeLevel.CAMPUS:
        if not scope.campus_ids:
            return False
        campus_map = _opportunity_department_campus_map(
            tenant_id=tenant_id, department_ids={opportunity.department_id}
        )
        dept_campus = campus_map.get(opportunity.department_id)
        return dept_campus is not None and str(dept_campus) in scope.campus_ids
    if scope.scope_level == ScopeLevel.DEPARTMENT:
        return (
            bool(scope.department_ids)
            and str(opportunity.department_id) in scope.department_ids
        )
    return False


def assert_internship_opportunity_in_scope(
    *,
    tenant_id: uuid.UUID,
    opportunity: InternshipOpportunity,
    scope: ScopeResolver | None,
    action_label: str = "This internship opportunity",
    trusted_internal: bool = False,
) -> None:
    """Fail closed when caller scope cannot access `opportunity`."""
    validated_tenant = require_matching_tenant(tenant_id)
    if trusted_internal:
        return
    assert_no_owned_only_internship_scope(scope=scope, action_label=action_label)
    assert scope is not None
    if not internship_opportunity_allowed_in_scope(
        tenant_id=validated_tenant, opportunity=opportunity, scope=scope
    ):
        raise PermissionDeniedDomainError(
            f"{action_label} lies outside your institutional organizational scope."
        )


def get_internship_opportunity_for_scope(
    *,
    tenant_id: uuid.UUID,
    opportunity_id: uuid.UUID,
    scope: ScopeResolver | None,
    action_label: str = "This internship opportunity",
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> InternshipOpportunity:
    """Load tenant opportunity (optionally SELECT FOR UPDATE) and enforce scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    target_id = coerce_uuid(opportunity_id)
    qs = InternshipOpportunity.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    opp = qs.filter(id=target_id).first()
    if opp is None:
        raise ResourceNotFoundDomainError(
            "Referenced internship opportunity was not found."
        )
    assert_internship_opportunity_in_scope(
        tenant_id=validated_tenant,
        opportunity=opp,
        scope=scope,
        action_label=action_label,
        trusted_internal=trusted_internal,
    )
    return cast(InternshipOpportunity, opp)


def resolve_and_validate_internship_department(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID | None,
    department_provided: bool,
    scope: ScopeResolver | None,
    trusted_internal: bool = False,
) -> Department | None:
    """Validate optional opportunity department placement under M6-PO-08-C."""
    validated_tenant = require_matching_tenant(tenant_id)
    if not trusted_internal:
        assert_no_owned_only_internship_scope(
            scope=scope, action_label="Managing internship opportunities"
        )
    effective_dept_id = department_id
    if (
        not trusted_internal
        and not department_provided
        and effective_dept_id is None
        and scope is not None
        and scope.scope_level == ScopeLevel.DEPARTMENT
        and len(scope.department_ids) == 1
    ):
        effective_dept_id = coerce_uuid(scope.department_ids[0])

    if effective_dept_id is None:
        if (
            not trusted_internal
            and scope is not None
            and scope.scope_level != ScopeLevel.TENANT
        ):
            raise PermissionDeniedDomainError(
                "Non-tenant callers must assign an in-scope department to internship "
                "opportunities."
            )
        return None

    dept = (
        Department.objects.for_tenant(validated_tenant)
        .filter(id=coerce_uuid(effective_dept_id))
        .first()
    )
    if dept is None:
        raise ValidationDomainError(
            "Referenced department does not belong to this institution.",
            field_errors={
                "department_id": [
                    {
                        "code": "NOT_FOUND",
                        "message": "Department not found in active tenant.",
                    }
                ]
            },
        )
    if not trusted_internal and scope is not None:
        if scope.scope_level == ScopeLevel.CAMPUS and (
            not scope.campus_ids or str(dept.campus_id) not in scope.campus_ids
        ):
            raise PermissionDeniedDomainError(
                "Selected department lies outside your assigned campus scope."
            )
        if scope.scope_level == ScopeLevel.DEPARTMENT and (
            not scope.department_ids or str(dept.id) not in scope.department_ids
        ):
            raise PermissionDeniedDomainError(
                "Selected department lies outside your assigned department scope."
            )
    return cast(Department, dept)


def filter_internship_applications_by_scope(
    *,
    tenant_id: uuid.UUID,
    queryset: QuerySet[InternshipApplication],
    scope: ScopeResolver | None,
    trusted_internal: bool = False,
) -> QuerySet[InternshipApplication]:
    """Scope applications by student org placement AND opportunity placement."""
    validated_tenant = require_matching_tenant(tenant_id)
    if trusted_internal:
        return queryset
    assert_no_owned_only_internship_scope(
        scope=scope, action_label="Accessing internship applications"
    )
    assert scope is not None
    if scope.scope_level == ScopeLevel.TENANT:
        return queryset
    scoped_opps = filter_internship_opportunities_by_scope(
        tenant_id=validated_tenant,
        queryset=InternshipOpportunity.objects.for_tenant(validated_tenant),
        scope=scope,
    ).values("id")
    filtered_qs = queryset.filter(opportunity_id__in=Subquery(scoped_opps))
    rows = list(filtered_qs.values_list("id", "student_profile_id"))
    if not rows:
        return queryset.none()
    student_map = map_student_profiles_scope_info_for_industryops(
        tenant_id=validated_tenant,
        student_profile_ids={sid for _, sid in rows},
    )
    allowed_ids = [
        app_id
        for app_id, sid in rows
        if (loc := student_map.get(sid)) is not None
        and scope.allows_location(campus_id=loc[0], department_id=loc[1])
    ]
    return queryset.filter(id__in=allowed_ids) if allowed_ids else queryset.none()


def assert_internship_application_in_scope(
    *,
    tenant_id: uuid.UUID,
    application: InternshipApplication,
    scope: ScopeResolver | None,
    action_label: str = "This internship application",
    trusted_internal: bool = False,
) -> None:
    """Fail closed if student or opportunity lies outside caller org scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    if trusted_internal:
        return
    assert_no_owned_only_internship_scope(scope=scope, action_label=action_label)
    assert scope is not None
    if scope.scope_level == ScopeLevel.TENANT:
        return
    get_internship_opportunity_for_scope(
        tenant_id=validated_tenant,
        opportunity_id=application.opportunity_id,
        scope=scope,
        action_label=action_label,
    )
    student_map = map_student_profiles_scope_info_for_industryops(
        tenant_id=validated_tenant,
        student_profile_ids={application.student_profile_id},
    )
    loc = student_map.get(application.student_profile_id)
    if loc is None or not scope.allows_location(campus_id=loc[0], department_id=loc[1]):
        raise PermissionDeniedDomainError(
            f"{action_label} lies outside your institutional organizational scope."
        )


def get_internship_application_for_scope(
    *,
    tenant_id: uuid.UUID,
    application_id: uuid.UUID,
    scope: ScopeResolver | None,
    action_label: str = "This internship application",
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> InternshipApplication:
    """Load tenant application and enforce scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    target_id = coerce_uuid(application_id)
    qs = InternshipApplication.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    app_row = qs.filter(id=target_id).first()
    if app_row is None:
        raise ResourceNotFoundDomainError(
            "Referenced internship application was not found."
        )
    assert_internship_application_in_scope(
        tenant_id=validated_tenant,
        application=app_row,
        scope=scope,
        action_label=action_label,
        trusted_internal=trusted_internal,
    )
    return cast(InternshipApplication, app_row)


def _internship_opportunity_scope_ok(
    *,
    tenant_id: uuid.UUID,
    opportunity_id: uuid.UUID | None,
    opp_dept_map: dict[uuid.UUID, uuid.UUID | None],
    dept_campus_map: dict[uuid.UUID, uuid.UUID],
    scope: ScopeResolver,
) -> bool:
    if opportunity_id is None:
        return True
    if opportunity_id not in opp_dept_map:
        return False
    dept_id = opp_dept_map[opportunity_id]
    if dept_id is None:
        return scope.scope_level == ScopeLevel.TENANT
    if scope.scope_level == ScopeLevel.DEPARTMENT:
        return str(dept_id) in scope.department_ids
    if scope.scope_level == ScopeLevel.CAMPUS:
        cid = dept_campus_map.get(dept_id)
        return cid is not None and str(cid) in scope.campus_ids
    return True


def filter_student_internships_by_scope(
    *,
    tenant_id: uuid.UUID,
    queryset: QuerySet[StudentInternship],
    scope: ScopeResolver | None,
    trusted_internal: bool = False,
) -> QuerySet[StudentInternship]:
    """Scope placements by StudentProfile location and linked opportunity scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    if trusted_internal:
        return queryset
    assert_no_owned_only_internship_scope(
        scope=scope, action_label="Accessing student internships"
    )
    assert scope is not None
    if scope.scope_level == ScopeLevel.TENANT:
        return queryset
    rows = list(queryset.values_list("id", "student_profile_id", "opportunity_id"))
    if not rows:
        return queryset.none()
    student_map = map_student_profiles_scope_info_for_industryops(
        tenant_id=validated_tenant,
        student_profile_ids={sid for _, sid, _ in rows},
    )
    opp_ids = {oid for _, _, oid in rows if oid is not None}
    opp_dept_map: dict[uuid.UUID, uuid.UUID | None] = (
        dict(
            InternshipOpportunity.objects.for_tenant(validated_tenant)
            .filter(id__in=opp_ids)
            .values_list("id", "department_id")
        )
        if opp_ids
        else {}
    )
    dept_campus_map = _opportunity_department_campus_map(
        tenant_id=validated_tenant,
        department_ids={did for did in opp_dept_map.values() if did is not None},
    )
    allowed_ids = [
        intern_id
        for intern_id, sid, oid in rows
        if (loc := student_map.get(sid)) is not None
        and scope.allows_location(campus_id=loc[0], department_id=loc[1])
        and _internship_opportunity_scope_ok(
            tenant_id=validated_tenant,
            opportunity_id=oid,
            opp_dept_map=opp_dept_map,
            dept_campus_map=dept_campus_map,
            scope=scope,
        )
    ]
    return queryset.filter(id__in=allowed_ids) if allowed_ids else queryset.none()


def assert_student_internship_in_scope(
    *,
    tenant_id: uuid.UUID,
    internship: StudentInternship,
    scope: ScopeResolver | None,
    action_label: str = "This student internship",
    trusted_internal: bool = False,
) -> None:
    """Fail closed when placement student or linked opportunity is outside scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    if trusted_internal:
        return
    assert_no_owned_only_internship_scope(scope=scope, action_label=action_label)
    assert scope is not None
    if scope.scope_level == ScopeLevel.TENANT:
        return
    student_map = map_student_profiles_scope_info_for_industryops(
        tenant_id=validated_tenant,
        student_profile_ids={internship.student_profile_id},
    )
    loc = student_map.get(internship.student_profile_id)
    if loc is None or not scope.allows_location(campus_id=loc[0], department_id=loc[1]):
        raise PermissionDeniedDomainError(
            f"{action_label} lies outside your institutional organizational scope."
        )
    if internship.opportunity_id is not None:
        get_internship_opportunity_for_scope(
            tenant_id=validated_tenant,
            opportunity_id=internship.opportunity_id,
            scope=scope,
            action_label=action_label,
        )


def get_student_internship_for_scope(
    *,
    tenant_id: uuid.UUID,
    internship_id: uuid.UUID,
    scope: ScopeResolver | None,
    action_label: str = "This student internship",
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> StudentInternship:
    """Load tenant StudentInternship and enforce strict non-OWNED_ONLY scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    target_id = coerce_uuid(internship_id)
    qs = StudentInternship.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    row = qs.filter(id=target_id).first()
    if row is None:
        raise ResourceNotFoundDomainError(
            "Referenced student internship was not found."
        )
    assert_student_internship_in_scope(
        tenant_id=validated_tenant,
        internship=row,
        scope=scope,
        action_label=action_label,
        trusted_internal=trusted_internal,
    )
    return cast(StudentInternship, row)


# ---------------------------------------------------------------------------
# M6.5: Industry Visits & Expert Sessions Scope & Cross-Scope Partner Helpers
# ---------------------------------------------------------------------------


def _visit_session_department_scope_ids(
    *,
    validated_tenant: uuid.UUID,
    scope: ScopeResolver,
    self_only: bool,
) -> QuerySet[Department] | None:
    """Return tenant Department queryset permitted for caller's org placement."""
    dept_qs = Department.objects.for_tenant(validated_tenant)
    if scope.scope_level == ScopeLevel.TENANT and not self_only:
        return dept_qs
    if scope.scope_level == ScopeLevel.CAMPUS:
        if not scope.campus_ids:
            return None
        return dept_qs.filter(campus_id__in=scope.campus_ids)
    if scope.scope_level == ScopeLevel.DEPARTMENT or self_only:
        if not scope.department_ids and not scope.campus_ids:
            return None
        if scope.department_ids:
            dept_qs = dept_qs.filter(id__in=scope.department_ids)
        if scope.campus_ids:
            dept_qs = dept_qs.filter(campus_id__in=scope.campus_ids)
        return dept_qs
    return None


def _department_in_visit_session_scope(
    *,
    dept: Department,
    scope: ScopeResolver,
    self_only: bool,
) -> bool:
    if scope.scope_level == ScopeLevel.TENANT and not self_only:
        return True
    if scope.scope_level == ScopeLevel.CAMPUS:
        return bool(scope.campus_ids) and str(dept.campus_id) in scope.campus_ids
    if scope.scope_level == ScopeLevel.DEPARTMENT:
        if not scope.department_ids or str(dept.id) not in scope.department_ids:
            return False
        return not scope.campus_ids or str(dept.campus_id) in scope.campus_ids
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        if not scope.department_ids and not scope.campus_ids:
            return False
        if scope.department_ids and str(dept.id) not in scope.department_ids:
            return False
        return not (scope.campus_ids and str(dept.campus_id) not in scope.campus_ids)
    return False


def filter_visits_by_scope(
    *,
    tenant_id: uuid.UUID,
    queryset: QuerySet[FacultyIndustryVisit],
    scope: ScopeResolver | None,
    caller_roles: Iterable[str] | None = None,
    caller_permissions: AbstractSet[str] | None = None,
    trusted_internal: bool = False,
) -> QuerySet[FacultyIndustryVisit]:
    """Enforce org placement & faculty self-ownership on FacultyIndustryVisit."""
    validated_tenant = require_matching_tenant(tenant_id)
    if trusted_internal:
        return queryset
    if scope is None:
        raise PermissionDeniedDomainError(
            "Institutional workspace scope is required for accessing industry visits."
        )
    self_only = is_visit_or_session_self_only(
        tenant_id=validated_tenant,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
    )
    if scope.scope_level == ScopeLevel.TENANT and not self_only:
        return queryset
    dept_qs = _visit_session_department_scope_ids(
        validated_tenant=validated_tenant,
        scope=scope,
        self_only=self_only,
    )
    if dept_qs is None:
        return queryset.none()
    scoped = queryset.filter(department_id__in=Subquery(dept_qs.values("id")))
    if self_only:
        scoped = scoped.filter(lead_faculty_membership_id=scope.membership.id)
    return scoped


def visit_allowed_in_scope(
    *,
    tenant_id: uuid.UUID,
    visit: FacultyIndustryVisit,
    scope: ScopeResolver | None,
    caller_roles: Iterable[str] | None = None,
    caller_permissions: AbstractSet[str] | None = None,
    trusted_internal: bool = False,
) -> bool:
    """Return True if caller may access this FacultyIndustryVisit under M6-PO-09-B."""
    validated_tenant = require_matching_tenant(tenant_id)
    if trusted_internal:
        return True
    if scope is None:
        return False
    self_only = is_visit_or_session_self_only(
        tenant_id=validated_tenant,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
    )
    if self_only and visit.lead_faculty_membership_id != scope.membership.id:
        return False
    if scope.scope_level == ScopeLevel.TENANT and not self_only:
        return True
    dept = (
        Department.objects.for_tenant(validated_tenant)
        .filter(id=visit.department_id)
        .first()
    )
    if dept is None:
        return False
    return _department_in_visit_session_scope(
        dept=dept, scope=scope, self_only=self_only
    )


def assert_visit_in_scope(
    *,
    tenant_id: uuid.UUID,
    visit: FacultyIndustryVisit,
    scope: ScopeResolver | None,
    caller_roles: Iterable[str] | None = None,
    caller_permissions: AbstractSet[str] | None = None,
    action_label: str = "This industry visit",
    trusted_internal: bool = False,
) -> None:
    """Fail closed if caller lacks M6-PO-09-B org or faculty self-ownership scope."""
    if scope is None and not trusted_internal:
        raise PermissionDeniedDomainError(
            f"Institutional workspace scope is required for {action_label}."
        )
    if not visit_allowed_in_scope(
        tenant_id=tenant_id,
        visit=visit,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
    ):
        raise PermissionDeniedDomainError(
            f"{action_label} lies outside your institutional or faculty scope."
        )


def get_visit_for_scope(
    *,
    tenant_id: uuid.UUID,
    visit_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_roles: Iterable[str] | None = None,
    caller_permissions: AbstractSet[str] | None = None,
    action_label: str = "This industry visit",
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> FacultyIndustryVisit:
    """Load tenant FacultyIndustryVisit and enforce org & faculty ownership scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    target_id = coerce_uuid(visit_id)
    qs = FacultyIndustryVisit.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    visit = qs.filter(id=target_id).first()
    if visit is None:
        raise ResourceNotFoundDomainError("Referenced industry visit was not found.")
    assert_visit_in_scope(
        tenant_id=validated_tenant,
        visit=visit,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
        action_label=action_label,
        trusted_internal=trusted_internal,
    )
    return cast(FacultyIndustryVisit, visit)


def filter_expert_sessions_by_scope(
    *,
    tenant_id: uuid.UUID,
    queryset: QuerySet[ExpertSession],
    scope: ScopeResolver | None,
    caller_roles: Iterable[str] | None = None,
    caller_permissions: AbstractSet[str] | None = None,
    trusted_internal: bool = False,
) -> QuerySet[ExpertSession]:
    """Enforce org placement & faculty self-coordination on ExpertSession."""
    validated_tenant = require_matching_tenant(tenant_id)
    if trusted_internal:
        return queryset
    if scope is None:
        raise PermissionDeniedDomainError(
            "Institutional workspace scope is required for accessing expert sessions."
        )
    self_only = is_visit_or_session_self_only(
        tenant_id=validated_tenant,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
    )
    if scope.scope_level == ScopeLevel.TENANT and not self_only:
        return queryset
    dept_qs = _visit_session_department_scope_ids(
        validated_tenant=validated_tenant,
        scope=scope,
        self_only=self_only,
    )
    if dept_qs is None:
        return queryset.none()
    scoped = queryset.filter(department_id__in=Subquery(dept_qs.values("id")))
    if self_only:
        scoped = scoped.filter(coordinator_membership_id=scope.membership.id)
    return scoped


def expert_session_allowed_in_scope(
    *,
    tenant_id: uuid.UUID,
    session: ExpertSession,
    scope: ScopeResolver | None,
    caller_roles: Iterable[str] | None = None,
    caller_permissions: AbstractSet[str] | None = None,
    trusted_internal: bool = False,
) -> bool:
    """Return True if caller may access this ExpertSession under M6-PO-09-B."""
    validated_tenant = require_matching_tenant(tenant_id)
    if trusted_internal:
        return True
    if scope is None:
        return False
    self_only = is_visit_or_session_self_only(
        tenant_id=validated_tenant,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
    )
    if self_only and session.coordinator_membership_id != scope.membership.id:
        return False
    if scope.scope_level == ScopeLevel.TENANT and not self_only:
        return True
    dept = (
        Department.objects.for_tenant(validated_tenant)
        .filter(id=session.department_id)
        .first()
    )
    if dept is None:
        return False
    return _department_in_visit_session_scope(
        dept=dept, scope=scope, self_only=self_only
    )


def assert_expert_session_in_scope(
    *,
    tenant_id: uuid.UUID,
    session: ExpertSession,
    scope: ScopeResolver | None,
    caller_roles: Iterable[str] | None = None,
    caller_permissions: AbstractSet[str] | None = None,
    action_label: str = "This expert session",
    trusted_internal: bool = False,
) -> None:
    """Fail closed if caller lacks M6-PO-09-B org or coordinator ownership scope."""
    if scope is None and not trusted_internal:
        raise PermissionDeniedDomainError(
            f"Institutional workspace scope is required for {action_label}."
        )
    if not expert_session_allowed_in_scope(
        tenant_id=tenant_id,
        session=session,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
    ):
        raise PermissionDeniedDomainError(
            f"{action_label} lies outside your institutional or faculty scope."
        )


def get_expert_session_for_scope(
    *,
    tenant_id: uuid.UUID,
    session_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_roles: Iterable[str] | None = None,
    caller_permissions: AbstractSet[str] | None = None,
    action_label: str = "This expert session",
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> ExpertSession:
    """Load tenant ExpertSession and enforce org & coordinator ownership scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    target_id = coerce_uuid(session_id)
    qs = ExpertSession.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    session = qs.filter(id=target_id).first()
    if session is None:
        raise ResourceNotFoundDomainError("Referenced expert session was not found.")
    assert_expert_session_in_scope(
        tenant_id=validated_tenant,
        session=session,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
        action_label=action_label,
        trusted_internal=trusted_internal,
    )
    return cast(ExpertSession, session)


def resolve_and_validate_non_inactive_company(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    action_label: str,
) -> Company:
    """Link any PROSPECT/ACTIVE active-tenant partner without CRM owner blocking."""
    from apps.industryops.enums import CompanyStatus

    validated_tenant = require_matching_tenant(tenant_id)
    company = (
        Company.objects.for_tenant(validated_tenant)
        .filter(id=coerce_uuid(company_id))
        .first()
    )
    if company is None:
        raise ValidationDomainError(
            "Referenced partner company does not belong to this institution.",
            field_errors={
                "company_id": [
                    {
                        "code": "NOT_FOUND",
                        "message": "Partner company not found in active tenant.",
                    }
                ]
            },
        )
    if company.status == CompanyStatus.INACTIVE:
        raise ValidationDomainError(
            f"{action_label} is prohibited for INACTIVE partner companies "
            "(M6-PO-09-E).",
            field_errors={
                "company_id": [
                    {
                        "code": "COMPANY_INACTIVE",
                        "message": (
                            "INACTIVE companies cannot receive new visits or "
                            "expert sessions."
                        ),
                    }
                ]
            },
        )
    return cast(Company, company)


def resolve_and_validate_visit_session_department(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID | None,
    scope: ScopeResolver | None,
    caller_roles: Iterable[str] | None = None,
    caller_permissions: AbstractSet[str] | None = None,
    trusted_internal: bool = False,
) -> Department:
    """Validate mandatory NOT NULL department_id against caller org scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    self_only = is_visit_or_session_self_only(
        tenant_id=validated_tenant,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
    )
    effective_dept_id = department_id
    if (
        not trusted_internal
        and effective_dept_id is None
        and scope is not None
        and len(scope.department_ids) == 1
        and (scope.scope_level == ScopeLevel.DEPARTMENT or self_only)
    ):
        effective_dept_id = coerce_uuid(scope.department_ids[0])

    if effective_dept_id is None:
        raise ValidationDomainError(
            "department_id is required.",
            field_errors={
                "department_id": [
                    {"code": "REQUIRED", "message": "Hosting department is required."}
                ]
            },
        )

    dept = (
        Department.objects.for_tenant(validated_tenant)
        .filter(id=coerce_uuid(effective_dept_id))
        .first()
    )
    if dept is None:
        raise ValidationDomainError(
            "Referenced department does not belong to this institution.",
            field_errors={
                "department_id": [
                    {
                        "code": "NOT_FOUND",
                        "message": "Department not found in active tenant.",
                    }
                ]
            },
        )
    if not trusted_internal:
        if scope is None:
            raise PermissionDeniedDomainError(
                "Institutional workspace scope is required for selecting departments."
            )
        if not _department_in_visit_session_scope(
            dept=dept, scope=scope, self_only=self_only
        ):
            raise PermissionDeniedDomainError(
                "Selected department lies outside your assigned institutional scope."
            )
    return cast(Department, dept)


def resolve_and_validate_visit_session_member(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID | None,
    actor_membership: Membership,
    scope: ScopeResolver | None,
    caller_roles: Iterable[str] | None = None,
    caller_permissions: AbstractSet[str] | None = None,
    field_name: str,
    field_label: str,
    trusted_internal: bool = False,
) -> Membership:
    """Validate active lead faculty / coordinator Membership without FacultyProfile."""
    validated_tenant = require_matching_tenant(tenant_id)
    self_only = is_visit_or_session_self_only(
        tenant_id=validated_tenant,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
    )
    effective_member_id = membership_id
    if effective_member_id is None:
        effective_member_id = actor_membership.id

    if (
        not trusted_internal
        and self_only
        and scope is not None
        and coerce_uuid(effective_member_id) != scope.membership.id
    ):
        raise PermissionDeniedDomainError(
            "Callers without HOD/officer oversight may only assign themselves as "
            f"{field_label}."
        )

    member = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=coerce_uuid(effective_member_id),
        field_label=field_label,
    )
    if not trusted_internal:
        if scope is None:
            raise PermissionDeniedDomainError(
                f"Institutional workspace scope is required to assign {field_label}."
            )
        if not self_only and scope.scope_level == ScopeLevel.CAMPUS:
            dept_campus_ok = False
            if member.primary_campus_id is not None:
                dept_campus_ok = str(member.primary_campus_id) in scope.campus_ids
            elif member.primary_department_id is not None:
                dept_campus_id = (
                    Department.objects.for_tenant(validated_tenant)
                    .filter(id=member.primary_department_id)
                    .values_list("campus_id", flat=True)
                    .first()
                )
                dept_campus_ok = (
                    dept_campus_id is not None
                    and str(dept_campus_id) in scope.campus_ids
                )
            if not dept_campus_ok:
                raise PermissionDeniedDomainError(
                    f"Selected {field_label} lies outside your assigned campus scope."
                )
        elif (
            not self_only
            and scope.scope_level == ScopeLevel.DEPARTMENT
            and (
                member.primary_department_id is None
                or not scope.department_ids
                or str(member.primary_department_id) not in scope.department_ids
            )
        ):
            raise PermissionDeniedDomainError(
                f"Selected {field_label} lies outside your assigned department scope."
            )
    return member


# ---------------------------------------------------------------------------
# M6.6 Stage 1: SponsoredProject Hybrid Organizational Scope & SOW Boundaries
# ---------------------------------------------------------------------------


def assert_no_owned_only_sponsored_project_scope(
    *,
    scope: ScopeResolver | None,
    action_label: str,
    trusted_internal: bool = False,
) -> None:
    """Enforce fail-closed non-OWNED_ONLY rule for SponsoredProject workflows."""
    if trusted_internal:
        return
    if scope is None:
        raise PermissionDeniedDomainError(
            f"{action_label} requires an institutional workspace scope."
        )
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        raise PermissionDeniedDomainError(
            f"{action_label} is denied for OWNED_ONLY callers under M6-PO-10-A2/B1."
        )


def filter_sponsored_projects_by_scope(
    *,
    tenant_id: uuid.UUID,
    queryset: QuerySet[SponsoredProject],
    scope: ScopeResolver | None,
    trusted_internal: bool = False,
) -> QuerySet[SponsoredProject]:
    """Apply fail-closed hybrid org scope filtering to SponsoredProjects (M6-PO-10-B1).

    - TENANT: institution-wide `(NULL, NULL)`, campus, and department sponsorships.
    - CAMPUS: `campus_id IN scope.campus_ids` (`NULL` never visible).
    - DEPARTMENT: `department_id IN scope.department_ids` (+ campus check if set).
    - OWNED_ONLY: denied with 403 (`PermissionDeniedDomainError`).
    """
    require_matching_tenant(tenant_id)
    if trusted_internal:
        return queryset
    assert_no_owned_only_sponsored_project_scope(
        scope=scope,
        action_label="Accessing sponsored projects",
    )
    assert scope is not None
    return _filter_hybrid_org_queryset(
        queryset=queryset,
        scope=scope,
        allow_owned_only=False,
    )


def sponsored_project_allowed_in_scope(
    *, sponsored_project: SponsoredProject, scope: ScopeResolver
) -> bool:
    """Return True iff `sponsored_project` satisfies strict M6-PO-10-B1 scope."""
    return _hybrid_org_allowed_in_scope(
        campus_id=sponsored_project.campus_id,
        department_id=sponsored_project.department_id,
        scope=scope,
        allow_owned_only=False,
    )


def assert_sponsored_project_in_scope(
    *,
    tenant_id: uuid.UUID,
    sponsored_project: SponsoredProject,
    scope: ScopeResolver | None,
    action_label: str = "This sponsored project",
    trusted_internal: bool = False,
) -> None:
    """Enforce tenant equality and M6-PO-10-B1 scope on a SponsoredProject."""
    validated_tenant = require_matching_tenant(tenant_id)
    if coerce_uuid(sponsored_project.tenant_id) != validated_tenant:
        raise ResourceNotFoundDomainError("Referenced sponsored project was not found.")
    if trusted_internal:
        return
    assert_no_owned_only_sponsored_project_scope(
        scope=scope,
        action_label=action_label,
    )
    assert scope is not None
    if not sponsored_project_allowed_in_scope(
        sponsored_project=sponsored_project,
        scope=scope,
    ):
        raise PermissionDeniedDomainError(
            f"{action_label} lies outside your institutional organizational scope."
        )


def get_sponsored_project_for_scope(
    *,
    tenant_id: uuid.UUID,
    sponsored_project_id: uuid.UUID,
    scope: ScopeResolver | None,
    action_label: str = "This sponsored project",
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> SponsoredProject:
    """Load tenant SponsoredProject (optionally SELECT FOR UPDATE) and enforce scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_no_owned_only_sponsored_project_scope(
        scope=scope,
        action_label=action_label,
        trusted_internal=trusted_internal,
    )
    target_id = coerce_uuid(sponsored_project_id)
    qs = SponsoredProject.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    project = qs.filter(id=target_id).first()
    if project is None:
        raise ResourceNotFoundDomainError("Referenced sponsored project was not found.")
    assert_sponsored_project_in_scope(
        tenant_id=validated_tenant,
        sponsored_project=project,
        scope=scope,
        action_label=action_label,
        trusted_internal=trusted_internal,
    )
    return cast(SponsoredProject, project)


def resolve_and_validate_sponsored_project_hierarchy(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
    scope: ScopeResolver | None,
    trusted_internal: bool = False,
    auto_default_from_scope: bool = True,
) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """Validate `(campus_id, department_id)` placement for SponsoredProject."""
    return _resolve_and_validate_hybrid_org_hierarchy(
        tenant_id=tenant_id,
        campus_id=campus_id,
        department_id=department_id,
        scope=scope,
        entity_singular="sponsored project",
        entity_plural="sponsored projects",
        deny_owned_only=True,
        trusted_internal=trusted_internal,
        auto_default_from_scope=auto_default_from_scope,
    )


def validate_sponsored_project_research_project_scope_match(
    *,
    sponsorship_campus_id: uuid.UUID | None,
    sponsorship_department_id: uuid.UUID | None,
    research_project_campus_id: uuid.UUID | None,
    research_project_department_id: uuid.UUID | None,
) -> None:
    """Enforce exact `(campus_id, department_id)` match across linked project."""
    sp_cid = (
        coerce_uuid(sponsorship_campus_id)
        if sponsorship_campus_id is not None
        else None
    )
    sp_did = (
        coerce_uuid(sponsorship_department_id)
        if sponsorship_department_id is not None
        else None
    )
    rp_cid = (
        coerce_uuid(research_project_campus_id)
        if research_project_campus_id is not None
        else None
    )
    rp_did = (
        coerce_uuid(research_project_department_id)
        if research_project_department_id is not None
        else None
    )
    if (sp_cid, sp_did) != (rp_cid, rp_did):
        raise ValidationDomainError(
            "Linked ResearchProject organizational scope must match SponsoredProject "
            "organizational scope exactly.",
            field_errors={
                "research_project_id": [
                    {
                        "code": "SCOPE_MISMATCH",
                        "message": (
                            "Research project campus and department must match the "
                            "sponsored project organizational scope."
                        ),
                    }
                ]
            },
        )


def validate_mou_encloses_org_scope(
    *,
    mou_campus_id: uuid.UUID | None,
    mou_department_id: uuid.UUID | None,
    target_campus_id: uuid.UUID | None,
    target_department_id: uuid.UUID | None,
    entity_label: str = "sponsored project",
) -> None:
    """Enforce M6-PO-10-B1/B2: optional linked MoU scope encloses target entity."""
    m_cid = coerce_uuid(mou_campus_id) if mou_campus_id is not None else None
    m_did = coerce_uuid(mou_department_id) if mou_department_id is not None else None
    t_cid = coerce_uuid(target_campus_id) if target_campus_id is not None else None
    t_did = (
        coerce_uuid(target_department_id) if target_department_id is not None else None
    )

    if m_did is not None and m_cid is None:
        raise ValidationDomainError(
            "Linked MoU has invalid organizational scope.",
            field_errors={
                "mou_id": [
                    {
                        "code": "INVALID_MOU_SCOPE",
                        "message": "MoU specifies a department without a campus.",
                    }
                ]
            },
        )

    if m_cid is None and m_did is None:
        return

    if m_did is None:
        if t_cid != m_cid:
            raise ValidationDomainError(
                f"Campus-scoped MoU cannot enclose a {entity_label} outside "
                "that campus.",
                field_errors={
                    "mou_id": [
                        {
                            "code": "SCOPE_MISMATCH",
                            "message": (
                                "Linked MoU campus scope must enclose the "
                                f"{entity_label}."
                            ),
                        }
                    ]
                },
            )
        return

    if (t_cid, t_did) != (m_cid, m_did):
        raise ValidationDomainError(
            f"Department-scoped MoU only encloses {entity_label}s in the same "
            "department.",
            field_errors={
                "mou_id": [
                    {
                        "code": "SCOPE_MISMATCH",
                        "message": (
                            "Linked MoU department scope must enclose the "
                            f"{entity_label}."
                        ),
                    }
                ]
            },
        )


def validate_mou_encloses_sponsored_project_scope(
    *,
    mou_campus_id: uuid.UUID | None,
    mou_department_id: uuid.UUID | None,
    sponsorship_campus_id: uuid.UUID | None,
    sponsorship_department_id: uuid.UUID | None,
) -> None:
    """Enforce M6-PO-10-B1: optional linked MoU scope encloses SponsoredProject."""
    validate_mou_encloses_org_scope(
        mou_campus_id=mou_campus_id,
        mou_department_id=mou_department_id,
        target_campus_id=sponsorship_campus_id,
        target_department_id=sponsorship_department_id,
        entity_label="sponsored project",
    )


# ---------------------------------------------------------------------------
# M6.6 Stage 2B: CollaborationOutcome Scoped Read/Write RBAC & D-07 Hybrid Org
# ---------------------------------------------------------------------------


def has_outcome_read_permission(caller_permissions: AbstractSet[str] | None) -> bool:
    """Return True iff caller meets M6-PO-10-A3 CollaborationOutcome read RBAC."""
    if caller_permissions is None:
        return False
    if "industryops.outcomes.manage" in caller_permissions:
        return True
    if OUTCOME_COMPOSITE_READ_ANCHOR_PERMISSION not in caller_permissions:
        return False
    return any(
        code in caller_permissions
        for code in OUTCOME_COMPOSITE_READ_SECONDARY_PERMISSIONS
    )


def assert_can_read_outcomes(
    caller_permissions: AbstractSet[str] | None,
    *,
    detail: str = (
        "Viewing collaboration outcomes requires industryops.outcomes.manage or "
        "authorized research verification / audit analytics oversight."
    ),
    trusted_internal: bool = False,
) -> None:
    """Fail-closed guard enforcing M6-PO-10-A3 read RBAC separation."""
    if trusted_internal:
        return
    if not has_outcome_read_permission(caller_permissions):
        raise PermissionDeniedDomainError(detail)


def has_industryops_dashboard_permission(
    caller_permissions: AbstractSet[str] | None,
) -> bool:
    """Return True iff caller holds M6.7 composite RBAC (GOV-015 disabled)."""
    if caller_permissions is None:
        return False
    if INDUSTRYOPS_DASHBOARD_ANCHOR_PERMISSION not in caller_permissions:
        return False
    return any(
        code in caller_permissions for code in INDUSTRYOPS_DASHBOARD_ANY_PERMISSIONS
    )


def assert_can_view_industryops_dashboard(
    caller_permissions: AbstractSet[str] | None,
    *,
    detail: str = (
        "Viewing the IndustryOps dashboard requires analytics.dashboard.view "
        "and at least one industryops permission."
    ),
    trusted_internal: bool = False,
) -> None:
    """Fail-closed guard enforcing M6.7 composite dashboard RBAC."""
    if trusted_internal:
        return
    if not has_industryops_dashboard_permission(caller_permissions):
        raise PermissionDeniedDomainError(detail)


def assert_no_owned_only_outcome_scope(
    *,
    scope: ScopeResolver | None,
    action_label: str,
    trusted_internal: bool = False,
) -> None:
    """Enforce fail-closed non-OWNED_ONLY rule for CollaborationOutcome workflows."""
    if trusted_internal:
        return
    if scope is None:
        raise PermissionDeniedDomainError(
            f"{action_label} requires an institutional workspace scope."
        )
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        raise PermissionDeniedDomainError(
            f"{action_label} is denied for OWNED_ONLY callers under M6-PO-10-A3/B2."
        )


def filter_outcomes_by_scope(
    *,
    tenant_id: uuid.UUID,
    queryset: QuerySet[CollaborationOutcome],
    scope: ScopeResolver | None,
    trusted_internal: bool = False,
) -> QuerySet[CollaborationOutcome]:
    """Apply fail-closed hybrid org scope filtering to CollaborationOutcomes."""
    require_matching_tenant(tenant_id)
    if trusted_internal:
        return queryset
    assert_no_owned_only_outcome_scope(
        scope=scope,
        action_label="Accessing collaboration outcomes",
    )
    assert scope is not None
    return _filter_hybrid_org_queryset(
        queryset=queryset,
        scope=scope,
        allow_owned_only=False,
    )


def outcome_allowed_in_scope(
    *, outcome: CollaborationOutcome, scope: ScopeResolver
) -> bool:
    """Return True iff `outcome` satisfies strict M6-PO-10-B2 scope."""
    return _hybrid_org_allowed_in_scope(
        campus_id=outcome.campus_id,
        department_id=outcome.department_id,
        scope=scope,
        allow_owned_only=False,
    )


def assert_outcome_in_scope(
    *,
    tenant_id: uuid.UUID,
    outcome: CollaborationOutcome,
    scope: ScopeResolver | None,
    action_label: str = "This collaboration outcome",
    trusted_internal: bool = False,
) -> None:
    """Enforce tenant equality and M6-PO-10-B2 scope on a CollaborationOutcome."""
    validated_tenant = require_matching_tenant(tenant_id)
    if coerce_uuid(outcome.tenant_id) != validated_tenant:
        raise ResourceNotFoundDomainError(
            "Referenced collaboration outcome was not found."
        )
    if trusted_internal:
        return
    assert_no_owned_only_outcome_scope(
        scope=scope,
        action_label=action_label,
    )
    assert scope is not None
    if not outcome_allowed_in_scope(outcome=outcome, scope=scope):
        raise PermissionDeniedDomainError(
            f"{action_label} lies outside your institutional organizational scope."
        )


def get_outcome_for_scope(
    *,
    tenant_id: uuid.UUID,
    outcome_id: uuid.UUID,
    scope: ScopeResolver | None,
    action_label: str = "This collaboration outcome",
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> CollaborationOutcome:
    """Load tenant CollaborationOutcome (optionally FOR UPDATE) and enforce scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_no_owned_only_outcome_scope(
        scope=scope,
        action_label=action_label,
        trusted_internal=trusted_internal,
    )
    target_id = coerce_uuid(outcome_id)
    qs = CollaborationOutcome.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    outcome = qs.filter(id=target_id).first()
    if outcome is None:
        raise ResourceNotFoundDomainError(
            "Referenced collaboration outcome was not found."
        )
    assert_outcome_in_scope(
        tenant_id=validated_tenant,
        outcome=outcome,
        scope=scope,
        action_label=action_label,
        trusted_internal=trusted_internal,
    )
    return cast(CollaborationOutcome, outcome)


def resolve_and_validate_outcome_hierarchy(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
    scope: ScopeResolver | None,
    trusted_internal: bool = False,
    auto_default_from_scope: bool = False,
) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """Validate `(campus_id, department_id)` placement for CollaborationOutcome."""
    return _resolve_and_validate_hybrid_org_hierarchy(
        tenant_id=tenant_id,
        campus_id=campus_id,
        department_id=department_id,
        scope=scope,
        entity_singular="collaboration outcome",
        entity_plural="collaboration outcomes",
        deny_owned_only=True,
        trusted_internal=trusted_internal,
        auto_default_from_scope=auto_default_from_scope,
    )


def validate_mou_encloses_outcome_scope(
    *,
    mou_campus_id: uuid.UUID | None,
    mou_department_id: uuid.UUID | None,
    outcome_campus_id: uuid.UUID | None,
    outcome_department_id: uuid.UUID | None,
) -> None:
    """Enforce M6-PO-10-B2-C1: optional MoU scope encloses CollaborationOutcome."""
    validate_mou_encloses_org_scope(
        mou_campus_id=mou_campus_id,
        mou_department_id=mou_department_id,
        target_campus_id=outcome_campus_id,
        target_department_id=outcome_department_id,
        entity_label="collaboration outcome",
    )


def validate_outcome_link_scope_match(
    *,
    field_name: str,
    entity_label: str,
    outcome_campus_id: uuid.UUID | None,
    outcome_department_id: uuid.UUID | None,
    link_campus_id: uuid.UUID | None,
    link_department_id: uuid.UUID | None,
) -> None:
    """Enforce M6-PO-10-B2-C1 single-scope consistency with a linked entity."""
    out_pair = (
        coerce_uuid(outcome_campus_id) if outcome_campus_id is not None else None,
        coerce_uuid(outcome_department_id)
        if outcome_department_id is not None
        else None,
    )
    link_pair = (
        coerce_uuid(link_campus_id) if link_campus_id is not None else None,
        coerce_uuid(link_department_id) if link_department_id is not None else None,
    )
    if out_pair != link_pair:
        raise ValidationDomainError(
            f"Linked {entity_label} organizational scope conflicts with collaboration "
            "outcome organizational scope (M6-PO-10-B2-C1).",
            field_errors={
                field_name: [
                    {
                        "code": "SCOPE_MISMATCH",
                        "message": (
                            f"{entity_label} campus and department must match the "
                            "collaboration outcome organizational scope."
                        ),
                    }
                ]
            },
        )
