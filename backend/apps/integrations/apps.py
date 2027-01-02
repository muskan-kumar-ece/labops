"""Django AppConfig for cross-module integrations & outbox consumer wiring."""

from django.apps import AppConfig


class IntegrationsConfig(AppConfig):
    """Registers outbox consumers cleanly without downward circular imports."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.integrations"
    verbose_name = "Cross-Module Workflows and Outbox Dispatcher"

    def ready(self) -> None:
        from apps.integrations.consumers import (
            register_default_consumers,
            register_workflow_consumers,
        )

        register_default_consumers()
        register_workflow_consumers()
