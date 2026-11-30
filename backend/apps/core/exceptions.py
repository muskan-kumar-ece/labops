"""Standard error envelope and DRF exception handler (API_ERROR_HANDLING.md §2)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from django.conf import settings
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import (
    APIException,
    AuthenticationFailed,
    MethodNotAllowed,
    NotAuthenticated,
    NotFound,
    ParseError,
    PermissionDenied,
    Throttled,
    ValidationError,
)
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_default_handler

from apps.core.logging import get_current_request_id

logger = logging.getLogger("labops.errors")


class LabOpsAPIError(APIException):
    """Base typed domain exception serialized to API_ERROR_HANDLING.md envelope."""

    status_code: int = status.HTTP_400_BAD_REQUEST
    default_code = "VALIDATION_ERROR"
    default_detail = "The request could not be processed."

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
        field_errors: dict[str, list[dict[str, str]]] | None = None,
    ) -> None:
        self.error_code = code or self.default_code
        if status_code is not None:
            self.status_code = status_code
        self.details = details or {}
        self.field_errors = field_errors or {}
        super().__init__(detail=message or self.default_detail, code=self.error_code)


class ValidationDomainError(LabOpsAPIError):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "VALIDATION_ERROR"
    default_detail = "One or more input fields failed validation."


class AuthenticationRequiredError(LabOpsAPIError):
    status_code = status.HTTP_401_UNAUTHORIZED
    default_code = "AUTHENTICATION_REQUIRED"
    default_detail = "Authentication credentials were not provided or are invalid."


class PermissionDeniedDomainError(LabOpsAPIError):
    status_code = status.HTTP_403_FORBIDDEN
    default_code = "PERMISSION_DENIED"
    default_detail = "You do not have permission to perform this action."


class TenantAccessDeniedError(LabOpsAPIError):
    status_code = status.HTTP_403_FORBIDDEN
    default_code = "TENANT_ACCESS_DENIED"
    default_detail = "Access to this tenant workspace is denied."


class SubscriptionExpiredError(LabOpsAPIError):
    status_code = status.HTTP_403_FORBIDDEN
    default_code = "SUBSCRIPTION_EXPIRED"
    default_detail = (
        "Your institution's operational write access is disabled under grace or expiry."
    )


class QuotaExceededError(LabOpsAPIError):
    status_code = status.HTTP_403_FORBIDDEN
    default_code = "QUOTA_EXCEEDED"
    default_detail = (
        "Your subscription capacity quota for this resource has been reached."
    )


class ResourceNotFoundDomainError(LabOpsAPIError):
    status_code = status.HTTP_404_NOT_FOUND
    default_code = "RESOURCE_NOT_FOUND"
    default_detail = "The requested resource was not found."


class BookingConflictError(LabOpsAPIError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "BOOKING_CONFLICT"
    default_detail = (
        "The selected resource is already reserved during the requested slot."
    )


class InsufficientStockError(LabOpsAPIError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "INSUFFICIENT_STOCK"
    default_detail = "Insufficient consumable balance available for this transaction."


class AssetHasHistoryError(LabOpsAPIError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "ASSET_HAS_OPERATIONAL_HISTORY"
    default_detail = (
        "Assets with operational history cannot be deleted; "
        "transition to DECOMMISSIONED or DISPOSED instead."
    )


class IdempotencyKeyMismatchError(LabOpsAPIError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_code = "IDEMPOTENCY_KEY_MISMATCH"
    default_detail = "The supplied Idempotency-Key was reused with a different payload."


class FileTooLargeError(LabOpsAPIError):
    status_code = status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    default_code = "FILE_TOO_LARGE"
    default_detail = "The uploaded file exceeds the allowed size limit."


class UnsupportedFileTypeError(LabOpsAPIError):
    status_code = status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
    default_code = "UNSUPPORTED_FILE_TYPE"
    default_detail = "The uploaded file extension, MIME type, or content is rejected."


class ServiceUnavailableDomainError(LabOpsAPIError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_code = "SERVICE_UNAVAILABLE"
    default_detail = "A required backing service is currently unavailable."


def build_error_envelope(
    *,
    code: str,
    message: str,
    status_code: int,
    request_id: str | None = None,
    details: dict[str, Any] | None = None,
    field_errors: dict[str, list[dict[str, str]]] | None = None,
) -> dict[str, Any]:
    """Construct canonical API_ERROR_HANDLING.md §2 JSON error payload."""
    return {
        "error": {
            "code": code,
            "message": message,
            "status": status_code,
            "request_id": request_id or get_current_request_id() or "req_untracked",
            "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "details": details or {},
            "field_errors": field_errors or {},
        }
    }


def _normalize_drf_field_errors(detail: Any) -> dict[str, list[dict[str, str]]]:
    """Convert DRF ValidationError structures to {field: [{code, message}]}."""
    if isinstance(detail, dict):
        result: dict[str, list[dict[str, str]]] = {}
        for field, items in detail.items():
            if isinstance(items, list):
                result[str(field)] = [
                    {
                        "code": str(getattr(item, "code", "INVALID")).upper(),
                        "message": str(item),
                    }
                    for item in items
                ]
            else:
                result[str(field)] = [
                    {
                        "code": str(getattr(items, "code", "INVALID")).upper(),
                        "message": str(items),
                    }
                ]
        return result
    if isinstance(detail, list):
        return {
            "non_field_errors": [
                {
                    "code": str(getattr(item, "code", "INVALID")).upper(),
                    "message": str(item),
                }
                for item in detail
            ]
        }
    return {
        "non_field_errors": [
            {
                "code": str(getattr(detail, "code", "INVALID")).upper(),
                "message": str(detail),
            }
        ]
    }


def labops_exception_handler(exc: Exception, context: dict[str, Any]) -> Response:
    """Global DRF exception handler enforcing safe, consistent JSON errors."""
    request = context.get("request")
    request_id = (
        getattr(request, "request_id", None)
        or get_current_request_id()
        or "req_untracked"
    )
    path = getattr(request, "path", "")
    method = getattr(request, "method", "")

    if isinstance(exc, LabOpsAPIError):
        payload = build_error_envelope(
            code=exc.error_code,
            message=str(exc.detail),
            status_code=exc.status_code,
            request_id=request_id,
            details=exc.details,
            field_errors=exc.field_errors,
        )
        return Response(payload, status=exc.status_code)

    drf_resp = drf_default_handler(exc, context)

    if isinstance(exc, DjangoValidationError):
        messages = (
            list(exc.messages) if hasattr(exc, "messages") else ["Invalid input value."]
        )
        return Response(
            build_error_envelope(
                code="VALIDATION_ERROR",
                message=messages[0] if messages else "Invalid input value.",
                status_code=status.HTTP_400_BAD_REQUEST,
                request_id=request_id,
                field_errors={
                    "non_field_errors": [
                        {"code": "INVALID", "message": msg} for msg in messages
                    ]
                },
            ),
            status=status.HTTP_400_BAD_REQUEST,
        )

    if isinstance(exc, ValidationError):
        return Response(
            build_error_envelope(
                code="VALIDATION_ERROR",
                message="One or more input fields failed validation.",
                status_code=status.HTTP_400_BAD_REQUEST,
                request_id=request_id,
                field_errors=_normalize_drf_field_errors(exc.detail),
            ),
            status=status.HTTP_400_BAD_REQUEST,
        )

    if isinstance(exc, ParseError):
        return Response(
            build_error_envelope(
                code="MALFORMED_REQUEST",
                message="Malformed request syntax or JSON payload.",
                status_code=status.HTTP_400_BAD_REQUEST,
                request_id=request_id,
            ),
            status=status.HTTP_400_BAD_REQUEST,
        )

    if isinstance(exc, (NotAuthenticated, AuthenticationFailed)):
        return Response(
            build_error_envelope(
                code="AUTHENTICATION_REQUIRED",
                message="Authentication is required to access this resource.",
                status_code=status.HTTP_401_UNAUTHORIZED,
                request_id=request_id,
            ),
            status=status.HTTP_401_UNAUTHORIZED,
        )

    if isinstance(exc, (PermissionDenied, DjangoPermissionDenied)):
        return Response(
            build_error_envelope(
                code="PERMISSION_DENIED",
                message="You do not have permission to perform this action.",
                status_code=status.HTTP_403_FORBIDDEN,
                request_id=request_id,
            ),
            status=status.HTTP_403_FORBIDDEN,
        )

    if isinstance(exc, (Http404, NotFound)):
        return Response(
            build_error_envelope(
                code="RESOURCE_NOT_FOUND",
                message="The requested resource was not found.",
                status_code=status.HTTP_404_NOT_FOUND,
                request_id=request_id,
            ),
            status=status.HTTP_404_NOT_FOUND,
        )

    if isinstance(exc, MethodNotAllowed):
        return Response(
            build_error_envelope(
                code="METHOD_NOT_ALLOWED",
                message="HTTP method is not allowed for this endpoint.",
                status_code=status.HTTP_405_METHOD_NOT_ALLOWED,
                request_id=request_id,
            ),
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    if isinstance(exc, Throttled):
        wait = int(getattr(exc, "wait", None) or 60)
        resp = Response(
            build_error_envelope(
                code="RATE_LIMIT_EXCEEDED",
                message="Too many requests. Please wait before retrying.",
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                request_id=request_id,
                details={"retry_after_seconds": wait},
            ),
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )
        resp["Retry-After"] = str(wait)
        return resp

    if drf_resp is not None and 400 <= drf_resp.status_code < 500:
        return Response(
            build_error_envelope(
                code="REQUEST_ERROR",
                message="The request could not be completed.",
                status_code=drf_resp.status_code,
                request_id=request_id,
            ),
            status=drf_resp.status_code,
        )

    # 5xx / Unexpected DB / RLS / Server Error: never leak SQL or stack traces.
    logger.error(
        "Unhandled server exception",
        exc_info=exc if bool(getattr(settings, "DEBUG", False)) else None,
        extra={
            "request_id": request_id,
            "path": path,
            "method": method,
            "error_code": "INTERNAL_SERVER_ERROR",
        },
    )
    return Response(
        build_error_envelope(
            code="INTERNAL_SERVER_ERROR",
            message=(
                "An unexpected internal error occurred. "
                "Reference request_id for support."
            ),
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            request_id=request_id,
        ),
        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )
