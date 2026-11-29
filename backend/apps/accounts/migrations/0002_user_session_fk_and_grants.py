"""Link user_sessions.active_tenant_id FK and grant admin read on users."""

from __future__ import annotations

from django.db import migrations

from apps.core.sql_migrations import composite_fk_runsql


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0001_initial"),
        ("organizations", "0001_initial"),
    ]

    operations = [
        composite_fk_runsql(
            table_name="user_sessions",
            constraint_name="fk_user_sessions_active_tenant",
            columns=("active_tenant_id",),
            ref_table="tenants",
            ref_columns=("id",),
            on_delete="SET NULL",
        ),
        migrations.RunSQL(
            sql="GRANT SELECT ON users TO labops_platform_admin;",
            reverse_sql="REVOKE SELECT ON users FROM labops_platform_admin;",
        ),
    ]
