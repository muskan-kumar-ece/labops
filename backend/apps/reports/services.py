"""Data export orchestration, DPDP ZIP archive builder & retention cleanup."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, time, timedelta
from typing import Any, cast

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from apps.audit.models import AuditLog
from apps.audit.services import AuditService
from apps.billing.models import BillingInvoice, PaymentTransaction
from apps.core.exceptions import (
    LabOpsAPIError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import (
    TenantContextMissingError,
    active_tenant_id,
    tenant_context,
)
from apps.documents.models import DocumentModule, FileRecord, FileUploadStatus
from apps.documents.services import (
    DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
    PresignedDownloadResult,
    _delete_s3_object_safely,
    create_download_url,
    store_generated_file,
)
from apps.organizations.models import Campus, Department, Membership, Tenant
from apps.permissions.models import Role
from apps.reports.exporters import (
    render_csv_bytes,
    render_summary_pdf_bytes,
    render_zip_json_archive,
)
from apps.reports.models import DataExport, ExportFormat, ExportJobStatus, ExportType
from apps.subscriptions.models import Subscription
from celery import current_app as celery_app
from config.db_routers import platform_admin_db_context

logger = logging.getLogger("labops.reports")

EXPORT_RETENTION_DAYS = 7

_ALLOWED_FORMAT_BY_TYPE: dict[str, str] = {
    ExportType.ORG_STRUCTURE_CSV: ExportFormat.CSV,
    ExportType.USERS_CSV: ExportFormat.CSV,
    ExportType.AUDIT_LOGS_CSV: ExportFormat.CSV,
    ExportType.BILLING_SUMMARY_PDF: ExportFormat.PDF,
    ExportType.FULL_TENANT_ARCHIVE: ExportFormat.ZIP_JSON,
}


def _enqueue_export_task(tenant_id: uuid.UUID, export_id: uuid.UUID) -> None:
    try:
        celery_app.send_task(
            "reports.generate_data_export",
            args=[str(tenant_id), str(export_id)],
            queue="imports_exports",
        )
    except Exception:
        logger.warning(
            "Unable to queue data_export job id=%s on Celery; remains QUEUED.",
            export_id,
        )


def queue_data_export(
    *,
    tenant_id: uuid.UUID,
    export_type: str,
    export_format: str | None = None,
    filters_applied: dict[str, Any] | None = None,
    requested_by_membership_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
) -> DataExport:
    """Persist QUEUED DataExport job and enqueue async generation on_commit."""
    if active_tenant_id() != tenant_id:
        raise TenantContextMissingError(
            "queue_data_export() requires tenant_context()."
        )
    if export_type not in ExportType.values:
        raise ValidationDomainError(f"Unsupported export_type '{export_type}'.")
    required_fmt = _ALLOWED_FORMAT_BY_TYPE[export_type]
    resolved_fmt = (export_format or required_fmt).strip().upper()
    if resolved_fmt != required_fmt:
        raise ValidationDomainError(
            f"Export type '{export_type}' requires format '{required_fmt}'."
        )

    with transaction.atomic():
        job = cast(
            DataExport,
            DataExport.objects.create(
                tenant_id=tenant_id,
                export_type=export_type,
                export_format=resolved_fmt,
                filters_applied=dict(filters_applied or {}),
                requested_by_membership_id=requested_by_membership_id,
                status=ExportJobStatus.QUEUED,
            ),
        )
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="export.requested",
            resource_type="data_export",
            resource_id=job.id,
            actor_user_id=actor_user_id,
            actor_membership_id=requested_by_membership_id,
            changes={"export_type": export_type, "export_format": resolved_fmt},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        jid = job.id
        transaction.on_commit(lambda: _enqueue_export_task(tenant_id, jid))
        return job


def _parse_filter_dt(raw: Any, *, end_of_day: bool = False) -> datetime | None:
    if raw is None or not str(raw).strip():
        return None
    text = str(raw).strip()
    dt = parse_datetime(text)
    if dt is not None:
        if timezone.is_naive(dt):
            return timezone.make_aware(dt, timezone.get_current_timezone())
        return dt
    d = parse_date(text)
    if d is not None:
        bound_time = time(23, 59, 59, 999999) if end_of_day else time(0, 0, 0)
        return timezone.make_aware(
            datetime.combine(d, bound_time),
            timezone.get_current_timezone(),
        )
    return None


def _apply_date_range(
    qs: Any, filters: dict[str, Any], field: str = "created_at"
) -> Any:
    since_val = _parse_filter_dt(
        filters.get("since")
        or filters.get("from_date")
        or filters.get("created_after"),
        end_of_day=False,
    )
    until_val = _parse_filter_dt(
        filters.get("until") or filters.get("to_date") or filters.get("created_before"),
        end_of_day=True,
    )
    if since_val is not None:
        qs = qs.filter(**{f"{field}__gte": since_val})
    if until_val is not None:
        qs = qs.filter(**{f"{field}__lte": until_val})
    return qs


def _build_export_payload(
    *, tenant_id: uuid.UUID, job: DataExport
) -> tuple[str, str, bytes]:
    """Assemble sanitized CSV/PDF/ZIP archive bytes cleanly inside tenant_context."""
    etype = job.export_type
    filters: dict[str, Any] = (
        dict(job.filters_applied) if isinstance(job.filters_applied, dict) else {}
    )
    status_filter = str(filters.get("status") or "").strip()

    if etype == ExportType.ORG_STRUCTURE_CSV:
        campus_qs = Campus.objects.filter(tenant_id=tenant_id).order_by("code")
        dept_qs = (
            Department.objects.filter(tenant_id=tenant_id)
            .select_related("campus")
            .order_by("code")
        )
        if status_filter:
            campus_qs = campus_qs.filter(status=status_filter)
            dept_qs = dept_qs.filter(status=status_filter)
        campuses = list(campus_qs)
        depts = list(dept_qs)
        rows = [
            ["CAMPUS", c.code, c.name, "", c.status, str(c.is_default)]
            for c in campuses
        ] + [
            ["DEPARTMENT", d.code, d.name, d.campus.code, d.status, "false"]
            for d in depts
        ]
        data = render_csv_bytes(
            ["kind", "code", "name", "parent_campus_code", "status", "is_default"],
            rows,
        )
        return f"org-structure-{job.id}.csv", "text/csv", data

    if etype == ExportType.USERS_CSV:
        members_qs = (
            Membership.objects.filter(tenant_id=tenant_id)
            .select_related("user")
            .order_by("created_at")
        )
        if status_filter:
            members_qs = members_qs.filter(status=status_filter)
        members = list(members_qs)
        rows = [
            [
                str(m.id),
                m.user.full_name,
                m.user.email,
                m.scope_level,
                m.status,
                m.created_at.isoformat(),
            ]
            for m in members
        ]
        data = render_csv_bytes(
            [
                "membership_id",
                "full_name",
                "email",
                "scope_level",
                "status",
                "created_at",
            ],
            rows,
        )
        return f"staff-directory-{job.id}.csv", "text/csv", data

    if etype == ExportType.AUDIT_LOGS_CSV:
        audit_qs = AuditLog.objects.filter(tenant_id=tenant_id)
        audit_qs = _apply_date_range(audit_qs, filters)
        action_filter = str(filters.get("action") or "").strip()
        if action_filter:
            audit_qs = audit_qs.filter(action=action_filter)
        res_filter = str(filters.get("resource_type") or "").strip()
        if res_filter:
            audit_qs = audit_qs.filter(resource_type=res_filter)
        total_matching = audit_qs.count()
        audit_limit = 10000
        logs = list(audit_qs.order_by("-created_at")[:audit_limit])
        rows = [
            [
                str(entry.id),
                entry.action,
                entry.resource_type,
                str(entry.resource_id or ""),
                entry.created_at.isoformat(),
            ]
            for entry in logs
        ]
        if total_matching > audit_limit:
            rows.append(
                [
                    "TRUNCATED",
                    f"Showing {audit_limit} of {total_matching} matching rows",
                    "",
                    "",
                    "",
                ]
            )
        data = render_csv_bytes(
            ["audit_id", "action", "resource_type", "resource_id", "created_at"],
            rows,
        )
        return f"audit-logs-{job.id}.csv", "text/csv", data

    if etype == ExportType.BILLING_SUMMARY_PDF:
        sub = (
            Subscription.objects.for_tenant(tenant_id)
            .select_related("plan")
            .order_by("-created_at")
            .first()
        )
        inv_qs = BillingInvoice.objects.for_tenant(tenant_id)
        inv_qs = _apply_date_range(inv_qs, filters)
        if status_filter:
            inv_qs = inv_qs.filter(status=status_filter)
        invoices = list(inv_qs.order_by("-created_at")[:250])
        lines = [
            f"Tenant ID: {tenant_id}",
            f"Subscription: {sub.plan.name if sub else 'N/A'} "
            f"({sub.status if sub else 'NONE'})",
            f"Expires At: {sub.expires_at.isoformat() if sub else 'N/A'}",
            f"Invoices Listed: {len(invoices)}",
        ] + [
            f"{inv.invoice_number} | {inv.status} | INR {inv.total_paise / 100:.2f}"
            for inv in invoices
        ]
        data = render_summary_pdf_bytes(
            title="LabOps Institutional Billing Summary",
            lines=lines,
        )
        return f"billing-summary-{job.id}.pdf", "application/pdf", data

    # FULL_TENANT_ARCHIVE -> sanitized ZIP_JSON excluding secrets & password hashes
    tenant = Tenant.objects.filter(id=tenant_id).first()
    campuses = list(
        Campus.objects.filter(tenant_id=tenant_id).values(
            "id", "code", "name", "status", "is_default"
        )
    )
    depts = list(
        Department.objects.filter(tenant_id=tenant_id).values(
            "id", "campus_id", "code", "name", "status"
        )
    )
    roles = list(
        Role.objects.filter(tenant_id=tenant_id).values(
            "id", "slug", "name", "default_scope", "is_system_role"
        )
    )
    members_safe = [
        {
            "membership_id": str(m.id),
            "full_name": m.user.full_name,
            "email": m.user.email,
            "scope_level": m.scope_level,
            "status": m.status,
        }
        for m in Membership.objects.filter(tenant_id=tenant_id).select_related("user")
    ]
    invoices_safe = list(
        BillingInvoice.objects.for_tenant(tenant_id).values(
            "id",
            "invoice_number",
            "subtotal_paise",
            "total_paise",
            "status",
            "due_date",
        )
    )
    payments_safe = list(
        PaymentTransaction.objects.for_tenant(tenant_id).values(
            "id",
            "invoice_id",
            "payment_method",
            "amount_paise",
            "reference_number",
            "verification_status",
            "paid_on",
        )
    )
    audit_qs = _apply_date_range(AuditLog.objects.filter(tenant_id=tenant_id), filters)
    total_audit = audit_qs.count()
    archive_audit_limit = 5000
    audit_safe = list(
        audit_qs.order_by("-created_at").values(
            "id", "action", "resource_type", "resource_id", "created_at"
        )[:archive_audit_limit]
    )
    bundle = {
        "tenant": {
            "id": str(tenant_id),
            "name": tenant.name if tenant else "",
            "slug": tenant.slug if tenant else "",
            "status": tenant.status if tenant else "",
        },
        "campuses": campuses,
        "departments": depts,
        "roles": roles,
        "memberships": members_safe,
        "billing_invoices": invoices_safe,
        "payment_transactions": payments_safe,
        "audit_logs": audit_safe,
        "export_metadata": {
            "filters_applied": filters,
            "audit_logs_total_matching": total_audit,
            "audit_logs_truncated": total_audit > archive_audit_limit,
        },
    }
    zip_bytes = render_zip_json_archive(bundle)
    return f"full-archive-{job.id}.zip", "application/zip", zip_bytes


def execute_data_export_job(
    *, tenant_id: uuid.UUID, export_id: uuid.UUID
) -> DataExport:
    """Build export payload outside DB tx, upload to S3 & commit status safely (H09)."""
    with tenant_context(tenant_id):
        job = (
            DataExport.objects.select_for_update()
            .filter(tenant_id=tenant_id, id=export_id)
            .first()
        )
        if job is None:
            raise ResourceNotFoundDomainError("DataExport job was not found.")
        if job.status == ExportJobStatus.COMPLETED:
            return cast(DataExport, job)
        job.status = ExportJobStatus.PROCESSING
        job.save(update_fields=["status"])
        requested_by = job.requested_by_membership_id

    uploaded_s3_key: str | None = None
    try:
        with tenant_context(tenant_id):
            filename, mime_type, content = _build_export_payload(
                tenant_id=tenant_id, job=job
            )
        file_rec = store_generated_file(
            tenant_id=tenant_id,
            module=DocumentModule.REPORTS,
            resource_type="exports",
            original_filename=filename,
            mime_type=mime_type,
            content=content,
            uploaded_by_membership_id=requested_by,
            allow_auto_tenant_context=True,
        )
        uploaded_s3_key = file_rec.s3_key

        now = timezone.now()
        with tenant_context(tenant_id):
            locked_job = (
                DataExport.objects.select_for_update()
                .filter(tenant_id=tenant_id, id=export_id)
                .first()
            )
            if locked_job is None:
                raise ResourceNotFoundDomainError("DataExport job was not found.")
            locked_job.file_record = file_rec
            locked_job.status = ExportJobStatus.COMPLETED
            locked_job.completed_at = now
            locked_job.expires_at = now + timedelta(days=EXPORT_RETENTION_DAYS)
            locked_job.save(
                update_fields=[
                    "file_record",
                    "status",
                    "completed_at",
                    "expires_at",
                ]
            )
            AuditService.log_tenant_event(
                tenant_id=tenant_id,
                action="export.completed",
                resource_type="data_export",
                resource_id=locked_job.id,
                actor_membership_id=requested_by,
                changes={
                    "file_record_id": str(file_rec.id),
                    "size_bytes": file_rec.size_bytes,
                },
            )
            return cast(DataExport, locked_job)
    except Exception:
        if uploaded_s3_key:
            _delete_s3_object_safely(uploaded_s3_key)
        logger.exception("Export generation failed export_id=%s", export_id)
        try:
            with tenant_context(tenant_id):
                DataExport.objects.filter(tenant_id=tenant_id, id=export_id).update(
                    status=ExportJobStatus.FAILED
                )
        except Exception:
            logger.warning("Unable to persist FAILED status export_id=%s", export_id)
        raise


def get_export_download(
    *,
    tenant_id: uuid.UUID,
    export_id: uuid.UUID,
    expires_in: int = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
) -> PresignedDownloadResult:
    """Generate short-lived download URL for COMPLETED non-expired DataExport."""
    if active_tenant_id() != tenant_id:
        raise TenantContextMissingError(
            "get_export_download() requires tenant_context()."
        )
    job = DataExport.objects.filter(tenant_id=tenant_id, id=export_id).first()
    if job is None:
        raise ResourceNotFoundDomainError("Export job was not found.")
    if job.status != ExportJobStatus.COMPLETED or job.file_record_id is None:
        raise LabOpsAPIError(
            f"Export job is not ready for download (status={job.status}).",
            code="INVALID_STATE_TRANSITION",
            status_code=409,
        )
    if job.expires_at is not None and job.expires_at <= timezone.now():
        raise LabOpsAPIError(
            "Export download link has expired; request a fresh export.",
            code="EXPORT_EXPIRED",
            status_code=410,
        )
    return create_download_url(
        tenant_id=tenant_id,
        file_record_id=job.file_record_id,
        caller_permissions=frozenset({"organization.exports.manage"}),
        expires_in=expires_in,
        skip_permission_check=True,
        trusted_internal=True,
    )


def cleanup_expired_exports() -> int:
    """Expire past-TTL DataExport rows and remove their ephemeral S3 objects (C05)."""
    now = timezone.now()
    with platform_admin_db_context():
        expired_jobs = list(
            DataExport.objects.unscoped_for_admin()
            .using("platform_admin")
            .filter(
                status=ExportJobStatus.COMPLETED,
                expires_at__lte=now,
            )
            .select_related("file_record")
            .all()[:200]
        )

    cleaned = 0
    for job in expired_jobs:
        s3_key = job.file_record.s3_key if job.file_record is not None else None
        with tenant_context(job.tenant_id), transaction.atomic():
            updated = DataExport.objects.filter(
                tenant_id=job.tenant_id,
                id=job.id,
                status=ExportJobStatus.COMPLETED,
            ).update(status=ExportJobStatus.EXPIRED)
            if job.file_record_id is not None:
                FileRecord.objects.filter(
                    tenant_id=job.tenant_id, id=job.file_record_id
                ).update(upload_status=FileUploadStatus.DELETED)
            if updated and s3_key:
                transaction.on_commit(
                    lambda k=s3_key: _delete_s3_object_safely(k)  # type: ignore[misc]
                )
            cleaned += int(updated)
    return cleaned
