"use client";

import {
  Activity,
  Award,
  Bell,
  Briefcase,
  Building2,
  CalendarClock,
  CalendarDays,
  ClipboardCheck,
  Cpu,
  CreditCard,
  Download,
  FileSearch,
  FileText,
  FlaskConical,
  FolderKanban,
  GraduationCap,
  Handshake,
  BookOpen,
  KeyRound,
  Landmark,
  LayoutDashboard,
  Link2,
  LogOut,
  MapPin,
  Menu,
  Network,
  Package,
  Presentation,
  QrCode,
  ShieldCheck,
  Tags,
  Truck,
  Upload,
  Users,
  Wrench,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ReactNode, useState } from "react";

import {
  canAccessIndustryOpsDashboard,
  canAccessSponsoredProjects,
  canReadCollaborationOutcomes,
} from "@/components/industryops/M66Helpers";
import { NotificationBell } from "@/components/layout/NotificationBell";
import { SubscriptionBanner } from "@/components/layout/SubscriptionBanner";
import { WorkspaceSwitcher } from "@/components/layout/WorkspaceSwitcher";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Sheet } from "@/components/ui/sheet";
import { useAuth } from "@/lib/auth/context";
import { cn } from "@/lib/utils";

interface NavItem {
  href: string;
  label: string;
  icon: typeof LayoutDashboard;
  visible: boolean;
}

