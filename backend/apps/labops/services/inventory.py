"""Transactional inventory catalog, store & atomic stock ledger services."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import cast

from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.accounts.models import UserStatus
from apps.audit.services import AuditService
from apps.core.exceptions import (
    InsufficientStockError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.labops.concurrency import assert_expected_updated_at, require_matching_tenant
from apps.labops.enums import StockAdjustmentStatus, StockTransactionType
from apps.labops.exceptions import DuplicateResourceError, InvalidStateTransitionError
from apps.labops.models import (
    Consumable,
    InventoryBalance,
    InventoryCategory,
    InventoryLocation,
    Laboratory,
    PurchaseRecord,
    StockAdjustment,
    StockTransaction,
)
from apps.labops.selectors import resolve_members_with_any_permission
from apps.labops.services.documents import purchase_allowed_in_scope
from apps.labops.services.maintenance import resolve_scoped_lab_recipients
from apps.labops.services.taxonomy import assert_tenant_admin_scope
from apps.organizations.models import (
    Campus,
    Department,
    Membership,
    MembershipStatus,
    ScopeLevel,
)
from apps.outbox.models import OutboxEvent
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver, evaluate_membership_rbac
from apps.researchops.selectors import require_linkable_research_project

_ALLOWED_INVENTORY_MANAGE_SCOPES: frozenset[str] = frozenset(
    {
        ScopeLevel.TENANT,
        ScopeLevel.CAMPUS,
        ScopeLevel.DEPARTMENT,
    }
)

_POSITIVE_MOVEMENT_TYPES: frozenset[str] = frozenset(
    {
        StockTransactionType.OPENING,
        StockTransactionType.RECEIPT,
        StockTransactionType.RETURN,
        StockTransactionType.ADJUSTMENT_IN,
    }
)

_NEGATIVE_MOVEMENT_TYPES: frozenset[str] = frozenset(
    {
        StockTransactionType.ISSUE,
        StockTransactionType.ADJUSTMENT_OUT,
    }
)

_PUBLIC_MOVEMENT_TYPES: frozenset[str] = frozenset(
    {
        StockTransactionType.OPENING,
        StockTransactionType.RECEIPT,
        StockTransactionType.ISSUE,
        StockTransactionType.RETURN,
    }
)

_ADJUSTMENT_MOVEMENT_TYPES: frozenset[str] = frozenset(
    {
        StockTransactionType.ADJUSTMENT_IN,
        StockTransactionType.ADJUSTMENT_OUT,
    }
)

_QUANTUM_3DP = Decimal("0.001")
_ZERO_QTY = Decimal("0.000")
_MAX_QTY_ABS = Decimal("99999999999.999")


@dataclass(frozen=True, slots=True)
class StockMovementResult:
    """Atomic stock movement output pairing ledger entry, balance & optional alert."""

    transaction: StockTransaction
    balance: InventoryBalance
    consumable: Consumable
    location: InventoryLocation
    total_active_stock: Decimal
    low_stock_event: OutboxEvent | None = None


@dataclass(frozen=True, slots=True)
class StockAdjustmentDecisionResult:
    """Outcome of approving or rejecting a stock variance adjustment request."""

    adjustment: StockAdjustment
    movement: StockMovementResult | None = None


def parse_stock_decimal(
    raw_value: Decimal | str | int,
    *,
    field_name: str,
    allow_zero: bool = False,
    min_value: Decimal | None = None,
) -> Decimal:
    """Parse exact base-10 quantities to 3dp without binary float arithmetic."""
    if isinstance(raw_value, (bool, float)):
        raise ValidationDomainError(
            f"{field_name} must be an exact base-10 decimal, not a float or boolean."
        )
    if isinstance(raw_value, Decimal):
        val = raw_value
    else:
        raw_str = str(raw_value).strip()
        if not raw_str:
            raise ValidationDomainError(f"{field_name} is required.")
        try:
            val = Decimal(raw_str)
        except (InvalidOperation, ValueError) as exc:
            raise ValidationDomainError(
                f"{field_name} must be a valid decimal number."
            ) from exc

    if not val.is_finite():
        raise ValidationDomainError(f"{field_name} must be a finite decimal value.")

    normalized = val.normalize()
    exponent = normalized.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -3:
        raise ValidationDomainError(
            f"{field_name} supports at most three decimal places."
        )

    quantized = val.quantize(_QUANTUM_3DP)
    if abs(quantized) > _MAX_QTY_ABS:
        raise ValidationDomainError(
            f"{field_name} exceeds maximum numeric capacity (14,3)."
        )
    if not allow_zero and quantized == _ZERO_QTY:
        raise ValidationDomainError(f"{field_name} must be non-zero.")
    if min_value is not None and quantized < min_value:
        raise ValidationDomainError(f"{field_name} must be at least {min_value}.")
    return quantized


def _assert_inventory_manage_scope(
    scope: ScopeResolver | None, *, action_label: str
) -> None:
    if scope is not None and scope.scope_level not in _ALLOWED_INVENTORY_MANAGE_SCOPES:
        raise PermissionDeniedDomainError(
            f"{action_label} requires department, campus, or tenant scope."
        )


def _assert_location_in_scope(
    location: InventoryLocation,
    scope: ScopeResolver | None,
    *,
    action_label: str,
) -> None:
    if scope is None:
        return
    if scope.scope_level not in _ALLOWED_INVENTORY_MANAGE_SCOPES:
        raise PermissionDeniedDomainError(
            f"{action_label} requires department, campus, or tenant scope."
        )
    if not scope.allows_location(
        campus_id=location.campus_id,
        department_id=location.department_id,
    ):
        raise PermissionDeniedDomainError(
            f"{action_label} lies outside your institutional scope."
        )


def _normalize_upper_code(raw: str, *, max_len: int, field_label: str) -> str:
    clean = (raw or "").strip().upper()
    if not clean or len(clean) > max_len:
        raise ValidationDomainError(f"{field_label} must be 1-{max_len} characters.")
    return clean


def _normalize_text(raw: str, *, max_len: int, field_label: str) -> str:
    clean = (raw or "").strip()
    if not clean or len(clean) > max_len:
        raise ValidationDomainError(f"{field_label} must be 1-{max_len} characters.")
    return clean


def _compute_active_total_stock(
    *, tenant_id: uuid.UUID, consumable_id: uuid.UUID
) -> Decimal:
    active_location_ids = list(
        InventoryLocation.objects.for_tenant(tenant_id)
        .filter(is_active=True)
        .values_list("id", flat=True)
    )
    if not active_location_ids:
        return _ZERO_QTY
    total = (
        InventoryBalance.objects.for_tenant(tenant_id)
        .filter(consumable_id=consumable_id, location_id__in=active_location_ids)
        .aggregate(total=Coalesce(Sum("current_quantity"), _ZERO_QTY))["total"]
    )
    return Decimal(total).quantize(_QUANTUM_3DP)


def _lock_or_create_inventory_balance(
    *,
    tenant_id: uuid.UUID,
    consumable_id: uuid.UUID,
    location_id: uuid.UUID,
) -> InventoryBalance:
    bal = (
        InventoryBalance.objects.for_tenant(tenant_id)
        .select_for_update()
        .filter(consumable_id=consumable_id, location_id=location_id)
        .first()
    )
    if bal is not None:
        return cast(InventoryBalance, bal)

    try:
        with transaction.atomic():
            created = InventoryBalance.objects.create(
                tenant_id=tenant_id,
                consumable_id=consumable_id,
                location_id=location_id,
                current_quantity=_ZERO_QTY,
            )
            return cast(
                InventoryBalance,
                InventoryBalance.objects.for_tenant(tenant_id)
                .select_for_update()
                .get(id=created.id),
            )
    except IntegrityError:
        return cast(
            InventoryBalance,
            InventoryBalance.objects.for_tenant(tenant_id)
            .select_for_update()
            .get(consumable_id=consumable_id, location_id=location_id),
        )


def _resolve_location_low_stock_recipients(
    *,
    tenant_id: uuid.UUID,
    location: InventoryLocation,
) -> set[uuid.UUID]:
    explicit: tuple[uuid.UUID | None, ...] = ()
    if location.laboratory_id is not None:
        lab = (
            Laboratory.objects.for_tenant(tenant_id)
            .filter(id=location.laboratory_id)
            .only("incharge_membership_id")
            .first()
        )
        if lab is not None and lab.incharge_membership_id is not None:
            explicit = (lab.incharge_membership_id,)

    if location.department_id is not None:
        return set(
            resolve_scoped_lab_recipients(
                tenant_id=tenant_id,
                campus_id=location.campus_id,
                department_id=location.department_id,
                permission_codes=("labops.inventory.adjust",),
                explicit_membership_ids=explicit,
            )
        )

    # Central campus store (department_id IS NULL): notify tenant/campus inventory
    # and lab managers holding labops.inventory.adjust plus optional lab in-charge.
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
        return set()
    members_by_id = {m.id: m for m in active_members}
    candidates: set[uuid.UUID] = {
        mid for mid in explicit if mid is not None and mid in members_by_id
    }
    matched = resolve_members_with_any_permission(
        tenant_id=tenant_id,
        membership_ids=set(members_by_id.keys()),
        permission_codes=("labops.inventory.adjust",),
    )
    for mid in matched:
        member = members_by_id[mid]
        is_campus_match = member.scope_level == ScopeLevel.CAMPUS and ScopeResolver(
            member
        ).allows_location(campus_id=location.campus_id, department_id=None)
        if member.scope_level == ScopeLevel.TENANT or is_campus_match:
            candidates.add(mid)
    return candidates


def _resolve_low_stock_recipients(
    *,
    tenant_id: uuid.UUID,
    location: InventoryLocation,
    consumable_id: uuid.UUID | None = None,
) -> list[uuid.UUID]:
    locations: list[InventoryLocation] = [location]
    if consumable_id is not None:
        bal_location_ids = list(
            InventoryBalance.objects.for_tenant(tenant_id)
            .filter(consumable_id=consumable_id)
            .values_list("location_id", flat=True)
        )
        if bal_location_ids:
            locations.extend(
                InventoryLocation.objects.for_tenant(tenant_id)
                .filter(id__in=bal_location_ids, is_active=True)
                .exclude(id=location.id)
            )

    seen_scopes: set[tuple[uuid.UUID | None, uuid.UUID | None, uuid.UUID | None]] = (
        set()
    )
    recipients: set[uuid.UUID] = set()
    for loc in locations:
        scope_key = (loc.campus_id, loc.department_id, loc.laboratory_id)
        if scope_key in seen_scopes:
            continue
        seen_scopes.add(scope_key)
        recipients |= _resolve_location_low_stock_recipients(
            tenant_id=tenant_id,
            location=loc,
        )
    return sorted(recipients, key=str)


def _resolve_low_stock_idempotency_key(
    *,
    tenant_id: uuid.UUID,
    consumable: Consumable,
    delta: Decimal,
    total_after: Decimal,
    date_bucket: str,
) -> str:
    """Compute per-depletion-cycle key so same-day restock then re-deplete alerts."""
    base_key = f"inv_low:{consumable.id}:{date_bucket}"
    total_before = (total_after - delta).quantize(_QUANTUM_3DP)
    crossed_down = total_before > consumable.minimum_threshold
    existing_count = (
        OutboxEvent.objects.for_tenant(tenant_id)
        .filter(
            event_type="labops.inventory.low_stock",
            aggregate_type="consumable",
            aggregate_id=consumable.id,
        )
        .filter(
            Q(idempotency_key=base_key) | Q(idempotency_key__startswith=f"{base_key}:c")
        )
        .count()
    )
    if existing_count == 0:
        return base_key
    if crossed_down:
        return f"{base_key}:c{existing_count + 1}"
    return base_key if existing_count == 1 else f"{base_key}:c{existing_count}"


# ---------------------------------------------------------------------------
# Inventory Categories
# ---------------------------------------------------------------------------


def create_inventory_category(
    *,
    tenant_id: uuid.UUID,
    code: str,
    name: str,
    is_active: bool = True,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> InventoryCategory:
    """Create a tenant-scoped consumable inventory category."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_tenant_admin_scope(scope, action_label="Managing inventory categories")
    clean_code = _normalize_upper_code(
        code, max_len=32, field_label="Inventory category code"
    )
    clean_name = _normalize_text(
        name, max_len=120, field_label="Inventory category name"
    )

    with transaction.atomic():
        if (
            InventoryCategory.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(code=clean_code)
            .exists()
        ):
            raise DuplicateResourceError(
                f"Inventory category code '{clean_code}' already exists."
            )
        try:
            cat = cast(
                InventoryCategory,
                InventoryCategory.objects.create(
                    tenant_id=validated_tenant,
                    code=clean_code,
                    name=clean_name,
                    is_active=bool(is_active),
                ),
            )
        except IntegrityError as exc:
            raise DuplicateResourceError(
                f"Inventory category code '{clean_code}' already exists."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.inventory_category_created",
            resource_type="inventory_category",
            resource_id=cat.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"code": cat.code, "name": cat.name, "is_active": cat.is_active},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return cat


