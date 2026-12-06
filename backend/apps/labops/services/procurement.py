"""Transactional supplier vendor CRUD and procurement purchase record services."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import cast

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction

from apps.audit.services import AuditService
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.labops.concurrency import require_matching_tenant
from apps.labops.enums import StockTransactionType
from apps.labops.exceptions import DuplicateResourceError, InvalidStateTransitionError
from apps.labops.models import Asset, Consumable, PurchaseRecord, Supplier
from apps.labops.services.documents import (
    PURCHASE_INVOICE_ALLOWED_EXTENSIONS,
    purchase_allowed_in_scope,
    validate_labops_file_for_linking,
)
from apps.labops.services.inventory import (
    StockMovementResult,
    parse_stock_decimal,
    record_stock_movement,
)
from apps.organizations.models import ScopeLevel
from apps.permissions.evaluator import ScopeResolver

_ALLOWED_PROCUREMENT_SCOPES: frozenset[str] = frozenset(
    {
        ScopeLevel.TENANT,
        ScopeLevel.CAMPUS,
        ScopeLevel.DEPARTMENT,
    }
)
_ZERO_QTY = Decimal("0.000")


@dataclass(frozen=True, slots=True)
class PurchaseCreateResult:
    """PurchaseRecord persistence result plus optional atomic RECEIPT movement."""

    purchase: PurchaseRecord
    stock_movement: StockMovementResult | None = None


def _assert_procurement_scope(
    scope: ScopeResolver | None, *, action_label: str
) -> None:
    if scope is not None and scope.scope_level not in _ALLOWED_PROCUREMENT_SCOPES:
        raise PermissionDeniedDomainError(
            f"{action_label} requires department, campus, or tenant scope."
        )


def _validate_supplier_email(raw: str) -> str:
    clean = (raw or "").strip()
    if not clean:
        return ""
    if len(clean) > 254:
        raise ValidationDomainError("Supplier email cannot exceed 254 characters.")
    try:
        validate_email(clean)
    except DjangoValidationError as exc:
        raise ValidationDomainError("Invalid supplier contact email address.") from exc
    return clean


def normalize_supplier_name(raw_name: str) -> str:
    """Trim and collapse internal whitespace for case-insensitive vendor matching."""
    clean = " ".join((raw_name or "").split())
    if not clean or len(clean) > 180:
        raise ValidationDomainError("Supplier name must be 1-180 characters.")
    return clean


def _normalize_gstin(raw: str | None) -> str | None:
    if raw is None:
        return None
    clean = raw.strip().upper()
    if not clean:
        return None
    if len(clean) > 15 or not clean.isalnum():
        raise ValidationDomainError(
            "GSTIN must be up to 15 uppercase alphanumeric characters."
        )
    return clean


# ---------------------------------------------------------------------------
# Suppliers CRUD
# ---------------------------------------------------------------------------


def create_supplier(
    *,
    tenant_id: uuid.UUID,
    name: str,
    gstin: str | None = None,
    contact_name: str = "",
    email: str = "",
    phone: str = "",
    address: str = "",
    is_active: bool = True,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Supplier:
    """Create a tenant-scoped supplier record while guarding duplicate names."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_procurement_scope(scope, action_label="Managing suppliers")
    clean_name = normalize_supplier_name(name)
    clean_gstin = _normalize_gstin(gstin)
    clean_email = _validate_supplier_email(email)

    with transaction.atomic():
        if (
            Supplier.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(name__iexact=clean_name)
            .exists()
        ):
            raise DuplicateResourceError(f"Supplier '{clean_name}' already exists.")
        try:
            supplier = cast(
                Supplier,
                Supplier.objects.create(
                    tenant_id=validated_tenant,
                    name=clean_name,
                    gstin=clean_gstin,
                    contact_name=(contact_name or "").strip()[:120],
                    email=clean_email,
                    phone=(phone or "").strip()[:24],
                    address=(address or "").strip(),
                    is_active=bool(is_active),
                ),
            )
        except IntegrityError as exc:
            raise DuplicateResourceError(
                f"Supplier '{clean_name}' already exists."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.supplier_created",
            resource_type="supplier",
            resource_id=supplier.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"name": supplier.name, "is_active": supplier.is_active},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return supplier


