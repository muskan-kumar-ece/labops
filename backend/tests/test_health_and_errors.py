"""Phase-0 tests for health probes, request-id correlation, and error envelopes."""

from __future__ import annotations

import importlib
import os
from unittest.mock import MagicMock, patch

import pytest
from django.test import override_settings
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient, APIRequestFactory

from apps.core.exceptions import (
    BookingConflictError,
    QuotaExceededError,
    SubscriptionExpiredError,
    labops_exception_handler,
)

pytestmark = pytest.mark.unit


def test_liveness_probe_returns_200_and_request_id(api_client: APIClient) -> None:
    response = api_client.get("/health/live/")
    assert response.status_code == 200
    assert response["X-Request-ID"].startswith("req_")
    payload = response.json()
    assert payload["status"] == "live"
    assert payload["service"] == "labops-api"
    assert payload["request_id"] == response["X-Request-ID"]


def test_readiness_probe_returns_503_sanitized_envelope_when_deps_fail(
    api_client: APIClient,
) -> None:
    with (
        patch("apps.core.health.connection.cursor", side_effect=OSError("db down")),
        patch("apps.core.health.Redis.from_url", side_effect=OSError("redis down")),
    ):
        response = api_client.get("/health/ready/")

    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert body["error"]["status"] == 503
    assert set(body["error"]["details"]["unhealthy_dependencies"]) == {
        "postgresql",
        "redis",
    }
    assert "field_errors" in body["error"]


def test_readiness_probe_returns_200_when_db_and_redis_healthy(
    api_client: APIClient,
) -> None:
    mock_cursor = MagicMock()
    mock_cursor.__enter__.return_value = mock_cursor
    mock_cursor.fetchone.side_effect = [(1,), (False, False)]

    mock_redis = MagicMock()
    with (
        patch("apps.core.health.connection.cursor", return_value=mock_cursor),
        patch("apps.core.health.Redis.from_url", return_value=mock_redis),
        override_settings(LABOPS_VERIFY_DB_ROLE_ON_STARTUP=True),
    ):
        response = api_client.get("/health/ready/")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    mock_redis.ping.assert_called_once()
    mock_redis.close.assert_called_once()


@pytest.mark.parametrize(
    ("exc", "expected_status", "expected_code"),
    [
        (BookingConflictError(), 409, "BOOKING_CONFLICT"),
        (
            QuotaExceededError(details={"entitlement_key": "max_assets"}),
            403,
            "QUOTA_EXCEEDED",
        ),
        (SubscriptionExpiredError(), 403, "SUBSCRIPTION_EXPIRED"),
    ],
)
def test_domain_exceptions_serialize_to_canonical_envelope(
    exc: Exception,
    expected_status: int,
    expected_code: str,
) -> None:
    factory = APIRequestFactory()
    request = factory.get("/api/v1/labops/assets/")
    request.request_id = "req_0193714b8e7270008c31a9f2d4e11024"  # type: ignore[attr-defined]

    response = labops_exception_handler(exc, {"request": request})
    assert response.status_code == expected_status
    err = response.data["error"]
    assert err["code"] == expected_code
    assert err["status"] == expected_status
    assert err["request_id"] == "req_0193714b8e7270008c31a9f2d4e11024"
    assert err["timestamp"].endswith("Z")
    assert isinstance(err["details"], dict)
    assert isinstance(err["field_errors"], dict)


def test_validation_error_normalizes_field_errors() -> None:
    factory = APIRequestFactory()
    request = factory.post("/api/v1/labops/bookings/")
    request.request_id = "req_validation_test"  # type: ignore[attr-defined]

    exc = ValidationError({"ends_at": ["End time must follow start time."]})
    response = labops_exception_handler(exc, {"request": request})

    assert response.status_code == 400
    err = response.data["error"]
    assert err["code"] == "VALIDATION_ERROR"
    assert err["field_errors"]["ends_at"][0]["message"] == (
        "End time must follow start time."
    )


def test_unhandled_500_scrubs_internal_sql_and_secrets() -> None:
    factory = APIRequestFactory()
    request = factory.get("/api/v1/labops/assets/")
    request.request_id = "req_internal_fail"  # type: ignore[attr-defined]

    secret_exc = RuntimeError(
        "FATAL SQLSTATE 42501: password=super_secret_token SELECT * FROM users"
    )
    response = labops_exception_handler(secret_exc, {"request": request})

    assert response.status_code == 500
    body_text = str(response.data)
    assert "42501" not in body_text
    assert "super_secret_token" not in body_text
    assert response.data["error"]["code"] == "INTERNAL_SERVER_ERROR"
    assert response.data["error"]["request_id"] == "req_internal_fail"


def test_unknown_api_v1_route_returns_canonical_json_404(
    api_client: APIClient,
) -> None:
    response = api_client.get("/api/v1/unknown-endpoint/")
    assert response.status_code == 404
    assert response["X-Request-ID"].startswith("req_")
    body = response.json()
    assert body["error"]["code"] == "RESOURCE_NOT_FOUND"
    assert body["error"]["status"] == 404
    assert body["error"]["request_id"] == response["X-Request-ID"]


def test_preci02_test_settings_honor_verify_db_role_env_var() -> None:
    import config.settings.test as test_settings

    try:
        cleaned_env = {
            k: v
            for k, v in os.environ.items()
            if k != "LABOPS_VERIFY_DB_ROLE_ON_STARTUP"
        }
        with patch.dict(os.environ, cleaned_env, clear=True):
            reloaded = importlib.reload(test_settings)
            assert reloaded.LABOPS_VERIFY_DB_ROLE_ON_STARTUP is False

        with patch.dict(os.environ, {"LABOPS_VERIFY_DB_ROLE_ON_STARTUP": "true"}):
            reloaded = importlib.reload(test_settings)
            assert reloaded.LABOPS_VERIFY_DB_ROLE_ON_STARTUP is True
    finally:
        importlib.reload(test_settings)


def test_preci02_readiness_probe_rejects_bypassrls_role_when_enabled(
    api_client: APIClient,
) -> None:
    mock_cursor = MagicMock()
    mock_cursor.__enter__.return_value = mock_cursor
    mock_cursor.fetchone.side_effect = [(1,), (False, True)]

    mock_redis = MagicMock()
    with (
        patch("apps.core.health.connection.cursor", return_value=mock_cursor),
        patch("apps.core.health.Redis.from_url", return_value=mock_redis),
        override_settings(LABOPS_VERIFY_DB_ROLE_ON_STARTUP=True),
    ):
        response = api_client.get("/health/ready/")

    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert body["error"]["details"]["unhealthy_dependencies"] == ["postgresql"]
