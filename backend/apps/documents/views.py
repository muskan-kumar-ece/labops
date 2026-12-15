"""Tenant-scoped private document upload/confirm/download views (/api/v1/documents/)."""

from __future__ import annotations

import uuid
from typing import Any, cast

from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.rate_limit import enforce_rate_limit, extract_client_ip
from apps.core.exceptions import PermissionDeniedDomainError, TenantAccessDeniedError
from apps.core.middleware import get_verified_request_context
from apps.core.quotas import resolve_subscription_state
from apps.core.tenancy import coerce_uuid
from apps.documents.models import DocumentModule, FileRecord
from apps.documents.serializers import (
    DownloadUrlResponseSerializer,
    FileRecordSerializer,
    UploadUrlRequestSerializer,
    UploadUrlResponseSerializer,
)
from apps.documents.services import (
    DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
    assert_caller_module_permission,
    confirm_uploaded_document,
    create_download_url,
    create_presigned_upload,
)
from apps.documents.validators import coerce_domain_uuid
from apps.organizations.auth import LabOpsCookieJWTAuthentication
from apps.permissions.evaluator import (
    EvaluatedRBAC,
    TenantWorkspaceMemberRequired,
)

# Operational modules blocked when subscription is EXPIRED_RESTRICTED / GRACE_PERIOD.
# Only Billing settlement proofs remain exempt per ADR-012 (server exports call
# store_generated_file() directly rather than user presigned upload HTTP routes).
_EXEMPT_UPLOAD_MODULES = frozenset({DocumentModule.BILLING})


def _assert_document_upload_subscription_active(
    *, tenant_id: uuid.UUID, module: str
) -> None:
    if module in _EXEMPT_UPLOAD_MODULES:
        return
    state = resolve_subscription_state(tenant_id=tenant_id)
    if state is not None and state.is_write_restricted:
        from apps.core.exceptions import SubscriptionExpiredError

        raise SubscriptionExpiredError(
            "Document uploads are restricted while subscription renewal is pending."
        )


