"""Offline unit, view, serializer, and OpenAPI contract tests for ResearchOps M5.3."""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.db import IntegrityError
from django.urls import resolve
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    SubscriptionExpiredError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.quotas import (
    CommercialQuotaProvider,
    SubscriptionAccessState,
    register_commercial_quota_provider,
)
from apps.core.storage import ObjectStorageConfig
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.organizations.models import MembershipStatus, ScopeLevel
from apps.researchops.enums import (
    GuideRole,
    ProjectDocumentType,
    ProjectMemberRole,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.researchops.models import (
    FacultyProfile,
    ProjectDocument,
    ProjectGuide,
    ResearchMilestone,
    ResearchProject,
    ResearchProjectMember,
    StudentProfile,
)
from apps.researchops.serializers import (
    ProjectDocumentAttachSerializer,
    ProjectDocumentUploadUrlRequestSerializer,
    ProjectGuideAssignSerializer,
    ProjectMemberCreateSerializer,
)
from apps.researchops.services import (
    add_project_member,
    assign_project_guide,
    attach_project_document,
    create_project_document_download_url,
    create_project_document_upload_url,
    deactivate_project_guide,
    deactivate_project_member,
    detach_project_document,
    list_project_documents,
    list_project_guides,
    list_project_members,
    require_eligible_faculty_guide,
    validate_researchops_file_for_linking,
)
from apps.researchops.views import (
    ProjectDocumentDetailView,
    ProjectDocumentDownloadUrlView,
    ProjectDocumentListAttachView,
    ProjectDocumentUploadUrlView,
    ProjectGuideDetailView,
    ProjectGuideListAssignView,
    ProjectMemberDetailView,
    ProjectMemberListCreateView,
)
from apps.subscriptions.models import SubscriptionStatus

pytestmark = pytest.mark.unit


class _OfflineQuotaProvider(CommercialQuotaProvider):
    def __init__(self, *, write_restricted: bool = False) -> None:
        self.write_restricted = write_restricted

    def check_and_reserve_quota(
        self,
        *,
        tenant_id: uuid.UUID,
        entitlement_key: str,
        requested_delta: int = 1,
        lock_for_update: bool = True,
        verify_within_limit: bool = False,
        allow_write_restricted: bool = False,
    ) -> None:
        del (
            tenant_id,
            entitlement_key,
            requested_delta,
            lock_for_update,
            verify_within_limit,
            allow_write_restricted,
        )

    def get_subscription_state(
        self, *, tenant_id: uuid.UUID
    ) -> SubscriptionAccessState | None:
        del tenant_id
        if self.write_restricted:
            return SubscriptionAccessState(
                status=SubscriptionStatus.GRACE_PERIOD,
                is_write_restricted=True,
            )
        return SubscriptionAccessState(
            status=SubscriptionStatus.ACTIVE,
            is_write_restricted=False,
        )


def _offline_tenant(tid: uuid.UUID) -> tuple[Any, Any, Any]:
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
    return (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
    )


def _fake_scope(
    *,
    membership_id: uuid.UUID,
    scope_level: str = ScopeLevel.TENANT,
) -> MagicMock:
    membership = MagicMock()
    membership.id = membership_id
    scope = MagicMock()
    scope.membership = membership
    scope.scope_level = scope_level
    scope.allows_object.return_value = True
    return scope


def _fake_member(*, tenant_id: uuid.UUID, membership_id: uuid.UUID) -> MagicMock:
    m = MagicMock()
    m.id = membership_id
    m.tenant_id = tenant_id
    m.status = MembershipStatus.ACTIVE
    m.designation = "Professor"
    m.user = MagicMock(full_name="Dr. Asha Verma", status="ACTIVE")
    return m


def _sample_project(*, tenant_id: uuid.UUID, owner_id: uuid.UUID) -> ResearchProject:
    return ResearchProject(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        campus_id=uuid.uuid4(),
        department_id=uuid.uuid4(),
        project_code="RP-M53-01",
        title="Autonomous Drone Swarm",
        project_type=ResearchProjectType.STUDENT_PROJECT,
        principal_investigator_id=owner_id,
        created_by_membership_id=owner_id,
        status=ResearchProjectStatus.IN_PROGRESS,
    )


def test_m53_team_membership_services_list_and_guards_unit() -> None:
    """Verify M5.3 roster list, XOR, subscription & reactivation guards."""
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    actor_mid = uuid.uuid4()
    staff_mid = uuid.uuid4()
    student_id = uuid.uuid4()
    scope = _fake_scope(membership_id=actor_mid)
    proj = _sample_project(tenant_id=tid, owner_id=actor_mid)
    perms_view = frozenset({"researchops.projects.view"})
    perms_write = frozenset(
        {"researchops.projects.view", "researchops.projects.update"}
    )

    with pytest.raises(TenantContextMissingError):
        list_project_members(
            tenant_id=tid,
            project_id=proj.id,
            scope=scope,
            caller_permissions=perms_view,
        )

    register_commercial_quota_provider(_OfflineQuotaProvider(write_restricted=True))
    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        with pytest.raises(SubscriptionExpiredError):
            add_project_member(
                tenant_id=tid,
                project_id=proj.id,
                membership_id=staff_mid,
                scope=scope,
                caller_permissions=perms_write,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
        with pytest.raises(SubscriptionExpiredError):
            deactivate_project_member(
                tenant_id=tid,
                project_id=proj.id,
                member_row_id=uuid.uuid4(),
                scope=scope,
                caller_permissions=perms_write,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )

        register_commercial_quota_provider(
            _OfflineQuotaProvider(write_restricted=False)
        )

        with pytest.raises(PermissionDeniedDomainError):
            list_project_members(
                tenant_id=tid,
                project_id=proj.id,
                scope=scope,
                caller_permissions=frozenset({"researchops.students.manage"}),
            )

        with pytest.raises(PermissionDeniedDomainError):
            add_project_member(
                tenant_id=tid,
                project_id=proj.id,
                membership_id=staff_mid,
                scope=scope,
                caller_permissions=perms_view,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )

        # Cancelled project blocks both add and deactivate
        cancelled = _sample_project(tenant_id=tid, owner_id=actor_mid)
        cancelled.status = ResearchProjectStatus.CANCELLED
        with (
            patch("apps.researchops.services.teams.transaction.atomic"),
            patch(
                "apps.researchops.services.teams.require_active_membership",
                return_value=_fake_member(tenant_id=tid, membership_id=actor_mid),
            ),
            patch(
                "apps.researchops.services.teams.get_project_for_scope",
                return_value=cancelled,
            ),
        ):
            with pytest.raises(InvalidStateTransitionError):
                add_project_member(
                    tenant_id=tid,
                    project_id=cancelled.id,
                    membership_id=staff_mid,
                    scope=scope,
                    caller_permissions=perms_write,
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )
            with pytest.raises(InvalidStateTransitionError):
                deactivate_project_member(
                    tenant_id=tid,
                    project_id=cancelled.id,
                    member_row_id=uuid.uuid4(),
                    scope=scope,
                    caller_permissions=perms_write,
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )

        # Same-day staff reactivation emits outbox notice with unique key
        staff_row = ResearchProjectMember(
            id=uuid.uuid4(),
            tenant_id=tid,
            research_project_id=proj.id,
            membership_id=staff_mid,
            member_role=ProjectMemberRole.TEAM_MEMBER,
            joined_at=timezone.localdate(),
            is_active=False,
        )
        staff_row.save = MagicMock()  # type: ignore[method-assign]
        student_row = ResearchProjectMember(
            id=uuid.uuid4(),
            tenant_id=tid,
            research_project_id=proj.id,
            student_profile_id=student_id,
            member_role=ProjectMemberRole.STUDENT_LEAD,
            joined_at=date(2026, 12, 7),
            is_active=True,
        )
        with (
            patch("apps.researchops.services.teams.transaction.atomic"),
            patch(
                "apps.researchops.services.teams.require_active_membership",
                return_value=_fake_member(tenant_id=tid, membership_id=staff_mid),
            ),
            patch(
                "apps.researchops.services.teams.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.teams.ResearchProjectMember") as mock_rpm,
            patch("apps.researchops.services.teams.AuditService"),
            patch("apps.researchops.services.teams.OutboxService") as mock_outbox,
        ):
            rpm_lock = (
                mock_rpm.objects.for_tenant.return_value.select_for_update.return_value
            )
            rpm_lock.filter.return_value.first.return_value = staff_row
            reactivated = add_project_member(
                tenant_id=tid,
                project_id=proj.id,
                membership_id=staff_mid,
                member_role=ProjectMemberRole.CO_PI,
                scope=scope,
                caller_permissions=perms_write,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
            assert reactivated.is_active is True
            assert reactivated.member_role == ProjectMemberRole.CO_PI
            assert mock_outbox.publish.called
            idem = mock_outbox.publish.call_args.kwargs["idempotency_key"]
            assert idem.startswith(f"prj_mem:{staff_row.id}:active:")
            assert "T" in idem

            # Missing member row -> 404 on deactivate
            rpm_lock.filter.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                deactivate_project_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    member_row_id=uuid.uuid4(),
                    scope=scope,
                    caller_permissions=perms_write,
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )

        # list_project_members batch-enriches STAFF & STUDENT distinctions
        with (
            patch(
                "apps.researchops.services.teams.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.teams.ResearchProjectMember") as mock_rpm,
            patch("apps.researchops.services.teams.Membership") as mock_mem,
            patch("apps.researchops.services.teams.StudentProfile") as mock_stu,
        ):
            qs = mock_rpm.objects.for_tenant.return_value.filter.return_value
            qs.filter.return_value.order_by.return_value = [staff_row, student_row]
            qs.order_by.return_value = [staff_row, student_row]
            mock_mem.objects.for_tenant.return_value.select_related.return_value.filter.return_value = [  # noqa: E501
                _fake_member(tenant_id=tid, membership_id=staff_mid)
            ]
            mock_stu.objects.for_tenant.return_value.filter.return_value.only.return_value = [  # noqa: E501
                StudentProfile(
                    id=student_id,
                    tenant_id=tid,
                    campus_id=proj.campus_id,
                    department_id=proj.department_id,
                    roll_number="23ECE01",
                    full_name="Aarav Mehta",
                    program="B.Tech ECE",
                )
            ]
            roster = list_project_members(
                tenant_id=tid,
                project_id=proj.id,
                scope=scope,
                caller_permissions=perms_view,
                include_inactive=False,
            )
            assert len(roster) == 2
            assert roster[0].participant_type == "STAFF"
            assert roster[0].display_name == "Dr. Asha Verma"
            assert roster[0].roll_number is None
            assert roster[1].participant_type == "STUDENT"
            assert roster[1].roll_number == "23ECE01"
            assert roster[1].program == "B.Tech ECE"
            assert roster[1].designation is None


def test_m53_guide_allocation_list_and_guards_unit() -> None:
    """Verify M5.3 guide listing, subscription guard, RBAC, and history preservation."""
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    actor_mid = uuid.uuid4()
    guide_mid = uuid.uuid4()
    scope = _fake_scope(membership_id=actor_mid)
    proj = _sample_project(tenant_id=tid, owner_id=actor_mid)
    perms_view = frozenset({"researchops.projects.view"})
    perms_approve = frozenset(
        {"researchops.projects.view", "researchops.projects.approve"}
    )

    register_commercial_quota_provider(_OfflineQuotaProvider(write_restricted=True))
    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        with pytest.raises(SubscriptionExpiredError):
            assign_project_guide(
                tenant_id=tid,
                project_id=proj.id,
                guide_membership_id=guide_mid,
                scope=scope,
                caller_permissions=perms_approve,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
        with pytest.raises(SubscriptionExpiredError):
            deactivate_project_guide(
                tenant_id=tid,
                project_id=proj.id,
                guide_row_id=uuid.uuid4(),
                scope=scope,
                caller_permissions=perms_approve,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )

        register_commercial_quota_provider(
            _OfflineQuotaProvider(write_restricted=False)
        )

        with pytest.raises(PermissionDeniedDomainError):
            list_project_guides(
                tenant_id=tid,
                project_id=proj.id,
                scope=scope,
                caller_permissions=frozenset(),
            )

        rejected = _sample_project(tenant_id=tid, owner_id=actor_mid)
        rejected.status = ResearchProjectStatus.REJECTED
        with (
            patch("apps.researchops.services.teams.transaction.atomic"),
            patch(
                "apps.researchops.services.teams.require_active_membership",
                return_value=_fake_member(tenant_id=tid, membership_id=actor_mid),
            ),
            patch(
                "apps.researchops.services.teams.get_project_for_scope",
                return_value=rejected,
            ),
        ):
            with pytest.raises(InvalidStateTransitionError):
                assign_project_guide(
                    tenant_id=tid,
                    project_id=rejected.id,
                    guide_membership_id=guide_mid,
                    scope=scope,
                    caller_permissions=perms_approve,
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )
            with pytest.raises(InvalidStateTransitionError):
                deactivate_project_guide(
                    tenant_id=tid,
                    project_id=rejected.id,
                    guide_row_id=uuid.uuid4(),
                    scope=scope,
                    caller_permissions=perms_approve,
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )

        # New PRIMARY_GUIDE insert + IntegrityError conflict mapping + list enrichment
        guide_row = ProjectGuide(
            id=uuid.uuid4(),
            tenant_id=tid,
            research_project_id=proj.id,
            guide_membership_id=guide_mid,
            guide_role=GuideRole.PRIMARY_GUIDE,
            assigned_by_membership_id=actor_mid,
            assigned_at=timezone.now(),
            is_active=True,
        )
        valid_profile = FacultyProfile(
            id=uuid.uuid4(),
            tenant_id=tid,
            membership_id=guide_mid,
            campus_id=proj.campus_id,
            department_id=proj.department_id,
        )
        with (
            patch("apps.researchops.services.teams.transaction.atomic"),
            patch(
                "apps.researchops.services.teams.require_active_membership",
                side_effect=[
                    _fake_member(tenant_id=tid, membership_id=actor_mid),
                    _fake_member(tenant_id=tid, membership_id=guide_mid),
                ],
            ),
            patch("apps.researchops.services.teams.MembershipRole") as mock_mr,
            patch("apps.researchops.services.teams.Role") as mock_role,
            patch("apps.researchops.services.teams.FacultyProfile") as mock_fp,
            patch(
                "apps.researchops.services.teams.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.teams.ProjectGuide") as mock_pg,
        ):
            mock_mr.objects.filter.return_value.values_list.return_value = [
                uuid.uuid4()
            ]
            mock_role.objects.filter.return_value.exists.return_value = True
            mock_fp.objects.for_tenant.return_value.filter.return_value.select_for_update.return_value.only.return_value.first.return_value = valid_profile  # noqa: E501
            pg_lock = (
                mock_pg.objects.for_tenant.return_value.select_for_update.return_value
            )
            pg_lock.filter.return_value = []
            mock_pg.objects.create.side_effect = IntegrityError("uq_active_primary")
            with pytest.raises(DuplicateResourceError):
                assign_project_guide(
                    tenant_id=tid,
                    project_id=proj.id,
                    guide_membership_id=guide_mid,
                    guide_role=GuideRole.PRIMARY_GUIDE,
                    scope=scope,
                    caller_permissions=perms_approve,
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )

        with (
            patch(
                "apps.researchops.services.teams.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.teams.ProjectGuide") as mock_pg,
            patch("apps.researchops.services.teams.Membership") as mock_mem,
        ):
            qs = mock_pg.objects.for_tenant.return_value.filter.return_value
            qs.order_by.return_value = [guide_row]
            mock_mem.objects.for_tenant.return_value.select_related.return_value.filter.return_value = [  # noqa: E501
                _fake_member(tenant_id=tid, membership_id=guide_mid),
                _fake_member(tenant_id=tid, membership_id=actor_mid),
            ]
            guides = list_project_guides(
                tenant_id=tid,
                project_id=proj.id,
                scope=scope,
                caller_permissions=perms_view,
                include_inactive=True,
            )
            assert len(guides) == 1
            assert guides[0].guide_role == GuideRole.PRIMARY_GUIDE
            assert guides[0].guide_name == "Dr. Asha Verma"
            assert guides[0].assigned_by_name == "Dr. Asha Verma"


def test_m53_project_document_services_unit() -> None:
    """Verify M5.3 document linking, unlinking, upload, download & shared auth."""
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    actor_mid = uuid.uuid4()
    other_mid = uuid.uuid4()
    proj = _sample_project(tenant_id=tid, owner_id=actor_mid)
    ms_id = uuid.uuid4()
    fid = uuid.uuid4()
    doc_id = uuid.uuid4()
    scope_dept = _fake_scope(membership_id=actor_mid, scope_level=ScopeLevel.DEPARTMENT)
    scope_tenant = _fake_scope(membership_id=actor_mid, scope_level=ScopeLevel.TENANT)
    perms_write = frozenset(
        {"researchops.projects.view", "researchops.projects.update"}
    )
    perms_view = frozenset({"researchops.projects.view"})
    register_commercial_quota_provider(_OfflineQuotaProvider(write_restricted=False))

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        # Quarantined / infected rejected cleanly
        with patch("apps.researchops.services.documents.FileRecord") as mock_fr:
            mock_fr.objects.for_tenant.return_value.filter.return_value.first.return_value = MagicMock(  # noqa: E501
                id=fid,
                module=DocumentModule.RESEARCHOPS,
                upload_status=FileUploadStatus.QUARANTINED,
                scan_status=FileScanStatus.INFECTED,
            )
            with pytest.raises(LabOpsAPIError) as exc_info:
                validate_researchops_file_for_linking(tenant_id=tid, file_record_id=fid)
            assert exc_info.value.status_code == 403
            assert exc_info.value.error_code == "DOCUMENT_QUARANTINED"

        # Non-TENANT hijacking another uploader's unlinked file rejected
        other_file = FileRecord(
            id=fid,
            tenant_id=tid,
            module=DocumentModule.RESEARCHOPS,
            original_filename="proposal.pdf",
            s3_key=f"tenants/{tid}/RESEARCHOPS/project/{fid}_proposal.pdf",
            mime_type="application/pdf",
            size_bytes=128,
            upload_status=FileUploadStatus.AVAILABLE,
            scan_status=FileScanStatus.CLEAN,
            uploaded_by_membership_id=other_mid,
        )
        with (
            patch("apps.researchops.services.documents.FileRecord") as mock_fr,
            patch("apps.researchops.services.documents.ProjectDocument") as mock_pd,
        ):
            mock_fr.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = other_file  # noqa: E501
            mock_pd.objects.for_tenant.return_value.filter.return_value.exists.return_value = False  # noqa: E501
            with pytest.raises(PermissionDeniedDomainError):
                validate_researchops_file_for_linking(
                    tenant_id=tid,
                    file_record_id=fid,
                    lock_for_update=True,
                    scope=scope_dept,
                    caller_membership_id=actor_mid,
                    check_unlinked_ownership=True,
                    exclude_project_id=proj.id,
                    ensure_unattached=True,
                )

        # Already attached to another project -> DuplicateResourceError
        own_file = FileRecord(
            id=fid,
            tenant_id=tid,
            module=DocumentModule.RESEARCHOPS,
            original_filename="proposal.pdf",
            s3_key=f"tenants/{tid}/RESEARCHOPS/project/{fid}_proposal.pdf",
            mime_type="application/pdf",
            size_bytes=128,
            upload_status=FileUploadStatus.AVAILABLE,
            scan_status=FileScanStatus.CLEAN,
            uploaded_by_membership_id=actor_mid,
        )
        with (
            patch("apps.researchops.services.documents.FileRecord") as mock_fr,
            patch("apps.researchops.services.documents.ProjectDocument") as mock_pd,
        ):
            mock_fr.objects.for_tenant.return_value.filter.return_value.first.return_value = own_file  # noqa: E501
            mock_pd.objects.for_tenant.return_value.filter.return_value.values_list.return_value = [  # noqa: E501
                uuid.uuid4()
            ]
            with pytest.raises(DuplicateResourceError, match="another research"):
                validate_researchops_file_for_linking(
                    tenant_id=tid,
                    file_record_id=fid,
                    scope=scope_tenant,
                    exclude_project_id=proj.id,
                    ensure_unattached=True,
                )

        # Validation checks on attach_project_document
        with pytest.raises(ValidationDomainError):
            attach_project_document(
                tenant_id=tid,
                project_id=proj.id,
                file_record_id=fid,
                document_type="BAD_TYPE",
                title="Doc",
                scope=scope_dept,
                caller_permissions=perms_write,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
        with pytest.raises(ValidationDomainError):
            attach_project_document(
                tenant_id=tid,
                project_id=proj.id,
                file_record_id=fid,
                document_type=ProjectDocumentType.PROPOSAL,
                title="   ",
                scope=scope_dept,
                caller_permissions=perms_write,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )

        # Boundary regression: model enforces CharField(max_length=160); reject
        # >160 chars or blank without touching ProjectDocument, FileRecord, or AuditLog
        with (
            patch("apps.researchops.services.documents.transaction.atomic"),
            patch(
                "apps.researchops.services.documents.require_active_membership",
                return_value=_fake_member(tenant_id=tid, membership_id=actor_mid),
            ),
            patch(
                "apps.researchops.services.documents.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.documents.FileRecord") as mock_fr,
            patch("apps.researchops.services.documents.ProjectDocument") as mock_pd,
            patch("apps.researchops.services.documents.Patent") as mock_pat,
            patch("apps.researchops.services.documents.PrototypeRecord") as mock_pr,
            patch("apps.researchops.services.documents.AuditService") as mock_audit,
        ):
            for bad_title in ("x" * 161, "", "   "):
                with pytest.raises(ValidationDomainError):
                    attach_project_document(
                        tenant_id=tid,
                        project_id=proj.id,
                        file_record_id=fid,
                        document_type=ProjectDocumentType.PROPOSAL,
                        title=bad_title,
                        scope=scope_dept,
                        caller_permissions=perms_write,
                        actor_user_id=uid,
                        actor_membership_id=actor_mid,
                    )
            mock_pd.objects.create.assert_not_called()
            mock_fr.objects.for_tenant.assert_not_called()
            mock_audit.log_tenant_event.assert_not_called()

            mock_fr.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = own_file  # noqa: E501
            mock_pd.objects.for_tenant.return_value.filter.return_value.values_list.return_value = []  # noqa: E501
            mock_pat.objects.for_tenant.return_value.filter.return_value.exists.return_value = False  # noqa: E501
            mock_pr.objects.for_tenant.return_value.filter.return_value.exists.return_value = False  # noqa: E501
            for raw_title, expected_title in (
                ("a" * 159, "a" * 159),
                ("b" * 160, "b" * 160),
                ("  " + ("c" * 160) + "  ", "c" * 160),
            ):
                created_stub = ProjectDocument(
                    id=doc_id,
                    tenant_id=tid,
                    research_project_id=proj.id,
                    file_record_id=fid,
                    document_type=ProjectDocumentType.PROPOSAL,
                    title=expected_title,
                    created_at=timezone.now(),
                )
                mock_pd.objects.create.return_value = created_stub
                attached = attach_project_document(
                    tenant_id=tid,
                    project_id=proj.id,
                    file_record_id=fid,
                    document_type=ProjectDocumentType.PROPOSAL,
                    title=raw_title,
                    scope=scope_dept,
                    caller_permissions=perms_write,
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )
                assert attached.title == expected_title
                assert (
                    mock_pd.objects.create.call_args.kwargs["title"] == expected_title
                )
            assert mock_audit.log_tenant_event.call_count == 3

        # Cross-project milestone rejected cleanly before creating ProjectDocument
        other_ms = ResearchMilestone(
            id=ms_id,
            tenant_id=tid,
            research_project_id=uuid.uuid4(),
            title="Other Milestone",
            due_date=date(2026, 12, 20),
        )
        with (
            patch("apps.researchops.services.documents.transaction.atomic"),
            patch(
                "apps.researchops.services.documents.require_active_membership",
                return_value=_fake_member(tenant_id=tid, membership_id=actor_mid),
            ),
            patch(
                "apps.researchops.services.documents.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.documents.ResearchMilestone") as mock_ms,
        ):
            mock_ms.objects.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = other_ms  # noqa: E501
            with pytest.raises(ValidationDomainError, match="does not belong"):
                attach_project_document(
                    tenant_id=tid,
                    project_id=proj.id,
                    file_record_id=fid,
                    document_type=ProjectDocumentType.PROPOSAL,
                    title="Project Proposal",
                    milestone_id=ms_id,
                    scope=scope_dept,
                    caller_permissions=perms_write,
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )

        # Upload URL delegates cleanly to create_presigned_upload
        valid_ms = ResearchMilestone(
            id=ms_id,
            tenant_id=tid,
            research_project_id=proj.id,
            title="Phase 1 Review",
            due_date=date(2026, 12, 20),
        )
        with (
            patch(
                "apps.researchops.services.documents.require_active_membership",
                return_value=_fake_member(tenant_id=tid, membership_id=actor_mid),
            ),
            patch(
                "apps.researchops.services.documents.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.documents.ResearchMilestone") as mock_ms,
            patch(
                "apps.researchops.services.documents.create_presigned_upload"
            ) as mock_pre,
        ):
            mock_ms.objects.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = valid_ms  # noqa: E501
            mock_pre.return_value = MagicMock(
                file_record=own_file,
                upload_url="https://s3.example/put",
                headers={"Content-Type": "application/pdf"},
                expires_in=300,
            )
            create_project_document_upload_url(
                tenant_id=tid,
                project_id=proj.id,
                original_filename="proposal.pdf",
                mime_type="application/pdf",
                size_bytes=128,
                milestone_id=ms_id,
                scope=scope_dept,
                caller_permissions=perms_write,
                uploaded_by_membership_id=actor_mid,
                actor_user_id=uid,
            )
            assert mock_pre.call_args.kwargs["module"] == DocumentModule.RESEARCHOPS
            assert mock_pre.call_args.kwargs["resource_type"] == "milestone"
            assert mock_pre.call_args.kwargs["resource_id"] == ms_id

        # Detach deletes ONLY ProjectDocument and never deletes FileRecord or S3
        doc_row = ProjectDocument(
            id=doc_id,
            tenant_id=tid,
            research_project_id=proj.id,
            milestone_id=ms_id,
            file_record_id=fid,
            document_type=ProjectDocumentType.PROPOSAL,
            title="Project Proposal",
            created_at=timezone.now(),
        )
        doc_row.delete = MagicMock()  # type: ignore[method-assign]
        with (
            patch("apps.researchops.services.documents.transaction.atomic"),
            patch(
                "apps.researchops.services.documents.require_active_membership",
                return_value=_fake_member(tenant_id=tid, membership_id=actor_mid),
            ),
            patch(
                "apps.researchops.services.documents.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.documents.ProjectDocument") as mock_pd,
            patch("apps.researchops.services.documents.AuditService") as mock_audit,
        ):
            mock_pd.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = doc_row  # noqa: E501
            detach_project_document(
                tenant_id=tid,
                project_id=proj.id,
                document_id=doc_id,
                scope=scope_dept,
                caller_permissions=perms_write,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
            doc_row.delete.assert_called_once()
            assert (
                mock_audit.log_tenant_event.call_args.kwargs["action"]
                == "researchops.project_document_detached"
            )

        # Download URL MUST invoke shared create_download_url without bypassing auth
        with (
            patch(
                "apps.researchops.services.documents.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.documents.ProjectDocument") as mock_pd,
            patch("apps.researchops.services.documents.create_download_url") as mock_dl,
        ):
            mock_pd.objects.for_tenant.return_value.filter.return_value.first.return_value = doc_row  # noqa: E501
            mock_dl.return_value = MagicMock(
                file_record=own_file,
                download_url="https://s3.example/get",
                expires_in=120,
            )
            res = create_project_document_download_url(
                tenant_id=tid,
                project_id=proj.id,
                document_id=doc_id,
                scope=scope_dept,
                caller_permissions=perms_view,
                actor_membership_id=actor_mid,
                expires_in=120,
            )
            assert res.download.download_url == "https://s3.example/get"
            assert mock_dl.call_args.kwargs["skip_permission_check"] is False
            assert mock_dl.call_args.kwargs["trusted_internal"] is False
            assert (
                mock_dl.call_args.kwargs["required_module"]
                == DocumentModule.RESEARCHOPS
            )
            assert mock_dl.call_args.kwargs["caller_scope"] is scope_dept

        # Already linked to same project -> DuplicateResourceError; Patent/Proto too
        with (
            patch("apps.researchops.services.documents.FileRecord") as mock_fr,
            patch("apps.researchops.services.documents.ProjectDocument") as mock_pd,
            patch("apps.researchops.services.documents.Patent") as mock_pat,
            patch("apps.researchops.services.documents.PrototypeRecord") as mock_pr,
        ):
            mock_fr.objects.for_tenant.return_value.filter.return_value.first.return_value = own_file  # noqa: E501
            mock_pd.objects.for_tenant.return_value.filter.return_value.values_list.return_value = [  # noqa: E501
                proj.id
            ]
            with pytest.raises(DuplicateResourceError, match="already attached"):
                validate_researchops_file_for_linking(
                    tenant_id=tid,
                    file_record_id=fid,
                    scope=scope_tenant,
                    exclude_project_id=proj.id,
                    ensure_unattached=True,
                )
            mock_pd.objects.for_tenant.return_value.filter.return_value.values_list.return_value = []  # noqa: E501
            mock_pat.objects.for_tenant.return_value.filter.return_value.exists.return_value = True  # noqa: E501
            with pytest.raises(DuplicateResourceError, match="another ResearchOps"):
                validate_researchops_file_for_linking(
                    tenant_id=tid,
                    file_record_id=fid,
                    scope=scope_tenant,
                    exclude_project_id=proj.id,
                    ensure_unattached=True,
                )
            mock_pat.objects.for_tenant.return_value.filter.return_value.exists.return_value = False  # noqa: E501
            mock_pr.objects.for_tenant.return_value.filter.return_value.exists.return_value = True  # noqa: E501
            with pytest.raises(DuplicateResourceError, match="another ResearchOps"):
                validate_researchops_file_for_linking(
                    tenant_id=tid,
                    file_record_id=fid,
                    scope=scope_tenant,
                    exclude_project_id=proj.id,
                    ensure_unattached=True,
                )

        # attach_project_document happy path + missing milestone + IntegrityError
        created_doc = ProjectDocument(
            id=doc_id,
            tenant_id=tid,
            research_project_id=proj.id,
            milestone_id=ms_id,
            file_record_id=fid,
            document_type=ProjectDocumentType.PROPOSAL,
            title="Project Proposal",
            created_at=timezone.now(),
        )
        with (
            patch("apps.researchops.services.documents.transaction.atomic"),
            patch(
                "apps.researchops.services.documents.require_active_membership",
                return_value=_fake_member(tenant_id=tid, membership_id=actor_mid),
            ),
            patch(
                "apps.researchops.services.documents.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.documents.ResearchMilestone") as mock_ms,
            patch(
                "apps.researchops.services.documents.validate_researchops_file_for_linking",  # noqa: E501
                return_value=own_file,
            ),
            patch("apps.researchops.services.documents.ProjectDocument") as mock_pd,
            patch("apps.researchops.services.documents.AuditService") as mock_audit,
        ):
            mock_ms.objects.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = None  # noqa: E501
            with pytest.raises(ResourceNotFoundDomainError):
                attach_project_document(
                    tenant_id=tid,
                    project_id=proj.id,
                    file_record_id=fid,
                    document_type=ProjectDocumentType.PROPOSAL,
                    title="Project Proposal",
                    milestone_id=ms_id,
                    scope=scope_dept,
                    caller_permissions=perms_write,
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )

            mock_ms.objects.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = ResearchMilestone(  # noqa: E501
                id=ms_id,
                tenant_id=tid,
                research_project_id=proj.id,
                title="Phase 1 Review",
                due_date=date(2026, 12, 20),
            )
            mock_pd.objects.create.return_value = created_doc
            attached = attach_project_document(
                tenant_id=tid,
                project_id=proj.id,
                file_record_id=fid,
                document_type=ProjectDocumentType.PROPOSAL,
                title="  Project Proposal  ",
                milestone_id=ms_id,
                scope=scope_dept,
                caller_permissions=perms_write,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
            assert attached is created_doc
            assert (
                mock_audit.log_tenant_event.call_args.kwargs["action"]
                == "researchops.project_document_attached"
            )
            mock_pd.objects.create.side_effect = IntegrityError("dup doc")
            with pytest.raises(DuplicateResourceError):
                attach_project_document(
                    tenant_id=tid,
                    project_id=proj.id,
                    file_record_id=fid,
                    document_type=ProjectDocumentType.PROPOSAL,
                    title="Project Proposal",
                    milestone_id=ms_id,
                    scope=scope_dept,
                    caller_permissions=perms_write,
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )

        # list_project_documents with filters + invalid document_type
        with pytest.raises(ValidationDomainError):
            list_project_documents(
                tenant_id=tid,
                project_id=proj.id,
                scope=scope_dept,
                caller_permissions=perms_view,
                document_type="BAD",
            )

        with (
            patch(
                "apps.researchops.services.documents.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.documents.ProjectDocument") as mock_pd,
            patch("apps.researchops.services.documents.FileRecord") as mock_fr,
            patch("apps.researchops.services.documents.ResearchMilestone") as mock_ms,
        ):
            mock_pd.objects.for_tenant.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
                doc_row
            ]
            mock_fr.objects.for_tenant.return_value.filter.return_value = [own_file]
            mock_ms.objects.for_tenant.return_value.filter.return_value.only.return_value = [  # noqa: E501
                valid_ms
            ]
            rows = list_project_documents(
                tenant_id=tid,
                project_id=proj.id,
                scope=scope_dept,
                caller_permissions=perms_view,
            )
            assert len(rows) == 1
            assert rows[0].milestone_title == "Phase 1 Review"
            assert rows[0].original_filename == "proposal.pdf"


def test_m53_serializers_urls_views_and_openapi_contracts_unit() -> None:
    """Verify M5.3 DRF serializers, URL resolution, views & OpenAPI v1 spec."""
    pid = uuid.uuid4()
    mid = uuid.uuid4()
    gid = uuid.uuid4()
    did = uuid.uuid4()

    # URL routing resolves to expected views
    assert (
        getattr(
            resolve(f"/api/v1/researchops/projects/{pid}/members/").func,
            "view_class",
            None,
        )
        is ProjectMemberListCreateView
    )
    assert (
        getattr(
            resolve(f"/api/v1/researchops/projects/{pid}/members/{mid}/").func,
            "view_class",
            None,
        )
        is ProjectMemberDetailView
    )
    assert (
        getattr(
            resolve(f"/api/v1/researchops/projects/{pid}/guides/").func,
            "view_class",
            None,
        )
        is ProjectGuideListAssignView
    )
    assert (
        getattr(
            resolve(f"/api/v1/researchops/projects/{pid}/guides/{gid}/").func,
            "view_class",
            None,
        )
        is ProjectGuideDetailView
    )
    assert (
        getattr(
            resolve(f"/api/v1/researchops/projects/{pid}/documents/").func,
            "view_class",
            None,
        )
        is ProjectDocumentListAttachView
    )
    assert (
        getattr(
            resolve(f"/api/v1/researchops/projects/{pid}/documents/upload-url/").func,
            "view_class",
            None,
        )
        is ProjectDocumentUploadUrlView
    )
    assert (
        getattr(
            resolve(f"/api/v1/researchops/projects/{pid}/documents/{did}/").func,
            "view_class",
            None,
        )
        is ProjectDocumentDetailView
    )
    assert (
        getattr(
            resolve(
                f"/api/v1/researchops/projects/{pid}/documents/{did}/download-url/"
            ).func,
            "view_class",
            None,
        )
        is ProjectDocumentDownloadUrlView
    )

    # Serializer validations
    bad_xor_both = ProjectMemberCreateSerializer(
        data={
            "membership_id": str(uuid.uuid4()),
            "student_profile_id": str(uuid.uuid4()),
            "member_role": ProjectMemberRole.TEAM_MEMBER,
        }
    )
    assert not bad_xor_both.is_valid()
    bad_xor_none = ProjectMemberCreateSerializer(
        data={"member_role": ProjectMemberRole.TEAM_MEMBER}
    )
    assert not bad_xor_none.is_valid()
    ok_member = ProjectMemberCreateSerializer(
        data={
            "student_profile_id": str(uuid.uuid4()),
            "member_role": ProjectMemberRole.STUDENT_LEAD,
        }
    )
    assert ok_member.is_valid(), ok_member.errors
    assert ProjectGuideAssignSerializer(
        data={
            "guide_membership_id": str(uuid.uuid4()),
            "guide_role": GuideRole.PRIMARY_GUIDE,
        }
    ).is_valid()
    assert ProjectDocumentUploadUrlRequestSerializer(
        data={
            "original_filename": "report.pdf",
            "mime_type": "application/pdf",
            "size_bytes": 1024,
        }
    ).is_valid()
    assert ProjectDocumentAttachSerializer(
        data={
            "file_record_id": str(uuid.uuid4()),
            "document_type": ProjectDocumentType.REPORT,
            "title": "Progress Report",
        }
    ).is_valid()
    for valid_title in ("a" * 159, "b" * 160):
        ok_ser = ProjectDocumentAttachSerializer(
            data={
                "file_record_id": str(uuid.uuid4()),
                "document_type": ProjectDocumentType.REPORT,
                "title": valid_title,
            }
        )
        assert ok_ser.is_valid(), ok_ser.errors
        assert ok_ser.validated_data["title"] == valid_title
    for invalid_title in ("c" * 161, "", "   "):
        bad_ser = ProjectDocumentAttachSerializer(
            data={
                "file_record_id": str(uuid.uuid4()),
                "document_type": ProjectDocumentType.REPORT,
                "title": invalid_title,
            }
        )
        assert not bad_ser.is_valid()
        assert "title" in bad_ser.errors

    # View query param, dispatch, idempotency & response handling offline
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    actor_mid = uuid.uuid4()
    factory = APIRequestFactory()
    register_commercial_quota_provider(_OfflineQuotaProvider(write_restricted=False))

    def _bind(req: Any) -> Any:
        bind_verified_request_context(
            req,
            tenant_id=tid,
            user=SimpleNamespace(
                id=uid,
                is_authenticated=True,
                is_platform_admin=False,
                status="ACTIVE",
            ),
            membership=SimpleNamespace(
                id=actor_mid,
                tenant_id=tid,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=None,
                primary_department_id=None,
                scoped_campus_ids=[],
                scoped_department_ids=[],
            ),
            session=SimpleNamespace(id=uuid.uuid4(), mfa_verified_at=timezone.now()),
            mfa_verified=True,
        )
        return req

    fake_rbac = SimpleNamespace(
        roles=("department_head",),
        permissions=frozenset(
            {
                "researchops.projects.view",
                "researchops.projects.create",
                "researchops.projects.update",
                "researchops.projects.approve",
            }
        ),
        requires_mfa=False,
    )
    c1, c2, _ = _offline_tenant(tid)
    with (
        c1,
        c2,
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=fake_rbac,
        ),
    ):
        assert (
            ProjectMemberListCreateView.as_view()(
                _bind(
                    factory.get(f"/api/v1/researchops/projects/{pid}/members/?bad=1")
                ),
                project_id=pid,
            ).status_code
            == 400
        )
        assert (
            ProjectGuideListAssignView.as_view()(
                _bind(
                    factory.get(
                        f"/api/v1/researchops/projects/{pid}/guides/"
                        "?include_inactive=maybe"
                    )
                ),
                project_id=pid,
            ).status_code
            == 400
        )
        assert (
            ProjectDocumentListAttachView.as_view()(
                _bind(
                    factory.get(
                        f"/api/v1/researchops/projects/{pid}/documents/"
                        "?milestone_id=not-uuid"
                    )
                ),
                project_id=pid,
            ).status_code
            == 400
        )
        assert (
            ProjectDocumentDownloadUrlView.as_view()(
                _bind(
                    factory.get(
                        f"/api/v1/researchops/projects/{pid}/documents/{did}/"
                        "download-url/?expires_in=abc"
                    )
                ),
                project_id=pid,
                document_id=did,
            ).status_code
            == 400
        )

        member_dto = SimpleNamespace(
            id=mid,
            research_project_id=pid,
            participant_type="STAFF",
            membership_id=actor_mid,
            student_profile_id=None,
            member_role=ProjectMemberRole.CO_PI,
            joined_at=date(2026, 12, 8),
            is_active=True,
            display_name="Dr. Asha Verma",
            designation="Professor",
            roll_number=None,
            program=None,
        )
        guide_dto = SimpleNamespace(
            id=gid,
            research_project_id=pid,
            guide_membership_id=actor_mid,
            guide_role=GuideRole.PRIMARY_GUIDE,
            assigned_by_membership_id=actor_mid,
            assigned_at=timezone.now(),
            is_active=True,
            guide_name="Dr. Asha Verma",
            guide_designation="Professor",
            assigned_by_name="Dr. Asha Verma",
        )
        doc_dto = SimpleNamespace(
            id=did,
            research_project_id=pid,
            file_record_id=uuid.uuid4(),
            milestone_id=None,
            milestone_title=None,
            document_type=ProjectDocumentType.PROPOSAL,
            title="Proposal",
            created_at=timezone.now(),
            original_filename="prop.pdf",
            mime_type="application/pdf",
            size_bytes=512,
            upload_status=FileUploadStatus.AVAILABLE,
            scan_status=FileScanStatus.CLEAN,
        )
        with (
            patch(
                "apps.researchops.views.list_project_members_queryset",
                return_value=[MagicMock()],
            ),
            patch(
                "apps.researchops.views.enrich_project_members",
                return_value=[member_dto],
            ),
            patch(
                "apps.researchops.views.add_project_member",
                return_value=MagicMock(),
            ),
            patch("apps.researchops.views.deactivate_project_member"),
        ):
            r_list_m = ProjectMemberListCreateView.as_view()(
                _bind(factory.get(f"/api/v1/researchops/projects/{pid}/members/")),
                project_id=pid,
            )
            assert r_list_m.status_code == 200
            assert r_list_m.data["count"] == 1
            r_post_m = ProjectMemberListCreateView.as_view()(
                _bind(
                    factory.post(
                        f"/api/v1/researchops/projects/{pid}/members/",
                        {
                            "membership_id": str(actor_mid),
                            "member_role": ProjectMemberRole.CO_PI,
                        },
                        format="json",
                    )
                ),
                project_id=pid,
            )
            assert r_post_m.status_code == 201
            assert (
                ProjectMemberDetailView.as_view()(
                    _bind(
                        factory.delete(
                            f"/api/v1/researchops/projects/{pid}/members/{mid}/"
                        )
                    ),
                    project_id=pid,
                    member_id=mid,
                ).status_code
                == 204
            )

        with (
            patch(
                "apps.researchops.views.list_project_guides_queryset",
                return_value=[MagicMock()],
            ),
            patch(
                "apps.researchops.views.enrich_project_guides",
                return_value=[guide_dto],
            ),
            patch(
                "apps.researchops.views.assign_project_guide",
                return_value=MagicMock(),
            ),
            patch("apps.researchops.views.deactivate_project_guide"),
            patch(
                "apps.researchops.views.execute_idempotent_operation",
                return_value=(201, {"id": str(gid)}, True),
            ) as mock_idem,
        ):
            r_list_g = ProjectGuideListAssignView.as_view()(
                _bind(factory.get(f"/api/v1/researchops/projects/{pid}/guides/")),
                project_id=pid,
            )
            assert r_list_g.status_code == 200
            r_post_g = ProjectGuideListAssignView.as_view()(
                _bind(
                    factory.post(
                        f"/api/v1/researchops/projects/{pid}/guides/",
                        {
                            "guide_membership_id": str(actor_mid),
                            "guide_role": GuideRole.PRIMARY_GUIDE,
                        },
                        format="json",
                        HTTP_IDEMPOTENCY_KEY="g-replay-1",
                    )
                ),
                project_id=pid,
            )
            assert r_post_g.status_code == 201
            assert r_post_g["X-Idempotent-Replay"] == "true"
            mock_idem.assert_called_once()
            assert (
                ProjectGuideDetailView.as_view()(
                    _bind(
                        factory.delete(
                            f"/api/v1/researchops/projects/{pid}/guides/{gid}/"
                        )
                    ),
                    project_id=pid,
                    guide_id=gid,
                ).status_code
                == 204
            )

        with (
            patch(
                "apps.researchops.views.list_project_documents_queryset",
                return_value=[MagicMock()],
            ),
            patch(
                "apps.researchops.views.enrich_project_documents",
                return_value=[doc_dto],
            ),
            patch(
                "apps.researchops.views.attach_project_document",
                return_value=MagicMock(),
            ) as mock_attach_doc,
            patch("apps.researchops.views.detach_project_document"),
            patch(
                "apps.researchops.views.create_project_document_upload_url",
                return_value=SimpleNamespace(
                    file_record=SimpleNamespace(
                        id=uuid.uuid4(),
                        s3_key=f"tenants/{tid}/RESEARCHOPS/project/a.pdf",
                    ),
                    upload_url="https://s3.example/put",
                    headers={"Content-Type": "application/pdf"},
                    expires_in=300,
                ),
            ),
            patch("apps.researchops.views.enforce_rate_limit"),
            patch(
                "apps.researchops.views.create_project_document_download_url",
                return_value=SimpleNamespace(
                    document=SimpleNamespace(id=did),
                    download=SimpleNamespace(
                        file_record=SimpleNamespace(
                            id=doc_dto.file_record_id,
                            original_filename="prop.pdf",
                            mime_type="application/pdf",
                            size_bytes=512,
                        ),
                        download_url="https://s3.example/get",
                        expires_in=120,
                    ),
                ),
            ),
        ):
            assert (
                ProjectDocumentListAttachView.as_view()(
                    _bind(
                        factory.get(f"/api/v1/researchops/projects/{pid}/documents/")
                    ),
                    project_id=pid,
                ).status_code
                == 200
            )
            for bad_title in ("x" * 161, "", "   "):
                assert (
                    ProjectDocumentListAttachView.as_view()(
                        _bind(
                            factory.post(
                                f"/api/v1/researchops/projects/{pid}/documents/",
                                {
                                    "file_record_id": str(doc_dto.file_record_id),
                                    "document_type": ProjectDocumentType.PROPOSAL,
                                    "title": bad_title,
                                },
                                format="json",
                            )
                        ),
                        project_id=pid,
                    ).status_code
                    == 400
                )
            mock_attach_doc.assert_not_called()

            for ok_title in ("Proposal", "a" * 159, "b" * 160):
                assert (
                    ProjectDocumentListAttachView.as_view()(
                        _bind(
                            factory.post(
                                f"/api/v1/researchops/projects/{pid}/documents/",
                                {
                                    "file_record_id": str(doc_dto.file_record_id),
                                    "document_type": ProjectDocumentType.PROPOSAL,
                                    "title": ok_title,
                                },
                                format="json",
                            )
                        ),
                        project_id=pid,
                    ).status_code
                    == 201
                )
            assert (
                ProjectDocumentUploadUrlView.as_view()(
                    _bind(
                        factory.post(
                            f"/api/v1/researchops/projects/{pid}/documents/upload-url/",
                            {
                                "original_filename": "prop.pdf",
                                "mime_type": "application/pdf",
                                "size_bytes": 512,
                            },
                            format="json",
                        )
                    ),
                    project_id=pid,
                ).status_code
                == 201
            )
            assert (
                ProjectDocumentDetailView.as_view()(
                    _bind(
                        factory.delete(
                            f"/api/v1/researchops/projects/{pid}/documents/{did}/"
                        )
                    ),
                    project_id=pid,
                    document_id=did,
                ).status_code
                == 204
            )
            assert (
                ProjectDocumentDownloadUrlView.as_view()(
                    _bind(
                        factory.get(
                            f"/api/v1/researchops/projects/{pid}/documents/{did}/"
                            "download-url/?expires_in=120"
                        )
                    ),
                    project_id=pid,
                    document_id=did,
                ).status_code
                == 200
            )

    # OpenAPI schema file verification (zero GOV-015 leaks, M5.3 paths present)
    schema_path = Path(__file__).resolve().parents[1] / "schema" / "openapi-v1.yaml"
    raw_yaml = schema_path.read_text(encoding="utf-8")
    assert "labops.bookings.view" not in raw_yaml
    spec = yaml.safe_load(raw_yaml)
    paths = spec["paths"]
    expected_ops = {
        "/api/v1/researchops/projects/{project_id}/members/": {"get", "post"},
        "/api/v1/researchops/projects/{project_id}/members/{member_id}/": {"delete"},
        "/api/v1/researchops/projects/{project_id}/guides/": {"get", "post"},
        "/api/v1/researchops/projects/{project_id}/guides/{guide_id}/": {"delete"},
        "/api/v1/researchops/projects/{project_id}/documents/": {"get", "post"},
        "/api/v1/researchops/projects/{project_id}/documents/upload-url/": {"post"},
        "/api/v1/researchops/projects/{project_id}/documents/{document_id}/": {
            "delete"
        },
        (
            "/api/v1/researchops/projects/{project_id}/documents/"
            "{document_id}/download-url/"
        ): {"get"},
    }
    for path_str, expected_methods in expected_ops.items():
        assert path_str in paths, f"Missing OpenAPI path: {path_str}"
        assert expected_methods <= set(paths[path_str].keys())
    attach_props = spec["components"]["schemas"]["ProjectDocumentAttachRequest"][
        "properties"
    ]
    assert attach_props["title"]["maxLength"] == 160
    _ = ObjectStorageConfig


def test_m53_faculty_guide_eligibility_and_rollback_unit() -> None:
    """Verify server-side faculty guide eligibility and zero-side-effect failure."""
    tid = uuid.uuid4()
    other_tid = uuid.uuid4()
    uid = uuid.uuid4()
    actor_mid = uuid.uuid4()
    fac_mid = uuid.uuid4()
    co_mid = uuid.uuid4()
    proj = _sample_project(tenant_id=tid, owner_id=actor_mid)
    scope = _fake_scope(membership_id=actor_mid)
    perms_approve = frozenset(
        {"researchops.projects.view", "researchops.projects.approve"}
    )
    register_commercial_quota_provider(_OfflineQuotaProvider(write_restricted=False))

    def _member_stub(
        mid: uuid.UUID,
        *,
        m_status: str = MembershipStatus.ACTIVE,
        u_status: str = UserStatus.ACTIVE,
        designation: str = "Professor",
    ) -> MagicMock:
        m = _fake_member(tenant_id=tid, membership_id=mid)
        m.status = m_status
        m.designation = designation
        m.user.status = u_status
        return m

    existing_primary = ProjectGuide(
        id=uuid.uuid4(),
        tenant_id=tid,
        research_project_id=proj.id,
        guide_membership_id=co_mid,
        guide_role=GuideRole.PRIMARY_GUIDE,
        assigned_by_membership_id=actor_mid,
        is_active=True,
    )
    existing_primary.save = MagicMock()  # type: ignore[method-assign]
    inactive_hist = ProjectGuide(
        id=uuid.uuid4(),
        tenant_id=tid,
        research_project_id=proj.id,
        guide_membership_id=fac_mid,
        guide_role=GuideRole.CO_GUIDE,
        assigned_by_membership_id=actor_mid,
        is_active=False,
    )
    inactive_hist.save = MagicMock()  # type: ignore[method-assign]

    valid_profile = FacultyProfile(
        id=uuid.uuid4(),
        tenant_id=tid,
        membership_id=fac_mid,
        campus_id=proj.campus_id,
        department_id=proj.department_id,
    )

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        # Helper requires matching tenant context & rejects invalid cases
        with (
            patch("apps.researchops.services.access.Membership") as mock_acc_mem,
            patch("apps.researchops.services.teams.MembershipRole") as mock_mr,
            patch("apps.researchops.services.teams.Role") as mock_role,
            patch("apps.researchops.services.teams.FacultyProfile") as mock_fp,
        ):
            acc_qs = mock_acc_mem.objects.select_related.return_value.filter
            # 1) Cross-tenant or missing membership -> ResourceNotFoundDomainError
            acc_qs.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                require_eligible_faculty_guide(
                    tenant_id=tid, guide_membership_id=fac_mid
                )

            # 2) Inactive membership (SUSPENDED) -> ValidationDomainError
            acc_qs.return_value.first.return_value = _member_stub(
                fac_mid, m_status=MembershipStatus.SUSPENDED
            )
            with pytest.raises(ValidationDomainError, match="ACTIVE"):
                require_eligible_faculty_guide(
                    tenant_id=tid, guide_membership_id=fac_mid
                )

            # 3) Inactive user (DISABLED) -> ValidationDomainError
            acc_qs.return_value.first.return_value = _member_stub(
                fac_mid, u_status=UserStatus.DISABLED
            )
            with pytest.raises(ValidationDomainError, match="user account"):
                require_eligible_faculty_guide(
                    tenant_id=tid, guide_membership_id=fac_mid
                )

            # 4) Active member with faculty_member-looking designation but non-faculty
            #    role (e.g. HOD / Coordinator / custom display name) -> ValidationError
            acc_qs.return_value.first.return_value = _member_stub(
                fac_mid, designation="Faculty Member"
            )
            mock_mr.objects.filter.return_value.values_list.return_value = []
            with pytest.raises(ValidationDomainError, match="faculty_member"):
                require_eligible_faculty_guide(
                    tenant_id=tid, guide_membership_id=fac_mid
                )

            mock_mr.objects.filter.return_value.values_list.return_value = [
                uuid.uuid4()
            ]
            mock_role.objects.filter.return_value.exists.return_value = False
            with pytest.raises(ValidationDomainError, match="faculty_member"):
                require_eligible_faculty_guide(
                    tenant_id=tid, guide_membership_id=fac_mid
                )

            # 5) Active faculty_member without FacultyProfile -> ValidationDomainError
            mock_role.objects.filter.return_value.exists.return_value = True
            mock_fp.objects.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = None  # noqa: E501
            with pytest.raises(ValidationDomainError, match="FacultyProfile"):
                require_eligible_faculty_guide(
                    tenant_id=tid, guide_membership_id=fac_mid
                )

            # 6) Cross-tenant FacultyProfile object fails closed
            mock_fp.objects.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = FacultyProfile(  # noqa: E501
                id=uuid.uuid4(),
                tenant_id=other_tid,
                membership_id=fac_mid,
                campus_id=proj.campus_id,
                department_id=proj.department_id,
            )
            with pytest.raises(ValidationDomainError, match="FacultyProfile"):
                require_eligible_faculty_guide(
                    tenant_id=tid, guide_membership_id=fac_mid
                )

            # 7) Valid active faculty_member + same-tenant FacultyProfile passes
            mock_fp.objects.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = valid_profile  # noqa: E501
            g_ok, fp_ok = require_eligible_faculty_guide(
                tenant_id=tid, guide_membership_id=fac_mid
            )
            assert g_ok.id == fac_mid
            assert fp_ok.id == valid_profile.id

        # Side-effect invariant inside assign_project_guide on rejection
        for err in (
            ValidationDomainError("Ineligible guide"),
            ResourceNotFoundDomainError("Missing guide"),
        ):
            with (
                patch("apps.researchops.services.teams.transaction.atomic"),
                patch(
                    "apps.researchops.services.teams.require_active_membership",
                    return_value=_member_stub(actor_mid),
                ),
                patch(
                    "apps.researchops.services.teams.get_project_for_scope",
                    return_value=proj,
                ),
                patch(
                    "apps.researchops.services.teams.require_eligible_faculty_guide",
                    side_effect=err,
                ),
                patch("apps.researchops.services.teams.ProjectGuide") as mock_pg,
                patch("apps.researchops.services.teams.AuditService") as mock_audit,
                patch("apps.researchops.services.teams.OutboxService") as mock_outbox,
            ):
                pg_qs = MagicMock()
                pg_qs.__iter__.return_value = iter([existing_primary, inactive_hist])
                mock_pg.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value = pg_qs  # noqa: E501
                with pytest.raises(type(err)):
                    assign_project_guide(
                        tenant_id=tid,
                        project_id=proj.id,
                        guide_membership_id=fac_mid,
                        guide_role=GuideRole.PRIMARY_GUIDE,
                        scope=scope,
                        caller_permissions=perms_approve,
                        actor_user_id=uid,
                        actor_membership_id=actor_mid,
                    )
                existing_primary.save.assert_not_called()
                inactive_hist.save.assert_not_called()
                mock_pg.objects.create.assert_not_called()
                mock_audit.log_tenant_event.assert_not_called()
                mock_outbox.publish.assert_not_called()
                assert existing_primary.is_active is True
                assert inactive_hist.is_active is False

        # Positive CO_GUIDE & PRIMARY_GUIDE acceptance through assign_project_guide
        co_profile = FacultyProfile(
            id=uuid.uuid4(),
            tenant_id=tid,
            membership_id=co_mid,
            campus_id=proj.campus_id,
            department_id=proj.department_id,
        )
        with (
            patch("apps.researchops.services.teams.transaction.atomic"),
            patch(
                "apps.researchops.services.teams.require_active_membership",
                side_effect=[
                    _member_stub(actor_mid),
                    _member_stub(co_mid),
                    _member_stub(actor_mid),
                    _member_stub(fac_mid),
                ],
            ),
            patch("apps.researchops.services.teams.MembershipRole") as mock_mr,
            patch("apps.researchops.services.teams.Role") as mock_role,
            patch("apps.researchops.services.teams.FacultyProfile") as mock_fp,
            patch(
                "apps.researchops.services.teams.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.teams.ProjectGuide") as mock_pg,
            patch("apps.researchops.services.teams.AuditService") as mock_audit,
            patch("apps.researchops.services.teams.OutboxService") as mock_outbox,
        ):
            mock_mr.objects.filter.return_value.values_list.return_value = [
                uuid.uuid4()
            ]
            mock_role.objects.filter.return_value.exists.return_value = True
            mock_fp.objects.for_tenant.return_value.filter.return_value.select_for_update.return_value.only.return_value.first.side_effect = [  # noqa: E501
                co_profile,
                valid_profile,
            ]
            mock_pg.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value = []  # noqa: E501
            mock_pg.objects.create.side_effect = [
                ProjectGuide(
                    id=uuid.uuid4(),
                    tenant_id=tid,
                    research_project_id=proj.id,
                    guide_membership_id=co_mid,
                    guide_role=GuideRole.CO_GUIDE,
                    assigned_by_membership_id=actor_mid,
                    is_active=True,
                ),
                ProjectGuide(
                    id=uuid.uuid4(),
                    tenant_id=tid,
                    research_project_id=proj.id,
                    guide_membership_id=fac_mid,
                    guide_role=GuideRole.PRIMARY_GUIDE,
                    assigned_by_membership_id=actor_mid,
                    is_active=True,
                ),
            ]
            g_co = assign_project_guide(
                tenant_id=tid,
                project_id=proj.id,
                guide_membership_id=co_mid,
                guide_role=GuideRole.CO_GUIDE,
                scope=scope,
                caller_permissions=perms_approve,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
            g_pri = assign_project_guide(
                tenant_id=tid,
                project_id=proj.id,
                guide_membership_id=fac_mid,
                guide_role=GuideRole.PRIMARY_GUIDE,
                scope=scope,
                caller_permissions=perms_approve,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
            assert g_co.guide_role == GuideRole.CO_GUIDE
            assert g_pri.guide_role == GuideRole.PRIMARY_GUIDE
            assert mock_audit.log_tenant_event.call_count == 2
            assert mock_outbox.publish.call_count == 2
