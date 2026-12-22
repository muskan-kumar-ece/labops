"""Offline unit, AST boundary, lock-order & contract tests for P7.3 Workflow B."""

from __future__ import annotations

import ast
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import segno
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings

from apps.core.env_validation import validate_environment
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
)
from apps.core.models import generate_uuid7
from apps.core.tenancy import _CURRENT_TENANT_ID
from apps.integrations.services import list_integration_contract_catalog
from apps.labops.enums import (
    AssetBookingMode,
    AssetOperationalStatus,
    BookingResourceType,
    BookingStatus,
    LaboratoryStatus,
    MaintenanceTicketStatus,
)
from apps.labops.events import (
    MAINTENANCE_IMPACTED_BOOKING_STATUSES,
    BookingImpactSummary,
    BookingRestorationSummary,
    flag_impacted_bookings_and_notify,
    reconcile_restored_bookings_for_resource,
)
from apps.labops.locks import (
    lock_asset_hierarchy,
    lock_laboratories_in_order,
    lock_maintenance_ticket_hierarchy,
)
from apps.labops.models import Asset, Laboratory, MaintenanceTicket
from apps.labops.qr import (
    build_asset_qr_url,
    extract_qr_lookup_code,
    normalize_qr_base_url,
    resolve_controlled_qr_base_url,
)
from apps.labops.selectors import resolve_asset_by_qr_or_code
from apps.labops.serializers import render_qr_svg
from apps.labops.services.maintenance import transition_maintenance_ticket
from apps.notifications.services import _format_event_copy
from apps.organizations.models import MembershipStatus, ScopeLevel
from apps.outbox.models import OutboxEvent
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.selectors import (
    ResearchProjectStakeholderIds,
    get_research_project_stakeholder_membership_ids,
)

pytestmark = pytest.mark.unit


@contextmanager
def _fake_tenant_ctx(tenant_id: uuid.UUID) -> Iterator[uuid.UUID]:
    token = _CURRENT_TENANT_ID.set(tenant_id)
    try:
        yield tenant_id
    finally:
        _CURRENT_TENANT_ID.reset(token)


@contextmanager
def _noop_tx(*_args: object, **_kwargs: object) -> Iterator[None]:
    yield


def _scope(
    level: str = ScopeLevel.TENANT,
    *,
    campus_ids: list[str] | None = None,
    dept_ids: list[str] | None = None,
    member_id: uuid.UUID | None = None,
) -> ScopeResolver:
    member = SimpleNamespace(
        id=member_id or generate_uuid7(),
        scope_level=level,
        status=MembershipStatus.ACTIVE,
        primary_campus_id=uuid.UUID(campus_ids[0]) if campus_ids else None,
        primary_department_id=uuid.UUID(dept_ids[0]) if dept_ids else None,
        scoped_campus_ids=list(campus_ids or []),
        scoped_department_ids=list(dept_ids or []),
    )
    return ScopeResolver(member)  # type: ignore[arg-type]


