"""Reusable reversible RunSQL helpers for PostgreSQL 16 RLS, FKs & triggers."""

from __future__ import annotations

from django.db import migrations


def tenant_fk_runsql(table_name: str, constraint_name: str) -> migrations.RunSQL:
    """Enforce Tier 3 tenant_id -> tenants(id) ON DELETE RESTRICT cleanly."""
    return migrations.RunSQL(
        sql=(
            f"ALTER TABLE {table_name} "
            f"ADD CONSTRAINT {constraint_name} "
            f"FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT;"
        ),
        reverse_sql=(
            f"ALTER TABLE {table_name} DROP CONSTRAINT IF EXISTS {constraint_name};"
        ),
    )


def composite_fk_runsql(
    *,
    table_name: str,
    constraint_name: str,
    columns: tuple[str, ...],
    ref_table: str,
    ref_columns: tuple[str, ...],
    on_delete: str,
) -> migrations.RunSQL:
    """Enforce tenant-aware composite foreign keys cleanly (DATABASE_CONSTRAINTS §3)."""
    cols_sql = ", ".join(columns)
    ref_cols_sql = ", ".join(ref_columns)
    return migrations.RunSQL(
        sql=(
            f"ALTER TABLE {table_name} "
            f"ADD CONSTRAINT {constraint_name} "
            f"FOREIGN KEY ({cols_sql}) REFERENCES {ref_table} ({ref_cols_sql}) "
            f"ON DELETE {on_delete};"
        ),
        reverse_sql=(
            f"ALTER TABLE {table_name} DROP CONSTRAINT IF EXISTS {constraint_name};"
        ),
    )


_VALID_RLS_ACTIONS = frozenset({"ALL", "SELECT", "INSERT", "UPDATE", "DELETE"})


def _normalize_rls_actions(for_actions: str | tuple[str, ...] | list[str]) -> list[str]:
    if isinstance(for_actions, str):
        raw = [part.strip().upper() for part in for_actions.split(",") if part.strip()]
    else:
        raw = [str(part).strip().upper() for part in for_actions if str(part).strip()]
    if not raw:
        raise ValueError("tier3_rls_runsql() requires at least one SQL policy action.")
    deduped: list[str] = []
    for action in raw:
        if action not in _VALID_RLS_ACTIONS:
            raise ValueError(f"Unsupported RLS policy action '{action}'.")
        if action not in deduped:
            deduped.append(action)
    if "ALL" in deduped and len(deduped) > 1:
        return ["ALL"]
    return deduped


def _rls_action_clause(action: str) -> str:
    if action in {"ALL", "UPDATE"}:
        return "USING (true) WITH CHECK (true)"
    if action == "INSERT":
        return "WITH CHECK (true)"
    return "USING (true)"


def tier3_rls_runsql(
    table_name: str,
    *,
    for_actions: str | tuple[str, ...] | list[str] = "ALL",
    allow_migrator_select: bool = False,
) -> migrations.RunSQL:
    """Enable FORCE RLS + PERMISSIVE base + AS RESTRICTIVE tenant_isolation_policy."""
    actions = _normalize_rls_actions(for_actions)
    forward_parts = [
        f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY;",
        f"ALTER TABLE {table_name} FORCE ROW LEVEL SECURITY;",
    ]
    policy_names: list[str] = []
    if len(actions) == 1:
        act = actions[0]
        policy_names.append("app_role_base_access")
        forward_parts.append(
            f"CREATE POLICY app_role_base_access ON {table_name} "
            f"AS PERMISSIVE FOR {act} TO labops_app {_rls_action_clause(act)};"
        )
    else:
        for act in actions:
            pname = f"app_role_base_{act.lower()}"
            policy_names.append(pname)
            forward_parts.append(
                f"CREATE POLICY {pname} ON {table_name} "
                f"AS PERMISSIVE FOR {act} TO labops_app {_rls_action_clause(act)};"
            )

    forward_parts.append(
        f"CREATE POLICY tenant_isolation_policy ON {table_name} "
        "AS RESTRICTIVE FOR ALL TO labops_app "
        "USING (tenant_id = NULLIF("
        "current_setting('app.current_tenant_id', true), '')::uuid) "
        "WITH CHECK (tenant_id = NULLIF("
        "current_setting('app.current_tenant_id', true), '')::uuid);"
    )
    reverse_parts = [
        f"DROP POLICY IF EXISTS tenant_isolation_policy ON {table_name};",
        *(
            f"DROP POLICY IF EXISTS {pname} ON {table_name};"
            for pname in reversed(policy_names)
        ),
    ]
    if allow_migrator_select:
        forward_parts.append(
            f"CREATE POLICY migrator_helper_select ON {table_name} "
            "AS PERMISSIVE FOR SELECT TO labops_migrator USING (true);"
        )
        reverse_parts.append(
            f"DROP POLICY IF EXISTS migrator_helper_select ON {table_name};"
        )
    reverse_parts.extend(
        [
            f"ALTER TABLE {table_name} NO FORCE ROW LEVEL SECURITY;",
            f"ALTER TABLE {table_name} DISABLE ROW LEVEL SECURITY;",
        ]
    )
    return migrations.RunSQL(
        sql="\n".join(forward_parts),
        reverse_sql="\n".join(reverse_parts),
    )


def immutable_audit_trigger_runsql(
    table_name: str, *, trigger_name: str
) -> migrations.RunSQL:
    """Attach append-only BEFORE UPDATE OR DELETE trigger cleanly."""
    return migrations.RunSQL(
        sql=(
            f"CREATE TRIGGER {trigger_name} "
            f"BEFORE UPDATE OR DELETE ON {table_name} "
            "FOR EACH ROW EXECUTE FUNCTION prevent_immutable_mutation();"
        ),
        reverse_sql=f"DROP TRIGGER IF EXISTS {trigger_name} ON {table_name};",
    )
