"""DataExport tenant/requester/file FKs and Tier-2 FORCE RLS policies."""

from __future__ import annotations

from django.db import migrations

from apps.core.sql_migrations import (
    composite_fk_runsql,
    tenant_fk_runsql,
    tier3_rls_runsql,
)

_PLATFORM_ADMIN_EXPORTS_SQL = """
GRANT SELECT, UPDATE ON data_exports TO labops_platform_admin;
CREATE POLICY platform_admin_data_exports_access ON data_exports
    AS PERMISSIVE FOR ALL TO labops_platform_admin
    USING (true) WITH CHECK (true);
""".strip()

_PLATFORM_ADMIN_EXPORTS_REVERSE_SQL = """
DROP POLICY IF EXISTS platform_admin_data_exports_access ON data_exports;
REVOKE SELECT, UPDATE ON data_exports FROM labops_platform_admin;
""".strip()


class Migration(migrations.Migration):
    dependencies = [
        ("reports", "0001_initial"),
        ("documents", "0002_file_records_constraints_and_rls"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
    ]

    operations = [
        tenant_fk_runsql("data_exports", "fk_data_exports_tenant"),
        composite_fk_runsql(
            table_name="data_exports",
            constraint_name="fk_data_exports_requester",
            columns=("tenant_id", "requested_by_membership_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="SET NULL (requested_by_membership_id)",
        ),
        composite_fk_runsql(
            table_name="data_exports",
            constraint_name="fk_data_exports_file_record",
            columns=("tenant_id", "file_record_id"),
            ref_table="file_records",
            ref_columns=("tenant_id", "id"),
            on_delete="SET NULL (file_record_id)",
        ),
        tier3_rls_runsql("data_exports"),
        migrations.RunSQL(
            sql=_PLATFORM_ADMIN_EXPORTS_SQL,
            reverse_sql=_PLATFORM_ADMIN_EXPORTS_REVERSE_SQL,
        ),
    ]
