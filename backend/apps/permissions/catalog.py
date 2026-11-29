"""Canonical RBAC permissions catalog & 15 predefined role templates (AUTH §16-30)."""

from __future__ import annotations

from dataclasses import dataclass

from apps.organizations.models import ScopeLevel
from apps.permissions.models import PermissionNamespace


@dataclass(frozen=True, slots=True)
class PermissionSpec:
    """Declarative global permission definition (<namespace>.<resource>.<action>)."""

    code: str
    namespace: str
    resource: str
    action: str
    description: str
    is_platform_only: bool = False
    is_proposed_gov_015: bool = False


@dataclass(frozen=True, slots=True)
class RoleTemplateSpec:
    """Declarative tenant role definition seeded upon onboarding."""

    slug: str
    name: str
    description: str
    default_scope: str
    permission_codes: tuple[str, ...]
    is_system_role: bool = True
    is_portal_role: bool = False
    is_active: bool = True


MANDATORY_MFA_ROLE_SLUGS: frozenset[str] = frozenset(
    {
        "institution_owner",
        "institution_admin",
        "university_admin",
    }
)


def _p(
    code: str,
    description: str,
    *,
    is_platform_only: bool = False,
    is_proposed: bool = False,
) -> PermissionSpec:
    ns, resource, action = code.split(".", 2)
    return PermissionSpec(
        code=code,
        namespace=ns,
        resource=resource,
        action=action,
        description=description,
        is_platform_only=is_platform_only,
        is_proposed_gov_015=is_proposed,
    )


CANONICAL_PERMISSIONS: tuple[PermissionSpec, ...] = (
    # Platform Control Plane (is_platform_only=True; blocked in tenant RBAC via H-04)
    _p(
        "platform.tenants.manage",
        "Provision, inspect, suspend, and manage institution tenants",
        is_platform_only=True,
    ),
    _p(
        "platform.subscriptions.manage",
        "Configure subscription plans, entitlements, and support tickets",
        is_platform_only=True,
    ),
    _p(
        "platform.billing.verify",
        "Issue billing invoices and verify institutional payment proofs",
        is_platform_only=True,
    ),
    _p(
        "platform.audit.view",
        "Inspect immutable platform control-plane audit logs",
        is_platform_only=True,
    ),
    # Organization & Governance
    _p("organization.profile.manage", "Manage institutional profile and relationships"),
    _p("organization.campuses.manage", "Create and manage institutional campuses"),
    _p("organization.departments.manage", "Create and manage campus departments"),
    _p(
        "organization.users.invite", "Invite staff and manage institutional memberships"
    ),
    _p("organization.roles.manage", "Create custom roles and membership overrides"),
    _p("organization.audit.view", "Inspect immutable institutional audit logs"),
    _p("organization.exports.manage", "Request and download tenant data exports"),
    # Billing & Subscriptions
    _p("billing.subscription.view", "View subscription plan, quotas, and invoices"),
    _p("billing.subscription.manage", "Submit payment proofs and manage billing"),
    # LabOps
    _p("labops.laboratories.view", "View laboratories and room metadata"),
    _p("labops.laboratories.manage", "Create and configure laboratories"),
    _p("labops.assets.view", "View equipment and asset registry and QR profiles"),
    _p("labops.assets.create", "Register new laboratory equipment assets"),
    _p("labops.assets.update", "Update asset details, assignments, and transfers"),
    _p("labops.assets.decommission", "Decommission or dispose operational assets"),
    _p("labops.assets.delete", "Delete draft assets without operational history"),
    _p("labops.assets.import", "Bulk import assets via CSV/XLSX templates"),
    _p("labops.maintenance.create", "Report equipment faults and maintenance tickets"),
    _p("labops.maintenance.assign", "Assign technicians to maintenance tickets"),
    _p("labops.maintenance.close", "Log worklogs, verify repairs, and close tickets"),
    _p("labops.calibration.manage", "Record and track equipment calibration history"),
    _p("labops.inventory.view", "View consumables, stock balances, and ledger"),
    _p("labops.inventory.transact", "Record stock receipts and issues"),
    _p("labops.inventory.adjust", "Request or approve inventory stock adjustments"),
    _p("labops.suppliers.manage", "Manage laboratory suppliers and purchase records"),
    _p("labops.bookings.request", "Request laboratory or equipment bookings"),
    _p(
        "labops.bookings.approve", "Approve or reject laboratory/asset booking requests"
    ),
    # ResearchOps
    _p("researchops.profiles.manage", "Manage faculty research profiles"),
    _p("researchops.students.manage", "Manage non-login student participant profiles"),
    _p("researchops.projects.view", "View research, student, and innovation projects"),
    _p(
        "researchops.projects.create",
        "Create research, student, and innovation projects",
    ),
    _p("researchops.projects.update", "Update projects, guides, teams, and milestones"),
    _p("researchops.projects.approve", "Approve or review submitted research projects"),
    _p("researchops.funding.manage", "Manage grants and funding ledger transactions"),
    _p("researchops.publications.manage", "Create and manage research publications"),
    _p("researchops.publications.verify", "Verify institutional research publications"),
    _p("researchops.patents.manage", "Create and manage institutional patents"),
    _p("researchops.patents.verify", "Verify institutional patent records"),
    _p("researchops.innovation.manage", "Manage innovation TRL stages and prototypes"),
    # IndustryOps
    _p("industryops.companies.view", "View industry partner directory and contacts"),
    _p(
        "industryops.companies.manage", "Manage industry companies, contacts, and notes"
    ),
    _p("industryops.mous.manage", "Manage MoU agreements and renewals"),
    _p(
        "industryops.internships.manage",
        "Manage internship postings, applications, PPOs",
    ),
    _p(
        "industryops.sponsored_projects.manage",
        "Manage industry-sponsored projects and linked research collaborations",
    ),
    _p("industryops.visits.manage", "Manage faculty industry visits and expert talks"),
    _p("industryops.outcomes.manage", "Record verified collaboration outcomes"),
    # Analytics & Reporting
    _p("analytics.dashboard.view", "View institutional and module KPI dashboards"),
    _p("analytics.reports.export", "Generate and download analytical reports"),
)

