"""IndustryOps M6.6 Stage 2B CollaborationOutcome audited services & outbox."""

from __future__ import annotations

import uuid
from collections.abc import Set as AbstractSet
from datetime import date, datetime
from typing import Any, Final, cast

from django.db import transaction

from apps.audit.services import AuditService
from apps.core.exceptions import ValidationDomainError
from apps.core.tenancy import coerce_uuid
from apps.industryops.enums import (
    CollaborationOutcomeType,
    CompanyStatus,
    MouStatus,
    SponsoredProjectStatus,
)
from apps.industryops.models import (
    CollaborationOutcome,
    Company,
    MouAgreement,
    SponsoredProject,
)
from apps.industryops.services.access import (
    OUTCOME_WRITE_PERMISSIONS,
    assert_expected_updated_at,
    assert_has_any_permission,
    assert_no_owned_only_outcome_scope,
    get_outcome_for_scope,
    get_sponsored_project_for_scope,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
    resolve_and_validate_outcome_hierarchy,
    run_model_clean,
    validate_mou_encloses_outcome_scope,
    validate_outcome_link_scope_match,
)
from apps.industryops.services.mous import resolve_tenant_local_today
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.selectors import (
    PatentSummary,
    PublicationSummary,
    ResearchProjectSummary,
    get_patent_summaries_by_ids,
    get_publication_summaries_by_ids,
    get_research_project_summaries_by_ids,
    require_linkable_research_project_for_outcome,
    require_verified_patent_for_outcome,
    require_verified_publication_for_outcome,
)

MAX_OUTCOME_TITLE_LENGTH: Final[int] = 220
OUTCOME_RECORDED_OUTBOX_KEY_PREFIX: Final[str] = "out_rec"

ELIGIBLE_OUTCOME_MOU_STATUSES: Final[frozenset[str]] = frozenset(
    {
        MouStatus.ACTIVE,
        MouStatus.EXPIRING_SOON,
    }
)
HISTORICAL_OUTCOME_MOU_STATUSES: Final[frozenset[str]] = frozenset(
    {
        MouStatus.EXPIRED,
        MouStatus.RENEWED,
    }
)

__all__ = [
    "ELIGIBLE_OUTCOME_MOU_STATUSES",
    "HISTORICAL_OUTCOME_MOU_STATUSES",
    "MAX_OUTCOME_TITLE_LENGTH",
    "OUTCOME_RECORDED_OUTBOX_KEY_PREFIX",
    "create_collaboration_outcome",
    "outcome_recorded_idempotency_key",
    "update_collaboration_outcome",
]


def outcome_recorded_idempotency_key(outcome_id: uuid.UUID) -> str:
    """Return canonical M6-PO-10-F2 outbox key for recorded outcome telemetry."""
    return f"{OUTCOME_RECORDED_OUTBOX_KEY_PREFIX}:{outcome_id}"


def _build_outcome_outbox_payload(outcome: CollaborationOutcome) -> dict[str, Any]:
    """Build strictly non-financial, zero-PII, zero-recipient telemetry payload."""
    return {
        "outcome_id": str(outcome.id),
        "company_id": str(outcome.company_id),
        "campus_id": str(outcome.campus_id) if outcome.campus_id else None,
        "department_id": str(outcome.department_id) if outcome.department_id else None,
        "sponsored_project_id": (
            str(outcome.sponsored_project_id) if outcome.sponsored_project_id else None
        ),
        "mou_id": str(outcome.mou_id) if outcome.mou_id else None,
        "research_project_id": (
            str(outcome.research_project_id) if outcome.research_project_id else None
        ),
        "publication_id": (
            str(outcome.publication_id) if outcome.publication_id else None
        ),
        "patent_id": str(outcome.patent_id) if outcome.patent_id else None,
        "outcome_type": outcome.outcome_type,
        "achieved_date": outcome.achieved_date.isoformat(),
        "recipient_membership_ids": [],
    }


