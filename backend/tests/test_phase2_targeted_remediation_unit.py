"""Offline unit tests for targeted Phase-2 security audit remediations."""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.core.exceptions import (
    AuthenticationRequiredError,
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.organizations.models import ScopeLevel
from apps.organizations.org_services import (
    create_department,
    update_campus,
    update_department,
)
from apps.permissions.auth_services import rotate_refresh_session
from apps.permissions.evaluator import EvaluatedRBAC, ScopeResolver
from apps.permissions.org_views import (
    DepartmentDetailView,
    DepartmentListCreateView,
    InvitationRevokeView,
    MembershipResetMFAView,
    RoleDetailView,
)
from apps.permissions.role_services import (
    delete_custom_role,
    replace_membership_overrides,
)


def _noop_cm() -> object:
    return nullcontext()


def _make_scope(
    *,
    level: str = ScopeLevel.TENANT,
    campus_ids: tuple[uuid.UUID, ...] = (),
    dept_ids: tuple[uuid.UUID, ...] = (),
    membership_id: uuid.UUID | None = None,
) -> ScopeResolver:
    member = SimpleNamespace(
        id=membership_id or uuid.uuid4(),
        scope_level=level,
        primary_campus_id=campus_ids[0] if campus_ids else None,
        primary_department_id=dept_ids[0] if dept_ids else None,
        scoped_campus_ids=list(campus_ids),
        scoped_department_ids=list(dept_ids),
    )
    return ScopeResolver(membership=member)  # type: ignore[arg-type]


def _attach_context(
    request: object,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: frozenset[str],
    permissions: frozenset[str],
    scope: ScopeResolver,
    is_platform_admin: bool = False,
) -> None:
    user = SimpleNamespace(
        id=user_id,
        email="actor@iit.edu.in",
        full_name="Actor",
        is_authenticated=True,
        is_platform_admin=is_platform_admin,
        mfa_enabled=True,
    )
    membership = scope.membership
    force_authenticate(request, user=user)
    ctx = bind_verified_request_context(
        request._request,  # type: ignore[attr-defined]
        tenant_id=tenant_id,
        user=user,
        session=SimpleNamespace(id=uuid.uuid4(), mfa_verified=True),
        membership=membership,
        mfa_verified=True,
    )
    rbac = EvaluatedRBAC(
        roles=tuple(sorted(roles)),
        permissions=permissions,
        requires_mfa=True,
    )
    request.labops_verified_context = ctx  # type: ignore[attr-defined]
    request._request.labops_rbac = rbac  # type: ignore[attr-defined]
    request.labops_rbac = rbac  # type: ignore[attr-defined]
    request._request.labops_scope = scope  # type: ignore[attr-defined]
    request.labops_scope = scope  # type: ignore[attr-defined]


def test_audit_med_01_override_blocks_protected_admins_and_deny_removal() -> None:
    """AUDIT-MED-01: Peer admin override & unheld DENY removal are denied."""
    tid = uuid.uuid4()
    actor_uid = uuid.uuid4()
    actor_mid = uuid.uuid4()
    target_mid = uuid.uuid4()
    target_mem = SimpleNamespace(
        id=target_mid,
        tenant_id=tid,
        scope_level=ScopeLevel.TENANT,
        version=1,
    )
    tenant_scope = _make_scope(level=ScopeLevel.TENANT, membership_id=actor_mid)

    # 1. Institution Admin cannot modify overrides of another protected admin
    with (
        patch(
            "apps.permissions.role_services._membership_role_slugs",
            return_value={"institution_admin"},
        ),
        pytest.raises(
            PermissionDeniedDomainError,
            match="Only an Institution Owner may modify an Administrator's",
        ),
    ):
        replace_membership_overrides(
            tenant_id=tid,
            membership=target_mem,
            overrides=[],
            actor_user_id=actor_uid,
            actor_membership_id=actor_mid,
            caller_roles={"institution_admin"},
            caller_permissions={"organization.roles.manage"},
            caller_scope=tenant_scope,
        )

    # 2. Delegated caller cannot remove DENY for permission they do not hold
    with (
        patch(
            "apps.permissions.role_services._membership_role_slugs",
            return_value={"lab_manager"},
        ),
        patch("apps.permissions.role_services.transaction.atomic", _noop_cm),
        patch("apps.permissions.role_services.Membership.objects.filter") as m_mf,
        patch(
            "apps.permissions.role_services.MembershipPermission.objects.filter"
        ) as m_mpf,
        pytest.raises(
            PermissionDeniedDomainError,
            match="Cannot remove DENY overrides for permissions you do not hold",
        ),
    ):
        m_mf.return_value.select_for_update.return_value.first.return_value = target_mem
        m_mpf.return_value.values_list.return_value = ["billing.invoices.manage"]
        replace_membership_overrides(
            tenant_id=tid,
            membership=SimpleNamespace(
                id=target_mid,
                tenant_id=tid,
                scope_level=ScopeLevel.DEPARTMENT,
                version=1,
            ),
            overrides=[],
            actor_user_id=actor_uid,
            actor_membership_id=actor_mid,
            caller_roles={"department_head"},
            caller_permissions={"organization.roles.manage"},
            caller_scope=tenant_scope,
        )

    # 3. Positive companion: delegated caller CAN remove held DENY override
    with (
        patch(
            "apps.permissions.role_services._membership_role_slugs",
            return_value={"lab_manager"},
        ),
        patch("apps.permissions.role_services.transaction.atomic", _noop_cm),
        patch("apps.permissions.role_services.Membership.objects.filter") as m_mf_ok,
        patch(
            "apps.permissions.role_services.MembershipPermission.objects.filter"
        ) as m_mpf_ok,
        patch("apps.permissions.role_services.AuditService.log_tenant_event"),
    ):
        dept_target = SimpleNamespace(
            id=target_mid,
            tenant_id=tid,
            scope_level=ScopeLevel.DEPARTMENT,
            permission_version=1,
        )
        m_mf_ok.return_value.select_for_update.return_value.first.return_value = (
            dept_target
        )
        m_mpf_ok.return_value.values_list.return_value = ["organization.campuses.read"]
        result = replace_membership_overrides(
            tenant_id=tid,
            membership=dept_target,
            overrides=[],
            actor_user_id=actor_uid,
            actor_membership_id=actor_mid,
            caller_roles={"department_head"},
            caller_permissions={
                "organization.roles.manage",
                "organization.campuses.read",
            },
            caller_scope=tenant_scope,
        )
        assert result == []
        assert dept_target.permission_version == 2
        m_mpf_ok.return_value.delete.assert_called_once()
        m_mf_ok.return_value.update.assert_called_once()


def test_audit_med_02_invitation_revoke_blocks_out_of_scope_admins() -> None:
    """AUDIT-MED-02: Non-owner blocked on protected or broader-scope invites."""
    factory = APIRequestFactory()
    tid = uuid.uuid4()
    campus_id = uuid.uuid4()
    actor_uid = uuid.uuid4()
    actor_mid = uuid.uuid4()
    inv_id = uuid.uuid4()
    admin_role_id = uuid.uuid4()
    ca_scope = _make_scope(
        level=ScopeLevel.CAMPUS,
        campus_ids=(campus_id,),
        membership_id=actor_mid,
    )
    inv_obj = SimpleNamespace(
        id=inv_id,
        tenant_id=tid,
        primary_campus_id=campus_id,
        primary_department_id=None,
        invited_by_membership_id=actor_mid,
        intended_role_ids=[admin_role_id],
    )

    drf_req = factory.delete(f"/api/v1/organization/invitations/{inv_id}/")
    request = InvitationRevokeView().initialize_request(drf_req)
    _attach_context(
        request,
        tenant_id=tid,
        user_id=actor_uid,
        roles=frozenset({"campus_admin"}),
        permissions=frozenset({"organization.users.invite"}),
        scope=ca_scope,
    )

    with (
        patch("apps.permissions.org_views.Invitation.objects.filter") as m_if,
        patch("apps.permissions.org_views.Role.objects.filter") as m_rf,
    ):
        m_if.return_value.first.return_value = inv_obj
        m_rf.return_value = [
            SimpleNamespace(
                id=admin_role_id,
                slug="institution_admin",
                default_scope=ScopeLevel.TENANT,
            )
        ]
        with pytest.raises(
            PermissionDeniedDomainError,
            match="Only an Institution Owner may revoke an Institution or University",
        ):
            InvitationRevokeView().delete(request, invitation_id=inv_id)

    # Also verify TENANT-scoped non-admin role (auditor) is blocked for campus_admin
    with (
        patch("apps.permissions.org_views.Invitation.objects.filter") as m_if,
        patch("apps.permissions.org_views.Role.objects.filter") as m_rf,
    ):
        m_if.return_value.first.return_value = inv_obj
        m_rf.return_value = [
            SimpleNamespace(
                id=admin_role_id,
                slug="auditor",
                default_scope=ScopeLevel.TENANT,
            )
        ]
        with pytest.raises(PermissionDeniedDomainError):
            InvitationRevokeView().delete(request, invitation_id=inv_id)


def test_audit_med_03_peer_campus_admin_cannot_reset_campus_admin_mfa() -> None:
    """AUDIT-MED-03: Peer campus_admin MFA reset requires TENANT admin/owner."""
    factory = APIRequestFactory()
    tid = uuid.uuid4()
    campus_id = uuid.uuid4()
    actor_uid = uuid.uuid4()
    actor_mid = uuid.uuid4()
    target_mid = uuid.uuid4()
    ca_scope = _make_scope(
        level=ScopeLevel.CAMPUS,
        campus_ids=(campus_id,),
        membership_id=actor_mid,
    )
    target_mem = SimpleNamespace(
        id=target_mid,
        tenant_id=tid,
        scope_level=ScopeLevel.CAMPUS,
        primary_campus_id=campus_id,
        primary_department_id=None,
        scoped_campus_ids=[campus_id],
        scoped_department_ids=[],
        user=SimpleNamespace(id=uuid.uuid4(), is_platform_admin=False),
    )

    drf_req = factory.post(f"/api/v1/organization/memberships/{target_mid}/reset-mfa/")
    request = MembershipResetMFAView().initialize_request(drf_req)
    _attach_context(
        request,
        tenant_id=tid,
        user_id=actor_uid,
        roles=frozenset({"campus_admin"}),
        permissions=frozenset({"organization.users.invite"}),
        scope=ca_scope,
    )

    with (
        patch("apps.permissions.org_views.Membership.objects.filter") as m_mf,
        patch("apps.permissions.org_views.MembershipRole.objects.filter") as m_mrf,
        patch("apps.permissions.org_views.Role.objects.filter") as m_rf,
    ):
        m_mf.return_value.select_related.return_value.first.return_value = target_mem
        m_mrf.return_value.values_list.return_value = [uuid.uuid4()]
        m_rf.return_value.values_list.return_value = ["campus_admin"]
        with pytest.raises(
            PermissionDeniedDomainError,
            match="reset a Campus Administrator's MFA",
        ):
            MembershipResetMFAView().post(request, membership_id=target_mid)


def test_audit_low_01_and_02_head_membership_and_delete_role_checks() -> None:
    """AUDIT-LOW-01 & LOW-02: Bad dept head & unheld role delete fail closed."""
    tid = uuid.uuid4()
    campus_a = uuid.uuid4()
    campus_b = uuid.uuid4()
    actor_uid = uuid.uuid4()
    actor_mid = uuid.uuid4()
    inactive_head_id = uuid.uuid4()

    # Inactive head membership rejected in create_department and update_department
    with (
        patch("apps.organizations.org_services.active_tenant_id", return_value=tid),
        patch("apps.organizations.org_services.transaction.atomic", _noop_cm),
        patch("apps.organizations.org_services.Campus.objects.filter") as m_cf,
        patch("apps.organizations.org_services.Department.objects.filter") as m_df,
        patch("apps.organizations.org_services.Membership.objects.filter") as m_mf,
    ):
        m_cf.return_value.first.return_value = SimpleNamespace(
            id=campus_a, tenant_id=tid, status="ACTIVE"
        )
        m_df.return_value.exists.return_value = False
        m_mf.return_value.exists.return_value = False
        with pytest.raises(ValidationDomainError, match="active member"):
            create_department(
                tenant_id=tid,
                campus_id=campus_a,
                name="Physics",
                code="PHY",
                head_membership_id=inactive_head_id,
                actor_user_id=actor_uid,
                actor_membership_id=actor_mid,
            )
        m_mf.assert_called_with(tenant_id=tid, id=inactive_head_id, status="ACTIVE")

    with (
        patch("apps.organizations.org_services.active_tenant_id", return_value=tid),
        patch("apps.organizations.org_services.transaction.atomic", _noop_cm),
        patch("apps.organizations.org_services.Membership.objects.filter") as m_mf2,
    ):
        m_mf2.return_value.exists.return_value = False
        dept = SimpleNamespace(
            id=uuid.uuid4(),
            tenant_id=tid,
            campus_id=campus_a,
            name="Physics",
            head_membership_id=None,
            status="ACTIVE",
        )
        with pytest.raises(ValidationDomainError, match="active member"):
            update_department(
                tenant_id=tid,
                department=dept,
                head_membership_id=inactive_head_id,
                actor_user_id=actor_uid,
                actor_membership_id=actor_mid,
            )

    # Cross-campus head assignment in DepartmentListCreateView.post must be rejected
    factory = APIRequestFactory()
    drf_req = factory.post(
        "/api/v1/organization/departments/",
        {
            "campus_id": str(campus_a),
            "name": "Nano Lab",
            "code": "NANO",
            "head_membership_id": str(inactive_head_id),
        },
        format="json",
    )
    request = DepartmentListCreateView().initialize_request(drf_req)
    _attach_context(
        request,
        tenant_id=tid,
        user_id=actor_uid,
        roles=frozenset({"campus_admin"}),
        permissions=frozenset({"organization.department.manage"}),
        scope=_make_scope(
            level=ScopeLevel.CAMPUS,
            campus_ids=(campus_a,),
            membership_id=actor_mid,
        ),
    )
    with patch("apps.permissions.org_views.Membership.objects.filter") as m_v_mf:
        m_v_mf.return_value.first.return_value = SimpleNamespace(
            id=inactive_head_id,
            tenant_id=tid,
            primary_campus_id=campus_b,
            primary_department_id=None,
        )
        with pytest.raises(
            PermissionDeniedDomainError,
            match="Department head membership lies outside your institutional scope",
        ):
            DepartmentListCreateView().post(request)

    # Cross-campus head assignment in DepartmentDetailView.patch must be rejected
    dept_id = uuid.uuid4()
    patch_drf_req = factory.patch(
        f"/api/v1/organization/departments/{dept_id}/",
        {"head_membership_id": str(inactive_head_id)},
        format="json",
    )
    patch_req = DepartmentDetailView().initialize_request(patch_drf_req)
    _attach_context(
        patch_req,
        tenant_id=tid,
        user_id=actor_uid,
        roles=frozenset({"campus_admin"}),
        permissions=frozenset({"organization.department.manage"}),
        scope=_make_scope(
            level=ScopeLevel.CAMPUS,
            campus_ids=(campus_a,),
            membership_id=actor_mid,
        ),
    )
    with (
        patch("apps.permissions.org_views.Department.objects.filter") as m_v_df,
        patch("apps.permissions.org_views.Membership.objects.filter") as m_v_mf2,
    ):
        m_v_df.return_value.first.return_value = SimpleNamespace(
            id=dept_id, tenant_id=tid, campus_id=campus_a
        )
        m_v_mf2.return_value.first.return_value = SimpleNamespace(
            id=inactive_head_id,
            tenant_id=tid,
            primary_campus_id=campus_b,
            primary_department_id=None,
        )
        with pytest.raises(
            PermissionDeniedDomainError,
            match="Department head membership lies outside your institutional scope",
        ):
            DepartmentDetailView().patch(patch_req, department_id=dept_id)

    # AUDIT-LOW-02: RoleDetailView.delete blocks deleting role with unheld perms
    role_id = uuid.uuid4()
    custom_role = SimpleNamespace(
        id=role_id,
        tenant_id=tid,
        slug="custom_billing_ops",
        is_system_role=False,
        is_portal_role=False,
        default_scope=ScopeLevel.CAMPUS,
    )
    del_req = factory.delete(f"/api/v1/organization/roles/{role_id}/")
    d_request = RoleDetailView().initialize_request(del_req)
    _attach_context(
        d_request,
        tenant_id=tid,
        user_id=actor_uid,
        roles=frozenset({"campus_admin"}),
        permissions=frozenset({"organization.roles.manage"}),
        scope=_make_scope(
            level=ScopeLevel.CAMPUS,
            campus_ids=(campus_a,),
            membership_id=actor_mid,
        ),
    )
    with (
        patch("apps.permissions.org_views.Role.objects.filter") as m_rf_del,
        patch(
            "apps.permissions.role_services.RolePermission.objects.filter"
        ) as m_rpf_del,
    ):
        m_rf_del.return_value.first.return_value = custom_role
        m_rpf_del.return_value.values_list.return_value = ["billing.invoices.manage"]
        with pytest.raises(
            PermissionDeniedDomainError,
            match="Cannot assign permissions you do not hold",
        ):
            RoleDetailView().delete(d_request, role_id=role_id)

    with (
        patch(
            "apps.permissions.role_services.RolePermission.objects.filter"
        ) as m_rpf_ok,
        pytest.raises(
            PermissionDeniedDomainError,
            match="Cannot assign permissions you do not hold",
        ),
    ):
        m_rpf_ok.return_value.values_list.return_value = ["tenant.settings.manage"]
        delete_custom_role(
            tenant_id=tid,
            role=custom_role,
            actor_user_id=actor_uid,
            actor_membership_id=actor_mid,
            caller_roles=frozenset({"campus_admin"}),
            caller_permissions=frozenset({"organization.roles.manage"}),
            caller_scope=_make_scope(
                level=ScopeLevel.CAMPUS,
                campus_ids=(campus_a,),
                membership_id=actor_mid,
            ),
        )


def test_rotate_refresh_session_commits_family_revocation_before_raising() -> None:
    """Refresh reuse & expiry must commit session revocations outside atomic()."""
    exits: list[object] = []

    class _RecordingAtomic:
        def __enter__(self) -> None:
            return None

        def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> bool:
            exits.append(exc_type)
            return False

    family_id = uuid.uuid4()
    reused_session = SimpleNamespace(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        token_family_id=family_id,
        revoked_at=timezone.now(),
        revoked_reason="ROTATED",
        expires_at=timezone.now() + timedelta(days=1),
        user=SimpleNamespace(status="ACTIVE"),
    )

    with (
        patch("apps.permissions.auth_services.transaction.atomic", _RecordingAtomic),
        patch("apps.permissions.auth_services.UserSession.objects") as m_us,
        pytest.raises(LabOpsAPIError, match="Refresh token reuse detected"),
    ):
        (
            m_us.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value
        ) = reused_session
        rotate_refresh_session(raw_refresh_token="R" * 40)

    # Exiting atomic() with exc_type=None commits UPDATE user_sessions before raising!
    assert exits == [None]
    m_us.filter.assert_called_once()
    m_us.filter.return_value.update.assert_called_once()

    exits.clear()
    expired_saved: list[list[str]] = []
    expired_session = SimpleNamespace(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        token_family_id=family_id,
        revoked_at=None,
        revoked_reason=None,
        expires_at=timezone.now() - timedelta(minutes=1),
        user=SimpleNamespace(status="ACTIVE"),
        save=lambda update_fields: expired_saved.append(list(update_fields)),
    )
    with (
        patch("apps.permissions.auth_services.transaction.atomic", _RecordingAtomic),
        patch("apps.permissions.auth_services.UserSession.objects") as m_us2,
        pytest.raises(AuthenticationRequiredError, match="expired"),
    ):
        (
            m_us2.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value
        ) = expired_session
        rotate_refresh_session(raw_refresh_token="E" * 40)

    assert exits == [None]
    assert expired_saved == [["revoked_at", "revoked_reason"]]


def test_update_campus_blocks_non_tenant_scope_clearing_is_default() -> None:
    """Campus-scoped callers receive 403 before 409 when clearing is_default."""
    tid = uuid.uuid4()
    campus_id = uuid.uuid4()
    campus_scope = _make_scope(
        level=ScopeLevel.CAMPUS,
        campus_ids=(campus_id,),
        membership_id=uuid.uuid4(),
    )
    default_campus = SimpleNamespace(
        id=campus_id,
        tenant_id=tid,
        is_default=True,
        code="MAIN",
    )
    with (
        patch("apps.organizations.org_services.active_tenant_id", return_value=tid),
        pytest.raises(
            PermissionDeniedDomainError,
            match="Changing the default institutional campus requires institution-wide",
        ),
    ):
        update_campus(
            tenant_id=tid,
            campus=default_campus,  # type: ignore[arg-type]
            is_default=False,
            actor_user_id=uuid.uuid4(),
            actor_membership_id=campus_scope.membership.id,
            caller_scope=campus_scope,
        )
