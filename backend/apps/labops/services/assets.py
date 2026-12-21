"""Asset registration, editing, lifecycle transitions, draft delete & QR services."""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import cast

from django.db import IntegrityError, transaction

from apps.audit.services import AuditService
from apps.core.exceptions import (
    AssetHasHistoryError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.labops.concurrency import assert_expected_updated_at, require_matching_tenant
from apps.labops.enums import (
    RETIRED_ASSET_STATUSES,
    AssetBookingMode,
    AssetCondition,
    AssetOperationalStatus,
    LaboratoryStatus,
)
from apps.labops.events import (
    BookingImpactSummary,
    flag_impacted_bookings_and_notify,
    reconcile_restored_bookings_for_resource,
)
from apps.labops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.labops.locks import lock_asset_hierarchy
from apps.labops.models import (
    Asset,
    AssetAssignment,
    AssetCategory,
    AssetStatusHistory,
    AssetTransfer,
    Booking,
    CalibrationRecord,
    Laboratory,
    MaintenanceTicket,
    PurchaseRecord,
    Supplier,
)
from apps.labops.quota_guards import ASSET_QUOTA_KEY, assert_labops_quota
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver

_QR_MAX_GENERATION_ATTEMPTS = 5
_EMPTY_IMPACT = BookingImpactSummary(
    impacted_count=0, booking_ids=(), recipient_membership_ids=()
)

NON_RETIRED_TRANSITION_TARGETS: frozenset[str] = frozenset(
    {
        AssetOperationalStatus.ACTIVE,
        AssetOperationalStatus.UNDER_MAINTENANCE,
        AssetOperationalStatus.INACTIVE,
    }
)


@dataclass(frozen=True, slots=True)
class AssetMutationResult:
    """Service response pairing mutated Asset with optional history & impacts."""

    asset: Asset
    history_entry_id: uuid.UUID | None = None
    booking_impact: BookingImpactSummary = _EMPTY_IMPACT


def generate_opaque_qr_identifier() -> str:
    """Generate a high-entropy opaque QR identifier fitting varchar(64)."""
    # 24 random bytes -> 32 URL-safe chars + 'LABOPS-QR-' (10 chars) = 42 chars <= 64
    return f"LABOPS-QR-{secrets.token_urlsafe(24)}"


def _validate_supplier(
    *,
    tenant_id: uuid.UUID,
    supplier_id: uuid.UUID | None,
    lock: bool = False,
) -> None:
    if supplier_id is None:
        return
    qs = Supplier.objects.for_tenant(tenant_id)
    if lock:
        qs = qs.select_for_update()
    if not qs.filter(id=supplier_id).exists():
        raise ResourceNotFoundDomainError(
            "Referenced supplier was not found in this institution."
        )


def _validate_category(
    *,
    tenant_id: uuid.UUID,
    category_id: uuid.UUID,
    require_active: bool = True,
) -> AssetCategory:
    category = (
        AssetCategory.objects.for_tenant(tenant_id).filter(id=category_id).first()
    )
    if category is None:
        raise ResourceNotFoundDomainError("Referenced asset category was not found.")
    if require_active and not category.is_active:
        raise ValidationDomainError("Referenced asset category is inactive.")
    return cast(AssetCategory, category)


def _has_operational_history(*, tenant_id: uuid.UUID, asset_id: uuid.UUID) -> bool:
    return any(
        (
            AssetStatusHistory.objects.for_tenant(tenant_id)
            .filter(asset_id=asset_id)
            .exists(),
            AssetTransfer.objects.for_tenant(tenant_id)
            .filter(asset_id=asset_id)
            .exists(),
            AssetAssignment.objects.for_tenant(tenant_id)
            .filter(asset_id=asset_id)
            .exists(),
            MaintenanceTicket.objects.for_tenant(tenant_id)
            .filter(asset_id=asset_id)
            .exists(),
            CalibrationRecord.objects.for_tenant(tenant_id)
            .filter(asset_id=asset_id)
            .exists(),
            PurchaseRecord.objects.for_tenant(tenant_id)
            .filter(asset_id=asset_id)
            .exists(),
            Booking.objects.for_tenant(tenant_id).filter(asset_id=asset_id).exists(),
        )
    )


def register_asset(
    *,
    tenant_id: uuid.UUID,
    laboratory_id: uuid.UUID,
    category_id: uuid.UUID,
    asset_code: str,
    name: str,
    supplier_id: uuid.UUID | None = None,
    manufacturer: str = "",
    model_number: str = "",
    serial_number: str = "",
    purchase_date: date | None = None,
    purchase_cost_paise: int | None = None,
    warranty_expiry: date | None = None,
    condition: str = AssetCondition.GOOD,
    is_bookable: bool = True,
    booking_mode: str = AssetBookingMode.FOLLOW_LAB_LOCK,
    specifications: str = "",
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Asset:
    """Register an equipment asset under scoped lab hierarchy & MAX_ASSETS quota."""
    validated_tenant = require_matching_tenant(tenant_id)
    clean_code = (asset_code or "").strip().upper()
    clean_name = (name or "").strip()
    if not clean_code or len(clean_code) > 64:
        raise ValidationDomainError("Asset code must be 1-64 characters.")
    if not clean_name or len(clean_name) > 200:
        raise ValidationDomainError("Asset name must be 1-200 characters.")
    if condition not in AssetCondition.values:
        raise ValidationDomainError(f"Unsupported asset condition '{condition}'.")
    if booking_mode not in AssetBookingMode.values:
        raise ValidationDomainError(f"Unsupported booking mode '{booking_mode}'.")
    if purchase_cost_paise is not None and int(purchase_cost_paise) < 0:
        raise ValidationDomainError("Purchase cost cannot be negative.")

    lab = (
        Laboratory.objects.for_tenant(validated_tenant).filter(id=laboratory_id).first()
    )
    if lab is None:
        raise ResourceNotFoundDomainError("Target laboratory was not found.")
    if scope is not None and not scope.allows_location(
        campus_id=lab.campus_id,
        department_id=lab.department_id,
    ):
        raise PermissionDeniedDomainError(
            "Registering assets in this laboratory lies outside your scope."
        )
    if lab.status == LaboratoryStatus.INACTIVE:
        raise ValidationDomainError(
            "Cannot register a new asset inside an INACTIVE laboratory."
        )

    _validate_category(tenant_id=validated_tenant, category_id=category_id)

    with transaction.atomic():
        _validate_supplier(
            tenant_id=validated_tenant, supplier_id=supplier_id, lock=True
        )
        assert_labops_quota(
            tenant_id=validated_tenant,
            entitlement_key=ASSET_QUOTA_KEY,
            requested_delta=1,
            lock_for_update=True,
        )
        if (
            Asset.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(asset_code=clean_code)
            .exists()
        ):
            raise DuplicateResourceError(
                f"Asset code '{clean_code}' already exists in this institution."
            )

        asset: Asset | None = None
        for _ in range(_QR_MAX_GENERATION_ATTEMPTS):
            candidate_qr = generate_opaque_qr_identifier()
            try:
                with transaction.atomic():
                    asset = cast(
                        Asset,
                        Asset.objects.create(
                            tenant_id=validated_tenant,
                            campus_id=lab.campus_id,
                            department_id=lab.department_id,
                            laboratory_id=lab.id,
                            category_id=category_id,
                            supplier_id=supplier_id,
                            asset_code=clean_code,
                            name=clean_name,
                            manufacturer=(manufacturer or "").strip()[:120],
                            model_number=(model_number or "").strip()[:120],
                            serial_number=(serial_number or "").strip()[:120],
                            purchase_date=purchase_date,
                            purchase_cost_paise=purchase_cost_paise,
                            warranty_expiry=warranty_expiry,
                            condition=condition,
                            operational_status=AssetOperationalStatus.ACTIVE,
                            qr_identifier=candidate_qr,
                            is_bookable=bool(is_bookable),
                            booking_mode=booking_mode,
                            specifications=(specifications or "").strip(),
                            created_by_membership_id=actor_membership_id,
                        ),
                    )
                break
            except IntegrityError as exc:
                err_msg = str(exc)
                if "uq_assets_qr" in err_msg:
                    continue
                raise DuplicateResourceError(
                    f"Asset code '{clean_code}' already exists in this institution."
                ) from exc

        if asset is None:
            raise DuplicateResourceError(
                "Unable to allocate a unique QR identifier; please retry."
            )

        # Creation is logged cleanly in AuditLog; immutable AssetStatusHistory begins
        # upon the first lifecycle status or condition transition so unused drafts
        # can still be deleted cleanly without breaching ON DELETE RESTRICT.
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.asset_created",
            resource_type="asset",
            resource_id=asset.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "asset_code": asset.asset_code,
                "name": asset.name,
                "laboratory_id": str(asset.laboratory_id),
                "category_id": str(asset.category_id),
                "condition": asset.condition,
                "operational_status": asset.operational_status,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.asset.created",
            aggregate_type="asset",
            aggregate_id=asset.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "asset_id": str(asset.id),
                "asset_code": asset.asset_code,
                "name": asset.name,
                "laboratory_id": str(asset.laboratory_id),
            },
            idempotency_key=f"labops-asset-created:{asset.id}",
        )
        return asset


