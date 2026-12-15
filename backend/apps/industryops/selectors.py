"""Scoped read queries & batched O(1) enrichment selectors for IndustryOps."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from datetime import datetime
from typing import Any, cast

from django.db.models import Count, Q, QuerySet

from apps.accounts.models import User, UserStatus
from apps.core.exceptions import PermissionDeniedDomainError, ValidationDomainError
from apps.core.tenancy import coerce_uuid
from apps.documents.models import FileRecord
from apps.industryops.enums import CompanyStatus, InteractionType
from apps.industryops.models import (
    Company,
    CompanyContact,
    CompanyInteraction,
    IndustryDocument,
)
from apps.industryops.services.access import (
    COMPANY_DOCUMENT_VIEW_PERMISSIONS,
    COMPANY_VIEW_PERMISSIONS,
    assert_has_any_permission,
    build_member_scope_filter,
    filter_companies_by_scope,
    get_company_for_scope,
    require_matching_tenant,
)
from apps.organizations.models import Membership, MembershipStatus
from apps.permissions.evaluator import ScopeResolver

__all__ = [
    "enrich_companies",
    "enrich_company_documents",
    "enrich_company_interactions",
    "enrich_industryops_candidate_members",
    "list_companies_queryset",
    "list_company_contacts_queryset",
    "list_company_documents_queryset",
    "list_company_interactions_queryset",
    "list_industryops_candidate_members_queryset",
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
    """Return attached IndustryDocuments belonging to a scoped partner company."""
    validated_tenant = require_matching_tenant(tenant_id)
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
    ).filter(company_id=company.id)
    if mou_id is not None:
        qs = qs.filter(mou_id=coerce_uuid(mou_id))
    if sponsored_project_id is not None:
        qs = qs.filter(sponsored_project_id=coerce_uuid(sponsored_project_id))
    return qs.order_by("-created_at", "id")


def enrich_company_documents(
    *, tenant_id: uuid.UUID, rows: Iterable[IndustryDocument]
) -> list[dict[str, Any]]:
    """Enrich IndustryDocument rows with private FileRecord metadata."""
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
                "sponsored_project_id": doc.sponsored_project_id,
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


def list_industryops_candidate_members_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[Membership]:
    """Return active scoped institutional members for partner owner selectors."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        COMPANY_VIEW_PERMISSIONS,
        detail=(
            "Listing partner owner candidates requires "
            "industryops.companies.view permission."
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
        scope_q = build_member_scope_filter(scope=scope)
        if scope_q is None:
            return qs.none()
        qs = qs.filter(scope_q)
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
