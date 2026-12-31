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


PHASE2_MIGRATION_MODULES = (
    ("accounts", "apps.accounts.migrations.0003_phase2_admin_user_mfa_grants"),
    ("permissions", "apps.permissions.migrations.0005_seed_canonical_permissions"),
)


def test_phase2_migrations_sql_grants_snapshot_and_rls_unseed() -> None:
    """Verify Phase-2 migrations: DAG leaves, column allowlists, and RLS-safe unseed."""
    import ast
    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from django.db.migrations.loader import MigrationLoader

    from apps.permissions.catalog import CANONICAL_PERMISSIONS

    loader = MigrationLoader(connection=None, load=False)
    loader.load_disk()
    loader.build_graph()
    disk = loader.disk_migrations
    assert ("accounts", "0003_phase2_admin_user_mfa_grants") in disk
    assert ("permissions", "0005_seed_canonical_permissions") in disk
    assert ("accounts", "0002_user_session_fk_and_grants") in disk[
        ("accounts", "0003_phase2_admin_user_mfa_grants")
    ].dependencies
    assert ("permissions", "0004_platform_permission_rbac_triggers") in disk[
        ("permissions", "0005_seed_canonical_permissions")
    ].dependencies

    # Verify accounts/0003 least-privilege column UPDATE allowlist
    acct3_mod = "apps.accounts.migrations.0003_phase2_admin_user_mfa_grants"
    fwd_sql = _collect_sql(acct3_mod, reverse=False)
    rev_sql = _collect_sql(acct3_mod, reverse=True)
    assert "GRANT UPDATE (" in fwd_sql
    for col in (
        "mfa_enabled",
        "mfa_secret_encrypted",
        "mfa_recovery_hashes",
        "status",
        "updated_at",
    ):
        assert col in fwd_sql
    for forbidden_col in ("password_hash", "email", "is_platform_admin"):
        assert forbidden_col not in fwd_sql
    assert "TO labops_platform_admin;" in fwd_sql
    assert "REVOKE UPDATE ON users FROM labops_platform_admin;" in rev_sql

    # Verify permissions/0005 inline snapshot isolation + exact 52 catalog match
    perm5_mod = importlib.import_module(
        "apps.permissions.migrations.0005_seed_canonical_permissions"
    )
    perm5_path = Path(perm5_mod.__file__)
    perm5_ast = ast.parse(perm5_path.read_text(encoding="utf-8"))
    imported_modules = [
        node.module
        for node in ast.walk(perm5_ast)
        if isinstance(node, ast.ImportFrom) and node.module
    ]
    assert "apps.permissions.catalog" not in imported_modules
    assert len(perm5_mod._PHASE2_SEEDED_PERMISSIONS) == 52
    assert len(CANONICAL_PERMISSIONS) == 52
    assert {
        (code, desc, is_plat)
        for code, desc, is_plat in perm5_mod._PHASE2_SEEDED_PERMISSIONS
    } == {(p.code, p.description, p.is_platform_only) for p in CANONICAL_PERMISSIONS}

    # Verify _unseed_canonical_permissions executes temp RLS policies + finally cleanup
    executed_sql: list[str] = []
    mock_cursor = MagicMock()

    def _record_execute(sql: str, params: object = None) -> None:
        executed_sql.append(sql)
        if "DELETE FROM membership_permissions" in sql and params == ["FAIL"]:
            raise RuntimeError("simulated delete error")

    mock_cursor.execute.side_effect = _record_execute
    cm_cursor = MagicMock()
    cm_cursor.__enter__.return_value = mock_cursor
    cm_cursor.__exit__.return_value = False
    schema_editor = SimpleNamespace(
        connection=SimpleNamespace(vendor="postgresql", cursor=lambda: cm_cursor)
    )

    perm5_mod._unseed_canonical_permissions(SimpleNamespace(), schema_editor)
    assert any(
        "CREATE POLICY _tmp_migrator_unseed_rp ON role_permissions" in q
        for q in executed_sql
    )
    assert any(
        "CREATE POLICY _tmp_migrator_unseed_mp ON membership_permissions" in q
        for q in executed_sql
    )
    del_rp = next(
        i for i, q in enumerate(executed_sql) if "DELETE FROM role_permissions" in q
    )
    del_mp = next(
        i
        for i, q in enumerate(executed_sql)
        if "DELETE FROM membership_permissions" in q
    )
    del_perm = next(
        i for i, q in enumerate(executed_sql) if "DELETE FROM permissions" in q
    )
    assert del_rp < del_mp < del_perm
    assert executed_sql[-2:] == [
        "DROP POLICY IF EXISTS _tmp_migrator_unseed_mp ON membership_permissions;",
        "DROP POLICY IF EXISTS _tmp_migrator_unseed_rp ON role_permissions;",
    ]

    # Verify finally cleanup still drops both temporary policies on SQL failure
    executed_sql.clear()

    def _fail_delete(sql: str, params: object = None) -> None:
        executed_sql.append(sql)
        if "DELETE FROM membership_permissions" in sql:
            raise RuntimeError("forced failure during rollback")

    mock_cursor.execute.side_effect = _fail_delete
    with pytest.raises(RuntimeError, match="forced failure during rollback"):
        perm5_mod._unseed_canonical_permissions(SimpleNamespace(), schema_editor)
    assert executed_sql[-2:] == [
        "DROP POLICY IF EXISTS _tmp_migrator_unseed_mp ON membership_permissions;",
        "DROP POLICY IF EXISTS _tmp_migrator_unseed_rp ON role_permissions;",
    ]


