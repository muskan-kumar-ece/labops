"""Shared internal locking, validation, verify & resubmit helpers for M5.6 outputs."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Sequence
from collections.abc import Set as AbstractSet
from datetime import datetime
from typing import Any, Final

from django.db import transaction
from django.utils import timezone

from apps.audit.services import AuditService
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import coerce_uuid
from apps.organizations.models import Membership
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import (
    VERIFICATION_DECISION_TARGET_STATUSES,
    ResearchProjectStatus,
    VerificationStatus,
)
from apps.researchops.exceptions import InvalidStateTransitionError
from apps.researchops.models import ResearchProject
from apps.researchops.services.access import (
    assert_campus_department_scope,
    assert_expected_updated_at,
    assert_has_any_permission,
    get_project_for_scope,
    require_active_department,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
)

OUTPUT_UNSET: Final[Any] = object()
TERMINAL_LINKED_PROJECT_STATUSES: Final[frozenset[str]] = frozenset(
    {ResearchProjectStatus.CANCELLED, ResearchProjectStatus.REJECTED}
)


def validate_strict_int(
    value: Any,
    *,
    field_name: str,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    """Require a non-boolean Python int inside optional bounds."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationDomainError(f"{field_name} must be an integer.")
    if min_value is not None and value < min_value:
        if max_value is not None:
            raise ValidationDomainError(
                f"{field_name} must be between {min_value} and {max_value}."
            )
        raise ValidationDomainError(f"{field_name} must be at least {min_value}.")
    if max_value is not None and value > max_value:
        if min_value is not None:
            raise ValidationDomainError(
                f"{field_name} must be between {min_value} and {max_value}."
            )
        raise ValidationDomainError(f"{field_name} must not exceed {max_value}.")
    return int(value)


def validate_clean_text(
    value: Any,
    *,
    field_name: str,
    max_length: int,
    required: bool = True,
) -> str:
    """Validate and strip string metadata with explicit length enforcement."""
    if value is None:
        clean = ""
    elif isinstance(value, str):
        clean = value.strip()
    else:
        raise ValidationDomainError(f"{field_name} must be a string.")
    if required and not clean:
        raise ValidationDomainError(f"{field_name} cannot be blank.")
    if len(clean) > max_length:
        raise ValidationDomainError(
            f"{field_name} must not exceed {max_length} characters."
        )
    return clean