# Staged GOV-015 Proposed Register (PENDING SPECIALIST REVIEW — Security Owner)
PROPOSED_PERMISSIONS_GOV_015: tuple[PermissionSpec, ...] = (
    _p(
        "organization.users.view",
        "[PROPOSED GOV-015] View staff directory and pending invitations",
        is_proposed=True,
    ),
    _p(
        "labops.maintenance.view",
        "[PROPOSED GOV-015] View maintenance queue and repair logs",
        is_proposed=True,
    ),
    _p(
        "labops.calibration.view",
        "[PROPOSED GOV-015] View calibration compliance history",
        is_proposed=True,
    ),
    _p(
        "labops.bookings.view",
        "[PROPOSED GOV-015] View laboratory and asset booking schedules",
        is_proposed=True,
    ),
    _p(
        "platform.support.manage",
        "[PROPOSED GOV-015] Triage cross-tenant platform support tickets",
        is_platform_only=True,
        is_proposed=True,
    ),
)

ALL_TENANT_CANONICAL_CODES: tuple[str, ...] = tuple(
    p.code
    for p in CANONICAL_PERMISSIONS
    if p.namespace != PermissionNamespace.PLATFORM and not p.is_platform_only
)

_INSTITUTION_ADMIN_PERMISSIONS: tuple[str, ...] = ALL_TENANT_CANONICAL_CODES

_HOD_PERMISSIONS: tuple[str, ...] = (
    "organization.departments.manage",
    "labops.laboratories.view",
    "labops.laboratories.manage",
    "labops.assets.view",
    "labops.assets.create",
    "labops.assets.update",
    "labops.assets.decommission",
    "labops.assets.delete",
    "labops.assets.import",
    "labops.maintenance.create",
    "labops.maintenance.assign",
    "labops.maintenance.close",
    "labops.calibration.manage",
    "labops.inventory.view",
    "labops.inventory.transact",
    "labops.inventory.adjust",
    "labops.suppliers.manage",
    "labops.bookings.request",
    "labops.bookings.approve",
    "researchops.profiles.manage",
    "researchops.students.manage",
    "researchops.projects.view",
    "researchops.projects.create",
    "researchops.projects.update",
    "researchops.projects.approve",
    "researchops.funding.manage",
    "researchops.publications.manage",
    "researchops.publications.verify",
    "researchops.patents.manage",
    "researchops.patents.verify",
    "researchops.innovation.manage",
    "industryops.companies.view",
    "industryops.visits.manage",
    "analytics.dashboard.view",
    "analytics.reports.export",
)