def update_supplier(
    *,
    tenant_id: uuid.UUID,
    supplier_id: uuid.UUID,
    name: str | None = None,
    gstin: str | None = None,
    clear_gstin: bool = False,
    contact_name: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    address: str | None = None,
    is_active: bool | None = None,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Supplier:
    """Update supplier vendor metadata or toggle active status."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_procurement_scope(scope, action_label="Updating suppliers")

    with transaction.atomic():
        supplier = (
            Supplier.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=supplier_id)
            .first()
        )
        if supplier is None:
            raise ResourceNotFoundDomainError("Supplier was not found.")

        changes: dict[str, object] = {}
        if name is not None:
            clean_name = normalize_supplier_name(name)
            if (
                clean_name.lower() != supplier.name.lower()
                and Supplier.objects.for_tenant(validated_tenant)
                .filter(name__iexact=clean_name)
                .exclude(id=supplier.id)
                .exists()
            ):
                raise DuplicateResourceError(f"Supplier '{clean_name}' already exists.")
            if clean_name != supplier.name:
                changes["name"] = {"from": supplier.name, "to": clean_name}
                supplier.name = clean_name

        if clear_gstin:
            if supplier.gstin is not None:
                changes["gstin"] = {"from": supplier.gstin, "to": None}
                supplier.gstin = None
        elif gstin is not None:
            clean_gstin = _normalize_gstin(gstin)
            if clean_gstin != supplier.gstin:
                changes["gstin"] = {"from": supplier.gstin, "to": clean_gstin}
                supplier.gstin = clean_gstin

        if contact_name is not None:
            clean_contact = contact_name.strip()[:120]
            if clean_contact != supplier.contact_name:
                changes["contact_name"] = clean_contact
                supplier.contact_name = clean_contact

        if email is not None:
            clean_email = _validate_supplier_email(email)
            if clean_email != supplier.email:
                changes["email"] = clean_email
                supplier.email = clean_email

        if phone is not None:
            clean_phone = phone.strip()[:24]
            if clean_phone != supplier.phone:
                changes["phone"] = clean_phone
                supplier.phone = clean_phone

        if address is not None:
            clean_addr = address.strip()
            if clean_addr != supplier.address:
                changes["address"] = clean_addr
                supplier.address = clean_addr

        if is_active is not None and bool(is_active) != supplier.is_active:
            changes["is_active"] = {
                "from": supplier.is_active,
                "to": bool(is_active),
            }
            supplier.is_active = bool(is_active)

        supplier.full_clean()
        try:
            with transaction.atomic():
                supplier.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                f"Supplier '{supplier.name}' already exists."
            ) from exc
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.supplier_updated",
            resource_type="supplier",
            resource_id=supplier.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return cast(Supplier, supplier)


def delete_supplier(
    *,
    tenant_id: uuid.UUID,
    supplier_id: uuid.UUID,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> None:
    """Delete an unused supplier, blocking when assets or purchases reference it."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_procurement_scope(scope, action_label="Deleting suppliers")

    with transaction.atomic():
        supplier = (
            Supplier.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=supplier_id)
            .first()
        )
        if supplier is None:
            raise ResourceNotFoundDomainError("Supplier was not found.")

        in_use = (
            Asset.objects.for_tenant(validated_tenant)
            .filter(supplier_id=supplier.id)
            .exists()
            or PurchaseRecord.objects.for_tenant(validated_tenant)
            .filter(supplier_id=supplier.id)
            .exists()
        )
        if in_use:
            raise InvalidStateTransitionError(
                "Supplier is referenced by assets or purchase records; "
                "deactivate it instead of deleting."
            )

        snapshot = {"name": supplier.name, "gstin": supplier.gstin}
        try:
            with transaction.atomic():
                supplier.delete()
        except IntegrityError as exc:
            raise InvalidStateTransitionError(
                "Supplier is referenced by assets or purchase records; "
                "deactivate it instead of deleting."
            ) from exc
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.supplier_deleted",
            resource_type="supplier",
            resource_id=supplier_id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=snapshot,
            ip_address=ip_address,
            user_agent=user_agent,
        )


# ---------------------------------------------------------------------------
# Purchase Records & Atomic Consumable Receipt Linkage
# ---------------------------------------------------------------------------


