"""ResearchOps scoped portfolio dashboard aggregation service (M5.7 / AC-RES-07)."""

from __future__ import annotations

import uuid
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from django.db.models import Count, DateField, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce, Trim, TruncDate
from django.utils import timezone

from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import coerce_uuid
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import (
    ACTIVE_RESEARCH_PROJECT_STATUSES,
    FundingTransactionType,
    PatentStatus,
    PrototypeStatus,
    ResearchFundingStatus,
    ResearchMilestoneStatus,
    ResearchProjectStatus,
    ResearchProjectType,
    VerificationStatus,
)
from apps.researchops.models import (
    FundingTransaction,
    Patent,
    ProjectGuide,
    PrototypeRecord,
    Publication,
    ResearchFunding,
    ResearchMilestone,
    ResearchProject,
    ResearchProjectMember,
)
from apps.researchops.services.access import (
    filter_patents_by_scope,
    filter_projects_by_scope,
    filter_publications_by_scope,
    require_matching_tenant,
)

# Gate #3 Approved: composite AND permission requirement (ANALYTICS + PROJECTS READ).
RESEARCHOPS_DASHBOARD_REQUIRED_PERMISSIONS: Final[tuple[str, ...]] = (
    "analytics.dashboard.view",
    "researchops.projects.view",
)
MAX_DASHBOARD_WINDOW_DAYS: Final[int] = 3650
DEFAULT_DASHBOARD_CURRENCY: Final[str] = "INR"

_NON_DRAFT_PORTFOLIO_EXCLUDED_STATUSES: Final[tuple[str, ...]] = (
    ResearchProjectStatus.DRAFT,
    ResearchProjectStatus.CANCELLED,
    ResearchProjectStatus.REJECTED,
)
_COMPLETION_DENOMINATOR_STATUSES: Final[tuple[str, ...]] = (
    ResearchProjectStatus.IN_PROGRESS,
    ResearchProjectStatus.ON_HOLD,
    ResearchProjectStatus.COMPLETED,
)
_PARTICIPATION_PROJECT_STATUSES: Final[tuple[str, ...]] = (
    ResearchProjectStatus.APPROVED,
    ResearchProjectStatus.IN_PROGRESS,
    ResearchProjectStatus.ON_HOLD,
    ResearchProjectStatus.COMPLETED,
)
_SANCTIONED_GRANT_STATUSES: Final[tuple[str, ...]] = (
    ResearchFundingStatus.SANCTIONED,
    ResearchFundingStatus.ACTIVE,
    ResearchFundingStatus.EXHAUSTED,
    ResearchFundingStatus.CLOSED,
)

__all__ = [
    "DEFAULT_DASHBOARD_CURRENCY",
    "MAX_DASHBOARD_WINDOW_DAYS",
    "RESEARCHOPS_DASHBOARD_REQUIRED_PERMISSIONS",
    "ResearchOpsDashboardFilters",
    "ResearchOpsDashboardFunding",
    "ResearchOpsDashboardMetrics",
    "ResearchOpsDashboardPatents",
    "ResearchOpsDashboardProjectsByType",
    "ResearchOpsDashboardPrototypes",
    "ResearchOpsDashboardPublications",
    "ResearchOpsDashboardSummary",
    "get_researchops_dashboard_summary",
]


@dataclass(frozen=True, slots=True)
class ResearchOpsDashboardFilters:
    """Resolved filter envelope echoed by GET /api/v1/researchops/dashboard/."""

    campus_id: uuid.UUID | None
    department_id: uuid.UUID | None
    project_type: str | None
    date_from: date | None
    date_to: date | None
    currency: str
    scope_level: str


@dataclass(frozen=True, slots=True)
class ResearchOpsDashboardProjectsByType:
    """Non-draft project counts broken down by approved ResearchProjectType."""

    faculty_research: int
    student_project: int
    innovation: int


