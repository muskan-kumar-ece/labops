"""Offline unit, service, serializer, security, Beat sweep & API tests for M6.4."""

from __future__ import annotations

import io
import json
import uuid
from contextlib import ExitStack
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.conf import settings
from django.urls import resolve
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    UnsupportedFileTypeError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.quotas import SubscriptionAccessState
from apps.core.tenancy import tenant_context
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.documents.services import (
    DocumentAuthorizationContext,
    confirm_uploaded_document,
)
from apps.industryops.enums import (
    CompanyStatus,
    InternshipApplicationStatus,
    InternshipOpportunityStatus,
    StudentInternshipStatus,
)
from apps.industryops.exceptions import (
    DuplicateResourceError,
    GovernanceBlockerError,
    InvalidStateTransitionError,
)
from apps.industryops.models import (
    Company,
    InternshipApplication,
    InternshipOpportunity,
    MouAgreement,
    StudentInternship,
)
from apps.industryops.selectors import (
    enrich_internship_applications,
    enrich_internship_opportunities,
    enrich_student_internships,
    list_industryops_students_queryset,
    list_internship_applications_queryset,
    list_internship_opportunities_queryset,
    list_student_internships_queryset,
)
from apps.industryops.serializers import (
    IndustryOpsStudentSelectorSerializer,
    InternshipApplicationCreateSerializer,
    InternshipCertificateUploadUrlRequestSerializer,
    InternshipOpportunityCreateSerializer,
    StudentInternshipCreateSerializer,
)
from apps.industryops.services import (
    INTERNSHIP_DOCUMENT_MANAGE_PERMISSIONS,
    INTERNSHIP_MANAGE_PERMISSIONS,
    assert_gov024_internship_onboarding_cleared,
    assert_internship_application_in_scope,
    assert_internship_opportunity_in_scope,
    assert_pdf_only_upload_metadata,
    assert_student_internship_in_scope,
    authorize_industryops_document_access,
    create_internship_application,
    create_internship_certificate_download_url,
    create_internship_certificate_upload_url,
    create_internship_opportunity,
    create_student_internship,
    filter_internship_applications_by_scope,
    filter_internship_opportunities_by_scope,
    filter_student_internships_by_scope,
    internship_deadline_idempotency_key,
    resolve_and_validate_internship_department,
    run_daily_internship_deadline_sweep,
    update_internship_application,
    update_internship_opportunity,
    update_student_internship,
    validate_internship_certificate_pdf_for_linking,
)
from apps.industryops.services.documents import (
    _collect_linked_internship_certificate_records,
)
from apps.industryops.services.internships import (
    _create_internship_application_unlocked,
    _create_student_internship_unlocked,
    _sweep_tenant_internship_deadlines,
    _update_internship_application_unlocked,
    _update_student_internship_unlocked,
    resolve_internship_deadline_recipients,
)
from apps.industryops.tasks import run_daily_internship_deadline_sweep_task
from apps.industryops.views import (
    IndustryOpsStudentSelectorView,
    InternshipApplicationDetailView,
    InternshipApplicationListCreateView,
    InternshipOpportunityDetailView,
    InternshipOpportunityListCreateView,
    StudentInternshipCertificateDownloadUrlView,
    StudentInternshipCertificateUploadUrlView,
    StudentInternshipDetailView,
    StudentInternshipListCreateView,
)
from apps.notifications.models import NotificationCategory
from apps.notifications.services import _format_event_copy, categorize_event_type
from apps.organizations.models import MembershipStatus, ScopeLevel
from apps.permissions.catalog import DEFAULT_ROLE_DEFINITIONS
from apps.permissions.evaluator import EvaluatedRBAC, ScopeResolver
from apps.researchops.enums import StudentProfileStatus
from apps.researchops.selectors import (
    get_student_profile_for_industryops,
    list_student_profiles_for_industryops_queryset,
)


def _make_scope(
    *,
    scope_level: str = ScopeLevel.TENANT,
    tenant_id: uuid.UUID | None = None,
    membership_id: uuid.UUID | None = None,
    campus_ids: tuple[str, ...] = (),
    department_ids: tuple[str, ...] = (),
) -> ScopeResolver:
    mid = membership_id or generate_uuid7()
    mem = SimpleNamespace(
        id=mid,
        tenant_id=tenant_id or generate_uuid7(),
        scope_level=scope_level,
        primary_campus_id=uuid.UUID(campus_ids[0]) if campus_ids else None,
        primary_department_id=uuid.UUID(department_ids[0]) if department_ids else None,
        scoped_campus_ids=list(campus_ids),
        scoped_department_ids=list(department_ids),
    )
    return ScopeResolver(cast(Any, mem))


def _mock_tenant_ctx(tid: uuid.UUID) -> ExitStack:
    mock_conn = MagicMock()
    mock_conn.vendor = "postgresql"
    mock_conn.get_autocommit.return_value = True
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    stack = ExitStack()
    stack.enter_context(patch("apps.core.tenancy.connection", mock_conn))
    stack.enter_context(patch("apps.core.tenancy.transaction.atomic"))
    stack.enter_context(patch("django.db.connections", new=MagicMock()))
    stack.enter_context(
        patch("apps.industryops.services.internships.transaction.atomic")
    )
    stack.enter_context(patch("apps.industryops.services.documents.transaction.atomic"))
    stack.enter_context(patch("apps.documents.services.transaction.atomic"))
    stack.enter_context(tenant_context(tid))
    return stack


def _bind_req(
    drf_req: Any,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    member_id: uuid.UUID,
    permissions: frozenset[str],
    scope: ScopeResolver,
) -> Any:
    raw = drf_req._request
    bind_verified_request_context(
        raw,
        tenant_id=tenant_id,
        user=SimpleNamespace(
            id=user_id,
            pk=user_id,
            is_authenticated=True,
            status=UserStatus.ACTIVE,
            is_platform_admin=False,
            mfa_enabled=True,
        ),
        session=SimpleNamespace(id=generate_uuid7(), mfa_verified_at=datetime.now(UTC)),
        membership=scope.membership,
        mfa_verified=True,
    )
    drf_req.labops_rbac = EvaluatedRBAC(
        roles=("placement_officer",),
        permissions=permissions,
        requires_mfa=False,
    )
    drf_req.labops_scope = scope
    drf_req.labops_membership = scope.membership
    return drf_req


def _mk_pdf_record(
    *,
    tenant_id: uuid.UUID,
    file_id: uuid.UUID | None = None,
    resource_type: str = "student_internship",
    filename: str = "completion_cert.pdf",
    mime_type: str = "application/pdf",
    upload_status: str = FileUploadStatus.AVAILABLE,
    scan_status: str = FileScanStatus.SKIPPED,
    uploaded_by: uuid.UUID | None = None,
    size_bytes: int = 2048,
) -> FileRecord:
    return FileRecord(
        id=file_id or generate_uuid7(),
        tenant_id=tenant_id,
        module=DocumentModule.INDUSTRYOPS,
        s3_key=f"tenants/{tenant_id}/industryops/{resource_type}/{filename}",
        original_filename=filename,
        mime_type=mime_type,
        size_bytes=size_bytes,
        upload_status=upload_status,
        scan_status=scan_status,
        uploaded_by_membership_id=uploaded_by or generate_uuid7(),
    )


def test_m64_openapi_routes_enums_beat_and_custom_auth_integrity() -> None:
    """Verify routes, OpenAPI enums, Beat routing, default OFFERED & zero Keycloak."""
    status_field = StudentInternship._meta.get_field("status")
    assert getattr(status_field, "default", None) == StudentInternshipStatus.OFFERED

    oid = uuid.uuid4()
    aid = uuid.uuid4()
    sid = uuid.uuid4()
    route_names = {
        "/api/v1/industryops/students/": IndustryOpsStudentSelectorView,
        "/api/v1/industryops/internships/": InternshipOpportunityListCreateView,
        f"/api/v1/industryops/internships/{oid}/": InternshipOpportunityDetailView,
        "/api/v1/industryops/internship-applications/": (
            InternshipApplicationListCreateView
        ),
        f"/api/v1/industryops/internship-applications/{aid}/": (
            InternshipApplicationDetailView
        ),
        "/api/v1/industryops/student-internships/": StudentInternshipListCreateView,
        f"/api/v1/industryops/student-internships/{sid}/": StudentInternshipDetailView,
        f"/api/v1/industryops/student-internships/{sid}/certificate/upload-url/": (
            StudentInternshipCertificateUploadUrlView
        ),
        f"/api/v1/industryops/student-internships/{sid}/certificate/download-url/": (
            StudentInternshipCertificateDownloadUrlView
        ),
    }
    for path, view_cls in route_names.items():
        match = resolve(path)
        assert getattr(match.func, "view_class", None) is view_cls

    overrides = settings.SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]
    for enum_key in (
        "InternshipSourceChannelEnum",
        "InternshipOpportunityStatusEnum",
        "InternshipApplicationStatusEnum",
        "StudentInternshipStatusEnum",
    ):
        assert enum_key in overrides

    assert settings.CELERY_TASK_ROUTES[
        "industryops.run_daily_internship_deadline_sweep"
    ] == {"queue": "scheduled"}
    assert settings.CELERY_BEAT_SCHEDULE["industryops-daily-internship-deadlines"][
        "task"
    ] == ("industryops.run_daily_internship_deadline_sweep")
    assert settings.CELERY_BEAT_SCHEDULE["industryops-daily-internship-deadlines"][
        "options"
    ] == {"queue": "scheduled"}
    assert run_daily_internship_deadline_sweep_task.queue == "scheduled"

    openapi_path = Path(settings.BASE_DIR) / "schema" / "openapi-v1.yaml"
    schema = yaml.safe_load(openapi_path.read_text(encoding="utf-8"))
    for p in (
        "/api/v1/industryops/students/",
        "/api/v1/industryops/internships/",
        "/api/v1/industryops/internship-applications/",
        "/api/v1/industryops/student-internships/",
        "/api/v1/industryops/student-internships/{internship_id}/certificate/upload-url/",
        "/api/v1/industryops/student-internships/{internship_id}/certificate/download-url/",
    ):
        assert p in schema["paths"]

    # Confirm custom Django auth stays intact with zero Keycloak or OIDC modules.
    assert settings.AUTH_USER_MODEL == "accounts.User"
    assert (
        settings.REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"][0]
        == "apps.organizations.auth.LabOpsCookieJWTAuthentication"
    )
    backend_root = Path(settings.BASE_DIR)
    for py_file in list((backend_root / "apps").rglob("*.py")) + list(
        (backend_root / "config").rglob("*.py")
    ):
        assert "keycloak" not in py_file.read_text(encoding="utf-8").lower()