def update_inventory_category(
    *,
    tenant_id: uuid.UUID,
    category_id: uuid.UUID,
    code: str | None = None,
    name: str | None = None,
    is_active: bool | None = None,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> InventoryCategory:
    """Update a consumable inventory category inside active tenant."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_tenant_admin_scope(scope, action_label="Managing inventory categories")

    with transaction.atomic():
        cat = (
            InventoryCategory.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=category_id)
            .first()
        )
        if cat is None:
            raise ResourceNotFoundDomainError("Inventory category was not found.")

        changes: dict[str, object] = {}
        if code is not None:
            clean_code = _normalize_upper_code(
                code, max_len=32, field_label="Inventory category code"
            )
            if clean_code != cat.code:
                if (
                    InventoryCategory.objects.for_tenant(validated_tenant)
                    .filter(code=clean_code)
                    .exclude(id=cat.id)
                    .exists()
                ):
                    raise DuplicateResourceError(
                        f"Inventory category code '{clean_code}' already exists."
                    )
                changes["code"] = {"from": cat.code, "to": clean_code}
                cat.code = clean_code

        if name is not None:
            clean_name = _normalize_text(
                name, max_len=120, field_label="Inventory category name"
            )
            if clean_name != cat.name:
                changes["name"] = {"from": cat.name, "to": clean_name}
                cat.name = clean_name

        if is_active is not None and bool(is_active) != cat.is_active:
            changes["is_active"] = {"from": cat.is_active, "to": bool(is_active)}
            cat.is_active = bool(is_active)

        cat.full_clean()
        try:
            cat.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "Inventory category code conflicts with an existing category."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.inventory_category_updated",
            resource_type="inventory_category",
            resource_id=cat.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return cast(InventoryCategory, cat)


def delete_inventory_category(
    *,
    tenant_id: uuid.UUID,
    category_id: uuid.UUID,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> None:
    """Delete an unused inventory category, blocking when consumables reference it."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_tenant_admin_scope(scope, action_label="Deleting inventory categories")

    with transaction.atomic():
        cat = (
            InventoryCategory.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=category_id)
            .first()
        )
        if cat is None:
            raise ResourceNotFoundDomainError("Inventory category was not found.")
        if (
            Consumable.objects.for_tenant(validated_tenant)
            .filter(category_id=cat.id)
            .exists()
        ):
            raise InvalidStateTransitionError(
                "Inventory category is referenced by consumables; "
                "deactivate it instead."
            )
        snapshot = {"code": cat.code, "name": cat.name}
        try:
            with transaction.atomic():
                cat.delete()
        except IntegrityError as exc:
            raise InvalidStateTransitionError(
                "Inventory category is referenced by consumables; "
                "deactivate it instead."
            ) from exc
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.inventory_category_deleted",
            resource_type="inventory_category",
            resource_id=category_id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=snapshot,
            ip_address=ip_address,
            user_agent=user_agent,
        )


