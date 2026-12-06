"""Offline unit, validator, S3 presign, AV & view RBAC tests for M3.2 Documents."""

from __future__ import annotations

import hashlib
import io
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.core.exceptions import (
    FileTooLargeError,
    LabOpsAPIError,
    PermissionDeniedDomainError,
    QuotaExceededError,
    ServiceUnavailableDomainError,
    UnsupportedFileTypeError,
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
from apps.core.storage import ObjectStorageConfig
from apps.core.tenancy import TenantContextMissingError
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.documents.services import (
    assert_caller_module_permission,
    confirm_uploaded_document,
    create_download_url,
    create_presigned_upload,
    get_tenant_storage_usage_bytes,
    scan_stream_with_clamav,
    store_generated_file,
)
from apps.documents.tasks import cleanup_stale_pending_uploads, scan_uploaded_document
from apps.documents.validators import (
    inspect_stream_and_checksum,
    normalize_resource_type,
    sanitize_filename,
    validate_upload_metadata,
    verify_magic_bytes,
)
from apps.documents.views import (
    DocumentConfirmView,
    DocumentDownloadUrlView,
    DocumentUploadUrlView,
)


class _QuotaRejectingProvider(CommercialQuotaProvider):
    def check_and_reserve_quota(
        self,
        *,
        tenant_id: uuid.UUID,
        entitlement_key: str,
        requested_delta: int = 1,
        lock_for_update: bool = True,
        verify_within_limit: bool = False,
        allow_write_restricted: bool = False,
    ) -> None:
        del (
            tenant_id,
            entitlement_key,
            requested_delta,
            lock_for_update,
            verify_within_limit,
            allow_write_restricted,
        )
        raise QuotaExceededError("Storage limit reached.")

    def get_subscription_state(
        self, *, tenant_id: uuid.UUID
    ) -> SubscriptionAccessState | None:
        del tenant_id
        return SubscriptionAccessState(
            status="EXPIRED_RESTRICTED", is_write_restricted=True
        )


def _s3_cfg() -> ObjectStorageConfig:
    return ObjectStorageConfig(
        bucket_name="labops-private-test",
        region="ap-south-1",
        endpoint_url="",
        access_key_id="AKIA_TEST",
        secret_access_key="SECRET_TEST",
    )


def _make_auth_request(
    *,
    method: str,
    path: str,
    data: dict[str, object] | None = None,
    permissions: frozenset[str] = frozenset({"billing.subscription.manage"}),
) -> tuple[object, uuid.UUID, uuid.UUID]:
    factory = APIRequestFactory()
    fn = getattr(factory, method.lower())
    raw_req = fn(path, data or {}, format="json")
    tenant_id = generate_uuid7()
    membership_id = generate_uuid7()
    user_id = generate_uuid7()
    user = SimpleNamespace(
        id=user_id,
        is_authenticated=True,
        is_platform_admin=False,
        mfa_enabled=True,
        status="ACTIVE",
    )
    membership = SimpleNamespace(
        id=membership_id,
        tenant_id=tenant_id,
        status="ACTIVE",
        scope_level="TENANT",
        scoped_campus_ids=[],
        scoped_department_ids=[],
        primary_campus_id=None,
        primary_department_id=None,
        permission_version=1,
    )
    bind_verified_request_context(
        raw_req,
        tenant_id=tenant_id,
        user=user,
        membership=membership,
        mfa_verified=True,
    )
    force_authenticate(raw_req, user=user)
    raw_req.labops_rbac = SimpleNamespace(permissions=permissions)
    raw_req.labops_membership = membership
    return raw_req, tenant_id, membership_id


@pytest.mark.unit
def test_validators_block_svg_exe_traversal_and_magic_spoofing() -> None:
    """Reject .svg, .exe, HTML, oversized uploads, and spoofed magic signatures."""
    safe_name, ext = sanitize_filename("../../evil folder/Lab Report (2026)!.pdf")
    assert safe_name == "Lab_Report_2026.pdf"
    assert ext == ".pdf"

    for dangerous in ("xss.svg", "payload.exe", "page.html", "script.js", "noext"):
        with pytest.raises(UnsupportedFileTypeError):
            sanitize_filename(dangerous)

    with pytest.raises(ValidationDomainError):
        normalize_resource_type("../bad path!")
    assert normalize_resource_type("payment proof") == "payment_proof"

    with pytest.raises(UnsupportedFileTypeError):
        validate_upload_metadata(
            original_filename="photo.png",
            mime_type="application/pdf",
            size_bytes=100,
        )
    with pytest.raises(FileTooLargeError):
        validate_upload_metadata(
            original_filename="huge.png",
            mime_type="image/png",
            size_bytes=11 * 1024 * 1024,
        )

    assert verify_magic_bytes(".pdf", b"%PDF-1.7\n")[0] is True
    assert verify_magic_bytes(".pdf", b"MZ\x90\x00spoofed exe")[0] is False
    assert verify_magic_bytes(".png", b"\x89PNG\r\n\x1a\n\x00")[0] is True
    assert verify_magic_bytes(".jpg", b"\xff\xd8\xff\xe0")[0] is True
    assert verify_magic_bytes(".webp", b"RIFF1234WEBP")[0] is True
    assert verify_magic_bytes(".webp", b"RIFF1234AVI ")[0] is False
    assert verify_magic_bytes(".docx", b"PK\x03\x04doc")[0] is True
    assert verify_magic_bytes(".csv", b"col1,col2\n1,2\n")[0] is True
    assert verify_magic_bytes(".csv", b"<svg onload=alert(1)>")[0] is False
    assert verify_magic_bytes(".csv", b"\x00binary")[0] is False
    assert verify_magic_bytes(".bin", b"abc")[0] is False

    ok, _, sz, digest = inspect_stream_and_checksum(
        io.BytesIO(b"%PDF-1.7 test"), extension=".pdf", max_bytes=1024
    )
    assert ok is True
    assert sz == 13
    assert digest == hashlib.sha256(b"%PDF-1.7 test").hexdigest()


@pytest.mark.unit
def test_file_record_fail_closed_model_guards() -> None:
    """Verify FileRecord enforces context binding cleanly offline."""
    tid = generate_uuid7()
    rec = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.BILLING,
        original_filename="inv.pdf",
        s3_key=f"tenants/{tid}/billing/inv/1_inv.pdf",
        mime_type="application/pdf",
        size_bytes=42,
    )
    assert "billing/inv.pdf" in str(rec)
    with pytest.raises(TenantContextMissingError):
        rec.save()
    with pytest.raises(TenantContextMissingError):
        rec.delete()