def test_m64_gov024_fail_closed_gate_and_prohibited_fields() -> None:
    """Verify GOV-024 blocks nomination/onboarding fail-closed even for officers."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, membership_id=mid)

    with pytest.raises(GovernanceBlockerError) as exc_info:
        assert_gov024_internship_onboarding_cleared(
            operation_label="Student nomination"
        )
    assert exc_info.value.status_code == 403
    assert exc_info.value.error_code == "GOVERNANCE_POLICY_PENDING"

    with ExitStack() as stack:
        stack.enter_context(_mock_tenant_ctx(tid))
        stack.enter_context(
            patch(
                "apps.industryops.services.access.resolve_subscription_state",
                return_value=SubscriptionAccessState(
                    status="ACTIVE",
                    is_write_restricted=False,
                    grace_period_days=15,
                    expires_at=None,
                    grace_ends_at=None,
                ),
            )
        )
        with pytest.raises(GovernanceBlockerError):
            create_internship_application(
                tenant_id=tid,
                opportunity_id=generate_uuid7(),
                student_profile_id=generate_uuid7(),
                recorded_by_membership_id=mid,
                scope=scope,
                caller_permissions=frozenset(INTERNSHIP_MANAGE_PERMISSIONS),
                actor_user_id=uid,
            )
        with pytest.raises(GovernanceBlockerError):
            update_internship_application(
                tenant_id=tid,
                application_id=generate_uuid7(),
                scope=scope,
                caller_permissions=frozenset(INTERNSHIP_MANAGE_PERMISSIONS),
                actor_user_id=uid,
                actor_membership_id=mid,
                status=InternshipApplicationStatus.SHORTLISTED,
            )
        with pytest.raises(GovernanceBlockerError):
            create_student_internship(
                tenant_id=tid,
                student_profile_id=generate_uuid7(),
                company_id=generate_uuid7(),
                role_title="Software Intern",
                start_date=date(2026, 6, 1),
                scope=scope,
                caller_permissions=frozenset(INTERNSHIP_MANAGE_PERMISSIONS),
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(GovernanceBlockerError):
            update_student_internship(
                tenant_id=tid,
                internship_id=generate_uuid7(),
                scope=scope,
                caller_permissions=frozenset(INTERNSHIP_MANAGE_PERMISSIONS),
                actor_user_id=uid,
                actor_membership_id=mid,
                status=StudentInternshipStatus.IN_PROGRESS,
            )

    # Prohibited age/DOB/checkbox/contact fields rejected 400 at serializer layer.
    for bad_key in (
        "email",
        "phone",
        "dob",
        "date_of_birth",
        "age",
        "is_minor",
        "age_verified",
        "adult_eligibility_confirmed",
        "minor_consent",
        "aadhaar",
        "home_address",
    ):
        s_app = InternshipApplicationCreateSerializer(
            data={
                "opportunity_id": str(generate_uuid7()),
                "student_profile_id": str(generate_uuid7()),
                bad_key: "invalid",
            }
        )
        assert not s_app.is_valid()
        assert bad_key in s_app.errors

        s_place = StudentInternshipCreateSerializer(
            data={
                "student_profile_id": str(generate_uuid7()),
                "company_id": str(generate_uuid7()),
                "role_title": "Intern",
                "start_date": "2026-06-01",
                bad_key: "invalid",
            }
        )
        assert not s_place.is_valid()
        assert bad_key in s_place.errors


def test_m64_serializers_strict_validations_and_selector_nine_fields() -> None:
    """Verify serializer validation, strict OFFERED create, and 9-field selector."""
    expected_fields = {
        "id",
        "roll_number",
        "full_name",
        "campus_id",
        "department_id",
        "program",
        "current_semester",
        "graduation_year",
        "status",
    }
    assert set(IndustryOpsStudentSelectorSerializer().fields.keys()) == expected_fields

    s_opp = InternshipOpportunityCreateSerializer(
        data={
            "company_id": str(generate_uuid7()),
            "title": "   ",
            "openings_count": 0,
            "status": InternshipOpportunityStatus.FILLED,
        }
    )
    assert not s_opp.is_valid()
    assert "title" in s_opp.errors
    assert "openings_count" in s_opp.errors
    assert "status" in s_opp.errors

    s_opp_float = InternshipOpportunityCreateSerializer(
        data={
            "company_id": str(generate_uuid7()),
            "title": "Embedded Intern",
            "openings_count": True,
            "stipend_paise": 1250.75,
        }
    )
    assert not s_opp_float.is_valid()

    s_place_bad_status = StudentInternshipCreateSerializer(
        data={
            "student_profile_id": str(generate_uuid7()),
            "company_id": str(generate_uuid7()),
            "role_title": "QA Intern",
            "start_date": "2026-06-01",
            "status": StudentInternshipStatus.IN_PROGRESS,
        }
    )
    assert not s_place_bad_status.is_valid()
    assert "status" in s_place_bad_status.errors

    s_place_bad_dates = StudentInternshipCreateSerializer(
        data={
            "student_profile_id": str(generate_uuid7()),
            "company_id": str(generate_uuid7()),
            "role_title": "QA Intern",
            "start_date": "2026-06-15",
            "end_date": "2026-06-01",
        }
    )
    assert not s_place_bad_dates.is_valid()
    assert "end_date" in s_place_bad_dates.errors

    cert_req = InternshipCertificateUploadUrlRequestSerializer(
        data={
            "original_filename": "cert.pdf",
            "mime_type": "application/pdf",
            "size_bytes": 100,
        }
    )
    assert cert_req.is_valid()


def test_m64_student_selector_rbac_scope_and_withdrawn_exclusion() -> None:
    """Verify M6-PO-06/D-03 selector allows IRO/PO and denies faculty/OWNED_ONLY."""
    tid = generate_uuid7()
    camp_a = generate_uuid7()
    dept_a = generate_uuid7()
    sid = generate_uuid7()
    iro_perms = next(
        frozenset(r.permission_codes)
        for r in DEFAULT_ROLE_DEFINITIONS
        if r.slug == "industry_relations_officer"
    )
    faculty_perms = next(
        frozenset(r.permission_codes)
        for r in DEFAULT_ROLE_DEFINITIONS
        if r.slug == "faculty_member"
    )
    auditor_perms = next(
        frozenset(r.permission_codes)
        for r in DEFAULT_ROLE_DEFINITIONS
        if r.slug == "auditor"
    )
    assert "researchops.students.manage" not in iro_perms
    assert "industryops.internships.manage" in iro_perms
    assert "industryops.internships.manage" not in faculty_perms
    assert "industryops.internships.manage" not in auditor_perms

    with _mock_tenant_ctx(tid):
        # IRO without researchops.students.manage succeeds on IndustryOps selector
        fake_qs = MagicMock()
        fake_qs.exclude.return_value = fake_qs
        fake_qs.only.return_value = fake_qs
        fake_qs.filter.return_value = fake_qs
        fake_qs.order_by.return_value = fake_qs
        with patch("apps.researchops.selectors.StudentProfile.objects") as mock_mgr:
            mock_mgr.for_tenant.return_value = fake_qs
            qs = list_industryops_students_queryset(
                tenant_id=tid,
                scope=_make_scope(scope_level=ScopeLevel.TENANT),
                caller_permissions=iro_perms,
                search="Priya",
            )
            assert qs is fake_qs
            mock_mgr.for_tenant.assert_called_once_with(tid)
            fake_qs.exclude.assert_called_once_with(
                status=StudentProfileStatus.WITHDRAWN
            )
            only_args = fake_qs.only.call_args.args
            assert set(only_args) == {
                "id",
                "roll_number",
                "full_name",
                "campus_id",
                "department_id",
                "program",
                "current_semester",
                "graduation_year",
                "status",
            }

        # Faculty, auditor & OWNED_ONLY are denied 403
        for denied_perms in (faculty_perms, auditor_perms):
            with pytest.raises(PermissionDeniedDomainError):
                list_industryops_students_queryset(
                    tenant_id=tid,
                    scope=_make_scope(scope_level=ScopeLevel.TENANT),
                    caller_permissions=denied_perms,
                )
        with pytest.raises(PermissionDeniedDomainError):
            list_industryops_students_queryset(
                tenant_id=tid,
                scope=_make_scope(scope_level=ScopeLevel.OWNED_ONLY),
                caller_permissions=iro_perms,
            )

        with pytest.raises(ValidationDomainError):
            list_student_profiles_for_industryops_queryset(
                tenant_id=tid,
                scope=_make_scope(scope_level=ScopeLevel.TENANT),
                status="WITHDRAWN",
            )

        # WITHDRAWN student rejected 400 on direct lookup
        withdrawn_row = SimpleNamespace(
            id=sid,
            roll_number="21CS009",
            full_name="Withdrawn Student",
            campus_id=camp_a,
            department_id=dept_a,
            program="BTech",
            current_semester=6,
            graduation_year=2026,
            status=StudentProfileStatus.WITHDRAWN,
        )
        qs_single = MagicMock()
        qs_single.filter.return_value = qs_single
        qs_single.only.return_value = qs_single
        qs_single.first.return_value = withdrawn_row
        with patch("apps.researchops.selectors.StudentProfile.objects") as mock_mgr:
            mock_mgr.for_tenant.return_value = qs_single
            with pytest.raises(ValidationDomainError):
                get_student_profile_for_industryops(
                    tenant_id=tid,
                    student_profile_id=sid,
                    scope=_make_scope(
                        scope_level=ScopeLevel.DEPARTMENT,
                        campus_ids=(str(camp_a),),
                        department_ids=(str(dept_a),),
                    ),
                    allow_withdrawn=False,
                )


def test_m64_opportunity_strict_scope_rules_m6po08c() -> None:
    """Verify TENANT/CAMPUS/DEPARTMENT/OWNED_ONLY=403 scope resolution."""
    tid = generate_uuid7()
    camp_a = generate_uuid7()
    camp_b = generate_uuid7()
    dept_a = generate_uuid7()
    dept_b = generate_uuid7()

    opp_null = InternshipOpportunity(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=generate_uuid7(),
        department_id=None,
        title="Institution Wide Opening",
        created_by_membership_id=generate_uuid7(),
    )
    opp_dept_a = InternshipOpportunity(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=generate_uuid7(),
        department_id=dept_a,
        title="Dept A Opening",
        created_by_membership_id=generate_uuid7(),
    )

    with _mock_tenant_ctx(tid):
        # OWNED_ONLY always fails closed 403
        owned_scope = _make_scope(
            scope_level=ScopeLevel.OWNED_ONLY,
            membership_id=opp_dept_a.created_by_membership_id,
            campus_ids=(str(camp_a),),
            department_ids=(str(dept_a),),
        )
        with pytest.raises(PermissionDeniedDomainError):
            filter_internship_opportunities_by_scope(
                tenant_id=tid,
                queryset=MagicMock(),
                scope=owned_scope,
            )
        with pytest.raises(PermissionDeniedDomainError):
            assert_internship_opportunity_in_scope(
                tenant_id=tid,
                opportunity=opp_dept_a,
                scope=owned_scope,
            )

        # CAMPUS resolves Department.campus_id and excludes NULL department_id
        campus_b_scope = _make_scope(
            scope_level=ScopeLevel.CAMPUS, campus_ids=(str(camp_b),)
        )
        campus_a_scope = _make_scope(
            scope_level=ScopeLevel.CAMPUS, campus_ids=(str(camp_a),)
        )
        with patch(
            "apps.industryops.services.access._opportunity_department_campus_map",
            return_value={dept_a: camp_a, dept_b: camp_b},
        ):
            assert_internship_opportunity_in_scope(
                tenant_id=tid, opportunity=opp_dept_a, scope=campus_a_scope
            )
            with pytest.raises(PermissionDeniedDomainError):
                assert_internship_opportunity_in_scope(
                    tenant_id=tid, opportunity=opp_null, scope=campus_a_scope
                )
            with pytest.raises(PermissionDeniedDomainError):
                assert_internship_opportunity_in_scope(
                    tenant_id=tid, opportunity=opp_dept_a, scope=campus_b_scope
                )

        # DEPARTMENT excludes NULL & other depts; TENANT accesses all
        dept_b_scope = _make_scope(
            scope_level=ScopeLevel.DEPARTMENT,
            campus_ids=(str(camp_b),),
            department_ids=(str(dept_b),),
        )
        with pytest.raises(PermissionDeniedDomainError):
            assert_internship_opportunity_in_scope(
                tenant_id=tid, opportunity=opp_null, scope=dept_b_scope
            )
        assert_internship_opportunity_in_scope(
            tenant_id=tid,
            opportunity=opp_null,
            scope=_make_scope(scope_level=ScopeLevel.TENANT),
        )


def test_m64_certificate_security_pdf_quarantine_and_shared_download_fix() -> None:
    """Verify WP-2 PDF content/structure quarantine and shared download closure."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    intern_id = generate_uuid7()
    comp_id = generate_uuid7()
    student_id = generate_uuid7()
    camp_a = generate_uuid7()
    dept_a = generate_uuid7()

    # Parameterized PDF metadata message distinguishes MoU vs certificate cleanly
    with pytest.raises(UnsupportedFileTypeError) as mou_err:
        assert_pdf_only_upload_metadata(
            original_filename="agreement.png", mime_type="image/png"
        )
    assert "Signed MoU agreements" in mou_err.value.detail

    with pytest.raises(UnsupportedFileTypeError) as cert_err:
        assert_pdf_only_upload_metadata(
            original_filename="cert.docx",
            mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            document_label="Internship completion certificates",
        )
    assert "Internship completion certificates" in cert_err.value.detail

    tenant_intern_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    linked_internship = StudentInternship(
        id=intern_id,
        tenant_id=tid,
        student_profile_id=student_id,
        company_id=comp_id,
        role_title="Cloud Intern",
        start_date=date(2026, 6, 1),
        status=StudentInternshipStatus.COMPLETED,
    )
    cert_rec = _mk_pdf_record(
        tenant_id=tid, resource_type="student_internship", uploaded_by=mid
    )
    linked_internship.certificate_file_id = cert_rec.id

    with _mock_tenant_ctx(tid):
        # 1. TENANT companies.view / auditor cannot download cert via /documents/
        with (
            patch(
                "apps.industryops.services.documents._collect_linked_sow_project_ids",
                return_value=(False, []),
            ),
            patch(
                "apps.industryops.services.documents._collect_linked_mou_records",
                return_value=(False, []),
            ),
            patch(
                "apps.industryops.services.documents._collect_linked_internship_certificate_records",
                return_value=(True, [linked_internship]),
            ),
        ):
            for unauthorized_perms in (
                frozenset({"industryops.companies.view"}),
                frozenset({"industryops.visits.manage", "industryops.companies.view"}),
                frozenset({"industryops.mous.manage", "industryops.companies.view"}),
            ):
                with pytest.raises(PermissionDeniedDomainError):
                    authorize_industryops_document_access(
                        DocumentAuthorizationContext(
                            tenant_id=tid,
                            module=DocumentModule.INDUSTRYOPS,
                            caller_membership_id=mid,
                            caller_scope=tenant_intern_scope,
                            write=False,
                            file_record=cert_rec,
                            caller_permissions=unauthorized_perms,
                        )
                    )
            # OWNED_ONLY even with .internships.manage is denied 403
            with pytest.raises(PermissionDeniedDomainError):
                authorize_industryops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.INDUSTRYOPS,
                        caller_membership_id=mid,
                        caller_scope=_make_scope(
                            scope_level=ScopeLevel.OWNED_ONLY,
                            tenant_id=tid,
                            membership_id=mid,
                        ),
                        write=False,
                        file_record=cert_rec,
                        caller_permissions=frozenset(
                            INTERNSHIP_DOCUMENT_MANAGE_PERMISSIONS
                        ),
                    )
                )
            # Authorized in-scope .internships.manage succeeds
            authorize_industryops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.INDUSTRYOPS,
                    caller_membership_id=mid,
                    caller_scope=tenant_intern_scope,
                    write=False,
                    file_record=cert_rec,
                    caller_permissions=frozenset(
                        INTERNSHIP_DOCUMENT_MANAGE_PERMISSIONS
                    ),
                )
            )

        # 2. Target existence check fails 404 on write when resource_id is bogus
        with patch(
            "apps.industryops.services.access.StudentInternship.objects"
        ) as mock_si:
            mock_qs = MagicMock()
            mock_qs.filter.return_value = mock_qs
            mock_qs.first.return_value = None
            mock_si.for_tenant.return_value = mock_qs
            with pytest.raises(ResourceNotFoundDomainError):
                authorize_industryops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.INDUSTRYOPS,
                        caller_membership_id=mid,
                        caller_scope=tenant_intern_scope,
                        write=True,
                        resource_type="student_internship",
                        resource_id=generate_uuid7(),
                        original_filename="cert.pdf",
                        mime_type="application/pdf",
                        caller_permissions=frozenset(INTERNSHIP_MANAGE_PERMISSIONS),
                    )
                )

        # 3. confirm_uploaded_document enables require_complete_pdf=True for certs,
        # rejecting spoofed ContentType, renamed EXE, missing %%EOF & truncated size!
        for label, bad_bytes, head_ctype, head_len in [
            (
                "spoofed_ctype",
                b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n",
                "image/png",
                None,
            ),
            ("renamed_exe", b"MZ\x90\x00not_a_pdf", "application/pdf", None),
            (
                "missing_eof",
                b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n",
                "application/pdf",
                None,
            ),
            (
                "truncated_stream",
                b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n",
                "application/pdf",
                4096,
            ),
        ]:
            pending_cert = _mk_pdf_record(
                tenant_id=tid,
                resource_type="certificate",
                uploaded_by=mid,
                upload_status=FileUploadStatus.PENDING_UPLOAD,
                scan_status=FileScanStatus.PENDING,
            )
            fake_s3 = SimpleNamespace(
                head_object=lambda Bucket, Key, b=bad_bytes, c=head_ctype, h=head_len: {
                    "ContentLength": h if h is not None else len(b),
                    "ContentType": c,
                    "ETag": '"etag-1"',
                },
                get_object=lambda Bucket, Key, b=bad_bytes: {
                    "Body": io.BytesIO(b),
                    "ETag": '"etag-1"',
                },
            )
            q_mock = MagicMock()
            with ExitStack() as s:
                s.enter_context(_mock_tenant_ctx(tid))
                s.enter_context(
                    patch(
                        "apps.documents.services.resolve_subscription_state",
                        return_value=SubscriptionAccessState(
                            status="ACTIVE",
                            is_write_restricted=False,
                            grace_period_days=15,
                            expires_at=None,
                            grace_ends_at=None,
                        ),
                    )
                )
                s.enter_context(
                    patch("apps.documents.services.FileRecord.objects.filter")
                ).return_value.first.return_value = pending_cert
                s.enter_context(
                    patch(
                        "apps.documents.services._require_configured_s3",
                        return_value=(fake_s3, "labops-bucket"),
                    )
                )
                s.enter_context(
                    patch(
                        "apps.industryops.services.access.StudentInternship.objects.for_tenant"
                    )
                )
                s.enter_context(
                    patch(
                        "apps.researchops.selectors.map_student_profiles_scope_info_for_industryops",
                        return_value={student_id: (camp_a, dept_a)},
                    )
                )
                quarantine = s.enter_context(
                    patch(
                        "apps.documents.services._quarantine_record", side_effect=q_mock
                    )
                )
                with pytest.raises(UnsupportedFileTypeError, match=".*"):
                    confirm_uploaded_document(
                        tenant_id=tid,
                        file_record_id=pending_cert.id,
                        caller_permissions=frozenset(INTERNSHIP_MANAGE_PERMISSIONS),
                        caller_membership_id=mid,
                        caller_scope=tenant_intern_scope,
                        actor_user_id=uid,
                    )
                assert quarantine.called, f"Expected quarantine for {label}"
                assert (
                    quarantine.call_args.kwargs["scan_status"]
                    == FileScanStatus.INFECTED
                )

        # 4. Quarantined cert rejected 403 on link validation
        quarantined_rec = _mk_pdf_record(
            tenant_id=tid,
            upload_status=FileUploadStatus.QUARANTINED,
            scan_status=FileScanStatus.INFECTED,
        )
        with patch("apps.industryops.services.documents.FileRecord.objects") as mock_fr:
            mq = MagicMock()
            mq.select_for_update.return_value = mq
            mq.filter.return_value = mq
            mq.first.return_value = quarantined_rec
            mock_fr.for_tenant.return_value = mq
            with pytest.raises(LabOpsAPIError) as q_err:
                validate_internship_certificate_pdf_for_linking(
                    tenant_id=tid,
                    file_record_id=quarantined_rec.id,
                    scope=tenant_intern_scope,
                    caller_membership_id=mid,
                )
            assert q_err.value.status_code == 403
            assert q_err.value.error_code == "DOCUMENT_QUARANTINED"


