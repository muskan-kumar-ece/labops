"""Offline unit, serializer, RBAC, hardening, dashboard & contract tests for M5.7."""

from __future__ import annotations

import ast
import logging
import uuid
from contextlib import ExitStack
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.conf import settings
from django.db.models import QuerySet
from django.urls import resolve
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    QuotaExceededError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.logging import (
    REDACTED,
    SensitiveDataRedactionFilter,
    StructuredJSONFormatter,
    redact_text,
    redact_value,
    sanitize_audit_payload,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.quotas import SubscriptionAccessState
from apps.core.tenancy import tenant_context
from apps.notifications.services import _format_event_copy
from apps.organizations.models import MembershipStatus, OrgUnitStatus, ScopeLevel
from apps.outbox.models import OutboxEvent
from apps.permissions.catalog import (
    DEFAULT_ROLE_DEFINITIONS,
    PROPOSED_PERMISSIONS_GOV_015,
)
from apps.permissions.evaluator import EvaluatedRBAC, ScopeResolver
from apps.researchops.enums import (
    PatentStatus,
    ProjectMemberRole,
    ResearchProjectStatus,
    ResearchProjectType,
    StudentProfileStatus,
)
from apps.researchops.exceptions import (
    InvalidStateTransitionError,
)
from apps.researchops.models import (
    FacultyProfile,
    ProjectStatusHistory,
    ResearchProject,
    StudentProfile,
)
from apps.researchops.selectors import (
    get_research_project_stakeholder_membership_ids,
    get_research_project_summary,
    is_authorized_project_accessor,
    is_authorized_project_guide_or_member,
    list_linkable_research_projects,
    require_linkable_research_project,
)
from apps.researchops.serializers import (
    FacultyProfileCreateSerializer,
    FacultyProfileUpdateSerializer,
    ResearchOpsDashboardResponseSerializer,
    ResearchProjectCreateSerializer,
    ResearchProjectUpdateSerializer,
    StudentProfileCreateSerializer,
    StudentProfileDetailSerializer,
    StudentProfileSerializer,
    StudentProfileUpdateSerializer,
)
from apps.researchops.services import (
    RESEARCHOPS_DASHBOARD_REQUIRED_PERMISSIONS,
    FacultyProfileEnriched,
    ResearchOpsMemberCandidate,
    StudentParticipationBrief,
    StudentProfileDetail,
    create_faculty_profile,
    create_research_project,
    create_student_profile,
    filter_projects_by_scope,
    get_faculty_profile,
    get_researchops_dashboard_summary,
    get_student_profile,
    get_student_profile_detail,
    list_faculty_profiles_queryset,
    list_student_profiles_queryset,
    patch_research_project_with_transition,
    preflight_research_project_create,
    update_faculty_profile,
    update_research_project,
    update_student_profile,
)
from apps.researchops.views import (
    FacultyProfileDetailView,
    FacultyProfileListCreateView,
    ResearchOpsDashboardView,
    ResearchOpsMemberCandidateListView,
    ResearchProjectDetailView,
    ResearchProjectListCreateView,
    StudentProfileDetailView,
    StudentProfileListCreateView,
)
from apps.subscriptions.models import SubscriptionStatus

pytestmark = pytest.mark.unit


def _make_scope(
    *,
    scope_level: str,
    tenant_id: uuid.UUID | None = None,
    membership_id: uuid.UUID | None = None,
    campus_ids: list[str] | None = None,
    department_ids: list[str] | None = None,
) -> ScopeResolver:
    mid = membership_id or generate_uuid7()
    tid = tenant_id or generate_uuid7()
    cids = campus_ids if campus_ids is not None else [str(generate_uuid7())]
    dids = department_ids if department_ids is not None else [str(generate_uuid7())]
    membership = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        scope_level=scope_level,
        scoped_campus_ids=cids,
        scoped_department_ids=dids,
        primary_campus_id=cids[0] if cids else None,
        primary_department_id=dids[0] if dids else None,
    )
    return ScopeResolver(membership)  # type: ignore[arg-type]


def _bind_request(
    req: Any,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    scope: ScopeResolver,
) -> Any:
    bind_verified_request_context(
        req,
        tenant_id=tenant_id,
        user=SimpleNamespace(
            id=user_id,
            is_authenticated=True,
            is_platform_admin=False,
            mfa_enabled=False,
            status=UserStatus.ACTIVE,
        ),
        session=SimpleNamespace(id=generate_uuid7(), mfa_verified_at=timezone.now()),
        membership=scope.membership,
        mfa_verified=True,
    )
    return req


def _offline_dispatch(
    *,
    tenant_id: uuid.UUID,
    perms: frozenset[str],
    sub_state: SubscriptionAccessState,
) -> ExitStack:
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    stack = ExitStack()
    stack.enter_context(patch("apps.core.tenancy.connection", mock_conn))
    stack.enter_context(patch("apps.core.tenancy.transaction.atomic"))
    stack.enter_context(tenant_context(tenant_id))
    stack.enter_context(
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=EvaluatedRBAC(
                roles=("faculty_member",), permissions=perms, requires_mfa=False
            ),
        )
    )
    stack.enter_context(
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=sub_state,
        )
    )
    stack.enter_context(
        patch(
            "apps.permissions.org_views.resolve_subscription_state",
            return_value=sub_state,
        )
    )
    stack.enter_context(
        patch(
            "apps.researchops.services.access.resolve_subscription_state",
            return_value=sub_state,
        )
    )
    return stack


# ---------------------------------------------------------------------------
# 1. OpenAPI, Generated TS, Module Boundary & Governance Guardrails
# ---------------------------------------------------------------------------


def test_m57_openapi_enums_routes_ts_sync_and_module_boundaries() -> None:
    """Verify M5.7 OpenAPI schema, TS sync, GOV-015 & zero cross-module imports."""
    assert settings.LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS is False
    enum_overrides = settings.SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]
    for enum_name in (
        "StudentProfileStatusEnum",
        "ResearchProjectTypeEnum",
        "ResearchProjectStatusEnum",
    ):
        assert enum_name in enum_overrides

    schema_path = Path(__file__).resolve().parents[1] / "schema" / "openapi-v1.yaml"
    raw_yaml = schema_path.read_text(encoding="utf-8")
    for prop in PROPOSED_PERMISSIONS_GOV_015:
        assert prop.code not in raw_yaml

    spec = yaml.safe_load(raw_yaml)
    schemas = spec["components"]["schemas"]
    for enum_name in (
        "StudentProfileStatusEnum",
        "ResearchProjectTypeEnum",
        "ResearchProjectStatusEnum",
    ):
        assert enum_name in schemas

    paths = spec["paths"]
    expected_methods: dict[str, set[str]] = {
        "/api/v1/researchops/dashboard/": {"get"},
        "/api/v1/researchops/faculty-profiles/": {"get", "post"},
        "/api/v1/researchops/faculty-profiles/{profile_id}/": {"get", "patch"},
        "/api/v1/researchops/student-profiles/": {"get", "post"},
        "/api/v1/researchops/student-profiles/{student_profile_id}/": {"get", "patch"},
        "/api/v1/researchops/members/": {"get"},
        "/api/v1/researchops/projects/": {"get", "post"},
        "/api/v1/researchops/projects/{project_id}/": {"get", "patch"},
    }
    for route, methods in expected_methods.items():
        assert route in paths, f"Missing M5.7 route in OpenAPI: {route}"
        assert set(paths[route].keys()) == methods

    # Student schemas exist in OpenAPI and never expose PII (PO-M57-03 + Gate #1)
    for student_schema_name in (
        "StudentProfile",
        "StudentProfileDetail",
        "StudentProfileCreateRequest",
        "PatchedStudentProfileUpdateRequest",
    ):
        assert student_schema_name in schemas, (
            f"Missing OpenAPI schema: {student_schema_name}"
        )
        props = schemas[student_schema_name].get("properties", {})
        assert "email" not in props
        assert "phone" not in props

    # TypeScript generated client has matching paths
    ts_path = (
        Path(__file__).resolve().parents[2]
        / "frontend"
        / "lib"
        / "api"
        / "generated"
        / "v1.ts"
    )
    ts_text = ts_path.read_text(encoding="utf-8")
    for route in expected_methods:
        assert f'"{route}"' in ts_text, f"Missing route in v1.ts: {route}"

    # Verify PO-M57-02 / PO-M57-05: zero imports of labops or industryops in researchops
    ro_root = Path(__file__).resolve().parents[1] / "apps" / "researchops"
    for py_file in ro_root.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("apps.industryops"), py_file
                assert not node.module.startswith("apps.labops"), py_file
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("apps.industryops"), py_file
                    assert not alias.name.startswith("apps.labops"), py_file

    # URL resolver matches exact CBV classes
    fid = generate_uuid7()
    sid = generate_uuid7()
    pid = generate_uuid7()
    assert (
        getattr(resolve("/api/v1/researchops/dashboard/").func, "view_class", None)
        is ResearchOpsDashboardView
    )
    assert (
        getattr(
            resolve("/api/v1/researchops/faculty-profiles/").func, "view_class", None
        )
        is FacultyProfileListCreateView
    )
    assert (
        getattr(
            resolve(f"/api/v1/researchops/faculty-profiles/{fid}/").func,
            "view_class",
            None,
        )
        is FacultyProfileDetailView
    )
    assert (
        getattr(
            resolve("/api/v1/researchops/student-profiles/").func, "view_class", None
        )
        is StudentProfileListCreateView
    )
    assert (
        getattr(
            resolve(f"/api/v1/researchops/student-profiles/{sid}/").func,
            "view_class",
            None,
        )
        is StudentProfileDetailView
    )
    assert (
        getattr(resolve("/api/v1/researchops/members/").func, "view_class", None)
        is ResearchOpsMemberCandidateListView
    )
    assert (
        getattr(resolve("/api/v1/researchops/projects/").func, "view_class", None)
        is ResearchProjectListCreateView
    )
    assert (
        getattr(
            resolve(f"/api/v1/researchops/projects/{pid}/").func, "view_class", None
        )
        is ResearchProjectDetailView
    )


# ---------------------------------------------------------------------------
# 2. Gate #1: Student Serializer Contact Rejection & Defense-in-Depth PII Scrub
# ---------------------------------------------------------------------------


