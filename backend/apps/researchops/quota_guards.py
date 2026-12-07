"""GOV-004 entitlement counters & quota guards for ResearchOps."""

from __future__ import annotations

import uuid
from typing import Final

from apps.core.exceptions import ValidationDomainError
from apps.core.quotas import assert_entitlement_quota
from apps.core.tenancy import active_tenant_id, coerce_uuid
from apps.researchops.enums import (
    NON_QUOTA_CONSUMING_PROJECT_STATUSES,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.exceptions import GovernanceBlockerError
from apps.researchops.models import ResearchProject

# Canonical SubscriptionEntitlement keys (DATA_DICTIONARY.md §7.3, GOV-004).
FACULTY_RESEARCH_QUOTA_KEY: Final[str] = "max_research_projects"
STUDENT_PROJECT_QUOTA_KEY: Final[str] = "max_student_projects"
INNOVATION_PROJECT_QUOTA_KEY: Final[str] = "max_innovation_projects"
STUDENT_PROFILE_QUOTA_KEY: Final[str] = "max_student_profiles"

__all__ = [
    "FACULTY_RESEARCH_QUOTA_KEY",
    "INNOVATION_PROJECT_QUOTA_KEY",
    "STUDENT_PROFILE_QUOTA_KEY",
    "STUDENT_PROJECT_QUOTA_KEY",
    "assert_research_project_quota",
    "consumes_project_quota",
    "count_faculty_research_projects",
    "count_student_projects",
    "resolve_project_entitlement_key",
]


def _require_tenant(tenant_id: uuid.UUID | str) -> uuid.UUID:
    validated_tenant = coerce_uuid(tenant_id)
    if active_tenant_id() != validated_tenant:
        raise ValidationDomainError(
            "ResearchOps quota checks require an active matching tenant_context()."
        )
    return validated_tenant


def consumes_project_quota(status: str) -> bool:
    """Return True when a project status counts toward portfolio quotas."""
    return status not in NON_QUOTA_CONSUMING_PROJECT_STATUSES


def count_faculty_research_projects(tenant_id: uuid.UUID) -> int:
    """Count non-draft/non-cancelled/non-rejected FACULTY_RESEARCH projects."""
    validated_tenant = _require_tenant(tenant_id)
    return (
        ResearchProject.objects.for_tenant(validated_tenant)
        .filter(project_type=ResearchProjectType.FACULTY_RESEARCH)
        .exclude(status__in=NON_QUOTA_CONSUMING_PROJECT_STATUSES)
        .count()
    )


def count_student_projects(tenant_id: uuid.UUID) -> int:
    """Count non-draft/non-cancelled/non-rejected STUDENT_PROJECT projects."""
    validated_tenant = _require_tenant(tenant_id)
    return (
        ResearchProject.objects.for_tenant(validated_tenant)
        .filter(project_type=ResearchProjectType.STUDENT_PROJECT)
        .exclude(status__in=NON_QUOTA_CONSUMING_PROJECT_STATUSES)
        .count()
    )


def resolve_project_entitlement_key(project_type: str) -> str:
    """Resolve approved GOV-004 quota key or explicitly block unresolved INNOVATION."""
    if project_type == ResearchProjectType.FACULTY_RESEARCH:
        return FACULTY_RESEARCH_QUOTA_KEY
    if project_type == ResearchProjectType.STUDENT_PROJECT:
        return STUDENT_PROJECT_QUOTA_KEY
    if project_type == ResearchProjectType.INNOVATION:
        raise GovernanceBlockerError(
            f"INNOVATION project quota policy ({INNOVATION_PROJECT_QUOTA_KEY}) is "
            "PENDING Product Owner resolution under GOV-004 and must not fall "
            f"back to {FACULTY_RESEARCH_QUOTA_KEY} or {STUDENT_PROJECT_QUOTA_KEY}.",
            code="GOVERNANCE_POLICY_PENDING",
            details={
                "governance_id": "GOV-004",
                "project_type": project_type,
                "entitlement_key": INNOVATION_PROJECT_QUOTA_KEY,
                "status": "PENDING",
            },
        )
    raise ValidationDomainError(f"Unsupported research project_type '{project_type}'.")


def assert_research_project_quota(
    *,
    tenant_id: uuid.UUID,
    project_type: str,
    target_status: str = ResearchProjectStatus.PROPOSED,
    requested_delta: int = 1,
    lock_for_update: bool = True,
    verify_within_limit: bool = False,
) -> str | None:
    """Enforce GOV-004 per-type quota when creating or activating a project."""
    validated_tenant = _require_tenant(tenant_id)
    if project_type not in ResearchProjectType.values:
        raise ValidationDomainError(
            f"Unsupported research project_type '{project_type}'."
        )
    if target_status not in ResearchProjectStatus.values:
        raise ValidationDomainError(
            f"Unsupported research project status '{target_status}'."
        )
    if requested_delta < 0:
        raise ValidationDomainError("requested_delta cannot be negative.")

    if requested_delta == 0 or not consumes_project_quota(target_status):
        return None

    entitlement_key = resolve_project_entitlement_key(project_type)
    assert_entitlement_quota(
        tenant_id=validated_tenant,
        entitlement_key=entitlement_key,
        requested_delta=requested_delta,
        lock_for_update=lock_for_update,
        verify_within_limit=verify_within_limit,
        fail_closed=True,
    )
    return entitlement_key
