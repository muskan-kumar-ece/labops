"""Comprehensive unit & contract regressions for Final Phase-3 Remediation."""

from __future__ import annotations

import json
import logging
import sys
import uuid
from contextlib import contextmanager, nullcontext
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.db import IntegrityError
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
)
from apps.billing.serializers import (
    BillingInvoiceSerializer,
    PaymentTransactionSerializer,
)
from apps.billing.services import (
    execute_idempotent_operation,
    issue_tenant_invoice,
    submit_payment_proof,
)
from apps.billing.views import BillingInvoicePaymentSubmitView
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ValidationDomainError,
)
from apps.core.logging import (
    SensitiveDataRedactionFilter,
    StructuredJSONFormatter,
    redact_text,
    sanitize_audit_payload,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.storage import ObjectStorageConfig
from apps.core.tenancy import TenantContextMissingError
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.documents.services import create_download_url, store_generated_file
from apps.notifications.services import _enqueue_contact_email, _format_event_copy
from apps.notifications.tasks import send_contact_email, send_notification_email
from apps.outbox.models import (
    OutboxEvent,
    OutboxProcessedConsumer,
    OutboxProcessingStatus,
)
from apps.permissions.auth_services import build_auth_context_payload
from apps.permissions.evaluator import (
    assert_platform_permission,
    require_platform_permissions,
    seed_platform_user_permissions,
)
from apps.platform_admin.views import (
    PlatformTenantDocumentDownloadUrlView,
    PlatformTenantInvoiceListCreateView,
)
from apps.reports.models import DataExport, ExportFormat, ExportJobStatus, ExportType
from apps.reports.services import execute_data_export_job
from apps.subscriptions.models import (
    BillingInterval,
    RenewalStatus,
    Subscription,
    SubscriptionPlan,
    SubscriptionStatus,
)


def _s3_cfg() -> ObjectStorageConfig:
    return ObjectStorageConfig(
        bucket_name="labops-bucket",
        region="auto",
        endpoint_url="https://s3.example.test",
        access_key_id="AKIA_TEST",
        secret_access_key="SECRET_TEST",
        addressing_style="path",
    )


@pytest.mark.unit
def test_c02_c07_billing_and_payment_serializers_emit_json_native_values() -> None:
    """Invoice & payment serializers never emit raw uuid.UUID in DRF .data (C02/C07)."""
    tid = generate_uuid7()
    sub_id = generate_uuid7()
    inv_id = generate_uuid7()
    pay_id = generate_uuid7()
    pdf_id = generate_uuid7()
    now = timezone.now()

    plan = SubscriptionPlan(
        id=generate_uuid7(),
        code="UNIFIED",
        name="Unified",
        billing_interval=BillingInterval.ANNUAL,
        base_price_paise=1200000,
    )
    sub = Subscription(
        id=sub_id,
        tenant_id=tid,
        plan=plan,
        status=SubscriptionStatus.ACTIVE,
        starts_at=now,
        expires_at=now + timedelta(days=365),
        renewal_status=RenewalStatus.INVOICE_ISSUED,
    )
    inv = BillingInvoice(
        id=inv_id,
        tenant_id=tid,
        subscription=sub,
        invoice_number="INV-2026-000901",
        sac_code="998314",
        subtotal_paise=100000,
        cgst_paise=9000,
        sgst_paise=9000,
        igst_paise=0,
        total_paise=118000,
        issued_at=now,
        due_date=date(2026, 12, 31),
        status=InvoiceStatus.ISSUED,
        pdf_file_id=pdf_id,
        created_at=now,
    )
    pay = PaymentTransaction(
        id=pay_id,
        tenant_id=tid,
        invoice=inv,
        payment_method=PaymentMethod.BANK_TRANSFER_NEFT,
        amount_paise=118000,
        reference_number="UTR-901",
        paid_on=date(2026, 11, 29),
        verification_status=PaymentVerificationStatus.PENDING_VERIFICATION,
        created_at=now,
    )

    pay_data = dict(PaymentTransactionSerializer(pay).data)
    assert isinstance(pay_data["invoice_id"], str)
    assert pay_data["invoice_id"] == str(inv_id)
    # Standard json.dumps (psycopg Jsonb contract, NO default=str) must succeed
    assert json.dumps(pay_data)

    inv._prefetched_objects_cache = {"payments": [pay]}  # type: ignore[attr-defined]
    inv_data = dict(BillingInvoiceSerializer(inv).data)
    assert isinstance(inv_data["subscription_id"], str)
    assert inv_data["subscription_id"] == str(sub_id)
    assert json.dumps(inv_data)


@pytest.mark.unit
def test_c02_c07_execute_idempotent_operation_normalizes_json_and_db_aliases() -> None:
    """execute_idempotent_operation normalizes UUID/date types and routes by alias."""
    raw_uuid = generate_uuid7()
    cm = nullcontext()
    created_calls: list[dict[str, object]] = []

    fake_conn = SimpleNamespace(vendor="sqlite")

    def _capture_create(**kwargs: object) -> SimpleNamespace:
        created_calls.append(kwargs)
        # Validate response_body passes strict standard json.dumps cleanly
        json.dumps(kwargs["response_body"])
        return SimpleNamespace(**kwargs)

    mock_mgr_create_qs = MagicMock()
    mock_mgr_create_qs.filter.return_value = mock_mgr_create_qs
    mock_mgr_create_qs.first.return_value = None

    with (
        patch("apps.billing.services.platform_admin_db_context", return_value=cm),
        patch("apps.billing.services.transaction.atomic", return_value=cm),
        patch("apps.billing.services.connections", {"platform_admin": fake_conn}),
        patch("apps.billing.services.IdempotencyRecord.objects") as mock_mgr,
    ):
        mock_mgr.filter.return_value = mock_mgr_create_qs
        mock_mgr.create.side_effect = _capture_create
        status_code, body, replayed = execute_idempotent_operation(
            tenant_id=None,
            endpoint="POST:/api/v1/platform/tenants/{id}/invoices/",
            idempotency_key="key-1",
            request_payload={"nested": raw_uuid},
            handler=lambda: (
                201,
                {
                    "id": raw_uuid,
                    "due_date": date(2026, 12, 31),
                    "payments": [{"invoice_id": raw_uuid}],
                },
            ),
        )

    assert status_code == 201
    assert replayed is False
    assert isinstance(body["id"], str) and body["id"] == str(raw_uuid)
    assert body["due_date"] == "2026-12-31"
    mock_mgr.filter.assert_called_once()
    assert len(created_calls) == 1
    assert isinstance(created_calls[0]["response_body"], dict)


@pytest.mark.unit
def test_c05_h09_store_generated_file_and_invoice_export_lifecycle() -> None:
    """Verify FileRecord routing across platform & auto tenant contexts + S3 cleanup."""
    tid = generate_uuid7()
    s3_mock = MagicMock()
    cm = nullcontext()

    # 1. Platform context saves FileRecord via save(using="platform_admin")
    with (
        patch(
            "apps.documents.services.get_object_storage_config", return_value=_s3_cfg()
        ),
        patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        patch("apps.documents.services.active_tenant_id", return_value=None),
        patch(
            "apps.documents.services.is_platform_admin_db_context", return_value=True
        ),
        patch("apps.documents.services.FileRecord.objects") as mock_mgr,
        patch.object(FileRecord, "save") as mock_save,
    ):
        rec = store_generated_file(
            tenant_id=tid,
            module=DocumentModule.BILLING,
            resource_type="invoices",
            original_filename="INV-2026-00001.pdf",
            mime_type="application/pdf",
            content=b"%PDF-1.4\n1 0 obj<<>>endobj\n",
        )
    mock_mgr.create.assert_not_called()
    mock_save.assert_called_once_with(using="platform_admin")
    assert rec.tenant_id == tid

    # 2. allow_auto_tenant_context puts S3 BEFORE entering tenant_context() (H09)
    events: list[str] = []

    @contextmanager
    def _record_tc(bound_tid: uuid.UUID):
        events.append(f"enter_tc:{bound_tid}")
        yield
        events.append("exit_tc")

    def _put_obj(**kwargs: object) -> None:
        del kwargs
        events.append("s3_put")

    s3_ordered = MagicMock()
    s3_ordered.put_object.side_effect = _put_obj
    with (
        patch(
            "apps.documents.services.get_object_storage_config", return_value=_s3_cfg()
        ),
        patch("apps.documents.services.create_s3_client", return_value=s3_ordered),
        patch("apps.documents.services.active_tenant_id", return_value=None),
        patch(
            "apps.documents.services.is_platform_admin_db_context", return_value=False
        ),
        patch("apps.documents.services.tenant_context", side_effect=_record_tc),
        patch("apps.documents.services.FileRecord.objects") as mock_mgr2,
    ):
        mock_mgr2.create.side_effect = lambda **kw: (
            events.append("db_create") or FileRecord(**kw)
        )
        store_generated_file(
            tenant_id=tid,
            module=DocumentModule.REPORTS,
            resource_type="exports",
            original_filename="exp.csv",
            mime_type="text/csv",
            content=b"a,b\n1,2\n",
            allow_auto_tenant_context=True,
        )
    assert events == ["s3_put", f"enter_tc:{tid}", "db_create", "exit_tc"]

    # 3. execute_data_export_job NEVER elevates to platform_admin_db_context
    job = DataExport(
        id=generate_uuid7(),
        tenant_id=tid,
        export_type=ExportType.ORG_STRUCTURE_CSV,
        export_format=ExportFormat.CSV,
        requested_by_membership_id=generate_uuid7(),
        status=ExportJobStatus.QUEUED,
    )
    file_stub = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.REPORTS,
        original_filename="org.csv",
        s3_key=f"tenants/{tid}/reports/exports/org.csv",
        mime_type="text/csv",
        size_bytes=12,
        upload_status=FileUploadStatus.AVAILABLE,
        scan_status=FileScanStatus.CLEAN,
    )
    with (
        patch("apps.reports.services.tenant_context", return_value=cm),
        patch(
            "apps.reports.services.platform_admin_db_context",
            side_effect=AssertionError("must not elevate to platform_admin"),
        ),
        patch("apps.reports.services.DataExport.objects") as mock_exp_mgr,
        patch(
            "apps.reports.services._build_export_payload",
            return_value=("org.csv", "text/csv", b"col\nval\n"),
        ),
        patch(
            "apps.reports.services.store_generated_file", return_value=file_stub
        ) as mock_store,
        patch("apps.reports.services.AuditService.log_tenant_event"),
        patch.object(job, "save"),
    ):
        (
            mock_exp_mgr.select_for_update.return_value.filter.return_value.first.return_value
        ) = job
        completed = execute_data_export_job(tenant_id=tid, export_id=job.id)
    assert completed.status == ExportJobStatus.COMPLETED
    assert mock_store.call_args.kwargs["allow_auto_tenant_context"] is True

    # 4. Outer transaction failure cleans up invoice PDF in S3 (H09)
    sub_id = generate_uuid7()
    admin_user = SimpleNamespace(
        id=generate_uuid7(),
        is_authenticated=True,
        is_platform_admin=True,
        status=UserStatus.ACTIVE,
        mfa_enabled=True,
    )
    req = APIRequestFactory().post(
        f"/api/v1/platform/tenants/{tid}/invoices/",
        {
            "subscription_id": str(sub_id),
            "subtotal_paise": 100000,
            "due_date": "2026-12-31",
            "reason": "annual renewal invoice",
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY="inv-1111",
    )
    bind_verified_request_context(
        req, tenant_id=None, user=admin_user, mfa_verified=True
    )
    force_authenticate(req, user=admin_user)

    def _boom_idempotency(**kwargs: object) -> tuple[int, dict[str, object], bool]:
        handler = kwargs["handler"]
        assert callable(handler)
        handler()
        raise RuntimeError("outer_tx_commit_failure")

    with (
        patch(
            "apps.permissions.evaluator.evaluate_platform_rbac",
            return_value=frozenset({"platform.billing.verify"}),
        ),
        patch(
            "apps.platform_admin.views.issue_tenant_invoice",
            side_effect=lambda **kw: (
                kw["uploaded_s3_keys"].append(f"tenants/{tid}/billing/invoices/inv.pdf")
                or SimpleNamespace(invoice=SimpleNamespace(id=generate_uuid7()))
            ),
        ),
        patch("apps.platform_admin.views.platform_admin_db_context", return_value=cm),
        patch("apps.platform_admin.views.BillingInvoice.objects") as mock_bi,
        patch(
            "apps.platform_admin.views.execute_idempotent_operation",
            side_effect=_boom_idempotency,
        ),
        patch("apps.platform_admin.views._delete_s3_object_safely") as mock_del_s3,
    ):
        get_mock = mock_bi.for_tenant.return_value.prefetch_related.return_value.get
        get_mock.return_value = MagicMock()
        err_resp = PlatformTenantInvoiceListCreateView.as_view()(req, tenant_id=tid)
    assert err_resp.status_code == 500
    mock_del_s3.assert_called_once_with(f"tenants/{tid}/billing/invoices/inv.pdf")
    _ = issue_tenant_invoice


@pytest.mark.unit
def test_c06_l02_stage7a_idempotency_and_platform_rbac_fail_closed() -> None:
    """CI Stage 7a uses idempotent permission grants & platform RBAC fails closed."""
    ci_path = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
    ci_text = ci_path.read_text(encoding="utf-8")
    assert 'platform_permissions=["platform.tenants.manage"]' in ci_text
    assert "PlatformUserPermission.objects.get_or_create(" in ci_text

    uid = generate_uuid7()
    perm_row = SimpleNamespace(code="platform.tenants.manage")
    cm = nullcontext()
    with (
        patch("apps.permissions.evaluator.platform_admin_db_context", return_value=cm),
        patch("apps.permissions.evaluator.transaction.atomic", return_value=cm),
        patch("apps.permissions.evaluator.Permission.objects") as mock_pm,
        patch("apps.permissions.evaluator.PlatformUserPermission.objects") as mock_pup,
    ):
        mock_pm.filter.return_value.filter.return_value = [perm_row]
        mock_pup.get_or_create.return_value = (
            SimpleNamespace(id=generate_uuid7()),
            True,
        )
        res = seed_platform_user_permissions(
            user_id=uid, permission_codes=["platform.tenants.manage"]
        )
    assert len(res) == 1
    mock_pup.get_or_create.assert_called_once()

    # assert_platform_permission rejects missing permission cleanly
    actor = SimpleNamespace(
        id=uid,
        is_authenticated=True,
        status=UserStatus.ACTIVE,
        is_platform_admin=True,
        mfa_enabled=True,
    )
    with (
        patch("apps.permissions.evaluator.platform_admin_db_context", return_value=cm),
        patch("apps.permissions.evaluator.User.objects") as mock_um,
        patch(
            "apps.permissions.evaluator.evaluate_platform_rbac",
            return_value=frozenset({"platform.audit.view"}),
        ),
        pytest.raises(PermissionDeniedDomainError),
    ):
        mock_um.using.return_value.filter.return_value.first.return_value = actor
        assert_platform_permission(
            actor_user_id=uid, permission_code="platform.billing.verify"
        )

    perm_cls = require_platform_permissions(write=("platform.billing.verify",))
    req = APIRequestFactory().post("/api/v1/platform/tenants/")
    bind_verified_request_context(req, tenant_id=None, user=actor, mfa_verified=True)
    with (
        patch(
            "apps.permissions.evaluator.evaluate_platform_rbac",
            return_value=frozenset({"platform.audit.view"}),
        ),
        pytest.raises(PermissionDeniedDomainError),
    ):
        perm_cls().has_permission(req, MagicMock())


@pytest.mark.unit
def test_c08_submit_payment_proof_uses_pg_advisory_lock_without_select_for_update() -> (
    None
):
    """submit_payment_proof avoids FOR UPDATE on billing_invoices cleanly (C08)."""
    tid = generate_uuid7()
    inv_id = generate_uuid7()
    cm = nullcontext()
    mock_cursor = MagicMock()
    mock_pg_conn = SimpleNamespace(
        vendor="postgresql",
        cursor=MagicMock(
            return_value=MagicMock(
                __enter__=MagicMock(return_value=mock_cursor),
                __exit__=MagicMock(return_value=False),
            )
        ),
    )

    paid_inv = BillingInvoice(
        id=inv_id,
        tenant_id=tid,
        invoice_number="INV-PAID",
        total_paise=100000,
        status=InvoiceStatus.PAID,
    )
    with (
        patch("apps.billing.services.transaction.atomic", return_value=cm),
        patch("apps.billing.services.connections", {"default": mock_pg_conn}),
        patch("apps.billing.services.BillingInvoice.objects") as mock_bi,
    ):
        mock_bi.for_tenant.return_value.filter.return_value.first.return_value = (
            paid_inv
        )
        with pytest.raises(LabOpsAPIError) as exc_info:
            submit_payment_proof(
                tenant_id=tid,
                invoice_id=inv_id,
                payment_method=PaymentMethod.BANK_TRANSFER_NEFT,
                amount_paise=100000,
                reference_number="UTR-C08-PAID",
                paid_on=date(2026, 11, 29),
                actor_user_id=generate_uuid7(),
                actor_membership_id=generate_uuid7(),
            )
        assert exc_info.value.status_code == 409
    mock_bi.for_tenant.return_value.select_for_update.assert_not_called()
    assert any(
        "pg_advisory_xact_lock" in str(c.args[0])
        for c in mock_cursor.execute.call_args_list
    )

    issued_inv = BillingInvoice(
        id=inv_id,
        tenant_id=tid,
        invoice_number="INV-ISSUED",
        total_paise=100000,
        status=InvoiceStatus.ISSUED,
    )
    with (
        patch("apps.billing.services.transaction.atomic", return_value=cm),
        patch("apps.billing.services.connections", {"default": mock_pg_conn}),
        patch("apps.billing.services.BillingInvoice.objects") as mock_bi,
        pytest.raises(ValidationDomainError),
    ):
        mock_bi.for_tenant.return_value.filter.return_value.first.return_value = (
            issued_inv
        )
        submit_payment_proof(
            tenant_id=tid,
            invoice_id=inv_id,
            payment_method=PaymentMethod.BANK_TRANSFER_NEFT,
            amount_paise=50000,
            reference_number="UTR-C08-BAD-AMT",
            paid_on=date(2026, 11, 29),
            actor_user_id=generate_uuid7(),
            actor_membership_id=generate_uuid7(),
        )


@pytest.mark.unit
def test_c09_m05_outbox_managers_route_to_platform_admin_context() -> None:
    """OutboxEvent & OutboxProcessedConsumer route platform queries cleanly (M05)."""
    tid = generate_uuid7()
    with (
        patch("apps.outbox.models.active_tenant_id", return_value=None),
        patch("apps.outbox.models.is_platform_admin_db_context", return_value=True),
    ):
        assert OutboxEvent.objects.get_queryset().db == "platform_admin"
        assert OutboxProcessedConsumer.objects.get_queryset().db == "platform_admin"

        ev = OutboxEvent(
            id=generate_uuid7(),
            tenant_id=tid,
            event_type="billing.invoice.issued",
            aggregate_type="billing_invoice",
            aggregate_id=generate_uuid7(),
            payload={},
            idempotency_key="m05-ev-1",
            processing_status=OutboxProcessingStatus.PENDING,
        )
        with patch("django.db.models.Model.save") as mock_save:
            ev.save()
            assert mock_save.call_args.kwargs["using"] == "platform_admin"

        receipt = OutboxProcessedConsumer(
            id=generate_uuid7(),
            outbox_event=ev,
            tenant_id=tid,
            consumer_name="notif_v1",
        )
        with patch("django.db.models.Model.save") as mock_save:
            receipt.save()
            assert mock_save.call_args.kwargs["using"] == "platform_admin"

    with (
        patch("apps.outbox.models.active_tenant_id", return_value=tid),
        patch("apps.outbox.models.is_platform_admin_db_context", return_value=True),
    ):
        assert OutboxEvent.objects.get_queryset().db == "default"
        assert OutboxProcessedConsumer.objects.get_queryset().db == "default"


@pytest.mark.unit
def test_h06_invitation_links_and_on_commit_contact_email_dispatch() -> None:
    """Invite events link to /accept-invite and delay emails until tx commit (H06)."""
    ev_onb = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=generate_uuid7(),
        event_type="platform.tenant.onboarded",
        aggregate_type="tenant",
        aggregate_id=generate_uuid7(),
        payload={"data": {"slug": "iitm"}},
        idempotency_key="onb:1",
    )
    ev_inv = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=generate_uuid7(),
        event_type="organization.invitation.sent",
        aggregate_type="invitation",
        aggregate_id=generate_uuid7(),
        payload={"data": {"recipient_email": "dean@iitm.ac.in"}},
        idempotency_key="inv:1",
    )
    assert _format_event_copy(ev_onb)[2] == "/accept-invite"
    assert _format_event_copy(ev_inv)[2] == "/accept-invite"

    scheduled_cbs: list[object] = []
    conns = {
        "platform_admin": SimpleNamespace(in_atomic_block=True),
        "default": SimpleNamespace(in_atomic_block=False),
    }
    with (
        patch("apps.notifications.services.active_tenant_id", return_value=None),
        patch("apps.notifications.services.connections", conns),
        patch(
            "apps.notifications.services.transaction.on_commit",
            side_effect=lambda cb, using="default": scheduled_cbs.append((cb, using)),
        ),
        patch("apps.notifications.services.celery_app.send_task") as mock_send,
    ):
        _enqueue_contact_email("dean@iitm.ac.in", "Welcome", "Body", "/accept-invite")
        mock_send.assert_not_called()
        assert len(scheduled_cbs) == 1
        cb, alias = scheduled_cbs[0]  # type: ignore[misc]
        assert alias == "platform_admin"
        cb()  # type: ignore[operator]
        mock_send.assert_called_once()


