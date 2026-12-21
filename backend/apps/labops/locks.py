"""Canonical PostgreSQL row-lock acquisition helpers for LabOps concurrency safety.

Global non-inverting lock hierarchy enforced across all mutating services:
    Quota (advisory xact lock, when applicable)
      -> Laboratory (ordered ascending by UUID id)
      -> Asset (ordered ascending by UUID id)
      -> MaintenanceTicket (ordered ascending by UUID id)
      -> Child operational records / Booking (ordered ascending by UUID id)
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any, Final, cast

from apps.core.exceptions import ResourceNotFoundDomainError
from apps.core.tenancy import coerce_uuid
from apps.labops.enums import AssetBookingMode
from apps.labops.models import Asset, Laboratory, MaintenanceTicket

_MAX_LOCK_RETRY_ATTEMPTS: Final[int] = 3


def lock_laboratories_in_order(
    *,
    tenant_id: uuid.UUID,
    laboratory_ids: Iterable[uuid.UUID | None],
    laboratory_manager: Any = None,
) -> dict[uuid.UUID, Laboratory]:
    """Acquire FOR UPDATE locks on laboratories ordered strictly by UUID id."""
    mgr = laboratory_manager if laboratory_manager is not None else Laboratory.objects
    ordered_ids = sorted(
        {coerce_uuid(lid) for lid in laboratory_ids if lid is not None}
    )
    if not ordered_ids:
        return {}
    rows = list(
        mgr.for_tenant(tenant_id)
        .select_for_update()
        .filter(id__in=ordered_ids)
        .order_by("id")
    )
    return {lab.id: cast(Laboratory, lab) for lab in rows}


def lock_asset_hierarchy(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    extra_laboratory_ids: Iterable[uuid.UUID | None] = (),
    not_found_message: str = "Asset was not found.",
    asset_manager: Any = None,
    laboratory_manager: Any = None,
) -> tuple[Laboratory, Asset, dict[uuid.UUID, Laboratory]]:
    """Lock parent Laboratory (and extra labs by id) -> Asset deterministically."""
    ast_mgr = asset_manager if asset_manager is not None else Asset.objects
    lab_mgr = (
        laboratory_manager if laboratory_manager is not None else Laboratory.objects
    )
    extra_ids = [coerce_uuid(lid) for lid in extra_laboratory_ids if lid is not None]

    for _ in range(_MAX_LOCK_RETRY_ATTEMPTS):
        asset_snap = (
            ast_mgr.for_tenant(tenant_id)
            .filter(id=asset_id)
            .only("id", "laboratory_id")
            .first()
        )
        if asset_snap is None:
            raise ResourceNotFoundDomainError(not_found_message)

        locked_labs = lock_laboratories_in_order(
            tenant_id=tenant_id,
            laboratory_ids=[asset_snap.laboratory_id, *extra_ids],
            laboratory_manager=lab_mgr,
        )
        asset = (
            ast_mgr.for_tenant(tenant_id)
            .select_for_update()
            .filter(id=asset_id)
            .first()
        )
        if asset is None:
            raise ResourceNotFoundDomainError(not_found_message)

        lab = locked_labs.get(asset.laboratory_id)
        if lab is not None and asset.laboratory_id == asset_snap.laboratory_id:
            return lab, cast(Asset, asset), locked_labs

    raise ResourceNotFoundDomainError(
        "Equipment asset laboratory assignment changed concurrently."
    )


def lock_laboratory_with_assets(
    *,
    tenant_id: uuid.UUID,
    laboratory_id: uuid.UUID,
    follow_lock_only: bool = False,
    all_assets: bool = False,
    laboratory_manager: Any = None,
    asset_manager: Any = None,
) -> tuple[Laboratory, list[Asset]]:
    """Lock Laboratory FIRST, then contained Assets ordered by UUID id."""
    lab_mgr = (
        laboratory_manager if laboratory_manager is not None else Laboratory.objects
    )
    ast_mgr = asset_manager if asset_manager is not None else Asset.objects
    lab = (
        lab_mgr.for_tenant(tenant_id)
        .select_for_update()
        .filter(id=laboratory_id)
        .first()
    )
    if lab is None:
        raise ResourceNotFoundDomainError("Laboratory was not found.")

    assets: list[Asset] = []
    if all_assets:
        assets = list(
            ast_mgr.for_tenant(tenant_id)
            .select_for_update()
            .filter(laboratory_id=lab.id)
            .order_by("id")
        )
    elif follow_lock_only:
        assets = list(
            ast_mgr.for_tenant(tenant_id)
            .select_for_update()
            .filter(
                laboratory_id=lab.id,
                booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
            )
            .order_by("id")
        )
    return cast(Laboratory, lab), assets


def lock_maintenance_ticket_hierarchy(
    *,
    tenant_id: uuid.UUID,
    ticket_id: uuid.UUID,
    ticket_manager: Any = None,
    asset_manager: Any = None,
    laboratory_manager: Any = None,
) -> tuple[Laboratory, Asset, MaintenanceTicket]:
    """Lock Laboratory(s) -> Asset -> MaintenanceTicket in canonical order."""
    tkt_mgr = (
        ticket_manager if ticket_manager is not None else MaintenanceTicket.objects
    )
    ast_mgr = asset_manager if asset_manager is not None else Asset.objects
    lab_mgr = (
        laboratory_manager if laboratory_manager is not None else Laboratory.objects
    )

    for _ in range(_MAX_LOCK_RETRY_ATTEMPTS):
        ticket_snap = (
            tkt_mgr.for_tenant(tenant_id)
            .filter(id=ticket_id)
            .only("id", "asset_id", "laboratory_id")
            .first()
        )
        if ticket_snap is None:
            raise ResourceNotFoundDomainError("Maintenance ticket was not found.")

        asset_snap = (
            ast_mgr.for_tenant(tenant_id)
            .filter(id=ticket_snap.asset_id)
            .only("id", "laboratory_id")
            .first()
        )
        if asset_snap is None:
            raise ResourceNotFoundDomainError(
                "Referenced equipment asset was not found."
            )

        locked_labs = lock_laboratories_in_order(
            tenant_id=tenant_id,
            laboratory_ids=[asset_snap.laboratory_id, ticket_snap.laboratory_id],
            laboratory_manager=lab_mgr,
        )
        asset = (
            ast_mgr.for_tenant(tenant_id)
            .select_for_update()
            .filter(id=ticket_snap.asset_id)
            .first()
        )
        if asset is None:
            raise ResourceNotFoundDomainError(
                "Referenced equipment asset was not found."
            )

        ticket = (
            tkt_mgr.for_tenant(tenant_id)
            .select_for_update()
            .filter(id=ticket_id)
            .first()
        )
        if ticket is None:
            raise ResourceNotFoundDomainError("Maintenance ticket was not found.")

        lab = locked_labs.get(asset.laboratory_id)
        if lab is not None and ticket.asset_id == asset.id:
            return lab, cast(Asset, asset), cast(MaintenanceTicket, ticket)

    raise ResourceNotFoundDomainError(
        "Maintenance ticket equipment assignment changed concurrently; please retry."
    )