# ---------------------------------------------------------------------------
# Consumables Master Catalog
# ---------------------------------------------------------------------------


def create_consumable(
    *,
    tenant_id: uuid.UUID,
    category_id: uuid.UUID,
    sku: str,
    name: str,
    unit_of_measure: str = "UNITS",
    minimum_threshold: Decimal | str | int = _ZERO_QTY,
    description: str = "",
    is_active: bool = True,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Consumable:
    """Create a tenant consumable master record with 3dp minimum_threshold."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_tenant_admin_scope(scope, action_label="Managing consumables")

    clean_sku = _normalize_upper_code(sku, max_len=64, field_label="Consumable SKU")
    clean_name = _normalize_text(name, max_len=180, field_label="Consumable name")
    clean_uom = _normalize_upper_code(
        unit_of_measure or "UNITS", max_len=24, field_label="Unit of measure"
    )
    threshold_dec = parse_stock_decimal(
        minimum_threshold,
        field_name="minimum_threshold",
        allow_zero=True,
        min_value=_ZERO_QTY,
    )

    with transaction.atomic():
        category = (
            InventoryCategory.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=category_id)
            .first()
        )
        if category is None:
            raise ResourceNotFoundDomainError("Inventory category was not found.")
        if not category.is_active:
            raise ValidationDomainError(
                "Consumables cannot be assigned to an inactive inventory category."
            )
        if (
            Consumable.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(sku=clean_sku)
            .exists()
        ):
            raise DuplicateResourceError(
                f"Consumable SKU '{clean_sku}' already exists."
            )
        try:
            consumable = cast(
                Consumable,
                Consumable.objects.create(
                    tenant_id=validated_tenant,
                    category_id=category.id,
                    sku=clean_sku,
                    name=clean_name,
                    unit_of_measure=clean_uom,
                    minimum_threshold=threshold_dec,
                    description=(description or "").strip(),
                    is_active=bool(is_active),
                ),
            )
        except IntegrityError as exc:
            raise DuplicateResourceError(
                f"Consumable SKU '{clean_sku}' already exists."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.consumable_created",
            resource_type="consumable",
            resource_id=consumable.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "sku": consumable.sku,
                "name": consumable.name,
                "category_id": str(consumable.category_id),
                "minimum_threshold": f"{consumable.minimum_threshold:.3f}",
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return consumable


def update_consumable(
    *,
    tenant_id: uuid.UUID,
    consumable_id: uuid.UUID,
    expected_updated_at: object | None = None,
    category_id: uuid.UUID | None = None,
    sku: str | None = None,
    name: str | None = None,
    unit_of_measure: str | None = None,
    minimum_threshold: Decimal | str | int | None = None,
    description: str | None = None,
    is_active: bool | None = None,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Consumable:
    """Update consumable catalog details or low-stock threshold safely."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_tenant_admin_scope(scope, action_label="Updating consumables")

    with transaction.atomic():
        consumable = (
            Consumable.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=consumable_id)
            .first()
        )
        if consumable is None:
            raise ResourceNotFoundDomainError("Consumable was not found.")
        if expected_updated_at is not None:
            from datetime import datetime

            from django.utils.dateparse import parse_datetime

            parsed_expected: datetime | None
            if isinstance(expected_updated_at, datetime):
                parsed_expected = expected_updated_at
            elif isinstance(expected_updated_at, str):
                parsed_expected = parse_datetime(expected_updated_at.strip())
            else:
                parsed_expected = None
            if parsed_expected is None:
                raise ValidationDomainError(
                    "expected_updated_at must be a valid ISO-8601 datetime."
                )
            assert_expected_updated_at(
                current_updated_at=consumable.updated_at,
                expected_updated_at=parsed_expected,
                resource_type="Consumable",
                resource_id=consumable.id,
            )

        changes: dict[str, object] = {}
        if category_id is not None and category_id != consumable.category_id:
            cat = (
                InventoryCategory.objects.for_tenant(validated_tenant)
                .select_for_update()
                .filter(id=category_id)
                .first()
            )
            if cat is None:
                raise ResourceNotFoundDomainError("Inventory category was not found.")
            if not cat.is_active:
                raise ValidationDomainError(
                    "Cannot assign consumable to an inactive inventory category."
                )
            changes["category_id"] = {
                "from": str(consumable.category_id),
                "to": str(cat.id),
            }
            consumable.category_id = cat.id

        if sku is not None:
            clean_sku = _normalize_upper_code(
                sku, max_len=64, field_label="Consumable SKU"
            )
            if clean_sku != consumable.sku:
                if (
                    Consumable.objects.for_tenant(validated_tenant)
                    .filter(sku=clean_sku)
                    .exclude(id=consumable.id)
                    .exists()
                ):
                    raise DuplicateResourceError(
                        f"Consumable SKU '{clean_sku}' already exists."
                    )
                changes["sku"] = {"from": consumable.sku, "to": clean_sku}
                consumable.sku = clean_sku

        if name is not None:
            clean_name = _normalize_text(
                name, max_len=180, field_label="Consumable name"
            )
            if clean_name != consumable.name:
                changes["name"] = {"from": consumable.name, "to": clean_name}
                consumable.name = clean_name

        if unit_of_measure is not None:
            clean_uom = _normalize_upper_code(
                unit_of_measure, max_len=24, field_label="Unit of measure"
            )
            if clean_uom != consumable.unit_of_measure:
                changes["unit_of_measure"] = {
                    "from": consumable.unit_of_measure,
                    "to": clean_uom,
                }
                consumable.unit_of_measure = clean_uom

        if minimum_threshold is not None:
            threshold_dec = parse_stock_decimal(
                minimum_threshold,
                field_name="minimum_threshold",
                allow_zero=True,
                min_value=_ZERO_QTY,
            )
            if threshold_dec != consumable.minimum_threshold:
                changes["minimum_threshold"] = {
                    "from": f"{consumable.minimum_threshold:.3f}",
                    "to": f"{threshold_dec:.3f}",
                }
                consumable.minimum_threshold = threshold_dec

        if description is not None:
            clean_desc = description.strip()
            if clean_desc != consumable.description:
                changes["description"] = clean_desc
                consumable.description = clean_desc

        if is_active is not None and bool(is_active) != consumable.is_active:
            changes["is_active"] = {
                "from": consumable.is_active,
                "to": bool(is_active),
            }
            consumable.is_active = bool(is_active)

        consumable.full_clean()
        try:
            with transaction.atomic():
                consumable.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "Consumable SKU conflicts with an existing item."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.consumable_updated",
            resource_type="consumable",
            resource_id=consumable.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return cast(Consumable, consumable)


