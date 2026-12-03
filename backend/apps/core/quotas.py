"""Layer-0 quota & subscription state provider protocol (keeps DAG acyclic).

`apps.subscriptions` (Layer 1) sits above `apps.organizations`, `apps.permissions`,
and `apps.documents` (Layer 0) in `.importlinter`. Layer-0 services call into
this registry without importing `apps.subscriptions`, and `SubscriptionsConfig.ready()`
registers the PostgreSQL-locked implementation at Django startup.

Similarly, Layer-2 operational modules (`apps.labops`, `apps.researchops`,
`apps.industryops`) sit above `apps.subscriptions` (Layer 1) and register their
tenant-scoped usage-counter callbacks here at startup (`M4.1` quota registry) so
`apps.subscriptions` computes live counts (such as `max_laboratories` and
non-retired `max_assets` per `GOV-003`) without violating `.importlinter`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Protocol

from apps.core.exceptions import ServiceUnavailableDomainError
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid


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


class EntitlementUsageCounter(Protocol):
    """Port implemented by Layer-2 modules returning current tenant resource count."""

    def __call__(self, *, tenant_id: uuid.UUID) -> int:
        """Compute non-negative usage inside matching active tenant_context()."""
        ...


_active_provider: CommercialQuotaProvider | None = None
_usage_counters: dict[str, EntitlementUsageCounter] = {}
_QUOTA_FAIL_CLOSED: ContextVar[bool] = ContextVar(
    "labops_quota_fail_closed", default=False
)


@contextmanager
def quota_fail_closed_scope(enabled: bool = True) -> Iterator[None]:
    """Temporarily enforce fail-closed quota resolution across Layer-0/1 calls."""
    token = _QUOTA_FAIL_CLOSED.set(bool(enabled))
    try:
        yield
    finally:
        _QUOTA_FAIL_CLOSED.reset(token)


def is_quota_fail_closed_active() -> bool:
    """Return True when active call chain requires fail-closed quota guarantees."""
    return bool(_QUOTA_FAIL_CLOSED.get())


def _normalize_entitlement_key(entitlement_key: str) -> str:
    clean_key = (entitlement_key or "").strip()
    if not clean_key:
        raise ValueError("Entitlement key cannot be blank.")
    return clean_key


def register_commercial_quota_provider(
    provider: CommercialQuotaProvider | None,
) -> None:
    """Register or reset the active Layer-1 commercial quota/state provider."""
    global _active_provider
    _active_provider = provider


def get_commercial_quota_provider() -> CommercialQuotaProvider | None:
    """Return currently registered provider if available."""
    return _active_provider


def register_entitlement_usage_counter(
    entitlement_key: str,
    counter: EntitlementUsageCounter | None,
) -> None:
    """Register or remove a Layer-2 quota usage counter cleanly at startup."""
    clean_key = _normalize_entitlement_key(entitlement_key)
    if counter is None:
        _usage_counters.pop(clean_key, None)
        return
    if not callable(counter):
        raise TypeError(f"Usage counter for '{clean_key}' must be callable or None.")
    _usage_counters[clean_key] = counter


def unregister_entitlement_usage_counter(entitlement_key: str) -> None:
    """Unregister an entitlement usage counter if present."""
    _usage_counters.pop(_normalize_entitlement_key(entitlement_key), None)


def clear_entitlement_usage_counters() -> None:
    """Clear all registered Layer-2 entitlement usage counters (primarily for tests)."""
    _usage_counters.clear()


def snapshot_entitlement_usage_counters() -> dict[str, EntitlementUsageCounter]:
    """Return a shallow copy of registered usage counters for isolated restoration."""
    return dict(_usage_counters)


def restore_entitlement_usage_counters(
    snapshot: Mapping[str, EntitlementUsageCounter],
) -> None:
    """Restore registered usage counters from an earlier snapshot."""
    _usage_counters.clear()
    _usage_counters.update(snapshot)


@contextmanager
def entitlement_usage_counters_scope(*, clear: bool = False) -> Iterator[None]:
    """Isolate temporary usage-counter mutations and restore baseline on exit."""
    snapshot = snapshot_entitlement_usage_counters()
    if clear:
        clear_entitlement_usage_counters()
    try:
        yield
    finally:
        restore_entitlement_usage_counters(snapshot)


def get_entitlement_usage_counter(
    entitlement_key: str,
) -> EntitlementUsageCounter | None:
    """Return the registered usage counter for `entitlement_key`, if any."""
    clean_key = _normalize_entitlement_key(entitlement_key)
    return _usage_counters.get(clean_key)


def list_registered_entitlement_usage_keys() -> tuple[str, ...]:
    """Return sorted entitlement keys currently backed by Layer-0 usage counters."""
    return tuple(sorted(_usage_counters.keys()))


def resolve_entitlement_usage(
    *, tenant_id: uuid.UUID, entitlement_key: str
) -> int | None:
    """Invoke registered counter inside matching active tenant_context(), or None."""
    clean_key = _normalize_entitlement_key(entitlement_key)
    counter = _usage_counters.get(clean_key)
    if counter is None:
        return None
    validated_tenant = coerce_uuid(tenant_id)
    bound = active_tenant_id()
    if bound is None or bound != validated_tenant:
        raise TenantContextMissingError(
            f"Entitlement usage resolution for '{clean_key}' requires matching "
            "active tenant_context()."
        )
    usage = int(counter(tenant_id=validated_tenant))
    if usage < 0:
        raise ValueError(
            f"Usage counter for '{clean_key}' returned negative count {usage}."
        )
    return usage


def assert_entitlement_quota(
    *,
    tenant_id: uuid.UUID,
    entitlement_key: str,
    requested_delta: int = 1,
    lock_for_update: bool = True,
    verify_within_limit: bool = False,
    allow_write_restricted: bool = False,
    fail_closed: bool = False,
) -> None:
    """Check tenant entitlement cap when provider is active (zero-import-cycle)."""
    effective_fail_closed = fail_closed or is_quota_fail_closed_active()
    if _active_provider is None:
        if effective_fail_closed:
            raise ServiceUnavailableDomainError(
                "Commercial quota provider is not initialized; failing closed."
            )
        return
    with quota_fail_closed_scope(effective_fail_closed):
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
