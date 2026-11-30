"""FileRecord tenant/membership FKs and Tier-3 FORCE RLS policies."""

from __future__ import annotations

from django.db import migrations

from apps.core.sql_migrations import (
    composite_fk_runsql,
    tenant_fk_runsql,
    tier3_rls_runsql,
)

_PLATFORM_ADMIN_DOCUMENTS_SQL = """
GRANT SELECT, INSERT, UPDATE ON file_records TO labops_platform_admin;
CREATE POLICY platform_admin_file_records_access ON file_records
    AS PERMISSIVE FOR ALL TO labops_platform_admin
    USING (true) WITH CHECK (true);
""".strip()

_PLATFORM_ADMIN_DOCUMENTS_REVERSE_SQL = """
DROP POLICY IF EXISTS platform_admin_file_records_access ON file_records;
REVOKE SELECT, INSERT, UPDATE ON file_records FROM labops_platform_admin;
""".strip()


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0001_initial"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
    ]

    operations = [
        tenant_fk_runsql("file_records", "fk_file_records_tenant"),
        composite_fk_runsql(
            table_name="file_records",
            constraint_name="fk_file_records_uploader_membership",
            columns=("tenant_id", "uploaded_by_membership_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="SET NULL (uploaded_by_membership_id)",
        ),
        tier3_rls_runsql("file_records"),
        migrations.RunSQL(
            sql=_PLATFORM_ADMIN_DOCUMENTS_SQL,
            reverse_sql=_PLATFORM_ADMIN_DOCUMENTS_REVERSE_SQL,
        ),
    ]
