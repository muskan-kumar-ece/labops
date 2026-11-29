"""Enforce audit FKs, FORCE RLS, privilege revocations & append-only triggers."""

from __future__ import annotations

from django.db import migrations

from apps.core.sql_migrations import (
    composite_fk_runsql,
    immutable_audit_trigger_runsql,
    tenant_fk_runsql,
    tier3_rls_runsql,
)

_ENSURE_IMMUTABLE_FN_SQL = """
CREATE OR REPLACE FUNCTION prevent_immutable_mutation()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'Table % is append-only; UPDATE and DELETE are prohibited',
        TG_TABLE_NAME
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;
ALTER FUNCTION prevent_immutable_mutation() OWNER TO labops_migrator;
""".strip()


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0001_initial"),
        ("accounts", "0002_user_session_fk_and_grants"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
    ]

    operations = [
        migrations.RunSQL(
            sql=_ENSURE_IMMUTABLE_FN_SQL,
            reverse_sql=migrations.RunSQL.noop,
        ),
        tenant_fk_runsql("audit_logs", "fk_audit_logs_tenant"),
        composite_fk_runsql(
            table_name="audit_logs",
            constraint_name="fk_audit_logs_actor_user",
            columns=("actor_user_id",),
            ref_table="users",
            ref_columns=("id",),
            on_delete="SET NULL",
        ),
        composite_fk_runsql(
            table_name="audit_logs",
            constraint_name="fk_audit_logs_actor_membership",
            columns=("tenant_id", "actor_membership_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="SET NULL (actor_membership_id)",
        ),
        migrations.RunSQL(
            sql="REVOKE UPDATE, DELETE ON audit_logs FROM labops_app;",
            reverse_sql="GRANT UPDATE, DELETE ON audit_logs TO labops_app;",
        ),
        immutable_audit_trigger_runsql(
            "audit_logs", trigger_name="trg_audit_logs_immutable"
        ),
        tier3_rls_runsql("audit_logs", for_actions="SELECT"),
        migrations.RunSQL(
            sql=(
                "CREATE POLICY app_role_insert_audit_logs ON audit_logs "
                "AS PERMISSIVE FOR INSERT TO labops_app WITH CHECK (true);"
            ),
            reverse_sql=(
                "DROP POLICY IF EXISTS app_role_insert_audit_logs ON audit_logs;"
            ),
        ),
        composite_fk_runsql(
            table_name="platform_audit_logs",
            constraint_name="fk_platform_audit_actor_user",
            columns=("actor_user_id",),
            ref_table="users",
            ref_columns=("id",),
            on_delete="RESTRICT",
        ),
        composite_fk_runsql(
            table_name="platform_audit_logs",
            constraint_name="fk_platform_audit_target_tenant",
            columns=("target_tenant_id",),
            ref_table="tenants",
            ref_columns=("id",),
            on_delete="SET NULL",
        ),
        migrations.RunSQL(
            sql=(
                "REVOKE ALL ON platform_audit_logs FROM labops_app;\n"
                "GRANT SELECT, INSERT ON platform_audit_logs TO labops_platform_admin;"
            ),
            reverse_sql=(
                "REVOKE ALL ON platform_audit_logs "
                "FROM labops_platform_admin;\n"
                "GRANT SELECT, INSERT, UPDATE, DELETE ON platform_audit_logs "
                "TO labops_app;"
            ),
        ),
        immutable_audit_trigger_runsql(
            "platform_audit_logs", trigger_name="trg_platform_audit_logs_immutable"
        ),
    ]
