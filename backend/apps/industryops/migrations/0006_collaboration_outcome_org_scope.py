"""M6.6 Stage 2B: CollaborationOutcome hybrid organizational scope and backfill."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from django.db import migrations, models
from django.db.models import Q

from apps.core.sql_migrations import composite_fk_runsql


@contextmanager
def _temporary_owner_policies(connection: Any) -> Iterator[None]:
    """Allow table-owner migration role to backfill CollaborationOutcome under RLS."""
    created: list[tuple[str, str]] = []
    targets: tuple[tuple[str, str], ...] = (
        ("research_projects", "SELECT"),
        ("publications", "SELECT"),
        ("patents", "SELECT"),
        ("sponsored_projects", "SELECT"),
        ("mou_agreements", "SELECT"),
        ("departments", "SELECT"),
        ("collaboration_outcomes", "ALL"),
    )
    with connection.cursor() as cursor:
        for table_name, action in targets:
            cursor.execute(
                "SELECT 1 FROM pg_tables "
                "WHERE schemaname = 'public' AND tablename = %s "
                "AND tableowner = CURRENT_USER;",
                [table_name],
            )
            if cursor.fetchone() is None:
                continue
            policy_name = f"_tmp_m66_out_backfill_{table_name}"
            clause = (
                "USING (true) WITH CHECK (true)" if action == "ALL" else "USING (true)"
            )
            cursor.execute(
                f"CREATE POLICY {policy_name} ON {table_name} "
                f"FOR {action} TO CURRENT_USER {clause};"
            )
            created.append((table_name, policy_name))
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            for table_name, policy_name in reversed(created):
                cursor.execute(f"DROP POLICY IF EXISTS {policy_name} ON {table_name};")


def _norm_pair(
    campus_id: Any,
    department_id: Any,
    dept_to_campus: dict[tuple[str, str], str],
    tenant_key: str,
) -> tuple[str | None, str | None]:
    did = str(department_id) if department_id is not None else None
    cid = str(campus_id) if campus_id is not None else None
    if did is not None and cid is None:
        cid = dept_to_campus.get((tenant_key, did))
    return cid, did


def _mou_encloses_scope(
    *,
    mou_scope: tuple[str | None, str | None],
    target_scope: tuple[str | None, str | None],
) -> bool:
    m_cid, m_did = mou_scope
    t_cid, t_did = target_scope
    if m_did is not None and m_cid is None:
        return False
    if m_cid is None and m_did is None:
        return True
    if m_did is None:
        return t_cid == m_cid
    return (t_cid, t_did) == (m_cid, m_did)


def _resolve_historical_outcome_scope(
    *,
    non_mou_scopes: list[tuple[str | None, str | None]],
    mou_scope: tuple[str | None, str | None] | None,
) -> tuple[str | None, str | None]:
    """Resolve deterministic M6-PO-10-B2 scope only when linked records agree."""
    if non_mou_scopes:
        distinct_scopes = set(non_mou_scopes)
        if len(distinct_scopes) != 1:
            return None, None
        candidate = non_mou_scopes[0]
        if mou_scope is not None and not _mou_encloses_scope(
            mou_scope=mou_scope, target_scope=candidate
        ):
            return None, None
        return candidate

    if mou_scope is not None:
        return mou_scope
    return None, None


def _collect_outcome_updates(
    *,
    outcomes: list[tuple[Any, ...]],
    dept_to_campus: dict[tuple[str, str], str],
    rp_scopes: dict[tuple[str, str], tuple[str | None, str | None]],
    pub_scopes: dict[tuple[str, str], tuple[str | None, str | None]],
    pat_scopes: dict[tuple[str, str], tuple[str | None, str | None]],
    sp_scopes: dict[tuple[str, str], tuple[str | None, str | None]],
    mou_scopes: dict[tuple[str, str], tuple[str | None, str | None]],
) -> list[tuple[str, str | None, str | None, str]]:
    updates: list[tuple[str, str | None, str | None, str]] = []
    for row in outcomes:
        oid, tid, rp_id, pub_id, pat_id, sp_id, mou_id = row
        t_key = str(tid)
        non_mou: list[tuple[str | None, str | None]] = []

        for link_id, scope_map, label in (
            (rp_id, rp_scopes, "research_project"),
            (pub_id, pub_scopes, "publication"),
            (pat_id, pat_scopes, "patent"),
            (sp_id, sp_scopes, "sponsored_project"),
        ):
            if link_id is not None:
                found = scope_map.get((t_key, str(link_id)))
                if found is None:
                    raise ValueError(
                        f"M6.6 Stage 2B migration preflight failed: "
                        f"collaboration_outcomes row {oid} references unknown {label}."
                    )
                non_mou.append(found)

        mou_scope: tuple[str | None, str | None] | None = None
        if mou_id is not None:
            mou_scope = mou_scopes.get((t_key, str(mou_id)))
            if mou_scope is None:
                raise ValueError(
                    f"M6.6 Stage 2B migration preflight failed: "
                    f"collaboration_outcomes row {oid} references unknown mou."
                )

        resolved_cid, resolved_did = _resolve_historical_outcome_scope(
            non_mou_scopes=non_mou,
            mou_scope=mou_scope,
        )
        if resolved_did is not None and resolved_cid is None:
            resolved_cid = dept_to_campus.get((t_key, resolved_did))
        if resolved_cid is not None or resolved_did is not None:
            updates.append((t_key, resolved_cid, resolved_did, str(oid)))
    return updates


def _backfill_collaboration_outcome_org_scope(apps: Any, schema_editor: Any) -> None:
    """Deterministically backfill `(campus_id, department_id)` on historical outcomes.

    Rules per M6-PO-10-B2 / B2-C1:
      - Derive `(campus_id, department_id)` only from linked `ResearchProject`,
        `Publication`, `Patent`, `SponsoredProject`, and/or enclosing `MouAgreement`.
      - If linked scopes conflict or cannot be determined, preserve `(NULL, NULL)`
        (`TENANT`-only visibility).
      - Never infer organizational scope from Company owner membership or location.
    """
    conn = schema_editor.connection
    if conn.vendor == "postgresql":
        with _temporary_owner_policies(conn), conn.cursor() as cursor:
            cursor.execute(
                "SELECT id, tenant_id, research_project_id, publication_id, "
                "patent_id, sponsored_project_id, mou_id "
                "FROM collaboration_outcomes "
                "WHERE campus_id IS NULL AND department_id IS NULL;"
            )
            outcomes = cursor.fetchall()
            if not outcomes:
                return

            cursor.execute("SELECT tenant_id, id, campus_id FROM departments;")
            dept_to_campus: dict[tuple[str, str], str] = {
                (str(tid), str(did)): str(cid) for tid, did, cid in cursor.fetchall()
            }

            _scope_queries: dict[str, str] = {
                "research_projects": (
                    "SELECT tenant_id, id, campus_id, department_id "
                    "FROM research_projects;"
                ),
                "publications": (
                    "SELECT tenant_id, id, campus_id, department_id FROM publications;"
                ),
                "patents": (
                    "SELECT tenant_id, id, campus_id, department_id FROM patents;"
                ),
                "sponsored_projects": (
                    "SELECT tenant_id, id, campus_id, department_id "
                    "FROM sponsored_projects;"
                ),
                "mou_agreements": (
                    "SELECT tenant_id, id, campus_id, department_id "
                    "FROM mou_agreements;"
                ),
            }

            def _fetch_scope_map(
                table_name: str,
            ) -> dict[tuple[str, str], tuple[str | None, str | None]]:
                cursor.execute(_scope_queries[table_name])
                return {
                    (str(tid), str(rid)): _norm_pair(cid, did, dept_to_campus, str(tid))
                    for tid, rid, cid, did in cursor.fetchall()
                }

            updates = _collect_outcome_updates(
                outcomes=outcomes,
                dept_to_campus=dept_to_campus,
                rp_scopes=_fetch_scope_map("research_projects"),
                pub_scopes=_fetch_scope_map("publications"),
                pat_scopes=_fetch_scope_map("patents"),
                sp_scopes=_fetch_scope_map("sponsored_projects"),
                mou_scopes=_fetch_scope_map("mou_agreements"),
            )
            for t_key, cid, did, oid in updates:
                cursor.execute(
                    "UPDATE collaboration_outcomes "
                    "SET campus_id = %s, department_id = %s "
                    "WHERE tenant_id = %s AND id = %s;",
                    [cid, did, t_key, oid],
                )

            cursor.execute(
                "SELECT id FROM collaboration_outcomes "
                "WHERE department_id IS NOT NULL AND campus_id IS NULL "
                "LIMIT 1;"
            )
            if (orphan := cursor.fetchone()) is not None:
                raise ValueError(
                    f"M6.6 Stage 2B migration preflight failed: "
                    f"collaboration_outcomes row {orphan[0]} has department_id "
                    "without a resolvable campus_id."
                )
        return

    CollaborationOutcome = apps.get_model("industryops", "CollaborationOutcome")
    Department = apps.get_model("organizations", "Department")
    ResearchProject = apps.get_model("researchops", "ResearchProject")
    Publication = apps.get_model("researchops", "Publication")
    Patent = apps.get_model("researchops", "Patent")
    SponsoredProject = apps.get_model("industryops", "SponsoredProject")
    MouAgreement = apps.get_model("industryops", "MouAgreement")

    raw_outcomes = list(
        CollaborationOutcome.objects.filter(
            campus_id__isnull=True, department_id__isnull=True
        ).values_list(
            "id",
            "tenant_id",
            "research_project_id",
            "publication_id",
            "patent_id",
            "sponsored_project_id",
            "mou_id",
        )
    )
    if not raw_outcomes:
        return

    dept_to_campus = {
        (str(tid), str(did)): str(cid)
        for tid, did, cid in Department.objects.values_list(
            "tenant_id", "id", "campus_id"
        )
    }

    def _orm_scope_map(
        model_cls: Any,
    ) -> dict[tuple[str, str], tuple[str | None, str | None]]:
        return {
            (str(tid), str(rid)): _norm_pair(cid, did, dept_to_campus, str(tid))
            for tid, rid, cid, did in model_cls.objects.values_list(
                "tenant_id", "id", "campus_id", "department_id"
            )
        }

    updates = _collect_outcome_updates(
        outcomes=raw_outcomes,
        dept_to_campus=dept_to_campus,
        rp_scopes=_orm_scope_map(ResearchProject),
        pub_scopes=_orm_scope_map(Publication),
        pat_scopes=_orm_scope_map(Patent),
        sp_scopes=_orm_scope_map(SponsoredProject),
        mou_scopes=_orm_scope_map(MouAgreement),
    )
    for _t_key, cid, did, oid in updates:
        CollaborationOutcome.objects.filter(id=uuid.UUID(oid)).update(
            campus_id=uuid.UUID(cid) if cid is not None else None,
            department_id=uuid.UUID(did) if did is not None else None,
        )


class Migration(migrations.Migration):
    """Add nullable hybrid org scope columns, backfill, index, check & composite FKs."""

    dependencies = [
        ("industryops", "0005_sponsored_project_org_scope"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
        ("researchops", "0006_researchops_m56_schema_and_constraints"),
    ]

    operations = [
        migrations.AddField(
            model_name="collaborationoutcome",
            name="campus_id",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="collaborationoutcome",
            name="department_id",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.RunPython(
            _backfill_collaboration_outcome_org_scope,
            reverse_code=migrations.RunPython.noop,
        ),
        migrations.AddIndex(
            model_name="collaborationoutcome",
            index=models.Index(
                fields=["tenant_id", "campus_id", "department_id", "-achieved_date"],
                name="idx_outcomes_org_scope",
            ),
        ),
        migrations.AddConstraint(
            model_name="collaborationoutcome",
            constraint=models.CheckConstraint(
                condition=Q(department_id__isnull=True) | Q(campus_id__isnull=False),
                name="chk_outcomes_dept_requires_campus",
            ),
        ),
        composite_fk_runsql(
            table_name="collaboration_outcomes",
            constraint_name="fk_outcomes_campus",
            columns=("tenant_id", "campus_id"),
            ref_table="campuses",
            ref_columns=("tenant_id", "id"),
            on_delete="RESTRICT",
        ),
        composite_fk_runsql(
            table_name="collaboration_outcomes",
            constraint_name="fk_outcomes_department",
            columns=("tenant_id", "department_id"),
            ref_table="departments",
            ref_columns=("tenant_id", "id"),
            on_delete="RESTRICT",
        ),
        composite_fk_runsql(
            table_name="collaboration_outcomes",
            constraint_name="fk_outcomes_campus_department",
            columns=("tenant_id", "campus_id", "department_id"),
            ref_table="departments",
            ref_columns=("tenant_id", "campus_id", "id"),
            on_delete="RESTRICT",
        ),
    ]
