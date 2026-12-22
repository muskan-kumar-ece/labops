"""DRF serializers for Phase-2 Auth & Organization Management endpoints."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.audit.models import AuditLog
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionRelationship,
    InstitutionRelationshipStatus,
    InstitutionRelationshipType,
    Invitation,
    MembershipStatus,
    OrgUnitStatus,
    ScopeLevel,
)
from apps.permissions.models import Permission, PermissionOverrideEffect


class LoginRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Email/password authentication request."""

    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, min_length=1, max_length=256)
    tenant_id = serializers.UUIDField(required=False, allow_null=True)


class MFAEnrollRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Start TOTP enrollment using active session or 5-minute challenge JWT."""

    challenge_token = serializers.CharField(required=False, allow_blank=True)


class MFAVerifyRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Complete MFA enrollment or challenge using 6-digit TOTP or recovery code."""

    challenge_token = serializers.CharField(required=False, allow_blank=True)
    code = serializers.CharField(required=False, allow_blank=True, max_length=16)
    recovery_code = serializers.CharField(
        required=False, allow_blank=True, max_length=32
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if not (
            attrs.get("code", "").strip() or attrs.get("recovery_code", "").strip()
        ):
            raise serializers.ValidationError(
                "Provide either a 6-digit authenticator code or a recovery backup code."
            )
        return attrs


class SwitchTenantRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Workspace switch target tenant UUID."""

    tenant_id = serializers.UUIDField()


class AuthMeUpdateRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Self-profile update serializer (full_name & phone allowlist only)."""

    full_name = serializers.CharField(required=False, min_length=1, max_length=150)
    phone = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=24
    )


class InvitationVerifyRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Verify invitation token validity prior to acceptance form submission."""

    token = serializers.CharField(min_length=20, max_length=256)


class InvitationAcceptRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Accept invitation and create/bind institutional user + membership."""

    token = serializers.CharField(min_length=20, max_length=256)
    full_name = serializers.CharField(required=False, allow_blank=True, max_length=150)
    password = serializers.CharField(
        required=False, allow_blank=True, write_only=True, max_length=256
    )
    phone = serializers.CharField(required=False, allow_blank=True, max_length=24)


class PasswordResetRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Request single-use password reset link."""

    email = serializers.EmailField()


class PasswordResetConfirmRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Consume single-use password reset token and apply new password."""

    token = serializers.CharField(min_length=20, max_length=256)
    new_password = serializers.CharField(write_only=True, min_length=10, max_length=256)


class TenantProfileSerializer(serializers.Serializer[dict[str, Any]]):
    """Safe institutional profile representation."""

    id = serializers.UUIDField(read_only=True)
    name = serializers.CharField(max_length=200)
    slug = serializers.CharField(read_only=True)
    institution_type = serializers.CharField(read_only=True)
    legal_name = serializers.CharField(max_length=255)
    registration_identifier = serializers.CharField(
        required=False, allow_blank=True, max_length=100
    )
    gstin = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=15
    )
    billing_email = serializers.EmailField()
    address = serializers.CharField(required=False, allow_blank=True)
    state_code = serializers.CharField(required=False, allow_blank=True, max_length=10)
    timezone = serializers.CharField(required=False, max_length=64)
    status = serializers.CharField(read_only=True)