def test_student_serializers_reject_email_phone_and_scrub_outputs_logs() -> None:
    """Verify Gate #1 contact ban, output redaction, audit diffs & log scrubbing."""
    dept_id = generate_uuid7()

    # Create serializer rejects email and phone (even blank or null) -> 400
    for contact_payload in (
        {"email": "student@univ.edu"},
        {"phone": "+91-9876543210"},
        {"email": ""},
        {"phone": None},
        {"email": "s@u.edu", "phone": "9999999999"},
    ):
        ser = StudentProfileCreateSerializer(
            data={
                "department_id": str(dept_id),
                "roll_number": "24CS101",
                "full_name": "Student Name",
                **contact_payload,
            }
        )
        assert not ser.is_valid()
        for k in contact_payload:
            assert k in ser.errors
            assert "GOV-024" in str(ser.errors[k])

    # Update serializer rejects email/phone, empty body {}, and unknown keys
    upd_email = StudentProfileUpdateSerializer(data={"email": "leak@u.edu"})
    assert not upd_email.is_valid()
    assert "GOV-024" in str(upd_email.errors["email"])

    upd_phone = StudentProfileUpdateSerializer(data={"phone": "+919876543210"})
    assert not upd_phone.is_valid()
    assert "GOV-024" in str(upd_phone.errors["phone"])

    assert not StudentProfileUpdateSerializer(data={}).is_valid()

    upd_membership_override = StudentProfileCreateSerializer(
        data={
            "department_id": str(dept_id),
            "roll_number": "24CS102",
            "full_name": "No Login",
            "membership_id": str(generate_uuid7()),
        }
    )
    assert not upd_membership_override.is_valid()

    # Graduation year bounds & strict boolean check
    bad_grad = StudentProfileCreateSerializer(
        data={
            "department_id": str(dept_id),
            "roll_number": "24CS103",
            "full_name": "Bounds Check",
            "graduation_year": 1949,
        }
    )
    assert not bad_grad.is_valid()
    bool_grad = StudentProfileCreateSerializer(
        data={
            "department_id": str(dept_id),
            "roll_number": "24CS104",
            "full_name": "Bool Check",
            "graduation_year": True,
        }
    )
    assert not bool_grad.is_valid()

    # Response serializer never emits email/phone even if model holds values
    now = timezone.now()
    stu_obj = StudentProfile(
        id=generate_uuid7(),
        tenant_id=generate_uuid7(),
        campus_id=generate_uuid7(),
        department_id=dept_id,
        membership_id=None,
        roll_number="24CS099",
        full_name="Redacted Student",
        email="secret-legacy@univ.edu",
        phone="+91-9988776655",
        program="B.Tech CSE",
        current_semester=6,
        graduation_year=2027,
        status=StudentProfileStatus.ACTIVE,
        created_at=now,
        updated_at=now,
    )
    serialized = StudentProfileSerializer(stu_obj).data
    assert "email" not in serialized
    assert "phone" not in serialized
    assert serialized["membership_id"] is None

    detail_serialized = StudentProfileDetailSerializer(
        StudentProfileDetail(
            student=stu_obj,
            project_participations=(
                StudentParticipationBrief(
                    project_id=generate_uuid7(),
                    project_code="PRJ-1",
                    title="VLSI",
                    project_type=ResearchProjectType.STUDENT_PROJECT,
                    project_status=ResearchProjectStatus.IN_PROGRESS,
                    member_role=ProjectMemberRole.STUDENT_LEAD,
                    joined_at=date(2026, 2, 1),
                    is_active=True,
                    primary_guide_name="Dr. Guide",
                ),
            ),
        )
    ).data
    assert "email" not in detail_serialized
    assert "phone" not in detail_serialized
    assert len(detail_serialized["project_participations"]) == 1

    # Service-level create/update MUST reject email & phone (non-empty, "", None)
    # per GOV-024 without touching DB, mutating legacy rows, or emitting PII diffs
    tid = stu_obj.tenant_id
    c1_id = stu_obj.campus_id
    d1_id = stu_obj.department_id
    mid = generate_uuid7()
    uid = generate_uuid7()
    scope_ten = _make_scope(
        scope_level=ScopeLevel.TENANT,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c1_id)],
        department_ids=[str(d1_id)],
    )
    actor = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status="ACTIVE",
        user=SimpleNamespace(id=uid, status=UserStatus.ACTIVE),
    )
    dept1 = SimpleNamespace(id=d1_id, tenant_id=tid, campus_id=c1_id, status="ACTIVE")
    mock_conn = MagicMock(in_atomic_block=False, needs_rollback=False)
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    stu_obj.clean_fields = MagicMock()  # type: ignore[method-assign]
    stu_obj.clean = MagicMock()  # type: ignore[method-assign]
    stu_obj.save = MagicMock()  # type: ignore[method-assign]
    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
        patch("apps.researchops.services.profiles.require_writable_subscription"),
        patch(
            "apps.researchops.services.profiles.require_active_membership",
            return_value=actor,
        ),
        patch(
            "apps.researchops.services.profiles.require_active_department",
            return_value=dept1,
        ),
        patch("apps.researchops.services.profiles.transaction.atomic"),
        patch("apps.researchops.services.profiles.StudentProfile") as mock_sp,
        patch("apps.researchops.services.profiles.AuditService") as mock_aud,
    ):
        for pii_kw in (
            {"email": "new-secret@univ.edu"},
            {"email": ""},
            {"email": None},
            {"phone": "+91-9876543210"},
            {"phone": ""},
            {"phone": None},
            {"email": "both@univ.edu", "phone": "+919988776655"},
        ):
            with pytest.raises(ValidationDomainError, match="GOV-024") as exc_c:
                create_student_profile(
                    tenant_id=tid,
                    department_id=d1_id,
                    roll_number="24CS099",
                    full_name="Rejected Student",
                    scope=scope_ten,
                    caller_permissions={"researchops.students.manage"},
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    **pii_kw,
                )
            assert "new-secret@univ.edu" not in str(exc_c.value)
            assert "9876543210" not in str(exc_c.value)
            with pytest.raises(ValidationDomainError, match="GOV-024") as exc_u:
                update_student_profile(
                    tenant_id=tid,
                    student_profile_id=stu_obj.id,
                    full_name="Should Not Persist",
                    scope=scope_ten,
                    caller_permissions={"researchops.students.manage"},
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    **pii_kw,
                )
            assert "new-secret@univ.edu" not in str(exc_u.value)
            assert "9876543210" not in str(exc_u.value)
        mock_sp.return_value.save.assert_not_called()
        stu_obj.save.assert_not_called()
        mock_aud.log_tenant_event.assert_not_called()
        assert stu_obj.email == "secret-legacy@univ.edu"
        assert stu_obj.phone == "+91-9988776655"
        assert stu_obj.full_name == "Redacted Student"

    # Log filter & formatter scrub phones/emails (incl. space-separated & nested keys)
    assert REDACTED in redact_text(
        "phone=+91-9876543210 email=stu@univ.edu", mask_emails=True
    )
    space_phone_scrubbed = redact_text(
        "phone=+91 98765 43210 student_phone=+91 9876543210", mask_emails=True
    )
    assert "98765" not in space_phone_scrubbed
    assert "43210" not in space_phone_scrubbed
    assert "9876543210" not in space_phone_scrubbed
    assert "9876543210" not in redact_text("Call +91-9876543210", mask_emails=True)
    assert "2026-12-12" in redact_text("Date 2026-12-12 count=42", mask_emails=True)
    assert (
        redact_value({"student_phone": "9988776655"}, mask_emails=True)["student_phone"]
        == REDACTED
    )
    assert (
        redact_value({"guardian_phone": "9876543210"}, mask_emails=True)[
            "guardian_phone"
        ]
        == REDACTED
    )
    assert (
        sanitize_audit_payload({"owner_email": "dean@iit.edu.in"})["owner_email"]
        == "dean@iit.edu.in"
    )
    filt = SensitiveDataRedactionFilter()
    fmt = StructuredJSONFormatter()
    rec = logging.LogRecord(
        "labops.researchops",
        logging.WARNING,
        __file__,
        10,
        "Student update phone=%s email=%s",
        ("+91-9876543210", "stu@univ.edu"),
        None,
    )
    rec.extra_data = {"phone": "+91-9876543210"}
    filt.filter(rec)
    rendered = fmt.format(rec)
    assert "9876543210" not in rendered
    assert "stu@univ.edu" not in rendered


# ---------------------------------------------------------------------------
# 3. Gate #4: Owned Scope Location, Faculty Self-Only, Peer PI & COMPLETED Locks
# ---------------------------------------------------------------------------


