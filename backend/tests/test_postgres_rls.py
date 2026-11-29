"""Real PostgreSQL 16 verification tests (RLS, triggers, FKs, PgBouncer & auth)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from django.db import IntegrityError, connection, connections, transaction
from django.db.utils import DatabaseError, ProgrammingError
from django.test import TransactionTestCase
from django.utils import timezone

from apps.accounts.models import User, UserSession
from apps.audit.models import AuditLog, PlatformAuditLog
from apps.audit.services import AuditService
from apps.core.env_validation import assert_non_bypassrls_runtime_role
from apps.core.models import generate_uuid7
from apps.core.tenancy import (
    TenantContextMissingError,
    active_tenant_id,
    tenant_context,
)
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionRelationship,
    InstitutionRelationshipType,
    InstitutionType,
    Invitation,
    Membership,
    MembershipStatus,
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
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)

pytestmark = pytest.mark.postgres_rls

_TIER3_COUNT_QUERIES = (
    "SELECT COUNT(*) FROM tenants;",
    "SELECT COUNT(*) FROM campuses;",
    "SELECT COUNT(*) FROM departments;",
    "SELECT COUNT(*) FROM memberships;",
    "SELECT COUNT(*) FROM invitations;",
    "SELECT COUNT(*) FROM institution_relationships;",
    "SELECT COUNT(*) FROM roles;",
    "SELECT COUNT(*) FROM role_permissions;",
    "SELECT COUNT(*) FROM membership_roles;",
    "SELECT COUNT(*) FROM membership_permissions;",
    "SELECT COUNT(*) FROM audit_logs;",
)


@pytest.mark.django_db(databases=("default", "platform_admin"))
def test_postgres_btree_gist_extension_and_non_bypassrls_role() -> None:
    """Verify PostgreSQL 16 prerequisites + PgBouncer sequential bleed check."""
    expected_test_db = assert_disposable_postgres_test_environment(
        check_live_db_name=True
    )
    assert_live_connections_are_disposable_test_db(
        connections, expected_test_db_name=expected_test_db
    )

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT extname FROM pg_extension "
            "WHERE extname IN ('btree_gist', 'pgcrypto');"
        )
        assert {row[0] for row in cursor.fetchall()} == {"btree_gist", "pgcrypto"}

        assert_non_bypassrls_runtime_role(cursor)

        cursor.execute(
            """
            SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolbypassrls,
                   has_schema_privilege(rolname, 'public', 'CREATE')
            FROM pg_roles
            WHERE rolname IN ('labops_app', 'labops_migrator', 'labops_platform_admin');
            """
        )
        roles = {
            row[0]: {
                "super": bool(row[1]),
                "createdb": bool(row[2]),
                "createrole": bool(row[3]),
                "bypassrls": bool(row[4]),
                "public_create": bool(row[5]),
            }
            for row in cursor.fetchall()
        }
        assert roles["labops_app"] == {
            "super": False,
            "createdb": False,
            "createrole": False,
            "bypassrls": False,
            "public_create": False,
        }
        assert roles["labops_migrator"]["super"] is False
        assert roles["labops_migrator"]["public_create"] is True
        assert roles["labops_platform_admin"] == {
            "super": False,
            "createdb": False,
            "createrole": False,
            "bypassrls": False,
            "public_create": False,
        }

        # Verify ownership of SECURITY DEFINER and trigger functions
        cursor.execute(
            """
            SELECT proname, pg_get_userbyid(proowner), prosecdef
            FROM pg_proc
            WHERE proname IN (
                'auth_get_user_memberships',
                'auth_lookup_invitation',
                'prevent_immutable_mutation',
                'prevent_platform_permission_in_tenant_rbac'
            );
            """
        )
        funcs = {row[0]: (row[1], bool(row[2])) for row in cursor.fetchall()}
        assert funcs["auth_get_user_memberships"] == ("labops_migrator", True)
        assert funcs["auth_lookup_invitation"] == ("labops_migrator", True)
        assert funcs["prevent_immutable_mutation"] == ("labops_migrator", False)
        assert funcs["prevent_platform_permission_in_tenant_rbac"] == (
            "labops_migrator",
            False,
        )

        # Sequential transaction connection reuse check (no GUC bleed)
        with tenant_context("01937000-0001-7000-8000-000000000001"):
            cursor.execute("SELECT current_setting('app.current_tenant_id', true);")
            assert cursor.fetchone()[0] == "01937000-0001-7000-8000-000000000001"
        with tenant_context("01937000-0001-7000-8000-000000000002"):
            cursor.execute("SELECT current_setting('app.current_tenant_id', true);")
            assert cursor.fetchone()[0] == "01937000-0001-7000-8000-000000000002"

        cursor.execute(
            "SELECT COALESCE(current_setting('app.current_tenant_id', true), '');"
        )
        assert cursor.fetchone()[0] == ""


class TestPostgresRLSIntegration(TransactionTestCase):
    """Multi-connection PostgreSQL 16 RLS, FK, RBAC & immutability tests."""

    databases = ("default", "platform_admin")

    def _fixture_teardown(self) -> None:
        """Clean disposable mutable rows cleanly without TRUNCATE or bypassing triggers.

        `labops_app` deliberately lacks TRUNCATE privilege, and `audit_logs` /
        `platform_audit_logs` enforce immutable BEFORE UPDATE OR DELETE triggers
        (alongside ON DELETE RESTRICT / SET NULL actor integrity), so append-only
        audit anchors and terminated test tenants remain `run_tag`-isolated inside
        the ephemeral `test_` database.
        """
        assert_disposable_postgres_test_environment(check_live_db_name=True)
        if hasattr(self, "_cleanup_state"):
            state = self._cleanup_state
            for tid in (state.get("tenant_b_id"), state.get("tenant_term_id")):
                if tid is None:
                    continue
                with tenant_context(tid):
                    Membership.objects.filter(tenant_id=tid).delete()
                    Department.objects.filter(tenant_id=tid).delete()
                    Campus.objects.filter(tenant_id=tid).delete()
                    Invitation.objects.filter(tenant_id=tid).delete()
                    Role.objects.filter(tenant_id=tid).delete()
            tenant_a_id = state.get("tenant_a_id")
            if tenant_a_id is not None:
                with tenant_context(tenant_a_id):
                    MembershipPermission.objects.filter(tenant_id=tenant_a_id).delete()
                    MembershipRole.objects.filter(tenant_id=tenant_a_id).delete()
                    RolePermission.objects.filter(tenant_id=tenant_a_id).delete()
                    Role.objects.filter(tenant_id=tenant_a_id).delete()
                    InstitutionRelationship.objects.filter(
                        tenant_id=tenant_a_id
                    ).delete()
                    Invitation.objects.filter(tenant_id=tenant_a_id).delete()
            if state.get("plat_perm_id") is not None:
                Permission.objects.filter(id=state["plat_perm_id"]).delete()
            if state.get("perm_id") is not None:
                Permission.objects.filter(id=state["perm_id"]).delete()
            if state.get("bob_id") is not None:
                User.objects.filter(id=state["bob_id"]).delete()
            with platform_admin_db_context():
                Tenant.objects.filter(
                    id__in=[
                        tid
                        for tid in (
                            state.get("tenant_a_id"),
                            state.get("tenant_b_id"),
                            state.get("tenant_term_id"),
                        )
                        if tid is not None
                    ]
                ).update(status=TenantStatus.TERMINATED)

    @pytest.mark.postgres_rls
    @pytest.mark.django_db(databases=("default", "platform_admin"))
    def test_rls_enforces_strict_tenant_isolation_across_phase1_tables(self) -> None:
        """Verify full AC-PLT-01..07 + C-01/H-01..05/M-01..07 on disposable PG 16."""
        expected_test_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            connections, expected_test_db_name=expected_test_db
        )
        self._cleanup_state: dict[str, Any] = {}
        # Use UUIDv7's 48-bit random tail rather than its 32-bit time prefix,
        # which stays constant for ~65.5s across sequential --reuse-db runs.
        run_tag = generate_uuid7().hex[-12:]
        alice = User.objects.create_user(
            f"Alice.Admin.{run_tag}@IITDemo.edu.in",
            "StrongPass12345!",
            full_name="Alice Admin",
        )
        bob = User.objects.create_user(
            f"Bob.Admin.{run_tag}@NITDemo.edu.in",
            "StrongPass12345!",
            full_name="Bob Admin",
        )
        self._cleanup_state["bob_id"] = bob.id
        super_admin = User.objects.create_platform_admin(
            f"root-op-{run_tag}@labops.internal",
            "StrongAdminPass12345!",
            full_name="Platform Operator",
        )
        perm = Permission.objects.create(
            code=f"labops.assets.view.{run_tag}",
            module_namespace=PermissionNamespace.LABOPS,
            resource="assets",
            action="view",
            description="View laboratory assets",
        )
        self._cleanup_state["perm_id"] = perm.id
        plat_perm = Permission.objects.create(
            code=f"platform.tenants.manage.{run_tag}",
            module_namespace=PermissionNamespace.PLATFORM,
            resource="tenants",
            action="manage",
            description="Control plane tenant management",
            is_platform_only=True,
        )
        self._cleanup_state["plat_perm_id"] = plat_perm.id

        with platform_admin_db_context():
            tenant_a = Tenant.objects.create(
                name=f"IIT Alpha {run_tag}",
                slug=f"iit-alpha-{run_tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="IIT Alpha Trust",
                billing_email="bill@alpha.edu.in",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"NIT Beta {run_tag}",
                slug=f"nit-beta-{run_tag}",
                institution_type=InstitutionType.SCIENCE_COLLEGE,
                legal_name="NIT Beta Society",
                billing_email="bill@beta.edu.in",
                status=TenantStatus.ACTIVE,
            )
            tenant_term = Tenant.objects.create(
                name=f"Terminated Gamma {run_tag}",
                slug=f"gamma-term-{run_tag}",
                institution_type=InstitutionType.OTHER,
                legal_name="Gamma",
                billing_email="bill@gamma.edu.in",
                status=TenantStatus.TERMINATED,
            )
            self._cleanup_state["tenant_a_id"] = tenant_a.id
            self._cleanup_state["tenant_b_id"] = tenant_b.id
            self._cleanup_state["tenant_term_id"] = tenant_term.id

        token_hash = f"a{run_tag}".ljust(64, "0")
        term_hash = f"b{run_tag}".ljust(64, "0")
        with tenant_context(tenant_a.id):
            campus_a = Campus.objects.create(
                tenant_id=tenant_a.id, name="Alpha Main", code="MAIN", is_default=True
            )
            campus_a2 = Campus.objects.create(
                tenant_id=tenant_a.id, name="Alpha North", code="NORTH"
            )
            dept_a = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=campus_a.id, name="CS", code="CSE"
            )
            dept_a2 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=campus_a2.id, name="ME", code="MEC"
            )
            member_a = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=alice,
                primary_campus_id=campus_a.id,
                primary_department_id=dept_a.id,
                scope_level=ScopeLevel.TENANT,
            )
            role_a = Role.objects.create(
                tenant_id=tenant_a.id,
                name="Institution Admin",
                slug="institution_admin",
            )
            RolePermission.objects.create(
                tenant_id=tenant_a.id, role_id=role_a.id, permission=perm
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id, membership_id=member_a.id, role_id=role_a.id
            )
            MembershipPermission.objects.create(
                tenant_id=tenant_a.id,
                membership_id=member_a.id,
                permission=perm,
                effect=PermissionOverrideEffect.GRANT,
                reason="Initial bootstrap",
            )
            invite_a = Invitation.objects.create(
                tenant_id=tenant_a.id,
                email=f"newstaff-{run_tag}@alpha.edu.in",
                full_name="New Staff",
                token_hash=token_hash,
                expires_at=timezone.now() + timedelta(hours=72),
            )
            InstitutionRelationship.objects.create(
                tenant_id=tenant_a.id,
                related_tenant=tenant_b,
                related_institution_name="NIT Beta",
                relationship_type=InstitutionRelationshipType.RESEARCH_CONSORTIUM,
            )
            audit_a = AuditService.log_tenant_event(
                tenant_id=tenant_a.id,
                action="role.assigned",
                resource_type="membership",
                resource_id=member_a.id,
                actor_user_id=alice.id,
                changes={"api_key": "raw-api-key", "role": "institution_admin"},
            )
            assert audit_a.changes["api_key"] == "[REDACTED]"

        with tenant_context(tenant_b.id):
            campus_b = Campus.objects.create(
                tenant_id=tenant_b.id, name="Beta Main", code="MAIN", is_default=True
            )
            dept_b = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=campus_b.id, name="EE", code="EEE"
            )
            member_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=bob,
                primary_campus_id=campus_b.id,
                primary_department_id=dept_b.id,
            )
            role_b = Role.objects.create(
                tenant_id=tenant_b.id,
                name="Institution Admin",
                slug="institution_admin",
            )
            assert Campus.objects.count() == 1
            assert Department.objects.count() == 1
            assert Membership.objects.count() == 1
            assert AuditLog.objects.count() == 0
            assert Tenant.objects.count() == 1
            assert Tenant.objects.get().id == tenant_b.id

        # Terminated tenant & revoked membership must be excluded by SECURITY DEFINER
        with tenant_context(tenant_term.id):
            Membership.objects.create(
                tenant_id=tenant_term.id, user=alice, status=MembershipStatus.ACTIVE
            )
            Invitation.objects.create(
                tenant_id=tenant_term.id,
                email=f"t-{run_tag}@gamma.edu.in",
                token_hash=term_hash,
                expires_at=timezone.now() + timedelta(hours=24),
            )
        with tenant_context(tenant_b.id):
            Membership.objects.create(
                tenant_id=tenant_b.id, user=alice, status=MembershipStatus.SUSPENDED
            )

        # Outside tenant_context: ORM raises; raw SQL as labops_app returns 0 rows
        with pytest.raises(TenantContextMissingError):
            Campus.objects.count()

        with connection.cursor() as cursor:
            for query in _TIER3_COUNT_QUERIES:
                cursor.execute(query)
                assert cursor.fetchone()[0] == 0

            # SECURITY DEFINER returns only active memberships on non-TERMINATED tenants
            cursor.execute(
                "SELECT tenant_id FROM auth_get_user_memberships(%s);", [alice.id]
            )
            assert cursor.fetchall() == [(tenant_a.id,)]

            cursor.execute(
                "SELECT invitation_id, tenant_id FROM auth_lookup_invitation(%s);",
                [token_hash],
            )
            assert cursor.fetchall() == [(invite_a.id, tenant_a.id)]

            # Terminated, short, or malformed hashes must return empty set
            cursor.execute(
                "SELECT invitation_id FROM auth_lookup_invitation(%s);", [term_hash]
            )
            assert cursor.fetchall() == []
            cursor.execute(
                "SELECT invitation_id FROM auth_lookup_invitation(%s);", ["short"]
            )
            assert cursor.fetchall() == []

        # RLS blocks cross-tenant INSERT, UPDATE, and DELETE at PostgreSQL layer
        with tenant_context(tenant_a.id):
            with (
                pytest.raises(DatabaseError),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute(
                    """
                    INSERT INTO campuses (
                        id, tenant_id, name, code, address, is_default,
                        status, created_at, updated_at
                    )
                    VALUES (
                        %s, %s, 'Spoof Campus', 'SPOOF', '', false,
                        'ACTIVE', now(), now()
                    );
                    """,
                    [generate_uuid7(), tenant_b.id],
                )
            assert active_tenant_id() == tenant_a.id
            assert not Campus.objects.filter(code="SPOOF").exists()
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_setting('app.current_tenant_id', true);")
                assert cursor.fetchone()[0] == str(tenant_a.id)
                cursor.execute(
                    "UPDATE campuses SET name = 'Tampered' WHERE id = %s;",
                    [campus_b.id],
                )
                assert cursor.rowcount == 0
                cursor.execute("DELETE FROM campuses WHERE id = %s;", [campus_b.id])
                assert cursor.rowcount == 0
        assert active_tenant_id() is None

        # Composite FKs & same-campus constraint block invalid/cross-tenant references
        with tenant_context(tenant_a.id):
            with pytest.raises(IntegrityError), transaction.atomic():
                Department.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=campus_b.id,
                    name="Cross-Tenant Dept",
                    code="XBAD",
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                Department.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=campus_a.id,
                    head_membership_id=member_b.id,
                    name="Cross-Tenant HOD",
                    code="XHOD",
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                Membership.objects.create(
                    tenant_id=tenant_a.id,
                    user=bob,
                    primary_campus_id=campus_a.id,
                    primary_department_id=dept_a2.id,  # M-01 cross-campus dept!
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                Membership.objects.create(
                    tenant_id=tenant_a.id,
                    user=bob,
                    primary_campus_id=None,
                    primary_department_id=dept_a.id,  # M-04 dept without campus!
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                MembershipRole.objects.create(
                    tenant_id=tenant_a.id,
                    membership_id=member_a.id,
                    role_id=role_b.id,
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                MembershipRole.objects.create(
                    tenant_id=tenant_a.id,
                    membership_id=member_b.id,
                    role_id=role_a.id,
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                RolePermission.objects.create(
                    tenant_id=tenant_a.id,
                    role_id=role_b.id,
                    permission=perm,
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                Invitation.objects.create(
                    tenant_id=tenant_a.id,
                    email="cross@alpha.edu.in",
                    token_hash=f"c{run_tag}".ljust(64, "2"),
                    primary_campus_id=campus_b.id,
                    expires_at=timezone.now() + timedelta(hours=12),
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                AuditLog.objects.create(
                    tenant_id=tenant_a.id,
                    actor_membership_id=member_b.id,
                    action="bad.member",
                    resource_type="membership",
                )
            assert active_tenant_id() == tenant_a.id
            assert not Department.objects.filter(code__in=["XBAD", "XHOD"]).exists()
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_setting('app.current_tenant_id', true);")
                assert cursor.fetchone()[0] == str(tenant_a.id)
            post_rollback_campus = Campus.objects.create(
                tenant_id=tenant_a.id,
                name="Alpha South",
                code="SOUTH",
            )
            assert Campus.objects.filter(id=post_rollback_campus.id).exists()
        assert active_tenant_id() is None

        # H-04 database trigger blocks raw SQL insert of platform.* into tenant RBAC
        with tenant_context(tenant_a.id):
            with (
                pytest.raises(IntegrityError),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute(
                    """
                    INSERT INTO role_permissions
                        (id, tenant_id, role_id, permission_id, created_at)
                    VALUES (%s, %s, %s, %s, now());
                    """,
                    [generate_uuid7(), tenant_a.id, role_a.id, plat_perm.id],
                )
            with (
                pytest.raises(IntegrityError),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute(
                    """
                    INSERT INTO membership_permissions (
                        id, tenant_id, membership_id, permission_id,
                        effect, reason, created_at
                    )
                    VALUES (%s, %s, %s, %s, 'GRANT', 'hack', now());
                    """,
                    [generate_uuid7(), tenant_a.id, member_a.id, plat_perm.id],
                )
            assert active_tenant_id() == tenant_a.id
        assert active_tenant_id() is None

        # Audit immutability & C-01 / platform control-plane isolation
        with tenant_context(tenant_a.id):
            with (
                pytest.raises(ProgrammingError),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute("UPDATE audit_logs SET action = 'tampered';")
            with (
                pytest.raises(ProgrammingError),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute("DELETE FROM audit_logs;")
            assert active_tenant_id() == tenant_a.id
            assert AuditLog.objects.filter(
                id=audit_a.id, action="role.assigned"
            ).exists()
        assert active_tenant_id() is None

        with connection.cursor() as cursor, pytest.raises(ProgrammingError):
            cursor.execute("SELECT COUNT(*) FROM platform_audit_logs;")

        with platform_admin_db_context():
            plat_entry = AuditService.log_platform_event(
                actor_user_id=super_admin.id,
                target_tenant_id=tenant_a.id,
                action="tenant.verified",
                reason="PG16 CI integration test",
                metadata={"api_key": "secret-leak", "totp": "654321"},
            )
            fetched = PlatformAuditLog.objects.get(id=plat_entry.id)
            assert fetched.metadata["api_key"] == "[REDACTED]"
            assert fetched.metadata["totp"] == "[REDACTED]"

            with connections["platform_admin"].cursor() as pcur:
                with pytest.raises(DatabaseError):
                    pcur.execute(
                        "UPDATE platform_audit_logs SET reason = 'bad' WHERE id = %s;",
                        [plat_entry.id],
                    )
                with pytest.raises(DatabaseError):
                    pcur.execute(
                        "DELETE FROM platform_audit_logs WHERE id = %s;",
                        [plat_entry.id],
                    )

        # M-04 Invitation expiry & InstitutionRelationship constraints
        with tenant_context(tenant_a.id):
            with pytest.raises(IntegrityError), transaction.atomic():
                Invitation.objects.create(
                    tenant_id=tenant_a.id,
                    email="expired@alpha.edu.in",
                    token_hash=f"e{run_tag}".ljust(64, "3"),
                    expires_at=timezone.now() - timedelta(minutes=5),
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                InstitutionRelationship.objects.create(
                    tenant_id=tenant_a.id,
                    related_tenant=tenant_a,
                    related_institution_name="Self Loop",
                    relationship_type=InstitutionRelationshipType.RESEARCH_CONSORTIUM,
                )
            assert active_tenant_id() == tenant_a.id
            valid_rel = InstitutionRelationship.objects.create(
                tenant_id=tenant_a.id,
                related_institution_name="Verified Post-Rollback Partner",
                relationship_type=InstitutionRelationshipType.RESEARCH_CONSORTIUM,
            )
            assert InstitutionRelationship.objects.filter(id=valid_rel.id).exists()
        assert active_tenant_id() is None

        # Case-insensitive email uniqueness + session expiry CHECK
        with pytest.raises(IntegrityError):
            User.objects.create_user(
                f"alice.admin.{run_tag}@iitdemo.edu.in",
                "AnotherStrong123!",
                full_name="Duplicate Email",
            )

        now = timezone.now()
        with pytest.raises(IntegrityError):
            UserSession.objects.create(
                user=alice,
                token_family_id=generate_uuid7(),
                refresh_token_hash=f"r{run_tag}".ljust(64, "1"),
                expires_at=now - timedelta(minutes=1),
            )
