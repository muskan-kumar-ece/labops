"""Seed canonical Phase-2 RBAC permissions catalog safely (reversible)."""

from __future__ import annotations

from typing import Any

from django.db import migrations

# Self-contained historical snapshot (P2-PUSH-H02: avoid live catalog import drift).
# Format: (code, description, is_platform_only)
_PHASE2_SEEDED_PERMISSIONS: tuple[tuple[str, str, bool], ...] = (
    (
        "platform.tenants.manage",
        "Provision, inspect, suspend, and manage institution tenants",
        True,
    ),
    (
        "platform.subscriptions.manage",
        "Configure subscription plans, entitlements, and support tickets",
        True,
    ),
    (
        "platform.billing.verify",
        "Issue billing invoices and verify institutional payment proofs",
        True,
    ),
    (
        "platform.audit.view",
        "Inspect immutable platform control-plane audit logs",
        True,
    ),
    (
        "organization.profile.manage",
        "Manage institutional profile and relationships",
        False,
    ),
    ("organization.campuses.manage", "Create and manage institutional campuses", False),
    (
        "organization.departments.manage",
        "Create and manage campus departments",
        False,
    ),
    (
        "organization.users.invite",
        "Invite staff and manage institutional memberships",
        False,
    ),
    (
        "organization.roles.manage",
        "Create custom roles and membership overrides",
        False,
    ),
    ("organization.audit.view", "Inspect immutable institutional audit logs", False),
    (
        "organization.exports.manage",
        "Request and download tenant data exports",
        False,
    ),
    (
        "billing.subscription.view",
        "View subscription plan, quotas, and invoices",
        False,
    ),
    ("billing.subscription.manage", "Submit payment proofs and manage billing", False),
    ("labops.laboratories.view", "View laboratories and room metadata", False),
    ("labops.laboratories.manage", "Create and configure laboratories", False),
    ("labops.assets.view", "View equipment and asset registry and QR profiles", False),
    ("labops.assets.create", "Register new laboratory equipment assets", False),
    ("labops.assets.update", "Update asset details, assignments, and transfers", False),
    ("labops.assets.decommission", "Decommission or dispose operational assets", False),
    ("labops.assets.delete", "Delete draft assets without operational history", False),
    ("labops.assets.import", "Bulk import assets via CSV/XLSX templates", False),
    (
        "labops.maintenance.create",
        "Report equipment faults and maintenance tickets",
        False,
    ),
    ("labops.maintenance.assign", "Assign technicians to maintenance tickets", False),
    (
        "labops.maintenance.close",
        "Log worklogs, verify repairs, and close tickets",
        False,
    ),
    (
        "labops.calibration.manage",
        "Record and track equipment calibration history",
        False,
    ),
    ("labops.inventory.view", "View consumables, stock balances, and ledger", False),
    ("labops.inventory.transact", "Record stock receipts and issues", False),
    (
        "labops.inventory.adjust",
        "Request or approve inventory stock adjustments",
        False,
    ),
    (
        "labops.suppliers.manage",
        "Manage laboratory suppliers and purchase records",
        False,
    ),
    ("labops.bookings.request", "Request laboratory or equipment bookings", False),
    (
        "labops.bookings.approve",
        "Approve or reject laboratory/asset booking requests",
        False,
    ),
    ("researchops.profiles.manage", "Manage faculty research profiles", False),
    (
        "researchops.students.manage",
        "Manage non-login student participant profiles",
        False,
    ),
    (
        "researchops.projects.view",
        "View research, student, and innovation projects",
        False,
    ),
    (
        "researchops.projects.create",
        "Create research, student, and innovation projects",
        False,
    ),
    (
        "researchops.projects.update",
        "Update projects, guides, teams, and milestones",
        False,
    ),
    (
        "researchops.projects.approve",
        "Approve or review submitted research projects",
        False,
    ),
    (
        "researchops.funding.manage",
        "Manage grants and funding ledger transactions",
        False,
    ),
    (
        "researchops.publications.manage",
        "Create and manage research publications",
        False,
    ),
    (
        "researchops.publications.verify",
        "Verify institutional research publications",
        False,
    ),
    ("researchops.patents.manage", "Create and manage institutional patents", False),
    ("researchops.patents.verify", "Verify institutional patent records", False),
    (
        "researchops.innovation.manage",
        "Manage innovation TRL stages and prototypes",
        False,
    ),
    (
        "industryops.companies.view",
        "View industry partner directory and contacts",
        False,
    ),
    (
        "industryops.companies.manage",
        "Manage industry companies, contacts, and notes",
        False,
    ),
    ("industryops.mous.manage", "Manage MoU agreements and renewals", False),
    (
        "industryops.internships.manage",
        "Manage internship postings, applications, PPOs",
        False,
    ),
    (
        "industryops.sponsored_projects.manage",
        "Manage industry-sponsored projects and linked research collaborations",
        False,
    ),
    (
        "industryops.visits.manage",
        "Manage faculty industry visits and expert talks",
        False,
    ),
    (
        "industryops.outcomes.manage",
        "Record verified collaboration outcomes",
        False,
    ),
    ("analytics.dashboard.view", "View institutional and module KPI dashboards", False),
    ("analytics.reports.export", "Generate and download analytical reports", False),
)


