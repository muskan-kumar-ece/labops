"""Patent filing, verification, prosecution & resubmission services (M5.6-B)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final, cast

from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet

from apps.audit.services import AuditService
from apps.core.exceptions import ValidationDomainError
from apps.core.tenancy import coerce_uuid
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import PatentStatus, VerificationStatus
from apps.researchops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.researchops.models import Patent, ResearchProject
from apps.researchops.services._outputs_common import (
    OUTPUT_UNSET,
    load_members_by_id,
    lock_parent_projects_in_order,
    run_output_resubmission,
    run_output_verification,
    validate_clean_text,
    validate_output_location_and_project,
)
from apps.researchops.services.access import (
    assert_expected_updated_at,
    assert_has_any_permission,
    filter_patents_by_scope,
    get_patent_for_scope,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
)
from apps.researchops.services.documents import (
    PATENT_DOCUMENT_ALLOWED_EXTENSIONS,
    PATENT_DOCUMENT_RESOURCE_TYPES,
    validate_researchops_file_for_linking,
)

PATENT_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.projects.view",
    "researchops.patents.manage",
    "researchops.patents.verify",
)
PATENT_MANAGE_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.patents.manage",)
PATENT_VERIFY_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.patents.verify",)

PATENT_AUDIT_ACTION_CREATED: Final[str] = "researchops.patent.created"
PATENT_AUDIT_ACTION_UPDATED: Final[str] = "researchops.patent.updated"
PATENT_AUDIT_ACTION_PROSECUTION_UPDATED: Final[str] = (
    "researchops.patent.prosecution_updated"
)
PATENT_AUDIT_ACTION_VERIFIED: Final[str] = "researchops.patent.verified"
PATENT_AUDIT_ACTION_REJECTED: Final[str] = "researchops.patent.rejected"
PATENT_AUDIT_ACTION_RESUBMITTED: Final[str] = "researchops.patent.resubmitted"

MAX_PATENT_TITLE_LENGTH: Final[int] = 255
MAX_PATENT_NUMBER_LENGTH: Final[int] = 80
MAX_PATENT_JURISDICTION_LENGTH: Final[int] = 40
PATENT_UNSET: Final[Any] = OUTPUT_UNSET

__all__ = [
    "MAX_PATENT_JURISDICTION_LENGTH",
    "MAX_PATENT_NUMBER_LENGTH",
    "MAX_PATENT_TITLE_LENGTH",
    "PATENT_AUDIT_ACTION_CREATED",
    "PATENT_AUDIT_ACTION_PROSECUTION_UPDATED",
    "PATENT_AUDIT_ACTION_REJECTED",
    "PATENT_AUDIT_ACTION_RESUBMITTED",
    "PATENT_AUDIT_ACTION_UPDATED",
    "PATENT_AUDIT_ACTION_VERIFIED",
    "PATENT_MANAGE_PERMISSIONS",
    "PATENT_UNSET",
    "PATENT_VERIFY_PERMISSIONS",
    "PATENT_VIEW_PERMISSIONS",
    "PatentDetail",
    "create_patent",
    "enrich_patents",
    "get_patent",
    "list_patents",
    "list_patents_queryset",
    "resubmit_patent",
    "update_patent",
    "verify_patent",
]


@dataclass(frozen=True, slots=True)
class PatentDetail:
    """Enriched Patent read model joined with inventor & provenance names."""

    id: uuid.UUID
    campus_id: uuid.UUID
    department_id: uuid.UUID
    research_project_id: uuid.UUID | None
    title: str
    application_number: str
    patent_number: str
    jurisdiction: str
    filing_date: date
    grant_date: date | None
    status: str
    verification_status: str
    lead_inventor_membership_id: uuid.UUID | None
    lead_inventor_name: str
    verified_by_membership_id: uuid.UUID | None
    verified_by_name: str
    verified_at: datetime | None
    created_by_membership_id: uuid.UUID | None
    created_by_name: str
    document_file_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


def _peek_patent_project_id(
    tenant_id: uuid.UUID, patent_id: uuid.UUID
) -> uuid.UUID | None:
    return (
        Patent.objects.for_tenant(tenant_id)
        .filter(id=patent_id)
        .values_list("research_project_id", flat=True)
        .first()
    )


def _fetch_locked_patent(
    tenant_id: uuid.UUID,
    patent_id: uuid.UUID,
    scope: ScopeResolver | None,
    trusted_internal: bool,
) -> Patent:
    return get_patent_for_scope(
        tenant_id=tenant_id,
        patent_id=patent_id,
        scope=scope,
        action_label="Modifying this patent",
        lock_for_update=True,
        trusted_internal=trusted_internal,
    )


def _is_patent_self_verifier(
    tenant_id: uuid.UUID, patent: Patent, actor_membership_id: uuid.UUID
) -> bool:
    del tenant_id
    if (
        patent.created_by_membership_id is not None
        and patent.created_by_membership_id == actor_membership_id
    ):
        return True
    return (
        patent.lead_inventor_membership_id is not None
        and patent.lead_inventor_membership_id == actor_membership_id
    )


def _assert_unique_patent_key(
    *,
    tenant_id: uuid.UUID,
    jurisdiction: str,
    application_number: str,
    exclude_patent_id: uuid.UUID | None = None,
) -> None:
    qs = Patent.objects.for_tenant(tenant_id).filter(
        jurisdiction__iexact=jurisdiction,
        application_number__iexact=application_number,
    )
    if exclude_patent_id is not None:
        qs = qs.exclude(id=exclude_patent_id)
    if qs.exists():
        raise DuplicateResourceError(
            "A patent with this jurisdiction and application number already exists "
            "in this institution."
        )


def _validate_patent_dates(*, filing_date: date, grant_date: date | None) -> None:
    if not isinstance(filing_date, date):
        raise ValidationDomainError("filing_date must be a valid calendar date.")
    if grant_date is not None:
        if not isinstance(grant_date, date):
            raise ValidationDomainError("grant_date must be a valid calendar date.")
        if grant_date < filing_date:
            raise ValidationDomainError("Grant date cannot precede filing date.")


def _validate_patent_document_link(
    *,
    tenant_id: uuid.UUID,
    document_file_id: uuid.UUID | None,
    scope: ScopeResolver | None,
    actor_membership_id: uuid.UUID,
    exclude_patent_id: uuid.UUID | None = None,
    trusted_internal: bool = False,
) -> uuid.UUID | None:
    if document_file_id is None:
        return None
    record = validate_researchops_file_for_linking(
        tenant_id=tenant_id,
        file_record_id=coerce_uuid(document_file_id),
        lock_for_update=True,
        scope=scope,
        caller_membership_id=actor_membership_id,
        check_unlinked_ownership=True,
        exclude_patent_id=exclude_patent_id,
        ensure_unattached=True,
        allowed_resource_types=PATENT_DOCUMENT_RESOURCE_TYPES,
        allowed_extensions=PATENT_DOCUMENT_ALLOWED_EXTENSIONS,
        trusted_internal=trusted_internal,
    )
    return record.id


def _revalidate_patent_for_resubmit(
    tenant_id: uuid.UUID,
    patent: Patent,
    locked_projects: dict[uuid.UUID, ResearchProject],
    scope: ScopeResolver | None,
    trusted_internal: bool,
) -> None:
    """Re-verify location, linked project, natural key & attachment on resubmit."""
    validate_output_location_and_project(
        tenant_id=tenant_id,
        campus_id=patent.campus_id,
        department_id=patent.department_id,
        research_project_id=patent.research_project_id,
        locked_projects=locked_projects,
        scope=scope,
        action_label="Resubmitting this patent",
        trusted_internal=trusted_internal,
    )
    _assert_unique_patent_key(
        tenant_id=tenant_id,
        jurisdiction=patent.jurisdiction,
        application_number=patent.application_number,
        exclude_patent_id=patent.id,
    )
    _validate_patent_dates(filing_date=patent.filing_date, grant_date=patent.grant_date)
    if patent.lead_inventor_membership_id is not None:
        require_active_membership(
            tenant_id=tenant_id,
            membership_id=patent.lead_inventor_membership_id,
            field_label="Lead inventor membership",
        )
    if patent.document_file_id is not None:
        actor_ref = patent.created_by_membership_id or (
            scope.membership.id if scope is not None else uuid.UUID(int=0)
        )
        _validate_patent_document_link(
            tenant_id=tenant_id,
            document_file_id=patent.document_file_id,
            scope=scope,
            actor_membership_id=actor_ref,
            exclude_patent_id=patent.id,
            trusted_internal=trusted_internal,
        )


def create_patent(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID,
    department_id: uuid.UUID,
    title: str,
    application_number: str,
    filing_date: date,
    jurisdiction: str = "IN",
    patent_number: str = "",
    grant_date: date | None = None,
    status: str = PatentStatus.FILED,
    research_project_id: uuid.UUID | None = None,
    lead_inventor_membership_id: uuid.UUID | None = None,
    document_file_id: uuid.UUID | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> Patent:
    """Create a SUBMITTED patent record with creator provenance atomically."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PATENT_MANAGE_PERMISSIONS,
        detail="Recording patents requires researchops.patents.manage permission.",
        trusted_internal=trusted_internal,
    )
    if not trusted_internal:
        require_writable_subscription(tenant_id=validated_tenant)

    clean_campus_id = coerce_uuid(campus_id)
    clean_department_id = coerce_uuid(department_id)
    clean_project_id = (
        coerce_uuid(research_project_id) if research_project_id is not None else None
    )
    clean_lead_id = (
        coerce_uuid(lead_inventor_membership_id)
        if lead_inventor_membership_id is not None
        else None
    )
    clean_title = validate_clean_text(
        title, field_name="title", max_length=MAX_PATENT_TITLE_LENGTH
    )
    clean_app_num = validate_clean_text(
        application_number,
        field_name="application_number",
        max_length=MAX_PATENT_NUMBER_LENGTH,
    )
    clean_pat_num = validate_clean_text(
        patent_number,
        field_name="patent_number",
        max_length=MAX_PATENT_NUMBER_LENGTH,
        required=False,
    )
    clean_jurisdiction = validate_clean_text(
        jurisdiction,
        field_name="jurisdiction",
        max_length=MAX_PATENT_JURISDICTION_LENGTH,
    )
    clean_status = (status or "").strip()
    if clean_status not in PatentStatus.values:
        raise ValidationDomainError(f"Unsupported patent status '{status}'.")
    _validate_patent_dates(filing_date=filing_date, grant_date=grant_date)

    with transaction.atomic():
        actor = require_active_membership(
            tenant_id=validated_tenant,
            membership_id=actor_membership_id,
            field_label="Actor membership",
        )
        if clean_lead_id is not None:
            require_active_membership(
                tenant_id=validated_tenant,
                membership_id=clean_lead_id,
                field_label="Lead inventor membership",
            )
        locked_projects = lock_parent_projects_in_order(
            tenant_id=validated_tenant,
            project_ids=[clean_project_id],
            scope=scope,
            action_label="Linking patent to this research project",
            trusted_internal=trusted_internal,
        )
        validate_output_location_and_project(
            tenant_id=validated_tenant,
            campus_id=clean_campus_id,
            department_id=clean_department_id,
            research_project_id=clean_project_id,
            locked_projects=locked_projects,
            scope=scope,
            action_label="Recording patent in this institutional unit",
            trusted_internal=trusted_internal,
        )
        _assert_unique_patent_key(
            tenant_id=validated_tenant,
            jurisdiction=clean_jurisdiction,
            application_number=clean_app_num,
        )
        validated_doc_id = _validate_patent_document_link(
            tenant_id=validated_tenant,
            document_file_id=document_file_id,
            scope=scope,
            actor_membership_id=actor.id,
            trusted_internal=trusted_internal,
        )

        patent = Patent(
            tenant_id=validated_tenant,
            campus_id=clean_campus_id,
            department_id=clean_department_id,
            research_project_id=clean_project_id,
            title=clean_title,
            application_number=clean_app_num,
            patent_number=clean_pat_num,
            jurisdiction=clean_jurisdiction,
            filing_date=filing_date,
            grant_date=grant_date,
            status=clean_status,
            verification_status=VerificationStatus.SUBMITTED,
            lead_inventor_membership_id=clean_lead_id,
            verified_by_membership_id=None,
            verified_at=None,
            created_by_membership_id=actor.id,
            document_file_id=validated_doc_id,
        )
        patent.clean_fields()
        patent.clean()
        try:
            with transaction.atomic():
                patent.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "A patent with this jurisdiction and application number already "
                "exists in this institution."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=PATENT_AUDIT_ACTION_CREATED,
            resource_type="patent",
            resource_id=patent.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "campus_id": str(patent.campus_id),
                "department_id": str(patent.department_id),
                "research_project_id": (
                    str(patent.research_project_id)
                    if patent.research_project_id
                    else None
                ),
                "title": patent.title,
                "application_number": patent.application_number,
                "patent_number": patent.patent_number,
                "jurisdiction": patent.jurisdiction,
                "filing_date": patent.filing_date.isoformat(),
                "grant_date": (
                    patent.grant_date.isoformat() if patent.grant_date else None
                ),
                "status": patent.status,
                "verification_status": patent.verification_status,
                "lead_inventor_membership_id": (
                    str(patent.lead_inventor_membership_id)
                    if patent.lead_inventor_membership_id
                    else None
                ),
                "created_by_membership_id": str(actor.id),
                "document_file_id": (
                    str(patent.document_file_id) if patent.document_file_id else None
                ),
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return patent