def test_gate4_profile_owned_only_and_faculty_self_only_hardening() -> None:
    """Verify Gate #4 OWNED_ONLY location checks & faculty self-only guard."""
    tid = generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()
    d1, d2 = generate_uuid7(), generate_uuid7()
    uid = generate_uuid7()
    m1, m2 = generate_uuid7(), generate_uuid7()

    assert FacultyProfileCreateSerializer(
        data={"membership_id": str(m1), "department_id": str(d1)}
    ).is_valid()
    assert not FacultyProfileUpdateSerializer(data={}).is_valid()
    assert not FacultyProfileUpdateSerializer(
        data={"membership_id": str(m2)}
    ).is_valid()

    scope_own_d1 = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        tenant_id=tid,
        membership_id=m1,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    scope_dept_d1 = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=m1,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    m1_stub = SimpleNamespace(
        id=m1, tenant_id=tid, status="ACTIVE", user=SimpleNamespace(status="ACTIVE")
    )
    m2_stub = SimpleNamespace(
        id=m2, tenant_id=tid, status="ACTIVE", user=SimpleNamespace(status="ACTIVE")
    )
    dept2 = SimpleNamespace(
        id=d2, tenant_id=tid, campus_id=c2, status=OrgUnitStatus.ACTIVE
    )

    mock_conn = MagicMock(in_atomic_block=False, needs_rollback=False)
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
        patch("apps.researchops.services.profiles.require_writable_subscription"),
    ):
        # OWNED_ONLY blocked creating own faculty profile in foreign d2 (Gate #4)
        with (
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                side_effect=[m1_stub, m1_stub],
            ),
            patch(
                "apps.researchops.services.profiles.require_active_department",
                return_value=dept2,
            ),
            pytest.raises(PermissionDeniedDomainError, match="campus or department"),
        ):
            create_faculty_profile(
                tenant_id=tid,
                membership_id=m1,
                department_id=d2,
                scope=scope_own_d1,
                caller_permissions={"researchops.profiles.manage"},
                actor_user_id=uid,
                actor_membership_id=m1,
            )

        # Department faculty_member (no .approve) blocked creating colleague profile
        with (
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                side_effect=[m1_stub, m2_stub],
            ),
            pytest.raises(
                PermissionDeniedDomainError, match="researchops.projects.approve"
            ),
        ):
            create_faculty_profile(
                tenant_id=tid,
                membership_id=m2,
                department_id=d1,
                scope=scope_dept_d1,
                caller_permissions={"researchops.profiles.manage"},
                actor_user_id=uid,
                actor_membership_id=m1,
            )

        # OWNED_ONLY faculty moving own profile from d1 -> d2 blocked
        fp_own = FacultyProfile(
            id=generate_uuid7(),
            tenant_id=tid,
            membership_id=m1,
            campus_id=c1,
            department_id=d1,
            updated_at=timezone.now(),
        )
        with (
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                return_value=m1_stub,
            ),
            patch(
                "apps.researchops.services.profiles.require_active_department",
                return_value=dept2,
            ),
            patch("apps.researchops.services.profiles.transaction.atomic"),
            patch("apps.researchops.services.profiles.FacultyProfile") as mock_fp,
            pytest.raises(PermissionDeniedDomainError, match="campus or department"),
        ):
            mock_fp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = fp_own  # noqa: E501
            update_faculty_profile(
                tenant_id=tid,
                profile_id=fp_own.id,
                department_id=d2,
                scope=scope_own_d1,
                caller_permissions={"researchops.profiles.manage"},
                actor_user_id=uid,
                actor_membership_id=m1,
            )

        # OWNED_ONLY blocked creating student profile in foreign d2
        with (
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                return_value=m1_stub,
            ),
            patch(
                "apps.researchops.services.profiles.require_active_department",
                return_value=dept2,
            ),
            pytest.raises(PermissionDeniedDomainError, match="campus or department"),
        ):
            create_student_profile(
                tenant_id=tid,
                department_id=d2,
                roll_number="24EC99",
                full_name="Out Scope",
                scope=scope_own_d1,
                caller_permissions={"researchops.students.manage"},
                actor_user_id=uid,
                actor_membership_id=m1,
            )

        # Student profile queryset validates graduation_year 1950..2100 bounds
        with pytest.raises(ValidationDomainError):
            list_student_profiles_queryset(
                tenant_id=tid,
                scope=scope_dept_d1,
                caller_permissions={"researchops.students.manage"},
                graduation_year=1940,
            )
        with patch("apps.researchops.services.profiles.StudentProfile") as mock_sp:
            mock_qs = MagicMock(spec=QuerySet)
            mock_sp.objects.for_tenant.return_value = mock_qs
            mock_qs.filter.return_value = mock_qs
            list_student_profiles_queryset(
                tenant_id=tid,
                scope=scope_dept_d1,
                caller_permissions={"researchops.students.manage"},
                graduation_year=2027,
            )
            mock_qs.filter.assert_any_call(graduation_year=2027)

        # OWNED_ONLY reads/writes enforce campus/dept placement on Faculty + Student
        fp_own_d2 = FacultyProfile(
            id=generate_uuid7(),
            tenant_id=tid,
            membership_id=m1,
            campus_id=c2,
            department_id=d2,
            updated_at=timezone.now(),
        )
        with (
            patch("apps.researchops.services.profiles.FacultyProfile") as mock_fp,
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                return_value=m1_stub,
            ),
            patch("apps.researchops.services.profiles.transaction.atomic"),
        ):
            mock_fp_qs = MagicMock(spec=QuerySet)
            mock_fp.objects.for_tenant.return_value = mock_fp_qs
            mock_fp_qs.filter.return_value = mock_fp_qs
            mock_fp_qs.order_by.return_value = mock_fp_qs
            list_faculty_profiles_queryset(
                tenant_id=tid,
                scope=scope_own_d1,
                caller_permissions={"researchops.projects.view"},
            )
            mock_fp_qs.filter.assert_any_call(
                campus_id__in=scope_own_d1.campus_ids,
                department_id__in=scope_own_d1.department_ids,
            )
            mock_fp_qs.filter.return_value.first.return_value = fp_own_d2
            with pytest.raises(
                PermissionDeniedDomainError, match="campus or department"
            ):
                get_faculty_profile(
                    tenant_id=tid,
                    profile_id=fp_own_d2.id,
                    scope=scope_own_d1,
                    caller_permissions={"researchops.projects.view"},
                )
            mock_fp_qs.select_for_update.return_value.filter.return_value.first.return_value = fp_own_d2  # noqa: E501
            with pytest.raises(
                PermissionDeniedDomainError, match="campus or department"
            ):
                update_faculty_profile(
                    tenant_id=tid,
                    profile_id=fp_own_d2.id,
                    bio="Attempt outside placement",
                    scope=scope_own_d1,
                    caller_permissions={"researchops.profiles.manage"},
                    actor_user_id=uid,
                    actor_membership_id=m1,
                )

        stu_d2 = StudentProfile(
            id=generate_uuid7(),
            tenant_id=tid,
            campus_id=c2,
            department_id=d2,
            roll_number="24EC-OOS",
            full_name="Out Placement Student",
            status=StudentProfileStatus.ACTIVE,
            updated_at=timezone.now(),
        )
        with (
            patch("apps.researchops.services.profiles.StudentProfile") as mock_sp,
            patch(
                "apps.researchops.services.profiles._owned_project_student_ids_subquery",
                return_value=MagicMock(),
            ),
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                return_value=m1_stub,
            ),
            patch("apps.researchops.services.profiles.transaction.atomic"),
        ):
            mock_sp_qs = MagicMock(spec=QuerySet)
            mock_sp.objects.for_tenant.return_value = mock_sp_qs
            mock_sp_qs.filter.return_value = mock_sp_qs
            mock_sp_qs.order_by.return_value = mock_sp_qs
            list_student_profiles_queryset(
                tenant_id=tid,
                scope=scope_own_d1,
                caller_permissions={"researchops.students.manage"},
            )
            mock_sp_qs.filter.assert_any_call(
                campus_id__in=scope_own_d1.campus_ids,
                department_id__in=scope_own_d1.department_ids,
            )
            mock_sp_qs.filter.return_value.first.return_value = stu_d2
            for reader in (get_student_profile, get_student_profile_detail):
                with pytest.raises(
                    PermissionDeniedDomainError, match="campus or department"
                ):
                    reader(
                        tenant_id=tid,
                        student_profile_id=stu_d2.id,
                        scope=scope_own_d1,
                        caller_permissions={"researchops.students.manage"},
                    )
            mock_sp_qs.select_for_update.return_value.filter.return_value.first.return_value = stu_d2  # noqa: E501
            with pytest.raises(
                PermissionDeniedDomainError, match="campus or department"
            ):
                update_student_profile(
                    tenant_id=tid,
                    student_profile_id=stu_d2.id,
                    program="OOS Blocked",
                    scope=scope_own_d1,
                    caller_permissions={"researchops.students.manage"},
                    actor_user_id=uid,
                    actor_membership_id=m1,
                )