# ---------------------------------------------------------------------------
# Inventory Locations
# ---------------------------------------------------------------------------


def _resolve_validated_location_org(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID,
    department_id: uuid.UUID | None,
    laboratory_id: uuid.UUID | None,
) -> tuple[Campus, Department | None, Laboratory | None]:
    campus = Campus.objects.filter(tenant_id=tenant_id, id=campus_id).first()
    if campus is None:
        raise ResourceNotFoundDomainError("Referenced campus was not found.")

    dept: Department | None = None
    if department_id is not None:
        dept = Department.objects.filter(
            tenant_id=tenant_id, campus_id=campus.id, id=department_id
        ).first()
        if dept is None:
            raise ResourceNotFoundDomainError(
                "Referenced department was not found on the specified campus."
            )

    lab: Laboratory | None = None
    if laboratory_id is not None:
        lab = Laboratory.objects.for_tenant(tenant_id).filter(id=laboratory_id).first()
        if lab is None:
            raise ResourceNotFoundDomainError("Referenced laboratory was not found.")
        if lab.campus_id != campus.id:
            raise ValidationDomainError(
                "Inventory location laboratory belongs to a different campus."
            )
        if dept is not None and lab.department_id != dept.id:
            raise ValidationDomainError(
                "Inventory location laboratory belongs to a different department."
            )
        if dept is None:
            dept = Department.objects.filter(
                tenant_id=tenant_id, campus_id=campus.id, id=lab.department_id
            ).first()

    return cast(Campus, campus), dept, lab


