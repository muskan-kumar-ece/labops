"""Regression tests for CRITICAL-01/02/03 test DB alias isolation & safety guards."""

from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from django.conf import settings
from django.test import override_settings
from django.test.utils import get_unique_databases_and_mirrors
from pytest_django.fixtures import _get_databases_for_test

from config.settings._env import build_databases_config, configure_shared_test_databases
from tests import test_postgres_rls
from tests.conftest import pytest_collection_finish
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)

pytestmark = pytest.mark.unit


def _make_ci_databases(
    *,
    host: str = "localhost",
    port: str = "5432",
    name: str = "labops_ci",
    app_user: str = "labops_app",
    app_pw: str = "local_dev_app_change_me",
    admin_user: str = "labops_platform_admin",
    admin_pw: str = "local_dev_admin_change_me",
) -> dict[str, dict[str, Any]]:
    return {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": name,
            "USER": app_user,
            "PASSWORD": app_pw,
            "HOST": host,
            "PORT": port,
            "OPTIONS": {"sslmode": "disable"},
        },
        "platform_admin": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": name,
            "USER": admin_user,
            "PASSWORD": admin_pw,
            "HOST": host,
            "PORT": port,
            "OPTIONS": {"sslmode": "disable"},
        },
    }


def test_both_database_aliases_resolve_identical_test_db_and_single_creation() -> None:
    """CRITICAL-01: default & platform_admin resolve to one test DB signature."""
    dbs = _make_ci_databases()
    resolved = configure_shared_test_databases(dbs)  # type: ignore[arg-type]

    assert resolved == "test_labops_ci"
    assert dbs["default"]["TEST"]["NAME"] == "test_labops_ci"
    assert dbs["platform_admin"]["TEST"]["NAME"] == "test_labops_ci"
    assert dbs["platform_admin"]["TEST"]["MIRROR"] is None
    assert dbs["default"]["HOST"] == dbs["platform_admin"]["HOST"]
    assert dbs["default"]["PORT"] == dbs["platform_admin"]["PORT"]

    # Active test settings module must also keep both TEST.NAME values identical
    assert (
        settings.DATABASES["default"]["TEST"]["NAME"]
        == settings.DATABASES["platform_admin"]["TEST"]["NAME"]
    )
    assert settings.DATABASES["default"]["TEST"]["NAME"].startswith("test_")
    assert (
        settings.DATABASES["default"]["HOST"]
        == settings.DATABASES["platform_admin"]["HOST"]
    )

    # Confirm Django test setup deduplicates both aliases into a SINGLE test DB
    # creation entry (no second independent test database creation attempt).
    unique_dbs, mirrors = get_unique_databases_and_mirrors(
        ["default", "platform_admin"]
    )
    assert len(unique_dbs) == 1
    assert mirrors == {}
    _base_name, alias_list = next(iter(unique_dbs.values()))
    assert alias_list == ["default", "platform_admin"]