def test_gate4_project_peer_pi_hijack_and_completed_locks_unit() -> None:
    """Verify peer PI hijack, single-PATCH direct start block & COMPLETED lock."""
    tid = generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    uid = generate_uuid7()
    creator_mid = generate_uuid7()
    pi_mid = generate_uuid7()
    peer_mid = generate_uuid7()

    scope_peer = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=peer_mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    scope_creator = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=creator_mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    scope_pi = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=pi_mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )

    draft_peer_proj = ResearchProject(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=c1,
        department_id=d1,
        project_code="FAC-OWNED",
        title="Faculty Owned Project",
        project_type=ResearchProjectType.FACULTY_RESEARCH,
        principal_investigator_id=pi_mid,
        created_by_membership_id=pi_mid,
        status=ResearchProjectStatus.DRAFT,
        updated_at=timezone.now(),
    )
    draft_stu_proj = ResearchProject(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=c1,
        department_id=d1,
        project_code="STU-HIJACK",
        title="Student Draft",
        project_type=ResearchProjectType.STUDENT_PROJECT,
        principal_investigator_id=None,
        created_by_membership_id=creator_mid,
        status=ResearchProjectStatus.DRAFT,
        updated_at=timezone.now(),
    )
    completed_proj = ResearchProject(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=c1,
        department_id=d1,
        project_code="DONE-01",
        title="Completed Project",
        project_type=ResearchProjectType.FACULTY_RESEARCH,
        principal_investigator_id=pi_mid,
        created_by_membership_id=pi_mid,
        status=ResearchProjectStatus.COMPLETED,
        outcome_summary="Initial outcomes",
        updated_at=timezone.now(),
    )
    completed_proj.clean_fields = MagicMock()  # type: ignore[method-assign]
    completed_proj.clean = MagicMock()  # type: ignore[method-assign]
    completed_proj.save = MagicMock()  # type: ignore[method-assign]

    mock_conn = MagicMock(in_atomic_block=False, needs_rollback=False)
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
        patch("apps.researchops.services.projects.require_writable_subscription"),
        patch("apps.researchops.services.projects.transaction.atomic"),
    ):
        # 1. Peer (no .approve, not creator/PI) cannot edit or reassign PI
        peer_actor = SimpleNamespace(
            id=peer_mid,
            tenant_id=tid,
            status="ACTIVE",
            user=SimpleNamespace(status="ACTIVE"),
        )
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=peer_actor,
            ),
            patch(
                "apps.researchops.services.projects.get_project_for_scope",
                return_value=draft_peer_proj,
            ),
            pytest.raises(PermissionDeniedDomainError, match="peer-owned"),
        ):
            update_research_project(
                tenant_id=tid,
                project_id=draft_peer_proj.id,
                principal_investigator_id=peer_mid,
                scope=scope_peer,
                caller_permissions={"researchops.projects.update"},
                actor_user_id=uid,
                actor_membership_id=peer_mid,
            )

        # 1b. Peer (no .approve, not creator/PI) cannot do status-only transitions
        for blocked_from, blocked_to in (
            (ResearchProjectStatus.DRAFT, ResearchProjectStatus.PROPOSED),
            (ResearchProjectStatus.IN_PROGRESS, ResearchProjectStatus.CANCELLED),
            (ResearchProjectStatus.IN_PROGRESS, ResearchProjectStatus.COMPLETED),
            (ResearchProjectStatus.ON_HOLD, ResearchProjectStatus.IN_PROGRESS),
        ):
            peer_target = ResearchProject(
                id=draft_peer_proj.id,
                tenant_id=tid,
                campus_id=c1,
                department_id=d1,
                project_code="FAC-PEER-TR",
                title="Peer Status Target",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=pi_mid,
                created_by_membership_id=pi_mid,
                status=blocked_from,
                updated_at=draft_peer_proj.updated_at,
            )
            with (
                patch(
                    "apps.researchops.services.projects.require_active_membership",
                    return_value=peer_actor,
                ),
                patch(
                    "apps.researchops.services.projects.get_project_for_scope",
                    return_value=peer_target,
                ),
                pytest.raises(PermissionDeniedDomainError, match="peer-owned"),
            ):
                patch_research_project_with_transition(
                    tenant_id=tid,
                    project_id=peer_target.id,
                    to_status=blocked_to,
                    scope=scope_peer,
                    caller_permissions={"researchops.projects.update"},
                    actor_user_id=uid,
                    actor_membership_id=peer_mid,
                )

        # 2. Creator (non-PI, no .approve) cannot single-PATCH self-PI + IN_PROGRESS
        creator_actor = SimpleNamespace(
            id=creator_mid,
            tenant_id=tid,
            status="ACTIVE",
            user=SimpleNamespace(status="ACTIVE"),
        )
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=creator_actor,
            ),
            patch(
                "apps.researchops.services.projects.get_project_for_scope",
                return_value=draft_stu_proj,
            ),
            pytest.raises(PermissionDeniedDomainError, match="active PI ownership"),
        ):
            patch_research_project_with_transition(
                tenant_id=tid,
                project_id=draft_stu_proj.id,
                principal_investigator_id=creator_mid,
                to_status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope_creator,
                caller_permissions={"researchops.projects.update"},
                actor_user_id=uid,
                actor_membership_id=creator_mid,
            )
        assert draft_stu_proj.status == ResearchProjectStatus.DRAFT

        # 3. COMPLETED project: structural fields return 409 InvalidStateTransitionError
        pi_actor = SimpleNamespace(
            id=pi_mid,
            tenant_id=tid,
            status="ACTIVE",
            user=SimpleNamespace(status="ACTIVE"),
        )
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=pi_actor,
            ),
            patch(
                "apps.researchops.services.projects.get_project_for_scope",
                return_value=completed_proj,
            ),
        ):
            for struct_kw in (
                {"title": "Mutated"},
                {"description": "Mutated"},
                {"principal_investigator_id": pi_mid},
                {"start_date": date(2026, 1, 1)},
                {"expected_end_date": date(2026, 12, 31)},
            ):
                with pytest.raises(InvalidStateTransitionError):
                    patch_research_project_with_transition(
                        tenant_id=tid,
                        project_id=completed_proj.id,
                        scope=scope_pi,
                        caller_permissions={"researchops.projects.update"},
                        actor_user_id=uid,
                        actor_membership_id=pi_mid,
                        **struct_kw,
                    )

            # Self-transition COMPLETED -> COMPLETED -> 409
            with pytest.raises(InvalidStateTransitionError):
                patch_research_project_with_transition(
                    tenant_id=tid,
                    project_id=completed_proj.id,
                    to_status=ResearchProjectStatus.COMPLETED,
                    scope=scope_pi,
                    caller_permissions={"researchops.projects.approve"},
                    actor_user_id=uid,
                    actor_membership_id=pi_mid,
                )

            # Stale expected_updated_at on outcome_summary -> 409 CONFLICT
            with pytest.raises(LabOpsAPIError) as stale_exc:
                patch_research_project_with_transition(
                    tenant_id=tid,
                    project_id=completed_proj.id,
                    outcome_summary="Updated summary",
                    expected_updated_at=completed_proj.updated_at
                    - timedelta(minutes=2),
                    scope=scope_pi,
                    caller_permissions={"researchops.projects.update"},
                    actor_user_id=uid,
                    actor_membership_id=pi_mid,
                )
            assert stale_exc.value.status_code == 409

            # Authorized outcome_summary edit on COMPLETED succeeds & audits diff
            with patch("apps.researchops.services.projects.AuditService") as mock_audit:
                res_proj = patch_research_project_with_transition(
                    tenant_id=tid,
                    project_id=completed_proj.id,
                    outcome_summary="Validated hardware prototype deliverables.",
                    expected_updated_at=completed_proj.updated_at,
                    scope=scope_pi,
                    caller_permissions={"researchops.projects.update"},
                    actor_user_id=uid,
                    actor_membership_id=pi_mid,
                )
                assert (
                    res_proj.outcome_summary
                    == "Validated hardware prototype deliverables."
                )
                assert mock_audit.log_tenant_event.call_args.kwargs["changes"][
                    "outcome_summary"
                ] == {
                    "from": "Initial outcomes",
                    "to": "Validated hardware prototype deliverables.",
                }

        # Unauthorized peer cannot modify outcome_summary on COMPLETED project (403)
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=peer_actor,
            ),
            patch(
                "apps.researchops.services.projects.get_project_for_scope",
                return_value=completed_proj,
            ),
            pytest.raises(PermissionDeniedDomainError),
        ):
            patch_research_project_with_transition(
                tenant_id=tid,
                project_id=completed_proj.id,
                outcome_summary="Spoofed",
                scope=scope_peer,
                caller_permissions={"researchops.projects.update"},
                actor_user_id=uid,
                actor_membership_id=peer_mid,
            )


def test_project_serializer_contracts_and_update_validation() -> None:
    """Verify create/update project serializer edge cases & rejected inputs."""
    dept_id = generate_uuid7()

    # FACULTY_RESEARCH missing PI rejected
    missing_pi = ResearchProjectCreateSerializer(
        data={
            "project_type": ResearchProjectType.FACULTY_RESEARCH,
            "department_id": str(dept_id),
            "project_code": "FAC-01",
            "title": "Needs PI",
        }
    )
    assert not missing_pi.is_valid()
    assert "principal_investigator_id" in missing_pi.errors

    # Non-INNOVATION with nested innovation rejected
    bad_inn = ResearchProjectCreateSerializer(
        data={
            "project_type": ResearchProjectType.STUDENT_PROJECT,
            "department_id": str(dept_id),
            "project_code": "STU-01",
            "title": "No Innovation Block",
            "innovation": {"trl_level": 2},
        }
    )
    assert not bad_inn.is_valid()
    assert "innovation" in bad_inn.errors

    # Initial status COMPLETED rejected cleanly
    bad_status = ResearchProjectCreateSerializer(
        data={
            "project_type": ResearchProjectType.STUDENT_PROJECT,
            "department_id": str(dept_id),
            "project_code": "STU-02",
            "title": "Cannot start completed",
            "status": ResearchProjectStatus.COMPLETED,
        }
    )
    assert not bad_status.is_valid()
    assert "status" in bad_status.errors

    # PATCH actual_end_date or remarks without status rejected
    no_stat_date = ResearchProjectUpdateSerializer(
        data={"title": "Okay", "actual_end_date": "2026-10-01"}
    )
    assert not no_stat_date.is_valid()
    assert "actual_end_date" in no_stat_date.errors

    no_stat_remarks = ResearchProjectUpdateSerializer(
        data={"title": "Okay", "remarks": "Should fail"}
    )
    assert not no_stat_remarks.is_valid()
    assert "remarks" in no_stat_remarks.errors

    # PATCH {} empty body rejected & immutable code rejected
    assert not ResearchProjectUpdateSerializer(data={}).is_valid()
    assert not ResearchProjectUpdateSerializer(
        data={"project_code": "TAMPER"}
    ).is_valid()


# ---------------------------------------------------------------------------
# 4. Notifications Copy, Dashboard Service/View & API Method/Scope Tests
# ---------------------------------------------------------------------------


def test_researchops_project_notification_copy_and_action_urls() -> None:
    """Verify M5.7 outbox notification formatters target /researchops/projects/{id}."""
    tid = generate_uuid7()
    proj_id = generate_uuid7()

    cases = [
        (
            "researchops.project.created",
            {
                "project_id": str(proj_id),
                "project_code": "PRJ-101",
                "title": "AI Foundry",
                "status": "PROPOSED",
            },
            "PRJ-101",
        ),
        (
            "researchops.project.status_changed",
            {
                "project_id": str(proj_id),
                "project_code": "PRJ-101",
                "title": "AI Foundry",
                "from_status": "PROPOSED",
                "to_status": "APPROVED",
            },
            "APPROVED",
        ),
        (
            "researchops.project.assigned",
            {
                "project_id": str(proj_id),
                "project_code": "PRJ-101",
                "title": "AI Foundry",
                "member_role": "CO_PI",
            },
            "CO_PI",
        ),
        (
            "researchops.project.guide_assigned",
            {
                "project_id": str(proj_id),
                "project_code": "PRJ-101",
                "title": "AI Foundry",
                "guide_role": "PRIMARY_GUIDE",
            },
            "PRIMARY_GUIDE",
        ),
    ]
    for ev_type, payload_data, expected_substr in cases:
        ev = OutboxEvent(
            id=generate_uuid7(),
            tenant_id=tid,
            event_type=ev_type,
            aggregate_type="research_project",
            aggregate_id=proj_id,
            payload={"data": payload_data},
            idempotency_key=f"k:{ev_type}",
        )
        title, body, url, dedup = _format_event_copy(ev)
        assert expected_substr in title or expected_substr in body
        assert url == f"/researchops/projects/{proj_id}"
        assert dedup == f"k:{ev_type}"


