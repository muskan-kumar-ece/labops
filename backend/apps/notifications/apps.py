"""Django AppConfig for notifications."""

from django.apps import AppConfig


class NotificationsConfig(AppConfig):
    """Phase-0 module boundary configuration for notifications."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.notifications"
    verbose_name = "Outbox Notification Fan-out and Inbox"
