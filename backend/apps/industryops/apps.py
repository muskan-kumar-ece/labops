"""Django AppConfig for industryops registering MAX_COMPANIES usage hook."""

from __future__ import annotations

from django.apps import AppConfig


class IndustryOpsConfig(AppConfig):
    """Layer 2C module boundary & startup registrations for industryops."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.industryops"
    verbose_name = "Layer 2C: Industry Collaboration Management"

    def ready(self) -> None:
        from apps.core.quotas import register_entitlement_usage_counter
        from apps.industryops.quota_guards import (
            COMPANY_QUOTA_KEY,
            count_billable_companies,
        )

        # Register M6-PO-04 MAX_COMPANIES counter; D-04 doc authorizer waits for M6.2.
        register_entitlement_usage_counter(
            COMPANY_QUOTA_KEY,
            count_billable_companies,
        )
