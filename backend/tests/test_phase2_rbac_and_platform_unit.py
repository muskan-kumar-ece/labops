"""Offline Phase-2 unit tests for RBAC catalog, ScopeResolver & Control Plane."""

from __future__ import annotations

import importlib
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache
from django.db.migrations.loader import MigrationLoader
from django.test import RequestFactory, override_settings
from rest_framework.request import Request

from apps.core.exceptions import LabOpsAPIError, PermissionDeniedDomainError
from apps.core.middleware import bind_verified_request_context
from apps.organizations.models import ScopeLevel
from apps.permissions.catalog import (
    CANONICAL_PERMISSIONS,
    DEFAULT_ROLE_DEFINITIONS,
    MANDATORY_MFA_ROLE_SLUGS,
    PROPOSED_PERMISSIONS_GOV_015,
)
from apps.permissions.evaluator import (
    PlatformAdminMFARequired,
    ScopeResolver,
    check_mfa_gate_for_context,
    evaluate_membership_rbac,
    get_assignable_permissions,
)
from apps.platform_admin.services import admin_reset_user_mfa, onboard_tenant

pytestmark = pytest.mark.unit


def test_canonical_rbac_catalog_separates_platform_and_gov015_proposed() -> None:
    canon_codes = {p.code for p in CANONICAL_PERMISSIONS}
    proposed_codes = {p.code for p in PROPOSED_PERMISSIONS_GOV_015}
    assert canon_codes.isdisjoint(proposed_codes)
    assert "platform.tenants.manage" in canon_codes
    assert "organization.users.invite" in canon_codes
    assert "organization.users.view" in proposed_codes
    assert "platform.support.manage" in proposed_codes

    # All 15 active roles + 1 inactive student_portal_user
    active_roles = [r for r in DEFAULT_ROLE_DEFINITIONS if r.is_active]
    inactive_roles = [r for r in DEFAULT_ROLE_DEFINITIONS if not r.is_active]
    assert len(active_roles) == 15
    assert [r.slug for r in inactive_roles] == ["student_portal_user"]
    assert inactive_roles[0].is_portal_role is True
    for r in DEFAULT_ROLE_DEFINITIONS:
        assert all(not code.startswith("platform.") for code in r.permission_codes)

    with patch("apps.permissions.evaluator.Permission.objects") as mock_perm_mgr:
        mock_qs = MagicMock()
        mock_qs.exclude.return_value = mock_qs
        mock_qs.order_by.return_value = []
        mock_perm_mgr.filter.return_value = mock_qs
        get_assignable_permissions(include_proposed=False)
        # Verify GOV-015 proposed codes filtered out when disabled
        exclude_calls = [str(c) for c in mock_qs.exclude.call_args_list]
        assert any("code__in" in c for c in exclude_calls)


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
def test_evaluate_membership_rbac_union_grant_deny_and_version_invalidation() -> None:
    cache.clear()
    tid = uuid.uuid4()
    mid = uuid.uuid4()
    r1_id = uuid.uuid4()
    membership = SimpleNamespace(id=mid, tenant_id=tid, permission_version=1)

    with (
        patch("apps.permissions.evaluator.MembershipRole.objects.filter") as m_mr,
        patch("apps.permissions.evaluator.Role.objects.filter") as m_r,
        patch("apps.permissions.models.RolePermission.objects.filter") as m_rp,
        patch("apps.permissions.evaluator.MembershipPermission.objects.filter") as m_mp,
    ):
        m_mr.return_value.values_list.return_value = [r1_id]
        m_r.return_value = [
            SimpleNamespace(id=r1_id, slug="lab_manager", is_active=True)
        ]
        m_rp.return_value.values_list.return_value = [
            "labops.assets.view",
            "labops.assets.create",
            "labops.assets.delete",
        ]
        m_mp.return_value.select_related.return_value = [
            SimpleNamespace(
                permission=SimpleNamespace(code="labops.bookings.approve"),
                effect="GRANT",
            ),
            SimpleNamespace(
                permission=SimpleNamespace(code="labops.assets.delete"),
                effect="DENY",
            ),
        ]

        evaluated = evaluate_membership_rbac(membership)  # type: ignore[arg-type]
        assert evaluated.roles == ("lab_manager",)
        assert evaluated.requires_mfa is False
        assert evaluated.permissions == frozenset(
            {
                "labops.assets.view",
                "labops.assets.create",
                "labops.bookings.approve",
            }
        )

        # Second call with same permission_version uses cache (no DB calls)
        m_mr.reset_mock()
        cached_hit = evaluate_membership_rbac(membership)  # type: ignore[arg-type]
        assert cached_hit.permissions == evaluated.permissions
        m_mr.assert_not_called()

        # Bumping permission_version misses old cache key immediately
        membership.permission_version = 2
        evaluate_membership_rbac(membership)  # type: ignore[arg-type]
        m_mr.assert_called_once()


