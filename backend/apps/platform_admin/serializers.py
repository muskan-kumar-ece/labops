"""DRF serializers for the Isolated Platform Control Plane (/api/v1/platform/)."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.audit.models import PlatformAuditLog
from apps.organizations.models import InstitutionType, Tenant, TenantStatus


class PlatformTenantSerializer(serializers.ModelSerializer[Tenant]):
    """Institutional tenant metadata record."""

    class Meta:
        model = Tenant
        fields = [
            "id",
            "name",
            "slug",
            "institution_type",
            "legal_name",
            "registration_identifier",
            "gstin",
            "billing_email",
            "address",
            "state_code",
            "timezone",
            "status",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class PlatformTenantCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Onboard new institution + default Main Campus + 15 roles + owner invitation."""

    name = serializers.CharField(max_length=200)
    slug = serializers.CharField(max_length=100)
    institution_type = serializers.ChoiceField(choices=InstitutionType.choices)
    legal_name = serializers.CharField(max_length=255)
    billing_email = serializers.EmailField()
    owner_email = serializers.EmailField()
    owner_full_name = serializers.CharField(max_length=150)
    reason = serializers.CharField(min_length=3, max_length=500)
    registration_identifier = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=100
    )
    gstin = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=None, max_length=15
    )
    address = serializers.CharField(required=False, allow_blank=True, default="")
    state_code = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=10
    )
    timezone = serializers.CharField(
        required=False, allow_blank=True, default="Asia/Kolkata", max_length=64
    )
    status = serializers.ChoiceField(
        choices=[
            (TenantStatus.PENDING_ACTIVATION, "Pending Activation"),
            (TenantStatus.PILOT, "Pilot"),
            (TenantStatus.ACTIVE, "Active"),
        ],
        default=TenantStatus.PILOT,
        required=False,
    )
    default_campus_name = serializers.CharField(
        required=False, allow_blank=True, default="Main Campus", max_length=160
    )
    default_campus_code = serializers.CharField(
        required=False, allow_blank=True, default="MAIN", max_length=32
    )
    plan_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    plan_code = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=32
    )


class PlatformTenantUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Update tenant lifecycle status or core metadata with mandatory audit reason."""

    status = serializers.ChoiceField(choices=TenantStatus.choices, required=False)
    name = serializers.CharField(required=False, max_length=200)
    billing_email = serializers.EmailField(required=False)
    timezone = serializers.CharField(required=False, max_length=64)
    reason = serializers.CharField(min_length=3, max_length=500)


class PlatformMFAResetRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Mandatory reason for platform-audited user MFA reset."""

    reason = serializers.CharField(min_length=3, max_length=500)
    target_tenant_id = serializers.UUIDField(required=False, allow_null=True)


class PlatformAuditLogSerializer(serializers.ModelSerializer[PlatformAuditLog]):
    """Append-only platform control-plane audit entry."""

    class Meta:
        model = PlatformAuditLog
        fields = [
            "id",
            "actor_user_id",
            "target_tenant_id",
            "action",
            "reason",
            "metadata",
            "ip_address",
            "request_id",
            "created_at",
        ]
        read_only_fields = fields


class PlatformTenantDefaultCampusSerializer(serializers.Serializer[dict[str, Any]]):
    """Auto-created Main Campus summary in tenant onboarding response."""

    id = serializers.UUIDField()
    name = serializers.CharField()
    code = serializers.CharField()


class PlatformTenantOwnerInvitationSerializer(serializers.Serializer[dict[str, Any]]):
    """Owner invitation metadata in tenant onboarding response."""

    id = serializers.UUIDField()
    email = serializers.EmailField()
    expires_at = serializers.DateTimeField()
    accept_path = serializers.CharField(required=False)


class PlatformTenantOnboardResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """Response payload for POST /api/v1/platform/tenants/."""

    tenant = PlatformTenantSerializer()
    default_campus = PlatformTenantDefaultCampusSerializer()
    seeded_roles_count = serializers.IntegerField()
    owner_invitation = PlatformTenantOwnerInvitationSerializer()


class PlatformTenantMetricsSerializer(serializers.Serializer[dict[str, Any]]):
    """Tenant usage count summary on control-plane tenant detail."""

    campus_count = serializers.IntegerField()
    member_count = serializers.IntegerField()


class PlatformTenantMemberSummarySerializer(serializers.Serializer[dict[str, Any]]):
    """Minimal tenant member summary for control-plane MFA/account support."""

    membership_id = serializers.UUIDField()
    user_id = serializers.UUIDField()
    email = serializers.EmailField()
    full_name = serializers.CharField()
    mfa_enabled = serializers.BooleanField()
    status = serializers.CharField()


class PlatformTenantDetailResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """Response payload for GET /api/v1/platform/tenants/{tenant_id}/."""

    tenant = PlatformTenantSerializer()
    metrics = PlatformTenantMetricsSerializer()
    members = PlatformTenantMemberSummarySerializer(many=True)
