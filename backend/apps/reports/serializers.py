"""DRF serializers for /api/v1/organization/exports/ endpoints."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.reports.models import DataExport, ExportFormat, ExportType


class DataExportSerializer(serializers.ModelSerializer[DataExport]):
    """Institutional data export job representation."""

    class Meta:
        model = DataExport
        fields = [
            "id",
            "tenant_id",
            "export_type",
            "export_format",
            "filters_applied",
            "requested_by_membership_id",
            "file_record_id",
            "status",
            "expires_at",
            "created_at",
            "completed_at",
        ]
        read_only_fields = fields


class DataExportCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Queue a new institutional export archive."""

    export_type = serializers.ChoiceField(choices=ExportType.choices)
    export_format = serializers.ChoiceField(
        choices=ExportFormat.choices, required=False, allow_null=True
    )
    filters_applied = serializers.DictField(required=False, default=dict)


class DataExportDownloadSerializer(serializers.Serializer[dict[str, Any]]):
    """Short-lived signed S3 download URL response for completed exports."""

    export_id = serializers.UUIDField()
    file_record_id = serializers.UUIDField()
    original_filename = serializers.CharField()
    download_url = serializers.URLField()
    expires_in = serializers.IntegerField()
