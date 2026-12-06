"""Isolated Platform Control Plane HTTP API views (/api/v1/platform/)."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from django.conf import settings
from django.core.mail import send_mail
from django.db.models import Q
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.rate_limit import extract_client_ip
from apps.audit.models import PlatformAuditLog
from apps.audit.services import AuditService
from apps.billing.models import (
    BillingInvoice,
    PaymentTransaction,
    SupportTicket,
    SupportTicketPriority,
    SupportTicketStatus,
)
from apps.billing.serializers import (
    BillingInvoiceSerializer,
    PaymentTransactionSerializer,
    PlatformInvoiceCreateSerializer,
    PlatformPaymentVerifySerializer,
    PlatformSupportTicketUpdateSerializer,
    SupportTicketSerializer,
)
from apps.billing.services import (
    SupportTicketService,
    execute_idempotent_operation,
    issue_tenant_invoice,
    verify_payment_transaction,
)
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.logging import get_current_request_id
from apps.core.middleware import get_verified_request_context
from apps.core.tenancy import coerce_uuid, tenant_context
from apps.documents.models import DocumentModule
from apps.documents.serializers import DownloadUrlResponseSerializer
from apps.documents.services import (
    DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
    _delete_s3_object_safely,
    create_download_url,
)
from apps.organizations.auth import LabOpsCookieJWTAuthentication
from apps.organizations.models import Campus, Membership, Tenant, TenantStatus
from apps.permissions.evaluator import require_platform_permissions
from apps.platform_admin.serializers import (
    PlatformAuditLogSerializer,
    PlatformMFAResetRequestSerializer,
    PlatformTenantCreateSerializer,
    PlatformTenantDetailResponseSerializer,
    PlatformTenantOnboardResponseSerializer,
    PlatformTenantSerializer,
    PlatformTenantUpdateSerializer,
)
from apps.platform_admin.services import (
    admin_reset_user_mfa,
    onboard_tenant,
    update_tenant_status,
)
from apps.subscriptions.models import SubscriptionPlan
from apps.subscriptions.serializers import (
    PlatformTenantSubscriptionUpdateSerializer,
    SubscriptionPlanCreateSerializer,
    SubscriptionPlanSerializer,
    SubscriptionPlanUpdateSerializer,
    SubscriptionSerializer,
    TenantSubscriptionOverviewSerializer,
)
from apps.subscriptions.services import (
    create_subscription_plan,
    get_tenant_subscription_overview,
    update_subscription_plan,
    update_tenant_subscription,
)
from config.db_routers import platform_admin_db_context

logger = logging.getLogger("labops.platform_admin")


class PlatformTenantListCreateView(GenericAPIView[Tenant]):
    """List institutional tenants or onboard a brand-new institution tenant."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [
        require_platform_permissions(
            read=("platform.tenants.manage",),
            write=("platform.tenants.manage",),
        )
    ]
    serializer_class = PlatformTenantSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(name="status", type=str, required=False),
            OpenApiParameter(name="search", type=str, required=False),
        ],
        responses={200: PlatformTenantSerializer(many=True)},
    )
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
        responses={201: PlatformTenantOnboardResponseSerializer},
    )
    def post(self, request: Request) -> Response:
        serializer = PlatformTenantCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None

        req_plan_id = data.get("plan_id")
        req_plan_code = (data.get("plan_code") or "").strip().upper() or None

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
            plan_id=req_plan_id,
            plan_code=req_plan_code,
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
    permission_classes = [
        require_platform_permissions(
            read=("platform.tenants.manage",),
            write=("platform.tenants.manage",),
        )
    ]
    serializer_class = PlatformTenantSerializer

    @extend_schema(responses={200: PlatformTenantDetailResponseSerializer})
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
    permission_classes = [require_platform_permissions(read=("platform.audit.view",))]
    serializer_class = PlatformAuditLogSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(name="target_tenant_id", type=str, required=False),
            OpenApiParameter(name="action", type=str, required=False),
        ],
        responses={200: PlatformAuditLogSerializer(many=True)},
    )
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
    permission_classes = [
        require_platform_permissions(write=("platform.tenants.manage",))
    ]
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