def test_m64_unlocked_lifecycle_capacity_ppo_and_uuid_audit_invariants() -> None:
    """Post-clearance isolated tests verifying M6-PO-08-D & M6-PO-06 invariants."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    comp_id = generate_uuid7()
    opp_id = generate_uuid7()
    app_id = generate_uuid7()
    intern_id = generate_uuid7()
    student_id = generate_uuid7()
    camp_a = generate_uuid7()
    dept_a = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, membership_id=mid)

    inactive_comp = Company(
        id=comp_id,
        tenant_id=tid,
        name="Paused Tech",
        status=CompanyStatus.INACTIVE,
    )
    active_comp = Company(
        id=comp_id,
        tenant_id=tid,
        name="Active Robotics",
        status=CompanyStatus.ACTIVE,
    )
    open_opp = InternshipOpportunity(
        id=opp_id,
        tenant_id=tid,
        company_id=comp_id,
        department_id=dept_a,
        title="Systems Intern",
        openings_count=1,
        status=InternshipOpportunityStatus.OPEN,
        created_by_membership_id=mid,
        updated_at=datetime.now(UTC),
    )

    with ExitStack() as stack:
        stack.enter_context(_mock_tenant_ctx(tid))
        stack.enter_context(
            patch(
                "apps.industryops.services.access.resolve_subscription_state",
                return_value=SubscriptionAccessState(
                    status="ACTIVE",
                    is_write_restricted=False,
                    grace_period_days=15,
                    expires_at=None,
                    grace_ends_at=None,
                ),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.internships.require_active_membership",
                return_value=SimpleNamespace(id=mid, status=MembershipStatus.ACTIVE),
            )
        )

        # INACTIVE company rejected 400 on opportunity creation
        with (
            patch(
                "apps.industryops.services.internships.get_company_for_scope",
                return_value=inactive_comp,
            ),
            pytest.raises(ValidationDomainError, match="INACTIVE"),
        ):
            create_internship_opportunity(
                tenant_id=tid,
                company_id=comp_id,
                title="Rejected Opening",
                created_by_membership_id=mid,
                scope=scope,
                caller_permissions=frozenset(INTERNSHIP_MANAGE_PERMISSIONS),
                actor_user_id=uid,
            )

        # Selection promotes SHORTLISTED -> SELECTED and marks OPEN -> FILLED
        # without auto-creating StudentInternship!
        shortlisted_app = InternshipApplication(
            id=app_id,
            tenant_id=tid,
            opportunity_id=opp_id,
            student_profile_id=student_id,
            status=InternshipApplicationStatus.SHORTLISTED,
            recorded_by_membership_id=mid,
            updated_at=datetime.now(UTC),
        )
        audit_mock = stack.enter_context(
            patch("apps.industryops.services.internships.AuditService.log_tenant_event")
        )
        with (
            patch(
                "apps.industryops.services.internships.get_internship_application_for_scope",
                return_value=shortlisted_app,
            ),
            patch(
                "apps.industryops.services.internships.get_internship_opportunity_for_scope",
                return_value=open_opp,
            ),
            patch("apps.industryops.services.internships.Company.objects") as comp_mgr,
            patch(
                "apps.industryops.services.internships.get_student_profile_for_industryops",
                return_value=SimpleNamespace(
                    id=student_id,
                    campus_id=camp_a,
                    department_id=dept_a,
                    status=StudentProfileStatus.ACTIVE,
                ),
            ),
            patch(
                "apps.industryops.services.internships._count_occupied_openings_locked",
                return_value=0,
            ),
            patch.object(InternshipApplication, "save"),
            patch.object(InternshipOpportunity, "save"),
            patch.object(StudentInternship, "save") as si_save,
        ):
            comp_mgr.for_tenant.return_value.filter.return_value.first.return_value = (
                active_comp
            )
            updated_app = _update_internship_application_unlocked(
                tenant_id=tid,
                application_id=app_id,
                scope=scope,
                caller_permissions=frozenset(INTERNSHIP_MANAGE_PERMISSIONS),
                actor_user_id=uid,
                actor_membership_id=mid,
                status=InternshipApplicationStatus.SELECTED,
            )
            assert updated_app.status == InternshipApplicationStatus.SELECTED
            assert open_opp.status == InternshipOpportunityStatus.FILLED
            si_save.assert_not_called()
            changes_arg = audit_mock.call_args.kwargs["changes"]
            assert changes_arg["student_profile_id"] == str(student_id)
            assert "full_name" not in json.dumps(changes_arg)
            assert "roll_number" not in json.dumps(changes_arg)

        # Over-capacity selection raises InvalidStateTransitionError (409)
        open_opp_full = InternshipOpportunity(
            id=opp_id,
            tenant_id=tid,
            company_id=comp_id,
            department_id=dept_a,
            title="Systems Intern",
            openings_count=1,
            status=InternshipOpportunityStatus.OPEN,
            created_by_membership_id=mid,
            updated_at=datetime.now(UTC),
        )
        second_app = InternshipApplication(
            id=generate_uuid7(),
            tenant_id=tid,
            opportunity_id=opp_id,
            student_profile_id=generate_uuid7(),
            status=InternshipApplicationStatus.SHORTLISTED,
            recorded_by_membership_id=mid,
            updated_at=datetime.now(UTC),
        )
        with (
            patch(
                "apps.industryops.services.internships.get_internship_application_for_scope",
                return_value=second_app,
            ),
            patch(
                "apps.industryops.services.internships.get_internship_opportunity_for_scope",
                return_value=open_opp_full,
            ),
            patch("apps.industryops.services.internships.Company.objects") as comp_mgr,
            patch(
                "apps.industryops.services.internships.get_student_profile_for_industryops",
                return_value=SimpleNamespace(
                    id=second_app.student_profile_id,
                    campus_id=camp_a,
                    department_id=dept_a,
                    status=StudentProfileStatus.ACTIVE,
                ),
            ),
            patch(
                "apps.industryops.services.internships._count_occupied_openings_locked",
                return_value=1,
            ),
        ):
            comp_mgr.for_tenant.return_value.filter.return_value.first.return_value = (
                active_comp
            )
            with pytest.raises(InvalidStateTransitionError):
                _update_internship_application_unlocked(
                    tenant_id=tid,
                    application_id=second_app.id,
                    scope=scope,
                    caller_permissions=frozenset(INTERNSHIP_MANAGE_PERMISSIONS),
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    status=InternshipApplicationStatus.SELECTED,
                )

        # Reopening FILLED -> OPEN without extra capacity fails 409; adding capacity OK
        filled_opp = InternshipOpportunity(
            id=opp_id,
            tenant_id=tid,
            company_id=comp_id,
            department_id=dept_a,
            title="Systems Intern",
            openings_count=1,
            status=InternshipOpportunityStatus.FILLED,
            created_by_membership_id=mid,
            updated_at=datetime.now(UTC),
        )
        with (
            patch(
                "apps.industryops.services.internships.get_internship_opportunity_for_scope",
                return_value=filled_opp,
            ),
            patch(
                "apps.industryops.services.internships._count_occupied_openings_locked",
                return_value=1,
            ),
            patch("apps.industryops.services.internships.Company.objects") as comp_mgr,
            patch.object(InternshipOpportunity, "save"),
        ):
            comp_mgr.for_tenant.return_value.filter.return_value.first.return_value = (
                active_comp
            )
            with pytest.raises(InvalidStateTransitionError):
                update_internship_opportunity(
                    tenant_id=tid,
                    opportunity_id=opp_id,
                    scope=scope,
                    caller_permissions=frozenset(INTERNSHIP_MANAGE_PERMISSIONS),
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    status=InternshipOpportunityStatus.OPEN,
                )
            reopened = update_internship_opportunity(
                tenant_id=tid,
                opportunity_id=opp_id,
                scope=scope,
                caller_permissions=frozenset(INTERNSHIP_MANAGE_PERMISSIONS),
                actor_user_id=uid,
                actor_membership_id=mid,
                openings_count=2,
                status=InternshipOpportunityStatus.OPEN,
            )
            assert reopened.status == InternshipOpportunityStatus.OPEN
            assert reopened.openings_count == 2

        # Terminal StudentInternship immutability + PPO separate from Outcome
        completed_row = StudentInternship(
            id=intern_id,
            tenant_id=tid,
            student_profile_id=student_id,
            company_id=comp_id,
            role_title="Systems Intern",
            start_date=date(2026, 6, 1),
            status=StudentInternshipStatus.COMPLETED,
            updated_at=datetime.now(UTC),
        )
        with (
            patch(
                "apps.industryops.services.internships.get_student_internship_for_scope",
                return_value=completed_row,
            ),
            pytest.raises(InvalidStateTransitionError),
        ):
            _update_student_internship_unlocked(
                tenant_id=tid,
                internship_id=intern_id,
                scope=scope,
                caller_permissions=frozenset(INTERNSHIP_MANAGE_PERMISSIONS),
                actor_user_id=uid,
                actor_membership_id=mid,
                status=StudentInternshipStatus.IN_PROGRESS,
            )

        # Non-OFFERED direct creation rejected cleanly
        with pytest.raises(ValidationDomainError, match="OFFERED"):
            _create_student_internship_unlocked(
                tenant_id=tid,
                student_profile_id=student_id,
                company_id=comp_id,
                role_title="Direct Start Rejected",
                start_date=date(2026, 6, 1),
                scope=scope,
                caller_permissions=frozenset(INTERNSHIP_MANAGE_PERMISSIONS),
                actor_user_id=uid,
                actor_membership_id=mid,
                status=StudentInternshipStatus.IN_PROGRESS,
            )


def test_m64_beat_deadline_timezone_windows_recipients_and_notifications() -> None:
    """Verify M6-PO-02 3-day inclusive IANA sweep, M6-PO-08-C recipients, zero PII."""
    tid = generate_uuid7()
    comp_id = generate_uuid7()
    dept_a = generate_uuid7()
    opp_due_3d = InternshipOpportunity(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=None,
        title="AI Research Intern",
        openings_count=2,
        application_deadline=date(2026, 7, 13),
        status=InternshipOpportunityStatus.OPEN,
        created_by_membership_id=generate_uuid7(),
    )
    opp_due_today = InternshipOpportunity(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=dept_a,
        title="Embedded Intern",
        openings_count=1,
        application_deadline=date(2026, 7, 10),
        status=InternshipOpportunityStatus.OPEN,
        created_by_membership_id=generate_uuid7(),
    )
    opp_due_4d = InternshipOpportunity(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=None,
        title="Too Early Opening",
        openings_count=1,
        application_deadline=date(2026, 7, 14),
        status=InternshipOpportunityStatus.OPEN,
        created_by_membership_id=generate_uuid7(),
    )
    opp_past = InternshipOpportunity(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=None,
        title="Past Due Opening",
        openings_count=1,
        application_deadline=date(2026, 7, 9),
        status=InternshipOpportunityStatus.OPEN,
        created_by_membership_id=generate_uuid7(),
    )

    m_tenant_po = generate_uuid7()
    m_dept_iro = generate_uuid7()

    with ExitStack() as stack:
        stack.enter_context(_mock_tenant_ctx(tid))
        opp_qs = stack.enter_context(
            patch(
                "apps.industryops.services.internships."
                "InternshipOpportunity.objects.for_tenant"
            )
        )
        (
            opp_qs.return_value.select_for_update.return_value.filter.return_value.order_by.return_value.__getitem__.return_value
        ) = [
            opp_past,
            opp_due_today,
            opp_due_3d,
            opp_due_4d,
        ]
        stack.enter_context(
            patch("apps.industryops.services.internships.Company.objects.for_tenant")
        ).return_value.filter.return_value.values_list.return_value = [
            (comp_id, "Pixel Silicon")
        ]
        stack.enter_context(
            patch(
                "apps.industryops.services.internships.resolve_internship_deadline_recipients",
                side_effect=lambda *, tenant_id, department_id: (
                    [m_tenant_po]
                    if department_id is None
                    else [m_tenant_po, m_dept_iro]
                ),
            )
        )
        stack.enter_context(
            patch("apps.industryops.services.internships.OutboxEvent.objects.filter")
        ).return_value.exists.return_value = False
        pub = stack.enter_context(
            patch("apps.industryops.services.internships.OutboxService.publish")
        )

        # UTC 2026-07-09T19:00:00Z = Asia/Kolkata 2026-07-10 00:30 IST (next local day)
        stats = _sweep_tenant_internship_deadlines(
            tenant_id=tid,
            tenant_tz="Asia/Kolkata",
            now=datetime(2026, 7, 9, 19, 0, tzinfo=UTC),
        )
        assert stats == {"evaluated": 4, "alerted": 2, "skipped_no_recipients": 0}
        # DB queryset filters the [today, today + 3 days] deadline window directly
        filter_call = (
            opp_qs.return_value.select_for_update.return_value.filter.call_args
        )
        assert filter_call.kwargs["application_deadline__gte"] == date(2026, 7, 10)
        assert filter_call.kwargs["application_deadline__lte"] == date(2026, 7, 13)
        # No automatic opportunity closure occurred
        assert opp_past.status == InternshipOpportunityStatus.OPEN
        assert pub.call_count == 2

        keys_published = [call.kwargs["idempotency_key"] for call in pub.call_args_list]
        assert (
            internship_deadline_idempotency_key(
                opportunity_id=opp_due_today.id,
                application_deadline=date(2026, 7, 10),
            )
            == f"int_dl:{opp_due_today.id}:2026-07-10:3d"
        )
        assert keys_published == [
            f"int_dl:{opp_due_today.id}:2026-07-10:3d",
            f"int_dl:{opp_due_3d.id}:2026-07-13:3d",
        ]
        for call in pub.call_args_list:
            payload_str = json.dumps(call.kwargs["data"])
            assert "roll_number" not in payload_str
            assert "student_profile_id" not in payload_str

    # Notification category and copy formatting without student PII
    assert categorize_event_type("industryops.internship.deadline_approaching") == (
        NotificationCategory.INDUSTRY_MOUS
    )
    fake_ev = SimpleNamespace(
        event_type="industryops.internship.deadline_approaching",
        idempotency_key=f"int_dl:{opp_due_today.id}:2026-07-10:3d",
        payload={
            "data": {
                "title": "Embedded Intern",
                "company_name": "Pixel Silicon",
                "application_deadline": "2026-07-10",
                "days_left": 0,
                "action_url": "/industryops/internships",
            }
        },
    )
    title_txt, body_txt, url_txt, _dedup = _format_event_copy(cast(Any, fake_ev))
    assert "Today" in title_txt
    assert "Pixel Silicon" in body_txt
    assert url_txt == "/industryops/internships"


def test_m64_views_http_contracts_and_detail_query_guards() -> None:
    """Verify views reject unsupported query params and enforce GOV-024 over HTTP."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    perms = frozenset(INTERNSHIP_MANAGE_PERMISSIONS)
    factory = APIRequestFactory()

    with ExitStack() as stack:
        stack.enter_context(_mock_tenant_ctx(tid))
        stack.enter_context(
            patch(
                "apps.industryops.services.access.resolve_subscription_state",
                return_value=SubscriptionAccessState(
                    status="ACTIVE",
                    is_write_restricted=False,
                    grace_period_days=15,
                    expires_at=None,
                    grace_ends_at=None,
                ),
            )
        )
        # Detail GET rejects unknown query params 400
        bad_detail = factory.get(
            f"/api/v1/industryops/internships/{generate_uuid7()}/?extra=1"
        )
        drf_req = InternshipOpportunityDetailView().initialize_request(bad_detail)
        _bind_req(
            drf_req,
            tenant_id=tid,
            user_id=uid,
            member_id=mid,
            permissions=perms,
            scope=scope,
        )
        with pytest.raises(ValidationDomainError, match="Unsupported query"):
            InternshipOpportunityDetailView().get(drf_req, generate_uuid7())

        # Student selector rejects invalid graduation_year integer
        bad_stu = factory.get("/api/v1/industryops/students/?graduation_year=abc")
        drf_stu = IndustryOpsStudentSelectorView().initialize_request(bad_stu)
        _bind_req(
            drf_stu,
            tenant_id=tid,
            user_id=uid,
            member_id=mid,
            permissions=perms,
            scope=scope,
        )
        with pytest.raises(ValidationDomainError, match="graduation_year"):
            IndustryOpsStudentSelectorView().get(drf_stu)

        # POST /internship-applications/ returns 403 GovernanceBlockerError over HTTP
        post_app = factory.post(
            "/api/v1/industryops/internship-applications/",
            {
                "opportunity_id": str(generate_uuid7()),
                "student_profile_id": str(generate_uuid7()),
            },
            format="json",
        )
        drf_app = InternshipApplicationListCreateView().initialize_request(post_app)
        _bind_req(
            drf_app,
            tenant_id=tid,
            user_id=uid,
            member_id=mid,
            permissions=perms,
            scope=scope,
        )
        with pytest.raises(GovernanceBlockerError):
            InternshipApplicationListCreateView().post(drf_app)

    # Empty-recipient recovery + run_daily_internship_deadline_sweep fault isolation
    t1 = generate_uuid7()
    t2 = generate_uuid7()
    mock_conn = MagicMock()
    mock_conn.vendor = "postgresql"
    mock_conn.get_autocommit.return_value = True
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        patch(
            "apps.industryops.services.internships.platform_admin_db_context",
            return_value=MagicMock(),
        ),
        patch("apps.industryops.services.internships.Tenant.objects.filter") as mock_tq,
        patch(
            "apps.industryops.services.internships._sweep_tenant_internship_deadlines",
            side_effect=[
                RuntimeError("simulated tenant DB blip"),
                {"evaluated": 2, "alerted": 1, "skipped_no_recipients": 1},
            ],
        ),
    ):
        q_obj = MagicMock()
        q_obj.order_by.return_value = q_obj
        q_obj.filter.return_value = q_obj
        q_obj.values_list.return_value.__getitem__.side_effect = [
            [(t1, "Asia/Kolkata"), (t2, "Asia/Kolkata")],
            [],
        ]
        mock_tq.return_value = q_obj
        totals = run_daily_internship_deadline_sweep()
        assert totals["tenants_failed"] == 1
        assert totals["tenants_processed"] == 1
        assert totals["alerted"] == 1
        assert totals["skipped_no_recipients"] == 1


