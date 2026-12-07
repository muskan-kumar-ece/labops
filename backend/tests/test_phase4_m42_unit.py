"""Offline M4.2 schema, migration, RLS SQL, and model guard unit tests."""

from __future__ import annotations

import ast
import importlib
import re
import textwrap
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import migrations, models
from django.db.migrations.loader import MigrationLoader
from django.utils import timezone

from apps.audit.models import (
    AppendOnlyViolationError,
    AuditLog,
    PlatformAuditLog,
)
from apps.core.models import (
    TenantBaseModel,
    TenantCreatedModel,
    TenantScopedModel,
    generate_uuid7,
)
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.labops.enums import (
    BLOCKING_BOOKING_STATUSES,
    RETIRED_ASSET_STATUSES,
    AssetBookingMode,
    AssetCondition,
    AssetDocumentType,
    AssetOperationalStatus,
    BookingApprovalDecision,
    BookingResourceType,
    BookingStatus,
    CalibrationResult,
    ImportJobStatus,
    MaintenancePriority,
    MaintenanceTicketStatus,
    StockAdjustmentStatus,
    StockTransactionType,
)
from apps.labops.models import (
    Asset,
    AssetAssignment,
    AssetCategory,
    AssetDocument,
    AssetStatusHistory,
    AssetTransfer,
    Booking,
    BookingApproval,
    CalibrationProvider,
    CalibrationRecord,
    Consumable,
    ImportJob,
    InventoryBalance,
    InventoryCategory,
    InventoryLocation,
    Laboratory,
    LaboratoryType,
    MaintenanceAssignment,
    MaintenanceAttachment,
    MaintenanceRecord,
    MaintenanceTicket,
    PurchaseRecord,
    StockAdjustment,
    StockTransaction,
    Supplier,
)
from apps.researchops.models import ResearchProject

pytestmark = pytest.mark.unit

EXPECTED_LABOPS_TABLES: frozenset[str] = frozenset(
    {
        "laboratory_types",
        "laboratories",
        "asset_categories",
        "assets",
        "asset_documents",
        "asset_assignments",
        "asset_transfers",
        "asset_status_history",
        "maintenance_tickets",
        "maintenance_assignments",
        "maintenance_records",
        "maintenance_attachments",
        "calibration_providers",
        "calibration_records",
        "inventory_categories",
        "consumables",
        "inventory_locations",
        "inventory_balances",
        "stock_transactions",
        "stock_adjustments",
        "suppliers",
        "purchase_records",
        "bookings",
        "booking_approvals",
        "import_jobs",
    }
)

STRICT_IMMUTABLE_MODELS: tuple[type[TenantBaseModel], ...] = (
    AssetTransfer,
    AssetStatusHistory,
    MaintenanceRecord,
    StockTransaction,
    BookingApproval,
)

ALL_LABOPS_MODELS: tuple[type[TenantBaseModel], ...] = (
    LaboratoryType,
    Laboratory,
    AssetCategory,
    Asset,
    AssetDocument,
    AssetAssignment,
    AssetTransfer,
    AssetStatusHistory,
    MaintenanceTicket,
    MaintenanceAssignment,
    MaintenanceRecord,
    MaintenanceAttachment,
    CalibrationProvider,
    CalibrationRecord,
    InventoryCategory,
    Consumable,
    InventoryLocation,
    InventoryBalance,
    StockTransaction,
    StockAdjustment,
    Supplier,
    PurchaseRecord,
    Booking,
    BookingApproval,
    ImportJob,
)


def _offline_tenant(tid: uuid.UUID) -> tuple[Any, Any, Any]:
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
    return (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
    )


def _collect_sql(module_path: str, *, reverse: bool = False) -> str:
    mod = importlib.import_module(module_path)
    chunks: list[str] = []
    for op in mod.Migration.operations:
        if isinstance(op, migrations.RunSQL):
            target = op.reverse_sql if reverse else op.sql
            if isinstance(target, str):
                chunks.append(target)
    return "\n".join(chunks)


