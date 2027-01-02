"""Shared LabOps event constants and booking impact / restoration helpers."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import UserStatus
from apps.audit.models import AuditLog
from apps.audit.services import AuditService
from apps.core.models import generate_uuid7
from apps.core.tenancy import coerce_uuid
from apps.labops.concurrency import require_matching_tenant
from apps.labops.enums import (
    AssetBookingMode,
    AssetOperationalStatus,
    BookingResourceType,
    BookingStatus,
    LaboratoryStatus,
)
from apps.labops.models import Asset, Booking, Laboratory
from apps.labops.selectors import resolve_members_with_any_permission
from apps.organizations.models import Membership, MembershipStatus, ScopeLevel
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.selectors import (
    OUTCOME_EXCLUDED_RESEARCH_PROJECT_STATUSES,
    get_research_project_stakeholder_membership_ids,
    get_research_project_summaries_by_ids,
)

logger = logging.getLogger("labops.events")

UPCOMING_IMPACTED_BOOKING_STATUSES: tuple[str, ...] = (
    BookingStatus.PENDING,
    BookingStatus.APPROVED,
    BookingStatus.CHECKED_IN,
)

MAINTENANCE_IMPACTED_BOOKING_STATUSES: tuple[str, ...] = (
    BookingStatus.PENDING,
    BookingStatus.APPROVED,
)

RESTORATION_RECONCILABLE_BOOKING_STATUSES: tuple[str, ...] = (
    BookingStatus.PENDING,
    BookingStatus.APPROVED,
)


@dataclass(frozen=True, slots=True)
class BookingImpactSummary:
    """Result returned when laboratory/asset changes flag existing bookings."""

    impacted_count: int
    booking_ids: tuple[uuid.UUID, ...]
    recipient_membership_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True, slots=True)
class BookingRestorationSummary:
    """Result returned when laboratory/asset restoration clears impact flags."""

    cleared_count: int
    booking_ids: tuple[uuid.UUID, ...]
    recipient_membership_ids: tuple[uuid.UUID, ...]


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


def _collect_impact_recipients(
    *,
    tenant_id: uuid.UUID,
    bookings: list[Booking],
) -> tuple[uuid.UUID, ...]:
    """Resolve deduplicated requesters + ResearchOps PI/guides for impacted bookings."""
    recipient_ids: list[uuid.UUID] = []
    seen_recipients: set[uuid.UUID] = set()

    def _add(mid: uuid.UUID | None) -> None:
        if mid is not None and mid not in seen_recipients:
            seen_recipients.add(mid)
            recipient_ids.append(mid)

    project_ids: list[uuid.UUID] = []
    for booking in bookings:
        _add(getattr(booking, "requested_by_membership_id", None))
        proj_id = getattr(booking, "research_project_id", None)
        if proj_id is not None:
            project_ids.append(proj_id)

    if project_ids:
        try:
            stakeholders = get_research_project_stakeholder_membership_ids(
                tenant_id=tenant_id,
                project_ids=project_ids,
            )
        except Exception:
            logger.exception(
                "Unable to resolve ResearchOps stakeholder memberships for tenant=%s; "
                "proceeding with booking requester notifications.",
                tenant_id,
            )
            stakeholders = {}
        for booking in bookings:
            proj_id = getattr(booking, "research_project_id", None)
            if proj_id is None:
                continue
            entry = stakeholders.get(proj_id)
            if entry is None:
                continue
            _add(entry.principal_investigator_id)
            for guide_mid in entry.guide_membership_ids:
                _add(guide_mid)

    return tuple(recipient_ids)


def _asset_is_unobstructed_for_restoration(
    *,
    asset: Asset | None,
    laboratory: Laboratory | None,
) -> bool:
    """Verify asset and parent laboratory permit bookings with zero active lock."""
    if asset is None or laboratory is None:
        return False
    if laboratory.status == LaboratoryStatus.INACTIVE:
        return False
    if asset.operational_status != AssetOperationalStatus.ACTIVE:
        return False
    if not asset.is_bookable:
        return False
    return not (
        asset.booking_mode == AssetBookingMode.FOLLOW_LAB_LOCK
        and laboratory.lock_contained_assets
        and (laboratory.status != LaboratoryStatus.ACTIVE or not laboratory.is_bookable)
    )


def flag_impacted_bookings_and_notify(
    *,
    tenant_id: uuid.UUID,
    resource_type: str,
    resource_id: uuid.UUID,
    resource_code: str,
    resource_name: str,
    impact_reason: str,
    detail_reason: str = "",
    actor_user_id: uuid.UUID | None,
    actor_membership_id: uuid.UUID | None,
    laboratory_id: uuid.UUID | None = None,
    include_lab_bookings: bool = False,
    asset_ids: tuple[uuid.UUID, ...] | list[uuid.UUID] = (),
    impacted_statuses: Iterable[str] | None = None,
    extra_event_data: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    skip_already_flagged: bool = False,
) -> BookingImpactSummary:
    """Set impact_flagged=True on active upcoming bookings without cancelling them."""
    validated_tenant = require_matching_tenant(tenant_id)
    target_statuses = (
        tuple(impacted_statuses)
        if impacted_statuses is not None
        else UPCOMING_IMPACTED_BOOKING_STATUSES
    )
    if not target_statuses:
        return BookingImpactSummary(
            impacted_count=0,
            booking_ids=(),
            recipient_membership_ids=(),
        )
    target_filter = Q()
    has_target = False
    if include_lab_bookings and laboratory_id is not None:
        target_filter |= Q(laboratory_id=laboratory_id)
        has_target = True
    clean_asset_ids = [aid for aid in asset_ids if aid is not None]
    if clean_asset_ids:
        target_filter |= Q(asset_id__in=clean_asset_ids)
        has_target = True

    if not has_target:
        return BookingImpactSummary(
            impacted_count=0,
            booking_ids=(),
            recipient_membership_ids=(),
        )

    now = timezone.now()
    affected = list(
        Booking.objects.for_tenant(validated_tenant)
        .select_for_update()
        .filter(
            target_filter,
            ends_at__gt=now,
            status__in=target_statuses,
        )
        .order_by("id")
    )
    if skip_already_flagged:
        affected = [b for b in affected if not b.impact_flagged]
    if not affected:
        return BookingImpactSummary(
            impacted_count=0,
            booking_ids=(),
            recipient_membership_ids=(),
        )

    booking_ids: list[uuid.UUID] = []
    for booking in affected:
        booking_ids.append(booking.id)
        if not booking.impact_flagged:
            booking.impact_flagged = True
            booking.save(update_fields=["impact_flagged", "updated_at"])
            AuditService.log_tenant_event(
                tenant_id=validated_tenant,
                action="labops.booking.impact_flagged",
                resource_type="booking",
                resource_id=booking.id,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                changes={
                    "impact_reason": impact_reason,
                    "reason": detail_reason or impact_reason,
                    "resource_type": resource_type,
                    "resource_id": str(resource_id),
                },
            )

    recipient_ids = _collect_impact_recipients(
        tenant_id=validated_tenant,
        bookings=affected,
    )

    action_url = (
        f"/labops/laboratories/{resource_id}"
        if resource_type == "laboratory"
        else f"/labops/assets/{resource_id}"
    )
    event_data: dict[str, Any] = {
        **(extra_event_data or {}),
        "resource_type": resource_type,
        "resource_id": str(resource_id),
        "resource_code": resource_code,
        "resource_name": resource_name,
        "impact_reason": impact_reason,
        "detail_reason": detail_reason,
        "affected_booking_ids": [str(bid) for bid in booking_ids],
        "affected_count": len(booking_ids),
        "recipient_membership_ids": [str(mid) for mid in recipient_ids],
        "action_url": action_url,
    }
    resolved_key = (idempotency_key or "").strip() or (
        f"labops-booking-impact:{resource_type}:{resource_id}:{generate_uuid7()}"
    )
    OutboxService.publish(
        event_type="labops.booking.impact_flagged",
        aggregate_type=resource_type,
        aggregate_id=resource_id,
        tenant_id=validated_tenant,
        actor_user_id=actor_user_id,
        actor_membership_id=actor_membership_id,
        data=event_data,
        idempotency_key=resolved_key,
    )
    return BookingImpactSummary(
        impacted_count=len(booking_ids),
        booking_ids=tuple(booking_ids),
        recipient_membership_ids=recipient_ids,
    )


def reconcile_restored_bookings_for_resource(
    *,
    tenant_id: uuid.UUID,
    resource_type: str,
    resource_id: uuid.UUID,
    resource_code: str,
    resource_name: str,
    clearance_reason: str = "",
    actor_user_id: uuid.UUID | None,
    actor_membership_id: uuid.UUID | None,
    laboratory: Laboratory | None = None,
    asset: Asset | None = None,
    contained_assets: Iterable[Asset] = (),
    include_lab_bookings: bool = False,
    idempotency_key: str | None = None,
) -> BookingRestorationSummary:
    """Clear Booking.impact_flagged ONLY when zero active outage/lock blocks booking."""
    validated_tenant = require_matching_tenant(tenant_id)

    assets_by_id: dict[uuid.UUID, Asset] = {}
    if asset is not None:
        assets_by_id[asset.id] = asset
    for item in contained_assets:
        assets_by_id[item.id] = item

    target_filter = Q()
    has_target = False
    if include_lab_bookings and laboratory is not None:
        target_filter |= Q(
            resource_type=BookingResourceType.LABORATORY,
            laboratory_id=laboratory.id,
        )
        has_target = True
    if assets_by_id:
        target_filter |= Q(
            resource_type=BookingResourceType.ASSET,
            asset_id__in=list(assets_by_id.keys()),
        )
        has_target = True

    if not has_target:
        return BookingRestorationSummary(
            cleared_count=0,
            booking_ids=(),
            recipient_membership_ids=(),
        )

    now = timezone.now()
    candidates = list(
        Booking.objects.for_tenant(validated_tenant)
        .select_for_update()
        .filter(
            target_filter,
            ends_at__gt=now,
            status__in=RESTORATION_RECONCILABLE_BOOKING_STATUSES,
            impact_flagged=True,
        )
        .order_by("id")
    )
    if not candidates:
        return BookingRestorationSummary(
            cleared_count=0,
            booking_ids=(),
            recipient_membership_ids=(),
        )

    linked_project_ids = [
        b.research_project_id for b in candidates if b.research_project_id is not None
    ]
    linked_projects = (
        get_research_project_summaries_by_ids(
            tenant_id=validated_tenant,
            project_ids=linked_project_ids,
        )
        if linked_project_ids
        else {}
    )

    cleared_bookings: list[Booking] = []
    for booking in candidates:
        if (
            not booking.impact_flagged
            or booking.status not in RESTORATION_RECONCILABLE_BOOKING_STATUSES
        ):
            continue
        if booking.research_project_id is not None:
            proj_summary = linked_projects.get(booking.research_project_id)
            if (
                proj_summary is None
                or proj_summary.status in OUTCOME_EXCLUDED_RESEARCH_PROJECT_STATUSES
            ):
                continue
        can_clear = False
        if booking.resource_type == BookingResourceType.LABORATORY:
            can_clear = (
                laboratory is not None
                and booking.laboratory_id == laboratory.id
                and laboratory.status == LaboratoryStatus.ACTIVE
                and bool(laboratory.is_bookable)
            )
        elif booking.resource_type == BookingResourceType.ASSET and booking.asset_id:
            target_asset = assets_by_id.get(booking.asset_id)
            can_clear = _asset_is_unobstructed_for_restoration(
                asset=target_asset,
                laboratory=laboratory,
            )
        if can_clear:
            booking.impact_flagged = False
            booking.save(update_fields=["impact_flagged", "updated_at"])
            cleared_bookings.append(booking)
            AuditService.log_tenant_event(
                tenant_id=validated_tenant,
                action="labops.booking.impact_cleared",
                resource_type="booking",
                resource_id=booking.id,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                changes={
                    "reason": (
                        clearance_reason or "Resource restored to active service."
                    ),
                    "resource_type": resource_type,
                    "resource_id": str(resource_id),
                },
            )

    if not cleared_bookings:
        return BookingRestorationSummary(
            cleared_count=0,
            booking_ids=(),
            recipient_membership_ids=(),
        )

    recipient_ids = _collect_impact_recipients(
        tenant_id=validated_tenant,
        bookings=cleared_bookings,
    )
    cleared_ids = tuple(b.id for b in cleared_bookings)
    action_url = (
        f"/labops/laboratories/{resource_id}"
        if resource_type == "laboratory"
        else f"/labops/assets/{resource_id}"
    )
    resolved_key = (idempotency_key or "").strip() or (
        f"labops-booking-restored:{resource_type}:{resource_id}:{generate_uuid7()}"
    )
    OutboxService.publish(
        event_type="labops.booking.impact_cleared",
        aggregate_type=resource_type,
        aggregate_id=resource_id,
        tenant_id=validated_tenant,
        actor_user_id=actor_user_id,
        actor_membership_id=actor_membership_id,
        data={
            "resource_type": resource_type,
            "resource_id": str(resource_id),
            "resource_code": resource_code,
            "resource_name": resource_name,
            "clearance_reason": clearance_reason,
            "restored_booking_ids": [str(bid) for bid in cleared_ids],
            "restored_count": len(cleared_ids),
            "recipient_membership_ids": [str(mid) for mid in recipient_ids],
            "action_url": action_url,
        },
        idempotency_key=resolved_key,
    )
    return BookingRestorationSummary(
        cleared_count=len(cleared_ids),
        booking_ids=cleared_ids,
        recipient_membership_ids=recipient_ids,
    )


def flag_approved_bookings_for_cancelled_project(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    project_code: str = "",
    project_title: str = "",
    cancellation_ref: str = "",
    actor_user_id: uuid.UUID | None = None,
    actor_membership_id: uuid.UUID | None = None,
) -> BookingImpactSummary:
    """Flag upcoming APPROVED project bookings for approver review idempotently."""
    validated_tenant = require_matching_tenant(tenant_id)
    validated_project_id = coerce_uuid(project_id)
    clean_code = (project_code or "").strip()
    clean_title = (project_title or "").strip()
    clean_cancel_ref = (cancellation_ref or "").strip() or str(validated_project_id)

    with transaction.atomic():
        now = timezone.now()
        approved_upcoming = list(
            Booking.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(
                research_project_id=validated_project_id,
                status=BookingStatus.APPROVED,
                ends_at__gt=now,
            )
            .order_by("id")
        )
        if not approved_upcoming:
            return BookingImpactSummary(
                impacted_count=0,
                booking_ids=(),
                recipient_membership_ids=(),
            )

        booking_ids = [b.id for b in approved_upcoming]
        existing_audit_rows = list(
            AuditLog.objects.for_tenant(validated_tenant)
            .filter(
                action="labops.booking.impact_flagged",
                resource_type="booking",
                resource_id__in=booking_ids,
            )
            .only("resource_id", "changes")
        )
        already_flagged_ids = {
            row.resource_id
            for row in existing_audit_rows
            if row.resource_id is not None
            and isinstance(row.changes, dict)
            and str(row.changes.get("project_cancel_history_id") or "")
            == clean_cancel_ref
        }
        pending_review = [
            b for b in approved_upcoming if b.id not in already_flagged_ids
        ]
        if not pending_review:
            return BookingImpactSummary(
                impacted_count=0,
                booking_ids=(),
                recipient_membership_ids=(),
            )

        asset_ids = {b.asset_id for b in pending_review if b.asset_id is not None}
        assets_by_id: dict[uuid.UUID, Asset] = {}
        if asset_ids:
            assets_by_id = {
                a.id: a
                for a in Asset.objects.for_tenant(validated_tenant)
                .filter(id__in=asset_ids)
                .only("id", "laboratory_id", "campus_id", "department_id")
            }

        lab_ids = {
            b.laboratory_id for b in pending_review if b.laboratory_id is not None
        }
        for asset in assets_by_id.values():
            lab_ids.add(asset.laboratory_id)
        labs_by_id: dict[uuid.UUID, Laboratory] = {}
        if lab_ids:
            labs_by_id = {
                lab.id: lab
                for lab in Laboratory.objects.for_tenant(validated_tenant)
                .filter(id__in=lab_ids)
                .only("id", "campus_id", "department_id")
            }

        proj_label = clean_title or clean_code or str(validated_project_id)
        code_suffix = f" ({clean_code})" if clean_code else ""
        detail_reason = (
            f"Linked research project '{proj_label}'{code_suffix} was cancelled; "
            "approver review required."
        )

        flagged_ids: list[uuid.UUID] = []
        approver_locations: set[tuple[uuid.UUID, uuid.UUID]] = set()
        for booking in pending_review:
            if not booking.impact_flagged:
                booking.impact_flagged = True
                booking.save(update_fields=["impact_flagged", "updated_at"])

            lab: Laboratory | None = None
            target_res_type = "laboratory"
            target_res_id = booking.laboratory_id
            if (
                booking.resource_type == BookingResourceType.ASSET
                and booking.asset_id is not None
            ):
                target_res_type = "asset"
                target_res_id = booking.asset_id
                asset_obj = assets_by_id.get(booking.asset_id)
                if asset_obj is not None:
                    lab = labs_by_id.get(asset_obj.laboratory_id)
                    approver_locations.add(
                        (asset_obj.campus_id, asset_obj.department_id)
                    )
            elif booking.laboratory_id is not None:
                lab = labs_by_id.get(booking.laboratory_id)

            if lab is not None:
                approver_locations.add((lab.campus_id, lab.department_id))

            AuditService.log_tenant_event(
                tenant_id=validated_tenant,
                action="labops.booking.impact_flagged",
                resource_type="booking",
                resource_id=booking.id,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                changes={
                    "impact_reason": "RESEARCH_PROJECT_CANCELLED",
                    "reason": detail_reason,
                    "research_project_id": str(validated_project_id),
                    "project_code": clean_code,
                    "project_cancel_history_id": clean_cancel_ref,
                    "booking_status_preserved": booking.status,
                    "resource_type": target_res_type,
                    "resource_id": str(target_res_id) if target_res_id else None,
                },
            )
            flagged_ids.append(booking.id)

        recipient_ids: list[uuid.UUID] = []
        seen_recipients: set[uuid.UUID] = set()
        for campus_id, department_id in sorted(approver_locations, key=str):
            for mid in resolve_scoped_lab_recipients(
                tenant_id=validated_tenant,
                campus_id=campus_id,
                department_id=department_id,
                permission_codes=("labops.bookings.approve",),
            ):
                if mid not in seen_recipients:
                    seen_recipients.add(mid)
                    recipient_ids.append(mid)

        action_url = (
            f"/labops/bookings/{flagged_ids[0]}"
            if len(flagged_ids) == 1
            else "/labops/bookings"
        )
        OutboxService.publish(
            event_type="labops.booking.impact_flagged",
            aggregate_type="research_project",
            aggregate_id=validated_project_id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "impact_reason": "RESEARCH_PROJECT_CANCELLED",
                "research_project_id": str(validated_project_id),
                "project_code": clean_code,
                "project_title": clean_title,
                "project_cancel_history_id": clean_cancel_ref,
                "resource_type": "research_project",
                "resource_id": str(validated_project_id),
                "resource_code": clean_code,
                "resource_name": proj_label,
                "detail_reason": detail_reason,
                "affected_booking_ids": [str(bid) for bid in flagged_ids],
                "affected_count": len(flagged_ids),
                "recipient_membership_ids": [str(mid) for mid in recipient_ids],
                "action_url": action_url,
            },
            idempotency_key=(
                f"prj-cancel-bk-review:{validated_project_id}:{clean_cancel_ref}"
            ),
        )
        return BookingImpactSummary(
            impacted_count=len(flagged_ids),
            booking_ids=tuple(flagged_ids),
            recipient_membership_ids=tuple(recipient_ids),
        )


def _reason_matches_live_obstruction(
    *,
    reason: str,
    resource_type: str,
    asset: Asset | None,
    laboratory: Laboratory | None,
) -> bool:
    """Validate whether a historical audit impact_reason still matches live state."""
    if not reason or reason in {"RESEARCH_PROJECT_CANCELLED", "TRANSFERRED"}:
        return False

    if resource_type == BookingResourceType.LABORATORY:
        if reason == "LABORATORY_STATUS_CHANGED":
            return laboratory is None or laboratory.status != LaboratoryStatus.ACTIVE
        if reason == "LABORATORY_LOCKED":
            return laboratory is not None and (
                laboratory.status == LaboratoryStatus.ACTIVE
                and not bool(laboratory.is_bookable)
            )
        return False

    # BookingResourceType.ASSET
    if reason == "CALIBRATION_FAILED":
        return (
            asset is not None
            and asset.operational_status == AssetOperationalStatus.UNDER_MAINTENANCE
        )
    if reason == "BOOKABILITY_DISABLED":
        return (
            asset is not None
            and asset.operational_status == AssetOperationalStatus.ACTIVE
            and not bool(asset.is_bookable)
        )
    if reason.startswith("ASSET_"):
        return asset is not None and reason == f"ASSET_{asset.operational_status}"
    if reason == "LABORATORY_STATUS_CHANGED":
        if laboratory is None:
            return True
        if laboratory.status == LaboratoryStatus.INACTIVE:
            return True
        return (
            asset is not None
            and asset.booking_mode == AssetBookingMode.FOLLOW_LAB_LOCK
            and bool(laboratory.lock_contained_assets)
            and laboratory.status != LaboratoryStatus.ACTIVE
        )
    if reason == "LABORATORY_LOCKED":
        return (
            laboratory is not None
            and asset is not None
            and asset.booking_mode == AssetBookingMode.FOLLOW_LAB_LOCK
            and bool(laboratory.lock_contained_assets)
            and laboratory.status == LaboratoryStatus.ACTIVE
            and not bool(laboratory.is_bookable)
        )
    return False


def _infer_live_obstruction_reason(
    *,
    resource_type: str,
    asset: Asset | None,
    laboratory: Laboratory | None,
) -> str:
    """Fallback obstruction reason inferred strictly from live resource state."""
    if resource_type == BookingResourceType.LABORATORY:
        if laboratory is None or laboratory.status != LaboratoryStatus.ACTIVE:
            return "LABORATORY_STATUS_CHANGED"
        return "LABORATORY_LOCKED"

    if asset is None:
        return "ASSET_INACTIVE"
    if asset.operational_status != AssetOperationalStatus.ACTIVE:
        return f"ASSET_{asset.operational_status}"
    if not bool(asset.is_bookable):
        return "BOOKABILITY_DISABLED"
    if laboratory is None or laboratory.status != LaboratoryStatus.ACTIVE:
        return "LABORATORY_STATUS_CHANGED"
    return "LABORATORY_LOCKED"


def resolve_effective_booking_impact_reason(
    *,
    booking: Booking,
    laboratory: Laboratory | None,
    asset: Asset | None,
    project_summary: Any | None,
    audit_events: Sequence[Any],
) -> str | None:
    """Resolve active booking impact_reason without surfacing stale history."""
    # Rule 1: Unflagged bookings never carry an active impact reason.
    if not bool(booking.impact_flagged):
        return None

    # Rule 2: Cancelled/rejected linked project keeps project-cancellation priority.
    if (
        project_summary is not None
        and getattr(project_summary, "status", None)
        in OUTCOME_EXCLUDED_RESEARCH_PROJECT_STATUSES
    ):
        return "RESEARCH_PROJECT_CANCELLED"

    # Rule 3: Evaluate live resource obstruction (ignoring non-blocking transfers).
    if booking.resource_type == BookingResourceType.LABORATORY:
        resource_obstructed = (
            laboratory is None
            or laboratory.status != LaboratoryStatus.ACTIVE
            or not bool(laboratory.is_bookable)
        )
    else:
        resource_obstructed = not _asset_is_unobstructed_for_restoration(
            asset=asset,
            laboratory=laboratory,
        )

    # Rule 4: Restored/unobstructed resource returns None (even w/o impact_cleared).
    if not resource_obstructed:
        return None

    # Rules 5-7: Reverse scan audit events since last impact_cleared for live match.
    last_cleared_idx = -1
    for idx, evt in enumerate(audit_events):
        if getattr(evt, "action", None) == "labops.booking.impact_cleared":
            last_cleared_idx = idx

    recent_events = audit_events[last_cleared_idx + 1 :]
    for evt in reversed(recent_events):
        if getattr(evt, "action", None) != "labops.booking.impact_flagged":
            continue
        changes = getattr(evt, "changes", None)
        if not isinstance(changes, dict):
            continue
        raw_reason = str(changes.get("impact_reason") or "").strip()
        if _reason_matches_live_obstruction(
            reason=raw_reason,
            resource_type=booking.resource_type,
            asset=asset,
            laboratory=laboratory,
        ):
            return raw_reason

    # Rule 8: Fallback to live resource state when no matching recent event exists.
    return _infer_live_obstruction_reason(
        resource_type=booking.resource_type,
        asset=asset,
        laboratory=laboratory,
    )