def test_phase3_migrations_sql_grammar_rls_and_privilege_hardening() -> None:
    """Offline SQL/DDL check across Phase-3 + permissions/0006 migrations."""
    loader = MigrationLoader(connection=None, load=False)
    loader.load_disk()
    loader.build_graph()
    for app_label in (
        "outbox",
        "documents",
        "subscriptions",
        "billing",
        "notifications",
        "reports",
        "permissions",
    ):
        leaves = loader.graph.leaf_nodes(app_label)
        assert len(leaves) == 1, f"{app_label} leaf mismatch: {leaves}"
    assert loader.graph.leaf_nodes("subscriptions") == [
        ("subscriptions", "0003_subscription_entitlement_provenance")
    ]
    sub3_mod = importlib.import_module(
        "apps.subscriptions.migrations.0003_subscription_entitlement_provenance"
    )
    assert all(op.reversible for op in sub3_mod.Migration.operations)

    # Verify permissions/0006 grants & trigger
    perm6_sql = _collect_sql(
        "apps.permissions.migrations.0006_platform_user_permissions", reverse=False
    )
    perm6_rev = _collect_sql(
        "apps.permissions.migrations.0006_platform_user_permissions", reverse=True
    )
    assert "GRANT SELECT ON permissions TO labops_platform_admin;" in perm6_sql
    assert "REVOKE ALL ON platform_user_permissions FROM labops_app;" in perm6_sql
    assert "prevent_non_platform_in_platform_user_rbac" in perm6_sql
    assert "REVOKE SELECT ON permissions FROM labops_platform_admin;" in perm6_rev

    # Verify billing/0002 PG policy split, REVOKE DELETE & invoice sequence
    bill2_sql = _collect_sql(
        "apps.billing.migrations.0002_billing_constraints_rls_and_triggers",
        reverse=False,
    )
    assert "FOR SELECT, INSERT" not in bill2_sql
    assert "AS PERMISSIVE FOR SELECT TO labops_app" in bill2_sql
    assert "AS PERMISSIVE FOR INSERT TO labops_app" in bill2_sql
    assert "AS PERMISSIVE FOR UPDATE TO labops_app" in bill2_sql
    assert "REVOKE DELETE ON support_tickets FROM labops_app;" in bill2_sql
    assert "CREATE SEQUENCE IF NOT EXISTS seq_billing_invoice_number" in bill2_sql
    assert "GRANT USAGE, SELECT ON SEQUENCE seq_billing_invoice_number" in bill2_sql
    assert "IF NEW.status NOT IN ('DRAFT', 'ISSUED', 'VOID')" in bill2_sql
    assert "ELSIF OLD.status IN ('PAID', 'VOID')" in bill2_sql

    # Verify outbox/0002 claim_outbox_batch() least privilege & consumer tenant match
    outbox2_sql = _collect_sql(
        "apps.outbox.migrations.0002_outbox_constraints_rls_and_claim_fn",
        reverse=False,
    )
    assert (
        "REVOKE ALL ON FUNCTION claim_outbox_batch(INTEGER) FROM PUBLIC;" in outbox2_sql
    )
    assert (
        "REVOKE EXECUTE ON FUNCTION claim_outbox_batch(INTEGER) FROM labops_app;"
        in outbox2_sql
    )
    assert (
        "GRANT EXECUTE ON FUNCTION claim_outbox_batch(INTEGER) "
        "TO labops_platform_admin;" in outbox2_sql
    )
    assert "DEAD_LETTER" in outbox2_sql
    assert "guard_outbox_consumer_tenant_match" in outbox2_sql

    # Verify Phase-3 FORCE RLS helpers across documents, subscriptions, notifications
    for mod_path, expected in (
        (
            "apps.documents.migrations.0002_file_records_constraints_and_rls",
            "FORCE ROW LEVEL SECURITY",
        ),
        (
            "apps.subscriptions.migrations.0002_subscriptions_constraints_and_rls",
            "REVOKE INSERT, UPDATE, DELETE ON subscriptions FROM labops_app;",
        ),
        (
            "apps.notifications.migrations.0002_notifications_constraints_and_rls",
            "FORCE ROW LEVEL SECURITY",
        ),
        (
            "apps.reports.migrations.0002_reports_constraints_and_rls",
            "FORCE ROW LEVEL SECURITY",
        ),
    ):
        sql = _collect_sql(mod_path, reverse=False)
        assert expected in sql