def _normalize_outcome_type(raw_type: Any) -> str:
    if not isinstance(raw_type, str):
        raise ValidationDomainError(
            "outcome_type must be a valid CollaborationOutcomeType.",
            field_errors={
                "outcome_type": [
                    {
                        "code": "INVALID_CHOICE",
                        "message": "Invalid outcome_type value.",
                    }
                ]
            },
        )
    clean = raw_type.strip().upper()
    if clean not in CollaborationOutcomeType.values:
        raise ValidationDomainError(
            f"Unsupported collaboration outcome_type '{raw_type}'.",
            field_errors={
                "outcome_type": [
                    {
                        "code": "INVALID_CHOICE",
                        "message": f"Invalid outcome_type '{raw_type}'.",
                    }
                ]
            },
        )
    return clean


def _normalize_outcome_title(raw_title: Any) -> str:
    if not isinstance(raw_title, str):
        raise ValidationDomainError(
            "Collaboration outcome title must be text.",
            field_errors={
                "title": [
                    {
                        "code": "INVALID_TYPE",
                        "message": "Title must be a string.",
                    }
                ]
            },
        )
    clean = raw_title.strip()
    if not clean:
        raise ValidationDomainError(
            "Collaboration outcome title cannot be blank.",
            field_errors={
                "title": [
                    {
                        "code": "REQUIRED",
                        "message": "Title cannot be blank.",
                    }
                ]
            },
        )
    if len(clean) > MAX_OUTCOME_TITLE_LENGTH:
        raise ValidationDomainError(
            f"Collaboration outcome title cannot exceed "
            f"{MAX_OUTCOME_TITLE_LENGTH} characters.",
            field_errors={
                "title": [
                    {
                        "code": "MAX_LENGTH",
                        "message": (
                            f"Must be at most {MAX_OUTCOME_TITLE_LENGTH} chars."
                        ),
                    }
                ]
            },
        )
    return clean


def _normalize_outcome_description(raw_description: Any) -> str:
    if raw_description is None:
        return ""
    if not isinstance(raw_description, str):
        raise ValidationDomainError(
            "Collaboration outcome description must be text.",
            field_errors={
                "description": [
                    {
                        "code": "INVALID_TYPE",
                        "message": "Description must be a string.",
                    }
                ]
            },
        )
    return raw_description.strip()


def _validate_achieved_date(
    *,
    tenant_id: uuid.UUID,
    raw_date: Any,
    now: datetime | None,
    as_of_date: date | None,
) -> date:
    if isinstance(raw_date, datetime) or not isinstance(raw_date, date):
        raise ValidationDomainError(
            "achieved_date must be a calendar date (YYYY-MM-DD).",
            field_errors={
                "achieved_date": [
                    {
                        "code": "INVALID_DATE",
                        "message": "Must be a valid YYYY-MM-DD date.",
                    }
                ]
            },
        )
    tenant_today = resolve_tenant_local_today(
        tenant_id=tenant_id,
        now=now,
        as_of_date=as_of_date,
    )
    if raw_date > tenant_today:
        raise ValidationDomainError(
            f"achieved_date ({raw_date.isoformat()}) cannot exceed tenant local "
            f"today ({tenant_today.isoformat()}) under M6-PO-10-E3.",
            field_errors={
                "achieved_date": [
                    {
                        "code": "FUTURE_DATE",
                        "message": "Outcome achieved_date cannot be in the future.",
                    }
                ]
            },
        )
    return cast(date, raw_date)


