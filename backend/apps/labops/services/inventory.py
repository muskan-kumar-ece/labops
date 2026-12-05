"""Atomic inventory ledger, approval-gated adjustments and procurement services.

M4.5 services are tenant-context-only. Balances are mutable projections; the
stock transaction ledger is append-only and is the source of movement history.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Final

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.exceptions import (
    InsufficientStockError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import active_tenant_id, coerce_uuid
from apps.labops.enums import StockAdjustmentStatus, StockTransactionType
from apps.labops.exceptions import InvalidStateTransitionError
from apps.labops.models import (
    Consumable,
    InventoryBalance,
    InventoryLocation,
    PurchaseRecord,
    StockAdjustment,
    StockTransaction,
    Supplier,
)
from apps.outbox.services import OutboxService
from apps.researchops.selectors import require_linkable_research_project

POSITIVE_TYPES: Final[frozenset[str]] = frozenset(
    {
        StockTransactionType.OPENING,
        StockTransactionType.RECEIPT,
        StockTransactionType.RETURN,
        StockTransactionType.ADJUSTMENT_IN,
        StockTransactionType.TRANSFER_IN,
    }
)
NEGATIVE_TYPES: Final[frozenset[str]] = frozenset(
    {
        StockTransactionType.ISSUE,
        StockTransactionType.ADJUSTMENT_OUT,
        StockTransactionType.TRANSFER_OUT,
    }
)


@dataclass(frozen=True, slots=True)
class StockMutationResult:
    """Ledger entry and resulting row-locked balance."""

    transaction: StockTransaction
    balance: InventoryBalance
    low_stock: bool


def _tenant(tenant_id: uuid.UUID | str) -> uuid.UUID:
    validated = coerce_uuid(tenant_id)
    if active_tenant_id() != validated:
        from apps.core.tenancy import TenantContextMissingError

        raise TenantContextMissingError(
            "Inventory services require a matching active tenant_context()."
        )
    return validated


def _quantity(value: Decimal | str | int) -> Decimal:
    try:
        raw = Decimal(str(value))
        amount = raw.quantize(Decimal("0.001"))
    except (InvalidOperation, ValueError) as exc:
        raise ValidationDomainError("Quantity must be a valid decimal.") from exc
    if not raw.is_finite() or raw != amount:
        raise ValidationDomainError("Quantity supports at most three decimal places.")
    if not amount.is_finite() or amount == Decimal("0.000"):
        raise ValidationDomainError("Quantity must be finite and non-zero.")
    if abs(amount) > Decimal("99999999999.999"):
        raise ValidationDomainError("Quantity exceeds the supported maximum.")
    return amount


def _get_item_location(
    *, tenant_id: uuid.UUID, consumable_id: uuid.UUID, location_id: uuid.UUID
) -> tuple[Consumable, InventoryLocation]:
    item = (
        Consumable.objects.for_tenant(tenant_id)
        .filter(id=consumable_id, is_active=True)
        .first()
    )
    location = (
        InventoryLocation.objects.for_tenant(tenant_id)
        .filter(id=location_id, is_active=True)
        .first()
    )
    if item is None:
        raise ResourceNotFoundDomainError("Active consumable was not found.")
    if location is None:
        raise ResourceNotFoundDomainError("Active inventory location was not found.")
    return item, location


def record_stock_transaction(
    *,
    tenant_id: uuid.UUID | str,
    consumable_id: uuid.UUID | str,
    location_id: uuid.UUID | str,
    transaction_type: str,
    delta_quantity: Decimal | str | int,
    performed_by_membership_id: uuid.UUID | str,
    research_project_id: uuid.UUID | str | None = None,
    purchase_record_id: uuid.UUID | str | None = None,
    reference_note: str = "",
    actor_user_id: uuid.UUID | str | None = None,
) -> StockMutationResult:
    """Post one signed stock movement under a PostgreSQL row lock.

    Negative quantities are required for ISSUE/ADJUSTMENT_OUT; positive
    quantities are required for OPENING/RECEIPT/RETURN/ADJUSTMENT_IN.
    """
    tenant = _tenant(tenant_id)
    item_id, location = coerce_uuid(consumable_id), coerce_uuid(location_id)
    item, _ = _get_item_location(
        tenant_id=tenant, consumable_id=item_id, location_id=location
    )
    if transaction_type not in StockTransactionType.values:
        raise ValidationDomainError("Unsupported stock transaction type.")
    delta = _quantity(delta_quantity)
    if transaction_type in POSITIVE_TYPES and delta <= 0:
        raise ValidationDomainError("This movement type requires a positive quantity.")
    if transaction_type in NEGATIVE_TYPES and delta >= 0:
        raise ValidationDomainError("This movement type requires a negative quantity.")
    if research_project_id is not None:
        require_linkable_research_project(
            tenant_id=tenant, project_id=research_project_id
        )
    purchase_id = coerce_uuid(purchase_record_id) if purchase_record_id else None
    if (
        purchase_id
        and not PurchaseRecord.objects.for_tenant(tenant)
        .filter(id=purchase_id)
        .exists()
    ):
        raise ResourceNotFoundDomainError("Purchase record was not found.")

    with transaction.atomic():
        # get_or_create is protected by the unique tenant/item/location key;
        # the subsequent SELECT FOR UPDATE serializes all mutations.
        try:
            InventoryBalance.objects.get_or_create(
                tenant_id=tenant,
                consumable_id=item_id,
                location_id=location,
                defaults={"current_quantity": Decimal("0.000")},
            )
        except IntegrityError:
            # A concurrent first movement may win the unique-key insert.
            pass
        balance = (
            InventoryBalance.objects.for_tenant(tenant)
            .select_for_update()
            .get(consumable_id=item_id, location_id=location)
        )
        before = balance.current_quantity
        after = before + delta
        if after < Decimal("0.000"):
            raise InsufficientStockError(
                f"Insufficient stock: available {before}, requested {abs(delta)}."
            )
        balance.current_quantity = after
        balance.save(update_fields=["current_quantity", "updated_at"])
        entry = StockTransaction.objects.create(
            tenant_id=tenant,
            consumable_id=item_id,
            location_id=location,
            transaction_type=transaction_type,
            delta_quantity=delta,
            balance_after=after,
            research_project_id=coerce_uuid(research_project_id)
            if research_project_id
            else None,
            purchase_record_id=purchase_id,
            performed_by_membership_id=coerce_uuid(performed_by_membership_id),
            reference_note=(reference_note or "").strip()[:255],
        )
        low_stock = after <= item.minimum_threshold
        crossed_threshold = before > item.minimum_threshold and low_stock
        if crossed_threshold:
            OutboxService.publish(
                event_type="labops.inventory.low_stock",
                aggregate_type="consumable",
                aggregate_id=item.id,
                tenant_id=tenant,
                actor_user_id=actor_user_id,
                actor_membership_id=performed_by_membership_id,
                idempotency_key=f"inventory-low-stock:{entry.id}",
                data={
                    "consumable_id": str(item.id),
                    "sku": item.sku,
                    "name": item.name,
                    "location_id": str(location),
                    "balance": str(after),
                    "minimum_threshold": str(item.minimum_threshold),
                    "stock_transaction_id": str(entry.id),
                },
            )
        return StockMutationResult(entry, balance, low_stock)


def request_stock_adjustment(
    *,
    tenant_id: uuid.UUID | str,
    consumable_id: uuid.UUID | str,
    location_id: uuid.UUID | str,
    adjustment_quantity: Decimal | str | int,
    reason_code: str,
    justification: str,
    requested_by_membership_id: uuid.UUID | str,
) -> StockAdjustment:
    """Create a pending physical-count variance request without changing stock."""
    tenant = _tenant(tenant_id)
    item_id, location_id_value = coerce_uuid(consumable_id), coerce_uuid(location_id)
    _get_item_location(
        tenant_id=tenant, consumable_id=item_id, location_id=location_id_value
    )
    quantity = _quantity(adjustment_quantity)
    reason = (reason_code or "").strip().upper()
    explanation = (justification or "").strip()
    if not reason or len(reason) > 32 or not explanation:
        raise ValidationDomainError("Reason code and justification are required.")
    return StockAdjustment.objects.create(
        tenant_id=tenant,
        consumable_id=item_id,
        location_id=location_id_value,
        adjustment_quantity=quantity,
        reason_code=reason,
        justification=explanation,
        status=StockAdjustmentStatus.PENDING,
        requested_by_membership_id=coerce_uuid(requested_by_membership_id),
    )


def decide_stock_adjustment(
    *,
    tenant_id: uuid.UUID | str,
    adjustment_id: uuid.UUID | str,
    decision: str,
    decided_by_membership_id: uuid.UUID | str,
    actor_user_id: uuid.UUID | str | None = None,
) -> StockAdjustment:
    """Approve/reject once; approval posts the corresponding ledger movement."""
    tenant = _tenant(tenant_id)
    if decision not in {StockAdjustmentStatus.APPROVED, StockAdjustmentStatus.REJECTED}:
        raise ValidationDomainError("Decision must be APPROVED or REJECTED.")
    with transaction.atomic():
        adjustment = (
            StockAdjustment.objects.for_tenant(tenant)
            .select_for_update()
            .filter(id=coerce_uuid(adjustment_id))
            .first()
        )
        if adjustment is None:
            raise ResourceNotFoundDomainError("Stock adjustment was not found.")
        if adjustment.status != StockAdjustmentStatus.PENDING:
            raise InvalidStateTransitionError(
                "This stock adjustment was already decided."
            )
        adjustment.status = decision
        adjustment.approved_by_membership_id = coerce_uuid(decided_by_membership_id)
        adjustment.decided_at = timezone.now()
        if decision == StockAdjustmentStatus.APPROVED:
            movement_type = (
                StockTransactionType.ADJUSTMENT_IN
                if adjustment.adjustment_quantity > 0
                else StockTransactionType.ADJUSTMENT_OUT
            )
            result = record_stock_transaction(
                tenant_id=tenant,
                consumable_id=adjustment.consumable_id,
                location_id=adjustment.location_id,
                transaction_type=movement_type,
                delta_quantity=adjustment.adjustment_quantity,
                performed_by_membership_id=decided_by_membership_id,
                reference_note=f"Approved stock adjustment {adjustment.id}",
                actor_user_id=actor_user_id,
            )
            adjustment.stock_transaction_id = result.transaction.id
        adjustment.save(
            update_fields=[
                "status",
                "approved_by_membership_id",
                "decided_at",
                "stock_transaction_id",
            ]
        )
        return adjustment


def create_supplier(
    *,
    tenant_id: uuid.UUID | str,
    name: str,
    gstin: str = "",
    contact_name: str = "",
    email: str = "",
    phone: str = "",
    address: str = "",
) -> Supplier:
    """Create a tenant-owned supplier record."""
    tenant = _tenant(tenant_id)
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValidationDomainError("Supplier name is required.")
    clean_gstin = (gstin or "").strip().upper() or None
    if clean_gstin and (
        len(clean_gstin) != 15
        or not clean_gstin[:2].isdigit()
        or not clean_gstin[2:12].isalnum()
    ):
        raise ValidationDomainError("GSTIN format is invalid.")
    return Supplier.objects.create(
        tenant_id=tenant,
        name=clean_name[:180],
        gstin=clean_gstin,
        contact_name=(contact_name or "").strip()[:120],
        email=(email or "").strip().lower()[:254],
        phone=(phone or "").strip()[:24],
        address=(address or "").strip(),
    )


def create_purchase_record(
    *,
    tenant_id: uuid.UUID | str,
    supplier_id: uuid.UUID | str,
    purchase_date,
    quantity: Decimal | str | int,
    total_cost_paise: int,
    recorded_by_membership_id: uuid.UUID | str,
    consumable_id: uuid.UUID | str | None = None,
    asset_id: uuid.UUID | str | None = None,
    invoice_reference: str = "",
    invoice_file_id: uuid.UUID | str | None = None,
    location_id: uuid.UUID | str | None = None,
    actor_user_id: uuid.UUID | str | None = None,
) -> PurchaseRecord:
    """Record a purchase; consumable receipts and procurement record commit atomically."""
    tenant = _tenant(tenant_id)
    supplier = (
        Supplier.objects.for_tenant(tenant)
        .filter(id=coerce_uuid(supplier_id), is_active=True)
        .first()
    )
    if supplier is None:
        raise ResourceNotFoundDomainError("Active supplier was not found.")
    if (consumable_id is None) == (asset_id is None):
        raise ValidationDomainError(
            "Exactly one of consumable_id or asset_id is required."
        )
    qty = _quantity(quantity)
    if qty <= 0 or int(total_cost_paise) < 0:
        raise ValidationDomainError("Purchase quantity and total cost are invalid.")
    if consumable_id is not None:
        item_id = coerce_uuid(consumable_id)
        if not Consumable.objects.for_tenant(tenant).filter(id=item_id).exists():
            raise ResourceNotFoundDomainError("Consumable was not found.")
    else:
        item_id = None
    with transaction.atomic():
        purchase = PurchaseRecord.objects.create(
            tenant_id=tenant,
            supplier_id=supplier.id,
            consumable_id=item_id,
            asset_id=coerce_uuid(asset_id) if asset_id else None,
            invoice_reference=(invoice_reference or "").strip()[:100],
            purchase_date=purchase_date,
            quantity=qty,
            total_cost_paise=int(total_cost_paise),
            invoice_file_id=coerce_uuid(invoice_file_id) if invoice_file_id else None,
            recorded_by_membership_id=coerce_uuid(recorded_by_membership_id),
        )
        if item_id is not None:
            if location_id is None:
                raise ValidationDomainError(
                    "location_id is required for consumable purchases."
                )
            record_stock_transaction(
                tenant_id=tenant,
                consumable_id=item_id,
                location_id=location_id,
                transaction_type=StockTransactionType.RECEIPT,
                delta_quantity=qty,
                performed_by_membership_id=recorded_by_membership_id,
                purchase_record_id=purchase.id,
                reference_note=f"Purchase {purchase.invoice_reference or purchase.id}",
                actor_user_id=actor_user_id,
            )
        return purchase
