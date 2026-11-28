"""Real PostgreSQL 16 verification tests (executed when PostgreSQL is available)."""

from __future__ import annotations

import pytest
from django.db import connection

from apps.core.env_validation import assert_non_bypassrls_runtime_role
from apps.core.tenancy import tenant_context

pytestmark = [pytest.mark.postgres_rls, pytest.mark.django_db]


def test_postgres_btree_gist_extension_and_non_bypassrls_role() -> None:
    """Verify PostgreSQL 16 prerequisites (PRC-03-01, PRC-04-01)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT extname FROM pg_extension "
            "WHERE extname IN ('btree_gist', 'pgcrypto');"
        )
        extensions = {row[0] for row in cursor.fetchall()}
        assert extensions == {"btree_gist", "pgcrypto"}

        assert_non_bypassrls_runtime_role(cursor)

        cursor.execute(
            """
            SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolbypassrls,
                   has_schema_privilege(rolname, 'public', 'CREATE')
            FROM pg_roles
            WHERE rolname IN ('labops_app', 'labops_migrator', 'labops_platform_admin');
            """
        )
        roles = {
            row[0]: {
                "super": bool(row[1]),
                "createdb": bool(row[2]),
                "createrole": bool(row[3]),
                "bypassrls": bool(row[4]),
                "public_create": bool(row[5]),
            }
            for row in cursor.fetchall()
        }
        assert roles["labops_app"] == {
            "super": False,
            "createdb": False,
            "createrole": False,
            "bypassrls": False,
            "public_create": False,
        }
        assert roles["labops_migrator"]["super"] is False
        assert roles["labops_migrator"]["public_create"] is True
        assert roles["labops_platform_admin"] == {
            "super": False,
            "createdb": False,
            "createrole": False,
            "bypassrls": False,
            "public_create": False,
        }

        with tenant_context("01937000-0001-7000-8000-000000000001"):
            cursor.execute("SELECT current_setting('app.current_tenant_id', true);")
            assert cursor.fetchone()[0] == "01937000-0001-7000-8000-000000000001"

        cursor.execute(
            "SELECT COALESCE(current_setting('app.current_tenant_id', true), '');"
        )
        assert cursor.fetchone()[0] == ""
