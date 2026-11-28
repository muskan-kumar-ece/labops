"""Django AppConfig for subscriptions."""

from django.apps import AppConfig


class SubscriptionsConfig(AppConfig):
    """Phase-0 module boundary configuration for subscriptions."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.subscriptions"
    verbose_name = "Subscriptions, Entitlements and Guards"
