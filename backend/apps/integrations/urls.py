"""URL routing for Layer-3 cross-module integrations under /api/v1/integrations/."""

from __future__ import annotations

from django.urls import path

from apps.integrations.views import (
    IntegrationContractCatalogView,
    ResearchProjectIntegrationSummaryView,
)

urlpatterns = [
    path(
        "contracts/",
        IntegrationContractCatalogView.as_view(),
        name="integrations-contracts",
    ),
    path(
        "research-projects/<uuid:project_id>/summary/",
        ResearchProjectIntegrationSummaryView.as_view(),
        name="integrations-research-project-summary",
    ),
]
