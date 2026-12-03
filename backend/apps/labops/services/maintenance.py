"""Corrective maintenance ticket, triage, assignment, worklog & closure services."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import cast

from django.db import IntegrityError, connections, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import UserStatus
from apps.audit.services import AuditService
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.labops.concurrency import assert_expected_updated_at, require_matching_tenant
from apps.labops.enums import (
    RETIRED_ASSET_STATUSES,
    AssetOperationalStatus,
    MaintenancePriority,
    MaintenanceTicketStatus,
)
from apps.labops.events import (
    MAINTENANCE_IMPACTED_BOOKING_STATUSES,
    BookingImpactSummary,
    flag_impacted_bookings_and_notify,
)
from apps.labops.exceptions import DuplicateResourceError, InvalidStateTransitionError
from apps.labops.models import (
    Asset,
    AssetStatusHistory,
    Laboratory,
    MaintenanceAssignment,
    MaintenanceAttachment,
    MaintenanceRecord,
    MaintenanceTicket,
)
from apps.labops.selectors import resolve_members_with_any_permission
from apps.labops.services.documents import validate_labops_file_for_linking
from apps.organizations.models import Membership, MembershipStatus, ScopeLevel
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver, evaluate_membership_rbac

_EMPTY_BOOKING_IMPACT = BookingImpactSummary(
    impacted_count=0,
    booking_ids=(),
    recipient_membership_ids=(),
)

_LOCAL_TICKET_SEQ_LOCK = threading.Lock()

MAINTENANCE_EXECUTION_PERMISSIONS: tuple[str, ...] = (
    "labops.maintenance.create",
    "labops.maintenance.assign",
    "labops.maintenance.close",
)

_ALLOWED_TICKET_TRANSITIONS: dict[str, frozenset[str]] = {
    MaintenanceTicketStatus.OPEN: frozenset(
        {
            MaintenanceTicketStatus.IN_REVIEW,
            MaintenanceTicketStatus.ASSIGNED,
            MaintenanceTicketStatus.CANCELLED,
        }
    ),
    MaintenanceTicketStatus.IN_REVIEW: frozenset(
        {
            MaintenanceTicketStatus.ASSIGNED,
            MaintenanceTicketStatus.CANCELLED,
        }
    ),
    MaintenanceTicketStatus.ASSIGNED: frozenset(
        {
            MaintenanceTicketStatus.IN_PROGRESS,
            MaintenanceTicketStatus.WAITING_PARTS,
            MaintenanceTicketStatus.CANCELLED,
        }
    ),
    MaintenanceTicketStatus.IN_PROGRESS: frozenset(
        {
            MaintenanceTicketStatus.WAITING_PARTS,
            MaintenanceTicketStatus.RESOLVED,
        }
    ),
    MaintenanceTicketStatus.WAITING_PARTS: frozenset(
        {
            MaintenanceTicketStatus.IN_PROGRESS,
            MaintenanceTicketStatus.RESOLVED,
        }
    ),
    MaintenanceTicketStatus.RESOLVED: frozenset(
        {
            MaintenanceTicketStatus.IN_PROGRESS,
            MaintenanceTicketStatus.CLOSED,
        }
    ),
    MaintenanceTicketStatus.CLOSED: frozenset(),
    MaintenanceTicketStatus.CANCELLED: frozenset(),
}

_ASSIGNABLE_TICKET_STATES: frozenset[str] = frozenset(
    {
        MaintenanceTicketStatus.OPEN,
        MaintenanceTicketStatus.IN_REVIEW,
        MaintenanceTicketStatus.ASSIGNED,
        MaintenanceTicketStatus.IN_PROGRESS,
        MaintenanceTicketStatus.WAITING_PARTS,
    }
)

_WORKLOG_ALLOWED_STATES: frozenset[str] = frozenset(
    {
        MaintenanceTicketStatus.ASSIGNED,
        MaintenanceTicketStatus.IN_PROGRESS,
        MaintenanceTicketStatus.WAITING_PARTS,
        MaintenanceTicketStatus.RESOLVED,
    }
)

_CANCELLABLE_TICKET_STATES: frozenset[str] = frozenset(
    {
        MaintenanceTicketStatus.OPEN,
        MaintenanceTicketStatus.IN_REVIEW,
        MaintenanceTicketStatus.ASSIGNED,
    }
)

_TERMINAL_TICKET_STATES: frozenset[str] = frozenset(
    {
        MaintenanceTicketStatus.CLOSED,
        MaintenanceTicketStatus.CANCELLED,
    }
)


@dataclass(frozen=True, slots=True)
class MaintenanceMutationResult:
    """Service outcome wrapping ticket, optional assignment & booking impact."""

    ticket: MaintenanceTicket
    asset: Asset
    assignment: MaintenanceAssignment | None = None
    booking_impact: BookingImpactSummary = _EMPTY_BOOKING_IMPACT


def _acquire_ticket_sequence_lock(*, tenant_id: uuid.UUID, year: int) -> None:
    conn = connections["default"]
    if getattr(conn, "vendor", "") == "postgresql":
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0));",
                [f"maint-ticket-num:{tenant_id}:{year}"],
            )


def _next_ticket_number(*, tenant_id: uuid.UUID, year: int) -> str:
    prefix = f"MNT-{year}-"
    existing_numbers = (
        MaintenanceTicket.objects.for_tenant(tenant_id)
        .filter(ticket_number__startswith=prefix)
        .values_list("ticket_number", flat=True)
    )
    max_seq = 0
    for raw_num in existing_numbers:
        suffix = str(raw_num)[len(prefix) :]
        if suffix.isdigit():
            max_seq = max(max_seq, int(suffix))
    return f"{prefix}{max_seq + 1:04d}"


def resolve_scoped_lab_recipients(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID,
    department_id: uuid.UUID,
    permission_codes: tuple[str, ...],
    explicit_membership_ids: tuple[uuid.UUID | None, ...] = (),
) -> list[uuid.UUID]:
    """Resolve active tenant members whose RBAC and scope cover the target asset."""
    active_members = list(
        Membership.objects.filter(
            tenant_id=tenant_id,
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
    members_by_id = {m.id: m for m in active_members}
    active_ids = set(members_by_id.keys())

    candidates: set[uuid.UUID] = set()
    for mid in explicit_membership_ids:
        if mid is not None and mid in active_ids:
            candidates.add(mid)

    rbac_matched = resolve_members_with_any_permission(
        tenant_id=tenant_id,
        membership_ids=active_ids,
        permission_codes=permission_codes,
    )

    for mid in rbac_matched:
        member = members_by_id[mid]
        if member.scope_level == ScopeLevel.OWNED_ONLY:
            continue
        if ScopeResolver(member).allows_location(
            campus_id=campus_id,
            department_id=department_id,
        ):
            candidates.add(mid)

    return sorted(candidates, key=str)


def _assert_ticket_scope(
    *,
    tenant_id: uuid.UUID,
    ticket: MaintenanceTicket,
    asset: Asset,
    scope: ScopeResolver | None,
    action_label: str,
) -> None:
    if scope is None:
        return
    if scope.scope_level != ScopeLevel.OWNED_ONLY:
        if not scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                f"{action_label} lies outside your institutional scope."
            )
        return
    caller_mid = scope.membership.id
    if (
        ticket.reported_by_membership_id == caller_mid
        or asset.created_by_membership_id == caller_mid
    ):
        return
    is_assigned = (
        MaintenanceAssignment.objects.for_tenant(tenant_id)
        .filter(
            ticket_id=ticket.id,
            technician_membership_id=caller_mid,
            is_current=True,
        )
        .exists()
    )
    if not is_assigned:
        raise PermissionDeniedDomainError(
            f"{action_label} lies outside your institutional scope."
        )


def _assert_ticket_worker_or_manager(
    *,
    tenant_id: uuid.UUID,
    ticket: MaintenanceTicket,
    actor_membership_id: uuid.UUID | None,
    caller_permissions: frozenset[str] | set[str] | None,
    require_manager: bool = False,
) -> None:
    perms = caller_permissions if caller_permissions is not None else frozenset()
    is_manager = (
        "labops.maintenance.assign" in perms or "labops.maintenance.close" in perms
    )
    if is_manager:
        return
    if require_manager or actor_membership_id is None:
        raise PermissionDeniedDomainError(
            "This maintenance action requires labops.maintenance.assign privileges."
        )
    if "labops.maintenance.create" not in perms:
        raise PermissionDeniedDomainError(
            "You do not hold permission to update maintenance work."
        )
    is_current_assignee = (
        MaintenanceAssignment.objects.for_tenant(tenant_id)
        .filter(
            ticket_id=ticket.id,
            technician_membership_id=actor_membership_id,
            is_current=True,
        )
        .exists()
    )
    if not is_current_assignee:
        raise PermissionDeniedDomainError(
            "Only maintenance managers or the currently assigned technician "
            "may update work progress."
        )


def _transition_asset_under_maintenance(
    *,
    tenant_id: uuid.UUID,
    asset: Asset,
    ticket: MaintenanceTicket,
    reason: str,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None,
    user_agent: str,
) -> BookingImpactSummary:
    if asset.operational_status in RETIRED_ASSET_STATUSES:
        raise InvalidStateTransitionError(
            f"Cannot place '{asset.operational_status}' equipment under maintenance."
        )
    if asset.operational_status == AssetOperationalStatus.UNDER_MAINTENANCE:
        return flag_impacted_bookings_and_notify(
            tenant_id=tenant_id,
            resource_type="asset",
            resource_id=asset.id,
            resource_code=asset.asset_code,
            resource_name=asset.name,
            impact_reason="ASSET_UNDER_MAINTENANCE",
            detail_reason=reason,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            asset_ids=[asset.id],
            impacted_statuses=MAINTENANCE_IMPACTED_BOOKING_STATUSES,
            extra_event_data={
                "ticket_id": str(ticket.id),
                "ticket_number": ticket.ticket_number,
            },
            idempotency_key=f"labops-maint-impact:{ticket.id}:outage",
            skip_already_flagged=True,
        )

    old_status = asset.operational_status
    asset.operational_status = AssetOperationalStatus.UNDER_MAINTENANCE
    asset.full_clean()
    asset.save(update_fields=["operational_status", "updated_at"])

    hist = AssetStatusHistory.objects.create(
        tenant_id=tenant_id,
        asset_id=asset.id,
        from_status=old_status,
        to_status=AssetOperationalStatus.UNDER_MAINTENANCE,
        from_condition=asset.condition,
        to_condition=asset.condition,
        changed_by_membership_id=actor_membership_id,
        reason=reason,
    )

    booking_impact = flag_impacted_bookings_and_notify(
        tenant_id=tenant_id,
        resource_type="asset",
        resource_id=asset.id,
        resource_code=asset.asset_code,
        resource_name=asset.name,
        impact_reason="ASSET_UNDER_MAINTENANCE",
        detail_reason=reason,
        actor_user_id=actor_user_id,
        actor_membership_id=actor_membership_id,
        asset_ids=[asset.id],
        impacted_statuses=MAINTENANCE_IMPACTED_BOOKING_STATUSES,
        extra_event_data={
            "ticket_id": str(ticket.id),
            "ticket_number": ticket.ticket_number,
        },
        idempotency_key=f"labops-maint-impact:{ticket.id}:{hist.id}",
        skip_already_flagged=True,
    )

    AuditService.log_tenant_event(
        tenant_id=tenant_id,
        action="labops.asset_status_changed",
        resource_type="asset",
        resource_id=asset.id,
        actor_user_id=actor_user_id,
        actor_membership_id=actor_membership_id,
        changes={
            "from_status": old_status,
            "to_status": AssetOperationalStatus.UNDER_MAINTENANCE,
            "ticket_id": str(ticket.id),
            "ticket_number": ticket.ticket_number,
            "reason": reason,
        },
        ip_address=ip_address,
        user_agent=user_agent,
    )
    OutboxService.publish(
        event_type="labops.asset.status_changed",
        aggregate_type="asset",
        aggregate_id=asset.id,
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        actor_membership_id=actor_membership_id,
        data={
            "asset_id": str(asset.id),
            "asset_code": asset.asset_code,
            "name": asset.name,
            "from_status": old_status,
            "to_status": AssetOperationalStatus.UNDER_MAINTENANCE,
            "ticket_id": str(ticket.id),
            "ticket_number": ticket.ticket_number,
            "reason": reason,
            "impacted_bookings_count": booking_impact.impacted_count,
        },
        idempotency_key=f"labops-asset-status:{asset.id}:{hist.id}",
    )
    return booking_impact


def _restore_asset_active_after_maintenance(
    *,
    tenant_id: uuid.UUID,
    asset: Asset,
    ticket: MaintenanceTicket,
    reason: str,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None,
    user_agent: str,
) -> bool:
    if asset.operational_status != AssetOperationalStatus.UNDER_MAINTENANCE:
        return False
    has_other_open_ticket = (
        MaintenanceTicket.objects.for_tenant(tenant_id)
        .filter(asset_id=asset.id)
        .exclude(Q(id=ticket.id) | Q(status__in=_TERMINAL_TICKET_STATES))
        .exists()
    )
    if has_other_open_ticket:
        return False
    old_status = asset.operational_status
    asset.operational_status = AssetOperationalStatus.ACTIVE
    asset.full_clean()
    asset.save(update_fields=["operational_status", "updated_at"])

    hist = AssetStatusHistory.objects.create(
        tenant_id=tenant_id,
        asset_id=asset.id,
        from_status=old_status,
        to_status=AssetOperationalStatus.ACTIVE,
        from_condition=asset.condition,
        to_condition=asset.condition,
        changed_by_membership_id=actor_membership_id,
        reason=reason,
    )
    AuditService.log_tenant_event(
        tenant_id=tenant_id,
        action="labops.asset_status_changed",
        resource_type="asset",
        resource_id=asset.id,
        actor_user_id=actor_user_id,
        actor_membership_id=actor_membership_id,
        changes={
            "from_status": old_status,
            "to_status": AssetOperationalStatus.ACTIVE,
            "ticket_id": str(ticket.id),
            "ticket_number": ticket.ticket_number,
            "reason": reason,
        },
        ip_address=ip_address,
        user_agent=user_agent,
    )
    OutboxService.publish(
        event_type="labops.asset.status_changed",
        aggregate_type="asset",
        aggregate_id=asset.id,
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        actor_membership_id=actor_membership_id,
        data={
            "asset_id": str(asset.id),
            "asset_code": asset.asset_code,
            "name": asset.name,
            "from_status": old_status,
            "to_status": AssetOperationalStatus.ACTIVE,
            "ticket_id": str(ticket.id),
            "ticket_number": ticket.ticket_number,
            "reason": reason,
            "impacted_bookings_count": 0,
        },
        idempotency_key=f"labops-asset-status:{asset.id}:{hist.id}",
    )
    return True


def create_maintenance_ticket(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    title: str,
    description: str,
    priority: str = MaintenancePriority.MEDIUM,
    attachment_file_ids: tuple[uuid.UUID, ...] | list[uuid.UUID] = (),
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> MaintenanceMutationResult:
    """Create an asset-linked maintenance ticket with atomic numbering."""
    validated_tenant = require_matching_tenant(tenant_id)
    if actor_membership_id is None:
        raise ValidationDomainError(
            "An active tenant membership is required to report maintenance."
        )
    clean_title = (title or "").strip()
    clean_desc = (description or "").strip()
    if not clean_title or len(clean_title) > 200:
        raise ValidationDomainError("Ticket title must be 1-200 characters.")
    if not clean_desc:
        raise ValidationDomainError("Detailed fault description is required.")
    if priority not in MaintenancePriority.values:
        raise ValidationDomainError(f"Unsupported maintenance priority '{priority}'.")

    unique_file_ids = list(dict.fromkeys(fid for fid in attachment_file_ids if fid))
    now = timezone.now()
    ticket_year = now.year

    with _LOCAL_TICKET_SEQ_LOCK, transaction.atomic():
        asset = (
            Asset.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=asset_id)
            .first()
        )
        if asset is None:
            raise ResourceNotFoundDomainError(
                "Referenced equipment asset was not found."
            )
        if scope is not None and not scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                "Reporting maintenance on this asset lies outside your scope."
            )
        if asset.operational_status in RETIRED_ASSET_STATUSES:
            raise InvalidStateTransitionError(
                "Cannot open maintenance ticket for "
                f"'{asset.operational_status}' equipment."
            )

        lab = (
            Laboratory.objects.for_tenant(validated_tenant)
            .filter(id=asset.laboratory_id)
            .only("id", "incharge_membership_id")
            .first()
        )

        _acquire_ticket_sequence_lock(tenant_id=validated_tenant, year=ticket_year)
        ticket_number = _next_ticket_number(
            tenant_id=validated_tenant, year=ticket_year
        )

        try:
            ticket = cast(
                MaintenanceTicket,
                MaintenanceTicket.objects.create(
                    tenant_id=validated_tenant,
                    asset_id=asset.id,
                    laboratory_id=asset.laboratory_id,
                    ticket_number=ticket_number,
                    title=clean_title,
                    description=clean_desc,
                    priority=priority,
                    status=MaintenanceTicketStatus.OPEN,
                    reported_by_membership_id=actor_membership_id,
                    reported_at=now,
                ),
            )
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "Concurrent maintenance ticket numbering conflict; please retry."
            ) from exc

        for file_id in unique_file_ids:
            validate_labops_file_for_linking(
                tenant_id=validated_tenant,
                file_record_id=file_id,
                scope=scope,
                actor_membership_id=actor_membership_id,
                exclude_ticket_id=ticket.id,
            )
            MaintenanceAttachment.objects.create(
                tenant_id=validated_tenant,
                ticket_id=ticket.id,
                file_record_id=file_id,
                caption="Initial fault evidence",
            )

        recipients = resolve_scoped_lab_recipients(
            tenant_id=validated_tenant,
            campus_id=asset.campus_id,
            department_id=asset.department_id,
            permission_codes=("labops.maintenance.assign",),
            explicit_membership_ids=((lab.incharge_membership_id,) if lab else ()),
        )
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.maintenance_created",
            resource_type="maintenance_ticket",
            resource_id=ticket.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "ticket_number": ticket.ticket_number,
                "asset_id": str(asset.id),
                "laboratory_id": str(asset.laboratory_id),
                "priority": ticket.priority,
                "status": ticket.status,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.maintenance.reported",
            aggregate_type="maintenance_ticket",
            aggregate_id=ticket.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "ticket_id": str(ticket.id),
                "ticket_number": ticket.ticket_number,
                "asset_id": str(asset.id),
                "asset_code": asset.asset_code,
                "asset_name": asset.name,
                "title": ticket.title,
                "priority": ticket.priority,
                "recipient_membership_ids": [str(mid) for mid in recipients],
                "action_url": f"/labops/maintenance/{ticket.id}",
            },
            idempotency_key=f"mnt_rep:{ticket.id}",
        )
        return MaintenanceMutationResult(ticket=ticket, asset=asset)


def triage_maintenance_ticket(
    *,
    tenant_id: uuid.UUID,
    ticket_id: uuid.UUID,
    expected_updated_at: datetime,
    priority: str | None = None,
    mark_asset_under_maintenance: bool = False,
    reason: str = "",
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> MaintenanceMutationResult:
    """Triage an OPEN ticket into IN_REVIEW with optional asset outage flag."""
    validated_tenant = require_matching_tenant(tenant_id)
    if priority is not None and priority not in MaintenancePriority.values:
        raise ValidationDomainError(f"Unsupported maintenance priority '{priority}'.")

    with transaction.atomic():
        ticket = (
            MaintenanceTicket.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=ticket_id)
            .first()
        )
        if ticket is None:
            raise ResourceNotFoundDomainError("Maintenance ticket was not found.")
        asset = (
            Asset.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=ticket.asset_id)
            .first()
        )
        if asset is None:
            raise ResourceNotFoundDomainError(
                "Referenced equipment asset was not found."
            )
        _assert_ticket_scope(
            tenant_id=validated_tenant,
            ticket=ticket,
            asset=asset,
            scope=scope,
            action_label="Triaging this maintenance ticket",
        )
        assert_expected_updated_at(
            current_updated_at=ticket.updated_at,
            expected_updated_at=expected_updated_at,
            resource_type="maintenance_ticket",
            resource_id=ticket.id,
        )
        if ticket.status != MaintenanceTicketStatus.OPEN:
            raise InvalidStateTransitionError(
                "Only OPEN tickets can be triaged into IN_REVIEW "
                f"(current: {ticket.status})."
            )

        from_status = ticket.status
        ticket.status = MaintenanceTicketStatus.IN_REVIEW
        update_fields = ["status", "updated_at"]
        if priority is not None and priority != ticket.priority:
            ticket.priority = priority
            update_fields.append("priority")
        ticket.save(update_fields=update_fields)

        booking_impact = _EMPTY_BOOKING_IMPACT
        if mark_asset_under_maintenance:
            outage_reason = (reason or "").strip() or (
                f"Maintenance ticket {ticket.ticket_number} triaged into review."
            )
            booking_impact = _transition_asset_under_maintenance(
                tenant_id=validated_tenant,
                asset=asset,
                ticket=ticket,
                reason=outage_reason,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                ip_address=ip_address,
                user_agent=user_agent,
            )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.maintenance_triaged",
            resource_type="maintenance_ticket",
            resource_id=ticket.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "ticket_number": ticket.ticket_number,
                "from_status": from_status,
                "to_status": ticket.status,
                "priority": ticket.priority,
                "mark_asset_under_maintenance": mark_asset_under_maintenance,
                "impacted_bookings_count": booking_impact.impacted_count,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.maintenance.status_changed",
            aggregate_type="maintenance_ticket",
            aggregate_id=ticket.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "ticket_id": str(ticket.id),
                "ticket_number": ticket.ticket_number,
                "from_status": from_status,
                "to_status": ticket.status,
                "target_membership_id": str(ticket.reported_by_membership_id),
                "recipient_membership_ids": [str(ticket.reported_by_membership_id)],
                "action_url": f"/labops/maintenance/{ticket.id}",
            },
            idempotency_key=f"mnt_st:{ticket.id}:IN_REVIEW:{generate_uuid7()}",
        )
        return MaintenanceMutationResult(
            ticket=ticket,
            asset=asset,
            booking_impact=booking_impact,
        )


def assign_maintenance_technician(
    *,
    tenant_id: uuid.UUID,
    ticket_id: uuid.UUID,
    technician_membership_id: uuid.UUID,
    expected_updated_at: datetime,
    notes: str = "",
    mark_asset_under_maintenance: bool = False,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> MaintenanceMutationResult:
    """Assign or reassign a qualified scoped technician atomically."""
    validated_tenant = require_matching_tenant(tenant_id)
    if actor_membership_id is None:
        raise ValidationDomainError(
            "An active tenant membership is required to assign technicians."
        )
    clean_notes = (notes or "").strip()

    with transaction.atomic():
        ticket = (
            MaintenanceTicket.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=ticket_id)
            .first()
        )
        if ticket is None:
            raise ResourceNotFoundDomainError("Maintenance ticket was not found.")
        asset = (
            Asset.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=ticket.asset_id)
            .first()
        )
        if asset is None:
            raise ResourceNotFoundDomainError(
                "Referenced equipment asset was not found."
            )
        _assert_ticket_scope(
            tenant_id=validated_tenant,
            ticket=ticket,
            asset=asset,
            scope=scope,
            action_label="Assigning this maintenance ticket",
        )
        assert_expected_updated_at(
            current_updated_at=ticket.updated_at,
            expected_updated_at=expected_updated_at,
            resource_type="maintenance_ticket",
            resource_id=ticket.id,
        )
        if ticket.status not in _ASSIGNABLE_TICKET_STATES:
            raise InvalidStateTransitionError(
                f"Cannot assign technician while ticket is '{ticket.status}'."
            )

        tech_member = (
            Membership.objects.filter(
                tenant_id=validated_tenant,
                id=technician_membership_id,
                status=MembershipStatus.ACTIVE,
                user__status=UserStatus.ACTIVE,
            )
            .only(
                "id",
                "tenant_id",
                "status",
                "scope_level",
                "primary_campus_id",
                "primary_department_id",
                "scoped_campus_ids",
                "scoped_department_ids",
                "permission_version",
            )
            .first()
        )
        if tech_member is None:
            raise ValidationDomainError(
                "Assigned technician must be an active member of this institution."
            )

        tech_scope = ScopeResolver(tech_member)
        if not tech_scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                "Selected technician's institutional scope does not cover this asset."
            )
        if scope is not None and scope.scope_level != ScopeLevel.TENANT:
            if tech_member.scope_level == ScopeLevel.OWNED_ONLY:
                if not scope.allows_location(
                    campus_id=tech_member.primary_campus_id,
                    department_id=tech_member.primary_department_id,
                    owner_membership_id=tech_member.id,
                ):
                    raise PermissionDeniedDomainError(
                        "Selected technician lies outside your institutional scope."
                    )
            elif tech_member.scope_level == ScopeLevel.CAMPUS:
                campus_candidates = tech_scope.campus_ids or (
                    (str(tech_member.primary_campus_id),)
                    if tech_member.primary_campus_id
                    else ()
                )
                if not any(
                    scope.allows_location(
                        campus_id=cid_val,
                        department_id=asset.department_id,
                    )
                    for cid_val in campus_candidates
                ):
                    raise PermissionDeniedDomainError(
                        "Selected technician lies outside your institutional scope."
                    )
            elif tech_member.scope_level == ScopeLevel.DEPARTMENT:
                dept_candidates = tech_scope.department_ids or (
                    (str(tech_member.primary_department_id),)
                    if tech_member.primary_department_id
                    else ()
                )
                if not any(
                    scope.allows_location(
                        campus_id=asset.campus_id,
                        department_id=did_val,
                    )
                    for did_val in dept_candidates
                ):
                    raise PermissionDeniedDomainError(
                        "Selected technician lies outside your institutional scope."
                    )

        tech_rbac = evaluate_membership_rbac(tech_member)
        if not any(
            perm in tech_rbac.permissions for perm in MAINTENANCE_EXECUTION_PERMISSIONS
        ):
            raise ValidationDomainError(
                "Selected member does not hold maintenance execution permissions."
            )

        MaintenanceAssignment.objects.for_tenant(validated_tenant).filter(
            ticket_id=ticket.id,
            is_current=True,
        ).select_for_update().update(is_current=False)

        assignment = cast(
            MaintenanceAssignment,
            MaintenanceAssignment.objects.create(
                tenant_id=validated_tenant,
                ticket_id=ticket.id,
                technician_membership_id=tech_member.id,
                assigned_by_membership_id=actor_membership_id,
                is_current=True,
                notes=clean_notes,
            ),
        )

        from_status = ticket.status
        if ticket.status in {
            MaintenanceTicketStatus.OPEN,
            MaintenanceTicketStatus.IN_REVIEW,
        }:
            ticket.status = MaintenanceTicketStatus.ASSIGNED
        ticket.save(update_fields=["status", "updated_at"])

        booking_impact = _EMPTY_BOOKING_IMPACT
        if mark_asset_under_maintenance:
            booking_impact = _transition_asset_under_maintenance(
                tenant_id=validated_tenant,
                asset=asset,
                ticket=ticket,
                reason=clean_notes or f"Maintenance {ticket.ticket_number} assigned.",
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                ip_address=ip_address,
                user_agent=user_agent,
            )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.maintenance_assigned",
            resource_type="maintenance_ticket",
            resource_id=ticket.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "ticket_number": ticket.ticket_number,
                "assignment_id": str(assignment.id),
                "technician_membership_id": str(tech_member.id),
                "from_status": from_status,
                "to_status": ticket.status,
                "impacted_bookings_count": booking_impact.impacted_count,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.maintenance.assigned",
            aggregate_type="maintenance_ticket",
            aggregate_id=ticket.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "ticket_id": str(ticket.id),
                "ticket_number": ticket.ticket_number,
                "assignment_id": str(assignment.id),
                "asset_id": str(asset.id),
                "asset_code": asset.asset_code,
                "target_membership_id": str(tech_member.id),
                "recipient_membership_ids": [str(tech_member.id)],
                "action_url": f"/labops/maintenance/{ticket.id}",
            },
            idempotency_key=f"mnt_asg:{assignment.id}",
        )
        return MaintenanceMutationResult(
            ticket=ticket,
            asset=asset,
            assignment=assignment,
            booking_impact=booking_impact,
        )


def add_maintenance_record(
    *,
    tenant_id: uuid.UUID,
    ticket_id: uuid.UUID,
    work_summary: str,
    parts_replaced: str = "",
    repair_cost_paise: int = 0,
    external_vendor_name: str = "",
    downtime_minutes: int = 0,
    performed_at: datetime | None = None,
    attachment_file_ids: tuple[uuid.UUID, ...] | list[uuid.UUID] = (),
    scope: ScopeResolver | None,
    caller_permissions: frozenset[str] | set[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> MaintenanceRecord:
    """Append an immutable repair record with monetary cost in integer paise."""
    validated_tenant = require_matching_tenant(tenant_id)
    if actor_membership_id is None:
        raise ValidationDomainError(
            "An active tenant membership is required to log repair records."
        )
    clean_summary = (work_summary or "").strip()
    if not clean_summary:
        raise ValidationDomainError("Repair work summary cannot be blank.")
    if int(repair_cost_paise) < 0:
        raise ValidationDomainError("Repair cost (paise) cannot be negative.")
    if int(downtime_minutes) < 0:
        raise ValidationDomainError("Downtime minutes cannot be negative.")
    clean_vendor = (external_vendor_name or "").strip()[:160]
    unique_file_ids = list(dict.fromkeys(fid for fid in attachment_file_ids if fid))

    with transaction.atomic():
        ticket = (
            MaintenanceTicket.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=ticket_id)
            .first()
        )
        if ticket is None:
            raise ResourceNotFoundDomainError("Maintenance ticket was not found.")
        asset = (
            Asset.objects.for_tenant(validated_tenant)
            .filter(id=ticket.asset_id)
            .first()
        )
        if asset is None:
            raise ResourceNotFoundDomainError(
                "Referenced equipment asset was not found."
            )
        _assert_ticket_scope(
            tenant_id=validated_tenant,
            ticket=ticket,
            asset=asset,
            scope=scope,
            action_label="Logging repair work on this ticket",
        )
        _assert_ticket_worker_or_manager(
            tenant_id=validated_tenant,
            ticket=ticket,
            actor_membership_id=actor_membership_id,
            caller_permissions=caller_permissions,
        )
        if ticket.status not in _WORKLOG_ALLOWED_STATES:
            raise InvalidStateTransitionError(
                f"Cannot append repair worklogs while ticket is '{ticket.status}'."
            )

        record = cast(
            MaintenanceRecord,
            MaintenanceRecord.objects.create(
                tenant_id=validated_tenant,
                ticket_id=ticket.id,
                performed_by_membership_id=actor_membership_id,
                work_summary=clean_summary,
                parts_replaced=(parts_replaced or "").strip(),
                repair_cost_paise=int(repair_cost_paise),
                external_vendor_name=clean_vendor,
                downtime_minutes=int(downtime_minutes),
                performed_at=performed_at or timezone.now(),
            ),
        )

        for file_id in unique_file_ids:
            validate_labops_file_for_linking(
                tenant_id=validated_tenant,
                file_record_id=file_id,
                scope=scope,
                actor_membership_id=actor_membership_id,
                exclude_ticket_id=ticket.id,
            )
            MaintenanceAttachment.objects.create(
                tenant_id=validated_tenant,
                ticket_id=ticket.id,
                maintenance_record_id=record.id,
                file_record_id=file_id,
                caption="Repair evidence",
            )

        ticket.save(update_fields=["updated_at"])
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.maintenance_record_added",
            resource_type="maintenance_record",
            resource_id=record.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "ticket_id": str(ticket.id),
                "ticket_number": ticket.ticket_number,
                "repair_cost_paise": record.repair_cost_paise,
                "downtime_minutes": record.downtime_minutes,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return record


def close_maintenance_ticket(
    *,
    tenant_id: uuid.UUID,
    ticket_id: uuid.UUID,
    expected_updated_at: datetime,
    restore_asset_active: bool = True,
    closing_notes: str = "",
    scope: ScopeResolver | None,
    caller_permissions: frozenset[str] | set[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> MaintenanceMutationResult:
    """Verify repair logs and close a RESOLVED ticket (requires .close perm)."""
    validated_tenant = require_matching_tenant(tenant_id)
    perms = caller_permissions if caller_permissions is not None else frozenset()
    if caller_permissions is not None and "labops.maintenance.close" not in perms:
        raise PermissionDeniedDomainError(
            "Closing maintenance tickets requires labops.maintenance.close permission."
        )

    with transaction.atomic():
        ticket = (
            MaintenanceTicket.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=ticket_id)
            .first()
        )
        if ticket is None:
            raise ResourceNotFoundDomainError("Maintenance ticket was not found.")
        asset = (
            Asset.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=ticket.asset_id)
            .first()
        )
        if asset is None:
            raise ResourceNotFoundDomainError(
                "Referenced equipment asset was not found."
            )
        _assert_ticket_scope(
            tenant_id=validated_tenant,
            ticket=ticket,
            asset=asset,
            scope=scope,
            action_label="Closing this maintenance ticket",
        )
        assert_expected_updated_at(
            current_updated_at=ticket.updated_at,
            expected_updated_at=expected_updated_at,
            resource_type="maintenance_ticket",
            resource_id=ticket.id,
        )
        if ticket.status != MaintenanceTicketStatus.RESOLVED:
            raise InvalidStateTransitionError(
                "Only RESOLVED maintenance tickets can be closed "
                f"(current: {ticket.status})."
            )

        has_records = (
            MaintenanceRecord.objects.for_tenant(validated_tenant)
            .filter(ticket_id=ticket.id)
            .exists()
        )
        if not has_records:
            raise ValidationDomainError(
                "At least one maintenance repair record is required before "
                "closing a ticket.",
                field_errors={
                    "maintenance_records": [
                        {
                            "code": "MAINTENANCE_RECORD_REQUIRED",
                            "message": "Log at least one repair record before closing.",
                        }
                    ]
                },
            )

        ticket.status = MaintenanceTicketStatus.CLOSED
        ticket.closed_at = timezone.now()
        ticket.save(update_fields=["status", "closed_at", "updated_at"])

        clean_notes = (closing_notes or "").strip()
        if restore_asset_active:
            _restore_asset_active_after_maintenance(
                tenant_id=validated_tenant,
                asset=asset,
                ticket=ticket,
                reason=clean_notes
                or f"Maintenance {ticket.ticket_number} verified and closed.",
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                ip_address=ip_address,
                user_agent=user_agent,
            )

        current_assignment = (
            MaintenanceAssignment.objects.for_tenant(validated_tenant)
            .filter(ticket_id=ticket.id, is_current=True)
            .first()
        )
        recipients = sorted(
            {
                mid
                for mid in (
                    ticket.reported_by_membership_id,
                    current_assignment.technician_membership_id
                    if current_assignment is not None
                    else None,
                )
                if mid is not None
            },
            key=str,
        )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.maintenance_closed",
            resource_type="maintenance_ticket",
            resource_id=ticket.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "ticket_number": ticket.ticket_number,
                "restore_asset_active": restore_asset_active,
                "asset_status": asset.operational_status,
                "closing_notes": clean_notes,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.maintenance.closed",
            aggregate_type="maintenance_ticket",
            aggregate_id=ticket.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "ticket_id": str(ticket.id),
                "ticket_number": ticket.ticket_number,
                "asset_id": str(asset.id),
                "asset_code": asset.asset_code,
                "asset_name": asset.name,
                "resolution_summary": clean_notes,
                "recipient_membership_ids": [str(mid) for mid in recipients],
                "action_url": f"/labops/maintenance/{ticket.id}",
            },
            idempotency_key=f"mnt_cls:{ticket.id}",
        )
        return MaintenanceMutationResult(
            ticket=ticket,
            asset=asset,
            assignment=current_assignment,
        )


def cancel_maintenance_ticket(
    *,
    tenant_id: uuid.UUID,
    ticket_id: uuid.UUID,
    expected_updated_at: datetime,
    reason: str = "",
    restore_asset_active: bool = False,
    scope: ScopeResolver | None,
    caller_permissions: frozenset[str] | set[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> MaintenanceMutationResult:
    """Cancel an OPEN, IN_REVIEW, or ASSIGNED maintenance ticket cleanly."""
    validated_tenant = require_matching_tenant(tenant_id)
    perms = caller_permissions if caller_permissions is not None else frozenset()
    is_manager = (
        "labops.maintenance.assign" in perms or "labops.maintenance.close" in perms
    )

    with transaction.atomic():
        ticket = (
            MaintenanceTicket.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=ticket_id)
            .first()
        )
        if ticket is None:
            raise ResourceNotFoundDomainError("Maintenance ticket was not found.")
        asset = (
            Asset.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=ticket.asset_id)
            .first()
        )
        if asset is None:
            raise ResourceNotFoundDomainError(
                "Referenced equipment asset was not found."
            )
        _assert_ticket_scope(
            tenant_id=validated_tenant,
            ticket=ticket,
            asset=asset,
            scope=scope,
            action_label="Cancelling this maintenance ticket",
        )
        if not is_manager:
            is_reporter = (
                actor_membership_id is not None
                and ticket.reported_by_membership_id == actor_membership_id
                and ticket.status
                in {MaintenanceTicketStatus.OPEN, MaintenanceTicketStatus.IN_REVIEW}
                and "labops.maintenance.create" in perms
            )
            if not is_reporter:
                raise PermissionDeniedDomainError(
                    "Only maintenance managers or the reporter (before work starts) "
                    "can cancel tickets."
                )

        assert_expected_updated_at(
            current_updated_at=ticket.updated_at,
            expected_updated_at=expected_updated_at,
            resource_type="maintenance_ticket",
            resource_id=ticket.id,
        )
        if ticket.status not in _CANCELLABLE_TICKET_STATES:
            raise InvalidStateTransitionError(
                f"Cannot cancel a ticket in status '{ticket.status}'."
            )

        from_status = ticket.status
        ticket.status = MaintenanceTicketStatus.CANCELLED
        ticket.save(update_fields=["status", "updated_at"])

        clean_reason = (reason or "").strip()
        if restore_asset_active and is_manager:
            _restore_asset_active_after_maintenance(
                tenant_id=validated_tenant,
                asset=asset,
                ticket=ticket,
                reason=clean_reason
                or f"Maintenance {ticket.ticket_number} cancelled; asset restored.",
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                ip_address=ip_address,
                user_agent=user_agent,
            )

        recipients = resolve_scoped_lab_recipients(
            tenant_id=validated_tenant,
            campus_id=asset.campus_id,
            department_id=asset.department_id,
            permission_codes=("labops.maintenance.assign",),
            explicit_membership_ids=(ticket.reported_by_membership_id,),
        )
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.maintenance_cancelled",
            resource_type="maintenance_ticket",
            resource_id=ticket.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "ticket_number": ticket.ticket_number,
                "from_status": from_status,
                "to_status": ticket.status,
                "reason": clean_reason,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.maintenance.status_changed",
            aggregate_type="maintenance_ticket",
            aggregate_id=ticket.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "ticket_id": str(ticket.id),
                "ticket_number": ticket.ticket_number,
                "from_status": from_status,
                "to_status": ticket.status,
                "reason": clean_reason,
                "recipient_membership_ids": [str(mid) for mid in recipients],
                "action_url": f"/labops/maintenance/{ticket.id}",
            },
            idempotency_key=f"mnt_st:{ticket.id}:CANCELLED:{generate_uuid7()}",
        )
        return MaintenanceMutationResult(ticket=ticket, asset=asset)


def transition_maintenance_ticket(
    *,
    tenant_id: uuid.UUID,
    ticket_id: uuid.UUID,
    expected_updated_at: datetime,
    status_value: str | None = None,
    priority: str | None = None,
    title: str | None = None,
    description: str | None = None,
    mark_asset_under_maintenance: bool = False,
    restore_asset_active: bool = False,
    reason: str = "",
    scope: ScopeResolver | None,
    caller_permissions: frozenset[str] | set[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> MaintenanceMutationResult:
    """Update ticket details/status along governed transitions & outage side effects."""
    validated_tenant = require_matching_tenant(tenant_id)
    if status_value is not None and status_value not in MaintenanceTicketStatus.values:
        raise ValidationDomainError(f"Unsupported ticket status '{status_value}'.")
    if priority is not None and priority not in MaintenancePriority.values:
        raise ValidationDomainError(f"Unsupported maintenance priority '{priority}'.")

    if status_value == MaintenanceTicketStatus.CLOSED:
        return close_maintenance_ticket(
            tenant_id=validated_tenant,
            ticket_id=ticket_id,
            expected_updated_at=expected_updated_at,
            restore_asset_active=restore_asset_active,
            closing_notes=reason,
            scope=scope,
            caller_permissions=caller_permissions,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
    if status_value == MaintenanceTicketStatus.CANCELLED:
        return cancel_maintenance_ticket(
            tenant_id=validated_tenant,
            ticket_id=ticket_id,
            expected_updated_at=expected_updated_at,
            reason=reason,
            restore_asset_active=restore_asset_active,
            scope=scope,
            caller_permissions=caller_permissions,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
    if status_value == MaintenanceTicketStatus.ASSIGNED:
        raise ValidationDomainError(
            "Use /assign/ to assign a technician before transitioning to ASSIGNED."
        )

    perms = caller_permissions if caller_permissions is not None else frozenset()
    can_mark_outage = any(
        p in perms
        for p in (
            "labops.maintenance.assign",
            "labops.maintenance.close",
            "labops.assets.update",
        )
    )
    if (
        mark_asset_under_maintenance
        and caller_permissions is not None
        and not can_mark_outage
    ):
        raise PermissionDeniedDomainError(
            "Marking equipment UNDER_MAINTENANCE requires manager or asset "
            "update privileges."
        )

    with transaction.atomic():
        ticket = (
            MaintenanceTicket.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=ticket_id)
            .first()
        )
        if ticket is None:
            raise ResourceNotFoundDomainError("Maintenance ticket was not found.")
        asset = (
            Asset.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=ticket.asset_id)
            .first()
        )
        if asset is None:
            raise ResourceNotFoundDomainError(
                "Referenced equipment asset was not found."
            )
        _assert_ticket_scope(
            tenant_id=validated_tenant,
            ticket=ticket,
            asset=asset,
            scope=scope,
            action_label="Updating this maintenance ticket",
        )

        require_mgr = status_value == MaintenanceTicketStatus.IN_REVIEW
        _assert_ticket_worker_or_manager(
            tenant_id=validated_tenant,
            ticket=ticket,
            actor_membership_id=actor_membership_id,
            caller_permissions=caller_permissions,
            require_manager=require_mgr,
        )
        assert_expected_updated_at(
            current_updated_at=ticket.updated_at,
            expected_updated_at=expected_updated_at,
            resource_type="maintenance_ticket",
            resource_id=ticket.id,
        )

        if ticket.status in {
            MaintenanceTicketStatus.CLOSED,
            MaintenanceTicketStatus.CANCELLED,
        }:
            raise InvalidStateTransitionError(
                f"Tickets in terminal status '{ticket.status}' cannot be modified."
            )

        changes: dict[str, object] = {}
        from_status = ticket.status

        if status_value is not None and status_value != ticket.status:
            allowed_next = _ALLOWED_TICKET_TRANSITIONS.get(ticket.status, frozenset())
            if status_value not in allowed_next:
                raise InvalidStateTransitionError(
                    "Cannot transition maintenance ticket from "
                    f"'{ticket.status}' to '{status_value}'."
                )
            changes["status"] = {"from": ticket.status, "to": status_value}
            ticket.status = status_value
            if status_value == MaintenanceTicketStatus.RESOLVED:
                ticket.resolved_at = timezone.now()
            elif (
                from_status == MaintenanceTicketStatus.RESOLVED
                and status_value == MaintenanceTicketStatus.IN_PROGRESS
            ):
                ticket.resolved_at = None
                changes["resolved_at_cleared"] = True

        if priority is not None and priority != ticket.priority:
            if (
                caller_permissions is not None
                and "labops.maintenance.assign" not in perms
                and "labops.maintenance.close" not in perms
            ):
                raise PermissionDeniedDomainError(
                    "Changing ticket priority requires labops.maintenance.assign."
                )
            changes["priority"] = {"from": ticket.priority, "to": priority}
            ticket.priority = priority

        if title is not None:
            clean_title = title.strip()
            if not clean_title or len(clean_title) > 200:
                raise ValidationDomainError("Ticket title must be 1-200 characters.")
            if clean_title != ticket.title:
                changes["title"] = clean_title
                ticket.title = clean_title

        if description is not None:
            clean_desc = description.strip()
            if not clean_desc:
                raise ValidationDomainError("Ticket description cannot be blank.")
            if clean_desc != ticket.description:
                changes["description"] = "updated"
                ticket.description = clean_desc

        ticket.full_clean()
        ticket.save()

        booking_impact = _EMPTY_BOOKING_IMPACT
        if mark_asset_under_maintenance:
            outage_reason = (reason or "").strip() or (
                f"Equipment placed under maintenance via {ticket.ticket_number}."
            )
            booking_impact = _transition_asset_under_maintenance(
                tenant_id=validated_tenant,
                asset=asset,
                ticket=ticket,
                reason=outage_reason,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                ip_address=ip_address,
                user_agent=user_agent,
            )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.maintenance_updated",
            resource_type="maintenance_ticket",
            resource_id=ticket.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "ticket_number": ticket.ticket_number,
                **changes,
                "mark_asset_under_maintenance": mark_asset_under_maintenance,
                "impacted_bookings_count": booking_impact.impacted_count,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )

        if "status" in changes:
            recipients = resolve_scoped_lab_recipients(
                tenant_id=validated_tenant,
                campus_id=asset.campus_id,
                department_id=asset.department_id,
                permission_codes=("labops.maintenance.assign",),
                explicit_membership_ids=(ticket.reported_by_membership_id,),
            )
            OutboxService.publish(
                event_type="labops.maintenance.status_changed",
                aggregate_type="maintenance_ticket",
                aggregate_id=ticket.id,
                tenant_id=validated_tenant,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                data={
                    "ticket_id": str(ticket.id),
                    "ticket_number": ticket.ticket_number,
                    "from_status": from_status,
                    "to_status": ticket.status,
                    "recipient_membership_ids": [str(mid) for mid in recipients],
                    "action_url": f"/labops/maintenance/{ticket.id}",
                },
                idempotency_key=f"mnt_st:{ticket.id}:{ticket.status}:{generate_uuid7()}",
            )

        return MaintenanceMutationResult(
            ticket=ticket,
            asset=asset,
            booking_impact=booking_impact,
        )
