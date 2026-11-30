"""DRF serializers for private S3 document presign, confirm, and download APIs."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.documents.models import DocumentModule, FileRecord


class UploadUrlRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for POST /api/v1/documents/upload-url/ (API_SPECIFICATION §3.2)."""

    original_filename = serializers.CharField(max_length=255)
    mime_type = serializers.CharField(max_length=120)
    size_bytes = serializers.IntegerField(min_value=1)
    module = serializers.ChoiceField(choices=DocumentModule.choices)
    resource_type = serializers.CharField(max_length=48)
    resource_id = serializers.UUIDField(required=False, allow_null=True)


class UploadUrlResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """Response payload returning FileRecord ID and presigned S3 upload target."""

    file_record_id = serializers.UUIDField()
    upload_url = serializers.URLField()
    headers = serializers.DictField(child=serializers.CharField())
    expires_in = serializers.IntegerField()
    s3_key = serializers.CharField()


class FileRecordSerializer(serializers.ModelSerializer[FileRecord]):
    """Read-only representation of a persisted FileRecord metadata row."""

    class Meta:
        model = FileRecord
        fields = (
            "id",
            "tenant_id",
            "module",
            "original_filename",
            "s3_key",
            "mime_type",
            "size_bytes",
            "sha256_checksum",
            "upload_status",
            "scan_status",
            "uploaded_by_membership_id",
            "created_at",
        )
        read_only_fields = fields


class DownloadUrlResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """Response payload returning short-lived signed download URL (60-300s)."""

    file_record_id = serializers.UUIDField()
    original_filename = serializers.CharField()
    mime_type = serializers.CharField()
    size_bytes = serializers.IntegerField()
    download_url = serializers.URLField()
    expires_in = serializers.IntegerField()
