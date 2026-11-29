"""Isolated Platform Control Plane HTTP API views (/api/v1/platform/)."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from django.conf import settings
from django.core.mail import send_mail
from django.db.models import Q
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.rate_limit import extract_client_ip
from apps.audit.models import PlatformAuditLog
from apps.core.exceptions import ResourceNotFoundDomainError, ValidationDomainError
from apps.core.logging import get_current_request_id
from apps.core.middleware import get_verified_request_context
from apps.core.tenancy import coerce_uuid, tenant_context
from apps.organizations.auth import LabOpsCookieJWTAuthentication
from apps.organizations.models import Campus, Membership, Tenant, TenantStatus
from apps.permissions.evaluator import PlatformAdminMFARequired
from apps.platform_admin.serializers import (
    PlatformAuditLogSerializer,
    PlatformMFAResetRequestSerializer,
    PlatformTenantCreateSerializer,
    PlatformTenantSerializer,
    PlatformTenantUpdateSerializer,
)
from apps.platform_admin.services import (
    admin_reset_user_mfa,
    onboard_tenant,
    update_tenant_status,
)
from config.db_routers import platform_admin_db_context

logger = logging.getLogger("labops.platform_admin")


class PlatformTenantListCreateView(GenericAPIView[Tenant]):
    """List institutional tenants or onboard a brand-new institution tenant."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [PlatformAdminMFARequired]
    serializer_class = PlatformTenantSerializer

    @extend_schema(responses={200: PlatformTenantSerializer(many=True)})
    def get(self, request: Request) -> Response:
        status_filter = str(request.query_params.get("status") or "").strip()
        if status_filter and status_filter not in TenantStatus.values:
            raise ValidationDomainError(
                f"Unsupported tenant status filter '{status_filter}'."
            )
        search = str(request.query_params.get("search") or "").strip()
        with platform_admin_db_context():
            qs = Tenant.objects.all().order_by("-created_at")
            if status_filter:
                qs = qs.filter(status=status_filter)
            if search:
                qs = qs.filter(
                    Q(name__icontains=search)
                    | Q(slug__icontains=search)
                    | Q(legal_name__icontains=search)
                )
            page = self.paginate_queryset(qs)
            if page is not None:
                return self.get_paginated_response(
                    PlatformTenantSerializer(page, many=True).data
                )
            return Response(
                {"results": PlatformTenantSerializer(qs, many=True).data}, status=200
            )

    @extend_schema(
        request=PlatformTenantCreateSerializer,
        responses={201: PlatformTenantSerializer},
    )
    def post(self, request: Request) -> Response:
        serializer = PlatformTenantCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None

        result = onboard_tenant(
            actor_user_id=ctx.user.id,
            name=data["name"],
            slug=data["slug"],
            institution_type=data["institution_type"],
            legal_name=data["legal_name"],
            billing_email=data["billing_email"],
            owner_email=data["owner_email"],
            owner_full_name=data["owner_full_name"],
            reason=data["reason"],
            registration_identifier=data.get("registration_identifier", ""),
            gstin=data.get("gstin"),
            address=data.get("address", ""),
            state_code=data.get("state_code", ""),
            timezone_name=data.get("timezone", "Asia/Kolkata"),
            initial_status=data.get("status", "PILOT"),
            default_campus_name=data.get("default_campus_name", "Main Campus"),
            default_campus_code=data.get("default_campus_code", "MAIN"),
            ip_address=extract_client_ip(request._request),
            request_id=get_current_request_id(),
        )

        frontend_origin = getattr(
            settings, "FRONTEND_ORIGIN", "http://localhost:3000"
        ).rstrip("/")
        accept_path = f"/accept-invite?token={result.raw_invite_token}"
        send_mail(
            subject=f"Activate {result.tenant.name} on LabOps",
            message=(
                f"Your LabOps workspace for {result.tenant.name} is ready.\n\n"
                "Accept your Institution Owner invitation: "
                f"{frontend_origin}{accept_path}\n"
            ),
            from_email=getattr(
                settings, "DEFAULT_FROM_EMAIL", "noreply@labops.internal"
            ),
            recipient_list=[result.owner_invitation.email],
            fail_silently=True,
        )

        env_name = str(
            getattr(settings, "LABOPS_ENVIRONMENT", "development") or "development"
        ).lower()
        expose_accept_path = not bool(
            getattr(settings, "LABOPS_STRICT_ENV_VALIDATION", False)
        ) and env_name in {"development", "local", "test"}
        owner_inv_payload: dict[str, Any] = {
            "id": str(result.owner_invitation.id),
            "email": result.owner_invitation.email,
            "expires_at": result.owner_invitation.expires_at.isoformat(),
        }
        if expose_accept_path:
            owner_inv_payload["accept_path"] = accept_path

        return Response(
            {
                "tenant": PlatformTenantSerializer(result.tenant).data,
                "default_campus": {
                    "id": str(result.default_campus.id),
                    "name": result.default_campus.name,
                    "code": result.default_campus.code,
                },
                "seeded_roles_count": result.seeded_roles_count,
                "owner_invitation": owner_inv_payload,
            },
            status=201,
        )


