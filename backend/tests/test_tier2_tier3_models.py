"""Phase-1 tests: Tier 2/3 schema, H-04 platform-perm guards, M-01/02/04/05."""

from __future__ import annotations

import uuid
from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionRelationship,
    InstitutionRelationshipType,
    InstitutionType,
    Invitation,
    Membership,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    Permission,
    PermissionNamespace,
    PermissionOverrideEffect,
    Role,
    RolePermission,
)
from apps.permissions.services import (
    assign_membership_permission_override,
    assign_permission_to_role,
    bulk_assign_permissions_to_role,
)
from config.db_routers import PlatformControlPlaneRouter, platform_admin_db_context

pytestmark = pytest.mark.unit


def test_tenant_tier2_governance_router_and_schema() -> None:
    assert Tenant._meta.db_table == "tenants"
    assert Tenant.requires_platform_admin_db is True
    constraints = {c.name for c in Tenant._meta.constraints}
    assert constraints == {"uq_tenants_slug", "chk_tenants_status", "chk_tenants_type"}

    router = PlatformControlPlaneRouter()
    assert router.db_for_read(Tenant) == "default"
    with pytest.raises(PermissionError):
        router.db_for_write(Tenant)

    with platform_admin_db_context():
        assert router.db_for_read(Tenant) == "platform_admin"
        assert router.db_for_write(Tenant) == "platform_admin"

    tenant = Tenant(
        name="IIT Demo Institute",
        slug="iit-demo",
        institution_type=InstitutionType.ENGINEERING_COLLEGE,
        legal_name="IIT Demo Trust",
        billing_email="accounts@iitdemo.edu.in",
        status=TenantStatus.ACTIVE,
    )
    assert tenant.timezone == "Asia/Kolkata"
    assert str(tenant) == "IIT Demo Institute (iit-demo)"


def test_tier3_org_and_rbac_models_fail_closed_outside_context() -> None:
    for model_cls in (
        Campus,
        Department,
        Membership,
        Invitation,
        InstitutionRelationship,
        Role,
        RolePermission,
        MembershipRole,
        MembershipPermission,
    ):
        with pytest.raises(TenantContextMissingError):
            model_cls.objects.all()


def test_tier3_constraints_index_names_and_dead_annotation_fixes() -> None:
    # M-02: MembershipRole must not have dead permission_id annotation
    assert "permission_id" not in getattr(MembershipRole, "__annotations__", {})

    # M-05: Exact DD §2.6-2.7 index names preserved
    assert {idx.name for idx in MembershipRole._meta.indexes} == {
        "idx_membership_roles_membership"
    }
    assert {idx.name for idx in MembershipPermission._meta.indexes} == {
        "idx_membership_permissions_member"
    }

    assert {c.name for c in Membership._meta.constraints} == {
        "uq_memberships_tenant_id_id",
        "uq_memberships_tenant_user",
        "chk_memberships_status",
        "chk_memberships_scope",
        "chk_memberships_dept_requires_campus",
    }
    assert {c.name for c in Invitation._meta.constraints} == {
        "uq_invitations_token_hash",
        "chk_invitations_status",
        "chk_invitations_expiry",
    }
    assert {c.name for c in InstitutionRelationship._meta.constraints} == {
        "chk_inst_rel_type",
        "chk_inst_rel_status",
        "chk_inst_rel_not_self",
        "chk_inst_rel_dates",
    }

    # Invitations and relationships have created_at only (no updated_at) per DD §3.5-3.6
    assert "updated_at" not in {f.name for f in Invitation._meta.fields}
    assert "updated_at" not in {f.name for f in InstitutionRelationship._meta.fields}
    assert "updated_at" not in {f.name for f in RolePermission._meta.fields}