def test_qr_url_builder_validation_and_svg_encoding() -> None:
    """FND-P7-06: verify controlled base URL config, /q/ encoding & extraction."""
    assert normalize_qr_base_url("https://campus.example.edu/") == (
        "https://campus.example.edu"
    )
    assert normalize_qr_base_url("http://127.0.0.1:3000/sub/") == (
        "http://127.0.0.1:3000/sub"
    )
    for invalid_url in (
        "",
        "   ",
        "/relative/only",
        "javascript:alert(1)",
        "ftp://files.example.org",
        "https://user:secret@campus.example.edu",
        "https://campus.example.edu?foo=bar",
        "https://campus.example.edu#frag",
    ):
        assert normalize_qr_base_url(invalid_url) is None

    with override_settings(
        LABOPS_STRICT_ENV_VALIDATION=False,
        LABOPS_PUBLIC_APP_URL="https://ops.university.edu.in/",
        FRONTEND_ORIGIN="https://fallback.university.edu.in",
    ):
        expected_url = "https://ops.university.edu.in/q/LABOPS-QR-ABC123"
        assert build_asset_qr_url("LABOPS-QR-ABC123") == expected_url
        assert build_asset_qr_url("") == ""
        assert render_qr_svg("") == ""
        svg = render_qr_svg("LABOPS-QR-ABC123")
        expected_svg = str(
            segno.make(expected_url, error="m").svg_inline(
                scale=4, border=2, dark="#0f172a"
            )
        )
        assert svg == expected_svg

    with override_settings(
        LABOPS_STRICT_ENV_VALIDATION=False,
        LABOPS_PUBLIC_APP_URL="javascript:alert(1)",
        FRONTEND_ORIGIN="https://app.labops.in",
    ):
        # Invalid override falls back safely to validated FRONTEND_ORIGIN
        assert resolve_controlled_qr_base_url() == "https://app.labops.in"

    with override_settings(
        LABOPS_STRICT_ENV_VALIDATION=True,
        LABOPS_PUBLIC_APP_URL="http://localhost:3000",
        FRONTEND_ORIGIN="https://app.labops.in",
    ):
        # In non-strict runtime resolve skips strict validation unless explicit bad URL;
        # invalid URL raises ImproperlyConfigured when strict validation is enabled.
        assert resolve_controlled_qr_base_url() == "http://localhost:3000"

    with (
        override_settings(
            LABOPS_STRICT_ENV_VALIDATION=True,
            LABOPS_PUBLIC_APP_URL="javascript:bad",
            FRONTEND_ORIGIN="https://app.labops.in",
        ),
        pytest.raises(ImproperlyConfigured),
    ):
        resolve_controlled_qr_base_url()

    # Env validation rejects invalid LABOPS_PUBLIC_APP_URL in strict mode
    with (
        override_settings(
            LABOPS_STRICT_ENV_VALIDATION=True,
            DEBUG=False,
            COOKIE_SECURE=True,
            SECRET_KEY="x" * 60,
            JWT_SIGNING_KEY="y" * 60,
            MFA_ENCRYPTION_KEY="Z" * 43 + "=",
            FRONTEND_ORIGIN="https://app.labops.in",
            LABOPS_PUBLIC_APP_URL="http://localhost:3000",
            ALLOWED_HOSTS=["app.labops.in"],
        ),
        patch("apps.core.env_validation._validate_database_settings", return_value=[]),
        patch("apps.core.env_validation._validate_redis_settings", return_value=[]),
        pytest.raises(ImproperlyConfigured, match="LABOPS_PUBLIC_APP_URL"),
    ):
        validate_environment()

    # Extraction handles /q/ URLs, full URLs, query junk & raw codes cleanly
    assert (
        extract_qr_lookup_code("https://app.labops.in/q/LABOPS-QR-999?utm=scan")
        == "LABOPS-QR-999"
    )
    assert extract_qr_lookup_code("/q/LABOPS-QR-999/") == "LABOPS-QR-999"
    assert extract_qr_lookup_code("  AST-OPT-001 ") == "AST-OPT-001"
    assert extract_qr_lookup_code("") == ""

    tid = generate_uuid7()
    asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=generate_uuid7(),
        department_id=generate_uuid7(),
        laboratory_id=generate_uuid7(),
        category_id=generate_uuid7(),
        asset_code="AST-SCAN-01",
        name="UV Spec",
        qr_identifier="LABOPS-QR-SCAN01",
    )
    with _fake_tenant_ctx(tid), patch("apps.labops.selectors.Asset.objects") as m_am:
        m_am.for_tenant.return_value.filter.return_value.first.return_value = asset
        resolved = resolve_asset_by_qr_or_code(
            tenant_id=tid,
            raw_code="https://app.labops.in/q/LABOPS-QR-SCAN01",
            scope=_scope(ScopeLevel.DEPARTMENT, dept_ids=[str(asset.department_id)]),
        )
        assert resolved.id == asset.id
        m_am.for_tenant.return_value.filter.assert_called_with(
            qr_identifier="LABOPS-QR-SCAN01"
        )

        # Cross-tenant / nonexistent fails closed identically (ResourceNotFound)
        m_am.for_tenant.return_value.filter.return_value.first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError):
            resolve_asset_by_qr_or_code(
                tenant_id=tid,
                raw_code="/q/LABOPS-QR-OTHER-TENANT",
                scope=_scope(ScopeLevel.TENANT),
            )

        # Out-of-scope within same tenant denied fail-closed
        m_am.for_tenant.return_value.filter.return_value.first.return_value = asset
        with pytest.raises(PermissionDeniedDomainError):
            resolve_asset_by_qr_or_code(
                tenant_id=tid,
                raw_code="LABOPS-QR-SCAN01",
                scope=_scope(ScopeLevel.DEPARTMENT, dept_ids=[str(generate_uuid7())]),
            )


