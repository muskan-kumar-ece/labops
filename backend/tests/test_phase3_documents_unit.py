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
    ResourceNotFoundDomainError,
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
    get_module_document_authorizer,
    get_tenant_storage_usage_bytes,
    read_available_file_bytes,
    register_module_document_authorizer,
    scan_stream_with_clamav,
    store_generated_file,
)
from apps.documents.tasks import (
    _iter_s3_body_chunks,
    cleanup_stale_pending_uploads,
    scan_uploaded_document,
)
from apps.documents.validators import (
    coerce_domain_uuid,
    inspect_stream_and_checksum,
    normalize_resource_type,
    sanitize_filename,
    validate_upload_metadata,
    verify_magic_bytes,
    verify_pdf_structure,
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


@pytest.mark.unit
def test_pdf_structural_completeness_and_validator_edge_cases() -> None:
    """Validate UUID coercion, metadata policy & PDF completeness."""
    for bad_name in ("", "   ", ".", ".."):
        with pytest.raises(ValidationDomainError):
            sanitize_filename(bad_name)

    parsed = coerce_domain_uuid(str(generate_uuid7()), field_label="file_id")
    assert isinstance(parsed, uuid.UUID)
    assert coerce_domain_uuid(parsed, field_label="file_id") == parsed
    for bad_uid in ("", "   ", 123, "not-a-uuid"):
        with pytest.raises(ValidationDomainError, match="valid UUID"):
            coerce_domain_uuid(bad_uid, field_label="file_id")

    with pytest.raises(UnsupportedFileTypeError):
        validate_upload_metadata(
            original_filename="archive.zip",
            mime_type="application/zip",
            size_bytes=512,
            allow_zip=False,
        )
    safe_zip, zip_mime, _ = validate_upload_metadata(
        original_filename="archive.zip",
        mime_type="application/zip",
        size_bytes=512,
        allow_zip=True,
    )
    assert safe_zip == "archive.zip" and zip_mime == "application/zip"
    with pytest.raises(ValidationDomainError, match="positive"):
        validate_upload_metadata(
            original_filename="doc.pdf",
            mime_type="application/pdf",
            size_bytes=0,
        )

    assert verify_magic_bytes(".pdf", b"")[0] is False
    assert verify_magic_bytes(".pdf", b"%PDF-9.9 bogus")[0] is False
    assert verify_magic_bytes(".png", b"NOTPNG123456")[0] is False
    assert verify_magic_bytes(".jpg", b"NOTJPEG")[0] is False
    assert verify_magic_bytes(".docx", b"NOTZIP")[0] is False
    assert verify_magic_bytes(".csv", b"%PDF-1.7 embedded")[0] is False
    assert verify_magic_bytes(".csv", b"col\ncaf\xe9\n")[0] is True

    # Complete PDF structure check across >64KB chunk boundary
    padding = b"%" + (b"x" * 70000) + b"\n"
    complete_pdf = (
        b"%PDF-1.7\n" + padding + b"1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
    )
    ok_pdf, msg_pdf, total_len, checksum = inspect_stream_and_checksum(
        io.BytesIO(complete_pdf),
        extension=".pdf",
        max_bytes=len(complete_pdf) + 100,
        require_complete_pdf=True,
    )
    assert ok_pdf is True, msg_pdf
    assert total_len == len(complete_pdf)
    assert checksum == hashlib.sha256(complete_pdf).hexdigest()

    assert (
        verify_pdf_structure(
            head_bytes=b"bad",
            tail_bytes=b"%%EOF",
            last_obj_pos=0,
            last_endobj_pos=10,
        )[0]
        is False
    )
    assert (
        verify_pdf_structure(
            head_bytes=b"%PDF-1.7\n%%EOF",
            tail_bytes=b"%%EOF",
            last_obj_pos=-1,
            last_endobj_pos=-1,
        )[0]
        is False
    )
    assert (
        verify_pdf_structure(
            head_bytes=b"%PDF-1.7\n1 0 obj\n",
            tail_bytes=b"endobj\n1 0 obj\n%%EOF",
            last_obj_pos=50,
            last_endobj_pos=10,
        )[0]
        is False
    )
    assert (
        verify_pdf_structure(
            head_bytes=b"%PDF-1.7\n1 0 obj<<>>endobj",
            tail_bytes=b"1 0 obj<<>>endobj",
            last_obj_pos=10,
            last_endobj_pos=20,
        )[0]
        is False
    )
    assert (
        verify_pdf_structure(
            head_bytes=b"%PDF-1.7\n1 0 obj<<>>endobj\n%%EOFpayload",
            tail_bytes=b"%%EOF<script>x</script>",
            last_obj_pos=10,
            last_endobj_pos=20,
        )[0]
        is False
    )

    with pytest.raises(FileTooLargeError):
        inspect_stream_and_checksum(
            io.BytesIO(b"%PDF-1.7 " + b"A" * 100),
            extension=".pdf",
            max_bytes=16,
        )


@pytest.mark.unit
def test_document_authorizer_industryops_confirm_and_read_bytes() -> None:
    """Verify authorizer hooks, IndustryOps PDF gates & S3 read bounds."""
    from django.db import models

    with pytest.raises(ValueError, match="Unsupported document module"):
        register_module_document_authorizer(module="unknown", authorizer=None)
    with pytest.raises(TypeError, match="callable"):
        register_module_document_authorizer(
            module=DocumentModule.REPORTS,
            authorizer="invalid",  # type: ignore[arg-type]
        )

    tid = generate_uuid7()
    mid = generate_uuid7()
    other_mid = generate_uuid7()
    rid = generate_uuid7()
    captured_contexts: list[object] = []

    def _auth_hook(auth_ctx: object) -> None:
        captured_contexts.append(auth_ctx)

    prev_ind = get_module_document_authorizer(DocumentModule.INDUSTRYOPS)
    register_module_document_authorizer(
        module=DocumentModule.INDUSTRYOPS, authorizer=_auth_hook
    )
    try:
        # Presign failure guards
        with pytest.raises(TenantContextMissingError):
            create_presigned_upload(
                tenant_id=tid,
                module=DocumentModule.BILLING,
                resource_type="receipts",
                original_filename="utr.pdf",
                mime_type="application/pdf",
                size_bytes=100,
                uploaded_by_membership_id=mid,
            )
        with (
            patch("apps.documents.services.active_tenant_id", return_value=tid),
            pytest.raises(ValidationDomainError, match="Unsupported document module"),
        ):
            create_presigned_upload(
                tenant_id=tid,
                module="bogus",
                resource_type="receipts",
                original_filename="utr.pdf",
                mime_type="application/pdf",
                size_bytes=100,
                uploaded_by_membership_id=mid,
                trusted_internal=True,
            )
        with (
            patch("apps.documents.services.active_tenant_id", return_value=tid),
            pytest.raises(PermissionDeniedDomainError, match="RBAC permissions"),
        ):
            create_presigned_upload(
                tenant_id=tid,
                module=DocumentModule.INDUSTRYOPS,
                resource_type="mous",
                original_filename="mou.pdf",
                mime_type="application/pdf",
                size_bytes=100,
                uploaded_by_membership_id=mid,
                caller_permissions=None,
            )

        # Authorizer receives resource_id on upload presign & audit records it
        s3_mock = MagicMock()
        s3_mock.generate_presigned_url.return_value = "https://s3.example/ind-put"
        atomic_cm = MagicMock()
        atomic_cm.__enter__ = MagicMock(return_value=None)
        atomic_cm.__exit__ = MagicMock(return_value=False)
        ind_rec = FileRecord(
            id=generate_uuid7(),
            tenant_id=tid,
            module=DocumentModule.INDUSTRYOPS,
            original_filename="mou.pdf",
            s3_key=f"tenants/{tid}/industryops/mou/{generate_uuid7()}_mou.pdf",
            mime_type="application/pdf",
            size_bytes=512,
            upload_status=FileUploadStatus.PENDING_UPLOAD,
            scan_status=FileScanStatus.PENDING,
            uploaded_by_membership_id=mid,
        )
        with (
            patch("apps.documents.services.active_tenant_id", return_value=tid),
            patch("apps.documents.services.assert_entitlement_quota"),
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
            patch("apps.documents.services.transaction.atomic", return_value=atomic_cm),
            patch("apps.documents.services.FileRecord.objects") as mock_fm,
            patch("apps.documents.services.AuditService.log_tenant_event") as mock_aud,
        ):
            mock_fm.create.return_value = ind_rec
            create_presigned_upload(
                tenant_id=tid,
                module=DocumentModule.INDUSTRYOPS,
                resource_type="mou",
                resource_id=rid,
                original_filename="mou.pdf",
                mime_type="application/pdf",
                size_bytes=512,
                uploaded_by_membership_id=mid,
                caller_permissions=frozenset({"industryops.mous.manage"}),
            )
            assert mock_aud.call_args.kwargs["changes"]["resource_id"] == str(rid)
            assert len(captured_contexts) == 1

        # confirm_uploaded_document fail-closed checks
        with pytest.raises(TenantContextMissingError):
            confirm_uploaded_document(
                tenant_id=None,  # type: ignore[arg-type]
                file_record_id=ind_rec.id,
                caller_membership_id=mid,
                caller_permissions=frozenset({"industryops.mous.manage"}),
            )
        with (
            patch(
                "apps.documents.services.active_tenant_id",
                return_value=generate_uuid7(),
            ),
            pytest.raises(TenantContextMissingError),
        ):
            confirm_uploaded_document(
                tenant_id=tid,
                file_record_id=ind_rec.id,
                caller_membership_id=mid,
                caller_permissions=frozenset({"industryops.mous.manage"}),
            )

        wrong_tenant_rec = FileRecord(
            id=ind_rec.id,
            tenant_id=generate_uuid7(),
            module=DocumentModule.INDUSTRYOPS,
            original_filename="mou.pdf",
            s3_key=ind_rec.s3_key,
            mime_type="application/pdf",
            size_bytes=512,
            uploaded_by_membership_id=mid,
        )
        with (
            patch("apps.documents.services.active_tenant_id", return_value=tid),
            patch("apps.documents.services.FileRecord.objects") as mock_fm,
            pytest.raises(PermissionDeniedDomainError, match="active tenant"),
        ):
            mock_fm.filter.return_value.first.return_value = wrong_tenant_rec
            confirm_uploaded_document(
                tenant_id=tid,
                file_record_id=ind_rec.id,
                caller_membership_id=mid,
                caller_permissions=frozenset({"industryops.mous.manage"}),
            )

        with (
            patch("apps.documents.services.active_tenant_id", return_value=tid),
            patch(
                "apps.documents.services.resolve_subscription_state", return_value=None
            ),
            patch("apps.documents.services.FileRecord.objects") as mock_fm,
        ):
            mock_fm.filter.return_value.first.return_value = ind_rec
            with pytest.raises(PermissionDeniedDomainError, match="membership context"):
                confirm_uploaded_document(
                    tenant_id=tid,
                    file_record_id=ind_rec.id,
                    caller_membership_id=None,  # type: ignore[arg-type]
                    caller_permissions=frozenset({"industryops.mous.manage"}),
                )
            with pytest.raises(
                PermissionDeniedDomainError, match="initiating uploader"
            ):
                confirm_uploaded_document(
                    tenant_id=tid,
                    file_record_id=ind_rec.id,
                    caller_membership_id=other_mid,
                    caller_permissions=frozenset({"industryops.mous.manage"}),
                )
            ind_rec.uploaded_by_membership_id = None
            with pytest.raises(
                PermissionDeniedDomainError, match="initiating uploader"
            ):
                confirm_uploaded_document(
                    tenant_id=tid,
                    file_record_id=ind_rec.id,
                    caller_membership_id=mid,
                    caller_permissions=frozenset({"industryops.mous.manage"}),
                )
            ind_rec.uploaded_by_membership_id = mid

            register_module_document_authorizer(
                module=DocumentModule.INDUSTRYOPS, authorizer=None
            )
            with pytest.raises(PermissionDeniedDomainError, match="not registered"):
                create_presigned_upload(
                    tenant_id=tid,
                    module=DocumentModule.INDUSTRYOPS,
                    resource_type="company",
                    original_filename="company.pdf",
                    mime_type="application/pdf",
                    size_bytes=512,
                    uploaded_by_membership_id=mid,
                    caller_permissions=frozenset({"industryops.companies.manage"}),
                )
            with pytest.raises(PermissionDeniedDomainError, match="not registered"):
                confirm_uploaded_document(
                    tenant_id=tid,
                    file_record_id=ind_rec.id,
                    caller_membership_id=mid,
                    caller_permissions=frozenset({"industryops.mous.manage"}),
                )
            register_module_document_authorizer(
                module=DocumentModule.INDUSTRYOPS, authorizer=_auth_hook
            )

        # confirm_uploaded_document S3 / PDF completeness / ETag / quota / AV paths
        with (
            patch("apps.documents.services.active_tenant_id", return_value=tid),
            patch(
                "apps.documents.services.resolve_subscription_state", return_value=None
            ),
            patch("apps.documents.services.FileRecord.objects") as mock_fm,
        ):
            mock_fm.filter.return_value.first.return_value = ind_rec

            ind_rec.upload_status = FileUploadStatus.AVAILABLE
            assert (
                confirm_uploaded_document(
                    tenant_id=tid,
                    file_record_id=ind_rec.id,
                    caller_membership_id=mid,
                    caller_permissions=frozenset({"industryops.mous.manage"}),
                )
                is ind_rec
            )
            ind_rec.upload_status = FileUploadStatus.QUARANTINED
            with pytest.raises(LabOpsAPIError, match="cannot be confirmed"):
                confirm_uploaded_document(
                    tenant_id=tid,
                    file_record_id=ind_rec.id,
                    caller_membership_id=mid,
                    caller_permissions=frozenset({"industryops.mous.manage"}),
                )
            ind_rec.upload_status = FileUploadStatus.PENDING_UPLOAD

        # S3 head_object failures: 503 error, empty size, bad MIME, size overrun
        with (
            patch("apps.documents.services.active_tenant_id", return_value=tid),
            patch(
                "apps.documents.services.resolve_subscription_state", return_value=None
            ),
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
            patch("apps.documents.services.transaction.atomic", return_value=atomic_cm),
            patch("apps.documents.services.FileRecord.objects") as mock_fm,
            patch.object(ind_rec, "save"),
            patch("apps.documents.services.AuditService.log_tenant_event"),
        ):
            mock_fm.filter.return_value.first.return_value = ind_rec

            s3_mock.head_object.side_effect = ClientError(
                {"Error": {"Code": "InternalError", "Message": "S3 down"}}, "HeadObject"
            )
            with pytest.raises(ServiceUnavailableDomainError):
                confirm_uploaded_document(
                    tenant_id=tid,
                    file_record_id=ind_rec.id,
                    caller_membership_id=mid,
                    caller_permissions=frozenset({"industryops.mous.manage"}),
                )

            s3_mock.head_object.side_effect = None
            s3_mock.head_object.return_value = {"ContentLength": 0}
            with pytest.raises(ValidationDomainError, match="empty"):
                confirm_uploaded_document(
                    tenant_id=tid,
                    file_record_id=ind_rec.id,
                    caller_membership_id=mid,
                    caller_permissions=frozenset({"industryops.mous.manage"}),
                )

            # IndustryOps MoU PDF with spoofed Content-Type is quarantined & deleted
            s3_mock.head_object.return_value = {
                "ContentLength": 100,
                "ContentType": "text/html",
            }
            with pytest.raises(UnsupportedFileTypeError, match="Content-Type"):
                confirm_uploaded_document(
                    tenant_id=tid,
                    file_record_id=ind_rec.id,
                    caller_membership_id=mid,
                    caller_permissions=frozenset({"industryops.mous.manage"}),
                )
            s3_mock.delete_object.assert_called()
            ind_rec.upload_status = FileUploadStatus.PENDING_UPLOAD

            # Size exceeding policy limit quarantines with FileTooLargeError
            s3_mock.head_object.return_value = {
                "ContentLength": 999 * 1024 * 1024,
                "ContentType": "application/pdf",
            }
            with pytest.raises(FileTooLargeError):
                confirm_uploaded_document(
                    tenant_id=tid,
                    file_record_id=ind_rec.id,
                    caller_membership_id=mid,
                    caller_permissions=frozenset({"industryops.mous.manage"}),
                )
            ind_rec.upload_status = FileUploadStatus.PENDING_UPLOAD

            # ETag change mid-confirmation raises 409 UPLOAD_CONFLICT
            s3_mock.head_object.return_value = {
                "ContentLength": 64,
                "ContentType": "application/pdf",
                "ETag": '"etag-1"',
            }
            s3_mock.get_object.return_value = {
                "ETag": '"etag-2"',
                "Body": io.BytesIO(b"%PDF-1.7\n1 0 obj<<>>endobj\n%%EOF\n"),
            }
            with pytest.raises(LabOpsAPIError, match="changed during verification"):
                confirm_uploaded_document(
                    tenant_id=tid,
                    file_record_id=ind_rec.id,
                    caller_membership_id=mid,
                    caller_permissions=frozenset({"industryops.mous.manage"}),
                )

            # Truncated PDF relative to ContentLength gets quarantined
            valid_pdf = b"%PDF-1.7\n1 0 obj<<>>endobj\n%%EOF\n"
            s3_mock.head_object.return_value = {
                "ContentLength": len(valid_pdf) + 50,
                "ContentType": "application/pdf",
                "ETag": '"etag-1"',
            }
            s3_mock.get_object.return_value = {
                "ETag": '"etag-1"',
                "Body": io.BytesIO(valid_pdf),
            }
            with pytest.raises(UnsupportedFileTypeError, match="truncated"):
                confirm_uploaded_document(
                    tenant_id=tid,
                    file_record_id=ind_rec.id,
                    caller_membership_id=mid,
                    caller_permissions=frozenset({"industryops.mous.manage"}),
                )
            ind_rec.upload_status = FileUploadStatus.PENDING_UPLOAD

            # Larger size_delta re-checks storage quota + AV_ENABLED=True queues AV scan
            big_pdf = (
                b"%PDF-1.7\n1 0 obj\n<< /Info ("
                + (b"x" * 700)
                + b") >>\nendobj\n%%EOF\n"
            )
            ind_rec.size_bytes = 100
            s3_mock.head_object.return_value = {
                "ContentLength": len(big_pdf),
                "ContentType": "application/pdf",
                "ETag": '"etag-ok"',
            }
            s3_mock.get_object.return_value = {
                "ETag": '"etag-ok"',
                "Body": io.BytesIO(big_pdf),
            }
            mock_fm.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                ind_rec
            )
            with (
                override_settings(MALWARE_SCAN_ENABLED=True),
                patch("apps.documents.services.assert_entitlement_quota") as m_q,
                patch(
                    "apps.documents.services.transaction.on_commit",
                    side_effect=lambda fn: fn(),
                ),
                patch(
                    "apps.documents.services.celery_app.send_task",
                    side_effect=RuntimeError("broker offline"),
                ),
            ):
                confirmed_av = confirm_uploaded_document(
                    tenant_id=tid,
                    file_record_id=ind_rec.id,
                    caller_membership_id=mid,
                    caller_permissions=frozenset({"industryops.mous.manage"}),
                )
                assert confirmed_av.upload_status == FileUploadStatus.PENDING_UPLOAD
                assert confirmed_av.scan_status == FileScanStatus.PENDING
                m_q.assert_called_once()
                assert m_q.call_args.kwargs["requested_delta"] == len(big_pdf) - 100

        # Non-IndustryOps authorizer invocation & download guards
        avail_ind_rec = FileRecord(
            id=generate_uuid7(),
            tenant_id=tid,
            module=DocumentModule.INDUSTRYOPS,
            original_filename="sow.pdf",
            s3_key=f"tenants/{tid}/industryops/sow/sow.pdf",
            mime_type="application/pdf",
            size_bytes=512,
            sha256_checksum="0" * 64,
            upload_status=FileUploadStatus.AVAILABLE,
            scan_status=FileScanStatus.CLEAN,
            uploaded_by_membership_id=mid,
        )
        with (
            patch("apps.documents.services.active_tenant_id", return_value=tid),
            patch("apps.documents.services.FileRecord.objects") as mock_fm,
        ):
            mock_fm.filter.return_value.first.return_value = avail_ind_rec
            register_module_document_authorizer(
                module=DocumentModule.INDUSTRYOPS, authorizer=None
            )
            with pytest.raises(PermissionDeniedDomainError, match="not registered"):
                create_download_url(
                    tenant_id=tid,
                    file_record_id=avail_ind_rec.id,
                    caller_permissions=frozenset({"industryops.companies.view"}),
                )
            register_module_document_authorizer(
                module=DocumentModule.INDUSTRYOPS, authorizer=_auth_hook
            )

            mock_fm.filter.return_value.first.return_value = ind_rec
            with pytest.raises(LabOpsAPIError, match="not downloadable"):
                create_download_url(
                    tenant_id=tid,
                    file_record_id=ind_rec.id,
                    caller_permissions=frozenset({"industryops.companies.view"}),
                )
            with pytest.raises(PermissionDeniedDomainError, match="RBAC permissions"):
                create_download_url(
                    tenant_id=tid,
                    file_record_id=ind_rec.id,
                    caller_permissions=None,
                )
        with (
            patch(
                "apps.documents.services.active_tenant_id",
                return_value=generate_uuid7(),
            ),
            pytest.raises(TenantContextMissingError),
        ):
            create_download_url(
                tenant_id=tid,
                file_record_id=ind_rec.id,
                caller_permissions=frozenset({"industryops.companies.view"}),
            )
    finally:
        register_module_document_authorizer(
            module=DocumentModule.INDUSTRYOPS, authorizer=prev_ind
        )

    # read_available_file_bytes bounds, guards & multi-chunk read
    avail_rec = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="data.csv",
        s3_key=f"tenants/{tid}/labops/import/data.csv",
        mime_type="text/csv",
        size_bytes=12,
        upload_status=FileUploadStatus.AVAILABLE,
        scan_status=FileScanStatus.CLEAN,
    )
    with (
        patch(
            "apps.documents.services.active_tenant_id", return_value=generate_uuid7()
        ),
        pytest.raises(PermissionDeniedDomainError, match="Tenant context mismatch"),
    ):
        read_available_file_bytes(tenant_id=tid, file_record_id=avail_rec.id)

    with (
        patch("apps.documents.services.active_tenant_id", return_value=tid),
        patch("apps.documents.services.FileRecord.objects") as mock_fm,
    ):
        mock_fm.for_tenant.return_value.filter.return_value.first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError):
            read_available_file_bytes(tenant_id=tid, file_record_id=avail_rec.id)

        mock_fm.for_tenant.return_value.filter.return_value.first.return_value = (
            avail_rec
        )
        with pytest.raises(ValidationDomainError, match="module"):
            read_available_file_bytes(
                tenant_id=tid,
                file_record_id=avail_rec.id,
                required_module=DocumentModule.REPORTS,
            )

        avail_rec.upload_status = FileUploadStatus.PENDING_UPLOAD
        with pytest.raises(ValidationDomainError, match="confirmed"):
            read_available_file_bytes(tenant_id=tid, file_record_id=avail_rec.id)

        avail_rec.upload_status = FileUploadStatus.AVAILABLE
        avail_rec.scan_status = FileScanStatus.INFECTED
        with pytest.raises(ValidationDomainError, match="Infected"):
            read_available_file_bytes(tenant_id=tid, file_record_id=avail_rec.id)

        avail_rec.scan_status = FileScanStatus.CLEAN
        with pytest.raises(FileTooLargeError):
            read_available_file_bytes(
                tenant_id=tid, file_record_id=avail_rec.id, max_bytes=5
            )

        with (
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=None,
            ),
            pytest.raises(ServiceUnavailableDomainError),
        ):
            read_available_file_bytes(tenant_id=tid, file_record_id=avail_rec.id)

        s3_read = MagicMock()
        s3_read.get_object.side_effect = ClientError(
            {"Error": {"Code": "NoSuchKey", "Message": "Missing"}}, "GetObject"
        )
        with (
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_read),
            pytest.raises(ResourceNotFoundDomainError, match="private storage"),
        ):
            read_available_file_bytes(tenant_id=tid, file_record_id=avail_rec.id)

        body_ok = MagicMock()
        body_ok.read.side_effect = [b"col1,col2\n", b"1,2\n", b""]
        s3_read.get_object.side_effect = None
        s3_read.get_object.return_value = {"Body": body_ok}
        with (
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_read),
        ):
            got_rec, got_bytes = read_available_file_bytes(
                tenant_id=tid, file_record_id=avail_rec.id, max_bytes=64
            )
            assert got_rec is avail_rec and got_bytes == b"col1,col2\n1,2\n"
            body_ok.close.assert_called_once()

    # ClamAV config/stream/socket errors + store_generated_file S3 rollback cleanup
    with (
        override_settings(CLAMAV_HOST=""),
        pytest.raises(ServiceUnavailableDomainError, match="CLAMAV_HOST"),
    ):
        scan_stream_with_clamav(b"hello")

    sock_err = MagicMock()
    with (
        override_settings(CLAMAV_HOST="clamav.internal", CLAMAV_PORT=3310),
        patch(
            "apps.documents.services.socket.create_connection",
            side_effect=OSError("conn refused"),
        ),
        pytest.raises(ServiceUnavailableDomainError, match="communication error"),
    ):
        scan_stream_with_clamav(iter([b"", b"payload"]))
    sock_err.close()

    with (
        patch(
            "apps.documents.services.active_tenant_id", return_value=generate_uuid7()
        ),
        pytest.raises(TenantContextMissingError, match="conflicts"),
    ):
        store_generated_file(
            tenant_id=tid,
            module=DocumentModule.REPORTS,
            resource_type="exports",
            original_filename="r.csv",
            mime_type="text/csv",
            content=b"a\n",
        )
    with (
        patch("apps.documents.services.active_tenant_id", return_value=tid),
        pytest.raises(ValidationDomainError, match="empty"),
    ):
        store_generated_file(
            tenant_id=tid,
            module=DocumentModule.REPORTS,
            resource_type="exports",
            original_filename="r.csv",
            mime_type="text/csv",
            content=b"",
        )

    s3_cleanup = MagicMock()
    s3_cleanup.delete_object.side_effect = RuntimeError("cleanup network err")
    with (
        patch("apps.documents.services.active_tenant_id", return_value=tid),
        patch(
            "apps.documents.services.get_object_storage_config", return_value=_s3_cfg()
        ),
        patch("apps.documents.services.create_s3_client", return_value=s3_cleanup),
        patch(
            "apps.documents.services.FileRecord.objects.create",
            side_effect=RuntimeError("db fail"),
        ),
        pytest.raises(RuntimeError, match="db fail"),
    ):
        store_generated_file(
            tenant_id=tid,
            module=DocumentModule.REPORTS,
            resource_type="exports",
            original_filename="r.csv",
            mime_type="text/csv",
            content=b"a,b\n1,2\n",
        )
    s3_cleanup.delete_object.assert_called_once()

    # FileRecord model tenant/platform routing & Document view guards
    rec_blank_tenant = FileRecord(
        id=generate_uuid7(),
        tenant_id=None,  # type: ignore[arg-type]
        module=DocumentModule.REPORTS,
        original_filename="r.csv",
        s3_key="k/r.csv",
        mime_type="text/csv",
        size_bytes=2,
    )
    with (
        patch("apps.documents.models.active_tenant_id", return_value=tid),
        patch.object(models.Model, "save") as mock_ms,
        patch.object(models.Model, "delete") as mock_md,
    ):
        rec_blank_tenant.save()
        assert rec_blank_tenant.tenant_id == tid
        mock_ms.assert_called_once()
        rec_blank_tenant.delete()
        mock_md.assert_called_once()

    with (
        patch("apps.documents.models.active_tenant_id", return_value=generate_uuid7()),
        pytest.raises(TenantContextMissingError, match="conflicts"),
    ):
        rec_blank_tenant.save()
    with (
        patch("apps.documents.models.active_tenant_id", return_value=generate_uuid7()),
        pytest.raises(TenantContextMissingError, match="conflicts"),
    ):
        rec_blank_tenant.delete()
    with (
        patch("apps.documents.models.active_tenant_id", return_value=None),
        patch("apps.documents.models.is_platform_admin_db_context", return_value=True),
        patch.object(models.Model, "delete") as mock_pd,
    ):
        rec_blank_tenant.delete()
        assert mock_pd.call_args.kwargs["using"] == "platform_admin"
        rec_blank_tenant.tenant_id = None  # type: ignore[assignment]
        with pytest.raises(TenantContextMissingError, match="explicit tenant_id"):
            rec_blank_tenant.save()

    req_bad_ttl, _, _ = _make_auth_request(
        method="GET",
        path=f"/api/v1/documents/{avail_rec.id}/download-url/?expires_in=notanumber",
        permissions=frozenset({"billing.subscription.view"}),
    )
    with (
        patch(
            "apps.permissions.evaluator.TenantWorkspaceMemberRequired.has_permission",
            return_value=True,
        ),
        patch(
            "apps.documents.views.create_download_url",
            return_value=MagicMock(
                file_record=avail_rec,
                download_url="https://s3.example/default-ttl",
                expires_in=120,
            ),
        ) as mock_cdl,
    ):
        resp_ttl = DocumentDownloadUrlView.as_view()(
            req_bad_ttl, file_id=str(avail_rec.id)
        )
        assert resp_ttl.status_code == 200
        assert mock_cdl.call_args.kwargs["expires_in"] == 120

    req_no_rbac, _, _ = _make_auth_request(
        method="POST",
        path=f"/api/v1/documents/{avail_rec.id}/confirm/",
        permissions=frozenset({"billing.subscription.manage"}),
    )
    delattr(req_no_rbac, "labops_rbac")
    with (
        patch(
            "apps.permissions.evaluator.TenantWorkspaceMemberRequired.has_permission",
            return_value=True,
        ),
    ):
        resp_no_rbac = DocumentConfirmView.as_view()(
            req_no_rbac, file_id=str(avail_rec.id)
        )
        assert resp_no_rbac.status_code == 403


