"""Export OpenAPI v1 schema deterministically from Django drf-spectacular."""

from __future__ import annotations

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
SCHEMA_OUT = BACKEND_DIR / "schema" / "openapi-v1.yaml"


def main() -> None:
    sys.path.insert(0, str(BACKEND_DIR))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.test")

    import django
    from django.core.management import call_command

    django.setup()
    SCHEMA_OUT.parent.mkdir(parents=True, exist_ok=True)
    call_command(
        "spectacular",
        file=str(SCHEMA_OUT),
        validate=True,
        fail_on_warn=True,
    )
    print(f"Generated valid OpenAPI schema at {SCHEMA_OUT}")


if __name__ == "__main__":
    main()
