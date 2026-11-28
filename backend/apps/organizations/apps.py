"""Django AppConfig for organizations."""

from django.apps import AppConfig


class OrganizationsConfig(AppConfig):
    """Phase-0 module boundary configuration for organizations."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.organizations"
    verbose_name = "Tenants, Campuses, Departments and Memberships"