def _fake_qs(rows: list[Any]) -> MagicMock:
    qs = MagicMock()
    qs.filter.return_value = qs
    qs.exclude.return_value = qs
    qs.annotate.return_value = qs
    qs.order_by.return_value = qs
    qs.select_related.return_value = qs
    qs.select_for_update.return_value = qs
    qs.values.return_value = qs
    qs.values_list.return_value = qs
    qs.none.return_value = qs
    qs.__iter__.side_effect = lambda: iter(rows)
    qs.__len__.return_value = len(rows)
    qs.__getitem__.side_effect = rows.__getitem__
    qs.first.return_value = rows[0] if rows else None
    qs.exists.return_value = bool(rows)
    qs.count.return_value = len(rows)
    return qs


def test_m64_selectors_and_scope_filters_unit() -> None:
    """Exercise M6.4 selectors, enrichment & CAMPUS/DEPARTMENT scope helpers."""
    tid = generate_uuid7()
    cid = generate_uuid7()
    camp_a = generate_uuid7()
    camp_b = generate_uuid7()
    dept_a = generate_uuid7()
    dept_b = generate_uuid7()
    mou_id = generate_uuid7()
    mid = generate_uuid7()
    stu_id = generate_uuid7()
    cert_id = generate_uuid7()
    opp_id = generate_uuid7()
    app_id = generate_uuid7()
    intern_id = generate_uuid7()

    opp = InternshipOpportunity(
        id=opp_id,
        tenant_id=tid,
        company_id=cid,
        mou_id=mou_id,
        department_id=dept_a,
        title="RTL Design Intern",
        openings_count=3,
        status=InternshipOpportunityStatus.OPEN,
        created_by_membership_id=mid,
    )
    app_row = InternshipApplication(
        id=app_id,
        tenant_id=tid,
        opportunity_id=opp_id,
        student_profile_id=stu_id,
        status=InternshipApplicationStatus.SELECTED,
        recorded_by_membership_id=mid,
    )
    place_row = StudentInternship(
        id=intern_id,
        tenant_id=tid,
        student_profile_id=stu_id,
        company_id=cid,
        opportunity_id=opp_id,
        application_id=app_id,
        faculty_mentor_membership_id=mid,
        role_title="RTL Design Intern",
        start_date=date(2026, 6, 1),
        status=StudentInternshipStatus.COMPLETED,
        certificate_file_id=cert_id,
    )

    perms = frozenset(INTERNSHIP_MANAGE_PERMISSIONS)
    scope_t = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    scope_ca = _make_scope(
        scope_level=ScopeLevel.CAMPUS,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(camp_a),),
    )
    scope_da = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(camp_a),),
        department_ids=(str(dept_a),),
    )
    scope_db = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(camp_b),),
        department_ids=(str(dept_b),),
    )

    with ExitStack() as stack:
        stack.enter_context(_mock_tenant_ctx(tid))
        assert enrich_internship_opportunities(tenant_id=tid, rows=[]) == []
        assert enrich_internship_applications(tenant_id=tid, rows=[]) == []
        assert enrich_student_internships(tenant_id=tid, rows=[]) == []

        opp_sel_mgr = stack.enter_context(
            patch(
                "apps.industryops.selectors.InternshipOpportunity.objects.for_tenant",
                return_value=_fake_qs([opp]),
            )
        )
        comp_sel_mgr = stack.enter_context(
            patch("apps.industryops.selectors.Company.objects.for_tenant")
        )
        comp_sel_mgr.return_value.filter.return_value.values_list.return_value = [
            (cid, "Vega Silicon", CompanyStatus.ACTIVE)
        ]
        stack.enter_context(
            patch("apps.industryops.selectors.MouAgreement.objects.for_tenant")
        ).return_value.filter.return_value.values_list.return_value = [
            (mou_id, "MOU-01")
        ]
        stack.enter_context(
            patch("apps.industryops.selectors.Department.objects.for_tenant")
        ).return_value.filter.return_value.values_list.return_value = [
            (dept_a, "CSE", camp_a)
        ]
        app_sel_mgr = stack.enter_context(
            patch("apps.industryops.selectors.InternshipApplication.objects.for_tenant")
        )
        (
            app_sel_mgr.return_value.filter.return_value.values.return_value.annotate.return_value.values_list
        ).side_effect = [
            [(opp_id, 2)],
            [(opp_id, 1)],
        ]
        si_sel_mgr = stack.enter_context(
            patch("apps.industryops.selectors.StudentInternship.objects.for_tenant")
        )
        (
            si_sel_mgr.return_value.filter.return_value.values.return_value.annotate.return_value.values_list
        ).return_value = [(opp_id, 1)]

        list_internship_opportunities_queryset(
            tenant_id=tid,
            scope=scope_t,
            caller_permissions=perms,
            company_id=cid,
            status=InternshipOpportunityStatus.OPEN,
            department_id=dept_a,
            search="RTL",
        )
        with pytest.raises(ValidationDomainError):
            list_internship_opportunities_queryset(
                tenant_id=tid,
                scope=scope_t,
                caller_permissions=perms,
                status="BAD",
            )
        enriched_opps = enrich_internship_opportunities(tenant_id=tid, rows=[opp])
        assert enriched_opps[0]["selected_count"] == 2
        assert enriched_opps[0]["remaining_openings"] == 1
        assert enriched_opps[0]["mou_reference_number"] == "MOU-01"

        # Applications & StudentInternships querysets + enrichment
        app_sel_mgr.return_value = _fake_qs([app_row])
        si_sel_mgr.return_value = _fake_qs([place_row])
        stack.enter_context(
            patch(
                "apps.industryops.selectors.map_student_profiles_scope_info_for_industryops",
                return_value={stu_id: (camp_a, dept_a)},
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.selectors._member_name_map",
                return_value={mid: ("Prof. Rao", "EMP-9")},
            )
        )
        stack.enter_context(
            patch("apps.industryops.selectors.FileRecord.objects.for_tenant")
        ).return_value.filter.return_value.values_list.return_value = [
            (cert_id, "cert.pdf", FileUploadStatus.AVAILABLE)
        ]

        list_internship_applications_queryset(
            tenant_id=tid,
            scope=scope_t,
            caller_permissions=perms,
            opportunity_id=opp_id,
            company_id=cid,
            status=InternshipApplicationStatus.SELECTED,
            department_id=dept_a,
        )
        with pytest.raises(ValidationDomainError):
            list_internship_applications_queryset(
                tenant_id=tid,
                scope=scope_t,
                caller_permissions=perms,
                status="BAD",
            )
        comp_sel_mgr.return_value.filter.return_value.values_list.return_value = [
            (cid, "Vega Silicon")
        ]
        opp_sel_mgr.filter.return_value.values_list.return_value = [
            (opp_id, opp.title),
        ]
        si_sel_mgr.return_value.filter.return_value.values_list.return_value = [
            (app_id, intern_id)
        ]
        enr_apps = enrich_internship_applications(tenant_id=tid, rows=[app_row])
        assert enr_apps[0]["student_internship_id"] == intern_id

        list_student_internships_queryset(
            tenant_id=tid,
            scope=scope_t,
            caller_permissions=perms,
            company_id=cid,
            opportunity_id=opp_id,
            status=StudentInternshipStatus.COMPLETED,
            converted_to_full_time=True,
            department_id=dept_a,
        )
        with pytest.raises(ValidationDomainError):
            list_student_internships_queryset(
                tenant_id=tid,
                scope=scope_t,
                caller_permissions=perms,
                status="BAD",
            )
        enr_si = enrich_student_internships(tenant_id=tid, rows=[place_row])
        assert enr_si[0]["faculty_mentor_name"] == "Prof. Rao"
        assert enr_si[0]["certificate_filename"] == "cert.pdf"

        # Access helpers: resolve_and_validate_internship_department & app/si scope
        stack.enter_context(
            patch("apps.industryops.services.access.Department.objects.for_tenant")
        ).return_value.filter.return_value.first.side_effect = [
            SimpleNamespace(id=dept_a, campus_id=camp_a),
            None,
            SimpleNamespace(id=dept_b, campus_id=camp_b),
            SimpleNamespace(id=dept_b, campus_id=camp_b),
        ]
        auto_dept = resolve_and_validate_internship_department(
            tenant_id=tid,
            department_id=None,
            department_provided=False,
            scope=scope_da,
        )
        assert auto_dept is not None and auto_dept.id == dept_a
        with pytest.raises(PermissionDeniedDomainError):
            resolve_and_validate_internship_department(
                tenant_id=tid,
                department_id=None,
                department_provided=True,
                scope=scope_ca,
            )
        with pytest.raises(ValidationDomainError):
            resolve_and_validate_internship_department(
                tenant_id=tid,
                department_id=dept_b,
                department_provided=True,
                scope=scope_t,
            )
        with pytest.raises(PermissionDeniedDomainError):
            resolve_and_validate_internship_department(
                tenant_id=tid,
                department_id=dept_b,
                department_provided=True,
                scope=scope_ca,
            )
        with pytest.raises(PermissionDeniedDomainError):
            resolve_and_validate_internship_department(
                tenant_id=tid,
                department_id=dept_b,
                department_provided=True,
                scope=scope_da,
            )

        # CAMPUS & DEPARTMENT filtering on InternshipApplication & StudentInternship
        app_qs = _fake_qs([(app_id, stu_id)])
        app_qs.values_list.return_value = [(app_id, stu_id)]
        stack.enter_context(
            patch(
                "apps.industryops.services.access.InternshipOpportunity.objects.for_tenant",
                return_value=_fake_qs([opp]),
            )
        )
        stack.enter_context(
            patch("apps.industryops.services.access.Department.objects.for_tenant")
        ).return_value.filter.return_value.values_list.return_value = [(dept_a, camp_a)]
        stack.enter_context(
            patch(
                "apps.industryops.services.access.map_student_profiles_scope_info_for_industryops",
                return_value={stu_id: (camp_a, dept_a)},
            )
        )
        filter_internship_applications_by_scope(
            tenant_id=tid, queryset=app_qs, scope=scope_ca
        )
        si_qs = _fake_qs([(intern_id, stu_id, opp_id)])
        si_qs.values_list.return_value = [(intern_id, stu_id, opp_id)]
        filter_student_internships_by_scope(
            tenant_id=tid, queryset=si_qs, scope=scope_ca
        )
        with pytest.raises(PermissionDeniedDomainError):
            assert_internship_application_in_scope(
                tenant_id=tid, application=app_row, scope=scope_db
            )
        with pytest.raises(PermissionDeniedDomainError):
            assert_student_internship_in_scope(
                tenant_id=tid, internship=place_row, scope=scope_db
            )


