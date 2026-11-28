"""Core Django AppConfig executing fail-fast environment validation on boot."""

from __future__ import annotations

import os
import sys

from django.apps import AppConfig


class CoreConfig(AppConfig):
    """App configuration for shared core foundations."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"
    verbose_name = "Core Shared Foundation"

    def ready(self) -> None:
        from apps.core.env_validation import configure_sentry, validate_environment

        # Offline schema/static commands validate basic bounds without prod checks
        management_cmd = sys.argv[1] if len(sys.argv) > 1 else ""
        if management_cmd in {"makemigrations", "collectstatic", "spectacular"}:
            validate_environment(strict=False)
        else:
            validate_environment()

        if os.environ.get("SENTRY_DSN"):
            configure_sentry()
