"""Django AppConfig for notifications."""

from django.apps import AppConfig


class NotificationsConfig(AppConfig):
    """Module boundary configuration for alerts and user preferences."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.notifications"
    verbose_name = "Notifications and Alert Delivery"

    def ready(self) -> None:
        from apps.notifications.consumers import register_notification_consumers

        register_notification_consumers()