class PlatformPlanListCreateView(GenericAPIView[SubscriptionPlan]):
    """List or create commercial SubscriptionPlan catalog entries."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [
        require_platform_permissions(
            read=("platform.subscriptions.manage",),
            write=("platform.subscriptions.manage",),
        )
    ]
    serializer_class = SubscriptionPlanSerializer

    @extend_schema(responses={200: SubscriptionPlanSerializer(many=True)})
    def get(self, request: Request) -> Response:
        del request
        with platform_admin_db_context():
            qs = SubscriptionPlan.objects.all().order_by("sort_order", "code")
            page = self.paginate_queryset(qs)
            if page is not None:
                return self.get_paginated_response(
                    SubscriptionPlanSerializer(page, many=True).data
                )
            return Response(
                {"results": SubscriptionPlanSerializer(qs, many=True).data},
                status=200,
            )

    @extend_schema(
        request=SubscriptionPlanCreateSerializer,
        responses={201: SubscriptionPlanSerializer},
    )
    def post(self, request: Request) -> Response:
        serializer = SubscriptionPlanCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None

        plan = create_subscription_plan(
            actor_user_id=ctx.user.id,
            code=data["code"],
            name=data["name"],
            base_price_paise=data.get("base_price_paise", 0),
            is_custom_pricing=data.get("is_custom_pricing", False),
            default_grace_period_days=data.get("default_grace_period_days"),
            default_limits=data.get("default_limits"),
            includes_all_modules=data.get("includes_all_modules", True),
            is_active=data.get("is_active", True),
            sort_order=data.get("sort_order", 0),
            reason=data["reason"],
            ip_address=extract_client_ip(request._request),
            request_id=get_current_request_id(),
        )
        return Response(SubscriptionPlanSerializer(plan).data, status=201)


class PlatformPlanDetailView(GenericAPIView[SubscriptionPlan]):
    """Update subscription tier metadata or default entitlement limits."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [
        require_platform_permissions(
            read=("platform.subscriptions.manage",),
            write=("platform.subscriptions.manage",),
        )
    ]
    serializer_class = SubscriptionPlanSerializer

    @extend_schema(responses={200: SubscriptionPlanSerializer})
    def get(self, request: Request, plan_id: uuid.UUID) -> Response:
        del request
        with platform_admin_db_context():
            plan = SubscriptionPlan.objects.filter(id=plan_id).first()
            if plan is None:
                raise ResourceNotFoundDomainError("Subscription plan was not found.")
            return Response(SubscriptionPlanSerializer(plan).data, status=200)

    @extend_schema(
        request=SubscriptionPlanUpdateSerializer,
        responses={200: SubscriptionPlanSerializer},
    )
    def patch(self, request: Request, plan_id: uuid.UUID) -> Response:
        serializer = SubscriptionPlanUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None

        plan = update_subscription_plan(
            actor_user_id=ctx.user.id,
            plan_id=plan_id,
            name=data.get("name"),
            base_price_paise=data.get("base_price_paise"),
            is_custom_pricing=data.get("is_custom_pricing"),
            default_grace_period_days=data.get("default_grace_period_days"),
            default_limits=data.get("default_limits"),
            includes_all_modules=data.get("includes_all_modules"),
            is_active=data.get("is_active"),
            sort_order=data.get("sort_order"),
            reason=data["reason"],
            ip_address=extract_client_ip(request._request),
            request_id=get_current_request_id(),
        )
        return Response(SubscriptionPlanSerializer(plan).data, status=200)


