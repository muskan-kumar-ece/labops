#!/usr/bin/env python
"""Provision isolated Multi-Campus University + Affiliated College E2E fixture."""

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
    parser = argparse.ArgumentParser(
        description="Provision P7.6 Workflow E E2E fixture"
    )
    parser.add_argument("--prefix", default="wf-e")
    args = parser.parse_args()

    _bootstrap_django()

    from django.db import transaction

    from apps.accounts.auth_crypto import (
        encrypt_totp_secret,
        generate_backup_codes,
        generate_totp_secret,
    )
    from apps.accounts.models import User, UserStatus
    from apps.core.tenancy import tenant_context
    from apps.labops.enums import (
        AssetBookingMode,
        AssetOperationalStatus,
        LaboratoryStatus,
    )
    from apps.labops.models import Asset, AssetCategory, Laboratory, LaboratoryType
    from apps.organizations.models import (
        Campus,
        Department,
        InstitutionType,
        Membership,
        MembershipStatus,
        ScopeLevel,
        Tenant,
        TenantStatus,
    )
    from apps.permissions.models import MembershipRole
    from apps.permissions.role_services import seed_tenant_default_roles
    from apps.subscriptions.models import EntitlementKey, SubscriptionStatus
    from apps.subscriptions.services import provision_subscription_for_tenant
    from config.db_routers import platform_admin_db_context

    tag = uuid.uuid4().hex[:8]
    clean_prefix = (
        "".join(
            ch if ch.isalnum() or ch == "-" else "-" for ch in args.prefix.lower()
        ).strip("-")[:20]
        or "wf-e"
    )
    password = f"E2E-WfE-{secrets.token_urlsafe(10)}!9"

    def _mk_enrolled_user(email: str, full_name: str) -> tuple[User, str]:
        sec = generate_totp_secret()
        _, recovery = generate_backup_codes()
        u = User.objects.create_user(
            email=email,
            password=password,
            full_name=full_name,
            status=UserStatus.ACTIVE,
            mfa_enabled=True,
            mfa_secret_encrypted=encrypt_totp_secret(sec),
            mfa_recovery_hashes=recovery,
        )
        return u, sec

    with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
        univ = Tenant.objects.create(
            name=f"E2E MultiCampus Univ {tag.upper()}",
            slug=f"{clean_prefix}-univ-{tag}",
            institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
            legal_name=f"E2E University Trust {tag.upper()}",
            billing_email=f"billing-u-{tag}@labops.internal",
            timezone="Asia/Kolkata",
            status=TenantStatus.ACTIVE,
        )
        college = Tenant.objects.create(
            name=f"E2E Affiliated College {tag.upper()}",
            slug=f"{clean_prefix}-col-{tag}",
            institution_type=InstitutionType.ENGINEERING_COLLEGE,
            legal_name=f"E2E College Society {tag.upper()}",
            billing_email=f"billing-c-{tag}@labops.internal",
            timezone="Asia/Kolkata",
            status=TenantStatus.ACTIVE,
        )
        u_univ, sec_univ = _mk_enrolled_user(
            f"{clean_prefix}-uadmin-{tag}@labops.internal", f"Univ Admin {tag}"
        )
        u_c1, sec_c1 = _mk_enrolled_user(
            f"{clean_prefix}-c1admin-{tag}@labops.internal", f"Campus1 Admin {tag}"
        )
        u_col, sec_col = _mk_enrolled_user(
            f"{clean_prefix}-coladmin-{tag}@labops.internal", f"College Admin {tag}"
        )

    provision_subscription_for_tenant(
        tenant_id=univ.id,
        initial_status=SubscriptionStatus.ACTIVE,
        limits_override={
            EntitlementKey.MAX_CAMPUSES: 5,
            EntitlementKey.MAX_LABORATORIES: 20,
            EntitlementKey.MAX_ASSETS: 50,
            EntitlementKey.MAX_STAFF_USERS: 25,
        },
    )
    provision_subscription_for_tenant(
        tenant_id=college.id,
        initial_status=SubscriptionStatus.ACTIVE,
        limits_override={
            EntitlementKey.MAX_CAMPUSES: 2,
            EntitlementKey.MAX_LABORATORIES: 10,
            EntitlementKey.MAX_ASSETS: 20,
            EntitlementKey.MAX_STAFF_USERS: 10,
        },
    )

    with tenant_context(univ.id), transaction.atomic():
        roles_u = seed_tenant_default_roles(univ.id).roles_by_slug
        campus_1 = Campus.objects.create(
            tenant_id=univ.id,
            name=f"North Engineering Campus {tag[:4].upper()}",
            code=f"NC{tag[:4].upper()}",
            is_default=True,
        )
        campus_2 = Campus.objects.create(
            tenant_id=univ.id,
            name=f"South Science Campus {tag[:4].upper()}",
            code=f"SC{tag[:4].upper()}",
            is_default=False,
        )
        dept_1 = Department.objects.create(
            tenant_id=univ.id,
            campus_id=campus_1.id,
            name=f"Computer Engineering {tag[:4].upper()}",
            code=f"CS{tag[:4].upper()}",
        )
        dept_2 = Department.objects.create(
            tenant_id=univ.id,
            campus_id=campus_2.id,
            name=f"Quantum Physics {tag[:4].upper()}",
            code=f"QP{tag[:4].upper()}",
        )
        m_univ = Membership.objects.create(
            tenant_id=univ.id,
            user=u_univ,
            scope_level=ScopeLevel.TENANT,
            primary_campus_id=campus_1.id,
            status=MembershipStatus.ACTIVE,
        )
        MembershipRole.objects.create(
            tenant_id=univ.id,
            membership_id=m_univ.id,
            role_id=roles_u["university_admin"].id,
        )
        m_c1 = Membership.objects.create(
            tenant_id=univ.id,
            user=u_c1,
            scope_level=ScopeLevel.CAMPUS,
            primary_campus_id=campus_1.id,
            scoped_campus_ids=[str(campus_1.id)],
            status=MembershipStatus.ACTIVE,
        )
        MembershipRole.objects.create(
            tenant_id=univ.id,
            membership_id=m_c1.id,
            role_id=roles_u["campus_admin"].id,
        )
        lt = LaboratoryType.objects.create(
            tenant_id=univ.id, code=f"LT{tag[:4]}", name="University Lab"
        )
        cat = AssetCategory.objects.create(
            tenant_id=univ.id, code=f"AC{tag[:4]}", name="Scientific Rig"
        )
        lab_1 = Laboratory.objects.create(
            tenant_id=univ.id,
            campus_id=campus_1.id,
            department_id=dept_1.id,
            laboratory_type_id=lt.id,
            code=f"L1-{tag[:4]}",
            name="Campus 1 Computing Bay",
            status=LaboratoryStatus.ACTIVE,
            is_bookable=True,
            incharge_membership_id=m_c1.id,
        )
        lab_2 = Laboratory.objects.create(
            tenant_id=univ.id,
            campus_id=campus_2.id,
            department_id=dept_2.id,
            laboratory_type_id=lt.id,
            code=f"L2-{tag[:4]}",
            name="Campus 2 Optics Bay",
            status=LaboratoryStatus.ACTIVE,
            is_bookable=True,
            incharge_membership_id=m_univ.id,
        )
        Asset.objects.create(
            tenant_id=univ.id,
            campus_id=campus_1.id,
            department_id=dept_1.id,
            laboratory_id=lab_1.id,
            category_id=cat.id,
            asset_code=f"U1-{tag[:4]}",
            name=f"Campus1 Rack {tag[:4]}",
            operational_status=AssetOperationalStatus.ACTIVE,
            qr_identifier=f"LABOPS-WFE-C1-{tag}",
            booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
            created_by_membership_id=m_c1.id,
        )
        Asset.objects.create(
            tenant_id=univ.id,
            campus_id=campus_2.id,
            department_id=dept_2.id,
            laboratory_id=lab_2.id,
            category_id=cat.id,
            asset_code=f"U2-{tag[:4]}",
            name=f"Campus2 Laser {tag[:4]}",
            operational_status=AssetOperationalStatus.ACTIVE,
            qr_identifier=f"LABOPS-WFE-C2-{tag}",
            booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
            created_by_membership_id=m_univ.id,
        )

    with tenant_context(college.id), transaction.atomic():
        roles_c = seed_tenant_default_roles(college.id).roles_by_slug
        campus_b = Campus.objects.create(
            tenant_id=college.id,
            name=f"Secret Affiliated College Campus {tag[:4].upper()}",
            code=f"CB{tag[:4].upper()}",
            is_default=True,
        )
        dept_b = Department.objects.create(
            tenant_id=college.id,
            campus_id=campus_b.id,
            name=f"College Electronics {tag[:4].upper()}",
            code=f"EB{tag[:4].upper()}",
        )
        m_col = Membership.objects.create(
            tenant_id=college.id,
            user=u_col,
            scope_level=ScopeLevel.TENANT,
            primary_campus_id=campus_b.id,
            status=MembershipStatus.ACTIVE,
        )
        MembershipRole.objects.create(
            tenant_id=college.id,
            membership_id=m_col.id,
            role_id=roles_c["institution_admin"].id,
        )
        # Dual-tenant role for u_c1: CAMPUS admin in Univ A, DEPT head in College B
        m_c1_in_b = Membership.objects.create(
            tenant_id=college.id,
            user=u_c1,
            scope_level=ScopeLevel.DEPARTMENT,
            primary_campus_id=campus_b.id,
            primary_department_id=dept_b.id,
            scoped_campus_ids=[str(campus_b.id)],
            scoped_department_ids=[str(dept_b.id)],
            status=MembershipStatus.ACTIVE,
        )
        MembershipRole.objects.create(
            tenant_id=college.id,
            membership_id=m_c1_in_b.id,
            role_id=roles_c["department_head"].id,
        )
        lt_b = LaboratoryType.objects.create(
            tenant_id=college.id, code=f"LB{tag[:4]}", name="College Lab"
        )
        cat_b = AssetCategory.objects.create(
            tenant_id=college.id, code=f"AB{tag[:4]}", name="College Equipment"
        )
        lab_b = Laboratory.objects.create(
            tenant_id=college.id,
            campus_id=campus_b.id,
            department_id=dept_b.id,
            laboratory_type_id=lt_b.id,
            code=f"LB1-{tag[:4]}",
            name="College B Secret Lab",
            status=LaboratoryStatus.ACTIVE,
            is_bookable=True,
            incharge_membership_id=m_col.id,
        )
        Asset.objects.create(
            tenant_id=college.id,
            campus_id=campus_b.id,
            department_id=dept_b.id,
            laboratory_id=lab_b.id,
            category_id=cat_b.id,
            asset_code=f"B1-{tag[:4]}",
            name=f"CollegeB Isolated Asset {tag[:4]}",
            operational_status=AssetOperationalStatus.ACTIVE,
            qr_identifier=f"LABOPS-WFE-CB-{tag}",
            booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
            created_by_membership_id=m_col.id,
        )

    sys.stdout.write(
        json.dumps(
            {
                "password": password,
                "univ_id": str(univ.id),
                "univ_slug": univ.slug,
                "univ_name": univ.name,
                "college_id": str(college.id),
                "college_name": college.name,
                "campus1_id": str(campus_1.id),
                "campus1_name": campus_1.name,
                "campus2_id": str(campus_2.id),
                "campus2_name": campus_2.name,
                "dept1_id": str(dept_1.id),
                "dept1_name": dept_1.name,
                "dept2_id": str(dept_2.id),
                "dept2_name": dept_2.name,
                "college_campus_id": str(campus_b.id),
                "college_campus_name": campus_b.name,
                "college_dept_id": str(dept_b.id),
                "univ_admin": {"email": u_univ.email, "secret": sec_univ},
                "campus1_admin": {"email": u_c1.email, "secret": sec_c1},
                "college_admin": {"email": u_col.email, "secret": sec_col},
            }
        )
    )
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
