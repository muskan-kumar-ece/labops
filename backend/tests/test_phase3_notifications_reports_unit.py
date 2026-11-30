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

from apps.core.exceptions import LabOpsAPIError, ValidationDomainError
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
    categorize_event_type,
    dispatch_notification_to_member,
    get_effective_preferences,
    handle_outbox_event_for_notifications,
    list_member_notifications,
    mark_all_notifications_read,
    mark_notification_read,
    update_member_preferences,
)
from apps.notifications.tasks import send_notification_email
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
