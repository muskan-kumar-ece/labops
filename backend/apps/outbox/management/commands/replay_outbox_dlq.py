"""Replay a DEAD_LETTER outbox event back to PENDING cleanly."""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandParser

from apps.outbox.services import replay_dead_letter_event


class Command(BaseCommand):
    """Reset DEAD_LETTER outbox_events row to PENDING with required audit reason."""

    help = "Replay a DEAD_LETTER outbox event cleanly back to PENDING."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("event_id", type=str, help="UUID of DEAD_LETTER event")
        parser.add_argument(
            "--reason",
            type=str,
            required=True,
            help="Mandatory operator justification recorded in logs/audit",
        )

    def handle(self, *args: object, **options: object) -> None:
        event_id = str(options["event_id"])
        reason = str(options["reason"])
        replayed = replay_dead_letter_event(event_id=event_id, reason=reason)
        self.stdout.write(
            f"Replayed outbox event {replayed.id} ({replayed.event_type}) -> PENDING"
        )
