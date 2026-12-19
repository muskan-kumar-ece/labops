"""IndustryOps M6.6 Stage 2A SponsoredProject CRUD, lifecycle & amendment services."""

from __future__ import annotations

import uuid
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final, cast

from django.db import IntegrityError, transaction

from apps.audit.services import AuditService
from apps.core.exceptions import ValidationDomainError
from apps.core.tenancy import coerce_uuid
from apps.industryops.enums import CompanyStatus, MouStatus, SponsoredProjectStatus
from apps.industryops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.industryops.models import Company, MouAgreement, SponsoredProject
from apps.industryops.services.access import (
    SPONSORED_PROJECT_MANAGE_PERMISSIONS,
    assert_expected_updated_at,
    assert_has_any_permission,
    assert_no_owned_only_sponsored_project_scope,
    get_sponsored_project_for_scope,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
    resolve_and_validate_sponsored_project_hierarchy,
    run_model_clean,
    validate_mou_encloses_sponsored_project_scope,
    validate_sponsored_project_research_project_scope_match,
)
from apps.industryops.services.mous import resolve_tenant_local_today
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import ResearchProjectStatus
from apps.researchops.selectors import (
    ResearchProjectSummary,
    require_sponsorable_research_project,
)
from apps.researchops.services import (
    InnovationProjectInput,
    create_project_for_sponsorship,
)

MAX_SPONSORED_PROJECT_TITLE_LENGTH: Final[int] = 220
MAX_AMENDMENT_REASON_LENGTH: Final[int] = 500
MAX_BIGINT_PAISE: Final[int] = 9_223_372_036_854_775_807

SPONSORED_PROJECT_CREATED_OUTBOX_KEY_PREFIX: Final[str] = "spon_cr"
SPONSORED_PROJECT_COMPLETED_OUTBOX_KEY_PREFIX: Final[str] = "spon_cmp"
SPONSORED_PROJECT_CANCELLED_OUTBOX_KEY_PREFIX: Final[str] = "spon_can"

ALLOWED_SPONSORED_PROJECT_CREATE_STATUSES: Final[frozenset[str]] = frozenset(
    {
        SponsoredProjectStatus.PROPOSED,
        SponsoredProjectStatus.ACTIVE,
        SponsoredProjectStatus.COMPLETED,
    }
)

ALLOWED_SPONSORED_PROJECT_TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    SponsoredProjectStatus.PROPOSED: frozenset(
        {
            SponsoredProjectStatus.ACTIVE,
            SponsoredProjectStatus.CANCELLED,
        }
    ),
    SponsoredProjectStatus.ACTIVE: frozenset(
        {
            SponsoredProjectStatus.COMPLETED,
            SponsoredProjectStatus.CANCELLED,
        }
    ),
    SponsoredProjectStatus.COMPLETED: frozenset(),
    SponsoredProjectStatus.CANCELLED: frozenset(),
}

TERMINAL_SPONSORED_PROJECT_STATUSES: Final[frozenset[str]] = frozenset(
    {
        SponsoredProjectStatus.COMPLETED,
        SponsoredProjectStatus.CANCELLED,
    }
)

ELIGIBLE_MOU_STATUSES: Final[frozenset[str]] = frozenset(
    {
        MouStatus.ACTIVE,
        MouStatus.EXPIRING_SOON,
    }
)
HISTORICAL_BACKFILL_MOU_STATUSES: Final[frozenset[str]] = frozenset(
    {
        MouStatus.ACTIVE,
        MouStatus.EXPIRING_SOON,
        MouStatus.EXPIRED,
        MouStatus.RENEWED,
    }
)

