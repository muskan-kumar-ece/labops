"""IndustryOps M6.5 faculty industry visit lifecycle, backfill & audited corrections."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from datetime import date, datetime
from typing import Any, Final, cast

from django.db import transaction

from apps.audit.services import AuditService
from apps.core.exceptions import ValidationDomainError
from apps.core.tenancy import coerce_uuid
from apps.industryops.enums import IndustryVisitStatus
from apps.industryops.exceptions import InvalidStateTransitionError
from apps.industryops.models import FacultyIndustryVisit
from apps.industryops.services.access import (
    VISIT_WRITE_PERMISSIONS,
    assert_expected_updated_at,
    assert_has_any_permission,
    get_visit_for_scope,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
    resolve_and_validate_non_inactive_company,
    resolve_and_validate_visit_session_department,
    resolve_and_validate_visit_session_member,
    run_model_clean,
)
from apps.industryops.services.mous import resolve_tenant_local_today
from apps.permissions.evaluator import ScopeResolver

MAX_VISIT_PURPOSE_LENGTH: Final[int] = 220

ALLOWED_VISIT_TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    IndustryVisitStatus.PLANNED: frozenset(
        {
            IndustryVisitStatus.COMPLETED,
            IndustryVisitStatus.CANCELLED,
        }
    ),
    IndustryVisitStatus.COMPLETED: frozenset(),
    IndustryVisitStatus.CANCELLED: frozenset(),
}

TERMINAL_VISIT_STATUSES: Final[frozenset[str]] = frozenset(
    {
        IndustryVisitStatus.COMPLETED,
        IndustryVisitStatus.CANCELLED,
    }
)

__all__ = [
    "ALLOWED_VISIT_TRANSITIONS",
    "MAX_VISIT_PURPOSE_LENGTH",
    "TERMINAL_VISIT_STATUSES",
    "create_visit",
    "update_visit",
]


def _validate_non_negative_int(
    value: Any,
    *,
    field_name: str,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationDomainError(
            f"{field_name} must be a non-negative integer.",
            field_errors={
                field_name: [
                    {"code": "INVALID_INTEGER", "message": "Must be a whole integer."}
                ]
            },
        )
    if value < 0:
        raise ValidationDomainError(
            f"{field_name} cannot be negative.",
            field_errors={
                field_name: [
                    {"code": "MIN_VALUE", "message": "Must be zero or greater."}
                ]
            },
        )
    return int(value)


def _validate_clean_text(
    value: Any,
    *,
    field_name: str,
    field_label: str,
    max_length: int | None = None,
    allow_blank: bool = False,
) -> str:
    clean = str(value if value is not None else "").strip()
    if not allow_blank and not clean:
        raise ValidationDomainError(
            f"{field_label} cannot be blank.",
            field_errors={
                field_name: [
                    {
                        "code": "REQUIRED",
                        "message": f"{field_label} cannot be blank.",
                    }
                ]
            },
        )
    if max_length is not None and len(clean) > max_length:
        raise ValidationDomainError(
            f"{field_label} cannot exceed {max_length} characters.",
            field_errors={
                field_name: [
                    {
                        "code": "MAX_LENGTH",
                        "message": f"Must be at most {max_length} characters.",
                    }
                ]
            },
        )
    return clean


def _normalize_strict_date(value: Any, *, field_name: str = "visit_date") -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValidationDomainError(
            f"{field_name} must be a valid calendar date (YYYY-MM-DD).",
            field_errors={
                field_name: [
                    {"code": "INVALID_DATE", "message": "Must be a YYYY-MM-DD date."}
                ]
            },
        )
    return cast(date, value)


def create_visit(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    visit_date: date,
    purpose: str,
    actor_membership_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    caller_roles: Iterable[str] | None = None,
    actor_user_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    lead_faculty_membership_id: uuid.UUID | None = None,
    participant_count: int = 1,
    participant_count_provided: bool = False,
    summary: str = "",
    status: str = IndustryVisitStatus.PLANNED,
    now: datetime | None = None,
    as_of_date: date | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> FacultyIndustryVisit:
    """Create a PLANNED faculty-industry visit or direct COMPLETED backfill."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        VISIT_WRITE_PERMISSIONS,
        detail=(
            "Creating industry visits requires industryops.visits.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    clean_status = str(status or IndustryVisitStatus.PLANNED).strip()
    if clean_status not in {
        IndustryVisitStatus.PLANNED,
        IndustryVisitStatus.COMPLETED,
    }:
        raise ValidationDomainError(
            "Industry visits can only be created in PLANNED or COMPLETED status.",
            field_errors={
                "status": [
                    {
                        "code": "INVALID_STATUS",
                        "message": "Initial status must be PLANNED or COMPLETED.",
                    }
                ]
            },
        )

    validated_date = _normalize_strict_date(visit_date, field_name="visit_date")
    clean_purpose = _validate_clean_text(
        purpose,
        field_name="purpose",
        field_label="Visit purpose",
        max_length=MAX_VISIT_PURPOSE_LENGTH,
        allow_blank=False,
    )
    clean_summary = _validate_clean_text(
        summary,
        field_name="summary",
        field_label="Visit summary",
        allow_blank=True,
    )
    if participant_count_provided and participant_count is None:
        raise ValidationDomainError(
            "participant_count cannot be null.",
            field_errors={
                "participant_count": [
                    {
                        "code": "INVALID_INTEGER",
                        "message": "Must be a non-negative integer.",
                    }
                ]
            },
        )
    effective_participants = _validate_non_negative_int(
        1 if participant_count is None else participant_count,
        field_name="participant_count",
    )

    tenant_today = resolve_tenant_local_today(
        tenant_id=validated_tenant,
        now=now,
        as_of_date=as_of_date,
    )
    if clean_status == IndustryVisitStatus.PLANNED and validated_date < tenant_today:
        raise ValidationDomainError(
            "PLANNED visit_date cannot be in the past for the tenant timezone.",
            field_errors={
                "visit_date": [
                    {
                        "code": "PAST_VISIT_DATE",
                        "message": "Planned visits cannot be scheduled in the past.",
                    }
                ]
            },
        )
    if clean_status == IndustryVisitStatus.COMPLETED:
        if validated_date > tenant_today:
            raise ValidationDomainError(
                "COMPLETED visit_date cannot be in the future for the tenant timezone.",
                field_errors={
                    "visit_date": [
                        {
                            "code": "FUTURE_COMPLETED_DATE",
                            "message": "Completed visits must be on or before today.",
                        }
                    ]
                },
            )
        if not clean_summary:
            raise ValidationDomainError(
                "Non-blank summary is required for COMPLETED visits.",
                field_errors={
                    "summary": [
                        {
                            "code": "REQUIRED",
                            "message": (
                                "Summary is required when completing or "
                                "backfilling a visit."
                            ),
                        }
                    ]
                },
            )

    dept = resolve_and_validate_visit_session_department(
        tenant_id=validated_tenant,
        department_id=department_id,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
    )
    lead_member = resolve_and_validate_visit_session_member(
        tenant_id=validated_tenant,
        membership_id=lead_faculty_membership_id,
        actor_membership=actor,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
        field_name="lead_faculty_membership_id",
        field_label="Lead faculty member",
        trusted_internal=trusted_internal,
    )
    company = resolve_and_validate_non_inactive_company(
        tenant_id=validated_tenant,
        company_id=company_id,
        action_label="Creating industry visits",
    )

    with transaction.atomic():
        visit = FacultyIndustryVisit(
            tenant_id=validated_tenant,
            company_id=company.id,
            department_id=dept.id,
            lead_faculty_membership_id=lead_member.id,
            visit_date=validated_date,
            purpose=clean_purpose,
            participant_count=effective_participants,
            summary=clean_summary,
            status=clean_status,
        )
        run_model_clean(visit)
        visit.save()

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.visit.created",
            resource_type="FacultyIndustryVisit",
            resource_id=str(visit.id),
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            ip_address=ip_address,
            user_agent=user_agent,
            changes={
                "company_id": str(visit.company_id),
                "department_id": str(visit.department_id),
                "lead_faculty_membership_id": str(visit.lead_faculty_membership_id),
                "visit_date": visit.visit_date.isoformat(),
                "participant_count": visit.participant_count,
                "status": visit.status,
                "is_historical_backfill": clean_status == IndustryVisitStatus.COMPLETED,
            },
        )
    return visit