def test_dashboard_composite_rbac_role_matrix_validation_and_math_unit() -> None:
    """Verify Gate #3 composite RBAC, filter validation, rounding & response shape."""
    tid = generate_uuid7()
    mid = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    mock_conn = MagicMock(in_atomic_block=False, needs_rollback=False)
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
    ):
        # Missing either permission MUST fail closed (Gate #3)
        for partial_perms in (
            frozenset(),
            frozenset({"analytics.dashboard.view"}),
            frozenset({"researchops.projects.view"}),
            frozenset({"researchops.students.manage", "analytics.dashboard.view"}),
        ):
            with pytest.raises(PermissionDeniedDomainError, match="BOTH"):
                get_researchops_dashboard_summary(
                    tenant_id=tid,
                    scope=scope,
                    caller_permissions=partial_perms,
                )

        both_perms = frozenset(RESEARCHOPS_DASHBOARD_REQUIRED_PERMISSIONS)
        # Validate against all canonical roles in DEFAULT_ROLE_DEFINITIONS
        roles_by_slug = {
            r.slug: frozenset(r.permission_codes) for r in DEFAULT_ROLE_DEFINITIONS
        }
        # Gate #3: analytics-only & inactive-portal roles MUST NOT hold both perms
        for denied_slug in (
            "lab_technician",
            "inventory_manager",
            "placement_officer",
            "student_portal_user",
        ):
            assert not all(
                p in roles_by_slug[denied_slug]
                for p in RESEARCHOPS_DASHBOARD_REQUIRED_PERMISSIONS
            ), f"{denied_slug} should NOT hold composite dashboard perms"
        for allowed_slug in (
            "institution_owner",
            "institution_admin",
            "university_admin",
            "campus_admin",
            "department_head",
            "lab_manager",
            "research_coordinator",
            "research_director",
            "faculty_member",
            "industry_relations_officer",
            "auditor",
            "read_only_user",
        ):
            assert all(
                p in roles_by_slug[allowed_slug]
                for p in RESEARCHOPS_DASHBOARD_REQUIRED_PERMISSIONS
            )

        # Validation failures (dates, currency, project_type)
        with pytest.raises(ValidationDomainError, match="date_from is required"):
            get_researchops_dashboard_summary(
                tenant_id=tid,
                scope=scope,
                caller_permissions=both_perms,
                date_to=date(2026, 12, 1),
            )
        with pytest.raises(ValidationDomainError, match="later than date_to"):
            get_researchops_dashboard_summary(
                tenant_id=tid,
                scope=scope,
                caller_permissions=both_perms,
                date_from=date(2026, 12, 10),
                date_to=date(2026, 12, 1),
            )
        with pytest.raises(ValidationDomainError, match="3650"):
            get_researchops_dashboard_summary(
                tenant_id=tid,
                scope=scope,
                caller_permissions=both_perms,
                date_from=date(2010, 1, 1),
                date_to=date(2026, 12, 1),
            )
        for bad_curr in ("", "IN", "IN1", "USDX", "€UR"):
            with pytest.raises(ValidationDomainError, match="currency"):
                get_researchops_dashboard_summary(
                    tenant_id=tid,
                    scope=scope,
                    caller_permissions=both_perms,
                    currency=bad_curr,
                )
        with pytest.raises(ValidationDomainError, match="project_type"):
            get_researchops_dashboard_summary(
                tenant_id=tid,
                scope=scope,
                caller_permissions=both_perms,
                project_type="UNKNOWN",
            )

        # Zero-denominator & ROUND_HALF_UP arithmetic serialization check
        with (
            patch("apps.researchops.services.dashboard.ResearchProject") as mock_rp,
            patch("apps.researchops.services.dashboard.ResearchMilestone") as mock_ms,
            patch(
                "apps.researchops.services.dashboard.ResearchProjectMember"
            ) as mock_rpm,
            patch("apps.researchops.services.dashboard.ProjectGuide") as mock_pg,
            patch("apps.researchops.services.dashboard.ResearchFunding") as mock_rf,
            patch("apps.researchops.services.dashboard.FundingTransaction") as mock_ft,
            patch("apps.researchops.services.dashboard.Publication") as mock_pub,
            patch("apps.researchops.services.dashboard.Patent") as mock_pat,
            patch("apps.researchops.services.dashboard.PrototypeRecord") as mock_pr,
        ):
            for m in (
                mock_rp,
                mock_ms,
                mock_rpm,
                mock_pg,
                mock_rf,
                mock_ft,
                mock_pub,
                mock_pat,
                mock_pr,
            ):
                q = m.objects.for_tenant.return_value
                q.filter.return_value = q
                q.exclude.return_value = q
                q.annotate.return_value = q
                q.values_list.return_value = MagicMock()
                q.distinct.return_value = q
                q.values.return_value = MagicMock()

            mock_rp.objects.for_tenant.return_value.exclude.return_value.filter.return_value = mock_rp.objects.for_tenant.return_value  # noqa: E501
            mock_rp.objects.for_tenant.return_value.annotate.return_value.aggregate.return_value = {  # noqa: E501
                "total_non_draft": 7,
                "active_projects": 4,
                "completed_projects": 1,
                "completion_denom": 3,
                "faculty_research": 3,
                "student_project": 3,
                "innovation": 1,
                "delayed_projects": 1,
                "completed_outcomes": 1,
            }
            mock_ms.objects.for_tenant.return_value.filter.return_value.aggregate.return_value = {  # noqa: E501
                "overdue": 2,
                "open_pending": 5,
            }
            m_id1, m_id2, m_id3 = generate_uuid7(), generate_uuid7(), generate_uuid7()
            mock_rpm.objects.for_tenant.return_value.filter.return_value.values_list.return_value.distinct.return_value = [  # noqa: E501
                m_id1,
                m_id2,
            ]
            mock_pg.objects.for_tenant.return_value.filter.return_value.values_list.return_value.distinct.return_value = [  # noqa: E501
                m_id2,
                m_id3,
            ]
            mock_rpm.objects.for_tenant.return_value.filter.return_value.values.return_value.distinct.return_value.count.return_value = 9  # noqa: E501
            mock_rf.objects.for_tenant.return_value.filter.return_value.aggregate.return_value = {  # noqa: E501
                "allocated": 30000
            }
            mock_ft.objects.for_tenant.return_value.filter.return_value.aggregate.return_value = {  # noqa: E501
                "disbursement": 25000,
                "refund": 5000,
                "expenditure": 10000,
            }
            mock_pub.objects.for_tenant.return_value.filter.return_value.aggregate.return_value = {  # noqa: E501
                "verified": 4,
                "submitted": 2,
            }
            mock_pat.objects.for_tenant.return_value.filter.return_value.aggregate.return_value = {  # noqa: E501
                "verified_total": 3,
                "submitted": 1,
                **{
                    f"ver_{st}": 1 if st in {"FILED", "GRANTED"} else 0
                    for st in PatentStatus.values
                },
            }
            mock_pr.objects.for_tenant.return_value.filter.return_value.aggregate.return_value = {  # noqa: E501
                "total": 4,
                "in_build": 2,
                "tested": 1,
                "demonstrated": 1,
            }

            summary = get_researchops_dashboard_summary(
                tenant_id=tid,
                scope=scope,
                caller_permissions=both_perms,
                date_from=date(2026, 1, 1),
                currency="usd",
                now_dt=datetime(2026, 12, 12, 10, 0, tzinfo=UTC),
            )
            assert summary.filters.currency == "USD"
            assert summary.filters.date_to == date(2026, 12, 12)
            assert summary.metrics.faculty_participation_count == 3  # |{m1,m2,m3}|
            assert summary.metrics.project_completion_rate_percent == Decimal("33.33")
            assert summary.metrics.funding.disbursed_paise == 20000
            assert summary.metrics.funding.cash_in_hand_paise == 10000
            assert summary.metrics.funding.utilization_percent == Decimal("33.33")
            payload = ResearchOpsDashboardResponseSerializer(summary).data
            assert payload["metrics"]["project_completion_rate_percent"] == "33.33"
            assert payload["metrics"]["funding"]["utilization_percent"] == "33.33"