def create_purchase_record(
    *,
    tenant_id: uuid.UUID,
    supplier_id: uuid.UUID,
    consumable_id: uuid.UUID | None = None,
    asset_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    invoice_reference: str = "",
    purchase_date: date,
    quantity: Decimal | str | int = Decimal("1.000"),
    total_cost_paise: int,
    invoice_file_id: uuid.UUID | None = None,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
) -> PurchaseCreateResult:
    """Record consumable or equipment purchase and optional atomic stock receipt."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_procurement_scope(scope, action_label="Recording purchases")

    if consumable_id is None and asset_id is None:
        raise ValidationDomainError(
            "Purchase record must reference either a consumable_id or an asset_id."
        )
    if consumable_id is not None and asset_id is not None:
        raise ValidationDomainError(
            "Purchase record cannot reference both consumable_id and asset_id."
        )
    if asset_id is not None and location_id is not None:
        raise ValidationDomainError(
            "location_id stock receipt is only applicable to consumable purchases."
        )

    parsed_qty = parse_stock_decimal(quantity, field_name="quantity", allow_zero=False)
    if parsed_qty <= _ZERO_QTY:
        raise ValidationDomainError("Purchase quantity must be strictly positive.")

    if isinstance(total_cost_paise, bool) or not isinstance(total_cost_paise, int):
        raise ValidationDomainError(
            "total_cost_paise must be a genuine non-negative integer."
        )
    cost_paise = total_cost_paise
    if cost_paise < 0:
        raise ValidationDomainError("total_cost_paise cannot be negative.")

    clean_ref = (invoice_reference or "").strip()[:100]

    with transaction.atomic():
        # Lock order: Consumable/Asset -> Supplier -> FileRecord -> PurchaseRecord.
        if consumable_id is not None:
            consumable = (
                Consumable.objects.for_tenant(validated_tenant)
                .select_for_update()
                .filter(id=consumable_id)
                .first()
            )
            if consumable is None:
                raise ResourceNotFoundDomainError(
                    "Referenced consumable was not found."
                )
            if not consumable.is_active:
                raise InvalidStateTransitionError(
                    f"Consumable '{consumable.sku}' is inactive."
                )

        if asset_id is not None:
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
                    "Recording a purchase for this equipment asset lies "
                    "outside your scope."
                )

        supplier = (
            Supplier.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=supplier_id)
            .first()
        )
        if supplier is None:
            raise ResourceNotFoundDomainError("Referenced supplier was not found.")
        if not supplier.is_active:
            raise ValidationDomainError(
                f"Supplier '{supplier.name}' is inactive and cannot be selected."
            )

        if invoice_file_id is not None:
            validate_labops_file_for_linking(
                tenant_id=validated_tenant,
                file_record_id=invoice_file_id,
                scope=scope,
                actor_membership_id=actor_membership_id,
                allowed_extensions=PURCHASE_INVOICE_ALLOWED_EXTENSIONS,
                lock_file_record=True,
            )

        purchase = cast(
            PurchaseRecord,
            PurchaseRecord.objects.create(
                tenant_id=validated_tenant,
                supplier_id=supplier.id,
                consumable_id=consumable_id,
                asset_id=asset_id,
                invoice_reference=clean_ref,
                purchase_date=purchase_date,
                quantity=parsed_qty,
                total_cost_paise=cost_paise,
                invoice_file_id=invoice_file_id,
                recorded_by_membership_id=actor_membership_id,
            ),
        )

        stock_movement: StockMovementResult | None = None
        if consumable_id is not None and location_id is not None:
            note_suffix = f" ({clean_ref})" if clean_ref else ""
            stock_movement = record_stock_movement(
                tenant_id=validated_tenant,
                consumable_id=consumable_id,
                location_id=location_id,
                transaction_type=StockTransactionType.RECEIPT,
                delta_quantity=parsed_qty,
                purchase_record_id=purchase.id,
                reference_note=f"Purchase receipt{note_suffix}"[:255],
                scope=scope,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                ip_address=ip_address,
                user_agent=user_agent,
                caller_permissions=("labops.suppliers.manage",),
            )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.purchase_record_created",
            resource_type="purchase_record",
            resource_id=purchase.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "supplier_id": str(purchase.supplier_id),
                "consumable_id": (
                    str(purchase.consumable_id) if purchase.consumable_id else None
                ),
                "asset_id": str(purchase.asset_id) if purchase.asset_id else None,
                "quantity": f"{purchase.quantity:.3f}",
                "total_cost_paise": purchase.total_cost_paise,
                "invoice_file_id": (
                    str(purchase.invoice_file_id) if purchase.invoice_file_id else None
                ),
                "stock_transaction_id": (
                    str(stock_movement.transaction.id)
                    if stock_movement is not None
                    else None
                ),
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return PurchaseCreateResult(purchase=purchase, stock_movement=stock_movement)


def attach_purchase_invoice(
    *,
    tenant_id: uuid.UUID,
    purchase_id: uuid.UUID,
    file_record_id: uuid.UUID,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
) -> PurchaseRecord:
    """Attach a confirmed private invoice PDF/receipt to an existing PurchaseRecord."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_procurement_scope(scope, action_label="Attaching purchase invoices")

    with transaction.atomic():
        purchase = (
            PurchaseRecord.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=purchase_id)
            .first()
        )
        if purchase is None:
            raise ResourceNotFoundDomainError("Purchase record was not found.")
        if scope is not None and not purchase_allowed_in_scope(
            tenant_id=validated_tenant, purchase=purchase, scope=scope
        ):
            raise PermissionDeniedDomainError(
                "Attaching invoices to this purchase record lies outside your scope."
            )
        if purchase.invoice_file_id is not None:
            if purchase.invoice_file_id == file_record_id:
                return cast(PurchaseRecord, purchase)
            raise DuplicateResourceError(
                "Purchase record already has an attached invoice document."
            )

        file_record = validate_labops_file_for_linking(
            tenant_id=validated_tenant,
            file_record_id=file_record_id,
            scope=scope,
            actor_membership_id=actor_membership_id,
            exclude_purchase_id=purchase.id,
            allowed_extensions=PURCHASE_INVOICE_ALLOWED_EXTENSIONS,
            lock_file_record=True,
        )
        purchase.invoice_file_id = file_record.id
        purchase.save(update_fields=["invoice_file_id"])

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.purchase_invoice_attached",
            resource_type="purchase_record",
            resource_id=purchase.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"invoice_file_id": str(file_record.id)},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return cast(PurchaseRecord, purchase)