@dataclass(frozen=True, slots=True)
class ResearchOpsDashboardFunding:
    """Integer-paise ResearchOps grant and ledger rollup for selected currency."""

    currency: str
    allocated_amount_paise: int
    disbursed_paise: int
    spent_paise: int
    remaining_allocated_paise: int
    cash_in_hand_paise: int
    utilization_percent: Decimal


@dataclass(frozen=True, slots=True)
class ResearchOpsDashboardPublications:
    """Scoped verified and pending verification publication counts."""

    verified_count: int
    submitted_pending_count: int


@dataclass(frozen=True, slots=True)
class ResearchOpsDashboardPatents:
    """Scoped verified patents (broken down by prosecution status) & queue count."""

    verified_total_count: int
    verified_by_status: dict[str, int]
    submitted_pending_count: int


@dataclass(frozen=True, slots=True)
class ResearchOpsDashboardPrototypes:
    """Scoped Innovation prototype build/test/demonstration counts."""

    total: int
    in_build: int
    tested: int
    demonstrated: int


@dataclass(frozen=True, slots=True)
class ResearchOpsDashboardMetrics:
    """Canonical 11 ResearchOps KPI metrics backing the 13 dashboard cards."""

    total_non_draft_projects: int
    active_projects_count: int
    completed_projects_count: int
    project_completion_rate_percent: Decimal
    projects_by_type: ResearchOpsDashboardProjectsByType
    overdue_milestones_count: int
    open_pending_milestones_count: int
    delayed_projects_count: int
    faculty_participation_count: int
    student_participation_count: int
    funding: ResearchOpsDashboardFunding
    publications: ResearchOpsDashboardPublications
    patents: ResearchOpsDashboardPatents
    prototypes: ResearchOpsDashboardPrototypes
    completed_project_outcomes_count: int


@dataclass(frozen=True, slots=True)
class ResearchOpsDashboardSummary:
    """Full response dataclass returned by get_researchops_dashboard_summary()."""

    as_of_date: date
    filters: ResearchOpsDashboardFilters
    metrics: ResearchOpsDashboardMetrics


def _normalize_dashboard_currency(currency: str | None) -> str:
    if currency is None:
        return DEFAULT_DASHBOARD_CURRENCY
    clean = str(currency).strip().upper()
    if len(clean) != 3 or not (clean.isascii() and clean.isalpha()):
        raise ValidationDomainError(
            "currency must be a 3-letter uppercase ASCII currency code (e.g., INR)."
        )
    return clean


def _resolve_optional_dashboard_window(
    *,
    date_from: date | None,
    date_to: date | None,
    today_utc: date,
) -> tuple[date | None, date | None]:
    """Validate optional dashboard period per M5_7 §5 / ANALYTICS §4.3."""
    if date_from is None and date_to is None:
        return None, None
    if date_from is None and date_to is not None:
        raise ValidationDomainError("date_from is required when date_to is supplied.")
    assert date_from is not None
    resolved_from = date_from
    resolved_to = date_to if date_to is not None else today_utc
    if resolved_from > resolved_to:
        raise ValidationDomainError("date_from cannot be later than date_to.")
    span_days = (resolved_to - resolved_from).days + 1
    if span_days > MAX_DASHBOARD_WINDOW_DAYS:
        raise ValidationDomainError(
            f"Dashboard date range cannot exceed {MAX_DASHBOARD_WINDOW_DAYS} days."
        )
    return resolved_from, resolved_to


