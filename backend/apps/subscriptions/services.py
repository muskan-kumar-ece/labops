"""Subscription plans, entitlements, locked quotas, Redis cache & Beat sweeps."""

from __future__ import annotations

import logging
import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, Literal, TypeGuard, cast

from django.conf import settings
from django.core.cache import cache
from django.db import connections, transaction
from django.utils import timezone

from apps.audit.services import AuditService
from apps.core.exceptions import (
    LabOpsAPIError,
    QuotaExceededError,
    ResourceNotFoundDomainError,
    ServiceUnavailableDomainError,
    SubscriptionExpiredError,
    ValidationDomainError,
)
from apps.core.quotas import (
    CommercialQuotaProvider,
    SubscriptionAccessState,
    get_entitlement_usage_counter,
    is_quota_fail_closed_active,
    register_commercial_quota_provider,
    resolve_entitlement_usage,
)
from apps.core.tenancy import active_tenant_id, tenant_context
from apps.documents.services import get_tenant_storage_usage_bytes
from apps.organizations.models import (
    Campus,
    Invitation,
    InvitationStatus,
    Membership,
    MembershipStatus,
    OrgUnitStatus,
    Tenant,
    TenantStatus,
)
from apps.outbox.models import OutboxEvent
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import assert_platform_permission
from apps.subscriptions.models import (
    ACTIVE_LIKE_SUBSCRIPTION_STATUSES,
    WRITE_RESTRICTED_SUBSCRIPTION_STATUSES,
    BillingInterval,
    EntitlementKey,
    EntitlementSource,
    RenewalStatus,
    Subscription,
    SubscriptionEntitlement,
    SubscriptionPlan,
    SubscriptionStatus,
)
from config.db_routers import (
    is_platform_admin_db_context,
    platform_admin_db_context,
)

logger = logging.getLogger("labops.subscriptions")

SUB_CACHE_TTL_SECONDS = 120
RENEWAL_MILESTONE_DAYS: tuple[int, ...] = (45, 15, 7)

# Fallback baseline for explicit bootstrap-only dev/CI environments when no
# commercial plan exists yet; explicit non-bootstrap plans must never fall back
# to injecting 25 for MAX_INNOVATION_PROJECTS (G4-Q7).
_DEV_FALLBACK_LIMITS: dict[str, int] = {
    EntitlementKey.MAX_CAMPUSES: 3,
    EntitlementKey.MAX_LABORATORIES: 25,
    EntitlementKey.MAX_ASSETS: 500,
    EntitlementKey.MAX_STAFF_USERS: 25,
    EntitlementKey.MAX_STUDENT_PROFILES: 200,
    EntitlementKey.MAX_RESEARCH_PROJECTS: 25,
    EntitlementKey.MAX_STUDENT_PROJECTS: 100,
    EntitlementKey.MAX_INNOVATION_PROJECTS: 25,
    EntitlementKey.MAX_COMPANIES: 50,
    EntitlementKey.MAX_STORAGE_BYTES: 5 * 1024 * 1024 * 1024,
}


def sub_state_cache_key(tenant_id: uuid.UUID | str) -> str:
    """Return strictly tenant-namespaced Redis key for subscription state."""
    return f"labops:v1:t:{tenant_id}:sub:state"


def invalidate_subscription_cache(tenant_id: uuid.UUID | str) -> None:
    """Delete cached tenant subscription access state safely (best-effort)."""
    try:
        cache.delete(sub_state_cache_key(tenant_id))
    except Exception:
        logger.warning("Failed invalidating subscription cache tenant=%s", tenant_id)


def _require_audit_reason(reason: str) -> str:
    clean = (reason or "").strip()
    if len(clean) < 3:
        raise ValidationDomainError(
            "An audit reason of at least 3 characters is required."
        )
    return clean


_MISSING_ENTITLEMENT_ATTR: Final[Any] = object()


def _is_valid_nonneg_int(value: Any) -> TypeGuard[int]:
    """Return True only when value is an integer >= 0 (excluding bool)."""
    return not isinstance(value, bool) and isinstance(value, int) and value >= 0


def validate_entitlement_record_fields(
    entitlement: Any, *, expected_key: str | None = None
) -> tuple[bool, int]:
    """Validate provenance, key match, boolean flag & integer cap fail-closed."""
    raw_key = getattr(entitlement, "entitlement_key", _MISSING_ENTITLEMENT_ATTR)
    display_key = (
        raw_key
        if isinstance(raw_key, str) and raw_key.strip()
        else (expected_key or "unknown")
    )
    if expected_key is not None and (
        not isinstance(raw_key, str) or raw_key != expected_key
    ):
        raise ValidationDomainError(
            f"Entitlement record key mismatch: expected '{expected_key}'."
        )
    raw_source = getattr(entitlement, "source", _MISSING_ENTITLEMENT_ATTR)
    if not isinstance(raw_source, str) or raw_source not in EntitlementSource.values:
        seen_source = None if raw_source is _MISSING_ENTITLEMENT_ATTR else raw_source
        raise ValidationDomainError(
            f"Entitlement '{display_key}' has invalid provenance '{seen_source}'."
        )
    raw_unlimited = getattr(entitlement, "is_unlimited", _MISSING_ENTITLEMENT_ATTR)
    if not isinstance(raw_unlimited, bool):
        raise ValidationDomainError(
            f"Entitlement '{display_key}' has invalid is_unlimited flag."
        )
    raw_limit = getattr(entitlement, "limit_value", _MISSING_ENTITLEMENT_ATTR)
    if not _is_valid_nonneg_int(raw_limit):
        raise ValidationDomainError(
            f"Entitlement '{display_key}' limit_value must be a non-negative integer."
        )
    if raw_source == EntitlementSource.PLAN_DEFAULT and raw_unlimited:
        raise ValidationDomainError(
            f"PLAN_DEFAULT entitlement '{display_key}' cannot be unlimited."
        )
    return raw_unlimited, int(raw_limit)


def validate_entitlement_record(
    ent: SubscriptionEntitlement, *, expected_key: str | None = None
) -> None:
    """Fail closed if a SubscriptionEntitlement violates value or provenance rules."""
    validate_entitlement_record_fields(ent, expected_key=expected_key)


def assert_subscription_has_valid_innovation_entitlement(
    *,
    subscription_id: uuid.UUID,
    tenant_id: uuid.UUID,
) -> SubscriptionEntitlement:
    """Ensure active-like subscriptions hold a valid max_innovation_projects row."""
    with platform_admin_db_context():
        ent = (
            SubscriptionEntitlement.objects.for_tenant(tenant_id)
            .select_for_update()
            .filter(
                subscription_id=subscription_id,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            )
            .first()
        )
    if ent is None:
        raise ValidationDomainError(
            "Subscription cannot be active without an explicit "
            "'max_innovation_projects' entitlement."
        )
    validate_entitlement_record(
        ent, expected_key=EntitlementKey.MAX_INNOVATION_PROJECTS
    )
    return cast(SubscriptionEntitlement, ent)


def _validate_limits_dict(raw_limits: dict[str, Any] | None) -> dict[str, int]:
    if raw_limits is None:
        return {}
    if not isinstance(raw_limits, dict):
        raise ValidationDomainError("Plan limits must be a JSON object.")
    validated: dict[str, int] = {}
    valid_keys = frozenset(EntitlementKey.values)
    for key, val in raw_limits.items():
        clean_key = str(key).strip()
        if clean_key not in valid_keys:
            raise ValidationDomainError(f"Unknown entitlement_key '{clean_key}'.")
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise ValidationDomainError(
                f"Entitlement '{clean_key}' limit must be a non-negative integer."
            )
        validated[clean_key] = val
    return validated


