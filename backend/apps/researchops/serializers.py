"""DRF serializers for ResearchOps M5.3 team, guide, and document APIs."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.researchops.enums import (
    GuideRole,
    ProjectDocumentType,
    ProjectMemberRole,
)
from apps.researchops.services import MAX_PROJECT_DOCUMENT_TITLE_LENGTH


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
