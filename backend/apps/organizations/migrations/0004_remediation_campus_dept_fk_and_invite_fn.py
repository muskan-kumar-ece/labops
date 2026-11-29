"""Enforce same-campus membership FK & harden auth_lookup_invitation (M-01, M-04)."""

from __future__ import annotations

from django.db import migrations

from apps.core.sql_migrations import composite_fk_runsql

_HARDEN_AUTH_LOOKUP_INVITATION_SQL = """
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
    WHERE char_length(p_token_hash) = 64
      AND p_token_hash ~ '^[0-9a-f]{64}$'
      AND i.token_hash = p_token_hash
      AND t.status <> 'TERMINATED';
$$;

ALTER FUNCTION auth_lookup_invitation(VARCHAR) OWNER TO labops_migrator;
REVOKE ALL ON FUNCTION auth_lookup_invitation(VARCHAR) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_lookup_invitation(VARCHAR) TO labops_app;
""".strip()

_RESTORE_AUTH_LOOKUP_INVITATION_SQL = """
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


class Migration(migrations.Migration):
    dependencies = [
        (
            "organizations",
            "0003_institutionrelationship_chk_inst_rel_not_self_and_more",
        ),
    ]

    operations = [
        composite_fk_runsql(
            table_name="memberships",
            constraint_name="fk_memberships_campus_department",
            columns=("tenant_id", "primary_campus_id", "primary_department_id"),
            ref_table="departments",
            ref_columns=("tenant_id", "campus_id", "id"),
            on_delete="SET NULL (primary_department_id)",
        ),
        migrations.RunSQL(
            sql=_HARDEN_AUTH_LOOKUP_INVITATION_SQL,
            reverse_sql=_RESTORE_AUTH_LOOKUP_INVITATION_SQL,
        ),
    ]