def compute_entitlement_usage(
    *, tenant_id: uuid.UUID, entitlement_key: str, now: datetime | None = None
) -> int:
    """Compute authoritative current resource count/bytes for an entitlement key."""
    ctx_mgr: Any = (
        nullcontext() if active_tenant_id() == tenant_id else tenant_context(tenant_id)
    )
    with ctx_mgr:
        ref_now = now or timezone.now()
        if entitlement_key == EntitlementKey.MAX_CAMPUSES:
            return int(
                Campus.objects.filter(
                    tenant_id=tenant_id, status=OrgUnitStatus.ACTIVE
                ).count()
            )
        if entitlement_key == EntitlementKey.MAX_STAFF_USERS:
            active_members = Membership.objects.filter(
                tenant_id=tenant_id,
                status__in=[MembershipStatus.ACTIVE, MembershipStatus.INVITED],
                counts_toward_seat_limit=True,
            ).count()
            active_invites = Invitation.objects.filter(
                tenant_id=tenant_id,
                status=InvitationStatus.PENDING,
                expires_at__gt=ref_now,
            ).count()
            return int(active_members + active_invites)
        if entitlement_key == EntitlementKey.MAX_STORAGE_BYTES:
            return get_tenant_storage_usage_bytes(tenant_id=tenant_id)
        registered_usage = resolve_entitlement_usage(
            tenant_id=tenant_id, entitlement_key=entitlement_key
        )
        if registered_usage is not None:
            return registered_usage
        return 0


def _acquire_quota_lock(*, tenant_id: uuid.UUID, entitlement_key: str) -> None:
    """Acquire PG transaction advisory lock avoiding UPDATE privileges on Tier-2."""
    conn = connections["default"]
    if conn.vendor != "postgresql":
        return
    if not conn.in_atomic_block:
        raise RuntimeError(
            "Quota enforcement with lock_for_update=True requires "
            "active transaction.atomic()."
        )
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0));",
            [f"quota:{tenant_id}:{entitlement_key}"],
        )


def _load_effective_subscription(*, tenant_id: uuid.UUID) -> Subscription | None:
    qs = Subscription.objects.for_tenant(tenant_id).select_related("plan")
    active = (
        qs.filter(status__in=ACTIVE_LIKE_SUBSCRIPTION_STATUSES)
        .order_by("-created_at")
        .first()
    )
    if active is not None:
        return cast(Subscription, active)
    return cast(Subscription | None, qs.order_by("-created_at").first())


def _compute_live_subscription_state(
    *, tenant_id: uuid.UUID, now: datetime | None = None
) -> tuple[SubscriptionAccessState | None, datetime | None]:
    ref_now = now or timezone.now()
    tenant_qs = (
        Tenant.objects.using("platform_admin")
        if is_platform_admin_db_context() and active_tenant_id() is None
        else Tenant.objects
    )
    tenant = tenant_qs.filter(id=tenant_id).first()
    if tenant is not None and tenant.status in {
        TenantStatus.SUSPENDED,
        TenantStatus.TERMINATED,
    }:
        return (
            SubscriptionAccessState(
                status=tenant.status, is_write_restricted=True, grace_period_days=0
            ),
            None,
        )

    sub = _load_effective_subscription(tenant_id=tenant_id)
    if sub is None:
        if tenant is not None and tenant.status in {
            TenantStatus.EXPIRED_RESTRICTED,
            TenantStatus.PENDING_ACTIVATION,
            TenantStatus.GRACE_PERIOD,
        }:
            return (
                SubscriptionAccessState(status=tenant.status, is_write_restricted=True),
                None,
            )
        return None, None

    effective_status = sub.status
    is_restricted = sub.status in WRITE_RESTRICTED_SUBSCRIPTION_STATUSES
    boundary: datetime | None = None
    if not is_restricted:
        if sub.expires_at <= ref_now:
            grace_end = sub.expires_at + timedelta(days=int(sub.grace_period_days))
            effective_status = (
                SubscriptionStatus.GRACE_PERIOD
                if ref_now < grace_end
                else SubscriptionStatus.EXPIRED_RESTRICTED
            )
            is_restricted = True
            if ref_now < grace_end:
                boundary = grace_end
        else:
            boundary = sub.expires_at
    elif sub.status == SubscriptionStatus.GRACE_PERIOD:
        grace_end = sub.expires_at + timedelta(days=int(sub.grace_period_days))
        if ref_now >= grace_end:
            effective_status = SubscriptionStatus.EXPIRED_RESTRICTED
        else:
            boundary = grace_end

    if (
        not is_restricted
        and tenant is not None
        and tenant.status
        in {
            TenantStatus.EXPIRED_RESTRICTED,
            TenantStatus.PENDING_ACTIVATION,
            TenantStatus.GRACE_PERIOD,
        }
    ):
        is_restricted = True
        effective_status = tenant.status

    grace_ends_at = sub.expires_at + timedelta(days=int(sub.grace_period_days))
    return (
        SubscriptionAccessState(
            status=effective_status,
            is_write_restricted=is_restricted,
            grace_period_days=int(sub.grace_period_days),
            expires_at=sub.expires_at.isoformat(),
            grace_ends_at=grace_ends_at.isoformat(),
        ),
        boundary,
    )