class PlatformTenantDetailView(GenericAPIView[Tenant]):
    """Inspect single tenant detail or transition tenant status safely."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [PlatformAdminMFARequired]
    serializer_class = PlatformTenantSerializer

    @extend_schema(responses={200: PlatformTenantSerializer})
    def get(self, request: Request, tenant_id: uuid.UUID) -> Response:
        ctx = get_verified_request_context(request._request)
        actor_id = str(ctx.user.id) if ctx is not None and ctx.user is not None else ""
        logger.info(
            "Platform tenant inspection actor=%s target_tenant=%s",
            actor_id,
            tenant_id,
        )
        with platform_admin_db_context():
            tenant = Tenant.objects.filter(id=tenant_id).first()
        if tenant is None:
            raise ResourceNotFoundDomainError("Tenant was not found.")
        with tenant_context(tenant.id):
            campus_count = Campus.objects.filter(tenant_id=tenant.id).count()
            member_count = Membership.objects.filter(tenant_id=tenant.id).count()
            members = list(
                Membership.objects.filter(tenant_id=tenant.id)
                .select_related("user")
                .order_by("created_at")[:25]
            )
        return Response(
            {
                "tenant": PlatformTenantSerializer(tenant).data,
                "metrics": {
                    "campus_count": campus_count,
                    "member_count": member_count,
                },
                "members": [
                    {
                        "membership_id": str(m.id),
                        "user_id": str(m.user_id),
                        "email": m.user.email,
                        "full_name": m.user.full_name,
                        "mfa_enabled": bool(m.user.mfa_enabled),
                        "status": m.status,
                    }
                    for m in members
                ],
            },
            status=200,
        )

    @extend_schema(
        request=PlatformTenantUpdateSerializer,
        responses={200: PlatformTenantSerializer},
    )
    def patch(self, request: Request, tenant_id: uuid.UUID) -> Response:
        serializer = PlatformTenantUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None

        updated = update_tenant_status(
            actor_user_id=ctx.user.id,
            tenant_id=tenant_id,
            new_status=data.get("status"),
            name=data.get("name"),
            billing_email=data.get("billing_email"),
            timezone_name=data.get("timezone"),
            reason=data["reason"],
            ip_address=extract_client_ip(request._request),
            request_id=get_current_request_id(),
        )
        return Response(PlatformTenantSerializer(updated).data, status=200)


class PlatformAuditLogListView(GenericAPIView[PlatformAuditLog]):
    """Inspect append-only platform control-plane audit logs."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [PlatformAdminMFARequired]
    serializer_class = PlatformAuditLogSerializer

    @extend_schema(responses={200: PlatformAuditLogSerializer(many=True)})
    def get(self, request: Request) -> Response:
        raw_target_tid = request.query_params.get("target_tenant_id")
        target_tid: uuid.UUID | None = None
        if raw_target_tid:
            try:
                target_tid = coerce_uuid(raw_target_tid)
            except (ValueError, TypeError) as exc:
                raise ValidationDomainError(
                    "Invalid UUID for query parameter 'target_tenant_id'."
                ) from exc
        action = str(request.query_params.get("action") or "").strip()
        with platform_admin_db_context():
            qs = PlatformAuditLog.objects.all().order_by("-created_at")
            if target_tid is not None:
                qs = qs.filter(target_tenant_id=target_tid)
            if action:
                qs = qs.filter(action__icontains=action)
            page = self.paginate_queryset(qs)
            if page is not None:
                return self.get_paginated_response(
                    PlatformAuditLogSerializer(page, many=True).data
                )
            return Response(
                {"results": PlatformAuditLogSerializer(qs, many=True).data}, status=200
            )


class PlatformUserResetMFAView(GenericAPIView[Any]):
    """Audited emergency MFA reset for any user account."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [PlatformAdminMFARequired]
    serializer_class = PlatformMFAResetRequestSerializer

    @extend_schema(
        request=PlatformMFAResetRequestSerializer,
        responses={
            200: OpenApiResponse(description="User MFA reset & sessions revoked.")
        },
    )
    def post(self, request: Request, user_id: uuid.UUID) -> Response:
        serializer = PlatformMFAResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None

        revoked = admin_reset_user_mfa(
            actor_user_id=ctx.user.id,
            target_user_id=user_id,
            reason=data["reason"],
            target_tenant_id=data.get("target_tenant_id"),
            ip_address=extract_client_ip(request._request),
            request_id=get_current_request_id(),
        )
        return Response(
            {"reset": True, "user_id": str(user_id), "revoked_sessions": revoked},
            status=200,
        )
