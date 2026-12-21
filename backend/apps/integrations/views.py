"""DRF API views for Layer-3 cross-module integrations & public contracts."""

from __future__ import annotations

import uuid
from typing import cast

from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.request import Request
from rest_framework.response import Response

from apps.integrations.serializers import (
    IntegrationContractCatalogSerializer,
    ResearchProjectIntegrationSummarySerializer,
)
from apps.integrations.services import (
    get_research_project_integration_overview,
    list_integration_contract_catalog,
)
from apps.permissions.evaluator import (
    EvaluatedRBAC,
    TenantWorkspaceMemberRequired,
    require_tenant_permissions,
)
from apps.permissions.org_views import TenantBoundAPIView, _ctx_ids, _rbac, _scope


class IntegrationContractCatalogView(TenantBoundAPIView):
    """List Layer-3 published module contracts & active outbox consumers."""

    permission_classes = [TenantWorkspaceMemberRequired]
    serializer_class = IntegrationContractCatalogSerializer

    @extend_schema(responses={200: IntegrationContractCatalogSerializer})
    def get(self, request: Request) -> Response:
        _ = request
        payload = list_integration_contract_catalog()
        return Response(
            IntegrationContractCatalogSerializer(payload).data,
            status=200,
        )


class ResearchProjectIntegrationSummaryView(TenantBoundAPIView):
    """Read-only non-financial cross-module summary for one ResearchProject."""

    permission_classes = [
        require_tenant_permissions(read=("researchops.projects.view",)),
    ]
    serializer_class = ResearchProjectIntegrationSummarySerializer

    @extend_schema(
        responses={
            200: ResearchProjectIntegrationSummarySerializer,
            403: OpenApiResponse(
                description=(
                    "ResearchProject lies outside institutional scope or missing "
                    "researchops.projects.view."
                )
            ),
            404: OpenApiResponse(description="ResearchProject not found in tenant."),
        }
    )
    def get(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        scope = _scope(request)
        rbac = cast(EvaluatedRBAC | None, _rbac(request))
        permissions = rbac.permissions if rbac is not None else frozenset()
        summary = get_research_project_integration_overview(
            tenant_id=tenant_id,
            project_id=project_id,
            scope=scope,
            caller_permissions=permissions,
        )
        return Response(
            ResearchProjectIntegrationSummarySerializer(summary).data,
            status=200,
        )
