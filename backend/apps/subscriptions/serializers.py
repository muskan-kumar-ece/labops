"""DRF serializers for SubscriptionPlan, Subscription & SubscriptionEntitlement."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.subscriptions.models import (
    EntitlementKey,
    RenewalStatus,
    Subscription,
    SubscriptionEntitlement,
    SubscriptionPlan,
    SubscriptionStatus,
)


class SubscriptionPlanSerializer(serializers.ModelSerializer[SubscriptionPlan]):
    """Read-only commercial subscription plan representation."""

    class Meta:
        model = SubscriptionPlan
        fields = [
            "id",
            "code",
            "name",
            "billing_interval",
            "base_price_paise",
            "is_custom_pricing",
            "default_grace_period_days",
            "default_limits",
            "includes_all_modules",
            "is_active",
            "sort_order",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class SubscriptionPlanCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create a commercial subscription tier (enforces 3-module all-in-one)."""

    code = serializers.CharField(max_length=32)
    name = serializers.CharField(max_length=100)
    base_price_paise = serializers.IntegerField(min_value=0, default=0)
    is_custom_pricing = serializers.BooleanField(default=False)
    default_grace_period_days = serializers.IntegerField(
        min_value=0, required=False, allow_null=True, default=None
    )
    default_limits = serializers.DictField(
        child=serializers.IntegerField(min_value=0),
        required=False,
        default=dict,
    )
    includes_all_modules = serializers.BooleanField(default=True)
    is_active = serializers.BooleanField(default=True)
    sort_order = serializers.IntegerField(default=0)
    reason = serializers.CharField(min_length=3, max_length=500)


class SubscriptionPlanUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Update subscription tier metadata or default limits with mandatory reason."""

    name = serializers.CharField(max_length=100, required=False)
    base_price_paise = serializers.IntegerField(min_value=0, required=False)
    is_custom_pricing = serializers.BooleanField(required=False)
    default_grace_period_days = serializers.IntegerField(min_value=0, required=False)
    default_limits = serializers.DictField(
        child=serializers.IntegerField(min_value=0), required=False
    )
    includes_all_modules = serializers.BooleanField(required=False)
    is_active = serializers.BooleanField(required=False)
    sort_order = serializers.IntegerField(required=False)
    reason = serializers.CharField(min_length=3, max_length=500)


class SubscriptionEntitlementUsageSerializer(serializers.Serializer[dict[str, Any]]):
    """Entitlement cap + real-time usage breakdown."""

    id = serializers.UUIDField()
    entitlement_key = serializers.ChoiceField(choices=EntitlementKey.choices)
    limit_value = serializers.IntegerField()
    is_unlimited = serializers.BooleanField()
    current_usage = serializers.IntegerField()
    remaining = serializers.IntegerField(allow_null=True)


class SubscriptionSerializer(serializers.ModelSerializer[Subscription]):
    """Institutional subscription detail including plan summary."""

    plan_code = serializers.CharField(source="plan.code", read_only=True)
    plan_name = serializers.CharField(source="plan.name", read_only=True)
    includes_all_modules = serializers.BooleanField(
        source="plan.includes_all_modules", read_only=True
    )
    base_price_paise = serializers.IntegerField(
        source="plan.base_price_paise", read_only=True
    )

    class Meta:
        model = Subscription
        fields = [
            "id",
            "tenant_id",
            "plan_id",
            "plan_code",
            "plan_name",
            "includes_all_modules",
            "base_price_paise",
            "status",
            "starts_at",
            "expires_at",
            "grace_period_days",
            "renewal_status",
            "custom_annual_price_paise",
            "activated_by_user_id",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class SubscriptionEntitlementPatchItemSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Single add-on quota update payload (GOV-003)."""

    entitlement_key = serializers.ChoiceField(choices=EntitlementKey.choices)
    limit_value = serializers.IntegerField(min_value=0)
    is_unlimited = serializers.BooleanField(default=False)


class PlatformTenantSubscriptionUpdateSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Control-plane subscription/quota override payload."""

    plan_id = serializers.UUIDField(required=False, allow_null=True)
    status = serializers.ChoiceField(choices=SubscriptionStatus.choices, required=False)
    expires_at = serializers.DateTimeField(required=False)
    grace_period_days = serializers.IntegerField(min_value=0, required=False)
    renewal_status = serializers.ChoiceField(
        choices=RenewalStatus.choices, required=False
    )
    custom_annual_price_paise = serializers.IntegerField(
        min_value=0, required=False, allow_null=True
    )
    entitlements = SubscriptionEntitlementPatchItemSerializer(many=True, required=False)
    reason = serializers.CharField(min_length=3, max_length=500)


class TenantSubscriptionOverviewSerializer(serializers.Serializer[dict[str, Any]]):
    """Envelope returned by GET /api/v1/billing/subscription/ & /platform/..."""

    subscription = SubscriptionSerializer()
    entitlements = SubscriptionEntitlementUsageSerializer(many=True)
    is_write_restricted = serializers.BooleanField()
    all_modules_enabled = serializers.BooleanField()


_ = SubscriptionEntitlement
