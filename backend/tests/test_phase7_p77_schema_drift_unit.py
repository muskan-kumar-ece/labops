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


@pytest.mark.unit
def test_compare_openapi_specs_detects_nested_schema_and_enum_drift() -> None:
    committed = {
        "openapi": "3.0.3",
        "info": {"title": "LabOps", "version": "1.0.0"},
        "paths": {"/api/v1/x/": {"get": {"operationId": "x_list"}}},
        "components": {
            "schemas": {
                "StatusEnum": {"type": "string", "enum": ["ACTIVE", "CANCELLED"]},
            }
        },
    }
    live = {
        "openapi": "3.0.3",
        "info": {"title": "LabOps", "version": "1.0.0"},
        "paths": {"/api/v1/x/": {"get": {"operationId": "x_list"}}},
        "components": {
            "schemas": {
                "StatusEnum": {
                    "type": "string",
                    "enum": ["ACTIVE", "COMPLETED", "CANCELLED"],
                },
            }
        },
    }

    report = compare_openapi_specs(live, committed)
    assert report.in_sync is False
    assert report.schemas_diff.modified == ("StatusEnum",)
    assert "StatusEnum" in "\n".join(format_drift_lines(report))


@pytest.mark.unit
def test_verify_openapi_yaml_matches_live_rejects_missing_or_invalid_file(
    tmp_path,
) -> None:
    missing = tmp_path / "missing.yaml"
    with pytest.raises(FileNotFoundError):
        verify_openapi_yaml_matches_live(missing)

    invalid_scalar = tmp_path / "scalar.yaml"
    invalid_scalar.write_text("- not-a-mapping\n", encoding="utf-8")
    with pytest.raises(ValueError, match="mapping"):
        verify_openapi_yaml_matches_live(invalid_scalar)


@pytest.mark.unit
def test_check_openapi_drift_main_returns_nonzero_on_drift_and_error(
    monkeypatch,
    tmp_path,
    capsys,
) -> None:
    import scripts.check_openapi_drift as drift_mod

    spec_a = {"openapi": "3.0.3", "info": {"version": "1.0"}, "paths": {}}
    spec_b = {
        "openapi": "3.0.3",
        "info": {"version": "1.0"},
        "paths": {
            "/api/v1/extra/": {"get": {"responses": {"200": {"description": "ok"}}}}
        },
    }

    monkeypatch.setattr(
        drift_mod,
        "verify_openapi_yaml_matches_live",
        lambda *_a, **_kw: compare_openapi_specs(spec_a, spec_a),
    )
    assert drift_mod.main() == 0

    monkeypatch.setattr(
        drift_mod,
        "verify_openapi_yaml_matches_live",
        lambda *_a, **_kw: compare_openapi_specs(spec_b, spec_a),
    )
    assert drift_mod.main() == 1
    assert "/api/v1/extra/" in capsys.readouterr().err

    missing = tmp_path / "absent.yaml"
    monkeypatch.setattr(
        drift_mod,
        "verify_openapi_yaml_matches_live",
        lambda *_a, **_kw: verify_openapi_yaml_matches_live(missing),
    )
    assert drift_mod.main() == 1
    assert "ERROR: OpenAPI schema verification failed" in capsys.readouterr().err
