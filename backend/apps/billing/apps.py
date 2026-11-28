"""Django AppConfig for billing."""

from django.apps import AppConfig


class BillingConfig(AppConfig):
    """Phase-0 module boundary configuration for billing."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.billing"
    verbose_name = "Invoices and Manual Payment Verification"