def update_visit(
    *,
    tenant_id: uuid.UUID,
    visit_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    caller_roles: Iterable[str] | None = None,
    actor_user_id: uuid.UUID | None = None,
    company_id: uuid.UUID | None = None,
    company_provided: bool = False,
    department_id: uuid.UUID | None = None,
    department_provided: bool = False,
    lead_faculty_membership_id: uuid.UUID | None = None,
    lead_provided: bool = False,
    visit_date: date | None = None,
    purpose: str | None = None,
    participant_count: int | None = None,
    participant_count_provided: bool = False,
    summary: str | None = None,
    summary_provided: bool = False,
    status: str | None = None,
    expected_updated_at: datetime | None = None,
    now: datetime | None = None,
    as_of_date: date | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> FacultyIndustryVisit:
    """Update a PLANNED visit, transition its state, or correct a COMPLETED visit."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        VISIT_WRITE_PERMISSIONS,
        detail=(
            "Updating industry visits requires industryops.visits.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    with transaction.atomic():
        visit = get_visit_for_scope(
            tenant_id=validated_tenant,
            visit_id=visit_id,
            scope=scope,
            caller_roles=caller_roles,
            caller_permissions=caller_permissions,
            action_label="Updating this industry visit",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        tenant_today = resolve_tenant_local_today(
            tenant_id=validated_tenant,
            now=now,
            as_of_date=as_of_date,
        )

        if visit.status == IndustryVisitStatus.CANCELLED:
            raise InvalidStateTransitionError(
                "Cancelled industry visits are terminal and immutable."
            )

        changes: dict[str, Any] = {}

        if visit.status == IndustryVisitStatus.COMPLETED:
            if status is not None and status != IndustryVisitStatus.COMPLETED:
                raise InvalidStateTransitionError(
                    "Completed industry visits cannot transition to another status."
                )
            if expected_updated_at is None:
                raise ValidationDomainError(
                    "expected_updated_at is required to correct a COMPLETED visit.",
                    field_errors={
                        "expected_updated_at": [
                            {
                                "code": "REQUIRED",
                                "message": (
                                    "Provide expected_updated_at for optimistic "
                                    "concurrency."
                                ),
                            }
                        ]
                    },
                )
            assert_expected_updated_at(
                actual=visit.updated_at,
                expected=expected_updated_at,
                resource_label="Industry visit",
            )
            if (
                (
                    company_provided
                    and (
                        company_id is None
                        or coerce_uuid(company_id) != visit.company_id
                    )
                )
                or (
                    department_provided
                    and (
                        department_id is None
                        or coerce_uuid(department_id) != visit.department_id
                    )
                )
                or (
                    lead_provided
                    and (
                        lead_faculty_membership_id is None
                        or coerce_uuid(lead_faculty_membership_id)
                        != visit.lead_faculty_membership_id
                    )
                )
            ):
                raise ValidationDomainError(
                    "Company, department, and lead faculty assignments cannot be "
                    "changed on a COMPLETED visit."
                )

            if purpose is not None:
                new_purpose = _validate_clean_text(
                    purpose,
                    field_name="purpose",
                    field_label="Visit purpose",
                    max_length=MAX_VISIT_PURPOSE_LENGTH,
                    allow_blank=False,
                )
                if new_purpose != visit.purpose:
                    changes["purpose"] = {"before": visit.purpose, "after": new_purpose}
                    visit.purpose = new_purpose

            if summary_provided or summary is not None:
                new_summary = _validate_clean_text(
                    summary,
                    field_name="summary",
                    field_label="Visit summary",
                    allow_blank=False,
                )
                if new_summary != visit.summary:
                    changes["summary"] = {"before": visit.summary, "after": new_summary}
                    visit.summary = new_summary

            if participant_count_provided or participant_count is not None:
                if participant_count is None:
                    raise ValidationDomainError(
                        "participant_count cannot be null.",
                        field_errors={
                            "participant_count": [
                                {"code": "INVALID_INTEGER", "message": "Must be >= 0."}
                            ]
                        },
                    )
                new_count = _validate_non_negative_int(
                    participant_count, field_name="participant_count"
                )
                if new_count != visit.participant_count:
                    changes["participant_count"] = {
                        "before": visit.participant_count,
                        "after": new_count,
                    }
                    visit.participant_count = new_count

            if visit_date is not None:
                new_date = _normalize_strict_date(visit_date, field_name="visit_date")
                if new_date > tenant_today:
                    raise ValidationDomainError(
                        "COMPLETED visit_date cannot be moved into the future.",
                        field_errors={
                            "visit_date": [
                                {
                                    "code": "FUTURE_COMPLETED_DATE",
                                    "message": (
                                        "Completed visits must be on or before today."
                                    ),
                                }
                            ]
                        },
                    )
                if new_date != visit.visit_date:
                    changes["visit_date"] = {
                        "before": visit.visit_date.isoformat(),
                        "after": new_date.isoformat(),
                    }
                    visit.visit_date = new_date

            if not visit.summary.strip():
                raise ValidationDomainError(
                    "COMPLETED visits must retain a non-blank summary.",
                    field_errors={
                        "summary": [
                            {"code": "REQUIRED", "message": "Summary cannot be blank."}
                        ]
                    },
                )

            run_model_clean(visit)
            visit.save()
            AuditService.log_tenant_event(
                tenant_id=validated_tenant,
                action="industryops.visit.corrected",
                resource_type="FacultyIndustryVisit",
                resource_id=str(visit.id),
                actor_user_id=actor_user_id,
                actor_membership_id=actor.id,
                ip_address=ip_address,
                user_agent=user_agent,
                changes=changes or {"no_op": True},
            )
            return visit

        # Branch 3: PLANNED visit update / state transition
        assert_expected_updated_at(
            actual=visit.updated_at,
            expected=expected_updated_at,
            resource_label="Industry visit",
        )

        old_status = visit.status
        target_status = old_status
        if status is not None:
            clean_status = str(status).strip()
            if clean_status not in IndustryVisitStatus.values:
                raise ValidationDomainError(
                    f"Unsupported industry visit status '{clean_status}'."
                )
            if clean_status != old_status:
                allowed = ALLOWED_VISIT_TRANSITIONS.get(old_status, frozenset())
                if clean_status not in allowed:
                    raise InvalidStateTransitionError(
                        f"Cannot transition industry visit from {old_status} "
                        f"to {clean_status}."
                    )
                target_status = clean_status

        if company_provided:
            if company_id is None:
                raise ValidationDomainError(
                    "company_id cannot be null.",
                    field_errors={
                        "company_id": [
                            {"code": "REQUIRED", "message": "Company is required."}
                        ]
                    },
                )
            new_cid = coerce_uuid(company_id)
            if new_cid != visit.company_id:
                new_company = resolve_and_validate_non_inactive_company(
                    tenant_id=validated_tenant,
                    company_id=new_cid,
                    action_label="Reassigning industry visits",
                )
                changes["company_id"] = {
                    "before": str(visit.company_id),
                    "after": str(new_company.id),
                }
                visit.company_id = new_company.id

        if department_provided:
            if department_id is None:
                raise ValidationDomainError(
                    "department_id cannot be null.",
                    field_errors={
                        "department_id": [
                            {"code": "REQUIRED", "message": "Department is required."}
                        ]
                    },
                )
            new_dept = resolve_and_validate_visit_session_department(
                tenant_id=validated_tenant,
                department_id=coerce_uuid(department_id),
                scope=scope,
                caller_roles=caller_roles,
                caller_permissions=caller_permissions,
                trusted_internal=trusted_internal,
            )
            if new_dept.id != visit.department_id:
                changes["department_id"] = {
                    "before": str(visit.department_id),
                    "after": str(new_dept.id),
                }
                visit.department_id = new_dept.id

        if lead_provided:
            if lead_faculty_membership_id is None:
                raise ValidationDomainError(
                    "lead_faculty_membership_id cannot be null.",
                    field_errors={
                        "lead_faculty_membership_id": [
                            {
                                "code": "REQUIRED",
                                "message": "Lead faculty member is required.",
                            }
                        ]
                    },
                )
            new_lead = resolve_and_validate_visit_session_member(
                tenant_id=validated_tenant,
                membership_id=coerce_uuid(lead_faculty_membership_id),
                actor_membership=actor,
                scope=scope,
                caller_roles=caller_roles,
                caller_permissions=caller_permissions,
                field_name="lead_faculty_membership_id",
                field_label="Lead faculty member",
                trusted_internal=trusted_internal,
            )
            if new_lead.id != visit.lead_faculty_membership_id:
                changes["lead_faculty_membership_id"] = {
                    "before": str(visit.lead_faculty_membership_id),
                    "after": str(new_lead.id),
                }
                visit.lead_faculty_membership_id = new_lead.id

        if purpose is not None:
            new_purpose = _validate_clean_text(
                purpose,
                field_name="purpose",
                field_label="Visit purpose",
                max_length=MAX_VISIT_PURPOSE_LENGTH,
                allow_blank=False,
            )
            if new_purpose != visit.purpose:
                changes["purpose"] = {"before": visit.purpose, "after": new_purpose}
                visit.purpose = new_purpose

        if summary_provided or summary is not None:
            new_summary = _validate_clean_text(
                summary,
                field_name="summary",
                field_label="Visit summary",
                allow_blank=True,
            )
            if new_summary != visit.summary:
                changes["summary"] = {"before": visit.summary, "after": new_summary}
                visit.summary = new_summary

        if participant_count_provided or participant_count is not None:
            if participant_count is None:
                raise ValidationDomainError(
                    "participant_count cannot be null.",
                    field_errors={
                        "participant_count": [
                            {"code": "INVALID_INTEGER", "message": "Must be >= 0."}
                        ]
                    },
                )
            new_count = _validate_non_negative_int(
                participant_count, field_name="participant_count"
            )
            if new_count != visit.participant_count:
                changes["participant_count"] = {
                    "before": visit.participant_count,
                    "after": new_count,
                }
                visit.participant_count = new_count

        if visit_date is not None:
            new_date = _normalize_strict_date(visit_date, field_name="visit_date")
            if target_status == IndustryVisitStatus.PLANNED and new_date < tenant_today:
                raise ValidationDomainError(
                    "PLANNED visit_date cannot be in the past for the tenant timezone.",
                    field_errors={
                        "visit_date": [
                            {
                                "code": "PAST_VISIT_DATE",
                                "message": (
                                    "Planned visits cannot be set to a past date."
                                ),
                            }
                        ]
                    },
                )
            if new_date != visit.visit_date:
                changes["visit_date"] = {
                    "before": visit.visit_date.isoformat(),
                    "after": new_date.isoformat(),
                }
                visit.visit_date = new_date

        if target_status == IndustryVisitStatus.COMPLETED:
            if visit.visit_date > tenant_today:
                raise ValidationDomainError(
                    "COMPLETED visit_date cannot be future in the tenant timezone.",
                    field_errors={
                        "visit_date": [
                            {
                                "code": "FUTURE_COMPLETED_DATE",
                                "message": (
                                    "Completed visits must be on or before today."
                                ),
                            }
                        ]
                    },
                )
            if not visit.summary.strip():
                raise ValidationDomainError(
                    "Non-blank summary is required when completing an industry visit.",
                    field_errors={
                        "summary": [
                            {
                                "code": "REQUIRED",
                                "message": (
                                    "Visit outcome summary is required for completion."
                                ),
                            }
                        ]
                    },
                )

        if target_status != old_status:
            visit.status = target_status
            changes["status"] = {"before": old_status, "after": target_status}

        run_model_clean(visit)
        visit.save()
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=(
                "industryops.visit.status_changed"
                if target_status != old_status
                else "industryops.visit.updated"
            ),
            resource_type="FacultyIndustryVisit",
            resource_id=str(visit.id),
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            ip_address=ip_address,
            user_agent=user_agent,
            changes=changes or {"no_op": True},
        )
    return visit
