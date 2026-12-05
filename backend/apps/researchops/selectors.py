"""Read-only ResearchProject selectors for LabOps integration (`GOV-036`).

Per `MODULE_DEPENDENCIES.md` and `GOV-036`, Layer-2 callers such as `apps.labops`
use this read-only selector interface to validate optional `research_project_id`
references without mutating `ResearchProject` or introducing Phase-5 workflows.
All selectors fail closed when `active_tenant_id()` does not match `tenant_id`.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from django.db.models import QuerySet

from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.researchops.models import ACTIVE_RESEARCH_PROJECT_STATUSES, ResearchProject

if TYPE_CHECKING:
    from apps.permissions.evaluator import ScopeResolver


@dataclass(frozen=True, slots=True)
class ResearchProjectSummary:
    """Immutable read-only projection of a foundational ResearchProject row."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    campus_id: uuid.UUID
    department_id: uuid.UUID
    project_code: str
    title: str
    project_type: str
    status: str

    @property
    def is_active_linkable(self) -> bool:
        """Return whether the project is in an active linkable lifecycle state."""
        return self.status in ACTIVE_RESEARCH_PROJECT_STATUSES


def _require_matching_tenant(tenant_id: uuid.UUID | str) -> uuid.UUID:
    validated = coerce_uuid(tenant_id)
    bound = active_tenant_id()
    if bound is None or bound != validated:
        raise TenantContextMissingError(
            "ResearchProject selectors require a matching active tenant_context()."
        )
    return validated


def _to_summary(project: ResearchProject) -> ResearchProjectSummary:
    return ResearchProjectSummary(
        id=project.id,
        tenant_id=project.tenant_id,
        campus_id=project.campus_id,
        department_id=project.department_id,
        project_code=project.project_code,
        title=project.title,
        project_type=project.project_type,
        status=project.status,
    )


def get_research_project_summary(
    *,
    tenant_id: uuid.UUID | str,
    project_id: uuid.UUID | str,
) -> ResearchProjectSummary | None:
    """Return read-only project summary in active tenant, or None if not found."""
    validated_tenant = _require_matching_tenant(tenant_id)
    validated_project = coerce_uuid(project_id)
    project = (
        ResearchProject.objects.for_tenant(validated_tenant)
        .filter(id=validated_project)
        .only(
            "id",
            "tenant_id",
            "campus_id",
            "department_id",
            "project_code",
            "title",
            "project_type",
            "status",
        )
        .first()
    )
    if project is None:
        return None
    return _to_summary(project)


def require_linkable_research_project(
    *,
    tenant_id: uuid.UUID | str,
    project_id: uuid.UUID | str,
    allowed_statuses: Collection[str] = ACTIVE_RESEARCH_PROJECT_STATUSES,
    scope: ScopeResolver | None = None,
) -> ResearchProjectSummary:
    """Resolve an active tenant project for FK linking or raise 404/403/400."""
    if scope is None:
        summary = get_research_project_summary(
            tenant_id=tenant_id, project_id=project_id
        )
        if summary is None:
            raise ResourceNotFoundDomainError(
                "Referenced research project was not found."
            )
        if summary.status not in allowed_statuses:
            raise ValidationDomainError(
                f"Research project '{summary.project_code}' is in status "
                f"'{summary.status}' and cannot be linked to active resource requests."
            )
        return summary

    validated_tenant = _require_matching_tenant(tenant_id)
    validated_project = coerce_uuid(project_id)
    project = (
        ResearchProject.objects.for_tenant(validated_tenant)
        .filter(id=validated_project)
        .only(
            "id",
            "tenant_id",
            "campus_id",
            "department_id",
            "principal_investigator_id",
            "created_by_membership_id",
            "project_code",
            "title",
            "project_type",
            "status",
        )
        .first()
    )
    if project is None:
        raise ResourceNotFoundDomainError("Referenced research project was not found.")
    if not scope.allows_object(
        project,
        campus_attr="campus_id",
        department_attr="department_id",
        owner_attrs=("principal_investigator_id", "created_by_membership_id"),
    ):
        raise PermissionDeniedDomainError(
            "Referenced research project lies outside your institutional scope."
        )
    summary = _to_summary(project)
    if summary.status not in allowed_statuses:
        raise ValidationDomainError(
            f"Research project '{summary.project_code}' is in status "
            f"'{summary.status}' and cannot be linked to active resource requests."
        )
    return summary


def list_linkable_research_projects(
    *,
    tenant_id: uuid.UUID | str,
    scope: ScopeResolver | None = None,
    campus_id: uuid.UUID | str | None = None,
    department_id: uuid.UUID | str | None = None,
    allowed_statuses: Collection[str] = ACTIVE_RESEARCH_PROJECT_STATUSES,
) -> tuple[ResearchProjectSummary, ...]:
    """Return read-only linkable project summaries scoped cleanly inside tenant."""
    validated_tenant = _require_matching_tenant(tenant_id)
    qs: QuerySet[ResearchProject] = ResearchProject.objects.for_tenant(
        validated_tenant
    ).filter(status__in=list(allowed_statuses))
    if scope is not None:
        qs = cast(
            QuerySet[ResearchProject],
            scope.filter_queryset(
                qs,
                campus_field="campus_id",
                department_field="department_id",
                owner_fields=("principal_investigator_id", "created_by_membership_id"),
            ),
        )
    if campus_id is not None:
        qs = qs.filter(campus_id=coerce_uuid(campus_id))
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    rows = qs.only(
        "id",
        "tenant_id",
        "campus_id",
        "department_id",
        "project_code",
        "title",
        "project_type",
        "status",
    ).order_by("project_code", "id")
    return tuple(_to_summary(row) for row in rows)


def get_research_project_summaries_by_ids(
    *,
    tenant_id: uuid.UUID | str,
    project_ids: Collection[uuid.UUID],
) -> dict[uuid.UUID, ResearchProjectSummary]:
    """Return read-only summaries indexed by ID scoped strictly inside tenant."""
    ids = list({pid for pid in project_ids if pid is not None})
    if not ids:
        return {}
    validated_tenant = _require_matching_tenant(tenant_id)
    rows = (
        ResearchProject.objects.for_tenant(validated_tenant)
        .filter(id__in=ids)
        .only(
            "id",
            "tenant_id",
            "campus_id",
            "department_id",
            "project_code",
            "title",
            "project_type",
            "status",
        )
    )
    return {row.id: _to_summary(row) for row in rows}
