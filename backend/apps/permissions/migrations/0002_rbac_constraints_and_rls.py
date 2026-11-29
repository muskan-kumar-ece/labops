"""Enforce RBAC composite FKs and PostgreSQL FORCE RLS on Tier 3 tables."""

from __future__ import annotations

from django.db import migrations

from apps.core.sql_migrations import (
    composite_fk_runsql,
    tenant_fk_runsql,
    tier3_rls_runsql,
)


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0001_initial"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
    ]

    operations = [
        tenant_fk_runsql("roles", "fk_roles_tenant"),
        tier3_rls_runsql("roles"),
        tenant_fk_runsql("role_permissions", "fk_role_permissions_tenant"),
        composite_fk_runsql(
            table_name="role_permissions",
            constraint_name="fk_role_permissions_role",
            columns=("tenant_id", "role_id"),
            ref_table="roles",
            ref_columns=("tenant_id", "id"),
            on_delete="CASCADE",
        ),
        tier3_rls_runsql("role_permissions"),
        tenant_fk_runsql("membership_roles", "fk_membership_roles_tenant"),
        composite_fk_runsql(
            table_name="membership_roles",
            constraint_name="fk_membership_roles_membership",
            columns=("tenant_id", "membership_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="CASCADE",
        ),
        composite_fk_runsql(
            table_name="membership_roles",
            constraint_name="fk_membership_roles_role",
            columns=("tenant_id", "role_id"),
            ref_table="roles",
            ref_columns=("tenant_id", "id"),
            on_delete="RESTRICT",
        ),
        composite_fk_runsql(
            table_name="membership_roles",
            constraint_name="fk_membership_roles_assigned_by",
            columns=("tenant_id", "assigned_by_membership_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="SET NULL (assigned_by_membership_id)",
        ),
        tier3_rls_runsql("membership_roles"),
        tenant_fk_runsql("membership_permissions", "fk_membership_perms_tenant"),
        composite_fk_runsql(
            table_name="membership_permissions",
            constraint_name="fk_membership_perms_membership",
            columns=("tenant_id", "membership_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="CASCADE",
        ),
        composite_fk_runsql(
            table_name="membership_permissions",
            constraint_name="fk_membership_perms_granted_by",
            columns=("tenant_id", "granted_by_membership_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="SET NULL (granted_by_membership_id)",
        ),
        tier3_rls_runsql("membership_permissions"),
    ]
