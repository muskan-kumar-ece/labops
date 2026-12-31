"""M6.8 Phase-6 formal acceptance, hardening & cross-milestone regression suite."""

from __future__ import annotations

import uuid
from contextlib import ExitStack
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.conf import settings
from django.core import mail
from django.db.migrations.loader import MigrationLoader
from freezegun import freeze_time

from apps.accounts.models import UserStatus
from apps.core.exceptions import QuotaExceededError, ValidationDomainError
from apps.core.models import generate_uuid7
from apps.core.quotas import SubscriptionAccessState
from apps.core.tenancy import tenant_context
from apps.industryops.enums import (
    CollaborationOutcomeType,
    CompanyStatus,
    MouStatus,
    SponsoredProjectStatus,
    StudentInternshipStatus,
)
from apps.industryops.exceptions import (
    GovernanceBlockerError as IndustryOpsGovernanceBlockerError,
)
from apps.industryops.models import (
    CollaborationOutcome,
    Company,
    MouAgreement,
    SponsoredProject,
)
from apps.industryops.quota_guards import count_billable_companies
from apps.industryops.serializers import IndustryOpsStudentSelectorSerializer
from apps.industryops.services import (
    INTERNSHIP_MANAGE_PERMISSIONS,
    OUTCOME_WRITE_PERMISSIONS,
    SPONSORED_PROJECT_MANAGE_PERMISSIONS,
    InlineResearchProjectCreateInput,
    assert_gov024_internship_onboarding_cleared,
    create_internship_application,
    create_sponsored_project,
    create_student_internship,
    outcome_recorded_idempotency_key,
    sponsored_project_cancelled_idempotency_key,
    sponsored_project_completed_idempotency_key,
    sponsored_project_created_idempotency_key,
    update_collaboration_outcome,
)
from apps.industryops.services.outcomes import (
    _normalize_outcome_description,
    _normalize_outcome_title,
    _normalize_outcome_type,
    _validate_achieved_date,
)
from apps.industryops.services.sponsored_projects import (
    _build_telemetry_outbox_payload,
)
from apps.industryops.tasks import (
    run_daily_internship_deadline_sweep_task,
    run_daily_mou_expiry_sweep_task,
)
from apps.notifications.services import handle_outbox_event_for_notifications
from apps.organizations.models import MembershipStatus, ScopeLevel
from apps.outbox.models import OutboxEvent
from apps.permissions.catalog import CANONICAL_PERMISSIONS, PROPOSED_PERMISSIONS_GOV_015
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import (
    PatentStatus,
    PublicationType,
    ResearchProjectStatus,
    ResearchProjectType,
    VerificationStatus,
)
from apps.researchops.quota_guards import resolve_project_entitlement_key
from apps.researchops.selectors import (
    PatentSummary,
    PublicationSummary,
    ResearchProjectSummary,
)
from apps.researchops.services import InnovationProjectInput
from apps.subscriptions.models import SubscriptionStatus

pytestmark = pytest.mark.unit


def _make_scope(
    *,
    scope_level: str,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
) -> ScopeResolver:
    membership = SimpleNamespace(
        id=membership_id,
        tenant_id=tenant_id,
        status=MembershipStatus.ACTIVE,
        scope_level=scope_level,
        scoped_campus_ids=[],
        scoped_department_ids=[],
        primary_campus_id=None,
        primary_department_id=None,
        user=SimpleNamespace(full_name="M6.8 Verifier", status=UserStatus.ACTIVE),
        employee_code="M68-001",
    )
    return ScopeResolver(membership)  # type: ignore[arg-type]


def _fake_qs(rows: list[object]) -> MagicMock:
    qs = MagicMock()
    qs.filter.return_value = qs
    qs.exclude.return_value = qs
    qs.select_related.return_value = qs
    qs.only.return_value = qs
    qs.order_by.return_value = qs
    qs.values_list.return_value = rows
    qs.first.return_value = rows[0] if rows else None
    qs.exists.return_value = bool(rows)
    qs.__iter__.side_effect = lambda: iter(rows)
    return qs


def _patch_offline_db(stack: ExitStack) -> None:
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    stack.enter_context(patch("apps.core.tenancy.connection", mock_conn))
    stack.enter_context(patch("apps.core.tenancy.transaction.atomic"))


