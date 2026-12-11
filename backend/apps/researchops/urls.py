"""URL routing for ResearchOps endpoints under /api/v1/researchops/."""

from __future__ import annotations

from django.urls import path

from apps.researchops.views import (
    FundingTransactionListCreateView,
    ProjectDocumentDetailView,
    ProjectDocumentDownloadUrlView,
    ProjectDocumentListAttachView,
    ProjectDocumentUploadUrlView,
    ProjectFundingListCreateView,
    ProjectGuideDetailView,
    ProjectGuideListAssignView,
    ProjectMemberDetailView,
    ProjectMemberListCreateView,
    ProjectMilestoneDetailView,
    ProjectMilestoneListCreateView,
)

urlpatterns = [
    path(
        "projects/<uuid:project_id>/members/",
        ProjectMemberListCreateView.as_view(),
        name="researchops-project-members",
    ),
    path(
        "projects/<uuid:project_id>/members/<uuid:member_id>/",
        ProjectMemberDetailView.as_view(),
        name="researchops-project-member-detail",
    ),
    path(
        "projects/<uuid:project_id>/guides/",
        ProjectGuideListAssignView.as_view(),
        name="researchops-project-guides",
    ),
    path(
        "projects/<uuid:project_id>/guides/<uuid:guide_id>/",
        ProjectGuideDetailView.as_view(),
        name="researchops-project-guide-detail",
    ),
    path(
        "projects/<uuid:project_id>/milestones/",
        ProjectMilestoneListCreateView.as_view(),
        name="researchops-project-milestones",
    ),
    path(
        "projects/<uuid:project_id>/milestones/<uuid:milestone_id>/",
        ProjectMilestoneDetailView.as_view(),
        name="researchops-project-milestone-detail",
    ),
    path(
        "projects/<uuid:project_id>/documents/",
        ProjectDocumentListAttachView.as_view(),
        name="researchops-project-documents",
    ),
    path(
        "projects/<uuid:project_id>/documents/upload-url/",
        ProjectDocumentUploadUrlView.as_view(),
        name="researchops-project-documents-upload-url",
    ),
    path(
        "projects/<uuid:project_id>/documents/<uuid:document_id>/",
        ProjectDocumentDetailView.as_view(),
        name="researchops-project-document-detail",
    ),
    path(
        "projects/<uuid:project_id>/documents/<uuid:document_id>/download-url/",
        ProjectDocumentDownloadUrlView.as_view(),
        name="researchops-project-document-download-url",
    ),
    path(
        "projects/<uuid:project_id>/funding/",
        ProjectFundingListCreateView.as_view(),
        name="researchops-project-funding",
    ),
    path(
        "funding/<uuid:funding_id>/transactions/",
        FundingTransactionListCreateView.as_view(),
        name="researchops-funding-transactions",
    ),
]