@pytest.mark.unit
def test_presign_confirm_download_and_storage_unconfigured() -> None:
    """Verify full two-step pipeline, spoof quarantine, and download headers."""
    tid = generate_uuid7()
    mid = generate_uuid7()
    uid = generate_uuid7()

    with (
        patch("apps.documents.services.active_tenant_id", return_value=tid),
        patch(
            "apps.documents.services.get_object_storage_config",
            return_value=ObjectStorageConfig("", "ap-south-1", "", "", ""),
        ),
        pytest.raises(ServiceUnavailableDomainError),
    ):
        create_presigned_upload(
            tenant_id=tid,
            module=DocumentModule.BILLING,
            resource_type="receipts",
            original_filename="utr.pdf",
            mime_type="application/pdf",
            size_bytes=1024,
            uploaded_by_membership_id=mid,
            caller_permissions=frozenset({"billing.subscription.manage"}),
        )

    s3_mock = MagicMock()
    s3_mock.generate_presigned_url.side_effect = [
        "https://s3.example/put-signed",
        "https://s3.example/get-signed",
    ]
    atomic_cm = MagicMock()
    atomic_cm.__enter__ = MagicMock(return_value=None)
    atomic_cm.__exit__ = MagicMock(return_value=False)

    created_rec = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.BILLING,
        original_filename="utr.pdf",
        s3_key=f"tenants/{tid}/billing/receipts/utr.pdf",
        mime_type="application/pdf",
        size_bytes=1024,
        upload_status=FileUploadStatus.PENDING_UPLOAD,
        scan_status=FileScanStatus.PENDING,
        uploaded_by_membership_id=mid,
    )

    with (
        patch("apps.documents.services.active_tenant_id", return_value=tid),
        patch("apps.documents.services.assert_entitlement_quota"),
        patch("apps.documents.services.resolve_subscription_state", return_value=None),
        patch(
            "apps.documents.services.get_object_storage_config", return_value=_s3_cfg()
        ),
        patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        patch("apps.documents.services.transaction.atomic", return_value=atomic_cm),
        patch("apps.documents.services.FileRecord.objects") as mock_mgr,
        patch("apps.documents.services.AuditService.log_tenant_event") as mock_aud,
    ):
        mock_mgr.create.return_value = created_rec
        res = create_presigned_upload(
            tenant_id=tid,
            module=DocumentModule.BILLING,
            resource_type="receipts",
            original_filename="utr.pdf",
            mime_type="application/pdf",
            size_bytes=1024,
            uploaded_by_membership_id=mid,
            caller_permissions=frozenset({"billing.subscription.manage"}),
            actor_user_id=uid,
        )
        assert res.upload_url == "https://s3.example/put-signed"
        assert res.headers["Content-Type"] == "application/pdf"
        mock_aud.assert_called_once()

    # Confirm step: spoofed EXE payload gets quarantined & returns 415
    s3_mock.head_object.return_value = {"ContentLength": 16}
    s3_mock.get_object.return_value = {"Body": io.BytesIO(b"MZ\x90\x00bad payload!")}
    qs_lock = MagicMock()
    qs_lock.select_for_update.return_value.filter.return_value.first.return_value = (
        created_rec
    )
    with (
        patch("apps.documents.services.active_tenant_id", return_value=tid),
        patch("apps.documents.services.assert_entitlement_quota"),
        patch("apps.documents.services.resolve_subscription_state", return_value=None),
        patch(
            "apps.documents.services.get_object_storage_config", return_value=_s3_cfg()
        ),
        patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        patch("apps.documents.services.transaction.atomic", return_value=atomic_cm),
        patch("apps.documents.services.FileRecord.objects") as mock_mgr,
        patch.object(created_rec, "save"),
        patch("apps.documents.services.AuditService.log_tenant_event"),
        pytest.raises(UnsupportedFileTypeError),
    ):
        mock_mgr.filter.return_value.first.return_value = created_rec
        confirm_uploaded_document(
            tenant_id=tid,
            file_record_id=created_rec.id,
            caller_membership_id=mid,
            caller_permissions=frozenset({"billing.subscription.manage"}),
            actor_user_id=uid,
        )
    assert created_rec.upload_status == FileUploadStatus.QUARANTINED
    assert created_rec.scan_status == FileScanStatus.INFECTED

    # Attempting download on quarantined file raises 403 DOCUMENT_QUARANTINED
    with (
        patch("apps.documents.services.active_tenant_id", return_value=tid),
        patch("apps.documents.services.FileRecord.objects") as mock_mgr,
        pytest.raises(LabOpsAPIError, match="quarantined"),
    ):
        mock_mgr.filter.return_value.first.return_value = created_rec
        create_download_url(
            tenant_id=tid,
            file_record_id=created_rec.id,
            caller_permissions=frozenset({"billing.subscription.view"}),
        )

    # Confirm valid PDF when AV disabled -> AVAILABLE + SKIPPED -> download 60-300s
    created_rec.upload_status = FileUploadStatus.PENDING_UPLOAD
    created_rec.scan_status = FileScanStatus.PENDING
    s3_mock.get_object.return_value = {"Body": io.BytesIO(b"%PDF-1.7 valid pdf")}
    with (
        override_settings(MALWARE_SCAN_ENABLED=False),
        patch("apps.documents.services.active_tenant_id", return_value=tid),
        patch(
            "apps.documents.services.get_object_storage_config", return_value=_s3_cfg()
        ),
        patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        patch("apps.documents.services.transaction.atomic", return_value=atomic_cm),
        patch("apps.documents.services.FileRecord.objects") as mock_mgr,
        patch.object(created_rec, "save"),
        patch("apps.documents.services.AuditService.log_tenant_event"),
    ):
        mock_mgr.filter.return_value.first.return_value = created_rec
        mock_mgr.select_for_update.return_value = qs_lock.select_for_update.return_value
        confirmed = confirm_uploaded_document(
            tenant_id=tid,
            file_record_id=created_rec.id,
            caller_membership_id=mid,
            caller_permissions=frozenset({"billing.subscription.manage"}),
        )
    assert confirmed.upload_status == FileUploadStatus.AVAILABLE
    assert confirmed.scan_status == FileScanStatus.SKIPPED

    with (
        patch("apps.documents.services.active_tenant_id", return_value=tid),
        patch("apps.documents.services.assert_entitlement_quota"),
        patch("apps.documents.services.resolve_subscription_state", return_value=None),
        patch(
            "apps.documents.services.get_object_storage_config", return_value=_s3_cfg()
        ),
        patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        patch("apps.documents.services.FileRecord.objects") as mock_mgr,
    ):
        mock_mgr.filter.return_value.first.return_value = created_rec
        dl = create_download_url(
            tenant_id=tid,
            file_record_id=created_rec.id,
            caller_permissions=frozenset({"billing.subscription.view"}),
            expires_in=999,  # clamped to <= 300s
        )
    assert dl.download_url == "https://s3.example/get-signed"
    assert dl.expires_in == 300
    get_params = s3_mock.generate_presigned_url.call_args.kwargs["Params"]
    assert get_params["ResponseContentDisposition"] == 'attachment; filename="utr.pdf"'


