"""Offline unit, AST, RBAC, scope, cache-namespace & contract tests for P7.6."""

from __future__ import annotations

import ast
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.auth_crypto import issue_access_jwt
from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    LabOpsAPIError,
    TenantAccessDeniedError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.core.tenancy import _CURRENT_TENANT_ID
from apps.organizations.models import (
    InstitutionRelationshipStatus,
    InstitutionRelationshipType,
    MembershipStatus,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.organizations.org_services import (
    create_relationship,
    get_relationship,
    update_relationship,
)
from apps.organizations.services import switch_session_tenant
from apps.permissions.evaluator import EvaluatedRBAC, ScopeResolver, _cache_key
from apps.subscriptions.services import sub_state_cache_key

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


def _build_api_client_ctx(
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    membership_id: uuid.UUID,
    scope_level: str,
    permissions: frozenset[str],
    roles: tuple[str, ...],
    campus_ids: list[str] | None = None,
    department_ids: list[str] | None = None,
) -> tuple[Any, Any, Any, EvaluatedRBAC, Any]:
    tenant_obj = SimpleNamespace(
        id=tenant_id,
        name="Multi-Campus University A",
        slug="multi-univ-a",
        institution_type="MULTI_CAMPUS_UNIVERSITY",
        status=TenantStatus.ACTIVE,
        timezone="Asia/Kolkata",
    )
    user_obj = SimpleNamespace(
        id=user_id,
        email="admin@univ-a.edu.in",
        full_name="Univ Admin",
        status=UserStatus.ACTIVE,
        is_authenticated=True,
        is_platform_admin=False,
        mfa_enabled=True,
    )
    member_obj = SimpleNamespace(
        id=membership_id,
        tenant_id=tenant_id,
        user_id=user_id,
        status=MembershipStatus.ACTIVE,
        scope_level=scope_level,
        primary_campus_id=uuid.UUID(campus_ids[0]) if campus_ids else None,
        primary_department_id=uuid.UUID(department_ids[0]) if department_ids else None,
        scoped_campus_ids=list(campus_ids or []),
        scoped_department_ids=list(department_ids or []),
        permission_version=1,
    )
    session_obj = SimpleNamespace(
        id=generate_uuid7(),
        user=user_obj,
        user_id=user_id,
        active_tenant_id=tenant_id,
        revoked_at=None,
        expires_at=timezone.now() + timedelta(days=1),
        mfa_verified_at=timezone.now(),
    )
    rbac_obj = EvaluatedRBAC(
        roles=roles,
        permissions=permissions,
        requires_mfa=True,
    )
    sub_state = SimpleNamespace(is_write_restricted=False)
    return tenant_obj, user_obj, member_obj, rbac_obj, (session_obj, sub_state)


def test_fnd_p7_09_relationship_services_never_use_platform_admin_context() -> None:
    """FND-P7-09: org_services relationship funcs never open platform_admin DB."""
    source_path = (
        Path(__file__).resolve().parents[1]
        / "apps"
        / "organizations"
        / "org_services.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    target_funcs = {
        "_validate_relationship_external_tenant_link",
        "get_relationship",
        "create_relationship",
        "update_relationship",
    }
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in target_funcs:
            found.add(node.name)
            for inner in ast.walk(node):
                if (
                    isinstance(inner, ast.Name)
                    and inner.id == "platform_admin_db_context"
                ):
                    raise AssertionError(
                        f"{node.name} must not call platform_admin_db_context"
                    )
                if (
                    isinstance(inner, ast.Attribute)
                    and isinstance(inner.value, ast.Name)
                    and inner.value.id == "Tenant"
                ):
                    raise AssertionError(
                        f"{node.name} must not query global Tenant model directly"
                    )
    assert found == target_funcs


def test_fnd_p7_09_non_enumerable_http_errors_for_related_tenant_probes() -> None:
    """Missing, unauthorized, and ineligible related_tenant_id return identical 400s."""
    client = APIClient()
    tid_a = generate_uuid7()
    uid_a = generate_uuid7()
    mid_a = generate_uuid7()
    tenant_obj, user_obj, member_obj, rbac_obj, extra = _build_api_client_ctx(
        tenant_id=tid_a,
        user_id=uid_a,
        membership_id=mid_a,
        scope_level=ScopeLevel.TENANT,
        permissions=frozenset({"organization.profile.manage"}),
        roles=("university_admin",),
    )
    session_obj, sub_state = extra

    missing_tid = generate_uuid7()
    unauthorized_tid = generate_uuid7()
    suspended_tid = generate_uuid7()
    invited_only_tid = generate_uuid7()

    cursor_mock = MagicMock()
    cursor_cm = MagicMock()
    cursor_cm.__enter__.return_value = cursor_mock
    cursor_cm.__exit__.return_value = False
    # Actor has active membership ONLY in suspended_tid (ineligible) & invited_only_tid
    # (not active), while unauthorized_tid & missing_tid do not appear at all.
    cursor_mock.fetchall.return_value = [
        (suspended_tid, TenantStatus.SUSPENDED, MembershipStatus.ACTIVE),
        (invited_only_tid, TenantStatus.ACTIVE, MembershipStatus.INVITED),
    ]

    payloads: list[tuple[int, str, str, dict[str, Any]]] = []
    jwt_token = issue_access_jwt(
        user_id=uid_a,
        session_id=session_obj.id,
        tenant_id=tid_a,
        membership_id=mid_a,
        mfa=True,
    )
    with (
        override_settings(DEBUG=False),
        patch("apps.core.middleware.tenant_context", _fake_tenant_ctx),
        patch("apps.core.models.active_tenant_id", return_value=tid_a),
        patch("apps.organizations.auth.tenant_context", _fake_tenant_ctx),
        patch("apps.organizations.auth.UserSession.objects.select_related") as m_mw_s,
        patch("apps.organizations.auth.Tenant.objects.filter") as m_mw_t,
        patch("apps.organizations.auth.Membership.objects.filter") as m_mw_m,
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.org_views.resolve_subscription_state",
            return_value=sub_state,
        ),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=rbac_obj,
        ),
        patch(
            "apps.organizations.org_services.connection.cursor",
            return_value=cursor_cm,
        ),
    ):
        m_mw_s.return_value.filter.return_value.first.return_value = session_obj
        m_mw_t.return_value.exclude.return_value.first.return_value = tenant_obj
        m_mw_m.return_value.first.return_value = member_obj

        client.cookies["labops_access"] = jwt_token
        for probe_tid in (
            missing_tid,
            unauthorized_tid,
            suspended_tid,
            invited_only_tid,
        ):
            resp = client.post(
                "/api/v1/organization/relationships/",
                {
                    "related_institution_name": "Probed College",
                    "relationship_type": InstitutionRelationshipType.AFFILIATED_COLLEGE,
                    "related_tenant_id": str(probe_tid),
                },
                format="json",
            )
            assert resp.status_code == 400
            err = resp.json()["error"]
            payloads.append(
                (err["status"], err["code"], err["message"], err["field_errors"])
            )

        # All 4 distinct probe categories must produce byte-for-byte identical errors
        assert len({str(p) for p in payloads}) == 1
        assert payloads[0][1] == "VALIDATION_ERROR"
        assert "related_tenant_id" in payloads[0][3]

        # Self-link rejected explicitly as caller's own tenant without DB oracle
        self_resp = client.post(
            "/api/v1/organization/relationships/",
            {
                "related_institution_name": "Self University",
                "relationship_type": InstitutionRelationshipType.RESEARCH_CONSORTIUM,
                "related_tenant_id": str(tid_a),
            },
            format="json",
        )
        assert self_resp.status_code == 400
        assert "itself" in self_resp.json()["error"]["message"].lower()


