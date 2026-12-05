"""Celery Beat and async import tasks for LabOps."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from apps.core.exceptions import LabOpsAPIError
from apps.core.tenancy import coerce_uuid, tenant_context
from apps.labops.enums import ImportJobStatus
from apps.labops.models import ImportJob
from apps.labops.services.calibration import run_daily_calibration_alert_sweep
from apps.labops.services.imports import (
    execute_import_job,
    mark_import_job_failed,
    validate_import_job,
)
from apps.organizations.models import Membership, MembershipStatus
from apps.permissions.evaluator import ScopeResolver
from celery import shared_task

logger = logging.getLogger("labops.tasks")


def _resolve_active_job_scope(
    *, tenant_id: uuid.UUID, job_id: uuid.UUID
) -> ScopeResolver | None:
    job = ImportJob.objects.for_tenant(tenant_id).filter(id=job_id).first()
    if job is None:
        return None
    membership = (
        Membership.objects.for_tenant(tenant_id)
        .filter(
            id=job.initiated_by_membership_id,
            status=MembershipStatus.ACTIVE,
        )
        .first()
    )
    if membership is None:
        raise PermissionError(
            "Initiating membership is no longer active for background import execution."
        )
    return ScopeResolver(membership)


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
            scope = _resolve_active_job_scope(tenant_id=tenant_uuid, job_id=job_uuid)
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
            logger.exception("Bulk import validation failed job=%s", job_uuid)
            mark_import_job_failed(
                tenant_id=tenant_uuid,
                job_id=job_uuid,
                message=(
                    str(exc.detail) if isinstance(exc, LabOpsAPIError) else str(exc)
                ),
                reset_counts=True,
            )
            return {"job_id": str(job_uuid), "status": ImportJobStatus.FAILED}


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
    user_uuid = coerce_uuid(actor_user_id) if actor_user_id else None
    membership_uuid = coerce_uuid(actor_membership_id) if actor_membership_id else None

    with tenant_context(tenant_uuid):
        try:
            scope = _resolve_active_job_scope(tenant_id=tenant_uuid, job_id=job_uuid)
            job = execute_import_job(
                tenant_id=tenant_uuid,
                job_id=job_uuid,
                skip_invalid_rows=skip_invalid_rows,
                scope=scope,
                actor_user_id=user_uuid,
                actor_membership_id=membership_uuid,
            )
            return {
                "job_id": str(job.id),
                "status": job.status,
                "imported_rows": job.imported_rows,
            }
        except Exception as exc:
            logger.exception("Bulk import execution failed job=%s", job_uuid)
            mark_import_job_failed(
                tenant_id=tenant_uuid,
                job_id=job_uuid,
                message=(
                    str(exc.detail) if isinstance(exc, LabOpsAPIError) else str(exc)
                ),
                reset_counts=False,
            )
            return {"job_id": str(job_uuid), "status": ImportJobStatus.FAILED}