def test_m57_views_preidempotency_403_composite_rbac_405_and_grace_period() -> None:
    """Verify views HTTP 403/400/405, pre-idempotency guards & GRACE_PERIOD reads."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    d_other = generate_uuid7()
    scope_d1 = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    factory = APIRequestFactory()
    sub_ok = SubscriptionAccessState(
        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
    )
    sub_grace = SubscriptionAccessState(
        status=SubscriptionStatus.GRACE_PERIOD, is_write_restricted=True
    )

    # 1. Dashboard view requires BOTH permissions at DRF permission layer
    with _offline_dispatch(
        tenant_id=tid,
        perms=frozenset({"analytics.dashboard.view"}),
        sub_state=sub_ok,
    ):
        resp_missing_ro = ResearchOpsDashboardView.as_view()(
            _bind_request(
                factory.get("/api/v1/researchops/dashboard/"),
                tenant_id=tid,
                user_id=uid,
                scope=scope_d1,
            )
        )
        assert resp_missing_ro.status_code == 403

    with _offline_dispatch(
        tenant_id=tid,
        perms=frozenset(RESEARCHOPS_DASHBOARD_REQUIRED_PERMISSIONS),
        sub_state=sub_ok,
    ):
        resp_bad_q = ResearchOpsDashboardView.as_view()(
            _bind_request(
                factory.get("/api/v1/researchops/dashboard/?unknown=1"),
                tenant_id=tid,
                user_id=uid,
                scope=scope_d1,
            )
        )
        assert resp_bad_q.status_code == 400

    # 2. Pre-idempotency 403 check on POST /projects/ prevents 422 oracle
    with (
        _offline_dispatch(
            tenant_id=tid,
            perms=frozenset({"researchops.projects.create"}),
            sub_state=sub_ok,
        ),
        patch(
            "apps.researchops.services.projects.require_active_membership",
            return_value=SimpleNamespace(
                id=mid,
                tenant_id=tid,
                status="ACTIVE",
                user=SimpleNamespace(status="ACTIVE"),
            ),
        ),
        patch(
            "apps.researchops.services.projects.require_active_department",
            return_value=SimpleNamespace(
                id=d_other, tenant_id=tid, campus_id=c1, status=OrgUnitStatus.ACTIVE
            ),
        ),
        patch("apps.researchops.views.execute_idempotent_operation") as mock_idem,
    ):
        resp_pre = ResearchProjectListCreateView.as_view()(
            _bind_request(
                factory.post(
                    "/api/v1/researchops/projects/",
                    data={
                        "project_type": ResearchProjectType.STUDENT_PROJECT,
                        "department_id": str(d_other),
                        "project_code": "OOS-1",
                        "title": "Out of Scope",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="reused-key-1",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=scope_d1,
            )
        )
        assert resp_pre.status_code == 403
        mock_idem.assert_not_called()

    # 3. Scoped member picker returns minimum allowlist projection only
    with _offline_dispatch(
        tenant_id=tid,
        perms=frozenset({"analytics.dashboard.view"}),
        sub_state=sub_ok,
    ):
        resp_mem_denied = ResearchOpsMemberCandidateListView.as_view()(
            _bind_request(
                factory.get("/api/v1/researchops/members/"),
                tenant_id=tid,
                user_id=uid,
                scope=scope_d1,
            )
        )
        assert resp_mem_denied.status_code == 403

    with (
        _offline_dispatch(
            tenant_id=tid,
            perms=frozenset({"researchops.projects.create"}),
            sub_state=sub_ok,
        ),
        patch(
            "apps.researchops.views.list_researchops_candidate_members_queryset",
            return_value=[SimpleNamespace(id=mid)],
        ),
        patch(
            "apps.researchops.views.enrich_researchops_candidate_members",
            return_value=[
                ResearchOpsMemberCandidate(
                    id=mid,
                    full_name="Dr. Member",
                    employee_code="EMP-01",
                    primary_campus_id=c1,
                    primary_department_id=d1,
                    has_faculty_profile=True,
                )
            ],
        ),
    ):
        resp_mem_ok = ResearchOpsMemberCandidateListView.as_view()(
            _bind_request(
                factory.get("/api/v1/researchops/members/?eligible_guide_only=true"),
                tenant_id=tid,
                user_id=uid,
                scope=scope_d1,
            )
        )
        assert resp_mem_ok.status_code == 200
        assert list(resp_mem_ok.data["results"][0].keys()) == [
            "id",
            "full_name",
            "employee_code",
            "primary_campus_id",
            "primary_department_id",
            "has_faculty_profile",
        ]

    # 4. HTTP 405 Method Not Allowed under ACTIVE subscription
    all_view_perms = frozenset(
        {
            "researchops.profiles.manage",
            "researchops.students.manage",
            "researchops.projects.view",
            "researchops.projects.create",
            "researchops.projects.update",
            "analytics.dashboard.view",
        }
    )
    with _offline_dispatch(
        tenant_id=tid,
        perms=all_view_perms,
        sub_state=sub_ok,
    ):
        for view_cls, url, method, kwargs in (
            (
                FacultyProfileListCreateView,
                "/api/v1/researchops/faculty-profiles/",
                "put",
                {},
            ),
            (
                FacultyProfileListCreateView,
                "/api/v1/researchops/faculty-profiles/",
                "delete",
                {},
            ),
            (
                FacultyProfileDetailView,
                f"/api/v1/researchops/faculty-profiles/{mid}/",
                "delete",
                {"profile_id": mid},
            ),
            (
                StudentProfileDetailView,
                f"/api/v1/researchops/student-profiles/{mid}/",
                "put",
                {"student_profile_id": mid},
            ),
            (
                StudentProfileDetailView,
                f"/api/v1/researchops/student-profiles/{mid}/",
                "delete",
                {"student_profile_id": mid},
            ),
            (
                ResearchProjectDetailView,
                f"/api/v1/researchops/projects/{mid}/",
                "delete",
                {"project_id": mid},
            ),
        ):
            req_fn = getattr(factory, method)
            resp_405 = view_cls.as_view()(
                _bind_request(req_fn(url), tenant_id=tid, user_id=uid, scope=scope_d1),
                **kwargs,
            )
            assert resp_405.status_code == 405

    # 5. GRACE_PERIOD blocks writes (403) while GET succeeds (200)
    with _offline_dispatch(
        tenant_id=tid,
        perms=all_view_perms,
        sub_state=sub_grace,
    ):
        resp_grace_write = StudentProfileListCreateView.as_view()(
            _bind_request(
                factory.post(
                    "/api/v1/researchops/student-profiles/",
                    data={
                        "department_id": str(d1),
                        "roll_number": "24X",
                        "full_name": "X",
                    },
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=scope_d1,
            )
        )
        assert resp_grace_write.status_code == 403

        now = timezone.now()
        fake_fp = FacultyProfile(
            id=generate_uuid7(),
            tenant_id=tid,
            membership_id=mid,
            campus_id=c1,
            department_id=d1,
            created_at=now,
            updated_at=now,
        )
        with (
            patch(
                "apps.researchops.views.list_faculty_profiles_queryset",
                return_value=[fake_fp],
            ),
            patch(
                "apps.researchops.views.enrich_faculty_profiles",
                return_value=[
                    FacultyProfileEnriched(
                        profile=fake_fp, full_name="Dr. X", employee_code="E-1"
                    )
                ],
            ),
        ):
            resp_grace_read = FacultyProfileListCreateView.as_view()(
                _bind_request(
                    factory.get("/api/v1/researchops/faculty-profiles/"),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope_d1,
                )
            )
            assert resp_grace_read.status_code == 200


def test_owned_only_project_create_placement_fail_closed_and_idempotency_unit() -> None:
    """Verify OWNED_ONLY project creation enforces placement in preflight & service."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()
    d1, d1_other, d2 = generate_uuid7(), generate_uuid7(), generate_uuid7()
    d_unknown = generate_uuid7()
    perms = frozenset({"researchops.projects.create", "researchops.projects.view"})
    actor_stub = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )
    dept_d1 = SimpleNamespace(
        id=d1, tenant_id=tid, campus_id=c1, status=OrgUnitStatus.ACTIVE
    )
    dept_d1_other = SimpleNamespace(
        id=d1_other, tenant_id=tid, campus_id=c1, status=OrgUnitStatus.ACTIVE
    )
    dept_d2 = SimpleNamespace(
        id=d2, tenant_id=tid, campus_id=c2, status=OrgUnitStatus.ACTIVE
    )

    scope_own = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    scope_own_multi = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c1), str(c2)],
        department_ids=[str(d1), str(d2)],
    )

    factory = APIRequestFactory()
    sub_ok = SubscriptionAccessState(
        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
    )

    with _offline_dispatch(tenant_id=tid, perms=perms, sub_state=sub_ok):
        # A. Positive OWNED_ONLY preflight & direct service create in (c1, d1)
        mock_rp_ok = ResearchProject(
            id=generate_uuid7(),
            tenant_id=tid,
            campus_id=c1,
            department_id=d1,
            project_code="OWN-OK-1",
            title="Authorized Owned Project",
            project_type=ResearchProjectType.FACULTY_RESEARCH,
            principal_investigator_id=mid,
            created_by_membership_id=mid,
            status=ResearchProjectStatus.DRAFT,
        )
        mock_rp_ok.clean_fields = MagicMock()  # type: ignore[method-assign]
        mock_rp_ok.clean = MagicMock()  # type: ignore[method-assign]
        mock_rp_ok.save = MagicMock()  # type: ignore[method-assign]
        mock_hist = ProjectStatusHistory(
            id=generate_uuid7(),
            tenant_id=tid,
            research_project_id=mock_rp_ok.id,
            from_status=None,
            to_status=ResearchProjectStatus.DRAFT,
            changed_by_membership_id=mid,
        )
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=actor_stub,
            ),
            patch(
                "apps.researchops.services.projects.require_active_department",
                return_value=dept_d1,
            ),
            patch("apps.researchops.services.projects.transaction.atomic"),
            patch("apps.researchops.services.projects.ResearchProject") as mock_rp,
            patch(
                "apps.researchops.services.projects.append_initial_project_history",
                return_value=mock_hist,
            ),
            patch("apps.researchops.services.projects.AuditService"),
            patch("apps.researchops.services.projects.OutboxService"),
        ):
            mock_rp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = False  # noqa: E501
            mock_rp.return_value = mock_rp_ok
            preflight_research_project_create(
                tenant_id=tid,
                department_id=d1,
                campus_id=c1,
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=mid,
                status=ResearchProjectStatus.DRAFT,
                scope=scope_own,
                caller_permissions=perms,
                actor_membership_id=mid,
            )
            res = create_research_project(
                tenant_id=tid,
                department_id=d1,
                campus_id=c1,
                project_code="OWN-OK-1",
                title="Authorized Owned Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=mid,
                status=ResearchProjectStatus.DRAFT,
                scope=scope_own,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert res.project is mock_rp_ok

        # B & C. Cross-campus, same-campus foreign-department, foreign campus &
        # nonexistent UUID all fail BEFORE department DB resolution (no enum leak)
        for bad_dept, bad_campus in (
            (d2, c2),  # cross-campus explicit
            (d2, None),  # cross-campus implicit
            (d1_other, c1),  # same-campus foreign department explicit
            (d1_other, None),  # same-campus foreign department implicit
            (d1, c2),  # authorized dept paired with foreign campus
            (d_unknown, None),  # nonexistent foreign UUID -> identical 403, not 404
        ):
            with (
                patch(
                    "apps.researchops.services.projects.require_active_membership",
                    return_value=actor_stub,
                ),
                patch(
                    "apps.researchops.services.projects.require_active_department"
                ) as mock_dept_lookup,
                patch("apps.researchops.services.projects.transaction.atomic") as m_tx,
            ):
                with pytest.raises(PermissionDeniedDomainError):
                    preflight_research_project_create(
                        tenant_id=tid,
                        department_id=bad_dept,
                        campus_id=bad_campus,
                        project_type=ResearchProjectType.STUDENT_PROJECT,
                        scope=scope_own,
                        caller_permissions=perms,
                        actor_membership_id=mid,
                    )
                with pytest.raises(PermissionDeniedDomainError):
                    create_research_project(
                        tenant_id=tid,
                        department_id=bad_dept,
                        campus_id=bad_campus,
                        project_code="OWN-DENY-1",
                        title="Unauthorized Location",
                        project_type=ResearchProjectType.STUDENT_PROJECT,
                        scope=scope_own,
                        caller_permissions=perms,
                        actor_user_id=uid,
                        actor_membership_id=mid,
                    )
                mock_dept_lookup.assert_not_called()
                m_tx.assert_not_called()

        # D. Fail-closed checks: missing/empty/string scope collections, missing
        # membership, inconsistent dept<->campus, and unresolvable location
        malformed_scopes: list[Any] = [
            _make_scope(
                scope_level=ScopeLevel.OWNED_ONLY,
                tenant_id=tid,
                membership_id=mid,
                campus_ids=[],
                department_ids=[str(d1)],
            ),
            _make_scope(
                scope_level=ScopeLevel.OWNED_ONLY,
                tenant_id=tid,
                membership_id=mid,
                campus_ids=[str(c1)],
                department_ids=[],
            ),
            SimpleNamespace(
                scope_level=ScopeLevel.OWNED_ONLY,
                membership=SimpleNamespace(id=mid),
                department_ids=(str(d1),),
            ),
            SimpleNamespace(
                scope_level=ScopeLevel.OWNED_ONLY,
                membership=SimpleNamespace(id=mid),
                campus_ids=(str(c1),),
            ),
            SimpleNamespace(
                scope_level=ScopeLevel.OWNED_ONLY,
                membership=SimpleNamespace(id=mid),
                campus_ids=str(c1),
                department_ids=(str(d1),),
            ),
            SimpleNamespace(
                scope_level=ScopeLevel.OWNED_ONLY,
                campus_ids=(str(c1),),
                department_ids=(str(d1),),
            ),
        ]
        for bad_scope in malformed_scopes:
            with (
                patch(
                    "apps.researchops.services.projects.require_active_membership",
                    return_value=actor_stub,
                ),
                patch(
                    "apps.researchops.services.projects.require_active_department"
                ) as mock_dept_lookup,
            ):
                with pytest.raises(PermissionDeniedDomainError):
                    preflight_research_project_create(
                        tenant_id=tid,
                        department_id=d1,
                        campus_id=c1,
                        project_type=ResearchProjectType.STUDENT_PROJECT,
                        scope=bad_scope,
                        caller_permissions=perms,
                        actor_membership_id=mid,
                    )
                with pytest.raises(PermissionDeniedDomainError):
                    create_research_project(
                        tenant_id=tid,
                        department_id=d1,
                        campus_id=c1,
                        project_code="OWN-FAIL-1",
                        title="Malformed Scope",
                        project_type=ResearchProjectType.STUDENT_PROJECT,
                        scope=bad_scope,
                        caller_permissions=perms,
                        actor_user_id=uid,
                        actor_membership_id=mid,
                    )
                mock_dept_lookup.assert_not_called()

        # Inconsistent dept.campus_id vs requested campus_id even inside multi-scope
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=actor_stub,
            ),
            patch(
                "apps.researchops.services.projects.require_active_department",
                return_value=dept_d1,
            ),
            patch("apps.researchops.services.projects.transaction.atomic") as m_tx,
        ):
            with pytest.raises(PermissionDeniedDomainError):
                preflight_research_project_create(
                    tenant_id=tid,
                    department_id=d1,
                    campus_id=c2,  # dept_d1 belongs to c1, not c2
                    project_type=ResearchProjectType.STUDENT_PROJECT,
                    scope=scope_own_multi,
                    caller_permissions=perms,
                    actor_membership_id=mid,
                )
            with pytest.raises(PermissionDeniedDomainError):
                create_research_project(
                    tenant_id=tid,
                    department_id=d1,
                    campus_id=c2,
                    project_code="OWN-MISMATCH",
                    title="Campus Dept Mismatch",
                    project_type=ResearchProjectType.STUDENT_PROJECT,
                    scope=scope_own_multi,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            m_tx.assert_not_called()

        # Unresolvable department (ResourceNotFoundDomainError) fails closed -> 403
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=actor_stub,
            ),
            patch(
                "apps.researchops.services.projects.require_active_department",
                side_effect=ResourceNotFoundDomainError("Missing dept"),
            ),
            pytest.raises(PermissionDeniedDomainError),
        ):
            preflight_research_project_create(
                tenant_id=tid,
                department_id=d1,
                campus_id=c1,
                project_type=ResearchProjectType.STUDENT_PROJECT,
                scope=scope_own,
                caller_permissions=perms,
                actor_membership_id=mid,
            )

        # E. Idempotency replay ordering: replaying same key from displaced OWNED_ONLY
        # caller denies 403 BEFORE execute_idempotent_operation (no replay / no 422)
        scope_own_moved = _make_scope(
            scope_level=ScopeLevel.OWNED_ONLY,
            tenant_id=tid,
            membership_id=mid,
            campus_ids=[str(c2)],
            department_ids=[str(d2)],
        )
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=actor_stub,
            ),
            patch(
                "apps.researchops.services.projects.require_active_department",
            ) as mock_dept_lookup,
            patch("apps.researchops.views.execute_idempotent_operation") as mock_idem,
        ):
            resp_replay_blocked = ResearchProjectListCreateView.as_view()(
                _bind_request(
                    factory.post(
                        "/api/v1/researchops/projects/",
                        data={
                            "project_type": ResearchProjectType.STUDENT_PROJECT,
                            "campus_id": str(c1),
                            "department_id": str(d1),
                            "project_code": "OWN-KEY-1",
                            "title": "Replayed Out Of Placement",
                        },
                        format="json",
                        HTTP_IDEMPOTENCY_KEY="owned-create-key-1",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope_own_moved,
                )
            )
            assert resp_replay_blocked.status_code == 403
            assert "X-Idempotent-Replay" not in resp_replay_blocked
            mock_idem.assert_not_called()
            mock_dept_lookup.assert_not_called()

        # G. Scope compatibility: CAMPUS allows any dept in authorized campus (e.g.
        # d1_other), TENANT allows c2/d2, DEPARTMENT allows d1, and OWNED_ONLY
        # project list visibility stays ownership/participation-based.
        scope_campus = _make_scope(
            scope_level=ScopeLevel.CAMPUS,
            tenant_id=tid,
            membership_id=mid,
            campus_ids=[str(c1)],
            department_ids=[str(d1)],
        )
        scope_dept = _make_scope(
            scope_level=ScopeLevel.DEPARTMENT,
            tenant_id=tid,
            membership_id=mid,
            campus_ids=[str(c1)],
            department_ids=[str(d1)],
        )
        scope_tenant = _make_scope(
            scope_level=ScopeLevel.TENANT,
            tenant_id=tid,
            membership_id=mid,
            campus_ids=[str(c1)],
            department_ids=[str(d1)],
        )
        for compat_scope, target_dept in (
            (scope_campus, dept_d1_other),
            (scope_dept, dept_d1),
            (scope_tenant, dept_d2),
        ):
            with (
                patch(
                    "apps.researchops.services.projects.require_active_membership",
                    return_value=actor_stub,
                ),
                patch(
                    "apps.researchops.services.projects.require_active_department",
                    return_value=target_dept,
                ),
            ):
                preflight_research_project_create(
                    tenant_id=tid,
                    department_id=target_dept.id,
                    campus_id=target_dept.campus_id,
                    project_type=ResearchProjectType.STUDENT_PROJECT,
                    scope=compat_scope,
                    caller_permissions=perms,
                    actor_membership_id=mid,
                )
        mock_proj_qs = MagicMock(spec=QuerySet)
        mock_proj_qs.filter.return_value = mock_proj_qs
        with (
            patch("apps.researchops.services.access.ResearchProjectMember"),
            patch("apps.researchops.services.access.ProjectGuide"),
        ):
            assert (
                filter_projects_by_scope(
                    tenant_id=tid, queryset=mock_proj_qs, scope=scope_own
                )
                is mock_proj_qs
            )
            filter_kwargs = mock_proj_qs.filter.call_args.args[0]
            assert "campus_id__in" not in str(filter_kwargs)

        # H. GOV-004 Innovation regression: non-DRAFT Innovation enforces
        # max_innovation_projects in authorized placement; 403 in foreign placement
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=actor_stub,
            ),
            patch(
                "apps.researchops.services.projects.require_active_department",
                return_value=dept_d1,
            ),
            patch("apps.researchops.services.projects.transaction.atomic"),
            patch(
                "apps.researchops.services.projects.ResearchProject.objects"
            ) as mock_rp_mgr,
            patch(
                "apps.researchops.services.projects.assert_research_project_quota",
                side_effect=QuotaExceededError("Innovation quota reached."),
            ) as m_quota,
        ):
            mock_rp_mgr.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = False  # noqa: E501
            with pytest.raises(QuotaExceededError):
                create_research_project(
                    tenant_id=tid,
                    department_id=d1,
                    campus_id=c1,
                    project_code="INN-OWN-BLK",
                    title="Blocked Innovation In Scope",
                    project_type=ResearchProjectType.INNOVATION,
                    status=ResearchProjectStatus.PROPOSED,
                    scope=scope_own,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            m_quota.assert_called_once_with(
                tenant_id=tid,
                project_type=ResearchProjectType.INNOVATION,
                target_status=ResearchProjectStatus.PROPOSED,
                requested_delta=1,
                lock_for_update=True,
            )

        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=actor_stub,
            ),
            patch(
                "apps.researchops.services.projects.require_active_department"
            ) as mock_dept_lookup,
            pytest.raises(PermissionDeniedDomainError),
        ):
            create_research_project(
                tenant_id=tid,
                department_id=d2,
                campus_id=c2,
                project_code="INN-OWN-OOS",
                title="Blocked Foreign Innovation",
                project_type=ResearchProjectType.INNOVATION,
                status=ResearchProjectStatus.DRAFT,
                scope=scope_own,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            mock_dept_lookup.assert_not_called()


def test_m57_researchops_selectors_access_linkable_and_stakeholders_unit() -> None:
    """Cover P7.4 ResearchOps selector helpers, scope gates, and stakeholder queries."""
    tid = generate_uuid7()
    c1 = generate_uuid7()
    c2 = generate_uuid7()
    d1 = generate_uuid7()
    d2 = generate_uuid7()
    pi_id = generate_uuid7()
    creator_id = generate_uuid7()
    guide_id = generate_uuid7()
    member_id = generate_uuid7()
    other_id = generate_uuid7()
    proj_id = generate_uuid7()

    proj_active = SimpleNamespace(
        id=proj_id,
        tenant_id=tid,
        campus_id=c1,
        department_id=d1,
        principal_investigator_id=pi_id,
        created_by_membership_id=creator_id,
        project_code="PRJ-SEL-1",
        title="Selector Covered Project",
        project_type=ResearchProjectType.INNOVATION,
        status=ResearchProjectStatus.APPROVED,
    )
    proj_draft = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=c1,
        department_id=d1,
        principal_investigator_id=pi_id,
        created_by_membership_id=creator_id,
        project_code="PRJ-SEL-DRAFT",
        title="Draft Project",
        project_type=ResearchProjectType.INNOVATION,
        status=ResearchProjectStatus.DRAFT,
    )

    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
    ):
        # 1. is_authorized_project_guide_or_member vs is_authorized_project_accessor
        suspended_scope = ScopeResolver(
            SimpleNamespace(
                id=member_id,
                status=MembershipStatus.SUSPENDED,
                scope_level=ScopeLevel.OWNED_ONLY,
                scoped_campus_ids=[str(c1)],
                scoped_department_ids=[str(d1)],
                primary_campus_id=c1,
                primary_department_id=d1,
            )  # type: ignore[arg-type]
        )
        assert (
            is_authorized_project_accessor(
                tenant_id=tid,
                project_id=proj_id,
                membership_id=member_id,
                scope=suspended_scope,
            )
            is False
        )

        inactive_user_scope = ScopeResolver(
            SimpleNamespace(
                id=member_id,
                status=MembershipStatus.ACTIVE,
                user=SimpleNamespace(status=UserStatus.DISABLED),
                scope_level=ScopeLevel.OWNED_ONLY,
                scoped_campus_ids=[str(c1)],
                scoped_department_ids=[str(d1)],
                primary_campus_id=c1,
                primary_department_id=d1,
            )  # type: ignore[arg-type]
        )
        assert (
            is_authorized_project_guide_or_member(
                tenant_id=tid,
                project_id=proj_id,
                membership_id=member_id,
                scope=inactive_user_scope,
            )
            is False
        )

        scope_c1 = _make_scope(
            scope_level=ScopeLevel.OWNED_ONLY,
            tenant_id=tid,
            membership_id=pi_id,
            campus_ids=[str(c1)],
            department_ids=[str(d1)],
        )
        scope_empty_campus = _make_scope(
            scope_level=ScopeLevel.OWNED_ONLY,
            tenant_id=tid,
            membership_id=pi_id,
            campus_ids=[],
            department_ids=[str(d1)],
        )
        scope_bad_level = _make_scope(
            scope_level="UNKNOWN_SCOPE",
            tenant_id=tid,
            membership_id=pi_id,
            campus_ids=[str(c1)],
            department_ids=[str(d1)],
        )

        with (
            patch("apps.researchops.selectors.ResearchProject.objects") as m_rp,
            patch("apps.researchops.selectors.Membership.objects") as m_mem,
            patch("apps.researchops.selectors.ResearchProjectMember.objects") as m_rpm,
            patch("apps.researchops.selectors.ProjectGuide.objects") as m_pg,
            patch("apps.researchops.selectors.FacultyProfile.objects") as m_fp,
            patch("apps.researchops.selectors.Role.objects") as m_role,
            patch("apps.researchops.selectors.MembershipRole.objects") as m_mrole,
        ):
            m_rp.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
                None
            )
            assert (
                is_authorized_project_accessor(
                    tenant_id=tid, project_id=proj_id, membership_id=pi_id
                )
                is False
            )

            m_rp.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
                proj_active
            )
            assert (
                is_authorized_project_accessor(
                    tenant_id=tid,
                    project_id=proj_id,
                    membership_id=pi_id,
                    scope=scope_empty_campus,
                )
                is False
            )
            assert (
                is_authorized_project_accessor(
                    tenant_id=tid,
                    project_id=proj_id,
                    membership_id=pi_id,
                    scope=scope_bad_level,
                )
                is False
            )

            m_mem.filter.return_value.exists.return_value = False
            assert (
                is_authorized_project_accessor(
                    tenant_id=tid,
                    project_id=proj_id,
                    membership_id=pi_id,
                    scope=scope_c1,
                )
                is False
            )

            m_mem.filter.return_value.exists.return_value = True
            # Accessor allows PI/creator; guide_or_member requires guide or member row
            assert (
                is_authorized_project_accessor(
                    tenant_id=tid,
                    project_id=proj_id,
                    membership_id=pi_id,
                    scope=scope_c1,
                )
                is True
            )
            m_rpm.for_tenant.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                False
            )
            m_pg.for_tenant.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                False
            )
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid,
                    project_id=proj_id,
                    membership_id=pi_id,
                    scope=scope_c1,
                )
                is False
            )

            # Active member -> True
            m_rpm.for_tenant.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                True
            )
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid,
                    project_id=proj_id,
                    membership_id=member_id,
                )
                is True
            )

            # Active guide requires faculty profile + active canonical faculty role
            m_rpm.for_tenant.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                False
            )
            m_pg.for_tenant.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                True
            )
            m_fp.for_tenant.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                False
            )
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid, project_id=proj_id, membership_id=guide_id
                )
                is False
            )

            m_fp.for_tenant.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                True
            )
            m_role.filter.return_value.values_list.return_value = []
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid, project_id=proj_id, membership_id=guide_id
                )
                is False
            )

            m_role.filter.return_value.values_list.return_value = [generate_uuid7()]
            m_mrole.filter.return_value.exists.return_value = True
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid, project_id=proj_id, membership_id=guide_id
                )
                is True
            )

        # 2. get_research_project_summary & require_linkable_research_project
        with patch("apps.researchops.selectors.ResearchProject.objects") as m_rp:
            m_rp.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
                None
            )
            assert (
                get_research_project_summary(tenant_id=tid, project_id=proj_id) is None
            )
            with pytest.raises(ResourceNotFoundDomainError):
                require_linkable_research_project(
                    tenant_id=tid, project_id=proj_id, lock_for_update=False
                )

            m_rp.for_tenant.return_value.select_for_update.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
                None
            )
            with pytest.raises(ResourceNotFoundDomainError):
                require_linkable_research_project(
                    tenant_id=tid, project_id=proj_id, lock_for_update=True
                )

            m_rp.for_tenant.return_value.select_for_update.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
                proj_draft
            )
            with pytest.raises(ValidationDomainError, match="cannot be linked"):
                require_linkable_research_project(
                    tenant_id=tid, project_id=proj_draft.id, lock_for_update=True
                )

            m_rp.for_tenant.return_value.select_for_update.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
                proj_active
            )
            summary = require_linkable_research_project(
                tenant_id=tid, project_id=proj_id, lock_for_update=True
            )
            assert summary.is_active_linkable is True

            # Scoped require_linkable_research_project: DEPT/OWNED_ONLY 403 vs ok
            scope_c2 = _make_scope(
                scope_level=ScopeLevel.DEPARTMENT,
                tenant_id=tid,
                membership_id=other_id,
                campus_ids=[str(c2)],
                department_ids=[str(d2)],
            )
            m_rp.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
                proj_active
            )
            with pytest.raises(PermissionDeniedDomainError):
                require_linkable_research_project(
                    tenant_id=tid,
                    project_id=proj_id,
                    scope=scope_c2,
                    lock_for_update=False,
                )

            with (
                patch("apps.researchops.selectors.Membership.objects") as m_mem,
                patch(
                    "apps.researchops.selectors.ResearchProjectMember.objects"
                ) as m_rpm,
                patch("apps.researchops.selectors.ProjectGuide.objects") as m_pg,
            ):
                m_mem.filter.return_value.exists.return_value = True
                m_rpm.for_tenant.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                    False
                )
                m_pg.for_tenant.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                    False
                )
                scoped_res = require_linkable_research_project(
                    tenant_id=tid,
                    project_id=proj_id,
                    scope=scope_c1,
                    lock_for_update=False,
                )
                assert scoped_res.project_code == "PRJ-SEL-1"

        # 3. list_linkable_research_projects fail-closed empty scopes & filters
        with patch("apps.researchops.selectors.ResearchProject.objects") as m_rp:
            empty_dept_scope = _make_scope(
                scope_level=ScopeLevel.DEPARTMENT,
                tenant_id=tid,
                membership_id=other_id,
                campus_ids=[str(c1)],
                department_ids=[],
            )
            assert (
                list_linkable_research_projects(tenant_id=tid, scope=empty_dept_scope)
                == ()
            )
            assert (
                list_linkable_research_projects(tenant_id=tid, scope=scope_empty_campus)
                == ()
            )

            qs_mock = MagicMock()
            qs_mock.filter.return_value = qs_mock
            qs_mock.only.return_value.order_by.return_value = [proj_active]
            m_rp.for_tenant.return_value.filter.return_value = qs_mock
            with (
                patch("apps.researchops.selectors.Membership.objects") as m_mem,
                patch("apps.researchops.selectors.ResearchProjectMember.objects"),
                patch("apps.researchops.selectors.ProjectGuide.objects"),
                patch("apps.researchops.selectors.FacultyProfile.objects") as m_fp,
                patch("apps.researchops.selectors.Role.objects") as m_role,
                patch("apps.researchops.selectors.MembershipRole.objects") as m_mrole,
            ):
                m_mem.filter.return_value.exists.return_value = True
                m_fp.for_tenant.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                    True
                )
                m_role.filter.return_value.values_list.return_value = [generate_uuid7()]
                m_mrole.filter.return_value.exists.return_value = True
                items = list_linkable_research_projects(
                    tenant_id=tid,
                    scope=scope_c1,
                    campus_id=c1,
                    department_id=d1,
                )
                assert len(items) == 1
                assert items[0].id == proj_id

        # 4. get_research_project_stakeholder_membership_ids fail-closed + dedup
        assert (
            get_research_project_stakeholder_membership_ids(
                tenant_id=tid, project_ids=["", "not-a-uuid"]
            )
            == {}
        )
        with (
            patch("apps.researchops.selectors.ResearchProject.objects") as m_rp,
            patch("apps.researchops.selectors.ProjectGuide.objects") as m_pg,
            patch("apps.researchops.selectors.Membership.objects") as m_mem,
        ):
            m_rp.for_tenant.return_value.filter.return_value.only.return_value = []
            assert (
                get_research_project_stakeholder_membership_ids(
                    tenant_id=tid, project_ids=[proj_id]
                )
                == {}
            )

            m_rp.for_tenant.return_value.filter.return_value.only.return_value = [
                SimpleNamespace(id=proj_id, principal_investigator_id=pi_id)
            ]
            m_pg.for_tenant.return_value.filter.return_value.order_by.return_value.only.return_value = [  # noqa: E501
                SimpleNamespace(
                    research_project_id=proj_id, guide_membership_id=guide_id
                ),
                SimpleNamespace(
                    research_project_id=proj_id, guide_membership_id=guide_id
                ),
                SimpleNamespace(
                    research_project_id=proj_id, guide_membership_id=other_id
                ),
            ]
            # Only pi_id and guide_id are ACTIVE; other_id is inactive and excluded
            m_mem.filter.return_value.values_list.return_value = [pi_id, guide_id]
            stakeholders = get_research_project_stakeholder_membership_ids(
                tenant_id=tid, project_ids=[str(proj_id), proj_id]
            )
            assert list(stakeholders.keys()) == [proj_id]
            assert stakeholders[proj_id].principal_investigator_id == pi_id
            assert stakeholders[proj_id].guide_membership_ids == (guide_id,)