def test_m68_governance_catalog_migrations_and_celery_beat_wiring() -> None:
    """Verify M6.8 governance baselines, 0001-0006 chain & Celery Beat schedule."""
    assert len(CANONICAL_PERMISSIONS) == 52
    industryops_codes = {
        p.code for p in CANONICAL_PERMISSIONS if p.namespace == "industryops"
    }
    assert industryops_codes == {
        "industryops.companies.view",
        "industryops.companies.manage",
        "industryops.mous.manage",
        "industryops.internships.manage",
        "industryops.sponsored_projects.manage",
        "industryops.visits.manage",
        "industryops.outcomes.manage",
    }
    assert settings.LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS is False
    assert all(p.is_proposed_gov_015 for p in PROPOSED_PERMISSIONS_GOV_015)

    loader = MigrationLoader(None, ignore_no_migrations=True)
    ind_nodes = sorted(key[1] for key in loader.graph.nodes if key[0] == "industryops")
    assert ind_nodes == [
        "0001_initial",
        "0002_industryops_constraints_rls_and_triggers",
        "0003_mou_predecessor_and_org_scope",
        "0004_student_internship_offered_default",
        "0005_sponsored_project_org_scope",
        "0006_collaboration_outcome_org_scope",
    ]

    beat = settings.CELERY_BEAT_SCHEDULE
    assert beat["industryops-daily-mou-expiry"]["task"] == (
        "industryops.run_daily_mou_expiry_sweep"
    )
    assert beat["industryops-daily-mou-expiry"]["options"]["queue"] == "scheduled"
    assert beat["industryops-daily-internship-deadlines"]["task"] == (
        "industryops.run_daily_internship_deadline_sweep"
    )
    assert beat["industryops-daily-internship-deadlines"]["options"]["queue"] == (
        "scheduled"
    )

    with (
        patch(
            "apps.industryops.tasks.run_daily_mou_expiry_sweep",
            return_value={"processed": 3, "alerts": 2},
        ) as mock_mou,
        patch(
            "apps.industryops.tasks.run_daily_internship_deadline_sweep",
            return_value={"processed": 4, "alerts": 1},
        ) as mock_int,
    ):
        assert run_daily_mou_expiry_sweep_task() == {"processed": 3, "alerts": 2}
        assert run_daily_internship_deadline_sweep_task() == {
            "processed": 4,
            "alerts": 1,
        }
        mock_mou.assert_called_once_with()
        mock_int.assert_called_once_with()