class DatabaseCommercialQuotaProvider(CommercialQuotaProvider):
    """Layer-1 quota & subscription state provider registered into apps.core."""

    def get_subscription_state(
        self, *, tenant_id: uuid.UUID
    ) -> SubscriptionAccessState | None:
        cache_key = sub_state_cache_key(tenant_id)
        now = timezone.now()
        try:
            cached = cache.get(cache_key)
            if isinstance(cached, dict) and "status" in cached:
                raw_boundary = cached.get("boundary_at")
                boundary_stale = False
                if isinstance(raw_boundary, str) and raw_boundary:
                    try:
                        if datetime.fromisoformat(raw_boundary) <= now:
                            boundary_stale = True
                    except ValueError:
                        boundary_stale = True
                elif not bool(cached.get("is_write_restricted")):
                    boundary_stale = True
                if not boundary_stale:
                    raw_exp = cached.get("expires_at")
                    raw_grace = cached.get("grace_ends_at")
                    return SubscriptionAccessState(
                        status=str(cached["status"]),
                        is_write_restricted=bool(cached["is_write_restricted"]),
                        grace_period_days=int(cached.get("grace_period_days", 15)),
                        expires_at=str(raw_exp) if raw_exp else None,
                        grace_ends_at=str(raw_grace) if raw_grace else None,
                    )
        except Exception:
            logger.warning("Subscription cache read failed tenant=%s", tenant_id)

        state, boundary = _compute_live_subscription_state(tenant_id=tenant_id, now=now)
        if state is None:
            return None

        ttl = SUB_CACHE_TTL_SECONDS
        if boundary is not None:
            secs = max(1, int((boundary - now).total_seconds()))
            ttl = min(SUB_CACHE_TTL_SECONDS, secs)

        try:
            cache.set(
                cache_key,
                {
                    "status": state.status,
                    "is_write_restricted": state.is_write_restricted,
                    "grace_period_days": state.grace_period_days,
                    "expires_at": state.expires_at,
                    "grace_ends_at": state.grace_ends_at,
                    "boundary_at": boundary.isoformat() if boundary else None,
                },
                timeout=ttl,
            )
        except Exception:
            logger.warning("Subscription cache write failed tenant=%s", tenant_id)
        return state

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
        if requested_delta < 0:
            return
        if requested_delta == 0 and not lock_for_update and not verify_within_limit:
            return
        if lock_for_update:
            _acquire_quota_lock(tenant_id=tenant_id, entitlement_key=entitlement_key)

        state, _ = _compute_live_subscription_state(tenant_id=tenant_id)
        if (
            not allow_write_restricted
            and state is not None
            and state.is_write_restricted
        ):
            raise SubscriptionExpiredError(
                "Institutional subscription is pending activation or expired; "
                "resource creation is restricted."
            )

        fail_closed = is_quota_fail_closed_active()
        if requested_delta == 0 and not verify_within_limit and not fail_closed:
            return

        builtin_usage_keys = {
            EntitlementKey.MAX_CAMPUSES,
            EntitlementKey.MAX_STAFF_USERS,
            EntitlementKey.MAX_STORAGE_BYTES,
        }
        if (
            fail_closed
            and entitlement_key not in builtin_usage_keys
            and get_entitlement_usage_counter(entitlement_key) is None
        ):
            raise ServiceUnavailableDomainError(
                f"Usage counter for entitlement '{entitlement_key}' is not registered."
            )

        sub = _load_effective_subscription(tenant_id=tenant_id)
        if sub is None:
            if fail_closed:
                raise SubscriptionExpiredError(
                    "Institutional commercial subscription is not provisioned; "
                    "operational resource creation is blocked."
                )
            # Bare fixture tenants without a provisioned Subscription pass unless
            # explicitly EXPIRED_RESTRICTED above.
            return

        entitlement = (
            SubscriptionEntitlement.objects.for_tenant(tenant_id)
            .filter(subscription_id=sub.id, entitlement_key=entitlement_key)
            .first()
        )
        if entitlement is None:
            if fail_closed:
                current_usage = compute_entitlement_usage(
                    tenant_id=tenant_id, entitlement_key=entitlement_key
                )
                raise QuotaExceededError(
                    f"Entitlement '{entitlement_key}' is not configured on your "
                    "institutional subscription.",
                    details={
                        "entitlement_key": entitlement_key,
                        "limit_value": 0,
                        "current_usage": current_usage,
                        "requested_delta": requested_delta,
                    },
                )
            return
        try:
            is_unlimited, raw_limit = validate_entitlement_record_fields(
                entitlement, expected_key=entitlement_key
            )
        except ValidationDomainError as exc:
            current_usage = compute_entitlement_usage(
                tenant_id=tenant_id, entitlement_key=entitlement_key
            )
            raise QuotaExceededError(
                f"Entitlement '{entitlement_key}' limit configuration is invalid.",
                details={
                    "entitlement_key": entitlement_key,
                    "limit_value": 0,
                    "current_usage": current_usage,
                    "requested_delta": requested_delta,
                },
            ) from exc

        if is_unlimited:
            return

        current_usage = compute_entitlement_usage(
            tenant_id=tenant_id, entitlement_key=entitlement_key
        )
        projected = current_usage + requested_delta
        over_limit = (
            projected > raw_limit
            if requested_delta > 0
            else (verify_within_limit and current_usage > raw_limit)
        )
        if over_limit:
            raise QuotaExceededError(
                f"Capacity limit reached for '{entitlement_key}' "
                f"({current_usage}/{raw_limit}). Contact your Platform "
                "Administrator to expand this entitlement.",
                details={
                    "entitlement_key": entitlement_key,
                    "limit_value": raw_limit,
                    "current_usage": current_usage,
                    "requested_delta": requested_delta,
                },
            )


def register_subscription_provider() -> None:
    """Bind DatabaseCommercialQuotaProvider cleanly onto apps.core.quotas."""
    register_commercial_quota_provider(DatabaseCommercialQuotaProvider())


def create_subscription_plan(
    *,
    actor_user_id: uuid.UUID,
    code: str,
    name: str,
    base_price_paise: int = 0,
    is_custom_pricing: bool = False,
    default_grace_period_days: int | None = None,
    default_limits: dict[str, int] | None = None,
    includes_all_modules: bool = True,
    is_active: bool = True,
    sort_order: int = 0,
    reason: str = "Create commercial subscription plan",
    ip_address: str | None = None,
    request_id: str = "",
) -> SubscriptionPlan:
    """Create a commercial subscription tier cleanly in platform_admin DB context."""
    clean_code = (code or "").strip().upper()
    clean_name = (name or "").strip()
    if not clean_code or len(clean_code) > 32:
        raise ValidationDomainError("Plan code must be 1-32 characters.")
    if not clean_name:
        raise ValidationDomainError("Plan name is required.")
    if not includes_all_modules:
        raise ValidationDomainError(
            "All LabOps plans must enable all 3 modules (LabOps, ResearchOps, "
            "IndustryOps)."
        )
    if base_price_paise < 0:
        raise ValidationDomainError("base_price_paise cannot be negative.")
    grace_days = (
        int(getattr(settings, "DEFAULT_GRACE_PERIOD_DAYS", 15))
        if default_grace_period_days is None
        else int(default_grace_period_days)
    )
    if grace_days < 0:
        raise ValidationDomainError("default_grace_period_days cannot be negative.")
    validated_limits = _validate_limits_dict(default_limits)
    clean_reason = _require_audit_reason(reason)

    with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
        assert_platform_permission(
            actor_user_id=actor_user_id,
            permission_code="platform.subscriptions.manage",
        )
        if SubscriptionPlan.objects.filter(code=clean_code).exists():
            raise LabOpsAPIError(
                f"Subscription plan code '{clean_code}' already exists.",
                code="DUPLICATE_RESOURCE",
                status_code=409,
            )
        plan = SubscriptionPlan.objects.create(
            code=clean_code,
            name=clean_name,
            billing_interval=BillingInterval.ANNUAL,
            base_price_paise=base_price_paise,
            is_custom_pricing=is_custom_pricing,
            default_grace_period_days=grace_days,
            default_limits=validated_limits,
            includes_all_modules=True,
            is_active=is_active,
            sort_order=sort_order,
        )
        AuditService.log_platform_event(
            actor_user_id=actor_user_id,
            action="plan.created",
            reason=clean_reason,
            metadata={"plan_id": str(plan.id), "code": plan.code},
            ip_address=ip_address,
            request_id=request_id or None,
        )
        return plan


