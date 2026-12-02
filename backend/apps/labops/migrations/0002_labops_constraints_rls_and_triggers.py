"""LabOps composite FKs, btree_gist booking exclusions, immutability & FORCE RLS."""

from __future__ import annotations

from django.db import migrations

from apps.core.sql_migrations import (
    composite_fk_runsql,
    immutable_audit_trigger_runsql,
    tenant_fk_runsql,
    tier3_rls_runsql,
)

_ENSURE_EXTENSIONS_AND_IMMUTABLE_FN_SQL = """
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'btree_gist') THEN
        CREATE EXTENSION IF NOT EXISTS btree_gist;
    END IF;
END
$$;

CREATE OR REPLACE FUNCTION prevent_immutable_mutation()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
BEGIN
    RAISE EXCEPTION 'Table % is append-only; UPDATE and DELETE are prohibited',
        TG_TABLE_NAME
        USING ERRCODE = 'restrict_violation';
END;
$$;
ALTER FUNCTION prevent_immutable_mutation() OWNER TO labops_migrator;
""".strip()

_BOOKINGS_TIME_SLOT_AND_EXCLUSIONS_SQL = """
ALTER TABLE bookings
    ADD COLUMN time_slot TSTZRANGE
    GENERATED ALWAYS AS (tstzrange(starts_at, ends_at, '[)')) STORED;

ALTER TABLE bookings
    ADD CONSTRAINT excl_bookings_asset_overlap
    EXCLUDE USING gist (
        tenant_id WITH =,
        asset_id WITH =,
        time_slot WITH &&
    )
    WHERE (asset_id IS NOT NULL AND status IN ('APPROVED', 'CHECKED_IN'));

ALTER TABLE bookings
    ADD CONSTRAINT excl_bookings_lab_overlap
    EXCLUDE USING gist (
        tenant_id WITH =,
        laboratory_id WITH =,
        time_slot WITH &&
    )
    WHERE (laboratory_id IS NOT NULL AND status IN ('APPROVED', 'CHECKED_IN'));
""".strip()

_BOOKINGS_TIME_SLOT_AND_EXCLUSIONS_REVERSE_SQL = """
ALTER TABLE bookings DROP CONSTRAINT IF EXISTS excl_bookings_lab_overlap;
ALTER TABLE bookings DROP CONSTRAINT IF EXISTS excl_bookings_asset_overlap;
ALTER TABLE bookings DROP COLUMN IF EXISTS time_slot;
""".strip()

_CALIBRATION_IMMUTABILITY_SQL = """
REVOKE DELETE ON calibration_records FROM labops_app;
REVOKE UPDATE ON calibration_records FROM labops_app;
GRANT UPDATE (is_latest) ON calibration_records TO labops_app;

CREATE OR REPLACE FUNCTION guard_calibration_record_immutability()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'calibration_records are append-only; DELETE is prohibited'
            USING ERRCODE = 'restrict_violation';
    END IF;

    IF OLD.is_latest IS DISTINCT FROM TRUE
       OR NEW.is_latest IS DISTINCT FROM FALSE THEN
        RAISE EXCEPTION
            'calibration_records: only is_latest TRUE -> FALSE is allowed'
            USING ERRCODE = 'restrict_violation';
    END IF;

    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.asset_id IS DISTINCT FROM OLD.asset_id
       OR NEW.provider_id IS DISTINCT FROM OLD.provider_id
       OR NEW.certificate_number IS DISTINCT FROM OLD.certificate_number
       OR NEW.certificate_file_id IS DISTINCT FROM OLD.certificate_file_id
       OR NEW.calibrated_at IS DISTINCT FROM OLD.calibrated_at
       OR NEW.next_due_date IS DISTINCT FROM OLD.next_due_date
       OR NEW.result IS DISTINCT FROM OLD.result
       OR NEW.cost_paise IS DISTINCT FROM OLD.cost_paise
       OR NEW.recorded_by_membership_id IS DISTINCT FROM OLD.recorded_by_membership_id
       OR NEW.notes IS DISTINCT FROM OLD.notes
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'calibration_records historical attributes are immutable'
            USING ERRCODE = 'restrict_violation';
    END IF;

    RETURN NEW;
END;
$$;

ALTER FUNCTION guard_calibration_record_immutability() OWNER TO labops_migrator;

CREATE TRIGGER trg_calibration_records_immutable
    BEFORE UPDATE OR DELETE ON calibration_records
    FOR EACH ROW EXECUTE FUNCTION guard_calibration_record_immutability();
""".strip()

