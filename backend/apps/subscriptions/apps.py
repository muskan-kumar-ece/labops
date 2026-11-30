"""Django AppConfig for subscriptions registering Layer-1 quota provider."""

from django.apps import AppConfig


class SubscriptionsConfig(AppConfig):
    """Module boundary configuration for subscriptions & entitlements."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.subscriptions"
    verbose_name = "Subscriptions, Plans, and Entitlements"

    def ready(self) -> None:
        from apps.subscriptions.services import register_subscription_provider

        register_subscription_provider()
