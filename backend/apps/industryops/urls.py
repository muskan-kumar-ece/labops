"""URL routing for IndustryOps endpoints under /api/v1/industryops/."""

from __future__ import annotations

from django.urls import path

from apps.industryops.views import (
    CompanyContactDetailView,
    CompanyContactListCreateView,
    CompanyDetailView,
    CompanyDocumentDownloadUrlView,
    CompanyDocumentListAttachView,
    CompanyDocumentUploadUrlView,
    CompanyInteractionListCreateView,
    CompanyListCreateView,
    CompanyQuotaView,
    IndustryOpsMemberCandidateListView,
)

urlpatterns = [
    path(
        "members/",
        IndustryOpsMemberCandidateListView.as_view(),
        name="industryops-members",
    ),
    path(
        "companies/",
        CompanyListCreateView.as_view(),
        name="industryops-companies",
    ),
    path(
        "companies/quota/",
        CompanyQuotaView.as_view(),
        name="industryops-company-quota",
    ),
    path(
        "companies/<uuid:company_id>/",
        CompanyDetailView.as_view(),
        name="industryops-company-detail",
    ),
    path(
        "companies/<uuid:company_id>/contacts/",
        CompanyContactListCreateView.as_view(),
        name="industryops-company-contacts",
    ),
    path(
        "companies/<uuid:company_id>/contacts/<uuid:contact_id>/",
        CompanyContactDetailView.as_view(),
        name="industryops-company-contact-detail",
    ),
    path(
        "companies/<uuid:company_id>/interactions/",
        CompanyInteractionListCreateView.as_view(),
        name="industryops-company-interactions",
    ),
    path(
        "companies/<uuid:company_id>/documents/",
        CompanyDocumentListAttachView.as_view(),
        name="industryops-company-documents",
    ),
    path(
        "companies/<uuid:company_id>/documents/upload-url/",
        CompanyDocumentUploadUrlView.as_view(),
        name="industryops-company-document-upload-url",
    ),
    path(
        "companies/<uuid:company_id>/documents/<uuid:document_id>/download-url/",
        CompanyDocumentDownloadUrlView.as_view(),
        name="industryops-company-document-download-url",
    ),
]
