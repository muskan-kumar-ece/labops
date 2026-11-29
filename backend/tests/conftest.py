"""Pytest fixtures and fail-closed PostgreSQL test database safety hooks."""

from __future__ import annotations

import pytest
from rest_framework.test import APIClient

from tests.db_safety import assert_disposable_postgres_test_environment


def pytest_collection_finish(session: pytest.Session) -> None:
    """Block django_db_setup unless target is a local disposable `test_` DB."""
    if bool(getattr(session.config.option, "collectonly", False)):
        return
    has_postgres_rls = any(
        item.get_closest_marker("postgres_rls") is not None for item in session.items
    )
    if has_postgres_rls:
        assert_disposable_postgres_test_environment(check_live_db_name=False)


@pytest.fixture
def api_client() -> APIClient:
    """Provide isolated DRF API client."""
    return APIClient()
