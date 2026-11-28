"""Django AppConfig for analytics."""

from django.apps import AppConfig


class AnalyticsConfig(AppConfig):
    """Phase-0 module boundary configuration for analytics."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.analytics"
    verbose_name = "Scoped Institutional and Module KPIs"