def update_patent(
    *,
    tenant_id: uuid.UUID,
    patent_id: uuid.UUID,
    campus_id: uuid.UUID | Any = OUTPUT_UNSET,
    department_id: uuid.UUID | Any = OUTPUT_UNSET,
    research_project_id: uuid.UUID | None | Any = OUTPUT_UNSET,
    title: str | Any = OUTPUT_UNSET,
    application_number: str | Any = OUTPUT_UNSET,
    patent_number: str | Any = OUTPUT_UNSET,
    jurisdiction: str | Any = OUTPUT_UNSET,
    filing_date: date | Any = OUTPUT_UNSET,
    grant_date: date | None | Any = OUTPUT_UNSET,
    status: str | Any = OUTPUT_UNSET,
    lead_inventor_membership_id: uuid.UUID | None | Any = OUTPUT_UNSET,
    document_file_id: uuid.UUID | None | Any = OUTPUT_UNSET,
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> Patent:
    """Update patent metadata or run audited prosecution updates on VERIFIED rows."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PATENT_MANAGE_PERMISSIONS,
        detail="Updating patents requires researchops.patents.manage permission.",
        trusted_internal=trusted_internal,
    )
    if not trusted_internal:
        require_writable_subscription(tenant_id=validated_tenant)

    patent_uuid = coerce_uuid(patent_id)
    requested_project_id: uuid.UUID | None = (
        coerce_uuid(research_project_id)
        if research_project_id is not OUTPUT_UNSET and research_project_id is not None
        else None
    )

    with transaction.atomic():
        actor = require_active_membership(
            tenant_id=validated_tenant,
            membership_id=actor_membership_id,
            field_label="Actor membership",
        )
        hinted_project_id = _peek_patent_project_id(validated_tenant, patent_uuid)
        locked_projects = lock_parent_projects_in_order(
            tenant_id=validated_tenant,
            project_ids=[hinted_project_id, requested_project_id],
            scope=scope,
            action_label="Updating this patent",
            trusted_internal=trusted_internal,
        )
        patent = _fetch_locked_patent(
            validated_tenant, patent_uuid, scope, trusted_internal
        )
        if (
            patent.research_project_id is not None
            and patent.research_project_id not in locked_projects
        ):
            locked_projects[patent.research_project_id] = lock_parent_projects_in_order(
                tenant_id=validated_tenant,
                project_ids=[patent.research_project_id],
                scope=scope,
                action_label="Updating this patent",
                trusted_internal=trusted_internal,
            )[patent.research_project_id]

        assert_expected_updated_at(
            actual=patent.updated_at,
            expected=expected_updated_at,
            resource_label="Patent",
        )

        is_verified = patent.verification_status == VerificationStatus.VERIFIED
        locked_bibliographic_inputs = (
            campus_id is not OUTPUT_UNSET
            or department_id is not OUTPUT_UNSET
            or research_project_id is not OUTPUT_UNSET
            or title is not OUTPUT_UNSET
            or application_number is not OUTPUT_UNSET
            or jurisdiction is not OUTPUT_UNSET
            or filing_date is not OUTPUT_UNSET
            or lead_inventor_membership_id is not OUTPUT_UNSET
            or document_file_id is not OUTPUT_UNSET
        )
        if is_verified and locked_bibliographic_inputs:
            raise InvalidStateTransitionError(
                "Verified patent bibliographic, structural, and document fields are "
                "locked; only prosecution fields (status, patent_number, grant_date) "
                "may be updated."
            )

        changes: dict[str, Any] = {}
        new_campus_id = (
            coerce_uuid(campus_id)
            if campus_id is not OUTPUT_UNSET
            else patent.campus_id
        )
        new_department_id = (
            coerce_uuid(department_id)
            if department_id is not OUTPUT_UNSET
            else patent.department_id
        )
        if research_project_id is OUTPUT_UNSET:
            new_project_id = patent.research_project_id
        elif research_project_id is None:
            new_project_id = None
        else:
            new_project_id = coerce_uuid(research_project_id)

        if (
            new_campus_id != patent.campus_id
            or new_department_id != patent.department_id
            or (
                research_project_id is not OUTPUT_UNSET
                and new_project_id != patent.research_project_id
            )
        ):
            validate_output_location_and_project(
                tenant_id=validated_tenant,
                campus_id=new_campus_id,
                department_id=new_department_id,
                research_project_id=new_project_id,
                locked_projects=locked_projects,
                scope=scope,
                action_label="Updating patent institutional unit or project",
                trusted_internal=trusted_internal,
            )
            if new_campus_id != patent.campus_id:
                changes["campus_id"] = {
                    "before": str(patent.campus_id),
                    "after": str(new_campus_id),
                }
                patent.campus_id = new_campus_id
            if new_department_id != patent.department_id:
                changes["department_id"] = {
                    "before": str(patent.department_id),
                    "after": str(new_department_id),
                }
                patent.department_id = new_department_id
            if (
                research_project_id is not OUTPUT_UNSET
                and new_project_id != patent.research_project_id
            ):
                changes["research_project_id"] = {
                    "before": (
                        str(patent.research_project_id)
                        if patent.research_project_id
                        else None
                    ),
                    "after": str(new_project_id) if new_project_id else None,
                }
                patent.research_project_id = new_project_id

        if title is not OUTPUT_UNSET:
            clean_title = validate_clean_text(
                title, field_name="title", max_length=MAX_PATENT_TITLE_LENGTH
            )
            if clean_title != patent.title:
                changes["title"] = {"before": patent.title, "after": clean_title}
                patent.title = clean_title

        new_jur = patent.jurisdiction
        new_app_num = patent.application_number
        if jurisdiction is not OUTPUT_UNSET:
            new_jur = validate_clean_text(
                jurisdiction,
                field_name="jurisdiction",
                max_length=MAX_PATENT_JURISDICTION_LENGTH,
            )
        if application_number is not OUTPUT_UNSET:
            new_app_num = validate_clean_text(
                application_number,
                field_name="application_number",
                max_length=MAX_PATENT_NUMBER_LENGTH,
            )
        if new_jur != patent.jurisdiction or new_app_num != patent.application_number:
            _assert_unique_patent_key(
                tenant_id=validated_tenant,
                jurisdiction=new_jur,
                application_number=new_app_num,
                exclude_patent_id=patent.id,
            )
            if new_jur != patent.jurisdiction:
                changes["jurisdiction"] = {
                    "before": patent.jurisdiction,
                    "after": new_jur,
                }
                patent.jurisdiction = new_jur
            if new_app_num != patent.application_number:
                changes["application_number"] = {
                    "before": patent.application_number,
                    "after": new_app_num,
                }
                patent.application_number = new_app_num

        if patent_number is not OUTPUT_UNSET:
            clean_pat_num = validate_clean_text(
                patent_number,
                field_name="patent_number",
                max_length=MAX_PATENT_NUMBER_LENGTH,
                required=False,
            )
            if clean_pat_num != patent.patent_number:
                changes["patent_number"] = {
                    "before": patent.patent_number,
                    "after": clean_pat_num,
                }
                patent.patent_number = clean_pat_num

        new_filing = patent.filing_date
        new_grant = patent.grant_date
        if filing_date is not OUTPUT_UNSET:
            new_filing = filing_date
        if grant_date is not OUTPUT_UNSET:
            new_grant = grant_date
        if filing_date is not OUTPUT_UNSET or grant_date is not OUTPUT_UNSET:
            _validate_patent_dates(filing_date=new_filing, grant_date=new_grant)
            if new_filing != patent.filing_date:
                changes["filing_date"] = {
                    "before": patent.filing_date.isoformat(),
                    "after": new_filing.isoformat(),
                }
                patent.filing_date = new_filing
            if new_grant != patent.grant_date:
                changes["grant_date"] = {
                    "before": (
                        patent.grant_date.isoformat() if patent.grant_date else None
                    ),
                    "after": new_grant.isoformat() if new_grant else None,
                }
                patent.grant_date = new_grant

        if status is not OUTPUT_UNSET:
            clean_status = (status or "").strip()
            if clean_status not in PatentStatus.values:
                raise ValidationDomainError(f"Unsupported patent status '{status}'.")
            if clean_status != patent.status:
                changes["status"] = {"before": patent.status, "after": clean_status}
                patent.status = clean_status

        if lead_inventor_membership_id is not OUTPUT_UNSET:
            new_lead_id = (
                coerce_uuid(lead_inventor_membership_id)
                if lead_inventor_membership_id is not None
                else None
            )
            if new_lead_id is not None:
                require_active_membership(
                    tenant_id=validated_tenant,
                    membership_id=new_lead_id,
                    field_label="Lead inventor membership",
                )
            if new_lead_id != patent.lead_inventor_membership_id:
                changes["lead_inventor_membership_id"] = {
                    "before": (
                        str(patent.lead_inventor_membership_id)
                        if patent.lead_inventor_membership_id
                        else None
                    ),
                    "after": str(new_lead_id) if new_lead_id else None,
                }
                patent.lead_inventor_membership_id = new_lead_id

        if document_file_id is not OUTPUT_UNSET:
            new_doc_id = (
                coerce_uuid(document_file_id) if document_file_id is not None else None
            )
            if new_doc_id != patent.document_file_id:
                validated_doc_id = _validate_patent_document_link(
                    tenant_id=validated_tenant,
                    document_file_id=new_doc_id,
                    scope=scope,
                    actor_membership_id=actor.id,
                    exclude_patent_id=patent.id,
                    trusted_internal=trusted_internal,
                )
                changes["document_file_id"] = {
                    "before": (
                        str(patent.document_file_id)
                        if patent.document_file_id
                        else None
                    ),
                    "after": str(validated_doc_id) if validated_doc_id else None,
                }
                patent.document_file_id = validated_doc_id

        if not changes:
            raise ValidationDomainError("Provide at least one patent field to update.")

        patent.clean_fields()
        patent.clean()
        try:
            with transaction.atomic():
                patent.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "A patent with this jurisdiction and application number already "
                "exists in this institution."
            ) from exc

        audit_action = (
            PATENT_AUDIT_ACTION_PROSECUTION_UPDATED
            if is_verified
            else PATENT_AUDIT_ACTION_UPDATED
        )
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=audit_action,
            resource_type="patent",
            resource_id=patent.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return patent


def verify_patent(
    *,
    tenant_id: uuid.UUID,
    patent_id: uuid.UUID,
    decision: str,
    remarks: str = "",
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> Patent:
    """Verify or reject a SUBMITTED patent; blocks creator & lead inventor."""
    return cast(
        Patent,
        run_output_verification(
            tenant_id=tenant_id,
            record_id=patent_id,
            decision=decision,
            remarks=remarks,
            expected_updated_at=expected_updated_at,
            scope=scope,
            caller_permissions=caller_permissions,
            verify_permissions=PATENT_VERIFY_PERMISSIONS,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            resource_type="patent",
            action_verified=PATENT_AUDIT_ACTION_VERIFIED,
            action_rejected=PATENT_AUDIT_ACTION_REJECTED,
            peek_project_id_fn=_peek_patent_project_id,
            fetch_locked_fn=_fetch_locked_patent,
            is_self_verifier_fn=_is_patent_self_verifier,
            entity_label="patent",
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
            trusted_internal=trusted_internal,
        ),
    )


def resubmit_patent(
    *,
    tenant_id: uuid.UUID,
    patent_id: uuid.UUID,
    remarks: str = "",
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> Patent:
    """Transition a REJECTED patent back to SUBMITTED preserving rejection trail."""
    return cast(
        Patent,
        run_output_resubmission(
            tenant_id=tenant_id,
            record_id=patent_id,
            remarks=remarks,
            expected_updated_at=expected_updated_at,
            scope=scope,
            caller_permissions=caller_permissions,
            manage_permissions=PATENT_MANAGE_PERMISSIONS,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            resource_type="patent",
            action_resubmitted=PATENT_AUDIT_ACTION_RESUBMITTED,
            peek_project_id_fn=_peek_patent_project_id,
            fetch_locked_fn=_fetch_locked_patent,
            revalidate_fn=_revalidate_patent_for_resubmit,
            entity_label="patent",
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
            trusted_internal=trusted_internal,
        ),
    )


def get_patent(
    *,
    tenant_id: uuid.UUID,
    patent_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    trusted_internal: bool = False,
) -> Patent:
    """Retrieve a single scoped Patent after checking canonical read permissions."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PATENT_VIEW_PERMISSIONS,
        detail=(
            "Viewing patents requires researchops.projects.view, "
            "researchops.patents.manage, or researchops.patents.verify permission."
        ),
        trusted_internal=trusted_internal,
    )
    return get_patent_for_scope(
        tenant_id=validated_tenant,
        patent_id=coerce_uuid(patent_id),
        scope=scope,
        action_label="Viewing this patent",
        lock_for_update=False,
        trusted_internal=trusted_internal,
    )


