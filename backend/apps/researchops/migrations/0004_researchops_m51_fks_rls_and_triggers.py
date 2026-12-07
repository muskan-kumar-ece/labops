"""ResearchOps composite FKs, Tier-3 FORCE RLS, and append-only triggers (M5.1)."""

from __future__ import annotations

from django.db import migrations

from apps.core.sql_migrations import (
    composite_fk_runsql,
    immutable_audit_trigger_runsql,
    tenant_fk_runsql,
    tier3_rls_runsql,
)

_TENANT_FK_TABLES: tuple[tuple[str, str], ...] = (
    ("faculty_profiles", "fk_faculty_profiles_tenant"),
    ("student_profiles", "fk_student_profiles_tenant"),
    ("research_project_members", "fk_proj_members_tenant"),
    ("project_guides", "fk_project_guides_tenant"),
    ("research_milestones", "fk_research_milestones_tenant"),
    ("project_status_history", "fk_proj_status_hist_tenant"),
    ("research_funding", "fk_research_funding_tenant"),
    ("funding_transactions", "fk_funding_tx_tenant"),
    ("publications", "fk_publications_tenant"),
    ("publication_authors", "fk_pub_authors_tenant"),
    ("patents", "fk_patents_tenant"),
    ("innovation_projects", "fk_innovation_projects_tenant"),
    ("prototype_records", "fk_prototype_records_tenant"),
    ("project_documents", "fk_project_documents_tenant"),
)

