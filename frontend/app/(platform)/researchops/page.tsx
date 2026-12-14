"use client";

import { useQuery } from "@tanstack/react-query";
import {
  Award,
  BookOpen,
  FileSpreadsheet,
  FilterX,
  FolderKanban,
  GraduationCap,
  Users,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { canAccessResearchOpsDashboard } from "@/components/researchops/ResearchOpsHelpers";
import { DateRangePicker, DateRangeValue } from "@/components/shared/DateRangePicker";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { StatCard } from "@/components/shared/StatCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  formatPaiseToCurrency,
  getResearchOpsDashboard,
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
} from "@/lib/api/researchops";
import type { ResearchProjectTypeEnum } from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const CURRENCIES = ["INR", "USD", "EUR", "GBP"] as const;

export default function ResearchOpsDashboardPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const allowed = canAccessResearchOpsDashboard(can);

  const [campusId, setCampusId] = useState("");
  const [departmentId, setDepartmentId] = useState("");
  const [projectType, setProjectType] = useState<"" | ResearchProjectTypeEnum>("");
  const [dateRange, setDateRange] = useState<DateRangeValue>({ from: "", to: "" });
  const [currency, setCurrency] = useState("INR");

  const invalidDates = Boolean(
    dateRange.from && dateRange.to && dateRange.from > dateRange.to
  );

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
          ...tenantQueryKey(tenantId, "researchops", "dashboard"),
          campusId,
          departmentId,
          projectType,
          dateRange.from,
          dateRange.to,
          currency,
        ]
      : ["idle"],
    queryFn: () =>
      getResearchOpsDashboard({
        campus_id: campusId || undefined,
        department_id: departmentId || undefined,
        project_type: projectType || undefined,
        date_from: dateRange.from || undefined,
        date_to: dateRange.to || undefined,
        currency,
      }),
    enabled: Boolean(tenantId && allowed && !invalidDates),
  });

  if (!auth?.active_tenant) {
    return (
      <EmptyState
        title="No active institutional workspace"
        description="Switch to an institutional tenant to view the ResearchOps dashboard."
      />
    );
  }

  if (!allowed) {
    return (
      <EmptyState
        title="ResearchOps dashboard access restricted"
        description="Both analytics.dashboard.view and researchops.projects.view permissions are required to view institutional ResearchOps KPIs."
      />
    );
  }

  const campuses = campusesQuery.data ?? [];
  const departments = departmentsQuery.data ?? [];
  const visibleDepartments = campusId
    ? departments.filter((dept) => dept.campus_id === campusId)
    : departments;

  const data = dashboardQuery.data;
  const metrics = data?.metrics;
  const effectiveCurrency = data?.filters.currency ?? currency;
  const hasFilters = Boolean(
    campusId ||
    departmentId ||
    projectType ||
    dateRange.from ||
    dateRange.to ||
    currency !== "INR"
  );

  const canFaculty =
    can("researchops.projects.view") || can("researchops.profiles.manage");
  const canStudents = can("researchops.students.manage");
  const canPublications =
    can("researchops.projects.view") ||
    can("researchops.publications.manage") ||
    can("researchops.publications.verify");
  const canPatents =
    can("researchops.projects.view") ||
    can("researchops.patents.manage") ||
    can("researchops.patents.verify");

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="researchops">ResearchOps Executive View</Badge>
            {data?.filters.scope_level ? (
              <Badge variant="outline">Scope: {data.filters.scope_level}</Badge>
            ) : null}
          </div>
          <h1 className="mt-2 text-[24px] font-semibold leading-8 tracking-[-0.02em] text-[var(--foreground)]">
            ResearchOps Portfolio &amp; Grant KPIs
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Scoped non-draft research projects, milestone delivery, grant utilization, and
            verified intellectual output as of {data?.as_of_date ?? "today"}.
          </p>
        </div>

        <nav aria-label="ResearchOps quick navigation" className="flex flex-wrap gap-2">
          <Link href="/researchops/projects">
            <Button variant="outline" size="sm">
              <FolderKanban className="size-3.5" aria-hidden="true" />
              <span>Projects</span>
            </Button>
          </Link>
          {canFaculty ? (
            <Link href="/researchops/faculty">
              <Button variant="outline" size="sm">
                <Users className="size-3.5" aria-hidden="true" />
                <span>Faculty</span>
              </Button>
            </Link>
          ) : null}
          {canStudents ? (
            <Link href="/researchops/students">
              <Button variant="outline" size="sm">
                <GraduationCap className="size-3.5" aria-hidden="true" />
                <span>Students</span>
              </Button>
            </Link>
          ) : null}
          {canPublications ? (
            <Link href="/researchops/publications">
              <Button variant="outline" size="sm">
                <BookOpen className="size-3.5" aria-hidden="true" />
                <span>Publications</span>
              </Button>
            </Link>
          ) : null}
          {canPatents ? (
            <Link href="/researchops/patents">
              <Button variant="outline" size="sm">
                <Award className="size-3.5" aria-hidden="true" />
                <span>Patents</span>
              </Button>
            </Link>
          ) : null}
        </nav>
      </header>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle as="h2" className="text-[14px]">
            Portfolio &amp; Grant Filters
          </CardTitle>
          <CardDescription>
            Filter ResearchOps metrics across authorized campuses, departments, project
            categories, date bounds, and grant currency.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <label
                htmlFor="ro-dash-campus"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Campus
              </label>
              <Select
                id="ro-dash-campus"
                value={campusId}
                onChange={(e) => {
                  const next = e.target.value;
                  setCampusId(next);
                  if (
                    departmentId &&
                    next &&
                    !departments.some(
                      (d) => d.id === departmentId && d.campus_id === next
                    )
                  ) {
                    setDepartmentId("");
                  }
                }}
              >
                <option value="">All accessible campuses</option>
                {campuses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} ({c.code})
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="ro-dash-department"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Department
              </label>
              <Select
                id="ro-dash-department"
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
                htmlFor="ro-dash-type"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Project Type
              </label>
              <Select
                id="ro-dash-type"
                value={projectType}
                onChange={(e) =>
                  setProjectType(e.target.value as "" | ResearchProjectTypeEnum)
                }
              >
                <option value="">All project types</option>
                <option value="FACULTY_RESEARCH">Faculty Research</option>
                <option value="STUDENT_PROJECT">Student Project</option>
                <option value="INNOVATION">Innovation</option>
              </Select>
            </div>

            <div>
              <label
                htmlFor="ro-dash-currency"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Grant Currency
              </label>
              <Select
                id="ro-dash-currency"
                value={currency}
                onChange={(e) => setCurrency(e.target.value)}
              >
                {CURRENCIES.map((cur) => (
                  <option key={cur} value={cur}>
                    {cur}
                  </option>
                ))}
              </Select>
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
                  setProjectType("");
                  setDateRange({ from: "", to: "" });
                  setCurrency("INR");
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
              : "Unable to load ResearchOps dashboard."
          }
          requestId={
            dashboardQuery.error instanceof LabOpsClientError
              ? dashboardQuery.error.requestId
              : undefined
          }
          onRetry={() => void dashboardQuery.refetch()}
        />
      ) : null}

      <section aria-label="Primary portfolio and delivery KPIs">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div data-testid="ro-kpi-total-projects">
            <StatCard
              label="Total Non-Draft Projects"
              value={metrics?.total_non_draft_projects ?? 0}
              helperText="Excludes DRAFT, CANCELLED & REJECTED"
              isLoading={dashboardQuery.isLoading}
            />
          </div>
          <div data-testid="ro-kpi-active-projects">
            <StatCard
              label="Active Projects"
              value={metrics?.active_projects_count ?? 0}
              helperText="APPROVED, IN_PROGRESS & ON_HOLD"
              isLoading={dashboardQuery.isLoading}
            />
          </div>
          <div data-testid="ro-kpi-completed-projects">
            <StatCard
              label="Completed Projects"
              value={metrics?.completed_projects_count ?? 0}
              helperText={
                metrics
                  ? `${metrics.project_completion_rate_percent}% completion rate`
                  : undefined
              }
              isLoading={dashboardQuery.isLoading}
            />
          </div>
          <div data-testid="ro-kpi-delayed-projects">
            <StatCard
              label="Delayed Projects"
              value={metrics?.delayed_projects_count ?? 0}
              helperText="Active past expected end date or overdue milestone"
              isLoading={dashboardQuery.isLoading}
            />
          </div>
        </div>
      </section>

      <section aria-label="Milestones and participation KPIs">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div data-testid="ro-kpi-overdue-milestones">
            <StatCard
              label="Overdue Milestones"
              value={metrics?.overdue_milestones_count ?? 0}
              helperText="Open deliverables past due date"
              isLoading={dashboardQuery.isLoading}
            />
          </div>
          <div data-testid="ro-kpi-open-milestones">
            <StatCard
              label="Open Milestones"
              value={metrics?.open_pending_milestones_count ?? 0}
              helperText="PENDING or IN_PROGRESS items"
              isLoading={dashboardQuery.isLoading}
            />
          </div>
          <div data-testid="ro-kpi-faculty-participation">
            <StatCard
              label="Faculty Participation"
              value={metrics?.faculty_participation_count ?? 0}
              helperText="Distinct active guides & PIs in scope"
              isLoading={dashboardQuery.isLoading}
            />
          </div>
          <div data-testid="ro-kpi-student-participation">
            <StatCard
              label="Student Participation"
              value={metrics?.student_participation_count ?? 0}
              helperText="Active project student participants (0 PII)"
              isLoading={dashboardQuery.isLoading}
            />
          </div>
        </div>
      </section>

      <section aria-label="Funding allocations and expenditure KPIs">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div data-testid="ro-kpi-funding-allocated">
            <StatCard
              label={`Grant Allocated (${effectiveCurrency})`}
              value={
                metrics
                  ? formatPaiseToCurrency(
                      metrics.funding.allocated_amount_paise,
                      effectiveCurrency
                    )
                  : "—"
              }
              helperText={
                metrics
                  ? `${metrics.funding.utilization_percent}% utilization across ledger`
                  : undefined
              }
              isLoading={dashboardQuery.isLoading}
            />
          </div>
          <div data-testid="ro-kpi-funding-disbursed">
            <StatCard
              label={`Disbursed (${effectiveCurrency})`}
              value={
                metrics
                  ? formatPaiseToCurrency(
                      metrics.funding.disbursed_paise,
                      effectiveCurrency
                    )
                  : "—"
              }
              helperText={
                metrics
                  ? `Cash in hand: ${formatPaiseToCurrency(metrics.funding.cash_in_hand_paise, effectiveCurrency)}`
                  : undefined
              }
              isLoading={dashboardQuery.isLoading}
            />
          </div>
          <div data-testid="ro-kpi-funding-spent">
            <StatCard
              label={`Expenditure Spent (${effectiveCurrency})`}
              value={
                metrics
                  ? formatPaiseToCurrency(metrics.funding.spent_paise, effectiveCurrency)
                  : "—"
              }
              helperText={
                metrics
                  ? `Remaining allocation: ${formatPaiseToCurrency(metrics.funding.remaining_allocated_paise, effectiveCurrency)}`
                  : undefined
              }
              isLoading={dashboardQuery.isLoading}
            />
          </div>
        </div>
      </section>

      <section
        aria-label="Portfolio breakdown and research outputs"
        className="grid grid-cols-1 gap-4 lg:grid-cols-2"
      >
        <Card data-testid="ro-kpi-projects-by-type">
          <CardHeader>
            <CardTitle as="h2">Portfolio by Category &amp; Outcomes</CardTitle>
            <CardDescription>
              Non-draft project distribution (GOV-004 quotas) and completed outcomes
              recorded.
            </CardDescription>
          </CardHeader>
          <CardContent className="grid grid-cols-2 gap-3 text-[13px]">
            <div className="rounded-[var(--radius-md)] border border-[var(--border)] p-3">
              <p className="text-[12px] text-[var(--muted-foreground)]">
                Faculty Research
              </p>
              <p className="mt-1 tabular-nums text-[20px] font-semibold">
                {metrics?.projects_by_type.faculty_research ?? 0}
              </p>
            </div>
            <div className="rounded-[var(--radius-md)] border border-[var(--border)] p-3">
              <p className="text-[12px] text-[var(--muted-foreground)]">
                Student Projects
              </p>
              <p className="mt-1 tabular-nums text-[20px] font-semibold">
                {metrics?.projects_by_type.student_project ?? 0}
              </p>
            </div>
            <div className="rounded-[var(--radius-md)] border border-[var(--border)] p-3">
              <p className="text-[12px] text-[var(--muted-foreground)]">
                Innovation Portfolio
              </p>
              <p className="mt-1 tabular-nums text-[20px] font-semibold">
                {metrics?.projects_by_type.innovation ?? 0}
              </p>
            </div>
            <div className="rounded-[var(--radius-md)] border border-[var(--border)] p-3">
              <p className="text-[12px] text-[var(--muted-foreground)]">
                Completed Outcomes Logged
              </p>
              <p className="mt-1 tabular-nums text-[20px] font-semibold">
                {metrics?.completed_project_outcomes_count ?? 0}
              </p>
            </div>
          </CardContent>
        </Card>

        <Card data-testid="ro-kpi-outputs-summary">
          <CardHeader>
            <CardTitle as="h2">Verified Outputs &amp; Innovation Pipeline</CardTitle>
            <CardDescription>
              Scoped publications, institutional patent filings, and prototype readiness.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-[13px]">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] p-3">
              <div>
                <p className="font-medium text-[var(--foreground)]">Publications</p>
                <p className="text-[12px] text-[var(--muted-foreground)]">
                  {metrics?.publications.submitted_pending_count ?? 0} pending
                  verification
                </p>
              </div>
              <Badge variant="success">
                {metrics?.publications.verified_count ?? 0} Verified
              </Badge>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] p-3">
              <div>
                <p className="font-medium text-[var(--foreground)]">Patents</p>
                <p className="text-[12px] text-[var(--muted-foreground)]">
                  {metrics?.patents.verified_by_status.GRANTED ?? 0} granted ·{" "}
                  {metrics?.patents.submitted_pending_count ?? 0} pending review
                </p>
              </div>
              <Badge variant="success">
                {metrics?.patents.verified_total_count ?? 0} Verified
              </Badge>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] p-3">
              <div>
                <p className="font-medium text-[var(--foreground)]">Prototype Pipeline</p>
                <p className="text-[12px] text-[var(--muted-foreground)]">
                  In build: {metrics?.prototypes.in_build ?? 0} · Tested:{" "}
                  {metrics?.prototypes.tested ?? 0} · Demonstrated:{" "}
                  {metrics?.prototypes.demonstrated ?? 0}
                </p>
              </div>
              <Badge variant="info">{metrics?.prototypes.total ?? 0} Total</Badge>
            </div>
          </CardContent>
        </Card>
      </section>

      {metrics && metrics.total_non_draft_projects === 0 ? (
        <div className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/40 px-4 py-3 text-[13px] text-[var(--muted-foreground)]">
          <FileSpreadsheet className="size-4 shrink-0" aria-hidden="true" />
          <span>
            No non-draft ResearchOps projects match your active filters. Advance a draft
            project to PROPOSED or IN_PROGRESS to record portfolio utilization metrics.
          </span>
        </div>
      ) : null}
    </div>
  );
}