def update_subscription_plan(
    *,
    actor_user_id: uuid.UUID,
    plan_id: uuid.UUID,
    name: str | None = None,
    base_price_paise: int | None = None,
    is_custom_pricing: bool | None = None,
    default_grace_period_days: int | None = None,
    default_limits: dict[str, int] | None = None,
    includes_all_modules: bool | None = None,
    is_active: bool | None = None,
    sort_order: int | None = None,
    reason: str,
    ip_address: str | None = None,
    request_id: str = "",
) -> SubscriptionPlan:
    """Update plan catalog attributes cleanly while guarding 3-module bundling."""
    if includes_all_modules is False:
        raise ValidationDomainError(
            "All LabOps plans must enable all 3 modules (LabOps, ResearchOps, "
            "IndustryOps)."
        )
    clean_reason = _require_audit_reason(reason)

    with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
        assert_platform_permission(
            actor_user_id=actor_user_id,
            permission_code="platform.subscriptions.manage",
        )
        plan = SubscriptionPlan.objects.select_for_update().filter(id=plan_id).first()
        if plan is None:
            raise ResourceNotFoundDomainError("Subscription plan was not found.")
        changes: dict[str, Any] = {}
        if name is not None:
            clean_name = name.strip()
            if not clean_name:
                raise ValidationDomainError("Plan name cannot be blank.")
            plan.name = clean_name
            changes["name"] = clean_name
        if base_price_paise is not None:
            if base_price_paise < 0:
                raise ValidationDomainError("base_price_paise cannot be negative.")
            plan.base_price_paise = base_price_paise
            changes["base_price_paise"] = base_price_paise
        if is_custom_pricing is not None:
            plan.is_custom_pricing = is_custom_pricing
            changes["is_custom_pricing"] = is_custom_pricing
        if default_grace_period_days is not None:
            if default_grace_period_days < 0:
                raise ValidationDomainError(
                    "default_grace_period_days cannot be negative."
                )
            plan.default_grace_period_days = default_grace_period_days
            changes["default_grace_period_days"] = default_grace_period_days
        if default_limits is not None:
            plan.default_limits = _validate_limits_dict(default_limits)
            changes["default_limits"] = plan.default_limits
        if is_active is not None:
            plan.is_active = is_active
            changes["is_active"] = is_active
        if sort_order is not None:
            plan.sort_order = sort_order
            changes["sort_order"] = sort_order
        plan.save()
        AuditService.log_platform_event(
            actor_user_id=actor_user_id,
            action="plan.updated",
            reason=clean_reason,
            metadata={"plan_id": str(plan.id), "changes": changes},
            ip_address=ip_address,
            request_id=request_id or None,
        )
        return plan


def _get_or_bootstrap_plan(
    *,
    plan_id: uuid.UUID | None,
    plan_code: str | None,
    allow_bootstrap: bool = True,
) -> SubscriptionPlan:
    """Resolve explicit plan or ensure a non-commercial default plan row exists."""
    if plan_id is not None:
        plan = SubscriptionPlan.objects.filter(id=plan_id).first()
        if plan is None:
            raise ResourceNotFoundDomainError("Requested subscription plan not found.")
        return plan
    code = (plan_code or "PILOT").strip().upper()
    if not allow_bootstrap:
        plan = SubscriptionPlan.objects.filter(code=code).first()
        if plan is None:
            raise ResourceNotFoundDomainError(
                f"Subscription plan '{code}' was not found."
            )
        return plan
    grace_days = int(getattr(settings, "DEFAULT_GRACE_PERIOD_DAYS", 15))
    plan, _ = SubscriptionPlan.objects.get_or_create(
        code=code,
        defaults={
            "name": f"Configurable {code.title()} Plan",
            "billing_interval": BillingInterval.ANNUAL,
            "base_price_paise": 0,
            "is_custom_pricing": code == "ENTERPRISE",
            "default_grace_period_days": grace_days,
            "default_limits": dict(_DEV_FALLBACK_LIMITS),
            "includes_all_modules": True,
            "is_active": True,
        },
    )
    return plan


def provision_subscription_for_tenant(
    *,
    tenant_id: uuid.UUID,
    initial_status: str = SubscriptionStatus.PILOT,
    plan_id: uuid.UUID | None = None,
    plan_code: str | None = None,
    allow_plan_bootstrap: bool | None = None,
    duration_days: int = 365,
    limits_override: dict[str, int] | None = None,
    custom_annual_price_paise: int | None = None,
    activated_by_user_id: uuid.UUID | None = None,
) -> tuple[Subscription, list[SubscriptionEntitlement]]:
    """Create initial Subscription & SubscriptionEntitlements during onboarding."""
    explicit_code = (plan_code or "").strip().upper() or None
    target_code = explicit_code or (
        "PILOT" if initial_status == SubscriptionStatus.PILOT else "STARTER"
    )
    bootstrap_ok = (
        (explicit_code is None)
        if allow_plan_bootstrap is None
        else allow_plan_bootstrap
    )
    resolved_status = (
        initial_status
        if initial_status in SubscriptionStatus.values
        else SubscriptionStatus.PENDING_ACTIVATION
    )
    uses_bootstrap_defaults = plan_id is None and bool(bootstrap_ok)
    validated_override = _validate_limits_dict(limits_override)
    now = timezone.now()
    expires = now + timedelta(days=max(1, int(duration_days)))

    with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
        plan = _get_or_bootstrap_plan(
            plan_id=plan_id,
            plan_code=target_code,
            allow_bootstrap=bootstrap_ok,
        )
        plan_limits = _validate_limits_dict(getattr(plan, "default_limits", None))

        resolved_entries: list[tuple[str, int, str]] = []
        for key in EntitlementKey.values:
            if key == EntitlementKey.MAX_INNOVATION_PROJECTS:
                if key in validated_override:
                    resolved_entries.append(
                        (
                            key,
                            int(validated_override[key]),
                            EntitlementSource.TENANT_OVERRIDE,
                        )
                    )
                elif key in plan_limits:
                    resolved_entries.append(
                        (
                            key,
                            int(plan_limits[key]),
                            EntitlementSource.PLAN_DEFAULT,
                        )
                    )
                elif uses_bootstrap_defaults:
                    resolved_entries.append(
                        (
                            key,
                            int(_DEV_FALLBACK_LIMITS[key]),
                            EntitlementSource.PLAN_DEFAULT,
                        )
                    )
                elif resolved_status in ACTIVE_LIKE_SUBSCRIPTION_STATUSES:
                    raise ValidationDomainError(
                        "Explicit commercial plan must define a valid "
                        "'max_innovation_projects' default limit or explicit "
                        "tenant override for active-like subscriptions."
                    )
                else:
                    # Non-active explicit subscription: omit missing innovation
                    # cap rather than fabricating the legacy fallback of 25.
                    continue
            else:
                if key in validated_override:
                    resolved_entries.append(
                        (
                            key,
                            int(validated_override[key]),
                            EntitlementSource.TENANT_OVERRIDE,
                        )
                    )
                elif key in plan_limits:
                    resolved_entries.append(
                        (
                            key,
                            int(plan_limits[key]),
                            EntitlementSource.PLAN_DEFAULT,
                        )
                    )
                else:
                    resolved_entries.append(
                        (
                            key,
                            int(_DEV_FALLBACK_LIMITS.get(key, 0)),
                            EntitlementSource.PLAN_DEFAULT,
                        )
                    )

        sub = Subscription.objects.create(
            tenant_id=tenant_id,
            plan=plan,
            status=resolved_status,
            starts_at=now,
            expires_at=expires,
            grace_period_days=int(plan.default_grace_period_days),
            renewal_status=RenewalStatus.UPCOMING,
            custom_annual_price_paise=custom_annual_price_paise,
            activated_by_user_id=activated_by_user_id,
        )

        entitlements: list[SubscriptionEntitlement] = []
        for key, limit_val, source in resolved_entries:
            ent = SubscriptionEntitlement.objects.create(
                tenant_id=tenant_id,
                subscription=sub,
                entitlement_key=key,
                limit_value=limit_val,
                is_unlimited=False,
                source=source,
            )
            entitlements.append(ent)

        transaction.on_commit(
            lambda: invalidate_subscription_cache(tenant_id),
            using="platform_admin",
        )
        return sub, entitlements


