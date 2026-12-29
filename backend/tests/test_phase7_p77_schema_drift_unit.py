"""Offline OpenAPI schema validation & semantic drift tests (FND-P77-04)."""

from __future__ import annotations

import pytest

from scripts.check_openapi_drift import (
    compare_openapi_specs,
    format_drift_lines,
    verify_openapi_yaml_matches_live,
)


@pytest.mark.unit
def test_p77_openapi_yaml_matches_live_spectacular_without_drift() -> None:
    """Verify validated live OpenAPI v1 matches committed schema/openapi-v1.yaml."""
    report = verify_openapi_yaml_matches_live()
    assert report.in_sync is True, "\n".join(format_drift_lines(report))
    assert report.paths_diff.has_changes is False
    assert report.schemas_diff.has_changes is False


@pytest.mark.unit
def test_p77_openapi_drift_comparator_ignores_key_order_flags_drift() -> None:
    """Ensure semantic dict comparator handles formatting changes but catches drift."""
    committed = {
        "openapi": "3.0.3",
        "paths": {"/api/v1/health/": {"get": {"responses": {"200": {"ok": True}}}}},
        "components": {"schemas": {"Alpha": {"type": "object"}}},
    }
    reordered_live = {
        "components": {"schemas": {"Alpha": {"type": "object"}}},
        "paths": {"/api/v1/health/": {"get": {"responses": {"200": {"ok": True}}}}},
        "openapi": "3.0.3",
    }
    clean_report = compare_openapi_specs(reordered_live, committed)
    assert clean_report.in_sync is True

    drifted_live = {
        "openapi": "3.0.3",
        "paths": {
            "/api/v1/health/": {"get": {"responses": {"200": {"ok": True}}}},
            "/api/v1/new-route/": {"get": {"responses": {"200": {"ok": True}}}},
        },
        "components": {
            "schemas": {"Alpha": {"type": "string", "nullable": True}},
        },
    }
    drift_report = compare_openapi_specs(drifted_live, committed)
    assert drift_report.in_sync is False
    assert drift_report.paths_diff.added == ("/api/v1/new-route/",)
    assert drift_report.schemas_diff.modified == ("Alpha",)
    msg = "\n".join(format_drift_lines(drift_report))
    assert "/api/v1/new-route/" in msg
    assert "Alpha" in msg
