"""Scoped read queries & batched O(1) enrichment selectors for IndustryOps."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, cast

from django.db.models import Count, Q, QuerySet, Subquery

from apps.accounts.models import User, UserStatus
from apps.core.exceptions import PermissionDeniedDomainError, ValidationDomainError
from apps.core.tenancy import coerce_uuid
from apps.documents.models import FileRecord
from apps.industryops.enums import (
    CollaborationOutcomeType,
    CompanyStatus,
    ExpertSessionStatus,
    IndustryVisitStatus,
    InteractionType,
    InternshipApplicationStatus,
    InternshipOpportunityStatus,
    MouStatus,
    SponsoredProjectStatus,
    StudentInternshipStatus,
)
from apps.industryops.models import (
    CollaborationOutcome,
    Company,
    CompanyContact,
    CompanyInteraction,
    ExpertSession,
    FacultyIndustryVisit,
    IndustryDocument,
    InternshipApplication,
    InternshipOpportunity,
    MouAgreement,
    MouStatusHistory,
    SponsoredProject,
    StudentInternship,
)
from apps.industryops.services.access import (
    COMPANY_DOCUMENT_VIEW_PERMISSIONS,
    COMPANY_OPTIONS_VIEW_PERMISSIONS,
    COMPANY_VIEW_PERMISSIONS,
    EXPERT_SESSION_VIEW_PERMISSIONS,
    INTERNSHIP_MANAGE_PERMISSIONS,
    MEMBER_SELECTOR_VIEW_PERMISSIONS,
    MOU_VIEW_PERMISSIONS,
    SPONSORED_PROJECT_MANAGE_PERMISSIONS,
    VISIT_VIEW_PERMISSIONS,
    assert_can_read_outcomes,
    assert_has_any_permission,
    assert_no_owned_only_internship_scope,
    assert_no_owned_only_outcome_scope,
    assert_no_owned_only_sponsored_project_scope,
    build_member_scope_filter,
    filter_companies_by_scope,
    filter_expert_sessions_by_scope,
    filter_internship_applications_by_scope,
    filter_internship_opportunities_by_scope,
    filter_mous_by_scope,
    filter_outcomes_by_scope,
    filter_sponsored_projects_by_scope,
    filter_student_internships_by_scope,
    filter_visits_by_scope,
    get_company_for_scope,
    get_mou_for_scope,
    require_matching_tenant,
    resolve_tenant_timezone,
)
from apps.industryops.services.mous import (
    MAX_MOU_EXPIRY_LOOKAHEAD_DAYS,
    resolve_tenant_local_today,
)
from apps.organizations.models import Campus, Department, Membership, MembershipStatus
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.selectors import (
    find_patent_ids_matching_search,
    find_publication_ids_matching_search,
    find_research_project_ids_matching_search,
    get_patent_summaries_by_ids,
    get_publication_summaries_by_ids,
    get_research_project_summaries_by_ids,
    list_sponsorable_research_projects_queryset,
    list_student_profiles_for_industryops_queryset,
    map_student_profiles_scope_info_for_industryops,
)

__all__ = [
    "ResearchProjectSponsorshipIndicator",
    "enrich_collaboration_outcomes",
    "enrich_companies",
    "enrich_company_documents",
    "enrich_company_interactions",
    "enrich_company_options",
    "enrich_expert_sessions",
    "enrich_industryops_candidate_members",
    "enrich_internship_applications",
    "enrich_internship_opportunities",
    "enrich_mou_status_history",
    "enrich_mous",
    "enrich_sponsorable_research_project_options",
    "enrich_sponsored_projects",
    "enrich_student_internships",
    "enrich_visits",
    "get_research_project_sponsorship_indicator",
    "list_collaboration_outcomes_queryset",
    "list_companies_queryset",
    "list_company_contacts_queryset",
    "list_company_documents_queryset",
    "list_company_interactions_queryset",
    "list_company_options_queryset",
    "list_expiring_mous_queryset",
    "list_expert_sessions_queryset",
    "list_industryops_candidate_members_queryset",
    "list_industryops_students_queryset",
    "list_internship_applications_queryset",
    "list_internship_opportunities_queryset",
    "list_mou_status_history_queryset",
    "list_mous_queryset",
    "list_sponsorable_research_project_options_queryset",
    "list_sponsored_projects_queryset",
    "list_student_internships_queryset",
    "list_visits_queryset",
]


def _member_name_map(
    *, tenant_id: uuid.UUID, membership_ids: set[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, str]]:
    if not membership_ids:
        return {}
    rows = (
        Membership.objects.select_related("user")
        .filter(tenant_id=tenant_id, id__in=membership_ids)
        .values_list("id", "user__full_name", "employee_code")
    )
    return {
        mid: (str(full_name or ""), str(code or "")) for mid, full_name, code in rows
    }


def list_companies_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    status_filter: str | None = None,
    industry_sector: str | None = None,
    owner_membership_id: uuid.UUID | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[Company]:
    """Return scoped Company queryset ordered deterministically by name."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        COMPANY_VIEW_PERMISSIONS,
        detail=(
            "Viewing partner companies requires industryops.companies.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    qs: QuerySet[Company] = Company.objects.for_tenant(validated_tenant).order_by(
        "name", "id"
    )
    qs = filter_companies_by_scope(
        tenant_id=validated_tenant,
        queryset=qs,
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if status_filter:
        if status_filter not in CompanyStatus.values:
            raise ValidationDomainError(
                f"Unsupported company status '{status_filter}'."
            )
        qs = qs.filter(status=status_filter)
    if industry_sector and industry_sector.strip():
        qs = qs.filter(industry_sector__icontains=industry_sector.strip())
    if owner_membership_id is not None:
        qs = qs.filter(owner_membership_id=coerce_uuid(owner_membership_id))
    clean_search = (search or "").strip()
    if clean_search:
        qs = qs.filter(
            Q(name__icontains=clean_search)
            | Q(industry_sector__icontains=clean_search)
            | Q(city__icontains=clean_search)
        )
    return qs


def enrich_companies(
    *, tenant_id: uuid.UUID, rows: Iterable[Company]
) -> list[dict[str, Any]]:
    """Enrich Company rows using bounded O(1) batched queries (zero N+1)."""
    validated_tenant = require_matching_tenant(tenant_id)
    items = list(rows)
    if not items:
        return []

    company_ids = {c.id for c in items}
    owner_ids = {
        c.owner_membership_id for c in items if c.owner_membership_id is not None
    }
    member_map = _member_name_map(tenant_id=validated_tenant, membership_ids=owner_ids)

    primary_by_company: dict[uuid.UUID, CompanyContact] = {}
    for pc in (
        CompanyContact.objects.for_tenant(validated_tenant)
        .filter(company_id__in=company_ids, is_primary=True, is_active=True)
        .only("id", "company_id", "full_name", "designation")
    ):
        primary_by_company[pc.company_id] = pc

    total_contacts_map: dict[uuid.UUID, int] = {
        row["company_id"]: int(row["cnt"])
        for row in CompanyContact.objects.for_tenant(validated_tenant)
        .filter(company_id__in=company_ids)
        .values("company_id")
        .annotate(cnt=Count("id"))
    }
    active_contacts_map: dict[uuid.UUID, int] = {
        row["company_id"]: int(row["cnt"])
        for row in CompanyContact.objects.for_tenant(validated_tenant)
        .filter(company_id__in=company_ids, is_active=True)
        .values("company_id")
        .annotate(cnt=Count("id"))
    }
    interactions_count_map: dict[uuid.UUID, int] = {
        row["company_id"]: int(row["cnt"])
        for row in CompanyInteraction.objects.for_tenant(validated_tenant)
        .filter(company_id__in=company_ids)
        .values("company_id")
        .annotate(cnt=Count("id"))
    }
    documents_count_map: dict[uuid.UUID, int] = {
        row["company_id"]: int(row["cnt"])
        for row in IndustryDocument.objects.for_tenant(validated_tenant)
        .filter(company_id__in=company_ids)
        .values("company_id")
        .annotate(cnt=Count("id"))
    }

    enriched: list[dict[str, Any]] = []
    for comp in items:
        owner_name, owner_code = (
            member_map.get(comp.owner_membership_id, ("", ""))
            if comp.owner_membership_id
            else ("", "")
        )
        primary_contact = primary_by_company.get(comp.id)
        enriched.append(
            {
                "id": comp.id,
                "tenant_id": comp.tenant_id,
                "name": comp.name,
                "industry_sector": comp.industry_sector,
                "website": comp.website,
                "city": comp.city,
                "address": comp.address,
                "status": comp.status,
                "owner_membership_id": comp.owner_membership_id,
                "owner_name": owner_name or None,
                "owner_employee_code": owner_code or None,
                "primary_contact_id": primary_contact.id if primary_contact else None,
                "primary_contact_name": (
                    primary_contact.full_name if primary_contact else None
                ),
                "primary_contact_designation": (
                    primary_contact.designation if primary_contact else None
                ),
                "contacts_count": total_contacts_map.get(comp.id, 0),
                "active_contacts_count": active_contacts_map.get(comp.id, 0),
                "interactions_count": interactions_count_map.get(comp.id, 0),
                "documents_count": documents_count_map.get(comp.id, 0),
                "created_at": comp.created_at,
                "updated_at": comp.updated_at,
            }
        )
    return enriched


def list_company_contacts_queryset(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    is_active: bool | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[CompanyContact]:
    """Return contacts belonging to a scoped partner company."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        COMPANY_VIEW_PERMISSIONS,
        detail=(
            "Viewing company contacts requires industryops.companies.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    company = get_company_for_scope(
        tenant_id=validated_tenant,
        company_id=company_id,
        scope=scope,
        action_label="Viewing contacts for this partner company",
        trusted_internal=trusted_internal,
    )
    qs: QuerySet[CompanyContact] = CompanyContact.objects.for_tenant(
        validated_tenant
    ).filter(company_id=company.id)
    if is_active is not None:
        qs = qs.filter(is_active=is_active)
    clean_search = (search or "").strip()
    if clean_search:
        qs = qs.filter(
            Q(full_name__icontains=clean_search)
            | Q(designation__icontains=clean_search)
            | Q(department__icontains=clean_search)
        )
    return qs.order_by("-is_primary", "-is_active", "full_name", "id")


def list_company_interactions_queryset(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    interaction_type: str | None = None,
    contact_id: uuid.UUID | None = None,
    occurred_from: datetime | None = None,
    occurred_to: datetime | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[CompanyInteraction]:
    """Return chronological interaction log entries for a scoped company."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        COMPANY_VIEW_PERMISSIONS,
        detail=(
            "Viewing company interactions requires industryops.companies.view "
            "permission."
        ),
        trusted_internal=trusted_internal,
    )
    company = get_company_for_scope(
        tenant_id=validated_tenant,
        company_id=company_id,
        scope=scope,
        action_label="Viewing interactions for this partner company",
        trusted_internal=trusted_internal,
    )
    qs: QuerySet[CompanyInteraction] = CompanyInteraction.objects.for_tenant(
        validated_tenant
    ).filter(company_id=company.id)
    if interaction_type:
        if interaction_type not in InteractionType.values:
            raise ValidationDomainError(
                f"Unsupported interaction_type '{interaction_type}'."
            )
        qs = qs.filter(interaction_type=interaction_type)
    if contact_id is not None:
        qs = qs.filter(contact_id=coerce_uuid(contact_id))
    if occurred_from is not None:
        qs = qs.filter(occurred_at__gte=occurred_from)
    if occurred_to is not None:
        qs = qs.filter(occurred_at__lte=occurred_to)
    clean_search = (search or "").strip()
    if clean_search:
        qs = qs.filter(
            Q(subject__icontains=clean_search) | Q(notes__icontains=clean_search)
        )
    return qs.order_by("-occurred_at", "-created_at", "id")


def enrich_company_interactions(
    *, tenant_id: uuid.UUID, rows: Iterable[CompanyInteraction]
) -> list[dict[str, Any]]:
    """Enrich CompanyInteraction rows without exposing contact email/phone."""
    validated_tenant = require_matching_tenant(tenant_id)
    items = list(rows)
    if not items:
        return []

    contact_ids = {r.contact_id for r in items if r.contact_id is not None}
    logger_ids = {r.logged_by_membership_id for r in items}

    contacts_by_id: dict[uuid.UUID, tuple[str, str]] = {}
    if contact_ids:
        for cid, cname, cdesig in (
            CompanyContact.objects.for_tenant(validated_tenant)
            .filter(id__in=contact_ids)
            .values_list("id", "full_name", "designation")
        ):
            contacts_by_id[cid] = (str(cname or ""), str(cdesig or ""))

    member_map = _member_name_map(tenant_id=validated_tenant, membership_ids=logger_ids)

    enriched: list[dict[str, Any]] = []
    for row in items:
        contact_name, contact_desig = (
            contacts_by_id.get(row.contact_id, ("", "")) if row.contact_id else ("", "")
        )
        logger_name, logger_code = member_map.get(row.logged_by_membership_id, ("", ""))
        enriched.append(
            {
                "id": row.id,
                "tenant_id": row.tenant_id,
                "company_id": row.company_id,
                "contact_id": row.contact_id,
                "contact_name": contact_name or None,
                "contact_designation": contact_desig or None,
                "interaction_type": row.interaction_type,
                "subject": row.subject,
                "notes": row.notes,
                "occurred_at": row.occurred_at,
                "logged_by_membership_id": row.logged_by_membership_id,
                "logged_by_name": logger_name or None,
                "logged_by_employee_code": logger_code or None,
                "created_at": row.created_at,
            }
        )
    return enriched


def list_company_documents_queryset(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    mou_id: uuid.UUID | None = None,
    sponsored_project_id: uuid.UUID | None = None,
    trusted_internal: bool = False,
) -> QuerySet[IndustryDocument]:
    """Return attached non-SOW IndustryDocuments for a scoped partner company."""
    validated_tenant = require_matching_tenant(tenant_id)
    if sponsored_project_id is not None:
        raise ValidationDomainError(
            "sponsored_project_id is not supported on company document endpoints; "
            "use dedicated /api/v1/industryops/sponsored-projects/{id}/sow/ routes.",
            field_errors={
                "sponsored_project_id": [
                    {
                        "code": "UNSUPPORTED_FILTER",
                        "message": (
                            "SOW documents are isolated from company document listings."
                        ),
                    }
                ]
            },
        )
    assert_has_any_permission(
        caller_permissions,
        COMPANY_DOCUMENT_VIEW_PERMISSIONS,
        detail=(
            "Viewing company documents requires industryops.companies.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    company = get_company_for_scope(
        tenant_id=validated_tenant,
        company_id=company_id,
        scope=scope,
        action_label="Viewing documents for this partner company",
        trusted_internal=trusted_internal,
    )
    qs: QuerySet[IndustryDocument] = IndustryDocument.objects.for_tenant(
        validated_tenant
    ).filter(company_id=company.id, sponsored_project_id__isnull=True)
    if mou_id is not None:
        qs = qs.filter(mou_id=coerce_uuid(mou_id))
    return qs.order_by("-created_at", "id")


def enrich_company_documents(
    *, tenant_id: uuid.UUID, rows: Iterable[IndustryDocument]
) -> list[dict[str, Any]]:
    """Enrich non-SOW IndustryDocument rows with private FileRecord metadata."""
    validated_tenant = require_matching_tenant(tenant_id)
    items = list(rows)
    if not items:
        return []

    file_ids = {r.file_record_id for r in items}
    files_by_id: dict[uuid.UUID, FileRecord] = {
        fr.id: fr
        for fr in FileRecord.objects.filter(tenant_id=validated_tenant, id__in=file_ids)
    }
    uploader_ids = {
        fr.uploaded_by_membership_id
        for fr in files_by_id.values()
        if fr.uploaded_by_membership_id is not None
    }
    member_map = _member_name_map(
        tenant_id=validated_tenant, membership_ids=uploader_ids
    )

    enriched: list[dict[str, Any]] = []
    for doc in items:
        fr = files_by_id.get(doc.file_record_id)
        uploader_id = fr.uploaded_by_membership_id if fr else None
        uploader_name, _ = (
            member_map.get(uploader_id, ("", "")) if uploader_id else ("", "")
        )
        enriched.append(
            {
                "id": doc.id,
                "tenant_id": doc.tenant_id,
                "company_id": doc.company_id,
                "mou_id": doc.mou_id,
                "file_record_id": doc.file_record_id,
                "title": doc.title,
                "original_filename": fr.original_filename if fr else "",
                "mime_type": fr.mime_type if fr else "",
                "size_bytes": fr.size_bytes if fr else 0,
                "upload_status": fr.upload_status if fr else "",
                "scan_status": fr.scan_status if fr else "",
                "uploaded_by_membership_id": uploader_id,
                "uploaded_by_name": uploader_name or None,
                "created_at": doc.created_at,
            }
        )
    return enriched


def list_company_options_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[Company]:
    """Return active-tenant non-INACTIVE partner options across CRM owner scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        COMPANY_OPTIONS_VIEW_PERMISSIONS,
        detail=(
            "Listing partner company options requires industryops.visits.manage, "
            "industryops.companies.manage, or industryops.companies.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    if scope is None and not trusted_internal:
        raise PermissionDeniedDomainError(
            "Institutional workspace scope is required for listing company options."
        )
    qs = (
        Company.objects.for_tenant(validated_tenant)
        .filter(status__in=[CompanyStatus.PROSPECT, CompanyStatus.ACTIVE])
        .only("id", "name", "status", "industry_sector", "city")
    )
    clean_search = (search or "").strip()
    if clean_search:
        qs = qs.filter(
            Q(name__icontains=clean_search)
            | Q(industry_sector__icontains=clean_search)
            | Q(city__icontains=clean_search)
        )
    return qs.order_by("name", "id")


def enrich_company_options(*, rows: Iterable[Company]) -> list[dict[str, Any]]:
    """Serialize strictly non-PII non-CRM partner option fields."""
    return [
        {
            "id": company.id,
            "name": company.name,
            "status": company.status,
            "industry_sector": company.industry_sector,
            "city": company.city,
        }
        for company in rows
    ]


def list_industryops_candidate_members_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    caller_roles: Iterable[str] | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[Membership]:
    """Return active scoped members for partner, visit & session selectors."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        MEMBER_SELECTOR_VIEW_PERMISSIONS,
        detail=(
            "Listing IndustryOps member candidates requires industryops.companies.view,"
            " industryops.companies.manage, or industryops.visits.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    if scope is None and not trusted_internal:
        raise PermissionDeniedDomainError(
            "Institutional workspace scope is required for "
            "listing partner owner candidates."
        )

    qs = (
        Membership.objects.select_related("user")
        .filter(
            tenant_id=validated_tenant,
            status=MembershipStatus.ACTIVE,
            user__status=UserStatus.ACTIVE,
        )
        .only(
            "id",
            "employee_code",
            "primary_campus_id",
            "primary_department_id",
            "user__full_name",
        )
    )
    if scope is not None:
        scope_q = build_member_scope_filter(
            scope=scope,
            caller_roles=caller_roles,
            caller_permissions=caller_permissions,
        )
        if scope_q is None:
            return qs.none()
        qs = qs.filter(scope_q)
    if campus_id is not None:
        qs = qs.filter(primary_campus_id=coerce_uuid(campus_id))
    if department_id is not None:
        qs = qs.filter(primary_department_id=coerce_uuid(department_id))
    clean_search = (search or "").strip()
    if clean_search:
        qs = qs.filter(
            Q(user__full_name__icontains=clean_search)
            | Q(employee_code__icontains=clean_search)
        )
    return qs.order_by("user__full_name", "id")


def enrich_industryops_candidate_members(
    *, rows: Iterable[Membership]
) -> list[dict[str, Any]]:
    """Serialize minimal non-PII staff selector fields."""
    return [
        {
            "id": member.id,
            "full_name": cast(User, member.user).full_name,
            "employee_code": member.employee_code,
            "primary_campus_id": member.primary_campus_id,
            "primary_department_id": member.primary_department_id,
        }
        for member in rows
    ]


def list_mous_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    status_filter: str | None = None,
    company_id: uuid.UUID | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[MouAgreement]:
    """Return D-07 scoped MoU agreements ordered newest first."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        MOU_VIEW_PERMISSIONS,
        detail=(
            "Viewing MoU agreements requires industryops.mous.manage or "
            "industryops.companies.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    qs: QuerySet[MouAgreement] = MouAgreement.objects.for_tenant(validated_tenant)
    qs = filter_mous_by_scope(
        tenant_id=validated_tenant,
        queryset=qs,
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if status_filter:
        if status_filter not in MouStatus.values:
            raise ValidationDomainError(f"Unsupported MoU status '{status_filter}'.")
        qs = qs.filter(status=status_filter)
    if company_id is not None:
        qs = qs.filter(company_id=coerce_uuid(company_id))
    if campus_id is not None:
        qs = qs.filter(campus_id=coerce_uuid(campus_id))
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    clean_search = (search or "").strip()
    if clean_search:
        matching_company_ids = (
            Company.objects.for_tenant(validated_tenant)
            .filter(name__icontains=clean_search)
            .values("id")
        )
        qs = qs.filter(
            Q(reference_number__icontains=clean_search)
            | Q(title__icontains=clean_search)
            | Q(scope_summary__icontains=clean_search)
            | Q(company_id__in=Subquery(matching_company_ids))
        )
    return qs.order_by("-created_at", "id")


def list_expiring_mous_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    days: int = MAX_MOU_EXPIRY_LOOKAHEAD_DAYS,
    now: datetime | None = None,
    as_of_date: date | None = None,
    trusted_internal: bool = False,
) -> QuerySet[MouAgreement]:
    """Return in-scope ACTIVE/EXPIRING_SOON MoUs with end_date <= local_today + days."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        MOU_VIEW_PERMISSIONS,
        detail=(
            "Viewing expiring MoU agreements requires industryops.mous.manage or "
            "industryops.companies.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    if isinstance(days, bool) or not isinstance(days, int) or days < 0 or days > 36500:
        raise ValidationDomainError(
            "Query parameter 'days' must be a non-negative integer (0-36500)."
        )
    tenant_today = resolve_tenant_local_today(
        tenant_id=validated_tenant,
        now=now,
        as_of_date=as_of_date,
    )
    horizon_end = tenant_today + timedelta(days=days)
    qs: QuerySet[MouAgreement] = MouAgreement.objects.for_tenant(
        validated_tenant
    ).filter(
        status__in=[MouStatus.ACTIVE, MouStatus.EXPIRING_SOON],
        end_date__isnull=False,
        end_date__lte=horizon_end,
    )
    qs = filter_mous_by_scope(
        tenant_id=validated_tenant,
        queryset=qs,
        scope=scope,
        trusted_internal=trusted_internal,
    )
    return qs.order_by("end_date", "id")


def list_mou_status_history_queryset(
    *,
    tenant_id: uuid.UUID,
    mou_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    trusted_internal: bool = False,
) -> QuerySet[MouStatusHistory]:
    """Return immutable MouStatusHistory entries for a D-07 scoped MoU."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        MOU_VIEW_PERMISSIONS,
        detail=(
            "Viewing MoU status history requires industryops.mous.manage or "
            "industryops.companies.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    mou = get_mou_for_scope(
        tenant_id=validated_tenant,
        mou_id=mou_id,
        scope=scope,
        action_label="Viewing status history for this MoU",
        trusted_internal=trusted_internal,
    )
    return (
        MouStatusHistory.objects.for_tenant(validated_tenant)
        .filter(mou_id=mou.id)
        .order_by("-changed_at", "id")
    )


def enrich_mous(
    *,
    tenant_id: uuid.UUID,
    rows: Iterable[MouAgreement],
    now: datetime | None = None,
    as_of_date: date | None = None,
) -> list[dict[str, Any]]:
    """Enrich MoU rows using batched O(1) lookups for company, org, lineage, & PDF."""
    validated_tenant = require_matching_tenant(tenant_id)
    items = list(rows)
    if not items:
        return []

    mou_ids = [m.id for m in items]
    company_ids = {m.company_id for m in items}
    campus_ids = {m.campus_id for m in items if m.campus_id is not None}
    department_ids = {m.department_id for m in items if m.department_id is not None}
    predecessor_ids = {
        m.predecessor_mou_id for m in items if m.predecessor_mou_id is not None
    }
    signed_doc_ids = {
        m.signed_document_id for m in items if m.signed_document_id is not None
    }
    creator_ids = {m.created_by_membership_id for m in items}

    companies_by_id: dict[uuid.UUID, tuple[str, str]] = {
        cid: (str(name), str(status))
        for cid, name, status in Company.objects.for_tenant(validated_tenant)
        .filter(id__in=company_ids)
        .values_list("id", "name", "status")
    }
    campuses_by_id: dict[uuid.UUID, str] = (
        {
            cid: str(name)
            for cid, name in Campus.objects.for_tenant(validated_tenant)
            .filter(id__in=campus_ids)
            .values_list("id", "name")
        }
        if campus_ids
        else {}
    )
    departments_by_id: dict[uuid.UUID, str] = (
        {
            did: str(name)
            for did, name in Department.objects.for_tenant(validated_tenant)
            .filter(id__in=department_ids)
            .values_list("id", "name")
        }
        if department_ids
        else {}
    )
    predecessors_by_id: dict[uuid.UUID, tuple[str, str]] = (
        {
            mid: (str(ref), str(st))
            for mid, ref, st in MouAgreement.objects.for_tenant(validated_tenant)
            .filter(id__in=predecessor_ids)
            .values_list("id", "reference_number", "status")
        }
        if predecessor_ids
        else {}
    )
    successors_by_pred_id: dict[uuid.UUID, tuple[uuid.UUID, str, str]] = {}
    for pred_id, succ_id, succ_ref, succ_status in (
        MouAgreement.objects.for_tenant(validated_tenant)
        .filter(predecessor_mou_id__in=mou_ids)
        .values_list("predecessor_mou_id", "id", "reference_number", "status")
    ):
        if pred_id is not None:
            successors_by_pred_id[pred_id] = (succ_id, str(succ_ref), str(succ_status))

    files_by_id: dict[uuid.UUID, tuple[str, str]] = (
        {
            fid: (str(fname), str(up_status))
            for fid, fname, up_status in FileRecord.objects.filter(
                tenant_id=validated_tenant, id__in=signed_doc_ids
            ).values_list("id", "original_filename", "upload_status")
        }
        if signed_doc_ids
        else {}
    )
    member_map = _member_name_map(
        tenant_id=validated_tenant, membership_ids=creator_ids
    )
    tenant_today = resolve_tenant_local_today(
        tenant_id=validated_tenant,
        now=now,
        as_of_date=as_of_date,
    )

    enriched: list[dict[str, Any]] = []
    for mou in items:
        comp_name, comp_status = companies_by_id.get(mou.company_id, ("", ""))
        pred_ref, _ = (
            predecessors_by_id.get(mou.predecessor_mou_id, ("", ""))
            if mou.predecessor_mou_id
            else ("", "")
        )
        succ_tuple = successors_by_pred_id.get(mou.id)
        doc_fname, doc_status = (
            files_by_id.get(mou.signed_document_id, ("", ""))
            if mou.signed_document_id
            else ("", "")
        )
        creator_name, _ = member_map.get(mou.created_by_membership_id, ("", ""))
        days_remaining = (
            (mou.end_date - tenant_today).days if mou.end_date is not None else None
        )
        enriched.append(
            {
                "id": mou.id,
                "tenant_id": mou.tenant_id,
                "company_id": mou.company_id,
                "company_name": comp_name or None,
                "company_status": comp_status or None,
                "campus_id": mou.campus_id,
                "campus_name": (
                    campuses_by_id.get(mou.campus_id) if mou.campus_id else None
                ),
                "department_id": mou.department_id,
                "department_name": (
                    departments_by_id.get(mou.department_id)
                    if mou.department_id
                    else None
                ),
                "predecessor_mou_id": mou.predecessor_mou_id,
                "predecessor_reference_number": pred_ref or None,
                "successor_mou_id": succ_tuple[0] if succ_tuple else None,
                "successor_reference_number": succ_tuple[1] if succ_tuple else None,
                "successor_status": succ_tuple[2] if succ_tuple else None,
                "reference_number": mou.reference_number,
                "title": mou.title,
                "scope_summary": mou.scope_summary,
                "start_date": mou.start_date,
                "end_date": mou.end_date,
                "days_remaining": days_remaining,
                "renewal_status": mou.renewal_status,
                "status": mou.status,
                "signed_document_id": mou.signed_document_id,
                "signed_document_filename": doc_fname or None,
                "signed_document_upload_status": doc_status or None,
                "created_by_membership_id": mou.created_by_membership_id,
                "created_by_name": creator_name or None,
                "created_at": mou.created_at,
                "updated_at": mou.updated_at,
            }
        )
    return enriched


def enrich_mou_status_history(
    *, tenant_id: uuid.UUID, rows: Iterable[MouStatusHistory]
) -> list[dict[str, Any]]:
    """Enrich append-only MoU status transitions with actor labels."""
    validated_tenant = require_matching_tenant(tenant_id)
    items = list(rows)
    if not items:
        return []
    actor_ids = {
        r.changed_by_membership_id
        for r in items
        if r.changed_by_membership_id is not None
    }
    member_map = _member_name_map(tenant_id=validated_tenant, membership_ids=actor_ids)
    return [
        {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "mou_id": row.mou_id,
            "from_status": row.from_status,
            "to_status": row.to_status,
            "changed_by_membership_id": row.changed_by_membership_id,
            "changed_by_name": (
                member_map.get(row.changed_by_membership_id, ("", ""))[0] or None
                if row.changed_by_membership_id is not None
                else "Automated Beat Sweep"
            ),
            "changed_by_employee_code": (
                member_map.get(row.changed_by_membership_id, ("", ""))[1] or None
                if row.changed_by_membership_id is not None
                else None
            ),
            "remarks": row.remarks,
            "changed_at": row.changed_at,
        }
        for row in items
    ]


# ---------------------------------------------------------------------------
# M6.4: Internship Selector, Opportunities, Applications & Placements
# ---------------------------------------------------------------------------


def list_industryops_students_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    graduation_year: int | None = None,
    status: str | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[Any]:
    """Return scoped 9-field StudentProfile queryset for internships.manage."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_MANAGE_PERMISSIONS,
        detail=(
            "Viewing the IndustryOps student selector requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    assert_no_owned_only_internship_scope(
        scope=scope,
        action_label="Viewing IndustryOps students",
        trusted_internal=trusted_internal,
    )
    return list_student_profiles_for_industryops_queryset(
        tenant_id=validated_tenant,
        scope=scope,
        campus_id=campus_id,
        department_id=department_id,
        graduation_year=graduation_year,
        status=status,
        search=search,
        trusted_internal=trusted_internal,
    )


def list_internship_opportunities_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    company_id: uuid.UUID | None = None,
    status: str | None = None,
    department_id: uuid.UUID | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[InternshipOpportunity]:
    """Return strictly scoped internship opportunities matching filters."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_MANAGE_PERMISSIONS,
        detail=(
            "Viewing internship opportunities requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    qs = filter_internship_opportunities_by_scope(
        tenant_id=validated_tenant,
        queryset=InternshipOpportunity.objects.for_tenant(validated_tenant),
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if company_id is not None:
        qs = qs.filter(company_id=coerce_uuid(company_id))
    if status:
        if status not in InternshipOpportunityStatus.values:
            raise ValidationDomainError(f"Unsupported opportunity status '{status}'.")
        qs = qs.filter(status=status)
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    clean_search = (search or "").strip()
    if clean_search:
        qs = qs.filter(
            Q(title__icontains=clean_search) | Q(description__icontains=clean_search)
        )
    return qs.order_by("-created_at", "id")


def enrich_internship_opportunities(
    *, tenant_id: uuid.UUID, rows: Iterable[InternshipOpportunity]
) -> list[dict[str, Any]]:
    """Enrich opportunities with company, org, capacity, and counts (zero PII)."""
    validated_tenant = require_matching_tenant(tenant_id)
    opps = list(rows)
    if not opps:
        return []

    opp_ids = {opp.id for opp in opps}
    company_ids = {opp.company_id for opp in opps}
    mou_ids = {opp.mou_id for opp in opps if opp.mou_id is not None}
    dept_ids = {opp.department_id for opp in opps if opp.department_id is not None}

    companies_map: dict[uuid.UUID, tuple[str, str]] = {
        cid: (str(name), str(st))
        for cid, name, st in Company.objects.for_tenant(validated_tenant)
        .filter(id__in=company_ids)
        .values_list("id", "name", "status")
    }
    mou_refs: dict[uuid.UUID, str] = (
        dict(
            MouAgreement.objects.for_tenant(validated_tenant)
            .filter(id__in=mou_ids)
            .values_list("id", "reference_number")
        )
        if mou_ids
        else {}
    )
    depts_map: dict[uuid.UUID, tuple[str, uuid.UUID]] = (
        {
            did: (str(name), cid)
            for did, name, cid in Department.objects.for_tenant(validated_tenant)
            .filter(id__in=dept_ids)
            .values_list("id", "name", "campus_id")
        }
        if dept_ids
        else {}
    )
    total_apps_map: dict[uuid.UUID, int] = dict(
        InternshipApplication.objects.for_tenant(validated_tenant)
        .filter(opportunity_id__in=opp_ids)
        .values("opportunity_id")
        .annotate(cnt=Count("id"))
        .values_list("opportunity_id", "cnt")
    )
    selected_apps_map: dict[uuid.UUID, int] = dict(
        InternshipApplication.objects.for_tenant(validated_tenant)
        .filter(
            opportunity_id__in=opp_ids,
            status=InternshipApplicationStatus.SELECTED,
        )
        .values("opportunity_id")
        .annotate(cnt=Count("id"))
        .values_list("opportunity_id", "cnt")
    )
    standalone_map: dict[uuid.UUID, int] = dict(
        StudentInternship.objects.for_tenant(validated_tenant)
        .filter(opportunity_id__in=opp_ids, application_id__isnull=True)
        .values("opportunity_id")
        .annotate(cnt=Count("id"))
        .values_list("opportunity_id", "cnt")
    )

    result: list[dict[str, Any]] = []
    for opp in opps:
        comp_name, comp_status = companies_map.get(opp.company_id, ("", ""))
        dept_name, campus_id = (
            depts_map.get(opp.department_id, (None, None))
            if opp.department_id is not None
            else (None, None)
        )
        occupied = int(selected_apps_map.get(opp.id, 0)) + int(
            standalone_map.get(opp.id, 0)
        )
        remaining = max(0, int(opp.openings_count) - occupied)
        result.append(
            {
                "id": opp.id,
                "tenant_id": opp.tenant_id,
                "company_id": opp.company_id,
                "company_name": comp_name or None,
                "company_status": comp_status or None,
                "mou_id": opp.mou_id,
                "mou_reference_number": (
                    mou_refs.get(opp.mou_id) if opp.mou_id is not None else None
                ),
                "department_id": opp.department_id,
                "department_name": dept_name,
                "campus_id": campus_id,
                "title": opp.title,
                "description": opp.description,
                "openings_count": opp.openings_count,
                "selected_count": occupied,
                "remaining_openings": remaining,
                "stipend_paise": opp.stipend_paise,
                "application_deadline": opp.application_deadline,
                "source_channel": opp.source_channel,
                "status": opp.status,
                "created_by_membership_id": opp.created_by_membership_id,
                "applications_count": int(total_apps_map.get(opp.id, 0)),
                "created_at": opp.created_at,
                "updated_at": opp.updated_at,
            }
        )
    return result


def list_internship_applications_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    opportunity_id: uuid.UUID | None = None,
    company_id: uuid.UUID | None = None,
    status: str | None = None,
    department_id: uuid.UUID | None = None,
    trusted_internal: bool = False,
) -> QuerySet[InternshipApplication]:
    """Return scoped InternshipApplication queryset matching filters (UUID-only)."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_MANAGE_PERMISSIONS,
        detail=(
            "Viewing internship applications requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    qs = filter_internship_applications_by_scope(
        tenant_id=validated_tenant,
        queryset=InternshipApplication.objects.for_tenant(validated_tenant),
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if opportunity_id is not None:
        qs = qs.filter(opportunity_id=coerce_uuid(opportunity_id))
    if company_id is not None:
        comp_opps = InternshipOpportunity.objects.for_tenant(validated_tenant).filter(
            company_id=coerce_uuid(company_id)
        )
        qs = qs.filter(opportunity_id__in=Subquery(comp_opps.values("id")))
    if department_id is not None:
        did = coerce_uuid(department_id)
        dept_student_ids = [
            sid
            for sid, (_, stu_did) in map_student_profiles_scope_info_for_industryops(
                tenant_id=validated_tenant,
                student_profile_ids=set(
                    qs.values_list("student_profile_id", flat=True)
                ),
            ).items()
            if stu_did == did
        ]
        qs = qs.filter(student_profile_id__in=dept_student_ids)
    if status:
        if status not in InternshipApplicationStatus.values:
            raise ValidationDomainError(f"Unsupported application status '{status}'.")
        qs = qs.filter(status=status)
    return qs.order_by("-applied_at", "id")


def enrich_internship_applications(
    *, tenant_id: uuid.UUID, rows: Iterable[InternshipApplication]
) -> list[dict[str, Any]]:
    """Enrich applications with partner/opportunity metadata (UUID student ID only)."""
    validated_tenant = require_matching_tenant(tenant_id)
    apps = list(rows)
    if not apps:
        return []

    app_ids = {a.id for a in apps}
    opp_ids = {a.opportunity_id for a in apps}
    student_ids = {a.student_profile_id for a in apps}

    opps_map = {
        opp.id: opp
        for opp in InternshipOpportunity.objects.for_tenant(validated_tenant).filter(
            id__in=opp_ids
        )
    }
    comp_ids = {opp.company_id for opp in opps_map.values()}
    company_names: dict[uuid.UUID, str] = (
        dict(
            Company.objects.for_tenant(validated_tenant)
            .filter(id__in=comp_ids)
            .values_list("id", "name")
        )
        if comp_ids
        else {}
    )
    student_loc_map = map_student_profiles_scope_info_for_industryops(
        tenant_id=validated_tenant, student_profile_ids=student_ids
    )
    linked_internship_map: dict[uuid.UUID, uuid.UUID] = {
        cast(uuid.UUID, app_id): intern_id
        for app_id, intern_id in StudentInternship.objects.for_tenant(validated_tenant)
        .filter(application_id__in=app_ids)
        .values_list("application_id", "id")
        if app_id is not None
    }

    result: list[dict[str, Any]] = []
    for row in apps:
        opp = opps_map.get(row.opportunity_id)
        cid, did = student_loc_map.get(row.student_profile_id, (None, None))
        result.append(
            {
                "id": row.id,
                "tenant_id": row.tenant_id,
                "opportunity_id": row.opportunity_id,
                "opportunity_title": opp.title if opp else None,
                "opportunity_status": opp.status if opp else None,
                "company_id": opp.company_id if opp else None,
                "company_name": (company_names.get(opp.company_id) if opp else None),
                "department_id": opp.department_id
                if opp and opp.department_id
                else did,
                "campus_id": cid,
                "student_profile_id": row.student_profile_id,
                "status": row.status,
                "applied_at": row.applied_at,
                "recorded_by_membership_id": row.recorded_by_membership_id,
                "notes": row.notes,
                "student_internship_id": linked_internship_map.get(row.id),
                "created_at": row.created_at,
                "updated_at": row.updated_at,
            }
        )
    return result


def list_student_internships_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    company_id: uuid.UUID | None = None,
    opportunity_id: uuid.UUID | None = None,
    status: str | None = None,
    department_id: uuid.UUID | None = None,
    converted_to_full_time: bool | None = None,
    trusted_internal: bool = False,
) -> QuerySet[StudentInternship]:
    """Return scoped StudentInternship queryset (UUID-only student ID)."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_MANAGE_PERMISSIONS,
        detail=(
            "Viewing student internships requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    qs = filter_student_internships_by_scope(
        tenant_id=validated_tenant,
        queryset=StudentInternship.objects.for_tenant(validated_tenant),
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if company_id is not None:
        qs = qs.filter(company_id=coerce_uuid(company_id))
    if opportunity_id is not None:
        qs = qs.filter(opportunity_id=coerce_uuid(opportunity_id))
    if status:
        if status not in StudentInternshipStatus.values:
            raise ValidationDomainError(f"Unsupported internship status '{status}'.")
        qs = qs.filter(status=status)
    if converted_to_full_time is not None:
        qs = qs.filter(converted_to_full_time=converted_to_full_time)
    if department_id is not None:
        did = coerce_uuid(department_id)
        dept_student_ids = [
            sid
            for sid, (_, stu_did) in map_student_profiles_scope_info_for_industryops(
                tenant_id=validated_tenant,
                student_profile_ids=set(
                    qs.values_list("student_profile_id", flat=True)
                ),
            ).items()
            if stu_did == did
        ]
        qs = qs.filter(student_profile_id__in=dept_student_ids)
    return qs.order_by("-start_date", "-created_at", "id")


def enrich_student_internships(
    *, tenant_id: uuid.UUID, rows: Iterable[StudentInternship]
) -> list[dict[str, Any]]:
    """Enrich placements with company, opportunity & cert metadata (zero PII)."""
    validated_tenant = require_matching_tenant(tenant_id)
    internships = list(rows)
    if not internships:
        return []

    comp_ids = {r.company_id for r in internships}
    opp_ids = {r.opportunity_id for r in internships if r.opportunity_id is not None}
    mentor_ids = {
        r.faculty_mentor_membership_id
        for r in internships
        if r.faculty_mentor_membership_id is not None
    }
    cert_ids = {
        r.certificate_file_id for r in internships if r.certificate_file_id is not None
    }
    student_ids = {r.student_profile_id for r in internships}

    company_names: dict[uuid.UUID, str] = dict(
        Company.objects.for_tenant(validated_tenant)
        .filter(id__in=comp_ids)
        .values_list("id", "name")
    )
    opp_titles: dict[uuid.UUID, str] = (
        dict(
            InternshipOpportunity.objects.for_tenant(validated_tenant)
            .filter(id__in=opp_ids)
            .values_list("id", "title")
        )
        if opp_ids
        else {}
    )
    mentor_map = (
        _member_name_map(tenant_id=validated_tenant, membership_ids=mentor_ids)
        if mentor_ids
        else {}
    )
    cert_docs_map: dict[uuid.UUID, tuple[str, str]] = (
        {
            fid: (str(fname), str(st))
            for fid, fname, st in FileRecord.objects.for_tenant(validated_tenant)
            .filter(id__in=cert_ids)
            .values_list("id", "original_filename", "upload_status")
        }
        if cert_ids
        else {}
    )
    student_loc_map = map_student_profiles_scope_info_for_industryops(
        tenant_id=validated_tenant, student_profile_ids=student_ids
    )

    result: list[dict[str, Any]] = []
    for row in internships:
        cid, did = student_loc_map.get(row.student_profile_id, (None, None))
        cert_fname, cert_status = (
            cert_docs_map.get(row.certificate_file_id, ("", ""))
            if row.certificate_file_id is not None
            else ("", "")
        )
        mentor_name = (
            mentor_map.get(row.faculty_mentor_membership_id, ("", ""))[0]
            if row.faculty_mentor_membership_id is not None
            else ""
        )
        result.append(
            {
                "id": row.id,
                "tenant_id": row.tenant_id,
                "student_profile_id": row.student_profile_id,
                "company_id": row.company_id,
                "company_name": company_names.get(row.company_id),
                "opportunity_id": row.opportunity_id,
                "opportunity_title": (
                    opp_titles.get(row.opportunity_id)
                    if row.opportunity_id is not None
                    else None
                ),
                "application_id": row.application_id,
                "faculty_mentor_membership_id": row.faculty_mentor_membership_id,
                "faculty_mentor_name": mentor_name or None,
                "role_title": row.role_title,
                "start_date": row.start_date,
                "end_date": row.end_date,
                "status": row.status,
                "converted_to_full_time": row.converted_to_full_time,
                "certificate_file_id": row.certificate_file_id,
                "has_certificate": row.certificate_file_id is not None,
                "certificate_filename": cert_fname or None,
                "certificate_upload_status": cert_status or None,
                "department_id": did,
                "campus_id": cid,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
            }
        )
    return result


# ---------------------------------------------------------------------------
# M6.5: Industry Visits & Expert Sessions Selectors & Enrichment
# ---------------------------------------------------------------------------


def _assert_date_range(date_from: date | None, date_to: date | None) -> None:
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


def list_visits_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    caller_roles: Iterable[str] | None = None,
    company_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    campus_id: uuid.UUID | None = None,
    status: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[FacultyIndustryVisit]:
    """Return scoped FacultyIndustryVisit queryset with calendar & search filters."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        VISIT_VIEW_PERMISSIONS,
        detail=(
            "Viewing industry visits requires industryops.visits.manage or "
            "industryops.companies.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    _assert_date_range(date_from, date_to)
    qs: QuerySet[FacultyIndustryVisit] = FacultyIndustryVisit.objects.for_tenant(
        validated_tenant
    )
    qs = filter_visits_by_scope(
        tenant_id=validated_tenant,
        queryset=qs,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
    )
    if company_id is not None:
        qs = qs.filter(company_id=coerce_uuid(company_id))
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    if campus_id is not None:
        cid = coerce_uuid(campus_id)
        qs = qs.filter(
            department_id__in=Subquery(
                Department.objects.for_tenant(validated_tenant)
                .filter(campus_id=cid)
                .values("id")
            )
        )
    if status:
        if status not in IndustryVisitStatus.values:
            raise ValidationDomainError(
                f"Unsupported industry visit status '{status}'."
            )
        qs = qs.filter(status=status)
    if date_from is not None:
        qs = qs.filter(visit_date__gte=date_from)
    if date_to is not None:
        qs = qs.filter(visit_date__lte=date_to)
    clean_search = (search or "").strip()
    if clean_search:
        matching_company_ids = (
            Company.objects.for_tenant(validated_tenant)
            .filter(name__icontains=clean_search)
            .values("id")
        )
        qs = qs.filter(
            Q(purpose__icontains=clean_search)
            | Q(summary__icontains=clean_search)
            | Q(company_id__in=Subquery(matching_company_ids))
        )
    return qs.order_by("-visit_date", "-created_at", "id")


def enrich_visits(
    *, tenant_id: uuid.UUID, rows: Iterable[FacultyIndustryVisit]
) -> list[dict[str, Any]]:
    """Enrich FacultyIndustryVisit rows with batched non-PII labels (O(1) queries)."""
    validated_tenant = require_matching_tenant(tenant_id)
    visits = list(rows)
    if not visits:
        return []

    comp_ids = {v.company_id for v in visits}
    dept_ids = {v.department_id for v in visits}
    lead_ids = {v.lead_faculty_membership_id for v in visits}

    companies_map: dict[uuid.UUID, tuple[str, str]] = {
        cid: (str(name), str(st))
        for cid, name, st in Company.objects.for_tenant(validated_tenant)
        .filter(id__in=comp_ids)
        .values_list("id", "name", "status")
    }
    depts_map: dict[uuid.UUID, tuple[str, uuid.UUID]] = {
        did: (str(name), cid)
        for did, name, cid in Department.objects.for_tenant(validated_tenant)
        .filter(id__in=dept_ids)
        .values_list("id", "name", "campus_id")
    }
    campus_ids = {cid for _, cid in depts_map.values() if cid is not None}
    campus_names: dict[uuid.UUID, str] = (
        dict(
            Campus.objects.for_tenant(validated_tenant)
            .filter(id__in=campus_ids)
            .values_list("id", "name")
        )
        if campus_ids
        else {}
    )
    members_map = _member_name_map(tenant_id=validated_tenant, membership_ids=lead_ids)

    result: list[dict[str, Any]] = []
    for visit in visits:
        comp_name, comp_status = companies_map.get(visit.company_id, ("", ""))
        dept_name, cid = depts_map.get(visit.department_id, ("", None))
        lead_name, lead_code = members_map.get(
            visit.lead_faculty_membership_id, ("", "")
        )
        result.append(
            {
                "id": visit.id,
                "tenant_id": visit.tenant_id,
                "company_id": visit.company_id,
                "company_name": comp_name or None,
                "company_status": comp_status or None,
                "department_id": visit.department_id,
                "department_name": dept_name or None,
                "campus_id": cid,
                "campus_name": campus_names.get(cid) if cid is not None else None,
                "lead_faculty_membership_id": visit.lead_faculty_membership_id,
                "lead_faculty_name": lead_name or None,
                "lead_faculty_employee_code": lead_code or None,
                "visit_date": visit.visit_date,
                "purpose": visit.purpose,
                "participant_count": visit.participant_count,
                "summary": visit.summary,
                "status": visit.status,
                "created_at": visit.created_at,
                "updated_at": visit.updated_at,
            }
        )
    return result


def list_expert_sessions_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    caller_roles: Iterable[str] | None = None,
    company_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    campus_id: uuid.UUID | None = None,
    status: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[ExpertSession]:
    """Return scoped ExpertSession queryset in tenants.timezone day bounds."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        EXPERT_SESSION_VIEW_PERMISSIONS,
        detail=(
            "Viewing expert sessions requires industryops.visits.manage, "
            "industryops.companies.manage, or industryops.companies.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    _assert_date_range(date_from, date_to)
    qs: QuerySet[ExpertSession] = ExpertSession.objects.for_tenant(validated_tenant)
    qs = filter_expert_sessions_by_scope(
        tenant_id=validated_tenant,
        queryset=qs,
        scope=scope,
        caller_roles=caller_roles,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
    )
    if company_id is not None:
        qs = qs.filter(company_id=coerce_uuid(company_id))
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    if campus_id is not None:
        cid = coerce_uuid(campus_id)
        qs = qs.filter(
            department_id__in=Subquery(
                Department.objects.for_tenant(validated_tenant)
                .filter(campus_id=cid)
                .values("id")
            )
        )
    if status:
        if status not in ExpertSessionStatus.values:
            raise ValidationDomainError(
                f"Unsupported expert session status '{status}'."
            )
        qs = qs.filter(status=status)
    if date_from is not None or date_to is not None:
        tenant_tz = resolve_tenant_timezone(tenant_id=validated_tenant)
        if date_from is not None:
            start_bound = datetime.combine(date_from, time.min, tzinfo=tenant_tz)
            qs = qs.filter(session_date__gte=start_bound)
        if date_to is not None:
            end_exclusive = datetime.combine(
                date_to + timedelta(days=1), time.min, tzinfo=tenant_tz
            )
            qs = qs.filter(session_date__lt=end_exclusive)
    clean_search = (search or "").strip()
    if clean_search:
        matching_company_ids = (
            Company.objects.for_tenant(validated_tenant)
            .filter(name__icontains=clean_search)
            .values("id")
        )
        qs = qs.filter(
            Q(topic__icontains=clean_search)
            | Q(speaker_name__icontains=clean_search)
            | Q(speaker_designation__icontains=clean_search)
            | Q(company_id__in=Subquery(matching_company_ids))
        )
    return qs.order_by("-session_date", "-created_at", "id")


def enrich_expert_sessions(
    *, tenant_id: uuid.UUID, rows: Iterable[ExpertSession]
) -> list[dict[str, Any]]:
    """Enrich ExpertSession rows with batched company/org/coordinator labels."""
    validated_tenant = require_matching_tenant(tenant_id)
    sessions = list(rows)
    if not sessions:
        return []

    comp_ids = {s.company_id for s in sessions}
    dept_ids = {s.department_id for s in sessions}
    coord_ids = {s.coordinator_membership_id for s in sessions}

    companies_map: dict[uuid.UUID, tuple[str, str]] = {
        cid: (str(name), str(st))
        for cid, name, st in Company.objects.for_tenant(validated_tenant)
        .filter(id__in=comp_ids)
        .values_list("id", "name", "status")
    }
    depts_map: dict[uuid.UUID, tuple[str, uuid.UUID]] = {
        did: (str(name), cid)
        for did, name, cid in Department.objects.for_tenant(validated_tenant)
        .filter(id__in=dept_ids)
        .values_list("id", "name", "campus_id")
    }
    campus_ids = {cid for _, cid in depts_map.values() if cid is not None}
    campus_names: dict[uuid.UUID, str] = (
        dict(
            Campus.objects.for_tenant(validated_tenant)
            .filter(id__in=campus_ids)
            .values_list("id", "name")
        )
        if campus_ids
        else {}
    )
    members_map = _member_name_map(tenant_id=validated_tenant, membership_ids=coord_ids)

    result: list[dict[str, Any]] = []
    for session in sessions:
        comp_name, comp_status = companies_map.get(session.company_id, ("", ""))
        dept_name, cid = depts_map.get(session.department_id, ("", None))
        coord_name, coord_code = members_map.get(
            session.coordinator_membership_id, ("", "")
        )
        result.append(
            {
                "id": session.id,
                "tenant_id": session.tenant_id,
                "company_id": session.company_id,
                "company_name": comp_name or None,
                "company_status": comp_status or None,
                "department_id": session.department_id,
                "department_name": dept_name or None,
                "campus_id": cid,
                "campus_name": campus_names.get(cid) if cid is not None else None,
                "speaker_name": session.speaker_name,
                "speaker_designation": session.speaker_designation,
                "topic": session.topic,
                "session_date": session.session_date,
                "attendee_count": session.attendee_count,
                "status": session.status,
                "coordinator_membership_id": session.coordinator_membership_id,
                "coordinator_name": coord_name or None,
                "coordinator_employee_code": coord_code or None,
                "created_at": session.created_at,
                "updated_at": session.updated_at,
            }
        )
    return result


# ---------------------------------------------------------------------------
# M6.6 Stage 2A: Sponsored Projects & Sponsorable ResearchProject Selector
# ---------------------------------------------------------------------------


def list_sponsored_projects_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    company_id: uuid.UUID | None = None,
    mou_id: uuid.UUID | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    status_filter: str | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[SponsoredProject]:
    """Return strict M6-PO-10-A2/B1 scoped SponsoredProject queryset."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        SPONSORED_PROJECT_MANAGE_PERMISSIONS,
        detail=(
            "Viewing sponsored projects requires "
            "industryops.sponsored_projects.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    assert_no_owned_only_sponsored_project_scope(
        scope=scope,
        action_label="Viewing sponsored projects",
        trusted_internal=trusted_internal,
    )

    qs: QuerySet[SponsoredProject] = SponsoredProject.objects.for_tenant(
        validated_tenant
    )
    qs = filter_sponsored_projects_by_scope(
        tenant_id=validated_tenant,
        queryset=qs,
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if company_id is not None:
        qs = qs.filter(company_id=coerce_uuid(company_id))
    if mou_id is not None:
        qs = qs.filter(mou_id=coerce_uuid(mou_id))
    if campus_id is not None:
        qs = qs.filter(campus_id=coerce_uuid(campus_id))
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    if status_filter:
        clean_status = status_filter.strip().upper()
        if clean_status not in SponsoredProjectStatus.values:
            raise ValidationDomainError(
                f"Unsupported sponsored project status '{status_filter}'."
            )
        qs = qs.filter(status=clean_status)

    clean_search = (search or "").strip()
    if clean_search:
        matching_company_ids = (
            Company.objects.for_tenant(validated_tenant)
            .filter(name__icontains=clean_search)
            .values("id")
        )
        matching_mou_ids = (
            MouAgreement.objects.for_tenant(validated_tenant)
            .filter(
                Q(reference_number__icontains=clean_search)
                | Q(title__icontains=clean_search)
            )
            .values("id")
        )
        matching_rp_ids = find_research_project_ids_matching_search(
            tenant_id=validated_tenant,
            search=clean_search,
        )
        search_q = (
            Q(title__icontains=clean_search)
            | Q(company_id__in=Subquery(matching_company_ids))
            | Q(mou_id__in=Subquery(matching_mou_ids))
        )
        if matching_rp_ids:
            search_q |= Q(research_project_id__in=matching_rp_ids)
        qs = qs.filter(search_q)
    return qs.order_by("-created_at", "id")


def enrich_sponsored_projects(
    *,
    tenant_id: uuid.UUID,
    rows: Iterable[SponsoredProject],
) -> list[dict[str, Any]]:
    """Enrich SponsoredProject rows with O(1) batched lookups (zero student PII)."""
    validated_tenant = require_matching_tenant(tenant_id)
    items = list(rows)
    if not items:
        return []

    sp_ids = [sp.id for sp in items]
    company_ids = {sp.company_id for sp in items}
    mou_ids = {sp.mou_id for sp in items if sp.mou_id is not None}
    campus_ids = {sp.campus_id for sp in items if sp.campus_id is not None}
    department_ids = {sp.department_id for sp in items if sp.department_id is not None}
    rp_ids = {
        sp.research_project_id for sp in items if sp.research_project_id is not None
    }
    manager_ids = {sp.managed_by_membership_id for sp in items}

    companies_by_id: dict[uuid.UUID, tuple[str, str]] = {
        cid: (str(name), str(st))
        for cid, name, st in Company.objects.for_tenant(validated_tenant)
        .filter(id__in=company_ids)
        .values_list("id", "name", "status")
    }
    mous_by_id: dict[uuid.UUID, tuple[str, str, str]] = (
        {
            mid: (str(ref), str(ttl), str(st))
            for mid, ref, ttl, st in MouAgreement.objects.for_tenant(validated_tenant)
            .filter(id__in=mou_ids)
            .values_list("id", "reference_number", "title", "status")
        }
        if mou_ids
        else {}
    )
    campuses_by_id: dict[uuid.UUID, str] = (
        {
            cid: str(name)
            for cid, name in Campus.objects.for_tenant(validated_tenant)
            .filter(id__in=campus_ids)
            .values_list("id", "name")
        }
        if campus_ids
        else {}
    )
    depts_by_id: dict[uuid.UUID, str] = (
        {
            did: str(name)
            for did, name in Department.objects.for_tenant(validated_tenant)
            .filter(id__in=department_ids)
            .values_list("id", "name")
        }
        if department_ids
        else {}
    )
    rp_map = get_research_project_summaries_by_ids(
        tenant_id=validated_tenant,
        project_ids=rp_ids,
    )
    members_map = _member_name_map(
        tenant_id=validated_tenant, membership_ids=manager_ids
    )

    sow_docs = list(
        IndustryDocument.objects.for_tenant(validated_tenant)
        .filter(sponsored_project_id__in=sp_ids)
        .order_by("sponsored_project_id", "-created_at", "-id")
    )
    latest_sow_by_sp: dict[uuid.UUID, IndustryDocument] = {}
    file_ids: set[uuid.UUID] = set()
    for doc in sow_docs:
        if (
            doc.sponsored_project_id is not None
            and doc.sponsored_project_id not in latest_sow_by_sp
        ):
            latest_sow_by_sp[doc.sponsored_project_id] = doc
            file_ids.add(doc.file_record_id)

    files_by_id: dict[uuid.UUID, FileRecord] = (
        {
            f.id: f
            for f in FileRecord.objects.filter(
                tenant_id=validated_tenant, id__in=file_ids
            )
        }
        if file_ids
        else {}
    )

    result: list[dict[str, Any]] = []
    for sp in items:
        comp_name, comp_status = companies_by_id.get(sp.company_id, ("", ""))
        mou_info = mous_by_id.get(sp.mou_id) if sp.mou_id is not None else None
        rp = rp_map.get(sp.research_project_id) if sp.research_project_id else None
        mgr_name, _ = members_map.get(sp.managed_by_membership_id, ("", ""))
        sow_doc = latest_sow_by_sp.get(sp.id)
        sow_file = files_by_id.get(sow_doc.file_record_id) if sow_doc else None

        result.append(
            {
                "id": sp.id,
                "tenant_id": sp.tenant_id,
                "company_id": sp.company_id,
                "company_name": comp_name or None,
                "company_status": comp_status or None,
                "mou_id": sp.mou_id,
                "mou_reference_number": mou_info[0] if mou_info else None,
                "mou_title": mou_info[1] if mou_info else None,
                "mou_status": mou_info[2] if mou_info else None,
                "research_project_id": sp.research_project_id,
                "research_project": (
                    {
                        "id": rp.id,
                        "project_code": rp.project_code,
                        "title": rp.title,
                        "project_type": rp.project_type,
                        "status": rp.status,
                        "campus_id": rp.campus_id,
                        "department_id": rp.department_id,
                    }
                    if rp is not None
                    else None
                ),
                "campus_id": sp.campus_id,
                "campus_name": (
                    campuses_by_id.get(sp.campus_id)
                    if sp.campus_id is not None
                    else None
                ),
                "department_id": sp.department_id,
                "department_name": (
                    depts_by_id.get(sp.department_id)
                    if sp.department_id is not None
                    else None
                ),
                "title": sp.title,
                "sponsorship_amount_paise": sp.sponsorship_amount_paise,
                "start_date": sp.start_date,
                "end_date": sp.end_date,
                "status": sp.status,
                "managed_by_membership_id": sp.managed_by_membership_id,
                "managed_by_name": mgr_name or None,
                "sow_document": (
                    {
                        "document_id": sow_doc.id,
                        "file_record_id": sow_file.id,
                        "title": sow_doc.title,
                        "original_filename": sow_file.original_filename,
                        "mime_type": sow_file.mime_type,
                        "size_bytes": sow_file.size_bytes,
                        "upload_status": sow_file.upload_status,
                        "scan_status": sow_file.scan_status,
                        "created_at": sow_doc.created_at,
                    }
                    if sow_doc is not None and sow_file is not None
                    else None
                ),
                "created_at": sp.created_at,
                "updated_at": sp.updated_at,
            }
        )
    return result


def list_sponsorable_research_project_options_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    target_status: str | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[Any]:
    """Return paginated unsponsored ResearchProjects eligible for sponsorship link."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        SPONSORED_PROJECT_MANAGE_PERMISSIONS,
        detail=(
            "Viewing sponsorable research project options requires "
            "industryops.sponsored_projects.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    assert_no_owned_only_sponsored_project_scope(
        scope=scope,
        action_label="Viewing sponsorable research project options",
        trusted_internal=trusted_internal,
    )

    allow_completed = False
    if target_status is not None and target_status.strip() != "":
        clean_target = target_status.strip().upper()
        if clean_target not in {
            SponsoredProjectStatus.PROPOSED,
            SponsoredProjectStatus.ACTIVE,
            SponsoredProjectStatus.COMPLETED,
        }:
            raise ValidationDomainError(
                "target_status must be PROPOSED, ACTIVE, or COMPLETED."
            )
        allow_completed = clean_target == SponsoredProjectStatus.COMPLETED

    already_sponsored_ids = (
        SponsoredProject.objects.for_tenant(validated_tenant)
        .filter(research_project_id__isnull=False)
        .values("research_project_id")
    )

    return list_sponsorable_research_projects_queryset(
        tenant_id=validated_tenant,
        scope=scope,
        campus_id=campus_id,
        department_id=department_id,
        allow_completed=allow_completed,
        search=search,
        excluded_project_ids=already_sponsored_ids,
        trusted_internal=trusted_internal,
    )


def enrich_sponsorable_research_project_options(
    *,
    tenant_id: uuid.UUID,
    rows: Iterable[Any],
) -> list[dict[str, Any]]:
    """Format strictly non-PII minimal ResearchProject selector options."""
    validated_tenant = require_matching_tenant(tenant_id)
    projects = list(rows)
    if not projects:
        return []

    campus_ids = {p.campus_id for p in projects if getattr(p, "campus_id", None)}
    dept_ids = {p.department_id for p in projects if getattr(p, "department_id", None)}

    campuses_by_id: dict[uuid.UUID, str] = (
        {
            cid: str(name)
            for cid, name in Campus.objects.for_tenant(validated_tenant)
            .filter(id__in=campus_ids)
            .values_list("id", "name")
        }
        if campus_ids
        else {}
    )
    depts_by_id: dict[uuid.UUID, str] = (
        {
            did: str(name)
            for did, name in Department.objects.for_tenant(validated_tenant)
            .filter(id__in=dept_ids)
            .values_list("id", "name")
        }
        if dept_ids
        else {}
    )

    return [
        {
            "id": p.id,
            "project_code": p.project_code,
            "title": p.title,
            "project_type": p.project_type,
            "status": p.status,
            "campus_id": p.campus_id,
            "campus_name": campuses_by_id.get(p.campus_id),
            "department_id": p.department_id,
            "department_name": depts_by_id.get(p.department_id),
            "start_date": p.start_date,
            "expected_end_date": p.expected_end_date,
        }
        for p in projects
    ]


def list_collaboration_outcomes_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    company_id: uuid.UUID | None = None,
    outcome_type: str | None = None,
    sponsored_project_id: uuid.UUID | None = None,
    mou_id: uuid.UUID | None = None,
    research_project_id: uuid.UUID | None = None,
    publication_id: uuid.UUID | None = None,
    patent_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[CollaborationOutcome]:
    """Return M6-PO-10-A3/B2 scoped non-financial CollaborationOutcome queryset."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_can_read_outcomes(
        caller_permissions,
        trusted_internal=trusted_internal,
    )
    assert_no_owned_only_outcome_scope(
        scope=scope,
        action_label="Viewing collaboration outcomes",
        trusted_internal=trusted_internal,
    )
    _assert_date_range(date_from, date_to)

    qs: QuerySet[CollaborationOutcome] = CollaborationOutcome.objects.for_tenant(
        validated_tenant
    )
    qs = filter_outcomes_by_scope(
        tenant_id=validated_tenant,
        queryset=qs,
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if campus_id is not None:
        qs = qs.filter(campus_id=coerce_uuid(campus_id))
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    if company_id is not None:
        qs = qs.filter(company_id=coerce_uuid(company_id))
    if sponsored_project_id is not None:
        qs = qs.filter(sponsored_project_id=coerce_uuid(sponsored_project_id))
    if mou_id is not None:
        qs = qs.filter(mou_id=coerce_uuid(mou_id))
    if research_project_id is not None:
        qs = qs.filter(research_project_id=coerce_uuid(research_project_id))
    if publication_id is not None:
        qs = qs.filter(publication_id=coerce_uuid(publication_id))
    if patent_id is not None:
        qs = qs.filter(patent_id=coerce_uuid(patent_id))
    if outcome_type:
        clean_type = outcome_type.strip().upper()
        if clean_type not in CollaborationOutcomeType.values:
            raise ValidationDomainError(
                f"Unsupported collaboration outcome_type '{outcome_type}'."
            )
        qs = qs.filter(outcome_type=clean_type)
    if date_from is not None:
        qs = qs.filter(achieved_date__gte=date_from)
    if date_to is not None:
        qs = qs.filter(achieved_date__lte=date_to)

    clean_search = (search or "").strip()
    if clean_search:
        matching_company_ids = (
            Company.objects.for_tenant(validated_tenant)
            .filter(name__icontains=clean_search)
            .values("id")
        )
        matching_mou_ids = (
            MouAgreement.objects.for_tenant(validated_tenant)
            .filter(
                Q(reference_number__icontains=clean_search)
                | Q(title__icontains=clean_search)
            )
            .values("id")
        )
        matching_sp_ids = (
            SponsoredProject.objects.for_tenant(validated_tenant)
            .filter(title__icontains=clean_search)
            .values("id")
        )
        matching_rp_ids = find_research_project_ids_matching_search(
            tenant_id=validated_tenant,
            search=clean_search,
        )
        matching_pub_ids = find_publication_ids_matching_search(
            tenant_id=validated_tenant,
            search=clean_search,
        )
        matching_pat_ids = find_patent_ids_matching_search(
            tenant_id=validated_tenant,
            search=clean_search,
        )
        search_q = (
            Q(title__icontains=clean_search)
            | Q(description__icontains=clean_search)
            | Q(company_id__in=Subquery(matching_company_ids))
            | Q(mou_id__in=Subquery(matching_mou_ids))
            | Q(sponsored_project_id__in=Subquery(matching_sp_ids))
        )
        if matching_rp_ids:
            search_q |= Q(research_project_id__in=matching_rp_ids)
        if matching_pub_ids:
            search_q |= Q(publication_id__in=matching_pub_ids)
        if matching_pat_ids:
            search_q |= Q(patent_id__in=matching_pat_ids)
        qs = qs.filter(search_q)

    return qs.order_by("-achieved_date", "-created_at", "id")


def enrich_collaboration_outcomes(
    *,
    tenant_id: uuid.UUID,
    rows: Iterable[CollaborationOutcome],
) -> list[dict[str, Any]]:
    """Enrich CollaborationOutcomes via O(1) lookups with ZERO financial or PII."""
    validated_tenant = require_matching_tenant(tenant_id)
    items = list(rows)
    if not items:
        return []

    company_ids = {item.company_id for item in items}
    campus_ids = {item.campus_id for item in items if item.campus_id is not None}
    department_ids = {
        item.department_id for item in items if item.department_id is not None
    }
    sp_ids = {
        item.sponsored_project_id
        for item in items
        if item.sponsored_project_id is not None
    }
    mou_ids = {item.mou_id for item in items if item.mou_id is not None}
    rp_ids = {
        item.research_project_id
        for item in items
        if item.research_project_id is not None
    }
    pub_ids = {item.publication_id for item in items if item.publication_id is not None}
    pat_ids = {item.patent_id for item in items if item.patent_id is not None}
    recorder_ids = {item.recorded_by_membership_id for item in items}

    companies_by_id: dict[uuid.UUID, tuple[str, str]] = {
        cid: (str(name), str(st))
        for cid, name, st in Company.objects.for_tenant(validated_tenant)
        .filter(id__in=company_ids)
        .values_list("id", "name", "status")
    }
    campuses_by_id: dict[uuid.UUID, str] = (
        {
            cid: str(name)
            for cid, name in Campus.objects.for_tenant(validated_tenant)
            .filter(id__in=campus_ids)
            .values_list("id", "name")
        }
        if campus_ids
        else {}
    )
    depts_by_id: dict[uuid.UUID, str] = (
        {
            did: str(name)
            for did, name in Department.objects.for_tenant(validated_tenant)
            .filter(id__in=department_ids)
            .values_list("id", "name")
        }
        if department_ids
        else {}
    )
    # Strict M6-PO-10-A4 isolation: read ONLY id, title, status (NEVER amount_paise).
    sps_by_id: dict[uuid.UUID, tuple[str, str]] = (
        {
            sid: (str(ttl), str(st))
            for sid, ttl, st in SponsoredProject.objects.for_tenant(validated_tenant)
            .filter(id__in=sp_ids)
            .values_list("id", "title", "status")
        }
        if sp_ids
        else {}
    )
    mous_by_id: dict[uuid.UUID, tuple[str, str, str]] = (
        {
            mid: (str(ref), str(ttl), str(st))
            for mid, ref, ttl, st in MouAgreement.objects.for_tenant(validated_tenant)
            .filter(id__in=mou_ids)
            .values_list("id", "reference_number", "title", "status")
        }
        if mou_ids
        else {}
    )
    rp_map = get_research_project_summaries_by_ids(
        tenant_id=validated_tenant, project_ids=rp_ids
    )
    pub_map = get_publication_summaries_by_ids(
        tenant_id=validated_tenant, publication_ids=pub_ids
    )
    pat_map = get_patent_summaries_by_ids(
        tenant_id=validated_tenant, patent_ids=pat_ids
    )
    members_map = _member_name_map(
        tenant_id=validated_tenant, membership_ids=recorder_ids
    )

    result: list[dict[str, Any]] = []
    for item in items:
        comp_name, comp_status = companies_by_id.get(item.company_id, ("", ""))
        sp_info = (
            sps_by_id.get(item.sponsored_project_id)
            if item.sponsored_project_id is not None
            else None
        )
        mou_info = mous_by_id.get(item.mou_id) if item.mou_id is not None else None
        rp = rp_map.get(item.research_project_id) if item.research_project_id else None
        pub = pub_map.get(item.publication_id) if item.publication_id else None
        pat = pat_map.get(item.patent_id) if item.patent_id else None
        rec_name, _ = members_map.get(item.recorded_by_membership_id, ("", ""))

        result.append(
            {
                "id": item.id,
                "tenant_id": item.tenant_id,
                "company_id": item.company_id,
                "company_name": comp_name or None,
                "company_status": comp_status or None,
                "campus_id": item.campus_id,
                "campus_name": (
                    campuses_by_id.get(item.campus_id)
                    if item.campus_id is not None
                    else None
                ),
                "department_id": item.department_id,
                "department_name": (
                    depts_by_id.get(item.department_id)
                    if item.department_id is not None
                    else None
                ),
                "sponsored_project_id": item.sponsored_project_id,
                "sponsored_project": (
                    {
                        "id": item.sponsored_project_id,
                        "title": sp_info[0],
                        "status": sp_info[1],
                    }
                    if item.sponsored_project_id is not None and sp_info is not None
                    else None
                ),
                "mou_id": item.mou_id,
                "mou_reference_number": mou_info[0] if mou_info else None,
                "mou_title": mou_info[1] if mou_info else None,
                "mou_status": mou_info[2] if mou_info else None,
                "research_project_id": item.research_project_id,
                "research_project": (
                    {
                        "id": rp.id,
                        "project_code": rp.project_code,
                        "title": rp.title,
                        "project_type": rp.project_type,
                        "status": rp.status,
                        "campus_id": rp.campus_id,
                        "department_id": rp.department_id,
                    }
                    if rp is not None
                    else None
                ),
                "publication_id": item.publication_id,
                "publication": (
                    {
                        "id": pub.id,
                        "title": pub.title,
                        "publication_type": pub.publication_type,
                        "venue_name": pub.venue_name,
                        "doi": pub.doi,
                        "publication_year": pub.publication_year,
                        "verification_status": pub.verification_status,
                    }
                    if pub is not None
                    else None
                ),
                "patent_id": item.patent_id,
                "patent": (
                    {
                        "id": pat.id,
                        "title": pat.title,
                        "application_number": pat.application_number,
                        "patent_number": pat.patent_number,
                        "jurisdiction": pat.jurisdiction,
                        "status": pat.status,
                        "verification_status": pat.verification_status,
                    }
                    if pat is not None
                    else None
                ),
                "outcome_type": item.outcome_type,
                "title": item.title,
                "description": item.description,
                "achieved_date": item.achieved_date,
                "recorded_by_membership_id": item.recorded_by_membership_id,
                "recorded_by_name": rec_name or None,
                "created_at": item.created_at,
                "updated_at": item.updated_at,
            }
        )
    return result


@dataclass(frozen=True, slots=True)
class ResearchProjectSponsorshipIndicator:
    """Strictly non-financial M6-PO-10-A6 sponsorship indicator projection."""

    is_sponsored: bool
    sponsored_project_id: uuid.UUID | None
    title: str | None
    status: str | None
    company_id: uuid.UUID | None
    company_name: str | None
    mou_id: uuid.UUID | None
    mou_reference_number: str | None
    start_date: date | None
    end_date: date | None


def get_research_project_sponsorship_indicator(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
) -> ResearchProjectSponsorshipIndicator:
    """Return M6-PO-10-A6 non-financial sponsorship indicator without amounts."""
    validated_tenant = require_matching_tenant(tenant_id)
    validated_project = coerce_uuid(project_id)
    sp = (
        SponsoredProject.objects.for_tenant(validated_tenant)
        .filter(research_project_id=validated_project)
        .only(
            "id",
            "company_id",
            "mou_id",
            "title",
            "status",
            "start_date",
            "end_date",
        )
        .first()
    )
    if sp is None:
        return ResearchProjectSponsorshipIndicator(
            is_sponsored=False,
            sponsored_project_id=None,
            title=None,
            status=None,
            company_id=None,
            company_name=None,
            mou_id=None,
            mou_reference_number=None,
            start_date=None,
            end_date=None,
        )
    company_name = (
        Company.objects.for_tenant(validated_tenant)
        .filter(id=sp.company_id)
        .values_list("name", flat=True)
        .first()
    )
    mou_ref = (
        MouAgreement.objects.for_tenant(validated_tenant)
        .filter(id=sp.mou_id)
        .values_list("reference_number", flat=True)
        .first()
        if sp.mou_id is not None
        else None
    )
    return ResearchProjectSponsorshipIndicator(
        is_sponsored=True,
        sponsored_project_id=sp.id,
        title=sp.title,
        status=sp.status,
        company_id=sp.company_id,
        company_name=str(company_name) if company_name else None,
        mou_id=sp.mou_id,
        mou_reference_number=str(mou_ref) if mou_ref else None,
        start_date=sp.start_date,
        end_date=sp.end_date,
    )
