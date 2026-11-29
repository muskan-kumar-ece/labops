"""Phase-1 tests for Tier 1 User, UserSession, Permission & M-03 normalization."""

from __future__ import annotations

import uuid
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.conf import settings
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

from apps.accounts.models import User, UserSession, UserStatus
from apps.permissions.models import Permission, PermissionNamespace

pytestmark = pytest.mark.unit


def test_auth_user_model_and_column_mappings() -> None:
    assert settings.AUTH_USER_MODEL == "accounts.User"
    assert User._meta.db_table == "users"
    assert User._meta.get_field("password").db_column == "password_hash"
    assert User._meta.get_field("last_login").db_column == "last_login_at"
    assert User._meta.get_field("id").primary_key is True

    constraint_names = {c.name for c in User._meta.constraints}
    assert "uq_users_email_lower" in constraint_names
    assert "chk_users_status" in constraint_names

    lower_uq = next(
        c for c in User._meta.constraints if c.name == "uq_users_email_lower"
    )
    assert list(lower_uq.expressions) == [Lower("email")]  # type: ignore[attr-defined]


def test_user_manager_and_save_normalize_email_and_hashing() -> None:
    normalized = User.objects.normalize_email("  Dean.Rao@IITDemo.EDU.IN ")
    assert normalized == "dean.rao@iitdemo.edu.in"

    user = User(
        email="  DirectSave.Mixed@IITDemo.EDU.IN ",
        full_name="Dean Rao",
        status=UserStatus.ACTIVE,
    )
    user.set_password("StrongTestPass123!")
    with patch.object(models.Model, "save", autospec=True) as mock_save:
        user.save()
    mock_save.assert_called_once()
    assert user.email == "directsave.mixed@iitdemo.edu.in"
    assert user.password_hash != ""
    assert user.check_password("StrongTestPass123!") is True
    assert user.is_active is True
    assert user.is_staff is False
    assert str(user) == "Dean Rao <directsave.mixed@iitdemo.edu.in>"

    with patch.object(User, "save", autospec=True):
        created = User.objects.create_user(
            "Staff.User@IIT.EDU.IN", "StrongPass123!", full_name="Staff User"
        )
        assert created.email == "staff.user@iit.edu.in"
        admin = User.objects.create_platform_admin(
            "Ops@LABOPS.INTERNAL", "AdminStrong123!", full_name="Ops Admin"
        )
        assert admin.is_platform_admin is True
        assert admin.email == "ops@labops.internal"

    locked = User(email=normalized, full_name="Locked User", status=UserStatus.LOCKED)
    assert locked.is_active is False


def test_user_session_and_permission_metadata_fidelity() -> None:
    assert UserSession._meta.db_table == "user_sessions"
    session_constraints = {c.name for c in UserSession._meta.constraints}
    assert session_constraints == {
        "uq_user_sessions_refresh_hash",
        "chk_user_sessions_expiry",
    }
    session_indexes = {idx.name for idx in UserSession._meta.indexes}
    assert session_indexes == {
        "idx_user_sessions_user_active",
        "idx_user_sessions_family",
    }

    now = timezone.now()
    sess = UserSession(
        user_id=uuid.uuid4(),
        token_family_id=uuid.uuid4(),
        refresh_token_hash="a" * 64,
        expires_at=now + timedelta(days=7),
    )
    assert sess.is_revoked is False
    sess.revoked_at = now
    assert sess.is_revoked is True

    assert Permission._meta.db_table == "permissions"
    perm_constraints = {c.name for c in Permission._meta.constraints}
    assert perm_constraints == {"uq_permissions_code", "chk_permissions_scope"}
    assert PermissionNamespace.RESEARCHOPS in PermissionNamespace.values
    perm = Permission(
        code="labops.assets.create",
        module_namespace=PermissionNamespace.LABOPS,
        resource="assets",
        action="create",
        description="Register new laboratory assets",
    )
    assert str(perm) == "labops.assets.create"
