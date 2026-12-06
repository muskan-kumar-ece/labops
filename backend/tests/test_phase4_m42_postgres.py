"""Real PG 16 RLS, composite FK, btree_gist, & immutability tests for M4.2."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from threading import Barrier

import pytest
from django.db import IntegrityError, connection, connections, transaction
from django.db.utils import DatabaseError, OperationalError
from django.test import TransactionTestCase
from django.utils import timezone
from psycopg import errors as psycopg_errors
from psycopg import sql

from apps.accounts.models import User
from apps.audit.models import AppendOnlyViolationError
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.documents.models import DocumentModule, FileRecord
from apps.labops.enums import (
    AssetBookingMode,
    AssetCondition,
    AssetDocumentType,
    AssetOperationalStatus,
    BookingApprovalDecision,
    BookingResourceType,
    BookingStatus,
    CalibrationResult,
    ImportJobStatus,
    LaboratoryStatus,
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
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionType,
    Membership,
    Tenant,
    TenantStatus,
)
from apps.researchops.models import (
    ResearchProject,
    ResearchProjectStatus,
    ResearchProjectType,
)
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)

ALL_LABOPS_TABLE_NAMES: tuple[str, ...] = (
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
)


def _assert_table_count(table_name: str, expected: int = 0) -> None:
    query = sql.SQL("SELECT COUNT(*) FROM {};").format(sql.Identifier(table_name))
    with connection.cursor() as cursor:
        cursor.execute(query)
        row = cursor.fetchone()
        assert row is not None and row[0] == expected


def _is_pg_deadlock_detected(exc: BaseException) -> bool:
    """Return True strictly for PostgreSQL DeadlockDetected (SQLSTATE 40P01)."""
    for candidate in (exc, exc.__cause__):
        if candidate is None:
            continue
        if isinstance(candidate, psycopg_errors.DeadlockDetected):
            return True
        if getattr(candidate, "sqlstate", None) == "40P01":
            return True
    return False


def _rollback_worker_tx() -> None:
    """Ensure a failed worker transaction is rolled back cleanly before cleanup."""
    if connection.in_atomic_block:
        connection.set_rollback(True)
        return
    if (
        connection.needs_rollback
        or connection.errors_occurred
        or not connection.get_autocommit()
    ):
        connection.rollback()


def _run_concurrent_booking_race(
    tenant_id: uuid.UUID, bid_1: uuid.UUID, bid_2: uuid.UUID
) -> None:
    """Race two concurrent booking approvals behind a Barrier(2) on PG 16."""
    barrier = Barrier(2)

    def _approve_booking(bid: uuid.UUID) -> str:
        try:
            with tenant_context(tenant_id):
                barrier.wait(timeout=10)
                Booking.objects.filter(id=bid).update(status=BookingStatus.APPROVED)
            return "OK"
        except IntegrityError:
            _rollback_worker_tx()
            return "CONFLICT"
        except (OperationalError, psycopg_errors.DeadlockDetected) as exc:
            if not _is_pg_deadlock_detected(exc):
                raise
            _rollback_worker_tx()
            return "CONFLICT"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_approve_booking, bid_1)
        f2 = pool.submit(_approve_booking, bid_2)
        assert sorted([f1.result(), f2.result()]) == ["CONFLICT", "OK"]

    with tenant_context(tenant_id):
        statuses = list(
            Booking.objects.for_tenant(tenant_id)
            .filter(id__in=[bid_1, bid_2])
            .values_list("status", flat=True)
        )
        assert sorted(statuses) == [BookingStatus.APPROVED, BookingStatus.PENDING]


@pytest.mark.postgres_rls
class TestPhase4M42PostgresIntegration(TransactionTestCase):
    """Verify M4.2 25-table schema, FORCE RLS, composite FKs, GiST & immutability."""

    databases = {"default", "platform_admin"}

    def _fixture_teardown(self) -> None:
        assert_disposable_postgres_test_environment(check_live_db_name=True)
        tenant_ids = getattr(self, "_cleanup_tenants", [])
        if tenant_ids:
            with platform_admin_db_context():
                Tenant.objects.filter(id__in=tenant_ids).update(
                    status=TenantStatus.TERMINATED
                )
        for conn in connections.all():
            conn.close()

    def test_m42_rls_composite_fks_checks_exclusions_and_immutability(self) -> None:
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            connections, expected_test_db_name=expected_db
        )
        self._cleanup_tenants: list[uuid.UUID] = []

        # 1. Verify PG16 catalog: FORCE RLS on all 25 tables, triggers & exclusions
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relname = ANY(%s);
                """,
                [list(ALL_LABOPS_TABLE_NAMES)],
            )
            rls_rows = {
                row[0]: (bool(row[1]), bool(row[2])) for row in cursor.fetchall()
            }
            assert rls_rows == dict.fromkeys(ALL_LABOPS_TABLE_NAMES, (True, True))

            cursor.execute(
                """
                SELECT COUNT(*)
                FROM pg_constraint
                WHERE conrelid = 'public.bookings'::regclass
                  AND contype = 'x'
                  AND conname IN (
                      'excl_bookings_asset_overlap',
                      'excl_bookings_lab_overlap'
                  );
                """
            )
            assert cursor.fetchone()[0] == 2

            cursor.execute(
                """
                SELECT tgname
                FROM pg_trigger
                WHERE tgname IN (
                    'trg_asset_transfers_immutable',
                    'trg_asset_status_history_immutable',
                    'trg_maintenance_records_immutable',
                    'trg_stock_transactions_immutable',
                    'trg_booking_approvals_immutable',
                    'trg_calibration_records_immutable'
                )
                  AND NOT tgisinternal;
                """
            )
            assert len(cursor.fetchall()) == 6

        # Outside tenant_context: zero rows on every LabOps table & INSERT blocked
        for tbl in ALL_LABOPS_TABLE_NAMES:
            _assert_table_count(tbl, 0)
        with (
            pytest.raises(DatabaseError),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(
                """
                INSERT INTO laboratory_types
                    (id, tenant_id, name, code, description, is_active)
                VALUES (%s, %s, 'Blocked', 'BLK', '', true);
                """,
                [str(generate_uuid7()), str(generate_uuid7())],
            )

        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            tenant_a = Tenant.objects.create(
                name=f"M42 Alpha {tag}",
                slug=f"m42-alpha-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Alpha Trust",
                billing_email=f"m42-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M42 Beta {tag}",
                slug=f"m42-beta-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Beta Trust",
                billing_email=f"m42-b-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])

        user_a = User.objects.create_user(
            email=f"m42-user-a-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Alpha Operator",
        )
        user_a2 = User.objects.create_user(
            email=f"m42-user-a2-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Alpha Approver",
        )
        user_b = User.objects.create_user(
            email=f"m42-user-b-{tag}@labops.internal",
            password="UserBPass!2026",
            full_name="Beta Operator",
        )
        user_b2 = User.objects.create_user(
            email=f"m42-user-b2-{tag}@labops.internal",
            password="UserBPass!2026",
            full_name="Beta Approver",
        )

        # 2. Populate all 25 tables in Tenant A + verify CHECK/FK/Exclusion/Immutable
        with tenant_context(tenant_a.id):
            campus_a1 = Campus.objects.create(
                tenant_id=tenant_a.id, name="Main", code="MAIN", is_default=True
            )
            campus_a2 = Campus.objects.create(
                tenant_id=tenant_a.id, name="North", code="NORTH", is_default=False
            )
            dept_a1 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=campus_a1.id, name="ECE", code="ECE"
            )
            dept_a2 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=campus_a2.id, name="CSE", code="CSE"
            )
            member_a = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=user_a,
                primary_campus_id=campus_a1.id,
                primary_department_id=dept_a1.id,
            )
            member_a2 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=user_a2,
                primary_campus_id=campus_a1.id,
                primary_department_id=dept_a1.id,
            )
            file_a = FileRecord.objects.create(
                tenant_id=tenant_a.id,
                module=DocumentModule.LABOPS,
                original_filename="manual.pdf",
                s3_key=f"tenants/{tenant_a.id}/labops/m42-{tag}.pdf",
                mime_type="application/pdf",
                size_bytes=1024,
                uploaded_by_membership_id=member_a.id,
            )
            proj_a1 = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a1.id,
                department_id=dept_a1.id,
                project_code="RES-M42-1",
                title="Stock Bound Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                created_by_membership_id=member_a.id,
                status=ResearchProjectStatus.APPROVED,
            )
            proj_a2 = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a1.id,
                department_id=dept_a1.id,
                project_code="RES-M42-2",
                title="Booking Only Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                created_by_membership_id=member_a.id,
                status=ResearchProjectStatus.APPROVED,
            )

            lab_type = LaboratoryType.objects.create(
                tenant_id=tenant_a.id, name="Instrumentation", code="INST"
            )
            lab_a1 = Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a1.id,
                department_id=dept_a1.id,
                laboratory_type_id=lab_type.id,
                code="ECE-01",
                name="Embedded Lab",
                capacity=30,
                incharge_membership_id=member_a.id,
                status=LaboratoryStatus.ACTIVE,
            )
            assert lab_a1.lock_contained_assets is True
            lab_a2 = Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a2.id,
                department_id=dept_a2.id,
                laboratory_type_id=lab_type.id,
                code="CSE-01",
                name="Compute Lab",
            )
            cat_root = AssetCategory.objects.create(
                tenant_id=tenant_a.id,
                name="Test Bench",
                code="BENCH",
                requires_calibration=True,
            )
            cat_child = AssetCategory.objects.create(
                tenant_id=tenant_a.id,
                parent_id=cat_root.id,
                name="Oscilloscopes",
                code="SCOPE",
                requires_calibration=True,
            )
            supplier_a = Supplier.objects.create(
                tenant_id=tenant_a.id, name="Tek Instruments"
            )
            asset_a = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a1.id,
                department_id=dept_a1.id,
                laboratory_id=lab_a1.id,
                category_id=cat_child.id,
                supplier_id=supplier_a.id,
                asset_code="AST-001",
                name="DSO 200MHz",
                purchase_cost_paise=150000,
                condition=AssetCondition.GOOD,
                operational_status=AssetOperationalStatus.ACTIVE,
                qr_identifier=f"m42-qr-a1-{tag}",
                created_by_membership_id=member_a.id,
            )
            assert asset_a.booking_mode == AssetBookingMode.FOLLOW_LAB_LOCK

            # Cross-campus hierarchy mismatch rejected by composite FK
            with pytest.raises((IntegrityError, DatabaseError)), transaction.atomic():
                Asset.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=campus_a2.id,
                    department_id=dept_a1.id,
                    laboratory_id=lab_a1.id,
                    category_id=cat_child.id,
                    asset_code="AST-BAD-HIER",
                    name="Mismatch",
                    qr_identifier=f"m42-qr-bad-{tag}",
                )

            asset_doc_a = AssetDocument.objects.create(
                tenant_id=tenant_a.id,
                asset_id=asset_a.id,
                file_record_id=file_a.id,
                document_type=AssetDocumentType.MANUAL,
                title="DSO Manual",
            )
            assign_1 = AssetAssignment.objects.create(
                tenant_id=tenant_a.id,
                asset_id=asset_a.id,
                assignee_membership_id=member_a.id,
                assigned_by_membership_id=member_a.id,
            )
            with pytest.raises(IntegrityError), transaction.atomic():
                AssetAssignment.objects.create(
                    tenant_id=tenant_a.id,
                    asset_id=asset_a.id,
                    assignee_membership_id=member_a.id,
                )
            assign_1.unassigned_at = assign_1.assigned_at + timedelta(minutes=5)
            assign_1.save(update_fields=["unassigned_at"])
            assign_2_a = AssetAssignment.objects.create(
                tenant_id=tenant_a.id,
                asset_id=asset_a.id,
                assignee_membership_id=member_a.id,
            )

            transfer_a = AssetTransfer.objects.create(
                tenant_id=tenant_a.id,
                asset_id=asset_a.id,
                from_laboratory_id=lab_a1.id,
                to_laboratory_id=lab_a2.id,
                transferred_by_membership_id=member_a.id,
                reason="Relocation",
            )
            hist_a = AssetStatusHistory.objects.create(
                tenant_id=tenant_a.id,
                asset_id=asset_a.id,
                to_status=AssetOperationalStatus.ACTIVE,
                to_condition=AssetCondition.GOOD,
                changed_by_membership_id=member_a.id,
                reason="Initial commissioning",
            )

            # Maintenance tables (§4.9-§4.12)
            ticket_a = MaintenanceTicket.objects.create(
                tenant_id=tenant_a.id,
                asset_id=asset_a.id,
                laboratory_id=lab_a1.id,
                ticket_number="MNT-2026-0001",
                title="Probe port loose",
                description="Channel 2 connector loose",
                priority=MaintenancePriority.HIGH,
                status=MaintenanceTicketStatus.ASSIGNED,
                reported_by_membership_id=member_a.id,
            )
            maint_assign_1 = MaintenanceAssignment.objects.create(
                tenant_id=tenant_a.id,
                ticket_id=ticket_a.id,
                technician_membership_id=member_a.id,
                assigned_by_membership_id=member_a.id,
                is_current=True,
            )
            with pytest.raises(IntegrityError), transaction.atomic():
                MaintenanceAssignment.objects.create(
                    tenant_id=tenant_a.id,
                    ticket_id=ticket_a.id,
                    technician_membership_id=member_a.id,
                    assigned_by_membership_id=member_a.id,
                    is_current=True,
                )
            maint_assign_1.is_current = False
            maint_assign_1.save(update_fields=["is_current"])
            maint_assign_2_a = MaintenanceAssignment.objects.create(
                tenant_id=tenant_a.id,
                ticket_id=ticket_a.id,
                technician_membership_id=member_a.id,
                assigned_by_membership_id=member_a.id,
                is_current=True,
            )
            maint_rec = MaintenanceRecord.objects.create(
                tenant_id=tenant_a.id,
                ticket_id=ticket_a.id,
                performed_by_membership_id=member_a.id,
                work_summary="Replaced BNC jack",
                repair_cost_paise=4500,
                downtime_minutes=30,
            )
            maint_att_a = MaintenanceAttachment.objects.create(
                tenant_id=tenant_a.id,
                ticket_id=ticket_a.id,
                maintenance_record_id=maint_rec.id,
                file_record_id=file_a.id,
                caption="Replaced connector photo",
            )

            # Calibration (§4.13-§4.14): single is_latest + selective UPDATE (is_latest)
            provider_a = CalibrationProvider.objects.create(
                tenant_id=tenant_a.id, name="NABL National Lab"
            )
            cal_1 = CalibrationRecord.objects.create(
                tenant_id=tenant_a.id,
                asset_id=asset_a.id,
                provider_id=provider_a.id,
                certificate_number="CAL-001",
                certificate_file_id=file_a.id,
                calibrated_at=date(2026, 12, 1),
                next_due_date=date(2027, 12, 1),
                result=CalibrationResult.PASS,
                cost_paise=12000,
                is_latest=True,
                recorded_by_membership_id=member_a.id,
            )
            with pytest.raises(IntegrityError), transaction.atomic():
                CalibrationRecord.objects.create(
                    tenant_id=tenant_a.id,
                    asset_id=asset_a.id,
                    calibrated_at=date(2026, 12, 2),
                    is_latest=True,
                    recorded_by_membership_id=member_a.id,
                )
            # Legal supersession TRUE -> FALSE works under labops_app column grant
            updated = (
                CalibrationRecord.objects.for_tenant(tenant_a.id)
                .filter(id=cal_1.id, is_latest=True)
                .update(is_latest=False)
            )
            assert updated == 1
            cal_2_a = CalibrationRecord.objects.create(
                tenant_id=tenant_a.id,
                asset_id=asset_a.id,
                provider_id=provider_a.id,
                certificate_number="CAL-002",
                calibrated_at=date(2026, 12, 2),
                next_due_date=date(2027, 12, 2),
                result=CalibrationResult.CONDITIONAL,
                cost_paise=15000,
                is_latest=True,
                recorded_by_membership_id=member_a.id,
            )

            # Inventory & Procurement (§4.15-§4.22)
            inv_cat = InventoryCategory.objects.create(
                tenant_id=tenant_a.id, name="Reagents", code="REAG"
            )
            consumable_a = Consumable.objects.create(
                tenant_id=tenant_a.id,
                category_id=inv_cat.id,
                sku="CHM-ISO-1L",
                name="Isopropanol 1L",
                minimum_threshold=Decimal("2.000"),
            )
            inv_loc = InventoryLocation.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a1.id,
                department_id=dept_a1.id,
                laboratory_id=lab_a1.id,
                name="Flammable Cabinet",
                code="CAB-1",
            )
            inv_bal_a = InventoryBalance.objects.create(
                tenant_id=tenant_a.id,
                consumable_id=consumable_a.id,
                location_id=inv_loc.id,
                current_quantity=Decimal("10.000"),
            )
            purchase_a = PurchaseRecord.objects.create(
                tenant_id=tenant_a.id,
                supplier_id=supplier_a.id,
                consumable_id=consumable_a.id,
                invoice_reference="PO-101",
                purchase_date=date(2026, 12, 1),
                quantity=Decimal("10.000"),
                total_cost_paise=80000,
                invoice_file_id=file_a.id,
                recorded_by_membership_id=member_a.id,
            )
            stock_tx_a = StockTransaction.objects.create(
                tenant_id=tenant_a.id,
                consumable_id=consumable_a.id,
                location_id=inv_loc.id,
                transaction_type=StockTransactionType.ISSUE,
                delta_quantity=Decimal("-1.000"),
                balance_after=Decimal("9.000"),
                research_project_id=proj_a1.id,
                purchase_record_id=purchase_a.id,
                performed_by_membership_id=member_a.id,
                reference_note="Issued to experiment",
            )
            stock_adj_a = StockAdjustment.objects.create(
                tenant_id=tenant_a.id,
                consumable_id=consumable_a.id,
                location_id=inv_loc.id,
                adjustment_quantity=Decimal("-0.500"),
                reason_code="SPILL",
                justification="Evaporation variance",
                status=StockAdjustmentStatus.APPROVED,
                requested_by_membership_id=member_a.id,
                approved_by_membership_id=member_a2.id,
                stock_transaction_id=stock_tx_a.id,
                decided_at=timezone.now(),
            )

            # Bookings, time_slot, btree_gist half-open [) & concurrency (§4.23-4.24)
            t0 = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)
            t1 = datetime(2026, 12, 10, 11, 0, tzinfo=UTC)
            t2 = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
            t_mid = datetime(2026, 12, 10, 10, 30, tzinfo=UTC)

            bkg_asset = Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset_a.id,
                research_project_id=proj_a2.id,
                requested_by_membership_id=member_a.id,
                starts_at=t0,
                ends_at=t1,
                purpose="Morning capture",
                status=BookingStatus.APPROVED,
            )
            # Generated half-open [starts_at, ends_at) range verified directly in PG16
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT lower(time_slot) = starts_at,
                           upper(time_slot) = ends_at,
                           lower_inc(time_slot),
                           NOT upper_inc(time_slot)
                    FROM bookings WHERE id = %s;
                    """,
                    [str(bkg_asset.id)],
                )
                assert cursor.fetchone() == (True, True, True, True)

            bkg_app = BookingApproval.objects.create(
                tenant_id=tenant_a.id,
                booking_id=bkg_asset.id,
                decided_by_membership_id=member_a.id,
                decision=BookingApprovalDecision.APPROVED,
                remarks="Approved morning slot",
            )
            # Adjacent [11:00, 12:00) approved slot succeeds cleanly (half-open [))
            Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset_a.id,
                requested_by_membership_id=member_a.id,
                starts_at=t1,
                ends_at=t2,
                purpose="Adjacent slot",
                status=BookingStatus.APPROVED,
            )
            # Overlapping CANCELLED / PENDING slots allowed
            Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset_a.id,
                requested_by_membership_id=member_a.id,
                starts_at=t0,
                ends_at=t_mid,
                purpose="Cancelled slot",
                status=BookingStatus.CANCELLED,
            )
            race_1 = Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset_a.id,
                requested_by_membership_id=member_a.id,
                starts_at=t2,
                ends_at=t2 + timedelta(hours=1),
                purpose="Race candidate 1",
                status=BookingStatus.PENDING,
            )
            race_2 = Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset_a.id,
                requested_by_membership_id=member_a.id,
                starts_at=t2 + timedelta(minutes=15),
                ends_at=t2 + timedelta(minutes=45),
                purpose="Race candidate 2",
                status=BookingStatus.PENDING,
            )
            # Overlapping APPROVED/CHECKED_IN asset booking blocked by excl constraint
            with pytest.raises(IntegrityError), transaction.atomic():
                Booking.objects.create(
                    tenant_id=tenant_a.id,
                    resource_type=BookingResourceType.ASSET,
                    asset_id=asset_a.id,
                    requested_by_membership_id=member_a.id,
                    starts_at=t_mid,
                    ends_at=t2,
                    purpose="Conflicting check-in",
                    status=BookingStatus.CHECKED_IN,
                )

            # Lab booking exclusion constraint & adjacent slot verification
            Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.LABORATORY,
                laboratory_id=lab_a1.id,
                requested_by_membership_id=member_a.id,
                starts_at=t0,
                ends_at=t1,
                purpose="Lab class",
                status=BookingStatus.APPROVED,
            )
            Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.LABORATORY,
                laboratory_id=lab_a1.id,
                requested_by_membership_id=member_a.id,
                starts_at=t1,
                ends_at=t2,
                purpose="Adjacent class",
                status=BookingStatus.CHECKED_IN,
            )
            with pytest.raises(IntegrityError), transaction.atomic():
                Booking.objects.create(
                    tenant_id=tenant_a.id,
                    resource_type=BookingResourceType.LABORATORY,
                    laboratory_id=lab_a1.id,
                    requested_by_membership_id=member_a.id,
                    starts_at=t_mid,
                    ends_at=t1 + timedelta(minutes=30),
                    purpose="Conflicting lab booking",
                    status=BookingStatus.APPROVED,
                )

            # CHECKED_IN vs CHECKED_IN, 1-us [) boundary & status-transition collisions
            t3 = t2 + timedelta(hours=3)
            t4 = t3 + timedelta(hours=1)
            t5 = t4 + timedelta(hours=1)
            for res_type, res_kwargs in (
                (BookingResourceType.ASSET, {"asset_id": asset_a.id}),
                (BookingResourceType.LABORATORY, {"laboratory_id": lab_a1.id}),
            ):
                Booking.objects.create(
                    tenant_id=tenant_a.id,
                    resource_type=res_type,
                    requested_by_membership_id=member_a.id,
                    starts_at=t3,
                    ends_at=t4,
                    purpose=f"{res_type} checked-in window",
                    status=BookingStatus.CHECKED_IN,
                    **res_kwargs,
                )
                with pytest.raises(IntegrityError), transaction.atomic():
                    Booking.objects.create(
                        tenant_id=tenant_a.id,
                        resource_type=res_type,
                        requested_by_membership_id=member_a.id,
                        starts_at=t3 + timedelta(minutes=20),
                        ends_at=t4,
                        purpose="Direct CHECKED_IN overlap",
                        status=BookingStatus.CHECKED_IN,
                        **res_kwargs,
                    )
                with pytest.raises(IntegrityError), transaction.atomic():
                    Booking.objects.create(
                        tenant_id=tenant_a.id,
                        resource_type=res_type,
                        requested_by_membership_id=member_a.id,
                        starts_at=t4 - timedelta(microseconds=1),
                        ends_at=t5,
                        purpose="One-microsecond [) overlap",
                        status=BookingStatus.APPROVED,
                        **res_kwargs,
                    )
                Booking.objects.create(
                    tenant_id=tenant_a.id,
                    resource_type=res_type,
                    requested_by_membership_id=member_a.id,
                    starts_at=t4,
                    ends_at=t5,
                    purpose="Exact adjacent [t4, t5)",
                    status=BookingStatus.CHECKED_IN,
                    **res_kwargs,
                )
                pending_collision = Booking.objects.create(
                    tenant_id=tenant_a.id,
                    resource_type=res_type,
                    requested_by_membership_id=member_a.id,
                    starts_at=t3 + timedelta(minutes=10),
                    ends_at=t3 + timedelta(minutes=40),
                    purpose="Pending colliding transition",
                    status=BookingStatus.PENDING,
                    **res_kwargs,
                )
                for target_status in (
                    BookingStatus.APPROVED,
                    BookingStatus.CHECKED_IN,
                ):
                    with pytest.raises(IntegrityError), transaction.atomic():
                        Booking.objects.filter(id=pending_collision.id).update(
                            status=target_status
                        )

            lab_race_1 = Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.LABORATORY,
                laboratory_id=lab_a1.id,
                requested_by_membership_id=member_a.id,
                starts_at=t5 + timedelta(hours=1),
                ends_at=t5 + timedelta(hours=2),
                purpose="Lab race candidate 1",
                status=BookingStatus.PENDING,
            )
            lab_race_2 = Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.LABORATORY,
                laboratory_id=lab_a1.id,
                requested_by_membership_id=member_a.id,
                starts_at=t5 + timedelta(hours=1, minutes=15),
                ends_at=t5 + timedelta(hours=1, minutes=45),
                purpose="Lab race candidate 2",
                status=BookingStatus.PENDING,
            )

            import_job_a = ImportJob.objects.create(
                tenant_id=tenant_a.id,
                source_file_id=file_a.id,
                initiated_by_membership_id=member_a.id,
                status=ImportJobStatus.COMPLETED,
                total_rows=10,
                valid_rows=10,
                imported_rows=10,
                failed_rows=0,
            )

            # Remaining DB CHECK constraints
            for bad_sql, params in (
                (
                    "INSERT INTO bookings (id, tenant_id, created_at, updated_at, "
                    "resource_type, laboratory_id, asset_id, "
                    "requested_by_membership_id, starts_at, ends_at, purpose, "
                    "status, impact_flagged) VALUES (%s, %s, now(), now(), "
                    "'ASSET', %s, %s, %s, %s, %s, 'Bad', 'PENDING', false);",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(lab_a1.id),
                        str(asset_a.id),
                        str(member_a.id),
                        t0,
                        t1,
                    ],
                ),
                (
                    "INSERT INTO bookings (id, tenant_id, created_at, updated_at, "
                    "resource_type, laboratory_id, asset_id, "
                    "requested_by_membership_id, starts_at, ends_at, purpose, "
                    "status, impact_flagged) VALUES (%s, %s, now(), now(), "
                    "'LABORATORY', %s, NULL, %s, %s, %s, 'Zero', 'PENDING', false);",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(lab_a1.id),
                        str(member_a.id),
                        t0,
                        t0,
                    ],
                ),
                (
                    "INSERT INTO asset_transfers (id, tenant_id, asset_id, "
                    "from_laboratory_id, to_laboratory_id, "
                    "transferred_by_membership_id, reason, transferred_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, '', now());",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(asset_a.id),
                        str(lab_a1.id),
                        str(lab_a1.id),
                        str(member_a.id),
                    ],
                ),
                (
                    "INSERT INTO inventory_balances (id, tenant_id, consumable_id, "
                    "location_id, current_quantity, updated_at) VALUES "
                    "(%s, %s, %s, %s, -1.000, now());",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(consumable_a.id),
                        str(inv_loc.id),
                    ],
                ),
                (
                    "INSERT INTO stock_transactions (id, tenant_id, created_at, "
                    "consumable_id, location_id, transaction_type, delta_quantity, "
                    "balance_after, performed_by_membership_id, reference_note) VALUES "
                    "(%s, %s, now(), %s, %s, 'ISSUE', 0.000, 1.000, %s, '');",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(consumable_a.id),
                        str(inv_loc.id),
                        str(member_a.id),
                    ],
                ),
                (
                    "INSERT INTO purchase_records (id, tenant_id, created_at, "
                    "supplier_id, invoice_reference, purchase_date, quantity, "
                    "total_cost_paise, recorded_by_membership_id) VALUES "
                    "(%s, %s, now(), %s, '', '2026-12-01', 0.000, 100, %s);",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(supplier_a.id),
                        str(member_a.id),
                    ],
                ),
                (
                    "INSERT INTO bookings (id, tenant_id, created_at, updated_at, "
                    "resource_type, laboratory_id, asset_id, "
                    "requested_by_membership_id, starts_at, ends_at, purpose, "
                    "status, impact_flagged) VALUES (%s, %s, now(), now(), "
                    "'LABORATORY', %s, NULL, %s, %s, %s, 'Reversed', 'PENDING', "
                    "false);",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(lab_a1.id),
                        str(member_a.id),
                        t1,
                        t0,
                    ],
                ),
                (
                    "INSERT INTO laboratories (id, tenant_id, created_at, updated_at, "
                    "campus_id, department_id, laboratory_type_id, code, name, "
                    "room_number, capacity, is_bookable, lock_contained_assets, "
                    "status) VALUES (%s, %s, now(), now(), %s, %s, %s, 'BAD-CAP', "
                    "'Bad', '', -1, true, true, 'ACTIVE');",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(campus_a1.id),
                        str(dept_a1.id),
                        str(lab_type.id),
                    ],
                ),
                (
                    "INSERT INTO asset_categories (id, tenant_id, parent_id, name, "
                    "code, requires_calibration, is_active) VALUES "
                    "(%s, %s, %s, 'Self', 'SELF-C', false, true);",
                    [
                        str(self_cat_id := generate_uuid7()),
                        str(tenant_a.id),
                        str(self_cat_id),
                    ],
                ),
                (
                    "INSERT INTO asset_status_history (id, tenant_id, asset_id, "
                    "from_status, to_status, changed_by_membership_id, reason, "
                    "changed_at) VALUES (%s, %s, %s, '', 'ACTIVE', %s, "
                    "'Empty', now());",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(asset_a.id),
                        str(member_a.id),
                    ],
                ),
                (
                    "INSERT INTO maintenance_records (id, tenant_id, ticket_id, "
                    "performed_by_membership_id, work_summary, parts_replaced, "
                    "repair_cost_paise, external_vendor_name, downtime_minutes, "
                    "performed_at) VALUES (%s, %s, %s, %s, 'Bad', '', -1, '', "
                    "0, now());",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(ticket_a.id),
                        str(member_a.id),
                    ],
                ),
                (
                    "INSERT INTO stock_transactions (id, tenant_id, created_at, "
                    "consumable_id, location_id, transaction_type, delta_quantity, "
                    "balance_after, performed_by_membership_id, reference_note) VALUES "
                    "(%s, %s, now(), %s, %s, 'ISSUE', -1.000, -0.001, %s, '');",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(consumable_a.id),
                        str(inv_loc.id),
                        str(member_a.id),
                    ],
                ),
                (
                    "INSERT INTO purchase_records (id, tenant_id, created_at, "
                    "supplier_id, invoice_reference, purchase_date, quantity, "
                    "total_cost_paise, recorded_by_membership_id) VALUES "
                    "(%s, %s, now(), %s, '', '2026-12-01', 1.000, -1, %s);",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(supplier_a.id),
                        str(member_a.id),
                    ],
                ),
                (
                    "INSERT INTO import_jobs (id, tenant_id, created_at, import_type, "
                    "source_file_id, initiated_by_membership_id, status, total_rows, "
                    "valid_rows, imported_rows, failed_rows, error_summary) VALUES "
                    "(%s, %s, now(), 'ASSETS', %s, %s, 'VALIDATING', 0, 0, -1, "
                    "0, '{}');",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(file_a.id),
                        str(member_a.id),
                    ],
                ),
                (
                    "INSERT INTO calibration_records (id, tenant_id, created_at, "
                    "asset_id, certificate_number, calibrated_at, next_due_date, "
                    "result, cost_paise, is_latest, recorded_by_membership_id, notes) "
                    "VALUES (%s, %s, now(), %s, '', '2026-12-10', '2026-12-01', "
                    "'PASS', 0, false, %s, '');",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(asset_a.id),
                        str(member_a.id),
                    ],
                ),
            ):
                with (
                    pytest.raises((IntegrityError, DatabaseError)),
                    transaction.atomic(),
                    connection.cursor() as cursor,
                ):
                    cursor.execute(bad_sql, params)

            # Representative per-tenant UNIQUE constraints enforced by PG16
            with pytest.raises(IntegrityError), transaction.atomic():
                Laboratory.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=campus_a1.id,
                    department_id=dept_a1.id,
                    laboratory_type_id=lab_type.id,
                    code="ECE-01",
                    name="Duplicate Lab Code",
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                Asset.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=campus_a1.id,
                    department_id=dept_a1.id,
                    laboratory_id=lab_a1.id,
                    category_id=cat_child.id,
                    asset_code="AST-001",
                    name="Duplicate Asset Code",
                    qr_identifier=f"m42-qr-dup-code-{tag}",
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                MaintenanceTicket.objects.create(
                    tenant_id=tenant_a.id,
                    asset_id=asset_a.id,
                    laboratory_id=lab_a1.id,
                    ticket_number="MNT-2026-0001",
                    title="Dup ticket",
                    description="Dup",
                    reported_by_membership_id=member_a.id,
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                Consumable.objects.create(
                    tenant_id=tenant_a.id,
                    category_id=inv_cat.id,
                    sku="CHM-ISO-1L",
                    name="Duplicate SKU",
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                InventoryBalance.objects.create(
                    tenant_id=tenant_a.id,
                    consumable_id=consumable_a.id,
                    location_id=inv_loc.id,
                    current_quantity=Decimal("1.000"),
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                AssetDocument.objects.create(
                    tenant_id=tenant_a.id,
                    asset_id=asset_a.id,
                    file_record_id=file_a.id,
                    title="Duplicate Doc Link",
                )

            # fk_asset_status_history_changed_by ON DELETE RESTRICT isolation
            temp_hist_user = User.objects.create_user(
                email=f"m42-hist-actor-{tag}@labops.internal",
                password="HistActor!2026",
                full_name="History Actor",
            )
            temp_hist_member = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=temp_hist_user,
                primary_campus_id=campus_a1.id,
                primary_department_id=dept_a1.id,
            )
            AssetStatusHistory.objects.create(
                tenant_id=tenant_a.id,
                asset_id=asset_a.id,
                from_status=AssetOperationalStatus.ACTIVE,
                to_status=AssetOperationalStatus.ACTIVE,
                changed_by_membership_id=temp_hist_member.id,
                reason="FK restrict test",
            )
            with pytest.raises(IntegrityError), transaction.atomic():
                temp_hist_member.delete()

            # Cross-module FK actions on ResearchProject
            with pytest.raises(IntegrityError), transaction.atomic():
                proj_a1.delete()  # blocked by StockTransaction ON DELETE RESTRICT
            proj_a2.delete()  # Booking uses ON DELETE SET NULL (research_project_id)
            bkg_asset.refresh_from_db()
            assert bkg_asset.research_project_id is None
            assert bkg_asset.tenant_id == tenant_a.id

            # Immutable history protections (5 strict tables + calibration_records)
            for imm_tbl, imm_id, upd_col, upd_val in (
                ("asset_transfers", transfer_a.id, "reason", "Tampered"),
                ("asset_status_history", hist_a.id, "reason", "Tampered"),
                ("maintenance_records", maint_rec.id, "work_summary", "Tampered"),
                ("stock_transactions", stock_tx_a.id, "reference_note", "Tampered"),
                ("booking_approvals", bkg_app.id, "remarks", "Tampered"),
                ("calibration_records", cal_1.id, "result", "FAIL"),
            ):
                upd_stmt = sql.SQL("UPDATE {} SET {} = %s WHERE id = %s;").format(
                    sql.Identifier(imm_tbl), sql.Identifier(upd_col)
                )
                del_stmt = sql.SQL("DELETE FROM {} WHERE id = %s;").format(
                    sql.Identifier(imm_tbl)
                )
                with (
                    pytest.raises(DatabaseError),
                    transaction.atomic(),
                    connection.cursor() as cursor,
                ):
                    cursor.execute(upd_stmt, [upd_val, str(imm_id)])
                with (
                    pytest.raises(DatabaseError),
                    transaction.atomic(),
                    connection.cursor() as cursor,
                ):
                    cursor.execute(del_stmt, [str(imm_id)])

            # calibration_records trigger & column privileges block resurrection,
            # FALSE -> FALSE updates, mixed-column mutations, and bulk_update
            with (
                pytest.raises(DatabaseError, match="only is_latest TRUE -> FALSE"),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute(
                    "UPDATE calibration_records SET is_latest = true WHERE id = %s;",
                    [str(cal_1.id)],
                )
            with (
                pytest.raises(DatabaseError, match="only is_latest TRUE -> FALSE"),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute(
                    "UPDATE calibration_records SET is_latest = false WHERE id = %s;",
                    [str(cal_1.id)],
                )
            with (
                pytest.raises(DatabaseError),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute(
                    "UPDATE calibration_records SET is_latest = false, "
                    "result = 'FAIL' WHERE id = %s;",
                    [str(cal_2_a.id)],
                )
            with pytest.raises(AppendOnlyViolationError):
                CalibrationRecord.objects.bulk_update([cal_2_a], ["is_latest"])

            # ON DELETE RESTRICT on asset with operational history vs CASCADE on doc
            with pytest.raises(IntegrityError), transaction.atomic():
                asset_a.delete()

            scratch_asset = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a1.id,
                department_id=dept_a1.id,
                laboratory_id=lab_a1.id,
                category_id=cat_child.id,
                asset_code="AST-SCRATCH",
                name="Draft Doc Asset",
                qr_identifier=f"m42-qr-scratch-{tag}",
            )
            AssetDocument.objects.create(
                tenant_id=tenant_a.id,
                asset_id=scratch_asset.id,
                file_record_id=file_a.id,
                title="Draft spec",
            )
            scratch_asset.delete()
            assert AssetDocument.objects.filter(asset_id=scratch_asset.id).count() == 0

        # Concurrent ASSET & LABORATORY booking approval races behind Barrier(2)
        _run_concurrent_booking_race(tenant_a.id, race_1.id, race_2.id)
        _run_concurrent_booking_race(tenant_a.id, lab_race_1.id, lab_race_2.id)

        # 3. Tenant B isolation across ALL 25 tables, RLS WITH CHECK & cross-tenant DML
        with tenant_context(tenant_b.id):
            for tbl in ALL_LABOPS_TABLE_NAMES:
                _assert_table_count(tbl, 0)

            campus_b = Campus.objects.create(
                tenant_id=tenant_b.id, name="Beta Main", code="MAIN", is_default=True
            )
            dept_b = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=campus_b.id, name="Chem", code="CHE"
            )
            member_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=user_b,
                primary_campus_id=campus_b.id,
                primary_department_id=dept_b.id,
            )
            member_b2 = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=user_b2,
                primary_campus_id=campus_b.id,
                primary_department_id=dept_b.id,
            )
            file_b = FileRecord.objects.create(
                tenant_id=tenant_b.id,
                module=DocumentModule.LABOPS,
                original_filename="beta-manual.pdf",
                s3_key=f"tenants/{tenant_b.id}/labops/beta-{tag}.pdf",
                mime_type="application/pdf",
                size_bytes=512,
                uploaded_by_membership_id=member_b.id,
            )
            proj_b = ResearchProject.objects.create(
                tenant_id=tenant_b.id,
                campus_id=campus_b.id,
                department_id=dept_b.id,
                project_code="RES-B-1",
                title="Beta Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                created_by_membership_id=member_b.id,
                status=ResearchProjectStatus.APPROVED,
            )
            lab_type_b = LaboratoryType.objects.create(
                tenant_id=tenant_b.id, name="Beta Optics", code="INST"
            )
            lab_b = Laboratory.objects.create(
                tenant_id=tenant_b.id,
                campus_id=campus_b.id,
                department_id=dept_b.id,
                laboratory_type_id=lab_type_b.id,
                code="ECE-01",
                name="Beta Lab",
            )
            lab_b2 = Laboratory.objects.create(
                tenant_id=tenant_b.id,
                campus_id=campus_b.id,
                department_id=dept_b.id,
                laboratory_type_id=lab_type_b.id,
                code="ECE-02",
                name="Beta Annex Lab",
            )
            cat_b = AssetCategory.objects.create(
                tenant_id=tenant_b.id, name="Scopes", code="SCOPE"
            )
            supplier_b = Supplier.objects.create(
                tenant_id=tenant_b.id, name="Beta Instruments"
            )

            # Same tenant_code/asset_code permitted in Tenant B; global QR blocked
            with pytest.raises(IntegrityError), transaction.atomic():
                Asset.objects.create(
                    tenant_id=tenant_b.id,
                    campus_id=campus_b.id,
                    department_id=dept_b.id,
                    laboratory_id=lab_b.id,
                    category_id=cat_b.id,
                    asset_code="AST-001",
                    name="Duplicate QR Attempt",
                    qr_identifier=f"m42-qr-a1-{tag}",
                )

            asset_b = Asset.objects.create(
                tenant_id=tenant_b.id,
                campus_id=campus_b.id,
                department_id=dept_b.id,
                laboratory_id=lab_b.id,
                category_id=cat_b.id,
                supplier_id=supplier_b.id,
                asset_code="AST-001",
                name="Beta DSO",
                qr_identifier=f"m42-qr-b1-{tag}",
                booking_mode=AssetBookingMode.EXCLUSIVE_INDEPENDENT,
                created_by_membership_id=member_b.id,
            )
            assert asset_b.asset_code == "AST-001"
            assert asset_b.booking_mode == AssetBookingMode.EXCLUSIVE_INDEPENDENT

            # Populate remaining LabOps tables in Tenant B & check isolated counts
            AssetDocument.objects.create(
                tenant_id=tenant_b.id,
                asset_id=asset_b.id,
                file_record_id=file_b.id,
                title="Beta manual",
            )
            AssetAssignment.objects.create(
                tenant_id=tenant_b.id,
                asset_id=asset_b.id,
                assignee_membership_id=member_b.id,
            )
            AssetTransfer.objects.create(
                tenant_id=tenant_b.id,
                asset_id=asset_b.id,
                from_laboratory_id=lab_b.id,
                to_laboratory_id=lab_b2.id,
                transferred_by_membership_id=member_b.id,
                reason="Beta move",
            )
            AssetStatusHistory.objects.create(
                tenant_id=tenant_b.id,
                asset_id=asset_b.id,
                to_status=AssetOperationalStatus.ACTIVE,
                changed_by_membership_id=member_b.id,
                reason="Beta init",
            )
            ticket_b = MaintenanceTicket.objects.create(
                tenant_id=tenant_b.id,
                asset_id=asset_b.id,
                laboratory_id=lab_b.id,
                ticket_number="MNT-2026-0001",
                title="Beta check",
                description="Beta fault",
                reported_by_membership_id=member_b.id,
            )
            MaintenanceAssignment.objects.create(
                tenant_id=tenant_b.id,
                ticket_id=ticket_b.id,
                technician_membership_id=member_b.id,
                assigned_by_membership_id=member_b.id,
                is_current=True,
            )
            maint_rec_b = MaintenanceRecord.objects.create(
                tenant_id=tenant_b.id,
                ticket_id=ticket_b.id,
                performed_by_membership_id=member_b.id,
                work_summary="Beta fix",
            )
            MaintenanceAttachment.objects.create(
                tenant_id=tenant_b.id,
                ticket_id=ticket_b.id,
                maintenance_record_id=maint_rec_b.id,
                file_record_id=file_b.id,
            )
            prov_b = CalibrationProvider.objects.create(
                tenant_id=tenant_b.id, name="Beta Calib"
            )
            CalibrationRecord.objects.create(
                tenant_id=tenant_b.id,
                asset_id=asset_b.id,
                provider_id=prov_b.id,
                calibrated_at=date(2026, 12, 2),
                recorded_by_membership_id=member_b.id,
            )
            inv_cat_b = InventoryCategory.objects.create(
                tenant_id=tenant_b.id, name="Beta Chem", code="REAG"
            )
            consumable_b = Consumable.objects.create(
                tenant_id=tenant_b.id,
                category_id=inv_cat_b.id,
                sku="CHM-ISO-1L",
                name="Beta IPA",
            )
            inv_loc_b = InventoryLocation.objects.create(
                tenant_id=tenant_b.id,
                campus_id=campus_b.id,
                department_id=dept_b.id,
                laboratory_id=lab_b.id,
                name="Beta Cabinet",
                code="CAB-1",
            )
            InventoryBalance.objects.create(
                tenant_id=tenant_b.id,
                consumable_id=consumable_b.id,
                location_id=inv_loc_b.id,
                current_quantity=Decimal("4.000"),
            )
            purch_b = PurchaseRecord.objects.create(
                tenant_id=tenant_b.id,
                supplier_id=supplier_b.id,
                consumable_id=consumable_b.id,
                purchase_date=date(2026, 12, 1),
                quantity=Decimal("4.000"),
                total_cost_paise=1000,
                recorded_by_membership_id=member_b.id,
            )
            stx_b = StockTransaction.objects.create(
                tenant_id=tenant_b.id,
                consumable_id=consumable_b.id,
                location_id=inv_loc_b.id,
                transaction_type=StockTransactionType.RECEIPT,
                delta_quantity=Decimal("4.000"),
                balance_after=Decimal("4.000"),
                research_project_id=proj_b.id,
                purchase_record_id=purch_b.id,
                performed_by_membership_id=member_b.id,
            )
            StockAdjustment.objects.create(
                tenant_id=tenant_b.id,
                consumable_id=consumable_b.id,
                location_id=inv_loc_b.id,
                adjustment_quantity=Decimal("-0.500"),
                reason_code="VAR",
                justification="Beta check",
                status=StockAdjustmentStatus.APPROVED,
                requested_by_membership_id=member_b.id,
                approved_by_membership_id=member_b2.id,
                stock_transaction_id=stx_b.id,
            )
            bkg_b = Booking.objects.create(
                tenant_id=tenant_b.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset_b.id,
                research_project_id=proj_b.id,
                requested_by_membership_id=member_b.id,
                starts_at=t0,
                ends_at=t1,
                purpose="Beta run",
                status=BookingStatus.APPROVED,
            )
            BookingApproval.objects.create(
                tenant_id=tenant_b.id,
                booking_id=bkg_b.id,
                decided_by_membership_id=member_b.id,
                decision=BookingApprovalDecision.APPROVED,
            )
            ImportJob.objects.create(
                tenant_id=tenant_b.id,
                source_file_id=file_b.id,
                initiated_by_membership_id=member_b.id,
            )

            expected_b_counts = dict.fromkeys(ALL_LABOPS_TABLE_NAMES, 1)
            expected_b_counts["laboratories"] = 2
            for tbl, exp_cnt in expected_b_counts.items():
                _assert_table_count(tbl, exp_cnt)

            # Raw SQL INSERT targeting Tenant A rejected by RLS WITH CHECK in Tenant B
            for ins_sql, ins_params in (
                (
                    "INSERT INTO laboratory_types "
                    "(id, tenant_id, name, code, description, is_active) "
                    "VALUES (%s, %s, 'Spoof', 'SPF', '', true);",
                    [str(generate_uuid7()), str(tenant_a.id)],
                ),
                (
                    "INSERT INTO assets (id, tenant_id, created_at, updated_at, "
                    "campus_id, department_id, laboratory_id, category_id, asset_code, "
                    "name, manufacturer, model_number, serial_number, condition, "
                    "operational_status, qr_identifier, is_bookable, booking_mode, "
                    "specifications) VALUES (%s, %s, now(), now(), %s, %s, %s, %s, "
                    "'SPF-1', 'Spoof', '', '', '', 'GOOD', 'ACTIVE', %s, true, "
                    "'FOLLOW_LAB_LOCK', '');",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(campus_a1.id),
                        str(dept_a1.id),
                        str(lab_a1.id),
                        str(cat_child.id),
                        f"m42-qr-spoof-{tag}",
                    ],
                ),
                (
                    "INSERT INTO bookings (id, tenant_id, created_at, updated_at, "
                    "resource_type, asset_id, requested_by_membership_id, starts_at, "
                    "ends_at, purpose, status, impact_flagged) VALUES (%s, %s, now(), "
                    "now(), 'ASSET', %s, %s, %s, %s, 'Spoof', 'PENDING', false);",
                    [
                        str(generate_uuid7()),
                        str(tenant_a.id),
                        str(asset_a.id),
                        str(member_a.id),
                        t0,
                        t1,
                    ],
                ),
            ):
                with (
                    pytest.raises(DatabaseError),
                    transaction.atomic(),
                    connection.cursor() as cursor,
                ):
                    cursor.execute(ins_sql, ins_params)

            # Cross-tenant composite FKs rejected by PG16
            with pytest.raises((IntegrityError, DatabaseError)), transaction.atomic():
                Laboratory.objects.create(
                    tenant_id=tenant_b.id,
                    campus_id=campus_b.id,
                    department_id=dept_b.id,
                    laboratory_type_id=lab_type.id,
                    code="CROSS-TYPE",
                    name="Foreign LabType",
                )
            with pytest.raises((IntegrityError, DatabaseError)), transaction.atomic():
                AssetDocument.objects.create(
                    tenant_id=tenant_b.id,
                    asset_id=asset_b.id,
                    file_record_id=file_a.id,
                    title="Cross-tenant file",
                )
            with pytest.raises((IntegrityError, DatabaseError)), transaction.atomic():
                Booking.objects.create(
                    tenant_id=tenant_b.id,
                    resource_type=BookingResourceType.ASSET,
                    asset_id=asset_b.id,
                    research_project_id=proj_a1.id,
                    requested_by_membership_id=member_b.id,
                    starts_at=t0,
                    ends_at=t1,
                    purpose="Cross-tenant project",
                )
            with pytest.raises((IntegrityError, DatabaseError)), transaction.atomic():
                StockTransaction.objects.create(
                    tenant_id=tenant_b.id,
                    consumable_id=consumable_a.id,
                    location_id=inv_loc.id,
                    transaction_type=StockTransactionType.RECEIPT,
                    delta_quantity=Decimal("1.000"),
                    balance_after=Decimal("1.000"),
                    performed_by_membership_id=member_b.id,
                )

            # Cross-tenant UPDATE & DELETE (rowcount == 0) across all 19 mutable tables
            # plus calibration_records is_latest supersession probe
            with connection.cursor() as cursor:
                for tbl, row_id, col, upd_val in (
                    ("laboratory_types", lab_type.id, "name", "Hacked"),
                    ("laboratories", lab_a1.id, "name", "Hacked"),
                    ("asset_categories", cat_child.id, "name", "Hacked"),
                    ("assets", asset_a.id, "name", "Hacked"),
                    ("asset_documents", asset_doc_a.id, "title", "Hacked"),
                    ("asset_assignments", assign_2_a.id, "notes", "Hacked"),
                    ("maintenance_tickets", ticket_a.id, "title", "Hacked"),
                    ("maintenance_assignments", maint_assign_2_a.id, "notes", "Hacked"),
                    ("maintenance_attachments", maint_att_a.id, "caption", "Hacked"),
                    ("calibration_providers", provider_a.id, "name", "Hacked"),
                    ("inventory_categories", inv_cat.id, "name", "Hacked"),
                    ("consumables", consumable_a.id, "name", "Hacked"),
                    ("inventory_locations", inv_loc.id, "name", "Hacked"),
                    (
                        "inventory_balances",
                        inv_bal_a.id,
                        "current_quantity",
                        Decimal("99.000"),
                    ),
                    ("stock_adjustments", stock_adj_a.id, "justification", "Hacked"),
                    ("suppliers", supplier_a.id, "name", "Hacked"),
                    ("purchase_records", purchase_a.id, "invoice_reference", "HACK-99"),
                    ("bookings", bkg_asset.id, "purpose", "Hacked"),
                    ("import_jobs", import_job_a.id, "import_type", "HACKED"),
                ):
                    upd_q = sql.SQL("UPDATE {} SET {} = %s WHERE id = %s;").format(
                        sql.Identifier(tbl), sql.Identifier(col)
                    )
                    del_q = sql.SQL("DELETE FROM {} WHERE id = %s;").format(
                        sql.Identifier(tbl)
                    )
                    cursor.execute(upd_q, [upd_val, str(row_id)])
                    assert cursor.rowcount == 0
                    cursor.execute(del_q, [str(row_id)])
                    assert cursor.rowcount == 0

                cursor.execute(
                    "UPDATE calibration_records SET is_latest = false WHERE id = %s;",
                    [str(cal_2_a.id)],
                )
                assert cursor.rowcount == 0

        # Confirm Tenant A state remained 100% isolated from Tenant B actions
        with tenant_context(tenant_a.id):
            cal_2_a.refresh_from_db()
            assert cal_2_a.is_latest is True
            asset_a.refresh_from_db()
            assert asset_a.name == "DSO 200MHz"
            assert Asset.objects.filter(id=asset_b.id).count() == 0