export function AppShell({ children }: { children: ReactNode }) {
  const { auth, can, canAny, logout } = useAuth();
  const pathname = usePathname();
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const navItems: NavItem[] = [
    {
      href: "/dashboard",
      label: "Workspace Overview",
      icon: LayoutDashboard,
      visible: true,
    },
    {
      href: "/labops/dashboard",
      label: "LabOps Dashboard",
      icon: Activity,
      visible: can("analytics.dashboard.view"),
    },
    {
      href: "/researchops",
      label: "ResearchOps Dashboard",
      icon: Activity,
      visible: can("analytics.dashboard.view") && can("researchops.projects.view"),
    },
    {
      href: "/researchops/projects",
      label: "Research Projects",
      icon: FolderKanban,
      visible: can("researchops.projects.view"),
    },
    {
      href: "/researchops/faculty",
      label: "Faculty Profiles",
      icon: GraduationCap,
      visible: canAny("researchops.projects.view", "researchops.profiles.manage"),
    },
    {
      href: "/researchops/students",
      label: "Student Profiles",
      icon: Users,
      visible: can("researchops.students.manage"),
    },
    {
      href: "/researchops/publications",
      label: "Publications Queue",
      icon: BookOpen,
      visible: canAny(
        "researchops.projects.view",
        "researchops.publications.manage",
        "researchops.publications.verify"
      ),
    },
    {
      href: "/researchops/patents",
      label: "Patents Queue",
      icon: FileSearch,
      visible: canAny(
        "researchops.projects.view",
        "researchops.patents.manage",
        "researchops.patents.verify"
      ),
    },
    {
      href: "/industryops",
      label: "IndustryOps Dashboard",
      icon: Activity,
      visible: canAccessIndustryOpsDashboard(can, canAny),
    },
    {
      href: "/industryops/companies",
      label: "Industry Partners",
      icon: Handshake,
      visible: canAny("industryops.companies.view", "industryops.companies.manage"),
    },
    {
      href: "/industryops/mous",
      label: "MoU Agreements",
      icon: FileText,
      visible: canAny("industryops.mous.manage", "industryops.companies.view"),
    },
    {
      href: "/industryops/internships",
      label: "Internships",
      icon: Briefcase,
      visible: can("industryops.internships.manage"),
    },
    {
      href: "/industryops/visits",
      label: "Industry Visits",
      icon: CalendarClock,
      visible: canAny("industryops.visits.manage", "industryops.companies.view"),
    },
    {
      href: "/industryops/expert-sessions",
      label: "Industry Expert Sessions",
      icon: Presentation,
      visible: canAny(
        "industryops.visits.manage",
        "industryops.companies.manage",
        "industryops.companies.view"
      ),
    },
    {
      href: "/industryops/sponsored-projects",
      label: "Sponsored Projects",
      icon: Landmark,
      visible: canAccessSponsoredProjects(can, auth?.membership?.scope_level),
    },
    {
      href: "/industryops/outcomes",
      label: "Collaboration Outcomes",
      icon: Award,
      visible: canReadCollaborationOutcomes(can, canAny, auth?.membership?.scope_level),
    },
    {
      href: "/labops/laboratories",
      label: "Laboratories",
      icon: FlaskConical,
      visible: can("labops.laboratories.view"),
    },
    {
      href: "/labops/assets",
      label: "Equipment & Assets",
      icon: Cpu,
      visible: can("labops.assets.view"),
    },
    {
      href: "/labops/assets/scan",
      label: "QR Asset Scanner",
      icon: QrCode,
      visible: can("labops.assets.view"),
    },
    {
      href: "/labops/assets/import",
      label: "Bulk Asset Import",
      icon: Upload,
      visible:
        can("labops.assets.import") && auth?.membership?.scope_level !== "OWNED_ONLY",
    },
    {
      href: "/labops/bookings",
      label: "Bookings",
      icon: CalendarDays,
      visible: canAny(
        "labops.bookings.view",
        "labops.bookings.request",
        "labops.bookings.approve",
        "labops.laboratories.view",
        "labops.assets.view"
      ),
    },
    {
      href: "/labops/taxonomy",
      label: "LabOps Taxonomy",
      icon: Tags,
      visible: canAny("labops.laboratories.view", "labops.assets.view"),
    },
    {
      href: "/labops/maintenance",
      label: "Maintenance",
      icon: Wrench,
      visible: canAny(
        "labops.assets.view",
        "labops.maintenance.create",
        "labops.maintenance.assign",
        "labops.maintenance.close"
      ),
    },
    {
      href: "/labops/calibration",
      label: "Calibration",
      icon: ClipboardCheck,
      visible: canAny("labops.assets.view", "labops.calibration.manage"),
    },
    {
      href: "/labops/inventory",
      label: "Inventory & Stock",
      icon: Package,
      visible: canAny(
        "labops.inventory.view",
        "labops.inventory.transact",
        "labops.inventory.adjust"
      ),
    },
    {
      href: "/labops/suppliers",
      label: "Suppliers & Purchases",
      icon: Truck,
      visible: canAny("labops.inventory.view", "labops.suppliers.manage"),
    },
    {
      href: "/organization/profile",
      label: "Institution Profile",
      icon: Building2,
      visible: true,
    },
    {
      href: "/organization/relationships",
      label: "Affiliated Institutions",
      icon: Link2,
      visible:
        can("organization.profile.manage") && auth?.membership?.scope_level === "TENANT",
    },
    {
      href: "/organization/campuses",
      label: "Campuses",
      icon: MapPin,
      visible: true,
    },
    {
      href: "/organization/departments",
      label: "Departments",
      icon: Network,
      visible: true,
    },
    {
      href: "/organization/members",
      label: "Staff & Invitations",
      icon: Users,
      visible: canAny("organization.users.invite", "organization.roles.manage"),
    },
    {
      href: "/organization/roles",
      label: "Roles & Permissions",
      icon: ShieldCheck,
      visible: canAny("organization.roles.manage", "organization.users.invite"),
    },
    {
      href: "/organization/audit-logs",
      label: "Audit Trail",
      icon: FileSearch,
      visible: can("organization.audit.view"),
    },
    {
      href: "/organization/exports",
      label: "Data Exports",
      icon: Download,
      visible: can("organization.exports.manage"),
    },
    {
      href: "/billing",
      label: "Billing & Plan",
      icon: CreditCard,
      visible: canAny("billing.subscription.view", "billing.subscription.manage"),
    },
    {
      href: "/notifications",
      label: "Notifications",
      icon: Bell,
      visible: true,
    },
    {
      href: "/settings",
      label: "Security & Sessions",
      icon: KeyRound,
      visible: true,
    },
  ].filter((item) => item.visible);

  const renderLinks = (onNavigate?: () => void) => (
    <nav aria-label="Workspace navigation" className="flex flex-col gap-1">
      {navItems.map((item) => {
        const active =
          pathname === item.href ||
          (item.href === "/labops/assets"
            ? pathname.startsWith("/labops/assets/") &&
              !pathname.startsWith("/labops/assets/scan") &&
              !pathname.startsWith("/labops/assets/import")
            : item.href !== "/dashboard" &&
              item.href !== "/researchops" &&
              item.href !== "/industryops" &&
              pathname.startsWith(`${item.href}/`));
        const Icon = item.icon;
        return (
          <Link
            key={item.href}
            href={item.href}
            aria-current={active ? "page" : undefined}
            onClick={onNavigate}
            className={cn(
              "flex h-9 items-center gap-2.5 rounded-[var(--radius-md)] px-3 text-[13px] font-medium transition-colors",
              active
                ? "bg-[var(--primary-subtle)] text-[var(--primary)]"
                : "text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
            )}
          >
            <Icon className="size-4 shrink-0" aria-hidden="true" />
            <span className="truncate">{item.label}</span>
          </Link>
        );
      })}
    </nav>
  );

  return (
    <div className="flex min-h-[100dvh] bg-[var(--background)] text-[var(--foreground)]">
      {/* Desktop sidebar */}
      <aside className="hidden w-64 shrink-0 flex-col border-r border-[var(--border)] bg-[var(--card)] lg:flex">
        <div className="flex h-16 items-center gap-2.5 border-b border-[var(--border)] px-5">
          <span className="inline-flex size-8 items-center justify-center rounded-[var(--radius-md)] bg-[var(--primary)] font-mono text-[13px] font-semibold text-[var(--primary-foreground)]">
            LO
          </span>
          <div className="min-w-0">
            <p className="text-[14px] font-semibold leading-none tracking-[-0.01em]">
              LabOps
            </p>
            <p className="mt-1 truncate text-[11px] text-[var(--muted-foreground)]">
              {auth?.active_tenant?.name ?? "Institutional Workspace"}
            </p>
          </div>
        </div>
        <div className="flex-1 overflow-y-auto p-3">{renderLinks()}</div>
        <div className="border-t border-[var(--border)] p-3">
          <div className="rounded-[var(--radius-md)] bg-[var(--muted)]/60 p-3">
            <p className="truncate text-[13px] font-medium text-[var(--foreground)]">
              {auth?.user.full_name}
            </p>
            <p className="truncate text-[12px] text-[var(--muted-foreground)]">
              {auth?.user.email}
            </p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {auth?.mfa_verified ? (
                <Badge variant="success">MFA Verified</Badge>
              ) : auth?.requires_mfa || auth?.user.mfa_enabled ? (
                <Link
                  href={auth?.user.mfa_enabled ? "/mfa" : "/mfa?enroll=1"}
                  className="rounded-full"
                >
                  <Badge variant="warning">MFA Required</Badge>
                </Link>
              ) : (
                <Badge variant="outline">MFA Optional</Badge>
              )}
              {auth?.membership ? (
                <Badge variant="info">{auth.membership.scope_level}</Badge>
              ) : null}
            </div>
          </div>
        </div>
      </aside>

      {/* Mobile navigation drawer */}
      <Sheet
        open={mobileNavOpen}
        onClose={() => setMobileNavOpen(false)}
        title={auth?.active_tenant?.name ?? "LabOps Workspace"}
      >
        {renderLinks(() => setMobileNavOpen(false))}
      </Sheet>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="relative z-30 flex h-16 shrink-0 items-center justify-between gap-3 border-b border-[var(--border)] bg-[var(--card)] px-4 sm:px-6">
          <div className="flex min-w-0 items-center gap-2.5">
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              aria-label="Open navigation menu"
              className="inline-flex size-9 items-center justify-center rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] text-[var(--foreground)] lg:hidden"
            >
              <Menu className="size-4" aria-hidden="true" />
            </button>
            <WorkspaceSwitcher />
          </div>

          <div className="flex items-center gap-2">
            <NotificationBell />
            {auth && auth.requires_mfa && !auth.mfa_verified ? (
              <Link
                href={auth.user.mfa_enabled ? "/mfa" : "/mfa?enroll=1"}
                className="inline-flex h-8 items-center rounded-[var(--radius-md)] bg-[var(--warning-solid)] px-3 text-[12px] font-semibold text-white"
              >
                {auth.user.mfa_enabled ? "Verify MFA Session" : "Complete MFA Setup"}
              </Link>
            ) : null}
            <Button
              type="button"
              variant="outline"
              size="sm"
              aria-label="Sign Out"
              onClick={() => void logout()}
            >
              <LogOut className="size-3.5" aria-hidden="true" />
              <span className="hidden sm:inline">Sign Out</span>
            </Button>
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1440px] flex-1 px-4 py-6 sm:px-6 lg:px-8">
          {auth?.requires_mfa && !auth.mfa_verified ? (
            <div
              role="alert"
              className="mb-6 flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-[var(--warning)] bg-[var(--warning-subtle)] p-4 text-[13px]"
            >
              <div>
                <p className="font-semibold text-[var(--foreground)]">
                  Multi-Factor Authentication Enrollment Required
                </p>
                <p className="mt-0.5 text-[var(--muted-foreground)]">
                  Your administrative role requires TOTP authenticator verification before
                  accessing institutional governance or commercial pages.
                </p>
              </div>
              <Link
                href={auth.user.mfa_enabled ? "/mfa" : "/mfa?enroll=1"}
                className="inline-flex h-9 items-center rounded-[var(--radius-md)] bg-[var(--primary)] px-4 text-[13px] font-medium text-[var(--primary-foreground)]"
              >
                {auth.user.mfa_enabled ? "Verify MFA Now" : "Enroll TOTP Now"}
              </Link>
            </div>
          ) : (
            <>
              <SubscriptionBanner />
              {children}
            </>
          )}
        </main>
      </div>
    </div>
  );
}
