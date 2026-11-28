"""Django AppConfig for labops."""

from django.apps import AppConfig


class LabOpsConfig(AppConfig):
    """Phase-0 module boundary configuration for labops."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.labops"
    verbose_name = "Layer 2A: Laboratory Operations Management"
