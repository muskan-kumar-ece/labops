"""Block platform-only permissions in tenant RBAC at PostgreSQL level (H-04)."""

from __future__ import annotations

from django.db import migrations

_CREATE_PLATFORM_RBAC_GUARD_SQL = """
CREATE OR REPLACE FUNCTION prevent_platform_permission_in_tenant_rbac()
RETURNS TRIGGER AS $$
DECLARE
    v_is_platform_only BOOLEAN;
    v_namespace VARCHAR(32);
BEGIN
    SELECT is_platform_only, module_namespace
    INTO v_is_platform_only, v_namespace
    FROM permissions
    WHERE id = NEW.permission_id;

    IF v_is_platform_only IS TRUE OR v_namespace = 'platform' THEN
        RAISE EXCEPTION
            'Platform-only permissions cannot be assigned in tenant RBAC table %',
            TG_TABLE_NAME
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
SET search_path = public, pg_temp;

ALTER FUNCTION prevent_platform_permission_in_tenant_rbac() OWNER TO labops_migrator;

CREATE TRIGGER trg_role_permissions_no_platform
    BEFORE INSERT OR UPDATE ON role_permissions
    FOR EACH ROW EXECUTE FUNCTION prevent_platform_permission_in_tenant_rbac();

CREATE TRIGGER trg_membership_permissions_no_platform
    BEFORE INSERT OR UPDATE ON membership_permissions
    FOR EACH ROW EXECUTE FUNCTION prevent_platform_permission_in_tenant_rbac();
""".strip()

_DROP_PLATFORM_RBAC_GUARD_SQL = """
DROP TRIGGER IF EXISTS trg_membership_permissions_no_platform ON membership_permissions;
DROP TRIGGER IF EXISTS trg_role_permissions_no_platform ON role_permissions;
DROP FUNCTION IF EXISTS prevent_platform_permission_in_tenant_rbac();
""".strip()


class Migration(migrations.Migration):
    dependencies = [
        (
            "permissions",
            "0003_rename_idx_memb_perm_member_idx_membership_permissions_member_and_more",
        ),
    ]

    operations = [
        migrations.RunSQL(
            sql=_CREATE_PLATFORM_RBAC_GUARD_SQL,
            reverse_sql=_DROP_PLATFORM_RBAC_GUARD_SQL,
        ),
    ]
