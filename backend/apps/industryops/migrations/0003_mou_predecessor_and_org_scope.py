"""M6.3 additive MoU predecessor lineage, org-scope DB check, and backfill."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any

from django.db import migrations, models
from django.db.models import F, Q

from apps.core.sql_migrations import composite_fk_runsql


@contextmanager
def _temporary_owner_policies(connection: Any) -> Any:
    """Allow table-owner migration role to backfill MouAgreement under FORCE RLS."""
    created: list[tuple[str, str]] = []
    targets: tuple[tuple[str, str], ...] = (
        ("departments", "SELECT"),
        ("mou_agreements", "ALL"),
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
            policy_name = f"_tmp_m63_backfill_{table_name}"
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


def _backfill_mou_campus_and_preflight(apps: Any, schema_editor: Any) -> None:
    """Populate campus_id from departments for pre-M6.3 department-scoped MoUs."""
    conn = schema_editor.connection
    if conn.vendor == "postgresql":
        with _temporary_owner_policies(conn), conn.cursor() as cursor:
            cursor.execute(
                "UPDATE mou_agreements AS m "
                "SET campus_id = d.campus_id "
                "FROM departments AS d "
                "WHERE m.department_id IS NOT NULL "
                "  AND m.campus_id IS NULL "
                "  AND d.tenant_id = m.tenant_id "
                "  AND d.id = m.department_id;"
            )
            cursor.execute(
                "SELECT id FROM mou_agreements "
                "WHERE department_id IS NOT NULL AND campus_id IS NULL "
                "LIMIT 1;"
            )
            if (orphan := cursor.fetchone()) is not None:
                raise ValueError(
                    f"M6.3 migration preflight failed: mou_agreements row {orphan[0]} "
                    "has department_id without a resolvable campus_id."
                )
        return

    MouAgreement = apps.get_model("industryops", "MouAgreement")
    Department = apps.get_model("organizations", "Department")
    for mou in MouAgreement.objects.filter(
        department_id__isnull=False, campus_id__isnull=True
    ):
        dept = Department.objects.filter(
            tenant_id=mou.tenant_id, id=mou.department_id
        ).first()
        if dept is None:
            raise ValueError(
                f"M6.3 migration preflight failed: mou_agreements row {mou.id} "
                "references unknown department."
            )
        mou.campus_id = dept.campus_id
        mou.save(update_fields=["campus_id"])


class Migration(migrations.Migration):
    """Add predecessor_mou_id, linear renewal uniqueness, and D-07 dept check."""

    dependencies = [
        ("industryops", "0002_industryops_constraints_rls_and_triggers"),
    ]

    operations = [
        migrations.AddField(
            model_name="mouagreement",
            name="predecessor_mou_id",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.RunPython(
            _backfill_mou_campus_and_preflight,
            reverse_code=migrations.RunPython.noop,
        ),
        migrations.AddConstraint(
            model_name="mouagreement",
            constraint=models.CheckConstraint(
                condition=Q(department_id__isnull=True) | Q(campus_id__isnull=False),
                name="chk_mou_dept_requires_campus",
            ),
        ),
        migrations.AddConstraint(
            model_name="mouagreement",
            constraint=models.CheckConstraint(
                condition=(
                    Q(predecessor_mou_id__isnull=True) | ~Q(predecessor_mou_id=F("id"))
                ),
                name="chk_mou_no_self_predecessor",
            ),
        ),
        migrations.AddConstraint(
            model_name="mouagreement",
            constraint=models.UniqueConstraint(
                condition=Q(predecessor_mou_id__isnull=False),
                fields=("tenant_id", "predecessor_mou_id"),
                name="uq_mou_predecessor",
            ),
        ),
        composite_fk_runsql(
            table_name="mou_agreements",
            constraint_name="fk_mous_predecessor",
            columns=("tenant_id", "predecessor_mou_id"),
            ref_table="mou_agreements",
            ref_columns=("tenant_id", "id"),
            on_delete="RESTRICT",
        ),
    ]