_LAB_MANAGER_PERMISSIONS: tuple[str, ...] = (
    "labops.laboratories.view",
    "labops.laboratories.manage",
    "labops.assets.view",
    "labops.assets.create",
    "labops.assets.update",
    "labops.assets.decommission",
    "labops.assets.delete",
    "labops.assets.import",
    "labops.maintenance.create",
    "labops.maintenance.assign",
    "labops.maintenance.close",
    "labops.calibration.manage",
    "labops.inventory.view",
    "labops.inventory.transact",
    "labops.inventory.adjust",
    "labops.suppliers.manage",
    "labops.bookings.request",
    "labops.bookings.approve",
    "researchops.projects.view",
    "analytics.dashboard.view",
    "analytics.reports.export",
)

_RESEARCH_COORDINATOR_PERMISSIONS: tuple[str, ...] = (
    "researchops.profiles.manage",
    "researchops.students.manage",
    "researchops.projects.view",
    "researchops.projects.create",
    "researchops.projects.update",
    "researchops.projects.approve",
    "researchops.funding.manage",
    "researchops.publications.manage",
    "researchops.publications.verify",
    "researchops.patents.manage",
    "researchops.patents.verify",
    "researchops.innovation.manage",
    "labops.laboratories.view",
    "labops.assets.view",
    "industryops.companies.view",
    "analytics.dashboard.view",
    "analytics.reports.export",
)

