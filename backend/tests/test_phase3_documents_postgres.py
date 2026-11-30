"""Real PostgreSQL 16 integration & RLS tests for M3.2 Private Documents."""

from __future__ import annotations

import io
import uuid
from unittest.mock import MagicMock, patch

import pytest
from django.db import DatabaseError, connections, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.core.models import generate_uuid7
from apps.core.storage import ObjectStorageConfig
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.documents.models import FileRecord, FileUploadStatus
from apps.organizations.auth import ACCESS_COOKIE_NAME
from apps.organizations.models import (
    InstitutionType,
    Membership,
    MembershipStatus,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.models import MembershipRole
from apps.permissions.role_services import seed_tenant_default_roles
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)


@pytest.mark.postgres_rls
class TestPhase3DocumentsPostgresIntegration(TransactionTestCase):
    """Verify file_records FORCE RLS, composite FKs & full API pipeline on PG 16."""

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

    def _bootstrap_member(self, prefix: str) -> tuple[Tenant, Membership, APIClient]:
        tag = generate_uuid7().hex[-12:]
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            tenant = Tenant.objects.create(
                name=f"Doc Tenant {tag}",
                slug=f"{prefix}-{tag}",
                institution_type=InstitutionType.PRIVATE_UNIVERSITY,
                legal_name=f"Doc Trust {tag}",
                billing_email=f"billing-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            user = User.objects.create_user(
                email=f"owner-{tag}@labops.internal",
                full_name=f"Doc Owner {tag}",
                password=f"DocOwnerPass!{tag}",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
        self._cleanup_tenants.append(tenant.id)
        self._cleanup_users.append(user.id)
        with tenant_context(tenant.id):
            seeded = seed_tenant_default_roles(tenant.id)
            membership = Membership.objects.create(
                tenant_id=tenant.id,
                user_id=user.id,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=membership.id,
                role_id=seeded.owner_role.id,
            )

        with platform_admin_db_context():
            tokens = _create_session_for_user(
                user=user,
                tenant_id=tenant.id,
                membership=membership,
                mfa_verified_at=timezone.now(),
                ip_address="127.0.0.1",
                user_agent="pytest-pg16",
            )
        client = APIClient()
        client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
        return tenant, membership, client

    def test_documents_force_rls_magic_quarantine_and_cross_tenant_404(self) -> None:
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            connections, expected_test_db_name=expected_db
        )
        self._cleanup_tenants: list[uuid.UUID] = []
        self._cleanup_users: list[uuid.UUID] = []

        tenant_a, _, client_a = self._bootstrap_member("doc-a")
        tenant_b, member_b, client_b = self._bootstrap_member("doc-b")

        # 1. Fail-closed outside tenant context + cross-tenant composite FK rejection
        with pytest.raises(TenantContextMissingError):
            FileRecord.objects.count()

        with (
            tenant_context(tenant_a.id),
            pytest.raises(DatabaseError),
            connections["default"].cursor() as cur,
        ):
            cur.execute(
                """
                    INSERT INTO file_records (
                        id, tenant_id, module, original_filename, s3_key,
                        mime_type, size_bytes, sha256_checksum, upload_status,
                        scan_status, uploaded_by_membership_id, created_at
                    ) VALUES (
                        %s, %s, 'billing', 'fk.pdf', %s, 'application/pdf', 100,
                        '', 'PENDING_UPLOAD', 'PENDING', %s, now()
                    );
                    """,
                [
                    str(generate_uuid7()),
                    str(tenant_a.id),
                    f"tenants/{tenant_a.id}/billing/x/{generate_uuid7()}_fk.pdf",
                    str(member_b.id),
                ],
            )

        # 2. Presign -> Confirm valid PDF -> Download URL -> Cross-tenant 404 isolation
        s3_mock = MagicMock()
        s3_mock.generate_presigned_url.side_effect = [
            "https://s3.local/put",
            "https://s3.local/get",
            "https://s3.local/put2",
        ]
        cfg = ObjectStorageConfig(
            bucket_name="pg16-test-bucket",
            region="ap-south-1",
            endpoint_url="",
            access_key_id="AKIA_PG16",
            secret_access_key="SECRET_PG16",
        )
        with (
            override_settings(MALWARE_SCAN_ENABLED=False),
            patch(
                "apps.documents.services.get_object_storage_config", return_value=cfg
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        ):
            r_presign = client_a.post(
                "/api/v1/documents/upload-url/",
                {
                    "original_filename": "receipt.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 18,
                    "module": "billing",
                    "resource_type": "payments",
                },
                format="json",
            )
            assert r_presign.status_code == 201
            fid = r_presign.json()["file_record_id"]

            s3_mock.head_object.return_value = {"ContentLength": 18}
            s3_mock.get_object.return_value = {"Body": io.BytesIO(b"%PDF-1.7\nvalid\n")}
            r_confirm = client_a.post(f"/api/v1/documents/{fid}/confirm/")
            assert r_confirm.status_code == 200
            assert r_confirm.json()["upload_status"] == FileUploadStatus.AVAILABLE

            r_dl = client_a.get(f"/api/v1/documents/{fid}/download-url/")
            assert r_dl.status_code == 200
            assert r_dl.json()["download_url"] == "https://s3.local/get"

            # Cross-tenant client B receives uniform 404 on Tenant A document ID
            assert (
                client_b.get(f"/api/v1/documents/{fid}/download-url/").status_code
                == 404
            )
            assert client_b.post(f"/api/v1/documents/{fid}/confirm/").status_code == 404

            # Spoofed .exe renamed .pdf transitions to QUARANTINED -> 415
            r_spoof = client_a.post(
                "/api/v1/documents/upload-url/",
                {
                    "original_filename": "malware.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 12,
                    "module": "billing",
                    "resource_type": "payments",
                },
                format="json",
            )
            assert r_spoof.status_code == 201
            fid_bad = r_spoof.json()["file_record_id"]
            s3_mock.head_object.return_value = {"ContentLength": 12}
            s3_mock.get_object.return_value = {"Body": io.BytesIO(b"MZ\x90\x00evil!")}
            r_bad_confirm = client_a.post(f"/api/v1/documents/{fid_bad}/confirm/")
            assert r_bad_confirm.status_code == 415

        with tenant_context(tenant_a.id):
            bad_rec = FileRecord.objects.get(id=fid_bad)
            assert bad_rec.upload_status == FileUploadStatus.QUARANTINED
