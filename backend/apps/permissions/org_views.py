"""Tenant-scoped Organization & RBAC management HTTP API views."""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any, cast

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import SAFE_METHODS
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.models import User, UserSession
from apps.accounts.rate_limit import extract_client_ip
from apps.audit.models import AuditLog
from apps.audit.services import AuditService
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    SubscriptionExpiredError,
    ValidationDomainError,
)
from apps.core.middleware import get_verified_request_context
from apps.core.quotas import resolve_subscription_state
from apps.core.tenancy import coerce_uuid, tenant_context
from apps.organizations.auth import LabOpsCookieJWTAuthentication
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionRelationship,
    InstitutionRelationshipStatus,
    InstitutionRelationshipType,
    Invitation,
    InvitationStatus,
    Membership,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.organizations.org_services import (
    _UNSET,
    create_campus,
    create_department,
    create_invitation,
    create_relationship,
    delete_campus,
    delete_department,
    get_relationship,
    revoke_invitation,
    update_campus,
    update_department,
    update_relationship,
    update_tenant_profile,
)
from apps.permissions.auth_services import lookup_user_memberships
from apps.permissions.evaluator import (
    ScopeResolver,
    TenantWorkspaceMemberRequired,
    get_assignable_permissions,
    require_tenant_permissions,
)
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    Role,
    RolePermission,
)
from apps.permissions.role_services import (
    _PROTECTED_ADMIN_ROLE_SLUGS,
    _assert_scope_within_caller,
    create_custom_role,
    delete_custom_role,
    replace_membership_overrides,
    update_custom_or_system_role,
    update_membership_access,
)
from apps.permissions.serializers import (
    CampusSerializer,
    CampusWriteSerializer,
    DepartmentCreateSerializer,
    DepartmentSerializer,
    DepartmentUpdateSerializer,
    InstitutionRelationshipCreateSerializer,
    InstitutionRelationshipSerializer,
    InstitutionRelationshipUpdateSerializer,
    InvitationCreateSerializer,
    InvitationSerializer,
    MembershipOverridesUpdateSerializer,
    MembershipSummarySerializer,
    MembershipUpdateSerializer,
    PermissionCatalogSerializer,
    RoleCreateSerializer,
    RoleDetailSerializer,
    RoleUpdateSerializer,
    TenantAuditLogSerializer,
    TenantProfileSerializer,
)


def _ctx_ids(request: Request) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID | None]:
    ctx = get_verified_request_context(request._request)
    assert ctx is not None and ctx.tenant_id is not None and ctx.user is not None
    return ctx.tenant_id, ctx.user.id, ctx.membership.id if ctx.membership else None


def _ua(request: Request) -> str:
    return str(request._request.META.get("HTTP_USER_AGENT", "") or "")[:512]


def _scope(request: Request) -> ScopeResolver | None:
    return getattr(request, "labops_scope", None)


def _rbac(request: Request) -> Any:
    return getattr(request, "labops_rbac", None)


def _expose_dev_accept_path() -> bool:
    env_name = str(
        getattr(settings, "LABOPS_ENVIRONMENT", "development") or "development"
    ).lower()
    strict = bool(getattr(settings, "LABOPS_STRICT_ENV_VALIDATION", False))
    return not strict and env_name in {"development", "local", "test"}


def _assert_member_within_caller_scope(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    member: Membership,
    owner_attrs: tuple[str, ...],
) -> None:
    """Enforce multi-campus & multi-department boundaries on target memberships."""
    if scope is None:
        return
    if not scope.allows_object(
        member,
        campus_attr="primary_campus_id",
        department_attr="primary_department_id",
        owner_attrs=owner_attrs,
    ):
        raise PermissionDeniedDomainError(
            "Target membership lies outside your institutional scope."
        )
    if scope.scope_level == ScopeLevel.TENANT:
        return
    scoped_campuses = [str(c) for c in (member.scoped_campus_ids or [])]
    scoped_departments = [str(d) for d in (member.scoped_department_ids or [])]
    if scope.scope_level == ScopeLevel.CAMPUS:
        if any(cid not in scope.campus_ids for cid in scoped_campuses):
            raise PermissionDeniedDomainError(
                "Target membership spans campuses outside your scope."
            )
        if scoped_departments:
            dept_campuses = Department.objects.filter(
                tenant_id=tenant_id, id__in=scoped_departments
            ).values_list("campus_id", flat=True)
            if any(str(cid) not in scope.campus_ids for cid in dept_campuses):
                raise PermissionDeniedDomainError(
                    "Target membership spans departments outside your campus scope."
                )
    elif scope.scope_level == ScopeLevel.DEPARTMENT:
        if scoped_campuses and any(
            cid not in scope.campus_ids for cid in scoped_campuses
        ):
            raise PermissionDeniedDomainError(
                "Target membership spans campuses outside your scope."
            )
        if any(did not in scope.department_ids for did in scoped_departments):
            raise PermissionDeniedDomainError(
                "Target membership spans departments outside your scope."
            )


def _coerce_optional_uuid(
    raw_value: str | None, *, param_name: str
) -> uuid.UUID | None:
    if not raw_value:
        return None
    try:
        return coerce_uuid(raw_value)
    except (ValueError, TypeError) as exc:
        raise ValidationDomainError(
            f"Invalid UUID for query parameter '{param_name}'."
        ) from exc


