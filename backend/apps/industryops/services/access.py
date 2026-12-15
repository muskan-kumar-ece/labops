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
from apps.industryops.models import Company
from apps.organizations.models import Membership, MembershipStatus, ScopeLevel
from apps.permissions.evaluator import ScopeResolver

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

__all__ = [
    "COMPANY_DOCUMENT_VIEW_PERMISSIONS",
    "COMPANY_DOCUMENT_WRITE_PERMISSIONS",
    "COMPANY_VIEW_PERMISSIONS",
    "COMPANY_WRITE_PERMISSIONS",
    "assert_company_in_scope",
    "assert_expected_updated_at",
    "assert_has_any_permission",
    "company_allowed_in_scope",
    "filter_companies_by_scope",
    "filter_members_owned_scope_placement",
    "get_company_for_scope",
    "mask_contact_audit_changes",
    "require_active_membership",
    "require_matching_tenant",
    "require_writable_subscription",
    "resolve_and_validate_owner_membership",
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