def test_repeat_outage_outbox_idempotency_and_restoration_reconciliation() -> None:
    """FND-P7-07: unique outage transition keys & fail-closed restoration clear."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mgr_id = generate_uuid7()
    lab_id = generate_uuid7()
    req_id = generate_uuid7()
    now_ts = datetime.now(UTC)

    asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=generate_uuid7(),
        department_id=generate_uuid7(),
        laboratory_id=lab_id,
        category_id=generate_uuid7(),
        asset_code="AST-M73",
        name="Raman Spectrometer",
        operational_status=AssetOperationalStatus.UNDER_MAINTENANCE,
        qr_identifier="LABOPS-QR-M73",
        is_bookable=True,
        booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
    )
    asset.updated_at = now_ts
    ticket = MaintenanceTicket(
        id=generate_uuid7(),
        tenant_id=tid,
        asset_id=asset.id,
        laboratory_id=lab_id,
        ticket_number="MNT-2026-0730",
        title="Laser cavity fault",
        description="Intermittent drop",
        status=MaintenanceTicketStatus.IN_REVIEW,
        reported_by_membership_id=mgr_id,
        updated_at=now_ts,
    )
    lab_active = Laboratory(
        id=lab_id,
        tenant_id=tid,
        campus_id=asset.campus_id,
        department_id=asset.department_id,
        laboratory_type_id=generate_uuid7(),
        code="RAMAN-01",
        name="Raman Bay",
        status=LaboratoryStatus.ACTIVE,
        is_bookable=True,
        lock_contained_assets=True,
    )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.maintenance.transaction.atomic", _noop_tx),
        patch("apps.labops.services.maintenance.MaintenanceTicket.objects") as m_tkt,
        patch("apps.labops.services.maintenance.Asset.objects") as m_ast,
        patch("apps.labops.services.maintenance.Laboratory.objects") as m_lab,
        patch.object(MaintenanceTicket, "full_clean"),
        patch.object(MaintenanceTicket, "save"),
        patch(
            "apps.labops.services.maintenance.flag_impacted_bookings_and_notify",
            return_value=BookingImpactSummary(0, (), ()),
        ) as m_flag,
        patch("apps.labops.services.maintenance.AuditService.log_tenant_event"),
    ):
        tkt_first = (
            m_tkt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first  # noqa: E501
        )
        tkt_first.return_value = ticket
        m_tkt.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
            ticket
        )
        ast_first = (
            m_ast.for_tenant.return_value.select_for_update.return_value.filter.return_value.first  # noqa: E501
        )
        ast_first.return_value = asset
        m_ast.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
            asset
        )
        m_lab.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
            lab_active
        ]

        # Repeat outage transitions on the same already-UNDER_MAINTENANCE asset emit
        # distinct transition idempotency keys rather than static ":outage".
        transition_maintenance_ticket(
            tenant_id=tid,
            ticket_id=ticket.id,
            expected_updated_at=now_ts,
            mark_asset_under_maintenance=True,
            reason="Cycle 1",
            scope=_scope(ScopeLevel.TENANT, member_id=mgr_id),
            caller_permissions=frozenset({"labops.maintenance.assign"}),
            actor_user_id=uid,
            actor_membership_id=mgr_id,
        )
        key_1 = m_flag.call_args.kwargs["idempotency_key"]

        transition_maintenance_ticket(
            tenant_id=tid,
            ticket_id=ticket.id,
            expected_updated_at=now_ts,
            mark_asset_under_maintenance=True,
            reason="Cycle 2",
            scope=_scope(ScopeLevel.TENANT, member_id=mgr_id),
            caller_permissions=frozenset({"labops.maintenance.assign"}),
            actor_user_id=uid,
            actor_membership_id=mgr_id,
        )
        key_2 = m_flag.call_args.kwargs["idempotency_key"]

        assert key_1.startswith(f"labops-maint-impact:{ticket.id}:outage:")
        assert key_2.startswith(f"labops-maint-impact:{ticket.id}:outage:")
        assert key_1 != key_2

    # Restoration reconciliation gating checks
    b_approved = SimpleNamespace(
        id=generate_uuid7(),
        resource_type=BookingResourceType.ASSET,
        laboratory_id=None,
        asset_id=asset.id,
        status=BookingStatus.APPROVED,
        impact_flagged=True,
        requested_by_membership_id=req_id,
        research_project_id=None,
        save=MagicMock(),
    )
    b_completed = SimpleNamespace(
        id=generate_uuid7(),
        resource_type=BookingResourceType.ASSET,
        laboratory_id=None,
        asset_id=asset.id,
        status=BookingStatus.COMPLETED,
        impact_flagged=True,
        requested_by_membership_id=req_id,
        research_project_id=None,
        save=MagicMock(),
    )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.events.Booking.objects") as m_bkg,
        patch("apps.labops.events.AuditService.log_tenant_event") as m_aud,
        patch("apps.labops.events.OutboxService.publish") as m_pub,
    ):
        bkg_ord = (
            m_bkg.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by  # noqa: E501
        )
        bkg_ord.return_value = [b_approved]

        # 1. Parent lab UNDER_MAINTENANCE with lock_contained_assets -> DO NOT clear
        asset.operational_status = AssetOperationalStatus.ACTIVE
        lab_locked = Laboratory(
            id=lab_id,
            tenant_id=tid,
            campus_id=asset.campus_id,
            department_id=asset.department_id,
            laboratory_type_id=generate_uuid7(),
            code="RAMAN-01",
            name="Raman Bay",
            status=LaboratoryStatus.UNDER_MAINTENANCE,
            is_bookable=True,
            lock_contained_assets=True,
        )
        summary_blocked = reconcile_restored_bookings_for_resource(
            tenant_id=tid,
            resource_type="asset",
            resource_id=asset.id,
            resource_code=asset.asset_code,
            resource_name=asset.name,
            clearance_reason="Ticket closed",
            actor_user_id=uid,
            actor_membership_id=mgr_id,
            laboratory=lab_locked,
            asset=asset,
        )
        assert summary_blocked == BookingRestorationSummary(0, (), ())
        assert b_approved.impact_flagged is True
        m_pub.assert_not_called()

        # 2. Asset not bookable -> DO NOT clear
        asset.is_bookable = False
        summary_unbookable = reconcile_restored_bookings_for_resource(
            tenant_id=tid,
            resource_type="asset",
            resource_id=asset.id,
            resource_code=asset.asset_code,
            resource_name=asset.name,
            clearance_reason="Lab active",
            actor_user_id=uid,
            actor_membership_id=mgr_id,
            laboratory=lab_active,
            asset=asset,
        )
        assert summary_unbookable.cleared_count == 0
        assert b_approved.impact_flagged is True

        # 3. Asset & parent lab healthy -> clears APPROVED/PENDING, ignores terminal
        asset.is_bookable = True
        bkg_ord.return_value = [b_approved, b_completed]
        summary_ok = reconcile_restored_bookings_for_resource(
            tenant_id=tid,
            resource_type="asset",
            resource_id=asset.id,
            resource_code=asset.asset_code,
            resource_name=asset.name,
            clearance_reason="Repair verified",
            actor_user_id=uid,
            actor_membership_id=mgr_id,
            laboratory=lab_active,
            asset=asset,
            idempotency_key="restore-key-1",
        )
        assert summary_ok.cleared_count == 1
        assert summary_ok.booking_ids == (b_approved.id,)
        assert b_approved.impact_flagged is False
        assert b_completed.impact_flagged is True
        m_aud.assert_called_once()
        m_pub.assert_called_once()
        assert m_pub.call_args.kwargs["event_type"] == "labops.booking.impact_cleared"
        assert m_pub.call_args.kwargs["data"]["restored_count"] == 1

    # Notification copy formatting for labops.booking.impact_cleared (no PII)
    ev = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type="labops.booking.impact_cleared",
        aggregate_type="asset",
        aggregate_id=asset.id,
        payload={
            "data": {
                "resource_code": "AST-M73",
                "resource_name": "Raman Spectrometer",
                "clearance_reason": "Repair verified",
                "action_url": f"/labops/assets/{asset.id}",
            }
        },
        idempotency_key="restore-notif-1",
    )
    title, body, action_url, dedup = _format_event_copy(ev)
    assert "Upcoming Booking Restored" in title and "AST-M73" in title
    assert "cleared" in body and "Repair verified" in body
    assert action_url == f"/labops/assets/{asset.id}"
    assert dedup == "restore-notif-1"


def test_cross_module_research_project_stakeholder_notifications_and_lock_order() -> (
    None
):
    """FND-P7-08: AST boundary, PI/guide stakeholder alerts & lock hierarchy order."""
    # 1. Verify apps.labops NEVER imports apps.researchops.models directly (P7.1 DAG)
    labops_root = Path(settings.BASE_DIR) / "apps" / "labops"
    violations: list[str] = []
    for py_file in labops_root.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module.startswith("apps.researchops.models"):
                    violations.append(f"{py_file.name}:{node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("apps.researchops.models"):
                        violations.append(f"{py_file.name}:{alias.name}")
    assert violations == []

    # Public contract catalog exposes researchops.project_stakeholders
    catalog = list_integration_contract_catalog()
    contract_ids = {entry["contract_id"] for entry in catalog["contracts"]}
    assert "researchops.project_stakeholders" in contract_ids

    tid = generate_uuid7()
    proj_1 = generate_uuid7()
    proj_2 = generate_uuid7()
    pi_1 = generate_uuid7()
    guide_1a = generate_uuid7()
    guide_1b_suspended = generate_uuid7()
    requester_1 = pi_1  # Deliberate overlap with PI for deduplication proof
    requester_2 = generate_uuid7()
    pi_2_missing = generate_uuid7()
    guide_2 = generate_uuid7()

    # 2. Verify get_research_project_stakeholder_membership_ids filters active members
    with (
        _fake_tenant_ctx(tid),
        patch("apps.researchops.selectors.ResearchProject.objects") as m_rp,
        patch("apps.researchops.selectors.ProjectGuide.objects") as m_pg,
        patch("apps.researchops.selectors.Membership.objects") as m_mem,
    ):
        m_rp.for_tenant.return_value.filter.return_value.only.return_value = [
            SimpleNamespace(id=proj_1, principal_investigator_id=pi_1),
            SimpleNamespace(id=proj_2, principal_investigator_id=pi_2_missing),
        ]
        m_pg.for_tenant.return_value.filter.return_value.order_by.return_value.only.return_value = [  # noqa: E501
            SimpleNamespace(research_project_id=proj_1, guide_membership_id=guide_1a),
            SimpleNamespace(
                research_project_id=proj_1,
                guide_membership_id=guide_1b_suspended,
            ),
            SimpleNamespace(research_project_id=proj_2, guide_membership_id=guide_2),
        ]
        m_mem.filter.return_value.values_list.return_value = [pi_1, guide_1a, guide_2]

        stakeholders = get_research_project_stakeholder_membership_ids(
            tenant_id=tid,
            project_ids=[proj_1, proj_2, "not-a-uuid"],
        )
        assert stakeholders[proj_1] == ResearchProjectStakeholderIds(
            research_project_id=proj_1,
            principal_investigator_id=pi_1,
            guide_membership_ids=(guide_1a,),
        )
        assert stakeholders[proj_2] == ResearchProjectStakeholderIds(
            research_project_id=proj_2,
            principal_investigator_id=None,
            guide_membership_ids=(guide_2,),
        )

    # 3. Verify flag_impacted_bookings_and_notify resolves & deduplicates PI/guides
    # with zero financial/sponsorship or student PII in payload
    bkg_1 = SimpleNamespace(
        id=generate_uuid7(),
        status=BookingStatus.APPROVED,
        impact_flagged=False,
        requested_by_membership_id=requester_1,
        research_project_id=proj_1,
        save=MagicMock(),
    )
    bkg_2 = SimpleNamespace(
        id=generate_uuid7(),
        status=BookingStatus.PENDING,
        impact_flagged=False,
        requested_by_membership_id=requester_2,
        research_project_id=proj_2,
        save=MagicMock(),
    )
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.events.Booking.objects") as m_bkg,
        patch(
            "apps.labops.events.get_research_project_stakeholder_membership_ids",
            return_value={
                proj_1: ResearchProjectStakeholderIds(
                    research_project_id=proj_1,
                    principal_investigator_id=pi_1,
                    guide_membership_ids=(guide_1a,),
                ),
                proj_2: ResearchProjectStakeholderIds(
                    research_project_id=proj_2,
                    principal_investigator_id=None,
                    guide_membership_ids=(guide_2,),
                ),
            },
        ),
        patch("apps.labops.events.AuditService.log_tenant_event"),
        patch("apps.labops.events.OutboxService.publish") as m_pub,
    ):
        m_bkg.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
            bkg_1,
            bkg_2,
        ]
        summary = flag_impacted_bookings_and_notify(
            tenant_id=tid,
            resource_type="asset",
            resource_id=generate_uuid7(),
            resource_code="AST-M73",
            resource_name="Raman Spectrometer",
            impact_reason="ASSET_UNDER_MAINTENANCE",
            detail_reason="Pump failure",
            actor_user_id=generate_uuid7(),
            actor_membership_id=generate_uuid7(),
            asset_ids=[generate_uuid7()],
            impacted_statuses=MAINTENANCE_IMPACTED_BOOKING_STATUSES,
        )
        # requester_1 == pi_1 must only appear once!
        assert summary.recipient_membership_ids == (
            requester_1,
            requester_2,
            guide_1a,
            guide_2,
        )
        payload_data = m_pub.call_args.kwargs["data"]
        assert payload_data["recipient_membership_ids"] == [
            str(m) for m in summary.recipient_membership_ids
        ]
        serialized = repr(payload_data).lower()
        for forbidden_term in (
            "sponsorship",
            "paise",
            "amount",
            "student",
            "email",
            "phone",
        ):
            assert forbidden_term not in serialized

    # Fail-closed degradation: exception in stakeholder lookup still alerts requester
    bkg_1.impact_flagged = False
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.events.Booking.objects") as m_bkg,
        patch(
            "apps.labops.events.get_research_project_stakeholder_membership_ids",
            side_effect=RuntimeError("simulated lookup outage"),
        ),
        patch("apps.labops.events.AuditService.log_tenant_event"),
        patch("apps.labops.events.OutboxService.publish"),
    ):
        m_bkg.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
            bkg_1
        ]
        degraded = flag_impacted_bookings_and_notify(
            tenant_id=tid,
            resource_type="asset",
            resource_id=generate_uuid7(),
            resource_code="AST-M73",
            resource_name="Raman Spectrometer",
            impact_reason="ASSET_UNDER_MAINTENANCE",
            actor_user_id=generate_uuid7(),
            actor_membership_id=generate_uuid7(),
            asset_ids=[generate_uuid7()],
        )
        assert degraded.recipient_membership_ids == (requester_1,)

    # 4. Verify locks.py enforces ascending UUID order and retry on concurrent lab move
    lab_hi = uuid.UUID("ffffffff-ffff-7fff-8fff-ffffffffffff")
    lab_lo = uuid.UUID("00000000-0000-7000-8000-000000000001")
    with patch("apps.labops.locks.Laboratory.objects") as m_lab:
        m_lab.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
            SimpleNamespace(id=lab_lo),
            SimpleNamespace(id=lab_hi),
        ]
        locked = lock_laboratories_in_order(
            tenant_id=tid, laboratory_ids=[lab_hi, lab_lo, None, lab_hi]
        )
        assert list(locked.keys()) == [lab_lo, lab_hi]
        filter_kwargs = m_lab.for_tenant.return_value.select_for_update.return_value.filter.call_args.kwargs  # noqa: E501
        assert filter_kwargs["id__in"] == [lab_lo, lab_hi]

    # Retry on concurrent transfer inside lock_asset_hierarchy
    asset_id = generate_uuid7()
    lab_snap = SimpleNamespace(id=asset_id, laboratory_id=lab_lo)
    lab_moved = SimpleNamespace(id=asset_id, laboratory_id=lab_hi)
    m_ast_mgr = MagicMock()
    m_lab_mgr = MagicMock()
    m_ast_mgr.for_tenant.return_value.filter.return_value.only.return_value.first.side_effect = [  # noqa: E501
        lab_snap,
        lab_moved,
    ]
    m_ast_mgr.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.side_effect = [  # noqa: E501
        lab_moved,
        lab_moved,
    ]
    m_lab_mgr.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.side_effect = [  # noqa: E501
        [SimpleNamespace(id=lab_lo)],
        [SimpleNamespace(id=lab_hi)],
    ]
    ret_lab, ret_asset, _ = lock_asset_hierarchy(
        tenant_id=tid,
        asset_id=asset_id,
        asset_manager=m_ast_mgr,
        laboratory_manager=m_lab_mgr,
    )
    assert ret_lab.id == lab_hi
    assert ret_asset.laboratory_id == lab_hi

    # Canonical acquisition sequence in lock_maintenance_ticket_hierarchy:
    # Laboratory -> Asset -> MaintenanceTicket
    call_order: list[str] = []
    tkt_id = generate_uuid7()
    tkt_obj = SimpleNamespace(id=tkt_id, asset_id=asset_id, laboratory_id=lab_lo)
    ast_obj = SimpleNamespace(id=asset_id, laboratory_id=lab_hi)

    m_t = MagicMock()
    m_a = MagicMock()
    m_l = MagicMock()

    def _rec_lab(*_a: Any, **_k: Any) -> list[Any]:
        call_order.append("Laboratory")
        return [SimpleNamespace(id=lab_lo), SimpleNamespace(id=lab_hi)]

    def _rec_ast(*_a: Any, **_k: Any) -> Any:
        call_order.append("Asset")
        return ast_obj

    def _rec_tkt(*_a: Any, **_k: Any) -> Any:
        call_order.append("MaintenanceTicket")
        return tkt_obj

    m_t.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
        tkt_obj
    )
    m_a.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
        ast_obj
    )
    m_l.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.side_effect = _rec_lab  # noqa: E501
    m_a.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.side_effect = _rec_ast  # noqa: E501
    m_t.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.side_effect = _rec_tkt  # noqa: E501

    locked_l, locked_a, locked_t = lock_maintenance_ticket_hierarchy(
        tenant_id=tid,
        ticket_id=tkt_id,
        ticket_manager=m_t,
        asset_manager=m_a,
        laboratory_manager=m_l,
    )
    assert call_order == ["Laboratory", "Asset", "MaintenanceTicket"]
    assert locked_l.id == lab_hi
    assert locked_a.id == asset_id
    assert locked_t.id == tkt_id

    # Verify segno inline SVG generation stays functional
    segno_mod: Any = segno
    svg_text = str(
        segno_mod.make(
            "https://ops.university.edu.in/q/LABOPS-QR-ABC123", error="m"
        ).svg_inline(scale=1)
    )
    assert "<svg" in svg_text
