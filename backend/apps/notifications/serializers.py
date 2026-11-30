"""DRF serializers for /api/v1/notifications/ alerts and preferences."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.notifications.models import Notification, NotificationCategory


class NotificationSerializer(serializers.ModelSerializer[Notification]):
    """In-app notification alert item."""

    class Meta:
        model = Notification
        fields = [
            "id",
            "tenant_id",
            "recipient_membership_id",
            "event_type",
            "channel",
            "title",
            "body",
            "action_url",
            "is_read",
            "read_at",
            "delivery_status",
            "created_at",
        ]
        read_only_fields = fields


class NotificationPreferenceItemSerializer(serializers.Serializer[dict[str, Any]]):
    """Per-category preference entry (with immutability hint)."""

    event_category = serializers.ChoiceField(choices=NotificationCategory.choices)
    in_app_enabled = serializers.BooleanField()
    email_enabled = serializers.BooleanField()
    is_mutable = serializers.BooleanField(read_only=True, required=False)

    def get_fields(self) -> dict[str, serializers.Field[Any, Any, Any, Any]]:
        """Attach `label` field without shadowing DRF `Field.label`."""
        fields = super().get_fields()
        fields["label"] = serializers.CharField(read_only=True, required=False)
        return fields


class NotificationPreferencesUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Bulk update & response payload for /api/v1/notifications/preferences/."""

    preferences = NotificationPreferenceItemSerializer(many=True)


class NotificationMarkAllReadResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """Response payload for POST /api/v1/notifications/read-all/."""

    updated_count = serializers.IntegerField()


class PaginatedNotificationListResponseSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Paginated notification inbox response payload including unread_count."""

    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True, required=False)
    previous = serializers.URLField(allow_null=True, required=False)
    unread_count = serializers.IntegerField()
    results = NotificationSerializer(many=True)
