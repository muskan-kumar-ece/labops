"""Django AppConfig for permissions."""

from django.apps import AppConfig


class PermissionsConfig(AppConfig):
    """Phase-0 module boundary configuration for permissions."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.permissions"
    verbose_name = "RBAC Permissions, Roles and Overrides"
