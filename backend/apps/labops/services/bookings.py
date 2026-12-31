"""Booking request, conflict exclusion, FOLLOW_LAB_LOCK & lifecycle services."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import cast

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit.services import AuditService
from apps.core.exceptions import (
    BookingConflictError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import coerce_uuid
from apps.labops.concurrency import assert_expected_updated_at, require_matching_tenant
from apps.labops.enums import (
    BLOCKING_BOOKING_STATUSES,
    AssetBookingMode,
    AssetOperationalStatus,
    BookingApprovalDecision,
    BookingResourceType,
    BookingStatus,
    LaboratoryStatus,
)
from apps.labops.exceptions import InvalidStateTransitionError
from apps.labops.models import Asset, Booking, BookingApproval, Laboratory
from apps.labops.selectors import compute_effective_asset_bookable
from apps.labops.services.maintenance import resolve_scoped_lab_recipients
from apps.organizations.models import ScopeLevel
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.selectors import (
    ResearchProjectSummary,
    is_authorized_project_accessor,
    require_linkable_research_project,
)

_MAX_PURPOSE_LEN = 255
_MAX_TRANSFER_RETRY_ATTEMPTS = 3


@dataclass(frozen=True, slots=True)
class BookingConflictItem:
    """Sanitized representation of an overlapping active reservation."""

    booking_id: uuid.UUID
    resource_type: str
    laboratory_id: uuid.UUID | None
    asset_id: uuid.UUID | None
    starts_at: datetime
    ends_at: datetime
    status: str
    conflict_source: str


@dataclass(frozen=True, slots=True)
class BookingAvailabilityResult:
    """Slot availability & cross-level FOLLOW_LAB_LOCK preview response."""

    available: bool
    resource_bookable: bool
    follow_lab_lock_active: bool
    resource_type: str
    laboratory_id: uuid.UUID | None
    asset_id: uuid.UUID | None
    conflicts: tuple[BookingConflictItem, ...]
    reason: str = ""


@dataclass(frozen=True, slots=True)
class BookingMutationResult:
    """Service response pairing mutated Booking with optional immutable approval."""

    booking: Booking
    approval: BookingApproval | None = None
    existing_conflict_count: int = 0


def _ensure_utc_datetime(value: datetime, *, field_name: str) -> datetime:
    if value is None:
        raise ValidationDomainError(f"{field_name} is required.")
    if value.tzinfo is None:
        return timezone.make_aware(value)
    return value


def _validate_booking_target_args(
    *,
    resource_type: str,
    laboratory_id: uuid.UUID | None,
    asset_id: uuid.UUID | None,
) -> tuple[str, uuid.UUID | None, uuid.UUID | None]:
    clean_type = (resource_type or "").strip().upper()
    if clean_type not in BookingResourceType.values:
        raise ValidationDomainError(
            f"Unsupported booking resource_type '{resource_type}'."
        )
    if clean_type == BookingResourceType.LABORATORY:
        if laboratory_id is None or asset_id is not None:
            raise ValidationDomainError(
                "LABORATORY bookings require laboratory_id and must omit asset_id."
            )
        return clean_type, coerce_uuid(laboratory_id), None
    if asset_id is None or laboratory_id is not None:
        raise ValidationDomainError(
            "ASSET bookings require asset_id and must omit laboratory_id."
        )
    return clean_type, None, coerce_uuid(asset_id)


def _assert_resource_bookable_or_error(
    *,
    resource_type: str,
    lab: Laboratory,
    asset: Asset | None,
) -> None:
    if resource_type == BookingResourceType.LABORATORY:
        if lab.status != LaboratoryStatus.ACTIVE:
            raise ValidationDomainError(
                f"Laboratory '{lab.code}' is '{lab.status}' and cannot be booked."
            )
        if not lab.is_bookable:
            raise ValidationDomainError(
                f"Laboratory '{lab.code}' is disabled for booking reservations."
            )
        return

    assert asset is not None
    if lab.status == LaboratoryStatus.INACTIVE:
        raise ValidationDomainError(
            f"Parent laboratory '{lab.code}' is INACTIVE and cannot host bookings."
        )
    if asset.operational_status != AssetOperationalStatus.ACTIVE:
        raise ValidationDomainError(
            f"Equipment '{asset.asset_code}' is '{asset.operational_status}' and "
            "cannot be booked."
        )
    if not asset.is_bookable:
        raise ValidationDomainError(
            f"Equipment '{asset.asset_code}' is not marked bookable."
        )
    if not compute_effective_asset_bookable(asset=asset, laboratory=lab):
        raise ValidationDomainError(
            f"Equipment '{asset.asset_code}' follows parent laboratory lock and "
            f"laboratory '{lab.code}' is currently unavailable ({lab.status})."
        )


def _assert_request_scope(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    resource_type: str,
    lab: Laboratory,
    asset: Asset | None,
    project_summary: ResearchProjectSummary | None = None,
) -> None:
    if scope is None:
        return
    if resource_type == BookingResourceType.LABORATORY:
        allowed = scope.allows_object(lab, owner_attrs=("incharge_membership_id",))
    else:
        assert asset is not None
        allowed = scope.allows_object(asset)
        if (
            not allowed
            and scope.scope_level == ScopeLevel.OWNED_ONLY
            and project_summary is not None
            and lab.campus_id == project_summary.campus_id
            and bool(scope.campus_ids)
            and str(lab.campus_id) in scope.campus_ids
        ):
            allowed = is_authorized_project_accessor(
                tenant_id=tenant_id,
                project_id=project_summary.id,
                membership_id=scope.membership.id,
                scope=scope,
            )
    if not allowed:
        raise PermissionDeniedDomainError(
            "Requesting bookings for this resource lies outside your institutional "
            "scope."
        )


def _assert_approver_scope(
    *,
    scope: ScopeResolver | None,
    lab: Laboratory,
    action_label: str,
) -> None:
    if scope is None:
        return
    if scope.scope_level == ScopeLevel.OWNED_ONLY or not scope.allows_location(
        campus_id=lab.campus_id,
        department_id=lab.department_id,
    ):
        raise PermissionDeniedDomainError(
            f"{action_label} requires campus, department, or tenant scope for "
            "this laboratory."
        )


def _lock_booking_hierarchy_for_target(
    *,
    tenant_id: uuid.UUID,
    resource_type: str,
    laboratory_id: uuid.UUID | None,
    asset_id: uuid.UUID | None,
    lock_contained_follow_assets: bool = False,
) -> tuple[Laboratory, Asset | None, list[Asset]]:
    """Acquire locks strictly in canonical order: Laboratory -> Assets (by id)."""
    if resource_type == BookingResourceType.LABORATORY:
        assert laboratory_id is not None
        lab = (
            Laboratory.objects.for_tenant(tenant_id)
            .select_for_update()
            .filter(id=laboratory_id)
            .first()
        )
        if lab is None:
            raise ResourceNotFoundDomainError("Referenced laboratory was not found.")
        contained: list[Asset] = []
        if lock_contained_follow_assets and lab.lock_contained_assets:
            contained = list(
                Asset.objects.for_tenant(tenant_id)
                .select_for_update()
                .filter(
                    laboratory_id=lab.id,
                    booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
                )
                .order_by("id")
            )
        return cast(Laboratory, lab), None, contained

    assert asset_id is not None
    for _ in range(_MAX_TRANSFER_RETRY_ATTEMPTS):
        snapshot = (
            Asset.objects.for_tenant(tenant_id)
            .filter(id=asset_id)
            .only("id", "laboratory_id")
            .first()
        )
        if snapshot is None:
            raise ResourceNotFoundDomainError(
                "Referenced equipment asset was not found."
            )
        lab = (
            Laboratory.objects.for_tenant(tenant_id)
            .select_for_update()
            .filter(id=snapshot.laboratory_id)
            .first()
        )
        asset = (
            Asset.objects.for_tenant(tenant_id)
            .select_for_update()
            .filter(id=asset_id)
            .first()
        )
        if asset is None:
            raise ResourceNotFoundDomainError(
                "Referenced equipment asset was not found."
            )
        if lab is None:
            raise ResourceNotFoundDomainError("Parent laboratory was not found.")
        if asset.laboratory_id == snapshot.laboratory_id:
            return cast(Laboratory, lab), cast(Asset, asset), []
    raise InvalidStateTransitionError(
        "Equipment asset is currently transferring between laboratories; please retry."
    )


def _find_overlapping_blocking_bookings(
    *,
    tenant_id: uuid.UUID,
    resource_type: str,
    lab: Laboratory,
    asset: Asset | None,
    starts_at: datetime,
    ends_at: datetime,
    exclude_booking_id: uuid.UUID | None = None,
    contained_follow_assets: list[Asset] | None = None,
) -> list[BookingConflictItem]:
    """Identify same-resource and cross-level FOLLOW_LAB_LOCK active overlaps."""
    base_qs = Booking.objects.for_tenant(tenant_id).filter(
        status__in=BLOCKING_BOOKING_STATUSES,
        starts_at__lt=ends_at,
        ends_at__gt=starts_at,
    )
    if exclude_booking_id is not None:
        base_qs = base_qs.exclude(id=exclude_booking_id)

    conflicts: list[BookingConflictItem] = []

    if resource_type == BookingResourceType.LABORATORY:
        for row in base_qs.filter(
            resource_type=BookingResourceType.LABORATORY,
            laboratory_id=lab.id,
        ).order_by("starts_at", "id"):
            conflicts.append(
                BookingConflictItem(
                    booking_id=row.id,
                    resource_type=row.resource_type,
                    laboratory_id=row.laboratory_id,
                    asset_id=row.asset_id,
                    starts_at=row.starts_at,
                    ends_at=row.ends_at,
                    status=row.status,
                    conflict_source="SAME_LABORATORY",
                )
            )
        if lab.lock_contained_assets:
            follow_asset_ids = (
                [a.id for a in contained_follow_assets]
                if contained_follow_assets is not None
                else list(
                    Asset.objects.for_tenant(tenant_id)
                    .filter(
                        laboratory_id=lab.id,
                        booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
                    )
                    .values_list("id", flat=True)
                )
            )
            if follow_asset_ids:
                for row in base_qs.filter(
                    resource_type=BookingResourceType.ASSET,
                    asset_id__in=follow_asset_ids,
                ).order_by("starts_at", "id"):
                    conflicts.append(
                        BookingConflictItem(
                            booking_id=row.id,
                            resource_type=row.resource_type,
                            laboratory_id=row.laboratory_id,
                            asset_id=row.asset_id,
                            starts_at=row.starts_at,
                            ends_at=row.ends_at,
                            status=row.status,
                            conflict_source="FOLLOW_LAB_LOCK",
                        )
                    )
        return conflicts

    assert asset is not None
    for row in base_qs.filter(
        resource_type=BookingResourceType.ASSET,
        asset_id=asset.id,
    ).order_by("starts_at", "id"):
        conflicts.append(
            BookingConflictItem(
                booking_id=row.id,
                resource_type=row.resource_type,
                laboratory_id=row.laboratory_id,
                asset_id=row.asset_id,
                starts_at=row.starts_at,
                ends_at=row.ends_at,
                status=row.status,
                conflict_source="SAME_ASSET",
            )
        )
    if (
        asset.booking_mode == AssetBookingMode.FOLLOW_LAB_LOCK
        and lab.lock_contained_assets
    ):
        for row in base_qs.filter(
            resource_type=BookingResourceType.LABORATORY,
            laboratory_id=lab.id,
        ).order_by("starts_at", "id"):
            conflicts.append(
                BookingConflictItem(
                    booking_id=row.id,
                    resource_type=row.resource_type,
                    laboratory_id=row.laboratory_id,
                    asset_id=row.asset_id,
                    starts_at=row.starts_at,
                    ends_at=row.ends_at,
                    status=row.status,
                    conflict_source="FOLLOW_LAB_LOCK",
                )
            )
    return conflicts


def _is_booking_exclusion_error(exc: IntegrityError) -> bool:
    cause = getattr(exc, "__cause__", None)
    pgcode = getattr(cause, "pgcode", None) or getattr(cause, "sqlstate", None)
    if pgcode == "23P01":
        return True
    msg = f"{exc} {cause or ''}".lower()
    return (
        "excl_bookings_asset_overlap" in msg
        or "excl_bookings_lab_overlap" in msg
        or "conflicting key value violates exclusion constraint" in msg
    )


def _resource_label(
    *, resource_type: str, lab: Laboratory, asset: Asset | None
) -> tuple[str, str]:
    if resource_type == BookingResourceType.LABORATORY:
        return lab.code, f"{lab.name} ({lab.code})"
    assert asset is not None
    return asset.asset_code, f"{asset.name} ({asset.asset_code})"


def check_booking_availability(
    *,
    tenant_id: uuid.UUID,
    resource_type: str,
    laboratory_id: uuid.UUID | None,
    asset_id: uuid.UUID | None,
    starts_at: datetime,
    ends_at: datetime,
    scope: ScopeResolver | None,
    exclude_booking_id: uuid.UUID | None = None,
    research_project_id: uuid.UUID | None = None,
) -> BookingAvailabilityResult:
    """Preview slot availability & FOLLOW_LAB_LOCK conflicts without mutating state."""
    validated_tenant = require_matching_tenant(tenant_id)
    r_type, lab_uuid, asset_uuid = _validate_booking_target_args(
        resource_type=resource_type,
        laboratory_id=laboratory_id,
        asset_id=asset_id,
    )
    start_dt = _ensure_utc_datetime(starts_at, field_name="starts_at")
    end_dt = _ensure_utc_datetime(ends_at, field_name="ends_at")
    if end_dt <= start_dt:
        raise ValidationDomainError("Booking ends_at must be strictly after starts_at.")
    research_project_uuid = (
        coerce_uuid(research_project_id) if research_project_id is not None else None
    )

    if r_type == BookingResourceType.LABORATORY:
        assert lab_uuid is not None
        lab = (
            Laboratory.objects.for_tenant(validated_tenant).filter(id=lab_uuid).first()
        )
        if lab is None:
            raise ResourceNotFoundDomainError("Referenced laboratory was not found.")
        asset = None
    else:
        assert asset_uuid is not None
        asset = Asset.objects.for_tenant(validated_tenant).filter(id=asset_uuid).first()
        if asset is None:
            raise ResourceNotFoundDomainError(
                "Referenced equipment asset was not found."
            )
        lab = (
            Laboratory.objects.for_tenant(validated_tenant)
            .filter(id=asset.laboratory_id)
            .first()
        )
        if lab is None:
            raise ResourceNotFoundDomainError("Parent laboratory was not found.")

    project_summary: ResearchProjectSummary | None = None
    if research_project_uuid is not None:
        project_summary = require_linkable_research_project(
            tenant_id=validated_tenant,
            project_id=research_project_uuid,
            scope=scope,
            lock_for_update=False,
        )

    _assert_request_scope(
        tenant_id=validated_tenant,
        scope=scope,
        resource_type=r_type,
        lab=lab,
        asset=asset,
        project_summary=project_summary,
    )

    bookable = True
    reason = ""
    try:
        _assert_resource_bookable_or_error(resource_type=r_type, lab=lab, asset=asset)
    except ValidationDomainError as exc:
        bookable = False
        reason = str(exc.detail)

    conflicts = _find_overlapping_blocking_bookings(
        tenant_id=validated_tenant,
        resource_type=r_type,
        lab=lab,
        asset=asset,
        starts_at=start_dt,
        ends_at=end_dt,
        exclude_booking_id=exclude_booking_id,
    )
    follow_active = bool(
        lab.lock_contained_assets
        and (
            r_type == BookingResourceType.LABORATORY
            or (
                asset is not None
                and asset.booking_mode == AssetBookingMode.FOLLOW_LAB_LOCK
            )
        )
    )
    return BookingAvailabilityResult(
        available=bookable and len(conflicts) == 0,
        resource_bookable=bookable,
        follow_lab_lock_active=follow_active,
        resource_type=r_type,
        laboratory_id=lab.id if r_type == BookingResourceType.LABORATORY else None,
        asset_id=asset.id if asset is not None else None,
        conflicts=tuple(conflicts),
        reason=reason,
    )


def request_booking(
    *,
    tenant_id: uuid.UUID,
    resource_type: str,
    laboratory_id: uuid.UUID | None,
    asset_id: uuid.UUID | None,
    starts_at: datetime,
    ends_at: datetime,
    purpose: str,
    research_project_id: uuid.UUID | None = None,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
) -> BookingMutationResult:
    """Create a PENDING booking request (overlapping PENDING slots permitted)."""
    validated_tenant = require_matching_tenant(tenant_id)
    r_type, lab_uuid, asset_uuid = _validate_booking_target_args(
        resource_type=resource_type,
        laboratory_id=laboratory_id,
        asset_id=asset_id,
    )
    start_dt = _ensure_utc_datetime(starts_at, field_name="starts_at")
    end_dt = _ensure_utc_datetime(ends_at, field_name="ends_at")
    if end_dt <= start_dt:
        raise ValidationDomainError("Booking ends_at must be strictly after starts_at.")
    if start_dt < timezone.now():
        raise ValidationDomainError("Booking start time cannot be in the past.")
    clean_purpose = (purpose or "").strip()
    if not clean_purpose or len(clean_purpose) > _MAX_PURPOSE_LEN:
        raise ValidationDomainError(
            f"Booking purpose must be 1-{_MAX_PURPOSE_LEN} characters."
        )

    research_project_uuid = (
        coerce_uuid(research_project_id) if research_project_id is not None else None
    )

    with transaction.atomic():
        lab, asset, _ = _lock_booking_hierarchy_for_target(
            tenant_id=validated_tenant,
            resource_type=r_type,
            laboratory_id=lab_uuid,
            asset_id=asset_uuid,
        )
        project_summary: ResearchProjectSummary | None = None
        if research_project_uuid is not None:
            project_summary = require_linkable_research_project(
                tenant_id=validated_tenant,
                project_id=research_project_uuid,
                scope=scope,
            )
        _assert_request_scope(
            tenant_id=validated_tenant,
            scope=scope,
            resource_type=r_type,
            lab=lab,
            asset=asset,
            project_summary=project_summary,
        )
        _assert_resource_bookable_or_error(resource_type=r_type, lab=lab, asset=asset)

        existing_conflicts = _find_overlapping_blocking_bookings(
            tenant_id=validated_tenant,
            resource_type=r_type,
            lab=lab,
            asset=asset,
            starts_at=start_dt,
            ends_at=end_dt,
        )

        booking = cast(
            Booking,
            Booking.objects.create(
                tenant_id=validated_tenant,
                resource_type=r_type,
                laboratory_id=(
                    lab.id if r_type == BookingResourceType.LABORATORY else None
                ),
                asset_id=(asset.id if asset is not None else None),
                research_project_id=(
                    project_summary.id if project_summary is not None else None
                ),
                requested_by_membership_id=actor_membership_id,
                starts_at=start_dt,
                ends_at=end_dt,
                purpose=clean_purpose,
                status=BookingStatus.PENDING,
                impact_flagged=False,
            ),
        )

        code, label = _resource_label(resource_type=r_type, lab=lab, asset=asset)
        recipients = resolve_scoped_lab_recipients(
            tenant_id=validated_tenant,
            campus_id=lab.campus_id,
            department_id=lab.department_id,
            permission_codes=("labops.bookings.approve",),
            explicit_membership_ids=(
                (lab.incharge_membership_id,) if lab.incharge_membership_id else ()
            ),
        )
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.booking.requested",
            resource_type="booking",
            resource_id=booking.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "resource_type": r_type,
                "laboratory_id": str(booking.laboratory_id)
                if booking.laboratory_id
                else None,
                "asset_id": str(booking.asset_id) if booking.asset_id else None,
                "research_project_id": str(booking.research_project_id)
                if booking.research_project_id
                else None,
                "starts_at": booking.starts_at.isoformat(),
                "ends_at": booking.ends_at.isoformat(),
                "status": booking.status,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.booking.requested",
            aggregate_type="booking",
            aggregate_id=booking.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "booking_id": str(booking.id),
                "resource_type": r_type,
                "resource_code": code,
                "resource_name": label,
                "starts_at": booking.starts_at.isoformat(),
                "ends_at": booking.ends_at.isoformat(),
                "recipient_membership_ids": [str(mid) for mid in recipients],
                "action_url": f"/labops/bookings/{booking.id}",
            },
            idempotency_key=f"bk_req:{booking.id}",
        )
        return BookingMutationResult(
            booking=booking,
            approval=None,
            existing_conflict_count=len(existing_conflicts),
        )


def approve_booking(
    *,
    tenant_id: uuid.UUID,
    booking_id: uuid.UUID,
    remarks: str = "",
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
) -> BookingMutationResult:
    """Approve PENDING booking under deterministic Lab -> Asset -> Booking locking."""
    validated_tenant = require_matching_tenant(tenant_id)
    snapshot = (
        Booking.objects.for_tenant(validated_tenant)
        .filter(id=booking_id)
        .only("id", "resource_type", "laboratory_id", "asset_id")
        .first()
    )
    if snapshot is None:
        raise ResourceNotFoundDomainError("Booking was not found.")

    with transaction.atomic():
        lab, asset, contained_follow_assets = _lock_booking_hierarchy_for_target(
            tenant_id=validated_tenant,
            resource_type=snapshot.resource_type,
            laboratory_id=snapshot.laboratory_id,
            asset_id=snapshot.asset_id,
            lock_contained_follow_assets=True,
        )
        booking = (
            Booking.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=booking_id)
            .first()
        )
        if booking is None:
            raise ResourceNotFoundDomainError("Booking was not found.")

        _assert_approver_scope(
            scope=scope, lab=lab, action_label="Approving this booking"
        )
        if expected_updated_at is not None:
            assert_expected_updated_at(
                current_updated_at=booking.updated_at,
                expected_updated_at=expected_updated_at,
                resource_type="booking",
                resource_id=booking.id,
            )
        if booking.status != BookingStatus.PENDING:
            raise InvalidStateTransitionError(
                "Only PENDING bookings can be approved "
                f"(current status: '{booking.status}')."
            )
        if booking.ends_at <= timezone.now():
            raise InvalidStateTransitionError(
                "Cannot approve a booking whose requested time slot has already ended."
            )

        _assert_resource_bookable_or_error(
            resource_type=booking.resource_type, lab=lab, asset=asset
        )
        if booking.research_project_id is not None:
            require_linkable_research_project(
                tenant_id=validated_tenant,
                project_id=booking.research_project_id,
                scope=None,
            )

        conflicts = _find_overlapping_blocking_bookings(
            tenant_id=validated_tenant,
            resource_type=booking.resource_type,
            lab=lab,
            asset=asset,
            starts_at=booking.starts_at,
            ends_at=booking.ends_at,
            exclude_booking_id=booking.id,
            contained_follow_assets=contained_follow_assets,
        )
        if conflicts:
            first_c = conflicts[0]
            raise BookingConflictError(
                "The requested resource or its parent laboratory is already booked "
                f"during {booking.starts_at.isoformat()} to "
                f"{booking.ends_at.isoformat()}.",
                details={
                    "resource_type": booking.resource_type,
                    "laboratory_id": str(booking.laboratory_id)
                    if booking.laboratory_id
                    else None,
                    "asset_id": str(booking.asset_id) if booking.asset_id else None,
                    "conflict_booking_id": str(first_c.booking_id),
                    "conflict_source": first_c.conflict_source,
                },
            )

        booking.status = BookingStatus.APPROVED
        try:
            with transaction.atomic():
                booking.save(update_fields=["status", "updated_at"])
        except IntegrityError as exc:
            if _is_booking_exclusion_error(exc):
                raise BookingConflictError(
                    "The selected resource is already reserved during the requested "
                    "slot.",
                    details={
                        "resource_type": booking.resource_type,
                        "laboratory_id": str(booking.laboratory_id)
                        if booking.laboratory_id
                        else None,
                        "asset_id": str(booking.asset_id) if booking.asset_id else None,
                        "conflict_source": "POSTGRES_EXCLUDE",
                    },
                ) from exc
            raise

        approval = cast(
            BookingApproval,
            BookingApproval.objects.create(
                tenant_id=validated_tenant,
                booking_id=booking.id,
                decided_by_membership_id=actor_membership_id,
                decision=BookingApprovalDecision.APPROVED,
                remarks=(remarks or "").strip(),
            ),
        )

        code, label = _resource_label(
            resource_type=booking.resource_type, lab=lab, asset=asset
        )
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.booking.approved",
            resource_type="booking",
            resource_id=booking.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "from_status": BookingStatus.PENDING,
                "to_status": BookingStatus.APPROVED,
                "approval_id": str(approval.id),
                "requested_by_membership_id": str(booking.requested_by_membership_id),
                "decided_by_membership_id": str(actor_membership_id),
                "remarks": approval.remarks,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.booking.approved",
            aggregate_type="booking",
            aggregate_id=booking.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "booking_id": str(booking.id),
                "resource_type": booking.resource_type,
                "resource_code": code,
                "resource_name": label,
                "starts_at": booking.starts_at.isoformat(),
                "ends_at": booking.ends_at.isoformat(),
                "recipient_membership_ids": [str(booking.requested_by_membership_id)],
                "action_url": f"/labops/bookings/{booking.id}",
            },
            idempotency_key=f"bk_app:{booking.id}",
        )
        return BookingMutationResult(booking=booking, approval=approval)


def reject_booking(
    *,
    tenant_id: uuid.UUID,
    booking_id: uuid.UUID,
    remarks: str,
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
) -> BookingMutationResult:
    """Reject a PENDING booking with mandatory remarks & immutable decision row."""
    validated_tenant = require_matching_tenant(tenant_id)
    clean_remarks = (remarks or "").strip()
    if not clean_remarks:
        raise ValidationDomainError("Rejection remarks are required.")

    snapshot = (
        Booking.objects.for_tenant(validated_tenant)
        .filter(id=booking_id)
        .only("id", "resource_type", "laboratory_id", "asset_id")
        .first()
    )
    if snapshot is None:
        raise ResourceNotFoundDomainError("Booking was not found.")

    with transaction.atomic():
        lab, asset, _ = _lock_booking_hierarchy_for_target(
            tenant_id=validated_tenant,
            resource_type=snapshot.resource_type,
            laboratory_id=snapshot.laboratory_id,
            asset_id=snapshot.asset_id,
        )
        booking = (
            Booking.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=booking_id)
            .first()
        )
        if booking is None:
            raise ResourceNotFoundDomainError("Booking was not found.")
        _assert_approver_scope(
            scope=scope, lab=lab, action_label="Rejecting this booking"
        )
        if expected_updated_at is not None:
            assert_expected_updated_at(
                current_updated_at=booking.updated_at,
                expected_updated_at=expected_updated_at,
                resource_type="booking",
                resource_id=booking.id,
            )
        if booking.status != BookingStatus.PENDING:
            raise InvalidStateTransitionError(
                "Only PENDING bookings can be rejected "
                f"(current status: '{booking.status}')."
            )

        booking.status = BookingStatus.REJECTED
        booking.save(update_fields=["status", "updated_at"])
        approval = cast(
            BookingApproval,
            BookingApproval.objects.create(
                tenant_id=validated_tenant,
                booking_id=booking.id,
                decided_by_membership_id=actor_membership_id,
                decision=BookingApprovalDecision.REJECTED,
                remarks=clean_remarks,
            ),
        )
        code, label = _resource_label(
            resource_type=booking.resource_type, lab=lab, asset=asset
        )
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.booking.rejected",
            resource_type="booking",
            resource_id=booking.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "from_status": BookingStatus.PENDING,
                "to_status": BookingStatus.REJECTED,
                "approval_id": str(approval.id),
                "remarks": clean_remarks,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.booking.rejected",
            aggregate_type="booking",
            aggregate_id=booking.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "booking_id": str(booking.id),
                "resource_type": booking.resource_type,
                "resource_code": code,
                "resource_name": label,
                "starts_at": booking.starts_at.isoformat(),
                "ends_at": booking.ends_at.isoformat(),
                "remarks": clean_remarks,
                "recipient_membership_ids": [str(booking.requested_by_membership_id)],
                "action_url": f"/labops/bookings/{booking.id}",
            },
            idempotency_key=f"bk_rej:{booking.id}",
        )
        return BookingMutationResult(booking=booking, approval=approval)


def _assert_approver_or_requester(
    *,
    lab: Laboratory,
    booking: Booking,
    perms: set[str],
    scope: ScopeResolver | None,
    actor_membership_id: uuid.UUID,
    error_message: str,
) -> bool:
    """Verify approver scope OR requester ownership; return True when approver."""
    is_approver = "labops.bookings.approve" in perms and (
        scope is None
        or (
            scope.scope_level != ScopeLevel.OWNED_ONLY
            and scope.allows_location(
                campus_id=lab.campus_id,
                department_id=lab.department_id,
            )
        )
    )
    is_requester = (
        booking.requested_by_membership_id == actor_membership_id
        and "labops.bookings.request" in perms
    )
    if not (is_approver or is_requester):
        raise PermissionDeniedDomainError(error_message)
    return is_approver


def cancel_booking(
    *,
    tenant_id: uuid.UUID,
    booking_id: uuid.UUID,
    remarks: str = "",
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: frozenset[str] | set[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
) -> BookingMutationResult:
    """Cancel PENDING/APPROVED booking before start, freeing GiST exclusion slot."""
    validated_tenant = require_matching_tenant(tenant_id)
    snapshot = (
        Booking.objects.for_tenant(validated_tenant)
        .filter(id=booking_id)
        .only("id", "resource_type", "laboratory_id", "asset_id")
        .first()
    )
    if snapshot is None:
        raise ResourceNotFoundDomainError("Booking was not found.")

    perms = set(caller_permissions or ())
    with transaction.atomic():
        lab, asset, _ = _lock_booking_hierarchy_for_target(
            tenant_id=validated_tenant,
            resource_type=snapshot.resource_type,
            laboratory_id=snapshot.laboratory_id,
            asset_id=snapshot.asset_id,
        )
        booking = (
            Booking.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=booking_id)
            .first()
        )
        if booking is None:
            raise ResourceNotFoundDomainError("Booking was not found.")

        is_approver = _assert_approver_or_requester(
            lab=lab,
            booking=booking,
            perms=perms,
            scope=scope,
            actor_membership_id=actor_membership_id,
            error_message=(
                "Cancelling this booking requires booking approval scope or "
                "requester ownership."
            ),
        )

        if expected_updated_at is not None:
            assert_expected_updated_at(
                current_updated_at=booking.updated_at,
                expected_updated_at=expected_updated_at,
                resource_type="booking",
                resource_id=booking.id,
            )

        if booking.status not in {BookingStatus.PENDING, BookingStatus.APPROVED}:
            raise InvalidStateTransitionError(
                f"Cannot cancel booking in status '{booking.status}'."
            )
        if not is_approver and booking.starts_at <= timezone.now():
            raise InvalidStateTransitionError(
                "Requesters can only cancel bookings prior to the scheduled start time."
            )

        prior_status = booking.status
        booking.status = BookingStatus.CANCELLED
        booking.save(update_fields=["status", "updated_at"])
        approval = cast(
            BookingApproval,
            BookingApproval.objects.create(
                tenant_id=validated_tenant,
                booking_id=booking.id,
                decided_by_membership_id=actor_membership_id,
                decision=BookingApprovalDecision.CANCELLED,
                remarks=(remarks or "").strip(),
            ),
        )

        # Counterparty notification on APPROVED cancellations or manager override
        recipient_ids: list[uuid.UUID] = []
        if actor_membership_id != booking.requested_by_membership_id:
            recipient_ids.append(booking.requested_by_membership_id)
        if prior_status == BookingStatus.APPROVED and (
            actor_membership_id == booking.requested_by_membership_id
        ):
            approver_ids = resolve_scoped_lab_recipients(
                tenant_id=validated_tenant,
                campus_id=lab.campus_id,
                department_id=lab.department_id,
                permission_codes=("labops.bookings.approve",),
                explicit_membership_ids=(
                    (lab.incharge_membership_id,) if lab.incharge_membership_id else ()
                ),
            )
            recipient_ids.extend(
                mid for mid in approver_ids if mid != actor_membership_id
            )

        code, label = _resource_label(
            resource_type=booking.resource_type, lab=lab, asset=asset
        )
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.booking.cancelled",
            resource_type="booking",
            resource_id=booking.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "from_status": prior_status,
                "to_status": BookingStatus.CANCELLED,
                "approval_id": str(approval.id),
                "remarks": approval.remarks,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        if recipient_ids:
            OutboxService.publish(
                event_type="labops.booking.cancelled",
                aggregate_type="booking",
                aggregate_id=booking.id,
                tenant_id=validated_tenant,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                data={
                    "booking_id": str(booking.id),
                    "resource_type": booking.resource_type,
                    "resource_code": code,
                    "resource_name": label,
                    "starts_at": booking.starts_at.isoformat(),
                    "ends_at": booking.ends_at.isoformat(),
                    "remarks": approval.remarks,
                    "recipient_membership_ids": [
                        str(mid) for mid in dict.fromkeys(recipient_ids)
                    ],
                    "action_url": f"/labops/bookings/{booking.id}",
                },
                idempotency_key=f"bk_can:{booking.id}:{booking.updated_at.isoformat()}",
            )
        return BookingMutationResult(booking=booking, approval=approval)


def _transition_active_booking_session(
    *,
    tenant_id: uuid.UUID,
    booking_id: uuid.UUID,
    from_status: str,
    to_status: str,
    audit_action: str,
    event_type: str,
    remarks: str,
    expected_updated_at: datetime | None,
    scope: ScopeResolver | None,
    caller_permissions: frozenset[str] | set[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None,
    user_agent: str,
) -> BookingMutationResult:
    validated_tenant = require_matching_tenant(tenant_id)
    snapshot = (
        Booking.objects.for_tenant(validated_tenant)
        .filter(id=booking_id)
        .only("id", "resource_type", "laboratory_id", "asset_id")
        .first()
    )
    if snapshot is None:
        raise ResourceNotFoundDomainError("Booking was not found.")
    perms = set(caller_permissions or ())

    with transaction.atomic():
        lab, _, _ = _lock_booking_hierarchy_for_target(
            tenant_id=validated_tenant,
            resource_type=snapshot.resource_type,
            laboratory_id=snapshot.laboratory_id,
            asset_id=snapshot.asset_id,
        )
        booking = (
            Booking.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=booking_id)
            .first()
        )
        if booking is None:
            raise ResourceNotFoundDomainError("Booking was not found.")

        _assert_approver_or_requester(
            lab=lab,
            booking=booking,
            perms=perms,
            scope=scope,
            actor_membership_id=actor_membership_id,
            error_message=(
                "Updating booking session state requires booking approval scope or "
                "requester ownership."
            ),
        )

        if expected_updated_at is not None:
            assert_expected_updated_at(
                current_updated_at=booking.updated_at,
                expected_updated_at=expected_updated_at,
                resource_type="booking",
                resource_id=booking.id,
            )
        if booking.status != from_status:
            raise InvalidStateTransitionError(
                f"Booking must be in status '{from_status}' to transition to "
                f"'{to_status}' (current: '{booking.status}')."
            )

        booking.status = to_status
        booking.save(update_fields=["status", "updated_at"])
        clean_remarks = (remarks or "").strip()
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=audit_action,
            resource_type="booking",
            resource_id=booking.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "from_status": from_status,
                "to_status": to_status,
                "remarks": clean_remarks,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type=event_type,
            aggregate_type="booking",
            aggregate_id=booking.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "booking_id": str(booking.id),
                "from_status": from_status,
                "to_status": to_status,
                "action_url": f"/labops/bookings/{booking.id}",
            },
            idempotency_key=f"bk_st:{booking.id}:{to_status}",
        )
        return BookingMutationResult(booking=booking, approval=None)


def check_in_booking(
    *,
    tenant_id: uuid.UUID,
    booking_id: uuid.UUID,
    remarks: str = "",
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: frozenset[str] | set[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
) -> BookingMutationResult:
    """Transition an APPROVED booking session to CHECKED_IN."""
    return _transition_active_booking_session(
        tenant_id=tenant_id,
        booking_id=booking_id,
        from_status=BookingStatus.APPROVED,
        to_status=BookingStatus.CHECKED_IN,
        audit_action="labops.booking.checked_in",
        event_type="labops.booking.checked_in",
        remarks=remarks,
        expected_updated_at=expected_updated_at,
        scope=scope,
        caller_permissions=caller_permissions,
        actor_user_id=actor_user_id,
        actor_membership_id=actor_membership_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )


def complete_booking(
    *,
    tenant_id: uuid.UUID,
    booking_id: uuid.UUID,
    remarks: str = "",
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: frozenset[str] | set[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
) -> BookingMutationResult:
    """Transition a CHECKED_IN booking session to COMPLETED."""
    return _transition_active_booking_session(
        tenant_id=tenant_id,
        booking_id=booking_id,
        from_status=BookingStatus.CHECKED_IN,
        to_status=BookingStatus.COMPLETED,
        audit_action="labops.booking.completed",
        event_type="labops.booking.completed",
        remarks=remarks,
        expected_updated_at=expected_updated_at,
        scope=scope,
        caller_permissions=caller_permissions,
        actor_user_id=actor_user_id,
        actor_membership_id=actor_membership_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )
