"""Focused unit tests for LabOps M4.5 inventory domain validation."""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from apps.core.exceptions import InsufficientStockError, ValidationDomainError
from apps.core.tenancy import TenantContextMissingError
from apps.labops.enums import StockTransactionType
from apps.labops.services.inventory import (
    _quantity,
    _tenant,
    record_stock_transaction,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1", Decimal("1.000")),
        ("1.25", Decimal("1.250")),
        ("-0.125", Decimal("-0.125")),
    ],
)
def test_inventory_quantity_accepts_three_decimal_places(
    raw: str, expected: Decimal
) -> None:
    assert _quantity(raw) == expected


@pytest.mark.parametrize(
    "raw", ["0", "0.000", "1.0001", "NaN", "Infinity", "not-a-number"]
)
def test_inventory_quantity_rejects_invalid_values(raw: str) -> None:
    with pytest.raises(ValidationDomainError):
        _quantity(raw)


def test_inventory_service_requires_matching_tenant_context() -> None:
    tenant_id = uuid.uuid4()
    with patch("apps.labops.services.inventory.active_tenant_id", return_value=None):
        with pytest.raises(TenantContextMissingError):
            _tenant(tenant_id)


def test_inventory_stock_movement_rejects_sign_mismatch_before_database_write() -> None:
    tenant_id = uuid.uuid4()
    item_id = uuid.uuid4()
    location_id = uuid.uuid4()
    with (
        patch(
            "apps.labops.services.inventory.active_tenant_id", return_value=tenant_id
        ),
        patch(
            "apps.labops.services.inventory._get_item_location",
            return_value=(MagicMock(), MagicMock()),
        ),
        patch("apps.labops.services.inventory.transaction.atomic"),
        pytest.raises(ValidationDomainError),
    ):
        record_stock_transaction(
            tenant_id=tenant_id,
            consumable_id=item_id,
            location_id=location_id,
            transaction_type=StockTransactionType.ISSUE,
            delta_quantity="2.000",
            performed_by_membership_id=uuid.uuid4(),
        )


def test_inventory_stock_movement_rejects_unknown_transaction_type() -> None:
    tenant_id = uuid.uuid4()
    with (
        patch(
            "apps.labops.services.inventory.active_tenant_id", return_value=tenant_id
        ),
        patch(
            "apps.labops.services.inventory._get_item_location",
            return_value=(MagicMock(), MagicMock()),
        ),
        pytest.raises(ValidationDomainError),
    ):
        record_stock_transaction(
            tenant_id=tenant_id,
            consumable_id=uuid.uuid4(),
            location_id=uuid.uuid4(),
            transaction_type="UNSUPPORTED",
            delta_quantity="1.000",
            performed_by_membership_id=uuid.uuid4(),
        )
