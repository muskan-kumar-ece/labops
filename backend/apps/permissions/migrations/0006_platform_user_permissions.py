"""Add PlatformUserPermission table for granular Control Plane RBAC (P3-AUDIT-C06)."""

from __future__ import annotations

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

import apps.core.models

_PLATFORM_USER_PERM_SQL = """
GRANT SELECT ON permissions TO labops_platform_admin;
REVOKE ALL ON platform_user_permissions FROM labops_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON platform_user_permissions
    TO labops_platform_admin;

CREATE OR REPLACE FUNCTION prevent_non_platform_in_platform_user_rbac()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
DECLARE
    v_is_platform_only BOOLEAN;
    v_namespace VARCHAR(32);
BEGIN
    SELECT is_platform_only, module_namespace
    INTO v_is_platform_only, v_namespace
    FROM permissions
    WHERE id = NEW.permission_id;

    IF v_is_platform_only IS NOT TRUE OR v_namespace <> 'platform' THEN
        RAISE EXCEPTION
            'Non-platform permissions cannot be assigned in platform_user_permissions'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

ALTER FUNCTION prevent_non_platform_in_platform_user_rbac() OWNER TO labops_migrator;

CREATE TRIGGER trg_platform_user_perms_only_platform
    BEFORE INSERT OR UPDATE ON platform_user_permissions
    FOR EACH ROW EXECUTE FUNCTION prevent_non_platform_in_platform_user_rbac();
""".strip()

_PLATFORM_USER_PERM_REVERSE_SQL = """
DROP TRIGGER IF EXISTS trg_platform_user_perms_only_platform
    ON platform_user_permissions;
DROP FUNCTION IF EXISTS prevent_non_platform_in_platform_user_rbac();
REVOKE SELECT, INSERT, UPDATE, DELETE ON platform_user_permissions
    FROM labops_platform_admin;
GRANT SELECT, INSERT, UPDATE, DELETE ON platform_user_permissions TO labops_app;
REVOKE SELECT ON permissions FROM labops_platform_admin;
""".strip()


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0005_seed_canonical_permissions"),
        ("accounts", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="PlatformUserPermission",
            fields=[
                (
                    "id",
                    apps.core.models.UUID7Field(
                        default=apps.core.models.generate_uuid7,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("reason", models.TextField(blank=True, default="")),
                (
                    "created_at",
                    models.DateTimeField(
                        default=django.utils.timezone.now, editable=False
                    ),
                ),
                (
                    "granted_by_user",
                    models.ForeignKey(
                        blank=True,
                        db_column="granted_by_user_id",
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="granted_platform_permissions",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "permission",
                    models.ForeignKey(
                        db_column="permission_id",
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="platform_user_grants",
                        to="permissions.permission",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        db_column="user_id",
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="platform_permission_grants",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "db_table": "platform_user_permissions",
                "indexes": [
                    models.Index(fields=["user"], name="idx_platform_user_perm_user"),
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("user", "permission"),
                        name="uq_platform_user_permission",
                    ),
                ],
            },
        ),
        migrations.RunSQL(
            sql=_PLATFORM_USER_PERM_SQL,
            reverse_sql=_PLATFORM_USER_PERM_REVERSE_SQL,
        ),
    ]
