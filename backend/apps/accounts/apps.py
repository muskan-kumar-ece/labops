"""Django AppConfig for accounts."""

from django.apps import AppConfig


class AccountsConfig(AppConfig):
    """Phase-0 module boundary configuration for accounts."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounts"
    verbose_name = "User Identity, Sessions and MFA"
