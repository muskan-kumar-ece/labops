#!/usr/bin/env python
"""Provision an isolated E2E user & institutional membership for Playwright runs."""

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
        default=None,
        choices=(
            "institution_owner",
            "institution_admin",
            "campus_admin",
            "department_head",
            "research_director",
            "research_coordinator",
            "faculty_member",
            "inventory_manager",
            "lab_technician",
            "read_only_user",
            "student_portal_user",
            "industry_relations_officer",
            "placement_officer",
            "auditor",
        ),
    )
    parser.add_argument(
        "--mode",
        default="enrolled",
        choices=("enrolled", "unenrolled"),
    )
    parser.add_argument("--prefix", default="e2e-iso")
    parser.add_argument("--tenant-slug", default="e2e-ci-workspace")
    parser.add_argument("--role-slug", default=None)
    parser.add_argument(
        "--scope-level",
        default=None,
        choices=("TENANT", "CAMPUS", "DEPARTMENT", "OWNED_ONLY"),
    )
    parser.add_argument("--email", default=None)
    parser.add_argument("--password", default=None)
    parser.add_argument("--full-name", default=None)
    parser.add_argument("--enrolled", action="store_true")
    args = parser.parse_args()

    _bootstrap_django()

    from django.db import transaction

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

    role_slug = args.role_slug or args.role or "institution_admin"
    is_enrolled = args.enrolled or (args.mode == "enrolled" and args.role_slug is None)

    with platform_admin_db_context():
        tenant = Tenant.objects.filter(slug=args.tenant_slug).first()
    if tenant is None:
        raise RuntimeError(f"Seeded E2E tenant '{args.tenant_slug}' was not found.")

    clean_prefix = (
        "".join(
            ch if ch.isalnum() or ch == "-" else "-" for ch in args.prefix.lower()
        ).strip("-")[:32]
        or "e2e-iso"
    )
    suffix = uuid.uuid4().hex[:10]
    email = args.email or f"{clean_prefix}-{suffix}@labops.internal"
    password = args.password or f"E2E-{secrets.token_urlsafe(12)}!9a"
    default_name = (
        f"E2E {role_slug.replace('_', ' ').title()} {suffix[:6]}"
        if is_enrolled
        else f"E2E Unenrolled {role_slug.replace('_', ' ').title()} {suffix[:6]}"
    )
    full_name = args.full_name or default_name

    secret = ""
    if is_enrolled:
        secret = generate_totp_secret()
        _, recovery_hashes = generate_backup_codes()
        user = User.objects.create_user(
            email=email,
            password=password,
            full_name=full_name,
            mfa_enabled=True,
            mfa_secret_encrypted=encrypt_totp_secret(secret),
            mfa_recovery_hashes=recovery_hashes,
        )
    else:
        user = User.objects.create_user(
            email=email,
            password=password,
            full_name=full_name,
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
        role = Role.objects.filter(tenant_id=tenant.id, slug=role_slug).first()
        if role is None:
            role = seed_tenant_default_roles(tenant.id).roles_by_slug[role_slug]

        if args.scope_level:
            scope_level = args.scope_level
        elif role_slug == "campus_admin":
            scope_level = ScopeLevel.CAMPUS
        elif role_slug in {
            "lab_technician",
            "read_only_user",
            "department_head",
            "research_coordinator",
            "faculty_member",
            "student_portal_user",
        }:
            scope_level = ScopeLevel.DEPARTMENT
        else:
            scope_level = ScopeLevel.TENANT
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
            if scope_level in {ScopeLevel.DEPARTMENT, ScopeLevel.OWNED_ONLY}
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
                "role": role_slug,
                "tenant_id": str(tenant.id),
                "scope_level": membership.scope_level,
            }
        )
    )
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
