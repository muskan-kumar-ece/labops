"""Laboratory CRUD, quota enforcement, and booking lock propagation services."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import cast

from django.db import IntegrityError, transaction

from apps.audit.services import AuditService
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.labops.concurrency import assert_expected_updated_at, require_matching_tenant
from apps.labops.enums import AssetBookingMode, LaboratoryStatus
from apps.labops.events import (
    BookingImpactSummary,
    flag_impacted_bookings_and_notify,
    reconcile_restored_bookings_for_resource,
)
from apps.labops.exceptions import DuplicateResourceError
from apps.labops.models import Asset, Laboratory, LaboratoryType
from apps.labops.quota_guards import LABORATORY_QUOTA_KEY, assert_labops_quota
from apps.organizations.models import (
    Campus,
    Department,
    Membership,
    MembershipStatus,
    OrgUnitStatus,
    ScopeLevel,
)
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver

BILLABLE_LABORATORY_STATUSES: frozenset[str] = frozenset(
    {
        LaboratoryStatus.ACTIVE,
        LaboratoryStatus.UNDER_MAINTENANCE,
    }
)


@dataclass(frozen=True, slots=True)
class LaboratoryMutationResult:
    """Service outcome wrapping persisted laboratory and any impacted bookings."""

    laboratory: Laboratory
    booking_impact: BookingImpactSummary


def _validate_incharge_member(
    *,
    tenant_id: uuid.UUID,
    incharge_membership_id: uuid.UUID | None,
    scope: ScopeResolver | None,
) -> None:
    if incharge_membership_id is None:
        return
    member = (
        Membership.objects.filter(
            tenant_id=tenant_id,
            id=incharge_membership_id,
            status=MembershipStatus.ACTIVE,
        )
        .only("id", "primary_campus_id", "primary_department_id")
        .first()
    )
    if member is None:
        raise ValidationDomainError(
            "Laboratory in-charge must be an active member of this institution."
        )
    if (
        scope is not None
        and scope.scope_level != ScopeLevel.TENANT
        and not scope.allows_location(
            campus_id=member.primary_campus_id,
            department_id=member.primary_department_id,
        )
    ):
        raise PermissionDeniedDomainError(
            "Selected laboratory in-charge lies outside your institutional scope."
        )


def _validate_lab_hierarchy(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID,
    department_id: uuid.UUID,
    laboratory_type_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> None:
    campus = (
        Campus.objects.filter(tenant_id=tenant_id, id=campus_id)
        .only("id", "status")
        .first()
    )
    if campus is None:
        raise ResourceNotFoundDomainError("Referenced campus was not found.")
    if campus.status != OrgUnitStatus.ACTIVE:
        raise ValidationDomainError("Target campus is not active.")

    dept = (
        Department.objects.filter(
            tenant_id=tenant_id,
            campus_id=campus_id,
            id=department_id,
        )
        .only("id", "status")
        .first()
    )
    if dept is None:
        raise ResourceNotFoundDomainError(
            "Referenced department was not found under target campus."
        )
    if dept.status != OrgUnitStatus.ACTIVE:
        raise ValidationDomainError("Target department is not active.")

    if scope is not None and not scope.allows_location(
        campus_id=campus_id,
        department_id=department_id,
    ):
        raise PermissionDeniedDomainError(
            "Managing laboratories in this campus/department lies outside your scope."
        )

    lab_type = (
        LaboratoryType.objects.for_tenant(tenant_id)
        .filter(id=laboratory_type_id)
        .only("id", "is_active")
        .first()
    )
    if lab_type is None:
        raise ResourceNotFoundDomainError("Referenced laboratory type was not found.")
    if not lab_type.is_active:
        raise ValidationDomainError("Referenced laboratory type is inactive.")


def create_laboratory(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID,
    department_id: uuid.UUID,
    laboratory_type_id: uuid.UUID,
    code: str,
    name: str,
    room_number: str = "",
    capacity: int = 0,
    incharge_membership_id: uuid.UUID | None = None,
    is_bookable: bool = True,
    lock_contained_assets: bool = True,
    status_value: str = LaboratoryStatus.ACTIVE,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Laboratory:
    """Create a laboratory enforcing composite hierarchy, scope & fail-closed quota."""
    validated_tenant = require_matching_tenant(tenant_id)
    clean_code = (code or "").strip().upper()
    clean_name = (name or "").strip()
    if not clean_code or len(clean_code) > 40:
        raise ValidationDomainError("Laboratory code must be 1-40 characters.")
    if not clean_name or len(clean_name) > 160:
        raise ValidationDomainError("Laboratory name must be 1-160 characters.")
    if status_value not in LaboratoryStatus.values:
        raise ValidationDomainError(f"Unsupported laboratory status '{status_value}'.")
    if int(capacity) < 0:
        raise ValidationDomainError("Laboratory capacity cannot be negative.")

    _validate_lab_hierarchy(
        tenant_id=validated_tenant,
        campus_id=campus_id,
        department_id=department_id,
        laboratory_type_id=laboratory_type_id,
        scope=scope,
    )
    _validate_incharge_member(
        tenant_id=validated_tenant,
        incharge_membership_id=incharge_membership_id,
        scope=scope,
    )

    with transaction.atomic():
        if status_value in BILLABLE_LABORATORY_STATUSES:
            assert_labops_quota(
                tenant_id=validated_tenant,
                entitlement_key=LABORATORY_QUOTA_KEY,
                requested_delta=1,
                lock_for_update=True,
            )

        if (
            Laboratory.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(campus_id=campus_id, code=clean_code)
            .exists()
        ):
            raise DuplicateResourceError(
                f"Laboratory code '{clean_code}' already exists in this campus."
            )

        try:
            lab = cast(
                Laboratory,
                Laboratory.objects.create(
                    tenant_id=validated_tenant,
                    campus_id=campus_id,
                    department_id=department_id,
                    laboratory_type_id=laboratory_type_id,
                    code=clean_code,
                    name=clean_name,
                    room_number=(room_number or "").strip()[:60],
                    capacity=int(capacity),
                    incharge_membership_id=incharge_membership_id,
                    is_bookable=bool(is_bookable),
                    lock_contained_assets=bool(lock_contained_assets),
                    status=status_value,
                ),
            )
        except IntegrityError as exc:
            raise DuplicateResourceError(
                f"Laboratory code '{clean_code}' already exists in this campus."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.laboratory_created",
            resource_type="laboratory",
            resource_id=lab.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "code": lab.code,
                "name": lab.name,
                "campus_id": str(lab.campus_id),
                "department_id": str(lab.department_id),
                "status": lab.status,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.laboratory.created",
            aggregate_type="laboratory",
            aggregate_id=lab.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "laboratory_id": str(lab.id),
                "code": lab.code,
                "name": lab.name,
                "status": lab.status,
            },
            idempotency_key=f"labops-lab-created:{lab.id}",
        )
        return lab


def update_laboratory(
    *,
    tenant_id: uuid.UUID,
    laboratory_id: uuid.UUID,
    expected_updated_at: datetime,
    laboratory_type_id: uuid.UUID | None = None,
    code: str | None = None,
    name: str | None = None,
    room_number: str | None = None,
    capacity: int | None = None,
    incharge_membership_id: uuid.UUID | None = None,
    clear_incharge: bool = False,
    is_bookable: bool | None = None,
    lock_contained_assets: bool | None = None,
    status_value: str | None = None,
    reason: str = "",
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> LaboratoryMutationResult:
    """Update laboratory settings/status under optimistic lock & quota rules."""
    validated_tenant = require_matching_tenant(tenant_id)
    if status_value is not None and status_value not in LaboratoryStatus.values:
        raise ValidationDomainError(f"Unsupported laboratory status '{status_value}'.")
    if capacity is not None and int(capacity) < 0:
        raise ValidationDomainError("Laboratory capacity cannot be negative.")

    preflight_status = (
        Laboratory.objects.for_tenant(validated_tenant)
        .filter(id=laboratory_id)
        .values_list("status", flat=True)
        .first()
    )
    with transaction.atomic():
        if (
            status_value is not None
            and preflight_status == LaboratoryStatus.INACTIVE
            and status_value in BILLABLE_LABORATORY_STATUSES
        ):
            assert_labops_quota(
                tenant_id=validated_tenant,
                entitlement_key=LABORATORY_QUOTA_KEY,
                requested_delta=1,
                lock_for_update=True,
            )

        lab = (
            Laboratory.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=laboratory_id)
            .first()
        )
        if lab is None:
            raise ResourceNotFoundDomainError("Laboratory was not found.")
        if scope is not None and not scope.allows_object(
            lab, owner_attrs=("incharge_membership_id",)
        ):
            raise PermissionDeniedDomainError(
                "Managing this laboratory lies outside your institutional scope."
            )

        assert_expected_updated_at(
            current_updated_at=lab.updated_at,
            expected_updated_at=expected_updated_at,
            resource_type="laboratory",
            resource_id=lab.id,
        )

        old_status = lab.status
        old_bookable = lab.is_bookable
        old_lock_contained = lab.lock_contained_assets
        changes: dict[str, object] = {}

        if (
            status_value is not None
            and old_status == LaboratoryStatus.INACTIVE
            and preflight_status != LaboratoryStatus.INACTIVE
            and status_value in BILLABLE_LABORATORY_STATUSES
        ):
            assert_labops_quota(
                tenant_id=validated_tenant,
                entitlement_key=LABORATORY_QUOTA_KEY,
                requested_delta=1,
                lock_for_update=True,
            )

        if (
            laboratory_type_id is not None
            and laboratory_type_id != lab.laboratory_type_id
        ):
            lab_type = (
                LaboratoryType.objects.for_tenant(validated_tenant)
                .filter(id=laboratory_type_id)
                .only("id", "is_active")
                .first()
            )
            if lab_type is None:
                raise ResourceNotFoundDomainError(
                    "Referenced laboratory type was not found."
                )
            if not lab_type.is_active:
                raise ValidationDomainError("Referenced laboratory type is inactive.")
            changes["laboratory_type_id"] = {
                "from": str(lab.laboratory_type_id),
                "to": str(laboratory_type_id),
            }
            lab.laboratory_type_id = laboratory_type_id

        if code is not None:
            clean_code = code.strip().upper()
            if not clean_code or len(clean_code) > 40:
                raise ValidationDomainError("Laboratory code must be 1-40 characters.")
            if (
                clean_code != lab.code
                and Laboratory.objects.for_tenant(validated_tenant)
                .filter(campus_id=lab.campus_id, code=clean_code)
                .exclude(id=lab.id)
                .exists()
            ):
                raise DuplicateResourceError(
                    f"Laboratory code '{clean_code}' already exists in this campus."
                )
            if clean_code != lab.code:
                changes["code"] = {"from": lab.code, "to": clean_code}
                lab.code = clean_code

        if name is not None:
            clean_name = name.strip()
            if not clean_name or len(clean_name) > 160:
                raise ValidationDomainError("Laboratory name must be 1-160 characters.")
            if clean_name != lab.name:
                changes["name"] = {"from": lab.name, "to": clean_name}
                lab.name = clean_name

        if room_number is not None:
            clean_room = room_number.strip()[:60]
            if clean_room != lab.room_number:
                changes["room_number"] = clean_room
                lab.room_number = clean_room

        if capacity is not None and int(capacity) != lab.capacity:
            changes["capacity"] = {"from": lab.capacity, "to": int(capacity)}
            lab.capacity = int(capacity)

        if clear_incharge:
            if lab.incharge_membership_id is not None:
                changes["incharge_membership_id"] = None
                lab.incharge_membership_id = None
        elif incharge_membership_id is not None and (
            incharge_membership_id != lab.incharge_membership_id
        ):
            _validate_incharge_member(
                tenant_id=validated_tenant,
                incharge_membership_id=incharge_membership_id,
                scope=scope,
            )
            changes["incharge_membership_id"] = str(incharge_membership_id)
            lab.incharge_membership_id = incharge_membership_id

        if is_bookable is not None and bool(is_bookable) != lab.is_bookable:
            changes["is_bookable"] = {"from": lab.is_bookable, "to": bool(is_bookable)}
            lab.is_bookable = bool(is_bookable)

        if (
            lock_contained_assets is not None
            and bool(lock_contained_assets) != lab.lock_contained_assets
        ):
            changes["lock_contained_assets"] = bool(lock_contained_assets)
            lab.lock_contained_assets = bool(lock_contained_assets)

        if status_value is not None and status_value != lab.status:
            changes["status"] = {"from": lab.status, "to": status_value}
            lab.status = status_value

        try:
            lab.full_clean()
            lab.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "Laboratory code conflicts with an existing campus laboratory."
            ) from exc

        lab_became_unavailable = (
            old_status == LaboratoryStatus.ACTIVE
            and lab.status != LaboratoryStatus.ACTIVE
        ) or (old_bookable and not lab.is_bookable)
        lock_activated_on_unavailable_lab = (
            not old_lock_contained
            and lab.lock_contained_assets
            and (lab.status != LaboratoryStatus.ACTIVE or not lab.is_bookable)
        )
        lab_became_available = (
            lab.status == LaboratoryStatus.ACTIVE
            and bool(lab.is_bookable)
            and (old_status != LaboratoryStatus.ACTIVE or not old_bookable)
        )
        lock_deactivated = old_lock_contained and not lab.lock_contained_assets

        booking_impact = BookingImpactSummary(
            impacted_count=0, booking_ids=(), recipient_membership_ids=()
        )
        if lab_became_unavailable or lock_activated_on_unavailable_lab:
            follow_asset_ids: list[uuid.UUID] = []
            if lab.lock_contained_assets:
                follow_asset_ids = list(
                    Asset.objects.for_tenant(validated_tenant)
                    .select_for_update()
                    .filter(
                        laboratory_id=lab.id,
                        booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
                    )
                    .order_by("id")
                    .values_list("id", flat=True)
                )
            impact_reason = (
                "LABORATORY_STATUS_CHANGED"
                if lab.status != old_status
                else "LABORATORY_LOCKED"
            )
            booking_impact = flag_impacted_bookings_and_notify(
                tenant_id=validated_tenant,
                resource_type="laboratory",
                resource_id=lab.id,
                resource_code=lab.code,
                resource_name=lab.name,
                impact_reason=impact_reason,
                detail_reason=reason.strip(),
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                laboratory_id=lab.id,
                include_lab_bookings=lab_became_unavailable,
                asset_ids=follow_asset_ids,
            )
        elif lab_became_available or lock_deactivated:
            locked_follow_assets = list(
                Asset.objects.for_tenant(validated_tenant)
                .select_for_update()
                .filter(
                    laboratory_id=lab.id,
                    booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
                )
                .order_by("id")
            )
            reconcile_restored_bookings_for_resource(
                tenant_id=validated_tenant,
                resource_type="laboratory",
                resource_id=lab.id,
                resource_code=lab.code,
                resource_name=lab.name,
                clearance_reason=reason.strip()
                or (
                    "Laboratory restored to active service."
                    if lab_became_available
                    else "Laboratory contained-asset lock disabled."
                ),
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                laboratory=lab,
                contained_assets=locked_follow_assets,
                include_lab_bookings=lab_became_available,
            )

        if reason.strip():
            changes["reason"] = reason.strip()
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=(
                "labops.laboratory_status_changed"
                if lab.status != old_status
                else "labops.laboratory_updated"
            ),
            resource_type="laboratory",
            resource_id=lab.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type=(
                "labops.laboratory.status_changed"
                if lab.status != old_status
                else "labops.laboratory.updated"
            ),
            aggregate_type="laboratory",
            aggregate_id=lab.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "laboratory_id": str(lab.id),
                "code": lab.code,
                "name": lab.name,
                "from_status": old_status,
                "to_status": lab.status,
                "impacted_bookings_count": booking_impact.impacted_count,
            },
            idempotency_key=f"labops-lab-updated:{lab.id}:{generate_uuid7()}",
        )
        return LaboratoryMutationResult(
            laboratory=lab,
            booking_impact=booking_impact,
        )
