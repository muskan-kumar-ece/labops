"""Provision isolated ephemeral E2E users in the existing E2E workspace."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[3] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.test")

import django  # noqa: E402

django.setup()

from apps.accounts.auth_crypto import (  # noqa: E402
    encrypt_totp_secret,
    generate_backup_codes,
    generate_totp_secret,
)
from apps.accounts.models import User  # noqa: E402
from apps.core.tenancy import tenant_context  # noqa: E402
from apps.organizations.models import Campus, Membership, ScopeLevel, Tenant  # noqa: E402
from apps.permissions.models import MembershipRole, Role  # noqa: E402
from config.db_routers import platform_admin_db_context  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create an isolated E2E test user.")
    parser.add_argument("--tenant-slug", required=True)
    parser.add_argument("--role-slug", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--full-name", required=True)
    parser.add_argument("--enrolled", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    with platform_admin_db_context():
        tenant = Tenant.objects.get(slug=args.tenant_slug)

    with tenant_context(tenant.id):
        campus = (
            Campus.objects.filter(tenant_id=tenant.id, is_default=True).first()
            or Campus.objects.filter(tenant_id=tenant.id).first()
        )
        if campus is None:
            raise RuntimeError(f"No campus found for tenant slug={args.tenant_slug}")
        role = Role.objects.get(tenant_id=tenant.id, slug=args.role_slug)

        secret = ""
        if args.enrolled:
            secret = generate_totp_secret()
            _, recovery_hashes = generate_backup_codes()
            user = User.objects.create_user(
                email=args.email,
                password=args.password,
                full_name=args.full_name,
                mfa_enabled=True,
                mfa_secret_encrypted=encrypt_totp_secret(secret),
                mfa_recovery_hashes=recovery_hashes,
            )
        else:
            user = User.objects.create_user(
                email=args.email,
                password=args.password,
                full_name=args.full_name,
            )

        membership = Membership.objects.create(
            tenant_id=tenant.id,
            user=user,
            scope_level=ScopeLevel.TENANT,
            primary_campus_id=campus.id,
        )
        MembershipRole.objects.create(
            tenant_id=tenant.id,
            membership_id=membership.id,
            role_id=role.id,
        )

    print(
        json.dumps(
            {
                "email": user.email,
                "password": args.password,
                "secret": secret,
            }
        )
    )


if __name__ == "__main__":
    main()
