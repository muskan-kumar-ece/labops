"""Django AppConfig for reports."""

from django.apps import AppConfig


class ReportsConfig(AppConfig):
    """Phase-0 module boundary configuration for reports."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.reports"
    verbose_name = "Sanitized Async CSV and PDF Reports and Exports"
