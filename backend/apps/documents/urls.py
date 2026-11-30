"""URL routing for /api/v1/documents/ private object storage APIs."""

from __future__ import annotations

from django.urls import path

from apps.documents.views import (
    DocumentConfirmView,
    DocumentDownloadUrlView,
    DocumentUploadUrlView,
)

urlpatterns = [
    path(
        "upload-url/",
        DocumentUploadUrlView.as_view(),
        name="documents-upload-url",
    ),
    path(
        "<uuid:file_id>/confirm/",
        DocumentConfirmView.as_view(),
        name="documents-confirm",
    ),
    path(
        "<uuid:file_id>/download-url/",
        DocumentDownloadUrlView.as_view(),
        name="documents-download-url",
    ),
]
