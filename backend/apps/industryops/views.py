"""DRF HTTP API views for IndustryOps M6.2 Company Portfolio."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date, datetime
from typing import Any, cast

from django.utils.dateparse import parse_date, parse_datetime
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.permissions import SAFE_METHODS
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.rate_limit import enforce_rate_limit, extract_client_ip
from apps.billing.services import (
    execute_idempotent_operation,
    execute_non_transactional_idempotent_operation,
)
from apps.core.exceptions import PermissionDeniedDomainError, ValidationDomainError
from apps.core.logging import get_current_request_id
from apps.core.pagination import LabOpsPagination
from apps.core.tenancy import coerce_uuid
from apps.documents.models import FileUploadStatus
from apps.documents.services import DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS
from apps.industryops.enums import (
    CollaborationOutcomeType,
    CompanyStatus,
    ExpertSessionStatus,
    IndustryVisitStatus,
    InteractionType,
    InternshipApplicationStatus,
    InternshipOpportunityStatus,
    MouStatus,
    SponsoredProjectStatus,
    StudentInternshipStatus,
)
from apps.industryops.quota_guards import get_company_quota_status
from apps.industryops.selectors import (
    enrich_collaboration_outcomes,
    enrich_companies,
    enrich_company_documents,
    enrich_company_interactions,
    enrich_company_options,
    enrich_expert_sessions,
    enrich_industryops_candidate_members,
    enrich_internship_applications,
    enrich_internship_opportunities,
    enrich_mou_status_history,
    enrich_mous,
    enrich_sponsorable_research_project_options,
    enrich_sponsored_projects,
    enrich_student_internships,
    enrich_visits,
    list_collaboration_outcomes_queryset,
    list_companies_queryset,
    list_company_contacts_queryset,
    list_company_documents_queryset,
    list_company_interactions_queryset,
    list_company_options_queryset,
    list_expert_sessions_queryset,
    list_expiring_mous_queryset,
    list_industryops_candidate_members_queryset,
    list_industryops_students_queryset,
    list_internship_applications_queryset,
    list_internship_opportunities_queryset,
    list_mou_status_history_queryset,
    list_mous_queryset,
    list_sponsorable_research_project_options_queryset,
    list_sponsored_projects_queryset,
    list_student_internships_queryset,
    list_visits_queryset,
)
from apps.industryops.serializers import (
    CollaborationOutcomeCreateSerializer,
    CollaborationOutcomeSerializer,
    CollaborationOutcomeUpdateSerializer,
    CompanyContactCreateSerializer,
    CompanyContactSerializer,
    CompanyContactUpdateSerializer,
    CompanyCreateSerializer,
    CompanyDocumentAttachSerializer,
    CompanyDocumentDownloadUrlResponseSerializer,
    CompanyDocumentSerializer,
    CompanyDocumentUploadUrlRequestSerializer,
    CompanyDocumentUploadUrlResponseSerializer,
    CompanyInteractionCreateSerializer,
    CompanyInteractionSerializer,
    CompanyOptionSerializer,
    CompanyQuotaSerializer,
    CompanySerializer,
    CompanyUpdateSerializer,
    ExpertSessionCreateSerializer,
    ExpertSessionSerializer,
    ExpertSessionUpdateSerializer,
    IndustryOpsDashboardResponseSerializer,
    IndustryOpsMemberCandidateSerializer,
    IndustryOpsStudentSelectorSerializer,
    IndustryOpsVisitCreateSerializer,
    IndustryOpsVisitSerializer,
    IndustryOpsVisitUpdateSerializer,
    InternshipApplicationCreateSerializer,
    InternshipApplicationSerializer,
    InternshipApplicationUpdateSerializer,
    InternshipCertificateDownloadUrlResponseSerializer,
    InternshipCertificateUploadUrlRequestSerializer,
    InternshipOpportunityCreateSerializer,
    InternshipOpportunitySerializer,
    InternshipOpportunityUpdateSerializer,
    MouAgreementSerializer,
    MouCreateSerializer,
    MouRenewResponseSerializer,
    MouRenewSerializer,
    MouSignedDocumentDownloadUrlResponseSerializer,
    MouSignedDocumentUploadUrlRequestSerializer,
    MouStatusHistorySerializer,
    MouUpdateSerializer,
    SponsorableResearchProjectOptionSerializer,
    SponsoredProjectCreateSerializer,
    SponsoredProjectSerializer,
    SponsoredProjectSowConfirmRequestSerializer,
    SponsoredProjectSowConfirmResponseSerializer,
    SponsoredProjectSowDownloadUrlResponseSerializer,
    SponsoredProjectSowUploadUrlRequestSerializer,
    SponsoredProjectUpdateSerializer,
    StudentInternshipCreateSerializer,
    StudentInternshipSerializer,
    StudentInternshipUpdateSerializer,
)
from apps.industryops.services import (
    COMPANY_DOCUMENT_VIEW_PERMISSIONS,
    COMPANY_DOCUMENT_WRITE_PERMISSIONS,
    COMPANY_OPTIONS_VIEW_PERMISSIONS,
    COMPANY_VIEW_PERMISSIONS,
    COMPANY_WRITE_PERMISSIONS,
    EXPERT_SESSION_VIEW_PERMISSIONS,
    EXPERT_SESSION_WRITE_PERMISSIONS,
    INDUSTRYOPS_DASHBOARD_ANCHOR_PERMISSION,
    INDUSTRYOPS_DASHBOARD_ANY_PERMISSIONS,
    INTERNSHIP_DOCUMENT_MANAGE_PERMISSIONS,
    INTERNSHIP_MANAGE_PERMISSIONS,
    MAX_MOU_EXPIRY_LOOKAHEAD_DAYS,
    MEMBER_SELECTOR_VIEW_PERMISSIONS,
    MOU_DOCUMENT_MANAGE_PERMISSIONS,
    MOU_VIEW_PERMISSIONS,
    MOU_WRITE_PERMISSIONS,
    OUTCOME_WRITE_PERMISSIONS,
    SPONSORED_PROJECT_MANAGE_PERMISSIONS,
    VISIT_VIEW_PERMISSIONS,
    VISIT_WRITE_PERMISSIONS,
    InlineResearchProjectCreateInput,
    assert_can_read_outcomes,
    assert_has_any_permission,
    attach_company_document,
    confirm_sponsored_project_sow_upload,
    create_collaboration_outcome,
    create_company,
    create_company_contact,
    create_company_document_download_url,
    create_company_document_upload_url,
    create_expert_session,
    create_internship_application,
    create_internship_certificate_download_url,
    create_internship_certificate_upload_url,
    create_internship_opportunity,
    create_mou,
    create_mou_signed_document_download_url,
    create_mou_signed_document_upload_url,
    create_sponsored_project,
    create_sponsored_project_sow_download_url,
    create_sponsored_project_sow_upload_url,
    create_student_internship,
    create_visit,
    get_company_for_scope,
    get_expert_session_for_scope,
    get_industryops_dashboard_summary,
    get_internship_application_for_scope,
    get_internship_opportunity_for_scope,
    get_mou_for_scope,
    get_outcome_for_scope,
    get_sponsored_project_for_scope,
    get_student_internship_for_scope,
    get_visit_for_scope,
    log_company_interaction,
    renew_mou,
    update_collaboration_outcome,
    update_company,
    update_company_contact,
    update_expert_session,
    update_internship_application,
    update_internship_opportunity,
    update_mou,
    update_sponsored_project,
    update_student_internship,
    update_visit,
)
from apps.organizations.models import ScopeLevel
from apps.permissions.evaluator import (
    EvaluatedRBAC,
    ScopeResolver,
    TenantWorkspaceMemberRequired,
    require_tenant_permissions,
)
from apps.permissions.org_views import TenantBoundAPIView, _ctx_ids, _rbac, _scope, _ua
from apps.researchops.enums import IncubationStage
from apps.researchops.services import InnovationProjectInput
from apps.subscriptions.guards import SubscriptionActiveWriteRequired


def _scope_obj(request: Request) -> ScopeResolver | None:
    return _scope(request)


def _caller_permissions(request: Request) -> frozenset[str]:
    rbac = cast(EvaluatedRBAC | None, _rbac(request))
    return rbac.permissions if rbac is not None else frozenset()


def _caller_roles(request: Request) -> tuple[str, ...]:
    rbac = cast(EvaluatedRBAC | None, _rbac(request))
    return tuple(rbac.roles) if rbac is not None else ()


def _req_id(request: Request) -> str | None:
    raw_req = getattr(request, "_request", request)
    val = getattr(raw_req, "request_id", None) or get_current_request_id() or ""
    clean = str(val).strip()
    return clean[:64] if clean else None


def _require_member_id(member_id: uuid.UUID | None) -> uuid.UUID:
    if member_id is None:
        raise PermissionDeniedDomainError(
            "An active institutional membership is required for this action."
        )
    return member_id


def _assert_supported_query_params(
    request: Request, *, allowed: frozenset[str] | set[str]
) -> None:
    unsupported = sorted(set(request.query_params.keys()) - set(allowed) - {"format"})
    if unsupported:
        raise ValidationDomainError(
            f"Unsupported query parameter(s): {', '.join(unsupported)}."
        )


def _coerce_optional_uuid(
    raw_value: str | None, *, param_name: str
) -> uuid.UUID | None:
    if not raw_value:
        return None
    try:
        return coerce_uuid(raw_value)
    except (TypeError, ValueError) as exc:
        raise ValidationDomainError(
            f"Invalid UUID for query parameter '{param_name}'."
        ) from exc


def _coerce_optional_bool(raw_value: str | None, *, param_name: str) -> bool | None:
    if raw_value is None or raw_value == "":
        return None
    norm = raw_value.strip().lower()
    if norm in {"true", "1", "yes"}:
        return True
    if norm in {"false", "0", "no"}:
        return False
    raise ValidationDomainError(f"Invalid boolean for query parameter '{param_name}'.")


def _coerce_optional_datetime(
    raw_value: str | None, *, param_name: str
) -> datetime | None:
    clean = (raw_value or "").strip()
    if not clean:
        return None
    parsed = parse_datetime(clean)
    if parsed is None:
        raise ValidationDomainError(
            f"Invalid ISO datetime for query parameter '{param_name}'."
        )
    return parsed


def _coerce_optional_date(raw_value: str | None, *, param_name: str) -> date | None:
    clean = (raw_value or "").strip()
    if not clean:
        return None
    try:
        parsed = parse_date(clean)
    except ValueError:
        parsed = None
    if parsed is None:
        raise ValidationDomainError(
            f"Invalid ISO date for query parameter '{param_name}'. Expected YYYY-MM-DD."
        )
    return parsed


def _query_param(
    name: str, param_type: Any, description: str, *, enum: list[str] | None = None
) -> OpenApiParameter:
    return OpenApiParameter(
        name=name,
        type=param_type,
        location=OpenApiParameter.QUERY,
        required=False,
        description=description,
        enum=enum,
    )


def _idempotency_header_param(*, required: bool = False) -> OpenApiParameter:
    return OpenApiParameter(
        name="Idempotency-Key",
        type=OpenApiTypes.STR,
        location=OpenApiParameter.HEADER,
        required=required,
        description=(
            "Mandatory 1-160 char non-whitespace idempotency key (24h replay window)."
            if required
            else (
                "Optional 1-160 char non-whitespace idempotency key "
                "(24h replay window)."
            )
        ),
    )


def _parse_idempotency_key_header(request: Request, *, mandatory: bool) -> str | None:
    raw_key = request.headers.get("Idempotency-Key")
    if raw_key is None:
        if not mandatory:
            return None
        raise ValidationDomainError(
            "A valid Idempotency-Key header (1-160 non-whitespace characters) "
            "is required.",
            field_errors={
                "Idempotency-Key": [
                    {
                        "code": "INVALID_IDEMPOTENCY_KEY",
                        "message": (
                            "Mandatory 1-160 character non-whitespace "
                            "Idempotency-Key header is required."
                        ),
                    }
                ]
            },
        )
    if (
        not isinstance(raw_key, str)
        or not raw_key
        or len(raw_key) > 160
        or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw_key)
    ):
        raise ValidationDomainError(
            "Idempotency-Key header must be 1-160 non-whitespace characters.",
            field_errors={
                "Idempotency-Key": [
                    {
                        "code": "INVALID_IDEMPOTENCY_KEY",
                        "message": (
                            "Idempotency-Key header must be 1-160 "
                            "non-whitespace characters."
                        ),
                    }
                ]
            },
        )
    return raw_key


def _run_mandatory_idempotent_post(
    *,
    request: Request,
    tenant_id: uuid.UUID,
    endpoint: str,
    request_payload: dict[str, Any],
    handler: Callable[[], tuple[int, dict[str, Any]]],
) -> Response:
    raw_key = _parse_idempotency_key_header(request, mandatory=True)
    assert raw_key is not None
    status_code, body, replayed = execute_idempotent_operation(
        tenant_id=tenant_id,
        endpoint=endpoint,
        idempotency_key=raw_key,
        request_payload=request_payload,
        handler=handler,
    )
    resp = Response(body, status=status_code)
    if replayed:
        resp["X-Idempotent-Replay"] = "true"
    return resp


def _run_optional_idempotent_post(
    *,
    request: Request,
    tenant_id: uuid.UUID,
    endpoint: str,
    request_payload: dict[str, Any],
    handler: Callable[[], tuple[int, dict[str, Any]]],
) -> Response:
    raw_key = _parse_idempotency_key_header(request, mandatory=False)
    if raw_key is not None:
        status_code, body, replayed = execute_idempotent_operation(
            tenant_id=tenant_id,
            endpoint=endpoint,
            idempotency_key=raw_key,
            request_payload=request_payload,
            handler=handler,
        )
        resp = Response(body, status=status_code)
        if replayed:
            resp["X-Idempotent-Replay"] = "true"
        return resp
    status_code, body = handler()
    return Response(body, status=status_code)


def _run_optional_non_tx_idempotent_post(
    *,
    request: Request,
    tenant_id: uuid.UUID,
    endpoint: str,
    request_payload: dict[str, Any],
    handler: Callable[[], tuple[int, dict[str, Any], bool]],
) -> Response:
    raw_key = _parse_idempotency_key_header(request, mandatory=False)
    if raw_key is not None:
        status_code, body, replayed = execute_non_transactional_idempotent_operation(
            tenant_id=tenant_id,
            endpoint=endpoint,
            idempotency_key=raw_key,
            request_payload=request_payload,
            handler=handler,
        )
        resp = Response(body, status=status_code)
        if replayed:
            resp["X-Idempotent-Replay"] = "true"
        return resp
    status_code, body, _ = handler()
    return Response(body, status=status_code)


class CompanyQuotaView(TenantBoundAPIView):
    """Return read-only tenant max_companies usage and configured capacity."""

    serializer_class = CompanyQuotaSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(read=COMPANY_VIEW_PERMISSIONS)(),
        ]

    @extend_schema(responses={200: CompanyQuotaSerializer})
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(request, allowed=frozenset())
        tenant_id, _, _ = _ctx_ids(request)
        payload = get_company_quota_status(tenant_id=tenant_id)
        return Response(CompanyQuotaSerializer(payload).data, status=200)


class CompanyOptionListView(TenantBoundAPIView):
    """Minimal read-only non-INACTIVE partner selector across CRM owner boundaries."""

    http_method_names = ["get", "head", "options"]
    serializer_class = CompanyOptionSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(read=COMPANY_OPTIONS_VIEW_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "search",
                OpenApiTypes.STR,
                "Filter partner options by name, sector, or city.",
            )
        ],
        responses={200: CompanyOptionSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(request, allowed={"search", "page", "page_size"})
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_company_options_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            search=request.query_params.get("search"),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = CompanyOptionSerializer(
            enrich_company_options(rows=rows), many=True
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)


class IndustryOpsMemberCandidateListView(TenantBoundAPIView):
    """List scoped active institutional staff candidates for IndustryOps selectors."""

    http_method_names = ["get", "head", "options"]
    serializer_class = IndustryOpsMemberCandidateSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(read=MEMBER_SELECTOR_VIEW_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param("campus_id", OpenApiTypes.UUID, "Filter by campus UUID."),
            _query_param(
                "department_id", OpenApiTypes.UUID, "Filter by department UUID."
            ),
            _query_param("search", OpenApiTypes.STR, "Filter staff by name or code."),
        ],
        responses={200: IndustryOpsMemberCandidateSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={"campus_id", "department_id", "search", "page", "page_size"},
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_industryops_candidate_members_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            caller_roles=_caller_roles(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            search=request.query_params.get("search"),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = IndustryOpsMemberCandidateSerializer(
            enrich_industryops_candidate_members(rows=rows), many=True
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)


class CompanyListCreateView(TenantBoundAPIView):
    """List scoped partner companies or register a PROSPECT/ACTIVE company."""

    serializer_class = CompanySerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=COMPANY_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=COMPANY_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "status",
                OpenApiTypes.STR,
                "Filter by company status.",
                enum=list(CompanyStatus.values),
            ),
            _query_param(
                "industry_sector",
                OpenApiTypes.STR,
                "Filter by industry sector (case-insensitive match).",
            ),
            _query_param(
                "owner_membership_id",
                OpenApiTypes.UUID,
                "Filter by assigned institutional owner membership UUID.",
            ),
            _query_param(
                "search",
                OpenApiTypes.STR,
                "Search company name, industry sector, or city.",
            ),
        ],
        responses={200: CompanySerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "status",
                "industry_sector",
                "owner_membership_id",
                "search",
                "page",
                "page_size",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_companies_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            status_filter=request.query_params.get("status") or None,
            industry_sector=request.query_params.get("industry_sector") or None,
            owner_membership_id=_coerce_optional_uuid(
                request.query_params.get("owner_membership_id"),
                param_name="owner_membership_id",
            ),
            search=request.query_params.get("search"),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = CompanySerializer(
            enrich_companies(tenant_id=tenant_id, rows=rows), many=True
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=CompanyCreateSerializer,
        responses={
            201: CompanySerializer,
            403: OpenApiResponse(
                description="RBAC, scope, subscription, or max_companies quota"
            ),
            409: OpenApiResponse(description="Duplicate normalized company name"),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = CompanyCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        owner_provided = "owner_membership_id" in request.data

        payload = {
            "name": str(data["name"]),
            "industry_sector": str(data.get("industry_sector") or "").strip(),
            "website": str(data.get("website") or "").strip(),
            "city": str(data.get("city") or "").strip(),
            "address": str(data.get("address") or "").strip(),
            "status": str(data["status"]),
            "owner_membership_id": (
                str(data["owner_membership_id"])
                if data.get("owner_membership_id")
                else None
            ),
            "owner_provided": owner_provided,
        }

        def _handler() -> tuple[int, dict[str, Any]]:
            comp = create_company(
                tenant_id=tenant_id,
                name=str(data["name"]),
                industry_sector=str(data.get("industry_sector") or ""),
                website=str(data.get("website") or ""),
                city=str(data.get("city") or ""),
                address=str(data.get("address") or ""),
                status=str(data["status"]),
                owner_membership_id=data.get("owner_membership_id"),
                owner_provided=owner_provided,
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_companies(tenant_id=tenant_id, rows=[comp])
            return 201, cast(dict[str, Any], CompanySerializer(enriched[0]).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST /api/v1/industryops/companies/",
            request_payload=payload,
            handler=_handler,
        )


class CompanyDetailView(TenantBoundAPIView):
    """Retrieve or update a scoped partner Company."""

    serializer_class = CompanySerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=COMPANY_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=COMPANY_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(responses={200: CompanySerializer})
    def get(self, request: Request, company_id: uuid.UUID) -> Response:
        _assert_supported_query_params(request, allowed=frozenset())
        tenant_id, _, _ = _ctx_ids(request)
        perms = _caller_permissions(request)
        if not any(code in perms for code in COMPANY_VIEW_PERMISSIONS):
            raise PermissionDeniedDomainError(
                "Viewing partner companies requires "
                "industryops.companies.view permission."
            )
        comp = get_company_for_scope(
            tenant_id=tenant_id,
            company_id=company_id,
            scope=_scope_obj(request),
            action_label="Viewing this partner company",
        )
        enriched = enrich_companies(tenant_id=tenant_id, rows=[comp])
        return Response(CompanySerializer(enriched[0]).data, status=200)

    @extend_schema(
        request=CompanyUpdateSerializer,
        responses={
            200: CompanySerializer,
            403: OpenApiResponse(
                description="RBAC, scope, or max_companies reactivation quota"
            ),
            409: OpenApiResponse(
                description="Duplicate company name or concurrent conflict"
            ),
        },
    )
    def patch(self, request: Request, company_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = CompanyUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        owner_provided = "owner_membership_id" in request.data

        comp = update_company(
            tenant_id=tenant_id,
            company_id=company_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            name=data.get("name"),
            industry_sector=data.get("industry_sector"),
            website=data.get("website"),
            city=data.get("city"),
            address=data.get("address"),
            status=data.get("status"),
            owner_membership_id=data.get("owner_membership_id"),
            owner_provided=owner_provided,
            expected_updated_at=data.get("expected_updated_at"),
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        enriched = enrich_companies(tenant_id=tenant_id, rows=[comp])
        return Response(CompanySerializer(enriched[0]).data, status=200)


class CompanyContactListCreateView(TenantBoundAPIView):
    """List B2B company contacts or add a non-login point of contact."""

    serializer_class = CompanyContactSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=COMPANY_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=COMPANY_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "is_active",
                OpenApiTypes.BOOL,
                "Optional filter for active (true) or deactivated (false) contacts.",
            ),
            _query_param(
                "search",
                OpenApiTypes.STR,
                "Search contact name, designation, or department.",
            ),
        ],
        responses={200: CompanyContactSerializer(many=True)},
    )
    def get(self, request: Request, company_id: uuid.UUID) -> Response:
        _assert_supported_query_params(
            request, allowed={"is_active", "search", "page", "page_size"}
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_company_contacts_queryset(
            tenant_id=tenant_id,
            company_id=company_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            is_active=_coerce_optional_bool(
                request.query_params.get("is_active"), param_name="is_active"
            ),
            search=request.query_params.get("search"),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = CompanyContactSerializer(rows, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=CompanyContactCreateSerializer,
        responses={
            201: CompanyContactSerializer,
            409: OpenApiResponse(description="Active primary contact conflict"),
        },
    )
    def post(self, request: Request, company_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = CompanyContactCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        payload = {
            "company_id": str(company_id),
            "full_name": str(data["full_name"]),
            "designation": str(data.get("designation") or "").strip(),
            "department": str(data.get("department") or "").strip(),
            "email": str(data.get("email") or "").strip().lower(),
            "phone": str(data.get("phone") or "").strip(),
            "is_primary": bool(data.get("is_primary", False)),
            "is_active": bool(data.get("is_active", True)),
        }

        def _handler() -> tuple[int, dict[str, Any]]:
            contact = create_company_contact(
                tenant_id=tenant_id,
                company_id=company_id,
                full_name=str(data["full_name"]),
                designation=str(data.get("designation") or ""),
                department=str(data.get("department") or ""),
                email=str(data.get("email") or ""),
                phone=str(data.get("phone") or ""),
                is_primary=bool(data.get("is_primary", False)),
                is_active=bool(data.get("is_active", True)),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            return 201, cast(dict[str, Any], CompanyContactSerializer(contact).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=f"POST /api/v1/industryops/companies/{company_id}/contacts/",
            request_payload=payload,
            handler=_handler,
        )


class CompanyContactDetailView(TenantBoundAPIView):
    """Retrieve or update/soft-deactivate a B2B CompanyContact."""

    serializer_class = CompanyContactSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=COMPANY_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=COMPANY_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(responses={200: CompanyContactSerializer})
    def get(
        self, request: Request, company_id: uuid.UUID, contact_id: uuid.UUID
    ) -> Response:
        _assert_supported_query_params(request, allowed=frozenset())
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_company_contacts_queryset(
            tenant_id=tenant_id,
            company_id=company_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
        )
        contact = qs.filter(id=contact_id).first()
        if contact is None:
            from apps.core.exceptions import ResourceNotFoundDomainError

            raise ResourceNotFoundDomainError(
                "Referenced company contact was not found."
            )
        return Response(CompanyContactSerializer(contact).data, status=200)

    @extend_schema(
        request=CompanyContactUpdateSerializer,
        responses={
            200: CompanyContactSerializer,
            409: OpenApiResponse(
                description="RESOURCE_IN_USE (referenced by interactions) or CONFLICT"
            ),
        },
    )
    def patch(
        self, request: Request, company_id: uuid.UUID, contact_id: uuid.UUID
    ) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = CompanyContactUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        contact = update_company_contact(
            tenant_id=tenant_id,
            company_id=company_id,
            contact_id=contact_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            full_name=data.get("full_name"),
            designation=data.get("designation"),
            department=data.get("department"),
            email=data.get("email"),
            phone=data.get("phone"),
            is_primary=data.get("is_primary"),
            is_active=data.get("is_active"),
            expected_updated_at=data.get("expected_updated_at"),
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(CompanyContactSerializer(contact).data, status=200)


class CompanyInteractionListCreateView(TenantBoundAPIView):
    """List chronological CompanyInteractions or append a create-only interaction."""

    serializer_class = CompanyInteractionSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=COMPANY_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=COMPANY_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "interaction_type",
                OpenApiTypes.STR,
                "Filter by InteractionType.",
                enum=list(InteractionType.values),
            ),
            _query_param(
                "contact_id",
                OpenApiTypes.UUID,
                "Filter interactions referencing a specific company contact.",
            ),
            _query_param(
                "occurred_from",
                OpenApiTypes.DATETIME,
                "Include interactions at or after this ISO datetime.",
            ),
            _query_param(
                "occurred_to",
                OpenApiTypes.DATETIME,
                "Include interactions at or before this ISO datetime.",
            ),
            _query_param("search", OpenApiTypes.STR, "Search subject or notes."),
        ],
        responses={200: CompanyInteractionSerializer(many=True)},
    )
    def get(self, request: Request, company_id: uuid.UUID) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "interaction_type",
                "contact_id",
                "occurred_from",
                "occurred_to",
                "search",
                "page",
                "page_size",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_company_interactions_queryset(
            tenant_id=tenant_id,
            company_id=company_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            interaction_type=request.query_params.get("interaction_type") or None,
            contact_id=_coerce_optional_uuid(
                request.query_params.get("contact_id"), param_name="contact_id"
            ),
            occurred_from=_coerce_optional_datetime(
                request.query_params.get("occurred_from"), param_name="occurred_from"
            ),
            occurred_to=_coerce_optional_datetime(
                request.query_params.get("occurred_to"), param_name="occurred_to"
            ),
            search=request.query_params.get("search"),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = CompanyInteractionSerializer(
            enrich_company_interactions(tenant_id=tenant_id, rows=rows), many=True
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=CompanyInteractionCreateSerializer,
        responses={201: CompanyInteractionSerializer},
    )
    def post(self, request: Request, company_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = CompanyInteractionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        occ = data.get("occurred_at")
        payload = {
            "company_id": str(company_id),
            "contact_id": str(data["contact_id"]) if data.get("contact_id") else None,
            "interaction_type": str(data["interaction_type"]),
            "subject": str(data["subject"]),
            "notes": str(data.get("notes") or "").strip(),
            "occurred_at": occ.isoformat() if occ is not None else None,
        }

        def _handler() -> tuple[int, dict[str, Any]]:
            row = log_company_interaction(
                tenant_id=tenant_id,
                company_id=company_id,
                contact_id=data.get("contact_id"),
                interaction_type=str(data["interaction_type"]),
                subject=str(data["subject"]),
                notes=str(data.get("notes") or ""),
                occurred_at=occ,
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_company_interactions(tenant_id=tenant_id, rows=[row])
            return 201, cast(
                dict[str, Any], CompanyInteractionSerializer(enriched[0]).data
            )

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=f"POST /api/v1/industryops/companies/{company_id}/interactions/",
            request_payload=payload,
            handler=_handler,
        )


class CompanyDocumentUploadUrlView(TenantBoundAPIView):
    """Issue a scoped presigned S3 upload URL for a partner company document."""

    serializer_class = CompanyDocumentUploadUrlResponseSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=COMPANY_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(
        request=CompanyDocumentUploadUrlRequestSerializer,
        responses={
            201: CompanyDocumentUploadUrlResponseSerializer,
            403: OpenApiResponse(
                description="RBAC, scope, subscription, or storage quota"
            ),
            413: OpenApiResponse(description="File too large"),
            415: OpenApiResponse(description="Unsupported or blocked extension/MIME"),
            429: OpenApiResponse(description="Rate limit exceeded"),
        },
    )
    def post(self, request: Request, company_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = CompanyDocumentUploadUrlRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        enforce_rate_limit(
            scope="documents_presign",
            identifier=f"{tenant_id}:{user_id}",
            max_attempts=20,
            window_seconds=60,
        )
        res = create_company_document_upload_url(
            tenant_id=tenant_id,
            company_id=company_id,
            original_filename=str(data["original_filename"]),
            mime_type=str(data["mime_type"]),
            size_bytes=int(data["size_bytes"]),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            uploaded_by_membership_id=actor_member_id,
            actor_user_id=user_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(
            {
                "file_record_id": str(res.file_record.id),
                "upload_url": res.upload_url,
                "headers": res.headers,
                "expires_in": res.expires_in,
                "s3_key": res.file_record.s3_key,
            },
            status=201,
        )


class CompanyDocumentListAttachView(TenantBoundAPIView):
    """List scoped partner company documents or attach a confirmed FileRecord."""

    serializer_class = CompanyDocumentSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=COMPANY_DOCUMENT_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=COMPANY_DOCUMENT_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "mou_id",
                OpenApiTypes.UUID,
                "Filter documents linked to a specific MoU.",
            ),
        ],
        responses={200: CompanyDocumentSerializer(many=True)},
    )
    def get(self, request: Request, company_id: uuid.UUID) -> Response:
        _assert_supported_query_params(request, allowed={"mou_id", "page", "page_size"})
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_company_documents_queryset(
            tenant_id=tenant_id,
            company_id=company_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            mou_id=_coerce_optional_uuid(
                request.query_params.get("mou_id"), param_name="mou_id"
            ),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = CompanyDocumentSerializer(
            enrich_company_documents(tenant_id=tenant_id, rows=rows), many=True
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=CompanyDocumentAttachSerializer,
        responses={
            201: CompanyDocumentSerializer,
            403: OpenApiResponse(description="RBAC, scope, or quarantined file"),
            409: OpenApiResponse(description="FileRecord already attached"),
        },
    )
    def post(self, request: Request, company_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = CompanyDocumentAttachSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        payload = {
            "company_id": str(company_id),
            "file_record_id": str(data["file_record_id"]),
            "mou_id": str(data["mou_id"]) if data.get("mou_id") else None,
            "title": str(data["title"]),
        }

        def _handler() -> tuple[int, dict[str, Any]]:
            doc = attach_company_document(
                tenant_id=tenant_id,
                company_id=company_id,
                file_record_id=data["file_record_id"],
                title=str(data["title"]),
                mou_id=data.get("mou_id"),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_company_documents(tenant_id=tenant_id, rows=[doc])
            return 201, cast(
                dict[str, Any], CompanyDocumentSerializer(enriched[0]).data
            )

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=f"POST /api/v1/industryops/companies/{company_id}/documents/",
            request_payload=payload,
            handler=_handler,
        )


class CompanyDocumentDownloadUrlView(TenantBoundAPIView):
    """Issue a short-lived private S3 attachment download URL for a company document."""

    serializer_class = CompanyDocumentDownloadUrlResponseSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(read=COMPANY_DOCUMENT_VIEW_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "expires_in",
                OpenApiTypes.INT,
                "Requested signed TTL clamped to 60-300 seconds.",
            )
        ],
        responses={200: CompanyDocumentDownloadUrlResponseSerializer},
    )
    def get(
        self, request: Request, company_id: uuid.UUID, document_id: uuid.UUID
    ) -> Response:
        _assert_supported_query_params(request, allowed={"expires_in"})
        tenant_id, _, member_id = _ctx_ids(request)
        raw_ttl = request.query_params.get("expires_in")
        expires_in = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS
        if raw_ttl:
            try:
                expires_in = int(raw_ttl)
            except ValueError as exc:
                raise ValidationDomainError(
                    "expires_in must be an integer between 60 and 300 seconds."
                ) from exc

        res = create_company_document_download_url(
            tenant_id=tenant_id,
            company_id=company_id,
            document_id=document_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            caller_membership_id=member_id,
            expires_in=expires_in,
        )
        return Response(
            {
                "file_record_id": str(res.download.file_record.id),
                "download_url": res.download.download_url,
                "expires_in": res.download.expires_in,
                "original_filename": res.download.file_record.original_filename,
                "mime_type": res.download.file_record.mime_type,
            },
            status=200,
        )


class MouListCreateView(TenantBoundAPIView):
    """List D-07 scoped MoU agreements or register a new DRAFT MoU."""

    serializer_class = MouAgreementSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=MOU_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=MOU_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "status",
                OpenApiTypes.STR,
                "Filter by MoU status.",
                enum=list(MouStatus.values),
            ),
            _query_param(
                "company_id",
                OpenApiTypes.UUID,
                "Filter by signatory partner company UUID.",
            ),
            _query_param(
                "campus_id",
                OpenApiTypes.UUID,
                "Filter by assigned campus UUID.",
            ),
            _query_param(
                "department_id",
                OpenApiTypes.UUID,
                "Filter by assigned department UUID.",
            ),
            _query_param(
                "search",
                OpenApiTypes.STR,
                "Search reference_number, title, scope_summary, or partner company.",
            ),
        ],
        responses={200: MouAgreementSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "status",
                "company_id",
                "campus_id",
                "department_id",
                "search",
                "page",
                "page_size",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_mous_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            status_filter=request.query_params.get("status") or None,
            company_id=_coerce_optional_uuid(
                request.query_params.get("company_id"), param_name="company_id"
            ),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"),
                param_name="department_id",
            ),
            search=request.query_params.get("search"),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = MouAgreementSerializer(
            enrich_mous(tenant_id=tenant_id, rows=rows), many=True
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=MouCreateSerializer,
        responses={
            201: MouAgreementSerializer,
            400: OpenApiResponse(description="Validation, INACTIVE company, org error"),
            403: OpenApiResponse(description="RBAC, D-07 scope, or subscription"),
            409: OpenApiResponse(description="Duplicate normalized reference_number"),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = MouCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        end_dt = data.get("end_date")

        payload = {
            "company_id": str(data["company_id"]),
            "campus_id": str(data["campus_id"]) if data.get("campus_id") else None,
            "department_id": (
                str(data["department_id"]) if data.get("department_id") else None
            ),
            "reference_number": str(data["reference_number"]),
            "title": str(data["title"]),
            "scope_summary": str(data.get("scope_summary") or "").strip(),
            "start_date": data["start_date"].isoformat(),
            "end_date": end_dt.isoformat() if end_dt is not None else None,
            "renewal_status": str(data["renewal_status"]),
            "status": str(data["status"]),
            "signed_document_id": (
                str(data["signed_document_id"])
                if data.get("signed_document_id")
                else None
            ),
            "remarks": str(data.get("remarks") or "").strip(),
        }

        def _handler() -> tuple[int, dict[str, Any]]:
            mou = create_mou(
                tenant_id=tenant_id,
                company_id=data["company_id"],
                campus_id=data.get("campus_id"),
                department_id=data.get("department_id"),
                reference_number=str(data["reference_number"]),
                title=str(data["title"]),
                scope_summary=str(data.get("scope_summary") or ""),
                start_date=data["start_date"],
                end_date=end_dt,
                renewal_status=str(data["renewal_status"]),
                status=str(data["status"]),
                signed_document_id=data.get("signed_document_id"),
                remarks=str(data.get("remarks") or ""),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_mous(tenant_id=tenant_id, rows=[mou])
            return 201, cast(dict[str, Any], MouAgreementSerializer(enriched[0]).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST /api/v1/industryops/mous/",
            request_payload=payload,
            handler=_handler,
        )


class MouExpiringListView(TenantBoundAPIView):
    """Query scoped active/expiring MoUs within tenant-local day horizon."""

    serializer_class = MouAgreementSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(read=MOU_VIEW_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "days",
                OpenApiTypes.INT,
                "Non-negative lookahead days in tenants.timezone (default 60; "
                "includes overdue active MoUs).",
            )
        ],
        responses={200: MouAgreementSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(request, allowed={"days", "page", "page_size"})
        raw_days = request.query_params.get("days")
        days = MAX_MOU_EXPIRY_LOOKAHEAD_DAYS
        if raw_days is not None and raw_days != "":
            try:
                days = int(raw_days)
            except (TypeError, ValueError) as exc:
                raise ValidationDomainError(
                    "Query parameter 'days' must be a non-negative integer."
                ) from exc

        tenant_id, _, _ = _ctx_ids(request)
        qs = list_expiring_mous_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            days=days,
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = MouAgreementSerializer(
            enrich_mous(tenant_id=tenant_id, rows=rows), many=True
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)


class MouDetailView(TenantBoundAPIView):
    """Retrieve metadata for a D-07 scoped MoU or perform authorized updates."""

    serializer_class = MouAgreementSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=MOU_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=MOU_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(responses={200: MouAgreementSerializer})
    def get(self, request: Request, mou_id: uuid.UUID) -> Response:
        _assert_supported_query_params(request, allowed=set())
        tenant_id, _, _ = _ctx_ids(request)
        assert_has_any_permission(
            _caller_permissions(request),
            MOU_VIEW_PERMISSIONS,
            detail=(
                "Viewing MoU agreements requires industryops.mous.manage or "
                "industryops.companies.view permission."
            ),
        )
        mou = get_mou_for_scope(
            tenant_id=tenant_id,
            mou_id=mou_id,
            scope=_scope_obj(request),
            action_label="Viewing this MoU agreement",
        )
        enriched = enrich_mous(tenant_id=tenant_id, rows=[mou])
        return Response(MouAgreementSerializer(enriched[0]).data, status=200)

    @extend_schema(
        request=MouUpdateSerializer,
        responses={
            200: MouAgreementSerializer,
            403: OpenApiResponse(description="Requires .mous.manage + D-07 scope"),
            409: OpenApiResponse(
                description="Invalid transition, missing PDF, dup ref, or conflict"
            ),
        },
    )
    def patch(self, request: Request, mou_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = MouUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        mou = update_mou(
            tenant_id=tenant_id,
            mou_id=mou_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            reference_number=data.get("reference_number"),
            title=data.get("title"),
            scope_summary=data.get("scope_summary"),
            campus_id=data.get("campus_id"),
            campus_provided="campus_id" in request.data,
            department_id=data.get("department_id"),
            department_provided="department_id" in request.data,
            start_date=data.get("start_date"),
            end_date=data.get("end_date"),
            end_date_provided="end_date" in request.data,
            renewal_status=data.get("renewal_status"),
            status=data.get("status"),
            signed_document_id=data.get("signed_document_id"),
            signed_document_provided="signed_document_id" in request.data,
            remarks=str(data.get("remarks") or ""),
            expected_updated_at=data.get("expected_updated_at"),
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        enriched = enrich_mous(tenant_id=tenant_id, rows=[mou])
        return Response(MouAgreementSerializer(enriched[0]).data, status=200)


class MouRenewView(TenantBoundAPIView):
    """Atomically transition predecessor to RENEWED & create DRAFT successor MoU."""

    serializer_class = MouRenewResponseSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=MOU_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=MouRenewSerializer,
        responses={
            201: MouRenewResponseSerializer,
            400: OpenApiResponse(description="Validation, INACTIVE company, non-PDF"),
            403: OpenApiResponse(description="RBAC, D-07 scope, or subscription"),
            409: OpenApiResponse(description="Invalid transition or dup renewal/ref"),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request, mou_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = MouRenewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        end_dt = data.get("end_date")
        exp_upd = data.get("expected_updated_at")
        campus_provided = "campus_id" in request.data
        dept_provided = "department_id" in request.data

        payload = {
            "predecessor_mou_id": str(mou_id),
            "reference_number": str(data["reference_number"]),
            "title": str(data["title"]) if "title" in data else None,
            "scope_summary": (
                str(data["scope_summary"]).strip() if "scope_summary" in data else None
            ),
            "campus_id": (
                str(data["campus_id"])
                if campus_provided and data.get("campus_id")
                else (None if campus_provided else "__INHERIT__")
            ),
            "department_id": (
                str(data["department_id"])
                if dept_provided and data.get("department_id")
                else (None if dept_provided else "__INHERIT__")
            ),
            "start_date": data["start_date"].isoformat(),
            "end_date": end_dt.isoformat() if end_dt is not None else None,
            "signed_document_id": (
                str(data["signed_document_id"])
                if data.get("signed_document_id")
                else None
            ),
            "remarks": str(data.get("remarks") or "").strip(),
            "expected_updated_at": exp_upd.isoformat() if exp_upd is not None else None,
        }

        def _handler() -> tuple[int, dict[str, Any]]:
            res = renew_mou(
                tenant_id=tenant_id,
                predecessor_mou_id=mou_id,
                reference_number=str(data["reference_number"]),
                title=data.get("title"),
                scope_summary=data.get("scope_summary"),
                campus_id=data.get("campus_id"),
                campus_provided=campus_provided,
                department_id=data.get("department_id"),
                department_provided=dept_provided,
                start_date=data["start_date"],
                end_date=end_dt,
                signed_document_id=data.get("signed_document_id"),
                remarks=str(data.get("remarks") or ""),
                expected_updated_at=exp_upd,
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_mous(
                tenant_id=tenant_id, rows=[res.predecessor, res.successor]
            )
            return 201, {
                "predecessor": MouAgreementSerializer(enriched[0]).data,
                "successor": MouAgreementSerializer(enriched[1]).data,
            }

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=f"POST /api/v1/industryops/mous/{mou_id}/renew/",
            request_payload=payload,
            handler=_handler,
        )


class MouStatusHistoryListView(TenantBoundAPIView):
    """Read immutable chronological status transition entries for an MoU."""

    serializer_class = MouStatusHistorySerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(read=MOU_VIEW_PERMISSIONS)(),
        ]

    @extend_schema(responses={200: MouStatusHistorySerializer(many=True)})
    def get(self, request: Request, mou_id: uuid.UUID) -> Response:
        _assert_supported_query_params(request, allowed={"page", "page_size"})
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_mou_status_history_queryset(
            tenant_id=tenant_id,
            mou_id=mou_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = MouStatusHistorySerializer(
            enrich_mou_status_history(tenant_id=tenant_id, rows=rows), many=True
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)


class MouSignedDocumentUploadUrlView(TenantBoundAPIView):
    """Issue a scoped PDF-only presigned upload URL for a signed MoU agreement."""

    serializer_class = CompanyDocumentUploadUrlResponseSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=MOU_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(
        request=MouSignedDocumentUploadUrlRequestSerializer,
        responses={
            201: CompanyDocumentUploadUrlResponseSerializer,
            403: OpenApiResponse(description="Requires .mous.manage + D-07 scope"),
            415: OpenApiResponse(description="Non-PDF extension or MIME type rejected"),
        },
    )
    def post(self, request: Request, mou_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        enforce_rate_limit(
            scope="documents_presign",
            identifier=f"{tenant_id}:{user_id}",
            max_attempts=20,
            window_seconds=60,
        )
        serializer = MouSignedDocumentUploadUrlRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        result = create_mou_signed_document_upload_url(
            tenant_id=tenant_id,
            mou_id=mou_id,
            original_filename=str(data["original_filename"]),
            mime_type=str(data["mime_type"]),
            size_bytes=int(data["size_bytes"]),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            uploaded_by_membership_id=actor_member_id,
            actor_user_id=user_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(
            {
                "file_record_id": str(result.file_record.id),
                "upload_url": result.upload_url,
                "headers": result.headers,
                "expires_in": result.expires_in,
                "s3_key": result.file_record.s3_key,
            },
            status=201,
        )


class MouSignedDocumentDownloadUrlView(TenantBoundAPIView):
    """Issue a short-lived download URL for a signed MoU PDF (.mous.manage)."""

    serializer_class = MouSignedDocumentDownloadUrlResponseSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(read=MOU_DOCUMENT_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "expires_in",
                OpenApiTypes.INT,
                "Requested signed TTL clamped to 60-300 seconds.",
            )
        ],
        responses={
            200: MouSignedDocumentDownloadUrlResponseSerializer,
            403: OpenApiResponse(
                description="Restricted to .mous.manage + D-07 scope; quarantined"
            ),
            404: OpenApiResponse(description="MoU or PDF missing / cross-tenant"),
        },
    )
    def get(self, request: Request, mou_id: uuid.UUID) -> Response:
        _assert_supported_query_params(request, allowed={"expires_in"})
        tenant_id, _, member_id = _ctx_ids(request)
        raw_ttl = request.query_params.get("expires_in")
        expires_in = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS
        if raw_ttl is not None and raw_ttl != "":
            try:
                expires_in = int(raw_ttl)
            except ValueError as exc:
                raise ValidationDomainError(
                    "expires_in must be an integer between 60 and 300 seconds."
                ) from exc

        res = create_mou_signed_document_download_url(
            tenant_id=tenant_id,
            mou_id=mou_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            caller_membership_id=member_id,
            expires_in=expires_in,
        )
        return Response(
            {
                "file_record_id": str(res.file_record.id),
                "download_url": res.download_url,
                "expires_in": res.expires_in,
                "expires_in_seconds": res.expires_in,
                "original_filename": res.file_record.original_filename,
                "mime_type": res.file_record.mime_type,
            },
            status=200,
        )


# ---------------------------------------------------------------------------
# M6.4: Student Selector, Internships, Applications & Certificates
# ---------------------------------------------------------------------------


class IndustryOpsStudentSelectorView(TenantBoundAPIView):
    """Read-only scoped 9-field student selector (M6-PO-06, D-03)."""

    serializer_class = IndustryOpsStudentSelectorSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(read=INTERNSHIP_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param("campus_id", OpenApiTypes.UUID, "Filter by campus UUID."),
            _query_param(
                "department_id", OpenApiTypes.UUID, "Filter by department UUID."
            ),
            _query_param(
                "graduation_year",
                OpenApiTypes.INT,
                "Filter by expected graduation year.",
            ),
            _query_param(
                "status",
                OpenApiTypes.STR,
                "Filter by academic profile status (WITHDRAWN always excluded).",
            ),
            _query_param(
                "search",
                OpenApiTypes.STR,
                "Search roll_number, full_name, or program only.",
            ),
        ],
        responses={200: IndustryOpsStudentSelectorSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "campus_id",
                "department_id",
                "graduation_year",
                "status",
                "search",
                "page",
                "page_size",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        raw_grad = request.query_params.get("graduation_year")
        grad_year: int | None = None
        if raw_grad is not None and raw_grad.strip():
            try:
                grad_year = int(raw_grad.strip())
            except ValueError as exc:
                raise ValidationDomainError(
                    "Invalid integer for query parameter 'graduation_year'."
                ) from exc
        qs = list_industryops_students_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            graduation_year=grad_year,
            status=(request.query_params.get("status") or "").strip() or None,
            search=request.query_params.get("search"),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = IndustryOpsStudentSelectorSerializer(rows, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)


class InternshipOpportunityListCreateView(TenantBoundAPIView):
    """List or create officer-logged InternshipOpportunity openings."""

    serializer_class = InternshipOpportunitySerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(
                read=INTERNSHIP_MANAGE_PERMISSIONS,
                write=INTERNSHIP_MANAGE_PERMISSIONS,
            )(),
        ]

    @extend_schema(
        parameters=[
            _query_param("company_id", OpenApiTypes.UUID, "Filter by partner UUID."),
            _query_param(
                "status",
                OpenApiTypes.STR,
                "Filter by opportunity status.",
                enum=list(InternshipOpportunityStatus.values),
            ),
            _query_param(
                "department_id", OpenApiTypes.UUID, "Filter by department UUID."
            ),
            _query_param("search", OpenApiTypes.STR, "Search title or description."),
        ],
        responses={200: InternshipOpportunitySerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "company_id",
                "status",
                "department_id",
                "search",
                "page",
                "page_size",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_internship_opportunities_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            company_id=_coerce_optional_uuid(
                request.query_params.get("company_id"), param_name="company_id"
            ),
            status=(request.query_params.get("status") or "").strip() or None,
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            search=request.query_params.get("search"),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = InternshipOpportunitySerializer(
            enrich_internship_opportunities(tenant_id=tenant_id, rows=rows), many=True
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=InternshipOpportunityCreateSerializer,
        responses={
            201: InternshipOpportunitySerializer,
            400: OpenApiResponse(description="Validation error or INACTIVE company"),
            403: OpenApiResponse(
                description="Missing .internships.manage or OWNED_ONLY"
            ),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = InternshipOpportunityCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        deadline_dt = data.get("application_deadline")
        payload = {
            "company_id": str(data["company_id"]),
            "mou_id": str(data["mou_id"]) if data.get("mou_id") else None,
            "department_id": (
                str(data["department_id"]) if data.get("department_id") else None
            ),
            "title": str(data["title"]),
            "description": str(data.get("description") or ""),
            "openings_count": int(data.get("openings_count", 1)),
            "stipend_paise": data.get("stipend_paise"),
            "application_deadline": (
                deadline_dt.isoformat() if deadline_dt is not None else None
            ),
            "status": str(data.get("status") or InternshipOpportunityStatus.OPEN),
        }

        def _create_action() -> tuple[int, dict[str, Any]]:
            opp = create_internship_opportunity(
                tenant_id=tenant_id,
                company_id=data["company_id"],
                title=str(data["title"]),
                created_by_membership_id=actor_member_id,
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                description=str(data.get("description") or ""),
                mou_id=data.get("mou_id"),
                department_id=data.get("department_id"),
                department_provided="department_id" in request.data,
                openings_count=int(data.get("openings_count", 1)),
                stipend_paise=data.get("stipend_paise"),
                application_deadline=deadline_dt,
                status=str(data.get("status") or InternshipOpportunityStatus.OPEN),
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_internship_opportunities(tenant_id=tenant_id, rows=[opp])
            return 201, dict(InternshipOpportunitySerializer(enriched[0]).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST /api/v1/industryops/internships/",
            request_payload=payload,
            handler=_create_action,
        )


class InternshipOpportunityDetailView(TenantBoundAPIView):
    """Retrieve or update a scoped InternshipOpportunity opening."""

    serializer_class = InternshipOpportunitySerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(
                read=INTERNSHIP_MANAGE_PERMISSIONS,
                write=INTERNSHIP_MANAGE_PERMISSIONS,
            )(),
        ]

    @extend_schema(responses={200: InternshipOpportunitySerializer})
    def get(self, request: Request, opportunity_id: uuid.UUID) -> Response:
        _assert_supported_query_params(request, allowed=frozenset())
        tenant_id, _, _ = _ctx_ids(request)
        assert_has_any_permission(
            _caller_permissions(request),
            INTERNSHIP_MANAGE_PERMISSIONS,
            detail=(
                "Viewing internship opportunities requires "
                "industryops.internships.manage permission."
            ),
        )
        opp = get_internship_opportunity_for_scope(
            tenant_id=tenant_id,
            opportunity_id=opportunity_id,
            scope=_scope_obj(request),
            action_label="Viewing this internship opportunity",
        )
        enriched = enrich_internship_opportunities(tenant_id=tenant_id, rows=[opp])
        return Response(InternshipOpportunitySerializer(enriched[0]).data, status=200)

    @extend_schema(
        request=InternshipOpportunityUpdateSerializer,
        responses={200: InternshipOpportunitySerializer},
    )
    def patch(self, request: Request, opportunity_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = InternshipOpportunityUpdateSerializer(
            data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        opp = update_internship_opportunity(
            tenant_id=tenant_id,
            opportunity_id=opportunity_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            title=data.get("title"),
            description=data.get("description"),
            mou_id=data.get("mou_id"),
            mou_provided="mou_id" in request.data,
            department_id=data.get("department_id"),
            department_provided="department_id" in request.data,
            openings_count=data.get("openings_count"),
            stipend_paise=data.get("stipend_paise"),
            stipend_provided="stipend_paise" in request.data,
            application_deadline=data.get("application_deadline"),
            deadline_provided="application_deadline" in request.data,
            status=data.get("status"),
            expected_updated_at=data.get("expected_updated_at"),
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        enriched = enrich_internship_opportunities(tenant_id=tenant_id, rows=[opp])
        return Response(InternshipOpportunitySerializer(enriched[0]).data, status=200)


class InternshipApplicationListCreateView(TenantBoundAPIView):
    """List or nominate students (POST fail-closed pending GOV-024)."""

    serializer_class = InternshipApplicationSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(
                read=INTERNSHIP_MANAGE_PERMISSIONS,
                write=INTERNSHIP_MANAGE_PERMISSIONS,
            )(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "opportunity_id", OpenApiTypes.UUID, "Filter by opportunity UUID."
            ),
            _query_param("company_id", OpenApiTypes.UUID, "Filter by partner UUID."),
            _query_param(
                "status",
                OpenApiTypes.STR,
                "Filter by application status.",
                enum=list(InternshipApplicationStatus.values),
            ),
            _query_param(
                "department_id", OpenApiTypes.UUID, "Filter by student department UUID."
            ),
        ],
        responses={200: InternshipApplicationSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "opportunity_id",
                "company_id",
                "status",
                "department_id",
                "page",
                "page_size",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_internship_applications_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            opportunity_id=_coerce_optional_uuid(
                request.query_params.get("opportunity_id"), param_name="opportunity_id"
            ),
            company_id=_coerce_optional_uuid(
                request.query_params.get("company_id"), param_name="company_id"
            ),
            status=(request.query_params.get("status") or "").strip() or None,
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = InternshipApplicationSerializer(
            enrich_internship_applications(tenant_id=tenant_id, rows=rows), many=True
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=InternshipApplicationCreateSerializer,
        responses={
            201: InternshipApplicationSerializer,
            400: OpenApiResponse(
                description="Prohibited age/contact/WITHDRAWN/INACTIVE"
            ),
            403: OpenApiResponse(
                description="Blocked by GOV-024 fail-closed gate or RBAC"
            ),
            409: OpenApiResponse(description="Duplicate nomination or capacity race"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = InternshipApplicationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        payload = {
            "opportunity_id": str(data["opportunity_id"]),
            "student_profile_id": str(data["student_profile_id"]),
            "notes": str(data.get("notes") or ""),
        }

        def _create_action() -> tuple[int, dict[str, Any]]:
            row = create_internship_application(
                tenant_id=tenant_id,
                opportunity_id=data["opportunity_id"],
                student_profile_id=data["student_profile_id"],
                recorded_by_membership_id=actor_member_id,
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                notes=str(data.get("notes") or ""),
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_internship_applications(tenant_id=tenant_id, rows=[row])
            return 201, dict(InternshipApplicationSerializer(enriched[0]).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST /api/v1/industryops/internship-applications/",
            request_payload=payload,
            handler=_create_action,
        )


class InternshipApplicationDetailView(TenantBoundAPIView):
    """Retrieve or update an InternshipApplication (mutations gated by GOV-024)."""

    serializer_class = InternshipApplicationSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(
                read=INTERNSHIP_MANAGE_PERMISSIONS,
                write=INTERNSHIP_MANAGE_PERMISSIONS,
            )(),
        ]

    @extend_schema(responses={200: InternshipApplicationSerializer})
    def get(self, request: Request, application_id: uuid.UUID) -> Response:
        _assert_supported_query_params(request, allowed=frozenset())
        tenant_id, _, _ = _ctx_ids(request)
        assert_has_any_permission(
            _caller_permissions(request),
            INTERNSHIP_MANAGE_PERMISSIONS,
            detail=(
                "Viewing internship applications requires "
                "industryops.internships.manage permission."
            ),
        )
        row = get_internship_application_for_scope(
            tenant_id=tenant_id,
            application_id=application_id,
            scope=_scope_obj(request),
            action_label="Viewing this internship application",
        )
        enriched = enrich_internship_applications(tenant_id=tenant_id, rows=[row])
        return Response(InternshipApplicationSerializer(enriched[0]).data, status=200)

    @extend_schema(
        request=InternshipApplicationUpdateSerializer,
        responses={
            200: InternshipApplicationSerializer,
            403: OpenApiResponse(description="Blocked by GOV-024 gate or RBAC/scope"),
            409: OpenApiResponse(description="Capacity FILLED or invalid transition"),
        },
    )
    def patch(self, request: Request, application_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = InternshipApplicationUpdateSerializer(
            data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        row = update_internship_application(
            tenant_id=tenant_id,
            application_id=application_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            status=data.get("status"),
            notes=data.get("notes"),
            expected_updated_at=data.get("expected_updated_at"),
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        enriched = enrich_internship_applications(tenant_id=tenant_id, rows=[row])
        return Response(InternshipApplicationSerializer(enriched[0]).data, status=200)


class StudentInternshipListCreateView(TenantBoundAPIView):
    """List or explicitly create OFFERED StudentInternship rows (GOV-024 gated)."""

    serializer_class = StudentInternshipSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(
                read=INTERNSHIP_MANAGE_PERMISSIONS,
                write=INTERNSHIP_MANAGE_PERMISSIONS,
            )(),
        ]

    @extend_schema(
        parameters=[
            _query_param("company_id", OpenApiTypes.UUID, "Filter by partner UUID."),
            _query_param(
                "opportunity_id", OpenApiTypes.UUID, "Filter by opportunity UUID."
            ),
            _query_param(
                "status",
                OpenApiTypes.STR,
                "Filter by placement status.",
                enum=list(StudentInternshipStatus.values),
            ),
            _query_param(
                "department_id", OpenApiTypes.UUID, "Filter by student department UUID."
            ),
            _query_param(
                "converted_to_full_time",
                OpenApiTypes.BOOL,
                "Filter by PPO conversion flag.",
            ),
        ],
        responses={200: StudentInternshipSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "company_id",
                "opportunity_id",
                "status",
                "department_id",
                "converted_to_full_time",
                "page",
                "page_size",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_student_internships_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            company_id=_coerce_optional_uuid(
                request.query_params.get("company_id"), param_name="company_id"
            ),
            opportunity_id=_coerce_optional_uuid(
                request.query_params.get("opportunity_id"), param_name="opportunity_id"
            ),
            status=(request.query_params.get("status") or "").strip() or None,
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            converted_to_full_time=_coerce_optional_bool(
                request.query_params.get("converted_to_full_time"),
                param_name="converted_to_full_time",
            ),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = StudentInternshipSerializer(
            enrich_student_internships(tenant_id=tenant_id, rows=rows), many=True
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=StudentInternshipCreateSerializer,
        responses={
            201: StudentInternshipSerializer,
            400: OpenApiResponse(
                description="Non-OFFERED status, prohibited PII/DOB, or bad dates"
            ),
            403: OpenApiResponse(description="Blocked by GOV-024 gate or RBAC/scope"),
            409: OpenApiResponse(
                description="Duplicate application link or invalid state"
            ),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = StudentInternshipCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        end_dt = data.get("end_date")
        payload = {
            "student_profile_id": str(data["student_profile_id"]),
            "company_id": str(data["company_id"]),
            "opportunity_id": (
                str(data["opportunity_id"]) if data.get("opportunity_id") else None
            ),
            "application_id": (
                str(data["application_id"]) if data.get("application_id") else None
            ),
            "faculty_mentor_membership_id": (
                str(data["faculty_mentor_membership_id"])
                if data.get("faculty_mentor_membership_id")
                else None
            ),
            "role_title": str(data["role_title"]),
            "start_date": data["start_date"].isoformat(),
            "end_date": end_dt.isoformat() if end_dt is not None else None,
            "status": str(data.get("status") or StudentInternshipStatus.OFFERED),
            "converted_to_full_time": bool(data.get("converted_to_full_time", False)),
            "certificate_file_id": (
                str(data["certificate_file_id"])
                if data.get("certificate_file_id")
                else None
            ),
        }

        def _create_action() -> tuple[int, dict[str, Any]]:
            row = create_student_internship(
                tenant_id=tenant_id,
                student_profile_id=data["student_profile_id"],
                company_id=data["company_id"],
                role_title=str(data["role_title"]),
                start_date=data["start_date"],
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                opportunity_id=data.get("opportunity_id"),
                application_id=data.get("application_id"),
                faculty_mentor_membership_id=data.get("faculty_mentor_membership_id"),
                end_date=end_dt,
                status=str(data.get("status") or StudentInternshipStatus.OFFERED),
                converted_to_full_time=bool(data.get("converted_to_full_time", False)),
                certificate_file_id=data.get("certificate_file_id"),
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_student_internships(tenant_id=tenant_id, rows=[row])
            return 201, dict(StudentInternshipSerializer(enriched[0]).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST /api/v1/industryops/student-internships/",
            request_payload=payload,
            handler=_create_action,
        )


class StudentInternshipDetailView(TenantBoundAPIView):
    """Retrieve or update a StudentInternship placement record."""

    serializer_class = StudentInternshipSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(
                read=INTERNSHIP_MANAGE_PERMISSIONS,
                write=INTERNSHIP_MANAGE_PERMISSIONS,
            )(),
        ]

    @extend_schema(responses={200: StudentInternshipSerializer})
    def get(self, request: Request, internship_id: uuid.UUID) -> Response:
        _assert_supported_query_params(request, allowed=frozenset())
        tenant_id, _, _ = _ctx_ids(request)
        assert_has_any_permission(
            _caller_permissions(request),
            INTERNSHIP_MANAGE_PERMISSIONS,
            detail=(
                "Viewing student internships requires "
                "industryops.internships.manage permission."
            ),
        )
        row = get_student_internship_for_scope(
            tenant_id=tenant_id,
            internship_id=internship_id,
            scope=_scope_obj(request),
            action_label="Viewing this student internship",
        )
        enriched = enrich_student_internships(tenant_id=tenant_id, rows=[row])
        return Response(StudentInternshipSerializer(enriched[0]).data, status=200)

    @extend_schema(
        request=StudentInternshipUpdateSerializer,
        responses={200: StudentInternshipSerializer},
    )
    def patch(self, request: Request, internship_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = StudentInternshipUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        row = update_student_internship(
            tenant_id=tenant_id,
            internship_id=internship_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            role_title=data.get("role_title"),
            end_date=data.get("end_date"),
            end_date_provided="end_date" in request.data,
            faculty_mentor_membership_id=data.get("faculty_mentor_membership_id"),
            mentor_provided="faculty_mentor_membership_id" in request.data,
            status=data.get("status"),
            converted_to_full_time=data.get("converted_to_full_time"),
            certificate_file_id=data.get("certificate_file_id"),
            certificate_provided="certificate_file_id" in request.data,
            expected_updated_at=data.get("expected_updated_at"),
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        enriched = enrich_student_internships(tenant_id=tenant_id, rows=[row])
        return Response(StudentInternshipSerializer(enriched[0]).data, status=200)


class StudentInternshipCertificateUploadUrlView(TenantBoundAPIView):
    """Issue PDF-only presigned upload URL for an internship completion certificate."""

    serializer_class = CompanyDocumentUploadUrlResponseSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=INTERNSHIP_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        request=InternshipCertificateUploadUrlRequestSerializer,
        responses={
            201: CompanyDocumentUploadUrlResponseSerializer,
            403: OpenApiResponse(
                description="Requires .internships.manage + org scope"
            ),
            415: OpenApiResponse(description="Non-PDF extension or MIME rejected"),
        },
    )
    def post(self, request: Request, internship_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        enforce_rate_limit(
            scope="documents_presign",
            identifier=f"{tenant_id}:{user_id}",
            max_attempts=20,
            window_seconds=60,
        )
        serializer = InternshipCertificateUploadUrlRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        result = create_internship_certificate_upload_url(
            tenant_id=tenant_id,
            internship_id=internship_id,
            original_filename=str(data["original_filename"]),
            mime_type=str(data["mime_type"]),
            size_bytes=int(data["size_bytes"]),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            uploaded_by_membership_id=actor_member_id,
            actor_user_id=user_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(
            {
                "file_record_id": str(result.file_record.id),
                "upload_url": result.upload_url,
                "headers": result.headers,
                "expires_in": result.expires_in,
                "s3_key": result.file_record.s3_key,
            },
            status=201,
        )


class StudentInternshipCertificateDownloadUrlView(TenantBoundAPIView):
    """Issue short-lived download URL for an internship completion certificate."""

    serializer_class = InternshipCertificateDownloadUrlResponseSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(read=INTERNSHIP_DOCUMENT_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "expires_in",
                OpenApiTypes.INT,
                "Requested signed TTL clamped to 60-300 seconds.",
            )
        ],
        responses={
            200: InternshipCertificateDownloadUrlResponseSerializer,
            403: OpenApiResponse(
                description="Restricted to .internships.manage + org scope; quarantined"
            ),
            404: OpenApiResponse(
                description="Internship or certificate missing / cross-tenant"
            ),
        },
    )
    def get(self, request: Request, internship_id: uuid.UUID) -> Response:
        _assert_supported_query_params(request, allowed={"expires_in"})
        tenant_id, _, member_id = _ctx_ids(request)
        raw_ttl = request.query_params.get("expires_in")
        expires_in = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS
        if raw_ttl is not None and raw_ttl != "":
            try:
                expires_in = int(raw_ttl)
            except ValueError as exc:
                raise ValidationDomainError(
                    "expires_in must be an integer between 60 and 300 seconds."
                ) from exc

        res = create_internship_certificate_download_url(
            tenant_id=tenant_id,
            internship_id=internship_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            caller_membership_id=member_id,
            expires_in=expires_in,
        )
        return Response(
            {
                "file_record_id": str(res.file_record.id),
                "download_url": res.download_url,
                "expires_in": res.expires_in,
                "expires_in_seconds": res.expires_in,
                "original_filename": res.file_record.original_filename,
                "mime_type": res.file_record.mime_type,
            },
            status=200,
        )


# ---------------------------------------------------------------------------
# M6.5: Industry Visits & Expert Sessions Views
# ---------------------------------------------------------------------------


class FacultyVisitListCreateView(TenantBoundAPIView):
    """List scoped industry visits or create PLANNED / backfilled COMPLETED visits."""

    http_method_names = ["get", "post", "head", "options"]
    serializer_class = IndustryOpsVisitSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=VISIT_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=VISIT_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "company_id", OpenApiTypes.UUID, "Filter by partner company UUID."
            ),
            _query_param(
                "department_id", OpenApiTypes.UUID, "Filter by hosting department UUID."
            ),
            _query_param(
                "campus_id", OpenApiTypes.UUID, "Filter by department campus UUID."
            ),
            _query_param(
                "status",
                OpenApiTypes.STR,
                "Filter by visit status.",
                enum=list(IndustryVisitStatus.values),
            ),
            _query_param(
                "date_from", OpenApiTypes.DATE, "Filter visit_date >= YYYY-MM-DD."
            ),
            _query_param(
                "date_to", OpenApiTypes.DATE, "Filter visit_date <= YYYY-MM-DD."
            ),
            _query_param(
                "search",
                OpenApiTypes.STR,
                "Search purpose, summary, or partner company name.",
            ),
        ],
        responses={200: IndustryOpsVisitSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "company_id",
                "department_id",
                "campus_id",
                "status",
                "date_from",
                "date_to",
                "search",
                "page",
                "page_size",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_visits_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            caller_roles=_caller_roles(request),
            company_id=_coerce_optional_uuid(
                request.query_params.get("company_id"), param_name="company_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            status=(request.query_params.get("status") or "").strip() or None,
            date_from=_coerce_optional_date(
                request.query_params.get("date_from"), param_name="date_from"
            ),
            date_to=_coerce_optional_date(
                request.query_params.get("date_to"), param_name="date_to"
            ),
            search=request.query_params.get("search"),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = IndustryOpsVisitSerializer(
            enrich_visits(tenant_id=tenant_id, rows=rows), many=True
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=IndustryOpsVisitCreateSerializer,
        responses={
            201: IndustryOpsVisitSerializer,
            400: OpenApiResponse(
                description=(
                    "Validation, INACTIVE company, past PLANNED, or future/"
                    "blank COMPLETED error"
                )
            ),
            403: OpenApiResponse(
                description=(
                    "Requires .visits.manage + org/faculty scope + writable sub"
                )
            ),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = IndustryOpsVisitCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        payload = {
            "company_id": str(data["company_id"]),
            "department_id": (
                str(data["department_id"]) if data.get("department_id") else None
            ),
            "lead_faculty_membership_id": (
                str(data["lead_faculty_membership_id"])
                if data.get("lead_faculty_membership_id")
                else None
            ),
            "visit_date": data["visit_date"].isoformat(),
            "purpose": str(data["purpose"]),
            "participant_count": int(data.get("participant_count", 1)),
            "summary": str(data.get("summary") or "").strip(),
            "status": str(data["status"]),
        }

        def _handler() -> tuple[int, dict[str, Any]]:
            visit = create_visit(
                tenant_id=tenant_id,
                company_id=data["company_id"],
                department_id=data.get("department_id"),
                lead_faculty_membership_id=data.get("lead_faculty_membership_id"),
                visit_date=data["visit_date"],
                purpose=str(data["purpose"]),
                participant_count=int(data.get("participant_count", 1)),
                participant_count_provided="participant_count" in request.data,
                summary=str(data.get("summary") or ""),
                status=str(data["status"]),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                caller_roles=_caller_roles(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_visits(tenant_id=tenant_id, rows=[visit])
            return 201, cast(
                dict[str, Any], IndustryOpsVisitSerializer(enriched[0]).data
            )

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST /api/v1/industryops/visits/",
            request_payload=payload,
            handler=_handler,
        )


class FacultyVisitDetailView(TenantBoundAPIView):
    """Retrieve or update/transition/correct a scoped industry visit (no DELETE)."""

    http_method_names = ["get", "patch", "head", "options"]
    serializer_class = IndustryOpsVisitSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=VISIT_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=VISIT_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(responses={200: IndustryOpsVisitSerializer})
    def get(self, request: Request, visit_id: uuid.UUID) -> Response:
        _assert_supported_query_params(request, allowed=set())
        tenant_id, _, _ = _ctx_ids(request)
        assert_has_any_permission(
            _caller_permissions(request),
            VISIT_VIEW_PERMISSIONS,
            detail=(
                "Viewing industry visits requires industryops.visits.manage or "
                "industryops.companies.view permission."
            ),
        )
        visit = get_visit_for_scope(
            tenant_id=tenant_id,
            visit_id=visit_id,
            scope=_scope_obj(request),
            caller_roles=_caller_roles(request),
            caller_permissions=_caller_permissions(request),
            action_label="Viewing this industry visit",
        )
        enriched = enrich_visits(tenant_id=tenant_id, rows=[visit])
        return Response(IndustryOpsVisitSerializer(enriched[0]).data, status=200)

    @extend_schema(
        request=IndustryOpsVisitUpdateSerializer,
        responses={
            200: IndustryOpsVisitSerializer,
            400: OpenApiResponse(
                description=(
                    "Validation, missing expected_updated_at on COMPLETED, "
                    "or immutable FK change"
                )
            ),
            403: OpenApiResponse(
                description="Requires .visits.manage + org/faculty scope"
            ),
            409: OpenApiResponse(
                description="CONFLICT (stale updated_at) or INVALID_STATE_TRANSITION"
            ),
        },
    )
    def patch(self, request: Request, visit_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = IndustryOpsVisitUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        visit = update_visit(
            tenant_id=tenant_id,
            visit_id=visit_id,
            actor_membership_id=actor_member_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            caller_roles=_caller_roles(request),
            actor_user_id=user_id,
            company_id=data.get("company_id"),
            company_provided="company_id" in request.data,
            department_id=data.get("department_id"),
            department_provided="department_id" in request.data,
            lead_faculty_membership_id=data.get("lead_faculty_membership_id"),
            lead_provided="lead_faculty_membership_id" in request.data,
            visit_date=data.get("visit_date"),
            purpose=data.get("purpose"),
            participant_count=data.get("participant_count"),
            participant_count_provided="participant_count" in request.data,
            summary=data.get("summary"),
            summary_provided="summary" in request.data,
            status=data.get("status"),
            expected_updated_at=data.get("expected_updated_at"),
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        enriched = enrich_visits(tenant_id=tenant_id, rows=[visit])
        return Response(IndustryOpsVisitSerializer(enriched[0]).data, status=200)


class ExpertSessionListCreateView(TenantBoundAPIView):
    """List scoped expert sessions or create SCHEDULED/COMPLETED rows."""

    http_method_names = ["get", "post", "head", "options"]
    serializer_class = ExpertSessionSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=EXPERT_SESSION_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=EXPERT_SESSION_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "company_id", OpenApiTypes.UUID, "Filter by partner company UUID."
            ),
            _query_param(
                "department_id", OpenApiTypes.UUID, "Filter by hosting department UUID."
            ),
            _query_param(
                "campus_id", OpenApiTypes.UUID, "Filter by department campus UUID."
            ),
            _query_param(
                "status",
                OpenApiTypes.STR,
                "Filter by expert session status.",
                enum=list(ExpertSessionStatus.values),
            ),
            _query_param(
                "date_from",
                OpenApiTypes.DATE,
                "Filter session_date >= start of YYYY-MM-DD in tenant timezone.",
            ),
            _query_param(
                "date_to",
                OpenApiTypes.DATE,
                "Filter session_date <= end of YYYY-MM-DD in tenant timezone.",
            ),
            _query_param(
                "search",
                OpenApiTypes.STR,
                "Search topic, speaker_name, designation, or partner company name.",
            ),
        ],
        responses={200: ExpertSessionSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "company_id",
                "department_id",
                "campus_id",
                "status",
                "date_from",
                "date_to",
                "search",
                "page",
                "page_size",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_expert_sessions_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            caller_roles=_caller_roles(request),
            company_id=_coerce_optional_uuid(
                request.query_params.get("company_id"), param_name="company_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            status=(request.query_params.get("status") or "").strip() or None,
            date_from=_coerce_optional_date(
                request.query_params.get("date_from"), param_name="date_from"
            ),
            date_to=_coerce_optional_date(
                request.query_params.get("date_to"), param_name="date_to"
            ),
            search=request.query_params.get("search"),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = ExpertSessionSerializer(
            enrich_expert_sessions(tenant_id=tenant_id, rows=rows), many=True
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=ExpertSessionCreateSerializer,
        responses={
            201: ExpertSessionSerializer,
            400: OpenApiResponse(
                description=(
                    "Validation, naive session_date, INACTIVE company, past "
                    "SCHEDULED, or future COMPLETED error"
                )
            ),
            403: OpenApiResponse(
                description=(
                    "Requires .visits.manage or .companies.manage + org/faculty scope"
                )
            ),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = ExpertSessionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        payload = {
            "company_id": str(data["company_id"]),
            "department_id": (
                str(data["department_id"]) if data.get("department_id") else None
            ),
            "coordinator_membership_id": (
                str(data["coordinator_membership_id"])
                if data.get("coordinator_membership_id")
                else None
            ),
            "speaker_name": str(data["speaker_name"]),
            "speaker_designation": str(data.get("speaker_designation") or "").strip(),
            "topic": str(data["topic"]),
            "session_date": data["session_date"].isoformat(),
            "attendee_count": data.get("attendee_count"),
            "status": str(data["status"]),
        }

        def _handler() -> tuple[int, dict[str, Any]]:
            session = create_expert_session(
                tenant_id=tenant_id,
                company_id=data["company_id"],
                department_id=data.get("department_id"),
                coordinator_membership_id=data.get("coordinator_membership_id"),
                speaker_name=str(data["speaker_name"]),
                speaker_designation=str(data.get("speaker_designation") or ""),
                topic=str(data["topic"]),
                session_date=data["session_date"],
                attendee_count=data.get("attendee_count"),
                attendee_count_provided="attendee_count" in request.data,
                status=str(data["status"]),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                caller_roles=_caller_roles(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_expert_sessions(tenant_id=tenant_id, rows=[session])
            return 201, cast(dict[str, Any], ExpertSessionSerializer(enriched[0]).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST /api/v1/industryops/expert-sessions/",
            request_payload=payload,
            handler=_handler,
        )


class ExpertSessionDetailView(TenantBoundAPIView):
    """Retrieve or update/transition/correct a scoped expert session (no DELETE)."""

    http_method_names = ["get", "patch", "head", "options"]
    serializer_class = ExpertSessionSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=EXPERT_SESSION_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=EXPERT_SESSION_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(responses={200: ExpertSessionSerializer})
    def get(self, request: Request, session_id: uuid.UUID) -> Response:
        _assert_supported_query_params(request, allowed=set())
        tenant_id, _, _ = _ctx_ids(request)
        assert_has_any_permission(
            _caller_permissions(request),
            EXPERT_SESSION_VIEW_PERMISSIONS,
            detail=(
                "Viewing expert sessions requires industryops.visits.manage,"
                " industryops.companies.manage, or industryops.companies.view."
            ),
        )
        session = get_expert_session_for_scope(
            tenant_id=tenant_id,
            session_id=session_id,
            scope=_scope_obj(request),
            caller_roles=_caller_roles(request),
            caller_permissions=_caller_permissions(request),
            action_label="Viewing this expert session",
        )
        enriched = enrich_expert_sessions(tenant_id=tenant_id, rows=[session])
        return Response(ExpertSessionSerializer(enriched[0]).data, status=200)

    @extend_schema(
        request=ExpertSessionUpdateSerializer,
        responses={
            200: ExpertSessionSerializer,
            400: OpenApiResponse(
                description=(
                    "Validation, naive session_date, missing expected_updated_at "
                    "on COMPLETED, or immutable FK change"
                )
            ),
            403: OpenApiResponse(
                description=(
                    "Requires .visits.manage or .companies.manage + org/faculty scope"
                )
            ),
            409: OpenApiResponse(
                description="CONFLICT (stale updated_at) or INVALID_STATE_TRANSITION"
            ),
        },
    )
    def patch(self, request: Request, session_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = ExpertSessionUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        session = update_expert_session(
            tenant_id=tenant_id,
            session_id=session_id,
            actor_membership_id=actor_member_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            caller_roles=_caller_roles(request),
            actor_user_id=user_id,
            company_id=data.get("company_id"),
            company_provided="company_id" in request.data,
            department_id=data.get("department_id"),
            department_provided="department_id" in request.data,
            coordinator_membership_id=data.get("coordinator_membership_id"),
            coordinator_provided="coordinator_membership_id" in request.data,
            speaker_name=data.get("speaker_name"),
            speaker_designation=data.get("speaker_designation"),
            speaker_designation_provided="speaker_designation" in request.data,
            topic=data.get("topic"),
            session_date=data.get("session_date"),
            attendee_count=data.get("attendee_count"),
            attendee_count_provided="attendee_count" in request.data,
            status=data.get("status"),
            expected_updated_at=data.get("expected_updated_at"),
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        enriched = enrich_expert_sessions(tenant_id=tenant_id, rows=[session])
        return Response(ExpertSessionSerializer(enriched[0]).data, status=200)


class SponsorableResearchProjectOptionListView(TenantBoundAPIView):
    """Paginated selector returning unsponsored in-scope ResearchProject options."""

    serializer_class = SponsorableResearchProjectOptionSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(read=SPONSORED_PROJECT_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "campus_id",
                OpenApiTypes.UUID,
                "Filter candidate projects by campus UUID.",
            ),
            _query_param(
                "department_id",
                OpenApiTypes.UUID,
                "Filter candidate projects by department UUID.",
            ),
            _query_param(
                "target_status",
                OpenApiTypes.STR,
                "Target sponsorship status (COMPLETED includes COMPLETED projects).",
                enum=[
                    SponsoredProjectStatus.PROPOSED,
                    SponsoredProjectStatus.ACTIVE,
                    SponsoredProjectStatus.COMPLETED,
                ],
            ),
            _query_param(
                "search",
                OpenApiTypes.STR,
                "Search project_code or title.",
            ),
        ],
        responses={
            200: SponsorableResearchProjectOptionSerializer(many=True),
            400: OpenApiResponse(
                description="Invalid filter parameter or target_status"
            ),
            403: OpenApiResponse(
                description="Requires .sponsored_projects.manage + non-OWNED_ONLY scope"
            ),
        },
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "campus_id",
                "department_id",
                "target_status",
                "search",
                "page",
                "page_size",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_sponsorable_research_project_options_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            target_status=request.query_params.get("target_status") or None,
            search=request.query_params.get("search"),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = SponsorableResearchProjectOptionSerializer(
            enrich_sponsorable_research_project_options(tenant_id=tenant_id, rows=rows),
            many=True,
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)


class SponsoredProjectListCreateView(TenantBoundAPIView):
    """List scoped SponsoredProjects or create with mandatory Idempotency-Key."""

    serializer_class = SponsoredProjectSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=SPONSORED_PROJECT_MANAGE_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=SPONSORED_PROJECT_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "campus_id",
                OpenApiTypes.UUID,
                "Filter by campus UUID.",
            ),
            _query_param(
                "department_id",
                OpenApiTypes.UUID,
                "Filter by department UUID.",
            ),
            _query_param(
                "company_id",
                OpenApiTypes.UUID,
                "Filter by partner company UUID.",
            ),
            _query_param(
                "mou_id",
                OpenApiTypes.UUID,
                "Filter by linked MoU agreement UUID.",
            ),
            _query_param(
                "status",
                OpenApiTypes.STR,
                "Filter by sponsored project status.",
                enum=list(SponsoredProjectStatus.values),
            ),
            _query_param(
                "search",
                OpenApiTypes.STR,
                "Search title, partner company, MoU reference, or ResearchProject.",
            ),
        ],
        responses={
            200: SponsoredProjectSerializer(many=True),
            400: OpenApiResponse(description="Invalid filter parameter"),
            403: OpenApiResponse(
                description="Requires .sponsored_projects.manage + non-OWNED_ONLY scope"
            ),
        },
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "campus_id",
                "department_id",
                "company_id",
                "mou_id",
                "status",
                "search",
                "page",
                "page_size",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_sponsored_projects_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            company_id=_coerce_optional_uuid(
                request.query_params.get("company_id"), param_name="company_id"
            ),
            mou_id=_coerce_optional_uuid(
                request.query_params.get("mou_id"), param_name="mou_id"
            ),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            status_filter=request.query_params.get("status") or None,
            search=request.query_params.get("search"),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = SponsoredProjectSerializer(
            enrich_sponsored_projects(tenant_id=tenant_id, rows=rows),
            many=True,
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param(required=True)],
        request=SponsoredProjectCreateSerializer,
        responses={
            201: SponsoredProjectSerializer,
            400: OpenApiResponse(
                description="Missing Idempotency-Key or validation/scope/XOR error"
            ),
            403: OpenApiResponse(
                description="RBAC, OWNED_ONLY, GOV-004, quota, or subscription error"
            ),
            404: OpenApiResponse(description="Referenced ResearchProject not found"),
            409: OpenApiResponse(
                description="Duplicate research_project_id link or ineligible RP state"
            ),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        _parse_idempotency_key_header(request, mandatory=True)

        serializer = SponsoredProjectCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        raw_inline = data.get("create_research_project")
        inline_input: InlineResearchProjectCreateInput | None = None
        if isinstance(raw_inline, dict):
            raw_inn = raw_inline.get("innovation")
            inn_input = (
                InnovationProjectInput(
                    problem_statement=str(raw_inn.get("problem_statement", "")),
                    trl_level=int(raw_inn.get("trl_level", 1)),
                    incubation_stage=str(
                        raw_inn.get("incubation_stage", IncubationStage.IDEATION)
                    ),
                    target_sector=str(raw_inn.get("target_sector", "")),
                )
                if isinstance(raw_inn, dict)
                else None
            )
            inline_input = InlineResearchProjectCreateInput(
                department_id=raw_inline["department_id"],
                campus_id=raw_inline.get("campus_id"),
                project_code=str(raw_inline["project_code"]),
                title=str(raw_inline["title"]),
                description=str(raw_inline.get("description") or ""),
                project_type=str(raw_inline["project_type"]),
                principal_investigator_id=raw_inline.get("principal_investigator_id"),
                start_date=raw_inline.get("start_date"),
                expected_end_date=raw_inline.get("expected_end_date"),
                initial_status=str(raw_inline["initial_status"]),
                innovation=inn_input,
            )

        campus_provided = isinstance(request.data, dict) and "campus_id" in request.data
        department_provided = (
            isinstance(request.data, dict) and "department_id" in request.data
        )
        start_dt = data.get("start_date")
        end_dt = data.get("end_date")
        payload = {
            "company_id": str(data["company_id"]),
            "mou_id": str(data["mou_id"]) if data.get("mou_id") else None,
            "campus_id": str(data["campus_id"]) if data.get("campus_id") else None,
            "campus_provided": campus_provided,
            "department_id": (
                str(data["department_id"]) if data.get("department_id") else None
            ),
            "department_provided": department_provided,
            "title": str(data["title"]),
            "sponsorship_amount_paise": int(data["sponsorship_amount_paise"]),
            "start_date": start_dt.isoformat() if start_dt is not None else None,
            "end_date": end_dt.isoformat() if end_dt is not None else None,
            "status": str(data["status"]),
            "research_project_id": (
                str(data["research_project_id"])
                if data.get("research_project_id")
                else None
            ),
            "create_research_project": (
                {
                    "department_id": str(inline_input.department_id),
                    "campus_id": (
                        str(inline_input.campus_id) if inline_input.campus_id else None
                    ),
                    "project_code": inline_input.project_code,
                    "title": inline_input.title,
                    "description": inline_input.description,
                    "project_type": inline_input.project_type,
                    "principal_investigator_id": (
                        str(inline_input.principal_investigator_id)
                        if inline_input.principal_investigator_id
                        else None
                    ),
                    "initial_status": inline_input.initial_status,
                    "start_date": (
                        inline_input.start_date.isoformat()
                        if inline_input.start_date is not None
                        else None
                    ),
                    "expected_end_date": (
                        inline_input.expected_end_date.isoformat()
                        if inline_input.expected_end_date is not None
                        else None
                    ),
                    "innovation": (
                        {
                            "problem_statement": (
                                inline_input.innovation.problem_statement
                            ),
                            "trl_level": inline_input.innovation.trl_level,
                            "incubation_stage": (
                                inline_input.innovation.incubation_stage
                            ),
                            "target_sector": inline_input.innovation.target_sector,
                        }
                        if inline_input.innovation is not None
                        else None
                    ),
                }
                if inline_input is not None
                else None
            ),
        }

        def _handler() -> tuple[int, dict[str, Any]]:
            sp = create_sponsored_project(
                tenant_id=tenant_id,
                company_id=data["company_id"],
                mou_id=data.get("mou_id"),
                campus_id=data.get("campus_id"),
                campus_provided=campus_provided,
                department_id=data.get("department_id"),
                department_provided=department_provided,
                title=str(data["title"]),
                sponsorship_amount_paise=int(data["sponsorship_amount_paise"]),
                start_date=data.get("start_date"),
                end_date=data.get("end_date"),
                status=str(data["status"]),
                research_project_id=data.get("research_project_id"),
                create_research_project=inline_input,
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
                request_id=_req_id(request),
            )
            enriched = enrich_sponsored_projects(tenant_id=tenant_id, rows=[sp])
            return 201, cast(
                dict[str, Any], SponsoredProjectSerializer(enriched[0]).data
            )

        return _run_mandatory_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST /api/v1/industryops/sponsored-projects/",
            request_payload=payload,
            handler=_handler,
        )


class SponsoredProjectDetailView(TenantBoundAPIView):
    """Retrieve or update/amend a scoped SponsoredProject (no DELETE -> 405)."""

    serializer_class = SponsoredProjectSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=SPONSORED_PROJECT_MANAGE_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=SPONSORED_PROJECT_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        responses={
            200: SponsoredProjectSerializer,
            400: OpenApiResponse(description="Unsupported query parameter"),
            403: OpenApiResponse(
                description="Requires .sponsored_projects.manage + non-OWNED_ONLY scope"
            ),
            404: OpenApiResponse(description="Sponsored project not found"),
        }
    )
    def get(self, request: Request, sponsored_project_id: uuid.UUID) -> Response:
        _assert_supported_query_params(request, allowed=set())
        tenant_id, _, _ = _ctx_ids(request)
        assert_has_any_permission(
            _caller_permissions(request),
            SPONSORED_PROJECT_MANAGE_PERMISSIONS,
            detail=(
                "Viewing sponsored projects requires "
                "industryops.sponsored_projects.manage permission."
            ),
        )
        sp = get_sponsored_project_for_scope(
            tenant_id=tenant_id,
            sponsored_project_id=sponsored_project_id,
            scope=_scope_obj(request),
            action_label="Viewing this sponsored project",
        )
        enriched = enrich_sponsored_projects(tenant_id=tenant_id, rows=[sp])
        return Response(SponsoredProjectSerializer(enriched[0]).data, status=200)

    @extend_schema(
        request=SponsoredProjectUpdateSerializer,
        responses={
            200: SponsoredProjectSerializer,
            400: OpenApiResponse(
                description=(
                    "Missing amendment_reason, expected_updated_at, or invalid field"
                )
            ),
            403: OpenApiResponse(
                description="Requires .sponsored_projects.manage + non-OWNED_ONLY scope"
            ),
            404: OpenApiResponse(description="Sponsored project not found"),
            409: OpenApiResponse(
                description="Stale expected_updated_at or invalid state transition"
            ),
        },
    )
    def patch(self, request: Request, sponsored_project_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = SponsoredProjectUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        sp = update_sponsored_project(
            tenant_id=tenant_id,
            sponsored_project_id=sponsored_project_id,
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            title=data.get("title"),
            mou_id=data.get("mou_id"),
            mou_id_provided="mou_id" in request.data,
            start_date=data.get("start_date"),
            start_date_provided="start_date" in request.data,
            end_date=data.get("end_date"),
            end_date_provided="end_date" in request.data,
            sponsorship_amount_paise=data.get("sponsorship_amount_paise"),
            amendment_reason=data.get("amendment_reason"),
            status=data.get("status"),
            expected_updated_at=data.get("expected_updated_at"),
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
            request_id=_req_id(request),
        )
        enriched = enrich_sponsored_projects(tenant_id=tenant_id, rows=[sp])
        return Response(SponsoredProjectSerializer(enriched[0]).data, status=200)


class SponsoredProjectSowUploadUrlView(TenantBoundAPIView):
    """Issue a scoped PDF-only presigned upload URL for a SponsoredProject SOW."""

    serializer_class = CompanyDocumentUploadUrlResponseSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=SPONSORED_PROJECT_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=SponsoredProjectSowUploadUrlRequestSerializer,
        responses={
            201: CompanyDocumentUploadUrlResponseSerializer,
            403: OpenApiResponse(
                description=(
                    "Requires .sponsored_projects.manage + non-OWNED_ONLY org scope"
                )
            ),
            404: OpenApiResponse(description="Sponsored project not found"),
            413: OpenApiResponse(description="File too large"),
            415: OpenApiResponse(description="Non-PDF extension or MIME rejected"),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
            429: OpenApiResponse(description="Rate limit exceeded"),
        },
    )
    def post(self, request: Request, sponsored_project_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        enforce_rate_limit(
            scope="documents_presign",
            identifier=f"{tenant_id}:{user_id}",
            max_attempts=20,
            window_seconds=60,
        )
        serializer = SponsoredProjectSowUploadUrlRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        payload = {
            "sponsored_project_id": str(sponsored_project_id),
            "original_filename": str(data["original_filename"]),
            "mime_type": str(data["mime_type"]),
            "size_bytes": int(data["size_bytes"]),
        }

        def _handler() -> tuple[int, dict[str, Any]]:
            result = create_sponsored_project_sow_upload_url(
                tenant_id=tenant_id,
                sponsored_project_id=sponsored_project_id,
                original_filename=str(data["original_filename"]),
                mime_type=str(data["mime_type"]),
                size_bytes=int(data["size_bytes"]),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                uploaded_by_membership_id=actor_member_id,
                actor_user_id=user_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            return 201, {
                "file_record_id": str(result.file_record.id),
                "upload_url": result.upload_url,
                "headers": result.headers,
                "expires_in": result.expires_in,
                "s3_key": result.file_record.s3_key,
            }

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=(
                f"POST /api/v1/industryops/sponsored-projects/"
                f"{sponsored_project_id}/sow/upload-url/"
            ),
            request_payload=payload,
            handler=_handler,
        )


class SponsoredProjectSowConfirmView(TenantBoundAPIView):
    """Verify complete PDF structure/AV & associate an SOW upload with a project."""

    serializer_class = SponsoredProjectSowConfirmResponseSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=SPONSORED_PROJECT_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=SponsoredProjectSowConfirmRequestSerializer,
        responses={
            200: SponsoredProjectSowConfirmResponseSerializer,
            400: OpenApiResponse(
                description="Malformed S3 path, blank title, or truncated/invalid PDF"
            ),
            403: OpenApiResponse(
                description=(
                    "Requires .sponsored_projects.manage + org scope or quarantine"
                )
            ),
            404: OpenApiResponse(
                description="Sponsored project or FileRecord not found"
            ),
            409: OpenApiResponse(
                description="SOW conflict / already attached elsewhere"
            ),
            415: OpenApiResponse(
                description="Non-PDF extension, MIME, or magic-byte mismatch"
            ),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request, sponsored_project_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = SponsoredProjectSowConfirmRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        payload = {
            "sponsored_project_id": str(sponsored_project_id),
            "file_record_id": str(data["file_record_id"]),
            "title": data.get("title"),
        }

        def _handler() -> tuple[int, dict[str, Any], bool]:
            res = confirm_sponsored_project_sow_upload(
                tenant_id=tenant_id,
                sponsored_project_id=sponsored_project_id,
                file_record_id=data["file_record_id"],
                title=data.get("title"),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                caller_membership_id=actor_member_id,
                actor_user_id=user_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
                request_id=_req_id(request),
            )
            should_cache = res.file_record.upload_status == FileUploadStatus.AVAILABLE
            return (
                200,
                {
                    "document_id": str(res.document.id),
                    "sponsored_project_id": str(res.document.sponsored_project_id),
                    "file_record_id": str(res.file_record.id),
                    "title": res.document.title,
                    "original_filename": res.file_record.original_filename,
                    "mime_type": res.file_record.mime_type,
                    "size_bytes": res.file_record.size_bytes,
                    "upload_status": res.file_record.upload_status,
                    "scan_status": res.file_record.scan_status,
                    "created_at": res.document.created_at,
                },
                should_cache,
            )

        return _run_optional_non_tx_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=(
                f"POST /api/v1/industryops/sponsored-projects/"
                f"{sponsored_project_id}/sow/confirm/"
            ),
            request_payload=payload,
            handler=_handler,
        )


class SponsoredProjectSowDownloadUrlView(TenantBoundAPIView):
    """Issue a short-lived private S3 download URL for a SponsoredProject SOW PDF."""

    serializer_class = SponsoredProjectSowDownloadUrlResponseSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(read=SPONSORED_PROJECT_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "expires_in",
                OpenApiTypes.INT,
                "Requested signed TTL clamped to 60-300 seconds.",
            )
        ],
        responses={
            200: SponsoredProjectSowDownloadUrlResponseSerializer,
            403: OpenApiResponse(
                description=(
                    "Restricted to .sponsored_projects.manage + org scope; quarantined"
                )
            ),
            404: OpenApiResponse(
                description="Sponsored project or attached SOW PDF not found"
            ),
        },
    )
    def get(self, request: Request, sponsored_project_id: uuid.UUID) -> Response:
        _assert_supported_query_params(request, allowed={"expires_in"})
        tenant_id, _, member_id = _ctx_ids(request)
        raw_ttl = request.query_params.get("expires_in")
        expires_in = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS
        if raw_ttl is not None and raw_ttl != "":
            try:
                expires_in = int(raw_ttl)
            except ValueError as exc:
                raise ValidationDomainError(
                    "expires_in must be an integer between 60 and 300 seconds."
                ) from exc

        res = create_sponsored_project_sow_download_url(
            tenant_id=tenant_id,
            sponsored_project_id=sponsored_project_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            caller_membership_id=member_id,
            expires_in=expires_in,
        )
        return Response(
            {
                "document_id": str(res.document.id),
                "sponsored_project_id": str(res.document.sponsored_project_id),
                "file_record_id": str(res.download.file_record.id),
                "download_url": res.download.download_url,
                "expires_in": res.download.expires_in,
                "original_filename": res.download.file_record.original_filename,
                "mime_type": res.download.file_record.mime_type,
            },
            status=200,
        )


class OutcomeReadOrManagePermission(TenantWorkspaceMemberRequired):
    """M6-PO-10-A3/A4 RBAC gate separating scoped outcome reads vs manage writes."""

    def has_permission(self, request: Request, view: Any) -> bool:
        if not super().has_permission(request, view):
            return False
        rbac = cast(EvaluatedRBAC | None, _rbac(request))
        if rbac is None:
            return False
        scope = _scope_obj(request)
        if scope is not None and scope.scope_level == ScopeLevel.OWNED_ONLY:
            raise PermissionDeniedDomainError(
                "Collaboration outcomes do not allow OWNED_ONLY access (M6-PO-10-B2)."
            )
        if request.method in SAFE_METHODS:
            assert_can_read_outcomes(rbac.permissions)
            return True
        assert_has_any_permission(
            rbac.permissions,
            OUTCOME_WRITE_PERMISSIONS,
            detail=(
                "Recording or updating collaboration outcomes requires "
                "industryops.outcomes.manage permission."
            ),
        )
        return True


class CollaborationOutcomeListCreateView(TenantBoundAPIView):
    """List scoped collaboration outcomes or record a log-only outcome."""

    serializer_class = CollaborationOutcomeSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            OutcomeReadOrManagePermission(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "campus_id",
                OpenApiTypes.UUID,
                "Filter by enclosing campus UUID.",
            ),
            _query_param(
                "department_id",
                OpenApiTypes.UUID,
                "Filter by enclosing department UUID.",
            ),
            _query_param(
                "company_id",
                OpenApiTypes.UUID,
                "Filter by partner company UUID.",
            ),
            _query_param(
                "outcome_type",
                OpenApiTypes.STR,
                "Filter by collaboration outcome type.",
                enum=list(CollaborationOutcomeType.values),
            ),
            _query_param(
                "sponsored_project_id",
                OpenApiTypes.UUID,
                "Filter by linked SponsoredProject UUID.",
            ),
            _query_param(
                "mou_id",
                OpenApiTypes.UUID,
                "Filter by linked MoU UUID.",
            ),
            _query_param(
                "research_project_id",
                OpenApiTypes.UUID,
                "Filter by linked ResearchProject UUID.",
            ),
            _query_param(
                "publication_id",
                OpenApiTypes.UUID,
                "Filter by linked VERIFIED Publication UUID.",
            ),
            _query_param(
                "patent_id",
                OpenApiTypes.UUID,
                "Filter by linked VERIFIED Patent UUID.",
            ),
            _query_param(
                "date_from",
                OpenApiTypes.DATE,
                "Filter achieved_date >= YYYY-MM-DD.",
            ),
            _query_param(
                "date_to",
                OpenApiTypes.DATE,
                "Filter achieved_date <= YYYY-MM-DD.",
            ),
            _query_param(
                "search",
                OpenApiTypes.STR,
                (
                    "Search outcome title/description or linked company, MoU, "
                    "project, publication, or patent."
                ),
            ),
        ],
        responses={
            200: CollaborationOutcomeSerializer(many=True),
            400: OpenApiResponse(
                description="Invalid filter or unsupported query param"
            ),
            403: OpenApiResponse(
                description=(
                    "Requires .outcomes.manage or analytics+verify/audit; "
                    "OWNED_ONLY denied"
                )
            ),
        },
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "campus_id",
                "department_id",
                "company_id",
                "outcome_type",
                "sponsored_project_id",
                "mou_id",
                "research_project_id",
                "publication_id",
                "patent_id",
                "date_from",
                "date_to",
                "search",
                "page",
                "page_size",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_collaboration_outcomes_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            company_id=_coerce_optional_uuid(
                request.query_params.get("company_id"), param_name="company_id"
            ),
            outcome_type=request.query_params.get("outcome_type") or None,
            sponsored_project_id=_coerce_optional_uuid(
                request.query_params.get("sponsored_project_id"),
                param_name="sponsored_project_id",
            ),
            mou_id=_coerce_optional_uuid(
                request.query_params.get("mou_id"), param_name="mou_id"
            ),
            research_project_id=_coerce_optional_uuid(
                request.query_params.get("research_project_id"),
                param_name="research_project_id",
            ),
            publication_id=_coerce_optional_uuid(
                request.query_params.get("publication_id"),
                param_name="publication_id",
            ),
            patent_id=_coerce_optional_uuid(
                request.query_params.get("patent_id"), param_name="patent_id"
            ),
            date_from=_coerce_optional_date(
                request.query_params.get("date_from"), param_name="date_from"
            ),
            date_to=_coerce_optional_date(
                request.query_params.get("date_to"), param_name="date_to"
            ),
            search=request.query_params.get("search"),
        )
        page = self.paginate_queryset(qs)
        rows = list(page) if page is not None else list(qs)
        serialized = CollaborationOutcomeSerializer(
            enrich_collaboration_outcomes(tenant_id=tenant_id, rows=rows), many=True
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=CollaborationOutcomeCreateSerializer,
        responses={
            201: CollaborationOutcomeSerializer,
            400: OpenApiResponse(description="Validation error or prohibited fields"),
            403: OpenApiResponse(
                description="Requires .outcomes.manage + non-OWNED_ONLY org scope"
            ),
            404: OpenApiResponse(description="Scoped target resource not found"),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = CollaborationOutcomeCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        campus_provided = isinstance(request.data, dict) and "campus_id" in request.data
        department_provided = (
            isinstance(request.data, dict) and "department_id" in request.data
        )
        achieved_dt = data["achieved_date"]
        payload = {
            "company_id": str(data["company_id"]),
            "campus_id": str(data["campus_id"]) if data.get("campus_id") else None,
            "campus_provided": campus_provided,
            "department_id": (
                str(data["department_id"]) if data.get("department_id") else None
            ),
            "department_provided": department_provided,
            "sponsored_project_id": (
                str(data["sponsored_project_id"])
                if data.get("sponsored_project_id")
                else None
            ),
            "mou_id": str(data["mou_id"]) if data.get("mou_id") else None,
            "research_project_id": (
                str(data["research_project_id"])
                if data.get("research_project_id")
                else None
            ),
            "publication_id": (
                str(data["publication_id"]) if data.get("publication_id") else None
            ),
            "patent_id": str(data["patent_id"]) if data.get("patent_id") else None,
            "outcome_type": str(data["outcome_type"]),
            "title": str(data["title"]),
            "description": str(data.get("description") or ""),
            "achieved_date": achieved_dt.isoformat(),
        }

        def _handler() -> tuple[int, dict[str, Any]]:
            outcome = create_collaboration_outcome(
                tenant_id=tenant_id,
                company_id=data["company_id"],
                outcome_type=str(data["outcome_type"]),
                title=str(data["title"]),
                achieved_date=achieved_dt,
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                description=str(data.get("description") or ""),
                campus_id=data.get("campus_id"),
                campus_provided=campus_provided,
                department_id=data.get("department_id"),
                department_provided=department_provided,
                sponsored_project_id=data.get("sponsored_project_id"),
                mou_id=data.get("mou_id"),
                research_project_id=data.get("research_project_id"),
                publication_id=data.get("publication_id"),
                patent_id=data.get("patent_id"),
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
                request_id=_req_id(request),
            )
            enriched = enrich_collaboration_outcomes(
                tenant_id=tenant_id, rows=[outcome]
            )
            return 201, cast(
                dict[str, Any], CollaborationOutcomeSerializer(enriched[0]).data
            )

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST /api/v1/industryops/outcomes/",
            request_payload=payload,
            handler=_handler,
        )


class CollaborationOutcomeDetailView(TenantBoundAPIView):
    """Retrieve or update a scoped CollaborationOutcome (no DELETE -> 405)."""

    serializer_class = CollaborationOutcomeSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            OutcomeReadOrManagePermission(),
        ]

    @extend_schema(
        responses={
            200: CollaborationOutcomeSerializer,
            400: OpenApiResponse(description="Unsupported query parameter"),
            403: OpenApiResponse(
                description=(
                    "Requires .outcomes.manage or analytics+verify/audit; "
                    "OWNED_ONLY denied"
                )
            ),
            404: OpenApiResponse(description="Collaboration outcome not found"),
        }
    )
    def get(self, request: Request, outcome_id: uuid.UUID) -> Response:
        _assert_supported_query_params(request, allowed=set())
        tenant_id, _, _ = _ctx_ids(request)
        assert_can_read_outcomes(_caller_permissions(request))
        outcome = get_outcome_for_scope(
            tenant_id=tenant_id,
            outcome_id=outcome_id,
            scope=_scope_obj(request),
            action_label="Viewing this collaboration outcome",
        )
        enriched = enrich_collaboration_outcomes(tenant_id=tenant_id, rows=[outcome])
        return Response(CollaborationOutcomeSerializer(enriched[0]).data, status=200)

    @extend_schema(
        request=CollaborationOutcomeUpdateSerializer,
        responses={
            200: CollaborationOutcomeSerializer,
            400: OpenApiResponse(
                description="Missing expected_updated_at or validation error"
            ),
            403: OpenApiResponse(
                description="Requires .outcomes.manage + non-OWNED_ONLY org scope"
            ),
            404: OpenApiResponse(description="Collaboration outcome not found"),
            409: OpenApiResponse(description="Stale expected_updated_at conflict"),
        },
    )
    def patch(self, request: Request, outcome_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = CollaborationOutcomeUpdateSerializer(
            data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        raw_body = request.data if isinstance(request.data, dict) else {}
        outcome = update_collaboration_outcome(
            tenant_id=tenant_id,
            outcome_id=outcome_id,
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            company_id=data.get("company_id"),
            company_id_provided="company_id" in raw_body,
            campus_id=data.get("campus_id"),
            campus_id_provided="campus_id" in raw_body,
            department_id=data.get("department_id"),
            department_id_provided="department_id" in raw_body,
            sponsored_project_id=data.get("sponsored_project_id"),
            sponsored_project_id_provided="sponsored_project_id" in raw_body,
            mou_id=data.get("mou_id"),
            mou_id_provided="mou_id" in raw_body,
            research_project_id=data.get("research_project_id"),
            research_project_id_provided="research_project_id" in raw_body,
            publication_id=data.get("publication_id"),
            publication_id_provided="publication_id" in raw_body,
            patent_id=data.get("patent_id"),
            patent_id_provided="patent_id" in raw_body,
            outcome_type=data.get("outcome_type"),
            title=data.get("title"),
            description=data.get("description"),
            expected_updated_at=data.get("expected_updated_at"),
            achieved_date=data.get("achieved_date"),
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
            request_id=_req_id(request),
        )
        enriched = enrich_collaboration_outcomes(tenant_id=tenant_id, rows=[outcome])
        return Response(CollaborationOutcomeSerializer(enriched[0]).data, status=200)


class IndustryOpsDashboardView(TenantBoundAPIView):
    """Scoped 9-metric IndustryOps operational dashboard requiring composite RBAC."""

    http_method_names = ["get", "head", "options"]
    serializer_class = IndustryOpsDashboardResponseSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(
                read=(INDUSTRYOPS_DASHBOARD_ANCHOR_PERMISSION,)
            )(),
            require_tenant_permissions(read=INDUSTRYOPS_DASHBOARD_ANY_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param("campus_id", OpenApiTypes.UUID, "Optional campus UUID"),
            _query_param(
                "department_id", OpenApiTypes.UUID, "Optional department UUID"
            ),
            _query_param(
                "date_from", OpenApiTypes.DATE, "Optional period start (YYYY-MM-DD)"
            ),
            _query_param(
                "date_to", OpenApiTypes.DATE, "Optional period end (YYYY-MM-DD)"
            ),
            _query_param(
                "industry_sector",
                OpenApiTypes.STR,
                "Optional partner company sector filter",
            ),
        ],
        responses={200: IndustryOpsDashboardResponseSerializer},
    )
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        _assert_supported_query_params(
            request,
            allowed={
                "campus_id",
                "department_id",
                "date_from",
                "date_to",
                "industry_sector",
            },
        )
        summary = get_industryops_dashboard_summary(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            caller_roles=_caller_roles(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            date_from=_coerce_optional_date(
                request.query_params.get("date_from"), param_name="date_from"
            ),
            date_to=_coerce_optional_date(
                request.query_params.get("date_to"), param_name="date_to"
            ),
            industry_sector=request.query_params.get("industry_sector"),
        )
        return Response(
            IndustryOpsDashboardResponseSerializer(summary).data, status=200
        )
