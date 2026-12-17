"""IndustryOps M6.1 tenant FKs, composite FKs, FORCE RLS & immutable triggers."""

from __future__ import annotations

from django.db import migrations

from apps.core.sql_migrations import (
    composite_fk_runsql,
    immutable_audit_trigger_runsql,
    tenant_fk_runsql,
    tier3_rls_runsql,
)

TENANT_FKS: tuple[tuple[str, str], ...] = (
    ("companies", "fk_companies_tenant"),
    ("company_contacts", "fk_company_contacts_tenant"),
    ("company_interactions", "fk_company_interactions_tenant"),
    ("mou_agreements", "fk_mou_agreements_tenant"),
    ("mou_status_history", "fk_mou_status_history_tenant"),
    ("internship_opportunities", "fk_intern_opp_tenant"),
    ("internship_applications", "fk_intern_app_tenant"),
    ("student_internships", "fk_student_internships_tenant"),
    ("faculty_industry_visits", "fk_faculty_visits_tenant"),
    ("sponsored_projects", "fk_sponsored_projects_tenant"),
    ("expert_sessions", "fk_expert_sessions_tenant"),
    ("collaboration_outcomes", "fk_collaboration_outcomes_tenant"),
    ("industry_documents", "fk_industry_documents_tenant"),
)