def update_asset(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    expected_updated_at: datetime,
    category_id: uuid.UUID | None = None,
    supplier_id: uuid.UUID | None = None,
    clear_supplier: bool = False,
    asset_code: str | None = None,
    name: str | None = None,
    manufacturer: str | None = None,
    model_number: str | None = None,
    serial_number: str | None = None,
    purchase_date: date | None = None,
    clear_purchase_date: bool = False,
    purchase_cost_paise: int | None = None,
    clear_purchase_cost: bool = False,
    warranty_expiry: date | None = None,
    clear_warranty_expiry: bool = False,
    condition: str | None = None,
    is_bookable: bool | None = None,
    booking_mode: str | None = None,
    specifications: str | None = None,
    reason: str = "",
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> AssetMutationResult:
    """Update non-lifecycle metadata under optimistic lock; record condition changes."""
    validated_tenant = require_matching_tenant(tenant_id)
    if condition is not None and condition not in AssetCondition.values:
        raise ValidationDomainError(f"Unsupported asset condition '{condition}'.")
    if booking_mode is not None and booking_mode not in AssetBookingMode.values:
        raise ValidationDomainError(f"Unsupported booking mode '{booking_mode}'.")
    if purchase_cost_paise is not None and int(purchase_cost_paise) < 0:
        raise ValidationDomainError("Purchase cost cannot be negative.")

    with transaction.atomic():
        lab, asset, _ = lock_asset_hierarchy(
            tenant_id=validated_tenant,
            asset_id=asset_id,
            not_found_message="Asset was not found.",
            asset_manager=Asset.objects,
            laboratory_manager=Laboratory.objects,
        )
        if scope is not None and not scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                "Updating this asset lies outside your institutional scope."
            )
        if asset.operational_status == AssetOperationalStatus.DISPOSED:
            raise InvalidStateTransitionError(
                "DISPOSED assets are permanently terminal and cannot be modified."
            )

        assert_expected_updated_at(
            current_updated_at=asset.updated_at,
            expected_updated_at=expected_updated_at,
            resource_type="asset",
            resource_id=asset.id,
        )

        old_condition = asset.condition
        old_bookable = asset.is_bookable
        old_booking_mode = asset.booking_mode
        changes: dict[str, object] = {}

        if category_id is not None and category_id != asset.category_id:
            _validate_category(tenant_id=validated_tenant, category_id=category_id)
            changes["category_id"] = {
                "from": str(asset.category_id),
                "to": str(category_id),
            }
            asset.category_id = category_id

        if clear_supplier:
            if asset.supplier_id is not None:
                changes["supplier_id"] = None
                asset.supplier_id = None
        elif supplier_id is not None and supplier_id != asset.supplier_id:
            _validate_supplier(
                tenant_id=validated_tenant, supplier_id=supplier_id, lock=True
            )
            changes["supplier_id"] = str(supplier_id)
            asset.supplier_id = supplier_id

        if asset_code is not None:
            clean_code = asset_code.strip().upper()
            if not clean_code or len(clean_code) > 64:
                raise ValidationDomainError("Asset code must be 1-64 characters.")
            if (
                clean_code != asset.asset_code
                and Asset.objects.for_tenant(validated_tenant)
                .filter(asset_code=clean_code)
                .exclude(id=asset.id)
                .exists()
            ):
                raise DuplicateResourceError(
                    f"Asset code '{clean_code}' already exists in this institution."
                )
            if clean_code != asset.asset_code:
                changes["asset_code"] = {"from": asset.asset_code, "to": clean_code}
                asset.asset_code = clean_code

        if name is not None:
            clean_name = name.strip()
            if not clean_name or len(clean_name) > 200:
                raise ValidationDomainError("Asset name must be 1-200 characters.")
            if clean_name != asset.name:
                changes["name"] = {"from": asset.name, "to": clean_name}
                asset.name = clean_name

        for attr, val, max_len in (
            ("manufacturer", manufacturer, 120),
            ("model_number", model_number, 120),
            ("serial_number", serial_number, 120),
        ):
            if val is not None:
                clean_val = val.strip()[:max_len]
                if clean_val != getattr(asset, attr):
                    changes[attr] = clean_val
                    setattr(asset, attr, clean_val)

        if clear_purchase_date:
            if asset.purchase_date is not None:
                changes["purchase_date"] = None
                asset.purchase_date = None
        elif purchase_date is not None and purchase_date != asset.purchase_date:
            changes["purchase_date"] = purchase_date.isoformat()
            asset.purchase_date = purchase_date

        if clear_purchase_cost:
            if asset.purchase_cost_paise is not None:
                changes["purchase_cost_paise"] = None
                asset.purchase_cost_paise = None
        elif (
            purchase_cost_paise is not None
            and int(purchase_cost_paise) != asset.purchase_cost_paise
        ):
            changes["purchase_cost_paise"] = int(purchase_cost_paise)
            asset.purchase_cost_paise = int(purchase_cost_paise)

        if clear_warranty_expiry:
            if asset.warranty_expiry is not None:
                changes["warranty_expiry"] = None
                asset.warranty_expiry = None
        elif warranty_expiry is not None and warranty_expiry != asset.warranty_expiry:
            changes["warranty_expiry"] = warranty_expiry.isoformat()
            asset.warranty_expiry = warranty_expiry

        if condition is not None and condition != asset.condition:
            changes["condition"] = {"from": asset.condition, "to": condition}
            asset.condition = condition

        if is_bookable is not None and bool(is_bookable) != asset.is_bookable:
            changes["is_bookable"] = {
                "from": asset.is_bookable,
                "to": bool(is_bookable),
            }
            asset.is_bookable = bool(is_bookable)

        if booking_mode is not None and booking_mode != asset.booking_mode:
            changes["booking_mode"] = {
                "from": asset.booking_mode,
                "to": booking_mode,
            }
            asset.booking_mode = booking_mode

        if specifications is not None:
            clean_spec = specifications.strip()
            if clean_spec != asset.specifications:
                changes["specifications"] = clean_spec
                asset.specifications = clean_spec

        try:
            asset.full_clean()
            asset.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "Asset code conflicts with an existing institutional asset."
            ) from exc

        history_entry_id: uuid.UUID | None = None
        if asset.condition != old_condition:
            hist = AssetStatusHistory.objects.create(
                tenant_id=validated_tenant,
                asset_id=asset.id,
                from_status=asset.operational_status,
                to_status=asset.operational_status,
                from_condition=old_condition,
                to_condition=asset.condition,
                changed_by_membership_id=actor_membership_id,
                reason=reason.strip() or "Asset condition updated",
            )
            history_entry_id = hist.id

        booking_impact = _EMPTY_IMPACT
        if old_bookable and not asset.is_bookable:
            booking_impact = flag_impacted_bookings_and_notify(
                tenant_id=validated_tenant,
                resource_type="asset",
                resource_id=asset.id,
                resource_code=asset.asset_code,
                resource_name=asset.name,
                impact_reason="BOOKABILITY_DISABLED",
                detail_reason=reason.strip(),
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                asset_ids=[asset.id],
            )
        elif (
            asset.operational_status == AssetOperationalStatus.ACTIVE
            and asset.is_bookable
            and (
                (not old_bookable and asset.is_bookable)
                or (
                    old_booking_mode == AssetBookingMode.FOLLOW_LAB_LOCK
                    and asset.booking_mode == AssetBookingMode.EXCLUSIVE_INDEPENDENT
                )
            )
        ):
            reconcile_restored_bookings_for_resource(
                tenant_id=validated_tenant,
                resource_type="asset",
                resource_id=asset.id,
                resource_code=asset.asset_code,
                resource_name=asset.name,
                clearance_reason=reason.strip()
                or "Equipment booking availability restored.",
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                laboratory=lab,
                asset=asset,
            )

        if reason.strip():
            changes["reason"] = reason.strip()
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.asset_updated",
            resource_type="asset",
            resource_id=asset.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.asset.updated",
            aggregate_type="asset",
            aggregate_id=asset.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "asset_id": str(asset.id),
                "asset_code": asset.asset_code,
                "name": asset.name,
                "impacted_bookings_count": booking_impact.impacted_count,
            },
            idempotency_key=f"labops-asset-updated:{asset.id}:{generate_uuid7()}",
        )
        return AssetMutationResult(
            asset=asset,
            history_entry_id=history_entry_id,
            booking_impact=booking_impact,
        )