class PlatformTenantSubscriptionView(GenericAPIView[Any]):
    """Inspect or modify tenant subscription plan, status & add-on entitlements."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [
        require_platform_permissions(
            read=("platform.subscriptions.manage",),
            write=("platform.subscriptions.manage",),
        )
    ]
    serializer_class = TenantSubscriptionOverviewSerializer

    @extend_schema(responses={200: TenantSubscriptionOverviewSerializer})
    def get(self, request: Request, tenant_id: uuid.UUID) -> Response:
        del request
        with platform_admin_db_context():
            overview = get_tenant_subscription_overview(tenant_id=tenant_id)
        return Response(
            {
                "subscription": SubscriptionSerializer(overview.subscription).data,
                "entitlements": overview.entitlements,
                "is_write_restricted": overview.is_write_restricted,
                "all_modules_enabled": bool(
                    overview.subscription.plan.includes_all_modules
                ),
            },
            status=200,
        )

    @extend_schema(
        request=PlatformTenantSubscriptionUpdateSerializer,
        responses={200: TenantSubscriptionOverviewSerializer},
    )
    def patch(self, request: Request, tenant_id: uuid.UUID) -> Response:
        serializer = PlatformTenantSubscriptionUpdateSerializer(
            data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None

        update_tenant_subscription(
            actor_user_id=ctx.user.id,
            tenant_id=tenant_id,
            reason=data["reason"],
            plan_id=data.get("plan_id"),
            status=data.get("status"),
            expires_at=data.get("expires_at"),
            grace_period_days=data.get("grace_period_days"),
            renewal_status=data.get("renewal_status"),
            custom_annual_price_paise=data.get("custom_annual_price_paise"),
            entitlements_patch=data.get("entitlements"),
            ip_address=extract_client_ip(request._request),
            request_id=get_current_request_id(),
        )
        with platform_admin_db_context():
            overview = get_tenant_subscription_overview(tenant_id=tenant_id)
        return Response(
            {
                "subscription": SubscriptionSerializer(overview.subscription).data,
                "entitlements": overview.entitlements,
                "is_write_restricted": overview.is_write_restricted,
                "all_modules_enabled": bool(
                    overview.subscription.plan.includes_all_modules
                ),
            },
            status=200,
        )


def resolve_support_triage_permission_code() -> str:
    """Resolve GOV-015 active RBAC permission gate for platform support triage."""
    if bool(getattr(settings, "LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS", False)):
        return "platform.support.manage"
    return "platform.subscriptions.manage"


class PlatformTenantInvoiceListCreateView(GenericAPIView[Any]):
    """List tenant invoices or issue an immutable annual GST-configurable invoice."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [
        require_platform_permissions(
            read=("platform.billing.verify",),
            write=("platform.billing.verify",),
        )
    ]
    serializer_class = BillingInvoiceSerializer

    @extend_schema(responses={200: BillingInvoiceSerializer(many=True)})
    def get(self, request: Request, tenant_id: uuid.UUID) -> Response:
        del request
        with platform_admin_db_context():
            qs = (
                BillingInvoice.objects.for_tenant(tenant_id)
                .prefetch_related("payments")
                .order_by("-created_at")
            )
            page = self.paginate_queryset(qs)
            if page is not None:
                return self.get_paginated_response(
                    BillingInvoiceSerializer(page, many=True).data
                )
            return Response(
                {"results": BillingInvoiceSerializer(qs, many=True).data},
                status=200,
            )

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=str,
                location=OpenApiParameter.HEADER,
                required=True,
                description="Unique token preventing duplicate invoice creation.",
            )
        ],
        request=PlatformInvoiceCreateSerializer,
        responses={201: BillingInvoiceSerializer},
    )
    def post(self, request: Request, tenant_id: uuid.UUID) -> Response:
        serializer = PlatformInvoiceCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None

        idem_key = str(request.headers.get("Idempotency-Key", "")).strip()
        req_payload = {**data, "tenant_id": str(tenant_id)}
        ip_addr = extract_client_ip(request._request)
        req_id = get_current_request_id()
        actor_id = ctx.user.id
        uploaded_s3_keys: list[str] = []

        def _handle() -> tuple[int, dict[str, Any]]:
            result = issue_tenant_invoice(
                actor_user_id=actor_id,
                tenant_id=tenant_id,
                subscription_id=data["subscription_id"],
                subtotal_paise=int(data["subtotal_paise"]),
                tax_inclusive=bool(data.get("tax_inclusive", False)),
                gst_rate_bps=int(data.get("gst_rate_bps", 0)),
                sac_code=str(data.get("sac_code", "")),
                is_interstate=bool(data.get("is_interstate", False)),
                due_date=data["due_date"],
                reason=data["reason"],
                ip_address=ip_addr,
                request_id=req_id,
                uploaded_s3_keys=uploaded_s3_keys,
            )
            with platform_admin_db_context():
                inv = (
                    BillingInvoice.objects.for_tenant(tenant_id)
                    .prefetch_related("payments")
                    .get(id=result.invoice.id)
                )
                return 201, dict(BillingInvoiceSerializer(inv).data)

        try:
            status_code, body, replayed = execute_idempotent_operation(
                tenant_id=None,
                endpoint="POST:/api/v1/platform/tenants/{id}/invoices/",
                idempotency_key=idem_key,
                request_payload=req_payload,
                handler=_handle,
            )
        except Exception:
            for orphan_key in uploaded_s3_keys:
                _delete_s3_object_safely(orphan_key)
            raise
        resp = Response(body, status=status_code)
        if replayed:
            resp["X-Idempotent-Replay"] = "true"
        return resp


