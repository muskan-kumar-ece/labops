"""Liveness and PostgreSQL/Redis readiness health probe views."""

from __future__ import annotations

import ssl
from typing import Any

from django.conf import settings
from django.db import connection
from drf_spectacular.utils import OpenApiResponse, extend_schema
from redis import Redis
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.env_validation import assert_non_bypassrls_runtime_role
from apps.core.exceptions import ResourceNotFoundDomainError, build_error_envelope
from apps.core.logging import get_current_request_id


class HealthStatusSerializer(serializers.Serializer[dict[str, str]]):
    """OpenAPI schema serializer for health probe responses."""

    status = serializers.CharField()
    service = serializers.CharField()
    request_id = serializers.CharField()


class LivenessProbeView(APIView):
    """Lightweight liveness check confirming Django process loop responds."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["System Health"],
        summary="Service liveness probe",
        responses={200: OpenApiResponse(response=HealthStatusSerializer)},
    )
    def get(self, request: Request) -> Response:
        req_id = (
            getattr(request, "request_id", None) or get_current_request_id() or "req"
        )
        return Response(
            {"status": "live", "service": "labops-api", "request_id": req_id},
            status=status.HTTP_200_OK,
        )


class ReadinessProbeView(APIView):
    """Readiness probe verifying PostgreSQL (labops_app role) and Redis connectivity."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["System Health"],
        summary="Database and Redis readiness probe",
        responses={200: OpenApiResponse(response=HealthStatusSerializer)},
    )
    def get(self, request: Request) -> Response:
        req_id = (
            getattr(request, "request_id", None) or get_current_request_id() or "req"
        )
        failed_checks: list[str] = []

        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1;")
                cursor.fetchone()
                if bool(getattr(settings, "LABOPS_VERIFY_DB_ROLE_ON_STARTUP", False)):
                    assert_non_bypassrls_runtime_role(cursor)
        except Exception:
            failed_checks.append("postgresql")

        try:
            redis_kwargs: dict[str, Any] = {
                "socket_connect_timeout": 1.5,
                "socket_timeout": 1.5,
            }
            if str(settings.REDIS_URL).strip().lower().startswith("rediss://"):
                redis_kwargs["ssl_cert_reqs"] = ssl.CERT_REQUIRED
                redis_kwargs["ssl_check_hostname"] = bool(
                    getattr(settings, "REDIS_SSL_CHECK_HOSTNAME", True)
                )
            redis_client = Redis.from_url(
                settings.REDIS_URL,
                **redis_kwargs,
            )
            try:
                redis_client.ping()
            finally:
                redis_client.close()
        except Exception:
            failed_checks.append("redis")

        if failed_checks:
            return Response(
                build_error_envelope(
                    code="SERVICE_UNAVAILABLE",
                    message=(
                        "One or more backing dependencies failed readiness checks."
                    ),
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    request_id=req_id,
                    details={"unhealthy_dependencies": failed_checks},
                ),
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        return Response(
            {"status": "ready", "service": "labops-api", "request_id": req_id},
            status=status.HTTP_200_OK,
        )


@extend_schema(exclude=True)
class APINotFoundView(APIView):
    """Return canonical JSON 404 envelope for unknown /api/v1/* endpoints."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]

    def get(self, request: Request, *args: object, **kwargs: object) -> Response:
        del request, args, kwargs
        raise ResourceNotFoundDomainError()

    post = get
    put = get
    patch = get
    delete = get
    options = get
    head = get
