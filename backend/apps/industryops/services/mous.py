"""Transactional IndustryOps MoU lifecycle, renewal, & expiry sweep services."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Final, cast
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.db.models.functions import Lower, Trim
from django.utils import timezone

from apps.accounts.models import UserStatus
from apps.audit.services import AuditService
from apps.core.exceptions import ValidationDomainError
from apps.core.tenancy import active_tenant_id, coerce_uuid, tenant_context
from apps.industryops.enums import CompanyStatus, MouRenewalStatus, MouStatus
from apps.industryops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.industryops.models import Company, MouAgreement, MouStatusHistory
from apps.industryops.services.access import (
    MOU_WRITE_PERMISSIONS,
    assert_expected_updated_at,
    assert_has_any_permission,
    get_mou_for_scope,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
    resolve_and_validate_mou_hierarchy,
    resolve_industryops_members_with_any_permission,
    run_model_clean,
)
from apps.industryops.services.documents import validate_signed_mou_pdf_for_linking
from apps.organizations.models import (
    Membership,
    MembershipStatus,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.outbox.models import OutboxEvent
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import MembershipRole, Role
from config.db_routers import platform_admin_db_context

logger = logging.getLogger("labops.industryops.mous")

MAX_MOU_REFERENCE_LENGTH: Final[int] = 80
MAX_MOU_TITLE_LENGTH: Final[int] = 220
MAX_MOU_EXPIRY_LOOKAHEAD_DAYS: Final[int] = 60
DEFAULT_MOU_EXPIRY_SWEEP_BATCH_SIZE: Final[int] = 200
DEFAULT_TENANT_TIMEZONE: Final[str] = "Asia/Kolkata"

MOU_EXPIRY_WINDOWS_DAYS: Final[tuple[int, ...]] = (60, 30, 7)
MOU_EXPIRY_THRESHOLD_EXPIRED: Final[str] = "expired"
MOU_RENEWABLE_STATUSES: Final[frozenset[str]] = frozenset(
    {MouStatus.ACTIVE, MouStatus.EXPIRING_SOON, MouStatus.EXPIRED}
)
MOU_TERMINAL_STATUSES: Final[frozenset[str]] = frozenset(
    {MouStatus.RENEWED, MouStatus.TERMINATED}
)
MOU_EXPIRY_ELIGIBLE_ROLES_TENANT: Final[tuple[str, ...]] = (
    "industry_relations_officer",
    "institution_admin",
)
MOU_EXPIRY_ELIGIBLE_ROLES_CAMPUS: Final[tuple[str, ...]] = (
    "industry_relations_officer",
    "institution_admin",
    "campus_admin",
)

__all__ = [
    "DEFAULT_MOU_EXPIRY_SWEEP_BATCH_SIZE",
    "MAX_MOU_EXPIRY_LOOKAHEAD_DAYS",
    "MAX_MOU_REFERENCE_LENGTH",
    "MAX_MOU_TITLE_LENGTH",
    "MOU_EXPIRY_THRESHOLD_EXPIRED",
    "MOU_EXPIRY_WINDOWS_DAYS",
    "MOU_RENEWABLE_STATUSES",
    "MOU_TERMINAL_STATUSES",
    "MouRenewalResult",
    "create_mou",
    "mou_expiry_idempotency_key",
    "renew_mou",
    "resolve_mou_expiry_recipients",
    "resolve_tenant_local_today",
    "run_daily_mou_expiry_sweep",
    "update_mou",
]


@dataclass(frozen=True, slots=True)
class MouRenewalResult:
    """Atomic successor renewal return object pairing predecessor and successor."""

    predecessor: MouAgreement
    successor: MouAgreement


def _normalize_reference_number(reference_number: str) -> str:
    if not isinstance(reference_number, str) or not reference_number.strip():
        raise ValidationDomainError(
            "MoU reference number cannot be blank.",
            field_errors={
                "reference_number": [
                    {
                        "code": "REQUIRED",
                        "message": "MoU reference number cannot be blank.",
                    }
                ]
            },
        )
    cleaned = reference_number.strip()
    if len(cleaned) > MAX_MOU_REFERENCE_LENGTH:
        raise ValidationDomainError(
            f"MoU reference number cannot exceed {MAX_MOU_REFERENCE_LENGTH} chars.",
            field_errors={
                "reference_number": [
                    {
                        "code": "MAX_LENGTH",
                        "message": (
                            f"MoU reference number must not exceed "
                            f"{MAX_MOU_REFERENCE_LENGTH} characters."
                        ),
                    }
                ]
            },
        )
    return cleaned


def _normalize_title(title: str) -> str:
    if not isinstance(title, str) or not title.strip():
        raise ValidationDomainError(
            "MoU title cannot be blank.",
            field_errors={
                "title": [{"code": "REQUIRED", "message": "MoU title cannot be blank."}]
            },
        )
    cleaned = title.strip()
    if len(cleaned) > MAX_MOU_TITLE_LENGTH:
        raise ValidationDomainError(
            f"MoU title must not exceed {MAX_MOU_TITLE_LENGTH} characters.",
            field_errors={
                "title": [
                    {
                        "code": "MAX_LENGTH",
                        "message": (
                            f"MoU title must not exceed "
                            f"{MAX_MOU_TITLE_LENGTH} characters."
                        ),
                    }
                ]
            },
        )
    return cleaned


def _validate_dates(*, start_date: date, end_date: date | None) -> None:
    if not isinstance(start_date, date):
        raise ValidationDomainError(
            "Valid MoU start_date is required.",
            field_errors={
                "start_date": [
                    {"code": "REQUIRED", "message": "Valid start_date is required."}
                ]
            },
        )
    if end_date is not None and end_date < start_date:
        raise ValidationDomainError(
            "MoU end_date cannot be earlier than start_date.",
            field_errors={
                "end_date": [
                    {
                        "code": "DATE_ORDER",
                        "message": "end_date cannot be earlier than start_date.",
                    }
                ]
            },
        )


def _assert_unique_reference_number(
    *,
    tenant_id: uuid.UUID,
    cleaned_ref: str,
    exclude_mou_id: uuid.UUID | None = None,
) -> None:
    qs = (
        MouAgreement.objects.for_tenant(tenant_id)
        .annotate(normalized_ref=Lower(Trim("reference_number")))
        .filter(normalized_ref=cleaned_ref.lower())
    )
    if exclude_mou_id is not None:
        qs = qs.exclude(id=coerce_uuid(exclude_mou_id))
    if qs.exists():
        raise DuplicateResourceError(
            f"An MoU with reference '{cleaned_ref}' already exists in this institution."
        )


def _assert_company_eligible_for_mou(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    lock_for_update: bool = False,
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
                        "message": "Partner company was not found in this institution.",
                    }
                ]
            },
        )
    if company.status == CompanyStatus.INACTIVE:
        raise ValidationDomainError(
            "MoUs cannot be created or renewed for an INACTIVE partner company.",
            field_errors={
                "company_id": [
                    {
                        "code": "INACTIVE_COMPANY",
                        "message": (
                            "Partner company is INACTIVE; activate or select an "
                            "eligible partner before continuing."
                        ),
                    }
                ]
            },
        )
    return cast(Company, company)


def resolve_tenant_local_today(
    *,
    tenant_id: uuid.UUID,
    now: datetime | None = None,
    as_of_date: date | None = None,
    tenant_timezone: str | None = None,
) -> date:
    """Compute the institution's local calendar date from `tenants.timezone`."""
    if as_of_date is not None:
        return as_of_date

    tz_raw = (tenant_timezone or "").strip()
    if not tz_raw:
        tz_raw = str(
            Tenant.objects.filter(id=coerce_uuid(tenant_id))
            .values_list("timezone", flat=True)
            .first()
            or DEFAULT_TENANT_TIMEZONE
        ).strip()
    if not tz_raw:
        tz_raw = DEFAULT_TENANT_TIMEZONE

    tz = ZoneInfo(tz_raw)
    ref_dt = now if now is not None else timezone.now()
    if timezone.is_naive(ref_dt):
        ref_dt = timezone.make_aware(ref_dt, timezone=ZoneInfo("UTC"))
    return ref_dt.astimezone(tz).date()