def test_m64_unlocked_nomination_onboarding_and_cert_linking_unit() -> None:
    """Exercise unlocked service branches, opp edits, PPO & cert linking rules."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    opp_id = generate_uuid7()
    app_id = generate_uuid7()
    stu_id = generate_uuid7()
    cert_id = generate_uuid7()
    mou_id = generate_uuid7()
    dept_a = generate_uuid7()
    camp_a = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    perms = frozenset(INTERNSHIP_MANAGE_PERMISSIONS)
    active_comp = Company(
        id=cid, tenant_id=tid, name="Vega", status=CompanyStatus.ACTIVE
    )
    inactive_comp = Company(
        id=cid, tenant_id=tid, name="Dormant", status=CompanyStatus.INACTIVE
    )
    open_opp = InternshipOpportunity(
        id=opp_id,
        tenant_id=tid,
        company_id=cid,
        department_id=dept_a,
        title="Firmware Intern",
        openings_count=2,
        status=InternshipOpportunityStatus.OPEN,
        created_by_membership_id=mid,
        updated_at=datetime.now(UTC),
    )

    with ExitStack() as stack:
        stack.enter_context(_mock_tenant_ctx(tid))
        stack.enter_context(
            patch(
                "apps.industryops.services.access.resolve_subscription_state",
                return_value=SubscriptionAccessState(
                    status="ACTIVE", is_write_restricted=False
                ),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.internships.require_active_membership",
                return_value=SimpleNamespace(id=mid, status=MembershipStatus.ACTIVE),
            )
        )
        stack.enter_context(
            patch("apps.industryops.services.internships.AuditService.log_tenant_event")
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.internships.get_company_for_scope",
                return_value=active_comp,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.internships.get_student_profile_for_industryops",
                return_value=SimpleNamespace(
                    id=stu_id, campus_id=camp_a, department_id=dept_a
                ),
            )
        )

        # Opportunity update metadata paths & terminal CANCELLED / capacity errors
        stack.enter_context(
            patch(
                "apps.industryops.services.internships.get_internship_opportunity_for_scope",
                return_value=open_opp,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.internships._count_occupied_openings_locked",
                return_value=1,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.internships.get_mou_for_scope",
                return_value=MouAgreement(
                    id=mou_id,
                    tenant_id=tid,
                    company_id=cid,
                    department_id=dept_a,
                    reference_number="MOU-1",
                    title="MOU",
                    start_date=date(2026, 1, 1),
                    end_date=date(2026, 12, 31),
                ),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.internships.resolve_and_validate_internship_department",
                return_value=SimpleNamespace(id=dept_a),
            )
        )
        stack.enter_context(patch.object(InternshipOpportunity, "save"))

        updated_opp = update_internship_opportunity(
            tenant_id=tid,
            opportunity_id=opp_id,
            scope=scope,
            caller_permissions=perms,
            actor_user_id=uid,
            actor_membership_id=mid,
            title="Updated Firmware Intern",
            description="New desc",
            mou_id=mou_id,
            mou_provided=True,
            department_id=dept_a,
            department_provided=True,
            stipend_paise=1250000,
            stipend_provided=True,
            application_deadline=date(2026, 12, 1),
            deadline_provided=True,
            openings_count=2,
        )
        assert updated_opp.stipend_paise == 1250000

        with pytest.raises(InvalidStateTransitionError):
            update_internship_opportunity(
                tenant_id=tid,
                opportunity_id=opp_id,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
                status=InternshipOpportunityStatus.FILLED,
            )
        open_opp.status = InternshipOpportunityStatus.CANCELLED
        with pytest.raises(InvalidStateTransitionError):
            update_internship_opportunity(
                tenant_id=tid,
                opportunity_id=opp_id,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
                title="Blocked",
            )
        open_opp.status = InternshipOpportunityStatus.OPEN

        # Unlocked nomination happy path + duplicate + INACTIVE company
        stack.enter_context(
            patch("apps.industryops.services.internships.Company.objects.for_tenant")
        ).return_value.filter.return_value.first.side_effect = [
            active_comp,
            inactive_comp,
            active_comp,
        ]
        app_mgr = stack.enter_context(
            patch(
                "apps.industryops.services.internships.InternshipApplication.objects.for_tenant"
            )
        )
        app_mgr.return_value.filter.return_value.exists.return_value = False
        stack.enter_context(patch.object(InternshipApplication, "save"))
        nominated = _create_internship_application_unlocked(
            tenant_id=tid,
            opportunity_id=opp_id,
            student_profile_id=stu_id,
            recorded_by_membership_id=mid,
            scope=scope,
            caller_permissions=perms,
            actor_user_id=uid,
            notes="Shortlisted from Dept test",
        )
        assert nominated.status == InternshipApplicationStatus.APPLIED
        with pytest.raises(ValidationDomainError):
            _create_internship_application_unlocked(
                tenant_id=tid,
                opportunity_id=opp_id,
                student_profile_id=stu_id,
                recorded_by_membership_id=mid,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
            )
        app_mgr.return_value.filter.return_value.exists.return_value = True
        with pytest.raises(DuplicateResourceError):
            _create_internship_application_unlocked(
                tenant_id=tid,
                opportunity_id=opp_id,
                student_profile_id=stu_id,
                recorded_by_membership_id=mid,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
            )

        # Unlocked placement creation + OFFERED -> IN_PROGRESS -> COMPLETED + DROPPED
        selected_app = InternshipApplication(
            id=app_id,
            tenant_id=tid,
            opportunity_id=opp_id,
            student_profile_id=stu_id,
            status=InternshipApplicationStatus.SELECTED,
            recorded_by_membership_id=mid,
            updated_at=datetime.now(UTC),
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.internships.get_internship_application_for_scope",
                return_value=selected_app,
            )
        )
        si_mgr = stack.enter_context(
            patch(
                "apps.industryops.services.internships.StudentInternship.objects.for_tenant"
            )
        )
        si_mgr.return_value.filter.return_value.exists.return_value = False
        stack.enter_context(patch.object(StudentInternship, "save"))
        created_si = _create_student_internship_unlocked(
            tenant_id=tid,
            student_profile_id=stu_id,
            company_id=cid,
            opportunity_id=opp_id,
            application_id=app_id,
            role_title="Firmware Intern",
            start_date=date(2026, 6, 1),
            end_date=date(2026, 8, 1),
            faculty_mentor_membership_id=mid,
            scope=scope,
            caller_permissions=perms,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert created_si.status == StudentInternshipStatus.OFFERED
        with pytest.raises(ValidationDomainError):
            _create_student_internship_unlocked(
                tenant_id=tid,
                student_profile_id=stu_id,
                company_id=cid,
                role_title="Bad Dates",
                start_date=date(2026, 6, 10),
                end_date=date(2026, 6, 1),
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        cert_rec = _mk_pdf_record(tenant_id=tid, file_id=cert_id, uploaded_by=mid)
        stack.enter_context(
            patch(
                "apps.industryops.services.internships.get_student_internship_for_scope",
                return_value=created_si,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.internships.validate_internship_certificate_pdf_for_linking",
                return_value=cert_rec,
            )
        )
        progressed = _update_student_internship_unlocked(
            tenant_id=tid,
            internship_id=created_si.id,
            scope=scope,
            caller_permissions=perms,
            actor_user_id=uid,
            actor_membership_id=mid,
            status=StudentInternshipStatus.IN_PROGRESS,
            role_title="Senior Firmware Intern",
            end_date=date(2026, 8, 15),
            end_date_provided=True,
            faculty_mentor_membership_id=mid,
            mentor_provided=True,
        )
        assert progressed.status == StudentInternshipStatus.IN_PROGRESS
        completed = _update_student_internship_unlocked(
            tenant_id=tid,
            internship_id=created_si.id,
            scope=scope,
            caller_permissions=perms,
            actor_user_id=uid,
            actor_membership_id=mid,
            status=StudentInternshipStatus.COMPLETED,
            converted_to_full_time=True,
            certificate_file_id=cert_id,
            certificate_provided=True,
        )
        assert completed.status == StudentInternshipStatus.COMPLETED
        assert completed.certificate_file_id == cert_id

        # DROPPED blocks certificate & PPO
        dropped = StudentInternship(
            id=generate_uuid7(),
            tenant_id=tid,
            student_profile_id=stu_id,
            company_id=cid,
            role_title="Intern",
            start_date=date(2026, 6, 1),
            status=StudentInternshipStatus.OFFERED,
            updated_at=datetime.now(UTC),
        )
        with (
            patch(
                "apps.industryops.services.internships.get_student_internship_for_scope",
                return_value=dropped,
            ),
            pytest.raises(InvalidStateTransitionError),
        ):
            _update_student_internship_unlocked(
                tenant_id=tid,
                internship_id=dropped.id,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
                status=StudentInternshipStatus.DROPPED,
                converted_to_full_time=True,
            )


def test_m64_certificate_linking_presign_and_recipient_resolution_unit() -> None:
    """Exercise certificate PDF linking uniqueness, presign/download, Beat roles."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    mid_other = generate_uuid7()
    intern_id = generate_uuid7()
    cert_id = generate_uuid7()
    dept_a = generate_uuid7()
    camp_a = generate_uuid7()
    scope_d = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(camp_a),),
        department_ids=(str(dept_a),),
    )
    perms = frozenset(INTERNSHIP_MANAGE_PERMISSIONS)
    rec = _mk_pdf_record(tenant_id=tid, file_id=cert_id, uploaded_by=mid)
    si = StudentInternship(
        id=intern_id,
        tenant_id=tid,
        student_profile_id=generate_uuid7(),
        company_id=generate_uuid7(),
        role_title="Intern",
        start_date=date(2026, 6, 1),
        status=StudentInternshipStatus.COMPLETED,
        certificate_file_id=cert_id,
    )

    with ExitStack() as stack:
        stack.enter_context(_mock_tenant_ctx(tid))
        stack.enter_context(
            patch(
                "apps.industryops.services.documents.validate_industryops_file_for_linking",
                return_value=rec,
            )
        )
        si_mgr = stack.enter_context(
            patch(
                "apps.industryops.services.documents.StudentInternship.objects.for_tenant"
            )
        )
        (
            si_mgr.return_value.filter.return_value.exclude.return_value.exists
        ).return_value = True
        with pytest.raises(DuplicateResourceError):
            validate_internship_certificate_pdf_for_linking(
                tenant_id=tid,
                file_record_id=cert_id,
                scope=scope_d,
                caller_membership_id=mid,
                exclude_internship_id=intern_id,
            )

        (
            si_mgr.return_value.filter.return_value.exclude.return_value.exists
        ).return_value = False
        mou_mgr = stack.enter_context(
            patch("apps.industryops.services.documents.MouAgreement.objects.for_tenant")
        )
        mou_mgr.return_value.filter.return_value.exists.return_value = True
        with pytest.raises(DuplicateResourceError):
            validate_internship_certificate_pdf_for_linking(
                tenant_id=tid,
                file_record_id=cert_id,
                scope=scope_d,
                caller_membership_id=mid,
            )

        mou_mgr.return_value.filter.return_value.exists.return_value = False
        stack.enter_context(
            patch(
                "apps.industryops.services.documents.IndustryDocument.objects.for_tenant"
            )
        ).return_value.filter.return_value.exists.return_value = False
        # Cross-user non-TENANT link fails 403 when file is unattached
        si_mgr.return_value.filter.return_value.exists.return_value = False
        rec_other = _mk_pdf_record(
            tenant_id=tid, file_id=cert_id, uploaded_by=mid_other
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.documents.validate_industryops_file_for_linking",
                return_value=rec_other,
            )
        )
        with pytest.raises(PermissionDeniedDomainError):
            validate_internship_certificate_pdf_for_linking(
                tenant_id=tid,
                file_record_id=cert_id,
                scope=scope_d,
                caller_membership_id=mid,
            )
        # Valid when uploaded by caller
        rec_self = _mk_pdf_record(tenant_id=tid, file_id=cert_id, uploaded_by=mid)
        stack.enter_context(
            patch(
                "apps.industryops.services.documents.validate_industryops_file_for_linking",
                return_value=rec_self,
            )
        )
        assert (
            validate_internship_certificate_pdf_for_linking(
                tenant_id=tid,
                file_record_id=cert_id,
                scope=scope_d,
                caller_membership_id=mid,
            )
            is rec_self
        )

        # Upload & Download URL services
        stack.enter_context(
            patch(
                "apps.industryops.services.access.resolve_subscription_state",
                return_value=SubscriptionAccessState(
                    status="ACTIVE", is_write_restricted=False
                ),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.documents.require_active_membership",
                return_value=SimpleNamespace(id=mid, status=MembershipStatus.ACTIVE),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.documents.get_student_internship_for_scope",
                return_value=si,
            )
        )
        up_mock = stack.enter_context(
            patch(
                "apps.industryops.services.documents.create_presigned_upload",
                return_value=SimpleNamespace(
                    file_record=rec_self,
                    upload_url="https://s3.test/up",
                    headers={"Content-Type": "application/pdf"},
                    expires_in=300,
                ),
            )
        )
        dl_mock = stack.enter_context(
            patch(
                "apps.industryops.services.documents.create_download_url",
                return_value=SimpleNamespace(
                    file_record_id=cert_id,
                    download_url="https://s3.test/dl",
                    expires_in_seconds=300,
                    original_filename="completion_cert.pdf",
                    mime_type="application/pdf",
                ),
            )
        )
        up_res = create_internship_certificate_upload_url(
            tenant_id=tid,
            internship_id=intern_id,
            original_filename="cert.pdf",
            mime_type="application/pdf",
            size_bytes=512,
            scope=scope_d,
            caller_permissions=perms,
            uploaded_by_membership_id=mid,
            actor_user_id=uid,
        )
        assert up_res.upload_url == "https://s3.test/up"
        assert up_mock.called
        dl_res = create_internship_certificate_download_url(
            tenant_id=tid,
            internship_id=intern_id,
            scope=scope_d,
            caller_permissions=perms,
            caller_membership_id=mid,
        )
        assert dl_res.download_url == "https://s3.test/dl"
        assert dl_mock.called

        # Missing certificate -> 404
        si.certificate_file_id = None
        with pytest.raises(ResourceNotFoundDomainError):
            create_internship_certificate_download_url(
                tenant_id=tid,
                internship_id=intern_id,
                scope=scope_d,
                caller_permissions=perms,
            )

        # _collect_linked_internship_certificate_records matches UUID PK cleanly
        si_mgr.return_value.filter.return_value = [si]
        linked_flag, linked_list = _collect_linked_internship_certificate_records(
            tenant_id=tid, record=rec_self
        )
        assert linked_flag and linked_list == [si]

        # Recipient resolver for M6-PO-08-C null vs non-null dept & DENY
        m_t = SimpleNamespace(
            id=mid,
            tenant_id=tid,
            scope_level=ScopeLevel.TENANT,
            primary_campus_id=None,
            primary_department_id=None,
            scoped_campus_ids=[],
            scoped_department_ids=[],
        )
        m_d = SimpleNamespace(
            id=mid_other,
            tenant_id=tid,
            scope_level=ScopeLevel.DEPARTMENT,
            primary_campus_id=camp_a,
            primary_department_id=dept_a,
            scoped_campus_ids=[str(camp_a)],
            scoped_department_ids=[str(dept_a)],
        )
        stack.enter_context(
            patch("apps.industryops.services.internships.Role.objects.filter")
        ).return_value.values_list.return_value = [generate_uuid7()]
        stack.enter_context(
            patch("apps.industryops.services.internships.MembershipRole.objects.filter")
        ).return_value.values_list.return_value = [mid, mid_other]
        stack.enter_context(
            patch("apps.industryops.services.internships.Membership.objects.filter")
        ).return_value.only.return_value = [m_t, m_d]
        stack.enter_context(
            patch(
                "apps.industryops.services.internships.resolve_industryops_members_with_any_permission",
                return_value={mid, mid_other},
            )
        )
        dept_patch = stack.enter_context(
            patch("apps.industryops.services.internships.Department.objects.for_tenant")
        )
        (
            dept_patch.return_value.filter.return_value.values_list.return_value.first
        ).return_value = camp_a

        assert resolve_internship_deadline_recipients(
            tenant_id=tid, department_id=None
        ) == [mid]
        assert set(
            resolve_internship_deadline_recipients(tenant_id=tid, department_id=dept_a)
        ) == {mid, mid_other}