__all__ = [
    "ALLOWED_SPONSORED_PROJECT_CREATE_STATUSES",
    "ALLOWED_SPONSORED_PROJECT_TRANSITIONS",
    "ELIGIBLE_MOU_STATUSES",
    "HISTORICAL_BACKFILL_MOU_STATUSES",
    "MAX_AMENDMENT_REASON_LENGTH",
    "MAX_BIGINT_PAISE",
    "MAX_SPONSORED_PROJECT_TITLE_LENGTH",
    "SPONSORED_PROJECT_CANCELLED_OUTBOX_KEY_PREFIX",
    "SPONSORED_PROJECT_COMPLETED_OUTBOX_KEY_PREFIX",
    "SPONSORED_PROJECT_CREATED_OUTBOX_KEY_PREFIX",
    "TERMINAL_SPONSORED_PROJECT_STATUSES",
    "InlineResearchProjectCreateInput",
    "create_sponsored_project",
    "sponsored_project_cancelled_idempotency_key",
    "sponsored_project_completed_idempotency_key",
    "sponsored_project_created_idempotency_key",
    "update_sponsored_project",
]


@dataclass(frozen=True, slots=True)
class InlineResearchProjectCreateInput:
    """Validated ResearchProject payload passed into bounded sponsorship creation."""

    department_id: uuid.UUID
    project_code: str
    title: str
    project_type: str
    initial_status: str = ResearchProjectStatus.DRAFT
    campus_id: uuid.UUID | None = None
    description: str = ""
    principal_investigator_id: uuid.UUID | None = None
    start_date: date | None = None
    expected_end_date: date | None = None
    innovation: InnovationProjectInput | None = None


def sponsored_project_created_idempotency_key(sponsored_project_id: uuid.UUID) -> str:
    """Return canonical M6-PO-10-F2 outbox key for sponsorship creation."""
    return f"{SPONSORED_PROJECT_CREATED_OUTBOX_KEY_PREFIX}:{sponsored_project_id}"


def sponsored_project_completed_idempotency_key(
    sponsored_project_id: uuid.UUID,
) -> str:
    """Return canonical M6-PO-10-F2 outbox key for sponsorship completion."""
    return f"{SPONSORED_PROJECT_COMPLETED_OUTBOX_KEY_PREFIX}:{sponsored_project_id}"


def sponsored_project_cancelled_idempotency_key(
    sponsored_project_id: uuid.UUID,
) -> str:
    """Return canonical M6-PO-10-F2 outbox key for sponsorship cancellation."""
    return f"{SPONSORED_PROJECT_CANCELLED_OUTBOX_KEY_PREFIX}:{sponsored_project_id}"


def _build_telemetry_outbox_payload(sp: SponsoredProject) -> dict[str, Any]:
    """Build strictly non-financial, zero-PII, zero-recipient telemetry payload."""
    return {
        "sponsored_project_id": str(sp.id),
        "company_id": str(sp.company_id),
        "mou_id": str(sp.mou_id) if sp.mou_id else None,
        "research_project_id": (
            str(sp.research_project_id) if sp.research_project_id else None
        ),
        "campus_id": str(sp.campus_id) if sp.campus_id else None,
        "department_id": str(sp.department_id) if sp.department_id else None,
        "status": sp.status,
        "recipient_membership_ids": [],
    }