def test_m68_gov024_gov004_and_a4_telemetry_confidentiality_gates() -> None:
    """Assert pending GOV-024/004/003 gates, 9-field selector & zero-PII telemetry."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)

    # 1. Selector exposes strictly 9 allowlisted fields with zero contact PII
    selector_fields = set(IndustryOpsStudentSelectorSerializer().fields.keys())
    assert selector_fields == {
        "id",
        "roll_number",
        "full_name",
        "campus_id",
        "department_id",
        "program",
        "current_semester",
        "graduation_year",
        "status",
    }

    # 2. GOV-024 fail-closed across direct check, nomination & onboarding
    with pytest.raises(IndustryOpsGovernanceBlockerError) as exc_info:
        assert_gov024_internship_onboarding_cleared(
            operation_label="M6.8 formal verification"
        )
    assert exc_info.value.error_code == "GOVERNANCE_POLICY_PENDING"

    with ExitStack() as stack:
        _patch_offline_db(stack)
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch("apps.industryops.services.internships.require_writable_subscription")
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.internships.require_active_membership",
                return_value=SimpleNamespace(
                    id=mid, tenant_id=tid, status=MembershipStatus.ACTIVE
                ),
            )
        )
        with pytest.raises(IndustryOpsGovernanceBlockerError):
            create_internship_application(
                tenant_id=tid,
                opportunity_id=generate_uuid7(),
                student_profile_id=generate_uuid7(),
                recorded_by_membership_id=mid,
                scope=scope,
                caller_permissions=frozenset(INTERNSHIP_MANAGE_PERMISSIONS),
                actor_user_id=uid,
            )
        with pytest.raises(IndustryOpsGovernanceBlockerError):
            create_student_internship(
                tenant_id=tid,
                student_profile_id=generate_uuid7(),
                company_id=generate_uuid7(),
                role_title="Embedded Intern",
                start_date=date(2026, 12, 20),
                scope=scope,
                caller_permissions=frozenset(INTERNSHIP_MANAGE_PERMISSIONS),
                actor_user_id=uid,
                actor_membership_id=mid,
                status=StudentInternshipStatus.OFFERED,
            )

    # 3. GOV-003 billable company counting excludes INACTIVE partners
    with ExitStack() as stack:
        _patch_offline_db(stack)
        stack.enter_context(tenant_context(tid))
        mock_for_tenant = stack.enter_context(
            patch("apps.industryops.quota_guards.Company.objects.for_tenant")
        )
        mock_qs = MagicMock()
        mock_qs.filter.return_value = mock_qs
        mock_qs.count.return_value = 3
        mock_for_tenant.return_value = mock_qs
        assert count_billable_companies(tenant_id=tid) == 3
        filter_kwargs = mock_qs.filter.call_args.kwargs
        assert set(filter_kwargs["status__in"]) == {
            CompanyStatus.PROSPECT,
            CompanyStatus.ACTIVE,
        }
        assert CompanyStatus.INACTIVE not in filter_kwargs["status__in"]

    # 4. GOV-004 P7.2 Stage 2: PROPOSED inline INNOVATION enforces dedicated
    #    max_innovation_projects (fails closed via QuotaExceededError; zero fallback)
    assert (
        resolve_project_entitlement_key(ResearchProjectType.INNOVATION)
        == "max_innovation_projects"
    )
    with ExitStack() as stack:
        _patch_offline_db(stack)
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch(
                "apps.industryops.services.sponsored_projects.require_writable_subscription"
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.sponsored_projects.require_active_membership",
                return_value=SimpleNamespace(
                    id=mid, tenant_id=tid, status=MembershipStatus.ACTIVE
                ),
            )
        )
        stack.enter_context(
            patch("apps.industryops.services.sponsored_projects.transaction.atomic")
        )
        stack.enter_context(
            patch("apps.researchops.services.projects.transaction.atomic")
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.projects.require_writable_subscription",
                return_value=None,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=SimpleNamespace(
                    id=mid, tenant_id=tid, status=MembershipStatus.ACTIVE
                ),
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.projects.require_active_department",
                return_value=SimpleNamespace(id=d1, tenant_id=tid, campus_id=c1),
            )
        )
        mock_rp_mgr = stack.enter_context(
            patch("apps.researchops.services.projects.ResearchProject.objects")
        )
        (
            mock_rp_mgr.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value
        ) = False
        stack.enter_context(
            patch(
                "apps.industryops.services.access.Campus.objects.for_tenant",
                return_value=_fake_qs([SimpleNamespace(id=c1, tenant_id=tid)]),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.access.Department.objects.for_tenant",
                return_value=_fake_qs(
                    [SimpleNamespace(id=d1, tenant_id=tid, campus_id=c1)]
                ),
            )
        )
        mock_quota = stack.enter_context(
            patch(
                "apps.researchops.services.projects.assert_research_project_quota",
                side_effect=QuotaExceededError("Innovation quota exhausted."),
            )
        )
        with pytest.raises(QuotaExceededError) as gov4_exc:
            create_sponsored_project(
                tenant_id=tid,
                company_id=generate_uuid7(),
                title="GOV-004 Innovation Sponsorship Guard",
                sponsorship_amount_paise=150_000_00,
                actor_user_id=uid,
                actor_membership_id=mid,
                scope=scope,
                caller_permissions=frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS),
                status=SponsoredProjectStatus.PROPOSED,
                campus_id=c1,
                department_id=d1,
                create_research_project=InlineResearchProjectCreateInput(
                    department_id=d1,
                    campus_id=c1,
                    project_code="INNOV-M68-01",
                    title="Edge Innovation Prototype",
                    project_type=ResearchProjectType.INNOVATION,
                    initial_status=ResearchProjectStatus.PROPOSED,
                    innovation=InnovationProjectInput(
                        problem_statement="Real-time lab edge sensing.",
                        trl_level=3,
                        incubation_stage="IDEATION",
                        target_sector="Industrial IoT",
                    ),
                ),
            )
        assert gov4_exc.value.status_code == 403
        mock_quota.assert_called_once_with(
            tenant_id=tid,
            project_type=ResearchProjectType.INNOVATION,
            target_status=ResearchProjectStatus.PROPOSED,
            requested_delta=1,
            lock_for_update=True,
        )

    # 5. M6-PO-10-F3 telemetry-only outbox events omit financials/PII & emit zero alerts
    sp_obj = SponsoredProject(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=generate_uuid7(),
        campus_id=c1,
        department_id=d1,
        title="Confidential Telemetry Check",
        sponsorship_amount_paise=99_999_00,
        status=SponsoredProjectStatus.ACTIVE,
        managed_by_membership_id=mid,
    )
    sp_payload = _build_telemetry_outbox_payload(sp_obj)
    for forbidden in (
        "sponsorship_amount_paise",
        "9999900",
        "email",
        "phone",
        "roll_number",
        "s3_key",
    ):
        assert forbidden not in str(sp_payload)
    assert sp_payload["recipient_membership_ids"] == []

    mail.outbox.clear()
    for ev_type, key in (
        (
            "industryops.sponsored_project.created",
            sponsored_project_created_idempotency_key(sp_obj.id),
        ),
        (
            "industryops.sponsored_project.completed",
            sponsored_project_completed_idempotency_key(sp_obj.id),
        ),
        (
            "industryops.sponsored_project.cancelled",
            sponsored_project_cancelled_idempotency_key(sp_obj.id),
        ),
        (
            "industryops.outcome.recorded",
            outcome_recorded_idempotency_key(generate_uuid7()),
        ),
    ):
        event = OutboxEvent(
            id=generate_uuid7(),
            tenant_id=tid,
            event_type=ev_type,
            aggregate_type="industryops_telemetry",
            aggregate_id=sp_obj.id,
            idempotency_key=key,
            payload={"data": sp_payload},
        )
        handle_outbox_event_for_notifications(event)
    assert len(mail.outbox) == 0


def test_m68_outcomes_patch_field_company_link_and_scope_inheritance() -> None:
    """Exercise outcomes PATCH normalizers, edits, company switch & scope."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    comp1, comp2 = generate_uuid7(), generate_uuid7()
    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    perms = frozenset(OUTCOME_WRITE_PERMISSIONS)
    actor = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )

    with pytest.raises(ValidationDomainError):
        _normalize_outcome_type(123)
    with pytest.raises(ValidationDomainError):
        _normalize_outcome_type("UNKNOWN_TYPE")
    with pytest.raises(ValidationDomainError):
        _normalize_outcome_title(999)
    with pytest.raises(ValidationDomainError):
        _normalize_outcome_title("   ")
    with pytest.raises(ValidationDomainError):
        _normalize_outcome_title("x" * 225)
    assert _normalize_outcome_description(None) == ""
    with pytest.raises(ValidationDomainError):
        _normalize_outcome_description(42)
    with pytest.raises(ValidationDomainError):
        _validate_achieved_date(
            tenant_id=tid,
            raw_date="2026-12-15",
            now=None,
            as_of_date=date(2026, 12, 20),
        )

    now_ts = datetime(2026, 12, 18, 11, 30, tzinfo=UTC)
    existing = CollaborationOutcome(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp1,
        campus_id=None,
        department_id=None,
        outcome_type=CollaborationOutcomeType.OTHER,
        title="Initial EV Outcome",
        description="Baseline bench note.",
        achieved_date=date(2026, 12, 10),
        recorded_by_membership_id=mid,
    )
    existing.created_at = now_ts
    existing.updated_at = now_ts

    comp2_obj = Company(
        id=comp2,
        tenant_id=tid,
        name="Gamma Systems",
        status=CompanyStatus.ACTIVE,
        owner_membership_id=mid,
    )
    rp_d1 = ResearchProjectSummary(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=c1,
        department_id=d1,
        project_code="RP-M68-01",
        title="Smart Grid Core",
        project_type=ResearchProjectType.FACULTY_RESEARCH,
        status=ResearchProjectStatus.APPROVED,
    )
    pub_d1 = PublicationSummary(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=c1,
        department_id=d1,
        research_project_id=rp_d1.id,
        title="Grid Sync Journal",
        publication_type=PublicationType.JOURNAL,
        venue_name="IEEE Power",
        doi="10.1109/M68.2026.01",
        publication_year=2026,
        verification_status=VerificationStatus.VERIFIED,
    )
    pat_d1 = PatentSummary(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=c1,
        department_id=d1,
        research_project_id=rp_d1.id,
        title="Grid Inverter Patent",
        application_number="IN2026M68001",
        patent_number="",
        jurisdiction="IN",
        status=PatentStatus.FILED,
        verification_status=VerificationStatus.VERIFIED,
    )
    sp_d1 = SponsoredProject(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp2,
        campus_id=c1,
        department_id=d1,
        title="NextGen Grid Grant",
        sponsorship_amount_paise=400_000_00,
        status=SponsoredProjectStatus.ACTIVE,
        managed_by_membership_id=mid,
    )
    mou_c1 = MouAgreement(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp2,
        campus_id=c1,
        department_id=None,
        status=MouStatus.ACTIVE,
        end_date=date(2027, 12, 31),
        created_by_membership_id=mid,
    )

    with ExitStack() as stack:
        _patch_offline_db(stack)
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch("apps.industryops.services.outcomes.transaction.atomic")
        )
        stack.enter_context(
            patch("apps.industryops.services.outcomes.require_writable_subscription")
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.require_active_membership",
                return_value=actor,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.get_outcome_for_scope",
                return_value=existing,
            )
        )
        with pytest.raises(ValidationDomainError, match="company_id cannot be null"):
            update_collaboration_outcome(
                tenant_id=tid,
                outcome_id=existing.id,
                actor_user_id=uid,
                actor_membership_id=mid,
                scope=tenant_scope,
                caller_permissions=perms,
                expected_updated_at=existing.updated_at,
                company_id=None,
                company_id_provided=True,
            )

        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.resolve_tenant_local_today",
                return_value=date(2026, 12, 20),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes._validate_company_for_outcome",
                return_value=comp2_obj,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.require_linkable_research_project_for_outcome",
                return_value=rp_d1,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.require_verified_publication_for_outcome",
                return_value=pub_d1,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.require_verified_patent_for_outcome",
                return_value=pat_d1,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes._validate_sponsored_project_link_for_outcome",
                return_value=sp_d1,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes._validate_mou_link_for_outcome",
                return_value=mou_c1,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.access.Campus.objects.for_tenant",
                return_value=_fake_qs([SimpleNamespace(id=c1, tenant_id=tid)]),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.access.Department.objects.for_tenant",
                return_value=_fake_qs(
                    [SimpleNamespace(id=d1, tenant_id=tid, campus_id=c1)]
                ),
            )
        )
        stack.enter_context(patch("apps.industryops.services.outcomes.run_model_clean"))
        stack.enter_context(patch.object(existing, "save"))
        mock_audit = stack.enter_context(
            patch("apps.industryops.services.outcomes.AuditService.log_tenant_event")
        )

        updated = update_collaboration_outcome(
            tenant_id=tid,
            outcome_id=existing.id,
            actor_user_id=uid,
            actor_membership_id=mid,
            scope=tenant_scope,
            caller_permissions=perms,
            expected_updated_at=existing.updated_at,
            outcome_type=CollaborationOutcomeType.JOINT_PATENT,
            title="  Updated Smart Grid Co-Patent  ",
            description="  Hardware + firmware field test completed.  ",
            achieved_date=date(2026, 12, 18),
            company_id=comp2_obj.id,
            company_id_provided=True,
            department_id=d1,
            department_id_provided=True,
            research_project_id=rp_d1.id,
            research_project_id_provided=True,
            publication_id=pub_d1.id,
            publication_id_provided=True,
            patent_id=pat_d1.id,
            patent_id_provided=True,
            sponsored_project_id=sp_d1.id,
            sponsored_project_id_provided=True,
            mou_id=mou_c1.id,
            mou_id_provided=True,
        )

    assert updated.outcome_type == CollaborationOutcomeType.JOINT_PATENT
    assert updated.title == "Updated Smart Grid Co-Patent"
    assert updated.description == "Hardware + firmware field test completed."
    assert updated.achieved_date == date(2026, 12, 18)
    assert updated.company_id == comp2_obj.id
    assert updated.campus_id == c1
    assert updated.department_id == d1
    assert updated.research_project_id == rp_d1.id
    assert updated.publication_id == pub_d1.id
    assert updated.patent_id == pat_d1.id
    assert updated.sponsored_project_id == sp_d1.id
    assert updated.mou_id == mou_c1.id
    assert mock_audit.call_args.kwargs["action"] == "industryops.outcome.updated"
    audit_changes = mock_audit.call_args.kwargs["changes"]
    assert audit_changes["outcome_type"]["to"] == CollaborationOutcomeType.JOINT_PATENT
    assert "sponsorship_amount_paise" not in str(audit_changes)

    with freeze_time("2026-12-20T12:00:00Z"):
        assert (
            SubscriptionAccessState(
                status=SubscriptionStatus.GRACE_PERIOD, is_write_restricted=True
            ).is_write_restricted
            is True
        )
        assert datetime.now(UTC).year == 2026


