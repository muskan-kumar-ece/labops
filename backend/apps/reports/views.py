"""Organization export views (/api/v1/organization/exports/) open when locked."""

from __future__ import annotations

from typing import Any, cast

from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.rate_limit import extract_client_ip
from apps.core.exceptions import PermissionDeniedDomainError
from apps.core.middleware import get_verified_request_context
from apps.core.tenancy import coerce_uuid, tenant_context
from apps.organizations.auth import LabOpsCookieJWTAuthentication
from apps.organizations.models import ScopeLevel
from apps.permissions.evaluator import ScopeResolver, require_tenant_permissions
from apps.reports.models import DataExport
from apps.reports.serializers import (
    DataExportCreateSerializer,
    DataExportDownloadSerializer,
    DataExportSerializer,
)
from apps.reports.services import get_export_download, queue_data_export


class _ExportBaseView(GenericAPIView[Any]):
    """Tenant RLS base explicitly exempt from EXPIRED_RESTRICTED write blocks."""

    authentication_classes = [LabOpsCookieJWTAuthentication]

    def dispatch(self, request: Any, *args: Any, **kwargs: Any) -> Any:
        ctx = get_verified_request_context(request)
        if ctx is not None and ctx.tenant_id is not None:
            with tenant_context(ctx.tenant_id):
                return super().dispatch(request, *args, **kwargs)
        return super().dispatch(request, *args, **kwargs)

    @staticmethod
    def _assert_tenant_scope(request: Request) -> None:
        scope = getattr(request, "labops_scope", None)
        ctx = get_verified_request_context(request._request)
        if scope is None and ctx is not None and ctx.membership is not None:
            scope = ScopeResolver(ctx.membership)
        if scope is None or scope.scope_level != ScopeLevel.TENANT:
            raise PermissionDeniedDomainError(
                "Tenant-wide data exports require TENANT-level access scope."
            )


class DataExportListCreateView(_ExportBaseView):
    """List data_exports or queue an async CSV/PDF/ZIP archive (202 Accepted)."""

    permission_classes = [
        require_tenant_permissions(
            read=("organization.exports.manage",),
            write=("organization.exports.manage",),
        )
    ]
    serializer_class = DataExportSerializer

    @extend_schema(responses={200: DataExportSerializer(many=True)})
    def get(self, request: Request) -> Response:
        self._assert_tenant_scope(request)
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.tenant_id is not None
        qs = DataExport.objects.filter(tenant_id=ctx.tenant_id).order_by("-created_at")
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(
                DataExportSerializer(page, many=True).data
            )
        return Response(
            {"results": DataExportSerializer(qs, many=True).data}, status=200
        )

    @extend_schema(
        request=DataExportCreateSerializer,
        responses={202: DataExportSerializer},
    )
    def post(self, request: Request) -> Response:
        self._assert_tenant_scope(request)
        serializer = DataExportCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        ctx = get_verified_request_context(request._request)
        assert (
            ctx is not None
            and ctx.user is not None
            and ctx.tenant_id is not None
            and ctx.membership is not None
        )
        job = queue_data_export(
            tenant_id=ctx.tenant_id,
            export_type=data["export_type"],
            export_format=data.get("export_format"),
            filters_applied=data.get("filters_applied"),
            requested_by_membership_id=ctx.membership.id,
            actor_user_id=ctx.user.id,
            ip_address=extract_client_ip(request._request),
            user_agent=str(request.META.get("HTTP_USER_AGENT", ""))[:512],
        )
        return Response(DataExportSerializer(job).data, status=202)


class DataExportDownloadView(_ExportBaseView):
    """Issue short-lived signed attachment download URL for completed exports."""

    permission_classes = [
        require_tenant_permissions(
            read=("organization.exports.manage",),
        )
    ]
    serializer_class = DataExportDownloadSerializer

    @extend_schema(
        responses={
            200: DataExportDownloadSerializer,
            404: OpenApiResponse(description="Export job not found"),
            409: OpenApiResponse(description="Export job not yet completed"),
            410: OpenApiResponse(description="Export download expired"),
        }
    )
    def get(self, request: Request, export_id: str) -> Response:
        self._assert_tenant_scope(request)
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.tenant_id is not None
        exp_uuid = coerce_uuid(export_id)
        dl = get_export_download(tenant_id=ctx.tenant_id, export_id=exp_uuid)
        return Response(
            {
                "export_id": exp_uuid,
                "file_record_id": dl.file_record.id,
                "original_filename": dl.file_record.original_filename,
                "download_url": dl.download_url,
                "expires_in": dl.expires_in,
            },
            status=200,
        )