def update_tenant_subscription(
    *,
    actor_user_id: uuid.UUID,
    tenant_id: uuid.UUID,
    reason: str,
    plan_id: uuid.UUID | None = None,
    status: str | None = None,
    expires_at: datetime | None = None,
    grace_period_days: int | None = None,
    renewal_status: str | None = None,
    custom_annual_price_paise: int | None = None,
    entitlements_patch: list[dict[str, Any]] | None = None,
    sync_plan_limits: bool | None = None,
    ip_address: str | None = None,
    request_id: str = "",
) -> Subscription:
    """Update subscription tier, expiry, or add-on entitlement caps cleanly."""
    clean_reason = _require_audit_reason(reason)
    if status is not None and status not in SubscriptionStatus.values:
        raise ValidationDomainError(f"Unsupported subscription status '{status}'.")
    if renewal_status is not None and renewal_status not in RenewalStatus.values:
        raise ValidationDomainError(f"Unsupported renewal_status '{renewal_status}'.")
    if grace_period_days is not None and grace_period_days < 0:
        raise ValidationDomainError("grace_period_days cannot be negative.")
    if custom_annual_price_paise is not None and custom_annual_price_paise < 0:
        raise ValidationDomainError("custom_annual_price_paise cannot be negative.")

    normalized_patch: list[tuple[str, int, bool]] = []
    patched_keys: set[str] = set()
    if entitlements_patch:
        valid_keys = frozenset(EntitlementKey.values)
        for item in entitlements_patch:
            key = str(item.get("entitlement_key") or "").strip()
            if key not in valid_keys:
                raise ValidationDomainError(f"Unsupported entitlement_key '{key}'.")
            raw_limit = item.get("limit_value", 0)
            if isinstance(raw_limit, bool):
                raise ValidationDomainError(
                    "limit_value must be a non-negative integer."
                )
            limit_val = int(raw_limit)
            if limit_val < 0:
                raise ValidationDomainError("limit_value cannot be negative.")
            is_unlim = bool(item.get("is_unlimited", False))
            normalized_patch.append((key, limit_val, is_unlim))
            patched_keys.add(key)

    with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
        assert_platform_permission(
            actor_user_id=actor_user_id,
            permission_code="platform.subscriptions.manage",
        )
        tenant = Tenant.objects.select_for_update().filter(id=tenant_id).first()
        if tenant is None:
            raise ResourceNotFoundDomainError("Tenant was not found.")
        sub_qs = Subscription.objects.for_tenant(tenant_id).select_for_update()
        sub = (
            sub_qs.filter(status__in=ACTIVE_LIKE_SUBSCRIPTION_STATUSES)
            .order_by("-created_at")
            .first()
            or sub_qs.order_by("-created_at").first()
        )
        if sub is None:
            raise ResourceNotFoundDomainError("Tenant has no subscription record.")

        changes: dict[str, Any] = {}
        plan_changed = False
        if plan_id is not None:
            plan = SubscriptionPlan.objects.filter(id=plan_id).first()
            if plan is None:
                raise ResourceNotFoundDomainError("Subscription plan was not found.")
            plan_changed = plan.id != sub.plan_id
            sub.plan = plan
            changes["plan_code"] = plan.code
            if plan_changed and grace_period_days is None:
                sub.grace_period_days = int(plan.default_grace_period_days)
                changes["grace_period_days"] = sub.grace_period_days

        should_sync_limits = (
            bool(sync_plan_limits)
            if sync_plan_limits is not None
            else (plan_id is not None and plan_changed)
        )
        if should_sync_limits:
            plan_limits = _validate_limits_dict(getattr(sub.plan, "default_limits", {}))
            existing_by_key: dict[str, SubscriptionEntitlement] = {
                ent.entitlement_key: ent
                for ent in SubscriptionEntitlement.objects.for_tenant(tenant_id)
                .select_for_update()
                .filter(subscription_id=sub.id)
            }
            synced_limits: dict[str, int] = {}
            preserved_keys: list[str] = []
            for key, limit_val in plan_limits.items():
                existing_ent = existing_by_key.get(key)
                if existing_ent is None:
                    created_ent = SubscriptionEntitlement.objects.create(
                        tenant_id=tenant_id,
                        subscription=sub,
                        entitlement_key=key,
                        limit_value=limit_val,
                        is_unlimited=False,
                        source=EntitlementSource.PLAN_DEFAULT,
                    )
                    existing_by_key[key] = created_ent
                    synced_limits[key] = limit_val
                elif existing_ent.source == EntitlementSource.PLAN_DEFAULT:
                    existing_ent.limit_value = limit_val
                    existing_ent.is_unlimited = False
                    existing_ent.save(
                        update_fields=["limit_value", "is_unlimited", "updated_at"]
                    )
                    synced_limits[key] = limit_val
                else:
                    # Preserve TENANT_OVERRIDE and LEGACY_UNKNOWN across plan sync
                    preserved_keys.append(key)

            resulting_status = status if status is not None else sub.status
            innovation_ent = existing_by_key.get(EntitlementKey.MAX_INNOVATION_PROJECTS)
            if (
                plan_changed
                and EntitlementKey.MAX_INNOVATION_PROJECTS not in plan_limits
                and EntitlementKey.MAX_INNOVATION_PROJECTS not in patched_keys
                and resulting_status in ACTIVE_LIKE_SUBSCRIPTION_STATUSES
                and (
                    innovation_ent is None
                    or innovation_ent.source == EntitlementSource.PLAN_DEFAULT
                )
            ):
                raise ValidationDomainError(
                    "Target subscription plan must define 'max_innovation_projects' "
                    "unless the tenant holds an explicit override or patch."
                )

            if synced_limits:
                changes["synced_plan_limits"] = synced_limits
            if preserved_keys:
                changes["preserved_entitlements"] = sorted(preserved_keys)

        if status is not None and status != sub.status:
            changes["status"] = {"from": sub.status, "to": status}
            sub.status = status
            if status in {
                SubscriptionStatus.ACTIVE,
                SubscriptionStatus.PILOT,
            } and tenant.status in {
                TenantStatus.PENDING_ACTIVATION,
                TenantStatus.PILOT,
                TenantStatus.GRACE_PERIOD,
                TenantStatus.EXPIRED_RESTRICTED,
            }:
                tenant.status = (
                    TenantStatus.ACTIVE
                    if status == SubscriptionStatus.ACTIVE
                    else TenantStatus.PILOT
                )
                tenant.save(update_fields=["status", "updated_at"])
            elif status == SubscriptionStatus.GRACE_PERIOD and tenant.status not in {
                TenantStatus.SUSPENDED,
                TenantStatus.TERMINATED,
            }:
                tenant.status = TenantStatus.GRACE_PERIOD
                tenant.save(update_fields=["status", "updated_at"])
            elif (
                status == SubscriptionStatus.EXPIRED_RESTRICTED
                and tenant.status
                not in {TenantStatus.SUSPENDED, TenantStatus.TERMINATED}
            ):
                tenant.status = TenantStatus.EXPIRED_RESTRICTED
                tenant.save(update_fields=["status", "updated_at"])
        if expires_at is not None:
            if expires_at <= sub.starts_at:
                raise ValidationDomainError(
                    "expires_at must be strictly after starts_at."
                )
            sub.expires_at = expires_at
            changes["expires_at"] = expires_at.isoformat()
        if grace_period_days is not None:
            sub.grace_period_days = grace_period_days
            changes["grace_period_days"] = grace_period_days
        if renewal_status is not None:
            sub.renewal_status = renewal_status
            changes["renewal_status"] = renewal_status
        if custom_annual_price_paise is not None:
            sub.custom_annual_price_paise = custom_annual_price_paise
            changes["custom_annual_price_paise"] = custom_annual_price_paise
        sub.save()

        if normalized_patch:
            patched: dict[str, Any] = {}
            for key, limit_val, is_unlim in normalized_patch:
                ent = (
                    SubscriptionEntitlement.objects.for_tenant(tenant_id)
                    .select_for_update()
                    .filter(subscription_id=sub.id, entitlement_key=key)
                    .first()
                )
                if ent is None:
                    SubscriptionEntitlement.objects.create(
                        tenant_id=tenant_id,
                        subscription=sub,
                        entitlement_key=key,
                        limit_value=limit_val,
                        is_unlimited=is_unlim,
                        source=EntitlementSource.TENANT_OVERRIDE,
                    )
                else:
                    ent.limit_value = limit_val
                    ent.is_unlimited = is_unlim
                    ent.source = EntitlementSource.TENANT_OVERRIDE
                    ent.save(
                        update_fields=[
                            "limit_value",
                            "is_unlimited",
                            "source",
                            "updated_at",
                        ]
                    )
                patched[key] = {
                    "limit_value": limit_val,
                    "is_unlimited": is_unlim,
                    "source": EntitlementSource.TENANT_OVERRIDE,
                }
            changes["entitlements"] = patched

        if sub.status in ACTIVE_LIKE_SUBSCRIPTION_STATUSES:
            assert_subscription_has_valid_innovation_entitlement(
                subscription_id=sub.id,
                tenant_id=tenant_id,
            )

        AuditService.log_platform_event(
            actor_user_id=actor_user_id,
            target_tenant_id=tenant_id,
            action="tenant.subscription_updated",
            reason=clean_reason,
            metadata={"subscription_id": str(sub.id), "changes": changes},
            ip_address=ip_address,
            request_id=request_id or None,
        )
        transaction.on_commit(
            lambda: invalidate_subscription_cache(tenant_id),
            using="platform_admin",
        )
        return cast(Subscription, sub)