def test_scope_resolver_enforces_tenant_campus_department_owned_ceilings() -> None:
    mid = uuid.uuid4()
    c1 = uuid.uuid4()
    c2 = uuid.uuid4()
    d1 = uuid.uuid4()

    tenant_scope = ScopeResolver(
        SimpleNamespace(  # type: ignore[arg-type]
            id=mid,
            scope_level=ScopeLevel.TENANT,
            scoped_campus_ids=[],
            scoped_department_ids=[],
            primary_campus_id=None,
            primary_department_id=None,
        )
    )
    assert tenant_scope.allows_location(campus_id=c2, owner_membership_id=uuid.uuid4())

    campus_scope = ScopeResolver(
        SimpleNamespace(  # type: ignore[arg-type]
            id=mid,
            scope_level=ScopeLevel.CAMPUS,
            scoped_campus_ids=[str(c1)],
            scoped_department_ids=[],
            primary_campus_id=c1,
            primary_department_id=None,
        )
    )
    assert campus_scope.allows_location(campus_id=c1) is True
    assert campus_scope.allows_location(campus_id=c2) is False
    mock_qs = MagicMock()
    campus_scope.filter_queryset(mock_qs)
    mock_qs.filter.assert_called_with(campus_id__in=(str(c1),))

    dept_scope = ScopeResolver(
        SimpleNamespace(  # type: ignore[arg-type]
            id=mid,
            scope_level=ScopeLevel.DEPARTMENT,
            scoped_campus_ids=[],
            scoped_department_ids=[],
            primary_campus_id=c1,
            primary_department_id=d1,
        )
    )
    assert dept_scope.allows_location(department_id=d1) is True
    assert dept_scope.allows_location(department_id=uuid.uuid4()) is False

    owned_scope = ScopeResolver(
        SimpleNamespace(  # type: ignore[arg-type]
            id=mid,
            scope_level=ScopeLevel.OWNED_ONLY,
            scoped_campus_ids=[],
            scoped_department_ids=[],
            primary_campus_id=None,
            primary_department_id=None,
        )
    )
    assert owned_scope.allows_location(owner_membership_id=mid) is True
    assert owned_scope.allows_location(owner_membership_id=uuid.uuid4()) is False


def test_mandatory_mfa_gate_and_platform_admin_permission() -> None:
    assert set(MANDATORY_MFA_ROLE_SLUGS) == {
        "institution_owner",
        "institution_admin",
        "university_admin",
    }
    ctx = SimpleNamespace(
        membership=SimpleNamespace(id=uuid.uuid4(), status="ACTIVE"),
        user=SimpleNamespace(is_platform_admin=False, mfa_enabled=False),
        mfa_verified=False,
    )
    with patch(
        "apps.permissions.evaluator.evaluate_membership_rbac",
        return_value=SimpleNamespace(
            roles=("institution_owner",),
            permissions=frozenset(),
            requires_mfa=True,
        ),
    ):
        with pytest.raises(LabOpsAPIError) as exc_info:
            check_mfa_gate_for_context(ctx)  # type: ignore[arg-type]
        assert exc_info.value.status_code == 403
        assert exc_info.value.get_codes() == "MFA_ENROLLMENT_REQUIRED"

    # PlatformAdminMFARequired rejects regular users & unverified admins
    rf = RequestFactory()
    perm_cls = PlatformAdminMFARequired()

    raw_normal = rf.get("/api/v1/platform/tenants/")
    bind_verified_request_context(
        raw_normal,
        tenant_id=None,
        user=SimpleNamespace(
            is_authenticated=True,
            status="ACTIVE",
            is_platform_admin=False,
            mfa_enabled=True,
        ),
        mfa_verified=True,
    )
    with pytest.raises(PermissionDeniedDomainError):
        perm_cls.has_permission(Request(raw_normal), MagicMock())

    raw_unverified_admin = rf.get("/api/v1/platform/tenants/")
    bind_verified_request_context(
        raw_unverified_admin,
        tenant_id=None,
        user=SimpleNamespace(
            is_authenticated=True,
            status="ACTIVE",
            is_platform_admin=True,
            mfa_enabled=False,
        ),
        mfa_verified=False,
    )
    with pytest.raises(LabOpsAPIError) as exc_mfa:
        perm_cls.has_permission(Request(raw_unverified_admin), MagicMock())
    assert exc_mfa.value.get_codes() == "MFA_ENROLLMENT_REQUIRED"

    raw_ok_admin = rf.get("/api/v1/platform/tenants/")
    bind_verified_request_context(
        raw_ok_admin,
        tenant_id=None,
        user=SimpleNamespace(
            is_authenticated=True,
            status="ACTIVE",
            is_platform_admin=True,
            mfa_enabled=True,
        ),
        mfa_verified=True,
    )
    assert perm_cls.has_permission(Request(raw_ok_admin), MagicMock()) is True


