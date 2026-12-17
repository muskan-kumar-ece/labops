"""IndustryOps M6.4 internship lifecycle, capacity locks & Beat deadline alerts."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Set as AbstractSet
from datetime import date, datetime, timedelta
from typing import Any, Final, cast

from django.db import IntegrityError, transaction

from apps.accounts.models import UserStatus
from apps.audit.services import AuditService
from apps.core.exceptions import (
    LabOpsAPIError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import tenant_context
from apps.industryops.enums import (
    CompanyStatus,
    InternshipApplicationStatus,
    InternshipOpportunityStatus,
    InternshipSourceChannel,
    StudentInternshipStatus,
)
from apps.industryops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.industryops.models import (
    Company,
    InternshipApplication,
    InternshipOpportunity,
    StudentInternship,
)
from apps.industryops.services.access import (
    INTERNSHIP_MANAGE_PERMISSIONS,
    assert_gov024_internship_onboarding_cleared,
    assert_has_any_permission,
    assert_no_owned_only_internship_scope,
    get_company_for_scope,
    get_internship_application_for_scope,
    get_internship_opportunity_for_scope,
    get_mou_for_scope,
    get_student_internship_for_scope,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
    resolve_and_validate_internship_department,
    resolve_industryops_members_with_any_permission,
    run_model_clean,
)
from apps.industryops.services.documents import (
    validate_internship_certificate_pdf_for_linking,
)
from apps.industryops.services.mous import resolve_tenant_local_today
from apps.organizations.models import (
    Department,
    Membership,
    MembershipStatus,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.outbox.models import OutboxEvent
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import MembershipRole, Role
from apps.researchops.selectors import get_student_profile_for_industryops
from config.db_routers import platform_admin_db_context

logger = logging.getLogger("labops.industryops.internships")

MAX_OPPORTUNITY_TITLE_LENGTH: Final[int] = 200
MAX_INTERNSHIP_ROLE_TITLE_LENGTH: Final[int] = 160
DEFAULT_INTERNSHIP_DEADLINE_SWEEP_BATCH_SIZE: Final[int] = 200
INTERNSHIP_DEADLINE_WINDOW_DAYS: Final[int] = 3
INTERNSHIP_ALERT_ROLE_SLUGS: Final[tuple[str, ...]] = (
    "placement_officer",
    "industry_relations_officer",
)

ALLOWED_APPLICATION_TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    InternshipApplicationStatus.APPLIED: frozenset(
        {
            InternshipApplicationStatus.SHORTLISTED,
            InternshipApplicationStatus.REJECTED,
            InternshipApplicationStatus.WITHDRAWN,
        }
    ),
    InternshipApplicationStatus.SHORTLISTED: frozenset(
        {
            InternshipApplicationStatus.SELECTED,
            InternshipApplicationStatus.REJECTED,
            InternshipApplicationStatus.WITHDRAWN,
        }
    ),
    InternshipApplicationStatus.SELECTED: frozenset(),
    InternshipApplicationStatus.REJECTED: frozenset(),
    InternshipApplicationStatus.WITHDRAWN: frozenset(),
}

TERMINAL_APPLICATION_STATUSES: Final[frozenset[str]] = frozenset(
    {
        InternshipApplicationStatus.SELECTED,
        InternshipApplicationStatus.REJECTED,
        InternshipApplicationStatus.WITHDRAWN,
    }
)

ALLOWED_STUDENT_INTERNSHIP_TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    StudentInternshipStatus.OFFERED: frozenset(
        {
            StudentInternshipStatus.IN_PROGRESS,
            StudentInternshipStatus.DROPPED,
        }
    ),
    StudentInternshipStatus.IN_PROGRESS: frozenset(
        {
            StudentInternshipStatus.COMPLETED,
            StudentInternshipStatus.DROPPED,
        }
    ),
    StudentInternshipStatus.COMPLETED: frozenset(),
    StudentInternshipStatus.DROPPED: frozenset(),
}

TERMINAL_STUDENT_INTERNSHIP_STATUSES: Final[frozenset[str]] = frozenset(
    {
        StudentInternshipStatus.COMPLETED,
        StudentInternshipStatus.DROPPED,
    }
)

__all__ = [
    "ALLOWED_APPLICATION_TRANSITIONS",
    "ALLOWED_STUDENT_INTERNSHIP_TRANSITIONS",
    "DEFAULT_INTERNSHIP_DEADLINE_SWEEP_BATCH_SIZE",
    "INTERNSHIP_ALERT_ROLE_SLUGS",
    "INTERNSHIP_DEADLINE_WINDOW_DAYS",
    "MAX_INTERNSHIP_ROLE_TITLE_LENGTH",
    "MAX_OPPORTUNITY_TITLE_LENGTH",
    "TERMINAL_APPLICATION_STATUSES",
    "TERMINAL_STUDENT_INTERNSHIP_STATUSES",
    "create_internship_application",
    "create_internship_opportunity",
    "create_student_internship",
    "internship_deadline_idempotency_key",
    "resolve_internship_deadline_recipients",
    "run_daily_internship_deadline_sweep",
    "update_internship_application",
    "update_internship_opportunity",
    "update_student_internship",
]


def internship_deadline_idempotency_key(
    *,
    opportunity_id: uuid.UUID,
    application_deadline: date,
) -> str:
    """Return canonical M6-PO-02 3-day alert key int_dl:{id}:{date}:3d."""
    return f"int_dl:{opportunity_id}:{application_deadline.isoformat()}:3d"


def _assert_expected_timestamp(
    *,
    current_updated_at: datetime,
    expected_updated_at: datetime | None,
    resource_label: str,
) -> None:
    if expected_updated_at is None:
        return
    if current_updated_at != expected_updated_at:
        raise LabOpsAPIError(
            f"{resource_label} was modified by another request. "
            "Refresh and retry cleanly.",
            code="CONFLICT",
            status_code=409,
        )


def _validate_strict_int(
    value: Any,
    *,
    field_name: str,
    min_value: int,
    allow_none: bool = False,
) -> int | None:
    if value is None:
        if allow_none:
            return None
        raise ValidationDomainError(f"{field_name} is required.")
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationDomainError(f"{field_name} must be an integer.")
    if value < min_value:
        raise ValidationDomainError(f"{field_name} must be >= {min_value}.")
    return int(value)


def _assert_company_open_for_new_internship_work(
    *, company: Company, action_label: str
) -> None:
    if company.status == CompanyStatus.INACTIVE:
        raise ValidationDomainError(
            f"{action_label} is prohibited for INACTIVE partner companies (M6-PO-08-D)."
        )


def _count_occupied_openings_locked(
    *, tenant_id: uuid.UUID, opportunity_id: uuid.UUID
) -> int:
    """Count occupied slots under opp row lock without inventing release."""
    selected_apps = (
        InternshipApplication.objects.for_tenant(tenant_id)
        .filter(
            opportunity_id=opportunity_id,
            status=InternshipApplicationStatus.SELECTED,
        )
        .count()
    )
    standalone_internships = (
        StudentInternship.objects.for_tenant(tenant_id)
        .filter(
            opportunity_id=opportunity_id,
            application_id__isnull=True,
        )
        .count()
    )
    return int(selected_apps + standalone_internships)


def _validate_optional_mou_for_opportunity(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    mou_id: uuid.UUID | None,
    scope: ScopeResolver | None,
    trusted_internal: bool,
) -> uuid.UUID | None:
    if mou_id is None:
        return None
    mou = get_mou_for_scope(
        tenant_id=tenant_id,
        mou_id=mou_id,
        scope=scope,
        action_label="Linking this MoU to an internship opportunity",
        trusted_internal=trusted_internal,
    )
    if mou.company_id != company_id:
        raise ValidationDomainError(
            "Selected MoU belongs to a different partner company."
        )
    return mou.id


def create_internship_opportunity(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    title: str,
    created_by_membership_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID | None,
    description: str = "",
    mou_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    department_provided: bool = False,
    openings_count: int = 1,
    stipend_paise: int | None = None,
    application_deadline: date | None = None,
    status: str = InternshipOpportunityStatus.OPEN,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> InternshipOpportunity:
    """Create an INTERNAL_OFFICER internship opening for a non-INACTIVE company."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_MANAGE_PERMISSIONS,
        detail=(
            "Creating internship opportunities requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=created_by_membership_id,
        field_label="Creator membership",
    )
    assert_no_owned_only_internship_scope(
        scope=scope,
        action_label="Creating internship opportunities",
        trusted_internal=trusted_internal,
    )
    validated_openings = _validate_strict_int(
        openings_count, field_name="openings_count", min_value=1
    )
    validated_stipend = _validate_strict_int(
        stipend_paise, field_name="stipend_paise", min_value=0, allow_none=True
    )
    if status != InternshipOpportunityStatus.OPEN:
        raise ValidationDomainError(
            "New internship opportunities must start in OPEN status."
        )

    with transaction.atomic():
        company = get_company_for_scope(
            tenant_id=validated_tenant,
            company_id=company_id,
            scope=scope,
            action_label="Creating internship opportunities for this company",
            trusted_internal=trusted_internal,
        )
        _assert_company_open_for_new_internship_work(
            company=company,
            action_label="Creating internship opportunities",
        )
        validated_mou_id = _validate_optional_mou_for_opportunity(
            tenant_id=validated_tenant,
            company_id=company.id,
            mou_id=mou_id,
            scope=scope,
            trusted_internal=trusted_internal,
        )
        dept = resolve_and_validate_internship_department(
            tenant_id=validated_tenant,
            department_id=department_id,
            department_provided=department_provided,
            scope=scope,
            trusted_internal=trusted_internal,
        )
        opp = InternshipOpportunity(
            tenant_id=validated_tenant,
            company_id=company.id,
            mou_id=validated_mou_id,
            department_id=dept.id if dept is not None else None,
            title=title,
            description=description,
            openings_count=cast(int, validated_openings),
            stipend_paise=validated_stipend,
            application_deadline=application_deadline,
            source_channel=InternshipSourceChannel.INTERNAL_OFFICER,
            status=InternshipOpportunityStatus.OPEN,
            created_by_membership_id=actor.id,
        )
        run_model_clean(opp)
        opp.save()

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.internship_opportunity.created",
            resource_type="internship_opportunity",
            resource_id=opp.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "company_id": str(opp.company_id),
                "department_id": str(opp.department_id)
                if opp.department_id is not None
                else None,
                "mou_id": str(opp.mou_id) if opp.mou_id is not None else None,
                "openings_count": opp.openings_count,
                "status": opp.status,
                "application_deadline": opp.application_deadline.isoformat()
                if opp.application_deadline is not None
                else None,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return opp