@dataclass(frozen=True, slots=True)
class SubscriptionOverview:
    """Complete tenant subscription, entitlements & usage payload."""

    subscription: Subscription
    entitlements: list[dict[str, Any]]
    is_write_restricted: bool


def get_tenant_subscription_overview(*, tenant_id: uuid.UUID) -> SubscriptionOverview:
    """Return active/latest subscription, all entitlements & live usage counts."""
    bound = active_tenant_id()
    if bound is None and not is_platform_admin_db_context():
        raise ValidationDomainError("Tenant context required.")
    sub = _load_effective_subscription(tenant_id=tenant_id)
    if sub is None:
        raise ResourceNotFoundDomainError("Subscription record was not found.")
    entitlements = list(
        SubscriptionEntitlement.objects.for_tenant(tenant_id)
        .filter(subscription_id=sub.id)
        .order_by("entitlement_key")
    )
    items: list[dict[str, Any]] = []
    if bound == tenant_id:
        for ent in entitlements:
            usage = compute_entitlement_usage(
                tenant_id=tenant_id, entitlement_key=ent.entitlement_key
            )
            remaining = (
                None if ent.is_unlimited else max(0, int(ent.limit_value) - usage)
            )
            items.append(
                {
                    "id": str(ent.id),
                    "entitlement_key": ent.entitlement_key,
                    "limit_value": int(ent.limit_value),
                    "is_unlimited": bool(ent.is_unlimited),
                    "current_usage": usage,
                    "remaining": remaining,
                }
            )
    else:
        with tenant_context(tenant_id):
            for ent in entitlements:
                usage = compute_entitlement_usage(
                    tenant_id=tenant_id, entitlement_key=ent.entitlement_key
                )
                remaining = (
                    None if ent.is_unlimited else max(0, int(ent.limit_value) - usage)
                )
                items.append(
                    {
                        "id": str(ent.id),
                        "entitlement_key": ent.entitlement_key,
                        "limit_value": int(ent.limit_value),
                        "is_unlimited": bool(ent.is_unlimited),
                        "current_usage": usage,
                        "remaining": remaining,
                    }
                )
    state = DatabaseCommercialQuotaProvider().get_subscription_state(
        tenant_id=tenant_id
    )
    return SubscriptionOverview(
        subscription=sub,
        entitlements=items,
        is_write_restricted=bool(state.is_write_restricted if state else False),
    )


def run_daily_subscription_sweep(*, now: datetime | None = None) -> dict[str, int]:
    """Execute idempotent renewal reminders (45/15/7d) & expiry state transitions."""
    ref_now = now or timezone.now()
    reminders_sent = 0
    entered_grace = 0
    entered_expired = 0

    with platform_admin_db_context():
        candidate_ids = list(
            Subscription.objects.filter(
                status__in=[
                    SubscriptionStatus.ACTIVE,
                    SubscriptionStatus.PILOT,
                    SubscriptionStatus.GRACE_PERIOD,
                ]
            ).values_list("id", flat=True)
        )

    for sub_id in candidate_ids:
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            sub = (
                Subscription.objects.select_for_update()
                .filter(id=sub_id)
                .select_related("plan")
                .first()
            )
            if sub is None:
                continue

            if (
                sub.status in {SubscriptionStatus.ACTIVE, SubscriptionStatus.PILOT}
                and sub.expires_at > ref_now
            ):
                remaining_days = (sub.expires_at - ref_now).total_seconds() / 86400.0
                matching_windows = [
                    w for w in RENEWAL_MILESTONE_DAYS if remaining_days <= float(w)
                ]
                if matching_windows:
                    window_days = min(matching_windows)
                    ikey = (
                        f"sub-renewal:{sub.id}:"
                        f"{sub.expires_at.date().isoformat()}:{window_days}d"
                    )
                    if (
                        not OutboxEvent.objects.using("platform_admin")
                        .filter(
                            tenant_id=sub.tenant_id,
                            event_type="billing.subscription.renewal_due",
                            idempotency_key=ikey,
                        )
                        .exists()
                    ):
                        OutboxService.publish(
                            event_type="billing.subscription.renewal_due",
                            aggregate_type="subscription",
                            aggregate_id=sub.id,
                            tenant_id=sub.tenant_id,
                            data={
                                "subscription_id": str(sub.id),
                                "plan_code": sub.plan.code,
                                "days_remaining": max(0, int(remaining_days)),
                                "milestone_days": window_days,
                                "expires_at": sub.expires_at.isoformat(),
                            },
                            idempotency_key=ikey,
                        )
                        reminders_sent += 1

            elif (
                sub.status in {SubscriptionStatus.ACTIVE, SubscriptionStatus.PILOT}
                and sub.expires_at <= ref_now
            ):
                grace_end = sub.expires_at + timedelta(days=int(sub.grace_period_days))
                if ref_now < grace_end and sub.grace_period_days > 0:
                    sub.status = SubscriptionStatus.GRACE_PERIOD
                    sub.save(update_fields=["status", "updated_at"])
                    Tenant.objects.filter(id=sub.tenant_id).exclude(
                        status__in=[TenantStatus.SUSPENDED, TenantStatus.TERMINATED]
                    ).update(
                        status=TenantStatus.GRACE_PERIOD,
                        updated_at=ref_now,
                    )
                    OutboxService.publish(
                        event_type="billing.subscription.grace_entered",
                        aggregate_type="subscription",
                        aggregate_id=sub.id,
                        tenant_id=sub.tenant_id,
                        data={
                            "subscription_id": str(sub.id),
                            "grace_period_days": int(sub.grace_period_days),
                            "grace_ends_at": grace_end.isoformat(),
                        },
                        idempotency_key=(
                            f"sub-grace:{sub.id}:{sub.expires_at.date().isoformat()}"
                        ),
                    )
                    entered_grace += 1
                else:
                    sub.status = SubscriptionStatus.EXPIRED_RESTRICTED
                    sub.save(update_fields=["status", "updated_at"])
                    Tenant.objects.filter(id=sub.tenant_id).exclude(
                        status__in=[TenantStatus.SUSPENDED, TenantStatus.TERMINATED]
                    ).update(
                        status=TenantStatus.EXPIRED_RESTRICTED,
                        updated_at=ref_now,
                    )
                    OutboxService.publish(
                        event_type="billing.subscription.expired",
                        aggregate_type="subscription",
                        aggregate_id=sub.id,
                        tenant_id=sub.tenant_id,
                        data={
                            "subscription_id": str(sub.id),
                            "expired_at": sub.expires_at.isoformat(),
                        },
                        idempotency_key=(
                            f"sub-expired:{sub.id}:{sub.expires_at.date().isoformat()}"
                        ),
                    )
                    entered_expired += 1
                tid = sub.tenant_id
                transaction.on_commit(
                    lambda t=tid: invalidate_subscription_cache(t),  # type: ignore[misc]
                    using="platform_admin",
                )

            elif sub.status == SubscriptionStatus.GRACE_PERIOD:
                grace_end = sub.expires_at + timedelta(days=int(sub.grace_period_days))
                if ref_now >= grace_end:
                    sub.status = SubscriptionStatus.EXPIRED_RESTRICTED
                    sub.save(update_fields=["status", "updated_at"])
                    Tenant.objects.filter(id=sub.tenant_id).exclude(
                        status__in=[TenantStatus.SUSPENDED, TenantStatus.TERMINATED]
                    ).update(
                        status=TenantStatus.EXPIRED_RESTRICTED,
                        updated_at=ref_now,
                    )
                    OutboxService.publish(
                        event_type="billing.subscription.expired",
                        aggregate_type="subscription",
                        aggregate_id=sub.id,
                        tenant_id=sub.tenant_id,
                        data={
                            "subscription_id": str(sub.id),
                            "grace_ended_at": grace_end.isoformat(),
                        },
                        idempotency_key=(
                            f"sub-expired:{sub.id}:{sub.expires_at.date().isoformat()}"
                        ),
                    )
                    entered_expired += 1
                    tid = sub.tenant_id
                    transaction.on_commit(
                        lambda t=tid: invalidate_subscription_cache(t),  # type: ignore[misc]
                        using="platform_admin",
                    )

    return {
        "reminders_sent": reminders_sent,
        "entered_grace": entered_grace,
        "entered_expired": entered_expired,
    }