@pytest.mark.unit
def test_documents_tasks_av_skip_retries_and_chunk_iteration() -> None:
    """Cover chunked S3 body iteration, AV skips & transient retry exhaustion."""
    streaming_body = MagicMock()
    streaming_body.iter_chunks.return_value = iter([b"part1", b"", b"part2"])
    assert list(_iter_s3_body_chunks(streaming_body)) == [b"part1", b"part2"]
    streaming_body.close.assert_called_once()

    simple_body = MagicMock(spec=["read", "close"])
    simple_body.read.return_value = b"whole"
    assert list(_iter_s3_body_chunks(simple_body)) == [b"whole"]
    simple_body.close.assert_called_once()

    tid = generate_uuid7()
    fid = generate_uuid7()
    pending_rec = FileRecord(
        id=fid,
        tenant_id=tid,
        module=DocumentModule.REPORTS,
        original_filename="exp.csv",
        s3_key=f"tenants/{tid}/reports/exp/exp.csv",
        mime_type="text/csv",
        size_bytes=50,
        upload_status=FileUploadStatus.PENDING_UPLOAD,
    )
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)

    with (
        override_settings(MALWARE_SCAN_ENABLED=False),
        patch("apps.documents.tasks.tenant_context", return_value=tc_cm),
        patch("apps.documents.tasks.transaction.atomic", return_value=tc_cm),
        patch("apps.documents.tasks.FileRecord.objects") as mock_fm,
    ):
        mock_fm.filter.return_value.first.return_value = None
        assert scan_uploaded_document(str(tid), str(fid)) == "NOOP"

        mock_fm.filter.return_value.first.return_value = pending_rec
        assert scan_uploaded_document(str(tid), str(fid)) == "SKIPPED"
        mock_fm.filter.return_value.update.assert_called_once_with(
            scan_status=FileScanStatus.SKIPPED,
            upload_status=FileUploadStatus.AVAILABLE,
        )

    with (
        override_settings(MALWARE_SCAN_ENABLED=True),
        patch("apps.documents.tasks.tenant_context", return_value=tc_cm),
        patch("apps.documents.tasks.FileRecord.objects") as mock_fm,
        patch(
            "apps.documents.tasks.get_object_storage_config",
            return_value=ObjectStorageConfig("", "ap-south-1", "", "", ""),
        ),
    ):
        mock_fm.filter.return_value.first.return_value = pending_rec
        assert scan_uploaded_document(str(tid), str(fid)) == "STORAGE_UNCONFIGURED"

    s3_mock = MagicMock()
    s3_mock.get_object.return_value = {"Body": io.BytesIO(b"a,b\n1,2\n")}
    with (
        override_settings(MALWARE_SCAN_ENABLED=True),
        patch("apps.documents.tasks.tenant_context", return_value=tc_cm),
        patch("apps.documents.tasks.get_object_storage_config", return_value=_s3_cfg()),
        patch("apps.documents.tasks.create_s3_client", return_value=s3_mock),
        patch(
            "apps.documents.tasks.scan_stream_with_clamav",
            side_effect=ServiceUnavailableDomainError("clamd down"),
        ),
        patch("apps.documents.tasks.FileRecord.objects") as mock_fm,
        patch.object(
            scan_uploaded_document, "retry", side_effect=RuntimeError("RETRYING")
        ),
    ):
        mock_fm.filter.return_value.first.return_value = pending_rec
        scan_uploaded_document.push_request(retries=0)
        try:
            with pytest.raises(RuntimeError, match="RETRYING"):
                scan_uploaded_document.run(str(tid), str(fid))
        finally:
            scan_uploaded_document.pop_request()

        scan_uploaded_document.push_request(retries=3)
        try:
            assert scan_uploaded_document.run(str(tid), str(fid)) == "RETRY_EXHAUSTED"
        finally:
            scan_uploaded_document.pop_request()

    with (
        override_settings(MALWARE_SCAN_ENABLED=True),
        patch("apps.documents.tasks.tenant_context", return_value=tc_cm),
        patch("apps.documents.tasks.transaction.atomic", return_value=tc_cm),
        patch("apps.documents.tasks.get_object_storage_config", return_value=_s3_cfg()),
        patch("apps.documents.tasks.create_s3_client", return_value=s3_mock),
        patch(
            "apps.documents.tasks.scan_stream_with_clamav", return_value=(True, "ok")
        ),
        patch("apps.documents.tasks.FileRecord.objects") as mock_fm,
    ):
        mock_fm.filter.return_value.first.return_value = pending_rec
        q_upd = mock_fm.select_for_update.return_value.filter.return_value
        q_upd.first.return_value = None
        assert scan_uploaded_document(str(tid), str(fid)) == "NOOP"

    with (
        patch("apps.documents.tasks.platform_admin_db_context", return_value=tc_cm),
        patch("apps.documents.tasks.tenant_context", return_value=tc_cm),
        patch("apps.documents.tasks.transaction.atomic", return_value=tc_cm),
        patch("apps.documents.tasks.FileRecord.objects") as mock_fm,
    ):
        mock_fm.unscoped_for_admin.return_value.using.return_value.filter.return_value.values.return_value = [  # noqa: E501
            {"id": fid, "tenant_id": tid, "s3_key": pending_rec.s3_key}
        ]
        q_stale = mock_fm.select_for_update.return_value.filter.return_value
        q_stale.first.return_value = None
        assert cleanup_stale_pending_uploads(24) == 0
