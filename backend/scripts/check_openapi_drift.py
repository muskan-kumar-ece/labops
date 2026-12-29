"""Verify live drf-spectacular OpenAPI v1 output matches schema/openapi-v1.yaml.

Compares parsed YAML mappings semantically (ignoring formatting, comments, key
serialization differences, and OS line endings) while preserving strict
`manage.py spectacular --validate --fail-on-warn` checks.
"""

from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

BACKEND_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCHEMA_PATH = BACKEND_ROOT / "schema" / "openapi-v1.yaml"


@dataclass(frozen=True, slots=True)
class MappingDiff:
    """Deterministic key-level semantic diff across two OpenAPI mappings."""

    added: tuple[str, ...]
    removed: tuple[str, ...]
    modified: tuple[str, ...]

    @property
    def has_changes(self) -> bool:
        return bool(self.added or self.removed or self.modified)


@dataclass(frozen=True, slots=True)
class OpenApiDriftReport:
    """Semantic comparison summary between live and committed OpenAPI specs."""

    in_sync: bool
    top_level_diff: MappingDiff
    paths_diff: MappingDiff
    schemas_diff: MappingDiff


def _diff_mappings(
    live_map: Mapping[str, Any], committed_map: Mapping[str, Any]
) -> MappingDiff:
    live_keys = set(live_map.keys())
    committed_keys = set(committed_map.keys())
    added = tuple(sorted(live_keys - committed_keys))
    removed = tuple(sorted(committed_keys - live_keys))
    modified = tuple(
        sorted(
            key
            for key in (live_keys & committed_keys)
            if live_map[key] != committed_map[key]
        )
    )
    return MappingDiff(added=added, removed=removed, modified=modified)


def compare_openapi_specs(
    live_spec: Mapping[str, Any],
    committed_spec: Mapping[str, Any],
) -> OpenApiDriftReport:
    """Compare two loaded OpenAPI dictionaries semantically."""
    if live_spec == committed_spec:
        empty = MappingDiff(added=(), removed=(), modified=())
        return OpenApiDriftReport(
            in_sync=True,
            top_level_diff=empty,
            paths_diff=empty,
            schemas_diff=empty,
        )

    top_level_diff = _diff_mappings(live_spec, committed_spec)
    live_paths = live_spec.get("paths")
    committed_paths = committed_spec.get("paths")
    paths_diff = _diff_mappings(
        live_paths if isinstance(live_paths, Mapping) else {},
        committed_paths if isinstance(committed_paths, Mapping) else {},
    )
    live_comp = live_spec.get("components")
    committed_comp = committed_spec.get("components")
    live_schemas = live_comp.get("schemas") if isinstance(live_comp, Mapping) else {}
    committed_schemas = (
        committed_comp.get("schemas") if isinstance(committed_comp, Mapping) else {}
    )
    schemas_diff = _diff_mappings(
        live_schemas if isinstance(live_schemas, Mapping) else {},
        committed_schemas if isinstance(committed_schemas, Mapping) else {},
    )
    return OpenApiDriftReport(
        in_sync=False,
        top_level_diff=top_level_diff,
        paths_diff=paths_diff,
        schemas_diff=schemas_diff,
    )


def format_drift_lines(report: OpenApiDriftReport) -> list[str]:
    """Format human-readable drift details for CLI and CI logs."""
    lines: list[str] = []
    sections = (
        ("paths", report.paths_diff),
        ("components.schemas", report.schemas_diff),
        ("top-level keys", report.top_level_diff),
    )
    for label, diff in sections:
        if diff.added:
            lines.append(f"  - Missing from committed {label}: {', '.join(diff.added)}")
        if diff.removed:
            lines.append(f"  - Stale in committed {label}: {', '.join(diff.removed)}")
        if diff.modified:
            lines.append(f"  - Changed in {label}: {', '.join(diff.modified)}")
    return lines


def verify_openapi_yaml_matches_live(
    schema_path: Path = DEFAULT_SCHEMA_PATH,
) -> OpenApiDriftReport:
    """Run spectacular validation, generate fresh YAML, and compare semantically."""
    if str(BACKEND_ROOT) not in sys.path:
        sys.path.insert(0, str(BACKEND_ROOT))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.test")

    import django
    from django.core.management import call_command

    django.setup()

    if not schema_path.exists():
        raise FileNotFoundError(f"Committed OpenAPI schema not found: {schema_path}")

    with tempfile.TemporaryDirectory(prefix="labops-openapi-drift-") as tmp_dir:
        live_yaml_path = Path(tmp_dir) / "openapi-v1.live.yaml"
        call_command(
            "spectacular",
            validate=True,
            fail_on_warn=True,
            file=str(live_yaml_path),
        )
        live_spec = yaml.safe_load(live_yaml_path.read_text(encoding="utf-8"))
        committed_spec = yaml.safe_load(schema_path.read_text(encoding="utf-8"))

    if not isinstance(live_spec, Mapping) or not isinstance(committed_spec, Mapping):
        raise ValueError("Loaded OpenAPI specifications must be YAML mappings.")

    return compare_openapi_specs(live_spec, committed_spec)


def main() -> int:
    """CLI entrypoint returning zero when validated live schema matches committed."""
    try:
        report = verify_openapi_yaml_matches_live()
    except Exception as exc:
        print(
            f"ERROR: OpenAPI schema verification failed: {exc}",
            file=sys.stderr,
        )
        return 1

    if report.in_sync:
        print(
            "OpenAPI schema check passed: backend/schema/openapi-v1.yaml "
            "matches live drf-spectacular output."
        )
        return 0

    print(
        "ERROR: Semantic OpenAPI schema drift detected against "
        "backend/schema/openapi-v1.yaml.",
        file=sys.stderr,
    )
    for line in format_drift_lines(report):
        print(line, file=sys.stderr)
    print(
        "Fix: cd backend && python manage.py spectacular --validate --fail-on-warn "
        "--file schema/openapi-v1.yaml && cd ../frontend && npm run api:generate "
        "&& npx prettier --write lib/api/generated/v1.ts",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