def _validate_company_for_outcome(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    lock_for_update: bool = True,
) -> Company:
    qs = Company.objects.for_tenant(tenant_id)
    if lock_for_update:
        qs = qs.select_for_update()
    company = qs.filter(id=coerce_uuid(company_id)).first()
    if company is None:
        raise ValidationDomainError(
            "Referenced partner company does not belong to this institution.",
            field_errors={
                "company_id": [
                    {
                        "code": "NOT_FOUND",
                        "message": "Partner company was not found in this tenant.",
                    }
                ]
            },
        )
    if company.status == CompanyStatus.INACTIVE:
        raise ValidationDomainError(
            "New collaboration outcomes cannot link to an INACTIVE partner company.",
            field_errors={
                "company_id": [
                    {
                        "code": "COMPANY_INACTIVE",
                        "message": ("INACTIVE companies cannot receive new outcomes."),
                    }
                ]
            },
        )
    return cast(Company, company)


def _validate_sponsored_project_link_for_outcome(
    *,
    tenant_id: uuid.UUID,
    sponsored_project_id: uuid.UUID,
    company_id: uuid.UUID,
    scope: ScopeResolver | None,
    trusted_internal: bool,
    enforce_active_eligibility: bool = True,
    lock_for_update: bool = True,
) -> SponsoredProject:
    sp = get_sponsored_project_for_scope(
        tenant_id=tenant_id,
        sponsored_project_id=coerce_uuid(sponsored_project_id),
        scope=scope,
        action_label="Linking this sponsored project to a collaboration outcome",
        lock_for_update=lock_for_update,
        trusted_internal=trusted_internal,
    )
    if sp.company_id != coerce_uuid(company_id):
        raise ValidationDomainError(
            "Linked sponsored project belongs to a different partner company.",
            field_errors={
                "sponsored_project_id": [
                    {
                        "code": "COMPANY_MISMATCH",
                        "message": (
                            "Sponsored project must belong to the selected "
                            "partner company."
                        ),
                    }
                ]
            },
        )
    if enforce_active_eligibility and sp.status == SponsoredProjectStatus.CANCELLED:
        raise ValidationDomainError(
            "CANCELLED sponsored projects cannot be linked to collaboration outcomes.",
            field_errors={
                "sponsored_project_id": [
                    {
                        "code": "INVALID_SPONSORED_PROJECT_STATUS",
                        "message": (
                            "Cancelled sponsored projects cannot back new outcome "
                            "links."
                        ),
                    }
                ]
            },
        )
    return sp


def _validate_mou_link_for_outcome(
    *,
    tenant_id: uuid.UUID,
    mou_id: uuid.UUID,
    company_id: uuid.UUID,
    outcome_campus_id: uuid.UUID | None,
    outcome_department_id: uuid.UUID | None,
    achieved_date: date,
    enforce_status_eligibility: bool = True,
    validate_scope: bool = True,
    lock_for_update: bool = True,
) -> MouAgreement:
    qs = MouAgreement.objects.for_tenant(tenant_id)
    if lock_for_update:
        qs = qs.select_for_update()
    mou = qs.filter(id=coerce_uuid(mou_id)).first()
    if mou is None:
        raise ValidationDomainError(
            "Referenced MoU agreement does not belong to this institution.",
            field_errors={
                "mou_id": [
                    {
                        "code": "NOT_FOUND",
                        "message": "MoU agreement was not found in this tenant.",
                    }
                ]
            },
        )
    if mou.company_id != coerce_uuid(company_id):
        raise ValidationDomainError(
            "Linked MoU agreement belongs to a different partner company.",
            field_errors={
                "mou_id": [
                    {
                        "code": "COMPANY_MISMATCH",
                        "message": "MoU must belong to the selected partner company.",
                    }
                ]
            },
        )
    if enforce_status_eligibility:
        is_active = mou.status in ELIGIBLE_OUTCOME_MOU_STATUSES
        is_historical_window = (
            mou.status in HISTORICAL_OUTCOME_MOU_STATUSES
            and mou.end_date is not None
            and achieved_date <= mou.end_date
        )
        if not (is_active or is_historical_window):
            raise ValidationDomainError(
                f"MoU agreement in status '{mou.status}' cannot be linked to this "
                "collaboration outcome.",
                field_errors={
                    "mou_id": [
                        {
                            "code": "INVALID_MOU_STATUS",
                            "message": (
                                "Linked MoU must be ACTIVE or EXPIRING_SOON "
                                "(or historical EXPIRED/RENEWED covering "
                                "achieved_date)."
                            ),
                        }
                    ]
                },
            )
    if validate_scope:
        validate_mou_encloses_outcome_scope(
            mou_campus_id=mou.campus_id,
            mou_department_id=mou.department_id,
            outcome_campus_id=outcome_campus_id,
            outcome_department_id=outcome_department_id,
        )
    return cast(MouAgreement, mou)


