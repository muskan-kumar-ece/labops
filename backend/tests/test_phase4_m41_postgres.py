"""Real PG 16 integration, RLS, composite-FK & quota tests for M4.1."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from django.db import IntegrityError, connection, connections, transaction
from django.db.utils import DatabaseError
from django.test import TransactionTestCase

from apps.accounts.models import User
from apps.core.exceptions import (
    QuotaExceededError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.core.quotas import (
    assert_entitlement_quota,
    clear_entitlement_usage_counters,
    register_entitlement_usage_counter,
)
from apps.core.tenancy import tenant_context
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionType,
    Membership,
    Tenant,
    TenantStatus,
)
from apps.researchops.models import (
    ResearchProject,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.selectors import (
    get_research_project_summary,
    list_linkable_research_projects,
    require_linkable_research_project,
)
from apps.subscriptions.models import EntitlementKey, SubscriptionStatus
from apps.subscriptions.services import provision_subscription_for_tenant
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)


@pytest.mark.postgres_rls
class TestPhase4M41PostgresIntegration(TransactionTestCase):
    """Verify M4.1 minimal ResearchProject RLS, FKs & Layer-0 quotas on PG 16."""

    databases = ("default", "platform_admin")

    def _fixture_teardown(self) -> None:
        clear_entitlement_usage_counters()
        assert_disposable_postgres_test_environment(check_live_db_name=True)
        tenant_ids = getattr(self, "_cleanup_tenants", [])
        if tenant_ids:
            with platform_admin_db_context():
                Tenant.objects.filter(id__in=tenant_ids).update(
                    status=TenantStatus.TERMINATED
                )
        for conn in connections.all():
            conn.close()

    def test_m41_research_project_rls_composite_fks_selectors_and_quotas(self) -> None:
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            connections, expected_test_db_name=expected_db
        )
        self._cleanup_tenants: list[uuid.UUID] = []

        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            tenant_a = Tenant.objects.create(
                name=f"M41 Alpha {tag}",
                slug=f"m41-alpha-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Alpha Trust",
                billing_email=f"alpha-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M41 Beta {tag}",
                slug=f"m41-beta-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Beta Trust",
                billing_email=f"beta-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])

        user_a = User.objects.create_user(
            email=f"pi-a-{tag}@labops.internal",
            password="M41UserPass!2026",
            full_name="PI Alpha",
        )
        user_b = User.objects.create_user(
            email=f"pi-b-{tag}@labops.internal",
            password="M41UserPass!2026",
            full_name="PI Beta",
        )

        # 1. Verify FORCE RLS active on research_projects & fail-closed zero rows
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT c.relrowsecurity, c.relforcerowsecurity
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relname = 'research_projects';
                """
            )
            assert cursor.fetchone() == (True, True)
            cursor.execute("SELECT COUNT(*) FROM research_projects;")
            assert cursor.fetchone()[0] == 0

        with tenant_context(tenant_a.id):
            campus_a1 = Campus.objects.create(
                tenant_id=tenant_a.id, name="Main", code="MAIN", is_default=True
            )
            campus_a2 = Campus.objects.create(
                tenant_id=tenant_a.id, name="North", code="NORTH", is_default=False
            )
            dept_a = Department.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a1.id,
                name="Physics",
                code="PHY",
            )
            member_a = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=user_a,
                primary_campus_id=campus_a1.id,
                primary_department_id=dept_a.id,
            )
            proj_active = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a1.id,
                department_id=dept_a.id,
                project_code="RES-2026-100",
                title="Laser Interferometry",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=member_a.id,
                created_by_membership_id=member_a.id,
                start_date=date(2026, 12, 1),
                expected_end_date=date(2027, 3, 1),
                status=ResearchProjectStatus.APPROVED,
            )
            proj_draft = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a1.id,
                department_id=dept_a.id,
                project_code="RES-2026-101",
                title="Draft Student Effort",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                created_by_membership_id=member_a.id,
                status=ResearchProjectStatus.DRAFT,
            )

            # Composite FK (tenant_id, campus_id, department_id) rejects campus mismatch
            with (
                pytest.raises((IntegrityError, DatabaseError)),
                transaction.atomic(),
            ):
                ResearchProject.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=campus_a2.id,
                    department_id=dept_a.id,
                    project_code="RES-BAD-CAMPUS",
                    title="Cross-Campus Invalid",
                    project_type=ResearchProjectType.FACULTY_RESEARCH,
                    created_by_membership_id=member_a.id,
                )

            # Unique (tenant_id, project_code) blocks duplicates inside tenant_a
            with (
                pytest.raises((IntegrityError, DatabaseError)),
                transaction.atomic(),
            ):
                ResearchProject.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=campus_a1.id,
                    department_id=dept_a.id,
                    project_code="RES-2026-100",
                    title="Duplicate Code",
                    project_type=ResearchProjectType.INNOVATION,
                    created_by_membership_id=member_a.id,
                )

            # Check constraint rejects expected_end_date < start_date at DB level
            with (
                pytest.raises((IntegrityError, DatabaseError)),
                transaction.atomic(),
            ):
                ResearchProject.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=campus_a1.id,
                    department_id=dept_a.id,
                    project_code="RES-BAD-DATES",
                    title="Bad Dates",
                    project_type=ResearchProjectType.INNOVATION,
                    created_by_membership_id=member_a.id,
                    start_date=date(2026, 12, 10),
                    expected_end_date=date(2026, 12, 1),
                )

            # Selectors enforce active state inside tenant A
            summary = get_research_project_summary(
                tenant_id=tenant_a.id, project_id=proj_active.id
            )
            assert summary is not None and summary.project_code == "RES-2026-100"
            linked = require_linkable_research_project(
                tenant_id=tenant_a.id, project_id=proj_active.id
            )
            assert linked.id == proj_active.id
            assert list_linkable_research_projects(tenant_id=tenant_a.id) == (linked,)
            with pytest.raises(ValidationDomainError, match="DRAFT"):
                require_linkable_research_project(
                    tenant_id=tenant_a.id, project_id=proj_draft.id
                )

        # 2. Tenant B isolation: zero cross-tenant reads/writes/selectors, code reusable
        with tenant_context(tenant_b.id):
            campus_b = Campus.objects.create(
                tenant_id=tenant_b.id, name="Beta Main", code="MAIN", is_default=True
            )
            dept_b = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=campus_b.id, name="Chem", code="CHE"
            )
            member_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=user_b,
                primary_campus_id=campus_b.id,
                primary_department_id=dept_b.id,
            )
            assert (
                get_research_project_summary(
                    tenant_id=tenant_b.id, project_id=proj_active.id
                )
                is None
            )
            with pytest.raises(ResourceNotFoundDomainError):
                require_linkable_research_project(
                    tenant_id=tenant_b.id, project_id=proj_active.id
                )
            with (
                pytest.raises((IntegrityError, DatabaseError)),
                transaction.atomic(),
            ):
                ResearchProject.objects.create(
                    tenant_id=tenant_b.id,
                    campus_id=campus_b.id,
                    department_id=dept_b.id,
                    project_code="RES-CROSS-TENANT-DEPT",
                    title="Cross-Tenant FK Injection",
                    project_type=ResearchProjectType.FACULTY_RESEARCH,
                    created_by_membership_id=member_a.id,
                )

            proj_b = ResearchProject.objects.create(
                tenant_id=tenant_b.id,
                campus_id=campus_b.id,
                department_id=dept_b.id,
                project_code="RES-2026-100",
                title="Same Code Different Tenant",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                created_by_membership_id=member_b.id,
                status=ResearchProjectStatus.IN_PROGRESS,
            )
            assert proj_b.project_code == "RES-2026-100"
            assert ResearchProject.objects.count() == 1

            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE research_projects SET title = 'Hacked' WHERE id = %s;",
                    [str(proj_active.id)],
                )
                assert cursor.rowcount == 0
                cursor.execute(
                    "DELETE FROM research_projects WHERE id = %s;",
                    [str(proj_active.id)],
                )
                assert cursor.rowcount == 0

        # 3. End-to-end Layer-0 quota usage registry w/ DatabaseCommercialQuotaProvider
        provision_subscription_for_tenant(
            tenant_id=tenant_a.id,
            initial_status=SubscriptionStatus.ACTIVE,
            limits_override={
                EntitlementKey.MAX_ASSETS: 2,
                EntitlementKey.MAX_RESEARCH_PROJECTS: 3,
            },
        )
        register_entitlement_usage_counter(
            EntitlementKey.MAX_ASSETS,
            lambda *, tenant_id: 2 if tenant_id == tenant_a.id else 0,
        )
        with (
            tenant_context(tenant_a.id),
            transaction.atomic(),
            pytest.raises(QuotaExceededError, match="max_assets"),
        ):
            assert_entitlement_quota(
                tenant_id=tenant_a.id,
                entitlement_key=EntitlementKey.MAX_ASSETS,
                requested_delta=1,
                lock_for_update=True,
            )
        with tenant_context(tenant_a.id), transaction.atomic():
            assert_entitlement_quota(
                tenant_id=tenant_a.id,
                entitlement_key=EntitlementKey.MAX_ASSETS,
                requested_delta=0,
                verify_within_limit=True,
                lock_for_update=True,
            )

        # Registered counter + PG advisory xact lock serialize concurrent quota races
        register_entitlement_usage_counter(
            EntitlementKey.MAX_RESEARCH_PROJECTS,
            lambda *, tenant_id: ResearchProject.objects.for_tenant(tenant_id).count(),
        )

        def _race_project(idx: int) -> str:
            try:
                with tenant_context(tenant_a.id):
                    assert_entitlement_quota(
                        tenant_id=tenant_a.id,
                        entitlement_key=EntitlementKey.MAX_RESEARCH_PROJECTS,
                        requested_delta=1,
                        lock_for_update=True,
                    )
                    ResearchProject.objects.create(
                        tenant_id=tenant_a.id,
                        campus_id=campus_a1.id,
                        department_id=dept_a.id,
                        project_code=f"RES-RACE-{idx}",
                        title=f"Concurrent Quota Project {idx}",
                        project_type=ResearchProjectType.FACULTY_RESEARCH,
                        created_by_membership_id=member_a.id,
                    )
                return "OK"
            except QuotaExceededError:
                return "QUOTA"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_race_project, 1)
            f2 = pool.submit(_race_project, 2)
            assert sorted([f1.result(), f2.result()]) == ["OK", "QUOTA"]
        with tenant_context(tenant_a.id):
            assert ResearchProject.objects.for_tenant(tenant_a.id).count() == 3
