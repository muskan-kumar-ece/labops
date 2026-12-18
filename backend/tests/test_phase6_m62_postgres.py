"""Real PostgreSQL 16 integration, RLS, quota race & D-04 tests for M6.2."""

from __future__ import annotations

import hashlib
import io
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any, cast
from unittest.mock import patch

import pytest
from django.db import connections, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.audit.models import AuditLog
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.industryops.enums import CompanyStatus, InteractionType
from apps.industryops.models import (
    Company,
    CompanyContact,
)
from apps.industryops.quota_guards import count_billable_companies
from apps.organizations.auth import ACCESS_COOKIE_NAME
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionType,
    Membership,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.models import MembershipRole
from apps.permissions.role_services import seed_tenant_default_roles
from apps.subscriptions.models import (
    EntitlementKey,
    SubscriptionEntitlement,
    SubscriptionStatus,
)
from apps.subscriptions.services import provision_subscription_for_tenant
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)


def _auth_client_for_member(
    *,
    user: User,
    tenant_id: uuid.UUID,
    membership: Membership,
) -> APIClient:
    with tenant_context(tenant_id):
        tokens = _create_session_for_user(
            user=user,
            tenant_id=tenant_id,
            membership=membership,
            mfa_verified_at=timezone.now(),
            ip_address="127.0.0.1",
            user_agent="pytest-m62-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


def _fake_s3_client(payload_bytes: bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n") -> Any:
    class _FakeS3:
        def generate_presigned_url(
            self, operation: str, Params: dict[str, Any], ExpiresIn: int
        ) -> str:
            key = Params.get("Key", "object")
            return f"https://s3.labops.test/{operation}?key={key}&expires={ExpiresIn}"

        def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:
            return {"ContentLength": len(payload_bytes)}

        def get_object(
            self, Bucket: str, Key: str, Range: str | None = None
        ) -> dict[str, Any]:
            body = payload_bytes[:64] if Range else payload_bytes
            return {"Body": io.BytesIO(body)}

        def delete_object(self, Bucket: str, Key: str) -> dict[str, Any]:
            return {}

    return _FakeS3()


@pytest.mark.postgres_rls
class TestPhase6M62PostgresIntegration(TransactionTestCase):
    """Verify M6.2 Company Portfolio APIs, quota races, RLS, and D-04 under PG16."""

    databases = {"default", "platform_admin"}

    def setUp(self) -> None:
        super().setUp()
        self._cleanup_tenants: list[uuid.UUID] = []
        self._cleanup_users: list[uuid.UUID] = []
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            cast(Mapping[str, Any], connections),
            expected_test_db_name=expected_db,
        )

    def _fixture_teardown(self) -> None:
        assert_disposable_postgres_test_environment(check_live_db_name=True)
        user_ids = getattr(self, "_cleanup_users", [])
        tenant_ids = getattr(self, "_cleanup_tenants", [])
        if user_ids:
            with platform_admin_db_context():
                UserSession.objects.filter(user_id__in=user_ids).delete()
        if tenant_ids:
            with platform_admin_db_context():
                Tenant.objects.filter(id__in=tenant_ids).update(
                    status=TenantStatus.TERMINATED
                )
        for conn in connections.all():
            conn.close()

    def _seed_tenant_with_roles(
        self, *, slug_suffix: str, limit: int
    ) -> dict[str, Any]:
        with platform_admin_db_context():
            tenant = Tenant.objects.create(
                name=f"M62 Test Inst {slug_suffix}",
                slug=f"m62-{slug_suffix}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name=f"M62 Inst {slug_suffix}",
                billing_email=f"billing-{slug_suffix}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            admin_user = User.objects.create_user(
                email=f"admin-{slug_suffix}@labops.internal",
                password="StrongPassword!123",
                full_name=f"Admin {slug_suffix}",
                status=UserStatus.ACTIVE,
            )
            iro_user = User.objects.create_user(
                email=f"iro-{slug_suffix}@labops.internal",
                password="StrongPassword!123",
                full_name=f"IRO Officer {slug_suffix}",
                status=UserStatus.ACTIVE,
            )
            campus_user = User.objects.create_user(
                email=f"campus-{slug_suffix}@labops.internal",
                password="StrongPassword!123",
                full_name=f"Campus Admin {slug_suffix}",
                status=UserStatus.ACTIVE,
            )
            faculty_user = User.objects.create_user(
                email=f"faculty-{slug_suffix}@labops.internal",
                password="StrongPassword!123",
                full_name=f"Faculty Reader {slug_suffix}",
                status=UserStatus.ACTIVE,
            )
            other_dept_user = User.objects.create_user(
                email=f"other-{slug_suffix}@labops.internal",
                password="StrongPassword!123",
                full_name="Other Campus Lead",
                status=UserStatus.ACTIVE,
            )
        self._cleanup_tenants.append(tenant.id)
        self._cleanup_users.extend(
            [
                admin_user.id,
                iro_user.id,
                campus_user.id,
                faculty_user.id,
                other_dept_user.id,
            ]
        )

        with tenant_context(tenant.id):
            role_by_slug = seed_tenant_default_roles(tenant_id=tenant.id).roles_by_slug
            campus_a = Campus.objects.create(
                tenant_id=tenant.id,
                name="Main Campus",
                code=f"MC{slug_suffix[:4].upper()}",
            )
            campus_b = Campus.objects.create(
                tenant_id=tenant.id,
                name="North Campus",
                code=f"NC{slug_suffix[:4].upper()}",
            )
            dept_a = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=campus_a.id,
                name="Computer Science",
                code=f"CS{slug_suffix[:4].upper()}",
            )
            dept_b = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=campus_b.id,
                name="Mechanical Engineering",
                code=f"ME{slug_suffix[:4].upper()}",
            )

            admin_member = Membership.objects.create(
                tenant_id=tenant.id,
                user=admin_user,
                employee_code=f"ADM-{slug_suffix[:6]}",
                scope_level=ScopeLevel.TENANT,
            )
            iro_member = Membership.objects.create(
                tenant_id=tenant.id,
                user=iro_user,
                employee_code=f"IRO-{slug_suffix[:6]}",
                primary_campus_id=campus_a.id,
                primary_department_id=dept_a.id,
                scope_level=ScopeLevel.TENANT,
            )
            campus_member = Membership.objects.create(
                tenant_id=tenant.id,
                user=campus_user,
                employee_code=f"CMP-{slug_suffix[:6]}",
                primary_campus_id=campus_a.id,
                primary_department_id=dept_a.id,
                scope_level=ScopeLevel.CAMPUS,
                scoped_campus_ids=[str(campus_a.id)],
            )
            faculty_member = Membership.objects.create(
                tenant_id=tenant.id,
                user=faculty_user,
                employee_code=f"FAC-{slug_suffix[:6]}",
                primary_campus_id=campus_a.id,
                primary_department_id=dept_a.id,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(campus_a.id)],
                scoped_department_ids=[str(dept_a.id)],
            )
            other_member = Membership.objects.create(
                tenant_id=tenant.id,
                user=other_dept_user,
                employee_code=f"OTH-{slug_suffix[:6]}",
                primary_campus_id=campus_b.id,
                primary_department_id=dept_b.id,
                scope_level=ScopeLevel.TENANT,
            )

            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=admin_member.id,
                role_id=role_by_slug["institution_admin"].id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=iro_member.id,
                role_id=role_by_slug["industry_relations_officer"].id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=campus_member.id,
                role_id=role_by_slug["campus_admin"].id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=faculty_member.id,
                role_id=role_by_slug["faculty_member"].id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=other_member.id,
                role_id=role_by_slug["industry_relations_officer"].id,
            )

        sub, _ents = provision_subscription_for_tenant(
            tenant_id=tenant.id,
            plan_code="GROWTH",
            initial_status=SubscriptionStatus.ACTIVE,
            duration_days=90,
            limits_override={EntitlementKey.MAX_COMPANIES: limit},
            activated_by_user_id=admin_user.id,
            allow_plan_bootstrap=True,
        )
        return {
            "tenant": tenant,
            "subscription": sub,
            "campus_a": campus_a,
            "campus_b": campus_b,
            "dept_a": dept_a,
            "dept_b": dept_b,
            "admin_user": admin_user,
            "admin_member": admin_member,
            "iro_user": iro_user,
            "iro_member": iro_member,
            "campus_user": campus_user,
            "campus_member": campus_member,
            "faculty_user": faculty_user,
            "faculty_member": faculty_member,
            "other_member": other_member,
        }

    def test_m62_pg16_full_lifecycle_quota_contacts_pii_docs_and_rls(self) -> None:
        """Exercise complete AC-IND-01 flow, D-04 docs, PII audit mask & PG16 RLS."""
        tag = generate_uuid7().hex[-8:]
        ctx_a = self._seed_tenant_with_roles(slug_suffix=f"a{tag}", limit=2)
        ctx_b = self._seed_tenant_with_roles(slug_suffix=f"b{tag}", limit=2)
        tenant_a: Tenant = ctx_a["tenant"]
        tenant_b: Tenant = ctx_b["tenant"]
        iro_client_a = _auth_client_for_member(
            user=ctx_a["iro_user"],
            tenant_id=tenant_a.id,
            membership=ctx_a["iro_member"],
        )
        iro_client_b = _auth_client_for_member(
            user=ctx_b["iro_user"],
            tenant_id=tenant_b.id,
            membership=ctx_b["iro_member"],
        )
        campus_client_a = _auth_client_for_member(
            user=ctx_a["campus_user"],
            tenant_id=tenant_a.id,
            membership=ctx_a["campus_member"],
        )
        faculty_client_a = _auth_client_for_member(
            user=ctx_a["faculty_user"],
            tenant_id=tenant_a.id,
            membership=ctx_a["faculty_member"],
        )

        # 1. Quota & candidate picker endpoints accessible to officer without billing
        q_resp = iro_client_a.get("/api/v1/industryops/companies/quota/")
        assert q_resp.status_code == 200
        assert q_resp.json()["limit_value"] == 2
        assert q_resp.json()["current_usage"] == 0

        m_resp = iro_client_a.get("/api/v1/industryops/members/")
        assert m_resp.status_code == 200
        assert len(m_resp.json()["results"]) >= 4

        # 2. Register PROSPECT & ACTIVE companies (case/trim uniqueness + idempotency)
        r_comp1 = iro_client_a.post(
            "/api/v1/industryops/companies/",
            {
                "name": "Acme Semiconductors Pvt Ltd",
                "industry_sector": "Semiconductors",
                "website": "https://acme-semi.example.com",
                "city": "Bengaluru",
                "status": CompanyStatus.PROSPECT,
                "owner_membership_id": str(ctx_a["iro_member"].id),
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m62-comp-1",
        )
        assert r_comp1.status_code == 201
        comp1 = r_comp1.json()
        assert comp1["status"] == CompanyStatus.PROSPECT

        # Replay returns original 201 + X-Idempotent-Replay header
        r_replay = iro_client_a.post(
            "/api/v1/industryops/companies/",
            {
                "name": "Acme Semiconductors Pvt Ltd",
                "industry_sector": "Semiconductors",
                "website": "https://acme-semi.example.com",
                "city": "Bengaluru",
                "status": CompanyStatus.PROSPECT,
                "owner_membership_id": str(ctx_a["iro_member"].id),
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m62-comp-1",
        )
        assert r_replay.status_code == 201
        assert r_replay.headers.get("X-Idempotent-Replay") == "true"

        # Case/whitespace collision in same tenant -> 409 DUPLICATE_RESOURCE
        r_dup = iro_client_a.post(
            "/api/v1/industryops/companies/",
            {"name": "  acme semiconductors pvt ltd ", "status": CompanyStatus.ACTIVE},
            format="json",
        )
        assert r_dup.status_code == 409
        assert r_dup.json()["error"]["code"] == "DUPLICATE_RESOURCE"

        # Same company name allowed in Tenant B!
        r_comp_b = iro_client_b.post(
            "/api/v1/industryops/companies/",
            {"name": "Acme Semiconductors Pvt Ltd", "status": CompanyStatus.ACTIVE},
            format="json",
        )
        assert r_comp_b.status_code == 201

        # Second billable company in Tenant A reaches max_companies = 2
        r_comp2 = iro_client_a.post(
            "/api/v1/industryops/companies/",
            {
                "name": "Bharat Robotics",
                "industry_sector": "Robotics",
                "status": CompanyStatus.ACTIVE,
                "owner_membership_id": str(ctx_a["other_member"].id),
            },
            format="json",
        )
        assert r_comp2.status_code == 201
        comp2 = r_comp2.json()

        # Third billable company blocked 403 QUOTA_EXCEEDED
        r_over = iro_client_a.post(
            "/api/v1/industryops/companies/",
            {"name": "Gamma Quantum", "status": CompanyStatus.PROSPECT},
            format="json",
        )
        assert r_over.status_code == 403
        assert r_over.json()["error"]["code"] == "QUOTA_EXCEEDED"

        # Deactivate comp1 -> INACTIVE frees 1 quota slot (M6-PO-04)
        r_deact = iro_client_a.patch(
            f"/api/v1/industryops/companies/{comp1['id']}/",
            {
                "status": CompanyStatus.INACTIVE,
                "expected_updated_at": comp1["updated_at"],
            },
            format="json",
        )
        assert r_deact.status_code == 200
        assert r_deact.json()["status"] == CompanyStatus.INACTIVE
        with tenant_context(tenant_a.id):
            assert count_billable_companies(tenant_id=tenant_a.id) == 1

        # Stale expected_updated_at -> 409 CONFLICT
        r_stale = iro_client_a.patch(
            f"/api/v1/industryops/companies/{comp1['id']}/",
            {"city": "Pune", "expected_updated_at": comp1["updated_at"]},
            format="json",
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["error"]["code"] == "CONFLICT"

        # Add comp3 occupying slot 2; reactivating comp1 must fail 403 QUOTA_EXCEEDED
        r_comp3 = iro_client_a.post(
            "/api/v1/industryops/companies/",
            {"name": "Delta Photonics", "status": CompanyStatus.ACTIVE},
            format="json",
        )
        assert r_comp3.status_code == 201
        r_react_blocked = iro_client_a.patch(
            f"/api/v1/industryops/companies/{comp1['id']}/",
            {"status": CompanyStatus.ACTIVE},
            format="json",
        )
        assert r_react_blocked.status_code == 403
        assert r_react_blocked.json()["error"]["code"] == "QUOTA_EXCEEDED"

        # Add-on increases limit_value to 3 -> reactivation succeeds!
        with (
            platform_admin_db_context(),
            transaction.atomic(using="platform_admin"),
        ):
            SubscriptionEntitlement.objects.for_tenant(tenant_a.id).filter(
                subscription=ctx_a["subscription"],
                entitlement_key=EntitlementKey.MAX_COMPANIES,
            ).update(limit_value=3)
        r_react_ok = iro_client_a.patch(
            f"/api/v1/industryops/companies/{comp1['id']}/",
            {"status": CompanyStatus.ACTIVE},
            format="json",
        )
        assert r_react_ok.status_code == 200
        assert r_react_ok.json()["status"] == CompanyStatus.ACTIVE

        # 3. Scope isolation check: campus_a / faculty_a see comp1 (campus_a/dept_a),
        # NOT comp2 (owner in campus_b/dept_b) and NOT comp3 (owner NULL)
        r_campus_list = campus_client_a.get("/api/v1/industryops/companies/")
        assert r_campus_list.status_code == 200
        campus_ids = {row["id"] for row in r_campus_list.json()["results"]}
        assert comp1["id"] in campus_ids
        assert comp2["id"] not in campus_ids
        assert r_comp3.json()["id"] not in campus_ids

        r_campus_cross = campus_client_a.get(
            f"/api/v1/industryops/companies/{comp2['id']}/"
        )
        assert r_campus_cross.status_code == 403

        # Cross-tenant returns 404 non-disclosure
        assert (
            iro_client_b.get(
                f"/api/v1/industryops/companies/{comp1['id']}/"
            ).status_code
            == 404
        )
        # Read-only faculty blocked from writes (403)
        assert (
            faculty_client_a.post(
                f"/api/v1/industryops/companies/{comp1['id']}/contacts/",
                {"full_name": "Blocked Contact"},
                format="json",
            ).status_code
            == 403
        )

        # 4. Contacts: atomic primary switch, 409 RESOURCE_IN_USE & masked audit PII
        secret_email = "priya.nair@acme-semi.example.com"
        secret_phone = "+91 9845012345"
        r_ct1 = iro_client_a.post(
            f"/api/v1/industryops/companies/{comp1['id']}/contacts/",
            {
                "full_name": "Priya Nair",
                "designation": "University Relations Lead",
                "department": "Talent Acquisition",
                "email": secret_email,
                "phone": secret_phone,
                "is_primary": True,
            },
            format="json",
        )
        assert r_ct1.status_code == 201
        ct1 = r_ct1.json()

        r_ct2 = iro_client_a.post(
            f"/api/v1/industryops/companies/{comp1['id']}/contacts/",
            {
                "full_name": "Arjun Mehta",
                "designation": "Engineering Manager",
                "email": "arjun@acme-semi.example.com",
                "phone": "+91 9845099999",
                "is_primary": True,
            },
            format="json",
        )
        assert r_ct2.status_code == 201
        ct2 = r_ct2.json()
        with tenant_context(tenant_a.id):
            assert (
                CompanyContact.objects.for_tenant(tenant_a.id)
                .filter(company_id=comp1["id"], is_primary=True, is_active=True)
                .count()
                == 1
            )
            assert not (
                CompanyContact.objects.for_tenant(tenant_a.id)
                .get(id=ct1["id"])
                .is_primary
            )

        # Interaction referencing ct1 blocks deactivation with 409 RESOURCE_IN_USE
        r_int = iro_client_a.post(
            f"/api/v1/industryops/companies/{comp1['id']}/interactions/",
            {
                "contact_id": ct1["id"],
                "interaction_type": InteractionType.MEETING,
                "subject": "Autumn Campus Internship Kickoff",
                "notes": "Aligned on 12 VLSI roles.",
            },
            format="json",
        )
        assert r_int.status_code == 201

        r_ct1_deact = iro_client_a.patch(
            f"/api/v1/industryops/companies/{comp1['id']}/contacts/{ct1['id']}/",
            {"is_active": False},
            format="json",
        )
        assert r_ct1_deact.status_code == 409
        assert r_ct1_deact.json()["error"]["code"] == "RESOURCE_IN_USE"

        # Unreferenced ct2 CAN be soft deactivated & clears is_primary automatically
        r_ct2_deact = iro_client_a.patch(
            f"/api/v1/industryops/companies/{comp1['id']}/contacts/{ct2['id']}/",
            {"is_active": False},
            format="json",
        )
        assert r_ct2_deact.status_code == 200
        assert r_ct2_deact.json()["is_active"] is False
        assert r_ct2_deact.json()["is_primary"] is False

        # Audit logs MUST NOT contain unmasked B2B email or phone
        with tenant_context(tenant_a.id):
            audit_rows = list(
                AuditLog.objects.for_tenant(tenant_a.id).filter(
                    action__startswith="industryops.company"
                )
            )
            serialized_audits = repr([a.changes for a in audit_rows])
            assert secret_email not in serialized_audits
            assert secret_phone not in serialized_audits
            assert "arjun@acme-semi.example.com" not in serialized_audits

        # 5. Documents + D-04 upload/confirm/attach/download under mock S3
        pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Title (MoU) >>\nendobj\n%%EOF"
        fake_s3 = _fake_s3_client(pdf_bytes)
        with (
            override_settings(MALWARE_SCAN_ENABLED=False),
            patch(
                "apps.documents.services._require_configured_s3",
                return_value=(fake_s3, "test-bucket"),
            ),
        ):
            # Shared D-04 + M6-PO-10-A5 isolation check: generic /documents/upload-url/
            # rejects sponsored_project SOW (requires /sponsored-projects/{id}/sow/)
            r_sp_up = iro_client_a.post(
                "/api/v1/documents/upload-url/",
                {
                    "module": DocumentModule.INDUSTRYOPS,
                    "resource_type": "sponsored_project",
                    "original_filename": "sow.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(pdf_bytes),
                },
                format="json",
            )
            assert r_sp_up.status_code == 400

            r_up = iro_client_a.post(
                f"/api/v1/industryops/companies/{comp1['id']}/documents/upload-url/",
                {
                    "original_filename": "company-profile.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(pdf_bytes),
                },
                format="json",
            )
            assert r_up.status_code == 201
            file_id = r_up.json()["file_record_id"]

            # Unauthorized / different member & cross-tenant confirmation denied
            assert (
                faculty_client_a.post(
                    f"/api/v1/documents/{file_id}/confirm/", {}, format="json"
                ).status_code
                == 403
            )
            assert (
                iro_client_b.post(
                    f"/api/v1/documents/{file_id}/confirm/", {}, format="json"
                ).status_code
                == 404
            )

            # Malformed / missing / unknown resource keys fail closed (400) in PG16
            with tenant_context(tenant_a.id):
                bad_pg_rec = FileRecord.objects.create(
                    tenant_id=tenant_a.id,
                    module=DocumentModule.INDUSTRYOPS,
                    original_filename="malformed.pdf",
                    s3_key=f"tenants/{tenant_a.id}/industryops//malformed.pdf",
                    mime_type="application/pdf",
                    size_bytes=len(pdf_bytes),
                    upload_status=FileUploadStatus.PENDING_UPLOAD,
                    scan_status=FileScanStatus.PENDING,
                    uploaded_by_membership_id=ctx_a["iro_member"].id,
                )
            assert (
                iro_client_a.post(
                    f"/api/v1/documents/{bad_pg_rec.id}/confirm/",
                    {"module": "labops", "resource_type": "company"},
                    format="json",
                ).status_code
                == 400
            )
            with tenant_context(tenant_a.id):
                bad_pg_rec.refresh_from_db()
                assert bad_pg_rec.upload_status == FileUploadStatus.PENDING_UPLOAD

            r_confirm = iro_client_a.post(
                f"/api/v1/documents/{file_id}/confirm/",
                {"sha256_checksum": hashlib.sha256(pdf_bytes).hexdigest()},
                format="json",
            )
            assert r_confirm.status_code == 200
            assert r_confirm.json()["upload_status"] == FileUploadStatus.AVAILABLE

            r_attach = iro_client_a.post(
                f"/api/v1/industryops/companies/{comp1['id']}/documents/",
                {"file_record_id": file_id, "title": "Acme Brochure 2026"},
                format="json",
            )
            assert r_attach.status_code == 201
            doc_id = r_attach.json()["id"]

            dl_url = (
                f"/api/v1/industryops/companies/{comp1['id']}/"
                f"documents/{doc_id}/download-url/"
            )
            r_dl = faculty_client_a.get(dl_url)
            assert r_dl.status_code == 200
            assert 60 <= r_dl.json()["expires_in"] <= 300
            assert "https://s3.labops.test/" in r_dl.json()["download_url"]

        # 6. Direct PG16 FORCE RLS verification across all 4 M6.2 tables
        with tenant_context(tenant_a.id), connections["default"].cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM companies WHERE id = %s", [comp1["id"]])
            assert cur.fetchone()[0] == 1
            cur.execute(
                "SELECT COUNT(*) FROM company_contacts WHERE company_id = %s",
                [comp1["id"]],
            )
            assert cur.fetchone()[0] == 2
            cur.execute(
                "SELECT COUNT(*) FROM company_interactions WHERE company_id = %s",
                [comp1["id"]],
            )
            assert cur.fetchone()[0] == 1
            cur.execute(
                "SELECT COUNT(*) FROM industry_documents WHERE company_id = %s",
                [comp1["id"]],
            )
            assert cur.fetchone()[0] == 1

        with tenant_context(tenant_b.id), connections["default"].cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM companies WHERE id = %s", [comp1["id"]])
            assert cur.fetchone()[0] == 0
            cur.execute(
                "SELECT COUNT(*) FROM company_contacts WHERE company_id = %s",
                [comp1["id"]],
            )
            assert cur.fetchone()[0] == 0
            cur.execute(
                "SELECT COUNT(*) FROM company_interactions WHERE company_id = %s",
                [comp1["id"]],
            )
            assert cur.fetchone()[0] == 0
            cur.execute(
                "SELECT COUNT(*) FROM industry_documents WHERE company_id = %s",
                [comp1["id"]],
            )
            assert cur.fetchone()[0] == 0

        with connections["default"].cursor() as cur:
            cur.execute("RESET app.current_tenant_id;")
            cur.execute("SELECT COUNT(*) FROM companies WHERE id = %s", [comp1["id"]])
            assert cur.fetchone()[0] == 0
            cur.execute(
                "SELECT COUNT(*) FROM company_contacts WHERE company_id = %s",
                [comp1["id"]],
            )
            assert cur.fetchone()[0] == 0
            cur.execute(
                "SELECT COUNT(*) FROM company_interactions WHERE company_id = %s",
                [comp1["id"]],
            )
            assert cur.fetchone()[0] == 0
            cur.execute(
                "SELECT COUNT(*) FROM industry_documents WHERE company_id = %s",
                [comp1["id"]],
            )
            assert cur.fetchone()[0] == 0

    def test_m62_pg16_concurrent_quota_name_uniqueness_and_primary_contact_races(
        self,
    ) -> None:
        """Verify PG16 concurrency serialization for quota, name & primary contact."""
        tag = generate_uuid7().hex[-8:]
        ctx = self._seed_tenant_with_roles(slug_suffix=f"r{tag}", limit=1)
        tenant: Tenant = ctx["tenant"]
        iro_user: User = ctx["iro_user"]
        iro_member: Membership = ctx["iro_member"]

        def _create_company_call(company_name: str) -> tuple[int, dict[str, Any]]:
            client = _auth_client_for_member(
                user=iro_user, tenant_id=tenant.id, membership=iro_member
            )
            resp = client.post(
                "/api/v1/industryops/companies/",
                {"name": company_name, "status": CompanyStatus.ACTIVE},
                format="json",
            )
            connections.close_all()
            return resp.status_code, resp.json()

        # Race 1: two distinct companies compete for the single max_companies=1 slot
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_create_company_call, "Race Alpha Labs")
            f2 = pool.submit(_create_company_call, "Race Beta Labs")
            results = [f1.result(), f2.result()]

        statuses = sorted(s for s, _ in results)
        assert statuses == [201, 403]
        with tenant_context(tenant.id):
            assert count_billable_companies(tenant_id=tenant.id) == 1
            winner = Company.objects.for_tenant(tenant.id).get(
                status=CompanyStatus.ACTIVE
            )

        # Increase quota to 3 to test normalized duplicate name & primary contact races
        with (
            platform_admin_db_context(),
            transaction.atomic(using="platform_admin"),
        ):
            SubscriptionEntitlement.objects.for_tenant(tenant.id).filter(
                subscription=ctx["subscription"],
                entitlement_key=EntitlementKey.MAX_COMPANIES,
            ).update(limit_value=3)

        # Race 2: concurrent normalized name duplicates
        with ThreadPoolExecutor(max_workers=2) as pool:
            d1 = pool.submit(_create_company_call, "Vertex Semiconductor")
            d2 = pool.submit(_create_company_call, "  vertex semiconductor ")
            dup_results = [d1.result(), d2.result()]
        assert sorted(s for s, _ in dup_results) == [201, 409]

        # Race 3: simultaneous primary promotion on two contacts of the same company
        client = _auth_client_for_member(
            user=iro_user, tenant_id=tenant.id, membership=iro_member
        )
        c1 = client.post(
            f"/api/v1/industryops/companies/{winner.id}/contacts/",
            {"full_name": "Contact One", "is_primary": False},
            format="json",
        ).json()
        c2 = client.post(
            f"/api/v1/industryops/companies/{winner.id}/contacts/",
            {"full_name": "Contact Two", "is_primary": False},
            format="json",
        ).json()

        def _promote_primary(cid: str) -> int:
            cl = _auth_client_for_member(
                user=iro_user, tenant_id=tenant.id, membership=iro_member
            )
            res = cl.patch(
                f"/api/v1/industryops/companies/{winner.id}/contacts/{cid}/",
                {"is_primary": True},
                format="json",
            )
            connections.close_all()
            return res.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            p1 = pool.submit(_promote_primary, c1["id"])
            p2 = pool.submit(_promote_primary, c2["id"])
            p_statuses = [p1.result(), p2.result()]

        assert all(s == 200 for s in p_statuses)
        with tenant_context(tenant.id):
            assert (
                CompanyContact.objects.for_tenant(tenant.id)
                .filter(company_id=winner.id, is_primary=True, is_active=True)
                .count()
                == 1
            )