COMPOSITE_FKS: tuple[
    tuple[str, str, tuple[str, ...], str, tuple[str, ...], str],
    ...,
] = (
    # companies
    (
        "companies",
        "fk_companies_owner_membership",
        ("tenant_id", "owner_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "SET NULL (owner_membership_id)",
    ),
    # company_contacts
    (
        "company_contacts",
        "fk_company_contacts_company",
        ("tenant_id", "company_id"),
        "companies",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # company_interactions
    (
        "company_interactions",
        "fk_company_inter_company",
        ("tenant_id", "company_id"),
        "companies",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "company_interactions",
        "fk_company_inter_contact",
        ("tenant_id", "contact_id"),
        "company_contacts",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "company_interactions",
        "fk_company_inter_logged_by",
        ("tenant_id", "logged_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # mou_agreements
    (
        "mou_agreements",
        "fk_mous_company",
        ("tenant_id", "company_id"),
        "companies",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "mou_agreements",
        "fk_mous_campus",
        ("tenant_id", "campus_id"),
        "campuses",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "mou_agreements",
        "fk_mous_department",
        ("tenant_id", "department_id"),
        "departments",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # PG MATCH SIMPLE checks consistency when both campus_id & department_id are set.
    (
        "mou_agreements",
        "fk_mous_campus_department",
        ("tenant_id", "campus_id", "department_id"),
        "departments",
        ("tenant_id", "campus_id", "id"),
        "RESTRICT",
    ),
    (
        "mou_agreements",
        "fk_mous_signed_document",
        ("tenant_id", "signed_document_id"),
        "file_records",
        ("tenant_id", "id"),
        "SET NULL (signed_document_id)",
    ),
    (
        "mou_agreements",
        "fk_mous_created_by",
        ("tenant_id", "created_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # mou_status_history (append-only immutable ledger: all FKs RESTRICT)
    (
        "mou_status_history",
        "fk_mou_hist_mou",
        ("tenant_id", "mou_id"),
        "mou_agreements",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "mou_status_history",
        "fk_mou_hist_changed_by",
        ("tenant_id", "changed_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # internship_opportunities
    (
        "internship_opportunities",
        "fk_intern_opp_company",
        ("tenant_id", "company_id"),
        "companies",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "internship_opportunities",
        "fk_intern_opp_mou",
        ("tenant_id", "mou_id"),
        "mou_agreements",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "internship_opportunities",
        "fk_intern_opp_department",
        ("tenant_id", "department_id"),
        "departments",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "internship_opportunities",
        "fk_intern_opp_created_by",
        ("tenant_id", "created_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # internship_applications
    (
        "internship_applications",
        "fk_intern_app_opportunity",
        ("tenant_id", "opportunity_id"),
        "internship_opportunities",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "internship_applications",
        "fk_intern_app_student",
        ("tenant_id", "student_profile_id"),
        "student_profiles",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "internship_applications",
        "fk_intern_app_recorded_by",
        ("tenant_id", "recorded_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # student_internships
    (
        "student_internships",
        "fk_std_intern_student",
        ("tenant_id", "student_profile_id"),
        "student_profiles",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "student_internships",
        "fk_std_intern_company",
        ("tenant_id", "company_id"),
        "companies",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "student_internships",
        "fk_std_intern_opportunity",
        ("tenant_id", "opportunity_id"),
        "internship_opportunities",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "student_internships",
        "fk_std_intern_application",
        ("tenant_id", "application_id"),
        "internship_applications",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "student_internships",
        "fk_std_intern_mentor",
        ("tenant_id", "faculty_mentor_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "SET NULL (faculty_mentor_membership_id)",
    ),
    (
        "student_internships",
        "fk_std_intern_certificate",
        ("tenant_id", "certificate_file_id"),
        "file_records",
        ("tenant_id", "id"),
        "SET NULL (certificate_file_id)",
    ),
    # faculty_industry_visits
    (
        "faculty_industry_visits",
        "fk_fac_visits_company",
        ("tenant_id", "company_id"),
        "companies",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "faculty_industry_visits",
        "fk_fac_visits_department",
        ("tenant_id", "department_id"),
        "departments",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "faculty_industry_visits",
        "fk_fac_visits_lead_faculty",
        ("tenant_id", "lead_faculty_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # sponsored_projects
    (
        "sponsored_projects",
        "fk_spon_proj_company",
        ("tenant_id", "company_id"),
        "companies",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "sponsored_projects",
        "fk_spon_proj_mou",
        ("tenant_id", "mou_id"),
        "mou_agreements",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "sponsored_projects",
        "fk_sponsored_research_project",
        ("tenant_id", "research_project_id"),
        "research_projects",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "sponsored_projects",
        "fk_spon_proj_managed_by",
        ("tenant_id", "managed_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # expert_sessions
    (
        "expert_sessions",
        "fk_exp_sess_company",
        ("tenant_id", "company_id"),
        "companies",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "expert_sessions",
        "fk_exp_sess_department",
        ("tenant_id", "department_id"),
        "departments",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "expert_sessions",
        "fk_exp_sess_coordinator",
        ("tenant_id", "coordinator_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # collaboration_outcomes
    (
        "collaboration_outcomes",
        "fk_outcomes_company",
        ("tenant_id", "company_id"),
        "companies",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "collaboration_outcomes",
        "fk_outcomes_sponsored_proj",
        ("tenant_id", "sponsored_project_id"),
        "sponsored_projects",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "collaboration_outcomes",
        "fk_outcomes_mou",
        ("tenant_id", "mou_id"),
        "mou_agreements",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "collaboration_outcomes",
        "fk_outcome_research_project",
        ("tenant_id", "research_project_id"),
        "research_projects",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "collaboration_outcomes",
        "fk_outcome_publication",
        ("tenant_id", "publication_id"),
        "publications",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "collaboration_outcomes",
        "fk_outcome_patent",
        ("tenant_id", "patent_id"),
        "patents",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "collaboration_outcomes",
        "fk_outcomes_recorded_by",
        ("tenant_id", "recorded_by_membership_id"),
        "memberships",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    # industry_documents
    (
        "industry_documents",
        "fk_ind_docs_company",
        ("tenant_id", "company_id"),
        "companies",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "industry_documents",
        "fk_ind_docs_mou",
        ("tenant_id", "mou_id"),
        "mou_agreements",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "industry_documents",
        "fk_ind_docs_sponsored_proj",
        ("tenant_id", "sponsored_project_id"),
        "sponsored_projects",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "industry_documents",
        "fk_ind_docs_file_record",
        ("tenant_id", "file_record_id"),
        "file_records",
        ("tenant_id", "id"),
        "RESTRICT",
    ),
)

MUTABLE_RLS_TABLES: tuple[str, ...] = (
    "companies",
    "company_contacts",
    "company_interactions",
    "mou_agreements",
    "internship_opportunities",
    "internship_applications",
    "student_internships",
    "faculty_industry_visits",
    "sponsored_projects",
    "expert_sessions",
    "collaboration_outcomes",
    "industry_documents",
)


class Migration(migrations.Migration):
    """Apply tenant composite FKs, FORCE RLS & append-only MoU history guards."""

    dependencies = [
        ("industryops", "0001_initial"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
        ("documents", "0002_file_records_constraints_and_rls"),
        ("researchops", "0004_researchops_m51_fks_rls_and_triggers"),
        ("audit", "0002_audit_constraints_rls_and_triggers"),
    ]

    operations = [
        *(
            tenant_fk_runsql(table_name, constraint_name)
            for table_name, constraint_name in TENANT_FKS
        ),
        *(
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
            ) in COMPOSITE_FKS
        ),
        *(tier3_rls_runsql(table_name) for table_name in MUTABLE_RLS_TABLES),
        tier3_rls_runsql("mou_status_history", for_actions=("SELECT", "INSERT")),
        migrations.RunSQL(
            sql=(
                "REVOKE UPDATE, DELETE, TRUNCATE ON mou_status_history FROM labops_app;"
            ),
            reverse_sql=("GRANT UPDATE, DELETE ON mou_status_history TO labops_app;"),
        ),
        immutable_audit_trigger_runsql(
            "mou_status_history",
            trigger_name="trg_mou_status_history_immutable",
        ),
    ]