def delete_draft_asset(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    expected_updated_at: datetime,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> None:
    """Hard-delete a draft asset ONLY when zero operational history exists."""
    validated_tenant = require_matching_tenant(tenant_id)
    with transaction.atomic():
        _, asset, _ = lock_asset_hierarchy(
            tenant_id=validated_tenant,
            asset_id=asset_id,
            not_found_message="Asset was not found.",
            asset_manager=Asset.objects,
            laboratory_manager=Laboratory.objects,
        )
        if scope is not None and not scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                "Deleting this asset lies outside your institutional scope."
            )
        assert_expected_updated_at(
            current_updated_at=asset.updated_at,
            expected_updated_at=expected_updated_at,
            resource_type="asset",
            resource_id=asset.id,
        )
        if _has_operational_history(tenant_id=validated_tenant, asset_id=asset.id):
            raise AssetHasHistoryError()

        snapshot = {
            "asset_code": asset.asset_code,
            "name": asset.name,
            "laboratory_id": str(asset.laboratory_id),
        }
        asset.delete()
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.asset_deleted",
            resource_type="asset",
            resource_id=asset_id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=snapshot,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.asset.deleted",
            aggregate_type="asset",
            aggregate_id=asset_id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={"asset_id": str(asset_id), **snapshot},
            idempotency_key=f"labops-asset-deleted:{asset_id}",
        )


