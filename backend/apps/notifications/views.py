"""Member-scoped /api/v1/notifications/ inbox, read & preferences APIs."""

from __future__ import annotations

from typing import Any, cast

from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.request import Request
from rest_framework.response import Response

from apps.core.exceptions import ValidationDomainError
from apps.core.middleware import get_verified_request_context
from apps.core.tenancy import coerce_uuid, tenant_context
from apps.notifications.models import Notification
from apps.notifications.serializers import (
    NotificationMarkAllReadResponseSerializer,
    NotificationPreferencesUpdateSerializer,
    NotificationSerializer,
    PaginatedNotificationListResponseSerializer,
)
from apps.notifications.services import (
    get_effective_preferences,
    list_member_notifications,
    mark_all_notifications_read,
    mark_notification_read,
    update_member_preferences,
)
from apps.organizations.auth import LabOpsCookieJWTAuthentication
from apps.permissions.evaluator import TenantWorkspaceMemberRequired


class _NotificationTenantView(GenericAPIView[Any]):
    """Active tenant member base view (open read/write even on renewal lock)."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [TenantWorkspaceMemberRequired]

    def dispatch(self, request: Any, *args: Any, **kwargs: Any) -> Any:
        ctx = get_verified_request_context(request)
        if ctx is not None and ctx.tenant_id is not None:
            with tenant_context(ctx.tenant_id):
                return super().dispatch(request, *args, **kwargs)
        return super().dispatch(request, *args, **kwargs)


class NotificationListView(_NotificationTenantView):
    """List current member's notifications with total unread_count."""

    serializer_class = NotificationSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="is_read",
                type=bool,
                required=False,
                description="Filter notifications by read status (true or false).",
            )
        ],
        responses={200: PaginatedNotificationListResponseSerializer},
    )
    def get(self, request: Request) -> Response:
        ctx = get_verified_request_context(request._request)
        assert (
            ctx is not None and ctx.tenant_id is not None and ctx.membership is not None
        )
        raw_read = request.query_params.get("is_read")
        is_read_filter: bool | None = None
        if raw_read is not None and raw_read != "":
            low = raw_read.strip().lower()
            if low == "true":
                is_read_filter = True
            elif low == "false":
                is_read_filter = False
            else:
                raise ValidationDomainError("is_read must be 'true' or 'false'.")

        qs, unread_count = list_member_notifications(
            tenant_id=ctx.tenant_id,
            membership_id=ctx.membership.id,
            is_read=is_read_filter,
        )
        page = self.paginate_queryset(qs)
        if page is not None:
            resp = self.get_paginated_response(
                NotificationSerializer(page, many=True).data
            )
            if isinstance(resp.data, dict):
                resp.data["unread_count"] = unread_count
            return resp
        return Response(
            {
                "count": qs.count(),
                "next": None,
                "previous": None,
                "unread_count": unread_count,
                "results": NotificationSerializer(qs, many=True).data,
            },
            status=200,
        )


class NotificationMarkReadView(_NotificationTenantView):
    """Mark one notification belonging to current member as read."""

    serializer_class = NotificationSerializer

    @extend_schema(
        request=None,
        responses={
            200: NotificationSerializer,
            404: OpenApiResponse(description="Notification not found"),
        },
    )
    def post(self, request: Request, notification_id: str) -> Response:
        ctx = get_verified_request_context(request._request)
        assert (
            ctx is not None and ctx.tenant_id is not None and ctx.membership is not None
        )
        notif = mark_notification_read(
            tenant_id=ctx.tenant_id,
            membership_id=ctx.membership.id,
            notification_id=coerce_uuid(notification_id),
        )
        return Response(NotificationSerializer(notif).data, status=200)


class NotificationMarkAllReadView(_NotificationTenantView):
    """Mark all unread notifications for current member as read."""

    serializer_class = NotificationMarkAllReadResponseSerializer

    @extend_schema(
        request=None, responses={200: NotificationMarkAllReadResponseSerializer}
    )
    def post(self, request: Request) -> Response:
        ctx = get_verified_request_context(request._request)
        assert (
            ctx is not None and ctx.tenant_id is not None and ctx.membership is not None
        )
        updated = mark_all_notifications_read(
            tenant_id=ctx.tenant_id,
            membership_id=ctx.membership.id,
        )
        return Response({"updated_count": updated}, status=200)


class NotificationPreferencesView(_NotificationTenantView):
    """Get or update member notification preferences across 10 categories."""

    serializer_class = NotificationPreferencesUpdateSerializer

    @extend_schema(responses={200: NotificationPreferencesUpdateSerializer})
    def get(self, request: Request) -> Response:
        ctx = get_verified_request_context(request._request)
        assert (
            ctx is not None and ctx.tenant_id is not None and ctx.membership is not None
        )
        rows = get_effective_preferences(
            tenant_id=ctx.tenant_id, membership_id=ctx.membership.id
        )
        return Response({"preferences": rows}, status=200)

    @extend_schema(
        request=NotificationPreferencesUpdateSerializer,
        responses={200: NotificationPreferencesUpdateSerializer},
    )
    def put(self, request: Request) -> Response:
        serializer = NotificationPreferencesUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        ctx = get_verified_request_context(request._request)
        assert (
            ctx is not None and ctx.tenant_id is not None and ctx.membership is not None
        )
        rows = update_member_preferences(
            tenant_id=ctx.tenant_id,
            membership_id=ctx.membership.id,
            preferences_patch=list(data["preferences"]),
        )
        return Response({"preferences": rows}, status=200)


_ = Notification