def update_internship_opportunity(
    *,
    tenant_id: uuid.UUID,
    opportunity_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID | None,
    actor_membership_id: uuid.UUID,
    title: str | None = None,
    description: str | None = None,
    mou_id: uuid.UUID | None = None,
    mou_provided: bool = False,
    department_id: uuid.UUID | None = None,
    department_provided: bool = False,
    openings_count: int | None = None,
    stipend_paise: int | None = None,
    stipend_provided: bool = False,
    application_deadline: date | None = None,
    deadline_provided: bool = False,
    status: str | None = None,
    expected_updated_at: datetime | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> InternshipOpportunity:
    """Update an internship opening, handle FILLED/CLOSED -> OPEN reopen & locks."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_MANAGE_PERMISSIONS,
        detail=(
            "Updating internship opportunities requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )
    assert_no_owned_only_internship_scope(
        scope=scope,
        action_label="Updating internship opportunities",
        trusted_internal=trusted_internal,
    )

    with transaction.atomic():
        opp = get_internship_opportunity_for_scope(
            tenant_id=validated_tenant,
            opportunity_id=opportunity_id,
            scope=scope,
            action_label="Updating this internship opportunity",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        _assert_expected_timestamp(
            current_updated_at=opp.updated_at,
            expected_updated_at=expected_updated_at,
            resource_label="Internship opportunity",
        )
        if opp.status == InternshipOpportunityStatus.CANCELLED:
            raise InvalidStateTransitionError(
                "Cancelled internship opportunities are terminal and locked."
            )

        changed_fields: dict[str, Any] = {}
        occupied = _count_occupied_openings_locked(
            tenant_id=validated_tenant, opportunity_id=opp.id
        )

        if title is not None:
            opp.title = title
            changed_fields["title_updated"] = True
        if description is not None:
            opp.description = description
            changed_fields["description_updated"] = True
        if mou_provided:
            opp.mou_id = _validate_optional_mou_for_opportunity(
                tenant_id=validated_tenant,
                company_id=opp.company_id,
                mou_id=mou_id,
                scope=scope,
                trusted_internal=trusted_internal,
            )
            changed_fields["mou_id"] = str(opp.mou_id) if opp.mou_id else None
        if department_provided:
            dept = resolve_and_validate_internship_department(
                tenant_id=validated_tenant,
                department_id=department_id,
                department_provided=True,
                scope=scope,
                trusted_internal=trusted_internal,
            )
            opp.department_id = dept.id if dept is not None else None
            changed_fields["department_id"] = (
                str(opp.department_id) if opp.department_id else None
            )
        if stipend_provided:
            opp.stipend_paise = _validate_strict_int(
                stipend_paise, field_name="stipend_paise", min_value=0, allow_none=True
            )
            changed_fields["stipend_paise"] = opp.stipend_paise
        if deadline_provided:
            opp.application_deadline = application_deadline
            changed_fields["application_deadline"] = (
                opp.application_deadline.isoformat()
                if opp.application_deadline is not None
                else None
            )
        if openings_count is not None:
            new_openings = cast(
                int,
                _validate_strict_int(
                    openings_count, field_name="openings_count", min_value=1
                ),
            )
            if new_openings < occupied:
                raise InvalidStateTransitionError(
                    f"openings_count ({new_openings}) cannot be lowered below "
                    f"already occupied slots ({occupied})."
                )
            opp.openings_count = new_openings
            changed_fields["openings_count"] = new_openings

        prior_status = opp.status
        if status is not None:
            if status not in InternshipOpportunityStatus.values:
                raise ValidationDomainError(
                    f"Unsupported opportunity status '{status}'."
                )
            if status != prior_status:
                if status == InternshipOpportunityStatus.FILLED:
                    if occupied < opp.openings_count:
                        raise InvalidStateTransitionError(
                            "Opportunity cannot be manually marked FILLED while "
                            "unfilled openings remain."
                        )
                elif status == InternshipOpportunityStatus.OPEN:
                    company = (
                        Company.objects.for_tenant(validated_tenant)
                        .filter(id=opp.company_id)
                        .first()
                    )
                    if company is None:
                        raise ResourceNotFoundDomainError(
                            "Referenced partner company was not found."
                        )
                    _assert_company_open_for_new_internship_work(
                        company=company,
                        action_label="Reopening internship opportunities",
                    )
                    if occupied >= opp.openings_count:
                        raise InvalidStateTransitionError(
                            "Cannot reopen opportunity while all openings_count slots "
                            "are filled; increase openings_count to add capacity."
                        )
                opp.status = status
                changed_fields["status_from"] = prior_status
                changed_fields["status_to"] = status
        elif (
            opp.status == InternshipOpportunityStatus.OPEN
            and occupied >= opp.openings_count
        ):
            opp.status = InternshipOpportunityStatus.FILLED
            changed_fields["status_from"] = prior_status
            changed_fields["status_to"] = InternshipOpportunityStatus.FILLED

        run_model_clean(opp)
        opp.save()

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.internship_opportunity.updated",
            resource_type="internship_opportunity",
            resource_id=opp.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=changed_fields,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return opp


def _create_internship_application_unlocked(
    *,
    tenant_id: uuid.UUID,
    opportunity_id: uuid.UUID,
    student_profile_id: uuid.UUID,
    recorded_by_membership_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID | None,
    notes: str = "",
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> InternshipApplication:
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_MANAGE_PERMISSIONS,
        detail=(
            "Nominating students for internships requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=recorded_by_membership_id,
        field_label="Recording officer membership",
    )
    assert_no_owned_only_internship_scope(
        scope=scope,
        action_label="Creating internship applications",
        trusted_internal=trusted_internal,
    )

    with transaction.atomic():
        opp = get_internship_opportunity_for_scope(
            tenant_id=validated_tenant,
            opportunity_id=opportunity_id,
            scope=scope,
            action_label="Nominating students for this internship opportunity",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        company = (
            Company.objects.for_tenant(validated_tenant)
            .filter(id=opp.company_id)
            .first()
        )
        if company is None:
            raise ResourceNotFoundDomainError(
                "Referenced partner company was not found."
            )
        _assert_company_open_for_new_internship_work(
            company=company,
            action_label="Nominating students",
        )
        if opp.status != InternshipOpportunityStatus.OPEN:
            raise InvalidStateTransitionError(
                f"Cannot nominate students while opportunity status is '{opp.status}'."
            )

        student = get_student_profile_for_industryops(
            tenant_id=validated_tenant,
            student_profile_id=student_profile_id,
            scope=scope,
            allow_withdrawn=False,
            trusted_internal=trusted_internal,
        )
        if (
            InternshipApplication.objects.for_tenant(validated_tenant)
            .filter(opportunity_id=opp.id, student_profile_id=student.id)
            .exists()
        ):
            raise DuplicateResourceError(
                "This student is already nominated for this internship opportunity."
            )

        app_row = InternshipApplication(
            tenant_id=validated_tenant,
            opportunity_id=opp.id,
            student_profile_id=student.id,
            status=InternshipApplicationStatus.APPLIED,
            recorded_by_membership_id=actor.id,
            notes=notes,
        )
        run_model_clean(app_row)
        try:
            with transaction.atomic():
                app_row.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "This student is already nominated for this internship opportunity."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.internship_application.created",
            resource_type="internship_application",
            resource_id=app_row.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "opportunity_id": str(app_row.opportunity_id),
                "student_profile_id": str(app_row.student_profile_id),
                "status": app_row.status,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return app_row


def create_internship_application(
    *,
    tenant_id: uuid.UUID,
    opportunity_id: uuid.UUID,
    student_profile_id: uuid.UUID,
    recorded_by_membership_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID | None,
    notes: str = "",
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> InternshipApplication:
    """Create a student nomination — blocked fail-closed until GOV-024 clears."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_MANAGE_PERMISSIONS,
        detail=(
            "Nominating students for internships requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    assert_no_owned_only_internship_scope(
        scope=scope,
        action_label="Creating internship applications",
        trusted_internal=trusted_internal,
    )
    assert_gov024_internship_onboarding_cleared(
        operation_label="Student internship nomination"
    )
    return _create_internship_application_unlocked(  # pragma: no cover
        tenant_id=validated_tenant,
        opportunity_id=opportunity_id,
        student_profile_id=student_profile_id,
        recorded_by_membership_id=recorded_by_membership_id,
        scope=scope,
        caller_permissions=caller_permissions,
        actor_user_id=actor_user_id,
        notes=notes,
        ip_address=ip_address,
        user_agent=user_agent,
        trusted_internal=trusted_internal,
    )


def _update_internship_application_unlocked(
    *,
    tenant_id: uuid.UUID,
    application_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID | None,
    actor_membership_id: uuid.UUID,
    status: str | None = None,
    notes: str | None = None,
    expected_updated_at: datetime | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> InternshipApplication:
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_MANAGE_PERMISSIONS,
        detail=(
            "Updating internship applications requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )
    assert_no_owned_only_internship_scope(
        scope=scope,
        action_label="Updating internship applications",
        trusted_internal=trusted_internal,
    )

    with transaction.atomic():
        app_row = get_internship_application_for_scope(
            tenant_id=validated_tenant,
            application_id=application_id,
            scope=scope,
            action_label="Updating this internship application",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        _assert_expected_timestamp(
            current_updated_at=app_row.updated_at,
            expected_updated_at=expected_updated_at,
            resource_label="Internship application",
        )
        prior_status = app_row.status
        changes: dict[str, Any] = {
            "opportunity_id": str(app_row.opportunity_id),
            "student_profile_id": str(app_row.student_profile_id),
        }

        if status is not None:
            if status not in InternshipApplicationStatus.values:
                raise ValidationDomainError(
                    f"Unsupported application status '{status}'."
                )
            if prior_status in TERMINAL_APPLICATION_STATUSES and status != prior_status:
                raise InvalidStateTransitionError(
                    f"Application in terminal status '{prior_status}' cannot "
                    f"transition to '{status}'."
                )
            if status != prior_status:
                allowed_targets = ALLOWED_APPLICATION_TRANSITIONS.get(
                    prior_status, frozenset()
                )
                if status not in allowed_targets:
                    raise InvalidStateTransitionError(
                        f"Application transition '{prior_status}' -> '{status}' is "
                        "not allowed."
                    )
                if status == InternshipApplicationStatus.SELECTED:
                    opp = get_internship_opportunity_for_scope(
                        tenant_id=validated_tenant,
                        opportunity_id=app_row.opportunity_id,
                        scope=scope,
                        action_label="Selecting applicants for internship opening",
                        lock_for_update=True,
                        trusted_internal=trusted_internal,
                    )
                    company = (
                        Company.objects.for_tenant(validated_tenant)
                        .filter(id=opp.company_id)
                        .first()
                    )
                    if company is None:
                        raise ResourceNotFoundDomainError(
                            "Referenced partner company was not found."
                        )
                    _assert_company_open_for_new_internship_work(
                        company=company,
                        action_label="Selecting internship applicants",
                    )
                    get_student_profile_for_industryops(
                        tenant_id=validated_tenant,
                        student_profile_id=app_row.student_profile_id,
                        scope=scope,
                        allow_withdrawn=False,
                        trusted_internal=trusted_internal,
                    )
                    if opp.status != InternshipOpportunityStatus.OPEN:
                        raise InvalidStateTransitionError(
                            f"Cannot select while opportunity is '{opp.status}'."
                        )
                    occupied = _count_occupied_openings_locked(
                        tenant_id=validated_tenant, opportunity_id=opp.id
                    )
                    if occupied >= opp.openings_count:
                        raise InvalidStateTransitionError(
                            "Internship opportunity has reached its maximum "
                            "openings_count capacity."
                        )
                    app_row.status = InternshipApplicationStatus.SELECTED
                    if occupied + 1 >= opp.openings_count:
                        opp.status = InternshipOpportunityStatus.FILLED
                        run_model_clean(opp)
                        opp.save(update_fields=["status", "updated_at"])
                        changes["opportunity_auto_filled"] = True
                else:
                    app_row.status = status
                changes["status_from"] = prior_status
                changes["status_to"] = app_row.status

        if notes is not None:
            if prior_status in TERMINAL_APPLICATION_STATUSES and notes != app_row.notes:
                raise InvalidStateTransitionError(
                    f"Application in terminal status '{prior_status}' is locked."
                )
            app_row.notes = notes
            changes["notes_updated"] = True

        run_model_clean(app_row)
        app_row.save()

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.internship_application.updated",
            resource_type="internship_application",
            resource_id=app_row.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return app_row


def update_internship_application(
    *,
    tenant_id: uuid.UUID,
    application_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID | None,
    actor_membership_id: uuid.UUID,
    status: str | None = None,
    notes: str | None = None,
    expected_updated_at: datetime | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> InternshipApplication:
    """Update nomination stage — blocked fail-closed until GOV-024 clears."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_MANAGE_PERMISSIONS,
        detail=(
            "Updating internship applications requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    assert_no_owned_only_internship_scope(
        scope=scope,
        action_label="Updating internship applications",
        trusted_internal=trusted_internal,
    )
    assert_gov024_internship_onboarding_cleared(
        operation_label="Student internship nomination updates"
    )
    return _update_internship_application_unlocked(  # pragma: no cover
        tenant_id=validated_tenant,
        application_id=application_id,
        scope=scope,
        caller_permissions=caller_permissions,
        actor_user_id=actor_user_id,
        actor_membership_id=actor_membership_id,
        status=status,
        notes=notes,
        expected_updated_at=expected_updated_at,
        ip_address=ip_address,
        user_agent=user_agent,
        trusted_internal=trusted_internal,
    )


def _create_student_internship_unlocked(
    *,
    tenant_id: uuid.UUID,
    student_profile_id: uuid.UUID,
    company_id: uuid.UUID,
    role_title: str,
    start_date: date,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID | None,
    actor_membership_id: uuid.UUID,
    opportunity_id: uuid.UUID | None = None,
    application_id: uuid.UUID | None = None,
    faculty_mentor_membership_id: uuid.UUID | None = None,
    end_date: date | None = None,
    status: str = StudentInternshipStatus.OFFERED,
    converted_to_full_time: bool = False,
    certificate_file_id: uuid.UUID | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> StudentInternship:
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_MANAGE_PERMISSIONS,
        detail=(
            "Creating student internships requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )
    assert_no_owned_only_internship_scope(
        scope=scope,
        action_label="Creating student internships",
        trusted_internal=trusted_internal,
    )
    if status != StudentInternshipStatus.OFFERED:
        raise ValidationDomainError(
            "New student internships must start in OFFERED status (M6-PO-08-D)."
        )
    if end_date is not None and end_date < start_date:
        raise ValidationDomainError("end_date cannot be earlier than start_date.")

    with transaction.atomic():
        company = get_company_for_scope(
            tenant_id=validated_tenant,
            company_id=company_id,
            scope=scope,
            action_label="Creating internships for this partner company",
            trusted_internal=trusted_internal,
        )
        _assert_company_open_for_new_internship_work(
            company=company,
            action_label="Creating student internships",
        )
        student = get_student_profile_for_industryops(
            tenant_id=validated_tenant,
            student_profile_id=student_profile_id,
            scope=scope,
            allow_withdrawn=False,
            trusted_internal=trusted_internal,
        )

        effective_opp_id = opportunity_id
        if application_id is not None:
            app_row = get_internship_application_for_scope(
                tenant_id=validated_tenant,
                application_id=application_id,
                scope=scope,
                action_label="Onboarding this selected internship application",
                lock_for_update=True,
                trusted_internal=trusted_internal,
            )
            if app_row.status != InternshipApplicationStatus.SELECTED:
                raise InvalidStateTransitionError(
                    "Student internships can only be linked to a SELECTED application."
                )
            if app_row.student_profile_id != student.id:
                raise ValidationDomainError(
                    "Selected application belongs to a different student profile."
                )
            opp = get_internship_opportunity_for_scope(
                tenant_id=validated_tenant,
                opportunity_id=app_row.opportunity_id,
                scope=scope,
                action_label="Linking application opportunity",
                lock_for_update=True,
                trusted_internal=trusted_internal,
            )
            if opp.company_id != company.id:
                raise ValidationDomainError(
                    "Selected application opportunity belongs to a different company."
                )
            if effective_opp_id is not None and effective_opp_id != opp.id:
                raise ValidationDomainError(
                    "opportunity_id must match the referenced application."
                )
            effective_opp_id = opp.id
            if (
                StudentInternship.objects.for_tenant(validated_tenant)
                .filter(application_id=app_row.id)
                .exists()
            ):
                raise DuplicateResourceError(
                    "A student internship record already exists for this application."
                )
        elif effective_opp_id is not None:
            opp = get_internship_opportunity_for_scope(
                tenant_id=validated_tenant,
                opportunity_id=effective_opp_id,
                scope=scope,
                action_label="Linking internship to this opportunity",
                lock_for_update=True,
                trusted_internal=trusted_internal,
            )
            if opp.company_id != company.id:
                raise ValidationDomainError(
                    "Referenced opportunity belongs to a different partner company."
                )
            if opp.status != InternshipOpportunityStatus.OPEN:
                raise InvalidStateTransitionError(
                    f"Cannot attach standalone placement while opportunity is "
                    f"'{opp.status}'."
                )
            occupied = _count_occupied_openings_locked(
                tenant_id=validated_tenant, opportunity_id=opp.id
            )
            if occupied >= opp.openings_count:
                raise InvalidStateTransitionError(
                    "Internship opportunity has reached openings_count capacity."
                )
            if occupied + 1 >= opp.openings_count:
                opp.status = InternshipOpportunityStatus.FILLED
                run_model_clean(opp)
                opp.save(update_fields=["status", "updated_at"])

        if faculty_mentor_membership_id is not None:
            require_active_membership(
                tenant_id=validated_tenant,
                membership_id=faculty_mentor_membership_id,
                field_label="Faculty mentor membership",
            )

        validated_cert_id: uuid.UUID | None = None
        if certificate_file_id is not None:
            cert = validate_internship_certificate_pdf_for_linking(
                tenant_id=validated_tenant,
                file_record_id=certificate_file_id,
                lock_for_update=True,
                scope=scope,
                caller_membership_id=actor.id,
                trusted_internal=trusted_internal,
            )
            validated_cert_id = cert.id

        row = StudentInternship(
            tenant_id=validated_tenant,
            student_profile_id=student.id,
            company_id=company.id,
            opportunity_id=effective_opp_id,
            application_id=application_id,
            faculty_mentor_membership_id=faculty_mentor_membership_id,
            role_title=role_title,
            start_date=start_date,
            end_date=end_date,
            status=StudentInternshipStatus.OFFERED,
            converted_to_full_time=bool(converted_to_full_time),
            certificate_file_id=validated_cert_id,
        )
        run_model_clean(row)
        try:
            with transaction.atomic():
                row.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "A student internship record already exists for this application."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.student_internship.created",
            resource_type="student_internship",
            resource_id=row.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "student_profile_id": str(row.student_profile_id),
                "company_id": str(row.company_id),
                "opportunity_id": str(row.opportunity_id)
                if row.opportunity_id
                else None,
                "application_id": str(row.application_id)
                if row.application_id
                else None,
                "status": row.status,
                "converted_to_full_time": row.converted_to_full_time,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return row


def create_student_internship(
    *,
    tenant_id: uuid.UUID,
    student_profile_id: uuid.UUID,
    company_id: uuid.UUID,
    role_title: str,
    start_date: date,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID | None,
    actor_membership_id: uuid.UUID,
    opportunity_id: uuid.UUID | None = None,
    application_id: uuid.UUID | None = None,
    faculty_mentor_membership_id: uuid.UUID | None = None,
    end_date: date | None = None,
    status: str = StudentInternshipStatus.OFFERED,
    converted_to_full_time: bool = False,
    certificate_file_id: uuid.UUID | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> StudentInternship:
    """Create explicit post-selection OFFERED placement — blocked pending GOV-024."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_MANAGE_PERMISSIONS,
        detail=(
            "Creating student internships requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    assert_no_owned_only_internship_scope(
        scope=scope,
        action_label="Creating student internships",
        trusted_internal=trusted_internal,
    )
    if status != StudentInternshipStatus.OFFERED:
        raise ValidationDomainError(
            "New student internships must start in OFFERED status (M6-PO-08-D)."
        )
    assert_gov024_internship_onboarding_cleared(
        operation_label="Student internship creation/onboarding"
    )
    return _create_student_internship_unlocked(  # pragma: no cover
        tenant_id=validated_tenant,
        student_profile_id=student_profile_id,
        company_id=company_id,
        role_title=role_title,
        start_date=start_date,
        scope=scope,
        caller_permissions=caller_permissions,
        actor_user_id=actor_user_id,
        actor_membership_id=actor_membership_id,
        opportunity_id=opportunity_id,
        application_id=application_id,
        faculty_mentor_membership_id=faculty_mentor_membership_id,
        end_date=end_date,
        status=status,
        converted_to_full_time=converted_to_full_time,
        certificate_file_id=certificate_file_id,
        ip_address=ip_address,
        user_agent=user_agent,
        trusted_internal=trusted_internal,
    )


def _update_student_internship_unlocked(
    *,
    tenant_id: uuid.UUID,
    internship_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID | None,
    actor_membership_id: uuid.UUID,
    role_title: str | None = None,
    end_date: date | None = None,
    end_date_provided: bool = False,
    faculty_mentor_membership_id: uuid.UUID | None = None,
    mentor_provided: bool = False,
    status: str | None = None,
    converted_to_full_time: bool | None = None,
    certificate_file_id: uuid.UUID | None = None,
    certificate_provided: bool = False,
    expected_updated_at: datetime | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> StudentInternship:
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_MANAGE_PERMISSIONS,
        detail=(
            "Updating student internships requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )
    assert_no_owned_only_internship_scope(
        scope=scope,
        action_label="Updating student internships",
        trusted_internal=trusted_internal,
    )

    with transaction.atomic():
        row = get_student_internship_for_scope(
            tenant_id=validated_tenant,
            internship_id=internship_id,
            scope=scope,
            action_label="Updating this student internship",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        _assert_expected_timestamp(
            current_updated_at=row.updated_at,
            expected_updated_at=expected_updated_at,
            resource_label="Student internship",
        )
        prior_status = row.status
        changes: dict[str, Any] = {
            "student_profile_id": str(row.student_profile_id),
            "company_id": str(row.company_id),
        }

        if status is not None:
            if status not in StudentInternshipStatus.values:
                raise ValidationDomainError(
                    f"Unsupported internship status '{status}'."
                )
            if prior_status in TERMINAL_STUDENT_INTERNSHIP_STATUSES and (
                status != prior_status
            ):
                raise InvalidStateTransitionError(
                    f"Internship in terminal status '{prior_status}' cannot transition "
                    f"to '{status}'."
                )
            if status != prior_status:
                allowed = ALLOWED_STUDENT_INTERNSHIP_TRANSITIONS.get(
                    prior_status, frozenset()
                )
                if status not in allowed:
                    raise InvalidStateTransitionError(
                        f"Internship transition '{prior_status}' -> '{status}' is "
                        "not allowed."
                    )
                row.status = status
                changes["status_from"] = prior_status
                changes["status_to"] = status

        if prior_status in TERMINAL_STUDENT_INTERNSHIP_STATUSES:
            if (
                (role_title is not None and role_title.strip() != row.role_title)
                or (end_date_provided and end_date != row.end_date)
                or (
                    mentor_provided
                    and faculty_mentor_membership_id != row.faculty_mentor_membership_id
                )
            ):
                raise InvalidStateTransitionError(
                    f"Terminal '{prior_status}' internship metadata cannot be modified."
                )
        else:
            if role_title is not None:
                row.role_title = role_title
                changes["role_title_updated"] = True
            if end_date_provided:
                row.end_date = end_date
                changes["end_date"] = end_date.isoformat() if end_date else None
            if mentor_provided:
                if faculty_mentor_membership_id is not None:
                    require_active_membership(
                        tenant_id=validated_tenant,
                        membership_id=faculty_mentor_membership_id,
                        field_label="Faculty mentor membership",
                    )
                row.faculty_mentor_membership_id = faculty_mentor_membership_id
                changes["faculty_mentor_updated"] = True

        effective_status = row.status
        if converted_to_full_time is not None:
            if (
                converted_to_full_time
                and effective_status == StudentInternshipStatus.DROPPED
            ):
                raise InvalidStateTransitionError(
                    "A DROPPED internship cannot record PPO conversion."
                )
            row.converted_to_full_time = bool(converted_to_full_time)
            changes["converted_to_full_time"] = row.converted_to_full_time

        if certificate_provided:
            if effective_status == StudentInternshipStatus.DROPPED and (
                certificate_file_id is not None
            ):
                raise InvalidStateTransitionError(
                    "Completion certificates cannot be attached to DROPPED internships."
                )
            if certificate_file_id is None:
                row.certificate_file_id = None
                changes["certificate_file_id"] = None
            else:
                cert = validate_internship_certificate_pdf_for_linking(
                    tenant_id=validated_tenant,
                    file_record_id=certificate_file_id,
                    lock_for_update=True,
                    scope=scope,
                    caller_membership_id=actor.id,
                    exclude_internship_id=row.id,
                    trusted_internal=trusted_internal,
                )
                row.certificate_file_id = cert.id
                changes["certificate_file_id"] = str(cert.id)

        run_model_clean(row)
        row.save()

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.student_internship.updated",
            resource_type="student_internship",
            resource_id=row.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return row


def update_student_internship(
    *,
    tenant_id: uuid.UUID,
    internship_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID | None,
    actor_membership_id: uuid.UUID,
    role_title: str | None = None,
    end_date: date | None = None,
    end_date_provided: bool = False,
    faculty_mentor_membership_id: uuid.UUID | None = None,
    mentor_provided: bool = False,
    status: str | None = None,
    converted_to_full_time: bool | None = None,
    certificate_file_id: uuid.UUID | None = None,
    certificate_provided: bool = False,
    expected_updated_at: datetime | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> StudentInternship:
    """Update placement lifecycle; blocks OFFERED -> IN_PROGRESS pending GOV-024."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_MANAGE_PERMISSIONS,
        detail=(
            "Updating student internships requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    assert_no_owned_only_internship_scope(
        scope=scope,
        action_label="Updating student internships",
        trusted_internal=trusted_internal,
    )
    if status == StudentInternshipStatus.IN_PROGRESS:
        assert_gov024_internship_onboarding_cleared(
            operation_label="Starting student internship (OFFERED -> IN_PROGRESS)"
        )
    return _update_student_internship_unlocked(
        tenant_id=validated_tenant,
        internship_id=internship_id,
        scope=scope,
        caller_permissions=caller_permissions,
        actor_user_id=actor_user_id,
        actor_membership_id=actor_membership_id,
        role_title=role_title,
        end_date=end_date,
        end_date_provided=end_date_provided,
        faculty_mentor_membership_id=faculty_mentor_membership_id,
        mentor_provided=mentor_provided,
        status=status,
        converted_to_full_time=converted_to_full_time,
        certificate_file_id=certificate_file_id,
        certificate_provided=certificate_provided,
        expected_updated_at=expected_updated_at,
        ip_address=ip_address,
        user_agent=user_agent,
        trusted_internal=trusted_internal,
    )


def resolve_internship_deadline_recipients(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID | None,
) -> list[uuid.UUID]:
    """Resolve M6-PO-08-C active officers honoring DENY overrides cleanly."""
    validated_tenant = require_matching_tenant(tenant_id)
    role_ids = list(
        Role.objects.filter(
            tenant_id=validated_tenant,
            slug__in=INTERNSHIP_ALERT_ROLE_SLUGS,
            is_active=True,
            is_portal_role=False,
        ).values_list("id", flat=True)
    )
    if not role_ids:
        return []

    candidate_member_ids = set(
        MembershipRole.objects.filter(
            tenant_id=validated_tenant,
            role_id__in=role_ids,
        ).values_list("membership_id", flat=True)
    )
    if not candidate_member_ids:
        return []

    active_members = list(
        Membership.objects.filter(
            tenant_id=validated_tenant,
            id__in=candidate_member_ids,
            status=MembershipStatus.ACTIVE,
            user__status=UserStatus.ACTIVE,
        ).only(
            "id",
            "scope_level",
            "primary_campus_id",
            "primary_department_id",
            "scoped_campus_ids",
            "scoped_department_ids",
        )
    )
    if not active_members:
        return []

    permitted_ids = resolve_industryops_members_with_any_permission(
        tenant_id=validated_tenant,
        membership_ids={m.id for m in active_members},
        permission_codes=INTERNSHIP_MANAGE_PERMISSIONS,
    )
    if not permitted_ids:
        return []

    target_campus_id: uuid.UUID | None = None
    if department_id is not None:
        target_campus_id = (
            Department.objects.for_tenant(validated_tenant)
            .filter(id=department_id)
            .values_list("campus_id", flat=True)
            .first()
        )

    recipients: list[uuid.UUID] = []
    for member in active_members:
        if member.id not in permitted_ids:
            continue
        if member.scope_level == ScopeLevel.TENANT:
            recipients.append(member.id)
            continue
        if department_id is None:
            # M6-PO-08-C: never widen NULL-department alerts to CAMPUS/DEPARTMENT roles.
            continue
        resolver = ScopeResolver(member)
        if (
            member.scope_level == ScopeLevel.CAMPUS
            and target_campus_id is not None
            and str(target_campus_id) in resolver.campus_ids
        ) or (
            member.scope_level == ScopeLevel.DEPARTMENT
            and str(department_id) in resolver.department_ids
        ):
            recipients.append(member.id)
    return sorted(set(recipients), key=str)


def _sweep_tenant_internship_deadlines(
    *,
    tenant_id: uuid.UUID,
    tenant_tz: str,
    now: datetime | None = None,
    as_of_date: date | None = None,
    batch_size: int = DEFAULT_INTERNSHIP_DEADLINE_SWEEP_BATCH_SIZE,
) -> dict[str, int]:
    """Process one tenant's 3-day inclusive OPEN opportunity alerts."""
    today = resolve_tenant_local_today(
        tenant_id=tenant_id,
        now=now,
        as_of_date=as_of_date,
        tenant_timezone=tenant_tz,
    )
    window_end = today + timedelta(days=INTERNSHIP_DEADLINE_WINDOW_DAYS)
    evaluated = 0
    alerted = 0
    skipped_no_recipients = 0

    with transaction.atomic():
        opps = list(
            InternshipOpportunity.objects.for_tenant(tenant_id)
            .select_for_update(skip_locked=True)
            .filter(
                status=InternshipOpportunityStatus.OPEN,
                application_deadline__isnull=False,
                application_deadline__gte=today,
                application_deadline__lte=window_end,
            )
            .order_by("application_deadline", "id")[:batch_size]
        )
        company_ids = {opp.company_id for opp in opps}
        company_names = {
            cid: name
            for cid, name in Company.objects.for_tenant(tenant_id)
            .filter(id__in=company_ids)
            .values_list("id", "name")
        }
        recipient_cache: dict[uuid.UUID | None, list[uuid.UUID]] = {}

        for opp in opps:
            evaluated += 1
            deadline = opp.application_deadline
            if deadline is None:
                continue
            days_left = (deadline - today).days
            if days_left < 0 or days_left > INTERNSHIP_DEADLINE_WINDOW_DAYS:
                continue
            if opp.department_id not in recipient_cache:
                recipient_cache[opp.department_id] = (
                    resolve_internship_deadline_recipients(
                        tenant_id=tenant_id,
                        department_id=opp.department_id,
                    )
                )
            recipients = recipient_cache[opp.department_id]
            if not recipients:
                skipped_no_recipients += 1
                continue

            idem_key = internship_deadline_idempotency_key(
                opportunity_id=opp.id,
                application_deadline=deadline,
            )
            event_type = "industryops.internship.deadline_approaching"
            already_published = OutboxEvent.objects.filter(
                tenant_id=tenant_id,
                event_type=event_type,
                idempotency_key=idem_key,
            ).exists()
            OutboxService.publish(
                event_type=event_type,
                aggregate_type="internship_opportunity",
                aggregate_id=opp.id,
                tenant_id=tenant_id,
                data={
                    "opportunity_id": str(opp.id),
                    "company_id": str(opp.company_id),
                    "company_name": company_names.get(opp.company_id, ""),
                    "department_id": str(opp.department_id)
                    if opp.department_id is not None
                    else None,
                    "title": opp.title,
                    "application_deadline": deadline.isoformat(),
                    "days_left": days_left,
                    "openings_count": opp.openings_count,
                    "recipient_membership_ids": [str(mid) for mid in recipients],
                    "action_url": "/industryops/internships",
                },
                idempotency_key=idem_key,
            )
            if not already_published:
                alerted += 1

    return {
        "evaluated": evaluated,
        "alerted": alerted,
        "skipped_no_recipients": skipped_no_recipients,
    }


def run_daily_internship_deadline_sweep(
    *,
    now: datetime | None = None,
    as_of_date: date | None = None,
    batch_size: int = DEFAULT_INTERNSHIP_DEADLINE_SWEEP_BATCH_SIZE,
) -> dict[str, int]:
    """Daily Beat sweep alerting on OPEN opportunities within 0..3 days of deadline."""
    totals = {
        "tenants_processed": 0,
        "tenants_failed": 0,
        "evaluated": 0,
        "alerted": 0,
        "skipped_no_recipients": 0,
    }
    eligible_statuses = [TenantStatus.ACTIVE, TenantStatus.GRACE_PERIOD]
    tenant_rows: list[tuple[uuid.UUID, str]] = []
    with platform_admin_db_context():
        last_id: uuid.UUID | None = None
        while True:
            qs = Tenant.objects.filter(status__in=eligible_statuses).order_by("id")
            if last_id is not None:
                qs = qs.filter(id__gt=last_id)
            batch = list(qs.values_list("id", "timezone")[:500])
            if not batch:
                break
            tenant_rows.extend((tid, str(tz or "Asia/Kolkata")) for tid, tz in batch)
            last_id = batch[-1][0]

    for tenant_id, tenant_tz in tenant_rows:
        try:
            with tenant_context(tenant_id):
                stats = _sweep_tenant_internship_deadlines(
                    tenant_id=tenant_id,
                    tenant_tz=tenant_tz,
                    now=now,
                    as_of_date=as_of_date,
                    batch_size=batch_size,
                )
            totals["tenants_processed"] += 1
            totals["evaluated"] += stats["evaluated"]
            totals["alerted"] += stats["alerted"]
            totals["skipped_no_recipients"] += stats["skipped_no_recipients"]
        except Exception:
            totals["tenants_failed"] += 1
            logger.exception(
                "Internship deadline sweep failed for tenant=%s", tenant_id
            )
    return totals
