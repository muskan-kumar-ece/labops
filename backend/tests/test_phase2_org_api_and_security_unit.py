"""Offline Phase-2 tests for Org/RBAC services, HTTP views, and security."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.auth_crypto import ACCESS_COOKIE_NAME, issue_access_jwt
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ValidationDomainError,
)
from apps.organizations.models import ScopeLevel
from apps.organizations.org_services import (
    create_campus,
    create_department,
    create_invitation,
    create_relationship,
    delete_campus,
    delete_department,
    revoke_invitation,
    update_campus,
    update_department,
    update_tenant_profile,
)
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import PermissionOverrideEffect
from apps.permissions.role_services import (
    create_custom_role,
    delete_custom_role,
    ensure_permissions_catalog_seeded,
    replace_membership_overrides,
    seed_tenant_default_roles,
    update_custom_or_system_role,
    update_membership_access,
)

pytestmark = pytest.mark.unit


@contextmanager
def _noop_cm(*args: object, **kwargs: object):
    yield


def test_role_services_privileges_escalations_and_validations() -> None:
    tid = uuid.uuid4()
    actor_uid = uuid.uuid4()
    actor_mid = uuid.uuid4()
    other_mid = uuid.uuid4()
    c1 = uuid.uuid4()
    c2 = uuid.uuid4()

    with patch("apps.permissions.role_services.active_tenant_id", return_value=tid):
        # 1. seed catalog & default 15+1 roles
        with (
            patch(
                "apps.permissions.role_services.Permission.objects.all", return_value=[]
            ),
            patch("apps.permissions.role_services.Permission.objects.bulk_create"),
        ):
            assert ensure_permissions_catalog_seeded(include_proposed=True) >= 50

        fake_perms = [
            SimpleNamespace(
                id=uuid.uuid4(),
                code="labops.assets.view",
                is_platform_only=False,
                module_namespace="labops",
            ),
            SimpleNamespace(
                id=uuid.uuid4(),
                code="organization.campuses.manage",
                is_platform_only=False,
                module_namespace="organization",
            ),
        ]
        with (
            patch("apps.permissions.role_services.transaction.atomic", _noop_cm),
            patch("apps.permissions.role_services.ensure_permissions_catalog_seeded"),
            patch(
                "apps.permissions.role_services.Permission.objects.filter"
            ) as m_pf_seed,
            patch(
                "apps.permissions.role_services.Role.objects.get_or_create"
            ) as m_rgoc,
            patch(
                "apps.permissions.role_services.RolePermission.objects.filter"
            ) as m_rp_f,
            patch("apps.permissions.role_services.bulk_assign_permissions_to_role"),
        ):
            m_pf_seed.return_value.exclude.return_value = fake_perms
            m_rgoc.side_effect = lambda tenant_id, slug, defaults: (
                SimpleNamespace(id=uuid.uuid4(), slug=slug, **defaults),
                True,
            )
            m_rp_f.return_value.exists.return_value = False
            seeded = seed_tenant_default_roles(tid)
            assert len(seeded.roles_by_slug) == 16
            assert seeded.owner_role.slug == "institution_owner"

        # 2. create_custom_role blocks bad slug/name/scope and privilege escalation
        with pytest.raises(ValidationDomainError):
            create_custom_role(
                tenant_id=tid,
                name="   ",
                slug="good_slug",
                permission_codes=[],
                actor_user_id=actor_uid,
                actor_membership_id=actor_mid,
            )
        with pytest.raises(ValidationDomainError):
            create_custom_role(
                tenant_id=tid,
                name="Bad Slug",
                slug="A!",
                permission_codes=[],
                actor_user_id=actor_uid,
                actor_membership_id=actor_mid,
            )
        campus_caller_scope = ScopeResolver(
            SimpleNamespace(
                id=actor_mid,
                scope_level=ScopeLevel.CAMPUS,
                scoped_campus_ids=[str(c1)],
                scoped_department_ids=[],
                primary_campus_id=c1,
                primary_department_id=None,
            )  # type: ignore[arg-type]
        )
        with pytest.raises(PermissionDeniedDomainError):
            create_custom_role(
                tenant_id=tid,
                name="Tenant Scope Escalation",
                slug="tenant_escalate",
                default_scope=ScopeLevel.TENANT,
                permission_codes=[],
                actor_user_id=actor_uid,
                actor_membership_id=actor_mid,
                caller_roles={"institution_admin"},
                caller_permissions={"organization.roles.manage"},
                caller_scope=campus_caller_scope,
            )

        with (
            patch("apps.permissions.role_services.Role.objects.filter") as m_rf,
            patch("apps.permissions.role_services.Permission.objects.filter") as m_pf,
        ):
            m_rf.return_value.exists.return_value = False
            m_pf.return_value = [
                SimpleNamespace(
                    id=uuid.uuid4(),
                    code="finance.invoices.approve",
                    is_platform_only=False,
                    module_namespace="finance",
                )
            ]
            with pytest.raises(PermissionDeniedDomainError):
                create_custom_role(
                    tenant_id=tid,
                    name="Finance Grabber",
                    slug="finance_grabber",
                    default_scope=ScopeLevel.CAMPUS,
                    permission_codes=["finance.invoices.approve"],
                    actor_user_id=actor_uid,
                    actor_membership_id=actor_mid,
                    caller_roles={"institution_admin"},
                    caller_permissions={"organization.roles.manage"},
                    caller_scope=campus_caller_scope,
                )

        # 3. update role locks portal role (409) & institution_owner (403 non-owner)
        portal_role = SimpleNamespace(
            id=uuid.uuid4(),
            slug="student_portal_user",
            is_portal_role=True,
            is_system_role=False,
        )
        with pytest.raises(LabOpsAPIError) as exc_portal:
            update_custom_or_system_role(
                tenant_id=tid,
                role=portal_role,  # type: ignore[arg-type]
                name="Hacked",
                actor_user_id=actor_uid,
                actor_membership_id=actor_mid,
            )
        assert exc_portal.value.status_code == 409

        owner_role = SimpleNamespace(
            id=uuid.uuid4(),
            slug="institution_owner",
            is_portal_role=False,
            is_system_role=True,
        )
        with pytest.raises(PermissionDeniedDomainError):
            update_custom_or_system_role(
                tenant_id=tid,
                role=owner_role,  # type: ignore[arg-type]
                permission_codes=[],
                actor_user_id=actor_uid,
                actor_membership_id=actor_mid,
                caller_roles={"institution_admin"},
                caller_permissions={"organization.roles.manage"},
            )

        with (
            patch("apps.permissions.role_services.transaction.atomic", _noop_cm),
            patch(
                "apps.permissions.role_services.MembershipRole.objects.filter"
            ) as m_mrf,
        ):
            m_mrf.return_value.exists.return_value = True
            with pytest.raises(LabOpsAPIError) as exc_del_in_use:
                delete_custom_role(
                    tenant_id=tid,
                    role=SimpleNamespace(
                        id=uuid.uuid4(),
                        default_scope="DEPARTMENT",
                        is_system_role=False,
                        is_portal_role=False,
                    ),  # type: ignore[arg-type]
                    actor_user_id=actor_uid,
                    actor_membership_id=actor_mid,
                )
            assert exc_del_in_use.value.status_code == 409

        # 4. update_membership_access blocks escalation & bad campus/roles
        target_member = MagicMock()
        target_member.id = other_mid
        target_member.tenant_id = tid
        target_member.status = "ACTIVE"
        target_member.scope_level = ScopeLevel.CAMPUS
        target_member.permission_version = 1
        target_member.user = SimpleNamespace(id=uuid.uuid4())

        # Non-owner cannot modify self
        with pytest.raises(PermissionDeniedDomainError):
            update_membership_access(
                tenant_id=tid,
                membership=SimpleNamespace(id=actor_mid, scope_level=ScopeLevel.CAMPUS),  # type: ignore[arg-type]
                actor_user_id=actor_uid,
                actor_membership_id=actor_mid,
                caller_roles={"institution_admin"},
            )

        # Non-owner CAMPUS admin cannot assign foreign campus or broader TENANT scope
        with (
            patch("apps.permissions.role_services.Role.objects.filter") as m_ro_f,
            patch(
                "apps.permissions.role_services.MembershipRole.objects.filter"
            ) as m_mr_f,
            patch("apps.permissions.role_services.Campus.objects.filter") as m_cm_esc,
        ):
            m_ro_f.return_value.first.return_value = owner_role
            m_mr_f.return_value.exists.return_value = False
            m_cm_esc.return_value.values_list.return_value = [c2]
            with pytest.raises(PermissionDeniedDomainError):
                update_membership_access(
                    tenant_id=tid,
                    membership=target_member,
                    scoped_campus_ids=[str(c2)],
                    actor_user_id=actor_uid,
                    actor_membership_id=actor_mid,
                    caller_roles={"campus_admin"},
                    caller_scope=campus_caller_scope,
                )
                with pytest.raises(ValidationDomainError):
                    update_membership_access(
                        tenant_id=tid,
                        membership=target_member,
                        scoped_campus_ids=["not-a-uuid"],
                        actor_user_id=actor_uid,
                        actor_membership_id=actor_mid,
                    )
                with pytest.raises(ValidationDomainError):
                    update_membership_access(
                        tenant_id=tid,
                        membership=target_member,
                        role_ids=[],
                        actor_user_id=actor_uid,
                        actor_membership_id=actor_mid,
                    )

        # replace_membership_overrides blocks GRANT of unheld permission for non-owners
        with (
            patch(
                "apps.permissions.role_services.MembershipRole.objects.filter"
            ) as m_mr2,
            patch("apps.permissions.role_services.Permission.objects.filter") as m_p2,
            patch("apps.permissions.role_services.transaction.atomic", _noop_cm),
            patch("apps.permissions.role_services.MembershipPermission.objects.filter"),
        ):
            m_mr2.return_value.exists.return_value = False
            m_p2.return_value = [
                SimpleNamespace(
                    code="finance.invoices.approve",
                    is_platform_only=False,
                    module_namespace="finance",
                )
            ]
            with pytest.raises(PermissionDeniedDomainError):
                replace_membership_overrides(
                    tenant_id=tid,
                    membership=target_member,
                    overrides=[
                        {
                            "permission_code": "finance.invoices.approve",
                            "effect": PermissionOverrideEffect.GRANT,
                            "reason": "Escalate",
                        }
                    ],
                    actor_user_id=actor_uid,
                    actor_membership_id=actor_mid,
                    caller_roles={"institution_admin"},
                    caller_permissions={"organization.roles.manage"},
                    caller_scope=campus_caller_scope,
                )


def test_org_services_validation_and_lifecycle_offline() -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    cid = uuid.uuid4()
    did = uuid.uuid4()

    with patch("apps.organizations.org_services.active_tenant_id", return_value=tid):
        # 1. update_tenant_profile rejects invalid timezone and >15 char GSTIN
        tenant_mock = MagicMock()
        tenant_mock.id = tid
        tenant_mock.name = "Old Name"
        tenant_mock.legal_name = "Legal"
        tenant_mock.registration_identifier = "REG"
        tenant_mock.gstin = None
        tenant_mock.billing_email = "old@iit.edu.in"
        tenant_mock.address = "Old"
        tenant_mock.state_code = "KA"
        tenant_mock.timezone = "Asia/Kolkata"
        with (
            patch(
                "apps.organizations.org_services.platform_admin_db_context", _noop_cm
            ),
            patch("apps.organizations.org_services.transaction.atomic", _noop_cm),
            patch("apps.organizations.org_services.Tenant.objects.filter") as m_tf,
            patch("apps.organizations.org_services.AuditService.log_tenant_event"),
        ):
            m_tf.return_value.first.return_value = tenant_mock
            with pytest.raises(ValidationDomainError):
                update_tenant_profile(
                    tenant_id=tid,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    timezone_name="Invalid/Zone",
                )
            with pytest.raises(ValidationDomainError):
                update_tenant_profile(
                    tenant_id=tid,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    gstin="TOO_LONG_GSTIN_VALUE_1234",
                )
            updated_t = update_tenant_profile(
                tenant_id=tid,
                actor_user_id=uid,
                actor_membership_id=mid,
                name="New Name",
                legal_name="New Legal Trust",
                registration_identifier="REG-2026",
                gstin="29ABCDE1234F1Z5",
                billing_email="billing2@iit.edu.in",
                address="New Campus Rd",
                state_code="MH",
                timezone_name="UTC",
            )
            assert updated_t.timezone == "UTC"

        # 2. create/update/delete campus
        with (
            patch("apps.organizations.org_services.transaction.atomic", _noop_cm),
            patch("apps.organizations.org_services.assert_entitlement_quota"),
            patch("apps.organizations.org_services.Campus.objects.filter") as m_cf,
            patch("apps.organizations.org_services.Campus.objects.create") as m_cc,
            patch("apps.organizations.org_services.AuditService.log_tenant_event"),
        ):
            m_cf.return_value.exists.return_value = False
            m_cf.return_value.select_for_update.return_value.exists.return_value = False
            m_cc.return_value = SimpleNamespace(
                id=cid, name="North", code="NTH", is_default=False
            )
            c = create_campus(
                tenant_id=tid,
                name="North",
                code="NTH",
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert c.code == "NTH"

            default_campus = MagicMock()
            default_campus.id = cid
            default_campus.is_default = True
            with pytest.raises(LabOpsAPIError) as exc_del_def:
                delete_campus(
                    tenant_id=tid,
                    campus=default_campus,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            assert exc_del_def.value.status_code == 409

            non_def = MagicMock()
            non_def.id = cid
            non_def.is_default = False
            non_def.code = "NTH"
            non_def.name = "North"
            with (
                patch(
                    "apps.organizations.org_services.Department.objects.filter"
                ) as m_df,
                patch(
                    "apps.organizations.org_services.Membership.objects.filter"
                ) as m_mf,
            ):
                m_df.return_value.exists.return_value = False
                m_mf.return_value.exists.return_value = False
                m_cf.return_value.exclude.return_value.exists.return_value = False
                m_cf.return_value.exclude.return_value.select_for_update.return_value.exists.return_value = (  # noqa: E501
                    False
                )
                update_campus(
                    tenant_id=tid,
                    campus=non_def,
                    name="North Updated",
                    code="NTH2",
                    address="Wing B",
                    is_default=True,
                    status_value="ACTIVE",
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                non_def.is_default = False
                delete_campus(
                    tenant_id=tid,
                    campus=non_def,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                non_def.delete.assert_called_once()

        # 3. create/update/delete department
        with (
            patch("apps.organizations.org_services.transaction.atomic", _noop_cm),
            patch("apps.organizations.org_services.Campus.objects.filter") as m_cf2,
            patch("apps.organizations.org_services.Department.objects.filter") as m_df2,
            patch("apps.organizations.org_services.Department.objects.create") as m_dc,
            patch("apps.organizations.org_services.Membership.objects.filter") as m_mf2,
            patch("apps.organizations.org_services.AuditService.log_tenant_event"),
        ):
            m_cf2.return_value.first.return_value = SimpleNamespace(id=cid, code="NTH2")
            m_df2.return_value.exists.return_value = False
            m_df2.return_value.select_for_update.return_value.exists.return_value = (
                False
            )
            dept_mock = MagicMock()
            dept_mock.id = did
            dept_mock.campus_id = cid
            dept_mock.code = "CSE"
            dept_mock.name = "Computer Science"
            m_dc.return_value = dept_mock
            d = create_department(
                tenant_id=tid,
                campus_id=cid,
                name="Computer Science",
                code="CSE",
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert d.code == "CSE"
            m_df2.return_value.exclude.return_value.exists.return_value = False
            m_mf2.return_value.exists.return_value = True
            update_department(
                tenant_id=tid,
                department=dept_mock,
                name="CSE Honors",
                code="CSEH",
                head_membership_id=mid,
                status_value="ACTIVE",
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            update_department(
                tenant_id=tid,
                department=dept_mock,
                clear_head=True,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            m_mf2.return_value.exists.return_value = False
            delete_department(
                tenant_id=tid,
                department=dept_mock,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            dept_mock.delete.assert_called_once()

        # 4. create_relationship authorizes related_tenant_id via memberships
        partner_tid = uuid.uuid4()
        cursor_mock = MagicMock()
        cursor_cm = MagicMock()
        cursor_cm.__enter__.return_value = cursor_mock
        cursor_cm.__exit__.return_value = False
        with (
            patch(
                "apps.organizations.org_services.connection.cursor",
                return_value=cursor_cm,
            ),
            patch("apps.organizations.org_services.transaction.atomic", _noop_cm),
            patch(
                "apps.organizations.org_services.InstitutionRelationship.objects.create"
            ) as m_rc,
            patch("apps.organizations.org_services.AuditService.log_tenant_event"),
        ):
            cursor_mock.fetchall.return_value = []
            with pytest.raises(ValidationDomainError):
                create_relationship(
                    tenant_id=tid,
                    related_institution_name="Ghost Uni",
                    relationship_type="RESEARCH_CONSORTIUM",
                    related_tenant_id=partner_tid,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            cursor_mock.fetchall.return_value = [
                (partner_tid, "ACTIVE", "ACTIVE"),
            ]
            m_rc.return_value = SimpleNamespace(
                id=uuid.uuid4(),
                relationship_type="RESEARCH_CONSORTIUM",
                related_institution_name="Partner Uni",
                status="ACTIVE",
            )
            rel = create_relationship(
                tenant_id=tid,
                related_institution_name="Partner Uni",
                relationship_type="RESEARCH_CONSORTIUM",
                related_tenant_id=partner_tid,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert rel.relationship_type == "RESEARCH_CONSORTIUM"

        # 5. create_invitation & revoke_invitation
        with (
            patch("apps.organizations.org_services.transaction.atomic", _noop_cm),
            patch("apps.organizations.org_services.assert_entitlement_quota"),
            patch("apps.organizations.org_services.OutboxService.publish"),
            patch("apps.organizations.org_services.Membership.objects.filter") as m_im,
            patch("apps.organizations.org_services.Invitation.objects.filter") as m_if,
            patch("apps.organizations.org_services.Invitation.objects.create") as m_ic,
            patch("apps.organizations.org_services.AuditService.log_tenant_event"),
        ):
            m_im.return_value.exclude.return_value.exists.return_value = False
            m_if.return_value.exists.return_value = False
            inv_mock = MagicMock()
            inv_mock.id = uuid.uuid4()
            inv_mock.email = "fac@iit.edu.in"
            inv_mock.status = "PENDING"
            m_ic.return_value = inv_mock
            inv_out, raw_tok = create_invitation(
                tenant_id=tid,
                email="fac@iit.edu.in",
                full_name="Faculty",
                intended_role_ids=[uuid.uuid4()],
                invited_by_membership_id=mid,
                actor_user_id=uid,
            )
            assert len(raw_tok) > 20
            revoked = revoke_invitation(
                tenant_id=tid,
                invitation=inv_mock,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert revoked.status == "REVOKED"


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
def test_org_http_views_rbac_scope_idor_escalation_and_validation_offline() -> None:
    cache.clear()
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    sid = uuid.uuid4()
    c1 = uuid.uuid4()
    c2 = uuid.uuid4()
    d2 = uuid.uuid4()
    other_mid = uuid.uuid4()

    user = SimpleNamespace(
        id=uid,
        email="campusadmin@iit.edu.in",
        full_name="Campus Admin",
        phone="",
        status="ACTIVE",
        is_authenticated=True,
        is_platform_admin=False,
        mfa_enabled=True,
    )
    session = SimpleNamespace(
        id=sid,
        user=user,
        user_id=uid,
        active_tenant_id=tid,
        mfa_verified_at=timezone.now(),
        revoked_at=None,
        expires_at=timezone.now() + timedelta(days=2),
    )
    campus_admin_member = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        user=user,
        user_id=uid,
        scope_level=ScopeLevel.CAMPUS,
        primary_campus_id=c1,
        primary_department_id=None,
        scoped_campus_ids=[str(c1)],
        scoped_department_ids=[],
        permission_version=1,
        status="ACTIVE",
    )
    tenant_obj = SimpleNamespace(
        id=tid,
        name="IIT Alpha",
        slug="iit-alpha",
        institution_type="ENGINEERING_COLLEGE",
        legal_name="IIT Trust",
        registration_identifier="REG",
        gstin=None,
        billing_email="b@iit.edu.in",
        address="Campus",
        state_code="KA",
        timezone="Asia/Kolkata",
        status="ACTIVE",
    )
    admin_rbac = SimpleNamespace(
        roles=("campus_admin",),
        permissions=frozenset(
            {
                "organization.profile.manage",
                "organization.campuses.manage",
                "organization.departments.manage",
                "organization.users.invite",
                "organization.roles.manage",
                "organization.audit.view",
            }
        ),
        requires_mfa=False,
    )

    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = issue_access_jwt(
        user_id=uid, session_id=sid, tenant_id=tid, membership_id=mid, mfa=True
    )

    c2_obj = SimpleNamespace(
        id=c2,
        tenant_id=tid,
        name="South",
        code="STH",
        address="",
        is_default=False,
        status="ACTIVE",
        created_at=timezone.now(),
    )
    d2_obj = SimpleNamespace(
        id=d2,
        tenant_id=tid,
        campus_id=c2,
        name="Chem",
        code="CHM",
        head_membership_id=None,
        status="ACTIVE",
        created_at=timezone.now(),
    )
    owner_role = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=tid,
        name="Owner",
        slug="institution_owner",
        description="",
        default_scope="TENANT",
        is_system_role=True,
        is_portal_role=False,
        is_active=True,
    )
    faculty_role = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=tid,
        name="Faculty",
        slug="faculty_member",
        description="",
        default_scope="DEPARTMENT",
        is_system_role=True,
        is_portal_role=False,
        is_active=True,
    )
    external_member = SimpleNamespace(
        id=other_mid,
        tenant_id=tid,
        user=SimpleNamespace(
            id=uuid.uuid4(),
            email="ext@iit.edu.in",
            full_name="Ext",
            mfa_enabled=False,
            is_platform_admin=False,
        ),
        user_id=uuid.uuid4(),
        scope_level=ScopeLevel.CAMPUS,
        primary_campus_id=c2,
        primary_department_id=None,
        scoped_campus_ids=[str(c2)],
        scoped_department_ids=[],
        permission_version=1,
        status="ACTIVE",
        joined_at=None,
        created_at=timezone.now(),
    )

    with (
        patch("apps.core.middleware.tenant_context", _noop_cm),
        patch("apps.core.models.active_tenant_id", return_value=tid),
        patch("apps.organizations.auth.tenant_context", _noop_cm),
        patch("apps.organizations.auth.UserSession.objects.select_related") as m_mw_s,
        patch("apps.organizations.auth.Tenant.objects.filter") as m_mw_t,
        patch("apps.organizations.auth.Membership.objects.filter") as m_mw_m,
        patch("apps.permissions.org_views.tenant_context", _noop_cm),
        patch(
            "apps.permissions.org_views.resolve_subscription_state",
            return_value=None,
        ),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=admin_rbac,
        ),
    ):
        m_mw_s.return_value.filter.return_value.first.return_value = session
        m_mw_t.return_value.exclude.return_value.first.return_value = tenant_obj
        m_mw_m.return_value.first.return_value = campus_admin_member

        # 1. Profile & Relationships: CAMPUS admin blocked from TENANT profile (403)
        with patch("apps.permissions.org_views.Tenant.objects.filter") as m_prof_t:
            m_prof_t.return_value.first.return_value = tenant_obj
            assert client.get("/api/v1/organization/profile/").status_code == 200
        assert (
            client.patch(
                "/api/v1/organization/profile/", {"name": "Hijacked"}, format="json"
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/organization/relationships/",
                {
                    "related_institution_name": "X",
                    "relationship_type": "RESEARCH_CONSORTIUM",
                },
                format="json",
            ).status_code
            == 403
        )

        # 2. Campus IDOR & create restriction for CAMPUS scope
        assert (
            client.post(
                "/api/v1/organization/campuses/",
                {"name": "Rogue Campus", "code": "ROG"},
                format="json",
            ).status_code
            == 403
        )
        with patch("apps.permissions.org_views.Campus.objects.filter") as m_c_f:
            m_c_f.return_value.first.return_value = c2_obj
            assert client.get(f"/api/v1/organization/campuses/{c2}/").status_code == 403
            assert (
                client.patch(
                    f"/api/v1/organization/campuses/{c2}/",
                    {"name": "Hijack South"},
                    format="json",
                ).status_code
                == 403
            )
            assert (
                client.delete(f"/api/v1/organization/campuses/{c2}/").status_code == 403
            )

        # 3. Department bad UUID (400), cross-campus create (403), cross-dept (403)
        bad_dept_q = client.get(
            "/api/v1/organization/departments/?campus_id=invalid-uuid"
        )
        assert bad_dept_q.status_code == 400
        assert bad_dept_q.json()["error"]["code"] == "VALIDATION_ERROR"

        assert (
            client.post(
                "/api/v1/organization/departments/",
                {"campus_id": str(c2), "name": "Chem", "code": "CHM"},
                format="json",
            ).status_code
            == 403
        )
        with patch("apps.permissions.org_views.Department.objects.filter") as m_d_f:
            m_d_f.return_value.first.return_value = d2_obj
            assert (
                client.get(f"/api/v1/organization/departments/{d2}/").status_code == 403
            )
            assert (
                client.patch(
                    f"/api/v1/organization/departments/{d2}/",
                    {"name": "X"},
                    format="json",
                ).status_code
                == 403
            )
            assert (
                client.delete(f"/api/v1/organization/departments/{d2}/").status_code
                == 403
            )

        # 4. Invitations: cross-campus/owner blocked (403); prod hides accept_path
        assert (
            client.post(
                "/api/v1/organization/invitations/",
                {
                    "email": "out@iit.edu.in",
                    "intended_role_ids": [str(faculty_role.id)],
                    "primary_campus_id": str(c2),
                },
                format="json",
            ).status_code
            == 403
        )
        with patch(
            "apps.permissions.org_views.Role.objects.filter", return_value=[owner_role]
        ):
            assert (
                client.post(
                    "/api/v1/organization/invitations/",
                    {
                        "email": "owner2@iit.edu.in",
                        "intended_role_ids": [str(owner_role.id)],
                        "primary_campus_id": str(c1),
                    },
                    format="json",
                ).status_code
                == 403
            )

        with (
            patch(
                "apps.permissions.org_views.Role.objects.filter",
                return_value=[faculty_role],
            ),
            patch("apps.permissions.org_views.RolePermission.objects.filter") as m_rp_i,
            patch("apps.permissions.org_views.create_invitation") as m_ci,
            override_settings(
                LABOPS_ENVIRONMENT="production", LABOPS_STRICT_ENV_VALIDATION=True
            ),
        ):
            m_rp_i.return_value.values_list.return_value = []
            m_ci.return_value = (
                SimpleNamespace(
                    id=uuid.uuid4(),
                    tenant_id=tid,
                    email="fac@iit.edu.in",
                    full_name="Fac",
                    intended_role_ids=[str(faculty_role.id)],
                    primary_campus_id=c1,
                    primary_department_id=None,
                    invited_by_membership_id=mid,
                    status="PENDING",
                    expires_at=timezone.now() + timedelta(days=2),
                    accepted_at=None,
                    created_at=timezone.now(),
                ),
                "secret_invite_tok_" + "x" * 20,
            )
            prod_inv = client.post(
                "/api/v1/organization/invitations/",
                {
                    "email": "fac@iit.edu.in",
                    "intended_role_ids": [str(faculty_role.id)],
                    "primary_campus_id": str(c1),
                },
                format="json",
            )
            assert prod_inv.status_code == 201
            assert "accept_path" not in prod_inv.json()

        # 5. Membership cross-campus IDOR (403) + self-MFA reset blocked (403)
        with patch("apps.permissions.org_views.Membership.objects.filter") as m_mem_f:
            m_mem_f.return_value.select_related.return_value.first.return_value = (
                external_member
            )
            assert (
                client.get(f"/api/v1/organization/memberships/{other_mid}/").status_code
                == 403
            )
            assert (
                client.patch(
                    f"/api/v1/organization/memberships/{other_mid}/",
                    {"status": "SUSPENDED"},
                    format="json",
                ).status_code
                == 403
            )
            assert (
                client.put(
                    f"/api/v1/organization/memberships/{other_mid}/overrides/",
                    {"overrides": []},
                    format="json",
                ).status_code
                == 403
            )
            assert (
                client.post(
                    f"/api/v1/organization/memberships/{other_mid}/reset-mfa/",
                    {},
                    format="json",
                ).status_code
                == 403
            )

            m_mem_f.return_value.select_related.return_value.first.return_value = (
                campus_admin_member
            )
            assert (
                client.post(
                    f"/api/v1/organization/memberships/{mid}/reset-mfa/",
                    {},
                    format="json",
                ).status_code
                == 403
            )

        # 6. Audit logs GET restricted to institution-wide scope (campus_admin -> 403)
        with patch("apps.permissions.org_views.AuditLog.objects.for_tenant") as m_al:
            a_qs = MagicMock()
            a_qs.order_by.return_value = a_qs
            a_qs.filter.return_value = a_qs
            a_qs.__iter__.return_value = iter([])
            a_qs.__len__.return_value = 0
            a_qs.__getitem__.side_effect = lambda s: [][s]
            m_al.return_value = a_qs
            assert (
                client.get(
                    "/api/v1/organization/audit-logs/?action=rbac&resource_type=role"
                ).status_code
                == 403
            )


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
def test_org_tenant_owner_happy_paths_and_conflicts_offline() -> None:
    cache.clear()
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    sid = uuid.uuid4()
    c1 = uuid.uuid4()
    d1 = uuid.uuid4()
    rid = uuid.uuid4()
    other_mid = uuid.uuid4()

    owner_user = SimpleNamespace(
        id=uid,
        email="owner@iit.edu.in",
        full_name="Institution Owner",
        phone="",
        status="ACTIVE",
        is_authenticated=True,
        is_platform_admin=False,
        mfa_enabled=True,
    )
    owner_sess = SimpleNamespace(
        id=sid,
        user=owner_user,
        user_id=uid,
        active_tenant_id=tid,
        mfa_verified_at=timezone.now(),
        revoked_at=None,
        expires_at=timezone.now() + timedelta(days=2),
    )
    owner_member = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        user=owner_user,
        user_id=uid,
        scope_level=ScopeLevel.TENANT,
        primary_campus_id=c1,
        primary_department_id=None,
        scoped_campus_ids=[],
        scoped_department_ids=[],
        permission_version=1,
        status="ACTIVE",
        joined_at=None,
        created_at=timezone.now(),
    )
    tenant_obj = SimpleNamespace(
        id=tid,
        name="IIT Alpha",
        slug="iit-alpha",
        institution_type="ENGINEERING_COLLEGE",
        legal_name="IIT Trust",
        registration_identifier="REG",
        gstin=None,
        billing_email="b@iit.edu.in",
        address="Campus",
        state_code="KA",
        timezone="Asia/Kolkata",
        status="ACTIVE",
    )
    owner_rbac = SimpleNamespace(
        roles=("institution_owner",),
        permissions=frozenset(
            {
                "organization.profile.manage",
                "organization.campuses.manage",
                "organization.departments.manage",
                "organization.users.invite",
                "organization.roles.manage",
                "organization.audit.view",
            }
        ),
        requires_mfa=True,
    )
    campus_obj = SimpleNamespace(
        id=c1,
        tenant_id=tid,
        name="Main Campus",
        code="MAIN",
        address="Blr",
        is_default=False,
        status="ACTIVE",
        joined_at=None,
        created_at=timezone.now(),
    )
    dept_obj = SimpleNamespace(
        id=d1,
        tenant_id=tid,
        campus_id=c1,
        name="CSE",
        code="CSE",
        head_membership_id=None,
        status="ACTIVE",
        joined_at=None,
        created_at=timezone.now(),
    )
    custom_role = SimpleNamespace(
        id=rid,
        tenant_id=tid,
        name="Lab Safety Lead",
        slug="lab_safety_lead",
        description="Safety",
        default_scope=ScopeLevel.DEPARTMENT,
        is_system_role=False,
        is_portal_role=False,
        is_active=True,
    )
    staff_user = MagicMock()
    staff_user.id = uuid.uuid4()
    staff_user.email = "fac@iit.edu.in"
    staff_user.full_name = "Faculty"
    staff_user.is_platform_admin = False
    staff_user.mfa_enabled = True
    staff_member = SimpleNamespace(
        id=other_mid,
        tenant_id=tid,
        user=staff_user,
        user_id=staff_user.id,
        scope_level=ScopeLevel.DEPARTMENT,
        primary_campus_id=c1,
        primary_department_id=d1,
        scoped_campus_ids=[str(c1)],
        scoped_department_ids=[str(d1)],
        permission_version=2,
        status="ACTIVE",
        joined_at=None,
        created_at=timezone.now(),
    )

    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = issue_access_jwt(
        user_id=uid, session_id=sid, tenant_id=tid, membership_id=mid, mfa=True
    )

    with (
        patch("apps.core.middleware.tenant_context", _noop_cm),
        patch("apps.core.models.active_tenant_id", return_value=tid),
        patch("apps.organizations.auth.tenant_context", _noop_cm),
        patch("apps.organizations.auth.UserSession.objects.select_related") as m_s,
        patch("apps.organizations.auth.Tenant.objects.filter") as m_t,
        patch("apps.organizations.auth.Membership.objects.filter") as m_m,
        patch("apps.permissions.org_views.tenant_context", _noop_cm),
        patch(
            "apps.permissions.org_views.resolve_subscription_state",
            return_value=None,
        ),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=owner_rbac,
        ),
    ):
        m_s.return_value.filter.return_value.first.return_value = owner_sess
        m_t.return_value.exclude.return_value.first.return_value = tenant_obj
        m_m.return_value.first.return_value = owner_member

        # Profile PATCH & Relationships GET/POST
        with patch(
            "apps.permissions.org_views.update_tenant_profile", return_value=tenant_obj
        ):
            assert (
                client.patch(
                    "/api/v1/organization/profile/",
                    {"name": "IIT Alpha Rev"},
                    format="json",
                ).status_code
                == 200
            )
        with (
            patch(
                "apps.permissions.org_views.InstitutionRelationship.objects.filter"
            ) as m_rf,
            patch(
                "apps.permissions.org_views.create_relationship",
                return_value=SimpleNamespace(
                    id=uuid.uuid4(),
                    tenant_id=tid,
                    related_tenant_id=None,
                    related_institution_name="Partner",
                    relationship_type="RESEARCH_CONSORTIUM",
                    effective_from=None,
                    effective_to=None,
                    status="ACTIVE",
                    notes="",
                    created_at=timezone.now(),
                ),
            ),
        ):
            r_qs = MagicMock()
            r_qs.order_by.return_value = r_qs
            r_qs.__iter__.return_value = iter([])
            r_qs.__len__.return_value = 0
            r_qs.__getitem__.side_effect = lambda s: [][s]
            m_rf.return_value = r_qs
            assert client.get("/api/v1/organization/relationships/").status_code == 200
            assert (
                client.post(
                    "/api/v1/organization/relationships/",
                    {
                        "related_institution_name": "Partner",
                        "relationship_type": "RESEARCH_CONSORTIUM",
                    },
                    format="json",
                ).status_code
                == 201
            )

        # Campus & Department CRUD happy paths
        with (
            patch("apps.permissions.org_views.Campus.objects.filter") as m_cf,
            patch("apps.permissions.org_views.create_campus", return_value=campus_obj),
            patch("apps.permissions.org_views.update_campus", return_value=campus_obj),
            patch("apps.permissions.org_views.delete_campus"),
        ):
            c_qs = MagicMock()
            c_qs.order_by.return_value = c_qs
            c_qs.__iter__.return_value = iter([campus_obj])
            c_qs.__len__.return_value = 1
            c_qs.__getitem__.side_effect = lambda s: [campus_obj][s]
            c_qs.first.return_value = campus_obj
            m_cf.return_value = c_qs
            assert client.get("/api/v1/organization/campuses/").status_code == 200
            assert (
                client.post(
                    "/api/v1/organization/campuses/",
                    {"name": "Main", "code": "MAIN"},
                    format="json",
                ).status_code
                == 201
            )
            assert client.get(f"/api/v1/organization/campuses/{c1}/").status_code == 200
            assert (
                client.patch(
                    f"/api/v1/organization/campuses/{c1}/",
                    {"name": "Main 2"},
                    format="json",
                ).status_code
                == 200
            )
            assert (
                client.delete(f"/api/v1/organization/campuses/{c1}/").status_code == 204
            )

        with (
            patch("apps.permissions.org_views.Department.objects.filter") as m_df,
            patch(
                "apps.permissions.org_views.create_department", return_value=dept_obj
            ),
            patch(
                "apps.permissions.org_views.update_department", return_value=dept_obj
            ),
            patch("apps.permissions.org_views.delete_department"),
        ):
            d_qs = MagicMock()
            d_qs.order_by.return_value = d_qs
            d_qs.filter.return_value = d_qs
            d_qs.__iter__.return_value = iter([dept_obj])
            d_qs.__len__.return_value = 1
            d_qs.__getitem__.side_effect = lambda s: [dept_obj][s]
            d_qs.first.return_value = dept_obj
            m_df.return_value = d_qs
            assert (
                client.get(
                    f"/api/v1/organization/departments/?campus_id={c1}"
                ).status_code
                == 200
            )
            assert (
                client.post(
                    "/api/v1/organization/departments/",
                    {"campus_id": str(c1), "name": "CSE", "code": "CSE"},
                    format="json",
                ).status_code
                == 201
            )
            assert (
                client.get(f"/api/v1/organization/departments/{d1}/").status_code == 200
            )
            assert (
                client.patch(
                    f"/api/v1/organization/departments/{d1}/",
                    {"name": "CSE 2"},
                    format="json",
                ).status_code
                == 200
            )
            assert (
                client.delete(f"/api/v1/organization/departments/{d1}/").status_code
                == 204
            )

        # Invitation GET / Revoke & Roles/Permissions Catalog & Role CRUD
        inv_obj = SimpleNamespace(
            id=uuid.uuid4(),
            tenant_id=tid,
            email="fac@iit.edu.in",
            full_name="Fac",
            intended_role_ids=[str(rid)],
            primary_campus_id=c1,
            primary_department_id=d1,
            invited_by_membership_id=mid,
            status="PENDING",
            expires_at=timezone.now() + timedelta(days=1),
            accepted_at=None,
            created_at=timezone.now(),
        )
        with (
            patch("apps.permissions.org_views.Invitation.objects.filter") as m_if,
            patch("apps.permissions.org_views.revoke_invitation", return_value=inv_obj),
        ):
            i_qs = MagicMock()
            i_qs.order_by.return_value = i_qs
            i_qs.filter.return_value = i_qs
            i_qs.__iter__.return_value = iter([inv_obj])
            i_qs.__len__.return_value = 1
            i_qs.__getitem__.side_effect = lambda s: [inv_obj][s]
            i_qs.first.return_value = inv_obj
            m_if.return_value = i_qs
            assert (
                client.get(
                    "/api/v1/organization/invitations/?status=PENDING"
                ).status_code
                == 200
            )
            assert (
                client.delete(
                    f"/api/v1/organization/invitations/{inv_obj.id}/"
                ).status_code
                == 200
            )

        with patch("apps.permissions.org_views.get_assignable_permissions") as m_gp:
            p_qs = MagicMock()
            p_qs.__iter__.return_value = iter([])
            p_qs.__len__.return_value = 0
            p_qs.__getitem__.side_effect = lambda s: [][s]
            m_gp.return_value = p_qs
            assert client.get("/api/v1/organization/permissions/").status_code == 200

        with (
            patch("apps.permissions.org_views.Role.objects.filter") as m_ro_v,
            patch("apps.permissions.org_views.RolePermission.objects.filter") as m_rp_v,
            patch("apps.permissions.org_views.MembershipRole.objects.filter") as m_mr_v,
            patch(
                "apps.permissions.org_views.create_custom_role",
                return_value=custom_role,
            ),
            patch(
                "apps.permissions.org_views.update_custom_or_system_role",
                return_value=custom_role,
            ),
            patch("apps.permissions.org_views.delete_custom_role"),
        ):
            ro_qs = MagicMock()
            ro_qs.order_by.return_value = [custom_role]
            ro_qs.first.return_value = custom_role
            m_ro_v.return_value = ro_qs
            m_rp_v.return_value.select_related.return_value = []
            m_mr_v.return_value.values_list.return_value = []
            assert client.get("/api/v1/organization/roles/").status_code == 200
            assert (
                client.post(
                    "/api/v1/organization/roles/",
                    {
                        "name": "Safety",
                        "slug": "lab_safety_lead",
                        "default_scope": "DEPARTMENT",
                        "permission_codes": [],
                    },
                    format="json",
                ).status_code
                == 201
            )
            assert client.get(f"/api/v1/organization/roles/{rid}/").status_code == 200
            assert (
                client.patch(
                    f"/api/v1/organization/roles/{rid}/",
                    {"name": "Safety 2"},
                    format="json",
                ).status_code
                == 200
            )
            assert (
                client.delete(f"/api/v1/organization/roles/{rid}/").status_code == 204
            )

        # Membership List / Detail / Patch / Overrides / Reset-MFA
        with (
            patch("apps.permissions.org_views.Membership.objects.filter") as m_m_v,
            patch("apps.permissions.org_views.MembershipRole.objects.filter") as m_mrv2,
            patch(
                "apps.permissions.org_views.MembershipPermission.objects.filter"
            ) as m_mpv2,
            patch("apps.permissions.org_views.Role.objects.filter") as m_rv2,
            patch(
                "apps.permissions.org_views.update_membership_access",
                return_value=staff_member,
            ),
            patch(
                "apps.permissions.org_views.replace_membership_overrides",
                return_value=[],
            ),
            patch(
                "apps.permissions.org_views.lookup_user_memberships",
                return_value=[{"tenant_id": tid, "tenant_status": "ACTIVE"}],
            ),
            patch("apps.permissions.org_views.transaction.atomic", _noop_cm),
            patch(
                "apps.permissions.org_views.User.objects.select_for_update"
            ) as m_u_sfu,
            patch("apps.permissions.org_views.UserSession.objects.filter") as m_usv2,
            patch("apps.permissions.org_views.AuditService.log_tenant_event"),
        ):
            m_u_sfu.return_value.filter.return_value.first.return_value = staff_user
            staff_user.is_platform_admin = False
            mem_qs = MagicMock()
            mem_qs.select_related.return_value = mem_qs
            mem_qs.order_by.return_value = mem_qs
            mem_qs.__iter__.return_value = iter([staff_member])
            mem_qs.__len__.return_value = 1
            mem_qs.__getitem__.side_effect = lambda s: [staff_member][s]

            def _mem_filter(**kwargs: object) -> MagicMock:
                qs_local = MagicMock()
                qs_local.select_related.return_value = qs_local
                qs_local.order_by.return_value = qs_local
                qs_local.__iter__.return_value = iter([staff_member])
                qs_local.__len__.return_value = 1
                qs_local.__getitem__.side_effect = lambda s: [staff_member][s]
                qs_local.first.return_value = (
                    staff_member if "id" in kwargs else owner_member
                )
                return qs_local

            m_m_v.side_effect = _mem_filter
            m_mrv2.return_value.select_related.return_value = []
            m_mrv2.return_value.values_list.return_value = []
            m_mpv2.return_value.select_related.return_value = []
            m_rv2.return_value.values_list.return_value = ["faculty_member"]
            m_usv2.return_value.update.return_value = 1
            staff_member.refresh_from_db = MagicMock()

            assert client.get("/api/v1/organization/memberships/").status_code == 200
            assert (
                client.get(f"/api/v1/organization/memberships/{other_mid}/").status_code
                == 200
            )
            assert (
                client.patch(
                    f"/api/v1/organization/memberships/{other_mid}/",
                    {"scope_level": "CAMPUS"},
                    format="json",
                ).status_code
                == 200
            )
            assert (
                client.put(
                    f"/api/v1/organization/memberships/{other_mid}/overrides/",
                    {"overrides": []},
                    format="json",
                ).status_code
                == 200
            )
            rm_ok = client.post(
                f"/api/v1/organization/memberships/{other_mid}/reset-mfa/",
                {},
                format="json",
            )
            assert rm_ok.status_code == 200 and staff_user.mfa_enabled is False

        with patch("apps.permissions.org_views.AuditLog.objects.for_tenant") as m_al_ok:
            a_qs_ok = MagicMock()
            a_qs_ok.order_by.return_value = a_qs_ok
            a_qs_ok.filter.return_value = a_qs_ok
            a_qs_ok.__iter__.return_value = iter([])
            a_qs_ok.__len__.return_value = 0
            a_qs_ok.__getitem__.side_effect = lambda s: [][s]
            m_al_ok.return_value = a_qs_ok
            assert (
                client.get(
                    "/api/v1/organization/audit-logs/?action=rbac&resource_type=role"
                ).status_code
                == 200
            )

    # Additional role_services happy paths (update, delete, access, overrides)
    with (
        patch("apps.permissions.role_services.active_tenant_id", return_value=tid),
        patch("apps.permissions.role_services.transaction.atomic", _noop_cm),
        patch("apps.permissions.role_services.AuditService.log_tenant_event"),
    ):
        role_m = MagicMock()
        role_m.id = rid
        role_m.slug = "custom_lead"
        role_m.is_portal_role = False
        role_m.is_system_role = False
        perm_ok = SimpleNamespace(
            id=uuid.uuid4(),
            code="labops.assets.view",
            is_platform_only=False,
            module_namespace="labops",
        )
        with (
            patch(
                "apps.permissions.role_services.Permission.objects.filter",
                return_value=[perm_ok],
            ),
            patch(
                "apps.permissions.role_services.RolePermission.objects.filter"
            ) as m_rp3,
            patch("apps.permissions.role_services.bulk_assign_permissions_to_role"),
            patch(
                "apps.permissions.role_services.MembershipRole.objects.filter"
            ) as m_mr3,
            patch("apps.permissions.role_services.Membership.objects.filter") as m_m3,
        ):
            m_mr3.return_value.values_list.return_value = [other_mid]
            m_mr3.return_value.exists.return_value = False
            upd_r = update_custom_or_system_role(
                tenant_id=tid,
                role=role_m,
                name="Custom Lead V2",
                description="Desc",
                default_scope=ScopeLevel.CAMPUS,
                is_active=True,
                permission_codes=["labops.assets.view"],
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert upd_r.name == "Custom Lead V2"
            m_m3.return_value.update.assert_called_once()
            m_rp3.return_value.delete.assert_called()
            delete_custom_role(
                tenant_id=tid, role=role_m, actor_user_id=uid, actor_membership_id=mid
            )
            role_m.delete.assert_called_once()

        # Sole-owner protection raises 409 CONFLICT
        sole_owner_mem = MagicMock()
        sole_owner_mem.id = other_mid
        sole_owner_mem.tenant_id = tid
        sole_owner_mem.status = "ACTIVE"
        sole_owner_mem.scope_level = ScopeLevel.TENANT
        sole_owner_mem.permission_version = 1
        with (
            patch("apps.permissions.role_services.Role.objects.filter") as m_ro5,
            patch(
                "apps.permissions.role_services.MembershipRole.objects.filter"
            ) as m_mr5,
            patch("apps.permissions.role_services.Membership.objects.filter") as m_ms5,
        ):
            m_ro5.return_value.first.return_value = SimpleNamespace(
                id=uuid.uuid4(), slug="institution_owner"
            )
            m_mr5.return_value.exists.return_value = True
            m_mr5.return_value.exclude.return_value.values_list.return_value = []
            m_ms5.return_value.count.return_value = 0
            with pytest.raises(LabOpsAPIError) as exc_sole:
                update_membership_access(
                    tenant_id=tid,
                    membership=sole_owner_mem,
                    status_value="SUSPENDED",
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            assert exc_sole.value.status_code == 409

        # Suspend active member revokes UserSession + replaces overrides cleanly
        susp_mem = MagicMock()
        susp_mem.id = other_mid
        susp_mem.tenant_id = tid
        susp_mem.status = "ACTIVE"
        susp_mem.scope_level = ScopeLevel.DEPARTMENT
        susp_mem.permission_version = 1
        susp_mem.user = SimpleNamespace(id=uuid.uuid4())
        with (
            patch("apps.permissions.role_services.Role.objects.filter") as m_ro4,
            patch(
                "apps.permissions.role_services.MembershipRole.objects.filter"
            ) as m_mr4,
            patch("apps.permissions.role_services.MembershipRole.objects.bulk_create"),
            patch("apps.permissions.role_services.UserSession.objects.filter") as m_us4,
            patch(
                "apps.permissions.role_services.Permission.objects.filter",
                return_value=[perm_ok],
            ),
            patch("apps.permissions.role_services.MembershipPermission.objects.filter"),
            patch("apps.permissions.role_services.Membership.objects.filter") as m_mm_v,
            patch("apps.permissions.role_services.Campus.objects.filter") as m_cm_v,
            patch("apps.permissions.role_services.Department.objects.filter") as m_dm_v,
            patch(
                "apps.permissions.role_services.assign_membership_permission_override",
                return_value=SimpleNamespace(permission=perm_ok, effect="GRANT"),
            ),
        ):
            m_mm_v.return_value.select_for_update.return_value.first.return_value = (
                susp_mem
            )
            m_cm_v.return_value.values_list.return_value = [c1]
            m_dm_v.return_value.values_list.return_value = [(d1, c1)]
            m_ro4.return_value.first.return_value = SimpleNamespace(
                id=uuid.uuid4(), slug="institution_owner"
            )
            m_ro4.return_value.__iter__ = lambda self: iter(
                [SimpleNamespace(id=rid, slug="faculty_member")]
            )
            m_ro4.side_effect = None
            m_mr4.return_value.exists.return_value = False
            # Make Role.objects.filter work both for .first() and list()
            ro_mix = MagicMock()
            ro_mix.first.return_value = None
            ro_mix.__iter__.return_value = iter(
                [SimpleNamespace(id=rid, slug="faculty_member")]
            )
            ro_mix.__len__.return_value = 1
            m_ro4.return_value = ro_mix
            update_membership_access(
                tenant_id=tid,
                membership=susp_mem,
                status_value="SUSPENDED",
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(c1)],
                scoped_department_ids=[str(d1)],
                role_ids=[rid],
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            m_us4.return_value.update.assert_called_once()
            ov_out = replace_membership_overrides(
                tenant_id=tid,
                membership=susp_mem,
                overrides=[
                    {
                        "permission_code": "labops.assets.view",
                        "effect": "GRANT",
                        "reason": "Ok",
                    }
                ],
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert len(ov_out) == 1
        # Extra branch coverage for role_services & org_services errors/conflicts
        with (
            patch("apps.permissions.role_services.Role.objects.filter") as m_dup_r,
            pytest.raises(LabOpsAPIError) as exc_dup_r,
        ):
            m_dup_r.return_value.exists.return_value = True
            create_custom_role(
                tenant_id=tid,
                name="Dup",
                slug="custom_lead",
                permission_codes=[],
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        assert exc_dup_r.value.status_code == 409

    with (
        patch("apps.organizations.org_services.active_tenant_id", return_value=tid),
        patch("apps.organizations.org_services.transaction.atomic", _noop_cm),
        patch("apps.organizations.org_services.assert_entitlement_quota"),
    ):
        # org_services duplicate / reference conflict paths
        with patch("apps.organizations.org_services.Campus.objects.filter") as m_cf_dup:
            m_cf_dup.return_value.exists.return_value = True
            m_cf_dup.return_value.select_for_update.return_value.exists.return_value = (
                True
            )
            with pytest.raises(LabOpsAPIError) as exc_dc:
                create_campus(
                    tenant_id=tid,
                    name="Dup",
                    code="MAIN",
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            assert exc_dc.value.status_code == 409

        in_use_campus = MagicMock()
        in_use_campus.id = c1
        in_use_campus.is_default = False
        with patch(
            "apps.organizations.org_services.Department.objects.filter"
        ) as m_df_use:
            m_df_use.return_value.exists.return_value = True
            with pytest.raises(LabOpsAPIError) as exc_cu:
                delete_campus(
                    tenant_id=tid,
                    campus=in_use_campus,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            assert exc_cu.value.status_code == 409

        with patch(
            "apps.organizations.org_services.Membership.objects.filter"
        ) as m_im_dup:
            m_im_dup.return_value.exclude.return_value.exists.return_value = True
            with pytest.raises(LabOpsAPIError) as exc_di:
                create_invitation(
                    tenant_id=tid,
                    email="existing@iit.edu.in",
                    intended_role_ids=[rid],
                    actor_user_id=uid,
                )
            assert exc_di.value.status_code == 409
