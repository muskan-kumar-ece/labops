"""Enforce org hierarchy composite FKs, FORCE RLS & SECURITY DEFINER helpers."""

from __future__ import annotations

from django.db import migrations

from apps.core.sql_migrations import (
    composite_fk_runsql,
    tenant_fk_runsql,
    tier3_rls_runsql,
)

_TENANTS_RLS_SQL = """
REVOKE INSERT, UPDATE, DELETE ON tenants FROM labops_app;
GRANT SELECT, INSERT, UPDATE ON tenants TO labops_platform_admin;
ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenants FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_self_read_permissive ON tenants
    AS PERMISSIVE FOR SELECT TO labops_app USING (true);
CREATE POLICY tenant_self_read_isolation ON tenants
    AS RESTRICTIVE FOR SELECT TO labops_app
    USING (id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
CREATE POLICY platform_admin_tenants_access ON tenants
    AS PERMISSIVE FOR ALL TO labops_platform_admin
    USING (true) WITH CHECK (true);
CREATE POLICY migrator_tenants_select ON tenants
    AS PERMISSIVE FOR SELECT TO labops_migrator USING (true);
""".strip()

_TENANTS_RLS_REVERSE_SQL = """
DROP POLICY IF EXISTS migrator_tenants_select ON tenants;
DROP POLICY IF EXISTS platform_admin_tenants_access ON tenants;
DROP POLICY IF EXISTS tenant_self_read_isolation ON tenants;
DROP POLICY IF EXISTS tenant_self_read_permissive ON tenants;
ALTER TABLE tenants NO FORCE ROW LEVEL SECURITY;
ALTER TABLE tenants DISABLE ROW LEVEL SECURITY;
REVOKE SELECT, INSERT, UPDATE ON tenants FROM labops_platform_admin;
GRANT INSERT, UPDATE, DELETE ON tenants TO labops_app;
""".strip()

_AUTH_HELPERS_SQL = """
CREATE OR REPLACE FUNCTION auth_get_user_memberships(p_user_id UUID)
RETURNS TABLE (
    membership_id UUID,
    tenant_id UUID,
    tenant_name VARCHAR,
    tenant_slug VARCHAR,
    tenant_status VARCHAR,
    membership_status VARCHAR
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    SELECT
        m.id AS membership_id,
        t.id AS tenant_id,
        t.name AS tenant_name,
        t.slug AS tenant_slug,
        t.status AS tenant_status,
        m.status AS membership_status
    FROM memberships m
    JOIN tenants t ON t.id = m.tenant_id
    WHERE m.user_id = p_user_id
      AND m.status IN ('ACTIVE', 'INVITED')
      AND t.status <> 'TERMINATED';
$$;

ALTER FUNCTION auth_get_user_memberships(UUID) OWNER TO labops_migrator;
REVOKE ALL ON FUNCTION auth_get_user_memberships(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_get_user_memberships(UUID) TO labops_app;

CREATE OR REPLACE FUNCTION auth_lookup_invitation(p_token_hash VARCHAR)
RETURNS TABLE (
    invitation_id UUID,
    tenant_id UUID,
    tenant_name VARCHAR,
    tenant_slug VARCHAR,
    email VARCHAR,
    full_name VARCHAR,
    intended_role_ids JSONB,
    primary_campus_id UUID,
    primary_department_id UUID,
    status VARCHAR,
    expires_at TIMESTAMPTZ
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    SELECT
        i.id AS invitation_id,
        i.tenant_id AS tenant_id,
        t.name AS tenant_name,
        t.slug AS tenant_slug,
        i.email AS email,
        i.full_name AS full_name,
        i.intended_role_ids AS intended_role_ids,
        i.primary_campus_id AS primary_campus_id,
        i.primary_department_id AS primary_department_id,
        i.status AS status,
        i.expires_at AS expires_at
    FROM invitations i
    JOIN tenants t ON t.id = i.tenant_id
    WHERE i.token_hash = p_token_hash;
$$;

ALTER FUNCTION auth_lookup_invitation(VARCHAR) OWNER TO labops_migrator;
REVOKE ALL ON FUNCTION auth_lookup_invitation(VARCHAR) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_lookup_invitation(VARCHAR) TO labops_app;
""".strip()

_AUTH_HELPERS_REVERSE_SQL = """
DROP FUNCTION IF EXISTS auth_lookup_invitation(VARCHAR);
DROP FUNCTION IF EXISTS auth_get_user_memberships(UUID);
""".strip()


class Migration(migrations.Migration):
    dependencies = [
        ("organizations", "0001_initial"),
        ("accounts", "0002_user_session_fk_and_grants"),
    ]

    operations = [
        migrations.RunSQL(sql=_TENANTS_RLS_SQL, reverse_sql=_TENANTS_RLS_REVERSE_SQL),
        tenant_fk_runsql("campuses", "fk_campuses_tenant"),
        tier3_rls_runsql("campuses"),
        tenant_fk_runsql("departments", "fk_departments_tenant"),
        composite_fk_runsql(
            table_name="departments",
            constraint_name="fk_departments_campus",
            columns=("tenant_id", "campus_id"),
            ref_table="campuses",
            ref_columns=("tenant_id", "id"),
            on_delete="RESTRICT",
        ),
        composite_fk_runsql(
            table_name="departments",
            constraint_name="fk_departments_head_membership",
            columns=("tenant_id", "head_membership_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="SET NULL (head_membership_id)",
        ),
        tier3_rls_runsql("departments"),
        tenant_fk_runsql("memberships", "fk_memberships_tenant"),
        composite_fk_runsql(
            table_name="memberships",
            constraint_name="fk_memberships_primary_campus",
            columns=("tenant_id", "primary_campus_id"),
            ref_table="campuses",
            ref_columns=("tenant_id", "id"),
            on_delete="RESTRICT",
        ),
        composite_fk_runsql(
            table_name="memberships",
            constraint_name="fk_memberships_primary_department",
            columns=("tenant_id", "primary_department_id"),
            ref_table="departments",
            ref_columns=("tenant_id", "id"),
            on_delete="SET NULL (primary_department_id)",
        ),
        tier3_rls_runsql("memberships", allow_migrator_select=True),
        tenant_fk_runsql("invitations", "fk_invitations_tenant"),
        composite_fk_runsql(
            table_name="invitations",
            constraint_name="fk_invitations_primary_campus",
            columns=("tenant_id", "primary_campus_id"),
            ref_table="campuses",
            ref_columns=("tenant_id", "id"),
            on_delete="SET NULL (primary_campus_id)",
        ),
        composite_fk_runsql(
            table_name="invitations",
            constraint_name="fk_invitations_primary_department",
            columns=("tenant_id", "primary_department_id"),
            ref_table="departments",
            ref_columns=("tenant_id", "id"),
            on_delete="SET NULL (primary_department_id)",
        ),
        composite_fk_runsql(
            table_name="invitations",
            constraint_name="fk_invitations_invited_by",
            columns=("tenant_id", "invited_by_membership_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="SET NULL (invited_by_membership_id)",
        ),
        tier3_rls_runsql("invitations", allow_migrator_select=True),
        tenant_fk_runsql("institution_relationships", "fk_inst_rel_tenant"),
        tier3_rls_runsql("institution_relationships"),
        migrations.RunSQL(sql=_AUTH_HELPERS_SQL, reverse_sql=_AUTH_HELPERS_REVERSE_SQL),
    ]