class CampusSerializer(serializers.ModelSerializer[Campus]):
    """Institutional campus read representation."""

    class Meta:
        model = Campus
        fields = [
            "id",
            "tenant_id",
            "name",
            "code",
            "address",
            "is_default",
            "status",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class CampusWriteSerializer(serializers.Serializer[dict[str, Any]]):
    """Create or update campus payload."""

    name = serializers.CharField(required=False, max_length=160)
    code = serializers.CharField(required=False, max_length=32)
    address = serializers.CharField(required=False, allow_blank=True)
    is_default = serializers.BooleanField(required=False)
    status = serializers.ChoiceField(choices=OrgUnitStatus.choices, required=False)


class DepartmentSerializer(serializers.ModelSerializer[Department]):
    """Campus-bound department read representation."""

    class Meta:
        model = Department
        fields = [
            "id",
            "tenant_id",
            "campus_id",
            "name",
            "code",
            "head_membership_id",
            "status",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class DepartmentCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create campus-bound department payload."""

    campus_id = serializers.UUIDField()
    name = serializers.CharField(max_length=160)
    code = serializers.CharField(max_length=32)
    head_membership_id = serializers.UUIDField(required=False, allow_null=True)


class DepartmentUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Partial update department payload."""

    name = serializers.CharField(required=False, max_length=160)
    code = serializers.CharField(required=False, max_length=32)
    head_membership_id = serializers.UUIDField(required=False, allow_null=True)
    status = serializers.ChoiceField(choices=OrgUnitStatus.choices, required=False)


class InvitationSerializer(serializers.ModelSerializer[Invitation]):
    """Tenant staff invitation summary (never exposes token_hash)."""

    class Meta:
        model = Invitation
        fields = [
            "id",
            "tenant_id",
            "email",
            "full_name",
            "intended_role_ids",
            "primary_campus_id",
            "primary_department_id",
            "invited_by_membership_id",
            "status",
            "expires_at",
            "accepted_at",
            "created_at",
        ]
        read_only_fields = fields


class InvitationCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Issue new institutional staff invitation."""

    email = serializers.EmailField()
    full_name = serializers.CharField(required=False, allow_blank=True, max_length=150)
    intended_role_ids = serializers.ListField(
        child=serializers.UUIDField(),
        min_length=1,
    )
    primary_campus_id = serializers.UUIDField(required=False, allow_null=True)
    primary_department_id = serializers.UUIDField(required=False, allow_null=True)


class PermissionCatalogSerializer(serializers.ModelSerializer[Permission]):
    """Assignable tenant permission item."""

    class Meta:
        model = Permission
        fields = [
            "id",
            "code",
            "module_namespace",
            "resource",
            "action",
            "description",
        ]
        read_only_fields = fields


class RoleDetailSerializer(serializers.Serializer[dict[str, Any]]):
    """Role representation with bound permission codes."""

    id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    name = serializers.CharField(read_only=True)
    slug = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)
    default_scope = serializers.CharField(read_only=True)
    is_system_role = serializers.BooleanField(read_only=True)
    is_portal_role = serializers.BooleanField(read_only=True)
    is_active = serializers.BooleanField(read_only=True)
    permission_codes = serializers.ListField(
        child=serializers.CharField(), read_only=True
    )
    member_count = serializers.IntegerField(read_only=True)


class RoleCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create custom role request."""

    name = serializers.CharField(max_length=80)
    slug = serializers.CharField(max_length=80)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    default_scope = serializers.ChoiceField(
        choices=ScopeLevel.choices, default=ScopeLevel.DEPARTMENT
    )
    permission_codes = serializers.ListField(
        child=serializers.CharField(), allow_empty=True, default=list
    )


class RoleUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Update role details and permissions."""

    name = serializers.CharField(required=False, max_length=80)
    description = serializers.CharField(required=False, allow_blank=True)
    default_scope = serializers.ChoiceField(choices=ScopeLevel.choices, required=False)
    is_active = serializers.BooleanField(required=False)
    permission_codes = serializers.ListField(
        child=serializers.CharField(), required=False
    )


class MembershipSummarySerializer(serializers.Serializer[dict[str, Any]]):
    """Tenant member directory item."""

    id = serializers.UUIDField(read_only=True)
    user_id = serializers.UUIDField(read_only=True)
    email = serializers.EmailField(read_only=True)
    full_name = serializers.CharField(read_only=True)
    mfa_enabled = serializers.BooleanField(read_only=True)
    status = serializers.CharField(read_only=True)
    scope_level = serializers.CharField(read_only=True)
    primary_campus_id = serializers.UUIDField(allow_null=True, read_only=True)
    primary_department_id = serializers.UUIDField(allow_null=True, read_only=True)
    scoped_campus_ids = serializers.ListField(
        child=serializers.CharField(), read_only=True
    )
    scoped_department_ids = serializers.ListField(
        child=serializers.CharField(), read_only=True
    )
    permission_version = serializers.IntegerField(read_only=True)
    joined_at = serializers.DateTimeField(allow_null=True, read_only=True)
    roles = serializers.ListField(child=serializers.DictField(), read_only=True)
    overrides = serializers.ListField(child=serializers.DictField(), read_only=True)


class MembershipUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Update membership status, institutional scope, and role assignments."""

    status = serializers.ChoiceField(choices=MembershipStatus.choices, required=False)
    scope_level = serializers.ChoiceField(choices=ScopeLevel.choices, required=False)
    scoped_campus_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False
    )
    scoped_department_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False
    )
    role_ids = serializers.ListField(child=serializers.UUIDField(), required=False)


class OverrideItemSerializer(serializers.Serializer[dict[str, Any]]):
    """Single GRANT or DENY membership override entry."""

    permission_code = serializers.CharField(max_length=100)
    effect = serializers.ChoiceField(choices=PermissionOverrideEffect.choices)
    reason = serializers.CharField(
        required=False, allow_blank=True, max_length=255, default=""
    )


class MembershipOverridesUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Replace membership-level GRANT/DENY overrides."""

    overrides = OverrideItemSerializer(many=True)


class InstitutionRelationshipSerializer(
    serializers.ModelSerializer[InstitutionRelationship]
):
    """Metadata-only university/college relationship view."""

    class Meta:
        model = InstitutionRelationship
        fields = [
            "id",
            "tenant_id",
            "related_tenant_id",
            "related_institution_name",
            "relationship_type",
            "effective_from",
            "effective_to",
            "status",
            "notes",
            "created_at",
        ]
        read_only_fields = fields


class InstitutionRelationshipCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create metadata-only institutional relationship."""

    related_institution_name = serializers.CharField(max_length=255)
    relationship_type = serializers.ChoiceField(
        choices=InstitutionRelationshipType.choices
    )
    related_tenant_id = serializers.UUIDField(required=False, allow_null=True)
    effective_from = serializers.DateField(required=False, allow_null=True)
    effective_to = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class InstitutionRelationshipUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Update metadata or lifecycle status on an institutional relationship."""

    related_institution_name = serializers.CharField(max_length=255, required=False)
    relationship_type = serializers.ChoiceField(
        choices=InstitutionRelationshipType.choices, required=False
    )
    related_tenant_id = serializers.UUIDField(required=False, allow_null=True)
    effective_from = serializers.DateField(required=False, allow_null=True)
    effective_to = serializers.DateField(required=False, allow_null=True)
    status = serializers.ChoiceField(
        choices=InstitutionRelationshipStatus.choices, required=False
    )
    notes = serializers.CharField(required=False, allow_blank=True)


class TenantAuditLogSerializer(serializers.ModelSerializer[AuditLog]):
    """Append-only tenant audit trail item."""

    class Meta:
        model = AuditLog
        fields = [
            "id",
            "tenant_id",
            "actor_user_id",
            "actor_membership_id",
            "action",
            "resource_type",
            "resource_id",
            "changes",
            "ip_address",
            "request_id",
            "created_at",
        ]
        read_only_fields = fields


class AuthContextUserSerializer(serializers.Serializer[dict[str, Any]]):
    """Authenticated user identity summary inside /api/v1/auth/me/."""

    id = serializers.UUIDField()
    email = serializers.EmailField()
    full_name = serializers.CharField()
    phone = serializers.CharField(allow_blank=True)
    is_platform_admin = serializers.BooleanField()
    mfa_enabled = serializers.BooleanField()
    status = serializers.CharField()


class AuthContextTenantSerializer(serializers.Serializer[dict[str, Any]]):
    """Active tenant metadata inside /api/v1/auth/me/."""

    id = serializers.UUIDField()
    name = serializers.CharField()
    slug = serializers.CharField()
    institution_type = serializers.CharField()
    status = serializers.CharField()
    timezone = serializers.CharField()


class AuthContextMembershipSerializer(serializers.Serializer[dict[str, Any]]):
    """Active tenant membership scope summary inside /api/v1/auth/me/."""

    id = serializers.UUIDField()
    scope_level = serializers.CharField()
    primary_campus_id = serializers.UUIDField(allow_null=True)
    primary_department_id = serializers.UUIDField(allow_null=True)
    scoped_campus_ids = serializers.ListField(child=serializers.UUIDField())
    scoped_department_ids = serializers.ListField(child=serializers.UUIDField())
    permission_version = serializers.IntegerField()


class AuthContextSubscriptionSerializer(serializers.Serializer[dict[str, Any]]):
    """Active subscription status & lock banner state inside /api/v1/auth/me/."""

    status = serializers.CharField()
    is_write_restricted = serializers.BooleanField()
    grace_period_days = serializers.IntegerField()
    expires_at = serializers.DateTimeField(allow_null=True)
    grace_ends_at = serializers.DateTimeField(allow_null=True)


class AuthContextWorkspaceSerializer(serializers.Serializer[dict[str, Any]]):
    """Switchable institutional membership entry inside /api/v1/auth/me/."""

    membership_id = serializers.UUIDField()
    tenant_id = serializers.UUIDField()
    tenant_name = serializers.CharField()
    tenant_slug = serializers.CharField()
    tenant_status = serializers.CharField()
    membership_status = serializers.CharField()


class AuthContextResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """Complete hydrated auth/workspace/RBAC/subscription context (/api/v1/auth/me/)."""

    user = AuthContextUserSerializer()
    active_tenant = AuthContextTenantSerializer(allow_null=True)
    membership = AuthContextMembershipSerializer(allow_null=True)
    subscription = AuthContextSubscriptionSerializer(allow_null=True)
    roles = serializers.ListField(child=serializers.CharField())
    permissions = serializers.ListField(child=serializers.CharField())
    platform_permissions = serializers.ListField(child=serializers.CharField())
    requires_mfa = serializers.BooleanField()
    mfa_verified = serializers.BooleanField()
    session_id = serializers.UUIDField(allow_null=True)
    workspaces = AuthContextWorkspaceSerializer(many=True)