def list_patents_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    research_project_id: uuid.UUID | None = None,
    status: str | None = None,
    verification_status: str | None = None,
    jurisdiction: str | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[Patent]:
    """Return scoped Patent queryset with validated filter parameters."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PATENT_VIEW_PERMISSIONS,
        detail=(
            "Listing patents requires researchops.projects.view, "
            "researchops.patents.manage, or researchops.patents.verify permission."
        ),
        trusted_internal=trusted_internal,
    )
    qs = filter_patents_by_scope(
        tenant_id=validated_tenant,
        queryset=Patent.objects.for_tenant(validated_tenant),
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if campus_id is not None:
        qs = qs.filter(campus_id=coerce_uuid(campus_id))
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    if research_project_id is not None:
        qs = qs.filter(research_project_id=coerce_uuid(research_project_id))
    if status is not None:
        clean_status = status.strip()
        if clean_status not in PatentStatus.values:
            raise ValidationDomainError(f"Invalid status filter '{status}'.")
        qs = qs.filter(status=clean_status)
    if verification_status is not None:
        clean_ver = verification_status.strip()
        if clean_ver not in VerificationStatus.values:
            raise ValidationDomainError(
                f"Invalid verification_status filter '{verification_status}'."
            )
        qs = qs.filter(verification_status=clean_ver)
    if jurisdiction is not None:
        clean_jur = jurisdiction.strip()
        if not clean_jur:
            raise ValidationDomainError("jurisdiction filter cannot be blank.")
        qs = qs.filter(jurisdiction__iexact=clean_jur)
    if search:
        clean_search = search.strip()
        if clean_search:
            qs = qs.filter(
                Q(title__icontains=clean_search)
                | Q(application_number__icontains=clean_search)
                | Q(patent_number__icontains=clean_search)
            )
    return qs.order_by("-filing_date", "-created_at", "id")


def enrich_patents(
    *, tenant_id: uuid.UUID, rows: Sequence[Patent]
) -> list[PatentDetail]:
    """Batch-enrich Patents with lead inventor, creator, and verifier names."""
    validated_tenant = require_matching_tenant(tenant_id)
    row_list = list(rows)
    if not row_list:
        return []

    member_ids: list[uuid.UUID | None] = []
    for row in row_list:
        member_ids.append(row.lead_inventor_membership_id)
        member_ids.append(row.verified_by_membership_id)
        member_ids.append(row.created_by_membership_id)
    members_by_id = load_members_by_id(
        tenant_id=validated_tenant, membership_ids=member_ids
    )

    def _member_name(mid: uuid.UUID | None) -> str:
        if mid is None:
            return ""
        member = members_by_id.get(mid)
        user = getattr(member, "user", None) if member is not None else None
        return str(getattr(user, "full_name", "") or "")

    return [
        PatentDetail(
            id=row.id,
            campus_id=row.campus_id,
            department_id=row.department_id,
            research_project_id=row.research_project_id,
            title=row.title,
            application_number=row.application_number,
            patent_number=row.patent_number,
            jurisdiction=row.jurisdiction,
            filing_date=row.filing_date,
            grant_date=row.grant_date,
            status=row.status,
            verification_status=row.verification_status,
            lead_inventor_membership_id=row.lead_inventor_membership_id,
            lead_inventor_name=_member_name(row.lead_inventor_membership_id),
            verified_by_membership_id=row.verified_by_membership_id,
            verified_by_name=_member_name(row.verified_by_membership_id),
            verified_at=row.verified_at,
            created_by_membership_id=row.created_by_membership_id,
            created_by_name=_member_name(row.created_by_membership_id),
            document_file_id=row.document_file_id,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
        for row in row_list
    ]


def list_patents(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    research_project_id: uuid.UUID | None = None,
    status: str | None = None,
    verification_status: str | None = None,
    jurisdiction: str | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> list[PatentDetail]:
    """List and enrich scoped Patents matching optional filter parameters."""
    rows = list(
        list_patents_queryset(
            tenant_id=tenant_id,
            scope=scope,
            caller_permissions=caller_permissions,
            campus_id=campus_id,
            department_id=department_id,
            research_project_id=research_project_id,
            status=status,
            verification_status=verification_status,
            jurisdiction=jurisdiction,
            search=search,
            trusted_internal=trusted_internal,
        )
    )
    return enrich_patents(tenant_id=tenant_id, rows=rows)
