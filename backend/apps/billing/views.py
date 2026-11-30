"""Tenant-scoped billing, invoice & UTR payment views (/api/v1/billing/)."""

from __future__ import annotations

import uuid
from typing import Any, cast

from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.rate_limit import extract_client_ip
from apps.billing.models import BillingInvoice, SupportTicket
from apps.billing.serializers import (
    BillingInvoiceSerializer,
    PaymentProofSubmitSerializer,
    PaymentTransactionSerializer,
    SupportTicketSerializer,
    TenantSupportTicketCreateSerializer,
)
from apps.billing.services import (
    SupportTicketService,
    execute_idempotent_operation,
    submit_payment_proof,
)
from apps.core.middleware import get_verified_request_context
from apps.core.tenancy import coerce_uuid, tenant_context
from apps.organizations.auth import LabOpsCookieJWTAuthentication
from apps.permissions.evaluator import (
    EvaluatedRBAC,
    TenantWorkspaceMemberRequired,
    require_tenant_permissions,
)
from apps.subscriptions.serializers import (
    SubscriptionSerializer,
    TenantSubscriptionOverviewSerializer,
)
from apps.subscriptions.services import get_tenant_subscription_overview


class TenantBillingBaseView(GenericAPIView[Any]):
    """Tenant RLS wrapper explicitly exempt from EXPIRED_RESTRICTED write blocks."""

    authentication_classes = [LabOpsCookieJWTAuthentication]

    def dispatch(self, request: Any, *args: Any, **kwargs: Any) -> Any:
        ctx = get_verified_request_context(request)
        if ctx is not None and ctx.tenant_id is not None:
            with tenant_context(ctx.tenant_id):
                return super().dispatch(request, *args, **kwargs)
        return super().dispatch(request, *args, **kwargs)


class BillingSubscriptionView(TenantBillingBaseView):
    """View active/expired subscription, all 3 bundled modules, & quota usage."""

    permission_classes = [
        require_tenant_permissions(
            read=("billing.subscription.view", "billing.subscription.manage")
        )
    ]
    serializer_class = TenantSubscriptionOverviewSerializer

    @extend_schema(responses={200: TenantSubscriptionOverviewSerializer})
    def get(self, request: Request) -> Response:
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.tenant_id is not None
        overview = get_tenant_subscription_overview(tenant_id=ctx.tenant_id)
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


class BillingInvoiceListView(TenantBillingBaseView):
    """List tenant annual billing invoices & payment proofs (exempt from lockouts)."""

    permission_classes = [
        require_tenant_permissions(
            read=("billing.subscription.view", "billing.subscription.manage")
        )
    ]
    serializer_class = BillingInvoiceSerializer

    @extend_schema(responses={200: BillingInvoiceSerializer(many=True)})
    def get(self, request: Request) -> Response:
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.tenant_id is not None
        qs = (
            BillingInvoice.objects.for_tenant(ctx.tenant_id)
            .prefetch_related("payments")
            .order_by("-created_at")
        )
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(
                BillingInvoiceSerializer(page, many=True).data
            )
        return Response(
            {"results": BillingInvoiceSerializer(qs, many=True).data}, status=200
        )


class BillingInvoicePaymentSubmitView(TenantBillingBaseView):
    """Submit manual NEFT/RTGS/IMPS/Cheque UTR settlement proof for verification."""

    permission_classes = [
        require_tenant_permissions(write=("billing.subscription.manage",))
    ]
    serializer_class = PaymentProofSubmitSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=str,
                location=OpenApiParameter.HEADER,
                required=True,
                description="Unique token preventing duplicate payment submissions.",
            )
        ],
        request=PaymentProofSubmitSerializer,
        responses={
            201: PaymentTransactionSerializer,
            400: OpenApiResponse(
                description="Invalid payment proof payload or amount mismatch"
            ),
            404: OpenApiResponse(description="Invoice not found"),
            409: OpenApiResponse(description="Invoice is not in ISSUED state"),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request, invoice_id: str) -> Response:
        serializer = PaymentProofSubmitSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        ctx = get_verified_request_context(request._request)
        assert (
            ctx is not None
            and ctx.user is not None
            and ctx.tenant_id is not None
            and ctx.membership is not None
        )
        inv_uuid = coerce_uuid(invoice_id)
        idem_key = str(request.headers.get("Idempotency-Key", "")).strip()
        req_payload = {**data, "invoice_id": str(inv_uuid)}
        ip_addr = extract_client_ip(request._request)
        user_agent = str(request.META.get("HTTP_USER_AGENT", ""))[:512]
        tenant_id = ctx.tenant_id
        user_id = ctx.user.id
        membership_id = ctx.membership.id

        def _handle() -> tuple[int, dict[str, Any]]:
            payment = submit_payment_proof(
                tenant_id=tenant_id,
                invoice_id=inv_uuid,
                payment_method=data["payment_method"],
                amount_paise=int(data["amount_paise"]),
                reference_number=data["reference_number"],
                paid_on=data["paid_on"],
                proof_file_id=data.get("proof_file_id"),
                notes=data.get("notes", ""),
                actor_user_id=user_id,
                actor_membership_id=membership_id,
                ip_address=ip_addr,
                user_agent=user_agent,
            )
            return 201, cast(dict[str, Any], PaymentTransactionSerializer(payment).data)

        status_code, body, replayed = execute_idempotent_operation(
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/billing/invoices/{id}/payments/",
            idempotency_key=idem_key,
            request_payload=req_payload,
            handler=_handle,
        )
        _ = uuid.UUID(body["id"]) if "id" in body else None
        resp = Response(body, status=status_code)
        if replayed:
            resp["X-Idempotent-Replay"] = "true"
        return resp


class BillingSupportTicketListCreateView(TenantBillingBaseView):
    """List or create tenant support tickets (open during subscription lockouts)."""

    permission_classes = [TenantWorkspaceMemberRequired]
    serializer_class = SupportTicketSerializer

    @extend_schema(responses={200: SupportTicketSerializer(many=True)})
    def get(self, request: Request) -> Response:
        ctx = get_verified_request_context(request._request)
        assert (
            ctx is not None and ctx.tenant_id is not None and ctx.membership is not None
        )
        rbac = cast(EvaluatedRBAC | None, getattr(request, "labops_rbac", None))
        perms = rbac.permissions if rbac is not None else frozenset()
        qs = SupportTicket.objects.filter(tenant_id=ctx.tenant_id).order_by(
            "-created_at"
        )
        if not (
            {
                "billing.subscription.view",
                "billing.subscription.manage",
                "organization.profile.manage",
            }
            & perms
        ):
            qs = qs.filter(submitted_by_membership_id=ctx.membership.id)
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(
                SupportTicketSerializer(page, many=True).data
            )
        return Response(
            {"results": SupportTicketSerializer(qs, many=True).data}, status=200
        )

    @extend_schema(
        request=TenantSupportTicketCreateSerializer,
        responses={201: SupportTicketSerializer},
    )
    def post(self, request: Request) -> Response:
        serializer = TenantSupportTicketCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        ctx = get_verified_request_context(request._request)
        assert (
            ctx is not None
            and ctx.user is not None
            and ctx.tenant_id is not None
            and ctx.membership is not None
        )
        ticket = SupportTicketService.create_ticket(
            tenant_id=ctx.tenant_id,
            submitted_by_membership_id=ctx.membership.id,
            subject=data["subject"],
            description=data["description"],
            priority=data.get("priority", "NORMAL"),
            actor_user_id=ctx.user.id,
        )
        return Response(SupportTicketSerializer(ticket).data, status=201)