def test_m64_all_view_endpoints_http_unit() -> None:
    """Exercise GET/POST/PATCH/certificate endpoints on all 9 M6.4 views."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    opp_id = generate_uuid7()
    app_id = generate_uuid7()
    intern_id = generate_uuid7()
    stu_id = generate_uuid7()
    cert_id = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    perms = frozenset(INTERNSHIP_MANAGE_PERMISSIONS)
    factory = APIRequestFactory()

    opp = InternshipOpportunity(
        id=opp_id,
        tenant_id=tid,
        company_id=cid,
        title="Chip Intern",
        openings_count=2,
        status=InternshipOpportunityStatus.OPEN,
        created_by_membership_id=mid,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    app_row = InternshipApplication(
        id=app_id,
        tenant_id=tid,
        opportunity_id=opp_id,
        student_profile_id=stu_id,
        status=InternshipApplicationStatus.APPLIED,
        recorded_by_membership_id=mid,
        applied_at=datetime.now(UTC),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    si_row = StudentInternship(
        id=intern_id,
        tenant_id=tid,
        student_profile_id=stu_id,
        company_id=cid,
        role_title="Chip Intern",
        start_date=date(2026, 6, 1),
        status=StudentInternshipStatus.OFFERED,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    stu_obj = SimpleNamespace(
        id=stu_id,
        roll_number="22CS001",
        full_name="Aarav",
        campus_id=cid,
        department_id=cid,
        program="BTech",
        current_semester=6,
        graduation_year=2027,
        status=StudentProfileStatus.ACTIVE,
    )

    def _call_get(view_cls: Any, path: str, *args: Any) -> Any:
        raw = factory.get(path)
        view = view_cls()
        req = view.initialize_request(raw)
        view.request = req
        view.format_kwarg = None
        _bind_req(
            req,
            tenant_id=tid,
            user_id=uid,
            member_id=mid,
            permissions=perms,
            scope=scope,
        )
        return view.get(req, *args)

    with ExitStack() as stack:
        stack.enter_context(_mock_tenant_ctx(tid))
        stack.enter_context(
            patch(
                "apps.industryops.services.access.resolve_subscription_state",
                return_value=SubscriptionAccessState(
                    status="ACTIVE", is_write_restricted=False
                ),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.views.list_industryops_students_queryset",
                return_value=[stu_obj],
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.views.list_internship_opportunities_queryset",
                return_value=[opp],
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.views.get_internship_opportunity_for_scope",
                return_value=opp,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.views.create_internship_opportunity",
                return_value=opp,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.views.update_internship_opportunity",
                return_value=opp,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.views.enrich_internship_opportunities",
                return_value=[
                    {
                        "id": opp.id,
                        "tenant_id": tid,
                        "company_id": cid,
                        "company_name": "Vega",
                        "company_status": CompanyStatus.ACTIVE,
                        "mou_id": None,
                        "mou_reference_number": None,
                        "department_id": None,
                        "department_name": None,
                        "campus_id": None,
                        "title": opp.title,
                        "description": "",
                        "openings_count": 2,
                        "selected_count": 0,
                        "remaining_openings": 2,
                        "stipend_paise": None,
                        "application_deadline": None,
                        "source_channel": "INTERNAL_OFFICER",
                        "status": InternshipOpportunityStatus.OPEN,
                        "created_by_membership_id": mid,
                        "applications_count": 0,
                        "created_at": opp.created_at,
                        "updated_at": opp.updated_at,
                    }
                ],
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.views.list_internship_applications_queryset",
                return_value=[app_row],
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.views.get_internship_application_for_scope",
                return_value=app_row,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.views.enrich_internship_applications",
                return_value=[
                    {
                        "id": app_row.id,
                        "tenant_id": tid,
                        "opportunity_id": opp_id,
                        "opportunity_title": opp.title,
                        "opportunity_status": InternshipOpportunityStatus.OPEN,
                        "company_id": cid,
                        "company_name": "Vega",
                        "department_id": None,
                        "campus_id": None,
                        "student_profile_id": stu_id,
                        "status": InternshipApplicationStatus.APPLIED,
                        "applied_at": app_row.applied_at,
                        "recorded_by_membership_id": mid,
                        "notes": "",
                        "student_internship_id": None,
                        "created_at": app_row.created_at,
                        "updated_at": app_row.updated_at,
                    }
                ],
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.views.list_student_internships_queryset",
                return_value=[si_row],
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.views.get_student_internship_for_scope",
                return_value=si_row,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.views.enrich_student_internships",
                return_value=[
                    {
                        "id": si_row.id,
                        "tenant_id": tid,
                        "student_profile_id": stu_id,
                        "company_id": cid,
                        "company_name": "Vega",
                        "opportunity_id": None,
                        "opportunity_title": None,
                        "application_id": None,
                        "faculty_mentor_membership_id": None,
                        "faculty_mentor_name": None,
                        "role_title": "Chip Intern",
                        "start_date": si_row.start_date,
                        "end_date": None,
                        "status": StudentInternshipStatus.OFFERED,
                        "converted_to_full_time": False,
                        "certificate_file_id": None,
                        "has_certificate": False,
                        "certificate_filename": None,
                        "certificate_upload_status": None,
                        "department_id": None,
                        "campus_id": None,
                        "created_at": si_row.created_at,
                        "updated_at": si_row.updated_at,
                    }
                ],
            )
        )

        def _run_idem(**kw: Any) -> Response:
            st, body = kw["handler"]()
            return Response(body, status=st)

        stack.enter_context(
            patch(
                "apps.industryops.views._run_optional_idempotent_post",
                side_effect=_run_idem,
            )
        )
        stack.enter_context(patch("apps.industryops.views.enforce_rate_limit"))
        stack.enter_context(
            patch(
                "apps.industryops.views.create_internship_certificate_upload_url",
                return_value=SimpleNamespace(
                    file_record=SimpleNamespace(
                        id=cert_id,
                        s3_key=f"tenants/{tid}/industryops/certificate/c.pdf",
                    ),
                    upload_url="https://s3.test/up",
                    headers={"Content-Type": "application/pdf"},
                    expires_in=300,
                ),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.views.create_internship_certificate_download_url",
                return_value=SimpleNamespace(
                    file_record=SimpleNamespace(
                        id=cert_id,
                        original_filename="c.pdf",
                        mime_type="application/pdf",
                    ),
                    download_url="https://s3.test/dl",
                    expires_in=300,
                ),
            )
        )

        # GET list/detail views + invalid query param checks
        assert (
            _call_get(
                IndustryOpsStudentSelectorView,
                "/api/v1/industryops/students/?graduation_year=2027",
            ).status_code
            == 200
        )
        assert (
            _call_get(
                InternshipOpportunityListCreateView,
                "/api/v1/industryops/internships/",
            ).status_code
            == 200
        )
        assert (
            _call_get(
                InternshipOpportunityDetailView,
                f"/api/v1/industryops/internships/{opp_id}/",
                opp_id,
            ).status_code
            == 200
        )
        assert (
            _call_get(
                InternshipApplicationListCreateView,
                "/api/v1/industryops/internship-applications/",
            ).status_code
            == 200
        )
        assert (
            _call_get(
                InternshipApplicationDetailView,
                f"/api/v1/industryops/internship-applications/{app_id}/",
                app_id,
            ).status_code
            == 200
        )
        assert (
            _call_get(
                StudentInternshipListCreateView,
                "/api/v1/industryops/student-internships/?converted_to_full_time=false",
            ).status_code
            == 200
        )
        assert (
            _call_get(
                StudentInternshipDetailView,
                f"/api/v1/industryops/student-internships/{intern_id}/",
                intern_id,
            ).status_code
            == 200
        )
        assert (
            _call_get(
                StudentInternshipCertificateDownloadUrlView,
                f"/api/v1/industryops/student-internships/{intern_id}/certificate/download-url/?expires_in=120",
                intern_id,
            ).status_code
            == 200
        )
        with pytest.raises(ValidationDomainError):
            _call_get(
                StudentInternshipCertificateDownloadUrlView,
                f"/api/v1/industryops/student-internships/{intern_id}/certificate/download-url/?expires_in=abc",
                intern_id,
            )

        # POST/PATCH Opportunity + Cert Upload + GOV-024 403 paths over HTTP
        raw_post_opp = factory.post(
            "/api/v1/industryops/internships/",
            {"company_id": str(cid), "title": "Chip Intern", "openings_count": 2},
            format="json",
        )
        req_opp = InternshipOpportunityListCreateView().initialize_request(raw_post_opp)
        _bind_req(
            req_opp,
            tenant_id=tid,
            user_id=uid,
            member_id=mid,
            permissions=perms,
            scope=scope,
        )
        assert InternshipOpportunityListCreateView().post(req_opp).status_code == 201

        raw_patch_opp = factory.patch(
            f"/api/v1/industryops/internships/{opp_id}/",
            {"title": "Updated Chip Intern"},
            format="json",
        )
        req_patch_opp = InternshipOpportunityDetailView().initialize_request(
            raw_patch_opp
        )
        _bind_req(
            req_patch_opp,
            tenant_id=tid,
            user_id=uid,
            member_id=mid,
            permissions=perms,
            scope=scope,
        )
        assert (
            InternshipOpportunityDetailView().patch(req_patch_opp, opp_id).status_code
            == 200
        )

        raw_up = factory.post(
            f"/api/v1/industryops/student-internships/{intern_id}/certificate/upload-url/",
            {
                "original_filename": "c.pdf",
                "mime_type": "application/pdf",
                "size_bytes": 512,
            },
            format="json",
        )
        req_up = StudentInternshipCertificateUploadUrlView().initialize_request(raw_up)
        _bind_req(
            req_up,
            tenant_id=tid,
            user_id=uid,
            member_id=mid,
            permissions=perms,
            scope=scope,
        )
        up_resp = StudentInternshipCertificateUploadUrlView().post(req_up, intern_id)
        assert up_resp.status_code == 201

        # GOV-024 blocks app PATCH & placement POST/PATCH with 403 over HTTP
        raw_patch_app = factory.patch(
            f"/api/v1/industryops/internship-applications/{app_id}/",
            {"status": "SHORTLISTED"},
            format="json",
        )
        req_patch_app = InternshipApplicationDetailView().initialize_request(
            raw_patch_app
        )
        _bind_req(
            req_patch_app,
            tenant_id=tid,
            user_id=uid,
            member_id=mid,
            permissions=perms,
            scope=scope,
        )
        with pytest.raises(GovernanceBlockerError):
            InternshipApplicationDetailView().patch(req_patch_app, app_id)

        raw_post_si = factory.post(
            "/api/v1/industryops/student-internships/",
            {
                "student_profile_id": str(stu_id),
                "company_id": str(cid),
                "role_title": "Chip Intern",
                "start_date": "2026-06-01",
            },
            format="json",
        )
        req_post_si = StudentInternshipListCreateView().initialize_request(raw_post_si)
        _bind_req(
            req_post_si,
            tenant_id=tid,
            user_id=uid,
            member_id=mid,
            permissions=perms,
            scope=scope,
        )
        with pytest.raises(GovernanceBlockerError):
            StudentInternshipListCreateView().post(req_post_si)

        raw_patch_si = factory.patch(
            f"/api/v1/industryops/student-internships/{intern_id}/",
            {"status": "IN_PROGRESS"},
            format="json",
        )
        req_patch_si = StudentInternshipDetailView().initialize_request(raw_patch_si)
        _bind_req(
            req_patch_si,
            tenant_id=tid,
            user_id=uid,
            member_id=mid,
            permissions=perms,
            scope=scope,
        )
        with pytest.raises(GovernanceBlockerError):
            StudentInternshipDetailView().patch(req_patch_si, intern_id)


def test_m64_beat_deadline_sweep_no_starvation_with_over_200_overdue_opps() -> None:
    """Verify >200 historical overdue OPEN rows never starve active-window alerts."""
    tid = generate_uuid7()
    comp_id = generate_uuid7()
    dept_a = generate_uuid7()
    m_tenant_po = generate_uuid7()
    today_ist = date(2026, 7, 10)

    # 250 historical overdue OPEN rows (> DEFAULT_INTERNSHIP_DEADLINE_SWEEP_BATCH_SIZE)
    overdue_rows = [
        InternshipOpportunity(
            id=generate_uuid7(),
            tenant_id=tid,
            company_id=comp_id,
            department_id=dept_a,
            title=f"Historical Overdue {idx}",
            openings_count=1,
            application_deadline=today_ist - timedelta(days=1 + (idx % 90)),
            status=InternshipOpportunityStatus.OPEN,
            created_by_membership_id=m_tenant_po,
        )
        for idx in range(250)
    ]
    active_today = InternshipOpportunity(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=dept_a,
        title="Due Today Opening",
        openings_count=1,
        application_deadline=today_ist,
        status=InternshipOpportunityStatus.OPEN,
        created_by_membership_id=m_tenant_po,
    )
    active_2d = InternshipOpportunity(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=None,
        title="Due In 2 Days Opening",
        openings_count=2,
        application_deadline=today_ist + timedelta(days=2),
        status=InternshipOpportunityStatus.OPEN,
        created_by_membership_id=m_tenant_po,
    )
    active_3d = InternshipOpportunity(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=dept_a,
        title="Due In 3 Days Opening",
        openings_count=3,
        application_deadline=today_ist + timedelta(days=3),
        status=InternshipOpportunityStatus.OPEN,
        created_by_membership_id=m_tenant_po,
    )
    future_4d = InternshipOpportunity(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=dept_a,
        title="Due In 4 Days Outside Window",
        openings_count=1,
        application_deadline=today_ist + timedelta(days=4),
        status=InternshipOpportunityStatus.OPEN,
        created_by_membership_id=m_tenant_po,
    )
    closed_in_window = InternshipOpportunity(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=dept_a,
        title="Closed In Window",
        openings_count=1,
        application_deadline=today_ist + timedelta(days=1),
        status=InternshipOpportunityStatus.CLOSED,
        created_by_membership_id=m_tenant_po,
    )
    all_rows = [
        *overdue_rows,
        active_today,
        active_2d,
        active_3d,
        future_4d,
        closed_in_window,
    ]

    class _WindowEvalQs:
        def __init__(self, rows: list[InternshipOpportunity]) -> None:
            self._rows = list(rows)

        def select_for_update(self, **_kw: Any) -> _WindowEvalQs:
            return self

        def filter(self, **kwargs: Any) -> _WindowEvalQs:
            filtered = self._rows
            if "status" in kwargs:
                filtered = [r for r in filtered if r.status == kwargs["status"]]
            if kwargs.get("application_deadline__isnull") is False:
                filtered = [r for r in filtered if r.application_deadline is not None]
            if "application_deadline__gte" in kwargs:
                bound = kwargs["application_deadline__gte"]
                filtered = [
                    r
                    for r in filtered
                    if r.application_deadline is not None
                    and r.application_deadline >= bound
                ]
            if "application_deadline__lte" in kwargs:
                bound = kwargs["application_deadline__lte"]
                filtered = [
                    r
                    for r in filtered
                    if r.application_deadline is not None
                    and r.application_deadline <= bound
                ]
            return _WindowEvalQs(filtered)

        def order_by(self, *_args: str) -> _WindowEvalQs:
            return _WindowEvalQs(
                sorted(
                    self._rows,
                    key=lambda r: (
                        r.application_deadline or date.max,
                        str(r.id),
                    ),
                )
            )

        def __getitem__(self, item: slice) -> list[InternshipOpportunity]:
            return self._rows[item]

    with ExitStack() as stack:
        stack.enter_context(_mock_tenant_ctx(tid))
        stack.enter_context(
            patch(
                "apps.industryops.services.internships."
                "InternshipOpportunity.objects.for_tenant",
                return_value=_WindowEvalQs(all_rows),
            )
        )
        stack.enter_context(
            patch("apps.industryops.services.internships.Company.objects.for_tenant")
        ).return_value.filter.return_value.values_list.return_value = [
            (comp_id, "Pixel Silicon")
        ]
        stack.enter_context(
            patch(
                "apps.industryops.services.internships."
                "resolve_internship_deadline_recipients",
                return_value=[m_tenant_po],
            )
        )
        stack.enter_context(
            patch("apps.industryops.services.internships.OutboxEvent.objects.filter")
        ).return_value.exists.return_value = False
        pub = stack.enter_context(
            patch("apps.industryops.services.internships.OutboxService.publish")
        )

        # UTC 2026-07-09T19:00:00Z = Asia/Kolkata 2026-07-10 00:30 IST
        stats = _sweep_tenant_internship_deadlines(
            tenant_id=tid,
            tenant_tz="Asia/Kolkata",
            now=datetime(2026, 7, 9, 19, 0, tzinfo=UTC),
        )

        assert stats == {"evaluated": 3, "alerted": 3, "skipped_no_recipients": 0}
        assert pub.call_count == 3
        assert [c.kwargs["idempotency_key"] for c in pub.call_args_list] == [
            f"int_dl:{active_today.id}:{today_ist.isoformat()}:3d",
            f"int_dl:{active_2d.id}:{(today_ist + timedelta(days=2)).isoformat()}:3d",
            f"int_dl:{active_3d.id}:{(today_ist + timedelta(days=3)).isoformat()}:3d",
        ]
        # All 250 overdue opportunities stay OPEN (M6-PO-02: never auto-closed)
        assert all(r.status == InternshipOpportunityStatus.OPEN for r in overdue_rows)


def test_m64_migration_0004_ci_stage7a_and_no_stage8_ddl_unit() -> None:
    """Verify CI Stage 7a & PG tests check Python-default state without pg_attrdef."""
    import ast
    import re
    import textwrap

    from django.db import connections
    from django.db.migrations.loader import MigrationLoader

    loader = MigrationLoader(None, load=True)
    state_0003 = loader.project_state(
        ("industryops", "0003_mou_predecessor_and_org_scope")
    )
    state_0004 = loader.project_state(
        ("industryops", "0004_student_internship_offered_default")
    )
    assert (
        state_0003.apps.get_model("industryops", "StudentInternship")
        ._meta.get_field("status")
        .default
        == StudentInternshipStatus.IN_PROGRESS
    )
    assert (
        state_0004.apps.get_model("industryops", "StudentInternship")
        ._meta.get_field("status")
        .default
        == StudentInternshipStatus.OFFERED
    )
    assert (
        StudentInternship._meta.get_field("status").default
        == StudentInternshipStatus.OFFERED
    )
    assert "uq_student_internships_tenant_id_id" in {
        c.name for c in StudentInternship._meta.constraints
    }

    mig_0004 = loader.get_migration(
        "industryops", "0004_student_internship_offered_default"
    )
    conn = connections["default"]
    orig_ensure = conn.ensure_connection
    conn.ensure_connection = lambda: None  # type: ignore[method-assign]
    try:
        fwd_ed = conn.schema_editor(collect_sql=True, atomic=False)
        fwd_ed.deferred_sql = []
        mig_0004.operations[0].database_forwards(
            "industryops", fwd_ed, state_0003, state_0004
        )
        rev_ed = conn.schema_editor(collect_sql=True, atomic=False)
        rev_ed.deferred_sql = []
        mig_0004.operations[0].database_backwards(
            "industryops", rev_ed, state_0004, state_0003
        )
    finally:
        conn.ensure_connection = orig_ensure  # type: ignore[method-assign]
    assert fwd_ed.collected_sql == [] and fwd_ed.deferred_sql == []
    assert rev_ed.collected_sql == [] and rev_ed.deferred_sql == []

    root = Path(__file__).resolve().parents[2]
    ci_path = root / ".github" / "workflows" / "ci.yml"
    ci_data = yaml.safe_load(ci_path.read_text(encoding="utf-8"))
    steps = ci_data["jobs"]["backend-checks"]["steps"]
    stage7a = next(
        s["run"] for s in steps if str(s.get("name", "")).startswith("Stage 7a")
    )

    assert "# 7." in stage7a
    ind_stage7a = stage7a.split("# 7.", 1)[1]
    assert "industryops_mig0004_test" in ind_stage7a
    assert "migrate industryops 0003 --noinput" in ind_stage7a
    assert "migrate industryops 0004 --noinput" in ind_stage7a
    assert "DROP DATABASE IF EXISTS industryops_mig0004_test WITH (FORCE);" in (
        ind_stage7a
    )
    assert "pg_attrdef" not in ind_stage7a
    assert "MigrationLoader" in ind_stage7a
    assert "tableowner = 'labops_migrator'" in ind_stage7a
    assert "uq_student_internships_tenant_id_id" in ind_stage7a
    assert ind_stage7a.index("migrate industryops 0003 --noinput") < ind_stage7a.index(
        "migrate industryops 0004 --noinput"
    )
    for match in re.finditer(
        r"python - <<'PY'\r?\n(.*?)\r?\n\s*PY", stage7a, re.DOTALL
    ):
        ast.parse(textwrap.dedent(match.group(1)))

    pg_test_src = (
        root / "backend" / "tests" / "test_phase6_m64_postgres.py"
    ).read_text(encoding="utf-8")
    assert 'call_command("migrate"' not in pg_test_src
    assert "pg_attrdef" not in pg_test_src
    assert "MigrationRecorder" in pg_test_src
    assert "MigrationLoader" in pg_test_src
    assert "uq_student_internships_tenant_id_id" in pg_test_src
    assert "uq_std_intern_tenant_id_id" not in pg_test_src
    assert "ALTER TABLE student_internships" in pg_test_src
    assert "InternshipApplicationStatus.SHORTLISTED" in pg_test_src
