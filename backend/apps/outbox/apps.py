"""Django AppConfig for outbox."""

from django.apps import AppConfig


class OutboxConfig(AppConfig):
    """Phase-0 module boundary configuration for outbox."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.outbox"
    verbose_name = "Transactional Outbox and Idempotent Consumers"
