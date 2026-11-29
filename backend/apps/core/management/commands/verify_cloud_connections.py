"""Verify live connectivity to Neon PG 16, Upstash Redis, Celery, and S3/R2."""

from __future__ import annotations

import sys
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.core.cloud_checks import (
    CloudCheckResult,
    check_celery_broker_and_task,
    check_object_storage,
    check_postgres_runtime,
    check_redis_cache,
)


class Command(BaseCommand):
    """Run sanitized live connectivity checks against managed cloud services."""

    help = (
        "Verify Neon PG 16 (least-privilege NOBYPASSRLS role, extensions, RLS), "
        "Upstash Redis (rediss:// TLS), Celery broker/worker, and optional R2 storage."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--skip-rls",
            action="store_true",
            help="Skip core tenant table RLS check (useful before initial migrations).",
        )
        parser.add_argument(
            "--spawn-worker",
            action="store_true",
            help="Spawn a temporary solo Celery worker for core.cloud_health_ping.",
        )
        parser.add_argument(
            "--require-worker",
            action="store_true",
            help="Fail if no live Celery worker responds to ping.",
        )
        parser.add_argument(
            "--check-storage",
            action="store_true",
            help="Require S3 / R2 credentials and fail if storage is unconfigured.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        skip_rls = bool(options["skip_rls"])
        spawn_worker = bool(options["spawn_worker"])
        require_worker = bool(options["require_worker"])
        check_storage = bool(options["check_storage"])

        results: list[CloudCheckResult] = []
        results.extend(check_postgres_runtime(skip_rls=skip_rls))
        results.extend(check_redis_cache())
        results.extend(
            check_celery_broker_and_task(
                spawn_worker=spawn_worker,
                require_worker=require_worker,
            )
        )
        results.extend(check_object_storage(require_storage=check_storage))

        failed = 0
        skipped = 0
        passed = 0
        for item in results:
            line = f"[{item.status}] {item.name}: {item.detail}"
            if item.status == "PASS":
                passed += 1
                self.stdout.write(self.style.SUCCESS(line))
            elif item.status == "SKIP":
                skipped += 1
                self.stdout.write(self.style.WARNING(line))
            else:
                failed += 1
                self.stderr.write(self.style.ERROR(line))

        summary = (
            f"Cloud check summary: {passed} passed, {skipped} skipped, {failed} failed."
        )
        if failed:
            raise CommandError(summary)
        self.stdout.write(self.style.SUCCESS(summary))
        sys.stdout.flush()