def _resolve_outcome_scope_from_links(
    *,
    tenant_id: uuid.UUID,
    explicit_org_provided: bool,
    campus_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
    scope: ScopeResolver | None,
    trusted_internal: bool,
    rp_summary: ResearchProjectSummary | None,
    pub_summary: PublicationSummary | None,
    pat_summary: PatentSummary | None,
    sp: SponsoredProject | None,
    mou: MouAgreement | None,
) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """Enforce M6-PO-10-B2 placement & M6-PO-10-B2-C1 single-scope consistency."""
    non_mou_links: list[tuple[str, str, uuid.UUID | None, uuid.UUID | None]] = []
    if rp_summary is not None:
        non_mou_links.append(
            (
                "research_project_id",
                "ResearchProject",
                rp_summary.campus_id,
                rp_summary.department_id,
            )
        )
    if pub_summary is not None:
        non_mou_links.append(
            (
                "publication_id",
                "Publication",
                pub_summary.campus_id,
                pub_summary.department_id,
            )
        )
    if pat_summary is not None:
        non_mou_links.append(
            (
                "patent_id",
                "Patent",
                pat_summary.campus_id,
                pat_summary.department_id,
            )
        )
    if sp is not None:
        non_mou_links.append(
            (
                "sponsored_project_id",
                "SponsoredProject",
                sp.campus_id,
                sp.department_id,
            )
        )

    if explicit_org_provided:
        resolved_cid, resolved_did = resolve_and_validate_outcome_hierarchy(
            tenant_id=tenant_id,
            campus_id=campus_id,
            department_id=department_id,
            scope=scope,
            trusted_internal=trusted_internal,
            auto_default_from_scope=False,
        )
    elif non_mou_links:
        first_cid, first_did = non_mou_links[0][2], non_mou_links[0][3]
        resolved_cid, resolved_did = resolve_and_validate_outcome_hierarchy(
            tenant_id=tenant_id,
            campus_id=first_cid,
            department_id=first_did,
            scope=scope,
            trusted_internal=trusted_internal,
            auto_default_from_scope=False,
        )
    elif mou is not None:
        resolved_cid, resolved_did = resolve_and_validate_outcome_hierarchy(
            tenant_id=tenant_id,
            campus_id=mou.campus_id,
            department_id=mou.department_id,
            scope=scope,
            trusted_internal=trusted_internal,
            auto_default_from_scope=False,
        )
    else:
        resolved_cid, resolved_did = resolve_and_validate_outcome_hierarchy(
            tenant_id=tenant_id,
            campus_id=None,
            department_id=None,
            scope=scope,
            trusted_internal=trusted_internal,
            auto_default_from_scope=False,
        )

    for field_name, label, link_cid, link_did in non_mou_links:
        validate_outcome_link_scope_match(
            field_name=field_name,
            entity_label=label,
            outcome_campus_id=resolved_cid,
            outcome_department_id=resolved_did,
            link_campus_id=link_cid,
            link_department_id=link_did,
        )

    if mou is not None:
        validate_mou_encloses_outcome_scope(
            mou_campus_id=mou.campus_id,
            mou_department_id=mou.department_id,
            outcome_campus_id=resolved_cid,
            outcome_department_id=resolved_did,
        )

    return resolved_cid, resolved_did


