"""Celery Beat and async import tasks for LabOps."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from apps.accounts.models import UserStatus
from apps.core.exceptions import LabOpsAPIError, PermissionDeniedDomainError
from apps.core.tenancy import coerce_uuid, tenant_context
from apps.labops.enums import ImportJobStatus
from apps.labops.models import ImportJob
from apps.labops.selectors import import_job_allowed_in_scope
from apps.labops.services.calibration import run_daily_calibration_alert_sweep
from apps.labops.services.imports import (
    execute_import_job,
    mark_import_job_failed,
    validate_import_job,
)
from apps.organizations.models import Membership, MembershipStatus, ScopeLevel
from apps.permissions.evaluator import ScopeResolver, evaluate_membership_rbac
from celery import shared_task

logger = logging.getLogger("labops.tasks")


def _extract_optional_uuid(value: object) -> uuid.UUID | None:
    if value is None or value == "":
        return None
    try:
        return coerce_uuid(str(value))
    except (TypeError, ValueError) as exc:
        raise PermissionError(
            "Malformed actor identifier on import job metadata."
        ) from exc


def _resolve_active_job_scope(
    *,
    tenant_id: uuid.UUID,
    job_id: uuid.UUID,
    actor_user_id: uuid.UUID | None = None,
    actor_membership_id: uuid.UUID | None = None,
    is_execution: bool = False,
) -> ScopeResolver | None:
    job = ImportJob.objects.for_tenant(tenant_id).filter(id=job_id).first()
    if job is None:
        return None

    summary = job.error_summary if isinstance(job.error_summary, dict) else {}
    if is_execution:
        persisted_mid = _extract_optional_uuid(
            summary.get("confirmed_by_membership_id")
        )
        persisted_uid = _extract_optional_uuid(summary.get("confirmed_by_user_id"))
        if (
            persisted_mid is not None
            and actor_membership_id is not None
            and persisted_mid != actor_membership_id
        ):
            raise PermissionError(
                "Confirming membership does not match queued import execution task."
            )
        if (
            persisted_uid is not None
            and actor_user_id is not None
            and persisted_uid != actor_user_id
        ):
            raise PermissionError(
                "Confirming user does not match queued import execution task."
            )
        target_membership_id = (
            actor_membership_id or persisted_mid or job.initiated_by_membership_id
        )
        expected_user_id = actor_user_id or persisted_uid
    else:
        persisted_init_uid = _extract_optional_uuid(summary.get("initiated_by_user_id"))
        if (
            actor_membership_id is not None
            and actor_membership_id != job.initiated_by_membership_id
        ):
            raise PermissionError(
                "Initiating membership does not match queued import validation task."
            )
        target_membership_id = job.initiated_by_membership_id
        expected_user_id = actor_user_id or persisted_init_uid

    membership = (
        Membership.objects.for_tenant(tenant_id)
        .select_related("user")
        .filter(
            id=target_membership_id,
            status=MembershipStatus.ACTIVE,
            user__status=UserStatus.ACTIVE,
        )
        .first()
    )
    if membership is None:
        raise PermissionError(
            "Acting membership or user account is no longer active for "
            "background import execution."
        )
    if getattr(membership, "tenant_id", tenant_id) != tenant_id:
        raise PermissionError(
            "Acting membership does not belong to the import job tenant."
        )
    if getattr(membership, "status", None) != MembershipStatus.ACTIVE:
        raise PermissionError(
            "Acting membership is no longer active for background import execution."
        )
    member_user = getattr(membership, "user", None)
    if (
        member_user is not None
        and getattr(member_user, "status", None) != UserStatus.ACTIVE
    ):
        raise PermissionError(
            "Acting user account is no longer active for background import execution."
        )
    if expected_user_id is not None:
        actual_user_id = getattr(membership, "user_id", None) or (
            getattr(member_user, "id", None) if member_user is not None else None
        )
        if actual_user_id != expected_user_id:
            raise PermissionError(
                "Acting user does not match the authorized membership for "
                "background import."
            )

    rbac = evaluate_membership_rbac(membership)
    if "labops.assets.import" not in rbac.permissions:
        raise PermissionError(
            "Acting membership no longer holds labops.assets.import permission."
        )

    scope = ScopeResolver(membership)
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        raise PermissionError(
            "Background bulk asset imports require department, campus, or tenant scope."
        )
    if not import_job_allowed_in_scope(tenant_id=tenant_id, job=job, scope=scope):
        raise PermissionError(
            "Background import job lies outside the acting membership's "
            "institutional scope."
        )
    return scope


@shared_task(
    name="labops.run_daily_calibration_alert_sweep",
    queue="scheduled",
    ignore_result=True,
)  # type: ignore[untyped-decorator]
def run_daily_calibration_alert_sweep_task() -> dict[str, int]:
    """Trigger idempotent daily due-soon and overdue calibration outbox alerts."""
    return run_daily_calibration_alert_sweep()


@shared_task(
    name="labops.validate_import_job",
    queue="imports_exports",
    ignore_result=True,
)  # type: ignore[untyped-decorator]
def validate_import_job_task(
    tenant_id: str,
    job_id: str,
    column_mapping: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Asynchronously validate staged bulk import file & populate PREVIEW_READY."""
    tenant_uuid = coerce_uuid(tenant_id)
    job_uuid = coerce_uuid(job_id)
    with tenant_context(tenant_uuid):
        try:
            scope = _resolve_active_job_scope(
                tenant_id=tenant_uuid,
                job_id=job_uuid,
                is_execution=False,
            )
            job = validate_import_job(
                tenant_id=tenant_uuid,
                job_id=job_uuid,
                column_mapping=column_mapping,
                scope=scope,
            )
            return {
                "job_id": str(job.id),
                "status": job.status,
                "valid_rows": job.valid_rows,
                "failed_rows": job.failed_rows,
            }
        except Exception as exc:
            is_auth_denial = isinstance(
                exc, (PermissionError, PermissionDeniedDomainError)
            )
            if is_auth_denial:
                logger.warning(
                    "Bulk import validation authorization denied job=%s", job_uuid
                )
            else:
                logger.exception("Bulk import validation failed job=%s", job_uuid)
            failed_job = mark_import_job_failed(
                tenant_id=tenant_uuid,
                job_id=job_uuid,
                message=(
                    str(exc.detail) if isinstance(exc, LabOpsAPIError) else str(exc)
                ),
                reset_counts=True,
                skip_statuses=(
                    ImportJobStatus.IMPORTING,
                    ImportJobStatus.COMPLETED,
                ),
                audit_action=(
                    "labops.import.authorization_denied" if is_auth_denial else None
                ),
                audit_changes=(
                    {
                        "task": "labops.validate_import_job",
                        "authorization_denied": True,
                    }
                    if is_auth_denial
                    else None
                ),
            )
            return {
                "job_id": str(job_uuid),
                "status": (
                    failed_job.status
                    if failed_job is not None
                    else ImportJobStatus.FAILED
                ),
            }