def test_both_database_aliases_retain_separate_credentials_and_mirror_behavior(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CRITICAL-01: credentials stay distinct even when test mirror sets NAME."""
    monkeypatch.setenv("DATABASE_HOST", "localhost")
    monkeypatch.setenv("DATABASE_NAME", "labops_ci")
    monkeypatch.setenv("DATABASE_APP_USER", "labops_app")
    monkeypatch.setenv("DATABASE_APP_PASSWORD", "app-secret-pw")
    monkeypatch.setenv("DATABASE_ADMIN_USER", "labops_platform_admin")
    monkeypatch.setenv("DATABASE_ADMIN_PASSWORD", "admin-secret-pw")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL_UNPOOLED", raising=False)
    monkeypatch.delenv("LABOPS_MIGRATION_JOB", raising=False)

    dbs, _ = build_databases_config()
    configure_shared_test_databases(dbs)

    assert dbs["default"]["USER"] == "labops_app"
    assert dbs["default"]["PASSWORD"] == "app-secret-pw"
    assert dbs["platform_admin"]["USER"] == "labops_platform_admin"
    assert dbs["platform_admin"]["PASSWORD"] == "admin-secret-pw"
    assert dbs["default"]["USER"] != dbs["platform_admin"]["USER"]
    assert dbs["default"]["PASSWORD"] != dbs["platform_admin"]["PASSWORD"]

    # Simulate Django's set_as_test_mirror keeping USER/PASSWORD untouched
    from django.db import connections

    mock_admin_conn = copy.deepcopy(dbs["platform_admin"])
    mock_admin_conn["NAME"] = "test_labops_ci"
    assert mock_admin_conn["USER"] == "labops_platform_admin"
    assert mock_admin_conn["PASSWORD"] == "admin-secret-pw"
    assert (
        connections["default"].settings_dict["USER"]
        != connections["platform_admin"].settings_dict["USER"]
    )


@pytest.mark.parametrize(
    ("bad_host", "expected_reason"),
    [
        (
            "ep-old-pond-biygnbue-pooler.c-5.ap-southeast-1.aws.neon.tech",
            "Managed cloud/Neon host",
        ),
        (
            "labops.c9akciq32.us-east-1.rds.amazonaws.com",
            "Managed cloud/Neon host",
        ),
        ("db.project.supabase.co", "Managed cloud/Neon host"),
        ("dpg-abc123.oregon-postgres.render.com", "Managed cloud/Neon host"),
        ("staging-pg.internal", "Staging/production host"),
        ("prod-pg.internal", "Staging/production host"),
        ("db.example.com", "Unapproved host"),
    ],
)
def test_safety_guard_rejects_neon_staging_prod_and_cloud_hosts_fail_closed(
    bad_host: str,
    expected_reason: str,
) -> None:
    """CRITICAL-02: Neon, staging, prod and remote hosts must fail closed."""
    blocked_dbs = _make_ci_databases(host=bad_host, name="test_labops_ci")
    configure_shared_test_databases(blocked_dbs)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match=expected_reason):
        assert_disposable_postgres_test_environment(
            blocked_dbs,  # type: ignore[arg-type]
            env={},
            check_live_db_name=False,
        )


def test_safety_guard_rejects_neon_and_cloud_hosts_fail_closed() -> None:
    """CRITICAL-02: Neon and remote managed hosts must fail closed before writes."""
    neon_dbs = _make_ci_databases(
        host="ep-old-pond-biygnbue-pooler.c-5.ap-southeast-1.aws.neon.tech",
        name="neondb",
    )
    configure_shared_test_databases(neon_dbs)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="Neon"):
        assert_disposable_postgres_test_environment(
            neon_dbs,  # type: ignore[arg-type]
            env={},
            check_live_db_name=False,
        )

    local_dbs = _make_ci_databases(host="localhost", name="test_labops_ci")
    configure_shared_test_databases(local_dbs)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="env:DATABASE_URL"):
        assert_disposable_postgres_test_environment(
            local_dbs,  # type: ignore[arg-type]
            env={
                "DATABASE_URL": "postgresql://labops_app:pw@ep-demo.us-east-1.aws.neon.tech/neondb"
            },
            check_live_db_name=False,
        )


def test_safety_guard_rejects_non_test_database_name_fail_closed() -> None:
    """CRITICAL-02: databases missing the `test_` prefix must fail closed."""
    dbs = _make_ci_databases(host="localhost", name="labops_ci")
    dbs["default"]["TEST"] = {"NAME": "labops_ci"}
    dbs["platform_admin"]["TEST"] = {"NAME": "labops_ci"}

    with pytest.raises(RuntimeError, match="must start with 'test_'"):
        assert_disposable_postgres_test_environment(
            dbs,  # type: ignore[arg-type]
            env={},
            check_live_db_name=False,
        )

    # Configured TEST.NAME starts with test_, but live NAME points to labops_ci
    configure_shared_test_databases(dbs)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="must resolve to a 'test_' disposable DB"):
        assert_disposable_postgres_test_environment(
            dbs,  # type: ignore[arg-type]
            env={},
            check_live_db_name=True,
        )


def test_safety_guard_rejects_missing_host_and_mismatched_aliases() -> None:
    """CRITICAL-02: missing/empty host and mismatched alias DBs must fail closed."""
    no_host_dbs = _make_ci_databases(host="", name="test_labops_ci")
    configure_shared_test_databases(no_host_dbs)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="Missing database host"):
        assert_disposable_postgres_test_environment(
            no_host_dbs,  # type: ignore[arg-type]
            env={},
            check_live_db_name=True,
        )

    mismatch_dbs = _make_ci_databases(host="localhost", name="test_labops_ci")
    configure_shared_test_databases(mismatch_dbs)  # type: ignore[arg-type]
    mismatch_dbs["platform_admin"]["NAME"] = "labops_ci"  # type: ignore[index]
    with pytest.raises(RuntimeError, match="must resolve to a 'test_' disposable DB"):
        assert_disposable_postgres_test_environment(
            mismatch_dbs,  # type: ignore[arg-type]
            env={},
            check_live_db_name=True,
        )


@pytest.mark.parametrize(
    "approved_host",
    ["localhost", "127.0.0.1", "::1", "postgres"],
)
def test_safety_guard_accepts_approved_disposable_local_test_db(
    approved_host: str,
) -> None:
    """CRITICAL-02: approved CI/local hosts (incl. postgres) with test_ DB pass."""
    pre_setup_dbs = _make_ci_databases(host=approved_host, name="labops_ci")
    assert configure_shared_test_databases(pre_setup_dbs) == "test_labops_ci"  # type: ignore[arg-type]
    assert (
        assert_disposable_postgres_test_environment(
            pre_setup_dbs,  # type: ignore[arg-type]
            env={},
            check_live_db_name=False,
        )
        == "test_labops_ci"
    )

    dbs = _make_ci_databases(host=approved_host, name="test_labops_ci")
    resolved = configure_shared_test_databases(dbs)  # type: ignore[arg-type]
    assert resolved == "test_labops_ci"

    accepted = assert_disposable_postgres_test_environment(
        dbs,  # type: ignore[arg-type]
        env={},
        check_live_db_name=True,
    )
    assert accepted == "test_labops_ci"

    def _mock_conn(role_name: str, db_name: str) -> MagicMock:
        cur = MagicMock()
        cur.fetchone.return_value = (db_name, role_name)
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        return conn

    app_role, admin_role = assert_live_connections_are_disposable_test_db(
        {
            "default": _mock_conn("labops_app", "test_labops_ci"),
            "platform_admin": _mock_conn("labops_platform_admin", "test_labops_ci"),
        },
        expected_test_db_name="test_labops_ci",
    )
    assert (app_role, admin_role) == ("labops_app", "labops_platform_admin")


def test_postgres_integration_marker_coverage_and_pre_setup_hook() -> None:
    """Verify every PG RLS test declares default+platform_admin & pre-DB guard."""
    # Verify Function #1 sets django_db(databases=("default", "platform_admin"))
    func1_markers = {
        m.name: m
        for m in getattr(
            test_postgres_rls.test_postgres_btree_gist_extension_and_non_bypassrls_role,
            "pytestmark",
            [],
        )
    }
    assert "django_db" in func1_markers
    assert tuple(func1_markers["django_db"].kwargs["databases"]) == (
        "default",
        "platform_admin",
    )

    # Verify Class #2 declares TransactionTestCase.databases + @pytest.mark.django_db
    rls_cls = test_postgres_rls.TestPostgresRLSIntegration
    assert tuple(rls_cls.databases) == ("default", "platform_admin")
    cls_item = SimpleNamespace(
        cls=rls_cls,
        fixturenames=(),
        get_closest_marker=lambda _name: None,
    )
    databases, _ = _get_databases_for_test(cls_item)  # type: ignore[arg-type]
    assert tuple(databases) == ("default", "platform_admin")

    # Verify pytest_collection_finish enforces guard before django_db_setup
    bad_session = SimpleNamespace(
        config=SimpleNamespace(option=SimpleNamespace(collectonly=False)),
        items=[
            SimpleNamespace(
                get_closest_marker=lambda name: (
                    object() if name == "postgres_rls" else None
                )
            )
        ],
    )
    neon_dbs = _make_ci_databases(
        host="ep-bad-pooler.us-east-1.aws.neon.tech", name="neondb"
    )
    configure_shared_test_databases(neon_dbs)  # type: ignore[arg-type]
    with (
        override_settings(DATABASES=neon_dbs),
        pytest.raises(RuntimeError, match="Neon"),
    ):
        pytest_collection_finish(bad_session)  # type: ignore[arg-type]
