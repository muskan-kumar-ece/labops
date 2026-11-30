"""URL routing for /api/v1/notifications/ alerts and user preferences."""

from __future__ import annotations

from django.urls import path

from apps.notifications.views import (
    NotificationListView,
    NotificationMarkAllReadView,
    NotificationMarkReadView,
    NotificationPreferencesView,
)

urlpatterns = [
    path("", NotificationListView.as_view(), name="notifications-list"),
    path(
        "<uuid:notification_id>/read/",
        NotificationMarkReadView.as_view(),
        name="notifications-mark-read",
    ),
    path(
        "read-all/",
        NotificationMarkAllReadView.as_view(),
        name="notifications-mark-all-read",
    ),
    path(
        "preferences/",
        NotificationPreferencesView.as_view(),
        name="notifications-preferences",
    ),
]
