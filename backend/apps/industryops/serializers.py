"""DRF serializers for IndustryOps M6.2 Company Portfolio APIs."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.industryops.enums import (
    CompanyStatus,
    InteractionType,
    MouRenewalStatus,
    MouStatus,
)
from apps.industryops.services import (
    ALLOWED_COMPANY_CREATE_STATUSES,
    MAX_CITY_LENGTH,
    MAX_COMPANY_NAME_LENGTH,
    MAX_CONTACT_DEPARTMENT_LENGTH,
    MAX_CONTACT_DESIGNATION_LENGTH,
    MAX_CONTACT_EMAIL_LENGTH,
    MAX_CONTACT_FULL_NAME_LENGTH,
    MAX_CONTACT_PHONE_LENGTH,
    MAX_INDUSTRY_DOCUMENT_TITLE_LENGTH,
    MAX_INTERACTION_SUBJECT_LENGTH,
    MAX_MOU_REFERENCE_LENGTH,
    MAX_MOU_TITLE_LENGTH,
    MAX_SECTOR_LENGTH,
    MAX_WEBSITE_LENGTH,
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
    """Enriched read representation of a private IndustryDocument attachment."""

    id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    company_id = serializers.UUIDField(allow_null=True, read_only=True)
    mou_id = serializers.UUIDField(allow_null=True, read_only=True)
    sponsored_project_id = serializers.UUIDField(allow_null=True, read_only=True)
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
    """Attach a confirmed AVAILABLE FileRecord to a partner company."""

    file_record_id = serializers.UUIDField()
    mou_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    sponsored_project_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    title = serializers.CharField(max_length=MAX_INDUSTRY_DOCUMENT_TITLE_LENGTH)

    def validate_title(self, value: str) -> str:
        return _strip_text(value, field_label="Document title", allow_blank=False)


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