def _validate_positive_paise(
    value: Any,
    *,
    field_name: str = "sponsorship_amount_paise",
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationDomainError(
            f"{field_name} must be a positive integer in paise.",
            field_errors={
                field_name: [
                    {
                        "code": "INVALID_INTEGER",
                        "message": "Must be a positive whole integer in paise.",
                    }
                ]
            },
        )
    if value <= 0 or value > MAX_BIGINT_PAISE:
        raise ValidationDomainError(
            f"{field_name} must be between 1 and {MAX_BIGINT_PAISE} paise.",
            field_errors={
                field_name: [
                    {
                        "code": "OUT_OF_RANGE",
                        "message": "Sponsorship amount must be positive integer paise.",
                    }
                ]
            },
        )
    return int(value)


def _normalize_clean_title(raw_title: Any) -> str:
    if not isinstance(raw_title, str):
        raise ValidationDomainError(
            "Sponsored project title must be text.",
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
            "Sponsored project title cannot be blank.",
            field_errors={
                "title": [
                    {
                        "code": "REQUIRED",
                        "message": "Title cannot be blank.",
                    }
                ]
            },
        )
    if len(clean) > MAX_SPONSORED_PROJECT_TITLE_LENGTH:
        raise ValidationDomainError(
            f"Sponsored project title cannot exceed "
            f"{MAX_SPONSORED_PROJECT_TITLE_LENGTH} characters.",
            field_errors={
                "title": [
                    {
                        "code": "MAX_LENGTH",
                        "message": (
                            "Must be at most "
                            f"{MAX_SPONSORED_PROJECT_TITLE_LENGTH} chars."
                        ),
                    }
                ]
            },
        )
    return clean


def _normalize_optional_date(raw_val: Any, *, field_name: str) -> date | None:
    if raw_val is None:
        return None
    if isinstance(raw_val, datetime) or not isinstance(raw_val, date):
        raise ValidationDomainError(
            f"{field_name} must be a calendar date (YYYY-MM-DD).",
            field_errors={
                field_name: [
                    {
                        "code": "INVALID_DATE",
                        "message": "Must be a valid YYYY-MM-DD date.",
                    }
                ]
            },
        )
    return cast(date, raw_val)


def _validate_sponsorship_dates(
    *,
    tenant_id: uuid.UUID,
    start_date: date | None,
    end_date: date | None,
    status: str,
    is_create: bool,
    now: datetime | None,
    as_of_date: date | None,
) -> tuple[date | None, date | None]:
    norm_start = _normalize_optional_date(start_date, field_name="start_date")
    norm_end = _normalize_optional_date(end_date, field_name="end_date")
    if norm_start is not None and norm_end is not None and norm_end < norm_start:
        raise ValidationDomainError(
            "end_date cannot be earlier than start_date.",
            field_errors={
                "end_date": [
                    {
                        "code": "DATE_ORDER",
                        "message": "end_date cannot precede start_date.",
                    }
                ]
            },
        )
    if is_create and status == SponsoredProjectStatus.COMPLETED:
        if norm_end is None:
            raise ValidationDomainError(
                "end_date is required when creating a historical COMPLETED "
                "sponsorship.",
                field_errors={
                    "end_date": [
                        {
                            "code": "REQUIRED",
                            "message": (
                                "Completed historical sponsorship backfill "
                                "requires end_date."
                            ),
                        }
                    ]
                },
            )
        tenant_today = resolve_tenant_local_today(
            tenant_id=tenant_id,
            now=now,
            as_of_date=as_of_date,
        )
        if norm_end > tenant_today:
            raise ValidationDomainError(
                f"Historical COMPLETED sponsorship end_date ({norm_end.isoformat()}) "
                f"cannot exceed tenant local today ({tenant_today.isoformat()}).",
                field_errors={
                    "end_date": [
                        {
                            "code": "FUTURE_DATE",
                            "message": (
                                "Historical completed end_date cannot be in the future."
                            ),
                        }
                    ]
                },
            )
    return norm_start, norm_end


def _validate_company_for_sponsorship(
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
            "New sponsored projects cannot link to an INACTIVE partner company.",
            field_errors={
                "company_id": [
                    {
                        "code": "COMPANY_INACTIVE",
                        "message": (
                            "INACTIVE companies cannot receive new sponsorships."
                        ),
                    }
                ]
            },
        )
    return cast(Company, company)


def _validate_mou_for_sponsorship(
    *,
    tenant_id: uuid.UUID,
    mou_id: uuid.UUID,
    company_id: uuid.UUID,
    sponsorship_campus_id: uuid.UUID | None,
    sponsorship_department_id: uuid.UUID | None,
    allow_historical_mou: bool = False,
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
    allowed_statuses = (
        HISTORICAL_BACKFILL_MOU_STATUSES
        if allow_historical_mou
        else ELIGIBLE_MOU_STATUSES
    )
    if mou.status not in allowed_statuses:
        raise ValidationDomainError(
            f"MoU agreement in status '{mou.status}' cannot be linked here.",
            field_errors={
                "mou_id": [
                    {
                        "code": "INVALID_MOU_STATUS",
                        "message": (
                            "Linked MoU must be ACTIVE or EXPIRING_SOON "
                            "(EXPIRED/RENEWED allowed only on historical backfill)."
                        ),
                    }
                ]
            },
        )
    validate_mou_encloses_sponsored_project_scope(
        mou_campus_id=mou.campus_id,
        mou_department_id=mou.department_id,
        sponsorship_campus_id=sponsorship_campus_id,
        sponsorship_department_id=sponsorship_department_id,
    )
    return cast(MouAgreement, mou)


def create_sponsored_project(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    title: str,
    sponsorship_amount_paise: int,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    mou_id: uuid.UUID | None = None,
    campus_id: uuid.UUID | None = None,
    campus_provided: bool = False,
    department_id: uuid.UUID | None = None,
    department_provided: bool = False,
    start_date: date | None = None,
    end_date: date | None = None,
    status: str = SponsoredProjectStatus.PROPOSED,
    research_project_id: uuid.UUID | None = None,
    create_research_project: InlineResearchProjectCreateInput | None = None,
    now: datetime | None = None,
    as_of_date: date | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> SponsoredProject:
    """Create a SponsoredProject atomically with ResearchProject XOR create/link."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        SPONSORED_PROJECT_MANAGE_PERMISSIONS,
        detail=(
            "Creating sponsored projects requires "
            "industryops.sponsored_projects.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    assert_no_owned_only_sponsored_project_scope(
        scope=scope,
        action_label="Creating sponsored projects",
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    clean_status = str(status or SponsoredProjectStatus.PROPOSED).strip()
    if clean_status not in ALLOWED_SPONSORED_PROJECT_CREATE_STATUSES:
        raise ValidationDomainError(
            "Sponsored projects can only be created in PROPOSED, ACTIVE, or "
            "COMPLETED (historical backfill) status.",
            field_errors={
                "status": [
                    {
                        "code": "INVALID_INITIAL_STATUS",
                        "message": (
                            "Initial status must be PROPOSED, ACTIVE, or COMPLETED."
                        ),
                    }
                ]
            },
        )

    has_existing_rp = research_project_id is not None
    has_inline_rp = create_research_project is not None
    if has_existing_rp == has_inline_rp:
        raise ValidationDomainError(
            "Provide exclusively one of research_project_id or "
            "create_research_project (XOR).",
            field_errors={
                "research_project_id": [
                    {
                        "code": "XOR_REQUIRED",
                        "message": (
                            "Provide either an existing research_project_id or "
                            "create_research_project, never both or neither."
                        ),
                    }
                ]
            },
        )

    clean_title = _normalize_clean_title(title)
    clean_amount = _validate_positive_paise(sponsorship_amount_paise)
    norm_start, norm_end = _validate_sponsorship_dates(
        tenant_id=validated_tenant,
        start_date=start_date,
        end_date=end_date,
        status=clean_status,
        is_create=True,
        now=now,
        as_of_date=as_of_date,
    )

    explicit_org_provided = (
        campus_provided
        or department_provided
        or campus_id is not None
        or department_id is not None
    )
    explicit_sp_cid: uuid.UUID | None = None
    explicit_sp_did: uuid.UUID | None = None
    if explicit_org_provided:
        explicit_sp_cid, explicit_sp_did = (
            resolve_and_validate_sponsored_project_hierarchy(
                tenant_id=validated_tenant,
                campus_id=campus_id,
                department_id=department_id,
                scope=scope,
                trusted_internal=trusted_internal,
                auto_default_from_scope=False,
            )
        )

    with transaction.atomic():
        # Follow deterministic lock ordering:
        # Idempotency Lock -> ResearchProject [FOR UPDATE or create+quota] ->
        # Company/MoU [FOR UPDATE] -> SponsoredProject.
        rp_summary: ResearchProjectSummary
        if research_project_id is not None:
            rp_summary = require_sponsorable_research_project(
                tenant_id=validated_tenant,
                project_id=coerce_uuid(research_project_id),
                scope=scope,
                allow_completed=(clean_status == SponsoredProjectStatus.COMPLETED),
                lock_for_update=True,
                trusted_internal=trusted_internal,
            )
            if (
                SponsoredProject.objects.for_tenant(validated_tenant)
                .filter(research_project_id=rp_summary.id)
                .exists()
            ):
                raise DuplicateResourceError(
                    "This ResearchProject is already linked to another "
                    "sponsored project."
                )
        else:
            assert create_research_project is not None
            rp_summary = create_project_for_sponsorship(
                tenant_id=validated_tenant,
                department_id=create_research_project.department_id,
                campus_id=create_research_project.campus_id,
                project_code=create_research_project.project_code,
                title=create_research_project.title,
                description=create_research_project.description,
                project_type=create_research_project.project_type,
                principal_investigator_id=create_research_project.principal_investigator_id,
                start_date=create_research_project.start_date,
                expected_end_date=create_research_project.expected_end_date,
                initial_status=create_research_project.initial_status,
                innovation=create_research_project.innovation,
                scope=scope,
                caller_permissions=caller_permissions,
                actor_user_id=actor_user_id,
                actor_membership_id=actor.id,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )

        if explicit_org_provided:
            sp_cid = explicit_sp_cid
            sp_did = explicit_sp_did
        else:
            sp_cid, sp_did = resolve_and_validate_sponsored_project_hierarchy(
                tenant_id=validated_tenant,
                campus_id=rp_summary.campus_id,
                department_id=rp_summary.department_id,
                scope=scope,
                trusted_internal=trusted_internal,
                auto_default_from_scope=False,
            )

        validate_sponsored_project_research_project_scope_match(
            sponsorship_campus_id=sp_cid,
            sponsorship_department_id=sp_did,
            research_project_campus_id=rp_summary.campus_id,
            research_project_department_id=rp_summary.department_id,
        )

        company = _validate_company_for_sponsorship(
            tenant_id=validated_tenant,
            company_id=company_id,
            lock_for_update=True,
        )
        validated_mou_id: uuid.UUID | None = None
        if mou_id is not None:
            mou = _validate_mou_for_sponsorship(
                tenant_id=validated_tenant,
                mou_id=mou_id,
                company_id=company.id,
                sponsorship_campus_id=sp_cid,
                sponsorship_department_id=sp_did,
                allow_historical_mou=(clean_status == SponsoredProjectStatus.COMPLETED),
                lock_for_update=True,
            )
            validated_mou_id = mou.id

        sponsored_project = SponsoredProject(
            tenant_id=validated_tenant,
            company_id=company.id,
            mou_id=validated_mou_id,
            research_project_id=rp_summary.id,
            campus_id=sp_cid,
            department_id=sp_did,
            title=clean_title,
            sponsorship_amount_paise=clean_amount,
            start_date=norm_start,
            end_date=norm_end,
            status=clean_status,
            managed_by_membership_id=actor.id,
        )
        run_model_clean(sponsored_project)
        try:
            with transaction.atomic():
                sponsored_project.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "This ResearchProject is already linked to another sponsored project."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.sponsored_project.created",
            resource_type="sponsored_project",
            resource_id=sponsored_project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "company_id": str(sponsored_project.company_id),
                "mou_id": (
                    str(sponsored_project.mou_id) if sponsored_project.mou_id else None
                ),
                "research_project_id": str(sponsored_project.research_project_id),
                "campus_id": (
                    str(sponsored_project.campus_id)
                    if sponsored_project.campus_id
                    else None
                ),
                "department_id": (
                    str(sponsored_project.department_id)
                    if sponsored_project.department_id
                    else None
                ),
                "title": sponsored_project.title,
                "status": sponsored_project.status,
                "created_research_project": has_inline_rp,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

        OutboxService.publish(
            event_type="industryops.sponsored_project.created",
            aggregate_type="sponsored_project",
            aggregate_id=sponsored_project.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            data=_build_telemetry_outbox_payload(sponsored_project),
            idempotency_key=sponsored_project_created_idempotency_key(
                sponsored_project.id
            ),
        )
        return sponsored_project


def update_sponsored_project(
    *,
    tenant_id: uuid.UUID,
    sponsored_project_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    title: str | None = None,
    mou_id: uuid.UUID | None = None,
    mou_id_provided: bool = False,
    start_date: date | None = None,
    start_date_provided: bool = False,
    end_date: date | None = None,
    end_date_provided: bool = False,
    sponsorship_amount_paise: int | None = None,
    amendment_reason: str | None = None,
    status: str | None = None,
    expected_updated_at: datetime | None = None,
    now: datetime | None = None,
    as_of_date: date | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> SponsoredProject:
    """Update a SponsoredProject, enforce transitions & ACTIVE audited amendments."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        SPONSORED_PROJECT_MANAGE_PERMISSIONS,
        detail=(
            "Updating sponsored projects requires "
            "industryops.sponsored_projects.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    assert_no_owned_only_sponsored_project_scope(
        scope=scope,
        action_label="Updating sponsored projects",
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    if status is not None and status not in SponsoredProjectStatus.values:
        raise ValidationDomainError(
            f"Unsupported sponsored project status '{status}'.",
            field_errors={
                "status": [
                    {
                        "code": "INVALID_CHOICE",
                        "message": f"Invalid status '{status}'.",
                    }
                ]
            },
        )

    clean_reason = ""
    if amendment_reason is not None:
        if not isinstance(amendment_reason, str):
            raise ValidationDomainError("amendment_reason must be text.")
        clean_reason = amendment_reason.strip()
        if len(clean_reason) > MAX_AMENDMENT_REASON_LENGTH:
            raise ValidationDomainError(
                f"amendment_reason cannot exceed {MAX_AMENDMENT_REASON_LENGTH} "
                "characters.",
                field_errors={
                    "amendment_reason": [
                        {
                            "code": "MAX_LENGTH",
                            "message": (
                                f"Must be at most {MAX_AMENDMENT_REASON_LENGTH} chars."
                            ),
                        }
                    ]
                },
            )

    with transaction.atomic():
        locked = get_sponsored_project_for_scope(
            tenant_id=validated_tenant,
            sponsored_project_id=sponsored_project_id,
            scope=scope,
            action_label="Updating this sponsored project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        assert_expected_updated_at(
            actual=locked.updated_at,
            expected=expected_updated_at,
            resource_label="Sponsored project",
        )

        old_status = locked.status
        if old_status in TERMINAL_SPONSORED_PROJECT_STATUSES:
            raise InvalidStateTransitionError(
                f"Sponsored projects in terminal status '{old_status}' "
                "cannot be modified."
            )

        target_status = status if status is not None else old_status
        status_changed = target_status != old_status
        if (
            status_changed
            and target_status not in ALLOWED_SPONSORED_PROJECT_TRANSITIONS[old_status]
        ):
            raise InvalidStateTransitionError(
                f"Sponsored project transition '{old_status} -> {target_status}' "
                "is not allowed."
            )

        changes: dict[str, Any] = {}
        amount_changed = False
        old_amount = locked.sponsorship_amount_paise

        if sponsorship_amount_paise is not None:
            new_amount = _validate_positive_paise(sponsorship_amount_paise)
            if new_amount != old_amount:
                if target_status == SponsoredProjectStatus.CANCELLED:
                    raise InvalidStateTransitionError(
                        "Cannot amend sponsorship_amount_paise while cancelling a "
                        "sponsored project."
                    )
                if old_status == SponsoredProjectStatus.ACTIVE:
                    if expected_updated_at is None:
                        raise ValidationDomainError(
                            "expected_updated_at is required when amending "
                            "sponsorship_amount_paise on an ACTIVE sponsored project.",
                            field_errors={
                                "expected_updated_at": [
                                    {
                                        "code": "REQUIRED",
                                        "message": (
                                            "Provide expected_updated_at matching "
                                            "updated_at for ACTIVE amendments."
                                        ),
                                    }
                                ]
                            },
                        )
                    if not clean_reason:
                        raise ValidationDomainError(
                            "A non-blank amendment_reason is required when amending "
                            "sponsorship_amount_paise on an ACTIVE sponsored project.",
                            field_errors={
                                "amendment_reason": [
                                    {
                                        "code": "REQUIRED",
                                        "message": (
                                            "Provide non-blank amendment_reason."
                                        ),
                                    }
                                ]
                            },
                        )
                locked.sponsorship_amount_paise = new_amount
                amount_changed = True

        if title is not None:
            cleaned_title = _normalize_clean_title(title)
            if cleaned_title != locked.title:
                changes["title"] = {"from": locked.title, "to": cleaned_title}
                locked.title = cleaned_title

        if mou_id_provided:
            target_mou_id = coerce_uuid(mou_id) if mou_id is not None else None
            if target_mou_id != locked.mou_id:
                if target_mou_id is not None:
                    _validate_mou_for_sponsorship(
                        tenant_id=validated_tenant,
                        mou_id=target_mou_id,
                        company_id=locked.company_id,
                        sponsorship_campus_id=locked.campus_id,
                        sponsorship_department_id=locked.department_id,
                        allow_historical_mou=False,
                        lock_for_update=True,
                    )
                changes["mou_id"] = {
                    "from": str(locked.mou_id) if locked.mou_id else None,
                    "to": str(target_mou_id) if target_mou_id else None,
                }
                locked.mou_id = target_mou_id

        next_start = start_date if start_date_provided else locked.start_date
        next_end = end_date if end_date_provided else locked.end_date
        norm_start, norm_end = _validate_sponsorship_dates(
            tenant_id=validated_tenant,
            start_date=next_start,
            end_date=next_end,
            status=target_status,
            is_create=False,
            now=now,
            as_of_date=as_of_date,
        )
        if norm_start != locked.start_date:
            changes["start_date"] = {
                "from": locked.start_date.isoformat() if locked.start_date else None,
                "to": norm_start.isoformat() if norm_start else None,
            }
            locked.start_date = norm_start
        if norm_end != locked.end_date:
            changes["end_date"] = {
                "from": locked.end_date.isoformat() if locked.end_date else None,
                "to": norm_end.isoformat() if norm_end else None,
            }
            locked.end_date = norm_end

        if status_changed:
            locked.status = target_status

        if not (amount_changed or changes or status_changed):
            return locked

        run_model_clean(locked)
        locked.save()

        if amount_changed:
            amend_changes: dict[str, Any] = {
                "sponsorship_amount_paise": {
                    "from": old_amount,
                    "to": locked.sponsorship_amount_paise,
                },
                "status_at_amendment": old_status,
            }
            if clean_reason:
                amend_changes["amendment_reason"] = clean_reason
            AuditService.log_tenant_event(
                tenant_id=validated_tenant,
                action="industryops.sponsored_project.amount_amended",
                resource_type="sponsored_project",
                resource_id=locked.id,
                actor_user_id=actor_user_id,
                actor_membership_id=actor.id,
                changes=amend_changes,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )

        if status_changed:
            status_changes = dict(changes)
            status_changes["status"] = {"from": old_status, "to": target_status}
            AuditService.log_tenant_event(
                tenant_id=validated_tenant,
                action="industryops.sponsored_project.status_changed",
                resource_type="sponsored_project",
                resource_id=locked.id,
                actor_user_id=actor_user_id,
                actor_membership_id=actor.id,
                changes=status_changes,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )
            if target_status == SponsoredProjectStatus.COMPLETED:
                OutboxService.publish(
                    event_type="industryops.sponsored_project.completed",
                    aggregate_type="sponsored_project",
                    aggregate_id=locked.id,
                    tenant_id=validated_tenant,
                    actor_user_id=actor_user_id,
                    actor_membership_id=actor.id,
                    data=_build_telemetry_outbox_payload(locked),
                    idempotency_key=sponsored_project_completed_idempotency_key(
                        locked.id
                    ),
                )
            elif target_status == SponsoredProjectStatus.CANCELLED:
                OutboxService.publish(
                    event_type="industryops.sponsored_project.cancelled",
                    aggregate_type="sponsored_project",
                    aggregate_id=locked.id,
                    tenant_id=validated_tenant,
                    actor_user_id=actor_user_id,
                    actor_membership_id=actor.id,
                    data=_build_telemetry_outbox_payload(locked),
                    idempotency_key=sponsored_project_cancelled_idempotency_key(
                        locked.id
                    ),
                )
        elif changes:
            AuditService.log_tenant_event(
                tenant_id=validated_tenant,
                action="industryops.sponsored_project.updated",
                resource_type="sponsored_project",
                resource_id=locked.id,
                actor_user_id=actor_user_id,
                actor_membership_id=actor.id,
                changes=changes,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )

        return locked
