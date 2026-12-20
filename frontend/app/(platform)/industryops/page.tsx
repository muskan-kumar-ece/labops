"use client";

import { useQuery } from "@tanstack/react-query";
import {
  Award,
  Briefcase,
  CalendarClock,
  FileText,
  FilterX,
  Handshake,
  Landmark,
  Presentation,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { IndustryOpsDashboardSection } from "@/components/industryops/IndustryOpsDashboardSection";
import {
  canAccessIndustryOpsDashboard,
  canAccessSponsoredProjects,
  canReadCollaborationOutcomes,
  canViewIndustryOpsSponsorshipAmounts,
  filterM66ScopedOrgUnits,
} from "@/components/industryops/M66Helpers";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DateRangePicker, DateRangeValue } from "@/components/shared/DateRangePicker";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import { getIndustryOpsDashboard } from "@/lib/api/industryops";
import {
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";

export default function IndustryOpsDashboardPage() {
  const router = useRouter();
  const { auth, can, canAny } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const allowed = canAccessIndustryOpsDashboard(can, canAny);
  const canViewSponsorshipAmounts = canViewIndustryOpsSponsorshipAmounts(can);

  const [campusId, setCampusId] = useState("");
  const [departmentId, setDepartmentId] = useState("");
  const [industrySector, setIndustrySector] = useState("");
  const [dateRange, setDateRange] = useState<DateRangeValue>({ from: "", to: "" });

  const invalidDates = Boolean(
    dateRange.from && dateRange.to && dateRange.from > dateRange.to
  );
  const cleanSector = industrySector.trim();

  const campusesQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "campuses", "all") : ["idle"],
    queryFn: listAllOrganizationCampuses,
    enabled: Boolean(tenantId && allowed),
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "departments", "all") : ["idle"],
    queryFn: listAllOrganizationDepartments,
    enabled: Boolean(tenantId && allowed),
  });

  const dashboardQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(tenantId, "industryops", "dashboard"),
          campusId,
          departmentId,
          cleanSector,
          dateRange.from,
          dateRange.to,
        ]
      : ["idle"],
    queryFn: () =>
      getIndustryOpsDashboard({
        campus_id: campusId || undefined,
        department_id: departmentId || undefined,
        date_from: dateRange.from || undefined,
        date_to: dateRange.to || undefined,
        industry_sector: cleanSector || undefined,
      }),
    enabled: Boolean(tenantId && allowed && !invalidDates),
  });

  if (!auth?.active_tenant) {
    return (
      <EmptyState
        title="No active institutional workspace"
        description="Switch to an institutional tenant to view the IndustryOps dashboard."
      />
    );
  }

  if (!allowed) {
    return (
      <EmptyState
        title="IndustryOps dashboard access restricted"
        description="Both analytics.dashboard.view and at least one industryops permission are required to view institutional IndustryOps KPIs."
      />
    );
  }

  const scopedOrgUnits = filterM66ScopedOrgUnits(
    campusesQuery.data ?? [],
    departmentsQuery.data ?? [],
    auth.membership
  );
  const visibleDepartments = campusId
    ? scopedOrgUnits.departments.filter((d) => d.campus_id === campusId)
    : scopedOrgUnits.departments;

  const data = dashboardQuery.data;
  const metrics = data?.metrics;
  const hasFilters = Boolean(
    campusId || departmentId || cleanSector || dateRange.from || dateRange.to
  );

  const isEmptyPortfolio = Boolean(
    metrics &&
    metrics.companies.total === 0 &&
    metrics.mous.active_count === 0 &&
    metrics.internship_opportunities.open_count === 0 &&
    metrics.internship_applications.total === 0 &&
    metrics.student_internships.active_count === 0 &&
    metrics.student_internships.completed_count === 0 &&
    metrics.visits.total_count === 0 &&
    metrics.sponsored_projects.total_count === 0 &&
    metrics.expert_sessions.total_count === 0 &&
    metrics.collaboration_outcomes.total_count === 0
  );

  const canCompanies = canAny(
    "industryops.companies.view",
    "industryops.companies.manage"
  );
  const canMous = canAny("industryops.mous.manage", "industryops.companies.view");
  const canInternships = can("industryops.internships.manage");
  const canVisits = canAny("industryops.visits.manage", "industryops.companies.view");
  const canSessions = canAny(
    "industryops.visits.manage",
    "industryops.companies.manage",
    "industryops.companies.view"
  );
  const canSponsored = canAccessSponsoredProjects(can, auth.membership?.scope_level);
  const canOutcomes = canReadCollaborationOutcomes(
    can,
    canAny,
    auth.membership?.scope_level
  );

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="industryops">IndustryOps Executive View</Badge>
            {data?.filters.scope_level ? (
              <Badge variant="outline">Scope: {data.filters.scope_level}</Badge>
            ) : null}
          </div>
          <h1 className="mt-2 text-[24px] font-semibold leading-8 tracking-[-0.02em] text-[var(--foreground)]">
            IndustryOps Partnerships &amp; Engagement KPIs
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Live institutional partners, MoUs, internship pipelines, faculty visits,
            expert sessions, sponsored research, and outcomes as of{" "}
            {data?.as_of_date ?? "today"}.
          </p>
        </div>

        <nav aria-label="IndustryOps quick navigation" className="flex flex-wrap gap-2">
          {canCompanies ? (
            <Link href="/industryops/companies">
              <Button variant="outline" size="sm">
                <Handshake className="size-3.5" aria-hidden="true" />
                <span>Partners</span>
              </Button>
            </Link>
          ) : null}
          {canMous ? (
            <Link href="/industryops/mous">
              <Button variant="outline" size="sm">
                <FileText className="size-3.5" aria-hidden="true" />
                <span>MoUs</span>
              </Button>
            </Link>
          ) : null}
          {canInternships ? (
            <Link href="/industryops/internships">
              <Button variant="outline" size="sm">
                <Briefcase className="size-3.5" aria-hidden="true" />
                <span>Internships</span>
              </Button>
            </Link>
          ) : null}
          {canVisits ? (
            <Link href="/industryops/visits">
              <Button variant="outline" size="sm">
                <CalendarClock className="size-3.5" aria-hidden="true" />
                <span>Visits</span>
              </Button>
            </Link>
          ) : null}
          {canSessions ? (
            <Link href="/industryops/expert-sessions">
              <Button variant="outline" size="sm">
                <Presentation className="size-3.5" aria-hidden="true" />
                <span>Expert Sessions</span>
              </Button>
            </Link>
          ) : null}
          {canSponsored ? (
            <Link href="/industryops/sponsored-projects">
              <Button variant="outline" size="sm">
                <Landmark className="size-3.5" aria-hidden="true" />
                <span>Sponsored Projects</span>
              </Button>
            </Link>
          ) : null}
          {canOutcomes ? (
            <Link href="/industryops/outcomes">
              <Button variant="outline" size="sm">
                <Award className="size-3.5" aria-hidden="true" />
                <span>Outcomes</span>
              </Button>
            </Link>
          ) : null}
        </nav>
      </header>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle as="h2" className="text-[14px]">
            Partnership &amp; Period Filters
          </CardTitle>
          <CardDescription>
            Scope all metrics across authorized campuses and departments, narrow partner
            companies by sector, or bound engagement events within dates.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <label
                htmlFor="ind-dash-campus"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Campus
              </label>
              <Select
                id="ind-dash-campus"
                value={campusId}
                onChange={(e) => {
                  const next = e.target.value;
                  setCampusId(next);
                  if (
                    departmentId &&
                    next &&
                    !scopedOrgUnits.departments.some(
                      (d) => d.id === departmentId && d.campus_id === next
                    )
                  ) {
                    setDepartmentId("");
                  }
                }}
              >
                <option value="">All accessible campuses</option>
                {scopedOrgUnits.campuses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} ({c.code})
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="ind-dash-department"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Department
              </label>
              <Select
                id="ind-dash-department"
                value={departmentId}
                onChange={(e) => setDepartmentId(e.target.value)}
              >
                <option value="">All accessible departments</option>
                {visibleDepartments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} ({d.code})
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="ind-dash-sector"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Industry Sector (Partners)
              </label>
              <Input
                id="ind-dash-sector"
                type="text"
                maxLength={100}
                value={industrySector}
                onChange={(e) => setIndustrySector(e.target.value)}
                placeholder="e.g. Semiconductors, FinTech"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-end justify-between gap-3 pt-1">
            <DateRangePicker value={dateRange} onChange={setDateRange} />
            {hasFilters ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  setCampusId("");
                  setDepartmentId("");
                  setIndustrySector("");
                  setDateRange({ from: "", to: "" });
                }}
              >
                <FilterX className="size-3.5" aria-hidden="true" />
                <span>Reset filters</span>
              </Button>
            ) : null}
          </div>
        </CardContent>
      </Card>

      {dashboardQuery.isError ? (
        <ErrorState
          message={
            dashboardQuery.error instanceof Error
              ? dashboardQuery.error.message
              : "Unable to load IndustryOps dashboard."
          }
          requestId={
            dashboardQuery.error instanceof LabOpsClientError
              ? dashboardQuery.error.requestId
              : undefined
          }
          onRetry={() => void dashboardQuery.refetch()}
        />
      ) : null}

      <IndustryOpsDashboardSection
        data={data}
        isLoading={dashboardQuery.isLoading}
        canViewSponsorshipAmounts={canViewSponsorshipAmounts}
      />

      {isEmptyPortfolio ? (
        <EmptyState
          title="No IndustryOps records match the current filters"
          description={
            hasFilters
              ? "Try broadening or resetting your campus, department, sector, or date filters."
              : "Register an industry partner or record a collaboration activity to populate these institutional metrics."
          }
          actionLabel={
            hasFilters
              ? "Clear all filters"
              : canCompanies
                ? "Go to Industry Partners"
                : undefined
          }
          onAction={
            hasFilters
              ? () => {
                  setCampusId("");
                  setDepartmentId("");
                  setIndustrySector("");
                  setDateRange({ from: "", to: "" });
                }
              : canCompanies
                ? () => router.push("/industryops/companies")
                : undefined
          }
        />
      ) : null}
    </div>
  );
}
