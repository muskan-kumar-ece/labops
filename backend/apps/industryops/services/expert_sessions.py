"""IndustryOps M6.5 expert session lifecycle, TZ rules & audited corrections."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from datetime import datetime
from typing import Any, Final

from django.db import transaction
from django.utils import timezone as django_timezone
from django.utils.dateparse import parse_datetime

from apps.audit.services import AuditService
from apps.core.exceptions import ValidationDomainError
from apps.core.tenancy import coerce_uuid
from apps.industryops.enums import ExpertSessionStatus
from apps.industryops.exceptions import InvalidStateTransitionError
from apps.industryops.models import ExpertSession
from apps.industryops.services.access import (
    EXPERT_SESSION_WRITE_PERMISSIONS,
    assert_expected_updated_at,
    assert_has_any_permission,
    get_expert_session_for_scope,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
    resolve_and_validate_non_inactive_company,
    resolve_and_validate_visit_session_department,
    resolve_and_validate_visit_session_member,
    run_model_clean,
)
from apps.permissions.evaluator import ScopeResolver

MAX_SPEAKER_NAME_LENGTH: Final[int] = 150
MAX_SPEAKER_DESIGNATION_LENGTH: Final[int] = 120
MAX_SESSION_TOPIC_LENGTH: Final[int] = 220

ALLOWED_EXPERT_SESSION_TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    ExpertSessionStatus.SCHEDULED: frozenset(
        {
            ExpertSessionStatus.COMPLETED,
            ExpertSessionStatus.CANCELLED,
        }
    ),
    ExpertSessionStatus.COMPLETED: frozenset(),
    ExpertSessionStatus.CANCELLED: frozenset(),
}

TERMINAL_EXPERT_SESSION_STATUSES: Final[frozenset[str]] = frozenset(
    {
        ExpertSessionStatus.COMPLETED,
        ExpertSessionStatus.CANCELLED,
    }
)

__all__ = [
    "ALLOWED_EXPERT_SESSION_TRANSITIONS",
    "MAX_SESSION_TOPIC_LENGTH",
    "MAX_SPEAKER_DESIGNATION_LENGTH",
    "MAX_SPEAKER_NAME_LENGTH",
    "TERMINAL_EXPERT_SESSION_STATUSES",
    "create_expert_session",
    "update_expert_session",
    "validate_aware_session_datetime",
]


def _validate_non_negative_int(value: Any, *, field_name: str) -> int:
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
    max_length: int,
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
    if len(clean) > max_length:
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


def validate_aware_session_datetime(
    value: Any, *, field_name: str = "session_date"
) -> datetime:
    """Validate ISO-8601 / datetime value with explicit timezone offset or 'Z'."""
    parsed: datetime | None
    if isinstance(value, str):
        parsed = parse_datetime(value.strip())
    elif isinstance(value, datetime):
        parsed = value
    else:
        parsed = None

    if parsed is None:
        raise ValidationDomainError(
            f"{field_name} must be an ISO-8601 timestamp with TZ offset or 'Z'.",
            field_errors={
                field_name: [
                    {
                        "code": "INVALID_DATETIME",
                        "message": (
                            "Provide a valid ISO-8601 timestamp with offset or 'Z'."
                        ),
                    }
                ]
            },
        )
    if django_timezone.is_naive(parsed):
        raise ValidationDomainError(
            f"{field_name} must include a timezone offset or 'Z' "
            "(naive timestamps are rejected).",
            field_errors={
                field_name: [
                    {
                        "code": "NAIVE_DATETIME",
                        "message": "Timezone offset or 'Z' is required.",
                    }
                ]
            },
        )
    return parsed


def _resolve_reference_now(now: datetime | None) -> datetime:
    if now is None:
        return django_timezone.now()
    return validate_aware_session_datetime(now, field_name="now")


def create_expert_session(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    speaker_name: str,
    topic: str,
    session_date: datetime | str,
    actor_membership_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    caller_roles: Iterable[str] | None = None,
    actor_user_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    coordinator_membership_id: uuid.UUID | None = None,
    speaker_designation: str = "",
    attendee_count: int | None = None,
    attendee_count_provided: bool = False,
    status: str = ExpertSessionStatus.SCHEDULED,
    now: datetime | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> ExpertSession:
    """Create a SCHEDULED expert session or direct COMPLETED historical backfill."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        EXPERT_SESSION_WRITE_PERMISSIONS,
        detail=(
            "Creating expert sessions requires industryops.visits.manage or "
            "industryops.companies.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    clean_status = str(status or ExpertSessionStatus.SCHEDULED).strip()
    if clean_status not in {
        ExpertSessionStatus.SCHEDULED,
        ExpertSessionStatus.COMPLETED,
    }:
        raise ValidationDomainError(
            "Expert sessions can only be created in SCHEDULED or COMPLETED status.",
            field_errors={
                "status": [
                    {
                        "code": "INVALID_STATUS",
                        "message": "Initial status must be SCHEDULED or COMPLETED.",
                    }
                ]
            },
        )

    aware_session_dt = validate_aware_session_datetime(
        session_date, field_name="session_date"
    )
    ref_now = _resolve_reference_now(now)

    clean_speaker_name = _validate_clean_text(
        speaker_name,
        field_name="speaker_name",
        field_label="Speaker name",
        max_length=MAX_SPEAKER_NAME_LENGTH,
        allow_blank=False,
    )
    clean_speaker_designation = _validate_clean_text(
        speaker_designation,
        field_name="speaker_designation",
        field_label="Speaker designation",
        max_length=MAX_SPEAKER_DESIGNATION_LENGTH,
        allow_blank=True,
    )
    clean_topic = _validate_clean_text(
        topic,
        field_name="topic",
        field_label="Session topic",
        max_length=MAX_SESSION_TOPIC_LENGTH,
        allow_blank=False,
    )

    if clean_status == ExpertSessionStatus.SCHEDULED:
        if aware_session_dt < ref_now:
            raise ValidationDomainError(
                "SCHEDULED session_date cannot be in the past.",
                field_errors={
                    "session_date": [
                        {
                            "code": "PAST_SESSION_DATE",
                            "message": "Scheduled sessions cannot be in the past.",
                        }
                    ]
                },
            )
        if attendee_count_provided and attendee_count is None:
            raise ValidationDomainError(
                "attendee_count cannot be null.",
                field_errors={
                    "attendee_count": [
                        {
                            "code": "INVALID_INTEGER",
                            "message": "Must be a non-negative integer.",
                        }
                    ]
                },
            )
        effective_attendees = _validate_non_negative_int(
            0 if attendee_count is None else attendee_count,
            field_name="attendee_count",
        )
    else:
        if aware_session_dt > ref_now:
            raise ValidationDomainError(
                "COMPLETED session_date cannot be in the future.",
                field_errors={
                    "session_date": [
                        {
                            "code": "FUTURE_COMPLETED_DATE",
                            "message": "Completed sessions must be at or before now.",
                        }
                    ]
                },
            )
        if attendee_count is None:
            raise ValidationDomainError(
                "Explicit attendee_count (>= 0) is required when backfilling a "
                "COMPLETED expert session.",
                field_errors={
                    "attendee_count": [
                        {
                            "code": "REQUIRED",
                            "message": (
                                "attendee_count is required for COMPLETED backfill."
                            ),
                        }
                    ]
                },
            )
        effective_attendees = _validate_non_negative_int(
            attendee_count, field_name="attendee_count"
        )

    dept = resolve_and_validate_visit_session_department(
        tenant_id=validated_tenant,
        department_id=department_id,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
    )
    coordinator = resolve_and_validate_visit_session_member(
        tenant_id=validated_tenant,
        membership_id=coordinator_membership_id,
        actor_membership=actor,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
        field_name="coordinator_membership_id",
        field_label="Session coordinator",
        trusted_internal=trusted_internal,
    )
    company = resolve_and_validate_non_inactive_company(
        tenant_id=validated_tenant,
        company_id=company_id,
        action_label="Creating expert sessions",
    )

    with transaction.atomic():
        session = ExpertSession(
            tenant_id=validated_tenant,
            company_id=company.id,
            department_id=dept.id,
            speaker_name=clean_speaker_name,
            speaker_designation=clean_speaker_designation,
            topic=clean_topic,
            session_date=aware_session_dt,
            attendee_count=effective_attendees,
            status=clean_status,
            coordinator_membership_id=coordinator.id,
        )
        run_model_clean(session)
        session.save()

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.expert_session.created",
            resource_type="ExpertSession",
            resource_id=str(session.id),
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            ip_address=ip_address,
            user_agent=user_agent,
            changes={
                "company_id": str(session.company_id),
                "department_id": str(session.department_id),
                "coordinator_membership_id": str(session.coordinator_membership_id),
                "session_date": session.session_date.isoformat(),
                "attendee_count": session.attendee_count,
                "status": session.status,
                "is_historical_backfill": clean_status == ExpertSessionStatus.COMPLETED,
            },
        )
    return session