@pytest.mark.unit
def test_views_rbac_quota_exemption_and_error_branches() -> None:
    """Verify views, RBAC checks, quota provider & restricted subscription behavior."""
    req_denied, _, _ = _make_auth_request(
        method="POST",
        path="/api/v1/documents/upload-url/",
        data={
            "original_filename": "utr.pdf",
            "mime_type": "application/pdf",
            "size_bytes": 500,
            "module": "labops",
            "resource_type": "asset",
        },
        permissions=frozenset({"billing.subscription.view"}),
    )
    with patch(
        "apps.permissions.evaluator.TenantWorkspaceMemberRequired.has_permission",
        return_value=True,
    ):
        resp = DocumentUploadUrlView.as_view()(req_denied)
    assert resp.status_code == 403

    prev_provider = get_commercial_quota_provider()
    register_commercial_quota_provider(_QuotaRejectingProvider())
    try:
        # Operational labops upload rejected with 403 SUBSCRIPTION_EXPIRED
        req_exp, _, _ = _make_auth_request(
            method="POST",
            path="/api/v1/documents/upload-url/",
            data={
                "original_filename": "manual.pdf",
                "mime_type": "application/pdf",
                "size_bytes": 500,
                "module": "labops",
                "resource_type": "asset",
            },
            permissions=frozenset({"labops.assets.create"}),
        )
        with patch(
            "apps.permissions.evaluator.TenantWorkspaceMemberRequired.has_permission",
            return_value=True,
        ):
            resp_exp = DocumentUploadUrlView.as_view()(req_exp)
        assert resp_exp.status_code == 403
        assert resp_exp.data["error"]["code"] == "SUBSCRIPTION_EXPIRED"

        # Billing upload is exempt from restriction, hits quota check (403)
        req_quota, _, _ = _make_auth_request(
            method="POST",
            path="/api/v1/documents/upload-url/",
            data={
                "original_filename": "utr.pdf",
                "mime_type": "application/pdf",
                "size_bytes": 500,
                "module": "billing",
                "resource_type": "payments",
            },
            permissions=frozenset({"billing.subscription.manage"}),
        )
        with (
            patch(
                "apps.permissions.evaluator.TenantWorkspaceMemberRequired"
                ".has_permission",
                return_value=True,
            ),
            patch("apps.documents.views.enforce_rate_limit"),
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=MagicMock()),
            patch("apps.documents.services.transaction.atomic"),
            patch("apps.documents.services.active_tenant_id") as mock_tid,
        ):
            mock_tid.return_value = req_quota.labops_membership.tenant_id
            resp_q = DocumentUploadUrlView.as_view()(req_quota)
        assert resp_q.status_code == 403
        assert resp_q.data["error"]["code"] == "QUOTA_EXCEEDED"
    finally:
        register_commercial_quota_provider(prev_provider)

    # Confirm & download views
    fid = generate_uuid7()
    req_conf, tid, _ = _make_auth_request(
        method="POST",
        path=f"/api/v1/documents/{fid}/confirm/",
        permissions=frozenset({"billing.subscription.manage"}),
    )
    mock_rec = FileRecord(
        id=fid,
        tenant_id=tid,
        module=DocumentModule.BILLING,
        original_filename="utr.pdf",
        s3_key=f"tenants/{tid}/billing/p/utr.pdf",
        mime_type="application/pdf",
        size_bytes=200,
        upload_status=FileUploadStatus.AVAILABLE,
        scan_status=FileScanStatus.SKIPPED,
    )
    with (
        patch(
            "apps.permissions.evaluator.TenantWorkspaceMemberRequired.has_permission",
            return_value=True,
        ),
        patch("apps.documents.views.confirm_uploaded_document", return_value=mock_rec),
    ):
        resp_c = DocumentConfirmView.as_view()(req_conf, file_id=str(fid))
    assert resp_c.status_code == 200
    assert resp_c.data["upload_status"] == "AVAILABLE"

    req_dl, tid_dl, _ = _make_auth_request(
        method="GET",
        path=f"/api/v1/documents/{fid}/download-url/?expires_in=150",
        permissions=frozenset({"billing.subscription.view"}),
    )
    mock_rec.tenant_id = tid_dl
    with (
        patch(
            "apps.permissions.evaluator.TenantWorkspaceMemberRequired.has_permission",
            return_value=True,
        ),
        patch(
            "apps.documents.views.create_download_url",
            return_value=MagicMock(
                file_record=mock_rec,
                download_url="https://s3.example/dl",
                expires_in=150,
            ),
        ),
    ):
        resp_d = DocumentDownloadUrlView.as_view()(req_dl, file_id=str(fid))
    assert resp_d.status_code == 200
    assert resp_d.data["download_url"] == "https://s3.example/dl"

    # Helper checks
    with pytest.raises(PermissionDeniedDomainError):
        assert_caller_module_permission(
            module="billing",
            caller_permissions=frozenset({"labops.assets.view"}),
            write=True,
        )
    with pytest.raises(ValidationDomainError):
        assert_caller_module_permission(
            module="unknown", caller_permissions=frozenset(), write=False
        )


