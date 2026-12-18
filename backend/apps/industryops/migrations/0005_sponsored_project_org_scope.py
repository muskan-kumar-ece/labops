"""M6.6 Stage 1: SponsoredProject hybrid organizational scope and backfill."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from django.db import migrations, models
from django.db.models import Q

from apps.core.sql_migrations import composite_fk_runsql


@contextmanager
def _temporary_owner_policies(connection: Any) -> Iterator[None]:
    """Allow table-owner migration role to backfill SponsoredProject under FORCE RLS."""
    created: list[tuple[str, str]] = []
    targets: tuple[tuple[str, str], ...] = (
        ("research_projects", "SELECT"),
        ("mou_agreements", "SELECT"),
        ("departments", "SELECT"),
        ("sponsored_projects", "ALL"),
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
            policy_name = f"_tmp_m66_spon_backfill_{table_name}"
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


def _backfill_sponsored_project_org_scope(apps: Any, schema_editor: Any) -> None:
    """Deterministically backfill `(campus_id, department_id)` on historical rows.

    Precedence per M6-PO-10-B1:
      1. Linked `ResearchProject` (`campus_id`, `department_id`).
      2. Otherwise linked `MouAgreement` (`campus_id`, `department_id`).
      3. Leave unresolvable records `(NULL, NULL)` (`TENANT`-only).
      Never infer scope from `Company.owner_membership_id` or company location.
    """
    conn = schema_editor.connection
    if conn.vendor == "postgresql":
        with _temporary_owner_policies(conn), conn.cursor() as cursor:
            # 1. Linked ResearchProject takes precedence over any MoU.
            cursor.execute(
                "UPDATE sponsored_projects AS sp "
                "SET campus_id = rp.campus_id, "
                "    department_id = rp.department_id "
                "FROM research_projects AS rp "
                "WHERE sp.research_project_id IS NOT NULL "
                "  AND sp.campus_id IS NULL "
                "  AND sp.department_id IS NULL "
                "  AND rp.tenant_id = sp.tenant_id "
                "  AND rp.id = sp.research_project_id;"
            )
            # 2. Otherwise fall back to linked MoU organizational scope only.
            cursor.execute(
                "UPDATE sponsored_projects AS sp "
                "SET campus_id = COALESCE(m.campus_id, d.campus_id), "
                "    department_id = m.department_id "
                "FROM mou_agreements AS m "
                "LEFT JOIN departments AS d "
                "  ON d.tenant_id = m.tenant_id "
                " AND d.id = m.department_id "
                "WHERE sp.research_project_id IS NULL "
                "  AND sp.mou_id IS NOT NULL "
                "  AND sp.campus_id IS NULL "
                "  AND sp.department_id IS NULL "
                "  AND m.tenant_id = sp.tenant_id "
                "  AND m.id = sp.mou_id "
                "  AND ("
                "      COALESCE(m.campus_id, d.campus_id) IS NOT NULL "
                "      OR m.department_id IS NOT NULL"
                "  );"
            )
            cursor.execute(
                "SELECT id FROM sponsored_projects "
                "WHERE department_id IS NOT NULL AND campus_id IS NULL "
                "LIMIT 1;"
            )
            if (orphan := cursor.fetchone()) is not None:
                raise ValueError(
                    f"M6.6 migration preflight failed: sponsored_projects row "
                    f"{orphan[0]} has department_id without a resolvable campus_id."
                )
        return

    SponsoredProject = apps.get_model("industryops", "SponsoredProject")
    ResearchProject = apps.get_model("researchops", "ResearchProject")
    MouAgreement = apps.get_model("industryops", "MouAgreement")
    Department = apps.get_model("organizations", "Department")

    for sp in SponsoredProject.objects.filter(
        campus_id__isnull=True, department_id__isnull=True
    ):
        if sp.research_project_id is not None:
            rp = ResearchProject.objects.filter(
                tenant_id=sp.tenant_id, id=sp.research_project_id
            ).first()
            if rp is None:
                raise ValueError(
                    f"M6.6 migration preflight failed: sponsored_projects row {sp.id} "
                    "references unknown research_project."
                )
            sp.campus_id = rp.campus_id
            sp.department_id = rp.department_id
            sp.save(update_fields=["campus_id", "department_id"])
            continue

        if sp.mou_id is not None:
            mou = MouAgreement.objects.filter(
                tenant_id=sp.tenant_id, id=sp.mou_id
            ).first()
            if mou is None:
                raise ValueError(
                    f"M6.6 migration preflight failed: sponsored_projects row {sp.id} "
                    "references unknown mou."
                )
            resolved_campus = mou.campus_id
            if mou.department_id is not None and resolved_campus is None:
                dept = Department.objects.filter(
                    tenant_id=sp.tenant_id, id=mou.department_id
                ).first()
                if dept is None:
                    raise ValueError(
                        f"M6.6 migration preflight failed: mou row {mou.id} "
                        "references unknown department."
                    )
                resolved_campus = dept.campus_id
            if resolved_campus is not None or mou.department_id is not None:
                sp.campus_id = resolved_campus
                sp.department_id = mou.department_id
                sp.save(update_fields=["campus_id", "department_id"])


class Migration(migrations.Migration):
    """Add nullable hybrid org scope columns, backfill, index, check & composite FKs."""

    dependencies = [
        ("industryops", "0004_student_internship_offered_default"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
        ("researchops", "0004_researchops_m51_fks_rls_and_triggers"),
    ]

    operations = [
        migrations.AddField(
            model_name="sponsoredproject",
            name="campus_id",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="sponsoredproject",
            name="department_id",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.RunPython(
            _backfill_sponsored_project_org_scope,
            reverse_code=migrations.RunPython.noop,
        ),
        migrations.AddIndex(
            model_name="sponsoredproject",
            index=models.Index(
                fields=["tenant_id", "campus_id", "department_id", "status"],
                name="idx_spon_proj_org_scope",
            ),
        ),
        migrations.AddConstraint(
            model_name="sponsoredproject",
            constraint=models.CheckConstraint(
                condition=Q(department_id__isnull=True) | Q(campus_id__isnull=False),
                name="chk_spon_proj_dept_requires_campus",
            ),
        ),
        composite_fk_runsql(
            table_name="sponsored_projects",
            constraint_name="fk_spon_proj_campus",
            columns=("tenant_id", "campus_id"),
            ref_table="campuses",
            ref_columns=("tenant_id", "id"),
            on_delete="RESTRICT",
        ),
        composite_fk_runsql(
            table_name="sponsored_projects",
            constraint_name="fk_spon_proj_department",
            columns=("tenant_id", "department_id"),
            ref_table="departments",
            ref_columns=("tenant_id", "id"),
            on_delete="RESTRICT",
        ),
        composite_fk_runsql(
            table_name="sponsored_projects",
            constraint_name="fk_spon_proj_campus_department",
            columns=("tenant_id", "campus_id", "department_id"),
            ref_table="departments",
            ref_columns=("tenant_id", "campus_id", "id"),
            on_delete="RESTRICT",
        ),
    ]