def transition_asset_status(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    to_status: str,
    to_condition: str | None = None,
    reason: str,
    expected_updated_at: datetime,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> AssetMutationResult:
    """Transition non-retired asset operational status and/or condition."""
    validated_tenant = require_matching_tenant(tenant_id)
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ValidationDomainError("A status transition reason is required.")
    if to_status in RETIRED_ASSET_STATUSES:
        raise PermissionDeniedDomainError(
            "Decommissioning or disposing an asset requires the dedicated "
            "decommission endpoint and labops.assets.decommission permission."
        )
    if to_status not in NON_RETIRED_TRANSITION_TARGETS:
        raise ValidationDomainError(f"Unsupported operational status '{to_status}'.")
    if to_condition is not None and to_condition not in AssetCondition.values:
        raise ValidationDomainError(f"Unsupported asset condition '{to_condition}'.")

    with transaction.atomic():
        lab, asset, _ = lock_asset_hierarchy(
            tenant_id=validated_tenant,
            asset_id=asset_id,
            not_found_message="Asset was not found.",
            asset_manager=Asset.objects,
            laboratory_manager=Laboratory.objects,
        )
        if scope is not None and not scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                "Updating this asset lies outside your institutional scope."
            )
        assert_expected_updated_at(
            current_updated_at=asset.updated_at,
            expected_updated_at=expected_updated_at,
            resource_type="asset",
            resource_id=asset.id,
        )

        if asset.operational_status == AssetOperationalStatus.DISPOSED:
            raise InvalidStateTransitionError(
                "DISPOSED assets are permanently terminal and cannot transition."
            )
        if asset.operational_status == AssetOperationalStatus.DECOMMISSIONED:
            raise InvalidStateTransitionError(
                "DECOMMISSIONED assets must be reactivated via /reactivate/ with "
                "quota validation."
            )

        old_status = asset.operational_status
        old_condition = asset.condition
        target_condition = to_condition or old_condition
        if to_status == old_status and target_condition == old_condition:
            raise InvalidStateTransitionError(
                f"Asset is already '{old_status}' with condition '{old_condition}'."
            )

        asset.operational_status = to_status
        asset.condition = target_condition
        asset.full_clean()
        asset.save(update_fields=["operational_status", "condition", "updated_at"])

        hist = AssetStatusHistory.objects.create(
            tenant_id=validated_tenant,
            asset_id=asset.id,
            from_status=old_status,
            to_status=to_status,
            from_condition=old_condition,
            to_condition=target_condition,
            changed_by_membership_id=actor_membership_id,
            reason=clean_reason,
        )

        booking_impact = _EMPTY_IMPACT
        if (
            old_status == AssetOperationalStatus.ACTIVE
            and to_status != AssetOperationalStatus.ACTIVE
        ):
            booking_impact = flag_impacted_bookings_and_notify(
                tenant_id=validated_tenant,
                resource_type="asset",
                resource_id=asset.id,
                resource_code=asset.asset_code,
                resource_name=asset.name,
                impact_reason=f"ASSET_{to_status}",
                detail_reason=clean_reason,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                asset_ids=[asset.id],
            )
        elif (
            to_status == AssetOperationalStatus.ACTIVE
            and old_status != AssetOperationalStatus.ACTIVE
        ):
            reconcile_restored_bookings_for_resource(
                tenant_id=validated_tenant,
                resource_type="asset",
                resource_id=asset.id,
                resource_code=asset.asset_code,
                resource_name=asset.name,
                clearance_reason=clean_reason,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                laboratory=lab,
                asset=asset,
                idempotency_key=f"labops-asset-restored:{asset.id}:{hist.id}",
            )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.asset_status_changed",
            resource_type="asset",
            resource_id=asset.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "from_status": old_status,
                "to_status": to_status,
                "from_condition": old_condition,
                "to_condition": target_condition,
                "reason": clean_reason,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.asset.status_changed",
            aggregate_type="asset",
            aggregate_id=asset.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "asset_id": str(asset.id),
                "asset_code": asset.asset_code,
                "name": asset.name,
                "from_status": old_status,
                "to_status": to_status,
                "reason": clean_reason,
                "impacted_bookings_count": booking_impact.impacted_count,
            },
            idempotency_key=f"labops-asset-status:{asset.id}:{hist.id}",
        )
        return AssetMutationResult(
            asset=asset,
            history_entry_id=hist.id,
            booking_impact=booking_impact,
        )


