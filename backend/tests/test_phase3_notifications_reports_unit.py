"""Offline unit, formula injection, preference, consumer & view tests for M3.5."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.db import IntegrityError
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.core.exceptions import (
    LabOpsAPIError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.tenancy import TenantContextMissingError
from apps.documents.models import DocumentModule, FileRecord, FileUploadStatus
from apps.documents.validators import verify_magic_bytes
from apps.notifications.apps import NotificationsConfig
from apps.notifications.consumers import (
    NOTIFICATION_CONSUMER_NAME,
    register_notification_consumers,
)
from apps.notifications.models import (
    Notification,
    NotificationCategory,
    NotificationChannel,
    NotificationDeliveryStatus,
    NotificationPreference,
)
from apps.notifications.services import (
    _enqueue_contact_email,
    _format_event_copy,
    _normalize_dedup_key,
    _resolve_billing_recipient_memberships,
    categorize_event_type,
    dispatch_notification_to_member,
    get_effective_preferences,
    handle_outbox_event_for_notifications,
    list_member_notifications,
    mark_all_notifications_read,
    mark_notification_read,
    update_member_preferences,
)
from apps.notifications.tasks import send_contact_email, send_notification_email
from apps.notifications.views import (
    NotificationListView,
    NotificationMarkAllReadView,
    NotificationMarkReadView,
    NotificationPreferencesView,
)
from apps.outbox.models import OutboxEvent
from apps.outbox.registry import outbox_registry
from apps.reports.exporters import (
    render_csv_bytes,
    render_summary_pdf_bytes,
    render_zip_json_archive,
    sanitize_csv_cell,
)
from apps.reports.models import DataExport, ExportFormat, ExportJobStatus, ExportType
from apps.reports.services import (
    _build_export_payload,
    _enqueue_export_task,
    _parse_filter_dt,
    cleanup_expired_exports,
    execute_data_export_job,
    get_export_download,
    queue_data_export,
)
from apps.reports.tasks import cleanup_expired_exports_task, generate_data_export
from apps.reports.views import DataExportDownloadView, DataExportListCreateView


@pytest.mark.unit
def test_notification_models_preferences_and_dedup() -> None:
    """Verify mandatory non-mutable categories, preferences & dedup_key handling."""
    tid = generate_uuid7()
    mid = generate_uuid7()
    notif = Notification(
        id=generate_uuid7(),
        tenant_id=tid,
        recipient_membership_id=mid,
        event_type="billing.subscription.expired",
        channel=NotificationChannel.BOTH,
        title="Expired",
        body="Body",
    )
    assert str(notif) == "[BOTH] Expired"

    pref_mandatory = NotificationPreference(
        id=generate_uuid7(),
        tenant_id=tid,
        membership_id=mid,
        event_category=NotificationCategory.SYSTEM_BILLING,
        in_app_enabled=True,
        email_enabled=False,
    )
    assert str(pref_mandatory) == f"{mid}:SYSTEM_BILLING"
    with pytest.raises(ValidationDomainError, match="cannot be muted"):
        pref_mandatory.save()

    assert categorize_event_type("billing.invoice.issued") == (
        NotificationCategory.SYSTEM_BILLING
    )
    assert categorize_event_type("auth.password_reset") == (
        NotificationCategory.SECURITY
    )
    assert categorize_event_type("labops.maintenance.reported") == (
        NotificationCategory.MAINTENANCE
    )
    assert categorize_event_type("unknown.event") == (NotificationCategory.ORGANIZATION)

    with pytest.raises(TenantContextMissingError):
        list_member_notifications(tenant_id=tid, membership_id=mid)
    with pytest.raises(TenantContextMissingError):
        update_member_preferences(
            tenant_id=tid, membership_id=mid, preferences_patch=[]
        )

    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)

    # Muted maintenance notification returns None; SYSTEM_BILLING bypasses mute
    muted_pref = NotificationPreference(
        id=generate_uuid7(),
        tenant_id=tid,
        membership_id=mid,
        event_category=NotificationCategory.MAINTENANCE,
        in_app_enabled=False,
        email_enabled=False,
    )
    with patch("apps.notifications.services.NotificationPreference.objects") as mock_pm:
        mock_pm.filter.return_value.first.return_value = muted_pref
        assert (
            dispatch_notification_to_member(
                tenant_id=tid,
                recipient_membership_id=mid,
                event_type="labops.maintenance.reported",
                title="Fault",
                body="Pump down",
            )
            is None
        )

    with (
        patch("apps.notifications.services.transaction.atomic", return_value=tc_cm),
        patch("apps.notifications.services.transaction.on_commit"),
        patch("apps.notifications.services.NotificationPreference.objects") as mock_pm,
        patch("apps.notifications.services.Notification.objects") as mock_nm,
    ):
        mock_pm.filter.return_value.first.return_value = muted_pref
        mock_nm.create.return_value = notif
        mandatory = dispatch_notification_to_member(
            tenant_id=tid,
            recipient_membership_id=mid,
            event_type="billing.subscription.expired",
            title="Expired",
            body="Renew",
            dedup_key="exp:1",
        )
        assert mandatory is notif

        # IntegrityError on dedup_key returns existing notification cleanly
        mock_nm.create.side_effect = IntegrityError("dup dedup_key")
        mock_nm.filter.return_value.first.return_value = notif
        deduped = dispatch_notification_to_member(
            tenant_id=tid,
            recipient_membership_id=mid,
            event_type="billing.subscription.expired",
            title="Expired",
            body="Renew",
            dedup_key="exp:1",
        )
        assert deduped is notif


@pytest.mark.unit
def test_outbox_consumer_email_task_and_notification_views() -> None:
    """Verify notifications_v1 consumer, email backend statuses & API views."""
    cfg = NotificationsConfig("apps.notifications", __import__("apps.notifications"))
    cfg.ready()
    register_notification_consumers()
    assert any(
        h.consumer_name == NOTIFICATION_CONSUMER_NAME
        for h in outbox_registry.get_handlers("billing.invoice.issued")
    )

    tid = generate_uuid7()
    mid = generate_uuid7()
    uid = generate_uuid7()
    ev = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type="billing.invoice.issued",
        aggregate_type="billing_invoice",
        aggregate_id=generate_uuid7(),
        payload={"data": {"invoice_number": "INV-2026-000010"}},
        idempotency_key="inv:10",
    )
    with (
        patch(
            "apps.notifications.services._resolve_billing_recipient_memberships",
            return_value=[mid],
        ),
        patch("apps.notifications.services.Tenant.objects") as mock_tn,
        patch("apps.notifications.services.Membership.objects") as mock_mm_out,
        patch(
            "apps.notifications.services.dispatch_notification_to_member"
        ) as mock_disp,
    ):
        mock_tn.filter.return_value.values_list.return_value.first.return_value = ""
        mock_mm_out.filter.return_value.values_list.return_value = []
        handle_outbox_event_for_notifications(ev)
        mock_disp.assert_called_once()
        assert "INV-2026-000010" in mock_disp.call_args.kwargs["title"]

    # Email task: SKIPPED when SMTP host blank; SENT on configured backend
    notif = Notification(
        id=generate_uuid7(),
        tenant_id=tid,
        recipient_membership_id=mid,
        event_type="billing.subscription.activated",
        channel=NotificationChannel.BOTH,
        title="Activated",
        body="Welcome",
        action_url="/billing",
        delivery_status=NotificationDeliveryStatus.PENDING,
    )
    member_stub = SimpleNamespace(
        status="ACTIVE",
        user=SimpleNamespace(email="owner@iit.edu.in", status="ACTIVE"),
    )
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)
    with (
        override_settings(
            EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend", EMAIL_HOST=""
        ),
        patch("apps.notifications.tasks.tenant_context", return_value=tc_cm),
        patch("apps.notifications.tasks.Notification.objects") as mock_nm,
        patch.object(notif, "save"),
    ):
        mock_nm.filter.return_value.first.return_value = notif
        assert send_notification_email(str(tid), str(notif.id)) == "SKIPPED"
        assert notif.delivery_status == NotificationDeliveryStatus.SKIPPED

    with (
        override_settings(
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", EMAIL_HOST=""
        ),
        patch("apps.notifications.tasks.tenant_context", return_value=tc_cm),
        patch("apps.notifications.tasks.Notification.objects") as mock_nm,
        patch("apps.notifications.tasks.Membership.objects") as mock_mm,
        patch("apps.notifications.tasks.send_mail") as mock_send,
        patch.object(notif, "save"),
    ):
        mock_nm.filter.return_value.first.return_value = notif
        mock_mm.filter.return_value.select_related.return_value.first.return_value = (
            member_stub
        )
        assert send_notification_email(str(tid), str(notif.id)) == "SENT"
        mock_send.assert_called_once()

    # Notification HTTP views & URL routing
    from django.urls import resolve

    assert resolve("/api/v1/notifications/").view_name == "notifications-list"
    assert (
        resolve("/api/v1/notifications/preferences/").view_name
        == "notifications-preferences"
    )

    factory = APIRequestFactory()
    user = SimpleNamespace(
        id=uid,
        is_authenticated=True,
        is_platform_admin=False,
        mfa_enabled=True,
        status="ACTIVE",
    )
    membership = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status="ACTIVE",
        scope_level="TENANT",
        scoped_campus_ids=[],
        primary_campus_id=None,
        scoped_department_ids=[],
        primary_department_id=None,
    )

    def _bind(req: object) -> object:
        bind_verified_request_context(
            req, tenant_id=tid, user=user, membership=membership, mfa_verified=True
        )
        force_authenticate(req, user=user)
        return req

    with (
        patch("apps.notifications.views.tenant_context", return_value=tc_cm),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=SimpleNamespace(permissions=frozenset(), requires_mfa=False),
        ),
    ):
        qs_mock = MagicMock()
        qs_mock.count.return_value = 1
        qs_mock.__iter__ = MagicMock(return_value=iter([notif]))
        with patch(
            "apps.notifications.views.list_member_notifications",
            return_value=(qs_mock, 1),
        ):
            r1 = _bind(factory.get("/api/v1/notifications/"))
            resp1 = NotificationListView.as_view()(r1)
            assert resp1.status_code == 200
            assert resp1.data["unread_count"] == 1

        with patch(
            "apps.notifications.views.mark_notification_read", return_value=notif
        ):
            r2 = _bind(factory.post(f"/api/v1/notifications/{notif.id}/read/"))
            assert (
                NotificationMarkReadView.as_view()(
                    r2, notification_id=str(notif.id)
                ).status_code
                == 200
            )

        with patch(
            "apps.notifications.views.mark_all_notifications_read", return_value=3
        ):
            r3 = _bind(factory.post("/api/v1/notifications/read-all/"))
            resp3 = NotificationMarkAllReadView.as_view()(r3)
            assert resp3.data["updated_count"] == 3

        with patch(
            "apps.notifications.services.NotificationPreference.objects"
        ) as mock_pm:
            mock_pm.filter.return_value = []
            with patch(
                "apps.notifications.services.active_tenant_id", return_value=tid
            ):
                assert (
                    len(get_effective_preferences(tenant_id=tid, membership_id=mid))
                    == 10
                )
                r4 = _bind(
                    factory.put(
                        "/api/v1/notifications/preferences/",
                        {
                            "preferences": [
                                {
                                    "event_category": "SYSTEM_BILLING",
                                    "in_app_enabled": False,
                                    "email_enabled": False,
                                }
                            ]
                        },
                        format="json",
                    )
                )
                assert NotificationPreferencesView.as_view()(r4).status_code == 400


@pytest.mark.unit
def test_csv_formula_neutralization_zip_pdf_and_reports_views() -> None:
    """Verify CWE-1236 formula escaping, export generators, cleanup & APIs."""
    # Formula triggers escaped safely
    for raw in ("=SUM(1,1)", "+cmd|'calc'", "-2+3", "@SUM(A1)", "\t=evil", "\r=1"):
        escaped = sanitize_csv_cell(raw)
        assert escaped.startswith("'")
        assert escaped[1:] == raw
    assert sanitize_csv_cell(" =HYPERLINK()") == "' =HYPERLINK()"
    assert sanitize_csv_cell("Safe Institution Name") == "Safe Institution Name"
    assert sanitize_csv_cell(None) == ""

    csv_bytes = render_csv_bytes(["name", "formula"], [["IIT", "=1+1"]])
    assert b"'=1+1" in csv_bytes

    pdf_bytes = render_summary_pdf_bytes(title="Summary", lines=["Row 1"])
    assert verify_magic_bytes(".pdf", pdf_bytes[:1024])[0] is True

    zip_bytes = render_zip_json_archive(
        {"tenant": {"name": "IIT", "slug": "iit"}, "memberships": []}
    )
    assert verify_magic_bytes(".zip", zip_bytes[:1024])[0] is True
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        assert "tenant.json" in zf.namelist()
        assert json.loads(zf.read("tenant.json").decode("utf-8"))["slug"] == "iit"

    tid = generate_uuid7()
    mid = generate_uuid7()
    uid = generate_uuid7()
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)

    # Mismatched type/format rejected
    with (
        patch("apps.reports.services.active_tenant_id", return_value=tid),
        pytest.raises(ValidationDomainError, match="requires format"),
    ):
        queue_data_export(
            tenant_id=tid,
            export_type=ExportType.FULL_TENANT_ARCHIVE,
            export_format=ExportFormat.CSV,
            requested_by_membership_id=mid,
            actor_user_id=uid,
        )

    # Queue + execute full export pipeline
    job = DataExport(
        id=generate_uuid7(),
        tenant_id=tid,
        export_type=ExportType.FULL_TENANT_ARCHIVE,
        export_format=ExportFormat.ZIP_JSON,
        requested_by_membership_id=mid,
        status=ExportJobStatus.QUEUED,
    )
    assert "FULL_TENANT_ARCHIVE" in str(job)
    frec = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.REPORTS,
        original_filename=f"full-archive-{job.id}.zip",
        s3_key=f"tenants/{tid}/reports/exports/archive.zip",
        mime_type="application/zip",
        size_bytes=len(zip_bytes),
        upload_status=FileUploadStatus.AVAILABLE,
    )
    with (
        patch("apps.reports.services.tenant_context", return_value=tc_cm),
        patch("apps.reports.services.platform_admin_db_context", return_value=tc_cm),
        patch("apps.reports.services.transaction.atomic", return_value=tc_cm),
        patch("apps.reports.services.DataExport.objects") as mock_dm,
        patch(
            "apps.reports.services._build_export_payload",
            return_value=("archive.zip", "application/zip", zip_bytes),
        ),
        patch("apps.reports.services.store_generated_file", return_value=frec),
        patch("apps.reports.services.AuditService.log_tenant_event"),
        patch.object(job, "save"),
    ):
        (
            mock_dm.select_for_update.return_value.filter.return_value.first.return_value
        ) = job
        done = execute_data_export_job(tenant_id=tid, export_id=job.id)
    assert done.status == ExportJobStatus.COMPLETED
    assert done.file_record is frec

    with patch("apps.reports.tasks.execute_data_export_job", return_value=done):
        assert generate_data_export(str(tid), str(job.id)) == "COMPLETED"

    # Expired download returns 410, pending returns 409, valid returns signed URL
    job.expires_at = timezone.now() - timedelta(minutes=5)
    with (
        patch("apps.reports.services.active_tenant_id", return_value=tid),
        patch("apps.reports.services.DataExport.objects") as mock_dm,
        pytest.raises(LabOpsAPIError, match="expired"),
    ):
        mock_dm.filter.return_value.first.return_value = job
        get_export_download(tenant_id=tid, export_id=job.id)

    job.expires_at = timezone.now() + timedelta(days=5)
    with (
        patch("apps.reports.services.active_tenant_id", return_value=tid),
        patch("apps.reports.services.DataExport.objects") as mock_dm,
        patch("apps.reports.services.create_download_url") as mock_dl,
    ):
        mock_dm.filter.return_value.first.return_value = job
        mock_dl.return_value = SimpleNamespace(
            file_record=frec, download_url="https://s3/zip", expires_in=120
        )
        res_dl = get_export_download(tenant_id=tid, export_id=job.id)
        assert res_dl.download_url == "https://s3/zip"

    # Cleanup expired exports task
    with patch("apps.reports.tasks.cleanup_expired_exports", return_value=2):
        assert cleanup_expired_exports_task() == 2
    _ = cleanup_expired_exports

    # Verify export API views + routing
    from django.urls import resolve

    assert resolve("/api/v1/organization/exports/").view_name == "organization-exports"
    factory = APIRequestFactory()
    user = SimpleNamespace(
        id=uid,
        is_authenticated=True,
        is_platform_admin=False,
        mfa_enabled=True,
        status="ACTIVE",
    )
    membership = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status="ACTIVE",
        scope_level="TENANT",
        scoped_campus_ids=[],
        primary_campus_id=None,
        scoped_department_ids=[],
        primary_department_id=None,
    )
    r_exp = factory.post(
        "/api/v1/organization/exports/",
        {"export_type": ExportType.FULL_TENANT_ARCHIVE},
        format="json",
    )
    bind_verified_request_context(
        r_exp, tenant_id=tid, user=user, membership=membership, mfa_verified=True
    )
    force_authenticate(r_exp, user=user)
    with (
        patch("apps.reports.views.tenant_context", return_value=tc_cm),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=SimpleNamespace(
                permissions=frozenset({"organization.exports.manage"}),
                requires_mfa=False,
            ),
        ),
        patch("apps.reports.views.queue_data_export", return_value=job),
    ):
        resp_q = DataExportListCreateView.as_view()(r_exp)
        assert resp_q.status_code == 202

        r_dl = factory.get(f"/api/v1/organization/exports/{job.id}/download/")
        bind_verified_request_context(
            r_dl, tenant_id=tid, user=user, membership=membership, mfa_verified=True
        )
        force_authenticate(r_dl, user=user)
        with patch(
            "apps.reports.views.get_export_download",
            return_value=SimpleNamespace(
                file_record=frec, download_url="https://s3/zip", expires_in=120
            ),
        ):
            assert (
                DataExportDownloadView.as_view()(
                    r_dl, export_id=str(job.id)
                ).status_code
                == 200
            )

    # Verify M3.5 migration RLS SQL
    notif_mig = (
        Path(__file__).resolve().parents[1]
        / "apps"
        / "notifications"
        / "migrations"
        / "0002_notifications_constraints_and_rls.py"
    ).read_text(encoding="utf-8")
    reports_mig = (
        Path(__file__).resolve().parents[1]
        / "apps"
        / "reports"
        / "migrations"
        / "0002_reports_constraints_and_rls.py"
    ).read_text(encoding="utf-8")
    assert 'tier3_rls_runsql("notifications")' in notif_mig
    assert 'tier3_rls_runsql("notification_preferences")' in notif_mig
    assert 'tier3_rls_runsql("data_exports")' in reports_mig
    assert "platform_admin_data_exports_access" in reports_mig

    # Reference helper cleanly
    assert (
        mark_notification_read is not None and mark_all_notifications_read is not None
    )


@pytest.mark.unit
def test_notifications_reports_services_and_exporters_paths() -> None:
    """Exercise M3.5 notification services/views & export generators cleanly."""
    from django.db import models

    from apps.notifications.services import (
        _format_event_copy,
        _resolve_billing_recipient_memberships,
    )
    from apps.reports.services import _build_export_payload

    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)

    # All _format_event_copy branches
    for ev_type in (
        "billing.invoice.issued",
        "billing.subscription.renewal_due",
        "billing.subscription.grace_entered",
        "billing.subscription.expired",
        "billing.subscription.activated",
        "billing.payment.verified",
        "billing.payment.rejected",
        "organization.campus.created",
    ):
        ev = OutboxEvent(
            id=generate_uuid7(),
            tenant_id=tid,
            event_type=ev_type,
            aggregate_type="sub",
            aggregate_id=generate_uuid7(),
            payload={"data": {"invoice_number": "INV-1", "milestone_days": 15}},
            idempotency_key=f"k:{ev_type}",
        )
        title, body, url, dkey = _format_event_copy(ev)
        assert title and body and url.startswith("/") and dkey

    # Billing recipient resolution + list/read/preferences services
    rid = generate_uuid7()
    with (
        patch("apps.notifications.services.Membership.objects") as mock_mm,
        patch("apps.notifications.services.Role.objects") as mock_ro,
        patch("apps.notifications.services.RolePermission.objects") as mock_rp,
        patch("apps.notifications.services.MembershipRole.objects") as mock_mr,
        patch("apps.notifications.services.MembershipPermission.objects") as mock_mp,
    ):
        mock_mm.filter.return_value.values_list.return_value = [mid]
        mock_ro.filter.return_value.values_list.return_value = [rid]
        mock_rp.filter.return_value.values_list.return_value = [rid]
        mock_mr.filter.return_value.values_list.return_value = [mid]
        mock_mp.filter.side_effect = [
            MagicMock(values_list=MagicMock(return_value=[])),
            MagicMock(values_list=MagicMock(return_value=[])),
        ]
        assert _resolve_billing_recipient_memberships(tid) == [mid]
        mock_rp.filter.return_value.values_list.return_value = []
        mock_mr.filter.return_value.values_list.return_value = []
        mock_mp.filter.side_effect = [
            MagicMock(values_list=MagicMock(return_value=[])),
            MagicMock(values_list=MagicMock(return_value=[])),
        ]
        assert _resolve_billing_recipient_memberships(tid) == []

    notif_obj = Notification(
        id=generate_uuid7(),
        tenant_id=tid,
        recipient_membership_id=mid,
        event_type="billing.invoice.issued",
        channel=NotificationChannel.IN_APP,
        title="Invoice",
        body="Ready",
        is_read=False,
    )
    with (
        patch("apps.notifications.services.active_tenant_id", return_value=tid),
        patch("apps.notifications.services.Notification.objects") as mock_no,
        patch("apps.notifications.services.NotificationPreference.objects") as mock_po,
        patch("apps.notifications.services.transaction.atomic", return_value=tc_cm),
        patch.object(notif_obj, "save"),
    ):
        qs = MagicMock()
        mock_no.filter.return_value = qs
        qs.filter.return_value = qs
        qs.order_by.return_value = qs
        qs.count.return_value = 2
        qs.first.return_value = notif_obj
        qs.update.return_value = 2
        res_qs, cnt = list_member_notifications(
            tenant_id=tid, membership_id=mid, is_read=False
        )
        assert cnt == 2 and res_qs is qs
        marked = mark_notification_read(
            tenant_id=tid, membership_id=mid, notification_id=notif_obj.id
        )
        assert marked.is_read is True
        assert mark_all_notifications_read(tenant_id=tid, membership_id=mid) == 2

        mock_po.filter.return_value = []
        updated_prefs = update_member_preferences(
            tenant_id=tid,
            membership_id=mid,
            preferences_patch=[
                {
                    "event_category": "ORGANIZATION",
                    "in_app_enabled": True,
                    "email_enabled": False,
                }
            ],
        )
        assert len(updated_prefs) == 10

    # NotificationPreferencesView GET + PUT + NotificationListView validation
    factory = APIRequestFactory()
    user = SimpleNamespace(
        id=uid,
        is_authenticated=True,
        is_platform_admin=False,
        mfa_enabled=True,
        status="ACTIVE",
    )
    membership = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status="ACTIVE",
        scope_level="TENANT",
        scoped_campus_ids=[],
        primary_campus_id=None,
        scoped_department_ids=[],
        primary_department_id=None,
    )
    with (
        patch("apps.notifications.views.tenant_context", return_value=tc_cm),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=SimpleNamespace(permissions=frozenset(), requires_mfa=False),
        ),
        patch(
            "apps.notifications.views.get_effective_preferences",
            return_value=[
                {
                    "event_category": "ORGANIZATION",
                    "label": "Organization",
                    "in_app_enabled": True,
                    "email_enabled": True,
                    "is_mutable": True,
                }
            ],
        ),
        patch(
            "apps.notifications.views.update_member_preferences",
            return_value=[],
        ),
    ):
        rg = factory.get("/api/v1/notifications/preferences/")
        bind_verified_request_context(
            rg, tenant_id=tid, user=user, membership=membership, mfa_verified=True
        )
        force_authenticate(rg, user=user)
        assert NotificationPreferencesView.as_view()(rg).status_code == 200

        rp = factory.put(
            "/api/v1/notifications/preferences/",
            {
                "preferences": [
                    {
                        "event_category": "ORGANIZATION",
                        "in_app_enabled": True,
                        "email_enabled": False,
                    }
                ]
            },
            format="json",
        )
        bind_verified_request_context(
            rp, tenant_id=tid, user=user, membership=membership, mfa_verified=True
        )
        force_authenticate(rp, user=user)
        assert NotificationPreferencesView.as_view()(rp).status_code == 200

        r_bad = factory.get("/api/v1/notifications/?is_read=maybe")
        bind_verified_request_context(
            r_bad, tenant_id=tid, user=user, membership=membership, mfa_verified=True
        )
        force_authenticate(r_bad, user=user)
        assert NotificationListView.as_view()(r_bad).status_code == 400

    # DataExport.save() guards
    exp_m = DataExport(
        id=generate_uuid7(),
        tenant_id=tid,
        export_type=ExportType.AUDIT_LOGS_CSV,
        export_format=ExportFormat.CSV,
    )
    with (
        patch("apps.reports.models.active_tenant_id", return_value=tid),
        patch.object(models.Model, "save") as mock_msave,
    ):
        exp_m.save()
        mock_msave.assert_called_once()
    with (
        patch("apps.reports.models.active_tenant_id", return_value=generate_uuid7()),
        pytest.raises(TenantContextMissingError),
    ):
        exp_m.save()
    with (
        patch("apps.reports.models.active_tenant_id", return_value=None),
        patch("apps.reports.models.is_platform_admin_db_context", return_value=False),
        pytest.raises(TenantContextMissingError),
    ):
        exp_m.save()

    # Reports queue_data_export + _build_export_payload (5 types) + cleanup
    with (
        patch("apps.reports.services.active_tenant_id", return_value=tid),
        patch("apps.reports.services.transaction.atomic", return_value=tc_cm),
        patch(
            "apps.reports.services.transaction.on_commit",
            side_effect=lambda fn: fn(),
        ),
        patch("apps.reports.services.celery_app.send_task"),
        patch("apps.reports.services.AuditService.log_tenant_event"),
        patch("apps.reports.services.DataExport.objects") as mock_dm,
    ):
        mock_dm.create.return_value = exp_m
        assert (
            queue_data_export(
                tenant_id=tid,
                export_type=ExportType.AUDIT_LOGS_CSV,
                requested_by_membership_id=mid,
                actor_user_id=uid,
            )
            is exp_m
        )
        with pytest.raises(ValidationDomainError):
            queue_data_export(
                tenant_id=tid,
                export_type="INVALID",
                requested_by_membership_id=mid,
                actor_user_id=uid,
            )
        with pytest.raises(ValidationDomainError):
            queue_data_export(
                tenant_id=tid,
                export_type=ExportType.BILLING_SUMMARY_PDF,
                export_format=ExportFormat.CSV,
                requested_by_membership_id=mid,
                actor_user_id=uid,
            )

    campus_stub = SimpleNamespace(
        id=generate_uuid7(),
        code="MAIN",
        name="=Evil Campus",
        status="ACTIVE",
        is_default=True,
    )
    dept_stub = SimpleNamespace(
        id=generate_uuid7(),
        code="CSE",
        name="CSE",
        campus=campus_stub,
        status="ACTIVE",
    )
    member_stub = SimpleNamespace(
        id=mid,
        user=SimpleNamespace(full_name="Dr. Admin", email="admin@iit.edu.in"),
        scope_level="TENANT",
        status="ACTIVE",
        created_at=timezone.now(),
    )
    log_stub = SimpleNamespace(
        id=generate_uuid7(),
        action="login.succeeded",
        resource_type="user",
        resource_id=uid,
        created_at=timezone.now(),
    )
    with (
        patch("apps.reports.services.Campus.objects") as m_camp,
        patch("apps.reports.services.Department.objects") as m_dept,
        patch("apps.reports.services.Membership.objects") as m_mem,
        patch("apps.reports.services.AuditLog.objects") as m_log,
        patch("apps.reports.services.Subscription.objects") as m_sub,
        patch("apps.reports.services.BillingInvoice.objects") as m_inv,
        patch("apps.reports.services.PaymentTransaction.objects") as m_pay,
        patch("apps.reports.services.Role.objects") as m_role,
        patch("apps.reports.services.Tenant.objects") as m_ten,
    ):
        m_camp.filter.return_value.order_by.return_value = [campus_stub]
        m_camp.filter.return_value.values.return_value = []
        m_dept.filter.return_value.select_related.return_value.order_by.return_value = [
            dept_stub
        ]
        m_dept.filter.return_value.values.return_value = []
        qs_mem = MagicMock()
        qs_mem.__iter__ = MagicMock(return_value=iter([member_stub]))
        qs_mem.order_by.return_value = [member_stub]
        m_mem.filter.return_value.select_related.return_value = qs_mem
        qs_log = MagicMock()
        qs_log.__getitem__ = MagicMock(return_value=[log_stub])
        qs_log.values.return_value = []
        m_log.filter.return_value.count.return_value = 1
        m_log.filter.return_value.order_by.return_value = qs_log
        m_sub.for_tenant.return_value.select_related.return_value.order_by.return_value.first.return_value = None  # noqa: E501
        m_inv.for_tenant.return_value.order_by.return_value = []
        m_inv.for_tenant.return_value.values.return_value = []
        m_pay.for_tenant.return_value.values.return_value = []
        m_role.filter.return_value.values.return_value = []
        m_ten.filter.return_value.first.return_value = SimpleNamespace(
            name="IIT", slug="iit", status="ACTIVE"
        )
        for etype in ExportType.values:
            j = DataExport(
                id=generate_uuid7(),
                tenant_id=tid,
                export_type=etype,
                export_format=_export_format_for(etype),
                requested_by_membership_id=mid,
            )
            fname, mime, payload = _build_export_payload(tenant_id=tid, job=j)
            assert fname and mime and len(payload) > 10

    # execute_data_export_job + cleanup_expired_exports + DataExportListCreateView GET
    exp_run = DataExport(
        id=generate_uuid7(),
        tenant_id=tid,
        export_type=ExportType.ORG_STRUCTURE_CSV,
        export_format=ExportFormat.CSV,
        requested_by_membership_id=mid,
        status=ExportJobStatus.QUEUED,
    )
    frec = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.REPORTS,
        original_filename="org.csv",
        s3_key="k/org.csv",
        mime_type="text/csv",
        size_bytes=12,
        upload_status=FileUploadStatus.AVAILABLE,
    )
    with (
        patch("apps.reports.services.tenant_context", return_value=tc_cm),
        patch("apps.reports.services.platform_admin_db_context", return_value=tc_cm),
        patch("apps.reports.services.transaction.atomic", return_value=tc_cm),
        patch("apps.reports.services.DataExport.objects") as mock_dm,
        patch(
            "apps.reports.services._build_export_payload",
            return_value=("org.csv", "text/csv", b"a,b\n1,2\n"),
        ),
        patch("apps.reports.services.store_generated_file", return_value=frec),
        patch("apps.reports.services.AuditService.log_tenant_event"),
        patch.object(exp_run, "save"),
    ):
        (
            mock_dm.select_for_update.return_value.filter.return_value.first.return_value
        ) = exp_run
        done = execute_data_export_job(tenant_id=tid, export_id=exp_run.id)
        assert done.status == ExportJobStatus.COMPLETED

    exp_expired = DataExport(
        id=generate_uuid7(),
        tenant_id=tid,
        file_record=frec,
        export_type=ExportType.ORG_STRUCTURE_CSV,
        export_format=ExportFormat.CSV,
        status=ExportJobStatus.COMPLETED,
    )
    exp_expired.file_record_id = frec.id
    with (
        patch("apps.reports.services.platform_admin_db_context", return_value=tc_cm),
        patch("apps.reports.services.tenant_context", return_value=tc_cm),
        patch("apps.reports.services.transaction.atomic", return_value=tc_cm),
        patch(
            "apps.reports.services.transaction.on_commit", side_effect=lambda fn: fn()
        ),
        patch("apps.reports.services.DataExport.objects") as mock_dm,
        patch("apps.reports.services.FileRecord.objects") as mock_fm,
        patch("apps.reports.services._delete_s3_object_safely") as mock_del_s3,
    ):
        (
            mock_dm.unscoped_for_admin.return_value.using.return_value.filter.return_value.select_related.return_value.all.return_value
        ) = [exp_expired]
        mock_dm.filter.return_value.update.return_value = 1
        assert cleanup_expired_exports() == 1
        mock_del_s3.assert_called_once_with(frec.s3_key)
        mock_fm.filter.return_value.update.assert_called_once()

    with (
        patch("apps.reports.views.tenant_context", return_value=tc_cm),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=SimpleNamespace(
                permissions=frozenset({"organization.exports.manage"}),
                requires_mfa=False,
            ),
        ),
        patch("apps.reports.views.DataExport.objects") as mock_dm,
    ):
        mock_dm.filter.return_value.order_by.return_value = [exp_run]
        r_g = factory.get("/api/v1/organization/exports/")
        bind_verified_request_context(
            r_g, tenant_id=tid, user=user, membership=membership, mfa_verified=True
        )
        force_authenticate(r_g, user=user)
        assert DataExportListCreateView.as_view()(r_g).status_code == 200


def _export_format_for(export_type: str) -> str:
    return {
        ExportType.ORG_STRUCTURE_CSV: ExportFormat.CSV,
        ExportType.USERS_CSV: ExportFormat.CSV,
        ExportType.AUDIT_LOGS_CSV: ExportFormat.CSV,
        ExportType.BILLING_SUMMARY_PDF: ExportFormat.PDF,
        ExportType.FULL_TENANT_ARCHIVE: ExportFormat.ZIP_JSON,
    }[export_type]


@pytest.mark.unit
def test_domain_notification_categorization_and_copy_contracts() -> None:
    """Cover category resolution and copy formatting across platform domains."""
    category_cases = [
        ("organization.invitation.accepted", NotificationCategory.ORGANIZATION),
        ("organization.membership.role_assigned", NotificationCategory.SECURITY),
        ("organization.role_updated", NotificationCategory.SECURITY),
        ("organization.permission_changed", NotificationCategory.SECURITY),
        ("platform.tenant.onboarded", NotificationCategory.SYSTEM_BILLING),
        ("labops.booking.requested", NotificationCategory.BOOKINGS),
        ("labops.calibration.overdue", NotificationCategory.CALIBRATION),
        ("labops.inventory.low_stock", NotificationCategory.INVENTORY),
        ("labops.import.completed", NotificationCategory.ORGANIZATION),
        ("labops.asset.transferred", NotificationCategory.ORGANIZATION),
        ("labops.laboratory.updated", NotificationCategory.ORGANIZATION),
        ("researchops.milestone.approaching", NotificationCategory.RESEARCH_MILESTONES),
        ("researchops.project.created", NotificationCategory.RESEARCH_PROJECTS),
        ("industryops.mou.expiring", NotificationCategory.INDUSTRY_MOUS),
        (
            "industryops.internship.deadline_approaching",
            NotificationCategory.INDUSTRY_MOUS,
        ),
    ]
    for ev_type, expected_cat in category_cases:
        assert categorize_event_type(ev_type) == expected_cat

    tid = generate_uuid7()
    agg_id = generate_uuid7()

    def _ev(ev_type: str, data: dict[str, object], key: str = "k-1") -> OutboxEvent:
        return OutboxEvent(
            id=generate_uuid7(),
            tenant_id=tid,
            event_type=ev_type,
            aggregate_type="domain",
            aggregate_id=agg_id,
            payload={"data": data},
            idempotency_key=key,
        )

    assert (
        "Priya Nair"
        in _format_event_copy(
            _ev("organization.invitation.accepted", {"full_name": "Priya Nair"})
        )[1]
    )
    assert "role" in _format_event_copy(_ev("organization.role_updated", {}))[1].lower()
    assert "Security Alert" in _format_event_copy(_ev("security.mfa_disabled", {}))[0]

    # LabOps events (bookings, imports, assets, maintenance, calibration, inventory)
    for ev_type, payload, expected_prefix in [
        (
            "labops.booking.impact_flagged",
            {
                "resource_name": "SEM",
                "resource_code": "SEM-1",
                "detail_reason": "Calibration scheduled",
                "action_url": "/labops/bookings/b1",
            },
            "/labops/bookings/b1",
        ),
        ("labops.booking.impact_flagged", {"resource_code": "SEM-1"}, "/notifications"),
        (
            "labops.booking.requested",
            {
                "resource_name": "FTIR",
                "starts_at": "2026-06-01T09:00",
                "ends_at": "11:00",
            },
            "/labops/bookings",
        ),
        (
            "labops.booking.approved",
            {"resource_code": "FTIR", "starts_at": "09:00", "ends_at": "11:00"},
            "/labops/bookings",
        ),
        (
            "labops.booking.rejected",
            {"resource_name": "FTIR", "remarks": "Safety check"},
            "/labops/bookings",
        ),
        ("labops.booking.rejected", {}, "/labops/bookings"),
        (
            "labops.booking.cancelled",
            {"resource_code": "FTIR", "remarks": "Maintenance"},
            "/labops/bookings",
        ),
        ("labops.booking.cancelled", {}, "/labops/bookings"),
        (
            "labops.import.completed",
            {"import_type": "ASSETS", "imported_rows": 12, "failed_rows": 1},
            "/labops/assets/import",
        ),
        (
            "labops.asset.transferred",
            {"asset_code": "OSC-1", "to_laboratory_code": "LAB-B", "asset_id": "a1"},
            "/labops/assets/a1",
        ),
        ("labops.asset.transferred", {"asset_code": "OSC-2"}, "/labops/assets"),
        (
            "labops.asset.assigned",
            {"asset_code": "OSC-1", "name": "Scope", "asset_id": "a1"},
            "/labops/assets/a1",
        ),
        ("labops.asset.unassigned", {"name": "Scope"}, "/labops/assets"),
        (
            "labops.asset.decommissioned",
            {"asset_code": "OSC-1", "to_status": "DECOMMISSIONED", "asset_id": "a1"},
            "/labops/assets/a1",
        ),
        (
            "labops.maintenance.reported",
            {"ticket_number": "MT-9", "asset_code": "OSC-1", "title": "Fuse blown"},
            "/labops/maintenance",
        ),
        (
            "labops.maintenance.assigned",
            {"ticket_number": "MT-9", "ticket_id": "t1"},
            "/labops/maintenance/t1",
        ),
        (
            "labops.maintenance.status_changed",
            {"ticket_number": "MT-9", "to_status": "IN_PROGRESS", "ticket_id": "t1"},
            "/labops/maintenance/t1",
        ),
        (
            "labops.maintenance.closed",
            {"ticket_number": "MT-9", "asset_code": "OSC-1", "ticket_id": "t1"},
            "/labops/maintenance/t1",
        ),
        (
            "labops.calibration.due_soon",
            {
                "asset_code": "CAL-1",
                "asset_name": "Meter",
                "next_due_date": "2026-07-01",
                "days_left": 7,
                "asset_id": "a2",
            },
            "/labops/calibration?asset_id=a2",
        ),
        (
            "labops.calibration.overdue",
            {"asset_code": "CAL-1", "next_due_date": "2026-06-01"},
            "/labops/calibration",
        ),
        ("labops.calibration.failed", {"asset_name": "Meter"}, "/labops/calibration"),
        (
            "labops.inventory.low_stock",
            {
                "sku": "CHEM-1",
                "consumable_name": "Acetone",
                "current_qty": "2.0",
                "min_threshold": "5.0",
                "unit_of_measure": "L",
                "consumable_id": "c1",
            },
            "/labops/inventory?consumable_id=c1",
        ),
        ("labops.inventory.low_stock", {"sku": "CHEM-2"}, "/labops/inventory"),
    ]:
        title, body, url, _ = _format_event_copy(_ev(ev_type, payload))
        assert title and body and url == expected_prefix

    # ResearchOps events + external URL sanitization
    for ev_type, payload, expected_url, expected_frag in [
        (
            "researchops.project.created",
            {
                "project_id": "p1",
                "project_code": "RP-1",
                "title": "6G Antennas",
                "status": "ACTIVE",
            },
            "/researchops/projects/p1",
            "RP-1",
        ),
        (
            "researchops.project.status_changed",
            {
                "project_id": "p1",
                "project_code": "RP-1",
                "title": "6G Antennas",
                "from_status": "PROPOSED",
                "to_status": "ACTIVE",
            },
            "/researchops/projects/p1",
            "PROPOSED to ACTIVE",
        ),
        (
            "researchops.project.status_changed",
            {"to_status": "COMPLETED"},
            "/researchops/projects",
            "moved to COMPLETED",
        ),
        (
            "researchops.project.status_changed",
            {},
            "/researchops/projects",
            "updated its status",
        ),
        (
            "researchops.project.assigned",
            {"project_id": "p1", "title": "6G", "member_role": "CO_PI"},
            "/researchops/projects/p1",
            "CO_PI",
        ),
        (
            "researchops.project.guide_assigned",
            {"project_id": "p1", "project_code": "RP-1", "guide_role": "CO_GUIDE"},
            "/researchops/projects/p1",
            "CO_GUIDE",
        ),
        (
            "researchops.milestone.approaching",
            {
                "project_id": "p1",
                "project_code": "RP-1",
                "milestone_title": "Prototype",
                "due_date": "2026-07-01",
                "days_remaining": 0,
                "action_url": "//evil.example/phish",
            },
            "/researchops/projects/p1?tab=milestones",
            "due today",
        ),
        (
            "researchops.milestone.approaching",
            {
                "milestone_title": "Design",
                "due_date": "2026-07-05",
                "days_remaining": 4,
            },
            "/researchops/projects",
            "4 day(s) remaining",
        ),
        (
            "researchops.milestone.approaching",
            {"milestone_title": "Review", "due_date": "2026-07-10"},
            "/researchops/projects",
            "2026-07-10",
        ),
        (
            "researchops.milestone.approaching",
            {"milestone_title": "Review"},
            "/researchops/projects",
            "approaching its deadline",
        ),
        (
            "researchops.milestone.overdue",
            {
                "project_id": "p1",
                "project_code": "RP-1",
                "milestone_title": "Report",
                "due_date": "2026-06-01",
                "action_url": "https://evil.example",
            },
            "/researchops/projects/p1?tab=milestones",
            "OVERDUE",
        ),
    ]:
        title, body, url, _ = _format_event_copy(_ev(ev_type, payload))
        assert title and url == expected_url and expected_frag in body

    # IndustryOps MoU & Internship deadline formatting + URL validation
    t_exp, b_exp, u_exp, _ = _format_event_copy(
        _ev(
            "industryops.mou.expiring",
            {
                "mou_id": "m1",
                "reference_number": "MOU-01",
                "title": "AI Lab",
                "company_name": "Acme",
                "end_date": "2026-05-01",
                "threshold": "expired",
                "action_url": "//evil.example",
            },
        )
    )
    assert t_exp == "MoU Expired: MOU-01"
    assert "expired on 2026-05-01" in b_exp and u_exp == "/industryops/mous/m1"

    assert (
        "has expired."
        in _format_event_copy(_ev("industryops.mou.expiring", {"days_left": -1}))[1]
    )
    assert (
        "Expires Today"
        in _format_event_copy(
            _ev("industryops.mou.expiring", {"days_left": 0, "end_date": "2026-06-01"})
        )[0]
    )
    assert (
        "expires today."
        in _format_event_copy(_ev("industryops.mou.expiring", {"days_left": 0}))[1]
    )
    t_soon, b_soon, u_soon, _ = _format_event_copy(
        _ev(
            "industryops.mou.expiring",
            {
                "reference_number": "MOU-02",
                "threshold": "30d",
                "end_date": "2026-07-01",
            },
        )
    )
    assert (
        "(30d)" in t_soon and "2026-07-01" in b_soon and u_soon == "/industryops/mous"
    )

    t_int0, b_int0, u_int0, _ = _format_event_copy(
        _ev(
            "industryops.internship.deadline_approaching",
            {
                "title": "ASIC Intern",
                "company_name": "ChipCo",
                "application_deadline": "2026-07-10",
                "days_left": 0,
                "action_url": "//bad.example",
            },
        )
    )
    assert "Deadline Today" in t_int0 and "2026-07-10" in b_int0
    assert u_int0 == "/industryops/internships"
    assert (
        "applications today."
        in _format_event_copy(
            _ev("industryops.internship.deadline_approaching", {"days_left": 0})
        )[1]
    )
    t_int2, b_int2, _, _ = _format_event_copy(
        _ev(
            "industryops.internship.deadline_approaching",
            {
                "title": "RF Intern",
                "days_left": 2,
                "application_deadline": "2026-07-12",
            },
        )
    )
    assert "Approaching" in t_int2 and "2 day(s) remaining" in b_int2


@pytest.mark.unit
def test_notification_dedup_guards_outbox_and_email_task_retries() -> None:
    """Cover dedup key hashing, fail-closed guards, fanout & email retry states."""
    assert _normalize_dedup_key("   ") == ""
    k_a = _normalize_dedup_key(("x" * 170) + ":suffix-a")
    k_b = _normalize_dedup_key(("x" * 170) + ":suffix-b")
    assert len(k_a) == 160 and len(k_b) == 160 and k_a != k_b

    tid = generate_uuid7()
    mid = generate_uuid7()
    other_mid = generate_uuid7()

    with pytest.raises(TenantContextMissingError):
        mark_notification_read(tenant_id=tid, membership_id=mid, notification_id=tid)
    with pytest.raises(TenantContextMissingError):
        mark_all_notifications_read(tenant_id=tid, membership_id=mid)
    with pytest.raises(TenantContextMissingError):
        get_effective_preferences(tenant_id=tid, membership_id=mid)

    with (
        patch("apps.notifications.services.active_tenant_id", return_value=tid),
        pytest.raises(ValidationDomainError, match="Unsupported event_category"),
    ):
        update_member_preferences(
            tenant_id=tid,
            membership_id=mid,
            preferences_patch=[{"event_category": "NO_SUCH_CATEGORY"}],
        )

    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)

    # EMAIL-only channel + IntegrityError re-raise when dedup_key is empty
    email_only_pref = NotificationPreference(
        id=generate_uuid7(),
        tenant_id=tid,
        membership_id=mid,
        event_category=NotificationCategory.MAINTENANCE,
        in_app_enabled=False,
        email_enabled=True,
    )
    created_email = Notification(
        id=generate_uuid7(),
        tenant_id=tid,
        recipient_membership_id=mid,
        event_type="labops.maintenance.reported",
        channel=NotificationChannel.EMAIL,
        title="Fault",
        body="Check",
    )
    with (
        patch("apps.notifications.services.NotificationPreference.objects") as mock_pm,
        patch("apps.notifications.services.Notification.objects") as mock_nm,
        patch("apps.notifications.services.transaction.atomic", return_value=tc_cm),
        patch(
            "apps.notifications.services.transaction.on_commit",
            side_effect=lambda fn: fn(),
        ),
        patch(
            "apps.notifications.services.celery_app.send_task",
            side_effect=RuntimeError("celery down"),
        ),
    ):
        mock_pm.filter.return_value.first.return_value = email_only_pref
        mock_nm.create.return_value = created_email
        res_email = dispatch_notification_to_member(
            tenant_id=tid,
            recipient_membership_id=mid,
            event_type="labops.maintenance.reported",
            title="Fault",
            body="Check",
            dedup_key="",
        )
        assert res_email is created_email
        assert mock_nm.create.call_args.kwargs["channel"] == NotificationChannel.EMAIL

        mock_nm.create.side_effect = IntegrityError("not-null violation")
        with pytest.raises(IntegrityError):
            dispatch_notification_to_member(
                tenant_id=tid,
                recipient_membership_id=mid,
                event_type="labops.maintenance.reported",
                title="Fault",
                body="Check",
                dedup_key="",
            )

    with patch("apps.notifications.services.Membership.objects") as mock_mm:
        mock_mm.filter.return_value.values_list.return_value = []
        assert _resolve_billing_recipient_memberships(tid) == []

    # _enqueue_contact_email direct non-atomic dispatch & Celery error tolerance
    with (
        patch("apps.notifications.services.active_tenant_id", return_value=None),
        patch(
            "apps.notifications.services.connections",
            {
                "platform_admin": SimpleNamespace(in_atomic_block=False),
                "default": SimpleNamespace(in_atomic_block=False),
            },
        ),
        patch(
            "apps.notifications.services.celery_app.send_task",
            side_effect=RuntimeError("smtp queue offline"),
        ) as mock_ce,
    ):
        _enqueue_contact_email("c@iit.ac.in", "Subj", "Body", "/billing")
        mock_ce.assert_called_once()

    # handle_outbox_event_for_notifications: null tenant, invite email,
    # mixed recipient_membership_ids, billing contact & target_membership_id
    with patch(
        "apps.notifications.services.dispatch_notification_to_member"
    ) as mock_disp:
        ev_no_tenant = OutboxEvent(
            id=generate_uuid7(),
            tenant_id=None,
            event_type="platform.audit.note",
            aggregate_type="audit",
            aggregate_id=generate_uuid7(),
            payload={},
            idempotency_key="no-tenant",
        )
        handle_outbox_event_for_notifications(ev_no_tenant)
        mock_disp.assert_not_called()

    ev_inv = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type="organization.invitation.sent",
        aggregate_type="invitation",
        aggregate_id=generate_uuid7(),
        payload={
            "data": {
                "recipient_email": "newfaculty@iit.ac.in",
                "recipient_membership_ids": ["bad-uuid", str(mid)],
            }
        },
        idempotency_key="inv-1",
    )
    with (
        patch("apps.notifications.services._enqueue_contact_email") as mock_contact,
        patch("apps.notifications.services.Membership.objects") as mock_mm,
        patch(
            "apps.notifications.services.dispatch_notification_to_member"
        ) as mock_disp,
    ):
        mock_mm.filter.return_value.values_list.return_value = [mid]
        handle_outbox_event_for_notifications(ev_inv)
        mock_contact.assert_called_once()
        mock_disp.assert_called_once()
        assert mock_disp.call_args.kwargs["recipient_membership_id"] == mid

    ev_bill_ext = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type="billing.payment.verified",
        aggregate_type="billing",
        aggregate_id=generate_uuid7(),
        payload={"data": {"invoice_number": "INV-99"}},
        idempotency_key="bill-99",
    )
    with (
        patch(
            "apps.notifications.services._resolve_billing_recipient_memberships",
            return_value=[mid],
        ),
        patch("apps.notifications.services.Tenant.objects") as mock_to,
        patch("apps.notifications.services.Membership.objects") as mock_mm,
        patch("apps.notifications.services._enqueue_contact_email") as mock_contact,
        patch(
            "apps.notifications.services.dispatch_notification_to_member"
        ) as mock_disp,
    ):
        mock_to.filter.return_value.values_list.return_value.first.return_value = (
            "finance@iit.ac.in"
        )
        mock_mm.filter.return_value.values_list.return_value = ["owner@iit.ac.in"]
        handle_outbox_event_for_notifications(ev_bill_ext)
        mock_contact.assert_called_once()
        assert mock_contact.call_args.args[0] == "finance@iit.ac.in"
        mock_disp.assert_called_once()

    ev_target_ok = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type="researchops.project.assigned",
        aggregate_type="project",
        aggregate_id=generate_uuid7(),
        payload={"data": {"target_membership_id": str(other_mid), "title": "Qubit"}},
        idempotency_key="t-ok",
    )
    ev_target_bad = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type="researchops.project.assigned",
        aggregate_type="project",
        aggregate_id=generate_uuid7(),
        payload={"data": {"target_membership_id": "invalid-uuid"}},
        idempotency_key="t-bad",
    )
    with (
        patch("apps.notifications.services.Membership.objects") as mock_mm,
        patch(
            "apps.notifications.services.dispatch_notification_to_member"
        ) as mock_disp,
    ):
        mock_mm.filter.return_value.values_list.return_value = [other_mid]
        handle_outbox_event_for_notifications(ev_target_ok)
        mock_disp.assert_called_once()
        mock_disp.reset_mock()
        handle_outbox_event_for_notifications(ev_target_bad)
        mock_disp.assert_not_called()

    # send_notification_email & send_contact_email status & retry transitions
    notif = Notification(
        id=generate_uuid7(),
        tenant_id=tid,
        recipient_membership_id=mid,
        event_type="billing.payment.verified",
        channel=NotificationChannel.BOTH,
        title="Payment OK",
        body="Active",
        action_url="/billing",
        delivery_status=NotificationDeliveryStatus.PENDING,
    )
    inactive_member = SimpleNamespace(
        status="SUSPENDED",
        user=SimpleNamespace(email="u@iit.ac.in", status="ACTIVE"),
    )
    active_member = SimpleNamespace(
        status="ACTIVE",
        user=SimpleNamespace(email="u@iit.ac.in", status="ACTIVE"),
    )
    with (
        override_settings(
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", EMAIL_HOST=""
        ),
        patch("apps.notifications.tasks.tenant_context", return_value=tc_cm),
        patch("apps.notifications.tasks.Notification.objects") as mock_nm,
        patch("apps.notifications.tasks.Membership.objects") as mock_mm,
        patch.object(notif, "save"),
    ):
        mock_nm.filter.return_value.first.return_value = None
        assert send_notification_email(str(tid), str(notif.id)) == "MISSING"

        mock_nm.filter.return_value.first.return_value = notif
        mock_mm.filter.return_value.select_related.return_value.first.return_value = (
            inactive_member
        )
        assert send_notification_email(str(tid), str(notif.id)) == "SKIPPED"
        assert notif.delivery_status == NotificationDeliveryStatus.SKIPPED

        mock_mm.filter.return_value.select_related.return_value.first.return_value = (
            active_member
        )
        with (
            patch(
                "apps.notifications.tasks.send_mail",
                side_effect=OSError("SMTP timeout for u@iit.ac.in"),
            ),
            patch.object(
                send_notification_email,
                "retry",
                side_effect=RuntimeError("RETRY_QUEUED"),
            ),
        ):
            send_notification_email.push_request(retries=0)
            try:
                with pytest.raises(RuntimeError, match="RETRY_QUEUED"):
                    send_notification_email.run(str(tid), str(notif.id))
            finally:
                send_notification_email.pop_request()

            send_notification_email.push_request(retries=3)
            try:
                assert send_notification_email.run(str(tid), str(notif.id)) == "FAILED"
                assert notif.delivery_status == NotificationDeliveryStatus.FAILED
            finally:
                send_notification_email.pop_request()

    with override_settings(
        EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend", EMAIL_HOST=""
    ):
        assert send_contact_email("not-an-email", "S", "B") == "SKIPPED"
        assert send_contact_email("contact@iit.ac.in", "S", "B") == "SKIPPED"

    with (
        override_settings(
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", EMAIL_HOST=""
        ),
        patch("apps.notifications.tasks.send_mail") as mock_sm,
    ):
        assert (
            send_contact_email("contact@iit.ac.in", "Welcome", "Hi", "/accept-invite")
            == "SENT"
        )
        mock_sm.assert_called_once()

    with (
        override_settings(
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", EMAIL_HOST=""
        ),
        patch("apps.notifications.tasks.send_mail", side_effect=OSError("relay error")),
        patch.object(
            send_contact_email, "retry", side_effect=RuntimeError("CONTACT_RETRY")
        ),
    ):
        send_contact_email.push_request(retries=0)
        try:
            with pytest.raises(RuntimeError, match="CONTACT_RETRY"):
                send_contact_email.run("contact@iit.ac.in", "S", "B")
        finally:
            send_contact_email.pop_request()

        send_contact_email.push_request(retries=3)
        try:
            assert send_contact_email.run("contact@iit.ac.in", "S", "B") == "FAILED"
        finally:
            send_contact_email.pop_request()


@pytest.mark.unit
def test_reports_date_filters_failure_recovery_and_download_guards() -> None:
    """Cover report date filters, >10k truncation, S3 rollback on failure & 409."""
    tid = generate_uuid7()
    mid = generate_uuid7()
    uid = generate_uuid7()
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)

    assert _parse_filter_dt("") is None
    assert _parse_filter_dt("not-a-date") is None
    naive_dt = _parse_filter_dt("2026-06-01T10:00:00")
    aware_dt = _parse_filter_dt("2026-06-01T10:00:00+00:00")
    date_only = _parse_filter_dt("2026-06-30", end_of_day=True)
    assert naive_dt is not None and timezone.is_aware(naive_dt)
    assert (
        aware_dt is not None and date_only is not None and timezone.is_aware(date_only)
    )

    with pytest.raises(TenantContextMissingError):
        queue_data_export(
            tenant_id=tid,
            export_type=ExportType.AUDIT_LOGS_CSV,
            requested_by_membership_id=mid,
            actor_user_id=uid,
        )
    with patch(
        "apps.reports.services.celery_app.send_task",
        side_effect=RuntimeError("broker down"),
    ):
        _enqueue_export_task(tid, generate_uuid7())

    with pytest.raises(TenantContextMissingError):
        get_export_download(tenant_id=tid, export_id=generate_uuid7())

    pending_exp = DataExport(
        id=generate_uuid7(),
        tenant_id=tid,
        export_type=ExportType.AUDIT_LOGS_CSV,
        export_format=ExportFormat.CSV,
        status=ExportJobStatus.QUEUED,
    )
    with (
        patch("apps.reports.services.active_tenant_id", return_value=tid),
        patch("apps.reports.services.DataExport.objects") as mock_dm,
        pytest.raises(LabOpsAPIError, match="not ready"),
    ):
        mock_dm.filter.return_value.first.return_value = pending_exp
        get_export_download(tenant_id=tid, export_id=pending_exp.id)

    # Filtered exports including AUDIT_LOGS_CSV truncation & BILLING_SUMMARY_PDF
    campus_stub = SimpleNamespace(
        id=generate_uuid7(), code="M1", name="Main", status="ACTIVE", is_default=True
    )
    dept_stub = SimpleNamespace(
        id=generate_uuid7(),
        code="ECE",
        name="ECE",
        campus=campus_stub,
        status="ACTIVE",
    )
    inv_stub = SimpleNamespace(
        invoice_number="INV-2026-000015", status="PAID", total_paise=118000
    )
    with (
        patch("apps.reports.services.Campus.objects") as m_camp,
        patch("apps.reports.services.Department.objects") as m_dept,
        patch("apps.reports.services.Membership.objects") as m_mem,
        patch("apps.reports.services.AuditLog.objects") as m_log,
        patch("apps.reports.services.Subscription.objects") as m_sub,
        patch("apps.reports.services.BillingInvoice.objects") as m_inv,
    ):
        m_camp.filter.return_value.order_by.return_value.filter.return_value = [
            campus_stub
        ]
        m_dept.filter.return_value.select_related.return_value.order_by.return_value.filter.return_value = [  # noqa: E501
            dept_stub
        ]
        qs_mem = MagicMock()
        qs_mem.filter.return_value = []
        m_mem.filter.return_value.select_related.return_value.order_by.return_value = (
            qs_mem
        )

        qs_log = MagicMock()
        qs_log.filter.return_value = qs_log
        qs_log.count.return_value = 10005
        qs_log.order_by.return_value.__getitem__ = MagicMock(return_value=[])
        m_log.filter.return_value = qs_log

        m_sub.for_tenant.return_value.select_related.return_value.order_by.return_value.first.return_value = None  # noqa: E501
        qs_inv = MagicMock()
        qs_inv.filter.return_value = qs_inv
        qs_inv.order_by.return_value.__getitem__ = MagicMock(return_value=[inv_stub])
        m_inv.for_tenant.return_value = qs_inv

        _build_export_payload(
            tenant_id=tid,
            job=DataExport(
                id=generate_uuid7(),
                tenant_id=tid,
                export_type=ExportType.ORG_STRUCTURE_CSV,
                export_format=ExportFormat.CSV,
                filters_applied={"status": "ACTIVE"},
            ),
        )
        _build_export_payload(
            tenant_id=tid,
            job=DataExport(
                id=generate_uuid7(),
                tenant_id=tid,
                export_type=ExportType.USERS_CSV,
                export_format=ExportFormat.CSV,
                filters_applied={"status": "ACTIVE"},
            ),
        )
        _, _, audit_csv = _build_export_payload(
            tenant_id=tid,
            job=DataExport(
                id=generate_uuid7(),
                tenant_id=tid,
                export_type=ExportType.AUDIT_LOGS_CSV,
                export_format=ExportFormat.CSV,
                filters_applied={
                    "since": "2026-06-01",
                    "until": "2026-06-30",
                    "action": "login.succeeded",
                    "resource_type": "user",
                },
            ),
        )
        assert b"TRUNCATED" in audit_csv
        _, _, billing_pdf = _build_export_payload(
            tenant_id=tid,
            job=DataExport(
                id=generate_uuid7(),
                tenant_id=tid,
                export_type=ExportType.BILLING_SUMMARY_PDF,
                export_format=ExportFormat.PDF,
                filters_applied={"status": "PAID"},
            ),
        )
        assert billing_pdf.startswith(b"%PDF-")

    # execute_data_export_job: 404, idempotent COMPLETED & S3 rollback on fail
    with (
        patch("apps.reports.services.tenant_context", return_value=tc_cm),
        patch("apps.reports.services.DataExport.objects") as mock_dm,
    ):
        mock_dm.select_for_update.return_value.filter.return_value.first.return_value = None  # noqa: E501
        with pytest.raises(ResourceNotFoundDomainError):
            execute_data_export_job(tenant_id=tid, export_id=pending_exp.id)

        done_exp = DataExport(
            id=generate_uuid7(),
            tenant_id=tid,
            export_type=ExportType.ORG_STRUCTURE_CSV,
            export_format=ExportFormat.CSV,
            status=ExportJobStatus.COMPLETED,
        )
        q_done = mock_dm.select_for_update.return_value.filter.return_value
        q_done.first.return_value = done_exp
        assert execute_data_export_job(tenant_id=tid, export_id=done_exp.id) is done_exp

    frec_tmp = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.REPORTS,
        original_filename="org.csv",
        s3_key="tenants/t/reports/exports/fail.csv",
        mime_type="text/csv",
        size_bytes=12,
    )
    failing_exp = DataExport(
        id=generate_uuid7(),
        tenant_id=tid,
        export_type=ExportType.ORG_STRUCTURE_CSV,
        export_format=ExportFormat.CSV,
        requested_by_membership_id=mid,
        status=ExportJobStatus.QUEUED,
    )
    with (
        patch("apps.reports.services.tenant_context", return_value=tc_cm),
        patch("apps.reports.services.DataExport.objects") as mock_dm,
        patch(
            "apps.reports.services._build_export_payload",
            return_value=("org.csv", "text/csv", b"a,b\n1,2\n"),
        ),
        patch("apps.reports.services.store_generated_file", return_value=frec_tmp),
        patch("apps.reports.services._delete_s3_object_safely") as mock_del_s3,
        patch.object(failing_exp, "save"),
        pytest.raises(RuntimeError, match="post-upload db loss"),
    ):
        q_fail = mock_dm.select_for_update.return_value.filter.return_value
        q_fail.first.return_value = failing_exp
        with patch.object(
            failing_exp,
            "save",
            side_effect=[None, RuntimeError("post-upload db loss")],
        ):
            execute_data_export_job(tenant_id=tid, export_id=failing_exp.id)
    mock_del_s3.assert_called_once_with(frec_tmp.s3_key)
    mock_dm.filter.return_value.update.assert_called_once_with(
        status=ExportJobStatus.FAILED
    )