class PlatformTenantDocumentDownloadUrlView(GenericAPIView[Any]):
    """Issue short-lived download URLs strictly for tenant billing invoices/proofs."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [
        require_platform_permissions(read=("platform.billing.verify",))
    ]
    serializer_class = DownloadUrlResponseSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="expires_in",
                type=int,
                required=False,
                description="Presigned URL TTL clamped between 60 and 300 seconds.",
            )
        ],
        responses={
            200: DownloadUrlResponseSerializer,
            401: OpenApiResponse(description="Authentication required"),
            403: OpenApiResponse(description="Restricted to tenant billing documents"),
            404: OpenApiResponse(description="Tenant or document record not found"),
            409: OpenApiResponse(description="Document pending or unavailable"),
        },
    )
    def get(
        self, request: Request, tenant_id: uuid.UUID, file_id: uuid.UUID
    ) -> Response:
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None
        raw_expires = request.query_params.get("expires_in")
        ttl = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS
        if raw_expires is not None:
            try:
                ttl = int(raw_expires)
            except (TypeError, ValueError):
                ttl = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS

        with platform_admin_db_context():
            if not Tenant.objects.filter(id=tenant_id).exists():
                raise ResourceNotFoundDomainError("Tenant was not found.")
            is_billing_artifact = (
                BillingInvoice.objects.for_tenant(tenant_id)
                .filter(pdf_file_id=file_id)
                .exists()
                or PaymentTransaction.objects.for_tenant(tenant_id)
                .filter(proof_file_id=file_id)
                .exists()
            )
        if not is_billing_artifact:
            raise PermissionDeniedDomainError(
                "Platform download access is restricted to billing invoices "
                "and payment proofs belonging to the requested tenant."
            )

        with tenant_context(tenant_id):
            result = create_download_url(
                tenant_id=tenant_id,
                file_record_id=file_id,
                caller_permissions=frozenset(),
                expires_in=ttl,
                skip_permission_check=True,
                required_module=DocumentModule.BILLING,
                trusted_internal=True,
            )

        with platform_admin_db_context():
            AuditService.log_platform_event(
                actor_user_id=ctx.user.id,
                target_tenant_id=tenant_id,
                action="billing.document.download_url_issued",
                reason="Platform billing document verification download",
                metadata={
                    "file_record_id": str(result.file_record.id),
                    "original_filename": result.file_record.original_filename,
                    "expires_in": result.expires_in,
                },
                ip_address=extract_client_ip(request._request),
                request_id=get_current_request_id() or None,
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


class PlatformPaymentVerifyView(GenericAPIView[Any]):
    """Verify or reject a tenant payment proof, activating subscription atomically."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [
        require_platform_permissions(write=("platform.billing.verify",))
    ]
    serializer_class = PlatformPaymentVerifySerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=str,
                location=OpenApiParameter.HEADER,
                required=True,
                description="Unique token preventing duplicate payment verification.",
            )
        ],
        request=PlatformPaymentVerifySerializer,
        responses={
            200: PaymentTransactionSerializer,
            400: OpenApiResponse(description="Invalid payment verification payload"),
            404: OpenApiResponse(description="Payment transaction not found"),
            409: OpenApiResponse(description="Invalid invoice or payment state"),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request, payment_id: uuid.UUID) -> Response:
        serializer = PlatformPaymentVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None

        idem_key = str(request.headers.get("Idempotency-Key", "")).strip()
        req_payload = {**data, "payment_id": str(payment_id)}
        ip_addr = extract_client_ip(request._request)
        req_id = get_current_request_id()
        actor_id = ctx.user.id

        def _handle() -> tuple[int, dict[str, Any]]:
            payment = verify_payment_transaction(
                actor_user_id=actor_id,
                payment_id=payment_id,
                decision=data["decision"],
                reason=data["reason"],
                notes=data.get("notes", ""),
                ip_address=ip_addr,
                request_id=req_id,
            )
            return 200, dict(PaymentTransactionSerializer(payment).data)

        status_code, body, replayed = execute_idempotent_operation(
            tenant_id=None,
            endpoint="POST:/api/v1/platform/payments/{id}/verify/",
            idempotency_key=idem_key,
            request_payload=req_payload,
            handler=_handle,
        )
        resp = Response(body, status=status_code)
        if replayed:
            resp["X-Idempotent-Replay"] = "true"
        return resp


