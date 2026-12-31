"""Provision or verify G4-Q7 max_innovation_projects entitlements safely."""

from __future__ import annotations

from typing import Any, Literal

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.core.exceptions import LabOpsAPIError
from apps.subscriptions.services import (
    InnovationProvisionSummary,
    run_innovation_entitlement_remediation,
)


def _parse_nonneg_int(raw_value: str | None) -> int | None:
    if raw_value is None:
        return None
    stripped = str(raw_value).strip()
    if not stripped or not (stripped.isascii() and stripped.isdigit()):
        raise CommandError(
            f"Invalid --default-limit '{raw_value}': must be a non-negative integer."
        )
    return int(stripped)


class Command(BaseCommand):
    """Idempotently provision and verify max_innovation_projects entitlements."""

    help = (
        "Inspect, dry-run, verify, or atomically provision "
        "max_innovation_projects entitlements across active-like subscriptions."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        mode_group = parser.add_mutually_exclusive_group()
        mode_group.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="Preview missing and existing entitlements without database writes.",
        )
        mode_group.add_argument(
            "--verify-only",
            action="store_true",
            default=False,
            help="Fail non-zero if any active-like subscription lacks a valid cap.",
        )
        parser.add_argument(
            "--actor-user-id",
            required=True,
            help="UUID of active platform administrator executing remediation.",
        )
        parser.add_argument(
            "--reason",
            default="",
            help="Mandatory audit reason (minimum 3 characters) when provisioning.",
        )
        parser.add_argument(
            "--default-limit",
            default=None,
            help=(
                "Explicit non-negative integer fallback when a plan's "
                "default_limits omits max_innovation_projects (stored as "
                "TENANT_OVERRIDE)."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run = bool(options.get("dry_run"))
        verify_only = bool(options.get("verify_only"))
        mode: Literal["dry-run", "provision", "verify-only"] = (
            "dry-run" if dry_run else ("verify-only" if verify_only else "provision")
        )
        actor_user_id = str(options.get("actor_user_id") or "")
        reason = str(options.get("reason") or "")
        default_limit = _parse_nonneg_int(options.get("default_limit"))

        try:
            summary = run_innovation_entitlement_remediation(
                actor_user_id=actor_user_id,
                mode=mode,
                reason=reason,
                default_limit=default_limit,
            )
        except LabOpsAPIError as exc:
            raise CommandError(str(exc.detail)) from exc

        self._write_report(summary)

        if mode == "verify-only" and not summary.is_verified:
            raise CommandError(
                "Verification failed: "
                f"unresolved={summary.unresolved_count}, "
                f"invalid={summary.invalid_count}."
            )

    def _write_report(self, summary: InnovationProvisionSummary) -> None:
        self.stdout.write(
            f"[G4-Q7] mode={summary.mode} actor_user_id={summary.actor_user_id} "
            f"inspected={summary.inspected_count} "
            f"provisioned={summary.provisioned_count} "
            f"would_provision={summary.would_provision_count} "
            f"already_valid={summary.already_valid_count} "
            f"legacy_unknown={summary.legacy_unknown_count} "
            f"excluded_non_active={summary.excluded_non_active_count} "
            f"unresolved={summary.unresolved_count} invalid={summary.invalid_count}"
        )
        for item in summary.items:
            cap = (
                "UNLIMITED"
                if item.is_unlimited
                else (str(item.limit_value) if item.limit_value is not None else "-")
            )
            src = item.source or "-"
            self.stdout.write(
                f"  - subscription_id={item.subscription_id} "
                f"tenant_id={item.tenant_id} plan={item.plan_code} "
                f"status={item.subscription_status} action={item.action} "
                f"source={src} limit={cap} detail={item.detail}"
            )
        if summary.mode == "verify-only" and summary.is_verified:
            msg = (
                "[G4-Q7] VERIFIED: all active-like subscriptions hold a valid "
                "max_innovation_projects entitlement"
            )
            if summary.legacy_unknown_count > 0:
                msg += (
                    f" (note: {summary.legacy_unknown_count} record(s) carry "
                    "LEGACY_UNKNOWN provenance)"
                )
            self.stdout.write(self.style.SUCCESS(msg + "."))