DEFAULT_ROLE_DEFINITIONS: tuple[RoleTemplateSpec, ...] = (
    RoleTemplateSpec(
        slug="institution_owner",
        name="Institution Owner",
        description="Highest institutional governance and billing role (MFA required)",
        default_scope=ScopeLevel.TENANT,
        permission_codes=ALL_TENANT_CANONICAL_CODES,
    ),
    RoleTemplateSpec(
        slug="institution_admin",
        name="Institution Administrator",
        description="Institution-wide operational and governance admin (MFA required)",
        default_scope=ScopeLevel.TENANT,
        permission_codes=_INSTITUTION_ADMIN_PERMISSIONS,
    ),
    RoleTemplateSpec(
        slug="university_admin",
        name="University Administrator",
        description="Multi-campus administrator across all campuses (MFA required)",
        default_scope=ScopeLevel.TENANT,
        permission_codes=_INSTITUTION_ADMIN_PERMISSIONS,
    ),
    RoleTemplateSpec(
        slug="campus_admin",
        name="Campus Administrator",
        description="Administrator scoped strictly to assigned institutional campuses",
        default_scope=ScopeLevel.CAMPUS,
        permission_codes=_INSTITUTION_ADMIN_PERMISSIONS,
    ),
    RoleTemplateSpec(
        slug="department_head",
        name="Department Head (HOD)",
        description="Department head overseeing labs, projects, and approvals",
        default_scope=ScopeLevel.DEPARTMENT,
        permission_codes=_HOD_PERMISSIONS,
    ),
    RoleTemplateSpec(
        slug="lab_manager",
        name="Lab Manager",
        description="Laboratory in-charge for equipment, maintenance, stock & bookings",
        default_scope=ScopeLevel.DEPARTMENT,
        permission_codes=_LAB_MANAGER_PERMISSIONS,
    ),
    RoleTemplateSpec(
        slug="lab_technician",
        name="Lab Technician",
        description="Executes maintenance, calibration logs, and stock transactions",
        default_scope=ScopeLevel.DEPARTMENT,
        permission_codes=(
            "labops.laboratories.view",
            "labops.assets.view",
            "labops.maintenance.create",
            "labops.calibration.manage",
            "labops.inventory.view",
            "labops.inventory.transact",
            "labops.bookings.request",
            "analytics.dashboard.view",
        ),
    ),
    RoleTemplateSpec(
        slug="faculty_member",
        name="Faculty Member",
        description="Leads research projects, reports faults, and requests bookings",
        default_scope=ScopeLevel.DEPARTMENT,
        permission_codes=(
            "labops.laboratories.view",
            "labops.assets.view",
            "labops.maintenance.create",
            "labops.inventory.view",
            "labops.bookings.request",
            "researchops.profiles.manage",
            "researchops.students.manage",
            "researchops.projects.view",
            "researchops.projects.create",
            "researchops.projects.update",
            "researchops.funding.manage",
            "researchops.publications.manage",
            "researchops.patents.manage",
            "researchops.innovation.manage",
            "industryops.companies.view",
            "industryops.visits.manage",
            "analytics.dashboard.view",
        ),
    ),
    RoleTemplateSpec(
        slug="research_coordinator",
        name="Research Coordinator",
        description="Reviews research projects, guides, publications, and patents",
        default_scope=ScopeLevel.DEPARTMENT,
        permission_codes=_RESEARCH_COORDINATOR_PERMISSIONS,
    ),
    RoleTemplateSpec(
        slug="research_director",
        name="Research Director",
        description="Institution-wide research and innovation governance director",
        default_scope=ScopeLevel.TENANT,
        permission_codes=_RESEARCH_COORDINATOR_PERMISSIONS,
    ),
    RoleTemplateSpec(
        slug="industry_relations_officer",
        name="Industry Relations Officer",
        description="Manages partners, MoUs, sponsored projects, and outcomes",
        default_scope=ScopeLevel.TENANT,
        permission_codes=(
            "labops.laboratories.view",
            "researchops.projects.view",
            "industryops.companies.view",
            "industryops.companies.manage",
            "industryops.mous.manage",
            "industryops.internships.manage",
            "industryops.sponsored_projects.manage",
            "industryops.visits.manage",
            "industryops.outcomes.manage",
            "analytics.dashboard.view",
            "analytics.reports.export",
        ),
    ),
    RoleTemplateSpec(
        slug="placement_officer",
        name="Placement Officer",
        description="Manages corporate internships, student nominations, and PPOs",
        default_scope=ScopeLevel.TENANT,
        permission_codes=(
            "researchops.students.manage",
            "industryops.companies.view",
            "industryops.companies.manage",
            "industryops.internships.manage",
            "industryops.visits.manage",
            "industryops.outcomes.manage",
            "analytics.dashboard.view",
            "analytics.reports.export",
        ),
    ),
    RoleTemplateSpec(
        slug="inventory_manager",
        name="Inventory Manager",
        description="Oversees consumables, suppliers, and inventory stock adjustments",
        default_scope=ScopeLevel.TENANT,
        permission_codes=(
            "labops.laboratories.view",
            "labops.assets.view",
            "labops.maintenance.create",
            "labops.inventory.view",
            "labops.inventory.transact",
            "labops.inventory.adjust",
            "labops.suppliers.manage",
            "analytics.dashboard.view",
            "analytics.reports.export",
        ),
    ),
    RoleTemplateSpec(
        slug="auditor",
        name="Auditor",
        description="Read-only oversight including audit logs, billing, and exports",
        default_scope=ScopeLevel.TENANT,
        permission_codes=(
            "organization.audit.view",
            "billing.subscription.view",
            "labops.laboratories.view",
            "labops.assets.view",
            "labops.inventory.view",
            "researchops.projects.view",
            "industryops.companies.view",
            "analytics.dashboard.view",
        ),
    ),
    RoleTemplateSpec(
        slug="read_only_user",
        name="Read-Only User",
        description="Scoped read-only visibility across permitted modules",
        default_scope=ScopeLevel.DEPARTMENT,
        permission_codes=(
            "labops.laboratories.view",
            "labops.assets.view",
            "labops.inventory.view",
            "researchops.projects.view",
            "industryops.companies.view",
            "analytics.dashboard.view",
        ),
    ),
    RoleTemplateSpec(
        slug="student_portal_user",
        name="Student Portal User",
        description="Reserved inactive role for post-MVP student portal (ADR-003)",
        default_scope=ScopeLevel.OWNED_ONLY,
        permission_codes=(),
        is_system_role=True,
        is_portal_role=True,
        is_active=False,
    ),
)