@pytest.mark.unit
def test_l05_email_redaction_in_logs_preserves_outbox_email_payloads(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Logs mask emails & SMTP creds while keeping outbox data intact (L05)."""
    assert "[REDACTED]" in redact_text(
        "user alice.rao@iit.edu.in failed", mask_emails=True
    )
    assert "alice.rao@iit.edu.in" not in redact_text(
        "user alice.rao@iit.edu.in failed", mask_emails=True
    )
    assert (
        redact_text("smtps://smtp-user:SuperSecret!@smtp.mail.local:465")
        == "smtps://smtp-user:[REDACTED]@smtp.mail.local:465"
    )

    # Critical invariant: OutboxService / sanitize_audit_payload keeps emails
    outbox_data = sanitize_audit_payload(
        {"owner_email": "dean@iit.edu.in", "slug": "iit"}
    )
    assert outbox_data["owner_email"] == "dean@iit.edu.in"

    redaction_filter = SensitiveDataRedactionFilter()
    formatter = StructuredJSONFormatter()
    rec = logging.LogRecord(
        "labops.notifications",
        logging.WARNING,
        __file__,
        42,
        "SMTP fail for %s",
        ("dean@iit.edu.in",),
        None,
    )
    rec.extra_data = {"recipient": "finance@iit.edu.in"}  # type: ignore[attr-defined]
    redaction_filter.filter(rec)
    rendered = formatter.format(rec)
    assert "dean@iit.edu.in" not in rendered
    assert "finance@iit.edu.in" not in rendered

    with (
        override_settings(
            EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
            EMAIL_HOST="smtp.mail.local",
        ),
        patch.object(send_contact_email, "max_retries", 0),
        patch(
            "apps.notifications.tasks.send_mail",
            side_effect=RuntimeError("550 failed for owner@secret.edu.in"),
        ),
        caplog.at_level(logging.WARNING, logger="labops.notifications"),
    ):
        assert (
            send_contact_email.run(
                "owner@secret.edu.in",
                "Subject",
                "Body",
                "/accept-invite",
            )
            == "FAILED"
        )
    assert "owner@secret.edu.in" not in caplog.text
    _ = (send_notification_email, sys)


@pytest.mark.unit
def test_m07_l01_platform_document_download_view_and_openapi_contracts() -> None:
    """Platform billing download endpoint RBAC/scope + OpenAPI /auth/me/ & filters."""
    schema_path = Path(__file__).resolve().parents[1] / "schema" / "openapi-v1.yaml"
    spec = yaml.safe_load(schema_path.read_text(encoding="utf-8"))

    # L01: /api/v1/auth/me/ GET & PATCH advertise AuthContextResponse schema
    auth_me_get = spec["paths"]["/api/v1/auth/me/"]["get"]["responses"]["200"]
    auth_me_patch = spec["paths"]["/api/v1/auth/me/"]["patch"]["responses"]["200"]
    assert (
        auth_me_get["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/AuthContextResponse"
    )
    assert (
        auth_me_patch["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/AuthContextResponse"
    )
    ctx_props = spec["components"]["schemas"]["AuthContextResponse"]["properties"]
    expected_keys = {
        "user",
        "active_tenant",
        "membership",
        "subscription",
        "roles",
        "permissions",
        "platform_permissions",
        "requires_mfa",
        "mfa_verified",
        "session_id",
        "workspaces",
    }
    assert expected_keys <= set(ctx_props.keys())

    # build_auth_context_payload runtime keys stay aligned with OpenAPI contract
    user_stub = SimpleNamespace(
        id=generate_uuid7(),
        email="ops@labops.internal",
        full_name="Ops",
        phone="",
        is_platform_admin=False,
        mfa_enabled=False,
        status="ACTIVE",
    )
    with patch(
        "apps.permissions.auth_services.lookup_user_memberships", return_value=[]
    ):
        runtime_payload = build_auth_context_payload(
            user=user_stub, session=None, membership=None, tenant_id=None
        )
    assert expected_keys == set(runtime_payload.keys())

    # M07: /api/v1/organization/audit-logs/ lists action & resource_type params
    audit_params = {
        p["name"]
        for p in spec["paths"]["/api/v1/organization/audit-logs/"]["get"]["parameters"]
    }
    assert {"action", "resource_type"} <= audit_params

    # M07: /api/v1/platform/tenants/{tenant_id}/documents/{file_id}/download-url/
    dl_path = "/api/v1/platform/tenants/{tenant_id}/documents/{file_id}/download-url/"
    assert dl_path in spec["paths"]

    tid = generate_uuid7()
    fid = generate_uuid7()
    cm = nullcontext()
    plat_user = SimpleNamespace(
        id=generate_uuid7(),
        is_authenticated=True,
        is_platform_admin=True,
        status=UserStatus.ACTIVE,
        mfa_enabled=True,
    )

    # Unlinked document rejected BEFORE touching create_download_url
    req = APIRequestFactory().get(
        f"/api/v1/platform/tenants/{tid}/documents/{fid}/download-url/"
    )
    bind_verified_request_context(
        req, tenant_id=None, user=plat_user, mfa_verified=True
    )
    force_authenticate(req, user=plat_user)
    with (
        patch(
            "apps.permissions.evaluator.evaluate_platform_rbac",
            return_value=frozenset({"platform.billing.verify"}),
        ),
        patch("apps.platform_admin.views.platform_admin_db_context", return_value=cm),
        patch("apps.platform_admin.views.Tenant.objects") as mock_tm,
        patch("apps.platform_admin.views.BillingInvoice.objects") as mock_bi,
        patch("apps.platform_admin.views.PaymentTransaction.objects") as mock_pt,
        patch("apps.platform_admin.views.create_download_url") as mock_dl,
    ):
        mock_tm.filter.return_value.exists.return_value = True
        mock_bi.for_tenant.return_value.filter.return_value.exists.return_value = False
        mock_pt.for_tenant.return_value.filter.return_value.exists.return_value = False
        resp_forbidden = PlatformTenantDocumentDownloadUrlView.as_view()(
            req, tenant_id=tid, file_id=fid
        )
    assert resp_forbidden.status_code == 403
    mock_dl.assert_not_called()

    # Non-BILLING module fails closed inside create_download_url()
    labops_rec = FileRecord(
        id=fid,
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="lab.pdf",
        s3_key=f"tenants/{tid}/labops/lab.pdf",
        mime_type="application/pdf",
        size_bytes=50,
        upload_status=FileUploadStatus.AVAILABLE,
        scan_status=FileScanStatus.CLEAN,
    )
    with (
        patch("apps.documents.services.active_tenant_id", return_value=tid),
        patch("apps.documents.services.FileRecord.objects") as mock_fm,
        pytest.raises(PermissionDeniedDomainError),
    ):
        mock_fm.filter.return_value.first.return_value = labops_rec
        create_download_url(
            tenant_id=tid,
            file_record_id=fid,
            caller_permissions=frozenset(),
            skip_permission_check=True,
            required_module=DocumentModule.BILLING,
        )

    # Linked billing invoice PDF succeeds cleanly (200) and logs platform audit event
    bill_rec = FileRecord(
        id=fid,
        tenant_id=tid,
        module=DocumentModule.BILLING,
        original_filename="INV-001.pdf",
        s3_key=f"tenants/{tid}/billing/invoices/INV-001.pdf",
        mime_type="application/pdf",
        size_bytes=512,
        upload_status=FileUploadStatus.AVAILABLE,
        scan_status=FileScanStatus.CLEAN,
    )
    dl_res = SimpleNamespace(
        file_record=bill_rec,
        download_url="https://s3.example.test/signed-inv.pdf",
        expires_in=120,
    )
    req_ok = APIRequestFactory().get(
        f"/api/v1/platform/tenants/{tid}/documents/{fid}/download-url/"
    )
    bind_verified_request_context(
        req_ok, tenant_id=None, user=plat_user, mfa_verified=True
    )
    force_authenticate(req_ok, user=plat_user)
    with (
        patch(
            "apps.permissions.evaluator.evaluate_platform_rbac",
            return_value=frozenset({"platform.billing.verify"}),
        ),
        patch("apps.platform_admin.views.platform_admin_db_context", return_value=cm),
        patch("apps.platform_admin.views.tenant_context", return_value=cm),
        patch("apps.platform_admin.views.Tenant.objects") as mock_tm,
        patch("apps.platform_admin.views.BillingInvoice.objects") as mock_bi,
        patch("apps.platform_admin.views.create_download_url", return_value=dl_res),
        patch("apps.platform_admin.views.AuditService.log_platform_event") as mock_aud,
    ):
        mock_tm.filter.return_value.exists.return_value = True
        mock_bi.for_tenant.return_value.filter.return_value.exists.return_value = True
        resp_ok = PlatformTenantDocumentDownloadUrlView.as_view()(
            req_ok, tenant_id=tid, file_id=fid
        )
    assert resp_ok.status_code == 200
    assert resp_ok.data["download_url"] == "https://s3.example.test/signed-inv.pdf"
    mock_aud.assert_called_once()
    _ = TenantContextMissingError


@pytest.mark.unit
def test_adversarial_edge_cases_from_post_remediation_audit() -> None:
    """Verify URL email-user scrubbing, 400 view, bulk_create & fallbacks."""
    # 1. Email-style username URL password scrubbing (L05) + benign port URL safety
    raw_smtp_err = "connect smtps://mailer@uni.edu:Pass123!@smtp.sendgrid.net:465 fail"
    scrubbed_no_email_mask = redact_text(raw_smtp_err)
    assert "Pass123!" not in scrubbed_no_email_mask
    assert "smtps://mailer@uni.edu:[REDACTED]@smtp.sendgrid.net:465" in (
        scrubbed_no_email_mask
    )
    scrubbed_masked = redact_text(raw_smtp_err, mask_emails=True)
    assert "Pass123!" not in scrubbed_masked
    assert "mailer@uni.edu" not in scrubbed_masked
    benign_url = "https://example.com:8443/path?a=b@c"
    assert redact_text(benign_url) == benign_url

    # 2. Payment proof wrong amount HTTP 400 (C08 / test_phase3_billing_postgres parity)
    tid = generate_uuid7()
    inv_id = generate_uuid7()
    cm = nullcontext()
    actor = SimpleNamespace(
        id=generate_uuid7(),
        is_authenticated=True,
        status=UserStatus.ACTIVE,
        mfa_enabled=True,
    )
    membership = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        status="ACTIVE",
        scope_level="TENANT",
        primary_campus_id=None,
        primary_department_id=None,
        scoped_campus_ids=[],
        scoped_department_ids=[],
    )
    bad_req = APIRequestFactory().post(
        f"/api/v1/billing/invoices/{inv_id}/payments/",
        {
            "payment_method": PaymentMethod.BANK_TRANSFER_NEFT,
            "amount_paise": 100,
            "reference_number": "UTR-400",
            "paid_on": "2026-11-29",
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY="pay-bad-view-1",
    )
    bind_verified_request_context(
        bad_req, tenant_id=tid, user=actor, membership=membership, mfa_verified=True
    )
    force_authenticate(bad_req, user=actor)
    mock_conn = SimpleNamespace(vendor="sqlite")
    with (
        patch("apps.billing.views.tenant_context", return_value=cm),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=SimpleNamespace(
                permissions=frozenset({"billing.subscription.manage"}),
                requires_mfa=False,
            ),
        ),
        patch("apps.billing.services.active_tenant_id", return_value=tid),
        patch("apps.billing.services.transaction.atomic", return_value=cm),
        patch(
            "apps.billing.services.connections",
            {"default": mock_conn, "platform_admin": mock_conn},
        ),
        patch("apps.billing.services.IdempotencyRecord.objects") as mock_im,
        patch("apps.billing.services.BillingInvoice.objects") as mock_bi,
    ):
        mock_im.filter.return_value.filter.return_value.first.return_value = None
        mock_bi.for_tenant.return_value.filter.return_value.first.return_value = (
            BillingInvoice(
                id=inv_id,
                tenant_id=tid,
                invoice_number="INV-400",
                total_paise=50000,
                status=InvoiceStatus.ISSUED,
            )
        )
        bad_resp = BillingInvoicePaymentSubmitView.as_view()(
            bad_req, invoice_id=str(inv_id)
        )
    assert bad_resp.status_code == 400

    # 3. IntegrityError replay + expired deletion path in execute_idempotent_operation
    expired = SimpleNamespace(
        id=generate_uuid7(),
        request_hash="h",
        response_status=200,
        response_body={},
        expires_at=timezone.now() - timedelta(minutes=5),
    )
    fresh = SimpleNamespace(
        id=generate_uuid7(),
        request_hash="c4b9e1e2b8f74ef2" * 4,
        response_status=201,
        response_body={"replayed": True},
        expires_at=timezone.now() + timedelta(hours=1),
    )
    from apps.billing.services import compute_request_hash

    req_payload = {"x": 42}
    fresh.request_hash = compute_request_hash(req_payload)
    with (
        patch("apps.billing.services.platform_admin_db_context", return_value=cm),
        patch("apps.billing.services.transaction.atomic", return_value=cm),
        patch("apps.billing.services.connections", {"platform_admin": mock_conn}),
        patch("apps.billing.services.IdempotencyRecord.objects") as mock_im,
    ):
        qs_chain = mock_im.filter.return_value.filter.return_value
        qs_chain.first.side_effect = [expired, fresh]
        mock_im.create.side_effect = IntegrityError("race")
        code, replay_body, is_rep = execute_idempotent_operation(
            tenant_id=None,
            endpoint="POST:/api/v1/platform/test/",
            idempotency_key="race-1",
            request_payload=req_payload,
            handler=lambda: (201, {"replayed": False}),
        )
    assert (code, replay_body, is_rep) == (201, {"replayed": True}, True)
    mock_im.filter.return_value.using.assert_called_with("platform_admin")

    # 4. OutboxConsumerReceiptManager.bulk_create routes to platform_admin
    ev = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type="billing.invoice.issued",
        aggregate_type="billing_invoice",
        aggregate_id=generate_uuid7(),
        payload={},
        idempotency_key="bulk:1",
    )
    rec = OutboxProcessedConsumer(
        id=generate_uuid7(),
        outbox_event=ev,
        tenant_id=tid,
        consumer_name="notif_v1",
    )
    with (
        patch("apps.outbox.models.active_tenant_id", return_value=None),
        patch("apps.outbox.models.is_platform_admin_db_context", return_value=True),
        patch("apps.outbox.models.OutboxConsumerReceiptQuerySet") as mock_qs_cls,
    ):
        mock_qs_cls.return_value.bulk_create.return_value = [rec]
        out = OutboxProcessedConsumer.objects.bulk_create([rec])
    assert out == [rec]
    assert mock_qs_cls.call_args.kwargs["using"] == "platform_admin"

    # 5. Export FAILED persistence when store_generated_file throws + Platform 404/proof
    job = DataExport(
        id=generate_uuid7(),
        tenant_id=tid,
        export_type=ExportType.ORG_STRUCTURE_CSV,
        export_format=ExportFormat.CSV,
        requested_by_membership_id=generate_uuid7(),
        status=ExportJobStatus.QUEUED,
    )
    with (
        patch("apps.reports.services.tenant_context", return_value=cm),
        patch("apps.reports.services.DataExport.objects") as mock_exp_mgr,
        patch(
            "apps.reports.services._build_export_payload",
            return_value=("org.csv", "text/csv", b"a,b\n"),
        ),
        patch(
            "apps.reports.services.store_generated_file",
            side_effect=RuntimeError("s3 down"),
        ),
        patch.object(job, "save"),
        pytest.raises(RuntimeError, match="s3 down"),
    ):
        (
            mock_exp_mgr.select_for_update.return_value.filter.return_value.first.return_value
        ) = job
        execute_data_export_job(tenant_id=tid, export_id=job.id)
    assert mock_exp_mgr.filter.return_value.update.call_args.kwargs == {
        "status": ExportJobStatus.FAILED
    }

    fid = generate_uuid7()
    plat_user = SimpleNamespace(
        id=generate_uuid7(),
        is_authenticated=True,
        is_platform_admin=True,
        status=UserStatus.ACTIVE,
        mfa_enabled=True,
    )
    proof_req = APIRequestFactory().get(
        f"/api/v1/platform/tenants/{tid}/documents/{fid}/download-url/"
    )
    bind_verified_request_context(
        proof_req, tenant_id=None, user=plat_user, mfa_verified=True
    )
    force_authenticate(proof_req, user=plat_user)
    bill_rec = FileRecord(
        id=fid,
        tenant_id=tid,
        module=DocumentModule.BILLING,
        original_filename="utr.pdf",
        s3_key=f"tenants/{tid}/billing/utr.pdf",
        mime_type="application/pdf",
        size_bytes=120,
        upload_status=FileUploadStatus.AVAILABLE,
        scan_status=FileScanStatus.CLEAN,
    )
    dl_res = SimpleNamespace(
        file_record=bill_rec,
        download_url="https://s3.example.test/proof.pdf",
        expires_in=120,
    )
    with (
        patch(
            "apps.permissions.evaluator.evaluate_platform_rbac",
            return_value=frozenset({"platform.billing.verify"}),
        ),
        patch("apps.platform_admin.views.platform_admin_db_context", return_value=cm),
        patch("apps.platform_admin.views.tenant_context", return_value=cm),
        patch("apps.platform_admin.views.Tenant.objects") as mock_tm,
        patch("apps.platform_admin.views.BillingInvoice.objects") as mock_bi,
        patch("apps.platform_admin.views.PaymentTransaction.objects") as mock_pt,
        patch("apps.platform_admin.views.create_download_url", return_value=dl_res),
        patch("apps.platform_admin.views.AuditService.log_platform_event"),
    ):
        mock_tm.filter.return_value.exists.return_value = True
        mock_bi.for_tenant.return_value.filter.return_value.exists.return_value = False
        mock_pt.for_tenant.return_value.filter.return_value.exists.return_value = True
        resp_proof = PlatformTenantDocumentDownloadUrlView.as_view()(
            proof_req, tenant_id=tid, file_id=fid
        )
        assert resp_proof.status_code == 200
        mock_tm.filter.return_value.exists.return_value = False
        resp_404 = PlatformTenantDocumentDownloadUrlView.as_view()(
            proof_req, tenant_id=tid, file_id=fid
        )
        assert resp_404.status_code == 404


@pytest.mark.unit
def test_ci_remediation_auth_context_subscription_and_outbox_claim_sql() -> None:
    """Verify Stage-G CI fixes: tenant_context around sub lookup & PL/pgSQL alias."""
    tid = generate_uuid7()

    # 1. build_auth_context_payload invokes resolve_subscription_state inside tc
    inside_tc = {"active": False, "seen_during_resolve": False}

    @contextmanager
    def _track_auth_tc(bound_tid: uuid.UUID):
        del bound_tid
        inside_tc["active"] = True
        try:
            yield
        finally:
            inside_tc["active"] = False

    def _check_sub(*, tenant_id: uuid.UUID):
        del tenant_id
        inside_tc["seen_during_resolve"] = inside_tc["active"]

    user_stub = SimpleNamespace(
        id=generate_uuid7(),
        email="staff@labops.internal",
        full_name="Staff",
        phone="",
        is_platform_admin=False,
        mfa_enabled=False,
        status=UserStatus.ACTIVE,
    )
    mem_stub = SimpleNamespace(
        id=generate_uuid7(),
        scope_level="TENANT",
        primary_campus_id=None,
        primary_department_id=None,
        scoped_campus_ids=[],
        scoped_department_ids=[],
        permission_version=1,
    )
    with (
        patch(
            "apps.permissions.auth_services.lookup_user_memberships", return_value=[]
        ),
        patch(
            "apps.permissions.auth_services.tenant_context", side_effect=_track_auth_tc
        ),
        patch("apps.permissions.auth_services.Tenant.objects") as mock_t,
        patch(
            "apps.permissions.auth_services.evaluate_membership_rbac",
            return_value=SimpleNamespace(roles=(), permissions=(), requires_mfa=False),
        ),
        patch(
            "apps.permissions.auth_services.resolve_subscription_state",
            side_effect=_check_sub,
        ),
    ):
        mock_t.filter.return_value.first.return_value = None
        build_auth_context_payload(
            user=user_stub, session=None, membership=mem_stub, tenant_id=tid
        )
    assert inside_tc["seen_during_resolve"] is True

    # 2. Outbox claim_outbox_batch migration avoids PL/pgSQL variable ambiguity
    outbox_mig = (
        Path(__file__).resolve().parents[1]
        / "apps"
        / "outbox"
        / "migrations"
        / "0002_outbox_constraints_rls_and_claim_fn.py"
    ).read_text(encoding="utf-8")
    assert "#variable_conflict use_column" in outbox_mig
    assert "UPDATE outbox_events AS u" in outbox_mig
    assert "WHERE u.processing_status = 'PROCESSING'" in outbox_mig


@pytest.mark.unit
def test_ci_remediation_notifications_billing_recipients_orm_fields() -> None:
    """Billing recipient resolver uses real ORM fields (no RolePermission.role)."""
    from apps.notifications.services import _resolve_billing_recipient_memberships
    from apps.organizations.models import Membership
    from apps.permissions.models import (
        MembershipPermission,
        MembershipRole,
        Role,
        RolePermission,
    )

    tid = generate_uuid7()
    mid_role = generate_uuid7()
    mid_grant = generate_uuid7()
    mid_denied = generate_uuid7()
    rid = generate_uuid7()

    def _compile_and_return(model_cls, return_rows):
        real_filter = model_cls.objects.filter

        def _checked_filter(*args, **kwargs):
            qs = real_filter(*args, **kwargs)
            _ = str(qs.query)  # Compiles SQL & validates all ORM lookups locally
            mock_qs = MagicMock()
            mock_qs.values_list.return_value = return_rows
            return mock_qs

        return _checked_filter

    def _compile_and_return_seq(model_cls, rows_seq):
        real_filter = model_cls.objects.filter
        it = iter(rows_seq)

        def _checked_filter(*args, **kwargs):
            qs = real_filter(*args, **kwargs)
            _ = str(qs.query)  # Compiles SQL & validates all ORM lookups locally
            mock_qs = MagicMock()
            mock_qs.values_list.return_value = next(it)
            return mock_qs

        return _checked_filter

    with (
        patch("apps.core.models.active_tenant_id", return_value=tid),
        patch.object(
            Membership.objects,
            "filter",
            side_effect=_compile_and_return(
                Membership, [mid_role, mid_grant, mid_denied]
            ),
        ),
        patch.object(
            Role.objects,
            "filter",
            side_effect=_compile_and_return(Role, [rid]),
        ),
        patch.object(
            RolePermission.objects,
            "filter",
            side_effect=_compile_and_return(RolePermission, [rid]),
        ),
        patch.object(
            MembershipRole.objects,
            "filter",
            side_effect=_compile_and_return(MembershipRole, [mid_role, mid_denied]),
        ),
        patch.object(
            MembershipPermission.objects,
            "filter",
            side_effect=_compile_and_return_seq(
                MembershipPermission, [[mid_grant], [mid_denied]]
            ),
        ),
    ):
        resolved = _resolve_billing_recipient_memberships(tid)
    assert set(resolved) == {mid_role, mid_grant}
    assert mid_denied not in resolved
