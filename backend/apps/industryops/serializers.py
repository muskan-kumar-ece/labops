"""DRF serializers for IndustryOps M6.2 Company Portfolio APIs."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from django.utils import timezone as django_timezone
from django.utils.dateparse import parse_datetime
from rest_framework import serializers

from apps.industryops.enums import (
    CollaborationOutcomeType,
    CompanyStatus,
    ExpertSessionStatus,
    IndustryVisitStatus,
    InteractionType,
    InternshipApplicationStatus,
    InternshipOpportunityStatus,
    InternshipSourceChannel,
    MouRenewalStatus,
    MouStatus,
    SponsoredProjectStatus,
    StudentInternshipStatus,
)
from apps.industryops.services import (
    ALLOWED_COMPANY_CREATE_STATUSES,
    MAX_AMENDMENT_REASON_LENGTH,
    MAX_BIGINT_PAISE,
    MAX_CITY_LENGTH,
    MAX_COMPANY_NAME_LENGTH,
    MAX_CONTACT_DEPARTMENT_LENGTH,
    MAX_CONTACT_DESIGNATION_LENGTH,
    MAX_CONTACT_EMAIL_LENGTH,
    MAX_CONTACT_FULL_NAME_LENGTH,
    MAX_CONTACT_PHONE_LENGTH,
    MAX_INDUSTRY_DOCUMENT_TITLE_LENGTH,
    MAX_INTERACTION_SUBJECT_LENGTH,
    MAX_INTERNSHIP_ROLE_TITLE_LENGTH,
    MAX_MOU_REFERENCE_LENGTH,
    MAX_MOU_TITLE_LENGTH,
    MAX_OPPORTUNITY_TITLE_LENGTH,
    MAX_OUTCOME_TITLE_LENGTH,
    MAX_SECTOR_LENGTH,
    MAX_SESSION_TOPIC_LENGTH,
    MAX_SPEAKER_DESIGNATION_LENGTH,
    MAX_SPEAKER_NAME_LENGTH,
    MAX_SPONSORED_PROJECT_TITLE_LENGTH,
    MAX_VISIT_PURPOSE_LENGTH,
    MAX_WEBSITE_LENGTH,
    PROHIBITED_GOV024_INPUT_FIELDS,
)
from apps.organizations.models import ScopeLevel
from apps.researchops.enums import (
    IncubationStage,
    PatentStatus,
    PublicationType,
    ResearchProjectStatus,
    ResearchProjectType,
    StudentProfileStatus,
    VerificationStatus,
)
from apps.researchops.services import (
    INNOVATION_TRL_MAX,
    INNOVATION_TRL_MIN,
    MAX_INNOVATION_TARGET_SECTOR_LENGTH,
    SPONSORSHIP_INLINE_PROJECT_ALLOWED_STATUSES,
)


def _strip_text(value: str, *, field_label: str, allow_blank: bool = True) -> str:
    cleaned = value.strip()
    if not allow_blank and not cleaned:
        raise serializers.ValidationError(f"{field_label} cannot be blank.")
    return cleaned


class CompanyQuotaSerializer(serializers.Serializer[Any]):
    """Safe read-only summary of institutional max_companies capacity."""

    entitlement_key = serializers.CharField(read_only=True)
    current_usage = serializers.IntegerField(read_only=True)
    limit_value = serializers.IntegerField(allow_null=True, read_only=True)
    is_unlimited = serializers.BooleanField(read_only=True)
    remaining = serializers.IntegerField(allow_null=True, read_only=True)
    is_configured = serializers.BooleanField(read_only=True)
    is_write_restricted = serializers.BooleanField(read_only=True)


class IndustryOpsMemberCandidateSerializer(serializers.Serializer[Any]):
    """Minimal scoped institutional staff summary for partner owner selection."""

    id = serializers.UUIDField(read_only=True)
    full_name = serializers.CharField(read_only=True)
    employee_code = serializers.CharField(read_only=True)
    primary_campus_id = serializers.UUIDField(allow_null=True, read_only=True)
    primary_department_id = serializers.UUIDField(allow_null=True, read_only=True)


class CompanySerializer(serializers.Serializer[Any]):
    """Enriched read representation of a partner Company."""

    id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    name = serializers.CharField(read_only=True)
    industry_sector = serializers.CharField(read_only=True)
    website = serializers.CharField(read_only=True)
    city = serializers.CharField(read_only=True)
    address = serializers.CharField(read_only=True)
    status = serializers.ChoiceField(choices=CompanyStatus.choices, read_only=True)
    owner_membership_id = serializers.UUIDField(allow_null=True, read_only=True)
    owner_name = serializers.CharField(allow_null=True, read_only=True)
    owner_employee_code = serializers.CharField(allow_null=True, read_only=True)
    primary_contact_id = serializers.UUIDField(allow_null=True, read_only=True)
    primary_contact_name = serializers.CharField(allow_null=True, read_only=True)
    primary_contact_designation = serializers.CharField(allow_null=True, read_only=True)
    contacts_count = serializers.IntegerField(read_only=True)
    active_contacts_count = serializers.IntegerField(read_only=True)
    interactions_count = serializers.IntegerField(read_only=True)
    documents_count = serializers.IntegerField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class CompanyCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Payload to register a new PROSPECT or ACTIVE partner company."""

    name = serializers.CharField(max_length=MAX_COMPANY_NAME_LENGTH)
    industry_sector = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=MAX_SECTOR_LENGTH
    )
    website = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=MAX_WEBSITE_LENGTH
    )
    city = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=MAX_CITY_LENGTH
    )
    address = serializers.CharField(required=False, allow_blank=True, default="")
    status = serializers.ChoiceField(
        choices=CompanyStatus.choices, default=CompanyStatus.ACTIVE
    )
    owner_membership_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )

    def validate_name(self, value: str) -> str:
        return _strip_text(value, field_label="Company name", allow_blank=False)

    def validate_status(self, value: str) -> str:
        if value not in ALLOWED_COMPANY_CREATE_STATUSES:
            raise serializers.ValidationError(
                "New partner companies must be created with status PROSPECT or ACTIVE."
            )
        return value


class CompanyUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Partial update payload for company metadata, owner, or lifecycle status."""

    name = serializers.CharField(required=False, max_length=MAX_COMPANY_NAME_LENGTH)
    industry_sector = serializers.CharField(
        required=False, allow_blank=True, max_length=MAX_SECTOR_LENGTH
    )
    website = serializers.CharField(
        required=False, allow_blank=True, max_length=MAX_WEBSITE_LENGTH
    )
    city = serializers.CharField(
        required=False, allow_blank=True, max_length=MAX_CITY_LENGTH
    )
    address = serializers.CharField(required=False, allow_blank=True)
    status = serializers.ChoiceField(required=False, choices=CompanyStatus.choices)
    owner_membership_id = serializers.UUIDField(required=False, allow_null=True)
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_name(self, value: str) -> str:
        return _strip_text(value, field_label="Company name", allow_blank=False)


class CompanyContactSerializer(serializers.Serializer[Any]):
    """Read representation of a non-login B2B CompanyContact."""

    id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    company_id = serializers.UUIDField(read_only=True)
    full_name = serializers.CharField(read_only=True)
    designation = serializers.CharField(read_only=True)
    department = serializers.CharField(read_only=True)
    email = serializers.CharField(read_only=True)
    phone = serializers.CharField(read_only=True)
    is_primary = serializers.BooleanField(read_only=True)
    is_active = serializers.BooleanField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class CompanyContactCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create a B2B CompanyContact without user login credentials."""

    full_name = serializers.CharField(max_length=MAX_CONTACT_FULL_NAME_LENGTH)
    designation = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=MAX_CONTACT_DESIGNATION_LENGTH,
    )
    department = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=MAX_CONTACT_DEPARTMENT_LENGTH,
    )
    email = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=MAX_CONTACT_EMAIL_LENGTH,
    )
    phone = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=MAX_CONTACT_PHONE_LENGTH,
    )
    is_primary = serializers.BooleanField(required=False, default=False)
    is_active = serializers.BooleanField(required=False, default=True)

    def validate_full_name(self, value: str) -> str:
        return _strip_text(value, field_label="Full name", allow_blank=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if not attrs.get("is_active", True) and attrs.get("is_primary", False):
            raise serializers.ValidationError(
                {"is_primary": "Inactive company contacts cannot be marked primary."}
            )
        return attrs


class CompanyContactUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Partial update / soft deactivation payload for CompanyContact."""

    full_name = serializers.CharField(
        required=False, max_length=MAX_CONTACT_FULL_NAME_LENGTH
    )
    designation = serializers.CharField(
        required=False, allow_blank=True, max_length=MAX_CONTACT_DESIGNATION_LENGTH
    )
    department = serializers.CharField(
        required=False, allow_blank=True, max_length=MAX_CONTACT_DEPARTMENT_LENGTH
    )
    email = serializers.CharField(
        required=False, allow_blank=True, max_length=MAX_CONTACT_EMAIL_LENGTH
    )
    phone = serializers.CharField(
        required=False, allow_blank=True, max_length=MAX_CONTACT_PHONE_LENGTH
    )
    is_primary = serializers.BooleanField(required=False)
    is_active = serializers.BooleanField(required=False)
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_full_name(self, value: str) -> str:
        return _strip_text(value, field_label="Full name", allow_blank=False)


class CompanyInteractionSerializer(serializers.Serializer[Any]):
    """Read representation of a chronological CompanyInteraction log entry."""

    id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    company_id = serializers.UUIDField(read_only=True)
    contact_id = serializers.UUIDField(allow_null=True, read_only=True)
    contact_name = serializers.CharField(allow_null=True, read_only=True)
    contact_designation = serializers.CharField(allow_null=True, read_only=True)
    interaction_type = serializers.ChoiceField(
        choices=InteractionType.choices, read_only=True
    )
    subject = serializers.CharField(read_only=True)
    notes = serializers.CharField(read_only=True)
    occurred_at = serializers.DateTimeField(read_only=True)
    logged_by_membership_id = serializers.UUIDField(read_only=True)
    logged_by_name = serializers.CharField(allow_null=True, read_only=True)
    logged_by_employee_code = serializers.CharField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class CompanyInteractionCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create-only payload to record a partner interaction."""

    contact_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    interaction_type = serializers.ChoiceField(choices=InteractionType.choices)
    subject = serializers.CharField(max_length=MAX_INTERACTION_SUBJECT_LENGTH)
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    occurred_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_subject(self, value: str) -> str:
        return _strip_text(value, field_label="Subject", allow_blank=False)


class CompanyDocumentSerializer(serializers.Serializer[Any]):
    """Enriched read representation of a non-SOW partner IndustryDocument attachment."""

    id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    company_id = serializers.UUIDField(allow_null=True, read_only=True)
    mou_id = serializers.UUIDField(allow_null=True, read_only=True)
    file_record_id = serializers.UUIDField(read_only=True)
    title = serializers.CharField(read_only=True)
    original_filename = serializers.CharField(read_only=True)
    mime_type = serializers.CharField(read_only=True)
    size_bytes = serializers.IntegerField(read_only=True)
    upload_status = serializers.CharField(read_only=True)
    scan_status = serializers.CharField(read_only=True)
    uploaded_by_membership_id = serializers.UUIDField(allow_null=True, read_only=True)
    uploaded_by_name = serializers.CharField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class CompanyDocumentUploadUrlRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Presign upload request for a partner company document."""

    original_filename = serializers.CharField(max_length=255)
    mime_type = serializers.CharField(max_length=120)
    size_bytes = serializers.IntegerField(min_value=1)


class CompanyDocumentUploadUrlResponseSerializer(serializers.Serializer[Any]):
    """Presign S3 upload instructions returned for client PUT upload."""

    file_record_id = serializers.UUIDField(read_only=True)
    upload_url = serializers.CharField(read_only=True)
    headers = serializers.DictField(child=serializers.CharField(), read_only=True)
    expires_in = serializers.IntegerField(read_only=True)
    s3_key = serializers.CharField(read_only=True)


class CompanyDocumentAttachSerializer(serializers.Serializer[dict[str, Any]]):
    """Attach a confirmed AVAILABLE FileRecord to a partner company or MoU."""

    file_record_id = serializers.UUIDField()
    mou_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    title = serializers.CharField(max_length=MAX_INDUSTRY_DOCUMENT_TITLE_LENGTH)

    def validate_title(self, value: str) -> str:
        return _strip_text(value, field_label="Document title", allow_blank=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(self.initial_data)
        if "sponsored_project_id" in self.initial_data:
            raise serializers.ValidationError(
                {
                    "sponsored_project_id": (
                        "Sponsored project SOW documents cannot be attached via "
                        "company document endpoints; use /api/v1/industryops/"
                        "sponsored-projects/{sponsored_project_id}/sow/confirm/."
                    )
                }
            )
        return attrs


class CompanyDocumentDownloadUrlResponseSerializer(serializers.Serializer[Any]):
    """Short-lived signed attachment download URL payload."""

    file_record_id = serializers.UUIDField(read_only=True)
    download_url = serializers.CharField(read_only=True)
    expires_in = serializers.IntegerField(read_only=True)
    original_filename = serializers.CharField(read_only=True)
    mime_type = serializers.CharField(read_only=True)


class MouAgreementSerializer(serializers.Serializer[Any]):
    """Enriched read representation of a scoped MoU agreement & renewal lineage."""

    id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    company_id = serializers.UUIDField(read_only=True)
    company_name = serializers.CharField(allow_null=True, read_only=True)
    company_status = serializers.CharField(allow_null=True, read_only=True)
    campus_id = serializers.UUIDField(allow_null=True, read_only=True)
    campus_name = serializers.CharField(allow_null=True, read_only=True)
    department_id = serializers.UUIDField(allow_null=True, read_only=True)
    department_name = serializers.CharField(allow_null=True, read_only=True)
    predecessor_mou_id = serializers.UUIDField(allow_null=True, read_only=True)
    predecessor_reference_number = serializers.CharField(
        allow_null=True, read_only=True
    )
    successor_mou_id = serializers.UUIDField(allow_null=True, read_only=True)
    successor_reference_number = serializers.CharField(allow_null=True, read_only=True)
    successor_status = serializers.CharField(allow_null=True, read_only=True)
    reference_number = serializers.CharField(read_only=True)
    title = serializers.CharField(read_only=True)
    scope_summary = serializers.CharField(read_only=True)
    start_date = serializers.DateField(read_only=True)
    end_date = serializers.DateField(allow_null=True, read_only=True)
    days_remaining = serializers.IntegerField(allow_null=True, read_only=True)
    renewal_status = serializers.ChoiceField(
        choices=MouRenewalStatus.choices, read_only=True
    )
    status = serializers.ChoiceField(choices=MouStatus.choices, read_only=True)
    signed_document_id = serializers.UUIDField(allow_null=True, read_only=True)
    signed_document_filename = serializers.CharField(allow_null=True, read_only=True)
    signed_document_upload_status = serializers.CharField(
        allow_null=True, read_only=True
    )
    created_by_membership_id = serializers.UUIDField(read_only=True)
    created_by_name = serializers.CharField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class MouCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create-only payload creating a new MoU agreement strictly in DRAFT."""

    company_id = serializers.UUIDField()
    campus_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    department_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    reference_number = serializers.CharField(max_length=MAX_MOU_REFERENCE_LENGTH)
    title = serializers.CharField(max_length=MAX_MOU_TITLE_LENGTH)
    scope_summary = serializers.CharField(required=False, allow_blank=True, default="")
    start_date = serializers.DateField()
    end_date = serializers.DateField(required=False, allow_null=True, default=None)
    renewal_status = serializers.ChoiceField(
        required=False,
        choices=MouRenewalStatus.choices,
        default=MouRenewalStatus.NOT_STARTED,
    )
    status = serializers.ChoiceField(
        required=False, choices=MouStatus.choices, default=MouStatus.DRAFT
    )
    signed_document_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    remarks = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_reference_number(self, value: str) -> str:
        return _strip_text(value, field_label="Reference number", allow_blank=False)

    def validate_title(self, value: str) -> str:
        return _strip_text(value, field_label="MoU title", allow_blank=False)

    def validate_status(self, value: str) -> str:
        if value != MouStatus.DRAFT:
            raise serializers.ValidationError(
                "New MoU agreements must start in DRAFT status."
            )
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        end_dt = attrs.get("end_date")
        start_dt = attrs.get("start_date")
        if end_dt is not None and start_dt is not None and end_dt < start_dt:
            raise serializers.ValidationError(
                {"end_date": "end_date cannot be earlier than start_date."}
            )
        return attrs


class MouUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Partial update / authorized lifecycle transition payload for an MoU."""

    reference_number = serializers.CharField(
        required=False, max_length=MAX_MOU_REFERENCE_LENGTH
    )
    title = serializers.CharField(required=False, max_length=MAX_MOU_TITLE_LENGTH)
    scope_summary = serializers.CharField(required=False, allow_blank=True)
    campus_id = serializers.UUIDField(required=False, allow_null=True)
    department_id = serializers.UUIDField(required=False, allow_null=True)
    start_date = serializers.DateField(required=False)
    end_date = serializers.DateField(required=False, allow_null=True)
    renewal_status = serializers.ChoiceField(
        required=False, choices=MouRenewalStatus.choices
    )
    status = serializers.ChoiceField(required=False, choices=MouStatus.choices)
    signed_document_id = serializers.UUIDField(required=False, allow_null=True)
    remarks = serializers.CharField(required=False, allow_blank=True, default="")
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_reference_number(self, value: str) -> str:
        return _strip_text(value, field_label="Reference number", allow_blank=False)

    def validate_title(self, value: str) -> str:
        return _strip_text(value, field_label="MoU title", allow_blank=False)


class MouRenewSerializer(serializers.Serializer[dict[str, Any]]):
    """Atomic successor renewal payload transitioning predecessor to RENEWED."""

    reference_number = serializers.CharField(max_length=MAX_MOU_REFERENCE_LENGTH)
    title = serializers.CharField(
        required=False, allow_blank=False, max_length=MAX_MOU_TITLE_LENGTH
    )
    scope_summary = serializers.CharField(required=False, allow_blank=True)
    campus_id = serializers.UUIDField(required=False, allow_null=True)
    department_id = serializers.UUIDField(required=False, allow_null=True)
    start_date = serializers.DateField()
    end_date = serializers.DateField(required=False, allow_null=True, default=None)
    signed_document_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    remarks = serializers.CharField(required=False, allow_blank=True, default="")
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_reference_number(self, value: str) -> str:
        return _strip_text(value, field_label="Reference number", allow_blank=False)

    def validate_title(self, value: str) -> str:
        return _strip_text(value, field_label="MoU title", allow_blank=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        end_dt = attrs.get("end_date")
        start_dt = attrs.get("start_date")
        if end_dt is not None and start_dt is not None and end_dt < start_dt:
            raise serializers.ValidationError(
                {"end_date": "end_date cannot be earlier than start_date."}
            )
        return attrs


class MouRenewResponseSerializer(serializers.Serializer[Any]):
    """Response pairing the RENEWED predecessor and new DRAFT successor MoU."""

    predecessor = MouAgreementSerializer(read_only=True)
    successor = MouAgreementSerializer(read_only=True)


class MouStatusHistorySerializer(serializers.Serializer[Any]):
    """Append-only MoU lifecycle transition entry."""

    id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    mou_id = serializers.UUIDField(read_only=True)
    from_status = serializers.ChoiceField(
        choices=MouStatus.choices, allow_null=True, read_only=True
    )
    to_status = serializers.ChoiceField(choices=MouStatus.choices, read_only=True)
    changed_by_membership_id = serializers.UUIDField(allow_null=True, read_only=True)
    changed_by_name = serializers.CharField(allow_null=True, read_only=True)
    changed_by_employee_code = serializers.CharField(allow_null=True, read_only=True)
    remarks = serializers.CharField(read_only=True)
    changed_at = serializers.DateTimeField(read_only=True)


class MouSignedDocumentUploadUrlRequestSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Presign PDF-only upload request for a signed MoU agreement."""

    original_filename = serializers.CharField(max_length=255)
    mime_type = serializers.CharField(max_length=120)
    size_bytes = serializers.IntegerField(min_value=1)


class MouSignedDocumentDownloadUrlResponseSerializer(serializers.Serializer[Any]):
    """Short-lived signed PDF download URL payload (restricted to mous.manage)."""

    file_record_id = serializers.UUIDField(read_only=True)
    download_url = serializers.CharField(read_only=True)
    expires_in = serializers.IntegerField(read_only=True)
    expires_in_seconds = serializers.IntegerField(read_only=True)
    original_filename = serializers.CharField(read_only=True)
    mime_type = serializers.CharField(read_only=True)


# ---------------------------------------------------------------------------
# M6.4: Student Selector, Opportunities, Applications & Placements
# ---------------------------------------------------------------------------


def _collect_prohibited_m64_fields(raw_data: Any, *, found: dict[str, str]) -> None:
    if isinstance(raw_data, Mapping):
        for k, v in raw_data.items():
            if str(k).strip().lower() in PROHIBITED_GOV024_INPUT_FIELDS:
                found[str(k)] = (
                    "Prohibited student contact/age/eligibility field under GOV-024 "
                    "and M6-PO-08-A."
                )
            elif isinstance(v, (Mapping, list, tuple)):
                _collect_prohibited_m64_fields(v, found=found)
    elif isinstance(raw_data, (list, tuple)):
        for item in raw_data:
            if isinstance(item, (Mapping, list, tuple)):
                _collect_prohibited_m64_fields(item, found=found)


def _reject_prohibited_m64_fields(raw_data: Any) -> None:
    found: dict[str, str] = {}
    _collect_prohibited_m64_fields(raw_data, found=found)
    if found:
        raise serializers.ValidationError(found)


def _reject_non_int_raw(raw_val: Any, field_label: str) -> None:
    if raw_val is None:
        return
    if isinstance(raw_val, bool) or not isinstance(raw_val, int):
        raise serializers.ValidationError(
            {field_label: f"{field_label} must be an integer."}
        )


class IndustryOpsStudentSelectorSerializer(serializers.Serializer[Any]):
    """Strictly 9-field non-login student academic selector (M6-PO-06, D-03)."""

    id = serializers.UUIDField(read_only=True)
    roll_number = serializers.CharField(read_only=True)
    full_name = serializers.CharField(read_only=True)
    campus_id = serializers.UUIDField(read_only=True)
    department_id = serializers.UUIDField(read_only=True)
    program = serializers.CharField(read_only=True)
    current_semester = serializers.IntegerField(allow_null=True, read_only=True)
    graduation_year = serializers.IntegerField(allow_null=True, read_only=True)
    status = serializers.ChoiceField(
        choices=StudentProfileStatus.choices, read_only=True
    )


class InternshipOpportunitySerializer(serializers.Serializer[Any]):
    """Enriched read representation of an InternshipOpportunity (zero student PII)."""

    id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    company_id = serializers.UUIDField(read_only=True)
    company_name = serializers.CharField(allow_null=True, read_only=True)
    company_status = serializers.ChoiceField(
        choices=CompanyStatus.choices, allow_null=True, read_only=True
    )
    mou_id = serializers.UUIDField(allow_null=True, read_only=True)
    mou_reference_number = serializers.CharField(allow_null=True, read_only=True)
    department_id = serializers.UUIDField(allow_null=True, read_only=True)
    department_name = serializers.CharField(allow_null=True, read_only=True)
    campus_id = serializers.UUIDField(allow_null=True, read_only=True)
    title = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)
    openings_count = serializers.IntegerField(read_only=True)
    selected_count = serializers.IntegerField(read_only=True)
    remaining_openings = serializers.IntegerField(read_only=True)
    stipend_paise = serializers.IntegerField(allow_null=True, read_only=True)
    application_deadline = serializers.DateField(allow_null=True, read_only=True)
    source_channel = serializers.ChoiceField(
        choices=InternshipSourceChannel.choices, read_only=True
    )
    status = serializers.ChoiceField(
        choices=InternshipOpportunityStatus.choices, read_only=True
    )
    created_by_membership_id = serializers.UUIDField(read_only=True)
    applications_count = serializers.IntegerField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class InternshipOpportunityCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create payload for an INTERNAL_OFFICER internship opportunity."""

    company_id = serializers.UUIDField()
    mou_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    department_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    title = serializers.CharField(max_length=MAX_OPPORTUNITY_TITLE_LENGTH)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    openings_count = serializers.IntegerField(required=False, min_value=1, default=1)
    stipend_paise = serializers.IntegerField(
        required=False, allow_null=True, min_value=0, default=None
    )
    application_deadline = serializers.DateField(
        required=False, allow_null=True, default=None
    )
    status = serializers.ChoiceField(
        required=False,
        choices=InternshipOpportunityStatus.choices,
        default=InternshipOpportunityStatus.OPEN,
    )

    def validate_title(self, value: str) -> str:
        return _strip_text(value, field_label="Opportunity title", allow_blank=False)

    def validate_status(self, value: str) -> str:
        if value != InternshipOpportunityStatus.OPEN:
            raise serializers.ValidationError(
                "New internship opportunities must start in OPEN status."
            )
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(self.initial_data)
        if "openings_count" in self.initial_data:
            _reject_non_int_raw(
                self.initial_data.get("openings_count"), "openings_count"
            )
        if "stipend_paise" in self.initial_data:
            _reject_non_int_raw(self.initial_data.get("stipend_paise"), "stipend_paise")
        return attrs


class InternshipOpportunityUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Partial update / explicit reopen payload for an InternshipOpportunity."""

    mou_id = serializers.UUIDField(required=False, allow_null=True)
    department_id = serializers.UUIDField(required=False, allow_null=True)
    title = serializers.CharField(
        required=False, max_length=MAX_OPPORTUNITY_TITLE_LENGTH
    )
    description = serializers.CharField(required=False, allow_blank=True)
    openings_count = serializers.IntegerField(required=False, min_value=1)
    stipend_paise = serializers.IntegerField(
        required=False, allow_null=True, min_value=0
    )
    application_deadline = serializers.DateField(required=False, allow_null=True)
    status = serializers.ChoiceField(
        required=False, choices=InternshipOpportunityStatus.choices
    )
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_title(self, value: str) -> str:
        return _strip_text(value, field_label="Opportunity title", allow_blank=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(self.initial_data)
        if "openings_count" in self.initial_data:
            _reject_non_int_raw(
                self.initial_data.get("openings_count"), "openings_count"
            )
        if "stipend_paise" in self.initial_data:
            _reject_non_int_raw(self.initial_data.get("stipend_paise"), "stipend_paise")
        return attrs


class InternshipApplicationSerializer(serializers.Serializer[Any]):
    """Enriched InternshipApplication read payload (student_profile_id UUID only)."""

    id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    opportunity_id = serializers.UUIDField(read_only=True)
    opportunity_title = serializers.CharField(allow_null=True, read_only=True)
    opportunity_status = serializers.ChoiceField(
        choices=InternshipOpportunityStatus.choices, allow_null=True, read_only=True
    )
    company_id = serializers.UUIDField(allow_null=True, read_only=True)
    company_name = serializers.CharField(allow_null=True, read_only=True)
    department_id = serializers.UUIDField(allow_null=True, read_only=True)
    campus_id = serializers.UUIDField(allow_null=True, read_only=True)
    student_profile_id = serializers.UUIDField(read_only=True)
    status = serializers.ChoiceField(
        choices=InternshipApplicationStatus.choices, read_only=True
    )
    applied_at = serializers.DateTimeField(read_only=True)
    recorded_by_membership_id = serializers.UUIDField(read_only=True)
    notes = serializers.CharField(read_only=True)
    student_internship_id = serializers.UUIDField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class InternshipApplicationCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create nomination payload (rejects student contact & age-verification fields)."""

    opportunity_id = serializers.UUIDField()
    student_profile_id = serializers.UUIDField()
    notes = serializers.CharField(required=False, allow_blank=True, default="")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(self.initial_data)
        return attrs


class InternshipApplicationUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Stage transition / notes payload for InternshipApplication."""

    status = serializers.ChoiceField(
        required=False, choices=InternshipApplicationStatus.choices
    )
    notes = serializers.CharField(required=False, allow_blank=True)
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(self.initial_data)
        return attrs


class StudentInternshipSerializer(serializers.Serializer[Any]):
    """Enriched StudentInternship placement payload (UUID student reference only)."""

    id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    student_profile_id = serializers.UUIDField(read_only=True)
    company_id = serializers.UUIDField(read_only=True)
    company_name = serializers.CharField(allow_null=True, read_only=True)
    opportunity_id = serializers.UUIDField(allow_null=True, read_only=True)
    opportunity_title = serializers.CharField(allow_null=True, read_only=True)
    application_id = serializers.UUIDField(allow_null=True, read_only=True)
    faculty_mentor_membership_id = serializers.UUIDField(
        allow_null=True, read_only=True
    )
    faculty_mentor_name = serializers.CharField(allow_null=True, read_only=True)
    role_title = serializers.CharField(read_only=True)
    start_date = serializers.DateField(read_only=True)
    end_date = serializers.DateField(allow_null=True, read_only=True)
    status = serializers.ChoiceField(
        choices=StudentInternshipStatus.choices, read_only=True
    )
    converted_to_full_time = serializers.BooleanField(read_only=True)
    certificate_file_id = serializers.UUIDField(allow_null=True, read_only=True)
    has_certificate = serializers.BooleanField(read_only=True)
    certificate_filename = serializers.CharField(allow_null=True, read_only=True)
    certificate_upload_status = serializers.CharField(allow_null=True, read_only=True)
    department_id = serializers.UUIDField(allow_null=True, read_only=True)
    campus_id = serializers.UUIDField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class StudentInternshipCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Explicit post-selection creation payload starting strictly in OFFERED."""

    student_profile_id = serializers.UUIDField()
    company_id = serializers.UUIDField()
    opportunity_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    application_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    faculty_mentor_membership_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    role_title = serializers.CharField(max_length=MAX_INTERNSHIP_ROLE_TITLE_LENGTH)
    start_date = serializers.DateField()
    end_date = serializers.DateField(required=False, allow_null=True, default=None)
    status = serializers.ChoiceField(
        required=False,
        choices=StudentInternshipStatus.choices,
        default=StudentInternshipStatus.OFFERED,
    )
    converted_to_full_time = serializers.BooleanField(required=False, default=False)
    certificate_file_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )

    def validate_role_title(self, value: str) -> str:
        return _strip_text(value, field_label="Role title", allow_blank=False)

    def validate_status(self, value: str) -> str:
        if value != StudentInternshipStatus.OFFERED:
            raise serializers.ValidationError(
                "New student internships must start strictly in OFFERED status."
            )
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(self.initial_data)
        start_dt = attrs.get("start_date")
        end_dt = attrs.get("end_date")
        if end_dt is not None and start_dt is not None and end_dt < start_dt:
            raise serializers.ValidationError(
                {"end_date": "end_date cannot be earlier than start_date."}
            )
        return attrs


class StudentInternshipUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Lifecycle, PPO conversion & PDF certificate linking payload."""

    faculty_mentor_membership_id = serializers.UUIDField(
        required=False, allow_null=True
    )
    role_title = serializers.CharField(
        required=False, max_length=MAX_INTERNSHIP_ROLE_TITLE_LENGTH
    )
    end_date = serializers.DateField(required=False, allow_null=True)
    status = serializers.ChoiceField(
        required=False, choices=StudentInternshipStatus.choices
    )
    converted_to_full_time = serializers.BooleanField(required=False)
    certificate_file_id = serializers.UUIDField(required=False, allow_null=True)
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_role_title(self, value: str) -> str:
        return _strip_text(value, field_label="Role title", allow_blank=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(self.initial_data)
        return attrs


class InternshipCertificateUploadUrlRequestSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Presign PDF-only upload request for an internship completion certificate."""

    original_filename = serializers.CharField(max_length=255)
    mime_type = serializers.CharField(max_length=120)
    size_bytes = serializers.IntegerField(min_value=1)


class InternshipCertificateDownloadUrlResponseSerializer(serializers.Serializer[Any]):
    """Short-lived signed PDF download payload for internships.manage only."""

    file_record_id = serializers.UUIDField(read_only=True)
    download_url = serializers.CharField(read_only=True)
    expires_in = serializers.IntegerField(read_only=True)
    expires_in_seconds = serializers.IntegerField(read_only=True)
    original_filename = serializers.CharField(read_only=True)
    mime_type = serializers.CharField(read_only=True)


# ---------------------------------------------------------------------------
# M6.5: Cross-Scope Partner Options, Industry Visits & Expert Sessions
# ---------------------------------------------------------------------------


class CompanyOptionSerializer(serializers.Serializer[Any]):
    """Minimal read-only non-INACTIVE partner selector (M6-PO-09-B, zero CRM PII)."""

    id = serializers.UUIDField(read_only=True)
    name = serializers.CharField(read_only=True)
    status = serializers.ChoiceField(choices=CompanyStatus.choices, read_only=True)
    industry_sector = serializers.CharField(read_only=True)
    city = serializers.CharField(read_only=True)


class StrictTimezoneAwareDateTimeField(serializers.DateTimeField):
    """Reject naive ISO-8601 datetimes lacking an explicit UTC offset or 'Z'."""

    def to_internal_value(self, value: Any) -> datetime:
        if isinstance(value, str):
            parsed = parse_datetime(value.strip())
            if parsed is None:
                self.fail(
                    "invalid",
                    format="ISO 8601 timestamp with timezone offset or 'Z'",
                )
            if django_timezone.is_naive(parsed):
                raise serializers.ValidationError(
                    "Timestamp must include an explicit timezone offset or 'Z' "
                    "(naive datetimes are rejected)."
                )
            return parsed
        if isinstance(value, datetime):
            if django_timezone.is_naive(value):
                raise serializers.ValidationError(
                    "Timestamp must include an explicit timezone offset or 'Z' "
                    "(naive datetimes are rejected)."
                )
            return value
        return super().to_internal_value(value)


class IndustryOpsVisitSerializer(serializers.Serializer[Any]):
    """Enriched read representation of a scoped FacultyIndustryVisit."""

    id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    company_id = serializers.UUIDField(read_only=True)
    company_name = serializers.CharField(allow_null=True, read_only=True)
    company_status = serializers.ChoiceField(
        choices=CompanyStatus.choices, allow_null=True, read_only=True
    )
    department_id = serializers.UUIDField(read_only=True)
    department_name = serializers.CharField(allow_null=True, read_only=True)
    campus_id = serializers.UUIDField(allow_null=True, read_only=True)
    campus_name = serializers.CharField(allow_null=True, read_only=True)
    lead_faculty_membership_id = serializers.UUIDField(read_only=True)
    lead_faculty_name = serializers.CharField(allow_null=True, read_only=True)
    lead_faculty_employee_code = serializers.CharField(allow_null=True, read_only=True)
    visit_date = serializers.DateField(read_only=True)
    purpose = serializers.CharField(read_only=True)
    participant_count = serializers.IntegerField(read_only=True)
    summary = serializers.CharField(read_only=True)
    status = serializers.ChoiceField(
        choices=IndustryVisitStatus.choices, read_only=True
    )
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class IndustryOpsVisitCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create PLANNED faculty-industry visit or direct COMPLETED backfill."""

    company_id = serializers.UUIDField()
    department_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    lead_faculty_membership_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    visit_date = serializers.DateField()
    purpose = serializers.CharField(max_length=MAX_VISIT_PURPOSE_LENGTH)
    participant_count = serializers.IntegerField(required=False, min_value=0, default=1)
    summary = serializers.CharField(required=False, allow_blank=True, default="")
    status = serializers.ChoiceField(
        required=False,
        choices=IndustryVisitStatus.choices,
        default=IndustryVisitStatus.PLANNED,
    )

    def validate_purpose(self, value: str) -> str:
        return _strip_text(value, field_label="Visit purpose", allow_blank=False)

    def validate_status(self, value: str) -> str:
        if value not in {
            IndustryVisitStatus.PLANNED,
            IndustryVisitStatus.COMPLETED,
        }:
            raise serializers.ValidationError(
                "Industry visits can only be created in PLANNED or COMPLETED status."
            )
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(self.initial_data)
        if "participant_count" in self.initial_data:
            raw_count = self.initial_data.get("participant_count")
            if raw_count is None:
                raise serializers.ValidationError(
                    {"participant_count": "participant_count cannot be null."}
                )
            _reject_non_int_raw(raw_count, "participant_count")
        if attrs.get("status") == IndustryVisitStatus.COMPLETED:
            clean_summary = str(attrs.get("summary") or "").strip()
            if not clean_summary:
                raise serializers.ValidationError(
                    {"summary": ("Non-blank summary is required for COMPLETED visits.")}
                )
        return attrs


class IndustryOpsVisitUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Update PLANNED visit, transition state, or apply COMPLETED corrections."""

    company_id = serializers.UUIDField(required=False)
    department_id = serializers.UUIDField(required=False)
    lead_faculty_membership_id = serializers.UUIDField(required=False)
    visit_date = serializers.DateField(required=False)
    purpose = serializers.CharField(required=False, max_length=MAX_VISIT_PURPOSE_LENGTH)
    participant_count = serializers.IntegerField(required=False, min_value=0)
    summary = serializers.CharField(required=False, allow_blank=True)
    status = serializers.ChoiceField(
        required=False, choices=IndustryVisitStatus.choices
    )
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_purpose(self, value: str) -> str:
        return _strip_text(value, field_label="Visit purpose", allow_blank=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(self.initial_data)
        if "participant_count" in self.initial_data:
            raw_count = self.initial_data.get("participant_count")
            if raw_count is None:
                raise serializers.ValidationError(
                    {"participant_count": "participant_count cannot be null."}
                )
            _reject_non_int_raw(raw_count, "participant_count")
        return attrs


class ExpertSessionSerializer(serializers.Serializer[Any]):
    """Enriched read representation of a scoped ExpertSession."""

    id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    company_id = serializers.UUIDField(read_only=True)
    company_name = serializers.CharField(allow_null=True, read_only=True)
    company_status = serializers.ChoiceField(
        choices=CompanyStatus.choices, allow_null=True, read_only=True
    )
    department_id = serializers.UUIDField(read_only=True)
    department_name = serializers.CharField(allow_null=True, read_only=True)
    campus_id = serializers.UUIDField(allow_null=True, read_only=True)
    campus_name = serializers.CharField(allow_null=True, read_only=True)
    speaker_name = serializers.CharField(read_only=True)
    speaker_designation = serializers.CharField(read_only=True)
    topic = serializers.CharField(read_only=True)
    session_date = serializers.DateTimeField(read_only=True)
    attendee_count = serializers.IntegerField(read_only=True)
    status = serializers.ChoiceField(
        choices=ExpertSessionStatus.choices, read_only=True
    )
    coordinator_membership_id = serializers.UUIDField(read_only=True)
    coordinator_name = serializers.CharField(allow_null=True, read_only=True)
    coordinator_employee_code = serializers.CharField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class ExpertSessionCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create SCHEDULED expert session or direct COMPLETED historical backfill."""

    company_id = serializers.UUIDField()
    department_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    coordinator_membership_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    speaker_name = serializers.CharField(max_length=MAX_SPEAKER_NAME_LENGTH)
    speaker_designation = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=MAX_SPEAKER_DESIGNATION_LENGTH,
    )
    topic = serializers.CharField(max_length=MAX_SESSION_TOPIC_LENGTH)
    session_date = StrictTimezoneAwareDateTimeField()
    attendee_count = serializers.IntegerField(
        required=False, allow_null=True, min_value=0, default=None
    )
    status = serializers.ChoiceField(
        required=False,
        choices=ExpertSessionStatus.choices,
        default=ExpertSessionStatus.SCHEDULED,
    )

    def validate_speaker_name(self, value: str) -> str:
        return _strip_text(value, field_label="Speaker name", allow_blank=False)

    def validate_speaker_designation(self, value: str) -> str:
        return _strip_text(value, field_label="Speaker designation", allow_blank=True)

    def validate_topic(self, value: str) -> str:
        return _strip_text(value, field_label="Session topic", allow_blank=False)

    def validate_status(self, value: str) -> str:
        if value not in {
            ExpertSessionStatus.SCHEDULED,
            ExpertSessionStatus.COMPLETED,
        }:
            raise serializers.ValidationError(
                "Expert sessions can only be created in SCHEDULED or COMPLETED status."
            )
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(self.initial_data)
        if "attendee_count" in self.initial_data:
            raw_count = self.initial_data.get("attendee_count")
            if raw_count is None:
                raise serializers.ValidationError(
                    {"attendee_count": "attendee_count cannot be null."}
                )
            _reject_non_int_raw(raw_count, "attendee_count")
        if (
            attrs.get("status") == ExpertSessionStatus.COMPLETED
            and attrs.get("attendee_count") is None
        ):
            raise serializers.ValidationError(
                {
                    "attendee_count": (
                        "Explicit attendee_count (>= 0) is required when backfilling "
                        "a COMPLETED expert session."
                    )
                }
            )
        return attrs


class ExpertSessionUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Update SCHEDULED session, transition state, or apply COMPLETED corrections."""

    company_id = serializers.UUIDField(required=False)
    department_id = serializers.UUIDField(required=False)
    coordinator_membership_id = serializers.UUIDField(required=False)
    speaker_name = serializers.CharField(
        required=False, max_length=MAX_SPEAKER_NAME_LENGTH
    )
    speaker_designation = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=MAX_SPEAKER_DESIGNATION_LENGTH,
    )
    topic = serializers.CharField(required=False, max_length=MAX_SESSION_TOPIC_LENGTH)
    session_date = StrictTimezoneAwareDateTimeField(required=False)
    attendee_count = serializers.IntegerField(required=False, min_value=0)
    status = serializers.ChoiceField(
        required=False, choices=ExpertSessionStatus.choices
    )
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_speaker_name(self, value: str) -> str:
        return _strip_text(value, field_label="Speaker name", allow_blank=False)

    def validate_speaker_designation(self, value: str) -> str:
        return _strip_text(value, field_label="Speaker designation", allow_blank=True)

    def validate_topic(self, value: str) -> str:
        return _strip_text(value, field_label="Session topic", allow_blank=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(self.initial_data)
        if "attendee_count" in self.initial_data:
            raw_count = self.initial_data.get("attendee_count")
            if raw_count is None:
                raise serializers.ValidationError(
                    {"attendee_count": "attendee_count cannot be null."}
                )
            _reject_non_int_raw(raw_count, "attendee_count")
        return attrs


class SponsoredProjectSowUploadUrlRequestSerializer(
    CompanyDocumentUploadUrlRequestSerializer
):
    """Presign PDF-only upload request for a sponsored project SOW."""


class SponsoredProjectSowConfirmRequestSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Confirm and associate a completed SOW PDF upload with a SponsoredProject."""

    file_record_id = serializers.UUIDField()
    title = serializers.CharField(
        required=False,
        allow_null=True,
        default=None,
        max_length=MAX_INDUSTRY_DOCUMENT_TITLE_LENGTH,
    )

    def validate_title(self, value: str | None) -> str | None:
        if value is None:
            return None
        return _strip_text(value, field_label="Document title", allow_blank=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(self.initial_data)
        return attrs


class SponsoredProjectSowConfirmResponseSerializer(serializers.Serializer[Any]):
    """Confirmed SOW document linkage payload returned by dedicated confirm route."""

    document_id = serializers.UUIDField(read_only=True)
    sponsored_project_id = serializers.UUIDField(read_only=True)
    file_record_id = serializers.UUIDField(read_only=True)
    title = serializers.CharField(read_only=True)
    original_filename = serializers.CharField(read_only=True)
    mime_type = serializers.CharField(read_only=True)
    size_bytes = serializers.IntegerField(read_only=True)
    upload_status = serializers.CharField(read_only=True)
    scan_status = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class SponsoredProjectSowDownloadUrlResponseSerializer(serializers.Serializer[Any]):
    """Short-lived signed SOW PDF download URL payload."""

    document_id = serializers.UUIDField(read_only=True)
    sponsored_project_id = serializers.UUIDField(read_only=True)
    file_record_id = serializers.UUIDField(read_only=True)
    download_url = serializers.CharField(read_only=True)
    expires_in = serializers.IntegerField(read_only=True)
    original_filename = serializers.CharField(read_only=True)
    mime_type = serializers.CharField(read_only=True)


class _StrictIntegerField(serializers.IntegerField):
    """IntegerField rejecting bool, float, and string representations."""

    def to_internal_value(self, data: Any) -> int:
        if isinstance(data, bool) or not isinstance(data, int):
            self.fail("invalid")
        return int(super().to_internal_value(data))


class SponsoredProjectLinkedResearchSummarySerializer(serializers.Serializer[Any]):
    """Read-only projection of linked ResearchProject on a SponsoredProject."""

    id = serializers.UUIDField(read_only=True)
    project_code = serializers.CharField(read_only=True)
    title = serializers.CharField(read_only=True)
    project_type = serializers.ChoiceField(
        choices=ResearchProjectType.choices, read_only=True
    )
    status = serializers.ChoiceField(
        choices=ResearchProjectStatus.choices, read_only=True
    )
    campus_id = serializers.UUIDField(read_only=True)
    department_id = serializers.UUIDField(read_only=True)


class SponsoredProjectSowSummarySerializer(serializers.Serializer[Any]):
    """Latest attached SOW PDF metadata summary (private URL via /sow/download-url/)."""

    document_id = serializers.UUIDField(read_only=True)
    file_record_id = serializers.UUIDField(read_only=True)
    title = serializers.CharField(read_only=True)
    original_filename = serializers.CharField(read_only=True)
    mime_type = serializers.CharField(read_only=True)
    size_bytes = serializers.IntegerField(read_only=True)
    upload_status = serializers.CharField(read_only=True)
    scan_status = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class SponsoredProjectSerializer(serializers.Serializer[Any]):
    """Enriched read representation of a scoped M6.6 SponsoredProject."""

    id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    company_id = serializers.UUIDField(read_only=True)
    company_name = serializers.CharField(allow_null=True, read_only=True)
    company_status = serializers.ChoiceField(
        choices=CompanyStatus.choices, allow_null=True, read_only=True
    )
    mou_id = serializers.UUIDField(allow_null=True, read_only=True)
    mou_reference_number = serializers.CharField(allow_null=True, read_only=True)
    mou_title = serializers.CharField(allow_null=True, read_only=True)
    mou_status = serializers.ChoiceField(
        choices=MouStatus.choices, allow_null=True, read_only=True
    )
    research_project_id = serializers.UUIDField(allow_null=True, read_only=True)
    research_project = SponsoredProjectLinkedResearchSummarySerializer(
        allow_null=True, read_only=True
    )
    campus_id = serializers.UUIDField(allow_null=True, read_only=True)
    campus_name = serializers.CharField(allow_null=True, read_only=True)
    department_id = serializers.UUIDField(allow_null=True, read_only=True)
    department_name = serializers.CharField(allow_null=True, read_only=True)
    title = serializers.CharField(read_only=True)
    sponsorship_amount_paise = serializers.IntegerField(read_only=True)
    start_date = serializers.DateField(allow_null=True, read_only=True)
    end_date = serializers.DateField(allow_null=True, read_only=True)
    status = serializers.ChoiceField(
        choices=SponsoredProjectStatus.choices, read_only=True
    )
    managed_by_membership_id = serializers.UUIDField(read_only=True)
    managed_by_name = serializers.CharField(allow_null=True, read_only=True)
    sow_document = SponsoredProjectSowSummarySerializer(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class InlineResearchProjectInnovationCreateSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Required innovation metadata when creating an inline INNOVATION project."""

    problem_statement = serializers.CharField(
        max_length=5000, required=False, allow_blank=True, default=""
    )
    trl_level = _StrictIntegerField(
        min_value=INNOVATION_TRL_MIN,
        max_value=INNOVATION_TRL_MAX,
        required=False,
        default=1,
    )
    incubation_stage = serializers.ChoiceField(
        choices=IncubationStage.choices,
        required=False,
        default=IncubationStage.IDEATION,
    )
    target_sector = serializers.CharField(
        max_length=MAX_INNOVATION_TARGET_SECTOR_LENGTH,
        required=False,
        allow_blank=True,
        default="",
    )

    def validate_problem_statement(self, value: str) -> str:
        return value.strip()

    def validate_target_sector(self, value: str) -> str:
        return value.strip()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(getattr(self, "initial_data", None))
        return attrs


class InlineResearchProjectCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Bounded inline ResearchProject creation payload on POST /sponsored-projects/."""

    department_id = serializers.UUIDField()
    campus_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    project_code = serializers.CharField(max_length=48)
    title = serializers.CharField(max_length=255)
    description = serializers.CharField(
        max_length=10000, required=False, allow_blank=True, default=""
    )
    project_type = serializers.ChoiceField(choices=ResearchProjectType.choices)
    principal_investigator_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    initial_status = serializers.ChoiceField(
        choices=ResearchProjectStatus.choices,
        required=False,
        default=ResearchProjectStatus.DRAFT,
    )
    start_date = serializers.DateField(required=False, allow_null=True, default=None)
    expected_end_date = serializers.DateField(
        required=False, allow_null=True, default=None
    )
    innovation = InlineResearchProjectInnovationCreateSerializer(
        required=False, allow_null=True, default=None
    )

    def validate_project_code(self, value: str) -> str:
        return _strip_text(value, field_label="Project code", allow_blank=False)

    def validate_title(self, value: str) -> str:
        return _strip_text(
            value, field_label="Research project title", allow_blank=False
        )

    def validate_description(self, value: str) -> str:
        return value.strip()

    def validate_initial_status(self, value: str) -> str:
        if value not in SPONSORSHIP_INLINE_PROJECT_ALLOWED_STATUSES:
            raise serializers.ValidationError(
                "Inline research project initial_status must be DRAFT or PROPOSED."
            )
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(getattr(self, "initial_data", None))
        if (
            attrs.get("project_type") == ResearchProjectType.FACULTY_RESEARCH
            and attrs.get("principal_investigator_id") is None
        ):
            raise serializers.ValidationError(
                {
                    "principal_investigator_id": (
                        "principal_investigator_id is required for "
                        "FACULTY_RESEARCH projects."
                    )
                }
            )
        if attrs.get("project_type") == ResearchProjectType.INNOVATION:
            if attrs.get("innovation") is None:
                raise serializers.ValidationError(
                    {
                        "innovation": (
                            "Innovation payload (trl_level/incubation_stage/"
                            "problem_statement/target_sector) is required for "
                            "INNOVATION projects."
                        )
                    }
                )
        elif attrs.get("innovation") is not None:
            raise serializers.ValidationError(
                {
                    "innovation": (
                        "Innovation details are permitted only for INNOVATION projects."
                    )
                }
            )
        start_d = attrs.get("start_date")
        end_d = attrs.get("expected_end_date")
        if start_d is not None and end_d is not None and end_d < start_d:
            raise serializers.ValidationError(
                {
                    "expected_end_date": (
                        "expected_end_date cannot be earlier than start_date."
                    )
                }
            )
        return attrs


class SponsoredProjectCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create a SponsoredProject linked 1:1 with existing or new ResearchProject."""

    company_id = serializers.UUIDField()
    mou_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    campus_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    department_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    title = serializers.CharField(max_length=MAX_SPONSORED_PROJECT_TITLE_LENGTH)
    sponsorship_amount_paise = _StrictIntegerField(
        min_value=1, max_value=MAX_BIGINT_PAISE
    )
    start_date = serializers.DateField(required=False, allow_null=True, default=None)
    end_date = serializers.DateField(required=False, allow_null=True, default=None)
    status = serializers.ChoiceField(
        choices=SponsoredProjectStatus.choices,
        required=False,
        default=SponsoredProjectStatus.PROPOSED,
    )
    research_project_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    create_research_project = InlineResearchProjectCreateSerializer(
        required=False, allow_null=True, default=None
    )

    def validate_title(self, value: str) -> str:
        return _strip_text(
            value, field_label="Sponsored project title", allow_blank=False
        )

    def validate_status(self, value: str) -> str:
        if value not in {
            SponsoredProjectStatus.PROPOSED,
            SponsoredProjectStatus.ACTIVE,
            SponsoredProjectStatus.COMPLETED,
        }:
            raise serializers.ValidationError(
                "Initial sponsored project status must be PROPOSED, ACTIVE, or "
                "COMPLETED (historical backfill)."
            )
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(self.initial_data)
        has_existing = attrs.get("research_project_id") is not None
        has_inline = attrs.get("create_research_project") is not None
        if has_existing == has_inline:
            raise serializers.ValidationError(
                {
                    "research_project_id": (
                        "Provide exclusively one of research_project_id or "
                        "create_research_project."
                    )
                }
            )
        start_d = attrs.get("start_date")
        end_d = attrs.get("end_date")
        if start_d is not None and end_d is not None and end_d < start_d:
            raise serializers.ValidationError(
                {"end_date": "end_date cannot be earlier than start_date."}
            )
        if attrs.get("status") == SponsoredProjectStatus.COMPLETED and end_d is None:
            raise serializers.ValidationError(
                {
                    "end_date": (
                        "end_date is required when creating a historical COMPLETED "
                        "sponsored project."
                    )
                }
            )
        return attrs


class SponsoredProjectUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Partial update / lifecycle transition / audited amendment on SponsoredProject."""

    title = serializers.CharField(
        required=False, max_length=MAX_SPONSORED_PROJECT_TITLE_LENGTH
    )
    mou_id = serializers.UUIDField(required=False, allow_null=True)
    start_date = serializers.DateField(required=False, allow_null=True)
    end_date = serializers.DateField(required=False, allow_null=True)
    sponsorship_amount_paise = _StrictIntegerField(
        required=False, min_value=1, max_value=MAX_BIGINT_PAISE
    )
    amendment_reason = serializers.CharField(
        required=False, allow_blank=True, max_length=MAX_AMENDMENT_REASON_LENGTH
    )
    status = serializers.ChoiceField(
        required=False, choices=SponsoredProjectStatus.choices
    )
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_title(self, value: str) -> str:
        return _strip_text(
            value, field_label="Sponsored project title", allow_blank=False
        )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_m64_fields(self.initial_data)
        return attrs


class SponsorableResearchProjectOptionSerializer(serializers.Serializer[Any]):
    """Minimal paginated ResearchProject candidate option for M6.6 sponsorship."""

    id = serializers.UUIDField(read_only=True)
    project_code = serializers.CharField(read_only=True)
    title = serializers.CharField(read_only=True)
    project_type = serializers.ChoiceField(
        choices=ResearchProjectType.choices, read_only=True
    )
    status = serializers.ChoiceField(
        choices=ResearchProjectStatus.choices, read_only=True
    )
    campus_id = serializers.UUIDField(read_only=True)
    campus_name = serializers.CharField(allow_null=True, read_only=True)
    department_id = serializers.UUIDField(read_only=True)
    department_name = serializers.CharField(allow_null=True, read_only=True)
    start_date = serializers.DateField(allow_null=True, read_only=True)
    expected_end_date = serializers.DateField(allow_null=True, read_only=True)


_PROHIBITED_OUTCOME_EXTRA_FIELDS: frozenset[str] = frozenset(
    {
        "sponsorship_amount_paise",
        "amount_paise",
        "file_record_id",
        "attachment_id",
        "document_id",
        "sow_document_id",
        "student_profile_id",
        "student_id",
        "student_ids",
        "students",
        "student_internship_id",
    }
)


def _reject_prohibited_outcome_fields(raw_data: Any) -> None:
    _reject_prohibited_m64_fields(raw_data)
    if not isinstance(raw_data, Mapping):
        return
    found: dict[str, str] = {}
    for raw_key in raw_data:
        if not isinstance(raw_key, str):
            continue
        norm = raw_key.strip().lower()
        if norm in _PROHIBITED_OUTCOME_EXTRA_FIELDS:
            found[raw_key] = (
                f"Field '{raw_key}' is prohibited on collaboration outcomes "
                "(M6-PO-10-A4 / E3 / E4-A)."
            )
    if found:
        raise serializers.ValidationError(found)


class OutcomeSponsoredProjectSummarySerializer(serializers.Serializer[Any]):
    """Strictly non-financial projection of linked SponsoredProject (M6-PO-10-A4)."""

    id = serializers.UUIDField(read_only=True)
    title = serializers.CharField(read_only=True)
    status = serializers.ChoiceField(
        choices=SponsoredProjectStatus.choices, read_only=True
    )


class OutcomePublicationSummarySerializer(serializers.Serializer[Any]):
    """Read-only projection of linked VERIFIED Publication on an outcome."""

    id = serializers.UUIDField(read_only=True)
    title = serializers.CharField(read_only=True)
    publication_type = serializers.ChoiceField(
        choices=PublicationType.choices, read_only=True
    )
    venue_name = serializers.CharField(read_only=True)
    doi = serializers.CharField(read_only=True)
    publication_year = serializers.IntegerField(read_only=True)
    verification_status = serializers.ChoiceField(
        choices=VerificationStatus.choices, read_only=True
    )


class OutcomePatentSummarySerializer(serializers.Serializer[Any]):
    """Read-only projection of linked VERIFIED Patent on an outcome."""

    id = serializers.UUIDField(read_only=True)
    title = serializers.CharField(read_only=True)
    application_number = serializers.CharField(read_only=True)
    patent_number = serializers.CharField(read_only=True)
    jurisdiction = serializers.CharField(read_only=True)
    status = serializers.ChoiceField(choices=PatentStatus.choices, read_only=True)
    verification_status = serializers.ChoiceField(
        choices=VerificationStatus.choices, read_only=True
    )


class CollaborationOutcomeSerializer(serializers.Serializer[Any]):
    """Enriched non-financial read representation of a CollaborationOutcome."""

    id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    company_id = serializers.UUIDField(read_only=True)
    company_name = serializers.CharField(allow_null=True, read_only=True)
    company_status = serializers.ChoiceField(
        choices=CompanyStatus.choices, allow_null=True, read_only=True
    )
    campus_id = serializers.UUIDField(allow_null=True, read_only=True)
    campus_name = serializers.CharField(allow_null=True, read_only=True)
    department_id = serializers.UUIDField(allow_null=True, read_only=True)
    department_name = serializers.CharField(allow_null=True, read_only=True)
    sponsored_project_id = serializers.UUIDField(allow_null=True, read_only=True)
    sponsored_project = OutcomeSponsoredProjectSummarySerializer(
        allow_null=True, read_only=True
    )
    mou_id = serializers.UUIDField(allow_null=True, read_only=True)
    mou_reference_number = serializers.CharField(allow_null=True, read_only=True)
    mou_title = serializers.CharField(allow_null=True, read_only=True)
    mou_status = serializers.ChoiceField(
        choices=MouStatus.choices, allow_null=True, read_only=True
    )
    research_project_id = serializers.UUIDField(allow_null=True, read_only=True)
    research_project = SponsoredProjectLinkedResearchSummarySerializer(
        allow_null=True, read_only=True
    )
    publication_id = serializers.UUIDField(allow_null=True, read_only=True)
    publication = OutcomePublicationSummarySerializer(allow_null=True, read_only=True)
    patent_id = serializers.UUIDField(allow_null=True, read_only=True)
    patent = OutcomePatentSummarySerializer(allow_null=True, read_only=True)
    outcome_type = serializers.ChoiceField(
        choices=CollaborationOutcomeType.choices, read_only=True
    )
    title = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)
    achieved_date = serializers.DateField(read_only=True)
    recorded_by_membership_id = serializers.UUIDField(read_only=True)
    recorded_by_name = serializers.CharField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class CollaborationOutcomeCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create a scoped, non-financial, log-only CollaborationOutcome."""

    company_id = serializers.UUIDField()
    campus_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    department_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    sponsored_project_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    mou_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    research_project_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    publication_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    patent_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    outcome_type = serializers.ChoiceField(choices=CollaborationOutcomeType.choices)
    title = serializers.CharField(max_length=MAX_OUTCOME_TITLE_LENGTH)
    description = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=10000
    )
    achieved_date = serializers.DateField()

    def validate_title(self, value: str) -> str:
        return _strip_text(
            value, field_label="Collaboration outcome title", allow_blank=False
        )

    def validate_description(self, value: str) -> str:
        return value.strip()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_outcome_fields(getattr(self, "initial_data", None))
        return attrs


class CollaborationOutcomeUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Partial update on CollaborationOutcome requiring expected_updated_at."""

    company_id = serializers.UUIDField(required=False)
    campus_id = serializers.UUIDField(required=False, allow_null=True)
    department_id = serializers.UUIDField(required=False, allow_null=True)
    sponsored_project_id = serializers.UUIDField(required=False, allow_null=True)
    mou_id = serializers.UUIDField(required=False, allow_null=True)
    research_project_id = serializers.UUIDField(required=False, allow_null=True)
    publication_id = serializers.UUIDField(required=False, allow_null=True)
    patent_id = serializers.UUIDField(required=False, allow_null=True)
    outcome_type = serializers.ChoiceField(
        required=False, choices=CollaborationOutcomeType.choices
    )
    title = serializers.CharField(required=False, max_length=MAX_OUTCOME_TITLE_LENGTH)
    description = serializers.CharField(
        required=False, allow_blank=True, max_length=10000
    )
    achieved_date = serializers.DateField(required=False)
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_title(self, value: str) -> str:
        return _strip_text(
            value, field_label="Collaboration outcome title", allow_blank=False
        )

    def validate_description(self, value: str) -> str:
        return value.strip()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_prohibited_outcome_fields(getattr(self, "initial_data", None))
        return attrs


class IndustryOpsDashboardFiltersSerializer(serializers.Serializer[Any]):
    """Resolved M6.7 filter envelope echoed by /industryops/dashboard/."""

    campus_id = serializers.UUIDField(allow_null=True, read_only=True)
    department_id = serializers.UUIDField(allow_null=True, read_only=True)
    date_from = serializers.DateField(allow_null=True, read_only=True)
    date_to = serializers.DateField(allow_null=True, read_only=True)
    industry_sector = serializers.CharField(allow_null=True, read_only=True)
    scope_level = serializers.ChoiceField(choices=ScopeLevel.choices, read_only=True)


class IndustryOpsDashboardCompaniesSerializer(serializers.Serializer[Any]):
    """Partner company portfolio counts backing Total & Active Partner cards."""

    total = serializers.IntegerField(read_only=True)
    active_partners = serializers.IntegerField(read_only=True)
    prospect = serializers.IntegerField(read_only=True)
    inactive = serializers.IntegerField(read_only=True)


class IndustryOpsDashboardMousSerializer(serializers.Serializer[Any]):
    """MoU portfolio & 60-day expiry window counts."""

    active_count = serializers.IntegerField(read_only=True)
    expiring_soon_status_count = serializers.IntegerField(read_only=True)
    expiring_next_60d_count = serializers.IntegerField(read_only=True)


class IndustryOpsDashboardInternshipOpportunitiesSerializer(
    serializers.Serializer[Any]
):
    """Open internship opportunities & aggregate opening slots."""

    open_count = serializers.IntegerField(read_only=True)
    total_openings = serializers.IntegerField(read_only=True)


class IndustryOpsDashboardInternshipApplicationsSerializer(serializers.Serializer[Any]):
    """Scoped internship application counts and safe selection rate (%)."""

    total = serializers.IntegerField(read_only=True)
    applied = serializers.IntegerField(read_only=True)
    shortlisted = serializers.IntegerField(read_only=True)
    selected = serializers.IntegerField(read_only=True)
    rejected = serializers.IntegerField(read_only=True)
    withdrawn = serializers.IntegerField(read_only=True)
    selection_rate_percent = serializers.DecimalField(
        max_digits=10, decimal_places=2, read_only=True
    )


class IndustryOpsDashboardStudentInternshipsSerializer(serializers.Serializer[Any]):
    """Scoped student internships & PPO full-time conversions."""

    offered_count = serializers.IntegerField(read_only=True)
    active_count = serializers.IntegerField(read_only=True)
    completed_count = serializers.IntegerField(read_only=True)
    dropped_count = serializers.IntegerField(read_only=True)
    ppo_count = serializers.IntegerField(read_only=True)


class IndustryOpsDashboardVisitsSerializer(serializers.Serializer[Any]):
    """Scoped faculty-industry visits & participant headcounts."""

    total_count = serializers.IntegerField(read_only=True)
    planned_count = serializers.IntegerField(read_only=True)
    completed_count = serializers.IntegerField(read_only=True)
    cancelled_count = serializers.IntegerField(read_only=True)
    total_participants = serializers.IntegerField(read_only=True)


class IndustryOpsDashboardSponsoredProjectsSerializer(serializers.Serializer[Any]):
    """Scoped sponsored projects with M6-PO-10-A4 confidential amount masking."""

    total_count = serializers.IntegerField(read_only=True)
    proposed_count = serializers.IntegerField(read_only=True)
    active_count = serializers.IntegerField(read_only=True)
    completed_count = serializers.IntegerField(read_only=True)
    sponsorship_amounts_visible = serializers.BooleanField(read_only=True)
    total_amount_paise = serializers.IntegerField(allow_null=True, read_only=True)


class IndustryOpsDashboardExpertSessionsSerializer(serializers.Serializer[Any]):
    """Scoped expert sessions & attendee totals."""

    total_count = serializers.IntegerField(read_only=True)
    scheduled_count = serializers.IntegerField(read_only=True)
    completed_count = serializers.IntegerField(read_only=True)
    cancelled_count = serializers.IntegerField(read_only=True)
    total_attendees = serializers.IntegerField(read_only=True)


class IndustryOpsDashboardCollaborationOutcomesByTypeSerializer(
    serializers.Serializer[Any]
):
    """Collaboration outcomes grouped across the 7 canonical outcome types."""

    PROTOTYPE_DELIVERED = serializers.IntegerField(read_only=True)
    JOINT_PATENT = serializers.IntegerField(read_only=True)
    JOINT_PUBLICATION = serializers.IntegerField(read_only=True)
    CONSULTANCY = serializers.IntegerField(read_only=True)
    LAB_SETUP = serializers.IntegerField(read_only=True)
    PLACEMENT_CONVERSION = serializers.IntegerField(read_only=True)
    OTHER = serializers.IntegerField(read_only=True)


class IndustryOpsDashboardCollaborationOutcomesSerializer(serializers.Serializer[Any]):
    """Scoped non-financial collaboration outcome metrics."""

    total_count = serializers.IntegerField(read_only=True)
    by_type = IndustryOpsDashboardCollaborationOutcomesByTypeSerializer(read_only=True)


class IndustryOpsDashboardMetricsSerializer(serializers.Serializer[Any]):
    """Canonical 9 IndustryOps KPI metrics backing the 11 presentation cards."""

    companies = IndustryOpsDashboardCompaniesSerializer(read_only=True)
    mous = IndustryOpsDashboardMousSerializer(read_only=True)
    internship_opportunities = IndustryOpsDashboardInternshipOpportunitiesSerializer(
        read_only=True
    )
    internship_applications = IndustryOpsDashboardInternshipApplicationsSerializer(
        read_only=True
    )
    student_internships = IndustryOpsDashboardStudentInternshipsSerializer(
        read_only=True
    )
    visits = IndustryOpsDashboardVisitsSerializer(read_only=True)
    sponsored_projects = IndustryOpsDashboardSponsoredProjectsSerializer(read_only=True)
    expert_sessions = IndustryOpsDashboardExpertSessionsSerializer(read_only=True)
    collaboration_outcomes = IndustryOpsDashboardCollaborationOutcomesSerializer(
        read_only=True
    )


class IndustryOpsDashboardResponseSerializer(serializers.Serializer[Any]):
    """M6.7 IndustryOps operational KPI dashboard response envelope."""

    as_of_date = serializers.DateField(read_only=True)
    tenant_timezone = serializers.CharField(read_only=True)
    filters = IndustryOpsDashboardFiltersSerializer(read_only=True)
    metrics = IndustryOpsDashboardMetricsSerializer(read_only=True)