def _seed_canonical_permissions(apps: Any, schema_editor: Any) -> None:
    Permission = apps.get_model("permissions", "Permission")
    db_alias = schema_editor.connection.alias
    existing_codes = set(
        Permission.objects.using(db_alias).values_list("code", flat=True)
    )
    to_create = []
    for code, desc, is_plat in _PHASE2_SEEDED_PERMISSIONS:
        if code in existing_codes:
            continue
        ns, resource, action = code.split(".", 2)
        to_create.append(
            Permission(
                code=code,
                module_namespace=ns,
                resource=resource,
                action=action,
                description=desc,
                is_platform_only=is_plat,
            )
        )
    if to_create:
        Permission.objects.using(db_alias).bulk_create(to_create, ignore_conflicts=True)


def _unseed_canonical_permissions(apps: Any, schema_editor: Any) -> None:
    """Safely unseed catalog permissions even if FORCE RLS child rows exist on PG16."""
    catalog_codes = [item[0] for item in _PHASE2_SEEDED_PERMISSIONS]
    if getattr(schema_editor.connection, "vendor", "") == "postgresql":
        with schema_editor.connection.cursor() as cursor:
            cursor.execute(
                "DROP POLICY IF EXISTS _tmp_migrator_unseed_rp ON role_permissions;"
            )
            cursor.execute(
                "DROP POLICY IF EXISTS _tmp_migrator_unseed_mp "
                "ON membership_permissions;"
            )
            cursor.execute(
                "CREATE POLICY _tmp_migrator_unseed_rp ON role_permissions "
                "AS PERMISSIVE FOR ALL TO labops_migrator "
                "USING (true) WITH CHECK (true);"
            )
            cursor.execute(
                "CREATE POLICY _tmp_migrator_unseed_mp ON membership_permissions "
                "AS PERMISSIVE FOR ALL TO labops_migrator "
                "USING (true) WITH CHECK (true);"
            )
            try:
                cursor.execute(
                    "DELETE FROM role_permissions "
                    "WHERE permission_id IN ("
                    "SELECT id FROM permissions WHERE code = ANY(%s));",
                    [catalog_codes],
                )
                cursor.execute(
                    "DELETE FROM membership_permissions "
                    "WHERE permission_id IN ("
                    "SELECT id FROM permissions WHERE code = ANY(%s));",
                    [catalog_codes],
                )
                cursor.execute(
                    "DELETE FROM permissions WHERE code = ANY(%s);",
                    [catalog_codes],
                )
            finally:
                cursor.execute(
                    "DROP POLICY IF EXISTS _tmp_migrator_unseed_mp "
                    "ON membership_permissions;"
                )
                cursor.execute(
                    "DROP POLICY IF EXISTS _tmp_migrator_unseed_rp ON role_permissions;"
                )
        return

    Permission = apps.get_model("permissions", "Permission")
    db_alias = schema_editor.connection.alias
    Permission.objects.using(db_alias).filter(code__in=catalog_codes).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0004_platform_permission_rbac_triggers"),
    ]

    operations = [
        migrations.RunPython(
            code=_seed_canonical_permissions,
            reverse_code=_unseed_canonical_permissions,
        ),
    ]