def test_fnd_p7_10_relationship_detail_update_lifecycle_audit_and_scope() -> None:
    """Detail/update endpoints enforce TENANT scope, lifecycle, dates, audit & 405."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    campus_id = generate_uuid7()
    rel_id = generate_uuid7()

    rel_obj = SimpleNamespace(
        id=rel_id,
        tenant_id=tid,
        related_tenant_id=None,
        related_institution_name="Affiliated Engineering College",
        relationship_type=InstitutionRelationshipType.AFFILIATED_COLLEGE,
        effective_from=date(2026, 1, 1),
        effective_to=date(2028, 12, 31),
        status=InstitutionRelationshipStatus.ACTIVE,
        notes="Initial affiliation metadata",
        created_at=timezone.now(),
        save=MagicMock(),
    )

    with _fake_tenant_ctx(tid):
        # 1. Service update updates notes/status cleanly & logs audit diff
        with (
            patch("apps.organizations.org_services.transaction.atomic", _noop_tx),
            patch(
                "apps.organizations.org_services.InstitutionRelationship.objects.select_for_update"
            ) as m_sfu,
            patch(
                "apps.organizations.org_services.AuditService.log_tenant_event"
            ) as m_audit,
        ):
            m_sfu.return_value.filter.return_value.first.return_value = rel_obj
            updated = update_relationship(
                tenant_id=tid,
                relationship_id=rel_id,
                effective_to=None,
                status_value=InstitutionRelationshipStatus.INACTIVE,
                notes="Temporarily inactive pending senate renewal",
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert updated.effective_to is None
            assert updated.status == InstitutionRelationshipStatus.INACTIVE
            assert "senate renewal" in updated.notes
            m_audit.assert_called_once()
            assert m_audit.call_args.kwargs["action"] == (
                "organization.relationship_updated"
            )

        # 2. Combined date validation rejects effective_to < existing effective_from
        with (
            patch("apps.organizations.org_services.transaction.atomic", _noop_tx),
            patch(
                "apps.organizations.org_services.InstitutionRelationship.objects.select_for_update"
            ) as m_sfu,
        ):
            m_sfu.return_value.filter.return_value.first.return_value = rel_obj
            with pytest.raises(ValidationDomainError):
                update_relationship(
                    tenant_id=tid,
                    relationship_id=rel_id,
                    effective_to=date(2025, 12, 31),
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # 3. ENDED state is terminal & immutable (409 INVALID_STATE_TRANSITION)
        rel_obj.status = InstitutionRelationshipStatus.ENDED
        with (
            patch("apps.organizations.org_services.transaction.atomic", _noop_tx),
            patch(
                "apps.organizations.org_services.InstitutionRelationship.objects.select_for_update"
            ) as m_sfu,
        ):
            m_sfu.return_value.filter.return_value.first.return_value = rel_obj
            with pytest.raises(LabOpsAPIError) as exc_info:
                update_relationship(
                    tenant_id=tid,
                    relationship_id=rel_id,
                    status_value=InstitutionRelationshipStatus.ACTIVE,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            assert exc_info.value.status_code == 409
            assert exc_info.value.error_code == "INVALID_STATE_TRANSITION"

        # 4. get_relationship 404 when missing or cross-tenant
        with patch(
            "apps.organizations.org_services.InstitutionRelationship.objects.filter"
        ) as m_rf:
            m_rf.return_value.first.return_value = None
            with pytest.raises(LabOpsAPIError) as nf_exc:
                get_relationship(tenant_id=tid, relationship_id=generate_uuid7())
            assert nf_exc.value.status_code == 404

    # 5. HTTP GET/PATCH/DELETE + CAMPUS scope 403 rejection
    client = APIClient()
    campus_t, campus_u, campus_m, campus_rbac, extra = _build_api_client_ctx(
        tenant_id=tid,
        user_id=uid,
        membership_id=mid,
        scope_level=ScopeLevel.CAMPUS,
        permissions=frozenset({"organization.profile.manage"}),
        roles=("campus_admin",),
        campus_ids=[str(campus_id)],
    )
    session_obj, sub_state = extra
    campus_jwt = issue_access_jwt(
        user_id=uid,
        session_id=session_obj.id,
        tenant_id=tid,
        membership_id=mid,
        mfa=True,
    )
    with (
        patch("apps.core.middleware.tenant_context", _fake_tenant_ctx),
        patch("apps.core.models.active_tenant_id", return_value=tid),
        patch("apps.organizations.auth.tenant_context", _fake_tenant_ctx),
        patch("apps.organizations.auth.UserSession.objects.select_related") as m_mw_s,
        patch("apps.organizations.auth.Tenant.objects.filter") as m_mw_t,
        patch("apps.organizations.auth.Membership.objects.filter") as m_mw_m,
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.org_views.resolve_subscription_state",
            return_value=sub_state,
        ),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=campus_rbac,
        ),
    ):
        m_mw_s.return_value.filter.return_value.first.return_value = session_obj
        m_mw_t.return_value.exclude.return_value.first.return_value = campus_t
        m_mw_m.return_value.first.return_value = campus_m

        client.cookies["labops_access"] = campus_jwt
        assert client.get("/api/v1/organization/relationships/").status_code == 403
        assert (
            client.get(f"/api/v1/organization/relationships/{rel_id}/").status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/organization/relationships/{rel_id}/",
                {"notes": "Unauthorized campus edit"},
                format="json",
            ).status_code
            == 403
        )
        assert (
            client.delete(f"/api/v1/organization/relationships/{rel_id}/").status_code
            == 405
        )


def test_fnd_p7_11_12_scope_resolver_fail_closed_and_filter_validation() -> None:
    """ScopeResolver fails closed on missing/empty scope config."""
    qs = MagicMock()
    qs.none.return_value = "EMPTY_QS"

    empty_campus = ScopeResolver(
        cast(
            Any,
            SimpleNamespace(
                id=generate_uuid7(),
                scope_level=ScopeLevel.CAMPUS,
                primary_campus_id=None,
                primary_department_id=None,
                scoped_campus_ids=[],
                scoped_department_ids=[],
            ),
        )
    )
    assert empty_campus.filter_queryset(qs) == "EMPTY_QS"
    assert empty_campus.filter_queryset(qs, campus_field=None) == "EMPTY_QS"
    assert empty_campus.filter_queryset(qs, campus_field="   ") == "EMPTY_QS"

    empty_dept = ScopeResolver(
        cast(
            Any,
            SimpleNamespace(
                id=generate_uuid7(),
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=generate_uuid7(),
                primary_department_id=None,
                scoped_campus_ids=[],
                scoped_department_ids=[],
            ),
        )
    )
    assert empty_dept.filter_queryset(qs) == "EMPTY_QS"
    assert empty_dept.filter_queryset(qs, department_field=None) == "EMPTY_QS"

    owned = ScopeResolver(
        cast(
            Any,
            SimpleNamespace(
                id=generate_uuid7(),
                scope_level=ScopeLevel.OWNED_ONLY,
                primary_campus_id=None,
                primary_department_id=None,
                scoped_campus_ids=[],
                scoped_department_ids=[],
            ),
        )
    )
    assert owned.filter_queryset(qs, owner_fields=()) == "EMPTY_QS"

    unknown_scope = ScopeResolver(
        cast(
            Any,
            SimpleNamespace(
                id=generate_uuid7(),
                scope_level="FEDERATED_CROSS_TENANT",
                primary_campus_id=None,
                primary_department_id=None,
                scoped_campus_ids=[],
                scoped_department_ids=[],
            ),
        )
    )
    assert unknown_scope.filter_queryset(qs) == "EMPTY_QS"
    assert not unknown_scope.allows_location(
        campus_id=generate_uuid7(), department_id=generate_uuid7()
    )


def test_p7_6_redis_cache_key_namespacing_and_switch_tenant_oracle_prevention() -> None:
    """Permission & subscription cache keys are strictly tenant-prefixed per §16."""
    tid_a = generate_uuid7()
    tid_b = generate_uuid7()
    mid = generate_uuid7()

    perm_key_a = _cache_key(tid_a, mid, 2)
    perm_key_b = _cache_key(tid_b, mid, 2)
    assert perm_key_a == f"labops:v1:t:{tid_a}:perm:m:{mid}:v2"
    assert perm_key_b == f"labops:v1:t:{tid_b}:perm:m:{mid}:v2"
    assert perm_key_a != perm_key_b

    sub_key_a = sub_state_cache_key(tid_a)
    sub_key_b = sub_state_cache_key(tid_b)
    assert sub_key_a == f"labops:v1:t:{tid_a}:sub:state"
    assert sub_key_a != sub_key_b

    # Non-enumerable switch_session_tenant rejection when missing vs no membership
    user = SimpleNamespace(
        id=generate_uuid7(),
        is_authenticated=True,
        status=UserStatus.ACTIVE,
    )
    session = SimpleNamespace(
        id=generate_uuid7(),
        user_id=user.id,
        active_tenant_id=tid_a,
        revoked_at=None,
        expires_at=timezone.now() + timedelta(days=1),
    )

    with (
        patch("apps.organizations.services.tenant_context", _fake_tenant_ctx),
        patch("apps.organizations.services.transaction.atomic", _noop_tx),
        patch("apps.organizations.services.Tenant.objects.filter") as m_tf,
        patch("apps.organizations.services.Membership.objects.filter") as m_mf,
    ):
        m_tf.return_value.exclude.return_value.first.return_value = None
        m_mf.return_value.first.return_value = None
        with pytest.raises(TenantAccessDeniedError) as missing_exc:
            switch_session_tenant(
                session=cast(Any, session),
                user=cast(Any, user),
                target_tenant_id=tid_b,
            )

        m_tf.return_value.exclude.return_value.first.return_value = Tenant(
            id=tid_b,
            name="Affiliated College B",
            slug="aff-b",
            institution_type="ENGINEERING_COLLEGE",
            legal_name="Affiliated Trust",
            billing_email="b@college.edu.in",
            status=TenantStatus.ACTIVE,
        )
        m_mf.return_value.first.return_value = None
        with pytest.raises(TenantAccessDeniedError) as nomem_exc:
            switch_session_tenant(
                session=cast(Any, session),
                user=cast(Any, user),
                target_tenant_id=tid_b,
            )

    assert str(missing_exc.value) == str(nomem_exc.value)
    assert create_relationship is not None