_COMPOSITE_FKS: tuple[
    tuple[str, str, tuple[str, ...], str, tuple[str, ...], str], ...
] = (
    # §5.1 faculty_profiles
    (
        "faculty_profiles",
        "fk_faculty_profiles_membership",
        ("tenant_id", "membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "faculty_profiles",
        "fk_faculty_profiles_dept",
        ("tenant_id", "campus_id", "department_id"),
        "departments",
        ("tenant_id", "campus_id", "id"),
        "RESTRICT",
    ),
    # §5.2 student_profiles
    (
        "student_profiles",
        "fk_student_profiles_dept",
        ("tenant_id", "campus_id", "department_id"),
        "departments",
        ("tenant_id", "campus_id", "id"),
        "RESTRICT",
    ),
    (
        "student_profiles",
        "fk_student_profiles_membership",
        ("tenant_id", "membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "SET NULL (membership_id)",
    ),
    # §5.4 research_project_members
    (
        "research_project_members",
        "fk_proj_members_project",
        ("tenant_id", "research_project_id"),
        "research_projects",
        ("tenant_id", "id"),
        "CASCADE",
    ),
    (
        "research_project_members",
        "fk_proj_members_membership",
        ("tenant_id", "membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "research_project_members",
        "fk_proj_members_student",
        ("tenant_id", "student_profile_id"),
        "student_profiles",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §5.5 project_guides
    (
        "project_guides",
        "fk_project_guides_project",
        ("tenant_id", "research_project_id"),
        "research_projects",
        ("tenant_id", "id"),
        "CASCADE",
    ),
    (
        "project_guides",
        "fk_project_guides_guide",
        ("tenant_id", "guide_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "project_guides",
        "fk_project_guides_assigned_by",
        ("tenant_id", "assigned_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §5.6 research_milestones
    (
        "research_milestones",
        "fk_research_milestones_project",
        ("tenant_id", "research_project_id"),
        "research_projects",
        ("tenant_id", "id"),
        "CASCADE",
    ),
    # §5.7 project_status_history (immutable history blocks project hard-delete)
    (
        "project_status_history",
        "fk_proj_status_hist_project",
        ("tenant_id", "research_project_id"),
        "research_projects",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "project_status_history",
        "fk_proj_status_hist_changed_by",
        ("tenant_id", "changed_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §5.8 research_funding
    (
        "research_funding",
        "fk_research_funding_project",
        ("tenant_id", "research_project_id"),
        "research_projects",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §5.9 funding_transactions
    (
        "funding_transactions",
        "fk_funding_tx_funding",
        ("tenant_id", "research_funding_id"),
        "research_funding",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "funding_transactions",
        "fk_funding_tx_recorded_by",
        ("tenant_id", "recorded_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §5.10 publications
    (
        "publications",
        "fk_publications_dept",
        ("tenant_id", "campus_id", "department_id"),
        "departments",
        ("tenant_id", "campus_id", "id"),
        "RESTRICT",
    ),
    (
        "publications",
        "fk_publications_project",
        ("tenant_id", "research_project_id"),
        "research_projects",
        ("tenant_id", "id"),
        "SET NULL (research_project_id)",
    ),
    (
        "publications",
        "fk_publications_verified_by",
        ("tenant_id", "verified_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "SET NULL (verified_by_membership_id)",
    ),
    (
        "publications",
        "fk_publications_created_by",
        ("tenant_id", "created_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §5.11 publication_authors
    (
        "publication_authors",
        "fk_pub_authors_publication",
        ("tenant_id", "publication_id"),
        "publications",
        ("tenant_id", "id"),
        "CASCADE",
    ),
    (
        "publication_authors",
        "fk_pub_authors_membership",
        ("tenant_id", "membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "publication_authors",
        "fk_pub_authors_student",
        ("tenant_id", "student_profile_id"),
        "student_profiles",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # §5.12 patents
    (
        "patents",
        "fk_patents_dept",
        ("tenant_id", "campus_id", "department_id"),
        "departments",
        ("tenant_id", "campus_id", "id"),
        "RESTRICT",
    ),
    (
        "patents",
        "fk_patents_project",
        ("tenant_id", "research_project_id"),
        "research_projects",
        ("tenant_id", "id"),
        "SET NULL (research_project_id)",
    ),
    (
        "patents",
        "fk_patents_lead_inventor",
        ("tenant_id", "lead_inventor_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "SET NULL (lead_inventor_membership_id)",
    ),
    (
        "patents",
        "fk_patents_doc_file",
        ("tenant_id", "document_file_id"),
        "file_records",
        ("tenant_id", "id"),
        "SET NULL (document_file_id)",
    ),
    # §5.13 innovation_projects
    (
        "innovation_projects",
        "fk_innovation_projects_project",
        ("tenant_id", "research_project_id"),
        "research_projects",
        ("tenant_id", "id"),
        "CASCADE",
    ),
    # §5.14 prototype_records
    (
        "prototype_records",
        "fk_prototype_records_project",
        ("tenant_id", "research_project_id"),
        "research_projects",
        ("tenant_id", "id"),
        "CASCADE",
    ),
    (
        "prototype_records",
        "fk_prototype_records_photo_file",
        ("tenant_id", "photo_file_id"),
        "file_records",
        ("tenant_id", "id"),
        "SET NULL (photo_file_id)",
    ),
    # §5.15 project_documents
    (
        "project_documents",
        "fk_project_documents_project",
        ("tenant_id", "research_project_id"),
        "research_projects",
        ("tenant_id", "id"),
        "CASCADE",
    ),
    (
        "project_documents",
        "fk_project_documents_milestone",
        ("tenant_id", "research_project_id", "milestone_id"),
        "research_milestones",
        ("tenant_id", "research_project_id", "id"),
        "SET NULL (milestone_id)",
    ),
    (
        "project_documents",
        "fk_project_documents_file",
        ("tenant_id", "file_record_id"),
        "file_records",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
)

_MUTABLE_RLS_TABLES: tuple[str, ...] = (
    "faculty_profiles",
    "student_profiles",
    "research_project_members",
    "project_guides",
    "research_milestones",
    "research_funding",
    "publications",
    "publication_authors",
    "patents",
    "innovation_projects",
    "prototype_records",
    "project_documents",
)

_IMMUTABLE_TABLES: tuple[tuple[str, str], ...] = (
    ("project_status_history", "trg_project_status_history_immutable"),
    ("funding_transactions", "trg_funding_transactions_immutable"),
)


def _strict_append_only_ops(
    table_name: str, trigger_name: str
) -> list[migrations.RunSQL]:
    """Enforce Tier-3 RLS (SELECT/INSERT) + REVOKE UPDATE/DELETE + DB trigger."""
    return [
        tier3_rls_runsql(table_name, for_actions=("SELECT", "INSERT")),
        migrations.RunSQL(
            sql=f"REVOKE UPDATE, DELETE ON {table_name} FROM labops_app;",
            reverse_sql=f"GRANT UPDATE, DELETE ON {table_name} TO labops_app;",
        ),
        immutable_audit_trigger_runsql(table_name, trigger_name=trigger_name),
    ]


class Migration(migrations.Migration):
    """Apply tenant FKs, composite FKs, FORCE RLS, and append-only triggers."""

    dependencies = [
        ("researchops", "0003_researchops_m51_core_tables"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
        ("documents", "0002_file_records_constraints_and_rls"),
        ("audit", "0002_audit_constraints_rls_and_triggers"),
    ]

    operations = [
        *[
            tenant_fk_runsql(table_name, constraint_name)
            for table_name, constraint_name in _TENANT_FK_TABLES
        ],
        *[
            composite_fk_runsql(
                table_name=table_name,
                constraint_name=constraint_name,
                columns=columns,
                ref_table=ref_table,
                ref_columns=ref_columns,
                on_delete=on_delete,
            )
            for (
                table_name,
                constraint_name,
                columns,
                ref_table,
                ref_columns,
                on_delete,
            ) in _COMPOSITE_FKS
        ],
        *[tier3_rls_runsql(table_name) for table_name in _MUTABLE_RLS_TABLES],
        *[
            op
            for table_name, trigger_name in _IMMUTABLE_TABLES
            for op in _strict_append_only_ops(table_name, trigger_name)
        ],
    ]
