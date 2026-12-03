"""Django AppConfig for labops registering quotas and document scope hooks."""

from __future__ import annotations

from django.apps import AppConfig


class LabOpsConfig(AppConfig):
    """Phase-0/4 module boundary configuration for labops."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.labops"
    verbose_name = "Layer 2A: Laboratory Operations Management"

    def ready(self) -> None:
        from apps.core.quotas import register_entitlement_usage_counter
        from apps.documents.models import DocumentModule
        from apps.documents.services import register_module_document_authorizer
        from apps.labops.quota_guards import (
            ASSET_QUOTA_KEY,
            LABORATORY_QUOTA_KEY,
            count_billable_laboratories,
            count_non_retired_assets,
        )
        from apps.labops.services.documents import authorize_labops_document_access

        register_entitlement_usage_counter(
            LABORATORY_QUOTA_KEY,
            count_billable_laboratories,
        )
        register_entitlement_usage_counter(
            ASSET_QUOTA_KEY,
            count_non_retired_assets,
        )
        register_module_document_authorizer(
            module=DocumentModule.LABOPS,
            authorizer=authorize_labops_document_access,
        )
