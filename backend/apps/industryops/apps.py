"""Django AppConfig for IndustryOps (M6.1/M6.2 quota counters & D-04 document auth)."""

from __future__ import annotations

from django.apps import AppConfig


class IndustryOpsConfig(AppConfig):
    """Configuration hook registering IndustryOps quota counters & document access."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.industryops"
    verbose_name = "IndustryOps Partnership & Placement Operations"

    def ready(self) -> None:
        from apps.core.quotas import register_entitlement_usage_counter
        from apps.documents.models import DocumentModule
        from apps.documents.services import register_module_document_authorizer
        from apps.industryops.quota_guards import (
            COMPANY_QUOTA_KEY,
            count_billable_companies,
        )
        from apps.industryops.services.documents import (
            authorize_industryops_document_access,
        )

        register_entitlement_usage_counter(
            COMPANY_QUOTA_KEY,
            count_billable_companies,
        )
        register_module_document_authorizer(
            module=DocumentModule.INDUSTRYOPS,
            authorizer=authorize_industryops_document_access,
        )
