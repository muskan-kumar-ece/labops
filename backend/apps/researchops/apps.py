"""Django AppConfig for researchops."""

from django.apps import AppConfig


class ResearchOpsConfig(AppConfig):
    """Phase-0 module boundary configuration for researchops."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.researchops"
    verbose_name = "Layer 2B: Research and Innovation Management"