@dataclass(frozen=True, slots=True)
class InnovationProvisionItem:
    """Per-subscription evaluation or remediation outcome (PII-free)."""

    subscription_id: uuid.UUID
    tenant_id: uuid.UUID
    plan_code: str
    subscription_status: str
    action: str
    source: str | None
    limit_value: int | None
    is_unlimited: bool | None
    detail: str


@dataclass(frozen=True, slots=True)
class InnovationProvisionSummary:
    """Aggregate G4-Q7 dry-run, provision, or verification summary."""

    mode: str
    actor_user_id: uuid.UUID
    inspected_count: int
    provisioned_count: int
    would_provision_count: int
    already_valid_count: int
    legacy_unknown_count: int
    excluded_non_active_count: int
    unresolved_count: int
    invalid_count: int
    items: tuple[InnovationProvisionItem, ...]

    @property
    def is_verified(self) -> bool:
        return self.unresolved_count == 0 and self.invalid_count == 0


def validate_innovation_provisioning_actor(
    *, actor_user_id: uuid.UUID | str
) -> uuid.UUID:
    """Validate that remediation actor is an active, authorized platform admin."""
    if isinstance(actor_user_id, uuid.UUID):
        actor_uid = actor_user_id
    else:
        raw = str(actor_user_id or "").strip()
        if not raw:
            raise ValidationDomainError("--actor-user-id is required.")
        try:
            actor_uid = uuid.UUID(raw)
        except ValueError as exc:
            raise ValidationDomainError(
                f"Invalid --actor-user-id UUID '{raw}'."
            ) from exc

    assert_platform_permission(
        actor_user_id=actor_uid,
        permission_code="platform.subscriptions.manage",
    )
    return actor_uid


def _resolve_missing_innovation_default(
    *, plan: SubscriptionPlan | None, default_limit: int | None
) -> tuple[int | None, str | None, str | None, str | None]:
    """Resolve missing max_innovation_projects without guessing commercial caps.

    Returns ``(limit_value, source, failure_action, failure_detail)``.
    """
    raw_limits = getattr(plan, "default_limits", None)
    if not isinstance(raw_limits, dict):
        return (
            None,
            None,
            "INVALID_PLAN_DEFAULT",
            "Plan default_limits is not a valid JSON object.",
        )

    if EntitlementKey.MAX_INNOVATION_PROJECTS in raw_limits:
        raw_val = raw_limits[EntitlementKey.MAX_INNOVATION_PROJECTS]
        if not _is_valid_nonneg_int(raw_val):
            return (
                None,
                None,
                "INVALID_PLAN_DEFAULT",
                "Plan default_limits['max_innovation_projects'] must be a "
                "non-negative integer.",
            )
        return int(raw_val), EntitlementSource.PLAN_DEFAULT, None, None

    if default_limit is not None:
        # Operator explicitly supplied a CLI fallback value; record it as
        # TENANT_OVERRIDE because it did not originate from plan.default_limits.
        return int(default_limit), EntitlementSource.TENANT_OVERRIDE, None, None

    return (
        None,
        None,
        "UNRESOLVED_MISSING_DEFAULT",
        "Missing plan default_limits['max_innovation_projects'] and no "
        "--default-limit was supplied.",
    )


def _invalidate_caches_for_tenants(tenant_ids: tuple[uuid.UUID, ...]) -> None:
    """Invalidate subscription state Redis cache entries after transaction commit."""
    for tenant_id in tenant_ids:
        invalidate_subscription_cache(tenant_id)


