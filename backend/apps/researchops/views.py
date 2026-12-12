"""DRF API views for ResearchOps M5.3 teams, guides, and documents."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date
from typing import Any, cast

from django.utils.dateparse import parse_date
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.permissions import SAFE_METHODS
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.rate_limit import enforce_rate_limit, extract_client_ip
from apps.billing.services import execute_idempotent_operation
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ValidationDomainError,
)
from apps.core.pagination import LabOpsPagination
from apps.core.tenancy import coerce_uuid
from apps.documents.services import DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS
from apps.permissions.evaluator import (
    EvaluatedRBAC,
    ScopeResolver,
    require_tenant_permissions,
)
from apps.permissions.org_views import (
    TenantBoundAPIView,
    _ctx_ids,
    _rbac,
    _scope,
    _ua,
)
from apps.researchops.enums import (
    FundingSourceType,
    FundingTransactionType,
    IncubationStage,
    PatentStatus,
    ProjectDocumentType,
    PrototypeStatus,
    PublicationType,
    ResearchFundingStatus,
    ResearchMilestoneStatus,
    ResearchProjectStatus,
    ResearchProjectType,
    StudentProfileStatus,
    VerificationStatus,
)
from apps.researchops.serializers import (
    FacultyProfileAggregatedSerializer,
    FacultyProfileCreateSerializer,
    FacultyProfileSummarySerializer,
    FacultyProfileUpdateSerializer,
    FundingTransactionCreateResponseSerializer,
    FundingTransactionCreateSerializer,
    FundingTransactionSerializer,
    InnovationProjectSerializer,
    InnovationProjectUpdateSerializer,
    PatentCreateSerializer,
    PatentResubmitSerializer,
    PatentSerializer,
    PatentUpdateSerializer,
    PatentVerifySerializer,
    ProjectDocumentAttachSerializer,
    ProjectDocumentDownloadUrlResponseSerializer,
    ProjectDocumentSerializer,
    ProjectDocumentUploadUrlRequestSerializer,
    ProjectDocumentUploadUrlResponseSerializer,
    ProjectGuideAssignSerializer,
    ProjectGuideSerializer,
    ProjectMemberCreateSerializer,
    ProjectMemberSerializer,
    PrototypeRecordCreateSerializer,
    PrototypeRecordSerializer,
    PrototypeRecordUpdateSerializer,
    PublicationCreateSerializer,
    PublicationResubmitSerializer,
    PublicationSerializer,
    PublicationUpdateSerializer,
    PublicationVerifySerializer,
    ResearchFundingCreateSerializer,
    ResearchFundingSerializer,
    ResearchMilestoneCreateSerializer,
    ResearchMilestoneSerializer,
    ResearchMilestoneUpdateSerializer,
    ResearchOpsDashboardResponseSerializer,
    ResearchOpsMemberCandidateSerializer,
    ResearchProjectCreateSerializer,
    ResearchProjectDetailSerializer,
    ResearchProjectSummarySerializer,
    ResearchProjectUpdateSerializer,
    StudentProfileCreateSerializer,
    StudentProfileDetailSerializer,
    StudentProfileSerializer,
    StudentProfileUpdateSerializer,
)
from apps.researchops.services import (
    FACULTY_PROFILE_MANAGE_PERMISSIONS,
    FACULTY_PROFILE_VIEW_PERMISSIONS,
    FUNDING_MANAGE_PERMISSIONS,
    FUNDING_VIEW_PERMISSIONS,
    GUIDE_ASSIGN_PERMISSIONS,
    INNOVATION_MANAGE_PERMISSIONS,
    INNOVATION_UNSET,
    INNOVATION_VIEW_PERMISSIONS,
    MILESTONE_CREATE_PERMISSIONS,
    MILESTONE_UNSET,
    MILESTONE_UPDATE_PERMISSIONS,
    MILESTONE_VIEW_PERMISSIONS,
    PATENT_MANAGE_PERMISSIONS,
    PATENT_UNSET,
    PATENT_VERIFY_PERMISSIONS,
    PATENT_VIEW_PERMISSIONS,
    PROFILE_UNSET,
    PROJECT_CREATE_PERMISSIONS,
    PROJECT_DOCUMENT_UPLOAD_PERMISSIONS,
    PROJECT_DOCUMENT_VIEW_PERMISSIONS,
    PROJECT_DOCUMENT_WRITE_PERMISSIONS,
    PROJECT_UNSET,
    PROJECT_VIEW_PERMISSIONS,
    PROJECT_WRITE_PERMISSIONS,
    PUBLICATION_MANAGE_PERMISSIONS,
    PUBLICATION_UNSET,
    PUBLICATION_VERIFY_PERMISSIONS,
    PUBLICATION_VIEW_PERMISSIONS,
    RESEARCHOPS_MEMBER_VIEW_PERMISSIONS,
    STUDENT_PROFILE_MANAGE_PERMISSIONS,
    STUDENT_PROFILE_VIEW_PERMISSIONS,
    TEAM_MANAGE_PERMISSIONS,
    TEAM_VIEW_PERMISSIONS,
    InnovationProjectInput,
    PublicationAuthorInput,
    add_project_member,
    assert_funding_in_scope,
    assign_project_guide,
    attach_project_document,
    create_faculty_profile,
    create_patent,
    create_project_document_download_url,
    create_project_document_upload_url,
    create_project_milestone,
    create_prototype_record,
    create_publication,
    create_research_funding,
    create_research_project,
    create_student_profile,
    deactivate_project_guide,
    deactivate_project_member,
    detach_project_document,
    enrich_faculty_profiles,
    enrich_funding_transactions,
    enrich_patents,
    enrich_project_documents,
    enrich_project_fundings,
    enrich_project_guides,
    enrich_project_members,
    enrich_publications,
    enrich_research_projects,
    enrich_researchops_candidate_members,
    get_faculty_profile,
    get_innovation_project,
    get_patent,
    get_patent_for_scope,
    get_project_for_scope,
    get_project_milestone,
    get_prototype_record,
    get_publication,
    get_publication_for_scope,
    get_research_project_detail,
    get_researchops_dashboard_summary,
    get_student_profile_detail,
    list_faculty_profiles_queryset,
    list_funding_transactions_queryset,
    list_patents_queryset,
    list_project_documents_queryset,
    list_project_fundings_queryset,
    list_project_guides_queryset,
    list_project_members_queryset,
    list_project_milestones_queryset,
    list_prototype_records_queryset,
    list_publications_queryset,
    list_research_projects_queryset,
    list_researchops_candidate_members_queryset,
    list_student_profiles_queryset,
    patch_research_project_with_transition,
    preflight_faculty_profile_create,
    preflight_research_project_create,
    preflight_student_profile_create,
    record_funding_transaction,
    resubmit_patent,
    resubmit_publication,
    update_faculty_profile,
    update_innovation_project,
    update_patent,
    update_project_milestone,
    update_prototype_record,
    update_publication,
    update_student_profile,
    verify_patent,
    verify_publication,
)
from apps.subscriptions.guards import SubscriptionActiveWriteRequired


def _scope_obj(request: Request) -> ScopeResolver | None:
    return _scope(request)


def _rbac_obj(request: Request) -> EvaluatedRBAC | None:
    return cast(EvaluatedRBAC | None, _rbac(request))


def _caller_permissions(request: Request) -> frozenset[str]:
    rbac = _rbac_obj(request)
    return rbac.permissions if rbac is not None else frozenset()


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
        joined = ", ".join(unsupported)
        raise ValidationDomainError(f"Unsupported query parameter(s): {joined}.")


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


def _coerce_optional_bool(
    raw_value: str | None, *, param_name: str, default: bool = False
) -> bool:
    if raw_value is None or raw_value == "":
        return default
    norm = raw_value.strip().lower()
    if norm in {"true", "1", "yes"}:
        return True
    if norm in {"false", "0", "no"}:
        return False
    raise ValidationDomainError(f"Invalid boolean for query parameter '{param_name}'.")


def _coerce_optional_date(raw_value: str | None, *, param_name: str) -> date | None:
    clean = (raw_value or "").strip()
    if not clean:
        return None
    try:
        parsed = parse_date(clean)
    except ValueError as exc:
        raise ValidationDomainError(
            f"Invalid date format for query parameter '{param_name}' "
            "(expected YYYY-MM-DD)."
        ) from exc
    if parsed is None:
        raise ValidationDomainError(
            f"Invalid date format for query parameter '{param_name}' "
            "(expected YYYY-MM-DD)."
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


def _run_required_idempotent_post(
    *,
    request: Request,
    tenant_id: uuid.UUID,
    endpoint: str,
    request_payload: dict[str, Any],
    handler: Callable[[], tuple[int, dict[str, Any]]],
) -> Response:
    raw_key = str(request.headers.get("Idempotency-Key", "") or "").strip()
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
    raw_key = request.headers.get("Idempotency-Key")
    if raw_key is not None:
        status_code, body, replayed = execute_idempotent_operation(
            tenant_id=tenant_id,
            endpoint=endpoint,
            idempotency_key=str(raw_key),
            request_payload=request_payload,
            handler=handler,
        )
        resp = Response(body, status=status_code)
        if replayed:
            resp["X-Idempotent-Replay"] = "true"
        return resp
    status_code, body = handler()
    return Response(body, status=status_code)


class ProjectMemberListCreateView(TenantBoundAPIView):
    """List scoped research project members or add/reactivate a participant."""

    pagination_class = LabOpsPagination
    serializer_class = ProjectMemberSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=TEAM_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=TEAM_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "include_inactive",
                OpenApiTypes.BOOL,
                "Include previously deactivated historical members when true.",
            )
        ],
        responses={200: ProjectMemberSerializer(many=True)},
    )
    def get(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        _assert_supported_query_params(
            request, allowed={"include_inactive", "page", "page_size"}
        )
        include_inactive = _coerce_optional_bool(
            request.query_params.get("include_inactive"),
            param_name="include_inactive",
            default=False,
        )
        qs = list_project_members_queryset(
            tenant_id=tenant_id,
            project_id=project_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            include_inactive=include_inactive,
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        enriched = enrich_project_members(tenant_id=tenant_id, rows=items)
        serialized = ProjectMemberSerializer(enriched, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=ProjectMemberCreateSerializer,
        responses={
            201: ProjectMemberSerializer,
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = ProjectMemberCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payload = {
            "project_id": str(project_id),
            "membership_id": (
                str(data["membership_id"]) if data.get("membership_id") else None
            ),
            "student_profile_id": (
                str(data["student_profile_id"])
                if data.get("student_profile_id")
                else None
            ),
            "member_role": str(data["member_role"]),
        }

        def _do_add() -> tuple[int, dict[str, Any]]:
            row = add_project_member(
                tenant_id=tenant_id,
                project_id=project_id,
                membership_id=data.get("membership_id"),
                student_profile_id=data.get("student_profile_id"),
                member_role=str(data["member_role"]),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_project_members(tenant_id=tenant_id, rows=[row])
            return 201, cast(dict[str, Any], ProjectMemberSerializer(enriched[0]).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=f"POST /api/v1/researchops/projects/{project_id}/members/",
            request_payload=payload,
            handler=_do_add,
        )


class ProjectMemberDetailView(TenantBoundAPIView):
    """Deactivate an existing active team member without deleting history."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=TEAM_MANAGE_PERMISSIONS),
    ]
    serializer_class = ProjectMemberSerializer

    @extend_schema(responses={204: OpenApiResponse(description="Member deactivated.")})
    def delete(
        self, request: Request, project_id: uuid.UUID, member_id: uuid.UUID
    ) -> Response:
        tenant_id, user_id, actor_member_id = _ctx_ids(request)
        actor_member_uuid = _require_member_id(actor_member_id)
        deactivate_project_member(
            tenant_id=tenant_id,
            project_id=project_id,
            member_row_id=member_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_uuid,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(status=204)


class ProjectGuideListAssignView(TenantBoundAPIView):
    """List scoped faculty guides or assign/reassign a guide."""

    pagination_class = LabOpsPagination
    serializer_class = ProjectGuideSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=TEAM_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=GUIDE_ASSIGN_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "include_inactive",
                OpenApiTypes.BOOL,
                "Include previously deactivated historical guide rows when true.",
            )
        ],
        responses={200: ProjectGuideSerializer(many=True)},
    )
    def get(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        _assert_supported_query_params(
            request, allowed={"include_inactive", "page", "page_size"}
        )
        include_inactive = _coerce_optional_bool(
            request.query_params.get("include_inactive"),
            param_name="include_inactive",
            default=False,
        )
        qs = list_project_guides_queryset(
            tenant_id=tenant_id,
            project_id=project_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            include_inactive=include_inactive,
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        enriched = enrich_project_guides(tenant_id=tenant_id, rows=items)
        serialized = ProjectGuideSerializer(enriched, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=ProjectGuideAssignSerializer,
        responses={
            201: ProjectGuideSerializer,
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = ProjectGuideAssignSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payload = {
            "project_id": str(project_id),
            "guide_membership_id": str(data["guide_membership_id"]),
            "guide_role": str(data["guide_role"]),
        }

        def _do_assign() -> tuple[int, dict[str, Any]]:
            row = assign_project_guide(
                tenant_id=tenant_id,
                project_id=project_id,
                guide_membership_id=data["guide_membership_id"],
                guide_role=str(data["guide_role"]),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_project_guides(tenant_id=tenant_id, rows=[row])
            return 201, cast(dict[str, Any], ProjectGuideSerializer(enriched[0]).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=f"POST /api/v1/researchops/projects/{project_id}/guides/",
            request_payload=payload,
            handler=_do_assign,
        )


class ProjectGuideDetailView(TenantBoundAPIView):
    """Deactivate an active faculty guide assignment without deleting history."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=GUIDE_ASSIGN_PERMISSIONS),
    ]
    serializer_class = ProjectGuideSerializer

    @extend_schema(responses={204: OpenApiResponse(description="Guide deactivated.")})
    def delete(
        self, request: Request, project_id: uuid.UUID, guide_id: uuid.UUID
    ) -> Response:
        tenant_id, user_id, actor_member_id = _ctx_ids(request)
        actor_member_uuid = _require_member_id(actor_member_id)
        deactivate_project_guide(
            tenant_id=tenant_id,
            project_id=project_id,
            guide_row_id=guide_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_uuid,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(status=204)


class ProjectMilestoneListCreateView(TenantBoundAPIView):
    """List scoped ResearchMilestone rows or create a new project deliverable."""

    pagination_class = LabOpsPagination
    serializer_class = ResearchMilestoneSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=MILESTONE_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=MILESTONE_CREATE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "status",
                OpenApiTypes.STR,
                "Filter milestones by ResearchMilestoneStatus.",
                enum=list(ResearchMilestoneStatus.values),
            ),
            _query_param(
                "due_after",
                OpenApiTypes.DATE,
                "Include milestones with due_date on or after YYYY-MM-DD.",
            ),
            _query_param(
                "due_before",
                OpenApiTypes.DATE,
                "Include milestones with due_date on or before YYYY-MM-DD.",
            ),
            _query_param(
                "overdue_only",
                OpenApiTypes.BOOL,
                "Return OVERDUE or past-due open milestones when true.",
            ),
        ],
        responses={200: ResearchMilestoneSerializer(many=True)},
    )
    def get(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        _assert_supported_query_params(
            request,
            allowed={
                "status",
                "due_after",
                "due_before",
                "overdue_only",
                "page",
                "page_size",
            },
        )
        status_filter = request.query_params.get("status") or None
        due_after = _coerce_optional_date(
            request.query_params.get("due_after"), param_name="due_after"
        )
        due_before = _coerce_optional_date(
            request.query_params.get("due_before"), param_name="due_before"
        )
        overdue_only = _coerce_optional_bool(
            request.query_params.get("overdue_only"),
            param_name="overdue_only",
            default=False,
        )
        qs = list_project_milestones_queryset(
            tenant_id=tenant_id,
            project_id=project_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            status=status_filter,
            due_before=due_before,
            due_after=due_after,
            overdue_only=overdue_only,
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        serialized = ResearchMilestoneSerializer(items, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=ResearchMilestoneCreateSerializer,
        responses={
            201: ResearchMilestoneSerializer,
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = ResearchMilestoneCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payload = {
            "project_id": str(project_id),
            "title": str(data["title"]),
            "description": str(data.get("description", "")),
            "due_date": data["due_date"].isoformat(),
            "sort_order": int(data.get("sort_order", 0)),
            "status": str(data.get("status", ResearchMilestoneStatus.PENDING)),
        }

        def _do_create() -> tuple[int, dict[str, Any]]:
            ms = create_project_milestone(
                tenant_id=tenant_id,
                project_id=project_id,
                title=str(data["title"]),
                description=str(data.get("description", "")),
                due_date=data["due_date"],
                sort_order=int(data.get("sort_order", 0)),
                status=str(data.get("status", ResearchMilestoneStatus.PENDING)),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            return 201, cast(dict[str, Any], ResearchMilestoneSerializer(ms).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=f"POST /api/v1/researchops/projects/{project_id}/milestones/",
            request_payload=payload,
            handler=_do_create,
        )


class ProjectMilestoneDetailView(TenantBoundAPIView):
    """Retrieve or update/transition a single scoped ResearchMilestone."""

    serializer_class = ResearchMilestoneSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=MILESTONE_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=MILESTONE_UPDATE_PERMISSIONS)(),
        ]

    @extend_schema(responses={200: ResearchMilestoneSerializer})
    def get(
        self, request: Request, project_id: uuid.UUID, milestone_id: uuid.UUID
    ) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        ms = get_project_milestone(
            tenant_id=tenant_id,
            project_id=project_id,
            milestone_id=milestone_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
        )
        return Response(ResearchMilestoneSerializer(ms).data, status=200)

    @extend_schema(
        request=ResearchMilestoneUpdateSerializer,
        responses={200: ResearchMilestoneSerializer},
    )
    def patch(
        self, request: Request, project_id: uuid.UUID, milestone_id: uuid.UUID
    ) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = ResearchMilestoneUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        ms = update_project_milestone(
            tenant_id=tenant_id,
            project_id=project_id,
            milestone_id=milestone_id,
            title=data.get("title", MILESTONE_UNSET),
            description=data.get("description", MILESTONE_UNSET),
            due_date=data.get("due_date", MILESTONE_UNSET),
            sort_order=data.get("sort_order", MILESTONE_UNSET),
            status=data.get("status", MILESTONE_UNSET),
            expected_updated_at=data.get("expected_updated_at"),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(ResearchMilestoneSerializer(ms).data, status=200)


class ProjectDocumentUploadUrlView(TenantBoundAPIView):
    """Issue a scoped presigned upload URL for a research project or milestone."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=PROJECT_DOCUMENT_UPLOAD_PERMISSIONS),
    ]
    serializer_class = ProjectDocumentUploadUrlRequestSerializer

    @extend_schema(
        request=ProjectDocumentUploadUrlRequestSerializer,
        responses={201: ProjectDocumentUploadUrlResponseSerializer},
    )
    def post(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = ProjectDocumentUploadUrlRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = create_project_document_upload_url(
            tenant_id=tenant_id,
            project_id=project_id,
            original_filename=str(data["original_filename"]),
            mime_type=str(data["mime_type"]),
            size_bytes=int(data["size_bytes"]),
            milestone_id=data.get("milestone_id"),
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


class ProjectDocumentListAttachView(TenantBoundAPIView):
    """List scoped project document links or attach an AVAILABLE file."""

    pagination_class = LabOpsPagination
    serializer_class = ProjectDocumentSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=PROJECT_DOCUMENT_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=PROJECT_DOCUMENT_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "milestone_id",
                OpenApiTypes.UUID,
                "Filter attached documents by project milestone UUID.",
            ),
            _query_param(
                "document_type",
                OpenApiTypes.STR,
                "Filter attached documents by ProjectDocumentType.",
                enum=list(ProjectDocumentType.values),
            ),
        ],
        responses={200: ProjectDocumentSerializer(many=True)},
    )
    def get(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        _assert_supported_query_params(
            request,
            allowed={"milestone_id", "document_type", "page", "page_size"},
        )
        milestone_id = _coerce_optional_uuid(
            request.query_params.get("milestone_id"), param_name="milestone_id"
        )
        doc_type = request.query_params.get("document_type") or None
        qs = list_project_documents_queryset(
            tenant_id=tenant_id,
            project_id=project_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            milestone_id=milestone_id,
            document_type=doc_type,
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        enriched = enrich_project_documents(tenant_id=tenant_id, rows=items)
        serialized = ProjectDocumentSerializer(enriched, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=ProjectDocumentAttachSerializer,
        responses={
            201: ProjectDocumentSerializer,
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = ProjectDocumentAttachSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payload = {
            "project_id": str(project_id),
            "file_record_id": str(data["file_record_id"]),
            "milestone_id": (
                str(data["milestone_id"]) if data.get("milestone_id") else None
            ),
            "document_type": str(data["document_type"]),
            "title": str(data["title"]).strip(),
        }

        def _do_attach() -> tuple[int, dict[str, Any]]:
            doc = attach_project_document(
                tenant_id=tenant_id,
                project_id=project_id,
                file_record_id=data["file_record_id"],
                document_type=str(data["document_type"]),
                title=str(data["title"]),
                milestone_id=data.get("milestone_id"),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_project_documents(tenant_id=tenant_id, rows=[doc])
            return 201, cast(
                dict[str, Any], ProjectDocumentSerializer(enriched[0]).data
            )

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=f"POST /api/v1/researchops/projects/{project_id}/documents/",
            request_payload=payload,
            handler=_do_attach,
        )


class ProjectDocumentDetailView(TenantBoundAPIView):
    """Unlink a ProjectDocument without deleting the underlying FileRecord."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=PROJECT_DOCUMENT_WRITE_PERMISSIONS),
    ]
    serializer_class = ProjectDocumentSerializer

    @extend_schema(responses={204: OpenApiResponse(description="Document unlinked.")})
    def delete(
        self, request: Request, project_id: uuid.UUID, document_id: uuid.UUID
    ) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        detach_project_document(
            tenant_id=tenant_id,
            project_id=project_id,
            document_id=document_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(status=204)


class ProjectDocumentDownloadUrlView(TenantBoundAPIView):
    """Issue a scoped presigned download URL using shared document authorization."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=PROJECT_DOCUMENT_VIEW_PERMISSIONS),
    ]
    serializer_class = ProjectDocumentDownloadUrlResponseSerializer

    @extend_schema(
        parameters=[
            _query_param(
                "expires_in",
                OpenApiTypes.INT,
                "Requested presigned download URL TTL in seconds (clamped 60-300).",
            )
        ],
        responses={200: ProjectDocumentDownloadUrlResponseSerializer},
    )
    def get(
        self, request: Request, project_id: uuid.UUID, document_id: uuid.UUID
    ) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        _assert_supported_query_params(request, allowed={"expires_in"})
        enforce_rate_limit(
            scope="researchops_project_doc_download",
            identifier=f"{tenant_id}:{user_id}",
            max_attempts=60,
            window_seconds=60,
        )
        raw_expires = request.query_params.get("expires_in")
        ttl = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS
        if raw_expires is not None and raw_expires != "":
            try:
                ttl = int(raw_expires)
            except (TypeError, ValueError) as exc:
                raise ValidationDomainError("expires_in must be an integer.") from exc

        res = create_project_document_download_url(
            tenant_id=tenant_id,
            project_id=project_id,
            document_id=document_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_membership_id=member_id,
            expires_in=ttl,
        )
        return Response(
            {
                "document_id": str(res.document.id),
                "file_record_id": str(res.download.file_record.id),
                "original_filename": res.download.file_record.original_filename,
                "mime_type": res.download.file_record.mime_type,
                "size_bytes": res.download.file_record.size_bytes,
                "download_url": res.download.download_url,
                "expires_in": res.download.expires_in,
            },
            status=200,
        )


class ProjectFundingListCreateView(TenantBoundAPIView):
    """List scoped research funding grants or allocate a new grant on a project."""

    pagination_class = LabOpsPagination
    serializer_class = ResearchFundingSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=FUNDING_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=FUNDING_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "status",
                str,
                "Filter grants by status.",
                enum=list(ResearchFundingStatus.values),
            ),
            _query_param(
                "source_type",
                str,
                "Filter grants by funding source classification.",
                enum=list(FundingSourceType.values),
            ),
        ],
        responses={200: ResearchFundingSerializer(many=True)},
    )
    def get(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        _assert_supported_query_params(
            request, allowed={"page", "page_size", "status", "source_type"}
        )
        qs = list_project_fundings_queryset(
            tenant_id=tenant_id,
            project_id=project_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            status=request.query_params.get("status") or None,
            source_type=request.query_params.get("source_type") or None,
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        enriched = enrich_project_fundings(tenant_id=tenant_id, fundings=items)
        serialized = ResearchFundingSerializer(enriched, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=ResearchFundingCreateSerializer,
        responses={
            201: ResearchFundingSerializer,
            400: OpenApiResponse(description="Invalid grant allocation payload."),
            409: OpenApiResponse(
                description="Cannot allocate funding to a cancelled/rejected project."
            ),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch."),
        },
    )
    def post(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        get_project_for_scope(
            tenant_id=tenant_id,
            project_id=project_id,
            scope=_scope_obj(request),
            action_label="Creating funding on this research project",
        )
        serializer = ResearchFundingCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        sanctioned_dt = data.get("sanctioned_date")
        payload = {
            "project_id": str(project_id),
            "funding_agency": str(data["funding_agency"]),
            "source_type": str(data["source_type"]),
            "sanction_reference": str(data.get("sanction_reference", "")),
            "sanctioned_date": (
                sanctioned_dt.isoformat() if sanctioned_dt is not None else None
            ),
            "allocated_amount_paise": int(data["allocated_amount_paise"]),
            "currency": str(data.get("currency", "INR")),
            "status": str(data.get("status", ResearchFundingStatus.SANCTIONED)),
        }

        def _do_create() -> tuple[int, dict[str, Any]]:
            grant = create_research_funding(
                tenant_id=tenant_id,
                project_id=project_id,
                funding_agency=str(data["funding_agency"]),
                source_type=str(data["source_type"]),
                sanction_reference=str(data.get("sanction_reference", "")),
                sanctioned_date=sanctioned_dt,
                allocated_amount_paise=int(data["allocated_amount_paise"]),
                currency=str(data.get("currency", "INR")),
                status=str(data.get("status", ResearchFundingStatus.SANCTIONED)),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            detail = enrich_project_fundings(tenant_id=tenant_id, fundings=[grant])[0]
            return 201, cast(dict[str, Any], ResearchFundingSerializer(detail).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=f"POST /api/v1/researchops/projects/{project_id}/funding/",
            request_payload=payload,
            handler=_do_create,
        )


class FundingTransactionListCreateView(TenantBoundAPIView):
    """List or append immutable ledger entries on a scoped research grant."""

    pagination_class = LabOpsPagination
    serializer_class = FundingTransactionSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=FUNDING_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=FUNDING_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "transaction_type",
                str,
                "Filter ledger entries by movement type.",
                enum=list(FundingTransactionType.values),
            ),
            _query_param(
                "budget_head",
                str,
                "Filter ledger entries by exact budget head (case-insensitive).",
            ),
            _query_param(
                "date_from",
                OpenApiTypes.DATE,
                "Filter entries with transaction_date >= date_from (YYYY-MM-DD).",
            ),
            _query_param(
                "date_to",
                OpenApiTypes.DATE,
                "Filter entries with transaction_date <= date_to (YYYY-MM-DD).",
            ),
        ],
        responses={200: FundingTransactionSerializer(many=True)},
    )
    def get(self, request: Request, funding_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        _assert_supported_query_params(
            request,
            allowed={
                "page",
                "page_size",
                "transaction_type",
                "budget_head",
                "date_from",
                "date_to",
            },
        )
        date_from = _coerce_optional_date(
            request.query_params.get("date_from"), param_name="date_from"
        )
        date_to = _coerce_optional_date(
            request.query_params.get("date_to"), param_name="date_to"
        )
        qs = list_funding_transactions_queryset(
            tenant_id=tenant_id,
            funding_id=funding_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            transaction_type=request.query_params.get("transaction_type") or None,
            budget_head=request.query_params.get("budget_head"),
            date_from=date_from,
            date_to=date_to,
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        enriched = enrich_funding_transactions(tenant_id=tenant_id, transactions=items)
        serialized = FundingTransactionSerializer(enriched, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param(required=True)],
        request=FundingTransactionCreateSerializer,
        responses={
            201: FundingTransactionCreateResponseSerializer,
            400: OpenApiResponse(
                description=(
                    "Missing/invalid Idempotency-Key, non-integer/non-positive amount, "
                    "over-allocation, or insufficient unspent cash."
                )
            ),
            409: OpenApiResponse(
                description=(
                    "Grant status is PROPOSED/CLOSED or EXHAUSTED on expenditure."
                )
            ),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch."),
        },
    )
    def post(self, request: Request, funding_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        assert_funding_in_scope(
            tenant_id=tenant_id,
            funding_id=funding_id,
            scope=_scope_obj(request),
            action_label="Recording ledger transactions for this research grant",
        )
        serializer = FundingTransactionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payload = {
            "funding_id": str(funding_id),
            "transaction_type": str(data["transaction_type"]),
            "budget_head": str(data["budget_head"]),
            "amount_paise": int(data["amount_paise"]),
            "transaction_date": data["transaction_date"].isoformat(),
            "voucher_reference": str(data.get("voucher_reference", "")),
            "description": str(data.get("description", "")),
        }

        def _do_record() -> tuple[int, dict[str, Any]]:
            res = record_funding_transaction(
                tenant_id=tenant_id,
                funding_id=funding_id,
                transaction_type=str(data["transaction_type"]),
                budget_head=str(data["budget_head"]),
                amount_paise=int(data["amount_paise"]),
                transaction_date=data["transaction_date"],
                voucher_reference=str(data.get("voucher_reference", "")),
                description=str(data.get("description", "")),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            tx_detail = enrich_funding_transactions(
                tenant_id=tenant_id, transactions=[res.transaction]
            )[0]
            body = cast(
                dict[str, Any],
                FundingTransactionCreateResponseSerializer(
                    {
                        "id": tx_detail.id,
                        "research_funding_id": tx_detail.research_funding_id,
                        "transaction_type": tx_detail.transaction_type,
                        "budget_head": tx_detail.budget_head,
                        "amount_paise": tx_detail.amount_paise,
                        "transaction_date": tx_detail.transaction_date,
                        "voucher_reference": tx_detail.voucher_reference,
                        "description": tx_detail.description,
                        "recorded_by_membership_id": (
                            tx_detail.recorded_by_membership_id
                        ),
                        "recorded_by_name": tx_detail.recorded_by_name,
                        "created_at": tx_detail.created_at,
                        "grant_status": res.funding.status,
                        "balance": res.balance,
                        "warnings": list(res.warnings),
                    }
                ).data,
            )
            return 201, body

        return _run_required_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=f"POST /api/v1/researchops/funding/{funding_id}/transactions/",
            request_payload=payload,
            handler=_do_record,
        )


def _coerce_optional_int(raw_value: str | None, *, param_name: str) -> int | None:
    if raw_value is None or raw_value == "":
        return None
    try:
        return int(raw_value)
    except (TypeError, ValueError) as exc:
        raise ValidationDomainError(f"{param_name} must be an integer.") from exc


def _to_author_inputs(items: list[dict[str, Any]]) -> list[PublicationAuthorInput]:
    return [
        PublicationAuthorInput(
            membership_id=item.get("membership_id"),
            student_profile_id=item.get("student_profile_id"),
            external_author_name=str(item.get("external_author_name") or ""),
            author_order=int(item["author_order"]),
            is_corresponding=bool(item.get("is_corresponding", False)),
        )
        for item in items
    ]


class PublicationListCreateView(TenantBoundAPIView):
    """List scoped publications or create a publication with ordered authors."""

    pagination_class = LabOpsPagination
    serializer_class = PublicationSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=PUBLICATION_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=PUBLICATION_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "campus_id", OpenApiTypes.UUID, "Filter publications by campus UUID."
            ),
            _query_param(
                "department_id",
                OpenApiTypes.UUID,
                "Filter publications by department UUID.",
            ),
            _query_param(
                "research_project_id",
                OpenApiTypes.UUID,
                "Filter publications by linked research project UUID.",
            ),
            _query_param(
                "publication_type",
                OpenApiTypes.STR,
                "Filter by PublicationType.",
                enum=list(PublicationType.values),
            ),
            _query_param(
                "verification_status",
                OpenApiTypes.STR,
                "Filter by VerificationStatus.",
                enum=list(VerificationStatus.values),
            ),
            _query_param(
                "publication_year",
                OpenApiTypes.INT,
                "Filter by four-digit publication year (1900-2100).",
            ),
            _query_param(
                "search",
                OpenApiTypes.STR,
                "Case-insensitive match against title, venue_name, or DOI.",
            ),
        ],
        responses={200: PublicationSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        _assert_supported_query_params(
            request,
            allowed={
                "campus_id",
                "department_id",
                "research_project_id",
                "publication_type",
                "verification_status",
                "publication_year",
                "search",
                "page",
                "page_size",
            },
        )
        qs = list_publications_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            research_project_id=_coerce_optional_uuid(
                request.query_params.get("research_project_id"),
                param_name="research_project_id",
            ),
            publication_type=request.query_params.get("publication_type") or None,
            verification_status=request.query_params.get("verification_status") or None,
            publication_year=_coerce_optional_int(
                request.query_params.get("publication_year"),
                param_name="publication_year",
            ),
            search=request.query_params.get("search") or None,
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        enriched = enrich_publications(tenant_id=tenant_id, rows=items)
        serialized = PublicationSerializer(enriched, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=PublicationCreateSerializer,
        responses={
            201: PublicationSerializer,
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = PublicationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        author_inputs = _to_author_inputs(data["authors"])
        payload = {
            "campus_id": str(data["campus_id"]),
            "department_id": str(data["department_id"]),
            "research_project_id": (
                str(data["research_project_id"])
                if data.get("research_project_id")
                else None
            ),
            "title": str(data["title"]),
            "publication_type": str(data["publication_type"]),
            "venue_name": str(data["venue_name"]),
            "indexing": str(data.get("indexing", "")),
            "doi": str(data.get("doi", "")),
            "publication_year": int(data["publication_year"]),
            "published_date": (
                data["published_date"].isoformat()
                if data.get("published_date") is not None
                else None
            ),
            "authors": [
                {
                    "membership_id": (
                        str(a.membership_id) if a.membership_id else None
                    ),
                    "student_profile_id": (
                        str(a.student_profile_id) if a.student_profile_id else None
                    ),
                    "external_author_name": a.external_author_name,
                    "author_order": a.author_order,
                    "is_corresponding": a.is_corresponding,
                }
                for a in author_inputs
            ],
        }

        def _do_create() -> tuple[int, dict[str, Any]]:
            pub = create_publication(
                tenant_id=tenant_id,
                campus_id=data["campus_id"],
                department_id=data["department_id"],
                research_project_id=data.get("research_project_id"),
                title=str(data["title"]),
                publication_type=str(data["publication_type"]),
                venue_name=str(data["venue_name"]),
                indexing=str(data.get("indexing", "")),
                doi=str(data.get("doi", "")),
                publication_year=int(data["publication_year"]),
                published_date=data.get("published_date"),
                authors=author_inputs,
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_publications(tenant_id=tenant_id, rows=[pub])
            return 201, cast(dict[str, Any], PublicationSerializer(enriched[0]).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST /api/v1/researchops/publications/",
            request_payload=payload,
            handler=_do_create,
        )


class PublicationDetailView(TenantBoundAPIView):
    """Retrieve or update a scoped institutional Publication."""

    serializer_class = PublicationSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=PUBLICATION_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=PUBLICATION_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(responses={200: PublicationSerializer})
    def get(self, request: Request, publication_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        pub = get_publication(
            tenant_id=tenant_id,
            publication_id=publication_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
        )
        enriched = enrich_publications(tenant_id=tenant_id, rows=[pub])
        return Response(PublicationSerializer(enriched[0]).data, status=200)

    @extend_schema(
        request=PublicationUpdateSerializer,
        responses={200: PublicationSerializer},
    )
    def patch(self, request: Request, publication_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = PublicationUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        authors_arg = (
            _to_author_inputs(data["authors"])
            if "authors" in data
            else PUBLICATION_UNSET
        )
        pub = update_publication(
            tenant_id=tenant_id,
            publication_id=publication_id,
            campus_id=data.get("campus_id", PUBLICATION_UNSET),
            department_id=data.get("department_id", PUBLICATION_UNSET),
            research_project_id=data.get("research_project_id", PUBLICATION_UNSET),
            title=data.get("title", PUBLICATION_UNSET),
            publication_type=data.get("publication_type", PUBLICATION_UNSET),
            venue_name=data.get("venue_name", PUBLICATION_UNSET),
            indexing=data.get("indexing", PUBLICATION_UNSET),
            doi=data.get("doi", PUBLICATION_UNSET),
            publication_year=data.get("publication_year", PUBLICATION_UNSET),
            published_date=data.get("published_date", PUBLICATION_UNSET),
            authors=authors_arg,
            expected_updated_at=data.get("expected_updated_at"),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        enriched = enrich_publications(tenant_id=tenant_id, rows=[pub])
        return Response(PublicationSerializer(enriched[0]).data, status=200)


class PublicationVerifyView(TenantBoundAPIView):
    """Verify or reject a SUBMITTED publication (blocks creator & internal authors)."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=PUBLICATION_VERIFY_PERMISSIONS),
    ]
    serializer_class = PublicationSerializer

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=PublicationVerifySerializer,
        responses={
            200: PublicationSerializer,
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request, publication_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        get_publication_for_scope(
            tenant_id=tenant_id,
            publication_id=publication_id,
            scope=_scope_obj(request),
            action_label="Verifying this publication",
        )
        serializer = PublicationVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payload = {
            "publication_id": str(publication_id),
            "decision": str(data["decision"]),
            "remarks": str(data.get("remarks", "")),
            "expected_updated_at": (
                data["expected_updated_at"].isoformat()
                if data.get("expected_updated_at") is not None
                else None
            ),
        }

        def _do_verify() -> tuple[int, dict[str, Any]]:
            pub = verify_publication(
                tenant_id=tenant_id,
                publication_id=publication_id,
                decision=str(data["decision"]),
                remarks=str(data.get("remarks", "")),
                expected_updated_at=data.get("expected_updated_at"),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_publications(tenant_id=tenant_id, rows=[pub])
            return 200, cast(dict[str, Any], PublicationSerializer(enriched[0]).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=f"POST /api/v1/researchops/publications/{publication_id}/verify/",
            request_payload=payload,
            handler=_do_verify,
        )


class PublicationResubmitView(TenantBoundAPIView):
    """Controlled REJECTED -> SUBMITTED transition for institutional publications."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=PUBLICATION_MANAGE_PERMISSIONS),
    ]
    serializer_class = PublicationSerializer

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=PublicationResubmitSerializer,
        responses={
            200: PublicationSerializer,
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request, publication_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        get_publication_for_scope(
            tenant_id=tenant_id,
            publication_id=publication_id,
            scope=_scope_obj(request),
            action_label="Resubmitting this publication",
        )
        serializer = PublicationResubmitSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payload = {
            "publication_id": str(publication_id),
            "remarks": str(data.get("remarks", "")),
            "expected_updated_at": (
                data["expected_updated_at"].isoformat()
                if data.get("expected_updated_at") is not None
                else None
            ),
        }

        def _do_resubmit() -> tuple[int, dict[str, Any]]:
            pub = resubmit_publication(
                tenant_id=tenant_id,
                publication_id=publication_id,
                remarks=str(data.get("remarks", "")),
                expected_updated_at=data.get("expected_updated_at"),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_publications(tenant_id=tenant_id, rows=[pub])
            return 200, cast(dict[str, Any], PublicationSerializer(enriched[0]).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=(
                f"POST /api/v1/researchops/publications/{publication_id}/resubmit/"
            ),
            request_payload=payload,
            handler=_do_resubmit,
        )


class PatentListCreateView(TenantBoundAPIView):
    """List scoped patents or record a new institutional IP / patent filing."""

    pagination_class = LabOpsPagination
    serializer_class = PatentSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=PATENT_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=PATENT_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "campus_id", OpenApiTypes.UUID, "Filter patents by campus UUID."
            ),
            _query_param(
                "department_id",
                OpenApiTypes.UUID,
                "Filter patents by department UUID.",
            ),
            _query_param(
                "research_project_id",
                OpenApiTypes.UUID,
                "Filter patents by linked research project UUID.",
            ),
            _query_param(
                "status",
                OpenApiTypes.STR,
                "Filter by PatentStatus.",
                enum=list(PatentStatus.values),
            ),
            _query_param(
                "verification_status",
                OpenApiTypes.STR,
                "Filter by VerificationStatus.",
                enum=list(VerificationStatus.values),
            ),
            _query_param(
                "jurisdiction",
                OpenApiTypes.STR,
                "Filter by patent jurisdiction code (case-insensitive).",
            ),
            _query_param(
                "search",
                OpenApiTypes.STR,
                "Match against title, application_number, or patent_number.",
            ),
        ],
        responses={200: PatentSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        _assert_supported_query_params(
            request,
            allowed={
                "campus_id",
                "department_id",
                "research_project_id",
                "status",
                "verification_status",
                "jurisdiction",
                "search",
                "page",
                "page_size",
            },
        )
        qs = list_patents_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            research_project_id=_coerce_optional_uuid(
                request.query_params.get("research_project_id"),
                param_name="research_project_id",
            ),
            status=request.query_params.get("status") or None,
            verification_status=request.query_params.get("verification_status") or None,
            jurisdiction=request.query_params.get("jurisdiction") or None,
            search=request.query_params.get("search") or None,
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        enriched = enrich_patents(tenant_id=tenant_id, rows=items)
        serialized = PatentSerializer(enriched, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=PatentCreateSerializer,
        responses={
            201: PatentSerializer,
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = PatentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payload = {
            "campus_id": str(data["campus_id"]),
            "department_id": str(data["department_id"]),
            "research_project_id": (
                str(data["research_project_id"])
                if data.get("research_project_id")
                else None
            ),
            "title": str(data["title"]),
            "application_number": str(data["application_number"]),
            "patent_number": str(data.get("patent_number", "")),
            "jurisdiction": str(data.get("jurisdiction", "IN")),
            "filing_date": data["filing_date"].isoformat(),
            "grant_date": (
                data["grant_date"].isoformat()
                if data.get("grant_date") is not None
                else None
            ),
            "status": str(data.get("status", PatentStatus.FILED)),
            "lead_inventor_membership_id": (
                str(data["lead_inventor_membership_id"])
                if data.get("lead_inventor_membership_id")
                else None
            ),
            "document_file_id": (
                str(data["document_file_id"]) if data.get("document_file_id") else None
            ),
        }

        def _do_create() -> tuple[int, dict[str, Any]]:
            patent = create_patent(
                tenant_id=tenant_id,
                campus_id=data["campus_id"],
                department_id=data["department_id"],
                research_project_id=data.get("research_project_id"),
                title=str(data["title"]),
                application_number=str(data["application_number"]),
                patent_number=str(data.get("patent_number", "")),
                jurisdiction=str(data.get("jurisdiction", "IN")),
                filing_date=data["filing_date"],
                grant_date=data.get("grant_date"),
                status=str(data.get("status", PatentStatus.FILED)),
                lead_inventor_membership_id=data.get("lead_inventor_membership_id"),
                document_file_id=data.get("document_file_id"),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_patents(tenant_id=tenant_id, rows=[patent])
            return 201, cast(dict[str, Any], PatentSerializer(enriched[0]).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST /api/v1/researchops/patents/",
            request_payload=payload,
            handler=_do_create,
        )


class PatentDetailView(TenantBoundAPIView):
    """Retrieve or update a scoped Patent (prosecution-only once VERIFIED)."""

    serializer_class = PatentSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=PATENT_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=PATENT_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(responses={200: PatentSerializer})
    def get(self, request: Request, patent_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        patent = get_patent(
            tenant_id=tenant_id,
            patent_id=patent_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
        )
        enriched = enrich_patents(tenant_id=tenant_id, rows=[patent])
        return Response(PatentSerializer(enriched[0]).data, status=200)

    @extend_schema(
        request=PatentUpdateSerializer,
        responses={200: PatentSerializer},
    )
    def patch(self, request: Request, patent_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = PatentUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        patent = update_patent(
            tenant_id=tenant_id,
            patent_id=patent_id,
            campus_id=data.get("campus_id", PATENT_UNSET),
            department_id=data.get("department_id", PATENT_UNSET),
            research_project_id=data.get("research_project_id", PATENT_UNSET),
            title=data.get("title", PATENT_UNSET),
            application_number=data.get("application_number", PATENT_UNSET),
            patent_number=data.get("patent_number", PATENT_UNSET),
            jurisdiction=data.get("jurisdiction", PATENT_UNSET),
            filing_date=data.get("filing_date", PATENT_UNSET),
            grant_date=data.get("grant_date", PATENT_UNSET),
            status=data.get("status", PATENT_UNSET),
            lead_inventor_membership_id=data.get(
                "lead_inventor_membership_id", PATENT_UNSET
            ),
            document_file_id=data.get("document_file_id", PATENT_UNSET),
            expected_updated_at=data.get("expected_updated_at"),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        enriched = enrich_patents(tenant_id=tenant_id, rows=[patent])
        return Response(PatentSerializer(enriched[0]).data, status=200)


class PatentVerifyView(TenantBoundAPIView):
    """Verify or reject a SUBMITTED patent (blocks creator & lead inventor)."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=PATENT_VERIFY_PERMISSIONS),
    ]
    serializer_class = PatentSerializer

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=PatentVerifySerializer,
        responses={
            200: PatentSerializer,
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request, patent_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        get_patent_for_scope(
            tenant_id=tenant_id,
            patent_id=patent_id,
            scope=_scope_obj(request),
            action_label="Verifying this patent",
        )
        serializer = PatentVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payload = {
            "patent_id": str(patent_id),
            "decision": str(data["decision"]),
            "remarks": str(data.get("remarks", "")),
            "expected_updated_at": (
                data["expected_updated_at"].isoformat()
                if data.get("expected_updated_at") is not None
                else None
            ),
        }

        def _do_verify() -> tuple[int, dict[str, Any]]:
            patent = verify_patent(
                tenant_id=tenant_id,
                patent_id=patent_id,
                decision=str(data["decision"]),
                remarks=str(data.get("remarks", "")),
                expected_updated_at=data.get("expected_updated_at"),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_patents(tenant_id=tenant_id, rows=[patent])
            return 200, cast(dict[str, Any], PatentSerializer(enriched[0]).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=f"POST /api/v1/researchops/patents/{patent_id}/verify/",
            request_payload=payload,
            handler=_do_verify,
        )


class PatentResubmitView(TenantBoundAPIView):
    """Controlled REJECTED -> SUBMITTED transition for institutional patents."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=PATENT_MANAGE_PERMISSIONS),
    ]
    serializer_class = PatentSerializer

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=PatentResubmitSerializer,
        responses={
            200: PatentSerializer,
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request, patent_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        get_patent_for_scope(
            tenant_id=tenant_id,
            patent_id=patent_id,
            scope=_scope_obj(request),
            action_label="Resubmitting this patent",
        )
        serializer = PatentResubmitSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payload = {
            "patent_id": str(patent_id),
            "remarks": str(data.get("remarks", "")),
            "expected_updated_at": (
                data["expected_updated_at"].isoformat()
                if data.get("expected_updated_at") is not None
                else None
            ),
        }

        def _do_resubmit() -> tuple[int, dict[str, Any]]:
            patent = resubmit_patent(
                tenant_id=tenant_id,
                patent_id=patent_id,
                remarks=str(data.get("remarks", "")),
                expected_updated_at=data.get("expected_updated_at"),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_patents(tenant_id=tenant_id, rows=[patent])
            return 200, cast(dict[str, Any], PatentSerializer(enriched[0]).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=f"POST /api/v1/researchops/patents/{patent_id}/resubmit/",
            request_payload=payload,
            handler=_do_resubmit,
        )


class ProjectInnovationView(TenantBoundAPIView):
    """Retrieve or update the 1:1 InnovationProject TRL/incubation extension."""

    serializer_class = InnovationProjectSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=INNOVATION_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=INNOVATION_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(responses={200: InnovationProjectSerializer})
    def get(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        ext = get_innovation_project(
            tenant_id=tenant_id,
            project_id=project_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
        )
        return Response(InnovationProjectSerializer(ext).data, status=200)

    @extend_schema(
        request=InnovationProjectUpdateSerializer,
        responses={200: InnovationProjectSerializer},
    )
    def patch(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = InnovationProjectUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        ext = update_innovation_project(
            tenant_id=tenant_id,
            project_id=project_id,
            trl_level=data.get("trl_level", INNOVATION_UNSET),
            incubation_stage=data.get("incubation_stage", INNOVATION_UNSET),
            problem_statement=data.get("problem_statement", INNOVATION_UNSET),
            target_sector=data.get("target_sector", INNOVATION_UNSET),
            expected_updated_at=data.get("expected_updated_at"),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(InnovationProjectSerializer(ext).data, status=200)


class ProjectPrototypeListCreateView(TenantBoundAPIView):
    """List or record prototypes strictly under an INNOVATION project."""

    pagination_class = LabOpsPagination
    serializer_class = PrototypeRecordSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=INNOVATION_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=INNOVATION_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "status",
                OpenApiTypes.STR,
                "Filter prototypes by PrototypeStatus.",
                enum=list(PrototypeStatus.values),
            ),
            _query_param(
                "search",
                OpenApiTypes.STR,
                "Case-insensitive match against prototype name.",
            ),
        ],
        responses={200: PrototypeRecordSerializer(many=True)},
    )
    def get(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        _assert_supported_query_params(
            request, allowed={"status", "search", "page", "page_size"}
        )
        qs = list_prototype_records_queryset(
            tenant_id=tenant_id,
            project_id=project_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            status=request.query_params.get("status") or None,
            search=request.query_params.get("search") or None,
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        serialized = PrototypeRecordSerializer(items, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=PrototypeRecordCreateSerializer,
        responses={
            201: PrototypeRecordSerializer,
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        get_project_for_scope(
            tenant_id=tenant_id,
            project_id=project_id,
            scope=_scope_obj(request),
            action_label="Recording prototype on this research project",
        )
        serializer = PrototypeRecordCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payload = {
            "project_id": str(project_id),
            "name": str(data["name"]),
            "version_label": str(data.get("version_label", "v1.0")),
            "description": str(data.get("description", "")),
            "demonstration_date": (
                data["demonstration_date"].isoformat()
                if data.get("demonstration_date") is not None
                else None
            ),
            "status": str(data.get("status", PrototypeStatus.IN_BUILD)),
            "photo_file_id": (
                str(data["photo_file_id"]) if data.get("photo_file_id") else None
            ),
        }

        def _do_create() -> tuple[int, dict[str, Any]]:
            proto = create_prototype_record(
                tenant_id=tenant_id,
                project_id=project_id,
                name=str(data["name"]),
                version_label=str(data.get("version_label", "v1.0")),
                description=str(data.get("description", "")),
                demonstration_date=data.get("demonstration_date"),
                status=str(data.get("status", PrototypeStatus.IN_BUILD)),
                photo_file_id=data.get("photo_file_id"),
                scope=_scope_obj(request),
                caller_permissions=_caller_permissions(request),
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            return 201, cast(dict[str, Any], PrototypeRecordSerializer(proto).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint=f"POST /api/v1/researchops/projects/{project_id}/prototypes/",
            request_payload=payload,
            handler=_do_create,
        )


class ProjectPrototypeDetailView(TenantBoundAPIView):
    """Retrieve or update a PrototypeRecord under an INNOVATION project."""

    serializer_class = PrototypeRecordSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=INNOVATION_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=INNOVATION_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(responses={200: PrototypeRecordSerializer})
    def get(
        self, request: Request, project_id: uuid.UUID, prototype_id: uuid.UUID
    ) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        proto = get_prototype_record(
            tenant_id=tenant_id,
            project_id=project_id,
            prototype_id=prototype_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
        )
        return Response(PrototypeRecordSerializer(proto).data, status=200)

    @extend_schema(
        request=PrototypeRecordUpdateSerializer,
        responses={200: PrototypeRecordSerializer},
    )
    def patch(
        self, request: Request, project_id: uuid.UUID, prototype_id: uuid.UUID
    ) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = PrototypeRecordUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        proto = update_prototype_record(
            tenant_id=tenant_id,
            project_id=project_id,
            prototype_id=prototype_id,
            name=data.get("name", INNOVATION_UNSET),
            version_label=data.get("version_label", INNOVATION_UNSET),
            description=data.get("description", INNOVATION_UNSET),
            demonstration_date=data.get("demonstration_date", INNOVATION_UNSET),
            status=data.get("status", INNOVATION_UNSET),
            photo_file_id=data.get("photo_file_id", INNOVATION_UNSET),
            expected_updated_at=data.get("expected_updated_at"),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(PrototypeRecordSerializer(proto).data, status=200)


# ---------------------------------------------------------------------------
# M5.7: Faculty Profiles, Student Profiles, Scoped Members, Projects, Dashboard
# ---------------------------------------------------------------------------


class FacultyProfileListCreateView(TenantBoundAPIView):
    """List scoped FacultyProfiles or create a 1:1 profile for an active member."""

    pagination_class = LabOpsPagination
    serializer_class = FacultyProfileSummarySerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=FACULTY_PROFILE_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=FACULTY_PROFILE_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param("campus_id", OpenApiTypes.UUID, "Filter by campus UUID"),
            _query_param(
                "department_id", OpenApiTypes.UUID, "Filter by department UUID"
            ),
            _query_param(
                "search",
                OpenApiTypes.STR,
                "Search name, employee code, designation, ORCID, or Scopus",
            ),
        ],
        responses={200: FacultyProfileSummarySerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        _assert_supported_query_params(
            request,
            allowed={"campus_id", "department_id", "search", "page", "page_size"},
        )
        qs = list_faculty_profiles_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            search=request.query_params.get("search") or None,
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        enriched = enrich_faculty_profiles(tenant_id=tenant_id, rows=items)
        serialized = FacultyProfileSummarySerializer(enriched, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=FacultyProfileCreateSerializer,
        responses={
            201: FacultyProfileSummarySerializer,
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = FacultyProfileCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        scope = _scope_obj(request)
        perms = _caller_permissions(request)

        # Pre-idempotency auth, membership, self-only & OWNED_ONLY scope checks.
        preflight_faculty_profile_create(
            tenant_id=tenant_id,
            membership_id=data["membership_id"],
            department_id=data["department_id"],
            campus_id=data.get("campus_id"),
            scope=scope,
            caller_permissions=perms,
            actor_membership_id=actor_member_id,
        )

        payload = {
            "membership_id": str(data["membership_id"]),
            "department_id": str(data["department_id"]),
            "campus_id": str(data["campus_id"]) if data.get("campus_id") else None,
            "designation": str(data.get("designation", "")),
            "highest_qualification": str(data.get("highest_qualification", "")),
            "research_areas": [str(a) for a in data.get("research_areas", [])],
            "orcid_id": str(data.get("orcid_id", "")),
            "scopus_id": str(data.get("scopus_id", "")),
            "google_scholar_url": str(data.get("google_scholar_url", "")),
            "bio": str(data.get("bio", "")),
        }

        def _do_create() -> tuple[int, dict[str, Any]]:
            profile = create_faculty_profile(
                tenant_id=tenant_id,
                membership_id=data["membership_id"],
                department_id=data["department_id"],
                campus_id=data.get("campus_id"),
                designation=str(data.get("designation", "")),
                highest_qualification=str(data.get("highest_qualification", "")),
                research_areas=data.get("research_areas"),
                orcid_id=str(data.get("orcid_id", "")),
                scopus_id=str(data.get("scopus_id", "")),
                google_scholar_url=str(data.get("google_scholar_url", "")),
                bio=str(data.get("bio", "")),
                scope=scope,
                caller_permissions=perms,
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_faculty_profiles(tenant_id=tenant_id, rows=[profile])
            return 201, cast(
                dict[str, Any], FacultyProfileSummarySerializer(enriched[0]).data
            )

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST /api/v1/researchops/faculty-profiles/",
            request_payload=payload,
            handler=_do_create,
        )


class FacultyProfileDetailView(TenantBoundAPIView):
    """Retrieve aggregated scoped summary or update a FacultyProfile."""

    serializer_class = FacultyProfileAggregatedSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=FACULTY_PROFILE_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=FACULTY_PROFILE_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(responses={200: FacultyProfileAggregatedSerializer})
    def get(self, request: Request, profile_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        summary = get_faculty_profile(
            tenant_id=tenant_id,
            profile_id=profile_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
        )
        return Response(FacultyProfileAggregatedSerializer(summary).data, status=200)

    @extend_schema(
        request=FacultyProfileUpdateSerializer,
        responses={200: FacultyProfileSummarySerializer},
    )
    def patch(self, request: Request, profile_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = FacultyProfileUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        profile = update_faculty_profile(
            tenant_id=tenant_id,
            profile_id=profile_id,
            department_id=data.get("department_id", PROFILE_UNSET),
            campus_id=data.get("campus_id", PROFILE_UNSET),
            designation=data.get("designation", PROFILE_UNSET),
            highest_qualification=data.get("highest_qualification", PROFILE_UNSET),
            research_areas=data.get("research_areas", PROFILE_UNSET),
            orcid_id=data.get("orcid_id", PROFILE_UNSET),
            scopus_id=data.get("scopus_id", PROFILE_UNSET),
            google_scholar_url=data.get("google_scholar_url", PROFILE_UNSET),
            bio=data.get("bio", PROFILE_UNSET),
            expected_updated_at=data.get("expected_updated_at"),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        enriched = enrich_faculty_profiles(tenant_id=tenant_id, rows=[profile])
        return Response(FacultyProfileSummarySerializer(enriched[0]).data, status=200)


class StudentProfileListCreateView(TenantBoundAPIView):
    """List or create non-login institutional StudentProfiles (0 contact PII)."""

    pagination_class = LabOpsPagination
    serializer_class = StudentProfileSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=STUDENT_PROFILE_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=STUDENT_PROFILE_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param("campus_id", OpenApiTypes.UUID, "Filter by campus UUID"),
            _query_param(
                "department_id", OpenApiTypes.UUID, "Filter by department UUID"
            ),
            _query_param(
                "graduation_year",
                OpenApiTypes.INT,
                "Filter by graduation year (1950-2100)",
            ),
            _query_param(
                "status",
                OpenApiTypes.STR,
                "Filter by StudentProfileStatus",
                enum=list(StudentProfileStatus.values),
            ),
            _query_param(
                "search",
                OpenApiTypes.STR,
                "Search roll_number, full_name, or program only",
            ),
        ],
        responses={200: StudentProfileSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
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
        qs = list_student_profiles_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            graduation_year=_coerce_optional_int(
                request.query_params.get("graduation_year"),
                param_name="graduation_year",
            ),
            status=request.query_params.get("status") or None,
            search=request.query_params.get("search") or None,
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        serialized = StudentProfileSerializer(items, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=StudentProfileCreateSerializer,
        responses={
            201: StudentProfileSerializer,
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = StudentProfileCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        scope = _scope_obj(request)
        perms = _caller_permissions(request)

        preflight_student_profile_create(
            tenant_id=tenant_id,
            department_id=data["department_id"],
            campus_id=data.get("campus_id"),
            scope=scope,
            caller_permissions=perms,
            actor_membership_id=actor_member_id,
        )

        payload = {
            "department_id": str(data["department_id"]),
            "campus_id": str(data["campus_id"]) if data.get("campus_id") else None,
            "roll_number": str(data["roll_number"]),
            "full_name": str(data["full_name"]),
            "program": str(data.get("program", "")),
            "current_semester": data.get("current_semester"),
            "graduation_year": data.get("graduation_year"),
            "status": str(data.get("status", StudentProfileStatus.ACTIVE)),
        }

        def _do_create() -> tuple[int, dict[str, Any]]:
            # Gate #1: HTTP views never forward email or phone until GOV-024 completes.
            student = create_student_profile(
                tenant_id=tenant_id,
                department_id=data["department_id"],
                campus_id=data.get("campus_id"),
                roll_number=str(data["roll_number"]),
                full_name=str(data["full_name"]),
                program=str(data.get("program", "")),
                current_semester=data.get("current_semester"),
                graduation_year=data.get("graduation_year"),
                status=str(data.get("status", StudentProfileStatus.ACTIVE)),
                scope=scope,
                caller_permissions=perms,
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            return 201, cast(dict[str, Any], StudentProfileSerializer(student).data)

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST /api/v1/researchops/student-profiles/",
            request_payload=payload,
            handler=_do_create,
        )


class StudentProfileDetailView(TenantBoundAPIView):
    """Retrieve detail & scoped participations or PATCH a StudentProfile."""

    serializer_class = StudentProfileDetailSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=STUDENT_PROFILE_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=STUDENT_PROFILE_MANAGE_PERMISSIONS)(),
        ]

    @extend_schema(responses={200: StudentProfileDetailSerializer})
    def get(self, request: Request, student_profile_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        detail = get_student_profile_detail(
            tenant_id=tenant_id,
            student_profile_id=student_profile_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
        )
        return Response(StudentProfileDetailSerializer(detail).data, status=200)

    @extend_schema(
        request=StudentProfileUpdateSerializer,
        responses={200: StudentProfileSerializer},
    )
    def patch(self, request: Request, student_profile_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = StudentProfileUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        student = update_student_profile(
            tenant_id=tenant_id,
            student_profile_id=student_profile_id,
            department_id=data.get("department_id", PROFILE_UNSET),
            campus_id=data.get("campus_id", PROFILE_UNSET),
            roll_number=data.get("roll_number", PROFILE_UNSET),
            full_name=data.get("full_name", PROFILE_UNSET),
            program=data.get("program", PROFILE_UNSET),
            current_semester=data.get("current_semester", PROFILE_UNSET),
            graduation_year=data.get("graduation_year", PROFILE_UNSET),
            status=data.get("status", PROFILE_UNSET),
            expected_updated_at=data.get("expected_updated_at"),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(StudentProfileSerializer(student).data, status=200)


class ResearchOpsMemberCandidateListView(TenantBoundAPIView):
    """Scoped active staff selector endpoint for ResearchOps UI dropdowns (Gate #2)."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=RESEARCHOPS_MEMBER_VIEW_PERMISSIONS),
    ]
    pagination_class = LabOpsPagination
    serializer_class = ResearchOpsMemberCandidateSerializer

    @extend_schema(
        parameters=[
            _query_param(
                "campus_id", OpenApiTypes.UUID, "Intersect campus UUID filter"
            ),
            _query_param(
                "department_id", OpenApiTypes.UUID, "Intersect department UUID filter"
            ),
            _query_param(
                "search", OpenApiTypes.STR, "Search full_name or employee_code"
            ),
            _query_param(
                "without_faculty_profile",
                OpenApiTypes.BOOL,
                "Filter members lacking (true) or holding (false) a FacultyProfile",
            ),
            _query_param(
                "eligible_guide_only",
                OpenApiTypes.BOOL,
                "Require faculty_member role + tenant FacultyProfile eligibility",
            ),
        ],
        responses={200: ResearchOpsMemberCandidateSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        _assert_supported_query_params(
            request,
            allowed={
                "campus_id",
                "department_id",
                "search",
                "without_faculty_profile",
                "eligible_guide_only",
                "page",
                "page_size",
            },
        )
        raw_wo_fp = request.query_params.get("without_faculty_profile")
        wo_fp: bool | None = (
            _coerce_optional_bool(raw_wo_fp, param_name="without_faculty_profile")
            if raw_wo_fp not in {None, ""}
            else None
        )
        qs = list_researchops_candidate_members_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            search=request.query_params.get("search") or None,
            without_faculty_profile=wo_fp,
            eligible_guide_only=_coerce_optional_bool(
                request.query_params.get("eligible_guide_only"),
                param_name="eligible_guide_only",
                default=False,
            ),
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        enriched = enrich_researchops_candidate_members(tenant_id=tenant_id, rows=items)
        serialized = ResearchOpsMemberCandidateSerializer(enriched, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)


class ResearchProjectListCreateView(TenantBoundAPIView):
    """List or create unified ResearchProjects across FACULTY/STUDENT/INNOVATION."""

    pagination_class = LabOpsPagination
    serializer_class = ResearchProjectSummarySerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=PROJECT_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=PROJECT_CREATE_PERMISSIONS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "project_type",
                OpenApiTypes.STR,
                "Filter by ResearchProjectType",
                enum=list(ResearchProjectType.values),
            ),
            _query_param(
                "status",
                OpenApiTypes.STR,
                "Filter by ResearchProjectStatus",
                enum=list(ResearchProjectStatus.values),
            ),
            _query_param("campus_id", OpenApiTypes.UUID, "Filter by campus UUID"),
            _query_param(
                "department_id", OpenApiTypes.UUID, "Filter by department UUID"
            ),
            _query_param(
                "guide_id",
                OpenApiTypes.UUID,
                "Filter by active primary/co-guide membership UUID",
            ),
            _query_param(
                "principal_investigator_id",
                OpenApiTypes.UUID,
                "Filter by principal_investigator membership UUID",
            ),
            _query_param("search", OpenApiTypes.STR, "Search project_code or title"),
        ],
        responses={200: ResearchProjectSummarySerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        _assert_supported_query_params(
            request,
            allowed={
                "project_type",
                "status",
                "campus_id",
                "department_id",
                "guide_id",
                "principal_investigator_id",
                "search",
                "page",
                "page_size",
            },
        )
        qs = list_research_projects_queryset(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            project_type=request.query_params.get("project_type") or None,
            status=request.query_params.get("status") or None,
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            guide_id=_coerce_optional_uuid(
                request.query_params.get("guide_id"), param_name="guide_id"
            ),
            principal_investigator_id=_coerce_optional_uuid(
                request.query_params.get("principal_investigator_id"),
                param_name="principal_investigator_id",
            ),
            search=request.query_params.get("search") or None,
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        enriched = enrich_research_projects(tenant_id=tenant_id, rows=items)
        serialized = ResearchProjectSummarySerializer(enriched, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[_idempotency_header_param()],
        request=ResearchProjectCreateSerializer,
        responses={
            201: ResearchProjectSummarySerializer,
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = ResearchProjectCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        scope = _scope_obj(request)
        perms = _caller_permissions(request)

        preflight_research_project_create(
            tenant_id=tenant_id,
            department_id=data["department_id"],
            campus_id=data.get("campus_id"),
            project_type=str(data["project_type"]),
            principal_investigator_id=data.get("principal_investigator_id"),
            status=str(data.get("status", ResearchProjectStatus.DRAFT)),
            scope=scope,
            caller_permissions=perms,
            actor_membership_id=actor_member_id,
        )

        raw_inn = data.get("innovation")
        innovation_input = (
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
        payload = {
            "project_type": str(data["project_type"]),
            "department_id": str(data["department_id"]),
            "campus_id": str(data["campus_id"]) if data.get("campus_id") else None,
            "project_code": str(data["project_code"]),
            "title": str(data["title"]),
            "description": str(data.get("description", "")),
            "principal_investigator_id": (
                str(data["principal_investigator_id"])
                if data.get("principal_investigator_id")
                else None
            ),
            "start_date": (
                data["start_date"].isoformat()
                if data.get("start_date") is not None
                else None
            ),
            "expected_end_date": (
                data["expected_end_date"].isoformat()
                if data.get("expected_end_date") is not None
                else None
            ),
            "status": str(data.get("status", ResearchProjectStatus.DRAFT)),
            "remarks": str(data.get("remarks", "")),
            "innovation": (
                {
                    "problem_statement": innovation_input.problem_statement,
                    "trl_level": innovation_input.trl_level,
                    "incubation_stage": innovation_input.incubation_stage,
                    "target_sector": innovation_input.target_sector,
                }
                if innovation_input is not None
                else None
            ),
        }

        def _do_create() -> tuple[int, dict[str, Any]]:
            result = create_research_project(
                tenant_id=tenant_id,
                department_id=data["department_id"],
                project_code=str(data["project_code"]),
                title=str(data["title"]),
                project_type=str(data["project_type"]),
                campus_id=data.get("campus_id"),
                description=str(data.get("description", "")),
                principal_investigator_id=data.get("principal_investigator_id"),
                start_date=data.get("start_date"),
                expected_end_date=data.get("expected_end_date"),
                status=str(data.get("status", ResearchProjectStatus.DRAFT)),
                innovation=innovation_input,
                remarks=str(data.get("remarks", "")),
                scope=scope,
                caller_permissions=perms,
                actor_user_id=user_id,
                actor_membership_id=actor_member_id,
                ip_address=extract_client_ip(request._request),
                user_agent=_ua(request),
            )
            enriched = enrich_research_projects(
                tenant_id=tenant_id, rows=[result.project]
            )
            return 201, cast(
                dict[str, Any], ResearchProjectSummarySerializer(enriched[0]).data
            )

        return _run_optional_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST /api/v1/researchops/projects/",
            request_payload=payload,
            handler=_do_create,
        )


class ResearchProjectDetailView(TenantBoundAPIView):
    """Retrieve unified detail + history or atomically PATCH metadata/status."""

    serializer_class = ResearchProjectDetailSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method in SAFE_METHODS:
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=PROJECT_VIEW_PERMISSIONS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=PROJECT_WRITE_PERMISSIONS)(),
        ]

    @extend_schema(responses={200: ResearchProjectDetailSerializer})
    def get(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        detail = get_research_project_detail(
            tenant_id=tenant_id,
            project_id=project_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
        )
        return Response(ResearchProjectDetailSerializer(detail).data, status=200)

    @extend_schema(
        request=ResearchProjectUpdateSerializer,
        responses={200: ResearchProjectSummarySerializer},
    )
    def patch(self, request: Request, project_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        actor_member_id = _require_member_id(member_id)
        serializer = ResearchProjectUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        project = patch_research_project_with_transition(
            tenant_id=tenant_id,
            project_id=project_id,
            title=data.get("title", PROJECT_UNSET),
            description=data.get("description", PROJECT_UNSET),
            principal_investigator_id=data.get(
                "principal_investigator_id", PROJECT_UNSET
            ),
            start_date=data.get("start_date", PROJECT_UNSET),
            expected_end_date=data.get("expected_end_date", PROJECT_UNSET),
            outcome_summary=data.get("outcome_summary", PROJECT_UNSET),
            to_status=data.get("status", PROJECT_UNSET),
            remarks=str(data.get("remarks", "") or ""),
            actual_end_date=data.get("actual_end_date"),
            expected_updated_at=data.get("expected_updated_at"),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=actor_member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        enriched = enrich_research_projects(tenant_id=tenant_id, rows=[project])
        return Response(ResearchProjectSummarySerializer(enriched[0]).data, status=200)


class ResearchOpsDashboardView(TenantBoundAPIView):
    """Scoped 11-metric ResearchOps KPI dashboard requiring composite RBAC."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=("analytics.dashboard.view",)),
        require_tenant_permissions(read=("researchops.projects.view",)),
    ]
    serializer_class = ResearchOpsDashboardResponseSerializer

    @extend_schema(
        parameters=[
            _query_param("campus_id", OpenApiTypes.UUID, "Optional campus UUID"),
            _query_param(
                "department_id", OpenApiTypes.UUID, "Optional department UUID"
            ),
            _query_param(
                "project_type",
                OpenApiTypes.STR,
                "Optional ResearchProjectType filter",
                enum=list(ResearchProjectType.values),
            ),
            _query_param(
                "date_from", OpenApiTypes.DATE, "Optional period start (YYYY-MM-DD)"
            ),
            _query_param(
                "date_to", OpenApiTypes.DATE, "Optional period end (YYYY-MM-DD)"
            ),
            _query_param(
                "currency",
                OpenApiTypes.STR,
                "Optional 3-letter ASCII currency code (default INR)",
            ),
        ],
        responses={200: ResearchOpsDashboardResponseSerializer},
    )
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        _assert_supported_query_params(
            request,
            allowed={
                "campus_id",
                "department_id",
                "project_type",
                "date_from",
                "date_to",
                "currency",
            },
        )
        raw_currency = (
            request.query_params.get("currency")
            if "currency" in request.query_params
            else None
        )
        summary = get_researchops_dashboard_summary(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            project_type=request.query_params.get("project_type") or None,
            date_from=_coerce_optional_date(
                request.query_params.get("date_from"), param_name="date_from"
            ),
            date_to=_coerce_optional_date(
                request.query_params.get("date_to"), param_name="date_to"
            ),
            currency=raw_currency,
        )
        return Response(
            ResearchOpsDashboardResponseSerializer(summary).data,
            status=200,
        )
