"""URL routing for /api/v1/organization/exports/ institutional export APIs."""

from __future__ import annotations

from django.urls import path

from apps.reports.views import DataExportDownloadView, DataExportListCreateView

urlpatterns = [
    path("", DataExportListCreateView.as_view(), name="organization-exports"),
    path(
        "<uuid:export_id>/download/",
        DataExportDownloadView.as_view(),
        name="organization-export-download",
    ),
]
