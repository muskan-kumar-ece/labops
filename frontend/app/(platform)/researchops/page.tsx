"use client";

import { useQuery } from "@tanstack/react-query";
import { Activity, BookOpen, FileCheck2, FlaskConical } from "lucide-react";
import Link from "next/link";
import { ReactNode, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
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
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  getResearchOpsDashboard,
  ResearchOpsDashboardParams,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const projectTypeOptions = [
  { value: "", label: "All project types" },
  { value: "FACULTY_RESEARCH", label: "Faculty research" },
  { value: "STUDENT_PROJECT", label: "Student projects" },
  { value: "INNOVATION", label: "Innovation" },
] as const;

function formatMoney(paise: number, currency: string): string {
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency,
    maximumFractionDigits: 0,
  }).format(paise / 100);
}

function formatCount(value: number): string {
  return new Intl.NumberFormat("en-IN").format(value);
}

function FilterField({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="flex min-w-0 flex-col gap-1.5 text-[12px] font-medium text-[var(--muted-foreground)]">
      <span>{label}</span>
      {children}
    </label>
  );
}

export default function ResearchOpsDashboardPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const [filters, setFilters] = useState<ResearchOpsDashboardParams>({ currency: "INR" });

  const invalidDateRange = Boolean(
    filters.date_from && filters.date_to && filters.date_from > filters.date_to
  );
  const dashboardQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "dashboard", filters)
      : ["idle"],
    queryFn: () => getResearchOpsDashboard(filters),
    enabled: Boolean(
      tenantId &&
      !invalidDateRange &&
      can("analytics.dashboard.view") &&
      can("researchops.projects.view") &&
      (!auth?.requires_mfa || auth?.mfa_verified)
    ),
  });

  const metrics = dashboardQuery.data?.metrics;
  const updateFilter = (key: keyof ResearchOpsDashboardParams, value: string) => {
    setFilters((current) => {
      const next = { ...current, [key]: value || undefined };
      if (key === "campus_id") next.department_id = undefined;
      return next;
    });
  };

  if (!auth?.active_tenant) {
    return (
      <EmptyState
        title="No active institutional workspace"
        description="Switch to an active institution to view ResearchOps."
      />
    );
  }

  if (!can("analytics.dashboard.view") || !can("researchops.projects.view")) {
    return (
      <EmptyState
        title="ResearchOps dashboard access required"
        description="This dashboard requires both analytics dashboard access and ResearchOps project viewing permission."
      />
    );
  }

  const error = dashboardQuery.error;
  const requestId = error instanceof LabOpsClientError ? error.requestId : undefined;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <Badge variant="researchops">ResearchOps</Badge>
            <span className="text-[12px] text-[var(--muted-foreground)]">
              Institutional research workspace
            </span>
          </div>
          <h1 className="mt-2 text-[24px] font-semibold tracking-[-0.02em]">
            Research dashboard
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Scoped research portfolio, academic outputs and funding utilization.
            {dashboardQuery.data ? ` As of ${dashboardQuery.data.as_of_date}.` : ""}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => void dashboardQuery.refetch()}
          >
            Refresh data
          </Button>
          <Link
            href="/researchops/projects"
            className="inline-flex h-9 items-center rounded-[var(--radius-md)] bg-[var(--primary)] px-3 text-[13px] font-medium text-[var(--primary-foreground)]"
          >
            View projects
          </Link>
        </div>
      </div>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle as="h2">Portfolio filters</CardTitle>
          <CardDescription>
            Filters are applied by the server within your institutional scope.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
            <FilterField label="Campus UUID">
              <Input
                value={filters.campus_id ?? ""}
                placeholder="Accessible campus UUID"
                onChange={(event) => updateFilter("campus_id", event.target.value.trim())}
              />
            </FilterField>
            <FilterField label="Department UUID">
              <Input
                value={filters.department_id ?? ""}
                placeholder="Accessible department UUID"
                onChange={(event) =>
                  updateFilter("department_id", event.target.value.trim())
                }
              />
            </FilterField>
            <FilterField label="Project type">
              <Select
                value={filters.project_type ?? ""}
                onChange={(event) => updateFilter("project_type", event.target.value)}
              >
                {projectTypeOptions.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </Select>
            </FilterField>
            <FilterField label="From date">
              <Input
                type="date"
                value={filters.date_from ?? ""}
                onChange={(event) => updateFilter("date_from", event.target.value)}
              />
            </FilterField>
            <FilterField label="To date">
              <Input
                type="date"
                value={filters.date_to ?? ""}
                min={filters.date_from}
                onChange={(event) => updateFilter("date_to", event.target.value)}
              />
            </FilterField>
            <FilterField label="Currency">
              <Input
                value={filters.currency ?? "INR"}
                maxLength={3}
                minLength={3}
                autoCapitalize="characters"
                onChange={(event) =>
                  updateFilter("currency", event.target.value.toUpperCase())
                }
                aria-label="Funding currency code"
              />
            </FilterField>
          </div>
          {invalidDateRange ? (
            <p role="alert" className="mt-3 text-[12px] text-[var(--destructive)]">
              The start date must be on or before the end date.
            </p>
          ) : null}
          <div className="mt-3 flex justify-end">
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setFilters({ currency: "INR" })}
            >
              Clear filters
            </Button>
          </div>
        </CardContent>
      </Card>

      {invalidDateRange ? (
        <p className="text-[12px] text-[var(--muted-foreground)]">
          Correct the date range to load dashboard metrics.
        </p>
      ) : null}
      {dashboardQuery.isError ? (
        <ErrorState
          message={
            error instanceof Error
              ? error.message
              : "The ResearchOps dashboard could not be loaded."
          }
          requestId={requestId}
          onRetry={() => void dashboardQuery.refetch()}
        />
      ) : null}

      {metrics ? (
        <>
          {metrics.overdue_milestones_count > 0 ? (
            <div
              role="status"
              className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-[var(--destructive)] bg-[var(--destructive-subtle)] p-4"
            >
              <div className="flex items-start gap-3">
                <Activity
                  className="mt-0.5 size-4 text-[var(--destructive)]"
                  aria-hidden="true"
                />
                <div>
                  <p className="text-[13px] font-semibold text-[var(--foreground)]">
                    {formatCount(metrics.overdue_milestones_count)} overdue milestones
                    need attention
                  </p>
                  <p className="mt-0.5 text-[12px] text-[var(--muted-foreground)]">
                    {formatCount(metrics.open_pending_milestones_count)} milestones remain
                    in the open queue.
                  </p>
                </div>
              </div>
              <Link
                href="/researchops/projects"
                className="text-[13px] font-semibold text-[var(--destructive)] underline underline-offset-4"
              >
                Review projects
              </Link>
            </div>
          ) : null}

          <section
            aria-label="Research portfolio metrics"
            className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4"
          >
            <StatCard
              label="Total non-draft projects"
              value={formatCount(metrics.total_non_draft_projects)}
              helperText="Approved portfolio excluding draft and terminal rejected/cancelled records"
            />
            <StatCard
              label="Active projects"
              value={formatCount(metrics.active_projects_count)}
              helperText="Approved, in progress or on hold"
            />
            <StatCard
              label="Completed projects"
              value={formatCount(metrics.completed_projects_count)}
              helperText={`Completion rate ${metrics.project_completion_rate_percent}%`}
            />
            <StatCard
              label="Faculty research projects"
              value={formatCount(metrics.projects_by_type.faculty_research)}
              helperText={`${formatCount(metrics.faculty_participation_count)} active faculty participants`}
            />
            <StatCard
              label="Student projects"
              value={formatCount(metrics.projects_by_type.student_project)}
              helperText={`${formatCount(metrics.student_participation_count)} active student participants`}
            />
            <StatCard
              label="Innovation projects"
              value={formatCount(metrics.projects_by_type.innovation)}
              helperText="Non-draft innovation portfolio"
            />
            <StatCard
              label="Milestones overdue"
              value={formatCount(metrics.overdue_milestones_count)}
              helperText={`${formatCount(metrics.open_pending_milestones_count)} pending / in progress`}
            />
            <StatCard
              label="Delayed projects"
              value={formatCount(metrics.delayed_projects_count)}
              helperText="Past expected end date or containing overdue milestones"
            />
            <Card>
              <CardHeader className="pb-2">
                <CardTitle>Research funding</CardTitle>
                <CardDescription>
                  {metrics.funding.currency} · sanctioned allocation and ledger spend
                </CardDescription>
              </CardHeader>
              <CardContent>
                <p className="tabular-nums text-[22px] font-semibold">
                  {formatMoney(
                    metrics.funding.allocated_amount_paise,
                    metrics.funding.currency
                  )}
                </p>
                <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
                  Spent{" "}
                  {formatMoney(metrics.funding.spent_paise, metrics.funding.currency)} ·
                  Remaining{" "}
                  {formatMoney(
                    metrics.funding.remaining_allocated_paise,
                    metrics.funding.currency
                  )}
                </p>
                <div
                  className="mt-3 h-2 overflow-hidden rounded-full bg-[var(--muted)]"
                  role="progressbar"
                  aria-label="Funding utilization"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={Math.min(
                    100,
                    Math.max(0, Number(metrics.funding.utilization_percent) || 0)
                  )}
                >
                  <div
                    className="h-full rounded-full bg-[var(--module-researchops)]"
                    style={{
                      width: `${Math.min(100, Math.max(0, Number(metrics.funding.utilization_percent) || 0))}%`,
                    }}
                  />
                </div>
                <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
                  {metrics.funding.utilization_percent}% utilized
                </p>
              </CardContent>
            </Card>
            <StatCard
              label="Verified publications"
              value={formatCount(metrics.publications.verified_count)}
              helperText={`${formatCount(metrics.publications.submitted_pending_count)} awaiting verification`}
            />
            <StatCard
              label="Verified patents"
              value={formatCount(metrics.patents.verified_total_count)}
              helperText={`${formatCount(metrics.patents.verified_by_status.GRANTED)} granted · ${formatCount(metrics.patents.submitted_pending_count)} pending verification`}
            />
            <StatCard
              label="Prototypes"
              value={formatCount(metrics.prototypes.total)}
              helperText={`${formatCount(metrics.prototypes.in_build)} in build · ${formatCount(metrics.prototypes.tested)} tested · ${formatCount(metrics.prototypes.demonstrated)} demonstrated`}
            />
            <StatCard
              label="Completed project outcomes"
              value={formatCount(metrics.completed_project_outcomes_count)}
              helperText="ResearchOps-owned completed projects with recorded outcomes"
            />
          </section>

          <section
            className="grid grid-cols-1 gap-3 md:grid-cols-3"
            aria-label="ResearchOps shortcuts"
          >
            <Card>
              <CardHeader>
                <div className="flex items-center gap-2 text-[var(--module-researchops)]">
                  <FlaskConical className="size-4" aria-hidden="true" />
                  <CardTitle>Project portfolio</CardTitle>
                </div>
                <CardDescription>
                  Explore faculty research, student projects and innovation.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <Link
                  className="text-[13px] font-semibold text-[var(--primary)] underline underline-offset-4"
                  href="/researchops/projects"
                >
                  Open project explorer
                </Link>
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <div className="flex items-center gap-2 text-[var(--module-researchops)]">
                  <BookOpen className="size-4" aria-hidden="true" />
                  <CardTitle>Publication queue</CardTitle>
                </div>
                <CardDescription>
                  Review submitted institutional research outputs.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <Link
                  className="text-[13px] font-semibold text-[var(--primary)] underline underline-offset-4"
                  href="/researchops/publications?verification_status=SUBMITTED"
                >
                  View pending publications
                </Link>
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <div className="flex items-center gap-2 text-[var(--module-researchops)]">
                  <FileCheck2 className="size-4" aria-hidden="true" />
                  <CardTitle>Patent queue</CardTitle>
                </div>
                <CardDescription>
                  Track institutional patent filings and verification.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <Link
                  className="text-[13px] font-semibold text-[var(--primary)] underline underline-offset-4"
                  href="/researchops/patents?verification_status=SUBMITTED"
                >
                  View pending patents
                </Link>
              </CardContent>
            </Card>
          </section>
        </>
      ) : dashboardQuery.isLoading ? (
        <section
          aria-label="Loading ResearchOps metrics"
          aria-busy="true"
          className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4"
        >
          {Array.from({ length: 13 }, (_, index) => (
            <div
              key={index}
              className="h-32 animate-pulse rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--muted)]"
            />
          ))}
        </section>
      ) : null}
    </div>
  );
}