def lock_parent_projects_in_order(
    *,
    tenant_id: uuid.UUID,
    project_ids: Iterable[uuid.UUID | None],
    scope: ScopeResolver | None,
    action_label: str,
    trusted_internal: bool = False,
) -> dict[uuid.UUID, ResearchProject]:
    """Acquire row locks on linked ResearchProject parents in sorted UUID order."""
    unique_ids = sorted(
        {coerce_uuid(pid) for pid in project_ids if pid is not None},
        key=str,
    )
    locked: dict[uuid.UUID, ResearchProject] = {}
    for pid in unique_ids:
        project = get_project_for_scope(
            tenant_id=tenant_id,
            project_id=pid,
            scope=scope,
            action_label=action_label,
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        locked[pid] = project
    return locked


def validate_output_location_and_project(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID,
    department_id: uuid.UUID,
    research_project_id: uuid.UUID | None,
    locked_projects: dict[uuid.UUID, ResearchProject],
    scope: ScopeResolver | None,
    action_label: str,
    trusted_internal: bool = False,
) -> None:
    """Validate active campus/department, scope ceiling & non-terminal project link."""
    require_active_department(
        tenant_id=tenant_id,
        campus_id=campus_id,
        department_id=department_id,
    )
    assert_campus_department_scope(
        scope=scope,
        campus_id=campus_id,
        department_id=department_id,
        action_label=action_label,
        trusted_internal=trusted_internal,
    )
    if research_project_id is not None:
        proj_uuid = coerce_uuid(research_project_id)
        project = locked_projects.get(proj_uuid)
        if project is None:
            project = get_project_for_scope(
                tenant_id=tenant_id,
                project_id=proj_uuid,
                scope=scope,
                action_label=action_label,
                lock_for_update=True,
                trusted_internal=trusted_internal,
            )
            locked_projects[proj_uuid] = project
        if project.status in TERMINAL_LINKED_PROJECT_STATUSES:
            raise InvalidStateTransitionError(
                "Cannot link records when research project status is "
                f"'{project.status}'."
            )


def load_members_by_id(
    *,
    tenant_id: uuid.UUID,
    membership_ids: Sequence[uuid.UUID | None],
) -> dict[uuid.UUID, Membership]:
    """Batch-load tenant Membership rows joined with User display names."""
    clean_ids = sorted({mid for mid in membership_ids if mid is not None}, key=str)
    if not clean_ids:
        return {}
    return {
        m.id: m
        for m in Membership.objects.for_tenant(tenant_id)
        .select_related("user")
        .filter(id__in=clean_ids)
    }


def run_output_verification(
    *,
    tenant_id: uuid.UUID,
    record_id: uuid.UUID,
    decision: str,
    remarks: str,
    expected_updated_at: datetime | None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    verify_permissions: tuple[str, ...],
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    resource_type: str,
    action_verified: str,
    action_rejected: str,
    peek_project_id_fn: Callable[[uuid.UUID, uuid.UUID], uuid.UUID | None],
    fetch_locked_fn: Callable[[uuid.UUID, uuid.UUID, ScopeResolver | None, bool], Any],
    is_self_verifier_fn: Callable[[uuid.UUID, Any, uuid.UUID], bool],
    entity_label: str,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> Any:
    """Execute SUBMITTED -> VERIFIED | REJECTED transition with self-verify guard."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        verify_permissions,
        detail=(
            f"Verifying {entity_label}s requires "
            f"{' or '.join(verify_permissions)} permission."
        ),
        trusted_internal=trusted_internal,
    )
    if not trusted_internal:
        require_writable_subscription(tenant_id=validated_tenant)

    clean_decision = (decision or "").strip().upper()
    if clean_decision not in VERIFICATION_DECISION_TARGET_STATUSES:
        raise ValidationDomainError(
            "Verification decision must be either 'VERIFIED' or 'REJECTED'."
        )
    clean_remarks = validate_clean_text(
        remarks, field_name="remarks", max_length=1000, required=False
    )
    if clean_decision == VerificationStatus.REJECTED and not clean_remarks:
        raise ValidationDomainError(
            f"Rejection remarks are required when rejecting a {entity_label}."
        )

    target_uuid = coerce_uuid(record_id)
    with transaction.atomic():
        actor = require_active_membership(
            tenant_id=validated_tenant,
            membership_id=actor_membership_id,
            field_label="Actor membership",
        )
        hinted_project_id = peek_project_id_fn(validated_tenant, target_uuid)
        locked_projects = lock_parent_projects_in_order(
            tenant_id=validated_tenant,
            project_ids=[hinted_project_id],
            scope=scope,
            action_label=f"Verifying this {entity_label}",
            trusted_internal=trusted_internal,
        )
        record = fetch_locked_fn(validated_tenant, target_uuid, scope, trusted_internal)
        actual_proj_id = getattr(record, "research_project_id", None)
        if actual_proj_id is not None and actual_proj_id not in locked_projects:
            get_project_for_scope(
                tenant_id=validated_tenant,
                project_id=actual_proj_id,
                scope=scope,
                action_label=f"Verifying this {entity_label}",
                lock_for_update=True,
                trusted_internal=trusted_internal,
            )

        assert_expected_updated_at(
            actual=record.updated_at,
            expected=expected_updated_at,
            resource_label=entity_label.capitalize(),
        )
        if not trusted_internal and is_self_verifier_fn(
            validated_tenant, record, actor.id
        ):
            raise PermissionDeniedDomainError(
                "Creators, authors, and lead inventors cannot self-verify "
                f"their own {entity_label}."
            )
        if record.verification_status != VerificationStatus.SUBMITTED:
            raise InvalidStateTransitionError(
                f"Only SUBMITTED {entity_label}s can be verified or rejected; "
                f"current status is '{record.verification_status}'."
            )

        previous_status = record.verification_status
        verified_ts = timezone.now()
        record.verification_status = clean_decision
        record.verified_by_membership_id = actor.id
        record.verified_at = verified_ts
        record.save(
            update_fields=[
                "verification_status",
                "verified_by_membership_id",
                "verified_at",
                "updated_at",
            ]
        )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=(
                action_verified
                if clean_decision == VerificationStatus.VERIFIED
                else action_rejected
            ),
            resource_type=resource_type,
            resource_id=record.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "previous_verification_status": previous_status,
                "verification_status": clean_decision,
                "verified_by_membership_id": str(actor.id),
                "verified_at": verified_ts.isoformat(),
                "remarks": clean_remarks,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return record


def run_output_resubmission(
    *,
    tenant_id: uuid.UUID,
    record_id: uuid.UUID,
    remarks: str,
    expected_updated_at: datetime | None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    manage_permissions: tuple[str, ...],
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    resource_type: str,
    action_resubmitted: str,
    peek_project_id_fn: Callable[[uuid.UUID, uuid.UUID], uuid.UUID | None],
    fetch_locked_fn: Callable[[uuid.UUID, uuid.UUID, ScopeResolver | None, bool], Any],
    revalidate_fn: Callable[
        [uuid.UUID, Any, dict[uuid.UUID, ResearchProject], ScopeResolver | None, bool],
        None,
    ],
    entity_label: str,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> Any:
    """Execute controlled REJECTED -> SUBMITTED transition preserving history."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        manage_permissions,
        detail=(
            f"Resubmitting {entity_label}s requires "
            f"{' or '.join(manage_permissions)} permission."
        ),
        trusted_internal=trusted_internal,
    )
    if not trusted_internal:
        require_writable_subscription(tenant_id=validated_tenant)

    clean_remarks = validate_clean_text(
        remarks, field_name="remarks", max_length=1000, required=False
    )
    target_uuid = coerce_uuid(record_id)
    with transaction.atomic():
        actor = require_active_membership(
            tenant_id=validated_tenant,
            membership_id=actor_membership_id,
            field_label="Actor membership",
        )
        hinted_project_id = peek_project_id_fn(validated_tenant, target_uuid)
        locked_projects = lock_parent_projects_in_order(
            tenant_id=validated_tenant,
            project_ids=[hinted_project_id],
            scope=scope,
            action_label=f"Resubmitting this {entity_label}",
            trusted_internal=trusted_internal,
        )
        record = fetch_locked_fn(validated_tenant, target_uuid, scope, trusted_internal)
        actual_proj_id = getattr(record, "research_project_id", None)
        if actual_proj_id is not None and actual_proj_id not in locked_projects:
            locked_projects[actual_proj_id] = get_project_for_scope(
                tenant_id=validated_tenant,
                project_id=actual_proj_id,
                scope=scope,
                action_label=f"Resubmitting this {entity_label}",
                lock_for_update=True,
                trusted_internal=trusted_internal,
            )

        assert_expected_updated_at(
            actual=record.updated_at,
            expected=expected_updated_at,
            resource_label=entity_label.capitalize(),
        )
        if record.verification_status != VerificationStatus.REJECTED:
            raise InvalidStateTransitionError(
                f"Only REJECTED {entity_label}s can be resubmitted; "
                f"current status is '{record.verification_status}'."
            )

        revalidate_fn(
            validated_tenant, record, locked_projects, scope, trusted_internal
        )

        previous_verifier_id = (
            str(record.verified_by_membership_id)
            if record.verified_by_membership_id is not None
            else None
        )
        previous_verified_at = (
            record.verified_at.isoformat() if record.verified_at is not None else None
        )
        record.verification_status = VerificationStatus.SUBMITTED
        record.verified_by_membership_id = None
        record.verified_at = None
        record.save(
            update_fields=[
                "verification_status",
                "verified_by_membership_id",
                "verified_at",
                "updated_at",
            ]
        )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=action_resubmitted,
            resource_type=resource_type,
            resource_id=record.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "previous_verification_status": VerificationStatus.REJECTED,
                "verification_status": VerificationStatus.SUBMITTED,
                "previous_verified_by_membership_id": previous_verifier_id,
                "previous_verified_at": previous_verified_at,
                "remarks": clean_remarks,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return record
