"""Offline unit, PDF, GST, idempotency, verification & support tests for M3.4."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.billing.models import (
    BillingInvoice,
    IdempotencyRecord,
    InvoiceStatus,
    PaymentMethod,
    PaymentTransaction,
    PaymentVerificationStatus,
    SupportTicket,
    SupportTicketPriority,
    SupportTicketStatus,
    WebhookEvent,
)
from apps.billing.pdf import build_invoice_pdf_bytes
from apps.billing.services import (
    SupportTicketService,
    _calculate_gst_components,
    execute_idempotent_operation,
    issue_tenant_invoice,
    submit_payment_proof,
    verify_payment_transaction,
)
from apps.billing.views import (
    BillingInvoiceListView,
    BillingInvoicePaymentSubmitView,
    BillingSubscriptionView,
    BillingSupportTicketListCreateView,
)
from apps.core.exceptions import (
    IdempotencyKeyMismatchError,
    LabOpsAPIError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.tenancy import TenantContextMissingError
from apps.documents.validators import verify_magic_bytes
from apps.platform_admin.views import (
    PlatformPaymentVerifyView,
    PlatformSupportTicketView,
    PlatformTenantInvoiceListCreateView,
    resolve_support_triage_permission_code,
)
from apps.subscriptions.models import (
    BillingInterval,
    RenewalStatus,
    Subscription,
    SubscriptionPlan,
    SubscriptionStatus,
)


def _sample_sub(tid: uuid.UUID) -> Subscription:
    plan = SubscriptionPlan(
        id=generate_uuid7(),
        code="GROWTH",
        name="Growth Tier",
        billing_interval=BillingInterval.ANNUAL,
        includes_all_modules=True,
    )
    return Subscription(
        id=generate_uuid7(),
        tenant_id=tid,
        plan=plan,
        status=SubscriptionStatus.GRACE_PERIOD,
        starts_at=timezone.now() - timedelta(days=366),
        expires_at=timezone.now() - timedelta(days=1),
        grace_period_days=15,
    )


@pytest.mark.unit
def test_billing_models_immutability_and_pdf_generation() -> None:
    """Verify billing fail-closed guards, PDF signature & GOV-006/007 math."""
    tid = generate_uuid7()
    sub = _sample_sub(tid)
    inv = BillingInvoice(
        id=generate_uuid7(),
        tenant_id=tid,
        subscription=sub,
        invoice_number="INV-2026-000001",
        sac_code="",
        tax_inclusive=False,
        gst_rate_bps=1800,
        subtotal_paise=10000,
        cgst_paise=900,
        sgst_paise=900,
        igst_paise=0,
        total_paise=11800,
        due_date=date(2026, 12, 31),
        status=InvoiceStatus.ISSUED,
    )
    assert "INV-2026-000001" in str(inv)
    with pytest.raises(PermissionError):
        inv.save()
    with pytest.raises(LabOpsAPIError, match="immutable"):
        inv.delete()

    pay = PaymentTransaction(
        id=generate_uuid7(),
        tenant_id=tid,
        invoice=inv,
        payment_method=PaymentMethod.BANK_TRANSFER_NEFT,
        amount_paise=11800,
        reference_number="UTR123456",
        paid_on=date(2026, 11, 29),
    )
    assert "UTR123456" in str(pay)
    with pytest.raises(TenantContextMissingError):
        pay.save()
    with pytest.raises(LabOpsAPIError, match="immutable"):
        pay.delete()

    wh = WebhookEvent(
        id=generate_uuid7(),
        provider="RAZORPAY",
        external_event_id="evt_1",
        event_type="payment.captured",
    )
    assert "RAZORPAY:evt_1" in str(wh)
    with pytest.raises(PermissionError):
        wh.save()

    tkt = SupportTicket(
        id=generate_uuid7(),
        tenant_id=tid,
        submitted_by_membership_id=generate_uuid7(),
        subject="Need GST Help",
        description="Please add SAC once finalized",
    )
    assert "[NORMAL] Need GST Help" in str(tkt)
    with pytest.raises(TenantContextMissingError):
        tkt.save()

    idem = IdempotencyRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        endpoint="POST:/x",
        idempotency_key="k1",
        request_hash="abc",
        response_status=201,
        response_body={},
        expires_at=timezone.now() + timedelta(hours=24),
    )
    assert str(idem) == "POST:/x:k1"
    with pytest.raises(TenantContextMissingError):
        idem.save()

    # Pure Python stdlib PDF passes magic byte validator cleanly
    pdf_bytes = build_invoice_pdf_bytes(
        invoice_number="INV-2026-000001",
        institution_name="IIT Test",
        institution_legal_name="IIT Trust (Tax-Exempt)",
        institution_gstin="27AAACI1234F1Z5",
        plan_name="Growth Tier",
        sac_code="",
        tax_inclusive=False,
        gst_rate_bps=1800,
        subtotal_paise=100000,
        cgst_paise=9000,
        sgst_paise=9000,
        igst_paise=0,
        total_paise=118000,
        due_date=date(2026, 12, 31),
        status=InvoiceStatus.ISSUED,
    )
    assert verify_magic_bytes(".pdf", pdf_bytes[:1024])[0] is True
    assert b"PENDING CA REVIEW" in pdf_bytes
    assert b"INV-2026-000001" in pdf_bytes

    # GST calculation: intra-state vs inter-state vs tax_inclusive rejection
    assert _calculate_gst_components(
        subtotal_paise=10000,
        tax_inclusive=False,
        gst_rate_bps=1800,
        is_interstate=False,
    ) == (10000, 900, 900, 0, 11800)
    assert _calculate_gst_components(
        subtotal_paise=10000, tax_inclusive=False, gst_rate_bps=1800, is_interstate=True
    ) == (10000, 0, 0, 1800, 11800)
    assert _calculate_gst_components(
        subtotal_paise=50000, tax_inclusive=False, gst_rate_bps=0, is_interstate=False
    ) == (50000, 0, 0, 0, 50000)
    with pytest.raises(ValidationDomainError, match="GOV-006"):
        _calculate_gst_components(
            subtotal_paise=100, tax_inclusive=True, gst_rate_bps=0, is_interstate=False
        )


@pytest.mark.unit
def test_idempotency_replay_and_422_payload_mismatch() -> None:
    """Verify 24h Idempotency-Key enforces replay and 422 payload mismatch."""
    tid = generate_uuid7()
    calls = 0

    def _op() -> tuple[int, dict[str, object]]:
        nonlocal calls
        calls += 1
        return 201, {"created": calls}

    for bad_key in ("", "   ", "bad key", "bad\nkey", "bad\x7fkey", "k" * 161):
        with pytest.raises(ValidationDomainError, match="Idempotency-Key"):
            execute_idempotent_operation(
                tenant_id=tid,
                endpoint="POST:/x",
                idempotency_key=bad_key,
                request_payload={"a": 1},
                handler=_op,
            )

    store: dict[str, IdempotencyRecord] = {}

    def _create(**kw: object) -> IdempotencyRecord:
        rec = IdempotencyRecord(**kw)
        store[str(kw["idempotency_key"])] = rec
        return rec

    def _filter(**kw: object) -> MagicMock:
        rec = store.get(str(kw.get("idempotency_key")))
        m = MagicMock()
        m.filter.return_value = MagicMock(first=MagicMock(return_value=rec))
        m.first.return_value = rec
        return m

    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)

    with (
        patch("apps.billing.services.active_tenant_id", return_value=tid),
        patch("apps.billing.services.transaction.atomic", return_value=tc_cm),
        patch(
            "apps.billing.services.connections", {"default": MagicMock(vendor="sqlite")}
        ),
        patch("apps.billing.services.IdempotencyRecord.objects") as mock_im,
    ):
        mock_im.filter.side_effect = _filter
        mock_im.create.side_effect = _create

        s1, b1, r1 = execute_idempotent_operation(
            tenant_id=tid,
            endpoint="POST:/x",
            idempotency_key="idem-1",
            request_payload={"amount": 100},
            handler=_op,
        )
        assert (s1, b1, r1, calls) == (201, {"created": 1}, False, 1)

        # Identical replay skips handler cleanly
        s2, b2, r2 = execute_idempotent_operation(
            tenant_id=tid,
            endpoint="POST:/x",
            idempotency_key="idem-1",
            request_payload={"amount": 100},
            handler=_op,
        )
        assert (s2, b2, r2, calls) == (201, {"created": 1}, True, 1)

        # Different payload raises 422 IDEMPOTENCY_KEY_MISMATCH
        with pytest.raises(IdempotencyKeyMismatchError):
            execute_idempotent_operation(
                tenant_id=tid,
                endpoint="POST:/x",
                idempotency_key="idem-1",
                request_payload={"amount": 200},
                handler=_op,
            )


@pytest.mark.unit
def test_invoice_payment_verify_and_support_services() -> None:
    """Verify invoice issuance, UTR submission, atomic activation & support."""
    tid = generate_uuid7()
    admin_id = generate_uuid7()
    member_id = generate_uuid7()
    sub = _sample_sub(tid)
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)

    tenant = SimpleNamespace(
        id=tid, name="IIT Billing", legal_name="IIT Trust", gstin="27TEST"
    )
    inv = BillingInvoice(
        id=generate_uuid7(),
        tenant_id=tid,
        subscription=sub,
        invoice_number="INV-2026-000001",
        subtotal_paise=50000,
        cgst_paise=0,
        sgst_paise=0,
        igst_paise=0,
        total_paise=50000,
        due_date=date(2026, 12, 31),
        status=InvoiceStatus.ISSUED,
    )

    with (
        patch("apps.billing.services.platform_admin_db_context", return_value=tc_cm),
        patch("apps.billing.services.transaction.atomic", return_value=tc_cm),
        patch("apps.billing.services.assert_platform_permission"),
        patch(
            "apps.billing.services._next_invoice_number", return_value="INV-2026-000001"
        ),
        patch("apps.billing.services.Tenant.objects") as mock_tm,
        patch("apps.billing.services.Subscription.objects") as mock_sm,
        patch("apps.billing.services.BillingInvoice.objects") as mock_bm,
        patch("apps.billing.services.AuditService.log_platform_event"),
        patch("apps.billing.services.OutboxService.publish") as mock_outbox,
        patch("apps.billing.services.get_object_storage_config") as mock_cfg,
        patch.object(sub, "save"),
    ):
        mock_tm.filter.return_value.first.return_value = tenant
        sf_sub = mock_sm.for_tenant.return_value.select_for_update.return_value
        sf_sub.select_related.return_value.filter.return_value.first.return_value = sub
        mock_bm.create.return_value = inv
        mock_cfg.return_value.is_configured = False

        res = issue_tenant_invoice(
            actor_user_id=admin_id,
            tenant_id=tid,
            subscription_id=sub.id,
            subtotal_paise=50000,
            due_date=date(2026, 12, 31),
            reason="annual invoice issue",
        )
        assert res.invoice.invoice_number == "INV-2026-000001"
        assert sub.renewal_status == RenewalStatus.INVOICE_ISSUED
        mock_outbox.assert_called_once()

    # Tenant payment proof submission
    pay = PaymentTransaction(
        id=generate_uuid7(),
        tenant_id=tid,
        invoice=inv,
        payment_method=PaymentMethod.BANK_TRANSFER_NEFT,
        amount_paise=50000,
        reference_number="UTR998877",
        paid_on=date(2026, 11, 29),
        verification_status=PaymentVerificationStatus.PENDING_VERIFICATION,
    )
    with pytest.raises(ValidationDomainError, match="not enabled"):
        submit_payment_proof(
            tenant_id=tid,
            invoice_id=inv.id,
            payment_method=PaymentMethod.RAZORPAY,
            amount_paise=50000,
            reference_number="X",
            paid_on=date(2026, 11, 29),
            actor_user_id=generate_uuid7(),
            actor_membership_id=member_id,
        )

    with (
        patch("apps.billing.services.transaction.atomic", return_value=tc_cm),
        patch(
            "apps.billing.services.connections",
            {"default": MagicMock(vendor="sqlite")},
        ),
        patch("apps.billing.services.BillingInvoice.objects") as mock_bm,
        patch("apps.billing.services.PaymentTransaction.objects") as mock_pm,
        patch("apps.billing.services.AuditService.log_tenant_event"),
    ):
        mock_bm.for_tenant.return_value.filter.return_value.first.return_value = inv
        mock_pm.for_tenant.return_value.filter.return_value.exists.return_value = False
        mock_pm.create.return_value = pay
        submitted = submit_payment_proof(
            tenant_id=tid,
            invoice_id=inv.id,
            payment_method=PaymentMethod.BANK_TRANSFER_NEFT,
            amount_paise=50000,
            reference_number="UTR998877",
            paid_on=date(2026, 11, 29),
            actor_user_id=generate_uuid7(),
            actor_membership_id=member_id,
        )
        assert (
            submitted.verification_status
            == PaymentVerificationStatus.PENDING_VERIFICATION
        )

    # Atomic payment verification activates invoice, subscription, tenant & outbox
    with (
        patch("apps.billing.services.platform_admin_db_context", return_value=tc_cm),
        patch("apps.billing.services.transaction.atomic", return_value=tc_cm),
        patch("apps.billing.services.transaction.on_commit"),
        patch("apps.billing.services.assert_platform_permission"),
        patch("apps.billing.services.PaymentTransaction.objects") as mock_pm,
        patch("apps.billing.services.BillingInvoice.objects") as mock_bm,
        patch("apps.billing.services.Subscription.objects") as mock_sm,
        patch("apps.billing.services.Tenant.objects") as mock_tm,
        patch(
            "apps.billing.services.assert_subscription_has_valid_innovation_entitlement"
        ),
        patch("apps.billing.services.AuditService.log_platform_event"),
        patch("apps.billing.services.OutboxService.publish") as mock_pub,
        patch.object(pay, "save"),
        patch.object(inv, "save"),
        patch.object(sub, "save"),
    ):
        pm_qs = mock_pm.select_for_update.return_value.select_related.return_value
        pm_qs.filter.return_value.first.return_value = pay
        mock_bm.select_for_update.return_value.get.return_value = inv
        (
            mock_tm.select_for_update.return_value.filter.return_value.first.return_value
        ) = SimpleNamespace(id=tid, status="EXPIRED_RESTRICTED")
        mock_sm.select_for_update.return_value.get.return_value = sub

        verified = verify_payment_transaction(
            actor_user_id=admin_id,
            payment_id=pay.id,
            decision="VERIFIED",
            reason="confirmed NEFT settlement",
        )
        assert verified.verification_status == PaymentVerificationStatus.VERIFIED
        assert inv.status == InvoiceStatus.PAID
        assert sub.status == SubscriptionStatus.ACTIVE
        assert sub.renewal_status == RenewalStatus.RENEWED
        mock_tm.filter.return_value.update.assert_called_once()
        assert mock_pub.call_count == 2

    # GOV-015 support gate toggle & SupportTicketService
    with override_settings(LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False):
        assert (
            resolve_support_triage_permission_code() == "platform.subscriptions.manage"
        )
    with override_settings(LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=True):
        assert resolve_support_triage_permission_code() == "platform.support.manage"

    ticket = SupportTicket(
        id=generate_uuid7(),
        tenant_id=tid,
        submitted_by_membership_id=member_id,
        subject="Issue",
        description="Details",
    )
    with (
        patch("apps.billing.services.tenant_context", return_value=tc_cm),
        patch("apps.billing.services.transaction.atomic", return_value=tc_cm),
        patch("apps.billing.services.SupportTicket.objects") as mock_tkm,
        patch("apps.billing.services.AuditService.log_tenant_event"),
    ):
        mock_tkm.create.return_value = ticket
        created_t = SupportTicketService.create_ticket(
            tenant_id=tid,
            submitted_by_membership_id=member_id,
            subject="Issue",
            description="Details",
        )
        assert created_t is ticket

    with (
        patch("apps.billing.services.platform_admin_db_context", return_value=tc_cm),
        patch("apps.billing.services.transaction.atomic", return_value=tc_cm),
        patch("apps.billing.services.assert_platform_permission"),
        patch("apps.billing.services.SupportTicket.objects") as mock_tkm,
        patch("apps.billing.services.AuditService.log_platform_event"),
        patch.object(ticket, "save"),
    ):
        tkm_first = mock_tkm.select_for_update.return_value.filter.return_value.first
        tkm_first.return_value = ticket
        upd_t = SupportTicketService.update_ticket(
            actor_user_id=admin_id,
            ticket_id=ticket.id,
            status=SupportTicketStatus.RESOLVED,
            priority=SupportTicketPriority.HIGH,
            reason="resolved issue",
        )
        assert upd_t.status == SupportTicketStatus.RESOLVED


@pytest.mark.unit
def test_billing_and_platform_views_plus_migration_sql() -> None:
    """Verify tenant/platform billing & support views + migration triggers."""
    from django.urls import resolve

    assert resolve("/api/v1/billing/subscription/").view_name == "billing-subscription"
    assert resolve("/api/v1/platform/support-tickets/").view_name == (
        "platform-support-tickets"
    )

    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    sub = _sample_sub(tid)
    inv = BillingInvoice(
        id=generate_uuid7(),
        tenant_id=tid,
        subscription=sub,
        invoice_number="INV-2026-000099",
        subtotal_paise=50000,
        total_paise=50000,
        due_date=date(2026, 12, 31),
        status=InvoiceStatus.ISSUED,
    )
    inv._prefetched_objects_cache = {"payments": []}
    user = SimpleNamespace(
        id=uid,
        is_authenticated=True,
        is_platform_admin=True,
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
    factory = APIRequestFactory()
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)

    # Tenant BillingSubscriptionView GET
    r_sub_req = factory.get("/api/v1/billing/subscription/")
    bind_verified_request_context(
        r_sub_req, tenant_id=tid, user=user, membership=membership, mfa_verified=True
    )
    force_authenticate(r_sub_req, user=user)
    with (
        patch("apps.billing.views.tenant_context", return_value=tc_cm),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=SimpleNamespace(
                permissions=frozenset({"billing.subscription.view"}),
                requires_mfa=False,
            ),
        ),
        patch(
            "apps.billing.views.get_tenant_subscription_overview",
            return_value=SimpleNamespace(
                subscription=sub, entitlements=[], is_write_restricted=True
            ),
        ),
    ):
        resp_sub = BillingSubscriptionView.as_view()(r_sub_req)
    assert resp_sub.status_code == 200
    assert resp_sub.data["is_write_restricted"] is True

    # Tenant BillingInvoiceListView + BillingInvoicePaymentSubmitView
    with (
        patch("apps.billing.views.tenant_context", return_value=tc_cm),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=SimpleNamespace(
                permissions=frozenset({"billing.subscription.manage"}),
                requires_mfa=False,
            ),
        ),
        patch("apps.billing.views.BillingInvoice.objects") as mock_bm,
    ):
        mock_bm.for_tenant.return_value.prefetch_related.return_value.order_by.return_value = [  # noqa: E501
            inv
        ]
        r_list = factory.get("/api/v1/billing/invoices/")
        bind_verified_request_context(
            r_list, tenant_id=tid, user=user, membership=membership, mfa_verified=True
        )
        force_authenticate(r_list, user=user)
        resp_list = BillingInvoiceListView.as_view()(r_list)
        assert resp_list.status_code == 200

        with patch(
            "apps.billing.views.execute_idempotent_operation",
            return_value=(201, {"id": str(generate_uuid7())}, True),
        ):
            r_pay = factory.post(
                f"/api/v1/billing/invoices/{inv.id}/payments/",
                {
                    "payment_method": PaymentMethod.BANK_TRANSFER_NEFT,
                    "amount_paise": 50000,
                    "reference_number": "UTR-77",
                    "paid_on": "2026-11-29",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="idem-pay-1",
            )
            bind_verified_request_context(
                r_pay,
                tenant_id=tid,
                user=user,
                membership=membership,
                mfa_verified=True,
            )
            force_authenticate(r_pay, user=user)
            resp_pay = BillingInvoicePaymentSubmitView.as_view()(
                r_pay, invoice_id=str(inv.id)
            )
            assert resp_pay.status_code == 201
            assert resp_pay["X-Idempotent-Replay"] == "true"

    # Platform invoice, verify & support views
    with (
        patch(
            "apps.permissions.evaluator.PlatformAdminMFARequired.has_permission",
            return_value=True,
        ),
        patch(
            "apps.permissions.evaluator.evaluate_platform_rbac",
            return_value=frozenset(
                {
                    "platform.billing.verify",
                    "platform.subscriptions.manage",
                    "platform.support.manage",
                }
            ),
        ),
        patch(
            "apps.platform_admin.views.execute_idempotent_operation",
            return_value=(201, {"invoice_number": "INV-2026-000099"}, False),
        ),
    ):
        r_pinv = factory.post(
            f"/api/v1/platform/tenants/{tid}/invoices/",
            {
                "subscription_id": str(sub.id),
                "subtotal_paise": 50000,
                "due_date": "2026-12-31",
                "reason": "issue annual invoice",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="inv-k-1",
        )
        bind_verified_request_context(
            r_pinv, tenant_id=None, user=user, mfa_verified=True
        )
        force_authenticate(r_pinv, user=user)
        assert (
            PlatformTenantInvoiceListCreateView.as_view()(
                r_pinv, tenant_id=tid
            ).status_code
            == 201
        )

    with (
        patch(
            "apps.permissions.evaluator.PlatformAdminMFARequired.has_permission",
            return_value=True,
        ),
        patch(
            "apps.permissions.evaluator.evaluate_platform_rbac",
            return_value=frozenset({"platform.billing.verify"}),
        ),
        patch(
            "apps.platform_admin.views.execute_idempotent_operation",
            return_value=(200, {"verification_status": "VERIFIED"}, False),
        ),
    ):
        r_ver = factory.post(
            f"/api/v1/platform/payments/{generate_uuid7()}/verify/",
            {"decision": "VERIFIED", "reason": "cleared"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ver-k-1",
        )
        bind_verified_request_context(
            r_ver, tenant_id=None, user=user, mfa_verified=True
        )
        force_authenticate(r_ver, user=user)
        assert (
            PlatformPaymentVerifyView.as_view()(
                r_ver, payment_id=generate_uuid7()
            ).status_code
            == 200
        )

    with (
        patch(
            "apps.permissions.evaluator.PlatformAdminMFARequired.has_permission",
            return_value=True,
        ),
        patch(
            "apps.permissions.evaluator.evaluate_platform_rbac",
            return_value=frozenset(
                {"platform.subscriptions.manage", "platform.support.manage"}
            ),
        ),
        patch(
            "apps.platform_admin.views.platform_admin_db_context", return_value=tc_cm
        ),
        patch("apps.platform_admin.views.SupportTicket.objects") as mock_st,
    ):
        mock_st.all.return_value.order_by.return_value = []
        r_sup = factory.get("/api/v1/platform/support-tickets/")
        bind_verified_request_context(
            r_sup, tenant_id=None, user=user, mfa_verified=True
        )
        force_authenticate(r_sup, user=user)
        resp_sup = PlatformSupportTicketView.as_view()(r_sup)
        assert resp_sup.status_code == 200
        assert resp_sup["X-LabOps-Support-Gate"] == "platform.subscriptions.manage"

    # Verify M3.4 SQL triggers, constraints & FORCE RLS
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "apps"
        / "billing"
        / "migrations"
        / "0002_billing_constraints_rls_and_triggers.py"
    )
    src = mig_path.read_text(encoding="utf-8")
    assert "guard_billing_invoice_immutability" in src
    assert "trg_billing_invoice_immutable" in src
    assert "verification_status = 'PENDING_VERIFICATION'" in src
    assert "REVOKE INSERT, UPDATE, DELETE ON billing_invoices FROM labops_app;" in src
    assert "REVOKE UPDATE, DELETE ON payment_transactions FROM labops_app;" in src


@pytest.mark.unit
def test_billing_invoice_pdf_rejection_and_support_service() -> None:
    """Exercise invoice PDF attachment, REJECTED verification, & support CRUD."""
    from apps.billing.services import (
        SupportTicketService,
        issue_tenant_invoice,
        verify_payment_transaction,
    )

    tid = generate_uuid7()
    uid = generate_uuid7()
    sub = _sample_sub(tid)
    sub.renewal_status = RenewalStatus.UPCOMING
    sub.save = MagicMock()  # type: ignore[method-assign]
    inv_id = generate_uuid7()
    inv_stub = BillingInvoice(
        id=inv_id,
        tenant_id=tid,
        subscription=sub,
        invoice_number="INV-2026-000011",
        tax_inclusive=False,
        gst_rate_bps=1800,
        subtotal_paise=10000,
        cgst_paise=900,
        sgst_paise=900,
        igst_paise=0,
        total_paise=11800,
        due_date=date(2026, 12, 31),
        status=InvoiceStatus.ISSUED,
    )
    inv_stub.save = MagicMock()  # type: ignore[method-assign]
    tenant_stub = SimpleNamespace(
        id=tid, name="NIT Trichy", legal_name="NITT", gstin=""
    )

    tx_cm = MagicMock()
    tx_cm.__enter__ = MagicMock(return_value=None)
    tx_cm.__exit__ = MagicMock(return_value=False)

    with (
        patch("apps.billing.services.platform_admin_db_context", return_value=tx_cm),
        patch("apps.billing.services.transaction.atomic", return_value=tx_cm),
        patch("apps.billing.services.assert_platform_permission"),
        patch("apps.billing.services.Tenant.objects") as mock_tm,
        patch("apps.billing.services.Subscription.objects") as mock_sm,
        patch(
            "apps.billing.services._next_invoice_number", return_value="INV-2026-000011"
        ),
        patch("apps.billing.services.BillingInvoice.objects") as mock_im,
        patch("apps.billing.services.AuditService.log_platform_event"),
        patch("apps.billing.services.OutboxService.publish"),
        patch(
            "apps.billing.services.get_object_storage_config",
            return_value=SimpleNamespace(is_configured=True),
        ),
        patch(
            "apps.billing.services.store_generated_file",
            return_value=SimpleNamespace(id=generate_uuid7(), s3_key="k/inv.pdf"),
        ),
    ):
        mock_tm.filter.return_value.first.return_value = tenant_stub
        mock_sm.for_tenant.return_value.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = (  # noqa: E501
            sub
        )
        mock_im.create.return_value = inv_stub
        res = issue_tenant_invoice(
            actor_user_id=uid,
            tenant_id=tid,
            subscription_id=sub.id,
            subtotal_paise=10000,
            gst_rate_bps=1800,
            due_date=date(2026, 12, 31),
            reason="Annual renewal invoice",
        )
        assert res.invoice.invoice_number == "INV-2026-000011"
        assert res.pdf_file_id is not None

    # Rejected payment leaves subscription untouched and publishes rejected event
    pay = PaymentTransaction(
        id=generate_uuid7(),
        tenant_id=tid,
        invoice_id=inv_id,
        payment_method=PaymentMethod.BANK_TRANSFER_NEFT,
        amount_paise=11800,
        reference_number="UTR-BAD",
        paid_on=date(2026, 11, 29),
        verification_status=PaymentVerificationStatus.PENDING_VERIFICATION,
    )
    pay.save = MagicMock()  # type: ignore[method-assign]
    with (
        patch("apps.billing.services.platform_admin_db_context", return_value=tx_cm),
        patch("apps.billing.services.transaction.atomic", return_value=tx_cm),
        patch("apps.billing.services.assert_platform_permission"),
        patch("apps.billing.services.PaymentTransaction.objects") as mock_pm,
        patch("apps.billing.services.AuditService.log_platform_event"),
        patch("apps.billing.services.OutboxService.publish") as mock_out,
    ):
        mock_pm.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = (  # noqa: E501
            pay
        )
        verified = verify_payment_transaction(
            actor_user_id=uid,
            payment_id=pay.id,
            decision=PaymentVerificationStatus.REJECTED,
            reason="UTR not found in bank statement",
            notes="Mismatch",
        )
        assert verified.verification_status == PaymentVerificationStatus.REJECTED
        assert mock_out.call_args.kwargs["event_type"] == "billing.payment.rejected"

    # Support ticket service create + update + error guards
    mid = generate_uuid7()
    ticket = SupportTicket(
        id=generate_uuid7(),
        tenant_id=tid,
        submitted_by_membership_id=mid,
        subject="Lab quota ticket",
        description="Need review",
        status=SupportTicketStatus.OPEN,
        priority=SupportTicketPriority.HIGH,
    )
    ticket.save = MagicMock()  # type: ignore[method-assign]
    with (
        patch("apps.billing.services.tenant_context", return_value=tx_cm),
        patch("apps.billing.services.platform_admin_db_context", return_value=tx_cm),
        patch("apps.billing.services.transaction.atomic", return_value=tx_cm),
        patch("apps.billing.services.assert_platform_permission"),
        patch("apps.billing.services.SupportTicket.objects") as mock_st,
        patch("apps.billing.services.AuditService.log_tenant_event"),
        patch("apps.billing.services.AuditService.log_platform_event"),
    ):
        mock_st.create.return_value = ticket
        created_t = SupportTicketService.create_ticket(
            actor_user_id=uid,
            tenant_id=tid,
            submitted_by_membership_id=mid,
            subject="Lab quota ticket",
            description="Need review",
            priority=SupportTicketPriority.HIGH,
        )
        assert created_t.status == SupportTicketStatus.OPEN
        q_st = mock_st.select_for_update.return_value.filter.return_value
        q_st.first.return_value = ticket
        updated_t = SupportTicketService.update_ticket(
            actor_user_id=uid,
            ticket_id=ticket.id,
            status=SupportTicketStatus.RESOLVED,
            priority=SupportTicketPriority.LOW,
            clear_assignee=True,
            reason="Verified with team",
        )
        assert updated_t.status == SupportTicketStatus.RESOLVED


@pytest.mark.unit
def test_billing_views_invoices_and_support_tickets_scoping() -> None:
    """Cover billing invoice unpaginated fallback & member vs admin ticket scoping."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    factory = APIRequestFactory()
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)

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
        scoped_department_ids=[],
        primary_campus_id=None,
        primary_department_id=None,
    )
    ticket = SupportTicket(
        id=generate_uuid7(),
        tenant_id=tid,
        submitted_by_membership_id=mid,
        subject="Invoice question",
        description="Need GST copy",
        priority=SupportTicketPriority.NORMAL,
        status=SupportTicketStatus.OPEN,
    )

    def _bind(req: object, perms: frozenset[str]) -> object:
        bind_verified_request_context(
            req, tenant_id=tid, user=user, membership=membership, mfa_verified=True
        )
        force_authenticate(req, user=user)
        req.labops_rbac = SimpleNamespace(permissions=perms, requires_mfa=False)  # type: ignore[attr-defined]
        return req

    with (
        patch("apps.billing.views.tenant_context", return_value=tc_cm),
        patch(
            "apps.permissions.evaluator.TenantWorkspaceMemberRequired.has_permission",
            return_value=True,
        ),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=SimpleNamespace(
                permissions=frozenset({"billing.subscription.view"}), requires_mfa=False
            ),
        ),
        patch("apps.billing.views.BillingInvoice.objects") as mock_im,
        patch.object(BillingInvoiceListView, "paginate_queryset", return_value=None),
    ):
        mock_im.for_tenant.return_value.prefetch_related.return_value.order_by.return_value = (  # noqa: E501
            []
        )
        r_inv = _bind(
            factory.get("/api/v1/billing/invoices/"),
            frozenset({"billing.subscription.view"}),
        )
        resp_inv = BillingInvoiceListView.as_view()(r_inv)
        assert resp_inv.status_code == 200 and resp_inv.data == {"results": []}

    # Regular workspace member sees only self-submitted tickets; admin sees all
    with (
        patch("apps.billing.views.tenant_context", return_value=tc_cm),
        patch(
            "apps.permissions.evaluator.TenantWorkspaceMemberRequired.has_permission",
            return_value=True,
        ),
        patch("apps.billing.views.SupportTicket.objects") as mock_st,
        patch.object(
            BillingSupportTicketListCreateView, "paginate_queryset", return_value=None
        ),
    ):
        qs_all = MagicMock()
        qs_own = MagicMock()
        qs_own.__iter__ = MagicMock(return_value=iter([ticket]))
        qs_all.__iter__ = MagicMock(return_value=iter([ticket]))
        qs_all.filter.return_value = qs_own
        mock_st.filter.return_value.order_by.return_value = qs_all

        r_member = _bind(factory.get("/api/v1/billing/support-tickets/"), frozenset())
        resp_member = BillingSupportTicketListCreateView.as_view()(r_member)
        assert resp_member.status_code == 200
        qs_all.filter.assert_called_once_with(submitted_by_membership_id=mid)

        qs_all.filter.reset_mock()
        r_admin = _bind(
            factory.get("/api/v1/billing/support-tickets/"),
            frozenset({"billing.subscription.view"}),
        )
        resp_admin = BillingSupportTicketListCreateView.as_view()(r_admin)
        assert resp_admin.status_code == 200
        qs_all.filter.assert_not_called()

    with (
        patch("apps.billing.views.tenant_context", return_value=tc_cm),
        patch(
            "apps.permissions.evaluator.TenantWorkspaceMemberRequired.has_permission",
            return_value=True,
        ),
        patch(
            "apps.billing.views.SupportTicketService.create_ticket",
            return_value=ticket,
        ) as mock_ct,
    ):
        r_post = _bind(
            factory.post(
                "/api/v1/billing/support-tickets/",
                {"subject": "Help", "description": "Need invoice", "priority": "HIGH"},
                format="json",
            ),
            frozenset(),
        )
        resp_post = BillingSupportTicketListCreateView.as_view()(r_post)
        assert resp_post.status_code == 201
        mock_ct.assert_called_once()
        assert resp_post.data["subject"] == "Invoice question"