def decommission_asset(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    target_status: str,
    reason: str,
    expected_updated_at: datetime,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> AssetMutationResult:
    """Retire an asset to DECOMMISSIONED or permanently terminal DISPOSED."""
    from django.utils import timezone

    validated_tenant = require_matching_tenant(tenant_id)
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ValidationDomainError("A retirement reason is required.")
    if target_status not in RETIRED_ASSET_STATUSES:
        raise ValidationDomainError(
            "Target retirement status must be DECOMMISSIONED or DISPOSED."
        )

    with transaction.atomic():
        _, asset, _ = lock_asset_hierarchy(
            tenant_id=validated_tenant,
            asset_id=asset_id,
            not_found_message="Asset was not found.",
            asset_manager=Asset.objects,
            laboratory_manager=Laboratory.objects,
        )
        if scope is not None and not scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                "Retiring this asset lies outside your institutional scope."
            )
        assert_expected_updated_at(
            current_updated_at=asset.updated_at,
            expected_updated_at=expected_updated_at,
            resource_type="asset",
            resource_id=asset.id,
        )
        if asset.operational_status == AssetOperationalStatus.DISPOSED:
            raise InvalidStateTransitionError(
                "DISPOSED assets are permanently terminal and cannot transition."
            )
        if asset.operational_status == target_status:
            raise InvalidStateTransitionError(
                f"Asset is already in status '{target_status}'."
            )

        old_status = asset.operational_status
        now = timezone.now()
        active_assignment = (
            AssetAssignment.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(asset_id=asset.id, unassigned_at__isnull=True)
            .first()
        )
        if active_assignment is not None:
            active_assignment.unassigned_at = now
            suffix = f"Auto-closed on asset {target_status}: {clean_reason}"
            active_assignment.notes = (
                f"{active_assignment.notes}\n{suffix}".strip()
                if active_assignment.notes
                else suffix
            )
            active_assignment.save(update_fields=["unassigned_at", "notes"])

        asset.operational_status = target_status
        asset.is_bookable = False
        asset.full_clean()
        asset.save(update_fields=["operational_status", "is_bookable", "updated_at"])

        hist = AssetStatusHistory.objects.create(
            tenant_id=validated_tenant,
            asset_id=asset.id,
            from_status=old_status,
            to_status=target_status,
            from_condition=asset.condition,
            to_condition=asset.condition,
            changed_by_membership_id=actor_membership_id,
            reason=clean_reason,
        )

        booking_impact = flag_impacted_bookings_and_notify(
            tenant_id=validated_tenant,
            resource_type="asset",
            resource_id=asset.id,
            resource_code=asset.asset_code,
            resource_name=asset.name,
            impact_reason=f"ASSET_{target_status}",
            detail_reason=clean_reason,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            asset_ids=[asset.id],
        )

        event_name = (
            "labops.asset.disposed"
            if target_status == AssetOperationalStatus.DISPOSED
            else "labops.asset.decommissioned"
        )
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=(
                "labops.asset_disposed"
                if target_status == AssetOperationalStatus.DISPOSED
                else "labops.asset_decommissioned"
            ),
            resource_type="asset",
            resource_id=asset.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "from_status": old_status,
                "to_status": target_status,
                "reason": clean_reason,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type=event_name,
            aggregate_type="asset",
            aggregate_id=asset.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "asset_id": str(asset.id),
                "asset_code": asset.asset_code,
                "name": asset.name,
                "from_status": old_status,
                "to_status": target_status,
                "reason": clean_reason,
                "impacted_bookings_count": booking_impact.impacted_count,
            },
            idempotency_key=f"labops-asset-retire:{asset.id}:{hist.id}",
        )
        return AssetMutationResult(
            asset=asset,
            history_entry_id=hist.id,
            booking_impact=booking_impact,
        )


