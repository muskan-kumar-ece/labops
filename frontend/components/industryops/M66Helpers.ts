/** Shared M6.6 Stage 2C permission, org-scope, and selector helpers. */

import type {
  CampusRecord,
  CollaborationOutcomeType,
  DepartmentRecord,
  IncubationStage,
  MouAgreementRecord,
  ResearchProjectType,
  SponsoredProjectRecord,
  SponsoredProjectStatus,
} from "@/lib/api/industryops";
import type {
  FacultyProfileSummary,
  Patent,
  Publication,
  ResearchProjectSummary,
} from "@/lib/api/researchops";
import type {
  ActiveMembership,
  AuthContextPayload,
  PaginatedResponse,
  ScopeLevel,
} from "@/lib/auth/types";
import type { PaginatedResult } from "@/lib/api/industryops";

export const SPONSORED_PROJECT_STATUS_LABELS: Record<SponsoredProjectStatus, string> = {
  PROPOSED: "Proposed",
  ACTIVE: "Active",
  COMPLETED: "Completed",
  CANCELLED: "Cancelled",
};

export const OUTCOME_TYPE_LABELS: Record<CollaborationOutcomeType, string> = {
  PROTOTYPE_DELIVERED: "Prototype Delivered",
  JOINT_PATENT: "Joint Patent",
  JOINT_PUBLICATION: "Joint Publication",
  CONSULTANCY: "Consultancy",
  LAB_SETUP: "Lab Setup",
  PLACEMENT_CONVERSION: "Placement Conversion (Aggregate)",
  OTHER: "Other Collaboration Outcome",
};

export const RESEARCH_PROJECT_TYPE_LABELS: Record<ResearchProjectType, string> = {
  FACULTY_RESEARCH: "Faculty Research",
  STUDENT_PROJECT: "Student Project",
  INNOVATION: "Innovation",
};

export const INCUBATION_STAGE_LABELS: Record<IncubationStage, string> = {
  IDEATION: "Ideation",
  PROTOTYPING: "Prototyping",
  INCUBATED: "Incubated",
  COMMERCIALIZED: "Commercialized",
};

export const INDUSTRYOPS_DASHBOARD_ANCHOR_PERMISSION = "analytics.dashboard.view";
export const INDUSTRYOPS_DASHBOARD_ANY_PERMISSIONS = [
  "industryops.companies.view",
  "industryops.companies.manage",
  "industryops.mous.manage",
  "industryops.internships.manage",
  "industryops.sponsored_projects.manage",
  "industryops.visits.manage",
  "industryops.outcomes.manage",
] as const;

type CanFn = (perm: string) => boolean;
type CanAnyFn = (...perms: string[]) => boolean;

export function canAccessIndustryOpsDashboard(can: CanFn, canAny: CanAnyFn): boolean {
  return (
    can(INDUSTRYOPS_DASHBOARD_ANCHOR_PERMISSION) &&
    canAny(...INDUSTRYOPS_DASHBOARD_ANY_PERMISSIONS)
  );
}

export function canViewIndustryOpsSponsorshipAmounts(can: CanFn): boolean {
  return can("industryops.sponsored_projects.manage");
}

export function isOwnedOnlyScope(
  scopeOrAuth?: ScopeLevel | AuthContextPayload | null
): boolean {
  if (!scopeOrAuth) {
    return false;
  }
  if (typeof scopeOrAuth === "string") {
    return scopeOrAuth === "OWNED_ONLY";
  }
  return scopeOrAuth.membership?.scope_level === "OWNED_ONLY";
}

export function canAccessSponsoredProjects(
  can: CanFn,
  scopeLevel?: ScopeLevel | null
): boolean {
  return can("industryops.sponsored_projects.manage") && scopeLevel !== "OWNED_ONLY";
}

export function canReadCollaborationOutcomes(
  can: CanFn,
  canAny: CanAnyFn,
  scopeLevel?: ScopeLevel | null
): boolean {
  if (scopeLevel === "OWNED_ONLY") {
    return false;
  }
  return (
    can("industryops.outcomes.manage") ||
    (can("analytics.dashboard.view") &&
      canAny(
        "researchops.publications.verify",
        "researchops.patents.verify",
        "organization.audit.view"
      ))
  );
}

export function canManageCollaborationOutcomes(
  can: CanFn,
  scopeLevel?: ScopeLevel | null,
  writeRestricted = false
): boolean {
  return (
    !writeRestricted && can("industryops.outcomes.manage") && scopeLevel !== "OWNED_ONLY"
  );
}

export function canQueryCompanyOptionsSelector(canAny: CanAnyFn): boolean {
  return canAny(
    "industryops.companies.view",
    "industryops.companies.manage",
    "industryops.visits.manage"
  );
}

export function canQueryMouSelector(canAny: CanAnyFn): boolean {
  return canAny("industryops.mous.manage", "industryops.companies.view");
}

export function canQueryResearchProjectSelector(can: CanFn): boolean {
  return can("researchops.projects.view");
}

