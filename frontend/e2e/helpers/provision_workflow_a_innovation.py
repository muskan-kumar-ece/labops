#!/usr/bin/env python
"""Provision an isolated tenant fixture for P7.2 INNOVATION Workflow A E2E."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import uuid
from datetime import date, timedelta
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
        description="Provision P7.2 INNOVATION Workflow A E2E isolated tenant fixture"
    )
    parser.add_argument("--prefix", default="wf-a-inn")
    parser.add_argument("--max-innovation-projects", type=int, default=1)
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
    from apps.documents.models import (
        DocumentModule,
        FileRecord,
        FileScanStatus,
        FileUploadStatus,
    )
    from apps.industryops.enums import CompanyStatus, MouRenewalStatus, MouStatus
    from apps.industryops.models import Company, MouAgreement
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
        or "wf-a-inn"
    )
    password = f"E2E-Inn-{secrets.token_urlsafe(10)}!9"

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
        tenant = Tenant.objects.create(
            name=f"E2E Innovation WFA {tag.upper()}",
            slug=f"{clean_prefix}-{tag}",
            institution_type=InstitutionType.ENGINEERING_COLLEGE,
            legal_name=f"E2E Innovation Trust {tag.upper()}",
            billing_email=f"billing-{tag}@labops.internal",
            timezone="Asia/Kolkata",
            status=TenantStatus.ACTIVE,
        )
        u_owner, sec_owner = _mk_enrolled_user(
            f"{clean_prefix}-own-{tag}@labops.internal", f"Inn Owner {tag}"
        )
        u_iro, sec_iro = _mk_enrolled_user(
            f"{clean_prefix}-iro-{tag}@labops.internal", f"Inn IRO {tag}"
        )
        u_hod, sec_hod = _mk_enrolled_user(
            f"{clean_prefix}-hod-{tag}@labops.internal", f"Inn HOD {tag}"
        )
        u_fac, sec_fac = _mk_enrolled_user(
            f"{clean_prefix}-fac-{tag}@labops.internal", f"Inn Faculty {tag}"
        )
        u_lab, sec_lab = _mk_enrolled_user(
            f"{clean_prefix}-lab-{tag}@labops.internal", f"Inn LabMgr {tag}"
        )

    provision_subscription_for_tenant(
        tenant_id=tenant.id,
        initial_status=SubscriptionStatus.ACTIVE,
        limits_override={
            EntitlementKey.MAX_CAMPUSES: 3,
            EntitlementKey.MAX_LABORATORIES: 10,
            EntitlementKey.MAX_ASSETS: 20,
            EntitlementKey.MAX_STAFF_USERS: 25,
            EntitlementKey.MAX_RESEARCH_PROJECTS: 5,
            EntitlementKey.MAX_STUDENT_PROJECTS: 5,
            EntitlementKey.MAX_INNOVATION_PROJECTS: max(
                1, int(args.max_innovation_projects)
            ),
            EntitlementKey.MAX_COMPANIES: 10,
        },
    )

    today = date.today()
    with tenant_context(tenant.id), transaction.atomic():
        roles = seed_tenant_default_roles(tenant.id).roles_by_slug
        campus = Campus.objects.create(
            tenant_id=tenant.id,
            name=f"Innovation Campus {tag[:4].upper()}",
            code=f"IC{tag[:4].upper()}",
            is_default=True,
        )
        dept = Department.objects.create(
            tenant_id=tenant.id,
            campus_id=campus.id,
            name=f"IoT Prototyping {tag[:4].upper()}",
            code=f"IOT{tag[:4].upper()}",
        )

        def _add_member(user_obj: User, role_slug: str, scope_level: str) -> Membership:
            scoped_campuses = (
                [str(campus.id)] if scope_level != ScopeLevel.TENANT else []
            )
            scoped_depts = (
                [str(dept.id)] if scope_level == ScopeLevel.DEPARTMENT else []
            )
            m = Membership.objects.create(
                tenant_id=tenant.id,
                user=user_obj,
                scope_level=scope_level,
                primary_campus_id=campus.id,
                primary_department_id=dept.id,
                scoped_campus_ids=scoped_campuses,
                scoped_department_ids=scoped_depts,
                status=MembershipStatus.ACTIVE,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=m.id,
                role_id=roles[role_slug].id,
            )
            return m

        m_owner = _add_member(u_owner, "institution_owner", ScopeLevel.TENANT)
        m_iro = _add_member(u_iro, "industry_relations_officer", ScopeLevel.TENANT)
        m_hod = _add_member(u_hod, "department_head", ScopeLevel.DEPARTMENT)
        m_fac = _add_member(u_fac, "faculty_member", ScopeLevel.DEPARTMENT)
        m_lab = _add_member(u_lab, "lab_manager", ScopeLevel.DEPARTMENT)

        lt = LaboratoryType.objects.create(
            tenant_id=tenant.id, code=f"LT{tag[:4]}", name="IoT Fabrication Lab"
        )
        cat = AssetCategory.objects.create(
            tenant_id=tenant.id, code=f"AC{tag[:4]}", name="Bench Instrumentation"
        )
        lab = Laboratory.objects.create(
            tenant_id=tenant.id,
            campus_id=campus.id,
            department_id=dept.id,
            laboratory_type_id=lt.id,
            code=f"IOTLAB-{tag[:4]}",
            name="IoT Prototyping Bay",
            status=LaboratoryStatus.ACTIVE,
            is_bookable=True,
            incharge_membership_id=m_lab.id,
        )
        asset = Asset.objects.create(
            tenant_id=tenant.id,
            campus_id=campus.id,
            department_id=dept.id,
            laboratory_id=lab.id,
            category_id=cat.id,
            asset_code=f"OSC-{tag[:4]}",
            name=f"Mixed Signal Analyzer {tag[:4]}",
            operational_status=AssetOperationalStatus.ACTIVE,
            qr_identifier=f"LABOPS-WFA-INN-{tag}",
            booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
            created_by_membership_id=m_lab.id,
        )

        company = Company.objects.create(
            tenant_id=tenant.id,
            name=f"IndusSense IoT Pvt Ltd {tag.upper()}",
            industry_sector="Industrial IoT",
            city="Bengaluru",
            status=CompanyStatus.ACTIVE,
            owner_membership_id=m_iro.id,
        )
        signed_pdf = FileRecord.objects.create(
            tenant_id=tenant.id,
            module=DocumentModule.INDUSTRYOPS,
            original_filename=f"mou-iot-{tag}.pdf",
            s3_key=f"tenants/{tenant.id}/industryops/mou/mou-iot-{tag}.pdf",
            mime_type="application/pdf",
            size_bytes=512,
            upload_status=FileUploadStatus.AVAILABLE,
            scan_status=FileScanStatus.SKIPPED,
            uploaded_by_membership_id=m_iro.id,
        )
        mou = MouAgreement.objects.create(
            tenant_id=tenant.id,
            company_id=company.id,
            campus_id=campus.id,
            department_id=dept.id,
            reference_number=f"MOU-INN-{tag.upper()}",
            title=f"Edge IoT Innovation Collaboration {tag.upper()}",
            scope_summary="Joint industrial IoT prototype sponsorship and lab usage",
            start_date=today - timedelta(days=30),
            end_date=today + timedelta(days=365),
            status=MouStatus.ACTIVE,
            renewal_status=MouRenewalStatus.NOT_STARTED,
            signed_document_id=signed_pdf.id,
            created_by_membership_id=m_iro.id,
        )

    sys.stdout.write(
        json.dumps(
            {
                "password": password,
                "tenant_id": str(tenant.id),
                "tenant_slug": tenant.slug,
                "campus_id": str(campus.id),
                "department_id": str(dept.id),
                "lab_id": str(lab.id),
                "asset_id": str(asset.id),
                "asset_name": asset.name,
                "company_id": str(company.id),
                "company_name": company.name,
                "mou_id": str(mou.id),
                "mou_ref": mou.reference_number,
                "owner": {
                    "email": u_owner.email,
                    "secret": sec_owner,
                    "membershipId": str(m_owner.id),
                },
                "iro": {
                    "email": u_iro.email,
                    "secret": sec_iro,
                    "membershipId": str(m_iro.id),
                },
                "hod": {
                    "email": u_hod.email,
                    "secret": sec_hod,
                    "membershipId": str(m_hod.id),
                },
                "faculty": {
                    "email": u_fac.email,
                    "secret": sec_fac,
                    "membershipId": str(m_fac.id),
                },
                "lab_mgr": {
                    "email": u_lab.email,
                    "secret": sec_lab,
                    "membershipId": str(m_lab.id),
                },
            }
        )
    )
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