class TenantBoundAPIView(GenericAPIView[Any]):
    """Bind PostgreSQL transaction-local tenant RLS GUC across entire DRF dispatch."""

    authentication_classes = [LabOpsCookieJWTAuthentication]

    def check_permissions(self, request: Any) -> None:
        super().check_permissions(request)
        if request.method not in SAFE_METHODS:
            ctx = get_verified_request_context(getattr(request, "_request", request))
            if ctx is not None and ctx.tenant_id is not None:
                state = resolve_subscription_state(tenant_id=ctx.tenant_id)
                if state is not None and state.is_write_restricted:
                    raise SubscriptionExpiredError(
                        "Organization modifications are restricted while "
                        "subscription is pending activation or expired."
                    )

    def dispatch(self, request: Any, *args: Any, **kwargs: Any) -> Any:
        ctx = get_verified_request_context(request)
        if ctx is not None and ctx.tenant_id is not None:
            with tenant_context(ctx.tenant_id):
                return super().dispatch(request, *args, **kwargs)
        return super().dispatch(request, *args, **kwargs)


class OrganizationProfileView(TenantBoundAPIView):
    """Retrieve or safely update current institution's metadata profile."""

    serializer_class = TenantProfileSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [TenantWorkspaceMemberRequired()]
        return [require_tenant_permissions(write=("organization.profile.manage",))()]

    @extend_schema(responses={200: TenantProfileSerializer})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        tenant = Tenant.objects.filter(id=tenant_id).first()
        if tenant is None:
            raise ResourceNotFoundDomainError("Tenant profile was not found.")
        return Response(
            {
                "id": str(tenant.id),
                "name": tenant.name,
                "slug": tenant.slug,
                "institution_type": tenant.institution_type,
                "legal_name": tenant.legal_name,
                "registration_identifier": tenant.registration_identifier,
                "gstin": tenant.gstin,
                "billing_email": tenant.billing_email,
                "address": tenant.address,
                "state_code": tenant.state_code,
                "timezone": tenant.timezone,
                "status": tenant.status,
            },
            status=200,
        )

    @extend_schema(
        request=TenantProfileSerializer, responses={200: TenantProfileSerializer}
    )
    def patch(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        scope = _scope(request)
        if scope is not None and scope.scope_level != "TENANT":
            raise PermissionDeniedDomainError(
                "Updating institution profile requires institution-wide (TENANT) scope."
            )
        serializer = TenantProfileSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        tenant = update_tenant_profile(
            tenant_id=tenant_id,
            actor_user_id=user_id,
            actor_membership_id=member_id,
            name=data.get("name"),
            legal_name=data.get("legal_name"),
            registration_identifier=data.get("registration_identifier"),
            gstin=data.get("gstin"),
            billing_email=data.get("billing_email"),
            address=data.get("address"),
            state_code=data.get("state_code"),
            timezone_name=data.get("timezone"),
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(
            {
                "id": str(tenant.id),
                "name": tenant.name,
                "slug": tenant.slug,
                "institution_type": tenant.institution_type,
                "legal_name": tenant.legal_name,
                "registration_identifier": tenant.registration_identifier,
                "gstin": tenant.gstin,
                "billing_email": tenant.billing_email,
                "address": tenant.address,
                "state_code": tenant.state_code,
                "timezone": tenant.timezone,
                "status": tenant.status,
            },
            status=200,
        )


class CampusListCreateView(TenantBoundAPIView):
    """List scoped institutional campuses or register a new campus."""

    serializer_class = CampusSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [TenantWorkspaceMemberRequired()]
        return [require_tenant_permissions(write=("organization.campuses.manage",))()]

    @extend_schema(responses={200: CampusSerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = Campus.objects.filter(tenant_id=tenant_id).order_by("-is_default", "name")
        scope = _scope(request)
        if scope is not None and scope.scope_level != "TENANT":
            qs = qs.filter(id__in=scope.campus_ids) if scope.campus_ids else qs.none()
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(CampusSerializer(page, many=True).data)
        return Response({"results": CampusSerializer(qs, many=True).data}, status=200)

    @extend_schema(request=CampusWriteSerializer, responses={201: CampusSerializer})
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        scope = _scope(request)
        if scope is not None and scope.scope_level != "TENANT":
            raise PermissionDeniedDomainError(
                "Creating new campuses requires institution-wide (TENANT) scope."
            )
        serializer = CampusWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if not data.get("name") or not data.get("code"):
            raise ValidationDomainError("Both campus name and code are required.")
        campus = create_campus(
            tenant_id=tenant_id,
            name=str(data["name"]),
            code=str(data["code"]),
            address=str(data.get("address") or ""),
            is_default=bool(data.get("is_default", False)),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(CampusSerializer(campus).data, status=201)


class CampusDetailView(TenantBoundAPIView):
    """Retrieve, update, or delete an unused non-default campus."""

    serializer_class = CampusSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [TenantWorkspaceMemberRequired()]
        return [require_tenant_permissions(write=("organization.campuses.manage",))()]

    @extend_schema(responses={200: CampusSerializer})
    def get(self, request: Request, campus_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        campus = Campus.objects.filter(tenant_id=tenant_id, id=campus_id).first()
        if campus is None:
            raise ResourceNotFoundDomainError("Campus was not found.")
        scope = _scope(request)
        if (
            scope is not None
            and scope.scope_level != "TENANT"
            and str(campus.id) not in scope.campus_ids
        ):
            raise PermissionDeniedDomainError(
                "Access to this campus lies outside your institutional scope."
            )
        return Response(CampusSerializer(campus).data, status=200)

    @extend_schema(request=CampusWriteSerializer, responses={200: CampusSerializer})
    def patch(self, request: Request, campus_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        campus = Campus.objects.filter(tenant_id=tenant_id, id=campus_id).first()
        if campus is None:
            raise ResourceNotFoundDomainError("Campus was not found.")
        scope = _scope(request)
        if scope is not None and not scope.allows_location(campus_id=campus.id):
            raise PermissionDeniedDomainError(
                "Managing this campus lies outside your institutional scope."
            )
        serializer = CampusWriteSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        updated = update_campus(
            tenant_id=tenant_id,
            campus=campus,
            name=data.get("name"),
            code=data.get("code"),
            address=data.get("address"),
            is_default=data.get("is_default"),
            status_value=data.get("status"),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            caller_scope=scope,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(CampusSerializer(updated).data, status=200)

    @extend_schema(responses={204: OpenApiResponse(description="Campus deleted.")})
    def delete(self, request: Request, campus_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        campus = Campus.objects.filter(tenant_id=tenant_id, id=campus_id).first()
        if campus is None:
            raise ResourceNotFoundDomainError("Campus was not found.")
        scope = _scope(request)
        if scope is not None and not scope.allows_location(campus_id=campus.id):
            raise PermissionDeniedDomainError(
                "Deleting this campus lies outside your institutional scope."
            )
        delete_campus(
            tenant_id=tenant_id,
            campus=campus,
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(status=204)


class DepartmentListCreateView(TenantBoundAPIView):
    """List scoped campus departments or create a new department."""

    serializer_class = DepartmentSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [TenantWorkspaceMemberRequired()]
        return [
            require_tenant_permissions(write=("organization.departments.manage",))()
        ]

    @extend_schema(responses={200: DepartmentSerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        campus_id = _coerce_optional_uuid(
            request.query_params.get("campus_id"), param_name="campus_id"
        )
        qs = Department.objects.filter(tenant_id=tenant_id).order_by("name")
        if campus_id is not None:
            qs = qs.filter(campus_id=campus_id)
        scope = _scope(request)
        if scope is not None and scope.scope_level != "TENANT":
            qs = scope.filter_queryset(
                qs,
                campus_field="campus_id",
                department_field="id",
                owner_fields=(),
            )
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(
                DepartmentSerializer(page, many=True).data
            )
        return Response(
            {"results": DepartmentSerializer(qs, many=True).data}, status=200
        )

    @extend_schema(
        request=DepartmentCreateSerializer, responses={201: DepartmentSerializer}
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = DepartmentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        scope = _scope(request)
        if scope is not None and scope.scope_level != "TENANT":
            if scope.scope_level != "CAMPUS":
                raise PermissionDeniedDomainError(
                    "Creating departments requires campus or institution-wide scope."
                )
            if str(data["campus_id"]) not in scope.campus_ids:
                raise PermissionDeniedDomainError(
                    "Target campus lies outside your institutional scope."
                )
        head_membership_id = data.get("head_membership_id")
        if (
            head_membership_id is not None
            and scope is not None
            and scope.scope_level != ScopeLevel.TENANT
        ):
            head_member = Membership.objects.filter(
                tenant_id=tenant_id, id=head_membership_id
            ).first()
            if head_member is not None and not scope.allows_location(
                campus_id=head_member.primary_campus_id,
                department_id=head_member.primary_department_id,
            ):
                raise PermissionDeniedDomainError(
                    "Department head membership lies outside your institutional scope."
                )
        dept = create_department(
            tenant_id=tenant_id,
            campus_id=data["campus_id"],
            name=str(data["name"]),
            code=str(data["code"]),
            head_membership_id=data.get("head_membership_id"),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(DepartmentSerializer(dept).data, status=201)


class DepartmentDetailView(TenantBoundAPIView):
    """Retrieve, update, or delete an unused department."""

    serializer_class = DepartmentSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [TenantWorkspaceMemberRequired()]
        return [
            require_tenant_permissions(write=("organization.departments.manage",))()
        ]

    @extend_schema(responses={200: DepartmentSerializer})
    def get(self, request: Request, department_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        dept = Department.objects.filter(tenant_id=tenant_id, id=department_id).first()
        if dept is None:
            raise ResourceNotFoundDomainError("Department was not found.")
        scope = _scope(request)
        if scope is not None and not scope.allows_location(
            campus_id=dept.campus_id, department_id=dept.id
        ):
            raise PermissionDeniedDomainError(
                "Access to this department lies outside your institutional scope."
            )
        return Response(DepartmentSerializer(dept).data, status=200)

    @extend_schema(
        request=DepartmentUpdateSerializer, responses={200: DepartmentSerializer}
    )
    def patch(self, request: Request, department_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        dept = Department.objects.filter(tenant_id=tenant_id, id=department_id).first()
        if dept is None:
            raise ResourceNotFoundDomainError("Department was not found.")
        scope = _scope(request)
        if scope is not None and not scope.allows_location(
            campus_id=dept.campus_id, department_id=dept.id
        ):
            raise PermissionDeniedDomainError(
                "Managing this department lies outside your institutional scope."
            )
        serializer = DepartmentUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        clear_head = "head_membership_id" in request.data and (
            data.get("head_membership_id") is None
        )
        head_membership_id = data.get("head_membership_id")
        if (
            head_membership_id is not None
            and scope is not None
            and scope.scope_level != ScopeLevel.TENANT
        ):
            head_member = Membership.objects.filter(
                tenant_id=tenant_id, id=head_membership_id
            ).first()
            if head_member is not None and not scope.allows_location(
                campus_id=head_member.primary_campus_id,
                department_id=head_member.primary_department_id,
            ):
                raise PermissionDeniedDomainError(
                    "Department head membership lies outside your institutional scope."
                )
        updated = update_department(
            tenant_id=tenant_id,
            department=dept,
            name=data.get("name"),
            code=data.get("code"),
            head_membership_id=data.get("head_membership_id"),
            clear_head=clear_head,
            status_value=data.get("status"),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(DepartmentSerializer(updated).data, status=200)

    @extend_schema(responses={204: OpenApiResponse(description="Department deleted.")})
    def delete(self, request: Request, department_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        dept = Department.objects.filter(tenant_id=tenant_id, id=department_id).first()
        if dept is None:
            raise ResourceNotFoundDomainError("Department was not found.")
        scope = _scope(request)
        if scope is not None and not scope.allows_location(
            campus_id=dept.campus_id, department_id=dept.id
        ):
            raise PermissionDeniedDomainError(
                "Deleting this department lies outside your institutional scope."
            )
        delete_department(
            tenant_id=tenant_id,
            department=dept,
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(status=204)


class InvitationListCreateView(TenantBoundAPIView):
    """List pending/historical staff invitations or invite a new staff user."""

    serializer_class = InvitationSerializer

    def get_permissions(self) -> list[Any]:
        return [
            require_tenant_permissions(
                read=("organization.users.invite",),
                write=("organization.users.invite",),
            )()
        ]

    @extend_schema(responses={200: InvitationSerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = Invitation.objects.filter(tenant_id=tenant_id).order_by("-created_at")
        status_filter = request.query_params.get("status")
        if status_filter:
            if status_filter not in InvitationStatus.values:
                raise ValidationDomainError(
                    f"Unsupported invitation status filter '{status_filter}'."
                )
            qs = qs.filter(status=status_filter)
        scope = _scope(request)
        if scope is not None:
            qs = scope.filter_queryset(
                qs,
                campus_field="primary_campus_id",
                department_field="primary_department_id",
                owner_fields=("invited_by_membership_id",),
            )
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(
                InvitationSerializer(page, many=True).data
            )
        return Response(
            {"results": InvitationSerializer(qs, many=True).data}, status=200
        )

    @extend_schema(
        request=InvitationCreateSerializer, responses={201: InvitationSerializer}
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = InvitationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        scope = _scope(request)
        effective_campus_id = data.get("primary_campus_id")
        if (
            effective_campus_id is None
            and data.get("primary_department_id") is not None
        ):
            dept_row = Department.objects.filter(
                tenant_id=tenant_id, id=data["primary_department_id"]
            ).first()
            if dept_row is not None:
                effective_campus_id = dept_row.campus_id
        if scope is not None and not scope.allows_location(
            campus_id=effective_campus_id,
            department_id=data.get("primary_department_id"),
            owner_membership_id=None,
        ):
            raise PermissionDeniedDomainError(
                "Invitation target campus or department lies outside "
                "your institutional scope."
            )
        role_ids: list[uuid.UUID] = list(dict.fromkeys(data["intended_role_ids"]))
        valid_roles = list(
            Role.objects.filter(
                tenant_id=tenant_id,
                id__in=role_ids,
                is_active=True,
                is_portal_role=False,
            )
        )
        if len(valid_roles) != len(role_ids):
            raise ValidationDomainError(
                "One or more intended roles are invalid, inactive, or portal roles."
            )
        rbac = _rbac(request)
        if rbac is not None and "institution_owner" not in rbac.roles:
            if any(r.slug == "institution_owner" for r in valid_roles):
                raise PermissionDeniedDomainError(
                    "Only an Institution Owner may invite another Institution Owner."
                )
            for intended_role in valid_roles:
                _assert_scope_within_caller(
                    target_scope=intended_role.default_scope,
                    caller_scope=scope,
                    caller_roles=rbac.roles,
                )
            role_perm_codes = set(
                RolePermission.objects.filter(
                    tenant_id=tenant_id, role_id__in=[r.id for r in valid_roles]
                ).values_list("permission__code", flat=True)
            )
            exceeded = sorted(role_perm_codes - set(rbac.permissions))
            if exceeded:
                raise PermissionDeniedDomainError(
                    "Cannot invite users into roles holding unheld permissions: "
                    f"{', '.join(exceeded)}."
                )
        inv, raw_token = create_invitation(
            tenant_id=tenant_id,
            email=data["email"],
            full_name=str(data.get("full_name") or ""),
            intended_role_ids=role_ids,
            primary_campus_id=data.get("primary_campus_id"),
            primary_department_id=data.get("primary_department_id"),
            invited_by_membership_id=member_id,
            actor_user_id=user_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        out = InvitationSerializer(inv).data
        # Return accept path only in non-production local/CI environments
        if _expose_dev_accept_path():
            out["accept_path"] = f"/accept-invite?token={raw_token}"
        return Response(out, status=201)


class InvitationRevokeView(TenantBoundAPIView):
    """Revoke a PENDING institutional invitation."""

    serializer_class = InvitationSerializer

    def get_permissions(self) -> list[Any]:
        return [require_tenant_permissions(write=("organization.users.invite",))()]

    @extend_schema(responses={200: InvitationSerializer})
    def delete(self, request: Request, invitation_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        inv = Invitation.objects.filter(tenant_id=tenant_id, id=invitation_id).first()
        if inv is None:
            raise ResourceNotFoundDomainError("Invitation was not found.")
        scope = _scope(request)
        if scope is not None and not scope.allows_location(
            campus_id=inv.primary_campus_id,
            department_id=inv.primary_department_id,
            owner_membership_id=inv.invited_by_membership_id,
        ):
            raise PermissionDeniedDomainError(
                "Access to this invitation lies outside your institutional scope."
            )
        rbac = _rbac(request)
        if rbac is not None and "institution_owner" not in rbac.roles:
            intended_roles = list(
                Role.objects.filter(tenant_id=tenant_id, id__in=inv.intended_role_ids)
            )
            if any(r.slug in _PROTECTED_ADMIN_ROLE_SLUGS for r in intended_roles):
                raise PermissionDeniedDomainError(
                    "Only an Institution Owner may revoke an Institution or "
                    "University Administrator invitation."
                )
            for intended_role in intended_roles:
                _assert_scope_within_caller(
                    target_scope=intended_role.default_scope,
                    caller_scope=scope,
                    caller_roles=rbac.roles,
                )
        updated = revoke_invitation(
            tenant_id=tenant_id,
            invitation=inv,
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(InvitationSerializer(updated).data, status=200)


class PermissionCatalogView(TenantBoundAPIView):
    """List global non-platform permissions assignable to tenant roles."""

    serializer_class = PermissionCatalogSerializer

    def get_permissions(self) -> list[Any]:
        return [
            require_tenant_permissions(
                read=("organization.roles.manage", "organization.users.invite")
            )()
        ]

    @extend_schema(responses={200: PermissionCatalogSerializer(many=True)})
    def get(self, request: Request) -> Response:
        del request
        perms = get_assignable_permissions()
        return Response(
            {"results": PermissionCatalogSerializer(perms, many=True).data},
            status=200,
        )


def _serialize_role_list(
    tenant_id: uuid.UUID, roles: list[Role]
) -> list[dict[str, Any]]:
    role_ids = [r.id for r in roles]
    perms_map: dict[uuid.UUID, list[str]] = defaultdict(list)
    for rp in RolePermission.objects.filter(
        tenant_id=tenant_id, role_id__in=role_ids
    ).select_related("permission"):
        perms_map[rp.role_id].append(rp.permission.code)
    member_counts: dict[uuid.UUID, int] = defaultdict(int)
    for mr in MembershipRole.objects.filter(tenant_id=tenant_id, role_id__in=role_ids):
        member_counts[mr.role_id] += 1
    return [
        {
            "id": str(r.id),
            "tenant_id": str(r.tenant_id),
            "name": r.name,
            "slug": r.slug,
            "description": r.description,
            "default_scope": r.default_scope,
            "is_system_role": r.is_system_role,
            "is_portal_role": r.is_portal_role,
            "is_active": r.is_active,
            "permission_codes": sorted(perms_map[r.id]),
            "member_count": member_counts[r.id],
        }
        for r in roles
    ]


class RoleListCreateView(TenantBoundAPIView):
    """List predefined + custom roles or create a new custom institutional role."""

    serializer_class = RoleDetailSerializer

    def get_permissions(self) -> list[Any]:
        return [
            require_tenant_permissions(
                read=("organization.roles.manage", "organization.users.invite"),
                write=("organization.roles.manage",),
            )()
        ]

    @extend_schema(responses={200: RoleDetailSerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        roles = list(
            Role.objects.filter(tenant_id=tenant_id, is_portal_role=False).order_by(
                "-is_system_role", "name"
            )
        )
        return Response({"results": _serialize_role_list(tenant_id, roles)}, status=200)

    @extend_schema(request=RoleCreateSerializer, responses={201: RoleDetailSerializer})
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = RoleCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        rbac = _rbac(request)
        role = create_custom_role(
            tenant_id=tenant_id,
            name=data["name"],
            slug=data["slug"],
            description=data.get("description", ""),
            default_scope=data.get("default_scope", "DEPARTMENT"),
            permission_codes=list(data.get("permission_codes", [])),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            caller_roles=rbac.roles if rbac else None,
            caller_permissions=rbac.permissions if rbac else None,
            caller_scope=_scope(request),
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(_serialize_role_list(tenant_id, [role])[0], status=201)


class RoleDetailView(TenantBoundAPIView):
    """Retrieve, update permissions, or delete an unused custom role."""

    serializer_class = RoleDetailSerializer

    def get_permissions(self) -> list[Any]:
        return [
            require_tenant_permissions(
                read=("organization.roles.manage", "organization.users.invite"),
                write=("organization.roles.manage",),
            )()
        ]

    @extend_schema(responses={200: RoleDetailSerializer})
    def get(self, request: Request, role_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        role = Role.objects.filter(tenant_id=tenant_id, id=role_id).first()
        if role is None:
            raise ResourceNotFoundDomainError("Role was not found.")
        return Response(_serialize_role_list(tenant_id, [role])[0], status=200)

    @extend_schema(request=RoleUpdateSerializer, responses={200: RoleDetailSerializer})
    def patch(self, request: Request, role_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        role = Role.objects.filter(tenant_id=tenant_id, id=role_id).first()
        if role is None:
            raise ResourceNotFoundDomainError("Role was not found.")
        serializer = RoleUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        rbac = _rbac(request)
        updated = update_custom_or_system_role(
            tenant_id=tenant_id,
            role=role,
            name=data.get("name"),
            description=data.get("description"),
            default_scope=data.get("default_scope"),
            is_active=data.get("is_active"),
            permission_codes=data.get("permission_codes"),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            caller_roles=rbac.roles if rbac else None,
            caller_permissions=rbac.permissions if rbac else None,
            caller_scope=_scope(request),
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(_serialize_role_list(tenant_id, [updated])[0], status=200)

    @extend_schema(responses={204: OpenApiResponse(description="Custom role deleted.")})
    def delete(self, request: Request, role_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        role = Role.objects.filter(tenant_id=tenant_id, id=role_id).first()
        if role is None:
            raise ResourceNotFoundDomainError("Role was not found.")
        rbac = _rbac(request)
        delete_custom_role(
            tenant_id=tenant_id,
            role=role,
            actor_user_id=user_id,
            actor_membership_id=member_id,
            caller_roles=rbac.roles if rbac else None,
            caller_permissions=rbac.permissions if rbac else None,
            caller_scope=_scope(request),
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(status=204)


def _serialize_memberships(
    tenant_id: uuid.UUID, members: list[Membership]
) -> list[dict[str, Any]]:
    member_ids = [m.id for m in members]
    role_rows = MembershipRole.objects.filter(
        tenant_id=tenant_id, membership_id__in=member_ids
    )
    roles_by_id = {
        r.id: r
        for r in Role.objects.filter(
            tenant_id=tenant_id, id__in=[mr.role_id for mr in role_rows]
        )
    }
    member_roles: dict[uuid.UUID, list[dict[str, str]]] = defaultdict(list)
    for mr in role_rows:
        role = roles_by_id.get(mr.role_id)
        if role is not None:
            member_roles[mr.membership_id].append(
                {"id": str(role.id), "slug": role.slug, "name": role.name}
            )

    override_rows = MembershipPermission.objects.filter(
        tenant_id=tenant_id, membership_id__in=member_ids
    ).select_related("permission")
    member_overrides: dict[uuid.UUID, list[dict[str, str]]] = defaultdict(list)
    for ov in override_rows:
        member_overrides[ov.membership_id].append(
            {
                "id": str(ov.id),
                "permission_code": ov.permission.code,
                "effect": ov.effect,
                "reason": ov.reason,
            }
        )

    return [
        {
            "id": str(m.id),
            "user_id": str(cast(User, m.user).id),
            "email": cast(User, m.user).email,
            "full_name": cast(User, m.user).full_name,
            "mfa_enabled": bool(cast(User, m.user).mfa_enabled),
            "status": m.status,
            "scope_level": m.scope_level,
            "primary_campus_id": str(m.primary_campus_id)
            if m.primary_campus_id
            else None,
            "primary_department_id": (
                str(m.primary_department_id) if m.primary_department_id else None
            ),
            "scoped_campus_ids": list(m.scoped_campus_ids or []),
            "scoped_department_ids": list(m.scoped_department_ids or []),
            "permission_version": m.permission_version,
            "joined_at": m.joined_at.isoformat() if m.joined_at else None,
            "roles": member_roles[m.id],
            "overrides": member_overrides[m.id],
        }
        for m in members
    ]


class MembershipListView(TenantBoundAPIView):
    """List scoped institutional staff memberships."""

    serializer_class = MembershipSummarySerializer

    def get_permissions(self) -> list[Any]:
        return [
            require_tenant_permissions(
                read=("organization.users.invite", "organization.roles.manage")
            )()
        ]

    @extend_schema(responses={200: MembershipSummarySerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = (
            Membership.objects.filter(tenant_id=tenant_id)
            .select_related("user")
            .order_by("user__full_name", "created_at")
        )
        scope: ScopeResolver | None = getattr(request, "labops_scope", None)
        if scope is not None:
            qs = scope.filter_queryset(
                qs,
                campus_field="primary_campus_id",
                department_field="primary_department_id",
                owner_fields=("id",),
            )
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(
                _serialize_memberships(tenant_id, list(page))
            )
        return Response(
            {"results": _serialize_memberships(tenant_id, list(qs))}, status=200
        )


class MembershipDetailView(TenantBoundAPIView):
    """Inspect or update membership roles, scope, and status."""

    serializer_class = MembershipSummarySerializer

    def get_permissions(self) -> list[Any]:
        return [
            require_tenant_permissions(
                read=("organization.users.invite", "organization.roles.manage"),
                write=("organization.users.invite", "organization.roles.manage"),
            )()
        ]

    @extend_schema(responses={200: MembershipSummarySerializer})
    def get(self, request: Request, membership_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        member = (
            Membership.objects.filter(tenant_id=tenant_id, id=membership_id)
            .select_related("user")
            .first()
        )
        if member is None:
            raise ResourceNotFoundDomainError("Membership was not found.")
        _assert_member_within_caller_scope(
            tenant_id=tenant_id,
            scope=_scope(request),
            member=member,
            owner_attrs=("id",),
        )
        return Response(_serialize_memberships(tenant_id, [member])[0], status=200)

    @extend_schema(
        request=MembershipUpdateSerializer, responses={200: MembershipSummarySerializer}
    )
    def patch(self, request: Request, membership_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        member = (
            Membership.objects.filter(tenant_id=tenant_id, id=membership_id)
            .select_related("user")
            .first()
        )
        if member is None:
            raise ResourceNotFoundDomainError("Membership was not found.")
        scope = _scope(request)
        _assert_member_within_caller_scope(
            tenant_id=tenant_id,
            scope=scope,
            member=member,
            owner_attrs=("id",),
        )
        serializer = MembershipUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        scoped_campuses = (
            [str(cid) for cid in data["scoped_campus_ids"]]
            if "scoped_campus_ids" in data
            else None
        )
        scoped_departments = (
            [str(did) for did in data["scoped_department_ids"]]
            if "scoped_department_ids" in data
            else None
        )
        rbac = _rbac(request)
        updated = update_membership_access(
            tenant_id=tenant_id,
            membership=member,
            status_value=data.get("status"),
            scope_level=data.get("scope_level"),
            scoped_campus_ids=scoped_campuses,
            scoped_department_ids=scoped_departments,
            role_ids=data.get("role_ids"),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            caller_roles=rbac.roles if rbac else None,
            caller_permissions=rbac.permissions if rbac else None,
            caller_scope=scope,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(_serialize_memberships(tenant_id, [updated])[0], status=200)


class MembershipOverridesView(TenantBoundAPIView):
    """Replace per-membership GRANT/DENY overrides atomically."""

    serializer_class = MembershipOverridesUpdateSerializer

    def get_permissions(self) -> list[Any]:
        return [require_tenant_permissions(write=("organization.roles.manage",))()]

    @extend_schema(
        request=MembershipOverridesUpdateSerializer,
        responses={200: MembershipSummarySerializer},
    )
    def put(self, request: Request, membership_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        member = (
            Membership.objects.filter(tenant_id=tenant_id, id=membership_id)
            .select_related("user")
            .first()
        )
        if member is None:
            raise ResourceNotFoundDomainError("Membership was not found.")
        scope = _scope(request)
        _assert_member_within_caller_scope(
            tenant_id=tenant_id,
            scope=scope,
            member=member,
            owner_attrs=("id",),
        )
        serializer = MembershipOverridesUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        rbac = _rbac(request)
        replace_membership_overrides(
            tenant_id=tenant_id,
            membership=member,
            overrides=serializer.validated_data["overrides"],
            actor_user_id=user_id,
            actor_membership_id=member_id,
            caller_roles=rbac.roles if rbac else None,
            caller_permissions=rbac.permissions if rbac else None,
            caller_scope=scope,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        member.refresh_from_db()
        return Response(_serialize_memberships(tenant_id, [member])[0], status=200)


class MembershipResetMFAView(TenantBoundAPIView):
    """Tenant owner/admin MFA reset for a locked-out non-platform member."""

    serializer_class = MembershipSummarySerializer

    def get_permissions(self) -> list[Any]:
        return [require_tenant_permissions(write=("organization.users.invite",))()]

    @extend_schema(responses={200: OpenApiResponse(description="Member MFA reset.")})
    def post(self, request: Request, membership_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        target = (
            Membership.objects.filter(tenant_id=tenant_id, id=membership_id)
            .select_related("user")
            .first()
        )
        if target is None:
            raise ResourceNotFoundDomainError("Membership was not found.")
        scope = _scope(request)
        _assert_member_within_caller_scope(
            tenant_id=tenant_id,
            scope=scope,
            member=target,
            owner_attrs=(),
        )
        if member_id is not None and target.id == member_id:
            raise PermissionDeniedDomainError(
                "Administrators cannot reset their own MFA via member administration."
            )
        if target.user.is_platform_admin:
            raise PermissionDeniedDomainError(
                "Tenant administrators cannot reset MFA for a Platform Super Admin."
            )
        target_roles = set(
            Role.objects.filter(
                tenant_id=tenant_id,
                id__in=MembershipRole.objects.filter(
                    tenant_id=tenant_id, membership_id=target.id
                ).values_list("role_id", flat=True),
            ).values_list("slug", flat=True)
        )
        caller_rbac = getattr(request, "labops_rbac", None)
        caller_roles = set(caller_rbac.roles) if caller_rbac else set()
        _assert_scope_within_caller(
            target_scope=target.scope_level,
            caller_scope=scope,
            caller_roles=caller_roles,
        )
        if (
            target_roles & _PROTECTED_ADMIN_ROLE_SLUGS
            and "institution_owner" not in caller_roles
        ):
            raise PermissionDeniedDomainError(
                "Only an Institution Owner can reset an Institution/University "
                "Administrator's MFA."
            )
        if "campus_admin" in target_roles and not (
            caller_roles & _PROTECTED_ADMIN_ROLE_SLUGS
        ):
            raise PermissionDeniedDomainError(
                "Only an Institution Owner or Institution/University Administrator "
                "may reset a Campus Administrator's MFA."
            )

        target_user = target.user
        other_tenants = [
            w
            for w in lookup_user_memberships(target_user.id)
            if w["tenant_id"] != tenant_id
            and w["tenant_status"] != TenantStatus.TERMINATED
        ]
        if other_tenants:
            raise PermissionDeniedDomainError(
                "Cannot reset MFA from this workspace because the user belongs to "
                "multiple institutions; escalate to Platform Administration."
            )

        with transaction.atomic():
            locked_user = (
                User.objects.select_for_update().filter(id=target_user.id).first()
            )
            if locked_user is None:
                raise ResourceNotFoundDomainError("Target user account was not found.")
            locked_user.mfa_enabled = False
            locked_user.mfa_secret_encrypted = None
            locked_user.mfa_recovery_hashes = []
            locked_user.save(
                update_fields=[
                    "mfa_enabled",
                    "mfa_secret_encrypted",
                    "mfa_recovery_hashes",
                    "updated_at",
                ]
            )
            revoked_sessions = UserSession.objects.filter(
                user_id=locked_user.id,
                revoked_at__isnull=True,
            ).update(
                revoked_at=timezone.now(),
                revoked_reason="TENANT_ADMIN_MFA_RESET",
            )
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="organization.member_mfa_reset",
            resource_type="membership",
            resource_id=target.id,
            actor_user_id=user_id,
            actor_membership_id=member_id,
            changes={
                "target_user_id": str(target_user.id),
                "revoked": revoked_sessions,
            },
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(
            {
                "reset": True,
                "membership_id": str(target.id),
                "revoked_sessions": revoked_sessions,
            },
            status=200,
        )


class InstitutionRelationshipListCreateView(TenantBoundAPIView):
    """List or register metadata-only inter-institution relationships."""

    serializer_class = InstitutionRelationshipSerializer

    def get_permissions(self) -> list[Any]:
        return [
            require_tenant_permissions(
                read=("organization.profile.manage",),
                write=("organization.profile.manage",),
            )()
        ]

    @extend_schema(
        parameters=[
            OpenApiParameter(name="status", type=str, required=False),
            OpenApiParameter(name="relationship_type", type=str, required=False),
            OpenApiParameter(name="search", type=str, required=False),
        ],
        responses={200: InstitutionRelationshipSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        scope = _scope(request)
        if scope is not None and scope.scope_level != ScopeLevel.TENANT:
            raise PermissionDeniedDomainError(
                "Viewing institution relationships requires "
                "institution-wide (TENANT) scope."
            )
        qs = InstitutionRelationship.objects.filter(tenant_id=tenant_id).order_by(
            "-created_at"
        )
        status_filter = str(request.query_params.get("status") or "").strip().upper()
        if status_filter:
            if status_filter not in InstitutionRelationshipStatus.values:
                raise ValidationDomainError(
                    f"Unsupported institution relationship status '{status_filter}'."
                )
            qs = qs.filter(status=status_filter)
        type_filter = (
            str(request.query_params.get("relationship_type") or "").strip().upper()
        )
        if type_filter:
            if type_filter not in InstitutionRelationshipType.values:
                raise ValidationDomainError(
                    f"Unsupported institution relationship type '{type_filter}'."
                )
            qs = qs.filter(relationship_type=type_filter)
        search = str(request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(related_institution_name__icontains=search)
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(
                InstitutionRelationshipSerializer(page, many=True).data
            )
        return Response(
            {"results": InstitutionRelationshipSerializer(qs, many=True).data},
            status=200,
        )

    @extend_schema(
        request=InstitutionRelationshipCreateSerializer,
        responses={201: InstitutionRelationshipSerializer},
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        scope = _scope(request)
        if scope is not None and scope.scope_level != ScopeLevel.TENANT:
            raise PermissionDeniedDomainError(
                "Creating institution relationships requires "
                "institution-wide (TENANT) scope."
            )
        serializer = InstitutionRelationshipCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        rel = create_relationship(
            tenant_id=tenant_id,
            related_institution_name=data["related_institution_name"],
            relationship_type=data["relationship_type"],
            related_tenant_id=data.get("related_tenant_id"),
            effective_from=data.get("effective_from"),
            effective_to=data.get("effective_to"),
            notes=str(data.get("notes") or ""),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(InstitutionRelationshipSerializer(rel).data, status=201)


class InstitutionRelationshipDetailView(TenantBoundAPIView):
    """Retrieve or update metadata and status of an institutional relationship."""

    serializer_class = InstitutionRelationshipSerializer

    def get_permissions(self) -> list[Any]:
        return [
            require_tenant_permissions(
                read=("organization.profile.manage",),
                write=("organization.profile.manage",),
            )()
        ]

    @extend_schema(
        responses={
            200: InstitutionRelationshipSerializer,
            403: OpenApiResponse(description="Requires TENANT scope"),
            404: OpenApiResponse(description="Relationship not found"),
        }
    )
    def get(self, request: Request, relationship_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        scope = _scope(request)
        if scope is not None and scope.scope_level != ScopeLevel.TENANT:
            raise PermissionDeniedDomainError(
                "Viewing institution relationships requires "
                "institution-wide (TENANT) scope."
            )
        rel = get_relationship(tenant_id=tenant_id, relationship_id=relationship_id)
        return Response(InstitutionRelationshipSerializer(rel).data, status=200)

    @extend_schema(
        request=InstitutionRelationshipUpdateSerializer,
        responses={
            200: InstitutionRelationshipSerializer,
            400: OpenApiResponse(description="Validation error"),
            403: OpenApiResponse(description="Requires TENANT scope"),
            404: OpenApiResponse(description="Relationship not found"),
            409: OpenApiResponse(description="Ended relationship is immutable"),
        },
    )
    def patch(self, request: Request, relationship_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        scope = _scope(request)
        if scope is not None and scope.scope_level != ScopeLevel.TENANT:
            raise PermissionDeniedDomainError(
                "Updating institution relationships requires "
                "institution-wide (TENANT) scope."
            )
        serializer = InstitutionRelationshipUpdateSerializer(
            data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        updated = update_relationship(
            tenant_id=tenant_id,
            relationship_id=relationship_id,
            related_institution_name=data.get("related_institution_name"),
            relationship_type=data.get("relationship_type"),
            related_tenant_id=data.get("related_tenant_id", _UNSET),
            effective_from=data.get("effective_from", _UNSET),
            effective_to=data.get("effective_to", _UNSET),
            status_value=data.get("status"),
            notes=data.get("notes"),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(InstitutionRelationshipSerializer(updated).data, status=200)


class TenantAuditLogListView(TenantBoundAPIView):
    """Inspect append-only institutional audit logs cleanly."""

    serializer_class = TenantAuditLogSerializer

    def get_permissions(self) -> list[Any]:
        return [require_tenant_permissions(read=("organization.audit.view",))()]

    @extend_schema(
        parameters=[
            OpenApiParameter(name="action", type=str, required=False),
            OpenApiParameter(name="resource_type", type=str, required=False),
        ],
        responses={
            200: TenantAuditLogSerializer(many=True),
            401: OpenApiResponse(description="Authentication required"),
            403: OpenApiResponse(
                description="Requires TENANT scope & organization.audit.view"
            ),
        },
    )
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        scope = _scope(request)
        if scope is not None and scope.scope_level != ScopeLevel.TENANT:
            raise PermissionDeniedDomainError(
                "Inspecting institutional audit logs requires "
                "institution-wide (TENANT) scope."
            )
        qs = AuditLog.objects.for_tenant(tenant_id).order_by("-created_at")
        action = request.query_params.get("action")
        resource_type = request.query_params.get("resource_type")
        if action:
            qs = qs.filter(action__icontains=action)
        if resource_type:
            qs = qs.filter(resource_type=resource_type)
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(
                TenantAuditLogSerializer(page, many=True).data
            )
        return Response(
            {"results": TenantAuditLogSerializer(qs, many=True).data}, status=200
        )