def test_labops_migration_graph_25_tables_and_reversibility() -> None:
    """Verify M4.2 creates all 25 DD §4 tables reversibly with clean DAG leaf."""
    loader = MigrationLoader(connection=None, load=False)
    loader.load_disk()
    loader.build_graph()
    leaves = loader.graph.leaf_nodes("labops")
    assert leaves == [("labops", "0004_labops_m45_partial_receipts_and_maker_checker")]

    m2_deps = set(
        loader.disk_migrations[
            ("labops", "0002_labops_constraints_rls_and_triggers")
        ].dependencies
    )
    assert {
        ("labops", "0001_initial"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
        ("documents", "0002_file_records_constraints_and_rls"),
        ("researchops", "0002_research_project_constraints_rls"),
        ("audit", "0002_audit_constraints_rls_and_triggers"),
    } <= m2_deps

    created_tables: set[str] = set()
    for mod_path in (
        "apps.labops.migrations.0001_initial",
        "apps.labops.migrations.0002_labops_constraints_rls_and_triggers",
        "apps.labops.migrations.0003_labops_m45_review_constraints",
        "apps.labops.migrations.0004_labops_m45_partial_receipts_and_maker_checker",
    ):
        mod = importlib.import_module(mod_path)
        assert mod.Migration.operations
        for op in mod.Migration.operations:
            assert op.reversible is True, f"Irreversible op in {mod_path}: {op}"
            if isinstance(op, migrations.RunSQL):
                assert op.reverse_sql is not None
            if isinstance(op, migrations.CreateModel):
                created_tables.add(str(op.options["db_table"]))

    assert len(EXPECTED_LABOPS_TABLES) == 25
    assert created_tables == EXPECTED_LABOPS_TABLES
    # GOV-010 deferred PSC-01/PSC-02 exclusions
    assert "laboratory_documents" not in created_tables
    assert "preventive_maintenance_schedules" not in created_tables
    assert "ticket_type" not in {f.name for f in MaintenanceTicket._meta.fields}
    # GOV-036 ResearchProject untouched in M4.2
    assert ResearchProject._meta.db_table == "research_projects"


def test_labops_0002_rls_fks_btree_gist_and_immutability_sql() -> None:
    """Verify composite FKs, FORCE RLS, GiST exclusion, & append-only triggers."""
    fwd = _collect_sql(
        "apps.labops.migrations.0002_labops_constraints_rls_and_triggers",
        reverse=False,
    )
    rev = _collect_sql(
        "apps.labops.migrations.0002_labops_constraints_rls_and_triggers",
        reverse=True,
    )

    assert "CREATE EXTENSION IF NOT EXISTS btree_gist;" in fwd
    assert "SET search_path = public, pg_temp" in fwd
    assert "FOR SELECT, INSERT" not in fwd
    assert "FOR SELECT, INSERT, UPDATE" not in fwd

    for tbl in EXPECTED_LABOPS_TABLES:
        assert f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;" in fwd
        assert f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;" in fwd
        assert f"ALTER TABLE {tbl} NO FORCE ROW LEVEL SECURITY;" in rev
        assert f"ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY;" in rev
        assert f"fk_{tbl}_tenant" in fwd
        assert f"DROP CONSTRAINT IF EXISTS fk_{tbl}_tenant;" in rev

    for fk_name in (
        "fk_laboratories_department",
        "fk_assets_laboratory_hierarchy",
        "fk_asset_documents_asset",
        "fk_asset_documents_file",
        "fk_asset_transfers_from_lab",
        "fk_asset_transfers_to_lab",
        "fk_maint_tickets_asset",
        "fk_calib_records_asset",
        "fk_inv_locations_department",
        "fk_stock_tx_research_project",
        "fk_bookings_research_project",
        "fk_import_jobs_source_file",
    ):
        assert fk_name in fwd
        assert f"DROP CONSTRAINT IF EXISTS {fk_name};" in rev

    # Composite ON DELETE policies match DATA_DICTIONARY & DATABASE_CONSTRAINTS §15
    assert "ON DELETE SET NULL (research_project_id)" in fwd
    assert "ON DELETE SET NULL (incharge_membership_id)" in fwd
    assert "REFERENCES research_projects (tenant_id, id) ON DELETE RESTRICT;" in fwd
    assert "REFERENCES assets (tenant_id, id) ON DELETE CASCADE;" in fwd
    # Immutable asset_status_history uses RESTRICT on changed_by (no trigger conflict)
    assert (
        "fk_asset_status_history_changed_by FOREIGN KEY "
        "(tenant_id, changed_by_membership_id) "
        "REFERENCES memberships (tenant_id, id) ON DELETE RESTRICT;"
    ) in fwd

    # Bookings time_slot & btree_gist exclusion constraints
    assert "ADD COLUMN time_slot TSTZRANGE" in fwd
    assert "GENERATED ALWAYS AS (tstzrange(starts_at, ends_at, '[)')) STORED;" in fwd
    assert "ADD CONSTRAINT excl_bookings_asset_overlap" in fwd
    assert "ADD CONSTRAINT excl_bookings_lab_overlap" in fwd
    assert "EXCLUDE USING gist" in fwd
    assert (
        "WHERE (asset_id IS NOT NULL AND status IN ('APPROVED', 'CHECKED_IN'))" in fwd
    )
    assert "DROP COLUMN IF EXISTS time_slot;" in rev

    # 5 strict immutable ledgers + calibration_records column-level immutability
    for imm_tbl in (
        "asset_transfers",
        "asset_status_history",
        "maintenance_records",
        "stock_transactions",
        "booking_approvals",
    ):
        assert f"REVOKE UPDATE, DELETE ON {imm_tbl} FROM labops_app;" in fwd
        assert f"CREATE TRIGGER trg_{imm_tbl}_immutable" in fwd
        assert f"GRANT UPDATE, DELETE ON {imm_tbl} TO labops_app;" in rev
        assert f"DROP TRIGGER IF EXISTS trg_{imm_tbl}_immutable ON {imm_tbl};" in rev

    assert "REVOKE DELETE ON calibration_records FROM labops_app;" in fwd
    assert "REVOKE UPDATE ON calibration_records FROM labops_app;" in fwd
    assert "GRANT UPDATE (is_latest) ON calibration_records TO labops_app;" in fwd
    assert "CREATE FUNCTION guard_calibration_record_immutability()" in fwd or (
        "CREATE OR REPLACE FUNCTION guard_calibration_record_immutability()" in fwd
    )
    assert "CREATE TRIGGER trg_calibration_records_immutable" in fwd
    assert "REVOKE UPDATE (is_latest) ON calibration_records FROM labops_app;" in rev
    assert "DROP FUNCTION IF EXISTS guard_calibration_record_immutability();" in rev


def test_labops_model_defaults_base_classes_and_fail_closed_managers() -> None:
    """Verify GOV-003, GOV-009, UUIDv7 PKs, timestamp shapes & fail-closed managers."""
    assert len(ALL_LABOPS_MODELS) == 25
    assert {m._meta.db_table for m in ALL_LABOPS_MODELS} == EXPECTED_LABOPS_TABLES

    for model_cls in ALL_LABOPS_MODELS:
        assert model_cls.requires_platform_admin_db is False
        assert model_cls.allow_platform_admin_read is False
        assert model_cls._meta.base_manager_name == "objects"
        assert model_cls._base_manager is model_cls.objects
        inst = model_cls()
        assert inst.id.version == 7
        with pytest.raises(TenantContextMissingError):
            model_cls.objects.all()
        with pytest.raises(TenantContextMissingError):
            model_cls.objects.for_tenant(generate_uuid7())
        with pytest.raises(TenantContextMissingError):
            model_cls.objects.bulk_create([inst])
        with pytest.raises(PermissionError):
            model_cls.objects.unscoped_for_admin()

    # QuerySet-level bulk_create/update/bulk_update tenant_id safety on shared manager
    tid = generate_uuid7()
    other_tid = generate_uuid7()
    mock_conn, mock_atomic, t_ctx = _offline_tenant(tid)
    with mock_conn, mock_atomic, t_ctx:
        assert CalibrationRecord._base_manager.model is CalibrationRecord
        with pytest.raises(TenantContextMissingError):
            CalibrationRecord.objects.for_tenant(other_tid)
        with pytest.raises(TenantContextMissingError):
            Asset._base_manager.all().bulk_create([Asset(tenant_id=other_tid)])
        with pytest.raises(TenantContextMissingError):
            Asset.objects.all().bulk_create(
                [Asset(tenant_id=tid)],
                update_conflicts=True,
                unique_fields=["id"],
                update_fields=["tenant_id"],
            )
        with pytest.raises(TenantContextMissingError):
            Asset.objects.for_tenant(tid).update(tenant_id=other_tid)
        with pytest.raises(TenantContextMissingError):
            Asset.objects.for_tenant(tid).bulk_update(
                [Asset(tenant_id=tid)], ["tenant_id"]
            )
        with patch(
            "django.db.models.query.QuerySet.bulk_create",
            side_effect=lambda objs, *a, **kw: list(objs),
        ):
            bound_obj = LaboratoryType(name="Test", code="TST")
            created = LaboratoryType.objects.all().bulk_create([bound_obj])
            assert created[0].tenant_id == tid
            assert bound_obj.tenant_id == tid

    with mock_conn, mock_atomic:
        with tenant_context(tid):
            qs = LaboratoryType.objects.for_tenant(tid)
        with pytest.raises(TenantContextMissingError):
            qs.bulk_create([LaboratoryType()])

    # Exact DD §4 timestamp presence (avoid extraneous created_at/updated_at)
    assert issubclass(Laboratory, TenantScopedModel)
    assert issubclass(Asset, TenantScopedModel)
    assert issubclass(MaintenanceTicket, TenantScopedModel)
    assert issubclass(Consumable, TenantScopedModel)
    assert issubclass(Booking, TenantScopedModel)

    for created_only in (
        AssetDocument,
        MaintenanceAttachment,
        CalibrationProvider,
        CalibrationRecord,
        StockTransaction,
        StockAdjustment,
        Supplier,
        PurchaseRecord,
        ImportJob,
    ):
        assert issubclass(created_only, TenantCreatedModel)
        assert not issubclass(created_only, TenantScopedModel)
        assert "updated_at" not in {f.name for f in created_only._meta.fields}

    for no_created_or_updated in (
        LaboratoryType,
        AssetCategory,
        AssetAssignment,
        AssetTransfer,
        AssetStatusHistory,
        MaintenanceAssignment,
        MaintenanceRecord,
        InventoryCategory,
        InventoryLocation,
        BookingApproval,
    ):
        assert issubclass(no_created_or_updated, TenantBaseModel)
        fnames = {f.name for f in no_created_or_updated._meta.fields}
        assert "created_at" not in fnames
        assert "updated_at" not in fnames

    inv_bal_fields = {f.name for f in InventoryBalance._meta.fields}
    assert "created_at" not in inv_bal_fields
    assert "updated_at" in inv_bal_fields

    # GOV-009 defaults & permitted override
    assert Laboratory().lock_contained_assets is True
    assert Asset().booking_mode == AssetBookingMode.FOLLOW_LAB_LOCK
    assert AssetBookingMode.EXCLUSIVE_INDEPENDENT in AssetBookingMode.values
    # GOV-003 retired status exclusion set & GOV-009 booking blocking set
    assert {
        AssetOperationalStatus.DECOMMISSIONED,
        AssetOperationalStatus.DISPOSED,
    } == RETIRED_ASSET_STATUSES
    assert set(BLOCKING_BOOKING_STATUSES) == {
        BookingStatus.APPROVED,
        BookingStatus.CHECKED_IN,
    }


def test_labops_model_validation_strs_and_immutable_orm_guards() -> None:
    """Verify clean() invariants, string formatting, and append-only ORM guards."""
    tid = generate_uuid7()
    lab_id = generate_uuid7()
    lab_id_2 = generate_uuid7()
    dept_id = generate_uuid7()
    campus_id = generate_uuid7()
    cat_id = generate_uuid7()
    asset_id = generate_uuid7()
    member_id = generate_uuid7()
    supplier_id = generate_uuid7()
    file_id = generate_uuid7()
    cons_id = generate_uuid7()
    loc_id = generate_uuid7()
    now_ts = timezone.now()

    # Valid instantiations & __str__
    instances = [
        LaboratoryType(tenant_id=tid, name="Optics", code="OPT"),
        Laboratory(
            tenant_id=tid,
            campus_id=campus_id,
            department_id=dept_id,
            laboratory_type_id=cat_id,
            code="LAB-01",
            name="Optics Lab",
            capacity=30,
        ),
        AssetCategory(tenant_id=tid, name="Lasers", code="LASER"),
        Asset(
            tenant_id=tid,
            campus_id=campus_id,
            department_id=dept_id,
            laboratory_id=lab_id,
            category_id=cat_id,
            asset_code="AST-01",
            name="HeNe Laser",
            qr_identifier="qr-tok-01",
            purchase_cost_paise=50000,
        ),
        AssetDocument(
            tenant_id=tid,
            asset_id=asset_id,
            file_record_id=file_id,
            document_type=AssetDocumentType.MANUAL,
            title="Manual.pdf",
        ),
        AssetAssignment(
            tenant_id=tid,
            asset_id=asset_id,
            assignee_membership_id=member_id,
            assigned_at=now_ts,
        ),
        AssetTransfer(
            tenant_id=tid,
            asset_id=asset_id,
            from_laboratory_id=lab_id,
            to_laboratory_id=lab_id_2,
            transferred_by_membership_id=member_id,
        ),
        AssetStatusHistory(
            tenant_id=tid,
            asset_id=asset_id,
            from_status=AssetOperationalStatus.ACTIVE,
            to_status=AssetOperationalStatus.UNDER_MAINTENANCE,
            from_condition=AssetCondition.GOOD,
            to_condition=AssetCondition.FAIR,
        ),
        MaintenanceTicket(
            tenant_id=tid,
            asset_id=asset_id,
            laboratory_id=lab_id,
            ticket_number="MNT-2026-0001",
            title="Alignment",
            description="Beam misaligned",
            priority=MaintenancePriority.HIGH,
            status=MaintenanceTicketStatus.OPEN,
            reported_by_membership_id=member_id,
        ),
        MaintenanceAssignment(
            tenant_id=tid,
            ticket_id=asset_id,
            technician_membership_id=member_id,
            assigned_by_membership_id=member_id,
        ),
        MaintenanceRecord(
            tenant_id=tid,
            ticket_id=asset_id,
            performed_by_membership_id=member_id,
            work_summary="Realigned mirror",
            repair_cost_paise=1200,
            downtime_minutes=45,
        ),
        MaintenanceAttachment(
            tenant_id=tid,
            ticket_id=asset_id,
            file_record_id=file_id,
            caption="Receipt",
        ),
        CalibrationProvider(tenant_id=tid, name="NABL Metrology"),
        CalibrationRecord(
            tenant_id=tid,
            asset_id=asset_id,
            calibrated_at=date(2026, 12, 1),
            next_due_date=date(2027, 12, 1),
            result=CalibrationResult.PASS,
            cost_paise=25000,
            recorded_by_membership_id=member_id,
        ),
        InventoryCategory(tenant_id=tid, name="Chemicals", code="CHEM"),
        Consumable(
            tenant_id=tid,
            category_id=cat_id,
            sku="SKU-ETH-1L",
            name="Ethanol 1L",
            minimum_threshold=Decimal("5.000"),
        ),
        InventoryLocation(
            tenant_id=tid, campus_id=campus_id, name="Central Store", code="MAIN"
        ),
        InventoryBalance(
            tenant_id=tid,
            consumable_id=cons_id,
            location_id=loc_id,
            current_quantity=Decimal("10.000"),
        ),
        StockTransaction(
            tenant_id=tid,
            consumable_id=cons_id,
            location_id=loc_id,
            transaction_type=StockTransactionType.RECEIPT,
            delta_quantity=Decimal("10.000"),
            balance_after=Decimal("10.000"),
            performed_by_membership_id=member_id,
        ),
        StockAdjustment(
            tenant_id=tid,
            consumable_id=cons_id,
            location_id=loc_id,
            adjustment_quantity=Decimal("-1.000"),
            reason_code="DAMAGED",
            justification="Broken flask",
            status=StockAdjustmentStatus.PENDING,
            requested_by_membership_id=member_id,
        ),
        Supplier(tenant_id=tid, name="Bharat Scientific"),
        PurchaseRecord(
            tenant_id=tid,
            supplier_id=supplier_id,
            consumable_id=cons_id,
            purchase_date=date(2026, 12, 1),
            quantity=Decimal("2.000"),
            total_cost_paise=40000,
            recorded_by_membership_id=member_id,
        ),
        Booking(
            tenant_id=tid,
            resource_type=BookingResourceType.LABORATORY,
            laboratory_id=lab_id,
            requested_by_membership_id=member_id,
            starts_at=datetime(2026, 12, 5, 9, 0, tzinfo=UTC),
            ends_at=datetime(2026, 12, 5, 11, 0, tzinfo=UTC),
            purpose="Optics experiment",
        ),
        BookingApproval(
            tenant_id=tid,
            booking_id=asset_id,
            decided_by_membership_id=member_id,
            decision=BookingApprovalDecision.APPROVED,
        ),
        ImportJob(
            tenant_id=tid,
            source_file_id=file_id,
            initiated_by_membership_id=member_id,
            status=ImportJobStatus.VALIDATING,
            total_rows=10,
        ),
    ]
    for obj in instances:
        assert str(obj)
        obj.clean()

    # Negative clean() validations
    with pytest.raises(ValidationError):
        Supplier(tenant_id=tid, name="   ").clean()
    with pytest.raises(ValidationError):
        PurchaseRecord(
            tenant_id=tid,
            supplier_id=supplier_id,
            consumable_id=None,
            asset_id=None,
            purchase_date=date(2026, 12, 1),
            quantity=Decimal("1.000"),
            total_cost_paise=100,
            recorded_by_membership_id=member_id,
        ).clean()
    with pytest.raises(ValidationError):
        PurchaseRecord(
            tenant_id=tid,
            supplier_id=supplier_id,
            consumable_id=cons_id,
            asset_id=asset_id,
            purchase_date=date(2026, 12, 1),
            quantity=Decimal("1.000"),
            total_cost_paise=100,
            recorded_by_membership_id=member_id,
        ).clean()
    with pytest.raises(ValidationError):
        Laboratory(
            tenant_id=tid,
            campus_id=campus_id,
            department_id=dept_id,
            laboratory_type_id=cat_id,
            code="L1",
            name="Bad",
            capacity=-1,
        ).clean()
    cat_self = AssetCategory(tenant_id=tid, name="Self", code="S")
    cat_self.parent_id = cat_self.id
    with pytest.raises(ValidationError):
        cat_self.clean()

    for bad_asset_kwargs in (
        {"asset_code": "   "},
        {"name": "   "},
        {"qr_identifier": ""},
        {"purchase_cost_paise": -1},
    ):
        kwargs = {
            "tenant_id": tid,
            "campus_id": campus_id,
            "department_id": dept_id,
            "laboratory_id": lab_id,
            "category_id": cat_id,
            "asset_code": "A1",
            "name": "Scope",
            "qr_identifier": "qr-1",
            **bad_asset_kwargs,
        }
        with pytest.raises(ValidationError):
            Asset(**kwargs).clean()

    with pytest.raises(ValidationError):
        AssetAssignment(
            tenant_id=tid,
            asset_id=asset_id,
            assignee_membership_id=member_id,
            assigned_at=now_ts,
            unassigned_at=now_ts - timedelta(minutes=1),
        ).clean()
    with pytest.raises(ValidationError):
        AssetTransfer(
            tenant_id=tid,
            asset_id=asset_id,
            from_laboratory_id=lab_id,
            to_laboratory_id=lab_id,
            transferred_by_membership_id=member_id,
        ).clean()
    with pytest.raises(ValidationError):
        MaintenanceRecord(
            tenant_id=tid,
            ticket_id=asset_id,
            performed_by_membership_id=member_id,
            work_summary="Fix",
            repair_cost_paise=-10,
        ).clean()
    with pytest.raises(ValidationError):
        MaintenanceRecord(
            tenant_id=tid,
            ticket_id=asset_id,
            performed_by_membership_id=member_id,
            work_summary="Fix",
            downtime_minutes=-5,
        ).clean()
    with pytest.raises(ValidationError):
        CalibrationRecord(
            tenant_id=tid,
            asset_id=asset_id,
            calibrated_at=date(2026, 12, 10),
            next_due_date=date(2026, 12, 1),
            recorded_by_membership_id=member_id,
        ).clean()
    with pytest.raises(ValidationError):
        CalibrationRecord(
            tenant_id=tid,
            asset_id=asset_id,
            calibrated_at=date(2026, 12, 1),
            cost_paise=-1,
            recorded_by_membership_id=member_id,
        ).clean()
    with pytest.raises(ValidationError):
        Consumable(
            tenant_id=tid,
            category_id=cat_id,
            sku="S",
            name="C",
            minimum_threshold=Decimal("-0.001"),
        ).clean()
    with pytest.raises(ValidationError):
        InventoryBalance(
            tenant_id=tid,
            consumable_id=cons_id,
            location_id=loc_id,
            current_quantity=Decimal("-0.001"),
        ).clean()
    with pytest.raises(ValidationError):
        StockTransaction(
            tenant_id=tid,
            consumable_id=cons_id,
            location_id=loc_id,
            transaction_type=StockTransactionType.ISSUE,
            delta_quantity=Decimal("0.000"),
            balance_after=Decimal("1.000"),
            performed_by_membership_id=member_id,
        ).clean()
    with pytest.raises(ValidationError):
        StockTransaction(
            tenant_id=tid,
            consumable_id=cons_id,
            location_id=loc_id,
            transaction_type=StockTransactionType.ISSUE,
            delta_quantity=Decimal("-1.000"),
            balance_after=Decimal("-0.001"),
            performed_by_membership_id=member_id,
        ).clean()
    with pytest.raises(ValidationError):
        StockAdjustment(
            tenant_id=tid,
            consumable_id=cons_id,
            location_id=loc_id,
            adjustment_quantity=Decimal("0.000"),
            reason_code="R",
            justification="J",
            requested_by_membership_id=member_id,
        ).clean()
    with pytest.raises(ValidationError):
        PurchaseRecord(
            tenant_id=tid,
            supplier_id=supplier_id,
            purchase_date=date(2026, 12, 1),
            quantity=Decimal("0.000"),
            total_cost_paise=100,
            recorded_by_membership_id=member_id,
        ).clean()
    with pytest.raises(ValidationError):
        PurchaseRecord(
            tenant_id=tid,
            supplier_id=supplier_id,
            purchase_date=date(2026, 12, 1),
            quantity=Decimal("1.000"),
            total_cost_paise=-1,
            recorded_by_membership_id=member_id,
        ).clean()
    for bad_booking_kwargs in (
        {"resource_type": BookingResourceType.LABORATORY, "asset_id": asset_id},
        {
            "resource_type": BookingResourceType.ASSET,
            "laboratory_id": lab_id,
            "asset_id": asset_id,
        },
        {"resource_type": "OTHER", "laboratory_id": lab_id},
        {
            "resource_type": BookingResourceType.LABORATORY,
            "laboratory_id": lab_id,
            "ends_at": datetime(2026, 12, 5, 9, 0, tzinfo=UTC),
        },
        {
            "resource_type": BookingResourceType.LABORATORY,
            "laboratory_id": lab_id,
            "purpose": "   ",
        },
    ):
        bkwargs: dict[str, object] = {
            "tenant_id": tid,
            "requested_by_membership_id": member_id,
            "starts_at": datetime(2026, 12, 5, 9, 0, tzinfo=UTC),
            "ends_at": datetime(2026, 12, 5, 10, 0, tzinfo=UTC),
            "purpose": "Valid",
            **bad_booking_kwargs,
        }
        with pytest.raises(ValidationError):
            Booking(**bkwargs).clean()

    with pytest.raises(ValidationError):
        ImportJob(
            tenant_id=tid,
            source_file_id=file_id,
            initiated_by_membership_id=member_id,
            failed_rows=-1,
        ).clean()

    # full_clean() must yield ValidationError (never TypeError) for None/empty fields
    for empty_model in (
        LaboratoryType,
        Laboratory,
        AssetCategory,
        Asset,
        AssetDocument,
        AssetAssignment,
        AssetTransfer,
        AssetStatusHistory,
        MaintenanceTicket,
        MaintenanceAssignment,
        MaintenanceRecord,
        MaintenanceAttachment,
        CalibrationProvider,
        CalibrationRecord,
        InventoryCategory,
        Consumable,
        InventoryLocation,
        InventoryBalance,
        StockTransaction,
        StockAdjustment,
        Supplier,
        PurchaseRecord,
        Booking,
        BookingApproval,
        ImportJob,
    ):
        with pytest.raises(ValidationError):
            empty_model().full_clean(validate_unique=False, validate_constraints=False)

    # Guarded None / None==None clean() edge cases & empty-string enum checks
    Laboratory(capacity=None).clean()
    AssetTransfer(from_laboratory_id=None, to_laboratory_id=None).clean()
    MaintenanceRecord(repair_cost_paise=None, downtime_minutes=None).clean()
    CalibrationRecord(cost_paise=None).clean()
    Consumable(minimum_threshold=None).clean()
    InventoryBalance(current_quantity=None).clean()
    StockAdjustment(adjustment_quantity=None).clean()
    ImportJob(
        total_rows=None, valid_rows=None, imported_rows=None, failed_rows=None
    ).clean()
    with pytest.raises(ValidationError):
        Booking(
            tenant_id=tid,
            resource_type=BookingResourceType.ASSET,
            requested_by_membership_id=member_id,
            starts_at=datetime(2026, 12, 5, 9, 0, tzinfo=UTC),
            ends_at=datetime(2026, 12, 5, 10, 0, tzinfo=UTC),
            purpose="Missing asset",
        ).clean()
    with pytest.raises(ValidationError):
        Booking(
            tenant_id=tid,
            resource_type=BookingResourceType.LABORATORY,
            laboratory_id=lab_id,
            requested_by_membership_id=member_id,
            starts_at=datetime(2026, 12, 5, 11, 0, tzinfo=UTC),
            ends_at=datetime(2026, 12, 5, 10, 0, tzinfo=UTC),
            purpose="Reversed interval",
        ).clean()
    for bad_enum_field in ("from_status", "from_condition", "to_condition"):
        bad_hist = AssetStatusHistory(
            tenant_id=tid,
            asset_id=asset_id,
            to_status=AssetOperationalStatus.ACTIVE,
            **{bad_enum_field: ""},
        )
        with pytest.raises(ValidationError) as exc_info:
            bad_hist.full_clean(validate_unique=False, validate_constraints=False)
        assert bad_enum_field in exc_info.value.message_dict

    # ORM append-only guards inside tenant context (force_update & bulk bypasses)
    mock_conn, mock_atomic, t_ctx = _offline_tenant(tid)
    with mock_conn, mock_atomic, t_ctx:
        for model_cls in STRICT_IMMUTABLE_MODELS:
            row = next(i for i in instances if isinstance(i, model_cls))
            assert row._state.adding is True
            with pytest.raises(AppendOnlyViolationError):
                row.save(force_update=True)
            with pytest.raises(AppendOnlyViolationError):
                row.save(False, True)
            row._state.adding = False
            with pytest.raises(AppendOnlyViolationError):
                row.save()
            with pytest.raises(AppendOnlyViolationError):
                row.delete()
            with pytest.raises(AppendOnlyViolationError):
                model_cls.objects.all().update()
            with pytest.raises(AppendOnlyViolationError):
                model_cls.objects.bulk_update([], ["id"])
            with pytest.raises(AppendOnlyViolationError):
                model_cls.objects.all().bulk_update([], ["id"])
            with pytest.raises(AppendOnlyViolationError):
                model_cls.objects.bulk_create([model_cls()], update_conflicts=True)
            with pytest.raises(AppendOnlyViolationError):
                model_cls.objects.all().bulk_create(
                    [model_cls()], update_conflicts=True
                )
            with pytest.raises(AppendOnlyViolationError):
                model_cls.objects.for_tenant(tid).delete()

        # Regression: shared AppendOnlyTenantManager & AuditLog guards
        audit_row = AuditLog(tenant_id=tid, action="a.b", resource_type="asset")
        with pytest.raises(AppendOnlyViolationError):
            audit_row.save(force_update=True)
        with pytest.raises(AppendOnlyViolationError):
            AuditLog.objects.bulk_update([], ["action"])
        with pytest.raises(AppendOnlyViolationError):
            AuditLog.objects.all().bulk_create([audit_row], update_conflicts=True)
        with patch("apps.audit.models.is_platform_admin_db_context", return_value=True):
            plat_row = PlatformAuditLog(
                actor_user_id=member_id, action="p.a", reason="r"
            )
            with pytest.raises(AppendOnlyViolationError):
                plat_row.save(force_update=True)
            with pytest.raises(AppendOnlyViolationError):
                PlatformAuditLog.objects.bulk_update([], ["action"])
            with pytest.raises(AppendOnlyViolationError):
                PlatformAuditLog.objects.all().bulk_create(
                    [plat_row], update_conflicts=True
                )

        cal = next(i for i in instances if isinstance(i, CalibrationRecord))
        with pytest.raises(AppendOnlyViolationError):
            CalibrationRecord.objects.delete()
        with pytest.raises(AppendOnlyViolationError):
            CalibrationRecord.objects.update(result=CalibrationResult.FAIL)
        with pytest.raises(AppendOnlyViolationError):
            CalibrationRecord.objects.bulk_update([cal], ["is_latest"])
        with pytest.raises(AppendOnlyViolationError):
            CalibrationRecord.objects.all().bulk_update([cal], ["is_latest"])
        with pytest.raises(AppendOnlyViolationError):
            CalibrationRecord.objects.bulk_create([cal], update_conflicts=True)
        with pytest.raises(AppendOnlyViolationError):
            CalibrationRecord.objects.all().bulk_create([cal], update_conflicts=True)
        with pytest.raises(AppendOnlyViolationError):
            cal.save(force_update=True, update_fields=["result"])
        cal._state.adding = False
        with pytest.raises(AppendOnlyViolationError):
            cal.delete()
        with pytest.raises(AppendOnlyViolationError):
            cal.save()
        with pytest.raises(AppendOnlyViolationError):
            cal.save(update_fields=["is_latest"])
        with pytest.raises(AppendOnlyViolationError):
            cal.save(False, True, None, ["is_latest"])
        with pytest.raises(AppendOnlyViolationError):
            CalibrationRecord.objects.all().update(result=CalibrationResult.FAIL)
        with pytest.raises(AppendOnlyViolationError):
            CalibrationRecord.objects.for_tenant(tid).delete()
        cal.is_latest = False
        with patch("django.db.models.Model.save") as mock_save:
            cal.save(update_fields=["is_latest"])
            mock_save.assert_called_once()
        with patch("django.db.models.Model.save") as mock_pos_save:
            cal.save(False, True, None, ["is_latest"])
            mock_pos_save.assert_called_once()
        with patch(
            "django.db.models.query.QuerySet.update", return_value=1
        ) as mock_upd:
            assert CalibrationRecord.objects.update(is_latest=False) == 1
            assert (
                CalibrationRecord.objects.for_tenant(tid).update(is_latest=False) == 1
            )
            assert mock_upd.call_count == 2


def test_ci_workflow_synced_for_56_tables_49_rls_and_labops_coverage() -> None:
    """Verify .github/workflows/ci.yml Stage 7a/8 matches M4.2 targets & GOV-014."""
    ci_path = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
    ci_data = yaml.safe_load(ci_path.read_text(encoding="utf-8"))
    steps = ci_data["jobs"]["backend-checks"]["steps"]
    stage7a = next(
        s["run"] for s in steps if str(s.get("name", "")).startswith("Stage 7a")
    )
    stage8 = next(
        s["run"] for s in steps if str(s.get("name", "")).startswith("Stage 8")
    )

    assert "v_rls_count <> 63" in stage7a
    assert "v_dom_count <> 70" in stage7a
    assert "IF v_lab_cnt <> 0" in stage7a
    assert "IF v_lab_cnt <> 25" in stage7a
    for tbl in EXPECTED_LABOPS_TABLES:
        assert f"'{tbl}'" in stage7a
    for model_cls in ALL_LABOPS_MODELS:
        assert model_cls.__name__ in stage7a

    # Verify embedded Stage 7a #3 heredoc script compiles cleanly
    match = re.search(r"python - <<'PY'\r?\n(.*?)\r?\n\s*PY", stage7a, re.DOTALL)
    assert match is not None
    ast.parse(textwrap.dedent(match.group(1)))

    assert stage7a.index("migrate labops zero") < stage7a.index(
        "migrate researchops zero"
    )
    assert (
        'pytest --reuse-db -m "not cloud_live" '
        "--cov=apps --cov-branch --cov-fail-under=85" in stage8
    )
    assert (
        "--cov=apps/outbox --cov=apps/integrations --cov=apps/documents "
        "--cov=apps/subscriptions --cov=apps/billing --cov=apps/notifications "
        "--cov=apps/reports --cov-fail-under=85"
    ) in stage8
    assert "--cov=apps/labops --cov-branch --cov-fail-under=85" in stage8
    assert "--cov=apps/researchops --cov-branch --cov-fail-under=85" in stage8


def test_composite_fk_targets_match_installed_model_unique_constraints() -> None:
    """Every SQL composite FK in labops 0002 targets a real PK/UniqueConstraint."""
    mod = importlib.import_module(
        "apps.labops.migrations.0002_labops_constraints_rls_and_triggers"
    )
    models_by_table = {m._meta.db_table: m for m in apps.get_models()}
    assert EXPECTED_LABOPS_TABLES.issubset(models_by_table)

    seen_constraints: set[tuple[str, str]] = set()
    for (
        table_name,
        constraint_name,
        columns,
        ref_table,
        ref_columns,
        on_delete,
    ) in mod._COMPOSITE_FK_SPECS:
        assert (table_name, constraint_name) not in seen_constraints
        seen_constraints.add((table_name, constraint_name))

        src_model = models_by_table[table_name]
        src_fields_by_col = {f.column: f for f in src_model._meta.concrete_fields}
        assert set(columns).issubset(src_fields_by_col), (
            f"{table_name}.{constraint_name} references missing columns {columns}"
        )

        ref_model = models_by_table[ref_table]
        ref_fields_by_col = {f.column: f for f in ref_model._meta.concrete_fields}
        assert set(ref_columns).issubset(ref_fields_by_col)
        assert len(columns) == len(ref_columns)

        ref_name_to_col: dict[str, str] = {}
        for f in ref_model._meta.concrete_fields:
            if f.column is not None:
                ref_name_to_col[f.name] = f.column
                ref_name_to_col[f.attname] = f.column

        unique_tuples: set[tuple[str | None, ...]] = {(ref_model._meta.pk.column,)}
        for field in ref_model._meta.concrete_fields:
            if field.unique:
                unique_tuples.add((field.column,))
        for constraint in ref_model._meta.constraints:
            if (
                isinstance(constraint, models.UniqueConstraint)
                and constraint.condition is None
            ):
                unique_tuples.add(
                    tuple(ref_name_to_col[fn] for fn in constraint.fields)
                )
        assert tuple(ref_columns) in unique_tuples, (
            f"{constraint_name} targets {ref_table}{ref_columns}; "
            f"expected one of {unique_tuples}"
        )

        set_null_match = re.fullmatch(r"SET NULL \(([^)]+)\)", on_delete)
        if set_null_match:
            for col in (c.strip() for c in set_null_match.group(1).split(",")):
                assert src_fields_by_col[col].null is True, (
                    f"{table_name}.{col} must have null=True for ON DELETE {on_delete}"
                )
        else:
            assert on_delete in {"RESTRICT", "CASCADE"}
