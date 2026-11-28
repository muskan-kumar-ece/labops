"""Django AppConfig for audit."""

from django.apps import AppConfig


class AuditConfig(AppConfig):
    """Phase-0 module boundary configuration for audit."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.audit"
    verbose_name = "Immutable Tenant and Platform Audit Trails"