def mou_expiry_idempotency_key(
    *,
    mou_id: uuid.UUID,
    end_date: date,
    threshold: str,
) -> str:
    """Build key `mou_exp:{mou_id}:{end_date.isoformat()}:{threshold}`."""
    return f"mou_exp:{coerce_uuid(mou_id)}:{end_date.isoformat()}:{threshold}"


def create_mou(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    reference_number: str,
    title: str,
    start_date: date,
    end_date: date | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    scope_summary: str = "",
    renewal_status: str = MouRenewalStatus.NOT_STARTED,
    status: str = MouStatus.DRAFT,
    signed_document_id: uuid.UUID | None = None,
    remarks: str = "",
    scope: ScopeResolver | None,
    caller_permissions: Any,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> MouAgreement:
    """Register a new MoU agreement strictly in DRAFT status under D-02 & D-07."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        MOU_WRITE_PERMISSIONS,
        detail=("Creating MoU agreements requires industryops.mous.manage permission."),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    if status != MouStatus.DRAFT:
        raise ValidationDomainError(
            "New MoU agreements must start in DRAFT status.",
            field_errors={
                "status": [
                    {
                        "code": "MUST_START_DRAFT",
                        "message": "New MoU agreements must start in DRAFT status.",
                    }
                ]
            },
        )
    if renewal_status not in MouRenewalStatus.values:
        raise ValidationDomainError(
            f"Unsupported renewal_status '{renewal_status}'.",
            field_errors={
                "renewal_status": [
                    {
                        "code": "INVALID_CHOICE",
                        "message": f"Invalid renewal_status '{renewal_status}'.",
                    }
                ]
            },
        )
    if renewal_status == MouRenewalStatus.RENEWED:
        raise ValidationDomainError(
            "A newly created DRAFT MoU cannot start with renewal_status RENEWED.",
            field_errors={
                "renewal_status": [
                    {
                        "code": "INVALID",
                        "message": "New MoU cannot begin in RENEWED status.",
                    }
                ]
            },
        )

    cleaned_ref = _normalize_reference_number(reference_number)
    cleaned_title = _normalize_title(title)
    cleaned_summary = scope_summary.strip() if isinstance(scope_summary, str) else ""
    _validate_dates(start_date=start_date, end_date=end_date)

    with transaction.atomic():
        resolved_campus_id, resolved_dept_id = resolve_and_validate_mou_hierarchy(
            tenant_id=validated_tenant,
            campus_id=campus_id,
            department_id=department_id,
            scope=scope,
            trusted_internal=trusted_internal,
            auto_default_from_scope=True,
        )
        company = _assert_company_eligible_for_mou(
            tenant_id=validated_tenant,
            company_id=company_id,
            lock_for_update=True,
        )
        _assert_unique_reference_number(
            tenant_id=validated_tenant,
            cleaned_ref=cleaned_ref,
        )

        validated_doc_id: uuid.UUID | None = None
        if signed_document_id is not None:
            record = validate_signed_mou_pdf_for_linking(
                tenant_id=validated_tenant,
                file_record_id=coerce_uuid(signed_document_id),
                lock_for_update=True,
                scope=scope,
                caller_membership_id=actor.id,
                trusted_internal=trusted_internal,
            )
            validated_doc_id = record.id

        mou = MouAgreement(
            tenant_id=validated_tenant,
            company_id=company.id,
            campus_id=resolved_campus_id,
            department_id=resolved_dept_id,
            reference_number=cleaned_ref,
            title=cleaned_title,
            scope_summary=cleaned_summary,
            start_date=start_date,
            end_date=end_date,
            renewal_status=renewal_status,
            status=MouStatus.DRAFT,
            signed_document_id=validated_doc_id,
            predecessor_mou_id=None,
            created_by_membership_id=actor.id,
        )
        run_model_clean(mou)
        try:
            mou.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                f"An MoU with reference '{cleaned_ref}' already exists here."
            ) from exc

        MouStatusHistory.objects.create(
            tenant_id=validated_tenant,
            mou_id=mou.id,
            from_status=None,
            to_status=MouStatus.DRAFT,
            changed_by_membership_id=actor.id,
            remarks=(remarks or "MoU agreement created in DRAFT status.").strip(),
        )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.mou.created",
            resource_type="mou",
            resource_id=mou.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "company_id": str(mou.company_id),
                "campus_id": str(mou.campus_id) if mou.campus_id else None,
                "department_id": str(mou.department_id) if mou.department_id else None,
                "reference_number": mou.reference_number,
                "title": mou.title,
                "start_date": mou.start_date.isoformat(),
                "end_date": mou.end_date.isoformat() if mou.end_date else None,
                "status": mou.status,
                "has_signed_document": mou.signed_document_id is not None,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return mou


def update_mou(
    *,
    tenant_id: uuid.UUID,
    mou_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: Any,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    reference_number: str | None = None,
    title: str | None = None,
    scope_summary: str | None = None,
    campus_id: uuid.UUID | None = None,
    campus_provided: bool = False,
    department_id: uuid.UUID | None = None,
    department_provided: bool = False,
    start_date: date | None = None,
    end_date: date | None = None,
    end_date_provided: bool = False,
    renewal_status: str | None = None,
    status: str | None = None,
    signed_document_id: uuid.UUID | None = None,
    signed_document_provided: bool = False,
    remarks: str = "",
    expected_updated_at: datetime | None = None,
    now: datetime | None = None,
    as_of_date: date | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> MouAgreement:
    """Update MoU metadata or perform allowed manual lifecycle transitions."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        MOU_WRITE_PERMISSIONS,
        detail=("Updating MoU agreements requires industryops.mous.manage permission."),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    if status is not None and status not in MouStatus.values:
        raise ValidationDomainError(
            f"Unsupported MoU status '{status}'.",
            field_errors={
                "status": [
                    {"code": "INVALID_CHOICE", "message": f"Invalid status '{status}'."}
                ]
            },
        )
    if renewal_status is not None and renewal_status not in MouRenewalStatus.values:
        raise ValidationDomainError(
            f"Unsupported renewal_status '{renewal_status}'.",
            field_errors={
                "renewal_status": [
                    {
                        "code": "INVALID_CHOICE",
                        "message": f"Invalid renewal_status '{renewal_status}'.",
                    }
                ]
            },
        )

    with transaction.atomic():
        mou = get_mou_for_scope(
            tenant_id=validated_tenant,
            mou_id=mou_id,
            scope=scope,
            action_label="Updating this MoU agreement",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        assert_expected_updated_at(
            actual=mou.updated_at,
            expected=expected_updated_at,
            resource_label="MoU agreement",
        )

        old_status = mou.status
        if old_status in MOU_TERMINAL_STATUSES:
            raise InvalidStateTransitionError(
                f"MoU agreements in terminal status '{old_status}' cannot be modified."
            )
        if old_status == MouStatus.EXPIRED:
            raise InvalidStateTransitionError(
                "EXPIRED MoU agreements can only transition to RENEWED via "
                "successor renewal."
            )

        target_status = status if status is not None else old_status
        status_changed = target_status != old_status
        if status_changed:
            allowed_manual = {
                (MouStatus.DRAFT, MouStatus.ACTIVE),
                (MouStatus.DRAFT, MouStatus.TERMINATED),
                (MouStatus.ACTIVE, MouStatus.TERMINATED),
                (MouStatus.EXPIRING_SOON, MouStatus.TERMINATED),
                (MouStatus.EXPIRING_SOON, MouStatus.ACTIVE),
            }
            if (old_status, target_status) not in allowed_manual:
                raise InvalidStateTransitionError(
                    f"MoU transition '{old_status} -> {target_status}' is disallowed."
                )

        if (
            renewal_status is not None
            and renewal_status == MouRenewalStatus.RENEWED
            and target_status != MouStatus.RENEWED
        ):
            raise InvalidStateTransitionError(
                "renewal_status='RENEWED' is reserved for successor MoU renewals."
            )

        changes: dict[str, Any] = {}
        ref_changed = False

        if reference_number is not None:
            cleaned_ref = _normalize_reference_number(reference_number)
            if cleaned_ref != mou.reference_number:
                if cleaned_ref.lower() != mou.reference_number.lower():
                    _assert_unique_reference_number(
                        tenant_id=validated_tenant,
                        cleaned_ref=cleaned_ref,
                        exclude_mou_id=mou.id,
                    )
                changes["reference_number"] = {
                    "from": mou.reference_number,
                    "to": cleaned_ref,
                }
                mou.reference_number = cleaned_ref
                ref_changed = True

        if title is not None:
            cleaned_title = _normalize_title(title)
            if cleaned_title != mou.title:
                changes["title"] = {"from": mou.title, "to": cleaned_title}
                mou.title = cleaned_title

        if scope_summary is not None:
            cleaned_summary = scope_summary.strip()
            if cleaned_summary != mou.scope_summary:
                changes["scope_summary"] = {
                    "from": mou.scope_summary,
                    "to": cleaned_summary,
                }
                mou.scope_summary = cleaned_summary

        if campus_provided or department_provided:
            next_campus = campus_id if campus_provided else mou.campus_id
            next_dept = department_id if department_provided else mou.department_id
            resolved_cid, resolved_did = resolve_and_validate_mou_hierarchy(
                tenant_id=validated_tenant,
                campus_id=next_campus,
                department_id=next_dept,
                scope=scope,
                trusted_internal=trusted_internal,
                auto_default_from_scope=False,
            )
            if resolved_cid != mou.campus_id:
                changes["campus_id"] = {
                    "from": str(mou.campus_id) if mou.campus_id else None,
                    "to": str(resolved_cid) if resolved_cid else None,
                }
                mou.campus_id = resolved_cid
            if resolved_did != mou.department_id:
                changes["department_id"] = {
                    "from": str(mou.department_id) if mou.department_id else None,
                    "to": str(resolved_did) if resolved_did else None,
                }
                mou.department_id = resolved_did

        next_start = start_date if start_date is not None else mou.start_date
        next_end = end_date if end_date_provided else mou.end_date
        _validate_dates(start_date=next_start, end_date=next_end)
        if next_start != mou.start_date:
            changes["start_date"] = {
                "from": mou.start_date.isoformat(),
                "to": next_start.isoformat(),
            }
            mou.start_date = next_start
        if next_end != mou.end_date:
            changes["end_date"] = {
                "from": mou.end_date.isoformat() if mou.end_date else None,
                "to": next_end.isoformat() if next_end else None,
            }
            mou.end_date = next_end

        if renewal_status is not None and renewal_status != mou.renewal_status:
            changes["renewal_status"] = {
                "from": mou.renewal_status,
                "to": renewal_status,
            }
            mou.renewal_status = renewal_status

        if signed_document_provided:
            if signed_document_id is None:
                if target_status in {MouStatus.ACTIVE, MouStatus.EXPIRING_SOON}:
                    raise ValidationDomainError(
                        "An active MoU agreement cannot detach its signed PDF.",
                        field_errors={
                            "signed_document_id": [
                                {
                                    "code": "REQUIRED",
                                    "message": "Signed PDF required for active MoU.",
                                }
                            ]
                        },
                    )
                if mou.signed_document_id is not None:
                    changes["signed_document_id"] = {
                        "from": str(mou.signed_document_id),
                        "to": None,
                    }
                    mou.signed_document_id = None
            else:
                target_doc_uuid = coerce_uuid(signed_document_id)
                record = validate_signed_mou_pdf_for_linking(
                    tenant_id=validated_tenant,
                    file_record_id=target_doc_uuid,
                    lock_for_update=True,
                    scope=scope,
                    caller_membership_id=actor.id,
                    exclude_mou_id=mou.id,
                    trusted_internal=trusted_internal,
                )
                if record.id != mou.signed_document_id:
                    changes["signed_document_id"] = {
                        "from": (
                            str(mou.signed_document_id)
                            if mou.signed_document_id
                            else None
                        ),
                        "to": str(record.id),
                    }
                    mou.signed_document_id = record.id

        if status_changed:
            if old_status == MouStatus.DRAFT and target_status == MouStatus.ACTIVE:
                if mou.signed_document_id is None:
                    raise InvalidStateTransitionError(
                        "Activating a DRAFT MoU requires an attached signed PDF."
                    )
                validate_signed_mou_pdf_for_linking(
                    tenant_id=validated_tenant,
                    file_record_id=mou.signed_document_id,
                    lock_for_update=True,
                    scope=scope,
                    caller_membership_id=actor.id,
                    exclude_mou_id=mou.id,
                    trusted_internal=trusted_internal,
                )
            elif (
                old_status == MouStatus.EXPIRING_SOON
                and target_status == MouStatus.ACTIVE
            ):
                tenant_today = resolve_tenant_local_today(
                    tenant_id=validated_tenant,
                    now=now,
                    as_of_date=as_of_date,
                )
                if mou.end_date is None or mou.end_date <= tenant_today + timedelta(
                    days=60
                ):
                    raise InvalidStateTransitionError(
                        "Transitioning EXPIRING_SOON back to ACTIVE requires an "
                        "extended end_date strictly more than 60 calendar days beyond "
                        f"tenant local date {tenant_today.isoformat()}."
                    )
            changes["status"] = {"from": old_status, "to": target_status}
            mou.status = target_status

        if not changes:
            return mou

        run_model_clean(mou)
        try:
            mou.save()
        except IntegrityError as exc:
            if ref_changed:
                raise DuplicateResourceError(
                    f"An MoU with reference '{mou.reference_number}' already exists "
                    "in this institution."
                ) from exc
            raise

        if status_changed:
            MouStatusHistory.objects.create(
                tenant_id=validated_tenant,
                mou_id=mou.id,
                from_status=old_status,
                to_status=target_status,
                changed_by_membership_id=actor.id,
                remarks=(
                    remarks or f"MoU transitioned from {old_status} to {target_status}."
                ).strip(),
            )

        non_status_changes = {k: v for k, v in changes.items() if k != "status"}
        if non_status_changes:
            AuditService.log_tenant_event(
                tenant_id=validated_tenant,
                action="industryops.mou.updated",
                resource_type="mou",
                resource_id=mou.id,
                actor_user_id=actor_user_id,
                actor_membership_id=actor.id,
                changes=non_status_changes,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )

        if status_changed:
            if old_status == MouStatus.DRAFT and target_status == MouStatus.ACTIVE:
                status_action = "industryops.mou.activated"
            elif target_status == MouStatus.TERMINATED:
                status_action = "industryops.mou.terminated"
            else:
                status_action = "industryops.mou.updated"
            AuditService.log_tenant_event(
                tenant_id=validated_tenant,
                action=status_action,
                resource_type="mou",
                resource_id=mou.id,
                actor_user_id=actor_user_id,
                actor_membership_id=actor.id,
                changes={"status": changes["status"], "remarks": remarks.strip()},
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )
        return mou


def renew_mou(
    *,
    tenant_id: uuid.UUID,
    predecessor_mou_id: uuid.UUID,
    reference_number: str,
    start_date: date,
    end_date: date | None = None,
    title: str | None = None,
    scope_summary: str | None = None,
    campus_id: uuid.UUID | None = None,
    campus_provided: bool = False,
    department_id: uuid.UUID | None = None,
    department_provided: bool = False,
    signed_document_id: uuid.UUID | None = None,
    remarks: str = "",
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: Any,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> MouRenewalResult:
    """Atomically transition predecessor to RENEWED & create DRAFT successor MoU."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        MOU_WRITE_PERMISSIONS,
        detail="Renewing MoU agreements requires industryops.mous.manage permission.",
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    cleaned_ref = _normalize_reference_number(reference_number)
    _validate_dates(start_date=start_date, end_date=end_date)

    with transaction.atomic():
        predecessor = get_mou_for_scope(
            tenant_id=validated_tenant,
            mou_id=predecessor_mou_id,
            scope=scope,
            action_label="Renewing this MoU agreement",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        assert_expected_updated_at(
            actual=predecessor.updated_at,
            expected=expected_updated_at,
            resource_label="Predecessor MoU agreement",
        )

        if predecessor.status not in MOU_RENEWABLE_STATUSES:
            raise InvalidStateTransitionError(
                f"Only ACTIVE, EXPIRING_SOON, or EXPIRED MoUs can be renewed "
                f"(current status: '{predecessor.status}')."
            )

        if (
            MouAgreement.objects.for_tenant(validated_tenant)
            .filter(predecessor_mou_id=predecessor.id)
            .exists()
        ):
            raise DuplicateResourceError(
                "A successor MoU agreement already exists for this predecessor MoU."
            )

        _assert_company_eligible_for_mou(
            tenant_id=validated_tenant,
            company_id=predecessor.company_id,
            lock_for_update=True,
        )
        _assert_unique_reference_number(
            tenant_id=validated_tenant,
            cleaned_ref=cleaned_ref,
        )

        resolved_title = (
            _normalize_title(title) if title is not None else predecessor.title
        )
        resolved_summary = (
            scope_summary.strip()
            if scope_summary is not None
            else predecessor.scope_summary
        )

        next_campus = campus_id if campus_provided else predecessor.campus_id
        next_dept = department_id if department_provided else predecessor.department_id
        resolved_campus_id, resolved_dept_id = resolve_and_validate_mou_hierarchy(
            tenant_id=validated_tenant,
            campus_id=next_campus,
            department_id=next_dept,
            scope=scope,
            trusted_internal=trusted_internal,
            auto_default_from_scope=False,
        )

        validated_doc_id: uuid.UUID | None = None
        if signed_document_id is not None:
            record = validate_signed_mou_pdf_for_linking(
                tenant_id=validated_tenant,
                file_record_id=coerce_uuid(signed_document_id),
                lock_for_update=True,
                scope=scope,
                caller_membership_id=actor.id,
                trusted_internal=trusted_internal,
            )
            validated_doc_id = record.id

        old_pred_status = predecessor.status
        predecessor.status = MouStatus.RENEWED
        predecessor.renewal_status = MouRenewalStatus.RENEWED
        run_model_clean(predecessor)
        predecessor.save()

        MouStatusHistory.objects.create(
            tenant_id=validated_tenant,
            mou_id=predecessor.id,
            from_status=old_pred_status,
            to_status=MouStatus.RENEWED,
            changed_by_membership_id=actor.id,
            remarks=(remarks or f"Renewed into successor MoU '{cleaned_ref}'.").strip(),
        )

        successor = MouAgreement(
            tenant_id=validated_tenant,
            company_id=predecessor.company_id,
            campus_id=resolved_campus_id,
            department_id=resolved_dept_id,
            predecessor_mou_id=predecessor.id,
            reference_number=cleaned_ref,
            title=resolved_title,
            scope_summary=resolved_summary,
            start_date=start_date,
            end_date=end_date,
            renewal_status=MouRenewalStatus.NOT_STARTED,
            status=MouStatus.DRAFT,
            signed_document_id=validated_doc_id,
            created_by_membership_id=actor.id,
        )
        run_model_clean(successor)
        try:
            successor.save()
        except IntegrityError as exc:
            err_msg = str(exc).lower()
            if "uq_mou_predecessor" in err_msg:
                raise DuplicateResourceError(
                    "This MoU agreement was renewed concurrently by another request."
                ) from exc
            raise DuplicateResourceError(
                f"A successor MoU with reference '{cleaned_ref}' already exists or "
                "predecessor already has a successor."
            ) from exc

        MouStatusHistory.objects.create(
            tenant_id=validated_tenant,
            mou_id=successor.id,
            from_status=None,
            to_status=MouStatus.DRAFT,
            changed_by_membership_id=actor.id,
            remarks=(
                f"Created in DRAFT status as successor renewal of "
                f"MoU '{predecessor.reference_number}'."
            ),
        )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.mou.renewed",
            resource_type="mou",
            resource_id=predecessor.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "status": {"from": old_pred_status, "to": MouStatus.RENEWED},
                "renewal_status": MouRenewalStatus.RENEWED,
                "successor_mou_id": str(successor.id),
                "successor_reference_number": successor.reference_number,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.mou.created",
            resource_type="mou",
            resource_id=successor.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "company_id": str(successor.company_id),
                "predecessor_mou_id": str(predecessor.id),
                "reference_number": successor.reference_number,
                "start_date": successor.start_date.isoformat(),
                "end_date": (
                    successor.end_date.isoformat() if successor.end_date else None
                ),
                "status": successor.status,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return MouRenewalResult(predecessor=predecessor, successor=successor)


def resolve_mou_expiry_recipients(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID | None,
    department_id: uuid.UUID | None = None,
) -> list[uuid.UUID]:
    """Return sorted active membership IDs eligible for `industryops.mou.expiring`.

    M6-PO-07F policy:
    - Always considers active `industry_relations_officer` & `institution_admin`.
    - Considers active `campus_admin` ONLY when `campus_id IS NOT NULL` AND caller
      `ScopeResolver` includes `campus_id` (`(NULL, NULL)` MoUs exclude `campus_admin`).
    - Verifies active `User`, active `Membership`, effective `industryops.mous.manage`
      (`(Union(Active Roles) U GRANT) - DENY`), and matching D-07 scope (excluding
      `OWNED_ONLY`, inactive, out-of-scope, or `DENY`-override recipients).
    """
    validated_tenant = require_matching_tenant(tenant_id)
    eligible_slugs = (
        MOU_EXPIRY_ELIGIBLE_ROLES_CAMPUS
        if campus_id is not None
        else MOU_EXPIRY_ELIGIBLE_ROLES_TENANT
    )
    roles = list(
        Role.objects.filter(
            tenant_id=validated_tenant,
            slug__in=eligible_slugs,
            is_active=True,
            is_portal_role=False,
        ).only("id", "slug")
    )
    if not roles:
        return []
    role_slug_by_id = {role.id: str(role.slug) for role in roles}
    role_ids = list(role_slug_by_id.keys())

    member_role_slugs: dict[uuid.UUID, set[str]] = {}
    for mid, rid in MembershipRole.objects.filter(
        tenant_id=validated_tenant,
        role_id__in=role_ids,
    ).values_list("membership_id", "role_id"):
        member_role_slugs.setdefault(mid, set()).add(role_slug_by_id[rid])

    candidate_member_ids = set(member_role_slugs.keys())
    if not candidate_member_ids:
        return []

    active_members = list(
        Membership.objects.filter(
            tenant_id=validated_tenant,
            id__in=candidate_member_ids,
            status=MembershipStatus.ACTIVE,
            user__status=UserStatus.ACTIVE,
        )
        .exclude(scope_level=ScopeLevel.OWNED_ONLY)
        .only(
            "id",
            "tenant_id",
            "scope_level",
            "primary_campus_id",
            "primary_department_id",
            "scoped_campus_ids",
            "scoped_department_ids",
        )
    )
    if not active_members:
        return []

    members_by_id = {member.id: member for member in active_members}
    rbac_matched = resolve_industryops_members_with_any_permission(
        tenant_id=validated_tenant,
        membership_ids=set(members_by_id.keys()),
        permission_codes=MOU_WRITE_PERMISSIONS,
    )
    if not rbac_matched:
        return []

    eligible_ids: list[uuid.UUID] = []
    for mid in rbac_matched:
        member = members_by_id[mid]
        scope = ScopeResolver(member)
        if scope.scope_level == ScopeLevel.TENANT:
            # Exclude misconfigured campus_admin with TENANT scope on NULL MoUs.
            if campus_id is None and member_role_slugs.get(mid) == {"campus_admin"}:
                continue
            eligible_ids.append(mid)
        elif scope.scope_level == ScopeLevel.CAMPUS:
            if campus_id is not None and str(campus_id) in scope.campus_ids:
                eligible_ids.append(mid)
        elif (
            scope.scope_level == ScopeLevel.DEPARTMENT
            and department_id is not None
            and str(department_id) in scope.department_ids
            and (
                not scope.campus_ids
                or (campus_id is not None and str(campus_id) in scope.campus_ids)
            )
        ):
            eligible_ids.append(mid)

    return sorted(eligible_ids, key=str)


def _threshold_for_days_left(*, days_left: int) -> str | None:
    if days_left < 0:
        return MOU_EXPIRY_THRESHOLD_EXPIRED
    if days_left > MAX_MOU_EXPIRY_LOOKAHEAD_DAYS:
        return None
    matching = [w for w in MOU_EXPIRY_WINDOWS_DAYS if days_left <= w]
    return f"{min(matching)}d" if matching else None


def _sweep_tenant_mou_expiry(
    *,
    tenant_id: uuid.UUID,
    tenant_local_today: date,
    batch_size: int = DEFAULT_MOU_EXPIRY_SWEEP_BATCH_SIZE,
) -> tuple[int, int, int, int, int]:
    """Process due MoU lifecycle transitions and expiry alerts for one tenant."""
    cutoff_60 = tenant_local_today + timedelta(days=MAX_MOU_EXPIRY_LOOKAHEAD_DAYS)
    expiring_soon_transitioned = 0
    expired_transitioned = 0
    alerts_emitted = 0
    dedup_skipped = 0
    empty_recipients_deferred = 0

    company_name_cache: dict[uuid.UUID, str] = {}
    recipient_cache: dict[
        tuple[uuid.UUID | None, uuid.UUID | None], list[uuid.UUID]
    ] = {}

    candidate_ids: list[uuid.UUID] = []
    seen_ids: set[uuid.UUID] = set()

    active_ids = list(
        MouAgreement.objects.for_tenant(tenant_id)
        .filter(
            status__in=[MouStatus.ACTIVE, MouStatus.EXPIRING_SOON],
            end_date__isnull=False,
            end_date__lte=cutoff_60,
        )
        .order_by("end_date", "id")
        .values_list("id", flat=True)
    )
    for mid in active_ids:
        seen_ids.add(mid)
        candidate_ids.append(mid)

    # Recovery sweep for EXPIRED MoUs whose transition committed with 0 recipients.
    already_expired = list(
        MouAgreement.objects.for_tenant(tenant_id)
        .filter(
            status=MouStatus.EXPIRED,
            end_date__isnull=False,
            end_date__lt=tenant_local_today,
        )
        .order_by("end_date", "id")
        .values_list("id", "end_date")
    )
    for mid, end_dt in already_expired:
        if mid in seen_ids or end_dt is None:
            continue
        exp_key = mou_expiry_idempotency_key(
            mou_id=mid,
            end_date=end_dt,
            threshold=MOU_EXPIRY_THRESHOLD_EXPIRED,
        )
        if not (
            OutboxEvent.objects.for_tenant(tenant_id)
            .filter(event_type="industryops.mou.expiring", idempotency_key=exp_key)
            .exists()
        ):
            seen_ids.add(mid)
            candidate_ids.append(mid)

    for offset in range(0, len(candidate_ids), batch_size):
        chunk_ids = candidate_ids[offset : offset + batch_size]
        locked_mous = list(
            MouAgreement.objects.for_tenant(tenant_id)
            .select_for_update()
            .filter(id__in=chunk_ids)
            .order_by("end_date", "id")
        )
        missing_comp_ids = {
            m.company_id for m in locked_mous if m.company_id not in company_name_cache
        }
        if missing_comp_ids:
            for cid, cname in (
                Company.objects.for_tenant(tenant_id)
                .filter(id__in=missing_comp_ids)
                .values_list("id", "name")
            ):
                company_name_cache[cid] = str(cname)

        for locked_mou in locked_mous:
            if locked_mou.end_date is None:
                continue
            days_left = (locked_mou.end_date - tenant_local_today).days
            threshold = _threshold_for_days_left(days_left=days_left)
            if threshold is None:
                continue

            if days_left < 0:
                if locked_mou.status in {MouStatus.ACTIVE, MouStatus.EXPIRING_SOON}:
                    old_status = locked_mou.status
                    locked_mou.status = MouStatus.EXPIRED
                    run_model_clean(locked_mou)
                    locked_mou.save(update_fields=["status", "updated_at"])
                    MouStatusHistory.objects.create(
                        tenant_id=tenant_id,
                        mou_id=locked_mou.id,
                        from_status=old_status,
                        to_status=MouStatus.EXPIRED,
                        changed_by_membership_id=None,
                        remarks=(
                            "Automatically transitioned to EXPIRED by daily Beat "
                            f"sweep (end_date={locked_mou.end_date.isoformat()}, "
                            f"tenant_local_today={tenant_local_today.isoformat()})."
                        ),
                    )
                    AuditService.log_tenant_event(
                        tenant_id=tenant_id,
                        action="industryops.mou.expired",
                        resource_type="mou",
                        resource_id=locked_mou.id,
                        actor_user_id=None,
                        actor_membership_id=None,
                        changes={
                            "status": {"from": old_status, "to": MouStatus.EXPIRED},
                            "end_date": locked_mou.end_date.isoformat(),
                            "tenant_local_today": tenant_local_today.isoformat(),
                        },
                    )
                    expired_transitioned += 1
                elif locked_mou.status != MouStatus.EXPIRED:
                    continue
            else:
                if locked_mou.status == MouStatus.ACTIVE:
                    locked_mou.status = MouStatus.EXPIRING_SOON
                    run_model_clean(locked_mou)
                    locked_mou.save(update_fields=["status", "updated_at"])
                    MouStatusHistory.objects.create(
                        tenant_id=tenant_id,
                        mou_id=locked_mou.id,
                        from_status=MouStatus.ACTIVE,
                        to_status=MouStatus.EXPIRING_SOON,
                        changed_by_membership_id=None,
                        remarks=(
                            "Automatically marked EXPIRING_SOON by daily Beat "
                            f"sweep ({days_left} day(s) remaining until "
                            f"{locked_mou.end_date.isoformat()})."
                        ),
                    )
                    AuditService.log_tenant_event(
                        tenant_id=tenant_id,
                        action="industryops.mou.updated",
                        resource_type="mou",
                        resource_id=locked_mou.id,
                        actor_user_id=None,
                        actor_membership_id=None,
                        changes={
                            "status": {
                                "from": MouStatus.ACTIVE,
                                "to": MouStatus.EXPIRING_SOON,
                            },
                            "days_left": days_left,
                        },
                    )
                    expiring_soon_transitioned += 1
                elif locked_mou.status != MouStatus.EXPIRING_SOON:
                    continue

            idem_key = mou_expiry_idempotency_key(
                mou_id=locked_mou.id,
                end_date=locked_mou.end_date,
                threshold=threshold,
            )
            if (
                OutboxEvent.objects.for_tenant(tenant_id)
                .filter(
                    event_type="industryops.mou.expiring",
                    idempotency_key=idem_key,
                )
                .exists()
            ):
                dedup_skipped += 1
                continue

            scope_key = (locked_mou.campus_id, locked_mou.department_id)
            if scope_key not in recipient_cache:
                recipient_cache[scope_key] = resolve_mou_expiry_recipients(
                    tenant_id=tenant_id,
                    campus_id=locked_mou.campus_id,
                    department_id=locked_mou.department_id,
                )
            recipients = recipient_cache[scope_key]
            if not recipients:
                empty_recipients_deferred += 1
                continue

            OutboxService.publish(
                event_type="industryops.mou.expiring",
                aggregate_type="mou_agreement",
                aggregate_id=locked_mou.id,
                tenant_id=tenant_id,
                data={
                    "mou_id": str(locked_mou.id),
                    "reference_number": locked_mou.reference_number,
                    "title": locked_mou.title,
                    "company_id": str(locked_mou.company_id),
                    "company_name": company_name_cache.get(locked_mou.company_id, ""),
                    "campus_id": (
                        str(locked_mou.campus_id) if locked_mou.campus_id else None
                    ),
                    "department_id": (
                        str(locked_mou.department_id)
                        if locked_mou.department_id
                        else None
                    ),
                    "end_date": locked_mou.end_date.isoformat(),
                    "days_left": days_left,
                    "threshold": threshold,
                    "status": locked_mou.status,
                    "action_url": f"/industryops/mous/{locked_mou.id}",
                    "recipient_membership_ids": [str(mid) for mid in recipients],
                },
                idempotency_key=idem_key,
            )
            alerts_emitted += 1

    return (
        expiring_soon_transitioned,
        expired_transitioned,
        alerts_emitted,
        dedup_skipped,
        empty_recipients_deferred,
    )


def run_daily_mou_expiry_sweep(
    *,
    now: datetime | None = None,
    as_of_date: date | None = None,
    batch_size: int = DEFAULT_MOU_EXPIRY_SWEEP_BATCH_SIZE,
) -> dict[str, int]:
    """Run daily per-tenant timezone MoU expiry transitions & alerts cleanly."""
    if (
        isinstance(batch_size, bool)
        or not isinstance(batch_size, int)
        or batch_size <= 0
    ):
        raise ValidationDomainError("batch_size must be a positive integer.")

    bound_tenant = active_tenant_id()
    if bound_tenant is not None:
        tenant_today = resolve_tenant_local_today(
            tenant_id=bound_tenant,
            now=now,
            as_of_date=as_of_date,
        )
        with transaction.atomic():
            es, ex, al, sk, er = _sweep_tenant_mou_expiry(
                tenant_id=bound_tenant,
                tenant_local_today=tenant_today,
                batch_size=batch_size,
            )
        return {
            "tenants_scanned": 1,
            "tenants_failed": 0,
            "expiring_soon_transitioned": es,
            "expired_transitioned": ex,
            "alerts_emitted": al,
            "deduplicated_skipped": sk,
            "empty_recipient_deferred": er,
        }

    tenants_scanned = 0
    tenants_failed = 0
    es_total = 0
    ex_total = 0
    al_total = 0
    sk_total = 0
    er_total = 0
    last_tenant_id: uuid.UUID | None = None

    while True:
        with platform_admin_db_context():
            tenant_qs = Tenant.objects.filter(
                status__in=[TenantStatus.ACTIVE, TenantStatus.PILOT]
            )
            if last_tenant_id is not None:
                tenant_qs = tenant_qs.filter(id__gt=last_tenant_id)
            tenant_rows = list(
                tenant_qs.order_by("id").values_list("id", "timezone")[:batch_size]
            )
        if not tenant_rows:
            break
        last_tenant_id = tenant_rows[-1][0]

        for tid, tz_name in tenant_rows:
            try:
                tenant_today = resolve_tenant_local_today(
                    tenant_id=tid,
                    now=now,
                    as_of_date=as_of_date,
                    tenant_timezone=str(tz_name or ""),
                )
                with tenant_context(tid), transaction.atomic():
                    es, ex, al, sk, er = _sweep_tenant_mou_expiry(
                        tenant_id=tid,
                        tenant_local_today=tenant_today,
                        batch_size=batch_size,
                    )
                tenants_scanned += 1
                es_total += es
                ex_total += ex
                al_total += al
                sk_total += sk
                er_total += er
            except Exception:
                tenants_failed += 1
                logger.exception(
                    "MoU expiry sweep failed for tenant_id=%s; isolating failure.",
                    tid,
                )

    return {
        "tenants_scanned": tenants_scanned,
        "tenants_failed": tenants_failed,
        "expiring_soon_transitioned": es_total,
        "expired_transitioned": ex_total,
        "alerts_emitted": al_total,
        "deduplicated_skipped": sk_total,
        "empty_recipient_deferred": er_total,
    }
