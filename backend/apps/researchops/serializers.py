"""DRF serializers for ResearchOps M5.3 team, guide, and document APIs."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Final, cast

from rest_framework import serializers

from apps.organizations.models import ScopeLevel
from apps.researchops.enums import (
    VERIFICATION_DECISION_TARGET_STATUSES,
    FundingSourceType,
    FundingTransactionType,
    GuideRole,
    IncubationStage,
    PatentStatus,
    ProjectDocumentType,
    ProjectMemberRole,
    PrototypeStatus,
    PublicationType,
    ResearchFundingStatus,
    ResearchMilestoneStatus,
    ResearchProjectStatus,
    ResearchProjectType,
    StudentProfileStatus,
    VerificationDecision,
    VerificationStatus,
)
from apps.researchops.services import (
    INNOVATION_TRL_MAX,
    INNOVATION_TRL_MIN,
    MAX_BIGINT_PAISE,
    MAX_EXTERNAL_AUTHOR_NAME_LENGTH,
    MAX_FUNDING_AGENCY_LENGTH,
    MAX_FUNDING_BUDGET_HEAD_LENGTH,
    MAX_FUNDING_REFERENCE_LENGTH,
    MAX_INNOVATION_TARGET_SECTOR_LENGTH,
    MAX_MILESTONE_TITLE_LENGTH,
    MAX_PATENT_JURISDICTION_LENGTH,
    MAX_PATENT_NUMBER_LENGTH,
    MAX_PATENT_TITLE_LENGTH,
    MAX_PROJECT_DOCUMENT_TITLE_LENGTH,
    MAX_PROTOTYPE_NAME_LENGTH,
    MAX_PROTOTYPE_VERSION_LABEL_LENGTH,
    MAX_PUBLICATION_DOI_LENGTH,
    MAX_PUBLICATION_INDEXING_LENGTH,
    MAX_PUBLICATION_TITLE_LENGTH,
    MAX_PUBLICATION_VENUE_LENGTH,
    PROJECT_INITIAL_ALLOWED_STATUSES,
    PUBLICATION_YEAR_MAX,
    PUBLICATION_YEAR_MIN,
)


class ProjectMemberSerializer(serializers.Serializer[Any]):
    """Enriched read representation of a staff XOR student project member."""

    id = serializers.UUIDField(read_only=True)
    research_project_id = serializers.UUIDField(read_only=True)
    participant_type = serializers.ChoiceField(
        choices=[("STAFF", "Staff"), ("STUDENT", "Student")],
        read_only=True,
    )
    membership_id = serializers.UUIDField(allow_null=True, read_only=True)
    student_profile_id = serializers.UUIDField(allow_null=True, read_only=True)
    member_role = serializers.ChoiceField(
        choices=ProjectMemberRole.choices,
        read_only=True,
    )
    joined_at = serializers.DateField(read_only=True)
    is_active = serializers.BooleanField(read_only=True)
    display_name = serializers.CharField(read_only=True)
    designation = serializers.CharField(allow_null=True, read_only=True)
    roll_number = serializers.CharField(allow_null=True, read_only=True)
    program = serializers.CharField(allow_null=True, read_only=True)


class ProjectMemberCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Attach a staff membership XOR student_profile participant to a project."""

    membership_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    student_profile_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    member_role = serializers.ChoiceField(
        choices=ProjectMemberRole.choices,
        default=ProjectMemberRole.TEAM_MEMBER,
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        has_staff = attrs.get("membership_id") is not None
        has_student = attrs.get("student_profile_id") is not None
        if has_staff == has_student:
            raise serializers.ValidationError(
                "Provide exactly one of membership_id or student_profile_id."
            )
        return attrs


class ProjectGuideSerializer(serializers.Serializer[Any]):
    """Enriched read representation of a project faculty guide assignment."""

    id = serializers.UUIDField(read_only=True)
    research_project_id = serializers.UUIDField(read_only=True)
    guide_membership_id = serializers.UUIDField(read_only=True)
    guide_role = serializers.ChoiceField(choices=GuideRole.choices, read_only=True)
    assigned_by_membership_id = serializers.UUIDField(read_only=True)
    assigned_at = serializers.DateTimeField(read_only=True)
    is_active = serializers.BooleanField(read_only=True)
    guide_name = serializers.CharField(read_only=True)
    guide_designation = serializers.CharField(read_only=True)
    assigned_by_name = serializers.CharField(read_only=True)


class ProjectGuideAssignSerializer(serializers.Serializer[dict[str, Any]]):
    """Assign a faculty guide or co-guide onto a scoped research project."""

    guide_membership_id = serializers.UUIDField()
    guide_role = serializers.ChoiceField(
        choices=GuideRole.choices,
        default=GuideRole.PRIMARY_GUIDE,
    )


class ProjectDocumentSerializer(serializers.Serializer[Any]):
    """Enriched ProjectDocument association joined with FileRecord metadata."""

    id = serializers.UUIDField(read_only=True)
    research_project_id = serializers.UUIDField(read_only=True)
    file_record_id = serializers.UUIDField(read_only=True)
    milestone_id = serializers.UUIDField(allow_null=True, read_only=True)
    milestone_title = serializers.CharField(allow_null=True, read_only=True)
    document_type = serializers.ChoiceField(
        choices=ProjectDocumentType.choices,
        read_only=True,
    )
    title = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    original_filename = serializers.CharField(read_only=True)
    mime_type = serializers.CharField(read_only=True)
    size_bytes = serializers.IntegerField(read_only=True)
    upload_status = serializers.CharField(read_only=True)
    scan_status = serializers.CharField(read_only=True)


class ProjectDocumentUploadUrlRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Issue a scoped presigned upload URL targeting a research project."""

    original_filename = serializers.CharField(max_length=255)
    mime_type = serializers.CharField(max_length=120)
    size_bytes = serializers.IntegerField(min_value=1)
    milestone_id = serializers.UUIDField(required=False, allow_null=True, default=None)


class ProjectDocumentUploadUrlResponseSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Presigned PUT payload returned for ResearchOps project uploads."""

    file_record_id = serializers.UUIDField()
    upload_url = serializers.URLField()
    headers = serializers.DictField(child=serializers.CharField())
    expires_in = serializers.IntegerField()
    s3_key = serializers.CharField()


class ProjectDocumentAttachSerializer(serializers.Serializer[dict[str, Any]]):
    """Attach a confirmed AVAILABLE RESEARCHOPS FileRecord to a project."""

    file_record_id = serializers.UUIDField()
    milestone_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    document_type = serializers.ChoiceField(
        choices=ProjectDocumentType.choices,
        default=ProjectDocumentType.OTHER,
    )
    title = serializers.CharField(max_length=MAX_PROJECT_DOCUMENT_TITLE_LENGTH)


class ProjectDocumentDownloadUrlResponseSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Scoped short-lived download URL response for a project document."""

    document_id = serializers.UUIDField()
    file_record_id = serializers.UUIDField()
    original_filename = serializers.CharField()
    mime_type = serializers.CharField()
    size_bytes = serializers.IntegerField()
    download_url = serializers.URLField()
    expires_in = serializers.IntegerField()


class ResearchMilestoneSerializer(serializers.Serializer[Any]):
    """Read representation of a scoped ResearchMilestone (DD §5.6)."""

    id = serializers.UUIDField(read_only=True)
    research_project_id = serializers.UUIDField(read_only=True)
    title = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)
    due_date = serializers.DateField(read_only=True)
    completed_at = serializers.DateTimeField(allow_null=True, read_only=True)
    status = serializers.ChoiceField(
        choices=ResearchMilestoneStatus.choices,
        read_only=True,
    )
    sort_order = serializers.IntegerField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


def _validate_milestone_title_value(value: str) -> str:
    clean = value.strip()
    if not clean:
        raise serializers.ValidationError("Milestone title cannot be blank.")
    return clean


def _reject_unexpected_mapping_keys(raw_data: Any, allowed_keys: Iterable[str]) -> None:
    if isinstance(raw_data, Mapping):
        unexpected = sorted(str(k) for k in set(raw_data.keys()) - set(allowed_keys))
        if unexpected:
            raise serializers.ValidationError(
                f"Unsupported field(s): {', '.join(unexpected)}."
            )


def _reject_unexpected_fields(serializer: serializers.Serializer[Any]) -> None:
    _reject_unexpected_mapping_keys(
        getattr(serializer, "initial_data", None),
        serializer.fields.keys(),
    )


class ResearchMilestoneCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create payload for adding a milestone to a scoped ResearchProject."""

    title = serializers.CharField(max_length=MAX_MILESTONE_TITLE_LENGTH)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    due_date = serializers.DateField()
    sort_order = serializers.IntegerField(required=False, default=0, min_value=0)
    status = serializers.ChoiceField(
        choices=[
            (ResearchMilestoneStatus.PENDING, "Pending"),
            (ResearchMilestoneStatus.IN_PROGRESS, "In Progress"),
        ],
        required=False,
        default=ResearchMilestoneStatus.PENDING,
    )

    def validate_title(self, value: str) -> str:
        return _validate_milestone_title_value(value)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        return attrs


class ResearchMilestoneUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Partial update / lifecycle transition payload for ResearchMilestone."""

    title = serializers.CharField(max_length=MAX_MILESTONE_TITLE_LENGTH, required=False)
    description = serializers.CharField(required=False, allow_blank=True)
    due_date = serializers.DateField(required=False)
    sort_order = serializers.IntegerField(required=False, min_value=0)
    status = serializers.ChoiceField(
        choices=ResearchMilestoneStatus.choices, required=False
    )
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_title(self, value: str) -> str:
        return _validate_milestone_title_value(value)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        mutable_keys = ("title", "description", "due_date", "sort_order", "status")
        if not any(k in attrs for k in mutable_keys):
            raise serializers.ValidationError(
                "Provide at least one milestone field to update."
            )
        return attrs


class StrictIntegerPaiseField(serializers.IntegerField):
    """Reject booleans, floats, Decimals, and numeric strings for paise values."""

    def to_internal_value(self, data: Any) -> int:
        if isinstance(data, bool) or not isinstance(data, int):
            self.fail("invalid")
        return super().to_internal_value(data)


class FundingBalanceSummarySerializer(serializers.Serializer[Any]):
    """Computed integer-paise balance breakdown for a research funding grant."""

    funding_id = serializers.UUIDField(read_only=True)
    research_project_id = serializers.UUIDField(read_only=True)
    allocated_amount_paise = serializers.IntegerField(read_only=True)
    disbursed_paise = serializers.IntegerField(read_only=True)
    spent_paise = serializers.IntegerField(read_only=True)
    remaining_allocated_paise = serializers.IntegerField(read_only=True)
    cash_in_hand_paise = serializers.IntegerField(read_only=True)


class ResearchFundingSerializer(serializers.Serializer[Any]):
    """Read representation of a ResearchFunding allocation with computed balances."""

    id = serializers.UUIDField(read_only=True)
    research_project_id = serializers.UUIDField(read_only=True)
    funding_agency = serializers.CharField(read_only=True)
    source_type = serializers.ChoiceField(
        choices=FundingSourceType.choices, read_only=True
    )
    sanction_reference = serializers.CharField(read_only=True)
    sanctioned_date = serializers.DateField(allow_null=True, read_only=True)
    allocated_amount_paise = serializers.IntegerField(read_only=True)
    currency = serializers.CharField(read_only=True)
    status = serializers.ChoiceField(
        choices=ResearchFundingStatus.choices, read_only=True
    )
    created_at = serializers.DateTimeField(read_only=True)
    disbursed_paise = serializers.IntegerField(read_only=True)
    spent_paise = serializers.IntegerField(read_only=True)
    remaining_allocated_paise = serializers.IntegerField(read_only=True)
    cash_in_hand_paise = serializers.IntegerField(read_only=True)


class ResearchFundingCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create payload for adding a research funding grant to a scoped project."""

    funding_agency = serializers.CharField(max_length=MAX_FUNDING_AGENCY_LENGTH)
    source_type = serializers.ChoiceField(choices=FundingSourceType.choices)
    sanction_reference = serializers.CharField(
        max_length=MAX_FUNDING_REFERENCE_LENGTH,
        required=False,
        allow_blank=True,
        default="",
    )
    sanctioned_date = serializers.DateField(
        required=False, allow_null=True, default=None
    )
    allocated_amount_paise = StrictIntegerPaiseField(
        min_value=0, max_value=MAX_BIGINT_PAISE
    )
    currency = serializers.CharField(max_length=3, required=False, default="INR")
    status = serializers.ChoiceField(
        choices=[
            (ResearchFundingStatus.SANCTIONED, "Sanctioned"),
            (ResearchFundingStatus.PROPOSED, "Proposed"),
        ],
        required=False,
        default=ResearchFundingStatus.SANCTIONED,
    )

    def validate_funding_agency(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("Funding agency cannot be blank.")
        return clean

    def validate_sanction_reference(self, value: str) -> str:
        return value.strip()

    def validate_currency(self, value: str) -> str:
        clean = value.strip().upper()
        if len(clean) != 3 or not clean.isascii() or not clean.isalpha():
            raise serializers.ValidationError(
                "Currency must be a 3-letter ISO-4217 code."
            )
        return clean

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        return attrs


class FundingTransactionSerializer(serializers.Serializer[Any]):
    """Read-only representation of an immutable FundingTransaction ledger entry."""

    id = serializers.UUIDField(read_only=True)
    research_funding_id = serializers.UUIDField(read_only=True)
    transaction_type = serializers.ChoiceField(
        choices=FundingTransactionType.choices, read_only=True
    )
    budget_head = serializers.CharField(read_only=True)
    amount_paise = serializers.IntegerField(read_only=True)
    transaction_date = serializers.DateField(read_only=True)
    voucher_reference = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)
    recorded_by_membership_id = serializers.UUIDField(read_only=True)
    recorded_by_name = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class FundingTransactionCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Append-only payload for posting a disbursement, expenditure, or refund."""

    transaction_type = serializers.ChoiceField(choices=FundingTransactionType.choices)
    budget_head = serializers.CharField(max_length=MAX_FUNDING_BUDGET_HEAD_LENGTH)
    amount_paise = StrictIntegerPaiseField(min_value=1, max_value=MAX_BIGINT_PAISE)
    transaction_date = serializers.DateField()
    voucher_reference = serializers.CharField(
        max_length=MAX_FUNDING_REFERENCE_LENGTH,
        required=False,
        allow_blank=True,
        default="",
    )
    description = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_budget_head(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("Budget head cannot be blank.")
        return clean

    def validate_voucher_reference(self, value: str) -> str:
        return value.strip()

    def validate_description(self, value: str) -> str:
        return value.strip()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        return attrs


class FundingTransactionCreateResponseSerializer(FundingTransactionSerializer):
    """Created ledger entry paired with updated grant status and live balances."""

    grant_status = serializers.ChoiceField(
        choices=ResearchFundingStatus.choices, read_only=True
    )
    balance = FundingBalanceSummarySerializer(read_only=True)
    warnings = serializers.ListField(
        child=serializers.CharField(), read_only=True, default=list
    )


class StrictIntField(serializers.IntegerField):
    """Reject booleans, floats, Decimals, and numeric strings for integer inputs."""

    def to_internal_value(self, data: Any) -> int:
        if isinstance(data, bool) or not isinstance(data, int):
            self.fail("invalid")
        return super().to_internal_value(data)


class _BaseOutputVerifySerializer(serializers.Serializer[dict[str, Any]]):
    """Shared SUBMITTED -> VERIFIED | REJECTED request payload."""

    decision = serializers.ChoiceField(choices=VerificationDecision.choices)
    remarks = serializers.CharField(
        max_length=1000, required=False, allow_blank=True, default=""
    )
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        clean_decision = str(attrs.get("decision") or "").strip().upper()
        if clean_decision not in VERIFICATION_DECISION_TARGET_STATUSES:
            raise serializers.ValidationError(
                {"decision": "Decision must be VERIFIED or REJECTED."}
            )
        attrs["decision"] = clean_decision
        clean_remarks = str(attrs.get("remarks") or "").strip()
        attrs["remarks"] = clean_remarks
        if clean_decision == VerificationStatus.REJECTED and not clean_remarks:
            raise serializers.ValidationError(
                {"remarks": "Rejection remarks are required when decision is REJECTED."}
            )
        return attrs


class _BaseOutputResubmitSerializer(serializers.Serializer[dict[str, Any]]):
    """Shared REJECTED -> SUBMITTED request payload."""

    remarks = serializers.CharField(
        max_length=1000, required=False, allow_blank=True, default=""
    )
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        attrs["remarks"] = str(attrs.get("remarks") or "").strip()
        return attrs


class PublicationAuthorSerializer(serializers.Serializer[Any]):
    """Enriched ordered author row adhering to GOV-024 student PII minimization."""

    id = serializers.UUIDField(read_only=True)
    publication_id = serializers.UUIDField(read_only=True)
    author_type = serializers.ChoiceField(
        choices=[("STAFF", "Staff"), ("STUDENT", "Student"), ("EXTERNAL", "External")],
        read_only=True,
    )
    membership_id = serializers.UUIDField(allow_null=True, read_only=True)
    student_profile_id = serializers.UUIDField(allow_null=True, read_only=True)
    external_author_name = serializers.CharField(read_only=True)
    author_order = serializers.IntegerField(read_only=True)
    is_corresponding = serializers.BooleanField(read_only=True)
    display_name = serializers.CharField(read_only=True)
    designation = serializers.CharField(allow_null=True, read_only=True)
    roll_number = serializers.CharField(allow_null=True, read_only=True)
    program = serializers.CharField(allow_null=True, read_only=True)


class PublicationAuthorInputSerializer(serializers.Serializer[dict[str, Any]]):
    """Strict 3-way XOR ordered author input entry."""

    membership_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    student_profile_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    external_author_name = serializers.CharField(
        max_length=MAX_EXTERNAL_AUTHOR_NAME_LENGTH,
        required=False,
        allow_blank=True,
        default="",
    )
    author_order = StrictIntField(min_value=1)
    is_corresponding = serializers.BooleanField(required=False, default=False)

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        _reject_unexpected_mapping_keys(data, self.fields.keys())
        return cast(dict[str, Any], super().to_internal_value(data))

    def validate_external_author_name(self, value: str) -> str:
        return value.strip()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        has_member = attrs.get("membership_id") is not None
        has_student = attrs.get("student_profile_id") is not None
        has_external = bool(str(attrs.get("external_author_name") or "").strip())
        if int(has_member) + int(has_student) + int(has_external) != 1:
            raise serializers.ValidationError(
                "Provide exactly one of membership_id, student_profile_id, "
                "or non-blank external_author_name."
            )
        return attrs


def _validate_author_list_invariants(authors: list[dict[str, Any]]) -> None:
    if not authors:
        raise serializers.ValidationError(
            {"authors": "At least one author is required."}
        )
    orders: set[int] = set()
    members: set[Any] = set()
    students: set[Any] = set()
    corresponding = 0
    for item in authors:
        order = int(item["author_order"])
        if order in orders:
            raise serializers.ValidationError(
                {"authors": f"Duplicate author_order {order}."}
            )
        orders.add(order)
        if item.get("is_corresponding"):
            corresponding += 1
            if corresponding > 1:
                raise serializers.ValidationError(
                    {"authors": "At most one corresponding author is permitted."}
                )
        if item.get("membership_id") is not None:
            if item["membership_id"] in members:
                raise serializers.ValidationError(
                    {"authors": "Duplicate membership_id in authors."}
                )
            members.add(item["membership_id"])
        if item.get("student_profile_id") is not None:
            if item["student_profile_id"] in students:
                raise serializers.ValidationError(
                    {"authors": "Duplicate student_profile_id in authors."}
                )
            students.add(item["student_profile_id"])


class PublicationSerializer(serializers.Serializer[Any]):
    """Read representation of an institutional Publication with ordered authors."""

    id = serializers.UUIDField(read_only=True)
    campus_id = serializers.UUIDField(read_only=True)
    department_id = serializers.UUIDField(read_only=True)
    research_project_id = serializers.UUIDField(allow_null=True, read_only=True)
    title = serializers.CharField(read_only=True)
    publication_type = serializers.ChoiceField(
        choices=PublicationType.choices, read_only=True
    )
    venue_name = serializers.CharField(read_only=True)
    indexing = serializers.CharField(read_only=True)
    doi = serializers.CharField(read_only=True)
    publication_year = serializers.IntegerField(read_only=True)
    published_date = serializers.DateField(allow_null=True, read_only=True)
    verification_status = serializers.ChoiceField(
        choices=VerificationStatus.choices, read_only=True
    )
    verified_by_membership_id = serializers.UUIDField(allow_null=True, read_only=True)
    verified_by_name = serializers.CharField(read_only=True)
    verified_at = serializers.DateTimeField(allow_null=True, read_only=True)
    created_by_membership_id = serializers.UUIDField(read_only=True)
    created_by_name = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    authors = PublicationAuthorSerializer(many=True, read_only=True)


class PublicationCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create payload for recording an institutional publication & ordered authors."""

    campus_id = serializers.UUIDField()
    department_id = serializers.UUIDField()
    research_project_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    title = serializers.CharField(max_length=MAX_PUBLICATION_TITLE_LENGTH)
    publication_type = serializers.ChoiceField(choices=PublicationType.choices)
    venue_name = serializers.CharField(max_length=MAX_PUBLICATION_VENUE_LENGTH)
    indexing = serializers.CharField(
        max_length=MAX_PUBLICATION_INDEXING_LENGTH,
        required=False,
        allow_blank=True,
        default="",
    )
    doi = serializers.CharField(
        max_length=MAX_PUBLICATION_DOI_LENGTH,
        required=False,
        allow_blank=True,
        default="",
    )
    publication_year = StrictIntField(
        min_value=PUBLICATION_YEAR_MIN, max_value=PUBLICATION_YEAR_MAX
    )
    published_date = serializers.DateField(
        required=False, allow_null=True, default=None
    )
    authors = PublicationAuthorInputSerializer(many=True, allow_empty=False)

    def validate_title(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("Title cannot be blank.")
        return clean

    def validate_venue_name(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("Venue name cannot be blank.")
        return clean

    def validate_indexing(self, value: str) -> str:
        return value.strip()

    def validate_doi(self, value: str) -> str:
        return value.strip()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        _validate_author_list_invariants(attrs["authors"])
        return attrs


class PublicationUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Partial update payload for SUBMITTED or REJECTED publications."""

    campus_id = serializers.UUIDField(required=False)
    department_id = serializers.UUIDField(required=False)
    research_project_id = serializers.UUIDField(required=False, allow_null=True)
    title = serializers.CharField(
        max_length=MAX_PUBLICATION_TITLE_LENGTH, required=False
    )
    publication_type = serializers.ChoiceField(
        choices=PublicationType.choices, required=False
    )
    venue_name = serializers.CharField(
        max_length=MAX_PUBLICATION_VENUE_LENGTH, required=False
    )
    indexing = serializers.CharField(
        max_length=MAX_PUBLICATION_INDEXING_LENGTH,
        required=False,
        allow_blank=True,
    )
    doi = serializers.CharField(
        max_length=MAX_PUBLICATION_DOI_LENGTH, required=False, allow_blank=True
    )
    publication_year = StrictIntField(
        min_value=PUBLICATION_YEAR_MIN, max_value=PUBLICATION_YEAR_MAX, required=False
    )
    published_date = serializers.DateField(required=False, allow_null=True)
    authors = PublicationAuthorInputSerializer(
        many=True, allow_empty=False, required=False
    )
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_title(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("Title cannot be blank.")
        return clean

    def validate_venue_name(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("Venue name cannot be blank.")
        return clean

    def validate_indexing(self, value: str) -> str:
        return value.strip()

    def validate_doi(self, value: str) -> str:
        return value.strip()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        mutable_keys = (
            "campus_id",
            "department_id",
            "research_project_id",
            "title",
            "publication_type",
            "venue_name",
            "indexing",
            "doi",
            "publication_year",
            "published_date",
            "authors",
        )
        if not any(k in attrs for k in mutable_keys):
            raise serializers.ValidationError(
                "Provide at least one publication field or authors list to update."
            )
        if "authors" in attrs:
            _validate_author_list_invariants(attrs["authors"])
        return attrs


class PublicationVerifySerializer(_BaseOutputVerifySerializer):
    """Verify or reject a SUBMITTED publication."""


class PublicationResubmitSerializer(_BaseOutputResubmitSerializer):
    """Controlled REJECTED -> SUBMITTED resubmission payload for publications."""


class PatentSerializer(serializers.Serializer[Any]):
    """Read representation of an institutional Patent record."""

    id = serializers.UUIDField(read_only=True)
    campus_id = serializers.UUIDField(read_only=True)
    department_id = serializers.UUIDField(read_only=True)
    research_project_id = serializers.UUIDField(allow_null=True, read_only=True)
    title = serializers.CharField(read_only=True)
    application_number = serializers.CharField(read_only=True)
    patent_number = serializers.CharField(read_only=True)
    jurisdiction = serializers.CharField(read_only=True)
    filing_date = serializers.DateField(read_only=True)
    grant_date = serializers.DateField(allow_null=True, read_only=True)
    status = serializers.ChoiceField(choices=PatentStatus.choices, read_only=True)
    verification_status = serializers.ChoiceField(
        choices=VerificationStatus.choices, read_only=True
    )
    lead_inventor_membership_id = serializers.UUIDField(allow_null=True, read_only=True)
    lead_inventor_name = serializers.CharField(read_only=True)
    verified_by_membership_id = serializers.UUIDField(allow_null=True, read_only=True)
    verified_by_name = serializers.CharField(read_only=True)
    verified_at = serializers.DateTimeField(allow_null=True, read_only=True)
    created_by_membership_id = serializers.UUIDField(allow_null=True, read_only=True)
    created_by_name = serializers.CharField(read_only=True)
    document_file_id = serializers.UUIDField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class PatentCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create payload for recording an institutional IP / patent filing."""

    campus_id = serializers.UUIDField()
    department_id = serializers.UUIDField()
    research_project_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    title = serializers.CharField(max_length=MAX_PATENT_TITLE_LENGTH)
    application_number = serializers.CharField(max_length=MAX_PATENT_NUMBER_LENGTH)
    patent_number = serializers.CharField(
        max_length=MAX_PATENT_NUMBER_LENGTH,
        required=False,
        allow_blank=True,
        default="",
    )
    jurisdiction = serializers.CharField(
        max_length=MAX_PATENT_JURISDICTION_LENGTH, required=False, default="IN"
    )
    filing_date = serializers.DateField()
    grant_date = serializers.DateField(required=False, allow_null=True, default=None)
    status = serializers.ChoiceField(
        choices=PatentStatus.choices, required=False, default=PatentStatus.FILED
    )
    lead_inventor_membership_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    document_file_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )

    def validate_title(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("Title cannot be blank.")
        return clean

    def validate_application_number(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("Application number cannot be blank.")
        return clean

    def validate_patent_number(self, value: str) -> str:
        return value.strip()

    def validate_jurisdiction(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("Jurisdiction cannot be blank.")
        return clean

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        grant_dt = attrs.get("grant_date")
        filing_dt = attrs.get("filing_date")
        if grant_dt is not None and filing_dt is not None and grant_dt < filing_dt:
            raise serializers.ValidationError(
                {"grant_date": "Grant date cannot precede filing date."}
            )
        return attrs


class PatentUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Partial update payload for patents (prosecution-only once VERIFIED)."""

    campus_id = serializers.UUIDField(required=False)
    department_id = serializers.UUIDField(required=False)
    research_project_id = serializers.UUIDField(required=False, allow_null=True)
    title = serializers.CharField(max_length=MAX_PATENT_TITLE_LENGTH, required=False)
    application_number = serializers.CharField(
        max_length=MAX_PATENT_NUMBER_LENGTH, required=False
    )
    patent_number = serializers.CharField(
        max_length=MAX_PATENT_NUMBER_LENGTH, required=False, allow_blank=True
    )
    jurisdiction = serializers.CharField(
        max_length=MAX_PATENT_JURISDICTION_LENGTH, required=False
    )
    filing_date = serializers.DateField(required=False)
    grant_date = serializers.DateField(required=False, allow_null=True)
    status = serializers.ChoiceField(choices=PatentStatus.choices, required=False)
    lead_inventor_membership_id = serializers.UUIDField(required=False, allow_null=True)
    document_file_id = serializers.UUIDField(required=False, allow_null=True)
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_title(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("Title cannot be blank.")
        return clean

    def validate_application_number(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("Application number cannot be blank.")
        return clean

    def validate_patent_number(self, value: str) -> str:
        return value.strip()

    def validate_jurisdiction(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("Jurisdiction cannot be blank.")
        return clean

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        mutable_keys = (
            "campus_id",
            "department_id",
            "research_project_id",
            "title",
            "application_number",
            "patent_number",
            "jurisdiction",
            "filing_date",
            "grant_date",
            "status",
            "lead_inventor_membership_id",
            "document_file_id",
        )
        if not any(k in attrs for k in mutable_keys):
            raise serializers.ValidationError(
                "Provide at least one patent field to update."
            )
        return attrs


class PatentVerifySerializer(_BaseOutputVerifySerializer):
    """Verify or reject a SUBMITTED patent record."""


class PatentResubmitSerializer(_BaseOutputResubmitSerializer):
    """Controlled REJECTED -> SUBMITTED resubmission payload for patents."""


class InnovationProjectSerializer(serializers.Serializer[Any]):
    """Read representation of 1:1 InnovationProject TRL & incubation extension."""

    id = serializers.UUIDField(read_only=True)
    research_project_id = serializers.UUIDField(read_only=True)
    problem_statement = serializers.CharField(read_only=True)
    trl_level = serializers.IntegerField(read_only=True)
    incubation_stage = serializers.ChoiceField(
        choices=IncubationStage.choices, read_only=True
    )
    target_sector = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class InnovationProjectUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Partial update payload for INNOVATION project TRL & incubation metadata."""

    trl_level = StrictIntField(
        min_value=INNOVATION_TRL_MIN, max_value=INNOVATION_TRL_MAX, required=False
    )
    incubation_stage = serializers.ChoiceField(
        choices=IncubationStage.choices, required=False
    )
    problem_statement = serializers.CharField(
        max_length=5000, required=False, allow_blank=True
    )
    target_sector = serializers.CharField(
        max_length=MAX_INNOVATION_TARGET_SECTOR_LENGTH,
        required=False,
        allow_blank=True,
    )
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_problem_statement(self, value: str) -> str:
        return value.strip()

    def validate_target_sector(self, value: str) -> str:
        return value.strip()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        mutable_keys = (
            "trl_level",
            "incubation_stage",
            "problem_statement",
            "target_sector",
        )
        if not any(k in attrs for k in mutable_keys):
            raise serializers.ValidationError(
                "Provide at least one innovation field to update."
            )
        return attrs


class PrototypeRecordSerializer(serializers.Serializer[Any]):
    """Read representation of a PrototypeRecord under an INNOVATION project."""

    id = serializers.UUIDField(read_only=True)
    research_project_id = serializers.UUIDField(read_only=True)
    name = serializers.CharField(read_only=True)
    version_label = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)
    demonstration_date = serializers.DateField(allow_null=True, read_only=True)
    status = serializers.ChoiceField(choices=PrototypeStatus.choices, read_only=True)
    photo_file_id = serializers.UUIDField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class PrototypeRecordCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create payload for recording a prototype build on an INNOVATION project."""

    name = serializers.CharField(max_length=MAX_PROTOTYPE_NAME_LENGTH)
    version_label = serializers.CharField(
        max_length=MAX_PROTOTYPE_VERSION_LABEL_LENGTH,
        required=False,
        default="v1.0",
    )
    description = serializers.CharField(
        max_length=5000, required=False, allow_blank=True, default=""
    )
    demonstration_date = serializers.DateField(
        required=False, allow_null=True, default=None
    )
    status = serializers.ChoiceField(
        choices=PrototypeStatus.choices,
        required=False,
        default=PrototypeStatus.IN_BUILD,
    )
    photo_file_id = serializers.UUIDField(required=False, allow_null=True, default=None)

    def validate_name(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("Prototype name cannot be blank.")
        return clean

    def validate_version_label(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("version_label cannot be blank.")
        return clean

    def validate_description(self, value: str) -> str:
        return value.strip()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        return attrs


class PrototypeRecordUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Partial update payload for a PrototypeRecord."""

    name = serializers.CharField(max_length=MAX_PROTOTYPE_NAME_LENGTH, required=False)
    version_label = serializers.CharField(
        max_length=MAX_PROTOTYPE_VERSION_LABEL_LENGTH, required=False
    )
    description = serializers.CharField(
        max_length=5000, required=False, allow_blank=True
    )
    demonstration_date = serializers.DateField(required=False, allow_null=True)
    status = serializers.ChoiceField(choices=PrototypeStatus.choices, required=False)
    photo_file_id = serializers.UUIDField(required=False, allow_null=True)
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate_name(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("Prototype name cannot be blank.")
        return clean

    def validate_version_label(self, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise serializers.ValidationError("version_label cannot be blank.")
        return clean

    def validate_description(self, value: str) -> str:
        return value.strip()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        mutable_keys = (
            "name",
            "version_label",
            "description",
            "demonstration_date",
            "status",
            "photo_file_id",
        )
        if not any(k in attrs for k in mutable_keys):
            raise serializers.ValidationError(
                "Provide at least one prototype field to update."
            )
        return attrs


# ---------------------------------------------------------------------------
# M5.7: Faculty Profiles, Student Profiles, Scoped Members, Projects, Dashboard
# ---------------------------------------------------------------------------


_RESTRICTED_STUDENT_CONTACT_FIELDS: Final[tuple[str, ...]] = ("email", "phone")
_RESTRICTED_STUDENT_CONTACT_MSG = (
    "Student email and phone collection is disabled until GOV-024 legal review "
    "completes."
)


def _reject_restricted_student_contact_fields(raw_data: Any) -> None:
    if not isinstance(raw_data, Mapping):
        return
    errors = {
        key: _RESTRICTED_STUDENT_CONTACT_MSG
        for key in _RESTRICTED_STUDENT_CONTACT_FIELDS
        if key in raw_data
    }
    if errors:
        raise serializers.ValidationError(errors)


class FacultyProjectBriefSerializer(serializers.Serializer[Any]):
    """Scoped ResearchProject summary nested inside FacultyProfile detail."""

    id = serializers.UUIDField(read_only=True)
    project_code = serializers.CharField(read_only=True)
    title = serializers.CharField(read_only=True)
    project_type = serializers.ChoiceField(
        choices=ResearchProjectType.choices, read_only=True
    )
    status = serializers.ChoiceField(
        choices=ResearchProjectStatus.choices, read_only=True
    )
    roles = serializers.ListField(child=serializers.CharField(), read_only=True)


class FacultyProfileSummarySerializer(serializers.Serializer[Any]):
    """Enriched read representation of a FacultyProfile without PII."""

    id = serializers.UUIDField(source="profile.id", read_only=True)
    membership_id = serializers.UUIDField(
        source="profile.membership_id", read_only=True
    )
    full_name = serializers.CharField(read_only=True)
    employee_code = serializers.CharField(read_only=True)
    campus_id = serializers.UUIDField(source="profile.campus_id", read_only=True)
    department_id = serializers.UUIDField(
        source="profile.department_id", read_only=True
    )
    designation = serializers.CharField(source="profile.designation", read_only=True)
    highest_qualification = serializers.CharField(
        source="profile.highest_qualification", read_only=True
    )
    research_areas = serializers.ListField(
        child=serializers.CharField(), source="profile.research_areas", read_only=True
    )
    orcid_id = serializers.CharField(source="profile.orcid_id", read_only=True)
    scopus_id = serializers.CharField(source="profile.scopus_id", read_only=True)
    google_scholar_url = serializers.CharField(
        source="profile.google_scholar_url", read_only=True
    )
    bio = serializers.CharField(source="profile.bio", read_only=True)
    created_at = serializers.DateTimeField(source="profile.created_at", read_only=True)
    updated_at = serializers.DateTimeField(source="profile.updated_at", read_only=True)


class FacultyProfileAggregatedSerializer(FacultyProfileSummarySerializer):
    """Detailed FacultyProfile joined with scoped projects and output counts."""

    projects = FacultyProjectBriefSerializer(many=True, read_only=True)
    active_projects_count = serializers.IntegerField(read_only=True)
    completed_projects_count = serializers.IntegerField(read_only=True)
    verified_publications_count = serializers.IntegerField(read_only=True)
    submitted_publications_count = serializers.IntegerField(read_only=True)
    verified_patents_count = serializers.IntegerField(read_only=True)
    granted_patents_count = serializers.IntegerField(read_only=True)


class FacultyProfileCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create payload for linking a 1:1 FacultyProfile to an active membership."""

    membership_id = serializers.UUIDField()
    department_id = serializers.UUIDField()
    campus_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    designation = serializers.CharField(
        max_length=100, required=False, allow_blank=True, default=""
    )
    highest_qualification = serializers.CharField(
        max_length=120, required=False, allow_blank=True, default=""
    )
    research_areas = serializers.ListField(
        child=serializers.CharField(max_length=80, allow_blank=True),
        required=False,
        default=list,
    )
    orcid_id = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default=""
    )
    scopus_id = serializers.CharField(
        max_length=32, required=False, allow_blank=True, default=""
    )
    google_scholar_url = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )
    bio = serializers.CharField(
        max_length=4000, required=False, allow_blank=True, default=""
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        return attrs


class FacultyProfileUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Partial update payload for an existing FacultyProfile."""

    department_id = serializers.UUIDField(required=False)
    campus_id = serializers.UUIDField(required=False, allow_null=True)
    designation = serializers.CharField(
        max_length=100, required=False, allow_blank=True
    )
    highest_qualification = serializers.CharField(
        max_length=120, required=False, allow_blank=True
    )
    research_areas = serializers.ListField(
        child=serializers.CharField(max_length=80, allow_blank=True), required=False
    )
    orcid_id = serializers.CharField(max_length=64, required=False, allow_blank=True)
    scopus_id = serializers.CharField(max_length=32, required=False, allow_blank=True)
    google_scholar_url = serializers.CharField(
        max_length=255, required=False, allow_blank=True
    )
    bio = serializers.CharField(max_length=4000, required=False, allow_blank=True)
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        mutable_keys = (
            "department_id",
            "campus_id",
            "designation",
            "highest_qualification",
            "research_areas",
            "orcid_id",
            "scopus_id",
            "google_scholar_url",
            "bio",
        )
        if not any(k in attrs for k in mutable_keys):
            raise serializers.ValidationError(
                "Provide at least one faculty profile field to update."
            )
        return attrs


class StudentParticipationBriefSerializer(serializers.Serializer[Any]):
    """Scoped ResearchProject participation entry on StudentProfile detail."""

    project_id = serializers.UUIDField(read_only=True)
    project_code = serializers.CharField(read_only=True)
    title = serializers.CharField(read_only=True)
    project_type = serializers.ChoiceField(
        choices=ResearchProjectType.choices, read_only=True
    )
    project_status = serializers.ChoiceField(
        choices=ResearchProjectStatus.choices, read_only=True
    )
    member_role = serializers.ChoiceField(
        choices=ProjectMemberRole.choices, read_only=True
    )
    joined_at = serializers.DateField(read_only=True)
    is_active = serializers.BooleanField(read_only=True)
    primary_guide_name = serializers.CharField(allow_null=True, read_only=True)


class StudentProfileSerializer(serializers.Serializer[Any]):
    """Read allowlist for StudentProfile omitting contact PII per PO-M57-03."""

    id = serializers.UUIDField(read_only=True)
    campus_id = serializers.UUIDField(read_only=True)
    department_id = serializers.UUIDField(read_only=True)
    membership_id = serializers.UUIDField(allow_null=True, read_only=True)
    roll_number = serializers.CharField(read_only=True)
    full_name = serializers.CharField(read_only=True)
    program = serializers.CharField(read_only=True)
    current_semester = serializers.IntegerField(allow_null=True, read_only=True)
    graduation_year = serializers.IntegerField(allow_null=True, read_only=True)
    status = serializers.ChoiceField(
        choices=StudentProfileStatus.choices, read_only=True
    )
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class StudentProfileDetailSerializer(serializers.Serializer[Any]):
    """Detailed StudentProfile with scoped project participations (0 contact PII)."""

    id = serializers.UUIDField(source="student.id", read_only=True)
    campus_id = serializers.UUIDField(source="student.campus_id", read_only=True)
    department_id = serializers.UUIDField(
        source="student.department_id", read_only=True
    )
    membership_id = serializers.UUIDField(
        source="student.membership_id", allow_null=True, read_only=True
    )
    roll_number = serializers.CharField(source="student.roll_number", read_only=True)
    full_name = serializers.CharField(source="student.full_name", read_only=True)
    program = serializers.CharField(source="student.program", read_only=True)
    current_semester = serializers.IntegerField(
        source="student.current_semester", allow_null=True, read_only=True
    )
    graduation_year = serializers.IntegerField(
        source="student.graduation_year", allow_null=True, read_only=True
    )
    status = serializers.ChoiceField(
        choices=StudentProfileStatus.choices, source="student.status", read_only=True
    )
    created_at = serializers.DateTimeField(source="student.created_at", read_only=True)
    updated_at = serializers.DateTimeField(source="student.updated_at", read_only=True)
    project_participations = StudentParticipationBriefSerializer(
        many=True, read_only=True
    )


class StudentProfileCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create payload for non-login student profiles rejecting email/phone (Gate #1)."""

    department_id = serializers.UUIDField()
    campus_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    roll_number = serializers.CharField(max_length=64)
    full_name = serializers.CharField(max_length=150)
    program = serializers.CharField(
        max_length=100, required=False, allow_blank=True, default=""
    )
    current_semester = StrictIntField(
        min_value=1, required=False, allow_null=True, default=None
    )
    graduation_year = StrictIntField(
        min_value=1950, max_value=2100, required=False, allow_null=True, default=None
    )
    status = serializers.ChoiceField(
        choices=StudentProfileStatus.choices,
        required=False,
        default=StudentProfileStatus.ACTIVE,
    )

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        _reject_restricted_student_contact_fields(data)
        return cast(dict[str, Any], super().to_internal_value(data))

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_restricted_student_contact_fields(getattr(self, "initial_data", None))
        _reject_unexpected_fields(self)
        return attrs


class StudentProfileUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Partial update payload for StudentProfile rejecting email/phone (Gate #1)."""

    campus_id = serializers.UUIDField(required=False, allow_null=True)
    department_id = serializers.UUIDField(required=False)
    roll_number = serializers.CharField(max_length=64, required=False)
    full_name = serializers.CharField(max_length=150, required=False)
    program = serializers.CharField(max_length=100, required=False, allow_blank=True)
    current_semester = StrictIntField(min_value=1, required=False, allow_null=True)
    graduation_year = StrictIntField(
        min_value=1950, max_value=2100, required=False, allow_null=True
    )
    status = serializers.ChoiceField(
        choices=StudentProfileStatus.choices, required=False
    )
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        _reject_restricted_student_contact_fields(data)
        return cast(dict[str, Any], super().to_internal_value(data))

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_restricted_student_contact_fields(getattr(self, "initial_data", None))
        _reject_unexpected_fields(self)
        mutable_keys = (
            "campus_id",
            "department_id",
            "roll_number",
            "full_name",
            "program",
            "current_semester",
            "graduation_year",
            "status",
        )
        if not any(k in attrs for k in mutable_keys):
            raise serializers.ValidationError(
                "Provide at least one student profile field to update."
            )
        return attrs


class ResearchOpsMemberCandidateSerializer(serializers.Serializer[Any]):
    """Minimum staff membership projection returned by /researchops/members/."""

    id = serializers.UUIDField(read_only=True)
    full_name = serializers.CharField(read_only=True)
    employee_code = serializers.CharField(read_only=True)
    primary_campus_id = serializers.UUIDField(allow_null=True, read_only=True)
    primary_department_id = serializers.UUIDField(allow_null=True, read_only=True)
    has_faculty_profile = serializers.BooleanField(read_only=True)


class InnovationProjectNestedInputSerializer(serializers.Serializer[dict[str, Any]]):
    """Nested 1:1 Innovation metadata accepted on INNOVATION project creation."""

    problem_statement = serializers.CharField(
        max_length=5000, required=False, allow_blank=True, default=""
    )
    trl_level = StrictIntField(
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

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        return attrs


class ProjectStatusHistoryEntrySerializer(serializers.Serializer[Any]):
    """Append-only ResearchProject status transition entry with actor name."""

    id = serializers.UUIDField(read_only=True)
    from_status = serializers.ChoiceField(
        choices=ResearchProjectStatus.choices, allow_null=True, read_only=True
    )
    to_status = serializers.ChoiceField(
        choices=ResearchProjectStatus.choices, read_only=True
    )
    changed_by_membership_id = serializers.UUIDField(read_only=True)
    changed_by_name = serializers.CharField(read_only=True)
    remarks = serializers.CharField(read_only=True)
    changed_at = serializers.DateTimeField(read_only=True)


class ResearchProjectSummarySerializer(serializers.Serializer[Any]):
    """Enriched unified ResearchProject payload for list/create/patch responses."""

    id = serializers.UUIDField(source="project.id", read_only=True)
    campus_id = serializers.UUIDField(source="project.campus_id", read_only=True)
    department_id = serializers.UUIDField(
        source="project.department_id", read_only=True
    )
    project_code = serializers.CharField(source="project.project_code", read_only=True)
    title = serializers.CharField(source="project.title", read_only=True)
    description = serializers.CharField(source="project.description", read_only=True)
    project_type = serializers.ChoiceField(
        choices=ResearchProjectType.choices,
        source="project.project_type",
        read_only=True,
    )
    principal_investigator_id = serializers.UUIDField(
        source="project.principal_investigator_id", allow_null=True, read_only=True
    )
    principal_investigator_name = serializers.CharField(allow_null=True, read_only=True)
    created_by_membership_id = serializers.UUIDField(
        source="project.created_by_membership_id", read_only=True
    )
    created_by_name = serializers.CharField(read_only=True)
    primary_guide_name = serializers.CharField(allow_null=True, read_only=True)
    start_date = serializers.DateField(
        source="project.start_date", allow_null=True, read_only=True
    )
    expected_end_date = serializers.DateField(
        source="project.expected_end_date", allow_null=True, read_only=True
    )
    actual_end_date = serializers.DateField(
        source="project.actual_end_date", allow_null=True, read_only=True
    )
    status = serializers.ChoiceField(
        choices=ResearchProjectStatus.choices, source="project.status", read_only=True
    )
    outcome_summary = serializers.CharField(
        source="project.outcome_summary", read_only=True
    )
    active_members_count = serializers.IntegerField(read_only=True)
    active_guides_count = serializers.IntegerField(read_only=True)
    milestones_count = serializers.IntegerField(read_only=True)
    funding_grants_count = serializers.IntegerField(read_only=True)
    documents_count = serializers.IntegerField(read_only=True)
    created_at = serializers.DateTimeField(source="project.created_at", read_only=True)
    updated_at = serializers.DateTimeField(source="project.updated_at", read_only=True)


class ResearchProjectDetailSerializer(serializers.Serializer[Any]):
    """Full unified ResearchProject detail including innovation profile & history."""

    id = serializers.UUIDField(source="summary.project.id", read_only=True)
    campus_id = serializers.UUIDField(
        source="summary.project.campus_id", read_only=True
    )
    department_id = serializers.UUIDField(
        source="summary.project.department_id", read_only=True
    )
    project_code = serializers.CharField(
        source="summary.project.project_code", read_only=True
    )
    title = serializers.CharField(source="summary.project.title", read_only=True)
    description = serializers.CharField(
        source="summary.project.description", read_only=True
    )
    project_type = serializers.ChoiceField(
        choices=ResearchProjectType.choices,
        source="summary.project.project_type",
        read_only=True,
    )
    principal_investigator_id = serializers.UUIDField(
        source="summary.project.principal_investigator_id",
        allow_null=True,
        read_only=True,
    )
    principal_investigator_name = serializers.CharField(
        source="summary.principal_investigator_name", allow_null=True, read_only=True
    )
    created_by_membership_id = serializers.UUIDField(
        source="summary.project.created_by_membership_id", read_only=True
    )
    created_by_name = serializers.CharField(
        source="summary.created_by_name", read_only=True
    )
    primary_guide_name = serializers.CharField(
        source="summary.primary_guide_name", allow_null=True, read_only=True
    )
    start_date = serializers.DateField(
        source="summary.project.start_date", allow_null=True, read_only=True
    )
    expected_end_date = serializers.DateField(
        source="summary.project.expected_end_date", allow_null=True, read_only=True
    )
    actual_end_date = serializers.DateField(
        source="summary.project.actual_end_date", allow_null=True, read_only=True
    )
    status = serializers.ChoiceField(
        choices=ResearchProjectStatus.choices,
        source="summary.project.status",
        read_only=True,
    )
    outcome_summary = serializers.CharField(
        source="summary.project.outcome_summary", read_only=True
    )
    active_members_count = serializers.IntegerField(
        source="summary.active_members_count", read_only=True
    )
    active_guides_count = serializers.IntegerField(
        source="summary.active_guides_count", read_only=True
    )
    milestones_count = serializers.IntegerField(
        source="summary.milestones_count", read_only=True
    )
    funding_grants_count = serializers.IntegerField(
        source="summary.funding_grants_count", read_only=True
    )
    documents_count = serializers.IntegerField(
        source="summary.documents_count", read_only=True
    )
    created_at = serializers.DateTimeField(
        source="summary.project.created_at", read_only=True
    )
    updated_at = serializers.DateTimeField(
        source="summary.project.updated_at", read_only=True
    )
    innovation_profile = InnovationProjectSerializer(allow_null=True, read_only=True)
    status_history = ProjectStatusHistoryEntrySerializer(many=True, read_only=True)


class ResearchProjectCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create payload for unified ResearchProject creation across all 3 types."""

    project_type = serializers.ChoiceField(choices=ResearchProjectType.choices)
    department_id = serializers.UUIDField()
    campus_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    project_code = serializers.CharField(max_length=48)
    title = serializers.CharField(max_length=255)
    description = serializers.CharField(
        max_length=10000, required=False, allow_blank=True, default=""
    )
    principal_investigator_id = serializers.UUIDField(
        required=False, allow_null=True, default=None
    )
    start_date = serializers.DateField(required=False, allow_null=True, default=None)
    expected_end_date = serializers.DateField(
        required=False, allow_null=True, default=None
    )
    status = serializers.ChoiceField(
        choices=ResearchProjectStatus.choices,
        required=False,
        default=ResearchProjectStatus.DRAFT,
    )
    remarks = serializers.CharField(
        max_length=1000, required=False, allow_blank=True, default=""
    )
    innovation = InnovationProjectNestedInputSerializer(
        required=False, allow_null=True, default=None
    )

    def validate_status(self, value: str) -> str:
        if value not in PROJECT_INITIAL_ALLOWED_STATUSES:
            raise serializers.ValidationError(
                "Initial project status on creation must be "
                "DRAFT, PROPOSED, or IN_PROGRESS."
            )
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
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
        if (
            attrs.get("innovation") is not None
            and attrs.get("project_type") != ResearchProjectType.INNOVATION
        ):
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


class ResearchProjectUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Atomic partial update and/or lifecycle transition payload for ResearchProject."""

    title = serializers.CharField(max_length=255, required=False)
    description = serializers.CharField(
        max_length=10000, required=False, allow_blank=True
    )
    principal_investigator_id = serializers.UUIDField(required=False, allow_null=True)
    start_date = serializers.DateField(required=False, allow_null=True)
    expected_end_date = serializers.DateField(required=False, allow_null=True)
    outcome_summary = serializers.CharField(
        max_length=10000, required=False, allow_blank=True
    )
    status = serializers.ChoiceField(
        choices=ResearchProjectStatus.choices, required=False
    )
    remarks = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    actual_end_date = serializers.DateField(required=False, allow_null=True)
    expected_updated_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_unexpected_fields(self)
        mutable_keys = (
            "title",
            "description",
            "principal_investigator_id",
            "start_date",
            "expected_end_date",
            "outcome_summary",
            "status",
        )
        has_status = "status" in attrs
        if not has_status:
            if attrs.get("actual_end_date") is not None:
                raise serializers.ValidationError(
                    {"actual_end_date": "actual_end_date requires a status transition."}
                )
            if str(attrs.get("remarks", "") or "").strip():
                raise serializers.ValidationError(
                    {
                        "remarks": (
                            "remarks may only be supplied with a status transition."
                        )
                    }
                )
        if not any(k in attrs for k in mutable_keys):
            raise serializers.ValidationError(
                "Provide at least one project field or status to update."
            )
        return attrs


class ResearchOpsDashboardFiltersSerializer(serializers.Serializer[Any]):
    """Resolved ResearchOps dashboard query filter metadata."""

    campus_id = serializers.UUIDField(allow_null=True)
    department_id = serializers.UUIDField(allow_null=True)
    project_type = serializers.ChoiceField(
        choices=ResearchProjectType.choices, allow_null=True
    )
    date_from = serializers.DateField(allow_null=True)
    date_to = serializers.DateField(allow_null=True)
    currency = serializers.CharField()
    scope_level = serializers.ChoiceField(choices=ScopeLevel.choices)


class ResearchOpsDashboardProjectsByTypeSerializer(serializers.Serializer[Any]):
    """Non-draft ResearchProject counts broken down by project_type."""

    faculty_research = serializers.IntegerField()
    student_project = serializers.IntegerField()
    innovation = serializers.IntegerField()


class ResearchOpsDashboardFundingSerializer(serializers.Serializer[Any]):
    """Integer-paise ResearchOps grant and ledger totals for selected currency."""

    currency = serializers.CharField()
    allocated_amount_paise = serializers.IntegerField()
    disbursed_paise = serializers.IntegerField()
    spent_paise = serializers.IntegerField()
    remaining_allocated_paise = serializers.IntegerField()
    cash_in_hand_paise = serializers.IntegerField()
    utilization_percent = serializers.DecimalField(max_digits=10, decimal_places=2)


class ResearchOpsDashboardPublicationsSerializer(serializers.Serializer[Any]):
    """Scoped ResearchOps verified & pending publications metrics."""

    verified_count = serializers.IntegerField()
    submitted_pending_count = serializers.IntegerField()


class ResearchOpsDashboardPatentsByStatusSerializer(serializers.Serializer[Any]):
    """Verified patent counts broken down by prosecution status."""

    FILED = serializers.IntegerField()
    PUBLISHED = serializers.IntegerField()
    EXAMINATION = serializers.IntegerField()
    GRANTED = serializers.IntegerField()
    ABANDONED = serializers.IntegerField()
    REJECTED = serializers.IntegerField()


class ResearchOpsDashboardPatentsSerializer(serializers.Serializer[Any]):
    """Scoped verified patents & verification queue counts."""

    verified_total_count = serializers.IntegerField()
    verified_by_status = ResearchOpsDashboardPatentsByStatusSerializer()
    submitted_pending_count = serializers.IntegerField()


class ResearchOpsDashboardPrototypesSerializer(serializers.Serializer[Any]):
    """Scoped prototype counts by build/test/demonstration stage."""

    total = serializers.IntegerField()
    in_build = serializers.IntegerField()
    tested = serializers.IntegerField()
    demonstrated = serializers.IntegerField()


class ResearchOpsDashboardMetricsSerializer(serializers.Serializer[Any]):
    """Canonical 11 ResearchOps KPI metrics backing the 13 dashboard cards."""

    total_non_draft_projects = serializers.IntegerField()
    active_projects_count = serializers.IntegerField()
    completed_projects_count = serializers.IntegerField()
    project_completion_rate_percent = serializers.DecimalField(
        max_digits=10, decimal_places=2
    )
    projects_by_type = ResearchOpsDashboardProjectsByTypeSerializer()
    overdue_milestones_count = serializers.IntegerField()
    open_pending_milestones_count = serializers.IntegerField()
    delayed_projects_count = serializers.IntegerField()
    faculty_participation_count = serializers.IntegerField()
    student_participation_count = serializers.IntegerField()
    funding = ResearchOpsDashboardFundingSerializer()
    publications = ResearchOpsDashboardPublicationsSerializer()
    patents = ResearchOpsDashboardPatentsSerializer()
    prototypes = ResearchOpsDashboardPrototypesSerializer()
    completed_project_outcomes_count = serializers.IntegerField()


class ResearchOpsDashboardResponseSerializer(serializers.Serializer[Any]):
    """M5.7 ResearchOps KPI dashboard response envelope."""

    as_of_date = serializers.DateField()
    filters = ResearchOpsDashboardFiltersSerializer()
    metrics = ResearchOpsDashboardMetricsSerializer()