def reactivate_asset(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    target_status: str = AssetOperationalStatus.ACTIVE,
    reason: str,
    expected_updated_at: datetime,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> AssetMutationResult:
    """Reactivate a DECOMMISSIONED asset after advisory-locked MAX_ASSETS check."""
    validated_tenant = require_matching_tenant(tenant_id)
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ValidationDomainError("A reactivation reason is required.")
    if target_status not in NON_RETIRED_TRANSITION_TARGETS:
        raise ValidationDomainError(
            "Reactivation target status must be ACTIVE, UNDER_MAINTENANCE, or INACTIVE."
        )

    # Pre-flight non-locking checks so DISPOSED / out-of-scope errors report clearly
    # before quota lock acquisition (locked re-verification happens atomically below).
    snapshot = Asset.objects.for_tenant(validated_tenant).filter(id=asset_id).first()
    if snapshot is None:
        raise ResourceNotFoundDomainError("Asset was not found.")
    if scope is not None and not scope.allows_object(snapshot):
        raise PermissionDeniedDomainError(
            "Reactivating this asset lies outside your institutional scope."
        )
    if snapshot.operational_status == AssetOperationalStatus.DISPOSED:
        raise InvalidStateTransitionError(
            "DISPOSED assets are permanently terminal and cannot be reactivated."
        )
    if snapshot.operational_status != AssetOperationalStatus.DECOMMISSIONED:
        raise InvalidStateTransitionError(
            "Only DECOMMISSIONED assets can be reactivated via this endpoint."
        )

    with transaction.atomic():
        assert_labops_quota(
            tenant_id=validated_tenant,
            entitlement_key=ASSET_QUOTA_KEY,
            requested_delta=1,
            lock_for_update=True,
        )
        lab, asset, _ = lock_asset_hierarchy(
            tenant_id=validated_tenant,
            asset_id=asset_id,
            not_found_message="Asset was not found.",
            asset_manager=Asset.objects,
            laboratory_manager=Laboratory.objects,
        )
        if scope is not None and not scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                "Reactivating this asset lies outside your institutional scope."
            )
        assert_expected_updated_at(
            current_updated_at=asset.updated_at,
            expected_updated_at=expected_updated_at,
            resource_type="asset",
            resource_id=asset.id,
        )
        if asset.operational_status == AssetOperationalStatus.DISPOSED:
            raise InvalidStateTransitionError(
                "DISPOSED assets are permanently terminal and cannot be reactivated."
            )
        if asset.operational_status != AssetOperationalStatus.DECOMMISSIONED:
            raise InvalidStateTransitionError(
                "Only DECOMMISSIONED assets can be reactivated."
            )

        old_status = asset.operational_status
        asset.operational_status = target_status
        asset.is_bookable = target_status == AssetOperationalStatus.ACTIVE
        asset.full_clean()
        asset.save(update_fields=["operational_status", "is_bookable", "updated_at"])

        hist = AssetStatusHistory.objects.create(
            tenant_id=validated_tenant,
            asset_id=asset.id,
            from_status=old_status,
            to_status=target_status,
            from_condition=asset.condition,
            to_condition=asset.condition,
            changed_by_membership_id=actor_membership_id,
            reason=clean_reason,
        )
        if target_status == AssetOperationalStatus.ACTIVE:
            reconcile_restored_bookings_for_resource(
                tenant_id=validated_tenant,
                resource_type="asset",
                resource_id=asset.id,
                resource_code=asset.asset_code,
                resource_name=asset.name,
                clearance_reason=clean_reason,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                laboratory=lab,
                asset=asset,
                idempotency_key=f"labops-asset-restored:{asset.id}:{hist.id}",
            )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.asset_reactivated",
            resource_type="asset",
            resource_id=asset.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "from_status": old_status,
                "to_status": target_status,
                "reason": clean_reason,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.asset.reactivated",
            aggregate_type="asset",
            aggregate_id=asset.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "asset_id": str(asset.id),
                "asset_code": asset.asset_code,
                "name": asset.name,
                "from_status": old_status,
                "to_status": target_status,
                "reason": clean_reason,
            },
            idempotency_key=f"labops-asset-reactivate:{asset.id}:{hist.id}",
        )
        return AssetMutationResult(asset=asset, history_entry_id=hist.id)


