"""Real PG 16 integration, triggers, idempotency & AC-SUB-02 tests for M3.4."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

import pytest
from django.db import DatabaseError, connections, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.billing.models import (
    BillingInvoice,
    InvoiceStatus,
    PaymentMethod,
    PaymentTransaction,
    PaymentVerificationStatus,
    SupportTicket,
    SupportTicketStatus,
)
from apps.billing.services import SupportTicketService
from apps.core.models import generate_uuid7
from apps.core.storage import ObjectStorageConfig
from apps.core.tenancy import tenant_context
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.organizations.auth import ACCESS_COOKIE_NAME
from apps.organizations.models import (
    Campus,
    InstitutionType,
    Membership,
    MembershipStatus,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.outbox.models import OutboxEvent
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.models import MembershipRole
from apps.permissions.role_services import seed_tenant_default_roles
from apps.subscriptions.models import Subscription, SubscriptionStatus
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)


@pytest.mark.postgres_rls
class TestPhase3BillingPostgresIntegration(TransactionTestCase):
    """Verify invoice immutability triggers, idempotency, UTR activation & RLS."""

    databases = ("default", "platform_admin")

    def _fixture_teardown(self) -> None:
        assert_disposable_postgres_test_environment(check_live_db_name=True)
        user_ids = getattr(self, "_cleanup_users", [])
        tenant_ids = getattr(self, "_cleanup_tenants", [])
        if tenant_ids:
            with platform_admin_db_context():
                Tenant.objects.filter(id__in=tenant_ids).update(
                    status=TenantStatus.TERMINATED
                )
        if user_ids:
            with platform_admin_db_context():
                UserSession.objects.filter(user_id__in=user_ids).delete()
        for conn in connections.all():
            conn.close()

    def test_billing_immutability_idempotency_rls_and_activation_flow(self) -> None:
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            connections, expected_test_db_name=expected_db
        )
        self._cleanup_tenants: list[uuid.UUID] = []
        self._cleanup_users: list[uuid.UUID] = []

        tag = generate_uuid7().hex[-12:]
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            admin_user = User.objects.create_platform_admin(
                f"bill-admin-{tag}@labops.internal",
                "BillAdminPass!2026",
                full_name="Billing Admin",
                platform_permissions=[
                    "platform.tenants.manage",
                    "platform.subscriptions.manage",
                    "platform.billing.verify",
                ],
            )
            admin_user.mfa_enabled = True
            admin_user.save(update_fields=["mfa_enabled"])
            admin_tokens = _create_session_for_user(
                user=admin_user,
                tenant_id=None,
                membership=None,
                mfa_verified_at=timezone.now(),
                ip_address="127.0.0.1",
                user_agent="pytest-pg16",
            )
        self._cleanup_users.append(admin_user.id)
        admin_client = APIClient()
        admin_client.cookies[ACCESS_COOKIE_NAME] = admin_tokens.access_jwt

        onb_a = admin_client.post(
            "/api/v1/platform/tenants/",
            {
                "name": f"Bill Uni A {tag}",
                "slug": f"bill-a-{tag}",
                "institution_type": InstitutionType.ENGINEERING_COLLEGE,
                "legal_name": f"Bill Trust A {tag}",
                "billing_email": f"bill-a-{tag}@labops.internal",
                "owner_email": f"own-a-{tag}@labops.internal",
                "owner_full_name": "Owner A",
                "status": TenantStatus.ACTIVE,
                "reason": "onboard expired tenant for renewal test",
            },
            format="json",
        )
        assert onb_a.status_code == 201
        tenant_a_id = uuid.UUID(onb_a.json()["tenant"]["id"])
        self._cleanup_tenants.append(tenant_a_id)

        onb_b = admin_client.post(
            "/api/v1/platform/tenants/",
            {
                "name": f"Bill Uni B {tag}",
                "slug": f"bill-b-{tag}",
                "institution_type": InstitutionType.PRIVATE_UNIVERSITY,
                "legal_name": f"Bill Trust B {tag}",
                "billing_email": f"bill-b-{tag}@labops.internal",
                "owner_email": f"own-b-{tag}@labops.internal",
                "owner_full_name": "Owner B",
                "status": TenantStatus.ACTIVE,
                "reason": "onboard isolation tenant B",
            },
            format="json",
        )
        assert onb_b.status_code == 201
        tenant_b_id = uuid.UUID(onb_b.json()["tenant"]["id"])
        self._cleanup_tenants.append(tenant_b_id)

        with platform_admin_db_context():
            owner_a = User.objects.create_user(
                email=f"own-a-{tag}@labops.internal",
                full_name="Owner A",
                password=f"BillOwnerPass!{tag}",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            self._cleanup_users.append(owner_a.id)
            Tenant.objects.filter(id=tenant_a_id).update(
                status=TenantStatus.EXPIRED_RESTRICTED
            )
            sub_a = Subscription.objects.for_tenant(tenant_a_id).first()
            assert sub_a is not None
            # Explicitly force EXPIRED_RESTRICTED for renewal verification
            sub_a.status = SubscriptionStatus.EXPIRED_RESTRICTED
            sub_a.save(update_fields=["status", "updated_at"])

        with tenant_context(tenant_a_id):
            seeded = seed_tenant_default_roles(tenant_a_id)
            member_a = Membership.objects.create(
                tenant_id=tenant_a_id,
                user_id=owner_a.id,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a_id,
                membership_id=member_a.id,
                role_id=seeded.owner_role.id,
            )
            campus_a = Campus.objects.get(tenant_id=tenant_a_id, code="MAIN")

        with platform_admin_db_context():
            owner_tokens = _create_session_for_user(
                user=owner_a,
                tenant_id=tenant_a_id,
                membership=member_a,
                mfa_verified_at=timezone.now(),
                ip_address="127.0.0.1",
                user_agent="pytest-pg16",
            )
        owner_client = APIClient()
        owner_client.cookies[ACCESS_COOKIE_NAME] = owner_tokens.access_jwt

        # 1. Operational write rejected (403 SUBSCRIPTION_EXPIRED), billing reads pass
        assert (
            owner_client.post(
                "/api/v1/organization/departments/",
                {"campus_id": str(campus_a.id), "name": "EEE", "code": "EEE"},
                format="json",
            ).status_code
            == 403
        )
        assert owner_client.get("/api/v1/billing/subscription/").status_code == 200

        # 2. Idempotency checks on Platform Invoice Creation (missing=400, replay, 422)
        inv_payload = {
            "subscription_id": str(sub_a.id),
            "subtotal_paise": 100000,
            "tax_inclusive": False,
            "gst_rate_bps": 0,
            "sac_code": "",
            "due_date": "2026-12-31",
            "reason": "issue renewal invoice",
        }
        assert (
            admin_client.post(
                f"/api/v1/platform/tenants/{tenant_a_id}/invoices/",
                inv_payload,
                format="json",
            ).status_code
            == 400
        )

        r_inv1 = admin_client.post(
            f"/api/v1/platform/tenants/{tenant_a_id}/invoices/",
            inv_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"inv-{tag}-1",
        )
        assert r_inv1.status_code == 201
        inv_id = uuid.UUID(r_inv1.json()["id"])

        r_replay = admin_client.post(
            f"/api/v1/platform/tenants/{tenant_a_id}/invoices/",
            inv_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"inv-{tag}-1",
        )
        assert r_replay.status_code == 201
        assert r_replay["X-Idempotent-Replay"] == "true"

        r_mismatch = admin_client.post(
            f"/api/v1/platform/tenants/{tenant_a_id}/invoices/",
            {**inv_payload, "subtotal_paise": 200000},
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"inv-{tag}-1",
        )
        assert r_mismatch.status_code == 422
        assert r_mismatch.json()["error"]["code"] == "IDEMPOTENCY_KEY_MISMATCH"

        # 3. Database immutability trigger rejects altering ISSUED total_paise
        with (
            platform_admin_db_context(),
            pytest.raises(DatabaseError),
            connections["platform_admin"].cursor() as cur,
        ):
            cur.execute(
                "UPDATE billing_invoices SET total_paise = 1 WHERE id = %s;",
                [str(inv_id)],
            )

        # 4. Negative check: mismatched amount_paise rejected while ISSUED (C08)
        r_pay_bad = owner_client.post(
            f"/api/v1/billing/invoices/{inv_id}/payments/",
            {
                "payment_method": PaymentMethod.BANK_TRANSFER_NEFT,
                "amount_paise": 50000,
                "reference_number": f"UTR-BAD-{tag}",
                "paid_on": "2026-11-29",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"pay-bad-{tag}",
        )
        assert r_pay_bad.status_code == 400
        assert r_pay_bad.json()["error"]["code"] == "VALIDATION_ERROR"

        # Tenant submits NEFT payment proof WHILE EXPIRED_RESTRICTED (allowed!)
        r_pay = owner_client.post(
            f"/api/v1/billing/invoices/{inv_id}/payments/",
            {
                "payment_method": PaymentMethod.BANK_TRANSFER_NEFT,
                "amount_paise": 100000,
                "reference_number": f"UTR-{tag}",
                "paid_on": "2026-11-29",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"pay-{tag}-1",
        )
        assert r_pay.status_code == 201
        pay_id = uuid.UUID(r_pay.json()["id"])

        # labops_app cannot insert forged VERIFIED row or see Tenant A rows from B
        with (
            tenant_context(tenant_a_id),
            pytest.raises(DatabaseError),
            connections["default"].cursor() as cur,
        ):
            cur.execute(
                """
                INSERT INTO payment_transactions (
                    id, tenant_id, invoice_id, payment_method, amount_paise,
                    reference_number, paid_on, verification_status, notes, created_at
                ) VALUES (
                    %s, %s, %s, 'BANK_TRANSFER_NEFT', 100, 'FORGE', '2026-11-29',
                    'VERIFIED', '', now()
                );
                """,
                [str(generate_uuid7()), str(tenant_a_id), str(inv_id)],
            )

        with tenant_context(tenant_b_id):
            assert BillingInvoice.objects.filter(id=inv_id).count() == 0
            assert PaymentTransaction.objects.filter(id=pay_id).count() == 0

        # 5. Platform Admin verifies UTR -> PAID + ACTIVE + outbox + unlocked write
        r_ver = admin_client.post(
            f"/api/v1/platform/payments/{pay_id}/verify/",
            {"decision": "VERIFIED", "reason": "bank statement matched"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"ver-{tag}-1",
        )
        assert r_ver.status_code == 200
        assert r_ver.json()["verification_status"] == PaymentVerificationStatus.VERIFIED

        with tenant_context(tenant_a_id):
            assert BillingInvoice.objects.get(id=inv_id).status == InvoiceStatus.PAID
            assert (
                Subscription.objects.get(id=sub_a.id).status
                == SubscriptionStatus.ACTIVE
            )
            assert OutboxEvent.objects.filter(
                tenant_id=tenant_a_id, event_type="billing.subscription.activated"
            ).exists()

        # Submitting another payment proof for a PAID invoice fails with 409 (C08)
        r_pay_paid = owner_client.post(
            f"/api/v1/billing/invoices/{inv_id}/payments/",
            {
                "payment_method": PaymentMethod.BANK_TRANSFER_NEFT,
                "amount_paise": 100000,
                "reference_number": f"UTR-DUP-{tag}",
                "paid_on": "2026-11-29",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"pay-paid-{tag}",
        )
        assert r_pay_paid.status_code == 409
        assert r_pay_paid.json()["error"]["code"] == "INVALID_STATE_TRANSITION"

        # Restored ACTIVE subscription unlocks operational writes immediately
        assert (
            owner_client.post(
                "/api/v1/organization/departments/",
                {"campus_id": str(campus_a.id), "name": "EEE", "code": "EEE"},
                format="json",
            ).status_code
            == 201
        )

        # 6. SupportTicket service + platform triage + GOV-015 gate
        tkt = SupportTicketService.create_ticket(
            tenant_id=tenant_a_id,
            submitted_by_membership_id=member_a.id,
            subject="Support Help",
            description="Check SAC",
            actor_user_id=owner_a.id,
        )
        with tenant_context(tenant_b_id):
            assert SupportTicket.objects.filter(id=tkt.id).count() == 0
        with override_settings(LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False):
            r_tkt = admin_client.patch(
                f"/api/v1/platform/support-tickets/{tkt.id}/",
                {"status": SupportTicketStatus.RESOLVED, "reason": "resolved"},
                format="json",
            )
            assert r_tkt.status_code == 200
            assert r_tkt["X-LabOps-Support-Gate"] == "platform.subscriptions.manage"

        # 7. PG16 triggers: PAID->DRAFT blocked (H02) & support DELETE blocked (H01)
        with (
            platform_admin_db_context(),
            pytest.raises(DatabaseError),
            connections["platform_admin"].cursor() as cur,
        ):
            cur.execute(
                "UPDATE billing_invoices SET status = 'DRAFT' WHERE id = %s;",
                [str(inv_id)],
            )
        with (
            tenant_context(tenant_a_id),
            pytest.raises(DatabaseError),
            connections["default"].cursor() as cur,
        ):
            cur.execute("DELETE FROM support_tickets WHERE id = %s;", [str(tkt.id)])

        # 8. Platform invoice PDF persistence (C05) + scoped platform download-url (M07)
        s3_cfg = ObjectStorageConfig(
            bucket_name="labops-pg-test",
            region="auto",
            endpoint_url="https://s3.example.test",
            access_key_id="AKIA_PG",
            secret_access_key="SECRET_PG",
            addressing_style="path",
        )
        s3_mock = MagicMock()
        s3_mock.generate_presigned_url.return_value = (
            "https://s3.example.test/signed-pg-inv.pdf"
        )
        with platform_admin_db_context():
            sub_b = Subscription.objects.for_tenant(tenant_b_id).first()
            assert sub_b is not None
        with (
            patch(
                "apps.billing.services.get_object_storage_config", return_value=s3_cfg
            ),
            patch(
                "apps.documents.services.get_object_storage_config", return_value=s3_cfg
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        ):
            r_inv_pdf = admin_client.post(
                f"/api/v1/platform/tenants/{tenant_b_id}/invoices/",
                {
                    "subscription_id": str(sub_b.id),
                    "subtotal_paise": 50000,
                    "tax_inclusive": False,
                    "gst_rate_bps": 0,
                    "sac_code": "",
                    "due_date": "2026-12-31",
                    "reason": "issue PDF invoice on PG16",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"inv-pdf-{tag}",
            )
            assert r_inv_pdf.status_code == 201
            pdf_file_id = r_inv_pdf.json()["pdf_file_id"]
            assert pdf_file_id is not None

            r_dl_pdf = admin_client.get(
                f"/api/v1/platform/tenants/{tenant_b_id}/documents/"
                f"{pdf_file_id}/download-url/"
            )
            assert r_dl_pdf.status_code == 200
            assert (
                r_dl_pdf.json()["download_url"]
                == "https://s3.example.test/signed-pg-inv.pdf"
            )

            # Cross-tenant PDF access via another tenant_id fails closed (403)
            r_dl_cross = admin_client.get(
                f"/api/v1/platform/tenants/{tenant_a_id}/documents/"
                f"{pdf_file_id}/download-url/"
            )
            assert r_dl_cross.status_code == 403

            # Missing tenant returns 404
            r_dl_missing = admin_client.get(
                f"/api/v1/platform/tenants/{generate_uuid7()}/documents/"
                f"{pdf_file_id}/download-url/"
            )
            assert r_dl_missing.status_code == 404

            # Linked BILLING payment proof file on tenant B succeeds (200)
            with tenant_context(tenant_b_id):
                proof_rec = FileRecord.objects.create(
                    id=generate_uuid7(),
                    tenant_id=tenant_b_id,
                    module=DocumentModule.BILLING,
                    original_filename="utr-proof.pdf",
                    s3_key=f"tenants/{tenant_b_id}/billing/utr-proof.pdf",
                    mime_type="application/pdf",
                    size_bytes=256,
                    upload_status=FileUploadStatus.AVAILABLE,
                    scan_status=FileScanStatus.CLEAN,
                )
            inv_b_id = uuid.UUID(r_inv_pdf.json()["id"])
            with platform_admin_db_context():
                inv_b_obj = BillingInvoice.objects.for_tenant(tenant_b_id).get(
                    id=inv_b_id
                )
                PaymentTransaction.objects.create(
                    tenant_id=tenant_b_id,
                    invoice=inv_b_obj,
                    payment_method=PaymentMethod.BANK_TRANSFER_NEFT,
                    amount_paise=inv_b_obj.total_paise,
                    reference_number=f"UTR-PROOF-{tag}",
                    paid_on="2026-11-29",
                    verification_status=PaymentVerificationStatus.PENDING_VERIFICATION,
                    proof_file_id=proof_rec.id,
                )
            r_dl_proof = admin_client.get(
                f"/api/v1/platform/tenants/{tenant_b_id}/documents/"
                f"{proof_rec.id}/download-url/"
            )
            assert r_dl_proof.status_code == 200

            # Non-billing file on tenant B cannot be fetched via platform route
            with tenant_context(tenant_b_id):
                lab_rec = FileRecord.objects.create(
                    id=generate_uuid7(),
                    tenant_id=tenant_b_id,
                    module=DocumentModule.LABOPS,
                    original_filename="lab-secret.pdf",
                    s3_key=f"tenants/{tenant_b_id}/labops/lab-secret.pdf",
                    mime_type="application/pdf",
                    size_bytes=200,
                    upload_status=FileUploadStatus.AVAILABLE,
                )
            r_dl_denied = admin_client.get(
                f"/api/v1/platform/tenants/{tenant_b_id}/documents/"
                f"{lab_rec.id}/download-url/"
            )
            assert r_dl_denied.status_code == 403