def test_platform_control_plane_requires_reason_and_validates_slug() -> None:
    with pytest.raises(LabOpsAPIError):
        onboard_tenant(
            actor_user_id=uuid.uuid4(),
            name="Bad Org",
            slug="bad slug!",
            institution_type="ENGINEERING_COLLEGE",
            legal_name="Bad Org Trust",
            billing_email="b@org.edu",
            owner_email="o@org.edu",
            owner_full_name="Owner",
            reason="Initial onboarding",
        )
    with pytest.raises(LabOpsAPIError):
        admin_reset_user_mfa(
            actor_user_id=uuid.uuid4(),
            target_user_id=uuid.uuid4(),
            reason="  ",
        )


def test_phase2_migrations_exist_and_are_reversible() -> None:
    loader = MigrationLoader(connection=None, load=False)
    loader.load_disk()
    loader.build_graph()
    assert loader.graph is not None
    acc_0003 = loader.get_migration("accounts", "0003_phase2_admin_user_mfa_grants")
    perm_0005 = loader.get_migration("permissions", "0005_seed_canonical_permissions")
    assert acc_0003.replaces == []
    assert all(getattr(op, "reversible", True) for op in acc_0003.operations)
    assert all(getattr(op, "reversible", True) for op in perm_0005.operations)

    # Verify permissions 0005 forward/reverse SQL/ORM hooks exist cleanly
    perm_mod = importlib.import_module(
        "apps.permissions.migrations.0005_seed_canonical_permissions"
    )
    assert callable(getattr(perm_mod, "_seed_canonical_permissions", None))
    assert callable(getattr(perm_mod, "_unseed_canonical_permissions", None))


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
def test_evaluator_permissions_seed_command_and_migration_idempotency() -> None:
    import importlib
    from io import StringIO

    from django.core.management import call_command
    from django.utils import timezone

    from apps.permissions.evaluator import (
        TenantWorkspaceMemberRequired,
        require_tenant_permissions,
    )

    cache.clear()
    rf = RequestFactory()
    tid = uuid.uuid4()
    mid = uuid.uuid4()
    member = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status="ACTIVE",
        scope_level=ScopeLevel.DEPARTMENT,
        primary_campus_id=None,
        primary_department_id=uuid.uuid4(),
        scoped_campus_ids=[],
        scoped_department_ids=[],
        permission_version=1,
    )
    user = SimpleNamespace(
        id=uuid.uuid4(),
        is_authenticated=True,
        status="ACTIVE",
        is_platform_admin=False,
        mfa_enabled=True,
    )

    # TenantWorkspaceMemberRequired blocks missing context / suspended membership
    raw_no_ctx = rf.get("/api/v1/organization/profile/")
    assert (
        TenantWorkspaceMemberRequired().has_permission(Request(raw_no_ctx), MagicMock())
        is False
    )

    raw_susp = rf.get("/api/v1/organization/profile/")
    bind_verified_request_context(
        raw_susp,
        tenant_id=tid,
        user=user,
        session=SimpleNamespace(id=uuid.uuid4(), mfa_verified_at=timezone.now()),
        membership=SimpleNamespace(id=mid, status="SUSPENDED"),  # type: ignore[arg-type]
        mfa_verified=True,
    )
    assert (
        TenantWorkspaceMemberRequired().has_permission(Request(raw_susp), MagicMock())
        is False
    )

    # require_tenant_permissions checks read/write perms & binds labops_rbac / scope
    perm_guard = require_tenant_permissions(
        read=("organization.profile.manage", "labops.assets.view"),
        write=("organization.profile.manage",),
    )()
    raw_ok = rf.post("/api/v1/organization/profile/")
    bind_verified_request_context(
        raw_ok,
        tenant_id=tid,
        user=user,
        session=SimpleNamespace(id=uuid.uuid4(), mfa_verified_at=timezone.now()),
        membership=member,  # type: ignore[arg-type]
        mfa_verified=True,
    )
    with (
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=SimpleNamespace(
                roles=("faculty_member",),
                permissions=frozenset({"labops.assets.view"}),
                requires_mfa=False,
            ),
        ),
        pytest.raises(PermissionDeniedDomainError),
    ):
        perm_guard.has_permission(Request(raw_ok), MagicMock())

    with patch(
        "apps.permissions.evaluator.evaluate_membership_rbac",
        return_value=SimpleNamespace(
            roles=("institution_admin",),
            permissions=frozenset({"organization.profile.manage"}),
            requires_mfa=False,
        ),
    ):
        drf_req = Request(raw_ok)
        assert perm_guard.has_permission(drf_req, MagicMock()) is True
        assert isinstance(drf_req.labops_scope, ScopeResolver)  # type: ignore[attr-defined]

    # ScopeResolver empty-scope & allows_object guards
    empty_campus = ScopeResolver(
        SimpleNamespace(
            id=mid,
            scope_level=ScopeLevel.CAMPUS,
            scoped_campus_ids=[],
            scoped_department_ids=[],
            primary_campus_id=None,
            primary_department_id=None,
        )  # type: ignore[arg-type]
    )
    qs_mock = MagicMock()
    empty_campus.filter_queryset(qs_mock)
    qs_mock.none.assert_called_once()
    assert empty_campus.allows_object(SimpleNamespace(campus_id=uuid.uuid4())) is False  # type: ignore[arg-type]

    # seed_rbac_catalog management command & 0005 forward/reverse idempotency
    with (
        patch(
            "apps.permissions.role_services.ensure_permissions_catalog_seeded",
            return_value=142,
        ) as m_seed,
    ):
        out = StringIO()
        call_command("seed_rbac_catalog", "--include-proposed", stdout=out)
        m_seed.assert_called_once_with(include_proposed=True)
        assert "142" in out.getvalue()

    perm_mod = importlib.import_module(
        "apps.permissions.migrations.0005_seed_canonical_permissions"
    )
    fake_perm_model = MagicMock()
    fake_perm_model.objects.using.return_value.values_list.return_value = []
    fake_apps = MagicMock()
    fake_apps.get_model.return_value = fake_perm_model
    fake_schema = SimpleNamespace(connection=SimpleNamespace(alias="default"))
    perm_mod._seed_canonical_permissions(fake_apps, fake_schema)
    fake_perm_model.objects.using.return_value.bulk_create.assert_called_once()
    perm_mod._unseed_canonical_permissions(fake_apps, fake_schema)
    fake_perm_model.objects.using.return_value.filter.return_value.delete.assert_called_once()

    # P2-PUSH-H02: PostgreSQL FORCE RLS unseed creates/drops temp policies safely
    executed_sql: list[str] = []
    pg_cursor = MagicMock()
    pg_cursor.__enter__ = lambda self: self
    pg_cursor.__exit__ = lambda *a: False
    pg_cursor.execute.side_effect = lambda sql, params=None: executed_sql.append(sql)
    pg_schema = SimpleNamespace(
        connection=SimpleNamespace(
            alias="default", vendor="postgresql", cursor=lambda: pg_cursor
        )
    )
    perm_mod._unseed_canonical_permissions(fake_apps, pg_schema)
    assert any("CREATE POLICY _tmp_migrator_unseed_rp" in s for s in executed_sql)
    assert any("CREATE POLICY _tmp_migrator_unseed_mp" in s for s in executed_sql)
    assert any("DELETE FROM role_permissions" in s for s in executed_sql)
    assert any("DELETE FROM membership_permissions" in s for s in executed_sql)
    assert executed_sql[-2].startswith("DROP POLICY IF EXISTS _tmp_migrator_unseed_mp")
    assert executed_sql[-1].startswith("DROP POLICY IF EXISTS _tmp_migrator_unseed_rp")

    # Additional ScopeResolver & cache fallback checks
    dept_scope = ScopeResolver(
        SimpleNamespace(
            id=mid,
            scope_level=ScopeLevel.DEPARTMENT,
            scoped_campus_ids=[],
            scoped_department_ids=[str(member.primary_department_id)],
            primary_campus_id=None,
            primary_department_id=member.primary_department_id,
        )  # type: ignore[arg-type]
    )
    qs_d = MagicMock()
    dept_scope.filter_queryset(qs_d)
    qs_d.filter.assert_called_with(
        department_id__in=(str(member.primary_department_id),)
    )
    assert (
        dept_scope.allows_object(
            SimpleNamespace(campus_id=None, department_id=member.primary_department_id)  # type: ignore[arg-type]
        )
        is True
    )
    owned_scope = ScopeResolver(
        SimpleNamespace(
            id=mid,
            scope_level=ScopeLevel.OWNED_ONLY,
            scoped_campus_ids=[],
            scoped_department_ids=[],
            primary_campus_id=None,
            primary_department_id=None,
        )  # type: ignore[arg-type]
    )
    qs_o = MagicMock()
    owned_scope.filter_queryset(qs_o)
    qs_o.filter.assert_called_once()