def update_expert_session(
    *,
    tenant_id: uuid.UUID,
    session_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    caller_roles: Iterable[str] | None = None,
    actor_user_id: uuid.UUID | None = None,
    company_id: uuid.UUID | None = None,
    company_provided: bool = False,
    department_id: uuid.UUID | None = None,
    department_provided: bool = False,
    coordinator_membership_id: uuid.UUID | None = None,
    coordinator_provided: bool = False,
    speaker_name: str | None = None,
    speaker_designation: str | None = None,
    speaker_designation_provided: bool = False,
    topic: str | None = None,
    session_date: datetime | str | None = None,
    attendee_count: int | None = None,
    attendee_count_provided: bool = False,
    status: str | None = None,
    expected_updated_at: datetime | None = None,
    now: datetime | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> ExpertSession:
    """Update a SCHEDULED session, transition its state, or correct COMPLETED."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        EXPERT_SESSION_WRITE_PERMISSIONS,
        detail=(
            "Updating expert sessions requires industryops.visits.manage or "
            "industryops.companies.manage permission."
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
        session = get_expert_session_for_scope(
            tenant_id=validated_tenant,
            session_id=session_id,
            scope=scope,
            caller_roles=caller_roles,
            caller_permissions=caller_permissions,
            action_label="Updating this expert session",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        ref_now = _resolve_reference_now(now)

        if session.status == ExpertSessionStatus.CANCELLED:
            raise InvalidStateTransitionError(
                "Cancelled expert sessions are terminal and immutable."
            )

        changes: dict[str, Any] = {}

        if session.status == ExpertSessionStatus.COMPLETED:
            if status is not None and status != ExpertSessionStatus.COMPLETED:
                raise InvalidStateTransitionError(
                    "Completed expert sessions cannot transition to another status."
                )
            if expected_updated_at is None:
                raise ValidationDomainError(
                    "expected_updated_at is required when correcting a "
                    "COMPLETED expert session.",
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
                actual=session.updated_at,
                expected=expected_updated_at,
                resource_label="Expert session",
            )
            if (
                (
                    company_provided
                    and (
                        company_id is None
                        or coerce_uuid(company_id) != session.company_id
                    )
                )
                or (
                    department_provided
                    and (
                        department_id is None
                        or coerce_uuid(department_id) != session.department_id
                    )
                )
                or (
                    coordinator_provided
                    and (
                        coordinator_membership_id is None
                        or coerce_uuid(coordinator_membership_id)
                        != session.coordinator_membership_id
                    )
                )
            ):
                raise ValidationDomainError(
                    "Company, department, and coordinator assignments cannot be "
                    "changed on a COMPLETED expert session."
                )

            if speaker_name is not None:
                new_speaker = _validate_clean_text(
                    speaker_name,
                    field_name="speaker_name",
                    field_label="Speaker name",
                    max_length=MAX_SPEAKER_NAME_LENGTH,
                    allow_blank=False,
                )
                if new_speaker != session.speaker_name:
                    changes["speaker_name"] = {
                        "before": session.speaker_name,
                        "after": new_speaker,
                    }
                    session.speaker_name = new_speaker

            if speaker_designation_provided or speaker_designation is not None:
                new_desig = _validate_clean_text(
                    speaker_designation,
                    field_name="speaker_designation",
                    field_label="Speaker designation",
                    max_length=MAX_SPEAKER_DESIGNATION_LENGTH,
                    allow_blank=True,
                )
                if new_desig != session.speaker_designation:
                    changes["speaker_designation"] = {
                        "before": session.speaker_designation,
                        "after": new_desig,
                    }
                    session.speaker_designation = new_desig

            if topic is not None:
                new_topic = _validate_clean_text(
                    topic,
                    field_name="topic",
                    field_label="Session topic",
                    max_length=MAX_SESSION_TOPIC_LENGTH,
                    allow_blank=False,
                )
                if new_topic != session.topic:
                    changes["topic"] = {"before": session.topic, "after": new_topic}
                    session.topic = new_topic

            if attendee_count_provided or attendee_count is not None:
                if attendee_count is None:
                    raise ValidationDomainError(
                        "attendee_count cannot be null.",
                        field_errors={
                            "attendee_count": [
                                {"code": "INVALID_INTEGER", "message": "Must be >= 0."}
                            ]
                        },
                    )
                new_count = _validate_non_negative_int(
                    attendee_count, field_name="attendee_count"
                )
                if new_count != session.attendee_count:
                    changes["attendee_count"] = {
                        "before": session.attendee_count,
                        "after": new_count,
                    }
                    session.attendee_count = new_count

            if session_date is not None:
                new_dt = validate_aware_session_datetime(
                    session_date, field_name="session_date"
                )
                if new_dt > ref_now:
                    raise ValidationDomainError(
                        "COMPLETED session_date cannot be moved into the future.",
                        field_errors={
                            "session_date": [
                                {
                                    "code": "FUTURE_COMPLETED_DATE",
                                    "message": (
                                        "Completed sessions must be at or before now."
                                    ),
                                }
                            ]
                        },
                    )
                if new_dt != session.session_date:
                    changes["session_date"] = {
                        "before": session.session_date.isoformat(),
                        "after": new_dt.isoformat(),
                    }
                    session.session_date = new_dt

            run_model_clean(session)
            session.save()
            AuditService.log_tenant_event(
                tenant_id=validated_tenant,
                action="industryops.expert_session.corrected",
                resource_type="ExpertSession",
                resource_id=str(session.id),
                actor_user_id=actor_user_id,
                actor_membership_id=actor.id,
                ip_address=ip_address,
                user_agent=user_agent,
                changes=changes or {"no_op": True},
            )
            return session

        # Branch 3: SCHEDULED session update / state transition
        assert_expected_updated_at(
            actual=session.updated_at,
            expected=expected_updated_at,
            resource_label="Expert session",
        )

        old_status = session.status
        target_status = old_status
        if status is not None:
            clean_status = str(status).strip()
            if clean_status not in ExpertSessionStatus.values:
                raise ValidationDomainError(
                    f"Unsupported expert session status '{clean_status}'."
                )
            if clean_status != old_status:
                allowed = ALLOWED_EXPERT_SESSION_TRANSITIONS.get(
                    old_status, frozenset()
                )
                if clean_status not in allowed:
                    raise InvalidStateTransitionError(
                        f"Cannot transition expert session from {old_status} "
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
            if new_cid != session.company_id:
                new_company = resolve_and_validate_non_inactive_company(
                    tenant_id=validated_tenant,
                    company_id=new_cid,
                    action_label="Reassigning expert sessions",
                )
                changes["company_id"] = {
                    "before": str(session.company_id),
                    "after": str(new_company.id),
                }
                session.company_id = new_company.id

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
            if new_dept.id != session.department_id:
                changes["department_id"] = {
                    "before": str(session.department_id),
                    "after": str(new_dept.id),
                }
                session.department_id = new_dept.id

        if coordinator_provided:
            if coordinator_membership_id is None:
                raise ValidationDomainError(
                    "coordinator_membership_id cannot be null.",
                    field_errors={
                        "coordinator_membership_id": [
                            {
                                "code": "REQUIRED",
                                "message": "Session coordinator is required.",
                            }
                        ]
                    },
                )
            new_coord = resolve_and_validate_visit_session_member(
                tenant_id=validated_tenant,
                membership_id=coerce_uuid(coordinator_membership_id),
                actor_membership=actor,
                scope=scope,
                caller_roles=caller_roles,
                caller_permissions=caller_permissions,
                field_name="coordinator_membership_id",
                field_label="Session coordinator",
                trusted_internal=trusted_internal,
            )
            if new_coord.id != session.coordinator_membership_id:
                changes["coordinator_membership_id"] = {
                    "before": str(session.coordinator_membership_id),
                    "after": str(new_coord.id),
                }
                session.coordinator_membership_id = new_coord.id

        if speaker_name is not None:
            new_speaker = _validate_clean_text(
                speaker_name,
                field_name="speaker_name",
                field_label="Speaker name",
                max_length=MAX_SPEAKER_NAME_LENGTH,
                allow_blank=False,
            )
            if new_speaker != session.speaker_name:
                changes["speaker_name"] = {
                    "before": session.speaker_name,
                    "after": new_speaker,
                }
                session.speaker_name = new_speaker

        if speaker_designation_provided or speaker_designation is not None:
            new_desig = _validate_clean_text(
                speaker_designation,
                field_name="speaker_designation",
                field_label="Speaker designation",
                max_length=MAX_SPEAKER_DESIGNATION_LENGTH,
                allow_blank=True,
            )
            if new_desig != session.speaker_designation:
                changes["speaker_designation"] = {
                    "before": session.speaker_designation,
                    "after": new_desig,
                }
                session.speaker_designation = new_desig

        if topic is not None:
            new_topic = _validate_clean_text(
                topic,
                field_name="topic",
                field_label="Session topic",
                max_length=MAX_SESSION_TOPIC_LENGTH,
                allow_blank=False,
            )
            if new_topic != session.topic:
                changes["topic"] = {"before": session.topic, "after": new_topic}
                session.topic = new_topic

        if attendee_count_provided or attendee_count is not None:
            if attendee_count is None:
                raise ValidationDomainError(
                    "attendee_count cannot be null.",
                    field_errors={
                        "attendee_count": [
                            {"code": "INVALID_INTEGER", "message": "Must be >= 0."}
                        ]
                    },
                )
            new_count = _validate_non_negative_int(
                attendee_count, field_name="attendee_count"
            )
            if new_count != session.attendee_count:
                changes["attendee_count"] = {
                    "before": session.attendee_count,
                    "after": new_count,
                }
                session.attendee_count = new_count

        if session_date is not None:
            new_dt = validate_aware_session_datetime(
                session_date, field_name="session_date"
            )
            if target_status == ExpertSessionStatus.SCHEDULED and new_dt < ref_now:
                raise ValidationDomainError(
                    "SCHEDULED session_date cannot be in the past.",
                    field_errors={
                        "session_date": [
                            {
                                "code": "PAST_SESSION_DATE",
                                "message": (
                                    "Scheduled sessions cannot be set in the past."
                                ),
                            }
                        ]
                    },
                )
            if new_dt != session.session_date:
                changes["session_date"] = {
                    "before": session.session_date.isoformat(),
                    "after": new_dt.isoformat(),
                }
                session.session_date = new_dt

        if (
            target_status == ExpertSessionStatus.COMPLETED
            and session.session_date > ref_now
        ):
            raise ValidationDomainError(
                "COMPLETED session_date cannot be in the future.",
                field_errors={
                    "session_date": [
                        {
                            "code": "FUTURE_COMPLETED_DATE",
                            "message": "Completed sessions must be at or before now.",
                        }
                    ]
                },
            )

        if target_status != old_status:
            session.status = target_status
            changes["status"] = {"before": old_status, "after": target_status}

        run_model_clean(session)
        session.save()
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=(
                "industryops.expert_session.status_changed"
                if target_status != old_status
                else "industryops.expert_session.updated"
            ),
            resource_type="ExpertSession",
            resource_id=str(session.id),
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            ip_address=ip_address,
            user_agent=user_agent,
            changes=changes or {"no_op": True},
        )
    return session
