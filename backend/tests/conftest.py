"""Pytest fixtures and fail-closed PostgreSQL test database safety hooks."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from rest_framework.test import APIClient

from apps.core.quotas import (
    get_commercial_quota_provider,
    register_commercial_quota_provider,
    restore_entitlement_usage_counters,
    snapshot_entitlement_usage_counters,
)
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


@pytest.fixture(autouse=True)
def _isolate_quota_registries() -> Iterator[None]:
    """Restore startup Layer-0/1 quota provider & counters after every pytest test.

    Prevents tests that clear or swap global quota registries (e.g., M4.1 tests
    calling `clear_entitlement_usage_counters()`) from polluting subsequent tests
    in the same sequential pytest process.
    """
    prev_provider = get_commercial_quota_provider()
    prev_counters = snapshot_entitlement_usage_counters()
    try:
        yield
    finally:
        register_commercial_quota_provider(prev_provider)
        restore_entitlement_usage_counters(prev_counters)


@pytest.fixture
def api_client() -> APIClient:
    """Provide isolated DRF API client."""
    return APIClient()