def test_platform_control_plane_services_and_views_offline() -> None:
    from contextlib import contextmanager
    from datetime import timedelta

    from django.utils import timezone
    from rest_framework.test import APIClient

    from apps.accounts.auth_crypto import ACCESS_COOKIE_NAME, issue_access_jwt
    from apps.core.exceptions import ResourceNotFoundDomainError, ValidationDomainError
    from apps.platform_admin.services import update_tenant_status

    @contextmanager
    def _noop_cm(*args: object, **kwargs: object):
        yield

    tid = uuid.uuid4()
    admin_uid = uuid.uuid4()
    sid = uuid.uuid4()
    cid = uuid.uuid4()

    # Service validations: bad timezone -> ValidationDomainError (400)
    with pytest.raises(ValidationDomainError):
        onboard_tenant(
            actor_user_id=admin_uid,
            name="Bad TZ Org",
            slug="bad-tz-org",
            institution_type="ENGINEERING_COLLEGE",
            legal_name="Bad TZ Org",
            billing_email="b@org.edu",
            owner_email="o@org.edu",
            owner_full_name="Owner",
            timezone_name="Mars/Olympus",
            reason="Test invalid tz",
        )

    tenant_obj = MagicMock()
    tenant_obj.id = tid
    tenant_obj.name = "Alpha Tech"
    tenant_obj.slug = "alpha-tech"
    tenant_obj.institution_type = "ENGINEERING_COLLEGE"
    tenant_obj.legal_name = "Alpha Trust"
    tenant_obj.registration_identifier = "REG-1"
    tenant_obj.gstin = None
    tenant_obj.billing_email = "bill@alpha.edu"
    tenant_obj.address = "Bengaluru"
    tenant_obj.state_code = "KA"
    tenant_obj.timezone = "Asia/Kolkata"
    tenant_obj.status = "PILOT"
    tenant_obj.created_at = timezone.now()
    tenant_obj.updated_at = timezone.now()

    campus_obj = SimpleNamespace(id=cid, name="Main Campus", code="MAIN")
    inv_obj = SimpleNamespace(
        id=uuid.uuid4(),
        email="owner@alpha.edu",
        expires_at=timezone.now(),
    )

    with (
        patch("apps.platform_admin.services.platform_admin_db_context", _noop_cm),
        patch("apps.platform_admin.services.tenant_context", _noop_cm),
        patch("apps.platform_admin.services.transaction.atomic", _noop_cm),
        patch("apps.platform_admin.services.assert_platform_permission"),
        patch("apps.platform_admin.services.Tenant.objects.filter") as m_tf,
        patch(
            "apps.platform_admin.services.Tenant.objects.create",
            return_value=tenant_obj,
        ),
        patch(
            "apps.platform_admin.services.Campus.objects.create",
            return_value=campus_obj,
        ),
        patch(
            "apps.platform_admin.services.seed_tenant_default_roles",
            return_value=SimpleNamespace(
                roles_by_slug={"institution_owner": SimpleNamespace(id=uuid.uuid4())},
                owner_role=SimpleNamespace(id=uuid.uuid4()),
            ),
        ),
        patch(
            "apps.platform_admin.services.Invitation.objects.create",
            return_value=inv_obj,
        ),
        patch("apps.platform_admin.services.AuditService.log_platform_event"),
        patch("apps.platform_admin.services.AuditService.log_tenant_event"),
        patch("apps.platform_admin.services.provision_subscription_for_tenant"),
        patch("apps.platform_admin.services.OutboxService.publish"),
    ):
        m_tf.return_value.exists.return_value = False
        onb_res = onboard_tenant(
            actor_user_id=admin_uid,
            name="Alpha Tech",
            slug="alpha-tech",
            institution_type="ENGINEERING_COLLEGE",
            legal_name="Alpha Trust",
            billing_email="bill@alpha.edu",
            owner_email="owner@alpha.edu",
            owner_full_name="Owner Alpha",
            reason="Pilot rollout",
        )
        assert onb_res.seeded_roles_count == 1

    # update_tenant_status revokes active sessions on SUSPENDED and validates timezone
    with (
        patch("apps.platform_admin.services.platform_admin_db_context", _noop_cm),
        patch("apps.platform_admin.services.transaction.atomic", _noop_cm),
        patch("apps.platform_admin.services.transaction.on_commit"),
        patch("apps.platform_admin.services.assert_platform_permission"),
        patch("apps.platform_admin.services.invalidate_subscription_cache"),
        patch("apps.platform_admin.services.Tenant.objects.select_for_update") as m_ts,
        patch("apps.platform_admin.services.UserSession.objects.filter") as m_usf,
        patch("apps.platform_admin.services.AuditService.log_platform_event"),
    ):
        m_ts.return_value.filter.return_value.first.return_value = tenant_obj
        m_usf.return_value.update.return_value = 3
        updated = update_tenant_status(
            actor_user_id=admin_uid,
            tenant_id=tid,
            new_status="SUSPENDED",
            timezone_name="UTC",
            reason="Suspension test",
        )
        assert updated.status == "SUSPENDED"
        m_usf.return_value.update.assert_called_once()

        with pytest.raises(ValidationDomainError):
            update_tenant_status(
                actor_user_id=admin_uid,
                tenant_id=tid,
                timezone_name="Not/ATimezone",
                reason="Bad tz update",
            )

        m_ts.return_value.filter.return_value.first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError):
            update_tenant_status(
                actor_user_id=admin_uid, tenant_id=tid, reason="Missing"
            )

    # admin_reset_user_mfa happy path
    target_u = MagicMock()
    target_u.id = uuid.uuid4()
    target_u.is_platform_admin = False
    with (
        patch("apps.platform_admin.services.platform_admin_db_context", _noop_cm),
        patch("apps.platform_admin.services.transaction.atomic", _noop_cm),
        patch("apps.platform_admin.services.transaction.on_commit"),
        patch("apps.platform_admin.services.assert_platform_permission"),
        patch("apps.platform_admin.services.User.objects.using") as m_u_using,
        patch("apps.platform_admin.services.UserSession.objects.filter") as m_usf2,
        patch("apps.platform_admin.services.AuditService.log_platform_event"),
    ):
        u_sel = m_u_using.return_value.select_for_update.return_value
        u_sel.filter.return_value.first.return_value = target_u
        m_usf2.return_value.update.return_value = 2
        assert (
            admin_reset_user_mfa(
                actor_user_id=admin_uid, target_user_id=target_u.id, reason="Lost phone"
            )
            == 2
        )
        assert target_u.mfa_enabled is False

        # Peer platform admin MFA reset blocked
        peer_admin = MagicMock()
        peer_admin.id = uuid.uuid4()
        peer_admin.is_platform_admin = True
        u_sel.filter.return_value.first.return_value = peer_admin
        with pytest.raises(PermissionDeniedDomainError):
            admin_reset_user_mfa(
                actor_user_id=admin_uid,
                target_user_id=peer_admin.id,
                reason="Peer reset attempt",
            )

    # HTTP views under /api/v1/platform/
    admin_user = SimpleNamespace(
        id=admin_uid,
        email="root@labops.internal",
        status="ACTIVE",
        is_authenticated=True,
        is_platform_admin=True,
        mfa_enabled=True,
    )
    admin_sess = SimpleNamespace(
        id=sid,
        user=admin_user,
        user_id=admin_uid,
        active_tenant_id=None,
        mfa_verified_at=timezone.now(),
        revoked_at=None,
        expires_at=timezone.now() + timedelta(days=1),
    )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = issue_access_jwt(
        user_id=admin_uid, session_id=sid, tenant_id=None, membership_id=None, mfa=True
    )

    with (
        patch("apps.organizations.auth.UserSession.objects.select_related") as m_mw_us,
        patch(
            "apps.permissions.evaluator.evaluate_platform_rbac",
            return_value=frozenset(
                {
                    "platform.tenants.manage",
                    "platform.subscriptions.manage",
                    "platform.billing.verify",
                    "platform.audit.view",
                }
            ),
        ),
        patch("apps.platform_admin.views.platform_admin_db_context", _noop_cm),
        patch("apps.platform_admin.views.tenant_context", _noop_cm),
    ):
        m_mw_us.return_value.filter.return_value.first.return_value = admin_sess

        # GET /platform/tenants/
        with patch("apps.platform_admin.views.Tenant.objects.all") as m_t_all:
            qs = MagicMock()
            qs.order_by.return_value = qs
            qs.filter.return_value = qs
            qs.__iter__.return_value = iter([tenant_obj])
            qs.__len__.return_value = 1
            qs.__getitem__.side_effect = lambda s: [tenant_obj][s]
            m_t_all.return_value = qs
            list_res = client.get("/api/v1/platform/tenants/?status=PILOT&search=alpha")
            assert list_res.status_code == 200

        # POST /platform/tenants/ in production hides accept_path!
        mock_onboard_result = SimpleNamespace(
            tenant=tenant_obj,
            default_campus=campus_obj,
            seeded_roles_count=16,
            owner_invitation=inv_obj,
            raw_invite_token="raw_secret_token_" + "x" * 20,
        )
        with (
            patch(
                "apps.platform_admin.views.onboard_tenant",
                return_value=mock_onboard_result,
            ),
            override_settings(
                LABOPS_ENVIRONMENT="production", LABOPS_STRICT_ENV_VALIDATION=True
            ),
        ):
            prod_post = client.post(
                "/api/v1/platform/tenants/",
                {
                    "name": "Alpha Tech",
                    "slug": "alpha-tech",
                    "institution_type": "ENGINEERING_COLLEGE",
                    "legal_name": "Alpha Trust",
                    "billing_email": "bill@alpha.edu",
                    "owner_email": "owner@alpha.edu",
                    "owner_full_name": "Owner Alpha",
                    "reason": "Production rollout",
                },
                format="json",
            )
            assert prod_post.status_code == 201
            assert "accept_path" not in prod_post.json()["owner_invitation"]

        # GET /platform/tenants/<id>/ uses .count() even when members slice [:25]
        with (
            patch("apps.platform_admin.views.Tenant.objects.filter") as m_td_f,
            patch("apps.platform_admin.views.Campus.objects.filter") as m_cd_f,
            patch("apps.platform_admin.views.Membership.objects.filter") as m_md_f,
        ):
            m_td_f.return_value.first.return_value = tenant_obj
            m_cd_f.return_value.count.return_value = 2
            m_md_f.return_value.count.return_value = 42
            m_md_f.return_value.select_related.return_value.order_by.return_value = []
            det_res = client.get(f"/api/v1/platform/tenants/{tid}/")
            assert det_res.status_code == 200
            assert det_res.json()["metrics"]["member_count"] == 42

        # GET /platform/audit-logs/?target_tenant_id=bad returns 400 VALIDATION_ERROR
        bad_audit = client.get("/api/v1/platform/audit-logs/?target_tenant_id=not-uuid")
        assert bad_audit.status_code == 400
        assert bad_audit.json()["error"]["code"] == "VALIDATION_ERROR"

        with patch("apps.platform_admin.views.PlatformAuditLog.objects.all") as m_pal:
            a_qs = MagicMock()
            a_qs.order_by.return_value = a_qs
            a_qs.filter.return_value = a_qs
            a_qs.__iter__.return_value = iter([])
            a_qs.__len__.return_value = 0
            a_qs.__getitem__.side_effect = lambda s: [][s]
            m_pal.return_value = a_qs
            ok_audit = client.get(
                f"/api/v1/platform/audit-logs/?target_tenant_id={tid}&action=tenant"
            )
            assert ok_audit.status_code == 200

        with patch("apps.platform_admin.views.admin_reset_user_mfa", return_value=1):
            rmfa = client.post(
                f"/api/v1/platform/users/{target_u.id}/reset-mfa/",
                {"reason": "Support verified identity"},
                format="json",
            )
            assert rmfa.status_code == 200 and rmfa.json()["revoked_sessions"] == 1

        with patch(
            "apps.platform_admin.views.update_tenant_status", return_value=tenant_obj
        ):
            patch_t = client.patch(
                f"/api/v1/platform/tenants/{tid}/",
                {"status": "ACTIVE", "reason": "Promote from pilot"},
                format="json",
            )
            assert patch_t.status_code == 200

    # Extra error/compensation coverage for platform_admin.services
    with (
        patch("apps.platform_admin.services.platform_admin_db_context", _noop_cm),
        patch("apps.platform_admin.services.tenant_context", _noop_cm),
        patch("apps.platform_admin.services.transaction.atomic", _noop_cm),
        patch("apps.platform_admin.services.assert_platform_permission"),
        patch("apps.platform_admin.services.Tenant.objects.filter") as m_dup_t,
    ):
        m_dup_t.return_value.exists.return_value = True
        with pytest.raises(LabOpsAPIError) as exc_dup:
            onboard_tenant(
                actor_user_id=admin_uid,
                name="Dup Org",
                slug="alpha-tech",
                institution_type="ENGINEERING_COLLEGE",
                legal_name="Dup",
                billing_email="b@dup.edu",
                owner_email="o@dup.edu",
                owner_full_name="Owner",
                reason="Dup slug test",
            )
        assert exc_dup.value.status_code == 409

    # Compensation rollback when post-provision bootstrap raises
    with (
        patch("apps.platform_admin.services.platform_admin_db_context", _noop_cm),
        patch("apps.platform_admin.services.tenant_context", _noop_cm),
        patch("apps.platform_admin.services.transaction.atomic", _noop_cm),
        patch("apps.platform_admin.services.assert_platform_permission"),
        patch("apps.platform_admin.services.Tenant.objects.filter") as m_tf_comp,
        patch(
            "apps.platform_admin.services.Tenant.objects.create",
            return_value=tenant_obj,
        ),
        patch(
            "apps.platform_admin.services.Campus.objects.create",
            side_effect=RuntimeError("boom"),
        ),
        patch("apps.platform_admin.services.AuditService.log_platform_event"),
    ):
        m_tf_comp.return_value.exists.return_value = False
        with pytest.raises(RuntimeError):
            onboard_tenant(
                actor_user_id=admin_uid,
                name="Alpha Tech",
                slug="alpha-tech-2",
                institution_type="ENGINEERING_COLLEGE",
                legal_name="Alpha Trust",
                billing_email="bill@alpha.edu",
                owner_email="owner@alpha.edu",
                owner_full_name="Owner",
                reason="Compensate test",
            )
        m_tf_comp.return_value.update.assert_called_once()

    with (
        patch("apps.platform_admin.services.platform_admin_db_context", _noop_cm),
        patch("apps.platform_admin.services.transaction.atomic", _noop_cm),
        patch("apps.platform_admin.services.transaction.on_commit"),
        patch("apps.platform_admin.services.assert_platform_permission"),
        patch("apps.platform_admin.services.User.objects.using") as m_miss_u,
    ):
        m_miss_u.return_value.select_for_update.return_value.filter.return_value = (
            MagicMock(first=MagicMock(return_value=None))
        )
        with pytest.raises(ResourceNotFoundDomainError):
            admin_reset_user_mfa(
                actor_user_id=admin_uid, target_user_id=uuid.uuid4(), reason="Missing"
            )
