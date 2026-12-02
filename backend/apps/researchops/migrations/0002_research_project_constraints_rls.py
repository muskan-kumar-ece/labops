"""Enforce research_projects composite FKs & Tier-3 FORCE RLS (`GOV-036`)."""

from __future__ import annotations

from django.db import migrations

from apps.core.sql_migrations import (
    composite_fk_runsql,
    tenant_fk_runsql,
    tier3_rls_runsql,
)


class Migration(migrations.Migration):
    dependencies = [
        ("researchops", "0001_initial"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
    ]

    operations = [
        tenant_fk_runsql("research_projects", "fk_research_projects_tenant"),
        composite_fk_runsql(
            table_name="research_projects",
            constraint_name="fk_research_projects_department",
            columns=("tenant_id", "campus_id", "department_id"),
            ref_table="departments",
            ref_columns=("tenant_id", "campus_id", "id"),
            on_delete="RESTRICT",
        ),
        composite_fk_runsql(
            table_name="research_projects",
            constraint_name="fk_research_projects_pi_membership",
            columns=("tenant_id", "principal_investigator_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="SET NULL (principal_investigator_id)",
        ),
        composite_fk_runsql(
            table_name="research_projects",
            constraint_name="fk_research_projects_created_by",
            columns=("tenant_id", "created_by_membership_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="RESTRICT",
        ),
        tier3_rls_runsql("research_projects"),
    ]
