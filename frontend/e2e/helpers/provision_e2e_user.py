#!/usr/bin/env python
"""Provision an isolated E2E user & institutional membership for Playwright retries/repeats."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import uuid
from pathlib import Path


def _bootstrap_django() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    backend_dir = repo_root / "backend"
    if str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.test")
    import django

    django.setup()


def main() -> int:
    parser = argparse.ArgumentParser(description="Provision isolated E2E user")
    parser.add_argument(
        "--role",
        default="institution_admin",
        choices=(
            "institution_owner",
            "institution_admin",
            "inventory_manager",
            "lab_technician",
            "read_only_user",
        ),
    )
    parser.add_argument(
        "--mode",
        default="enrolled",
        choices=("enrolled", "unenrolled"),
    )
    parser.add_argument("--prefix", default="e2e-iso")
    args = parser.parse_args()

    _bootstrap_django()

    from apps.accounts.auth_crypto import (
        encrypt_totp_secret,
        generate_backup_codes,
        generate_totp_secret,
    )
    from apps.accounts.models import User
    from apps.core.tenancy import tenant_context
    from apps.organizations.models import (
        Campus,
        Department,
        Membership,
        ScopeLevel,
        Tenant,
    )
    from apps.permissions.models import MembershipRole, Role
    from apps.permissions.role_services import seed_tenant_default_roles
    from config.db_routers import platform_admin_db_context
    from django.db import transaction

    with platform_admin_db_context():
        tenant = Tenant.objects.filter(slug="e2e-ci-workspace").first()
    if tenant is None:
        raise RuntimeError("Seeded E2E tenant 'e2e-ci-workspace' was not found.")

    clean_prefix = (
        "".join(
            ch if ch.isalnum() or ch == "-" else "-" for ch in args.prefix.lower()
        ).strip("-")[:32]
        or "e2e-iso"
    )
    suffix = uuid.uuid4().hex[:10]
    email = f"{clean_prefix}-{suffix}@labops.internal"
    password = f"E2E-{secrets.token_urlsafe(12)}!9a"

    secret = ""
    if args.mode == "enrolled":
        secret = generate_totp_secret()
        _, recovery_hashes = generate_backup_codes()
        user = User.objects.create_user(
            email=email,
            password=password,
            full_name=f"E2E {args.role.replace('_', ' ').title()} {suffix[:6]}",
            mfa_enabled=True,
            mfa_secret_encrypted=encrypt_totp_secret(secret),
            mfa_recovery_hashes=recovery_hashes,
        )
    else:
        user = User.objects.create_user(
            email=email,
            password=password,
            full_name=f"E2E Unenrolled Owner {suffix[:6]}",
            mfa_enabled=False,
        )

    with tenant_context(tenant.id), transaction.atomic():
        campus = (
            Campus.objects.filter(tenant_id=tenant.id)
            .order_by("-is_default", "id")
            .first()
        )
        if campus is None:
            campus = Campus.objects.create(
                tenant_id=tenant.id,
                name="Main Campus",
                code="MAIN",
                is_default=True,
            )
        department = Department.objects.filter(
            tenant_id=tenant.id, campus_id=campus.id
        ).first()
        if department is None:
            department = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                name="Chemistry Department",
                code="CHEM",
            )
        role = Role.objects.filter(tenant_id=tenant.id, slug=args.role).first()
        if role is None:
            role = seed_tenant_default_roles(tenant.id).roles_by_slug[args.role]

        scope_level = (
            ScopeLevel.DEPARTMENT
            if args.role in {"lab_technician", "read_only_user"}
            else ScopeLevel.TENANT
        )
        membership = Membership.objects.create(
            tenant_id=tenant.id,
            user=user,
            scope_level=scope_level,
            primary_campus_id=campus.id,
            primary_department_id=department.id,
            scoped_campus_ids=[str(campus.id)]
            if scope_level != ScopeLevel.TENANT
            else [],
            scoped_department_ids=[str(department.id)]
            if scope_level == ScopeLevel.DEPARTMENT
            else [],
        )
        MembershipRole.objects.create(
            tenant_id=tenant.id,
            membership_id=membership.id,
            role_id=role.id,
        )

    sys.stdout.write(
        json.dumps(
            {
                "email": email,
                "password": password,
                "secret": secret,
                "membership_id": str(membership.id),
                "role": args.role,
                "tenant_id": str(tenant.id),
            }
        )
    )
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