def create_inventory_location(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID,
    department_id: uuid.UUID | None = None,
    laboratory_id: uuid.UUID | None = None,
    code: str,
    name: str,
    is_active: bool = True,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> InventoryLocation:
    """Register a campus, department, or lab-linked inventory store location."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_inventory_manage_scope(scope, action_label="Managing inventory locations")
    clean_code = _normalize_upper_code(code, max_len=32, field_label="Location code")
    clean_name = _normalize_text(name, max_len=140, field_label="Location name")

    with transaction.atomic():
        campus, dept, lab = _resolve_validated_location_org(
            tenant_id=validated_tenant,
            campus_id=campus_id,
            department_id=department_id,
            laboratory_id=laboratory_id,
        )
        resolved_dept_id = dept.id if dept is not None else None
        if scope is not None and not scope.allows_location(
            campus_id=campus.id, department_id=resolved_dept_id
        ):
            raise PermissionDeniedDomainError(
                "Creating an inventory location here lies outside your scope."
            )

        if (
            InventoryLocation.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(campus_id=campus.id, code=clean_code)
            .exists()
        ):
            raise DuplicateResourceError(
                f"Inventory location code '{clean_code}' already exists on this campus."
            )
        try:
            loc = cast(
                InventoryLocation,
                InventoryLocation.objects.create(
                    tenant_id=validated_tenant,
                    campus_id=campus.id,
                    department_id=resolved_dept_id,
                    laboratory_id=lab.id if lab is not None else None,
                    code=clean_code,
                    name=clean_name,
                    is_active=bool(is_active),
                ),
            )
        except IntegrityError as exc:
            raise DuplicateResourceError(
                f"Inventory location code '{clean_code}' already exists on this campus."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.inventory_location_created",
            resource_type="inventory_location",
            resource_id=loc.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "code": loc.code,
                "name": loc.name,
                "campus_id": str(loc.campus_id),
                "department_id": str(loc.department_id) if loc.department_id else None,
                "laboratory_id": str(loc.laboratory_id) if loc.laboratory_id else None,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return loc


def _location_has_stock_history(
    *, tenant_id: uuid.UUID, location_id: uuid.UUID
) -> bool:
    return bool(
        InventoryBalance.objects.for_tenant(tenant_id)
        .filter(location_id=location_id)
        .exists()
        or StockTransaction.objects.for_tenant(tenant_id)
        .filter(location_id=location_id)
        .exists()
        or StockAdjustment.objects.for_tenant(tenant_id)
        .filter(location_id=location_id)
        .exists()
    )


def update_inventory_location(
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    department_id: uuid.UUID | None = None,
    clear_department: bool = False,
    laboratory_id: uuid.UUID | None = None,
    clear_laboratory: bool = False,
    code: str | None = None,
    name: str | None = None,
    is_active: bool | None = None,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> InventoryLocation:
    """Update an inventory location while enforcing ScopeResolver & org hierarchy."""
    validated_tenant = require_matching_tenant(tenant_id)

    with transaction.atomic():
        loc = (
            InventoryLocation.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=location_id)
            .first()
        )
        if loc is None:
            raise ResourceNotFoundDomainError("Inventory location was not found.")
        _assert_location_in_scope(
            loc, scope, action_label="Updating inventory location"
        )

        target_dept_id = (
            None
            if clear_department
            else (department_id if department_id is not None else loc.department_id)
        )
        target_lab_id = (
            None
            if clear_laboratory
            else (laboratory_id if laboratory_id is not None else loc.laboratory_id)
        )
        _, dept, lab = _resolve_validated_location_org(
            tenant_id=validated_tenant,
            campus_id=loc.campus_id,
            department_id=target_dept_id,
            laboratory_id=target_lab_id,
        )
        resolved_dept_id = dept.id if dept is not None else None
        resolved_lab_id = lab.id if lab is not None else None

        if scope is not None and not scope.allows_location(
            campus_id=loc.campus_id, department_id=resolved_dept_id
        ):
            raise PermissionDeniedDomainError(
                "Moving this location outside your departmental scope is prohibited."
            )

        reassigned = (
            resolved_dept_id != loc.department_id
            or resolved_lab_id != loc.laboratory_id
        )
        if reassigned and _location_has_stock_history(
            tenant_id=validated_tenant, location_id=loc.id
        ):
            raise InvalidStateTransitionError(
                "Cannot reassign department or laboratory for an inventory location "
                "with existing stock history."
            )

        changes: dict[str, object] = {}
        if resolved_dept_id != loc.department_id:
            changes["department_id"] = {
                "from": str(loc.department_id) if loc.department_id else None,
                "to": str(resolved_dept_id) if resolved_dept_id else None,
            }
            loc.department_id = resolved_dept_id
        if resolved_lab_id != loc.laboratory_id:
            changes["laboratory_id"] = {
                "from": str(loc.laboratory_id) if loc.laboratory_id else None,
                "to": str(resolved_lab_id) if resolved_lab_id else None,
            }
            loc.laboratory_id = resolved_lab_id

        if code is not None:
            clean_code = _normalize_upper_code(
                code, max_len=32, field_label="Location code"
            )
            if clean_code != loc.code:
                if (
                    InventoryLocation.objects.for_tenant(validated_tenant)
                    .filter(campus_id=loc.campus_id, code=clean_code)
                    .exclude(id=loc.id)
                    .exists()
                ):
                    raise DuplicateResourceError(
                        f"Inventory location code '{clean_code}' already exists on "
                        "this campus."
                    )
                changes["code"] = {"from": loc.code, "to": clean_code}
                loc.code = clean_code

        if name is not None:
            clean_name = _normalize_text(name, max_len=140, field_label="Location name")
            if clean_name != loc.name:
                changes["name"] = {"from": loc.name, "to": clean_name}
                loc.name = clean_name

        if is_active is not None and bool(is_active) != loc.is_active:
            changes["is_active"] = {"from": loc.is_active, "to": bool(is_active)}
            loc.is_active = bool(is_active)

        loc.full_clean()
        try:
            loc.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "Inventory location code conflicts on this campus."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.inventory_location_updated",
            resource_type="inventory_location",
            resource_id=loc.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return cast(InventoryLocation, loc)


def delete_inventory_location(
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> None:
    """Delete an unused inventory location with no stock history."""
    validated_tenant = require_matching_tenant(tenant_id)
    with transaction.atomic():
        loc = (
            InventoryLocation.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=location_id)
            .first()
        )
        if loc is None:
            raise ResourceNotFoundDomainError("Inventory location was not found.")
        _assert_location_in_scope(
            loc, scope, action_label="Deleting inventory location"
        )
        if _location_has_stock_history(tenant_id=validated_tenant, location_id=loc.id):
            raise InvalidStateTransitionError(
                "Location has stock history; deactivate it instead of deleting."
            )
        snapshot = {"code": loc.code, "name": loc.name}
        try:
            with transaction.atomic():
                loc.delete()
        except IntegrityError as exc:
            raise InvalidStateTransitionError(
                "Location has stock history or adjustments; "
                "deactivate it instead of deleting."
            ) from exc
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.inventory_location_deleted",
            resource_type="inventory_location",
            resource_id=location_id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=snapshot,
            ip_address=ip_address,
            user_agent=user_agent,
        )


# ---------------------------------------------------------------------------
# Centralized Atomic Stock Ledger & Low-Stock Alerts
# ---------------------------------------------------------------------------


def record_stock_movement(
    *,
    tenant_id: uuid.UUID,
    consumable_id: uuid.UUID,
    location_id: uuid.UUID,
    transaction_type: str,
    delta_quantity: Decimal | str | int,
    research_project_id: uuid.UUID | None = None,
    purchase_record_id: uuid.UUID | None = None,
    reference_note: str = "",
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    allow_adjustment_types: bool = False,
    caller_permissions: Iterable[str] | None = None,
) -> StockMovementResult:
    """Atomically lock balance, validate non-negative stock, append ledger & alert."""
    validated_tenant = require_matching_tenant(tenant_id)
    tx_type = (transaction_type or "").strip().upper()
    if tx_type in {StockTransactionType.TRANSFER_IN, StockTransactionType.TRANSFER_OUT}:
        raise ValidationDomainError(
            "Inter-location stock transfers are deferred to P1."
        )
    allowed_types: Iterable[str] = (
        (_PUBLIC_MOVEMENT_TYPES | _ADJUSTMENT_MOVEMENT_TYPES)
        if allow_adjustment_types
        else _PUBLIC_MOVEMENT_TYPES
    )
    if tx_type not in allowed_types:
        if tx_type in _ADJUSTMENT_MOVEMENT_TYPES:
            raise ValidationDomainError(
                "Adjustment movements require an approval-gated stock "
                "adjustment decision."
            )
        raise ValidationDomainError(
            f"Unsupported stock transaction type '{transaction_type}'."
        )

    delta = parse_stock_decimal(
        delta_quantity, field_name="delta_quantity", allow_zero=False
    )
    if tx_type in _POSITIVE_MOVEMENT_TYPES and delta <= _ZERO_QTY:
        raise ValidationDomainError(
            f"Transaction type '{tx_type}' requires a positive delta_quantity."
        )
    if tx_type in _NEGATIVE_MOVEMENT_TYPES and delta >= _ZERO_QTY:
        raise ValidationDomainError(
            f"Transaction type '{tx_type}' requires a negative delta_quantity."
        )

    if research_project_id is not None and tx_type != StockTransactionType.ISSUE:
        raise ValidationDomainError(
            "research_project_id attribution is only supported on ISSUE transactions."
        )

    if purchase_record_id is not None:
        if tx_type != StockTransactionType.RECEIPT:
            raise ValidationDomainError(
                "purchase_record_id linkage is only supported on RECEIPT transactions."
            )
        if caller_permissions is None or "labops.suppliers.manage" not in set(
            caller_permissions
        ):
            raise PermissionDeniedDomainError(
                "Linking a purchase record to a stock receipt requires "
                "labops.suppliers.manage permission."
            )

    clean_note = (reference_note or "").strip()[:255]

    with transaction.atomic():
        # Deterministic lock ordering prevents cross-table deadlocks:
        # ResearchProject (opt) -> Consumable -> PurchaseRecord (opt) ->
        # InventoryLocation -> InventoryBalance.
        if research_project_id is not None:
            require_linkable_research_project(
                tenant_id=validated_tenant,
                project_id=research_project_id,
                scope=scope,
            )

        consumable = (
            Consumable.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=consumable_id)
            .first()
        )
        if consumable is None:
            raise ResourceNotFoundDomainError("Referenced consumable was not found.")
        if not consumable.is_active:
            raise InvalidStateTransitionError(
                f"Consumable '{consumable.sku}' is inactive."
            )

        if purchase_record_id is not None:
            purchase = (
                PurchaseRecord.objects.for_tenant(validated_tenant)
                .select_for_update()
                .filter(id=purchase_record_id)
                .first()
            )
            if purchase is None:
                raise ResourceNotFoundDomainError(
                    "Referenced purchase record was not found."
                )
            if scope is not None and not purchase_allowed_in_scope(
                tenant_id=validated_tenant,
                purchase=purchase,
                scope=scope,
            ):
                raise PermissionDeniedDomainError(
                    "Linking this purchase record lies outside your "
                    "institutional scope."
                )
            if purchase.consumable_id != consumable.id:
                raise ValidationDomainError(
                    "Purchase record does not reference this consumable."
                )
            already_received = Decimal(
                StockTransaction.objects.for_tenant(validated_tenant)
                .filter(
                    purchase_record_id=purchase.id,
                    transaction_type=StockTransactionType.RECEIPT,
                )
                .aggregate(total=Coalesce(Sum("delta_quantity"), Decimal("0.000")))[
                    "total"
                ]
                or Decimal("0.000")
            ).quantize(Decimal("0.001"))
            purchased_qty = Decimal(purchase.quantity).quantize(Decimal("0.001"))
            remaining_qty = (purchased_qty - already_received).quantize(
                Decimal("0.001")
            )
            if remaining_qty <= Decimal("0.000"):
                raise DuplicateResourceError(
                    "Purchase record quantity has already been fully received "
                    "into stock."
                )
            if delta > remaining_qty:
                raise ValidationDomainError(
                    f"Receipt quantity ({delta:.3f}) exceeds remaining unreceived "
                    f"purchase quantity ({remaining_qty:.3f})."
                )

        location = (
            InventoryLocation.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=location_id)
            .first()
        )
        if location is None:
            raise ResourceNotFoundDomainError(
                "Referenced inventory location was not found."
            )
        _assert_location_in_scope(
            location, scope, action_label="Recording stock movements"
        )
        if not location.is_active:
            raise InvalidStateTransitionError(
                f"Inventory location '{location.code}' is inactive."
            )

        balance = _lock_or_create_inventory_balance(
            tenant_id=validated_tenant,
            consumable_id=consumable.id,
            location_id=location.id,
        )
        current_qty = Decimal(balance.current_quantity).quantize(_QUANTUM_3DP)
        new_qty = (current_qty + delta).quantize(_QUANTUM_3DP)
        if new_qty < _ZERO_QTY:
            raise InsufficientStockError(
                f"Insufficient stock for '{consumable.sku}' at location "
                f"'{location.code}': available {current_qty:.3f}, "
                f"requested {abs(delta):.3f}.",
                details={
                    "consumable_id": str(consumable.id),
                    "location_id": str(location.id),
                    "available_quantity": f"{current_qty:.3f}",
                    "requested_delta": f"{delta:.3f}",
                },
            )

        balance.current_quantity = new_qty
        balance.save(update_fields=["current_quantity", "updated_at"])

        try:
            with transaction.atomic():
                tx = cast(
                    StockTransaction,
                    StockTransaction.objects.create(
                        tenant_id=validated_tenant,
                        consumable_id=consumable.id,
                        location_id=location.id,
                        transaction_type=tx_type,
                        delta_quantity=delta,
                        balance_after=new_qty,
                        research_project_id=research_project_id,
                        purchase_record_id=purchase_record_id,
                        performed_by_membership_id=actor_membership_id,
                        reference_note=clean_note,
                    ),
                )
        except IntegrityError as exc:
            if purchase_record_id is not None:
                raise DuplicateResourceError(
                    "A stock receipt has already been recorded for this "
                    "purchase record."
                ) from exc
            raise

        total_after = _compute_active_total_stock(
            tenant_id=validated_tenant, consumable_id=consumable.id
        )

        low_stock_event: OutboxEvent | None = None
        if delta < _ZERO_QTY and total_after <= consumable.minimum_threshold:
            recipients = _resolve_low_stock_recipients(
                tenant_id=validated_tenant,
                location=location,
                consumable_id=consumable.id,
            )
            date_bucket = timezone.localdate().isoformat()
            low_stock_key = _resolve_low_stock_idempotency_key(
                tenant_id=validated_tenant,
                consumable=consumable,
                delta=delta,
                total_after=total_after,
                date_bucket=date_bucket,
            )
            low_stock_event = OutboxService.publish(
                event_type="labops.inventory.low_stock",
                aggregate_type="consumable",
                aggregate_id=consumable.id,
                tenant_id=validated_tenant,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                idempotency_key=low_stock_key,
                data={
                    "consumable_id": str(consumable.id),
                    "consumable_name": consumable.name,
                    "sku": consumable.sku,
                    "unit_of_measure": consumable.unit_of_measure,
                    "current_qty": f"{total_after:.3f}",
                    "min_threshold": f"{consumable.minimum_threshold:.3f}",
                    "location_id": str(location.id),
                    "location_code": location.code,
                    "transaction_id": str(tx.id),
                    "recipient_membership_ids": [str(mid) for mid in recipients],
                    "action_url": f"/labops/inventory?consumable_id={consumable.id}",
                },
            )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.stock_transaction.recorded",
            resource_type="stock_transaction",
            resource_id=tx.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "consumable_id": str(consumable.id),
                "location_id": str(location.id),
                "transaction_type": tx.transaction_type,
                "delta_quantity": f"{tx.delta_quantity:.3f}",
                "balance_after": f"{tx.balance_after:.3f}",
                "total_active_stock": f"{total_after:.3f}",
                "research_project_id": (
                    str(research_project_id) if research_project_id else None
                ),
                "purchase_record_id": (
                    str(purchase_record_id) if purchase_record_id else None
                ),
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return StockMovementResult(
            transaction=tx,
            balance=balance,
            consumable=consumable,
            location=location,
            total_active_stock=total_after,
            low_stock_event=low_stock_event,
        )


# ---------------------------------------------------------------------------
# Approval-Gated Stock Adjustments (PENDING -> APPROVED / REJECTED)
# ---------------------------------------------------------------------------


def request_stock_adjustment(
    *,
    tenant_id: uuid.UUID,
    consumable_id: uuid.UUID,
    location_id: uuid.UUID,
    adjustment_quantity: Decimal | str | int,
    reason_code: str = "AUDIT_VARIANCE",
    justification: str,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
) -> StockAdjustment:
    """Create a PENDING variance adjustment request requiring manager approval."""
    validated_tenant = require_matching_tenant(tenant_id)
    delta = parse_stock_decimal(
        adjustment_quantity, field_name="adjustment_quantity", allow_zero=False
    )
    clean_reason = _normalize_upper_code(
        reason_code or "AUDIT_VARIANCE", max_len=32, field_label="Reason code"
    )
    clean_justification = (justification or "").strip()
    if not clean_justification:
        raise ValidationDomainError(
            "Adjustment justification is mandatory and cannot be blank."
        )

    with transaction.atomic():
        # Match record_stock_movement lock order: Consumable -> InventoryLocation.
        consumable = (
            Consumable.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=consumable_id)
            .first()
        )
        if consumable is None:
            raise ResourceNotFoundDomainError("Referenced consumable was not found.")
        if not consumable.is_active:
            raise InvalidStateTransitionError(
                f"Consumable '{consumable.sku}' is inactive."
            )

        location = (
            InventoryLocation.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=location_id)
            .first()
        )
        if location is None:
            raise ResourceNotFoundDomainError(
                "Referenced inventory location was not found."
            )
        _assert_location_in_scope(
            location, scope, action_label="Requesting stock adjustments"
        )
        if not location.is_active:
            raise InvalidStateTransitionError(
                f"Inventory location '{location.code}' is inactive."
            )

        adjustment = cast(
            StockAdjustment,
            StockAdjustment.objects.create(
                tenant_id=validated_tenant,
                consumable_id=consumable.id,
                location_id=location.id,
                adjustment_quantity=delta,
                reason_code=clean_reason,
                justification=clean_justification,
                status=StockAdjustmentStatus.PENDING,
                requested_by_membership_id=actor_membership_id,
            ),
        )
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.stock_adjustment.requested",
            resource_type="stock_adjustment",
            resource_id=adjustment.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "consumable_id": str(consumable.id),
                "location_id": str(location.id),
                "adjustment_quantity": f"{delta:.3f}",
                "reason_code": clean_reason,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return adjustment


def decide_stock_adjustment(
    *,
    tenant_id: uuid.UUID,
    adjustment_id: uuid.UUID,
    decision: str,
    review_note: str = "",
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
) -> StockAdjustmentDecisionResult:
    """Lock adjustment row, enforce GOV-038 maker-checker, & atomically post ledger.

    GOV-038 Policy: A requester (`requested_by_membership_id`) cannot approve or
    reject their own `PENDING` stock adjustment. Decisions require a distinct
    eligible active membership (`MembershipStatus.ACTIVE`, `UserStatus.ACTIVE`)
    holding `labops.inventory.adjust` with valid tenant and location scope.
    """
    validated_tenant = require_matching_tenant(tenant_id)
    if actor_membership_id is None:
        raise PermissionDeniedDomainError(
            "Active institutional membership is required to decide stock adjustments."
        )
    clean_decision = (decision or "").strip().upper()
    if clean_decision not in {
        StockAdjustmentStatus.APPROVED,
        StockAdjustmentStatus.REJECTED,
    }:
        raise ValidationDomainError(
            "Adjustment decision must be either 'APPROVED' or 'REJECTED'."
        )

    clean_review = (review_note or "").strip()

    with transaction.atomic():
        approver_membership = (
            Membership.objects.select_related("user")
            .filter(tenant_id=validated_tenant, id=actor_membership_id)
            .first()
        )
        if (
            approver_membership is None
            or approver_membership.status != MembershipStatus.ACTIVE
            or approver_membership.user.status != UserStatus.ACTIVE
        ):
            raise PermissionDeniedDomainError(
                "Only active institutional members can decide stock adjustments."
            )
        if approver_membership.user_id != actor_user_id:
            raise PermissionDeniedDomainError(
                "Approver identity does not match the active membership."
            )
        evaluated_rbac = evaluate_membership_rbac(approver_membership)
        if "labops.inventory.adjust" not in evaluated_rbac.permissions:
            raise PermissionDeniedDomainError(
                "Deciding stock adjustments requires the "
                "labops.inventory.adjust permission."
            )
        if scope is not None and scope.membership.id != approver_membership.id:
            raise PermissionDeniedDomainError(
                "Caller scope does not match the deciding membership."
            )
        effective_scope = scope or ScopeResolver(approver_membership)

        adjustment = (
            StockAdjustment.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=adjustment_id)
            .first()
        )
        if adjustment is None:
            raise ResourceNotFoundDomainError("Stock adjustment request was not found.")

        location = (
            InventoryLocation.objects.for_tenant(validated_tenant)
            .filter(id=adjustment.location_id)
            .first()
        )
        if location is None:
            raise ResourceNotFoundDomainError(
                "Referenced inventory location was not found."
            )
        _assert_location_in_scope(
            location, effective_scope, action_label="Deciding stock adjustments"
        )

        if actor_membership_id == adjustment.requested_by_membership_id:
            raise PermissionDeniedDomainError(
                "Maker-checker policy forbids deciding your own stock adjustment "
                "request."
            )

        if adjustment.status != StockAdjustmentStatus.PENDING:
            raise InvalidStateTransitionError(
                f"Stock adjustment is already '{adjustment.status}' and cannot be "
                "decided again."
            )

        now = timezone.now()
        movement: StockMovementResult | None = None

        if clean_decision == StockAdjustmentStatus.APPROVED:
            tx_type = (
                StockTransactionType.ADJUSTMENT_IN
                if adjustment.adjustment_quantity > _ZERO_QTY
                else StockTransactionType.ADJUSTMENT_OUT
            )
            note_parts = [f"{adjustment.reason_code}: {adjustment.justification}"]
            if clean_review:
                note_parts.append(f"Note: {clean_review}")
            movement = record_stock_movement(
                tenant_id=validated_tenant,
                consumable_id=adjustment.consumable_id,
                location_id=adjustment.location_id,
                transaction_type=tx_type,
                delta_quantity=adjustment.adjustment_quantity,
                reference_note=" | ".join(note_parts)[:255],
                scope=effective_scope,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                ip_address=ip_address,
                user_agent=user_agent,
                allow_adjustment_types=True,
            )
            adjustment.status = StockAdjustmentStatus.APPROVED
            adjustment.approved_by_membership_id = actor_membership_id
            adjustment.stock_transaction_id = movement.transaction.id
            adjustment.decided_at = now
            adjustment.save(
                update_fields=[
                    "status",
                    "approved_by_membership_id",
                    "stock_transaction_id",
                    "decided_at",
                ]
            )
            audit_action = "labops.stock_adjustment.approved"
        else:
            adjustment.status = StockAdjustmentStatus.REJECTED
            adjustment.approved_by_membership_id = actor_membership_id
            adjustment.decided_at = now
            adjustment.save(
                update_fields=[
                    "status",
                    "approved_by_membership_id",
                    "decided_at",
                ]
            )
            audit_action = "labops.stock_adjustment.rejected"

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=audit_action,
            resource_type="stock_adjustment",
            resource_id=adjustment.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "decision": adjustment.status,
                "consumable_id": str(adjustment.consumable_id),
                "location_id": str(adjustment.location_id),
                "adjustment_quantity": f"{adjustment.adjustment_quantity:.3f}",
                "requested_by_membership_id": str(
                    adjustment.requested_by_membership_id
                ),
                "approved_by_membership_id": str(actor_membership_id),
                "stock_transaction_id": (
                    str(adjustment.stock_transaction_id)
                    if adjustment.stock_transaction_id
                    else None
                ),
                "review_note": clean_review,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return StockAdjustmentDecisionResult(
            adjustment=cast(StockAdjustment, adjustment),
            movement=movement,
        )