def test_h04_and_m01_rbac_and_campus_dept_guards() -> None:
    tenant_a = uuid.uuid4()
    campus_a = Campus(tenant_id=tenant_a, name="Main", code="MAIN")
    dept_a = Department(
        tenant_id=tenant_a, campus_id=campus_a.id, name="CS", code="CSE"
    )
    role = Role(tenant_id=tenant_a, name="Inst Admin", slug="institution_admin")
    member = Membership(
        tenant_id=tenant_a,
        user_id=uuid.uuid4(),
        primary_campus_id=campus_a.id,
        primary_department_id=dept_a.id,
        scope_level=ScopeLevel.DEPARTMENT,
    )

    plat_perm = Permission(
        code="platform.tenants.manage",
        module_namespace=PermissionNamespace.PLATFORM,
        resource="tenants",
        action="manage",
        description="Control plane tenant management",
        is_platform_only=True,
    )
    flag_only_plat = Permission(
        code="billing.admin.bypass",
        module_namespace=PermissionNamespace.BILLING,
        resource="admin",
        action="bypass",
        description="Platform-only flagged capability",
        is_platform_only=True,
    )
    valid_perm = Permission(
        code="labops.assets.view",
        module_namespace=PermissionNamespace.LABOPS,
        resource="assets",
        action="view",
        description="View assets",
        is_platform_only=False,
    )

    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tenant_a),
    ):
        # M-01: department without campus or mismatched campus fails ValidationError
        no_campus = Membership(
            tenant_id=tenant_a,
            user_id=uuid.uuid4(),
            primary_campus_id=None,
            primary_department_id=dept_a.id,
        )
        with pytest.raises(ValidationError):
            no_campus.clean()

        dept_qs = MagicMock()
        dept_qs.exists.return_value = False
        with (
            patch(
                "apps.organizations.models.Department.objects.filter",
                return_value=dept_qs,
            ),
            pytest.raises(ValidationError),
        ):
            member.clean()

        # H-04: model clean/save, bulk_create, and services block platform permissions
        for bad_perm in (plat_perm, flag_only_plat):
            bad_rp = RolePermission(
                tenant_id=tenant_a, role_id=role.id, permission=bad_perm
            )
            with pytest.raises(PermissionDenied):
                bad_rp.clean()
            with pytest.raises(PermissionDenied):
                bad_rp.save()
            with pytest.raises(PermissionDenied):
                RolePermission.objects.bulk_create([bad_rp])
            with pytest.raises(PermissionDenied):
                assign_permission_to_role(
                    tenant_id=tenant_a, role=role, permission=bad_perm
                )
            with pytest.raises(PermissionDenied):
                bulk_assign_permissions_to_role(
                    tenant_id=tenant_a, role=role, permissions=[valid_perm, bad_perm]
                )

            bad_mp = MembershipPermission(
                tenant_id=tenant_a,
                membership_id=member.id,
                permission=bad_perm,
                effect=PermissionOverrideEffect.GRANT,
            )
            with pytest.raises(PermissionDenied):
                bad_mp.clean()
            with pytest.raises(PermissionDenied):
                bad_mp.save()
            with pytest.raises(PermissionDenied):
                MembershipPermission.objects.bulk_create([bad_mp])
            with pytest.raises(PermissionDenied):
                assign_membership_permission_override(
                    tenant_id=tenant_a,
                    membership=member,
                    permission=bad_perm,
                    effect=PermissionOverrideEffect.GRANT,
                )

        # Also test uncached permission_id=<uuid> lookup fallback cleanly
        uncached_qs = MagicMock()
        uncached_qs.first.return_value = plat_perm
        uncached_qs.__iter__.return_value = iter([plat_perm])
        with (
            patch(
                "apps.permissions.models.Permission.objects.filter",
                return_value=uncached_qs,
            ),
            pytest.raises(PermissionDenied),
        ):
            RolePermission(
                tenant_id=tenant_a, role_id=role.id, permission_id=plat_perm.id
            ).save()
        with (
            patch(
                "apps.permissions.models.Permission.objects.filter",
                return_value=uncached_qs,
            ),
            pytest.raises(PermissionDenied),
        ):
            RolePermission.objects.bulk_create(
                [
                    RolePermission(
                        tenant_id=tenant_a,
                        role_id=role.id,
                        permission_id=plat_perm.id,
                    )
                ]
            )

        # Valid tenant permission assignment & bulk paths succeed cleanly
        with patch("django.db.models.Model.save", autospec=True):
            good_rp = assign_permission_to_role(
                tenant_id=tenant_a, role=role, permission=valid_perm
            )
            assert good_rp.permission == valid_perm
            good_mp = assign_membership_permission_override(
                tenant_id=tenant_a,
                membership=member,
                permission=valid_perm,
                effect=PermissionOverrideEffect.DENY,
                reason="Restricted temporarily",
            )
            assert good_mp.effect == PermissionOverrideEffect.DENY

        with patch(
            "django.db.models.Manager.bulk_create",
            return_value=[
                RolePermission(
                    tenant_id=tenant_a, role_id=role.id, permission=valid_perm
                )
            ],
        ) as mock_rp_bulk:
            bulk_rps = bulk_assign_permissions_to_role(
                tenant_id=tenant_a, role=role, permissions=[valid_perm]
            )
            assert len(bulk_rps) == 1
            mock_rp_bulk.assert_called_once()

        other_role = Role(tenant_id=uuid.uuid4(), name="Foreign", slug="foreign")
        with pytest.raises(PermissionDenied):
            assign_permission_to_role(
                tenant_id=tenant_a, role=other_role, permission=valid_perm
            )

        invite = Invitation(
            tenant_id=tenant_a,
            email="staff@iitdemo.edu.in",
            token_hash="f" * 64,
            expires_at=timezone.now() + timedelta(hours=72),
        )
        rel = InstitutionRelationship(
            tenant_id=tenant_a,
            related_institution_name="Anna University",
            relationship_type=InstitutionRelationshipType.AFFILIATING_UNIVERSITY,
        )
        assert "PENDING" in str(invite)
        assert "Anna University" in str(rel)