def test_m68_openapi_v1_phase6_complete_surface() -> None:
    """Confirm all M6.2-M6.7 IndustryOps OpenAPI routes match M6.8 expectations."""
    schema_path = Path(__file__).resolve().parents[1] / "schema" / "openapi-v1.yaml"
    spec = yaml.safe_load(schema_path.read_text(encoding="utf-8"))
    paths = spec["paths"]

    expected_routes = {
        "/api/v1/industryops/companies/",
        "/api/v1/industryops/companies/{company_id}/",
        "/api/v1/industryops/companies/quota/",
        "/api/v1/industryops/companies/options/",
        "/api/v1/industryops/members/",
        "/api/v1/industryops/companies/{company_id}/contacts/",
        "/api/v1/industryops/companies/{company_id}/contacts/{contact_id}/",
        "/api/v1/industryops/companies/{company_id}/interactions/",
        "/api/v1/industryops/companies/{company_id}/documents/",
        "/api/v1/industryops/companies/{company_id}/documents/upload-url/",
        "/api/v1/industryops/companies/{company_id}/documents/{document_id}/download-url/",
        "/api/v1/industryops/mous/",
        "/api/v1/industryops/mous/{mou_id}/",
        "/api/v1/industryops/mous/expiring/",
        "/api/v1/industryops/mous/{mou_id}/history/",
        "/api/v1/industryops/mous/{mou_id}/renew/",
        "/api/v1/industryops/mous/{mou_id}/signed-document/upload-url/",
        "/api/v1/industryops/mous/{mou_id}/signed-document/download-url/",
        "/api/v1/industryops/students/",
        "/api/v1/industryops/internships/",
        "/api/v1/industryops/internships/{opportunity_id}/",
        "/api/v1/industryops/internship-applications/",
        "/api/v1/industryops/internship-applications/{application_id}/",
        "/api/v1/industryops/student-internships/",
        "/api/v1/industryops/student-internships/{internship_id}/",
        "/api/v1/industryops/student-internships/{internship_id}/certificate/upload-url/",
        "/api/v1/industryops/student-internships/{internship_id}/certificate/download-url/",
        "/api/v1/industryops/visits/",
        "/api/v1/industryops/visits/{visit_id}/",
        "/api/v1/industryops/expert-sessions/",
        "/api/v1/industryops/expert-sessions/{session_id}/",
        "/api/v1/industryops/research-projects/options/",
        "/api/v1/industryops/sponsored-projects/",
        "/api/v1/industryops/sponsored-projects/{sponsored_project_id}/",
        "/api/v1/industryops/sponsored-projects/{sponsored_project_id}/sow/upload-url/",
        "/api/v1/industryops/sponsored-projects/{sponsored_project_id}/sow/confirm/",
        "/api/v1/industryops/sponsored-projects/{sponsored_project_id}/sow/download-url/",
        "/api/v1/industryops/outcomes/",
        "/api/v1/industryops/outcomes/{outcome_id}/",
        "/api/v1/industryops/dashboard/",
    }
    assert expected_routes <= set(paths.keys())
    for route in expected_routes:
        assert "delete" not in paths[route], f"Unexpected DELETE on {route}"
