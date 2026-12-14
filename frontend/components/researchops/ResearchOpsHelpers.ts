/** Shared RBAC capability helpers and UI styling constants for ResearchOps. */

export const RESEARCHOPS_TEXTAREA_CLASS =
  "flex min-h-[84px] w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[14px] text-[var(--foreground)] placeholder:text-[var(--muted-foreground)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)] disabled:cursor-not-allowed disabled:opacity-50 aria-[invalid=true]:border-[var(--destructive)]";

export type PermissionCheckFn = (permission: string) => boolean;

export function canAccessResearchOpsDashboard(can: PermissionCheckFn): boolean {
  return can("analytics.dashboard.view") && can("researchops.projects.view");
}

export function canReadResearchOpsMembers(can: PermissionCheckFn): boolean {
  return (
    can("researchops.profiles.manage") ||
    can("researchops.projects.create") ||
    can("researchops.projects.update") ||
    can("researchops.projects.approve")
  );
}

export function canManageResearchProjectTeam(can: PermissionCheckFn): boolean {
  return (
    can("researchops.projects.create") ||
    can("researchops.projects.update") ||
    can("researchops.projects.approve")
  );
}

export function canViewLabOpsBookings(can: PermissionCheckFn): boolean {
  return (
    can("labops.bookings.request") ||
    can("labops.bookings.approve") ||
    can("labops.laboratories.view") ||
    can("labops.assets.view")
  );
}

export function canViewLabOpsInventory(can: PermissionCheckFn): boolean {
  return can("labops.inventory.view");
}

export function parseResearchAreasInput(raw: string): string[] {
  return Array.from(
    new Set(
      raw
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean)
    )
  );
}
