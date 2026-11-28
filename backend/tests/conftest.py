"""Pytest fixtures and test helpers for LabOps Phase 0."""

from __future__ import annotations

import pytest
from rest_framework.test import APIClient


@pytest.fixture
def api_client() -> APIClient:
    """Provide isolated DRF API client."""
    return APIClient()
