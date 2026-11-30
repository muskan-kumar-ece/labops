"""Layer-0 quota & subscription state provider protocol (keeps DAG acyclic).

`apps.subscriptions` (Layer 1) sits above `apps.organizations`, `apps.permissions`,
and `apps.documents` (Layer 0) in `.importlinter`. Layer-0 services call into
this registry without importing `apps.subscriptions`, and `SubscriptionsConfig.ready()`
registers the PostgreSQL-locked implementation at Django startup.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class SubscriptionAccessState:
    """Minimal subscription state snapshot consumed by guards and banners."""

    status: str
    is_write_restricted: bool
    grace_period_days: int = 15
    expires_at: str | None = None
    grace_ends_at: str | None = None


class CommercialQuotaProvider(Protocol):
    """Port implemented by apps.subscriptions for Layer-0/1 enforcement."""

    def check_and_reserve_quota(
        self,
        *,
        tenant_id: uuid.UUID,
        entitlement_key: str,
        requested_delta: int = 1,
        lock_for_update: bool = True,
        verify_within_limit: bool = False,
        allow_write_restricted: bool = False,
    ) -> None:
        """Verify tenant capacity under row lock or raise QuotaExceededError (403)."""
        ...

    def get_subscription_state(
        self, *, tenant_id: uuid.UUID
    ) -> SubscriptionAccessState | None:
        """Return effective tenant subscription status for request guards."""
        ...


_active_provider: CommercialQuotaProvider | None = None


def register_commercial_quota_provider(
    provider: CommercialQuotaProvider | None,
) -> None:
    """Register or reset the active Layer-1 commercial quota/state provider."""
    global _active_provider
    _active_provider = provider


def get_commercial_quota_provider() -> CommercialQuotaProvider | None:
    """Return currently registered provider if available."""
    return _active_provider


def assert_entitlement_quota(
    *,
    tenant_id: uuid.UUID,
    entitlement_key: str,
    requested_delta: int = 1,
    lock_for_update: bool = True,
    verify_within_limit: bool = False,
    allow_write_restricted: bool = False,
) -> None:
    """Check tenant entitlement cap when provider is active (zero-import-cycle)."""
    if _active_provider is None:
        return
    _active_provider.check_and_reserve_quota(
        tenant_id=tenant_id,
        entitlement_key=entitlement_key,
        requested_delta=requested_delta,
        lock_for_update=lock_for_update,
        verify_within_limit=verify_within_limit,
        allow_write_restricted=allow_write_restricted,
    )


def resolve_subscription_state(
    *, tenant_id: uuid.UUID
) -> SubscriptionAccessState | None:
    """Fetch subscription restriction status cleanly across layer boundaries."""
    if _active_provider is None:
        return None
    return _active_provider.get_subscription_state(tenant_id=tenant_id)
