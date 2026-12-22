"""Shared LabOps event constants and booking impact / restoration helpers."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from django.db.models import Q
from django.utils import timezone

from apps.audit.services import AuditService
from apps.core.models import generate_uuid7
from apps.labops.concurrency import require_matching_tenant
from apps.labops.enums import (
    AssetBookingMode,
    AssetOperationalStatus,
    BookingResourceType,
    BookingStatus,
    LaboratoryStatus,
)
from apps.labops.models import Asset, Booking, Laboratory
from apps.outbox.services import OutboxService
from apps.researchops.selectors import get_research_project_stakeholder_membership_ids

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

    cleared_bookings: list[Booking] = []
    for booking in candidates:
        if (
            not booking.impact_flagged
            or booking.status not in RESTORATION_RECONCILABLE_BOOKING_STATUSES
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