def create_collaboration_outcome(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    outcome_type: str,
    title: str,
    achieved_date: date,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    description: str = "",
    campus_id: uuid.UUID | None = None,
    campus_provided: bool = False,
    department_id: uuid.UUID | None = None,
    department_provided: bool = False,
    sponsored_project_id: uuid.UUID | None = None,
    mou_id: uuid.UUID | None = None,
    research_project_id: uuid.UUID | None = None,
    publication_id: uuid.UUID | None = None,
    patent_id: uuid.UUID | None = None,
    now: datetime | None = None,
    as_of_date: date | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> CollaborationOutcome:
    """Create a scoped, non-financial audited CollaborationOutcome + outbox event."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        OUTCOME_WRITE_PERMISSIONS,
        detail=(
            "Recording collaboration outcomes requires "
            "industryops.outcomes.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    assert_no_owned_only_outcome_scope(
        scope=scope,
        action_label="Recording collaboration outcomes",
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    clean_type = _normalize_outcome_type(outcome_type)
    clean_title = _normalize_outcome_title(title)
    clean_description = _normalize_outcome_description(description)
    norm_achieved_date = _validate_achieved_date(
        tenant_id=validated_tenant,
        raw_date=achieved_date,
        now=now,
        as_of_date=as_of_date,
    )

    explicit_org_provided = (
        campus_provided
        or department_provided
        or campus_id is not None
        or department_id is not None
    )

    with transaction.atomic():
        company = _validate_company_for_outcome(
            tenant_id=validated_tenant,
            company_id=company_id,
            lock_for_update=True,
        )

        rp_summary = (
            require_linkable_research_project_for_outcome(
                tenant_id=validated_tenant,
                project_id=coerce_uuid(research_project_id),
                scope=scope,
                lock_for_update=True,
                trusted_internal=trusted_internal,
            )
            if research_project_id is not None
            else None
        )
        pub_summary = (
            require_verified_publication_for_outcome(
                tenant_id=validated_tenant,
                publication_id=coerce_uuid(publication_id),
                scope=scope,
                lock_for_update=True,
                trusted_internal=trusted_internal,
            )
            if publication_id is not None
            else None
        )
        pat_summary = (
            require_verified_patent_for_outcome(
                tenant_id=validated_tenant,
                patent_id=coerce_uuid(patent_id),
                scope=scope,
                lock_for_update=True,
                trusted_internal=trusted_internal,
            )
            if patent_id is not None
            else None
        )
        sp = (
            _validate_sponsored_project_link_for_outcome(
                tenant_id=validated_tenant,
                sponsored_project_id=coerce_uuid(sponsored_project_id),
                company_id=company.id,
                scope=scope,
                trusted_internal=trusted_internal,
                enforce_active_eligibility=True,
                lock_for_update=True,
            )
            if sponsored_project_id is not None
            else None
        )
        mou = (
            _validate_mou_link_for_outcome(
                tenant_id=validated_tenant,
                mou_id=coerce_uuid(mou_id),
                company_id=company.id,
                outcome_campus_id=None,
                outcome_department_id=None,
                achieved_date=norm_achieved_date,
                enforce_status_eligibility=True,
                validate_scope=False,
                lock_for_update=True,
            )
            if mou_id is not None
            else None
        )

        # Evaluate strict B2 placement & B2-C1 consistency before checking MoU enclosure
        # with the concrete resolved scope.
        out_cid, out_did = _resolve_outcome_scope_from_links(
            tenant_id=validated_tenant,
            explicit_org_provided=explicit_org_provided,
            campus_id=campus_id,
            department_id=department_id,
            scope=scope,
            trusted_internal=trusted_internal,
            rp_summary=rp_summary,
            pub_summary=pub_summary,
            pat_summary=pat_summary,
            sp=sp,
            mou=mou,
        )

        outcome = CollaborationOutcome(
            tenant_id=validated_tenant,
            company_id=company.id,
            campus_id=out_cid,
            department_id=out_did,
            sponsored_project_id=sp.id if sp is not None else None,
            mou_id=mou.id if mou is not None else None,
            research_project_id=rp_summary.id if rp_summary is not None else None,
            publication_id=pub_summary.id if pub_summary is not None else None,
            patent_id=pat_summary.id if pat_summary is not None else None,
            outcome_type=clean_type,
            title=clean_title,
            description=clean_description,
            achieved_date=norm_achieved_date,
            recorded_by_membership_id=actor.id,
        )
        run_model_clean(outcome)
        outcome.save()

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.outcome.recorded",
            resource_type="collaboration_outcome",
            resource_id=outcome.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "company_id": str(outcome.company_id),
                "campus_id": str(outcome.campus_id) if outcome.campus_id else None,
                "department_id": (
                    str(outcome.department_id) if outcome.department_id else None
                ),
                "sponsored_project_id": (
                    str(outcome.sponsored_project_id)
                    if outcome.sponsored_project_id
                    else None
                ),
                "mou_id": str(outcome.mou_id) if outcome.mou_id else None,
                "research_project_id": (
                    str(outcome.research_project_id)
                    if outcome.research_project_id
                    else None
                ),
                "publication_id": (
                    str(outcome.publication_id) if outcome.publication_id else None
                ),
                "patent_id": str(outcome.patent_id) if outcome.patent_id else None,
                "outcome_type": outcome.outcome_type,
                "title": outcome.title,
                "achieved_date": outcome.achieved_date.isoformat(),
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

        OutboxService.publish(
            event_type="industryops.outcome.recorded",
            aggregate_type="collaboration_outcome",
            aggregate_id=outcome.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            data=_build_outcome_outbox_payload(outcome),
            idempotency_key=outcome_recorded_idempotency_key(outcome.id),
        )
        return outcome


def _diff_uuid(old_val: uuid.UUID | None, new_val: uuid.UUID | None) -> dict[str, Any]:
    return {
        "from": str(old_val) if old_val else None,
        "to": str(new_val) if new_val else None,
    }


def update_collaboration_outcome(
    *,
    tenant_id: uuid.UUID,
    outcome_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    company_id: uuid.UUID | None = None,
    company_id_provided: bool = False,
    campus_id: uuid.UUID | None = None,
    campus_id_provided: bool = False,
    department_id: uuid.UUID | None = None,
    department_id_provided: bool = False,
    sponsored_project_id: uuid.UUID | None = None,
    sponsored_project_id_provided: bool = False,
    mou_id: uuid.UUID | None = None,
    mou_id_provided: bool = False,
    research_project_id: uuid.UUID | None = None,
    research_project_id_provided: bool = False,
    publication_id: uuid.UUID | None = None,
    publication_id_provided: bool = False,
    patent_id: uuid.UUID | None = None,
    patent_id_provided: bool = False,
    outcome_type: str | None = None,
    title: str | None = None,
    description: str | None = None,
    expected_updated_at: datetime | None = None,
    achieved_date: date | None = None,
    now: datetime | None = None,
    as_of_date: date | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> CollaborationOutcome:
    """Update a CollaborationOutcome with mandatory expected_updated_at & audit."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        OUTCOME_WRITE_PERMISSIONS,
        detail=(
            "Updating collaboration outcomes requires "
            "industryops.outcomes.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    assert_no_owned_only_outcome_scope(
        scope=scope,
        action_label="Updating collaboration outcomes",
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    with transaction.atomic():
        locked = get_outcome_for_scope(
            tenant_id=validated_tenant,
            outcome_id=outcome_id,
            scope=scope,
            action_label="Updating this collaboration outcome",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        if expected_updated_at is None:
            raise ValidationDomainError(
                "expected_updated_at is required when updating a collaboration "
                "outcome (M6-PO-10-E1-A).",
                field_errors={
                    "expected_updated_at": [
                        {
                            "code": "REQUIRED",
                            "message": (
                                "Provide expected_updated_at matching updated_at."
                            ),
                        }
                    ]
                },
            )
        assert_expected_updated_at(
            actual=locked.updated_at,
            expected=expected_updated_at,
            resource_label="Collaboration outcome",
        )

        changes: dict[str, Any] = {}

        if outcome_type is not None:
            next_type = _normalize_outcome_type(outcome_type)
            if next_type != locked.outcome_type:
                changes["outcome_type"] = {
                    "from": locked.outcome_type,
                    "to": next_type,
                }
                locked.outcome_type = next_type

        if title is not None:
            next_title = _normalize_outcome_title(title)
            if next_title != locked.title:
                changes["title"] = {"from": locked.title, "to": next_title}
                locked.title = next_title

        if description is not None:
            next_desc = _normalize_outcome_description(description)
            if next_desc != locked.description:
                changes["description"] = {
                    "from": locked.description,
                    "to": next_desc,
                }
                locked.description = next_desc

        if achieved_date is not None:
            next_date = _validate_achieved_date(
                tenant_id=validated_tenant,
                raw_date=achieved_date,
                now=now,
                as_of_date=as_of_date,
            )
            if next_date != locked.achieved_date:
                changes["achieved_date"] = {
                    "from": locked.achieved_date.isoformat(),
                    "to": next_date.isoformat(),
                }
                locked.achieved_date = next_date

        # Company update (preserve historical INACTIVE company when unchanged)
        target_company_id = locked.company_id
        if company_id_provided:
            if company_id is None:
                raise ValidationDomainError(
                    "company_id cannot be null.",
                    field_errors={
                        "company_id": [
                            {"code": "REQUIRED", "message": "company_id is required."}
                        ]
                    },
                )
            req_cid = coerce_uuid(company_id)
            if req_cid != locked.company_id:
                new_comp = _validate_company_for_outcome(
                    tenant_id=validated_tenant,
                    company_id=req_cid,
                    lock_for_update=True,
                )
                changes["company_id"] = _diff_uuid(locked.company_id, new_comp.id)
                target_company_id = new_comp.id
                locked.company_id = new_comp.id

        # Link updates
        target_rp_id = (
            (coerce_uuid(research_project_id) if research_project_id else None)
            if research_project_id_provided
            else locked.research_project_id
        )
        target_pub_id = (
            (coerce_uuid(publication_id) if publication_id else None)
            if publication_id_provided
            else locked.publication_id
        )
        target_pat_id = (
            (coerce_uuid(patent_id) if patent_id else None)
            if patent_id_provided
            else locked.patent_id
        )
        target_sp_id = (
            (coerce_uuid(sponsored_project_id) if sponsored_project_id else None)
            if sponsored_project_id_provided
            else locked.sponsored_project_id
        )
        target_mou_id = (
            (coerce_uuid(mou_id) if mou_id else None)
            if mou_id_provided
            else locked.mou_id
        )

        rp_summary: ResearchProjectSummary | None = None
        if target_rp_id is not None:
            if target_rp_id != locked.research_project_id:
                rp_summary = require_linkable_research_project_for_outcome(
                    tenant_id=validated_tenant,
                    project_id=target_rp_id,
                    scope=scope,
                    lock_for_update=True,
                    trusted_internal=trusted_internal,
                )
            else:
                rp_summary = get_research_project_summaries_by_ids(
                    tenant_id=validated_tenant, project_ids=[target_rp_id]
                ).get(target_rp_id)

        pub_summary: PublicationSummary | None = None
        if target_pub_id is not None:
            if target_pub_id != locked.publication_id:
                pub_summary = require_verified_publication_for_outcome(
                    tenant_id=validated_tenant,
                    publication_id=target_pub_id,
                    scope=scope,
                    lock_for_update=True,
                    trusted_internal=trusted_internal,
                )
            else:
                pub_summary = get_publication_summaries_by_ids(
                    tenant_id=validated_tenant, publication_ids=[target_pub_id]
                ).get(target_pub_id)

        pat_summary: PatentSummary | None = None
        if target_pat_id is not None:
            if target_pat_id != locked.patent_id:
                pat_summary = require_verified_patent_for_outcome(
                    tenant_id=validated_tenant,
                    patent_id=target_pat_id,
                    scope=scope,
                    lock_for_update=True,
                    trusted_internal=trusted_internal,
                )
            else:
                pat_summary = get_patent_summaries_by_ids(
                    tenant_id=validated_tenant, patent_ids=[target_pat_id]
                ).get(target_pat_id)

        sp_obj: SponsoredProject | None = None
        if target_sp_id is not None:
            sp_changed = target_sp_id != locked.sponsored_project_id
            sp_obj = _validate_sponsored_project_link_for_outcome(
                tenant_id=validated_tenant,
                sponsored_project_id=target_sp_id,
                company_id=target_company_id,
                scope=scope,
                trusted_internal=trusted_internal,
                enforce_active_eligibility=sp_changed,
                lock_for_update=True,
            )

        mou_obj: MouAgreement | None = None
        if target_mou_id is not None:
            mou_changed = target_mou_id != locked.mou_id
            mou_obj = _validate_mou_link_for_outcome(
                tenant_id=validated_tenant,
                mou_id=target_mou_id,
                company_id=target_company_id,
                outcome_campus_id=None,
                outcome_department_id=None,
                achieved_date=locked.achieved_date,
                enforce_status_eligibility=mou_changed,
                validate_scope=False,
                lock_for_update=True,
            )

        org_changed = campus_id_provided or department_id_provided
        links_changed = (
            target_rp_id != locked.research_project_id
            or target_pub_id != locked.publication_id
            or target_pat_id != locked.patent_id
            or target_sp_id != locked.sponsored_project_id
            or target_mou_id != locked.mou_id
        )
        if org_changed or links_changed:
            raw_cid = campus_id if campus_id_provided else locked.campus_id
            raw_did = department_id if department_id_provided else locked.department_id
            if (
                department_id_provided
                and not campus_id_provided
                and raw_did is not None
            ):
                raw_cid = None
            preserve_or_explicit_org = org_changed or (
                locked.campus_id is not None or locked.department_id is not None
            )
            new_cid, new_did = _resolve_outcome_scope_from_links(
                tenant_id=validated_tenant,
                explicit_org_provided=preserve_or_explicit_org,
                campus_id=raw_cid,
                department_id=raw_did,
                scope=scope,
                trusted_internal=trusted_internal,
                rp_summary=rp_summary,
                pub_summary=pub_summary,
                pat_summary=pat_summary,
                sp=sp_obj,
                mou=mou_obj,
            )
            if new_cid != locked.campus_id:
                changes["campus_id"] = _diff_uuid(locked.campus_id, new_cid)
                locked.campus_id = new_cid
            if new_did != locked.department_id:
                changes["department_id"] = _diff_uuid(locked.department_id, new_did)
                locked.department_id = new_did

        for attr, new_id in (
            ("research_project_id", target_rp_id),
            ("publication_id", target_pub_id),
            ("patent_id", target_pat_id),
            ("sponsored_project_id", target_sp_id),
            ("mou_id", target_mou_id),
        ):
            old_id = getattr(locked, attr)
            if new_id != old_id:
                changes[attr] = _diff_uuid(old_id, new_id)
                setattr(locked, attr, new_id)

        run_model_clean(locked)
        locked.save()

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.outcome.updated",
            resource_type="collaboration_outcome",
            resource_id=locked.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return locked
