"""Django AppConfig for platform_admin."""

from django.apps import AppConfig


class PlatformAdminConfig(AppConfig):
    """Phase-0 module boundary configuration for platform_admin."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.platform_admin"
    verbose_name = "Isolated Platform Super Admin Control Plane"