export function canQueryFacultyProfileSelector(canAny: CanAnyFn): boolean {
  return canAny("researchops.projects.view", "researchops.profiles.manage");
}

export function canQueryPublicationSelector(canAny: CanAnyFn): boolean {
  return canAny(
    "researchops.projects.view",
    "researchops.publications.manage",
    "researchops.publications.verify"
  );
}

export function canQueryPatentSelector(canAny: CanAnyFn): boolean {
  return canAny(
    "researchops.projects.view",
    "researchops.patents.manage",
    "researchops.patents.verify"
  );
}

export interface ScopedOrgUnitsResult {
  campuses: CampusRecord[];
  departments: DepartmentRecord[];
  isTenantScope: boolean;
  isCampusScope: boolean;
  isDepartmentScope: boolean;
  defaultCampusId: string;
  defaultDepartmentId: string;
}

export function filterM66ScopedOrgUnits(
  campuses: CampusRecord[],
  departments: DepartmentRecord[],
  membership?: ActiveMembership | null
): ScopedOrgUnitsResult {
  const scope = membership?.scope_level ?? "TENANT";
  if (!membership || scope === "TENANT") {
    return {
      campuses,
      departments,
      isTenantScope: true,
      isCampusScope: false,
      isDepartmentScope: false,
      defaultCampusId: "",
      defaultDepartmentId: "",
    };
  }

  const allowedCampuses = new Set(
    membership.scoped_campus_ids.length > 0
      ? membership.scoped_campus_ids
      : membership.primary_campus_id
        ? [membership.primary_campus_id]
        : []
  );
  const allowedDepts = new Set(
    membership.scoped_department_ids.length > 0
      ? membership.scoped_department_ids
      : membership.primary_department_id
        ? [membership.primary_department_id]
        : []
  );

  const scopedDepts =
    allowedDepts.size > 0
      ? departments.filter((d) => allowedDepts.has(d.id))
      : allowedCampuses.size > 0
        ? departments.filter((d) => allowedCampuses.has(d.campus_id))
        : departments;

  const deptCampuses = new Set(scopedDepts.map((d) => d.campus_id));
  const scopedCampuses =
    allowedCampuses.size > 0
      ? campuses.filter((c) => allowedCampuses.has(c.id))
      : deptCampuses.size > 0
        ? campuses.filter((c) => deptCampuses.has(c.id))
        : campuses;

  const isDept = scope === "DEPARTMENT";
  const defaultDepartmentId = isDept
    ? (scopedDepts[0]?.id ?? membership.primary_department_id ?? "")
    : "";
  const matchedDept = scopedDepts.find((d) => d.id === defaultDepartmentId);
  const defaultCampusId =
    matchedDept?.campus_id ?? scopedCampuses[0]?.id ?? membership.primary_campus_id ?? "";

  return {
    campuses: scopedCampuses,
    departments: scopedDepts,
    isTenantScope: false,
    isCampusScope: scope === "CAMPUS",
    isDepartmentScope: isDept,
    defaultCampusId,
    defaultDepartmentId,
  };
}

export function formatMouOptionLabel(
  mou: Pick<MouAgreementRecord, "reference_number" | "title" | "status">
): string {
  return `${mou.reference_number} — ${mou.title} (${mou.status})`;
}

export function formatResearchProjectOptionLabel(
  project: Pick<
    ResearchProjectSummary,
    "project_code" | "title" | "project_type" | "status"
  >
): string {
  return `${project.project_code} — ${project.title} (${project.project_type}, ${project.status})`;
}

export function formatPublicationOptionLabel(
  pub: Pick<Publication, "title" | "publication_type" | "publication_year" | "doi">
): string {
  return `${pub.title} (${pub.publication_type}, ${pub.publication_year}${pub.doi ? `, DOI: ${pub.doi}` : ""})`;
}

export function formatPatentOptionLabel(
  pat: Pick<Patent, "title" | "application_number" | "patent_number" | "jurisdiction">
): string {
  const ref = pat.patent_number || pat.application_number;
  return `${pat.title} (${pat.jurisdiction}${ref ? ` — ${ref}` : ""})`;
}

export function formatFacultyProfileOptionLabel(
  profile: Pick<FacultyProfileSummary, "full_name" | "employee_code" | "designation">
): string {
  const meta = [profile.employee_code, profile.designation].filter(Boolean).join(" · ");
  return meta ? `${profile.full_name} (${meta})` : profile.full_name;
}

export function formatOutcomeSponsoredProjectOptionLabel(
  sp: Pick<SponsoredProjectRecord, "title" | "status" | "company_name">
): string {
  return `${sp.title}${sp.company_name ? ` — ${sp.company_name}` : ""} (${sp.status})`;
}

export function toPaginatedSearchResult<T>(
  response: PaginatedResponse<T>
): PaginatedResult<T> {
  return {
    count: response.count ?? response.results.length,
    next: response.next ?? null,
    previous: response.previous ?? null,
    results: response.results,
  };
}
