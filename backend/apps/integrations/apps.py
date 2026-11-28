"""Django AppConfig for integrations."""

from django.apps import AppConfig


class IntegrationsConfig(AppConfig):
    """Phase-0 module boundary configuration for integrations."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.integrations"
    verbose_name = "Cross-Module Workflows and Adapters"