@shared_task(
    name="labops.execute_import_job",
    queue="imports_exports",
    ignore_result=True,
)  # type: ignore[untyped-decorator]
def execute_import_job_task(
    tenant_id: str,
    job_id: str,
    skip_invalid_rows: bool = False,
    actor_user_id: str | None = None,
    actor_membership_id: str | None = None,
) -> dict[str, Any]:
    """Asynchronously confirm & atomically commit a PREVIEW_READY bulk import job."""
    tenant_uuid = coerce_uuid(tenant_id)
    job_uuid = coerce_uuid(job_id)
    user_uuid: uuid.UUID | None = None
    membership_uuid: uuid.UUID | None = None

    with tenant_context(tenant_uuid):
        try:
            user_uuid = coerce_uuid(actor_user_id) if actor_user_id else None
            membership_uuid = (
                coerce_uuid(actor_membership_id) if actor_membership_id else None
            )
            scope = _resolve_active_job_scope(
                tenant_id=tenant_uuid,
                job_id=job_uuid,
                actor_user_id=user_uuid,
                actor_membership_id=membership_uuid,
                is_execution=True,
            )
            resolved_mid = (
                getattr(scope.membership, "id", None)
                if scope is not None
                else membership_uuid
            )
            resolved_uid = (
                getattr(scope.membership, "user_id", None)
                if scope is not None
                else user_uuid
            ) or user_uuid
            job = execute_import_job(
                tenant_id=tenant_uuid,
                job_id=job_uuid,
                skip_invalid_rows=skip_invalid_rows,
                scope=scope,
                actor_user_id=resolved_uid,
                actor_membership_id=resolved_mid,
            )
            return {
                "job_id": str(job.id),
                "status": job.status,
                "imported_rows": job.imported_rows,
            }
        except Exception as exc:
            is_auth_denial = isinstance(
                exc, (PermissionError, PermissionDeniedDomainError)
            )
            if is_auth_denial:
                logger.warning(
                    "Bulk import execution authorization denied job=%s", job_uuid
                )
            else:
                logger.exception("Bulk import execution failed job=%s", job_uuid)
            failed_job = mark_import_job_failed(
                tenant_id=tenant_uuid,
                job_id=job_uuid,
                message=(
                    str(exc.detail) if isinstance(exc, LabOpsAPIError) else str(exc)
                ),
                reset_counts=False,
                skip_statuses=(ImportJobStatus.COMPLETED,),
                audit_action=(
                    "labops.import.authorization_denied" if is_auth_denial else None
                ),
                actor_user_id=None if is_auth_denial else user_uuid,
                actor_membership_id=None if is_auth_denial else membership_uuid,
                audit_changes=(
                    {
                        "task": "labops.execute_import_job",
                        "authorization_denied": True,
                    }
                    if is_auth_denial
                    else None
                ),
            )
            return {
                "job_id": str(job_uuid),
                "status": (
                    failed_job.status
                    if failed_job is not None
                    else ImportJobStatus.FAILED
                ),
            }
