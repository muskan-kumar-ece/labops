"""Enforce tenant-scoped case-insensitive uniqueness on natural keys (M5.2)."""

from __future__ import annotations

from typing import Any

import django.db.models.functions.text
from django.db import migrations, models


def _validate_case_insensitive_natural_keys(apps: Any, schema_editor: Any) -> None:
    """Verify and trim existing tenant roll_number & project_code keys under RLS."""
    Tenant = apps.get_model("organizations", "Tenant")
    StudentProfile = apps.get_model("researchops", "StudentProfile")
    ResearchProject = apps.get_model("researchops", "ResearchProject")

    is_pg = schema_editor.connection.vendor == "postgresql"
    for tid in Tenant.objects.order_by("id").values_list("id", flat=True):
        if is_pg:
            with schema_editor.connection.cursor() as cursor:
                cursor.execute(
                    "SELECT set_config('app.current_tenant_id', %s, true)",
                    [str(tid)],
                )
        try:
            seen_rolls: set[str] = set()
            for row in StudentProfile.objects.filter(tenant_id=tid).order_by(
                "created_at", "id"
            ):
                trimmed = (row.roll_number or "").strip()
                fold_key = trimmed.casefold()
                if fold_key in seen_rolls:
                    raise RuntimeError(
                        "Cannot apply uq_students_tenant_roll_lower: conflicting "
                        f"case-variant roll_number '{trimmed}' in tenant {tid}."
                    )
                seen_rolls.add(fold_key)
                if trimmed and trimmed != row.roll_number:
                    StudentProfile.objects.filter(tenant_id=tid, id=row.id).update(
                        roll_number=trimmed
                    )

            seen_codes: set[str] = set()
            for proj in ResearchProject.objects.filter(tenant_id=tid).order_by(
                "created_at", "id"
            ):
                trimmed_code = (proj.project_code or "").strip()
                fold_code = trimmed_code.casefold()
                if fold_code in seen_codes:
                    raise RuntimeError(
                        "Cannot apply uq_projects_tenant_code_lower: conflicting "
                        f"case-variant project_code '{trimmed_code}' in tenant {tid}."
                    )
                seen_codes.add(fold_code)
                if trimmed_code and trimmed_code != proj.project_code:
                    ResearchProject.objects.filter(tenant_id=tid, id=proj.id).update(
                        project_code=trimmed_code
                    )
        finally:
            if is_pg:
                with schema_editor.connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT set_config('app.current_tenant_id', '', true)"
                    )


class Migration(migrations.Migration):
    """Add PostgreSQL functional UniqueConstraints for roll_number & project_code."""

    dependencies = [
        ("researchops", "0004_researchops_m51_fks_rls_and_triggers"),
    ]

    operations = [
        migrations.RunPython(
            _validate_case_insensitive_natural_keys,
            reverse_code=migrations.RunPython.noop,
        ),
        migrations.AddConstraint(
            model_name="studentprofile",
            constraint=models.UniqueConstraint(
                models.F("tenant_id"),
                django.db.models.functions.text.Lower(
                    django.db.models.functions.text.Trim("roll_number")
                ),
                name="uq_students_tenant_roll_lower",
            ),
        ),
        migrations.AddConstraint(
            model_name="researchproject",
            constraint=models.UniqueConstraint(
                models.F("tenant_id"),
                django.db.models.functions.text.Lower(
                    django.db.models.functions.text.Trim("project_code")
                ),
                name="uq_projects_tenant_code_lower",
            ),
        ),
    ]