_CALIBRATION_IMMUTABILITY_REVERSE_SQL = """
DROP TRIGGER IF EXISTS trg_calibration_records_immutable ON calibration_records;
DROP FUNCTION IF EXISTS guard_calibration_record_immutability();
REVOKE UPDATE (is_latest) ON calibration_records FROM labops_app;
GRANT UPDATE, DELETE ON calibration_records TO labops_app;
""".strip()


def _strict_append_only_ops(
    table_name: str,
) -> list[migrations.RunSQL]:
    """Revoke UPDATE/DELETE, attach immutable trigger & enable SELECT/INSERT RLS."""
    return [
        migrations.RunSQL(
            sql=f"REVOKE UPDATE, DELETE ON {table_name} FROM labops_app;",
            reverse_sql=f"GRANT UPDATE, DELETE ON {table_name} TO labops_app;",
        ),
        immutable_audit_trigger_runsql(
            table_name, trigger_name=f"trg_{table_name}_immutable"
        ),
        tier3_rls_runsql(table_name, for_actions=("SELECT", "INSERT")),
    ]


_COMPOSITE_FK_SPECS: tuple[
    tuple[str, str, tuple[str, ...], str, tuple[str, ...], str], ...
] = (
    # §4.2 laboratories
    (
        "laboratories",
        "fk_laboratories_department",
        ("tenant_id", "campus_id", "department_id"),
        "departments",
        ("tenant_id", "campus_id", "id"),
        "RESTRICT",
    ),
    (
        "laboratories",
        "fk_laboratories_type",
        ("tenant_id", "laboratory_type_id"),
        "laboratory_types",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "laboratories",
        "fk_laboratories_incharge",
        ("tenant_id", "incharge_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "SET NULL (incharge_membership_id)",
    ),
    # §4.3 asset_categories
    (
        "asset_categories",
        "fk_asset_categories_parent",
        ("tenant_id", "parent_id"),
        "asset_categories",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.4 assets
    (
        "assets",
        "fk_assets_laboratory_hierarchy",
        ("tenant_id", "campus_id", "department_id", "laboratory_id"),
        "laboratories",
        ("tenant_id", "campus_id", "department_id", "id"),
        "RESTRICT",
    ),
    (
        "assets",
        "fk_assets_category",
        ("tenant_id", "category_id"),
        "asset_categories",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "assets",
        "fk_assets_supplier",
        ("tenant_id", "supplier_id"),
        "suppliers",
        ("tenant_id", "id"),
        "SET NULL (supplier_id)",
    ),
    (
        "assets",
        "fk_assets_created_by",
        ("tenant_id", "created_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "SET NULL (created_by_membership_id)",
    ),
    # §4.5 asset_documents
    (
        "asset_documents",
        "fk_asset_documents_asset",
        ("tenant_id", "asset_id"),
        "assets",
        ("tenant_id", "id"),
        "CASCADE",
    ),
    (
        "asset_documents",
        "fk_asset_documents_file",
        ("tenant_id", "file_record_id"),
        "file_records",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.6 asset_assignments
    (
        "asset_assignments",
        "fk_asset_assignments_asset",
        ("tenant_id", "asset_id"),
        "assets",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "asset_assignments",
        "fk_asset_assignments_assignee",
        ("tenant_id", "assignee_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "asset_assignments",
        "fk_asset_assignments_assigned_by",
        ("tenant_id", "assigned_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "SET NULL (assigned_by_membership_id)",
    ),
    # §4.7 asset_transfers
    (
        "asset_transfers",
        "fk_asset_transfers_asset",
        ("tenant_id", "asset_id"),
        "assets",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "asset_transfers",
        "fk_asset_transfers_from_lab",
        ("tenant_id", "from_laboratory_id"),
        "laboratories",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "asset_transfers",
        "fk_asset_transfers_to_lab",
        ("tenant_id", "to_laboratory_id"),
        "laboratories",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "asset_transfers",
        "fk_asset_transfers_by",
        ("tenant_id", "transferred_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.8 asset_status_history
    (
        "asset_status_history",
        "fk_asset_status_history_asset",
        ("tenant_id", "asset_id"),
        "assets",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "asset_status_history",
        "fk_asset_status_history_changed_by",
        ("tenant_id", "changed_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.9 maintenance_tickets
    (
        "maintenance_tickets",
        "fk_maint_tickets_asset",
        ("tenant_id", "asset_id"),
        "assets",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "maintenance_tickets",
        "fk_maint_tickets_lab",
        ("tenant_id", "laboratory_id"),
        "laboratories",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "maintenance_tickets",
        "fk_maint_tickets_reported_by",
        ("tenant_id", "reported_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.10 maintenance_assignments
    (
        "maintenance_assignments",
        "fk_maint_assignments_ticket",
        ("tenant_id", "ticket_id"),
        "maintenance_tickets",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "maintenance_assignments",
        "fk_maint_assignments_tech",
        ("tenant_id", "technician_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "maintenance_assignments",
        "fk_maint_assignments_by",
        ("tenant_id", "assigned_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.11 maintenance_records
    (
        "maintenance_records",
        "fk_maint_records_ticket",
        ("tenant_id", "ticket_id"),
        "maintenance_tickets",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "maintenance_records",
        "fk_maint_records_by",
        ("tenant_id", "performed_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.12 maintenance_attachments
    (
        "maintenance_attachments",
        "fk_maint_attachments_ticket",
        ("tenant_id", "ticket_id"),
        "maintenance_tickets",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "maintenance_attachments",
        "fk_maint_attachments_record",
        ("tenant_id", "maintenance_record_id"),
        "maintenance_records",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "maintenance_attachments",
        "fk_maint_attachments_file",
        ("tenant_id", "file_record_id"),
        "file_records",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.14 calibration_records
    (
        "calibration_records",
        "fk_calib_records_asset",
        ("tenant_id", "asset_id"),
        "assets",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "calibration_records",
        "fk_calib_records_provider",
        ("tenant_id", "provider_id"),
        "calibration_providers",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "calibration_records",
        "fk_calib_records_cert_file",
        ("tenant_id", "certificate_file_id"),
        "file_records",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "calibration_records",
        "fk_calib_records_recorded_by",
        ("tenant_id", "recorded_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.16 consumables
    (
        "consumables",
        "fk_consumables_category",
        ("tenant_id", "category_id"),
        "inventory_categories",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.17 inventory_locations
    (
        "inventory_locations",
        "fk_inv_locations_campus",
        ("tenant_id", "campus_id"),
        "campuses",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "inventory_locations",
        "fk_inv_locations_department",
        ("tenant_id", "campus_id", "department_id"),
        "departments",
        ("tenant_id", "campus_id", "id"),
        "RESTRICT",
    ),
    (
        "inventory_locations",
        "fk_inv_locations_laboratory",
        ("tenant_id", "laboratory_id"),
        "laboratories",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.18 inventory_balances
    (
        "inventory_balances",
        "fk_inv_balances_consumable",
        ("tenant_id", "consumable_id"),
        "consumables",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "inventory_balances",
        "fk_inv_balances_location",
        ("tenant_id", "location_id"),
        "inventory_locations",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.22 purchase_records
    (
        "purchase_records",
        "fk_purchase_records_supplier",
        ("tenant_id", "supplier_id"),
        "suppliers",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "purchase_records",
        "fk_purchase_records_consumable",
        ("tenant_id", "consumable_id"),
        "consumables",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "purchase_records",
        "fk_purchase_records_asset",
        ("tenant_id", "asset_id"),
        "assets",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "purchase_records",
        "fk_purchase_records_file",
        ("tenant_id", "invoice_file_id"),
        "file_records",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "purchase_records",
        "fk_purchase_records_recorded_by",
        ("tenant_id", "recorded_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.19 stock_transactions
    (
        "stock_transactions",
        "fk_stock_tx_consumable",
        ("tenant_id", "consumable_id"),
        "consumables",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "stock_transactions",
        "fk_stock_tx_location",
        ("tenant_id", "location_id"),
        "inventory_locations",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "stock_transactions",
        "fk_stock_tx_research_project",
        ("tenant_id", "research_project_id"),
        "research_projects",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "stock_transactions",
        "fk_stock_tx_purchase",
        ("tenant_id", "purchase_record_id"),
        "purchase_records",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "stock_transactions",
        "fk_stock_tx_performed_by",
        ("tenant_id", "performed_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.20 stock_adjustments
    (
        "stock_adjustments",
        "fk_stock_adj_consumable",
        ("tenant_id", "consumable_id"),
        "consumables",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "stock_adjustments",
        "fk_stock_adj_location",
        ("tenant_id", "location_id"),
        "inventory_locations",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "stock_adjustments",
        "fk_stock_adj_requested_by",
        ("tenant_id", "requested_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "stock_adjustments",
        "fk_stock_adj_approved_by",
        ("tenant_id", "approved_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "SET NULL (approved_by_membership_id)",
    ),
    (
        "stock_adjustments",
        "fk_stock_adj_stock_tx",
        ("tenant_id", "stock_transaction_id"),
        "stock_transactions",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.23 bookings
    (
        "bookings",
        "fk_bookings_laboratory",
        ("tenant_id", "laboratory_id"),
        "laboratories",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "bookings",
        "fk_bookings_asset",
        ("tenant_id", "asset_id"),
        "assets",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "bookings",
        "fk_bookings_research_project",
        ("tenant_id", "research_project_id"),
        "research_projects",
        ("tenant_id", "id"),
        "SET NULL (research_project_id)",
    ),
    (
        "bookings",
        "fk_bookings_requested_by",
        ("tenant_id", "requested_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.24 booking_approvals
    (
        "booking_approvals",
        "fk_booking_approvals_booking",
        ("tenant_id", "booking_id"),
        "bookings",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "booking_approvals",
        "fk_booking_approvals_decided_by",
        ("tenant_id", "decided_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §4.25 import_jobs
    (
        "import_jobs",
        "fk_import_jobs_source_file",
        ("tenant_id", "source_file_id"),
        "file_records",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "import_jobs",
        "fk_import_jobs_error_file",
        ("tenant_id", "error_report_file_id"),
        "file_records",
        ("tenant_id", "id"),
        "SET NULL (error_report_file_id)",
    ),
    (
        "import_jobs",
        "fk_import_jobs_initiated_by",
        ("tenant_id", "initiated_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
)

_ALL_LABOPS_TABLES: tuple[str, ...] = (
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

_STRICT_APPEND_ONLY_TABLES: tuple[str, ...] = (
    "asset_transfers",
    "asset_status_history",
    "maintenance_records",
    "stock_transactions",
    "booking_approvals",
)

_MUTABLE_LABOPS_TABLES: tuple[str, ...] = tuple(
    t
    for t in _ALL_LABOPS_TABLES
    if t not in _STRICT_APPEND_ONLY_TABLES and t != "calibration_records"
)


class Migration(migrations.Migration):
    """Add LabOps composite FKs, btree_gist exclusions, immutability & FORCE RLS."""

    dependencies = [
        ("labops", "0001_initial"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
        ("documents", "0002_file_records_constraints_and_rls"),
        ("researchops", "0002_research_project_constraints_rls"),
        ("audit", "0002_audit_constraints_rls_and_triggers"),
    ]

    operations = [
        migrations.RunSQL(
            sql=_ENSURE_EXTENSIONS_AND_IMMUTABLE_FN_SQL,
            reverse_sql=migrations.RunSQL.noop,
        ),
        *[
            tenant_fk_runsql(table_name, f"fk_{table_name}_tenant")
            for table_name in _ALL_LABOPS_TABLES
        ],
        *[
            composite_fk_runsql(
                table_name=tbl,
                constraint_name=cname,
                columns=cols,
                ref_table=ref_tbl,
                ref_columns=ref_cols,
                on_delete=on_del,
            )
            for tbl, cname, cols, ref_tbl, ref_cols, on_del in _COMPOSITE_FK_SPECS
        ],
        migrations.RunSQL(
            sql=_BOOKINGS_TIME_SLOT_AND_EXCLUSIONS_SQL,
            reverse_sql=_BOOKINGS_TIME_SLOT_AND_EXCLUSIONS_REVERSE_SQL,
        ),
        *[tier3_rls_runsql(table_name) for table_name in _MUTABLE_LABOPS_TABLES],
        *[
            op
            for table_name in _STRICT_APPEND_ONLY_TABLES
            for op in _strict_append_only_ops(table_name)
        ],
        migrations.RunSQL(
            sql=_CALIBRATION_IMMUTABILITY_SQL,
            reverse_sql=_CALIBRATION_IMMUTABILITY_REVERSE_SQL,
        ),
        tier3_rls_runsql(
            "calibration_records",
            for_actions=("SELECT", "INSERT", "UPDATE"),
        ),
    ]