def regenerate_asset_qr(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    reason: str,
    expected_updated_at: datetime,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Asset:
    """Rotate asset QR identifier with collision protection & full audit trail."""
    validated_tenant = require_matching_tenant(tenant_id)
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ValidationDomainError("A reason is required to regenerate the QR code.")

    with transaction.atomic():
        _, asset, _ = lock_asset_hierarchy(
            tenant_id=validated_tenant,
            asset_id=asset_id,
            not_found_message="Asset was not found.",
            asset_manager=Asset.objects,
            laboratory_manager=Laboratory.objects,
        )
        if scope is not None and not scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                "Regenerating QR for this asset lies outside your institutional scope."
            )
        if asset.operational_status == AssetOperationalStatus.DISPOSED:
            raise InvalidStateTransitionError(
                "Cannot regenerate QR code for a permanently DISPOSED asset."
            )
        assert_expected_updated_at(
            current_updated_at=asset.updated_at,
            expected_updated_at=expected_updated_at,
            resource_type="asset",
            resource_id=asset.id,
        )

        old_qr_masked = f"...{asset.qr_identifier[-6:]}" if asset.qr_identifier else ""
        rotated = False
        for _ in range(_QR_MAX_GENERATION_ATTEMPTS):
            candidate = generate_opaque_qr_identifier()
            if candidate == asset.qr_identifier:
                continue
            try:
                with transaction.atomic():
                    asset.qr_identifier = candidate
                    asset.save(update_fields=["qr_identifier", "updated_at"])
                rotated = True
                break
            except IntegrityError:
                continue

        if not rotated:
            raise DuplicateResourceError(
                "Unable to allocate a unique replacement QR identifier; please retry."
            )

        new_qr_masked = f"...{asset.qr_identifier[-6:]}"
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.asset_qr_regenerated",
            resource_type="asset",
            resource_id=asset.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "previous_qr_suffix": old_qr_masked,
                "new_qr_suffix": new_qr_masked,
                "reason": clean_reason,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.asset.qr_regenerated",
            aggregate_type="asset",
            aggregate_id=asset.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "asset_id": str(asset.id),
                "asset_code": asset.asset_code,
                "name": asset.name,
                "reason": clean_reason,
            },
            idempotency_key=f"labops-asset-qr:{asset.id}:{generate_uuid7()}",
        )
        return asset