class PlatformSupportTicketView(GenericAPIView[SupportTicket]):
    """List or triage cross-tenant support_tickets (GOV-015 gated)."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [
        require_platform_permissions(
            resolver=lambda _req: (resolve_support_triage_permission_code(),)
        )
    ]
    serializer_class = SupportTicketSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(name="status", type=str, required=False),
            OpenApiParameter(name="priority", type=str, required=False),
            OpenApiParameter(name="tenant_id", type=str, required=False),
        ],
        responses={200: SupportTicketSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        status_f = str(request.query_params.get("status") or "").strip()
        priority_f = str(request.query_params.get("priority") or "").strip()
        raw_tid = request.query_params.get("tenant_id")
        if status_f and status_f not in SupportTicketStatus.values:
            raise ValidationDomainError(f"Unsupported ticket status '{status_f}'.")
        if priority_f and priority_f not in SupportTicketPriority.values:
            raise ValidationDomainError(f"Unsupported priority '{priority_f}'.")

        active_gate = resolve_support_triage_permission_code()
        with platform_admin_db_context():
            qs = SupportTicket.objects.all().order_by("-created_at")
            if status_f:
                qs = qs.filter(status=status_f)
            if priority_f:
                qs = qs.filter(priority=priority_f)
            if raw_tid:
                try:
                    qs = qs.filter(tenant_id=coerce_uuid(raw_tid))
                except (ValueError, TypeError) as exc:
                    raise ValidationDomainError(
                        "Invalid UUID for query parameter 'tenant_id'."
                    ) from exc
            page = self.paginate_queryset(qs)
            if page is not None:
                resp = self.get_paginated_response(
                    SupportTicketSerializer(page, many=True).data
                )
                resp["X-LabOps-Support-Gate"] = active_gate
                return resp
            resp = Response(
                {"results": SupportTicketSerializer(qs, many=True).data}, status=200
            )
            resp["X-LabOps-Support-Gate"] = active_gate
            return resp


class PlatformSupportTicketDetailView(GenericAPIView[SupportTicket]):
    """Retrieve or triage a specific support_tickets row (GOV-015 gated)."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [
        require_platform_permissions(
            resolver=lambda _req: (resolve_support_triage_permission_code(),)
        )
    ]
    serializer_class = SupportTicketSerializer

    @extend_schema(responses={200: SupportTicketSerializer})
    def get(self, request: Request, ticket_id: uuid.UUID) -> Response:
        active_gate = resolve_support_triage_permission_code()
        with platform_admin_db_context():
            ticket = SupportTicket.objects.filter(id=ticket_id).first()
            if ticket is None:
                raise ResourceNotFoundDomainError("Support ticket was not found.")
        resp = Response(SupportTicketSerializer(ticket).data, status=200)
        resp["X-LabOps-Support-Gate"] = active_gate
        return resp

    @extend_schema(
        request=PlatformSupportTicketUpdateSerializer,
        responses={200: SupportTicketSerializer},
    )
    def patch(self, request: Request, ticket_id: uuid.UUID) -> Response:
        serializer = PlatformSupportTicketUpdateSerializer(
            data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        target_id = ticket_id
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None

        clear_assignee = (
            "assigned_platform_user_id" in request.data
            and data.get("assigned_platform_user_id") is None
        )
        updated = SupportTicketService.update_ticket(
            actor_user_id=ctx.user.id,
            ticket_id=target_id,
            status=data.get("status"),
            priority=data.get("priority"),
            assigned_platform_user_id=data.get("assigned_platform_user_id"),
            clear_assignee=clear_assignee,
            reason=data["reason"],
            ip_address=extract_client_ip(request._request),
            request_id=get_current_request_id(),
        )
        resp = Response(SupportTicketSerializer(updated).data, status=200)
        resp["X-LabOps-Support-Gate"] = resolve_support_triage_permission_code()
        return resp
