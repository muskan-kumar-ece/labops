"""IndustryOps scoped operational dashboard aggregation service (M6.7 / AC-IND-06)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final

from django.db.models import Count, DateField, Q, QuerySet, Subquery, Sum
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone

from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import coerce_uuid
from apps.industryops.enums import (
    CollaborationOutcomeType,
    CompanyStatus,
    ExpertSessionStatus,
    IndustryVisitStatus,
    InternshipApplicationStatus,
    InternshipOpportunityStatus,
    MouStatus,
    SponsoredProjectStatus,
    StudentInternshipStatus,
)
from apps.industryops.models import (
    CollaborationOutcome,
    Company,
    ExpertSession,
    FacultyIndustryVisit,
    InternshipApplication,
    InternshipOpportunity,
    MouAgreement,
    SponsoredProject,
    StudentInternship,
)
from apps.industryops.services.access import (
    MAX_DASHBOARD_SECTOR_LENGTH,
    assert_can_view_industryops_dashboard,
    filter_companies_by_scope,
    filter_expert_sessions_by_scope,
    filter_mous_by_scope,
    filter_outcomes_by_scope,
    filter_sponsored_projects_by_scope,
    filter_visits_by_scope,
    require_matching_tenant,
    resolve_tenant_timezone,
)
from apps.organizations.models import Department, Membership, ScopeLevel
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import MembershipRole, Role
from apps.researchops.selectors import map_student_profiles_scope_info_for_industryops

MOU_EXPIRY_DASHBOARD_LOOKAHEAD_DAYS: Final[int] = 60

_SPONSORED_ACTIVE_PORTFOLIO_STATUSES: Final[tuple[str, ...]] = (
    SponsoredProjectStatus.PROPOSED,
    SponsoredProjectStatus.ACTIVE,
    SponsoredProjectStatus.COMPLETED,
)

__all__ = [
    "MOU_EXPIRY_DASHBOARD_LOOKAHEAD_DAYS",
    "IndustryOpsDashboardCollaborationOutcomes",
    "IndustryOpsDashboardCompanies",
    "IndustryOpsDashboardExpertSessions",
    "IndustryOpsDashboardFilters",
    "IndustryOpsDashboardInternshipApplications",
    "IndustryOpsDashboardInternshipOpportunities",
    "IndustryOpsDashboardMetrics",
    "IndustryOpsDashboardMous",
    "IndustryOpsDashboardSponsoredProjects",
    "IndustryOpsDashboardStudentInternships",
    "IndustryOpsDashboardSummary",
    "IndustryOpsDashboardVisits",
    "get_industryops_dashboard_summary",
]


@dataclass(frozen=True, slots=True)
class IndustryOpsDashboardFilters:
    """Resolved filter envelope echoed by GET /api/v1/industryops/dashboard/."""

    campus_id: uuid.UUID | None
    department_id: uuid.UUID | None
    date_from: date | None
    date_to: date | None
    industry_sector: str | None
    scope_level: str


@dataclass(frozen=True, slots=True)
class IndustryOpsDashboardCompanies:
    """Partner company portfolio metrics (Cards 1-2: Total & Active Partners)."""

    total: int
    active_partners: int
    prospect: int
    inactive: int


@dataclass(frozen=True, slots=True)
class IndustryOpsDashboardMous:
    """MoU pipeline metrics (Cards 3-4: Active MoUs & Expiring Next 60d)."""

    active_count: int
    expiring_soon_status_count: int
    expiring_next_60d_count: int


@dataclass(frozen=True, slots=True)
class IndustryOpsDashboardInternshipOpportunities:
    """Open internship opportunities & slot capacity (Card 5)."""

    open_count: int
    total_openings: int


@dataclass(frozen=True, slots=True)
class IndustryOpsDashboardInternshipApplications:
    """Internship applications breakdown & selection rate (Card 6)."""

    total: int
    applied: int
    shortlisted: int
    selected: int
    rejected: int
    withdrawn: int
    selection_rate_percent: Decimal


@dataclass(frozen=True, slots=True)
class IndustryOpsDashboardStudentInternships:
    """Student internship placements & PPO conversions (Card 7)."""

    offered_count: int
    active_count: int
    completed_count: int
    dropped_count: int
    ppo_count: int


@dataclass(frozen=True, slots=True)
class IndustryOpsDashboardVisits:
    """Faculty-industry visits breakdown & participants sum (Card 8)."""

    total_count: int
    planned_count: int
    completed_count: int
    cancelled_count: int
    total_participants: int


@dataclass(frozen=True, slots=True)
class IndustryOpsDashboardSponsoredProjects:
    """Sponsored projects & M6-PO-10-A4 confidential monetary totals (Card 9)."""

    total_count: int
    proposed_count: int
    active_count: int
    completed_count: int
    sponsorship_amounts_visible: bool
    total_amount_paise: int | None


@dataclass(frozen=True, slots=True)
class IndustryOpsDashboardExpertSessions:
    """Expert sessions breakdown & attendees sum (Card 10)."""

    total_count: int
    scheduled_count: int
    completed_count: int
    cancelled_count: int
    total_attendees: int


@dataclass(frozen=True, slots=True)
class IndustryOpsDashboardCollaborationOutcomes:
    """Recorded non-financial collaboration outcomes grouped by type (Card 11)."""

    total_count: int
    by_type: dict[str, int]


@dataclass(frozen=True, slots=True)
class IndustryOpsDashboardMetrics:
    """Canonical 9 IndustryOps metrics backing the 11 §5.8 dashboard cards."""

    companies: IndustryOpsDashboardCompanies
    mous: IndustryOpsDashboardMous
    internship_opportunities: IndustryOpsDashboardInternshipOpportunities
    internship_applications: IndustryOpsDashboardInternshipApplications
    student_internships: IndustryOpsDashboardStudentInternships
    visits: IndustryOpsDashboardVisits
    sponsored_projects: IndustryOpsDashboardSponsoredProjects
    expert_sessions: IndustryOpsDashboardExpertSessions
    collaboration_outcomes: IndustryOpsDashboardCollaborationOutcomes


@dataclass(frozen=True, slots=True)
class IndustryOpsDashboardSummary:
    """Complete M6.7 IndustryOps operational dashboard response payload."""

    as_of_date: date
    tenant_timezone: str
    filters: IndustryOpsDashboardFilters
    metrics: IndustryOpsDashboardMetrics


def _percent_2dp(numerator: int, denominator: int) -> Decimal:
    if denominator <= 0:
        return Decimal("0.00")
    return ((Decimal(numerator) * Decimal("100")) / Decimal(denominator)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def _normalize_sector(industry_sector: str | None) -> str | None:
    if industry_sector is None:
        return None
    cleaned = str(industry_sector).strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_DASHBOARD_SECTOR_LENGTH:
        raise ValidationDomainError(
            f"industry_sector cannot exceed {MAX_DASHBOARD_SECTOR_LENGTH} characters.",
            field_errors={
                "industry_sector": [
                    {
                        "code": "MAX_LENGTH",
                        "message": (
                            f"industry_sector cannot exceed "
                            f"{MAX_DASHBOARD_SECTOR_LENGTH} characters."
                        ),
                    }
                ]
            },
        )
    return cleaned


def _validate_dashboard_dates(
    date_from: date | None, date_to: date | None
) -> tuple[date | None, date | None]:
    if date_from is not None and date_to is not None and date_from > date_to:
        raise ValidationDomainError(
            "date_from cannot be after date_to.",
            field_errors={
                "date_from": [
                    {
                        "code": "INVALID_DATE_RANGE",
                        "message": "date_from must be on or before date_to.",
                    }
                ]
            },
        )
    return date_from, date_to


def _resolve_roles_once(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_roles: Iterable[str] | None,
    trusted_internal: bool,
) -> tuple[str, ...]:
    if caller_roles is not None:
        return tuple(str(r) for r in caller_roles)
    if trusted_internal or scope is None or scope.scope_level == ScopeLevel.OWNED_ONLY:
        return ()
    member_state = getattr(scope.membership, "_state", None)
    if member_state is None or bool(getattr(member_state, "adding", True)):
        return ()
    role_ids_subq = (
        MembershipRole.objects.for_tenant(tenant_id)
        .filter(membership_id=scope.membership.id)
        .values("role_id")
    )
    return tuple(
        Role.objects.for_tenant(tenant_id)
        .filter(id__in=Subquery(role_ids_subq))
        .values_list("slug", flat=True)
    )


def _scoped_internship_opportunities_qs(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    clean_campus_id: uuid.UUID | None,
    clean_dept_id: uuid.UUID | None,
    trusted_internal: bool,
) -> QuerySet[InternshipOpportunity]:
    qs: QuerySet[InternshipOpportunity] = InternshipOpportunity.objects.for_tenant(
        tenant_id
    )
    if not trusted_internal:
        assert scope is not None
        if scope.scope_level == ScopeLevel.OWNED_ONLY:
            return qs.none()
        if scope.scope_level == ScopeLevel.CAMPUS:
            if not scope.campus_ids:
                return qs.none()
            dept_subq = (
                Department.objects.for_tenant(tenant_id)
                .filter(campus_id__in=scope.campus_ids)
                .values("id")
            )
            qs = qs.filter(
                department_id__isnull=False, department_id__in=Subquery(dept_subq)
            )
        elif scope.scope_level == ScopeLevel.DEPARTMENT:
            if not scope.department_ids:
                return qs.none()
            qs = qs.filter(
                department_id__isnull=False, department_id__in=scope.department_ids
            )
            if scope.campus_ids:
                dept_subq = (
                    Department.objects.for_tenant(tenant_id)
                    .filter(campus_id__in=scope.campus_ids)
                    .values("id")
                )
                qs = qs.filter(department_id__in=Subquery(dept_subq))
    if clean_campus_id is not None:
        dept_subq = (
            Department.objects.for_tenant(tenant_id)
            .filter(campus_id=clean_campus_id)
            .values("id")
        )
        qs = qs.filter(
            department_id__isnull=False, department_id__in=Subquery(dept_subq)
        )
    if clean_dept_id is not None:
        qs = qs.filter(department_id=clean_dept_id)
    return qs


def get_industryops_dashboard_summary(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    caller_roles: Iterable[str] | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    industry_sector: str | None = None,
    now_dt: datetime | None = None,
    trusted_internal: bool = False,
) -> IndustryOpsDashboardSummary:
    """Compute all 9 canonical IndustryOps KPI metrics within <= 15 SQL queries."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_can_view_industryops_dashboard(
        caller_permissions, trusted_internal=trusted_internal
    )
    if not trusted_internal and scope is None:
        raise PermissionDeniedDomainError(
            "Institutional workspace scope is required for the IndustryOps dashboard."
        )

    clean_campus_id = coerce_uuid(campus_id) if campus_id is not None else None
    clean_dept_id = coerce_uuid(department_id) if department_id is not None else None
    clean_sector = _normalize_sector(industry_sector)
    resolved_from, resolved_to = _validate_dashboard_dates(date_from, date_to)

    tenant_tz = resolve_tenant_timezone(tenant_id=validated_tenant)
    current_dt = now_dt if now_dt is not None else timezone.now()
    tenant_local_today = current_dt.astimezone(tenant_tz).date()
    expiry_cutoff = tenant_local_today + timedelta(
        days=MOU_EXPIRY_DASHBOARD_LOOKAHEAD_DAYS
    )
    tz_start_dt = (
        datetime.combine(resolved_from, time.min, tzinfo=tenant_tz)
        if resolved_from is not None
        else None
    )
    tz_end_exclusive = (
        datetime.combine(resolved_to + timedelta(days=1), time.min, tzinfo=tenant_tz)
        if resolved_to is not None
        else None
    )

    resolved_roles = _resolve_roles_once(
        tenant_id=validated_tenant,
        scope=scope,
        caller_roles=caller_roles,
        trusted_internal=trusted_internal,
    )
    is_owned_only = (
        not trusted_internal
        and scope is not None
        and scope.scope_level == ScopeLevel.OWNED_ONLY
    )
    can_view_sponsorship_amounts = bool(
        trusted_internal
        or (
            caller_permissions is not None
            and "industryops.sponsored_projects.manage" in caller_permissions
        )
    )

    # 1. Partner Companies (snapshot; indirect owner_membership_id org scope & filter).
    comp_qs = filter_companies_by_scope(
        tenant_id=validated_tenant,
        queryset=Company.objects.for_tenant(validated_tenant),
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if clean_campus_id is not None:
        comp_qs = comp_qs.filter(
            owner_membership_id__in=Subquery(
                Membership.objects.filter(
                    tenant_id=validated_tenant, primary_campus_id=clean_campus_id
                ).values("id")
            )
        )
    if clean_dept_id is not None:
        comp_qs = comp_qs.filter(
            owner_membership_id__in=Subquery(
                Membership.objects.filter(
                    tenant_id=validated_tenant, primary_department_id=clean_dept_id
                ).values("id")
            )
        )
    if clean_sector is not None:
        comp_qs = comp_qs.filter(industry_sector__icontains=clean_sector)
    comp_agg = comp_qs.aggregate(
        total=Count(
            "id",
            filter=Q(
                status__in=(
                    CompanyStatus.PROSPECT,
                    CompanyStatus.ACTIVE,
                    CompanyStatus.INACTIVE,
                )
            ),
        ),
        active_partners=Count("id", filter=Q(status=CompanyStatus.ACTIVE)),
        prospect=Count("id", filter=Q(status=CompanyStatus.PROSPECT)),
        inactive=Count("id", filter=Q(status=CompanyStatus.INACTIVE)),
    )
    companies_metrics = IndustryOpsDashboardCompanies(
        total=int(comp_agg["total"] or 0),
        active_partners=int(comp_agg["active_partners"] or 0),
        prospect=int(comp_agg["prospect"] or 0),
        inactive=int(comp_agg["inactive"] or 0),
    )

    # 2. MoU Agreements (snapshot anchored in tenants.timezone + D-07 scope).
    mou_qs = filter_mous_by_scope(
        tenant_id=validated_tenant,
        queryset=MouAgreement.objects.for_tenant(validated_tenant),
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if clean_campus_id is not None:
        mou_qs = mou_qs.filter(campus_id=clean_campus_id)
    if clean_dept_id is not None:
        mou_qs = mou_qs.filter(department_id=clean_dept_id)
    mou_agg = mou_qs.aggregate(
        active_count=Count(
            "id", filter=Q(status__in=(MouStatus.ACTIVE, MouStatus.EXPIRING_SOON))
        ),
        expiring_soon_status_count=Count(
            "id", filter=Q(status=MouStatus.EXPIRING_SOON)
        ),
        expiring_next_60d_count=Count(
            "id",
            filter=Q(
                status__in=(MouStatus.ACTIVE, MouStatus.EXPIRING_SOON),
                end_date__isnull=False,
                end_date__gte=tenant_local_today,
                end_date__lte=expiry_cutoff,
            ),
        ),
    )
    mous_metrics = IndustryOpsDashboardMous(
        active_count=int(mou_agg["active_count"] or 0),
        expiring_soon_status_count=int(mou_agg["expiring_soon_status_count"] or 0),
        expiring_next_60d_count=int(mou_agg["expiring_next_60d_count"] or 0),
    )

    # 3. Open Internship Opportunities (snapshot; nullable department_id).
    if is_owned_only:
        opp_metrics = IndustryOpsDashboardInternshipOpportunities(
            open_count=0, total_openings=0
        )
    else:
        opp_qs = _scoped_internship_opportunities_qs(
            tenant_id=validated_tenant,
            scope=scope,
            clean_campus_id=clean_campus_id,
            clean_dept_id=clean_dept_id,
            trusted_internal=trusted_internal,
        )
        opp_agg = opp_qs.filter(status=InternshipOpportunityStatus.OPEN).aggregate(
            open_count=Count("id"),
            total_openings=Coalesce(Sum("openings_count"), 0),
        )
        opp_metrics = IndustryOpsDashboardInternshipOpportunities(
            open_count=int(opp_agg["open_count"] or 0),
            total_openings=int(opp_agg["total_openings"] or 0),
        )

    # 4 & 5. Internship Applications & Student Internships (batched student scope).
    if is_owned_only:
        app_metrics = IndustryOpsDashboardInternshipApplications(
            total=0,
            applied=0,
            shortlisted=0,
            selected=0,
            rejected=0,
            withdrawn=0,
            selection_rate_percent=Decimal("0.00"),
        )
        intern_metrics = IndustryOpsDashboardStudentInternships(
            offered_count=0,
            active_count=0,
            completed_count=0,
            dropped_count=0,
            ppo_count=0,
        )
    else:
        # Scope SQL subquery on opportunity_id for non-TENANT scopes (without filter
        # narrowing by student department unless needed via student profile below).
        opp_scope_only_qs = _scoped_internship_opportunities_qs(
            tenant_id=validated_tenant,
            scope=scope,
            clean_campus_id=None,
            clean_dept_id=None,
            trusted_internal=trusted_internal,
        )
        app_qs = InternshipApplication.objects.for_tenant(validated_tenant)
        if (
            not trusted_internal
            and scope is not None
            and scope.scope_level != ScopeLevel.TENANT
        ):
            app_qs = app_qs.filter(
                opportunity_id__in=Subquery(opp_scope_only_qs.values("id"))
            )
        if tz_start_dt is not None:
            app_qs = app_qs.filter(applied_at__gte=tz_start_dt)
        if tz_end_exclusive is not None:
            app_qs = app_qs.filter(applied_at__lt=tz_end_exclusive)

        intern_qs = StudentInternship.objects.for_tenant(validated_tenant)
        if (
            not trusted_internal
            and scope is not None
            and scope.scope_level != ScopeLevel.TENANT
        ):
            intern_qs = intern_qs.filter(
                Q(opportunity_id__isnull=True)
                | Q(opportunity_id__in=Subquery(opp_scope_only_qs.values("id")))
            )
        if resolved_from is not None:
            intern_qs = intern_qs.annotate(
                _eff_end=Coalesce("end_date", "start_date", output_field=DateField())
            ).filter(_eff_end__gte=resolved_from)
        if resolved_to is not None:
            intern_qs = intern_qs.filter(start_date__lte=resolved_to)

        needs_student_scope = (
            (
                not trusted_internal
                and scope is not None
                and scope.scope_level != ScopeLevel.TENANT
            )
            or clean_campus_id is not None
            or clean_dept_id is not None
        )
        if not needs_student_scope:
            app_agg = app_qs.aggregate(
                applied=Count(
                    "id", filter=Q(status=InternshipApplicationStatus.APPLIED)
                ),
                shortlisted=Count(
                    "id", filter=Q(status=InternshipApplicationStatus.SHORTLISTED)
                ),
                selected=Count(
                    "id", filter=Q(status=InternshipApplicationStatus.SELECTED)
                ),
                rejected=Count(
                    "id", filter=Q(status=InternshipApplicationStatus.REJECTED)
                ),
                withdrawn=Count(
                    "id", filter=Q(status=InternshipApplicationStatus.WITHDRAWN)
                ),
            )
            applied_c = int(app_agg["applied"] or 0)
            shortlisted_c = int(app_agg["shortlisted"] or 0)
            selected_c = int(app_agg["selected"] or 0)
            rejected_c = int(app_agg["rejected"] or 0)
            withdrawn_c = int(app_agg["withdrawn"] or 0)
            total_apps = (
                applied_c + shortlisted_c + selected_c + rejected_c + withdrawn_c
            )
            non_withdrawn = total_apps - withdrawn_c
            app_metrics = IndustryOpsDashboardInternshipApplications(
                total=total_apps,
                applied=applied_c,
                shortlisted=shortlisted_c,
                selected=selected_c,
                rejected=rejected_c,
                withdrawn=withdrawn_c,
                selection_rate_percent=_percent_2dp(selected_c, non_withdrawn),
            )

            intern_agg = intern_qs.aggregate(
                offered_count=Count(
                    "id", filter=Q(status=StudentInternshipStatus.OFFERED)
                ),
                active_count=Count(
                    "id", filter=Q(status=StudentInternshipStatus.IN_PROGRESS)
                ),
                completed_count=Count(
                    "id", filter=Q(status=StudentInternshipStatus.COMPLETED)
                ),
                dropped_count=Count(
                    "id", filter=Q(status=StudentInternshipStatus.DROPPED)
                ),
                ppo_count=Count("id", filter=Q(converted_to_full_time=True)),
            )
            intern_metrics = IndustryOpsDashboardStudentInternships(
                offered_count=int(intern_agg["offered_count"] or 0),
                active_count=int(intern_agg["active_count"] or 0),
                completed_count=int(intern_agg["completed_count"] or 0),
                dropped_count=int(intern_agg["dropped_count"] or 0),
                ppo_count=int(intern_agg["ppo_count"] or 0),
            )
        else:
            app_rows = list(app_qs.values_list("status", "student_profile_id"))
            intern_rows = list(
                intern_qs.values_list(
                    "status", "converted_to_full_time", "student_profile_id"
                )
            )
            all_student_ids = {sid for _, sid in app_rows} | {
                sid for _, _, sid in intern_rows
            }
            student_loc_map = (
                map_student_profiles_scope_info_for_industryops(
                    tenant_id=validated_tenant, student_profile_ids=all_student_ids
                )
                if all_student_ids
                else {}
            )

            def _student_in_scope(sid: uuid.UUID) -> bool:
                loc = student_loc_map.get(sid)
                if loc is None:
                    return False
                stu_campus_id, stu_dept_id = loc
                if (
                    not trusted_internal
                    and scope is not None
                    and not scope.allows_location(
                        campus_id=stu_campus_id, department_id=stu_dept_id
                    )
                ):
                    return False
                if clean_campus_id is not None and stu_campus_id != clean_campus_id:
                    return False
                return not (clean_dept_id is not None and stu_dept_id != clean_dept_id)

            app_counts = {st: 0 for st in InternshipApplicationStatus.values}
            for st, sid in app_rows:
                if _student_in_scope(sid) and st in app_counts:
                    app_counts[st] += 1
            applied_c = app_counts[InternshipApplicationStatus.APPLIED]
            shortlisted_c = app_counts[InternshipApplicationStatus.SHORTLISTED]
            selected_c = app_counts[InternshipApplicationStatus.SELECTED]
            rejected_c = app_counts[InternshipApplicationStatus.REJECTED]
            withdrawn_c = app_counts[InternshipApplicationStatus.WITHDRAWN]
            total_apps = (
                applied_c + shortlisted_c + selected_c + rejected_c + withdrawn_c
            )
            non_withdrawn = total_apps - withdrawn_c
            app_metrics = IndustryOpsDashboardInternshipApplications(
                total=total_apps,
                applied=applied_c,
                shortlisted=shortlisted_c,
                selected=selected_c,
                rejected=rejected_c,
                withdrawn=withdrawn_c,
                selection_rate_percent=_percent_2dp(selected_c, non_withdrawn),
            )

            intern_counts = {st: 0 for st in StudentInternshipStatus.values}
            ppo_total = 0
            for st, converted, sid in intern_rows:
                if _student_in_scope(sid):
                    if st in intern_counts:
                        intern_counts[st] += 1
                    if converted:
                        ppo_total += 1
            intern_metrics = IndustryOpsDashboardStudentInternships(
                offered_count=intern_counts[StudentInternshipStatus.OFFERED],
                active_count=intern_counts[StudentInternshipStatus.IN_PROGRESS],
                completed_count=intern_counts[StudentInternshipStatus.COMPLETED],
                dropped_count=intern_counts[StudentInternshipStatus.DROPPED],
                ppo_count=ppo_total,
            )

    # 6. Sponsored Projects & Funding (M6-PO-10-B1 scope + M6-PO-10-A4 masking).
    if is_owned_only:
        sponsored_metrics = IndustryOpsDashboardSponsoredProjects(
            total_count=0,
            proposed_count=0,
            active_count=0,
            completed_count=0,
            sponsorship_amounts_visible=can_view_sponsorship_amounts,
            total_amount_paise=0 if can_view_sponsorship_amounts else None,
        )
    else:
        sp_qs = filter_sponsored_projects_by_scope(
            tenant_id=validated_tenant,
            queryset=SponsoredProject.objects.for_tenant(validated_tenant),
            scope=scope,
            trusted_internal=trusted_internal,
        )
        if clean_campus_id is not None:
            sp_qs = sp_qs.filter(campus_id=clean_campus_id)
        if clean_dept_id is not None:
            sp_qs = sp_qs.filter(department_id=clean_dept_id)
        if resolved_from is not None or resolved_to is not None:
            sp_qs = sp_qs.annotate(
                _sp_eff_start=Coalesce(
                    "start_date",
                    TruncDate("created_at", tzinfo=tenant_tz),
                    output_field=DateField(),
                ),
                _sp_eff_end=Coalesce(
                    "end_date",
                    "start_date",
                    TruncDate("created_at", tzinfo=tenant_tz),
                    output_field=DateField(),
                ),
            )
            if resolved_from is not None:
                sp_qs = sp_qs.filter(_sp_eff_end__gte=resolved_from)
            if resolved_to is not None:
                sp_qs = sp_qs.filter(_sp_eff_start__lte=resolved_to)

        sp_agg_kwargs: dict[str, Any] = {
            "proposed_count": Count(
                "id", filter=Q(status=SponsoredProjectStatus.PROPOSED)
            ),
            "active_count": Count("id", filter=Q(status=SponsoredProjectStatus.ACTIVE)),
            "completed_count": Count(
                "id", filter=Q(status=SponsoredProjectStatus.COMPLETED)
            ),
        }
        if can_view_sponsorship_amounts:
            sp_agg_kwargs["total_amount_paise"] = Coalesce(
                Sum(
                    "sponsorship_amount_paise",
                    filter=Q(status__in=_SPONSORED_ACTIVE_PORTFOLIO_STATUSES),
                ),
                0,
            )
        sp_agg = sp_qs.aggregate(**sp_agg_kwargs)
        prop_c = int(sp_agg["proposed_count"] or 0)
        act_sp_c = int(sp_agg["active_count"] or 0)
        comp_sp_c = int(sp_agg["completed_count"] or 0)
        sponsored_metrics = IndustryOpsDashboardSponsoredProjects(
            total_count=prop_c + act_sp_c + comp_sp_c,
            proposed_count=prop_c,
            active_count=act_sp_c,
            completed_count=comp_sp_c,
            sponsorship_amounts_visible=can_view_sponsorship_amounts,
            total_amount_paise=(
                int(sp_agg["total_amount_paise"] or 0)
                if can_view_sponsorship_amounts
                else None
            ),
        )

    # 7. Industry Visits (indirect department -> campus_id + faculty self-scope).
    visit_qs = filter_visits_by_scope(
        tenant_id=validated_tenant,
        queryset=FacultyIndustryVisit.objects.for_tenant(validated_tenant),
        scope=scope,
        caller_roles=resolved_roles,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
    )
    if clean_campus_id is not None:
        visit_qs = visit_qs.filter(
            department_id__in=Subquery(
                Department.objects.for_tenant(validated_tenant)
                .filter(campus_id=clean_campus_id)
                .values("id")
            )
        )
    if clean_dept_id is not None:
        visit_qs = visit_qs.filter(department_id=clean_dept_id)
    if resolved_from is not None:
        visit_qs = visit_qs.filter(visit_date__gte=resolved_from)
    if resolved_to is not None:
        visit_qs = visit_qs.filter(visit_date__lte=resolved_to)
    visit_agg = visit_qs.aggregate(
        planned_count=Count("id", filter=Q(status=IndustryVisitStatus.PLANNED)),
        completed_count=Count("id", filter=Q(status=IndustryVisitStatus.COMPLETED)),
        cancelled_count=Count("id", filter=Q(status=IndustryVisitStatus.CANCELLED)),
        total_participants=Coalesce(
            Sum(
                "participant_count",
                filter=Q(
                    status__in=(
                        IndustryVisitStatus.PLANNED,
                        IndustryVisitStatus.COMPLETED,
                    )
                ),
            ),
            0,
        ),
    )
    v_plan = int(visit_agg["planned_count"] or 0)
    v_comp = int(visit_agg["completed_count"] or 0)
    v_canc = int(visit_agg["cancelled_count"] or 0)
    visits_metrics = IndustryOpsDashboardVisits(
        total_count=v_plan + v_comp,
        planned_count=v_plan,
        completed_count=v_comp,
        cancelled_count=v_canc,
        total_participants=int(visit_agg["total_participants"] or 0),
    )

    # 8. Expert Sessions (indirect dept -> campus + TZ-aware local day window).
    sess_qs = filter_expert_sessions_by_scope(
        tenant_id=validated_tenant,
        queryset=ExpertSession.objects.for_tenant(validated_tenant),
        scope=scope,
        caller_roles=resolved_roles,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
    )
    if clean_campus_id is not None:
        sess_qs = sess_qs.filter(
            department_id__in=Subquery(
                Department.objects.for_tenant(validated_tenant)
                .filter(campus_id=clean_campus_id)
                .values("id")
            )
        )
    if clean_dept_id is not None:
        sess_qs = sess_qs.filter(department_id=clean_dept_id)
    if tz_start_dt is not None:
        sess_qs = sess_qs.filter(session_date__gte=tz_start_dt)
    if tz_end_exclusive is not None:
        sess_qs = sess_qs.filter(session_date__lt=tz_end_exclusive)
    sess_agg = sess_qs.aggregate(
        scheduled_count=Count("id", filter=Q(status=ExpertSessionStatus.SCHEDULED)),
        completed_count=Count("id", filter=Q(status=ExpertSessionStatus.COMPLETED)),
        cancelled_count=Count("id", filter=Q(status=ExpertSessionStatus.CANCELLED)),
        total_attendees=Coalesce(
            Sum(
                "attendee_count",
                filter=Q(
                    status__in=(
                        ExpertSessionStatus.SCHEDULED,
                        ExpertSessionStatus.COMPLETED,
                    )
                ),
            ),
            0,
        ),
    )
    s_sched = int(sess_agg["scheduled_count"] or 0)
    s_comp = int(sess_agg["completed_count"] or 0)
    s_canc = int(sess_agg["cancelled_count"] or 0)
    sessions_metrics = IndustryOpsDashboardExpertSessions(
        total_count=s_sched + s_comp,
        scheduled_count=s_sched,
        completed_count=s_comp,
        cancelled_count=s_canc,
        total_attendees=int(sess_agg["total_attendees"] or 0),
    )

    # 9. Collaboration Outcomes (M6-PO-10-B2 scope + period achieved_date).
    if is_owned_only:
        by_type_zero = {str(t): 0 for t in CollaborationOutcomeType.values}
        outcome_metrics = IndustryOpsDashboardCollaborationOutcomes(
            total_count=0, by_type=by_type_zero
        )
    else:
        out_qs = filter_outcomes_by_scope(
            tenant_id=validated_tenant,
            queryset=CollaborationOutcome.objects.for_tenant(validated_tenant),
            scope=scope,
            trusted_internal=trusted_internal,
        )
        if clean_campus_id is not None:
            out_qs = out_qs.filter(campus_id=clean_campus_id)
        if clean_dept_id is not None:
            out_qs = out_qs.filter(department_id=clean_dept_id)
        if resolved_from is not None:
            out_qs = out_qs.filter(achieved_date__gte=resolved_from)
        if resolved_to is not None:
            out_qs = out_qs.filter(achieved_date__lte=resolved_to)

        out_agg = out_qs.aggregate(
            **{
                str(t): Count("id", filter=Q(outcome_type=t))
                for t in CollaborationOutcomeType.values
            }
        )
        by_type_counts = {
            str(t): int(out_agg.get(str(t)) or 0)
            for t in CollaborationOutcomeType.values
        }
        outcome_metrics = IndustryOpsDashboardCollaborationOutcomes(
            total_count=sum(by_type_counts.values()),
            by_type=by_type_counts,
        )

    resolved_scope_level = scope.scope_level if scope is not None else ScopeLevel.TENANT
    return IndustryOpsDashboardSummary(
        as_of_date=tenant_local_today,
        tenant_timezone=tenant_tz.key,
        filters=IndustryOpsDashboardFilters(
            campus_id=clean_campus_id,
            department_id=clean_dept_id,
            date_from=resolved_from,
            date_to=resolved_to,
            industry_sector=clean_sector,
            scope_level=resolved_scope_level,
        ),
        metrics=IndustryOpsDashboardMetrics(
            companies=companies_metrics,
            mous=mous_metrics,
            internship_opportunities=opp_metrics,
            internship_applications=app_metrics,
            student_internships=intern_metrics,
            visits=visits_metrics,
            sponsored_projects=sponsored_metrics,
            expert_sessions=sessions_metrics,
            collaboration_outcomes=outcome_metrics,
        ),
    )