def run_innovation_entitlement_remediation(
    *,
    actor_user_id: uuid.UUID | str,
    mode: Literal["dry-run", "provision", "verify-only"],
    reason: str = "",
    default_limit: int | None = None,
    ip_address: str | None = None,
    request_id: str = "",
) -> InnovationProvisionSummary:
    """Inspect, verify, or atomically provision active-like innovation caps."""
    if mode not in {"dry-run", "provision", "verify-only"}:
        raise ValidationDomainError(f"Unsupported remediation mode '{mode}'.")
    if default_limit is not None and not _is_valid_nonneg_int(default_limit):
        raise ValidationDomainError("--default-limit must be a non-negative integer.")
    clean_reason = _require_audit_reason(reason) if mode == "provision" else ""
    actor_uid = validate_innovation_provisioning_actor(actor_user_id=actor_user_id)

    ctx_cm: Any = (
        transaction.atomic(using="platform_admin")
        if mode == "provision"
        else nullcontext()
    )
    with platform_admin_db_context(), ctx_cm:
        excluded_non_active_count = int(
            Subscription.objects.exclude(
                status__in=ACTIVE_LIKE_SUBSCRIPTION_STATUSES
            ).count()
        )
        # Lock subscriptions deterministically before reading entitlements to
        # preserve lock order (Subscription -> SubscriptionEntitlement) and avoid
        # phantom races during concurrent invocations.
        sub_qs = Subscription.objects.filter(
            status__in=ACTIVE_LIKE_SUBSCRIPTION_STATUSES
        ).order_by("tenant_id", "id")
        if mode == "provision":
            sub_qs = sub_qs.select_for_update()
        subs = list(sub_qs)

        plan_ids = {sub.plan_id for sub in subs}
        plans_by_id: dict[uuid.UUID, SubscriptionPlan] = {
            plan.id: plan for plan in SubscriptionPlan.objects.filter(id__in=plan_ids)
        }
        sub_ids = [sub.id for sub in subs]
        ent_qs = SubscriptionEntitlement.objects.filter(
            subscription_id__in=sub_ids,
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
        )
        if mode == "provision" and sub_ids:
            ent_qs = ent_qs.select_for_update()
        ent_by_sub_id: dict[uuid.UUID, SubscriptionEntitlement] = {
            ent.subscription_id: ent for ent in ent_qs
        }

        items: list[InnovationProvisionItem] = []
        provisioned_tenant_ids: list[uuid.UUID] = []
        provisioned_count = 0
        would_provision_count = 0
        already_valid_count = 0
        legacy_unknown_count = 0
        unresolved_count = 0
        invalid_count = 0

        for sub in subs:
            plan = plans_by_id.get(sub.plan_id)
            plan_code = str(getattr(plan, "code", "UNKNOWN"))
            existing = ent_by_sub_id.get(sub.id)

            if existing is not None:
                try:
                    validate_entitlement_record(existing)
                except ValidationDomainError as exc:
                    invalid_count += 1
                    items.append(
                        InnovationProvisionItem(
                            subscription_id=sub.id,
                            tenant_id=sub.tenant_id,
                            plan_code=plan_code,
                            subscription_status=sub.status,
                            action="INVALID_EXISTING",
                            source=existing.source,
                            limit_value=existing.limit_value,
                            is_unlimited=bool(existing.is_unlimited),
                            detail=str(exc),
                        )
                    )
                    continue

                already_valid_count += 1
                if existing.source == EntitlementSource.LEGACY_UNKNOWN:
                    legacy_unknown_count += 1
                    action = "PRESERVED_LEGACY_UNKNOWN"
                    detail = (
                        "Existing historical LEGACY_UNKNOWN entitlement preserved "
                        "without reclassification."
                    )
                elif existing.source == EntitlementSource.TENANT_OVERRIDE:
                    action = "PRESERVED_OVERRIDE"
                    detail = "Existing TENANT_OVERRIDE entitlement preserved."
                else:
                    action = "PRESERVED_PLAN_DEFAULT"
                    detail = "Existing PLAN_DEFAULT entitlement preserved."

                items.append(
                    InnovationProvisionItem(
                        subscription_id=sub.id,
                        tenant_id=sub.tenant_id,
                        plan_code=plan_code,
                        subscription_status=sub.status,
                        action=action,
                        source=existing.source,
                        limit_value=int(existing.limit_value),
                        is_unlimited=bool(existing.is_unlimited),
                        detail=detail,
                    )
                )
                continue

            resolved_val, resolved_src, fail_action, fail_detail = (
                _resolve_missing_innovation_default(
                    plan=plan,
                    default_limit=default_limit,
                )
            )
            if resolved_val is None or resolved_src is None:
                if fail_action == "INVALID_PLAN_DEFAULT":
                    invalid_count += 1
                else:
                    unresolved_count += 1
                items.append(
                    InnovationProvisionItem(
                        subscription_id=sub.id,
                        tenant_id=sub.tenant_id,
                        plan_code=plan_code,
                        subscription_status=sub.status,
                        action=fail_action or "UNRESOLVED_MISSING_DEFAULT",
                        source=None,
                        limit_value=None,
                        is_unlimited=None,
                        detail=fail_detail or "Missing default entitlement value.",
                    )
                )
                continue

            if mode == "dry-run":
                would_provision_count += 1
                items.append(
                    InnovationProvisionItem(
                        subscription_id=sub.id,
                        tenant_id=sub.tenant_id,
                        plan_code=plan_code,
                        subscription_status=sub.status,
                        action="WOULD_PROVISION",
                        source=resolved_src,
                        limit_value=resolved_val,
                        is_unlimited=False,
                        detail=(
                            f"Would provision {EntitlementKey.MAX_INNOVATION_PROJECTS}"
                            f"={resolved_val} ({resolved_src})."
                        ),
                    )
                )
                continue

            if mode == "verify-only":
                unresolved_count += 1
                items.append(
                    InnovationProvisionItem(
                        subscription_id=sub.id,
                        tenant_id=sub.tenant_id,
                        plan_code=plan_code,
                        subscription_status=sub.status,
                        action="UNRESOLVED_MISSING_DEFAULT",
                        source=None,
                        limit_value=None,
                        is_unlimited=None,
                        detail=(
                            "Missing max_innovation_projects entitlement on "
                            "active-like subscription."
                        ),
                    )
                )
                continue

            SubscriptionEntitlement.objects.create(
                tenant_id=sub.tenant_id,
                subscription=sub,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                limit_value=resolved_val,
                is_unlimited=False,
                source=resolved_src,
            )
            AuditService.log_platform_event(
                actor_user_id=actor_uid,
                target_tenant_id=sub.tenant_id,
                action="subscription.innovation_entitlement_provisioned",
                reason=clean_reason,
                metadata={
                    "subscription_id": str(sub.id),
                    "plan_code": plan_code,
                    "entitlement_key": EntitlementKey.MAX_INNOVATION_PROJECTS,
                    "limit_value": resolved_val,
                    "source": resolved_src,
                },
                ip_address=ip_address,
                request_id=request_id or None,
            )
            provisioned_count += 1
            provisioned_tenant_ids.append(sub.tenant_id)
            items.append(
                InnovationProvisionItem(
                    subscription_id=sub.id,
                    tenant_id=sub.tenant_id,
                    plan_code=plan_code,
                    subscription_status=sub.status,
                    action="PROVISIONED",
                    source=resolved_src,
                    limit_value=resolved_val,
                    is_unlimited=False,
                    detail=(
                        f"Provisioned {EntitlementKey.MAX_INNOVATION_PROJECTS}"
                        f"={resolved_val} ({resolved_src})."
                    ),
                )
            )

        if mode == "provision" and (unresolved_count > 0 or invalid_count > 0):
            raise ValidationDomainError(
                "Aborted innovation entitlement provisioning and rolled back "
                f"transaction: unresolved={unresolved_count}, invalid={invalid_count}."
            )

        if mode == "provision" and provisioned_tenant_ids:
            unique_tids = tuple(dict.fromkeys(provisioned_tenant_ids))
            transaction.on_commit(
                lambda tids=unique_tids: _invalidate_caches_for_tenants(tids),  # type: ignore[misc]
                using="platform_admin",
            )

    return InnovationProvisionSummary(
        mode=mode,
        actor_user_id=actor_uid,
        inspected_count=len(subs),
        provisioned_count=provisioned_count,
        would_provision_count=would_provision_count,
        already_valid_count=already_valid_count,
        legacy_unknown_count=legacy_unknown_count,
        excluded_non_active_count=excluded_non_active_count,
        unresolved_count=unresolved_count,
        invalid_count=invalid_count,
        items=tuple(items),
    )
