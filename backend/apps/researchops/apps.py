"""Django AppConfig for researchops."""

from django.apps import AppConfig


class ResearchOpsConfig(AppConfig):
    """Layer 2B module boundary & startup registrations for researchops."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.researchops"
    verbose_name = "Layer 2B: Research and Innovation Management"

    def ready(self) -> None:
        from apps.core.quotas import register_entitlement_usage_counter
        from apps.documents.models import DocumentModule
        from apps.documents.services import register_module_document_authorizer
        from apps.researchops.quota_guards import (
            FACULTY_RESEARCH_QUOTA_KEY,
            INNOVATION_PROJECT_QUOTA_KEY,
            STUDENT_PROJECT_QUOTA_KEY,
            count_faculty_research_projects,
            count_innovation_projects,
            count_student_projects,
        )
        from apps.researchops.services.documents import (
            authorize_researchops_document_access,
        )

        # Register approved GOV-004 counters across all three ResearchProject types.
        register_entitlement_usage_counter(
            FACULTY_RESEARCH_QUOTA_KEY, count_faculty_research_projects
        )
        register_entitlement_usage_counter(
            STUDENT_PROJECT_QUOTA_KEY, count_student_projects
        )
        register_entitlement_usage_counter(
            INNOVATION_PROJECT_QUOTA_KEY, count_innovation_projects
        )
        register_module_document_authorizer(
            module=DocumentModule.RESEARCHOPS,
            authorizer=authorize_researchops_document_access,
        )