@pytest.mark.unit
def test_clamav_scan_task_store_generated_and_cleanup() -> None:
    """Cover ClamAV TCP INSTREAM helper, async AV tasks, cleanup & generated files."""
    sock_mock = MagicMock()
    sock_mock.__enter__ = MagicMock(return_value=sock_mock)
    sock_mock.__exit__ = MagicMock(return_value=False)
    sock_mock.recv.return_value = b"stream: OK\n"

    with (
        override_settings(CLAMAV_HOST="clamav.internal", CLAMAV_PORT=3310),
        patch(
            "apps.documents.services.socket.create_connection", return_value=sock_mock
        ),
    ):
        clean, _ = scan_stream_with_clamav(b"%PDF-1.7 hello")
        assert clean is True

        sock_mock.recv.return_value = b"stream: Eicar-Test-Signature FOUND\n"
        clean2, msg2 = scan_stream_with_clamav(b"eicar")
        assert clean2 is False
        assert "FOUND" in msg2

    # store_generated_file puts bytes into S3 & saves CLEAN/AVAILABLE record
    s3_mock = MagicMock()
    tid = generate_uuid7()
    with (
        patch(
            "apps.documents.services.get_object_storage_config", return_value=_s3_cfg()
        ),
        patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        patch("apps.documents.services.active_tenant_id", return_value=tid),
        patch("apps.documents.services.FileRecord.objects") as mock_mgr,
    ):
        mock_mgr.create.side_effect = lambda **kw: FileRecord(**kw)
        gen = store_generated_file(
            tenant_id=tid,
            module=DocumentModule.BILLING,
            resource_type="invoices",
            original_filename="INV-001.pdf",
            mime_type="application/pdf",
            content=b"%PDF-1.4\n1 0 obj<<>>endobj\n",
        )
    assert gen.scan_status == FileScanStatus.CLEAN
    assert gen.upload_status == FileUploadStatus.AVAILABLE
    s3_mock.put_object.assert_called_once()

    # Fail-closed guard rejects missing context BEFORE S3 put_object (C05)
    s3_fail_mock = MagicMock()
    with (
        patch(
            "apps.documents.services.get_object_storage_config", return_value=_s3_cfg()
        ),
        patch("apps.documents.services.create_s3_client", return_value=s3_fail_mock),
        pytest.raises(TenantContextMissingError),
    ):
        store_generated_file(
            tenant_id=tid,
            module=DocumentModule.BILLING,
            resource_type="invoices",
            original_filename="INV-002.pdf",
            mime_type="application/pdf",
            content=b"%PDF-1.4\n1 0 obj<<>>endobj\n",
        )
    s3_fail_mock.put_object.assert_not_called()

    # scan_uploaded_document task + cleanup_stale_pending_uploads
    fid = generate_uuid7()
    rec = FileRecord(
        id=fid,
        tenant_id=tid,
        module=DocumentModule.REPORTS,
        original_filename="exp.csv",
        s3_key=f"tenants/{tid}/reports/exp/1_exp.csv",
        mime_type="text/csv",
        size_bytes=50,
        upload_status=FileUploadStatus.PENDING_UPLOAD,
    )
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)
    with (
        override_settings(MALWARE_SCAN_ENABLED=True),
        patch("apps.documents.tasks.tenant_context", return_value=tc_cm),
        patch("apps.documents.tasks.transaction.atomic", return_value=tc_cm),
        patch("apps.documents.tasks.get_object_storage_config", return_value=_s3_cfg()),
        patch("apps.documents.tasks.create_s3_client", return_value=s3_mock),
        patch(
            "apps.documents.tasks.scan_stream_with_clamav", return_value=(True, "ok")
        ),
        patch("apps.documents.tasks.AuditService.log_tenant_event"),
        patch("apps.documents.tasks.FileRecord.objects") as mock_mgr,
        patch.object(rec, "save"),
    ):
        s3_mock.get_object.return_value = {"Body": io.BytesIO(b"a,b\n1,2\n")}
        mock_mgr.filter.return_value.first.return_value = rec
        select_first = mock_mgr.select_for_update.return_value.filter.return_value.first
        select_first.return_value = rec
        outcome = scan_uploaded_document(str(tid), str(fid))
    assert outcome == "CLEAN"

    # Also test URL routing and ClamAV INFECTED -> QUARANTINED task branch
    from django.urls import resolve

    assert resolve("/api/v1/documents/upload-url/").view_name == "documents-upload-url"
    rec.upload_status = FileUploadStatus.PENDING_UPLOAD
    with (
        override_settings(MALWARE_SCAN_ENABLED=True),
        patch("apps.documents.tasks.tenant_context", return_value=tc_cm),
        patch("apps.documents.tasks.transaction.atomic", return_value=tc_cm),
        patch(
            "apps.documents.tasks.transaction.on_commit", side_effect=lambda fn: fn()
        ),
        patch("apps.documents.tasks.get_object_storage_config", return_value=_s3_cfg()),
        patch("apps.documents.tasks.create_s3_client", return_value=s3_mock),
        patch(
            "apps.documents.tasks.scan_stream_with_clamav",
            return_value=(False, "stream: Eicar FOUND"),
        ),
        patch("apps.documents.tasks.AuditService.log_tenant_event"),
        patch("apps.documents.tasks.FileRecord.objects") as mock_mgr,
        patch.object(rec, "save"),
    ):
        mock_mgr.filter.return_value.first.return_value = rec
        select_first_2 = (
            mock_mgr.select_for_update.return_value.filter.return_value.first
        )
        select_first_2.return_value = rec
        assert scan_uploaded_document(str(tid), str(fid)) == "QUARANTINED"

    # Stale upload cleanup task
    stale_row = {"id": fid, "tenant_id": tid, "s3_key": rec.s3_key}
    stale_rec = FileRecord(
        id=fid,
        tenant_id=tid,
        module=DocumentModule.REPORTS,
        original_filename="exp.csv",
        s3_key=rec.s3_key,
        mime_type="text/csv",
        size_bytes=10,
        upload_status=FileUploadStatus.PENDING_UPLOAD,
    )
    with (
        patch("apps.documents.tasks.platform_admin_db_context", return_value=tc_cm),
        patch("apps.documents.tasks.tenant_context", return_value=tc_cm),
        patch("apps.documents.tasks.transaction.atomic", return_value=tc_cm),
        patch(
            "apps.documents.tasks.transaction.on_commit", side_effect=lambda fn: fn()
        ),
        patch("apps.documents.tasks._delete_s3_object_safely") as mock_del_s3,
        patch("apps.documents.tasks.FileRecord.objects") as mock_mgr,
        patch.object(stale_rec, "save"),
    ):
        (
            mock_mgr.unscoped_for_admin.return_value.using.return_value.filter.return_value.values.return_value
        ) = [stale_row]
        mock_mgr.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            stale_rec
        )
        assert cleanup_stale_pending_uploads(24) == 1
        assert stale_rec.upload_status == FileUploadStatus.DELETED
        mock_del_s3.assert_called_once_with(rec.s3_key)
        assert timezone.now() - timedelta(hours=25) < timezone.now()

    # storage usage query + missing S3 head_object raises 400 ValidationDomainError
    with patch("apps.documents.services.FileRecord.objects") as mock_mgr:
        mock_mgr.filter.return_value.aggregate.return_value = {"total": 2048}
        assert get_tenant_storage_usage_bytes(tenant_id=tid) == 2048

    s3_mock.head_object.side_effect = ClientError(
        {"Error": {"Code": "NoSuchKey", "Message": "Not found"}}, "HeadObject"
    )
    rec.upload_status = FileUploadStatus.PENDING_UPLOAD
    with (
        patch("apps.documents.services.active_tenant_id", return_value=tid),
        patch("apps.documents.services.assert_entitlement_quota"),
        patch("apps.documents.services.resolve_subscription_state", return_value=None),
        patch(
            "apps.documents.services.get_object_storage_config", return_value=_s3_cfg()
        ),
        patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        patch("apps.documents.services.FileRecord.objects") as mock_mgr,
        pytest.raises(ValidationDomainError, match="not been uploaded"),
    ):
        mock_mgr.filter.return_value.first.return_value = rec
        confirm_uploaded_document(
            tenant_id=tid,
            file_record_id=fid,
            caller_membership_id=uuid.UUID(int=1),
            caller_permissions=frozenset({"organization.exports.manage"}),
        )


@pytest.mark.unit
def test_documents_migration_sql_has_force_rls_and_fks() -> None:
    """Verify file_records migration sets Tier-3 FORCE RLS & composite FKs."""
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "apps"
        / "documents"
        / "migrations"
        / "0002_file_records_constraints_and_rls.py"
    )
    src = mig_path.read_text(encoding="utf-8")
    assert 'tenant_fk_runsql("file_records"' in src
    assert 'table_name="file_records"' in src
    assert 'tier3_rls_runsql("file_records")' in src
    assert "platform_admin_file_records_access" in src
