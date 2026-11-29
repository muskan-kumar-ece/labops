"""Offline migration graph, reversibility, and SQL DDL invariant tests."""

from __future__ import annotations

import importlib

import pytest
from django.db import migrations
from django.db.migrations.loader import MigrationLoader

pytestmark = pytest.mark.unit

PHASE1_MIGRATION_MODULES = (
    ("accounts", "apps.accounts.migrations.0001_initial"),
    ("accounts", "apps.accounts.migrations.0002_user_session_fk_and_grants"),
    ("audit", "apps.audit.migrations.0001_initial"),
    ("audit", "apps.audit.migrations.0002_audit_constraints_rls_and_triggers"),
    ("organizations", "apps.organizations.migrations.0001_initial"),
    (
        "organizations",
        "apps.organizations.migrations.0002_hierarchy_constraints_and_rls",
    ),
    (
        "organizations",
        "apps.organizations.migrations."
        "0003_institutionrelationship_chk_inst_rel_not_self_and_more",
    ),
    (
        "organizations",
        "apps.organizations.migrations.0004_remediation_campus_dept_fk_and_invite_fn",
    ),
    ("permissions", "apps.permissions.migrations.0001_initial"),
    ("permissions", "apps.permissions.migrations.0002_rbac_constraints_and_rls"),
    (
        "permissions",
        "apps.permissions.migrations."
        "0003_rename_idx_memb_perm_member_idx_membership_permissions_member_and_more",
    ),
    (
        "permissions",
        "apps.permissions.migrations.0004_platform_permission_rbac_triggers",
    ),
)


def _collect_sql(module_path: str, *, reverse: bool = False) -> str:
    mod = importlib.import_module(module_path)
    migration_cls = mod.Migration
    chunks: list[str] = []
    for op in migration_cls.operations:
        if isinstance(op, migrations.RunSQL):
            target = op.reverse_sql if reverse else op.sql
            if isinstance(target, str):
                chunks.append(target)
    return "\n".join(chunks)


def test_django_migration_graph_builds_acyclic_for_phase1_apps() -> None:
    loader = MigrationLoader(connection=None, load=False)
    loader.load_disk()
    loader.build_graph()
    for app_label in ("accounts", "audit", "organizations", "permissions"):
        leaves = loader.graph.leaf_nodes(app_label)
        assert len(leaves) == 1, f"{app_label} has unexpected leaf nodes: {leaves}"


def test_all_15_phase1_tables_present_and_all_migrations_reversible() -> None:
    created_tables: set[str] = set()
    for _app, mod_path in PHASE1_MIGRATION_MODULES:
        mod = importlib.import_module(mod_path)
        migration_cls = mod.Migration
        assert migration_cls.operations, f"{mod_path} has no operations"
        for op in migration_cls.operations:
            assert op.reversible is True, f"Irreversible op in {mod_path}: {op}"
            if isinstance(op, migrations.RunSQL):
                assert op.reverse_sql is not None
            if isinstance(op, migrations.CreateModel):
                db_table = op.options.get("db_table")
                assert isinstance(db_table, str)
                created_tables.add(db_table)

    expected_tables = {
        "users",
        "user_sessions",
        "permissions",
        "tenants",
        "campuses",
        "departments",
        "memberships",
        "invitations",
        "institution_relationships",
        "roles",
        "role_permissions",
        "membership_roles",
        "membership_permissions",
        "audit_logs",
        "platform_audit_logs",
    }
    assert created_tables == expected_tables


def test_rls_fks_triggers_remediation_and_reverse_ddl_invariants() -> None:
    org2 = _collect_sql(
        "apps.organizations.migrations.0002_hierarchy_constraints_and_rls"
    )
    org2_rev = _collect_sql(
        "apps.organizations.migrations.0002_hierarchy_constraints_and_rls",
        reverse=True,
    )
    org4 = _collect_sql(
        "apps.organizations.migrations.0004_remediation_campus_dept_fk_and_invite_fn"
    )
    perm2 = _collect_sql("apps.permissions.migrations.0002_rbac_constraints_and_rls")
    perm4 = _collect_sql(
        "apps.permissions.migrations.0004_platform_permission_rbac_triggers"
    )
    audit2 = _collect_sql(
        "apps.audit.migrations.0002_audit_constraints_rls_and_triggers"
    )
    audit2_rev = _collect_sql(
        "apps.audit.migrations.0002_audit_constraints_rls_and_triggers",
        reverse=True,
    )
    acc2 = _collect_sql("apps.accounts.migrations.0002_user_session_fk_and_grants")
    combined = "\n".join((acc2, org2, org4, perm2, perm4, audit2))

    for tbl in (
        "tenants",
        "campuses",
        "departments",
        "memberships",
        "invitations",
        "institution_relationships",
        "roles",
        "role_permissions",
        "membership_roles",
        "membership_permissions",
        "audit_logs",
    ):
        assert f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;" in combined
        assert f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;" in combined
        assert "AS RESTRICTIVE" in combined
        assert "AS PERMISSIVE" in combined

    for fk_name in (
        "fk_user_sessions_active_tenant",
        "fk_campuses_tenant",
        "fk_departments_campus",
        "fk_departments_head_membership",
        "fk_memberships_primary_campus",
        "fk_memberships_primary_department",
        "fk_memberships_campus_department",
        "fk_invitations_primary_campus",
        "fk_invitations_primary_department",
        "fk_invitations_invited_by",
        "fk_role_permissions_role",
        "fk_membership_roles_membership",
        "fk_membership_roles_role",
        "fk_membership_perms_membership",
        "fk_audit_logs_actor_membership",
        "fk_platform_audit_actor_user",
        "fk_platform_audit_target_tenant",
    ):
        assert fk_name in combined

    # H-05: Reverse SQL removes SELECT grant cleanly
    assert (
        "REVOKE SELECT, INSERT, UPDATE ON tenants FROM labops_platform_admin;"
        in org2_rev
    )
    assert "REVOKE ALL ON platform_audit_logs FROM labops_platform_admin;" in audit2_rev

    # H-04: Database-level triggers block platform.* inside tenant RBAC
    assert "prevent_platform_permission_in_tenant_rbac()" in perm4
    assert "CREATE TRIGGER trg_role_permissions_no_platform" in perm4
    assert "CREATE TRIGGER trg_membership_permissions_no_platform" in perm4

    # M-04: Hardened auth_lookup_invitation hex64 & non-terminated check
    assert "char_length(p_token_hash) = 64" in org4
    assert "t.status <> 'TERMINATED'" in org4

    # M-07: Explicit trigger function ownership & audit triggers
    assert (
        "ALTER FUNCTION prevent_immutable_mutation() OWNER TO labops_migrator;"
        in audit2
    )
    assert "CREATE TRIGGER trg_audit_logs_immutable" in audit2
    assert "CREATE TRIGGER trg_platform_audit_logs_immutable" in audit2
    assert "REVOKE UPDATE, DELETE ON audit_logs FROM labops_app;" in audit2
    assert "REVOKE ALL ON platform_audit_logs FROM labops_app;" in audit2
    assert "auth_get_user_memberships(p_user_id UUID)" in org2
    assert "SET search_path = public, pg_temp" in org2
