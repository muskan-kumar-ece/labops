"""Shared LabOps event constants and booking impact notification helpers."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from django.db.models import Q
from django.utils import timezone

from apps.core.models import generate_uuid7
from apps.labops.concurrency import require_matching_tenant
from apps.labops.enums import BookingStatus
from apps.labops.models import Booking
from apps.outbox.services import OutboxService

UPCOMING_IMPACTED_BOOKING_STATUSES: tuple[str, ...] = (
    BookingStatus.PENDING,
    BookingStatus.APPROVED,
    BookingStatus.CHECKED_IN,
)

MAINTENANCE_IMPACTED_BOOKING_STATUSES: tuple[str, ...] = (
    BookingStatus.PENDING,
    BookingStatus.APPROVED,
)


@dataclass(frozen=True, slots=True)
class BookingImpactSummary:
    """Result returned when laboratory/asset changes flag existing bookings."""

    impacted_count: int
    booking_ids: tuple[uuid.UUID, ...]
    recipient_membership_ids: tuple[uuid.UUID, ...]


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
        .order_by("starts_at")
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
    recipient_ids: list[uuid.UUID] = []
    seen_recipients: set[uuid.UUID] = set()
    for booking in affected:
        booking_ids.append(booking.id)
        if not booking.impact_flagged:
            booking.impact_flagged = True
            booking.save(update_fields=["impact_flagged", "updated_at"])
        if booking.requested_by_membership_id not in seen_recipients:
            seen_recipients.add(booking.requested_by_membership_id)
            recipient_ids.append(booking.requested_by_membership_id)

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
        recipient_membership_ids=tuple(recipient_ids),
    )