def _percent_2dp(numerator: int, denominator: int) -> Decimal:
    if denominator <= 0:
        return Decimal("0.00")
    return ((Decimal(numerator) * Decimal("100")) / Decimal(denominator)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def get_researchops_dashboard_summary(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    project_type: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    currency: str | None = None,
    now_dt: datetime | None = None,
    trusted_internal: bool = False,
) -> ResearchOpsDashboardSummary:
    """Compute ResearchOps KPI metrics within strict ScopeResolver & <=15 queries."""
    validated_tenant = require_matching_tenant(tenant_id)
    if not trusted_internal:
        if caller_permissions is None or not all(
            code in caller_permissions
            for code in RESEARCHOPS_DASHBOARD_REQUIRED_PERMISSIONS
        ):
            raise PermissionDeniedDomainError(
                "Viewing the ResearchOps dashboard requires BOTH "
                "analytics.dashboard.view AND researchops.projects.view permissions."
            )
        if scope is None:
            raise PermissionDeniedDomainError(
                "Institutional workspace scope is required for the "
                "ResearchOps dashboard."
            )

    clean_campus_id = coerce_uuid(campus_id) if campus_id is not None else None
    clean_dept_id = coerce_uuid(department_id) if department_id is not None else None
    clean_project_type: str | None = None
    if project_type is not None:
        if project_type not in ResearchProjectType.values:
            raise ValidationDomainError(
                f"Unsupported research project_type '{project_type}'."
            )
        clean_project_type = project_type
    clean_currency = _normalize_dashboard_currency(currency)

    current_dt = now_dt if now_dt is not None else timezone.now()
    today_utc = current_dt.astimezone(UTC).date()
    resolved_from, resolved_to = _resolve_optional_dashboard_window(
        date_from=date_from,
        date_to=date_to,
        today_utc=today_utc,
    )
    has_window = resolved_from is not None and resolved_to is not None

    # Base scoped project queryset (never errors on out-of-scope or foreign UUIDs).
    scoped_projects_qs = filter_projects_by_scope(
        tenant_id=validated_tenant,
        queryset=ResearchProject.objects.for_tenant(validated_tenant),
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if clean_campus_id is not None:
        scoped_projects_qs = scoped_projects_qs.filter(campus_id=clean_campus_id)
    if clean_dept_id is not None:
        scoped_projects_qs = scoped_projects_qs.filter(department_id=clean_dept_id)
    if clean_project_type is not None:
        scoped_projects_qs = scoped_projects_qs.filter(project_type=clean_project_type)

    non_draft_projects_qs = scoped_projects_qs.exclude(
        status__in=_NON_DRAFT_PORTFOLIO_EXCLUDED_STATUSES
    )
    active_projects_qs = scoped_projects_qs.filter(
        status__in=ACTIVE_RESEARCH_PROJECT_STATUSES
    )
    participation_projects_qs = scoped_projects_qs.filter(
        status__in=_PARTICIPATION_PROJECT_STATUSES
    )

    overdue_milestone_proj_subq = (
        ResearchMilestone.objects.for_tenant(validated_tenant)
        .filter(status=ResearchMilestoneStatus.OVERDUE)
        .values("research_project_id")
    )

    non_draft_q = ~Q(status__in=_NON_DRAFT_PORTFOLIO_EXCLUDED_STATUSES)
    projects_annotated = scoped_projects_qs.annotate(
        _effective_end=Coalesce(
            "actual_end_date",
            "expected_end_date",
            TruncDate("created_at", tzinfo=UTC),
            output_field=DateField(),
        ),
        _trimmed_outcome=Trim("outcome_summary"),
    )
    completion_window_q = Q()
    if has_window:
        completion_window_q = Q(
            _effective_end__gte=resolved_from,
            _effective_end__lte=resolved_to,
        )

    # Query 1: portfolio totals, completion rate, type breakdown, delayed & outcomes.
    proj_agg = projects_annotated.aggregate(
        total_non_draft=Count("id", filter=non_draft_q),
        active_projects=Count(
            "id", filter=Q(status__in=ACTIVE_RESEARCH_PROJECT_STATUSES)
        ),
        completed_projects=Count(
            "id",
            filter=Q(status=ResearchProjectStatus.COMPLETED) & completion_window_q,
        ),
        completion_denom=Count(
            "id",
            filter=Q(status__in=_COMPLETION_DENOMINATOR_STATUSES) & completion_window_q,
        ),
        faculty_research=Count(
            "id",
            filter=non_draft_q & Q(project_type=ResearchProjectType.FACULTY_RESEARCH),
        ),
        student_project=Count(
            "id",
            filter=non_draft_q & Q(project_type=ResearchProjectType.STUDENT_PROJECT),
        ),
        innovation=Count(
            "id",
            filter=non_draft_q & Q(project_type=ResearchProjectType.INNOVATION),
        ),
        delayed_projects=Count(
            "id",
            filter=Q(status__in=ACTIVE_RESEARCH_PROJECT_STATUSES)
            & (
                Q(expected_end_date__lt=today_utc)
                | Q(id__in=Subquery(overdue_milestone_proj_subq))
            ),
        ),
        completed_outcomes=Count(
            "id",
            filter=Q(status=ResearchProjectStatus.COMPLETED)
            & ~Q(_trimmed_outcome="")
            & completion_window_q,
        ),
    )

    completed_count = int(proj_agg["completed_projects"] or 0)
    completion_denom = int(proj_agg["completion_denom"] or 0)

    # Query 2: overdue milestones (non-draft scoped) & open milestones (active scoped).
    ms_agg = (
        ResearchMilestone.objects.for_tenant(validated_tenant)
        .filter(research_project_id__in=Subquery(non_draft_projects_qs.values("id")))
        .aggregate(
            overdue=Count("id", filter=Q(status=ResearchMilestoneStatus.OVERDUE)),
            open_pending=Count(
                "id",
                filter=Q(
                    research_project_id__in=Subquery(active_projects_qs.values("id")),
                    status__in=(
                        ResearchMilestoneStatus.PENDING,
                        ResearchMilestoneStatus.IN_PROGRESS,
                    ),
                ),
            ),
        )
    )

    # Queries 3-4: distinct participating faculty (active team UNION active guides).
    faculty_projects_qs = participation_projects_qs
    if has_window:
        faculty_projects_qs = faculty_projects_qs.annotate(
            _eff_start=Coalesce(
                "start_date",
                TruncDate("created_at", tzinfo=UTC),
                output_field=DateField(),
            ),
            _eff_overlap_end=Coalesce(
                "actual_end_date",
                "expected_end_date",
                Value(resolved_to, output_field=DateField()),
                output_field=DateField(),
            ),
        ).filter(
            _eff_start__lte=resolved_to,
            _eff_overlap_end__gte=resolved_from,
        )
    team_member_ids = set(
        ResearchProjectMember.objects.for_tenant(validated_tenant)
        .filter(
            research_project_id__in=Subquery(faculty_projects_qs.values("id")),
            membership_id__isnull=False,
            is_active=True,
        )
        .values_list("membership_id", flat=True)
        .distinct()
    )
    guide_member_ids = set(
        ProjectGuide.objects.for_tenant(validated_tenant)
        .filter(
            research_project_id__in=Subquery(faculty_projects_qs.values("id")),
            is_active=True,
        )
        .values_list("guide_membership_id", flat=True)
        .distinct()
    )
    faculty_participation_count = len(team_member_ids | guide_member_ids)

    # Query 5: distinct participating student profiles across active/completed projects.
    student_participation_count = (
        ResearchProjectMember.objects.for_tenant(validated_tenant)
        .filter(
            research_project_id__in=Subquery(participation_projects_qs.values("id")),
            student_profile_id__isnull=False,
            is_active=True,
        )
        .values("student_profile_id")
        .distinct()
        .count()
    )

    # Queries 6-7: sanctioned grants allocation + ledger transactions in currency.
    non_proposed_grants_qs = ResearchFunding.objects.for_tenant(
        validated_tenant
    ).filter(
        research_project_id__in=Subquery(non_draft_projects_qs.values("id")),
        currency=clean_currency,
        status__in=_SANCTIONED_GRANT_STATUSES,
    )
    alloc_grants_qs = non_proposed_grants_qs
    if has_window:
        alloc_grants_qs = alloc_grants_qs.annotate(
            _sanction_eff=Coalesce(
                "sanctioned_date",
                TruncDate("created_at", tzinfo=UTC),
                output_field=DateField(),
            )
        ).filter(_sanction_eff__gte=resolved_from, _sanction_eff__lte=resolved_to)

    alloc_agg = alloc_grants_qs.aggregate(
        allocated=Coalesce(Sum("allocated_amount_paise"), 0)
    )
    allocated_amount_paise = int(alloc_agg["allocated"] or 0)

    tx_qs = FundingTransaction.objects.for_tenant(validated_tenant).filter(
        research_funding_id__in=Subquery(non_proposed_grants_qs.values("id"))
    )
    if has_window:
        tx_qs = tx_qs.filter(
            transaction_date__gte=resolved_from,
            transaction_date__lte=resolved_to,
        )
    tx_agg = tx_qs.aggregate(
        disbursement=Coalesce(
            Sum(
                "amount_paise",
                filter=Q(transaction_type=FundingTransactionType.DISBURSEMENT),
            ),
            0,
        ),
        refund=Coalesce(
            Sum(
                "amount_paise",
                filter=Q(transaction_type=FundingTransactionType.REFUND),
            ),
            0,
        ),
        expenditure=Coalesce(
            Sum(
                "amount_paise",
                filter=Q(transaction_type=FundingTransactionType.EXPENDITURE),
            ),
            0,
        ),
    )
    disbursed_paise = int(tx_agg["disbursement"] or 0) - int(tx_agg["refund"] or 0)
    spent_paise = int(tx_agg["expenditure"] or 0)
    remaining_allocated_paise = allocated_amount_paise - spent_paise
    cash_in_hand_paise = disbursed_paise - spent_paise

    # Query 8: publications summary (standalone included unless project_type set).
    pub_qs = filter_publications_by_scope(
        tenant_id=validated_tenant,
        queryset=Publication.objects.for_tenant(validated_tenant),
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if clean_campus_id is not None:
        pub_qs = pub_qs.filter(campus_id=clean_campus_id)
    if clean_dept_id is not None:
        pub_qs = pub_qs.filter(department_id=clean_dept_id)
    if clean_project_type is not None:
        pub_qs = pub_qs.filter(
            research_project_id__in=Subquery(scoped_projects_qs.values("id"))
        )
    if has_window:
        assert resolved_from is not None and resolved_to is not None
        pub_qs = pub_qs.filter(
            Q(published_date__gte=resolved_from, published_date__lte=resolved_to)
            | Q(
                published_date__isnull=True,
                publication_year__gte=resolved_from.year,
                publication_year__lte=resolved_to.year,
            )
        )
    pub_agg = pub_qs.aggregate(
        verified=Count("id", filter=Q(verification_status=VerificationStatus.VERIFIED)),
        submitted=Count(
            "id", filter=Q(verification_status=VerificationStatus.SUBMITTED)
        ),
    )

    # Query 9: patents summary & verified breakdown by PatentStatus.
    patent_qs = filter_patents_by_scope(
        tenant_id=validated_tenant,
        queryset=Patent.objects.for_tenant(validated_tenant),
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if clean_campus_id is not None:
        patent_qs = patent_qs.filter(campus_id=clean_campus_id)
    if clean_dept_id is not None:
        patent_qs = patent_qs.filter(department_id=clean_dept_id)
    if clean_project_type is not None:
        patent_qs = patent_qs.filter(
            research_project_id__in=Subquery(scoped_projects_qs.values("id"))
        )
    if has_window:
        patent_qs = patent_qs.filter(
            filing_date__gte=resolved_from,
            filing_date__lte=resolved_to,
        )
    patent_kwargs: dict[str, Count] = {
        "verified_total": Count(
            "id", filter=Q(verification_status=VerificationStatus.VERIFIED)
        ),
        "submitted": Count(
            "id", filter=Q(verification_status=VerificationStatus.SUBMITTED)
        ),
    }
    for st in PatentStatus.values:
        patent_kwargs[f"ver_{st}"] = Count(
            "id",
            filter=Q(verification_status=VerificationStatus.VERIFIED, status=st),
        )
    patent_agg = patent_qs.aggregate(**patent_kwargs)
    verified_by_status = {
        st: int(patent_agg.get(f"ver_{st}") or 0) for st in PatentStatus.values
    }

    # Query 10: prototype builds (strictly scoped under Innovation / scoped projects).
    proto_qs = PrototypeRecord.objects.for_tenant(validated_tenant).filter(
        research_project_id__in=Subquery(scoped_projects_qs.values("id"))
    )
    if has_window:
        proto_qs = proto_qs.annotate(
            _proto_eff=Coalesce(
                "demonstration_date",
                TruncDate("created_at", tzinfo=UTC),
                output_field=DateField(),
            )
        ).filter(_proto_eff__gte=resolved_from, _proto_eff__lte=resolved_to)
    proto_agg = proto_qs.aggregate(
        total=Count("id"),
        in_build=Count("id", filter=Q(status=PrototypeStatus.IN_BUILD)),
        tested=Count("id", filter=Q(status=PrototypeStatus.TESTED)),
        demonstrated=Count("id", filter=Q(status=PrototypeStatus.DEMONSTRATED)),
    )

    resolved_scope_level = scope.scope_level if scope is not None else "TENANT"
    return ResearchOpsDashboardSummary(
        as_of_date=today_utc,
        filters=ResearchOpsDashboardFilters(
            campus_id=clean_campus_id,
            department_id=clean_dept_id,
            project_type=clean_project_type,
            date_from=resolved_from,
            date_to=resolved_to,
            currency=clean_currency,
            scope_level=resolved_scope_level,
        ),
        metrics=ResearchOpsDashboardMetrics(
            total_non_draft_projects=int(proj_agg["total_non_draft"] or 0),
            active_projects_count=int(proj_agg["active_projects"] or 0),
            completed_projects_count=completed_count,
            project_completion_rate_percent=_percent_2dp(
                completed_count, completion_denom
            ),
            projects_by_type=ResearchOpsDashboardProjectsByType(
                faculty_research=int(proj_agg["faculty_research"] or 0),
                student_project=int(proj_agg["student_project"] or 0),
                innovation=int(proj_agg["innovation"] or 0),
            ),
            overdue_milestones_count=int(ms_agg["overdue"] or 0),
            open_pending_milestones_count=int(ms_agg["open_pending"] or 0),
            delayed_projects_count=int(proj_agg["delayed_projects"] or 0),
            faculty_participation_count=faculty_participation_count,
            student_participation_count=student_participation_count,
            funding=ResearchOpsDashboardFunding(
                currency=clean_currency,
                allocated_amount_paise=allocated_amount_paise,
                disbursed_paise=disbursed_paise,
                spent_paise=spent_paise,
                remaining_allocated_paise=remaining_allocated_paise,
                cash_in_hand_paise=cash_in_hand_paise,
                utilization_percent=_percent_2dp(spent_paise, allocated_amount_paise),
            ),
            publications=ResearchOpsDashboardPublications(
                verified_count=int(pub_agg["verified"] or 0),
                submitted_pending_count=int(pub_agg["submitted"] or 0),
            ),
            patents=ResearchOpsDashboardPatents(
                verified_total_count=int(patent_agg["verified_total"] or 0),
                verified_by_status=verified_by_status,
                submitted_pending_count=int(patent_agg["submitted"] or 0),
            ),
            prototypes=ResearchOpsDashboardPrototypes(
                total=int(proto_agg["total"] or 0),
                in_build=int(proto_agg["in_build"] or 0),
                tested=int(proto_agg["tested"] or 0),
                demonstrated=int(proto_agg["demonstrated"] or 0),
            ),
            completed_project_outcomes_count=int(proj_agg["completed_outcomes"] or 0),
        ),
    )
