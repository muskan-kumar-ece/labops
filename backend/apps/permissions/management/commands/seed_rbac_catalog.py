"""Idempotently seed canonical global RBAC permissions catalog."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from apps.permissions.role_services import ensure_permissions_catalog_seeded


class Command(BaseCommand):
    """Seed canonical permissions (optionally including GOV-015 proposed keys)."""

    help = "Seed canonical global RBAC permissions catalog into the database."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--include-proposed",
            action="store_true",
            help="Include GOV-015 provisional proposed permissions.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        del args
        created = ensure_permissions_catalog_seeded(
            include_proposed=bool(options.get("include_proposed", False))
        )
        self.stdout.write(
            self.style.SUCCESS(f"RBAC permissions catalog synced ({created} added).")
        )