class DocumentUploadUrlView(GenericAPIView[Any]):
    """Initiate two-step presigned S3 upload for authenticated workspace members."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [TenantWorkspaceMemberRequired]
    serializer_class = UploadUrlRequestSerializer

    @extend_schema(
        request=UploadUrlRequestSerializer,
        responses={
            201: UploadUrlResponseSerializer,
            403: OpenApiResponse(description="RBAC, Subscription, or Storage Quota"),
            413: OpenApiResponse(description="File too large"),
            415: OpenApiResponse(description="Unsupported or blocked extension/MIME"),
            429: OpenApiResponse(description="Rate limit exceeded"),
        },
    )
    def post(self, request: Request) -> Response:
        serializer = UploadUrlRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        ctx = get_verified_request_context(request._request)
        assert (
            ctx is not None
            and ctx.user is not None
            and ctx.tenant_id is not None
            and ctx.membership is not None
        )
        rbac = cast(EvaluatedRBAC, request.labops_rbac)  # type: ignore[attr-defined]
        assert_caller_module_permission(
            module=data["module"],
            caller_permissions=rbac.permissions,
            write=True,
        )
        _assert_document_upload_subscription_active(
            tenant_id=ctx.tenant_id,
            module=data["module"],
        )

        enforce_rate_limit(
            scope="documents_presign",
            identifier=f"{ctx.tenant_id}:{ctx.user.id}",
            max_attempts=20,
            window_seconds=60,
        )

        result = create_presigned_upload(
            tenant_id=ctx.tenant_id,
            module=data["module"],
            resource_type=data["resource_type"],
            original_filename=data["original_filename"],
            mime_type=data["mime_type"],
            size_bytes=int(data["size_bytes"]),
            uploaded_by_membership_id=ctx.membership.id,
            resource_id=data.get("resource_id"),
            caller_scope=getattr(request, "labops_scope", None),
            caller_permissions=rbac.permissions,
            actor_user_id=ctx.user.id,
            ip_address=extract_client_ip(request._request),
            user_agent=str(request.META.get("HTTP_USER_AGENT", ""))[:512],
            trusted_internal=False,
        )
        payload = {
            "file_record_id": result.file_record.id,
            "upload_url": result.upload_url,
            "headers": result.headers,
            "expires_in": result.expires_in,
            "s3_key": result.file_record.s3_key,
        }
        return Response(payload, status=201)


class DocumentConfirmView(GenericAPIView[FileRecord]):
    """Confirm completed S3 PUT via server-side size, magic-byte, and AV checks."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [TenantWorkspaceMemberRequired]
    serializer_class = FileRecordSerializer

    @extend_schema(
        request=None,
        responses={
            200: FileRecordSerializer,
            403: OpenApiResponse(description="Forbidden or subscription restricted"),
            404: OpenApiResponse(description="Document not found"),
            415: OpenApiResponse(description="Magic-byte content mismatch"),
        },
    )
    def post(self, request: Request, file_id: str) -> Response:
        ctx = get_verified_request_context(request._request)
        if ctx is None or ctx.tenant_id is None:
            raise TenantAccessDeniedError(
                "Verified tenant context is required for document confirmation."
            )
        if ctx.user is None or ctx.membership is None:
            raise PermissionDeniedDomainError(
                "Active institutional membership context is required for "
                "document confirmation."
            )
        rbac = cast(EvaluatedRBAC | None, getattr(request, "labops_rbac", None))
        if rbac is None:
            raise PermissionDeniedDomainError(
                "Caller RBAC permissions are required for document confirmation."
            )
        record_uuid = coerce_domain_uuid(file_id, field_label="file_id")
        record = confirm_uploaded_document(
            tenant_id=ctx.tenant_id,
            file_record_id=record_uuid,
            caller_membership_id=ctx.membership.id,
            caller_permissions=rbac.permissions,
            caller_scope=getattr(request, "labops_scope", None),
            actor_user_id=ctx.user.id,
            ip_address=extract_client_ip(request._request),
            user_agent=str(request.META.get("HTTP_USER_AGENT", ""))[:512],
        )
        return Response(FileRecordSerializer(record).data, status=200)


class DocumentDownloadUrlView(GenericAPIView[Any]):
    """Return short-lived (60-300s) attachment download URL for clean documents."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [TenantWorkspaceMemberRequired]
    serializer_class = DownloadUrlResponseSerializer

    @extend_schema(
        responses={
            200: DownloadUrlResponseSerializer,
            403: OpenApiResponse(
                description="Permission denied or document quarantined"
            ),
            404: OpenApiResponse(description="Document not found"),
            409: OpenApiResponse(description="Document still pending verification"),
        }
    )
    def get(self, request: Request, file_id: str) -> Response:
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.tenant_id is not None
        rbac = cast(EvaluatedRBAC, request.labops_rbac)  # type: ignore[attr-defined]
        raw_expires = request.query_params.get("expires_in")
        ttl = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS
        if raw_expires is not None:
            try:
                ttl = int(raw_expires)
            except (TypeError, ValueError):
                ttl = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS

        result = create_download_url(
            tenant_id=ctx.tenant_id,
            file_record_id=coerce_uuid(file_id),
            caller_permissions=rbac.permissions,
            expires_in=ttl,
            caller_scope=getattr(request, "labops_scope", None),
            caller_membership_id=(
                ctx.membership.id if ctx.membership is not None else None
            ),
            trusted_internal=False,
        )
        return Response(
            {
                "file_record_id": result.file_record.id,
                "original_filename": result.file_record.original_filename,
                "mime_type": result.file_record.mime_type,
                "size_bytes": result.file_record.size_bytes,
                "download_url": result.download_url,
                "expires_in": result.expires_in,
            },
            status=200,
        )
