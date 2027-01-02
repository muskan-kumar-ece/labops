#!/usr/bin/env python
"""Drain due transactional outbox events cleanly for full-stack Playwright E2E runs."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path


def _bootstrap_django() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    backend_dir = repo_root / "backend"
    if str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.test")
    import django

    django.setup()


def main() -> int:
    parser = argparse.ArgumentParser(description="Drain due outbox events for E2E")
    parser.add_argument("--aggregate-id", default=None)
    parser.add_argument(
        "--event-type",
        default="researchops.project.status_changed",
    )
    args = parser.parse_args()

    _bootstrap_django()

    from apps.outbox.models import OutboxEvent, OutboxProcessingStatus
    from apps.outbox.services import dispatch_outbox_batch
    from config.db_routers import platform_admin_db_context

    total_claimed = 0
    total_processed = 0
    agg_uuid = uuid.UUID(args.aggregate_id) if args.aggregate_id else None

    deadline = time.monotonic() + 10.0
    while True:
        res = dispatch_outbox_batch(limit=50, jitter=False)
        total_claimed += res.claimed
        total_processed += res.processed

        if agg_uuid is None:
            if res.claimed == 0 or time.monotonic() >= deadline:
                break
            continue

        with platform_admin_db_context():
            pending_qs = OutboxEvent.objects.using("platform_admin").filter(
                aggregate_id=agg_uuid,
                event_type=args.event_type,
            )
            if (
                pending_qs.filter(
                    processing_status=OutboxProcessingStatus.DEAD_LETTER
                ).exists()
                or pending_qs.filter(
                    processing_status=OutboxProcessingStatus.FAILED
                ).exists()
            ):
                raise RuntimeError(
                    f"Outbox delivery failed for aggregate_id={agg_uuid} "
                    f"event_type={args.event_type}."
                )
            processed_done = (
                pending_qs.filter(
                    processing_status=OutboxProcessingStatus.PROCESSED
                ).exists()
                and not pending_qs.exclude(
                    processing_status=OutboxProcessingStatus.PROCESSED
                ).exists()
            )
        if processed_done:
            break
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"Timed out waiting for outbox event {args.event_type} on {agg_uuid}."
            )
        if res.claimed == 0:
            time.sleep(0.1)

    sys.stdout.write(
        json.dumps({"claimed": total_claimed, "processed": total_processed})
    )
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
