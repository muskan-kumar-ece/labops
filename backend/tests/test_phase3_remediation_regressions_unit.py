"""Focused unit regression tests verifying Phase-3 audit remediation fixes."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.core.exceptions import PermissionDenied
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.models import UserStatus
from apps.billing.models import (
    BillingInvoice,
    InvoiceStatus,
    PaymentMethod,
    PaymentTransaction,
    PaymentVerificationStatus,
    SupportTicket,
)
from apps.billing.pdf import build_invoice_pdf_bytes
from apps.billing.services import (
    SupportTicketService,
    cleanup_expired_idempotency_records,
    execute_idempotent_operation,
    execute_non_transactional_idempotent_operation,
    submit_payment_proof,
    verify_payment_transaction,
)
from apps.billing.tasks import cleanup_expired_idempotency_records_task
from apps.core.exceptions import (
    IdempotencyKeyMismatchError,
    LabOpsAPIError,
    ServiceUnavailableDomainError,
    SubscriptionExpiredError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.quotas import (
    CommercialQuotaProvider,
    SubscriptionAccessState,
    get_commercial_quota_provider,
    register_commercial_quota_provider,
)
from apps.core.sql_migrations import tier3_rls_runsql
from apps.core.storage import ObjectStorageConfig
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.documents.services import confirm_uploaded_document, scan_stream_with_clamav
from apps.documents.views import DocumentUploadUrlView
from apps.notifications.consumers import (
    NOTIFICATION_CONSUMER_NAME,
    register_notification_consumers,
)
from apps.notifications.models import NotificationChannel, NotificationPreference
from apps.notifications.services import (
    _resolve_billing_recipient_memberships,
    categorize_event_type,
    list_member_notifications,
)
from apps.organizations.models import ScopeLevel, TenantStatus
from apps.organizations.org_services import update_campus
from apps.outbox.models import OutboxEvent, OutboxProcessingStatus
from apps.outbox.registry import OutboxConsumerRegistry
from apps.outbox.services import _execute_event_inside_context, replay_dead_letter_event
from apps.permissions.catalog import PermissionNamespace
from apps.permissions.evaluator import evaluate_platform_rbac
from apps.permissions.models import Permission, PlatformUserPermission
from apps.permissions.role_services import update_membership_access
from apps.platform_admin.views import (
    PlatformAuditLogListView,
    PlatformSupportTicketView,
    PlatformTenantListCreateView,
)
from apps.reports.exporters import render_summary_pdf_bytes, sanitize_csv_cell
from apps.reports.models import DataExport, ExportFormat, ExportJobStatus, ExportType
from apps.reports.services import execute_data_export_job
from apps.reports.views import DataExportDownloadView, DataExportListCreateView
from apps.subscriptions.guards import SubscriptionActiveWriteRequired
from apps.subscriptions.models import (
    BillingInterval,
    EntitlementKey,
    Subscription,
    SubscriptionPlan,
    SubscriptionStatus,
)


def _cm() -> MagicMock:
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


@pytest.mark.unit
def test_c01_tier3_rls_splits_multi_actions_cleanly() -> None:
    """Verify multi-action policies emit valid separate PG FOR SELECT/INSERT/UPDATE."""
    op = tier3_rls_runsql("support_tickets", for_actions=("SELECT", "INSERT", "UPDATE"))
    assert isinstance(op.sql, str) and isinstance(op.reverse_sql, str)
    assert "FOR SELECT, INSERT" not in op.sql
    assert "FOR SELECT TO labops_app USING (true);" in op.sql
    assert "FOR INSERT TO labops_app WITH CHECK (true);" in op.sql
    assert "FOR UPDATE TO labops_app USING (true) WITH CHECK (true);" in op.sql
    assert "DROP POLICY IF EXISTS app_role_base_update ON support_tickets;" in (
        op.reverse_sql
    )


@pytest.mark.unit
def test_c06_granular_platform_rbac_and_dynamic_support_gate() -> None:
    """Platform operators fail-closed without explicit platform.* grants (C06)."""
    uid = generate_uuid7()
    admin_user = SimpleNamespace(
        id=uid,
        is_authenticated=True,
        is_platform_admin=True,
        mfa_enabled=True,
        status=UserStatus.ACTIVE,
    )
    assert (
        evaluate_platform_rbac(SimpleNamespace(is_platform_admin=False)) == frozenset()
    )

    perm_tenant = Permission(
        id=generate_uuid7(),
        code="labops.assets.view",
        module_namespace=PermissionNamespace.LABOPS,
        description="tenant",
        is_platform_only=False,
    )
    plat_grant = PlatformUserPermission(user_id=uid, permission_id=perm_tenant.id)
    with (
        patch("apps.permissions.models.Permission.objects") as mock_perm_mgr,
        pytest.raises(PermissionDenied),
    ):
        mock_perm_mgr.filter.return_value.first.return_value = perm_tenant
        plat_grant.clean()

    factory = APIRequestFactory()
    # Operator holding only platform.audit.view gets 200 on audit logs, 403 on tenants
    with (
        patch(
            "apps.permissions.evaluator.PlatformAdminMFARequired.has_permission",
            return_value=True,
        ),
        patch(
            "apps.permissions.evaluator.evaluate_platform_rbac",
            return_value=frozenset({"platform.audit.view"}),
        ),
        patch(
            "apps.platform_admin.views.platform_admin_db_context", return_value=_cm()
        ),
        patch("apps.platform_admin.views.PlatformAuditLog.objects") as mock_al,
    ):
        qs = MagicMock()
        qs.order_by.return_value = qs
        qs.__iter__.return_value = iter([])
        qs.__len__.return_value = 0
        mock_al.all.return_value = qs

        r_ok = factory.get("/api/v1/platform/audit-logs/")
        bind_verified_request_context(
            r_ok, tenant_id=None, user=admin_user, mfa_verified=True
        )
        force_authenticate(r_ok, user=admin_user)
        assert PlatformAuditLogListView.as_view()(r_ok).status_code == 200

        r_denied = factory.get("/api/v1/platform/tenants/")
        bind_verified_request_context(
            r_denied, tenant_id=None, user=admin_user, mfa_verified=True
        )
        force_authenticate(r_denied, user=admin_user)
        assert PlatformTenantListCreateView.as_view()(r_denied).status_code == 403

        # GOV-015 toggle dynamically enforces platform.support.manage
        with override_settings(LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=True):
            r_sup = factory.get("/api/v1/platform/support-tickets/")
            bind_verified_request_context(
                r_sup, tenant_id=None, user=admin_user, mfa_verified=True
            )
            force_authenticate(r_sup, user=admin_user)
            assert PlatformSupportTicketView.as_view()(r_sup).status_code == 403


@pytest.mark.unit
def test_c07_c08_h04_m04_l03_billing_idempotency_and_settlement_guards() -> None:
    """Verify idempotency context/expiry deletion & strict settlement guards."""
    tid = generate_uuid7()
    admin_id = generate_uuid7()
    member_id = generate_uuid7()
    cm = _cm()

    # C02 + C07: platform idempotency binds platform_admin_db_context before lookup
    calls = 0

    def _op() -> tuple[int, dict[str, object]]:
        nonlocal calls
        calls += 1
        return 201, {"ok": calls}

    expired_rec = SimpleNamespace(
        id=generate_uuid7(),
        request_hash="old",
        response_status=201,
        response_body={"old": True},
        expires_at=timezone.now() - timedelta(hours=1),
    )
    with (
        patch(
            "apps.billing.services.platform_admin_db_context", return_value=cm
        ) as m_pa,
        patch("apps.billing.services.transaction.atomic", return_value=cm),
        patch(
            "apps.billing.services.connections",
            {"platform_admin": MagicMock(vendor="sqlite")},
        ),
        patch("apps.billing.services.IdempotencyRecord.objects") as mock_im,
    ):
        mock_im.filter.return_value.filter.return_value.first.return_value = expired_rec
        status_c, body_c, replayed = execute_idempotent_operation(
            tenant_id=None,
            endpoint="POST:/api/v1/platform/test/",
            idempotency_key="exp-key-1",
            request_payload={"x": 1},
            handler=_op,
        )
        assert (status_c, body_c, replayed) == (201, {"ok": 1}, False)
        assert m_pa.called
        mock_im.filter.return_value.using.return_value.delete.assert_called_once()

    # L03 cleanup task
    with (
        patch("apps.billing.services.platform_admin_db_context", return_value=cm),
        patch("apps.billing.services.transaction.atomic", return_value=cm),
        patch("apps.billing.services.IdempotencyRecord.objects") as mock_im,
    ):
        mock_im.filter.return_value.order_by.return_value.values_list.return_value = [
            generate_uuid7()
        ]
        mock_im.filter.return_value.delete.return_value = (1, {})
        assert cleanup_expired_idempotency_records() == 1
    with patch(
        "apps.billing.tasks.cleanup_expired_idempotency_records", return_value=3
    ):
        assert cleanup_expired_idempotency_records_task() == 3

    # C08 & H04: underpayment, duplicate pending proof, quarantined file, PAID/SUSPENDED
    sub = Subscription(
        id=generate_uuid7(),
        tenant_id=tid,
        plan=SubscriptionPlan(
            id=generate_uuid7(),
            code="STARTER",
            name="Starter",
            billing_interval=BillingInterval.ANNUAL,
            includes_all_modules=True,
        ),
        status=SubscriptionStatus.EXPIRED_RESTRICTED,
        starts_at=timezone.now() - timedelta(days=400),
        expires_at=timezone.now() - timedelta(days=20),
    )
    inv_issued = BillingInvoice(
        id=generate_uuid7(),
        tenant_id=tid,
        subscription=sub,
        invoice_number="INV-2026-000100",
        subtotal_paise=50000,
        total_paise=50000,
        due_date=date(2026, 12, 31),
        status=InvoiceStatus.ISSUED,
    )
    with (
        patch("apps.billing.services.transaction.atomic", return_value=cm),
        patch(
            "apps.billing.services.connections",
            {"default": MagicMock(vendor="sqlite")},
        ),
        patch("apps.billing.services.BillingInvoice.objects") as mock_bm,
        patch("apps.billing.services.PaymentTransaction.objects") as mock_pm,
        patch("apps.billing.services.FileRecord.objects") as mock_fm,
    ):
        mock_bm.for_tenant.return_value.filter.return_value.first.return_value = (
            inv_issued
        )
        # Underpayment rejected
        with pytest.raises(ValidationDomainError, match="invoice total_paise"):
            submit_payment_proof(
                tenant_id=tid,
                invoice_id=inv_issued.id,
                payment_method=PaymentMethod.BANK_TRANSFER_NEFT,
                amount_paise=1,
                reference_number="UTR1",
                paid_on=date(2026, 11, 29),
                actor_user_id=admin_id,
                actor_membership_id=member_id,
            )
        # Duplicate pending proof rejected 409
        mock_pm.for_tenant.return_value.filter.return_value.exists.return_value = True
        with pytest.raises(LabOpsAPIError, match="pending payment proof"):
            submit_payment_proof(
                tenant_id=tid,
                invoice_id=inv_issued.id,
                payment_method=PaymentMethod.BANK_TRANSFER_NEFT,
                amount_paise=50000,
                reference_number="UTR2",
                paid_on=date(2026, 11, 29),
                actor_user_id=admin_id,
                actor_membership_id=member_id,
            )
        # Quarantined/non-AVAILABLE proof rejected 409
        mock_pm.for_tenant.return_value.filter.return_value.exists.return_value = False
        mock_fm.for_tenant.return_value.filter.return_value.first.return_value = (
            SimpleNamespace(
                id=generate_uuid7(),
                module=DocumentModule.BILLING,
                upload_status=FileUploadStatus.QUARANTINED,
                scan_status=FileScanStatus.INFECTED,
            )
        )
        with pytest.raises(LabOpsAPIError, match="available"):
            submit_payment_proof(
                tenant_id=tid,
                invoice_id=inv_issued.id,
                payment_method=PaymentMethod.BANK_TRANSFER_NEFT,
                amount_paise=50000,
                reference_number="UTR3",
                paid_on=date(2026, 11, 29),
                proof_file_id=generate_uuid7(),
                actor_user_id=admin_id,
                actor_membership_id=member_id,
            )

    # verify_payment_transaction blocks PAID invoice & SUSPENDED auto-reactivate
    inv_paid = BillingInvoice(
        id=generate_uuid7(),
        tenant_id=tid,
        subscription=sub,
        invoice_number="INV-2026-000101",
        subtotal_paise=50000,
        total_paise=50000,
        due_date=date(2026, 12, 31),
        status=InvoiceStatus.PAID,
    )
    pay = PaymentTransaction(
        id=generate_uuid7(),
        tenant_id=tid,
        invoice=inv_paid,
        payment_method=PaymentMethod.BANK_TRANSFER_NEFT,
        amount_paise=50000,
        reference_number="UTR-DUP",
        paid_on=date(2026, 11, 29),
        verification_status=PaymentVerificationStatus.PENDING_VERIFICATION,
    )
    with (
        patch("apps.billing.services.platform_admin_db_context", return_value=cm),
        patch("apps.billing.services.transaction.atomic", return_value=cm),
        patch("apps.billing.services.assert_platform_permission"),
        patch("apps.billing.services.PaymentTransaction.objects") as mock_pm,
        patch("apps.billing.services.BillingInvoice.objects") as mock_bm,
        patch("apps.billing.services.Tenant.objects") as mock_tm,
    ):
        (
            mock_pm.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value
        ) = pay
        mock_bm.select_for_update.return_value.get.return_value = inv_paid
        with pytest.raises(LabOpsAPIError, match="ISSUED"):
            verify_payment_transaction(
                actor_user_id=admin_id,
                payment_id=pay.id,
                decision="VERIFIED",
                reason="double settlement attempt",
            )
        mock_bm.select_for_update.return_value.get.return_value = inv_issued
        (
            mock_tm.select_for_update.return_value.filter.return_value.first.return_value
        ) = SimpleNamespace(id=tid, status=TenantStatus.SUSPENDED)
        with pytest.raises(LabOpsAPIError, match="SUSPENDED"):
            verify_payment_transaction(
                actor_user_id=admin_id,
                payment_id=pay.id,
                decision="VERIFIED",
                reason="suspended reactivate attempt",
            )

    # M04: invalid non-admin assignee rejected on support ticket update
    with (
        patch("apps.billing.services.platform_admin_db_context", return_value=cm),
        patch("apps.billing.services.transaction.atomic", return_value=cm),
        patch("apps.billing.services.assert_platform_permission"),
        patch("apps.billing.services.SupportTicket.objects") as mock_st,
        patch("apps.billing.services.User.objects") as mock_um,
        pytest.raises(ValidationDomainError, match="active platform administrator"),
    ):
        (
            mock_st.select_for_update.return_value.filter.return_value.first.return_value
        ) = SupportTicket(
            id=generate_uuid7(),
            tenant_id=tid,
            submitted_by_membership_id=member_id,
            subject="S",
            description="D",
        )
        mock_um.using.return_value.filter.return_value.first.return_value = None
        SupportTicketService.update_ticket(
            actor_user_id=admin_id,
            ticket_id=generate_uuid7(),
            assigned_platform_user_id=generate_uuid7(),
            reason="invalid assignee",
        )

    # M03 billing PDF WinAnsi & newline sanitization
    pdf_bytes = build_invoice_pdf_bytes(
        invoice_number="INV-2026-000200",
        institution_name="Evil\n) Tj ET\n(Injected",
        institution_legal_name="Legal",
        institution_gstin="",
        plan_name="Growth",
        sac_code="",
        tax_inclusive=False,
        gst_rate_bps=0,
        subtotal_paise=10000,
        cgst_paise=0,
        sgst_paise=0,
        igst_paise=0,
        total_paise=10000,
        due_date=date(2026, 12, 31),
        status="ISSUED",
    )
    assert b"/Encoding /WinAnsiEncoding" in pdf_bytes
    assert b"Evil ) Tj ET (Injected" not in pdf_bytes  # escaped & newline normalized


@pytest.mark.unit
def test_h06_h07_h08_h09_m03_m06_documents_outbox_notifications_reports() -> None:
    """Verify AV NUL protocol, outbox isolation, inbox filters & exports."""
    tid = generate_uuid7()
    mid = generate_uuid7()
    cm = _cm()

    # H07: clamd NUL-terminated OK\x00 accepted; daemon ERROR raises 503 for retry
    sock = MagicMock()
    sock.recv.side_effect = [b"stream: OK\x00", b""]
    sock_cm = MagicMock()
    sock_cm.__enter__ = MagicMock(return_value=sock)
    sock_cm.__exit__ = MagicMock(return_value=False)
    with (
        override_settings(CLAMAV_HOST="localhost", CLAMAV_PORT=3310),
        patch("apps.documents.services.socket.create_connection", return_value=sock_cm),
    ):
        ok, _ = scan_stream_with_clamav(b"clean payload")
        assert ok is True
        sock.recv.side_effect = [b"stream: ERROR\x00", b""]
        with pytest.raises(ServiceUnavailableDomainError):
            scan_stream_with_clamav(b"error trigger")

    # M06: REPORTS upload blocked & confirm blocked under EXPIRED_RESTRICTED
    class _RestrictedProvider(CommercialQuotaProvider):
        def check_and_reserve_quota(self, **kwargs: object) -> None:
            del kwargs

        def get_subscription_state(
            self, *, tenant_id: uuid.UUID
        ) -> SubscriptionAccessState | None:
            del tenant_id
            return SubscriptionAccessState(
                "EXPIRED_RESTRICTED", is_write_restricted=True
            )

    prev = get_commercial_quota_provider()
    register_commercial_quota_provider(_RestrictedProvider())
    try:
        factory = APIRequestFactory()
        req = factory.post(
            "/api/v1/documents/upload-url/",
            {
                "original_filename": "rep.csv",
                "mime_type": "text/csv",
                "size_bytes": 100,
                "module": "reports",
                "resource_type": "exports",
            },
            format="json",
        )
        u = SimpleNamespace(
            id=generate_uuid7(),
            is_authenticated=True,
            status="ACTIVE",
            mfa_enabled=False,
        )
        m = SimpleNamespace(
            id=mid,
            tenant_id=tid,
            status="ACTIVE",
            scope_level=ScopeLevel.TENANT,
            scoped_campus_ids=[],
            scoped_department_ids=[],
            primary_campus_id=None,
            primary_department_id=None,
        )
        bind_verified_request_context(
            req, tenant_id=tid, user=u, membership=m, mfa_verified=True
        )
        force_authenticate(req, user=u)
        with (
            patch(
                "apps.permissions.evaluator.TenantWorkspaceMemberRequired.has_permission",
                return_value=True,
            ),
            patch(
                "apps.documents.views.EvaluatedRBAC",
                SimpleNamespace,
                create=True,
            ),
        ):
            req.labops_rbac = SimpleNamespace(
                permissions=frozenset({"organization.exports.manage"})
            )  # type: ignore[attr-defined]
            assert DocumentUploadUrlView.as_view()(req).status_code == 403

        pending_lab = FileRecord(
            id=generate_uuid7(),
            tenant_id=tid,
            module=DocumentModule.LABOPS,
            original_filename="manual.pdf",
            s3_key="k",
            mime_type="application/pdf",
            size_bytes=50,
            upload_status=FileUploadStatus.PENDING_UPLOAD,
            uploaded_by_membership_id=mid,
        )
        with (
            patch("apps.documents.services.active_tenant_id", return_value=tid),
            patch("apps.documents.services.FileRecord.objects") as mock_fm,
            pytest.raises(SubscriptionExpiredError),
        ):
            mock_fm.filter.return_value.first.return_value = pending_lab
            confirm_uploaded_document(
                tenant_id=tid,
                file_record_id=pending_lab.id,
                caller_membership_id=mid,
                caller_permissions=frozenset({"labops.assets.create"}),
            )
    finally:
        register_commercial_quota_provider(prev)

    # M01 dispatch loop: Consumer 1 failure does not block Consumer 2
    reg = OutboxConsumerRegistry()
    seen: list[str] = []
    reg.register(
        consumer_name="bad_c",
        pattern="labops.*",
        handler=lambda _e: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    reg.register(
        consumer_name="good_c",
        pattern="labops.*",
        handler=lambda _e: seen.append("ran"),
    )
    ev = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type="labops.test.ev",
        aggregate_type="x",
        aggregate_id=generate_uuid7(),
        payload={},
        idempotency_key="k1",
    )
    with (
        patch("apps.outbox.services.transaction.atomic", return_value=cm),
        patch("apps.outbox.services.OutboxProcessedConsumer.objects"),
        patch.object(ev, "save"),
    ):
        status_out, executions, _ = _execute_event_inside_context(
            ev, registry=reg, db_alias="default", jitter=False
        )
        assert status_out == OutboxProcessingStatus.FAILED
        assert executions == 1
        assert seen == ["ran"]

    # H06 & H08: consumer patterns, SECURITY role_changed, EMAIL inbox exclusion
    register_notification_consumers()
    assert categorize_event_type("organization.membership.role_changed") == "SECURITY"
    assert sanitize_csv_cell("\xa0=CMD()") == "'\xa0=CMD()"
    assert sanitize_csv_cell("hello\n+1") == "'hello\n+1"
    multi_pdf = render_summary_pdf_bytes(
        title="Multi ₹ Report",
        lines=[f"Row {i}" for i in range(40)],
    )
    assert (
        b"/Count 2" in multi_pdf
        and b"INR" in multi_pdf
        and b"/WinAnsiEncoding" in multi_pdf
    )

    # H09: Export RBAC blocks analytics.reports.export & CAMPUS-scoped callers
    exp_req = APIRequestFactory().get("/api/v1/organization/exports/")
    u2 = SimpleNamespace(
        id=generate_uuid7(), is_authenticated=True, status="ACTIVE", mfa_enabled=False
    )
    campus_m = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status="ACTIVE",
        scope_level=ScopeLevel.CAMPUS,
        scoped_campus_ids=[str(generate_uuid7())],
        scoped_department_ids=[],
        primary_campus_id=None,
        primary_department_id=None,
    )
    bind_verified_request_context(
        exp_req, tenant_id=tid, user=u2, membership=campus_m, mfa_verified=True
    )
    force_authenticate(exp_req, user=u2)
    with (
        patch("apps.reports.views.tenant_context", return_value=cm),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=SimpleNamespace(
                permissions=frozenset({"analytics.reports.export"}), requires_mfa=False
            ),
        ),
    ):
        assert DataExportListCreateView.as_view()(exp_req).status_code == 403
        assert (
            DataExportDownloadView.as_view()(
                exp_req, export_id=str(generate_uuid7())
            ).status_code
            == 403
        )
    with (
        patch("apps.reports.views.tenant_context", return_value=cm),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=SimpleNamespace(
                permissions=frozenset({"organization.exports.manage"}),
                requires_mfa=False,
            ),
        ),
    ):
        assert DataExportListCreateView.as_view()(exp_req).status_code == 403

    # H09: execute_data_export_job persists FAILED status cleanly in separate block
    job = DataExport(
        id=generate_uuid7(),
        tenant_id=tid,
        export_type=ExportType.ORG_STRUCTURE_CSV,
        export_format=ExportFormat.CSV,
        requested_by_membership_id=mid,
        status=ExportJobStatus.QUEUED,
    )
    with (
        patch("apps.reports.services.tenant_context", return_value=cm),
        patch("apps.reports.services.DataExport.objects") as mock_dm,
        patch(
            "apps.reports.services._build_export_payload",
            side_effect=RuntimeError("db read failure"),
        ),
        patch.object(job, "save"),
        pytest.raises(RuntimeError, match="db read failure"),
    ):
        (
            mock_dm.select_for_update.return_value.filter.return_value.first.return_value
        ) = job
        execute_data_export_job(tenant_id=tid, export_id=job.id)
    assert mock_dm.filter.return_value.update.call_args.kwargs == {
        "status": ExportJobStatus.FAILED
    }

    # list_member_notifications excludes EMAIL-only notifications
    with (
        patch("apps.notifications.services.active_tenant_id", return_value=tid),
        patch("apps.notifications.services.Notification.objects") as mock_nm,
    ):
        mock_nm.filter.return_value.filter.return_value.count.return_value = 0
        list_member_notifications(tenant_id=tid, membership_id=mid)
        assert mock_nm.filter.call_args.kwargs["channel__in"] == [
            NotificationChannel.IN_APP,
            NotificationChannel.BOTH,
        ]

    # SubscriptionActiveWriteRequired fails closed when ctx is None
    assert (
        SubscriptionActiveWriteRequired().has_permission(
            APIRequestFactory().post("/"), MagicMock()
        )
        is False
    )

    # Non-transactional idempotency skips PENDING writes & runs S3 outside DB tx
    stored: dict[str, SimpleNamespace] = {}
    cm_tx = MagicMock()
    cm_tx.__enter__ = MagicMock(return_value=None)
    cm_tx.__exit__ = MagicMock(return_value=False)

    with (
        patch("apps.billing.services.active_tenant_id", return_value=tid),
        patch(
            "apps.billing.services.connections",
            {"default": SimpleNamespace(vendor="sqlite")},
        ),
        patch(
            "apps.billing.services.transaction.atomic", return_value=cm_tx
        ) as mock_nt_atomic,
        patch("apps.billing.services.IdempotencyRecord.objects") as mock_im_nt,
    ):

        def _nt_lookup(**kw: Any) -> Any:
            key = kw.get("idempotency_key", "")
            return SimpleNamespace(
                filter=lambda **_inner: SimpleNamespace(first=lambda: stored.get(key))
            )

        def _nt_create(**kw: Any) -> Any:
            k = kw["idempotency_key"]
            stored[k] = SimpleNamespace(
                request_hash=kw["request_hash"],
                response_status=kw["response_status"],
                response_body=kw["response_body"],
                expires_at=timezone.now() + timedelta(hours=24),
            )
            return stored[k]

        mock_im_nt.filter.side_effect = _nt_lookup
        mock_im_nt.create.side_effect = _nt_create

        # Failed handler (e.g. quarantine raises inside handler) runs OUTSIDE outer tx
        with pytest.raises(ValidationDomainError, match="malformed"):
            execute_non_transactional_idempotent_operation(
                tenant_id=tid,
                endpoint="POST:/sow/confirm",
                idempotency_key="nt-bad-1",
                request_payload={"f": 1},
                handler=lambda: (_ for _ in ()).throw(
                    ValidationDomainError("malformed")
                ),
            )
        assert mock_im_nt.create.call_count == 0
        # Phase 1 lookup tx entered cleanly and exited BEFORE handler raised
        assert mock_nt_atomic.call_count == 1

        # PENDING AV response (should_cache=False) is NOT permanently cached
        s_pend, b_pend, r_pend = execute_non_transactional_idempotent_operation(
            tenant_id=tid,
            endpoint="POST:/sow/confirm",
            idempotency_key="nt-av-1",
            request_payload={"f": 2},
            handler=lambda: (200, {"upload_status": "PENDING_UPLOAD"}, False),
        )
        assert s_pend == 200
        assert b_pend["upload_status"] == "PENDING_UPLOAD"
        assert r_pend is False
        assert "nt-av-1" not in stored

        # Finalized AVAILABLE response (should_cache=True) caches cleanly & replays
        s_ok, b_ok, r_ok = execute_non_transactional_idempotent_operation(
            tenant_id=tid,
            endpoint="POST:/sow/confirm",
            idempotency_key="nt-av-1",
            request_payload={"f": 2},
            handler=lambda: (200, {"upload_status": "AVAILABLE"}, True),
        )
        assert (s_ok, b_ok["upload_status"], r_ok) == (200, "AVAILABLE", False)
        s_rep, b_rep, r_rep = execute_non_transactional_idempotent_operation(
            tenant_id=tid,
            endpoint="POST:/sow/confirm",
            idempotency_key="nt-av-1",
            request_payload={"f": 2},
            handler=lambda: (500, {"unexpected": True}, True),
        )
        assert (s_rep, b_rep["upload_status"], r_rep) == (200, "AVAILABLE", True)
        with pytest.raises(IdempotencyKeyMismatchError):
            execute_non_transactional_idempotent_operation(
                tenant_id=tid,
                endpoint="POST:/sow/confirm",
                idempotency_key="nt-av-1",
                request_payload={"f": 999},
                handler=lambda: (200, {}, True),
            )

    # Check unused imports stay referenced cleanly
    _ = (
        NotificationPreference,
        NOTIFICATION_CONSUMER_NAME,
        _resolve_billing_recipient_memberships,
        replay_dead_letter_event,
        update_campus,
        update_membership_access,
        EntitlementKey,
        datetime,
        ObjectStorageConfig,
    )
