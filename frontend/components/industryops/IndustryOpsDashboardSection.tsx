"use client";

import { Lock } from "lucide-react";

import { OUTCOME_TYPE_LABELS } from "@/components/industryops/M66Helpers";
import { StatCard } from "@/components/shared/StatCard";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import type {
  CollaborationOutcomeType,
  IndustryOpsDashboardResponse,
} from "@/lib/api/industryops";
import { formatPaiseToCurrency } from "@/lib/api/researchops";

const OUTCOME_TYPE_ORDER: readonly CollaborationOutcomeType[] = [
  "PROTOTYPE_DELIVERED",
  "JOINT_PATENT",
  "JOINT_PUBLICATION",
  "CONSULTANCY",
  "LAB_SETUP",
  "PLACEMENT_CONVERSION",
  "OTHER",
];

interface IndustryOpsDashboardSectionProps {
  data?: IndustryOpsDashboardResponse;
  isLoading: boolean;
  canViewSponsorshipAmounts: boolean;
}

export function IndustryOpsDashboardSection({
  data,
  isLoading,
  canViewSponsorshipAmounts,
}: IndustryOpsDashboardSectionProps) {
  const m = data?.metrics;
  const sp = m?.sponsored_projects;
  const showSponsorshipAmount =
    canViewSponsorshipAmounts &&
    Boolean(sp?.sponsorship_amounts_visible) &&
    sp?.total_amount_paise !== null &&
    sp?.total_amount_paise !== undefined;

  return (
    <div className="space-y-6">
      {/* Row 1 (Cards 1-4): Partner Companies & MoU Snapshot */}
      <section aria-label="Partner companies and MoU snapshot">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div data-testid="ind-kpi-total-companies">
            <StatCard
              label="Total Companies"
              value={m?.companies.total ?? 0}
              helperText={
                m
                  ? `${m.companies.prospect} prospect · ${m.companies.inactive} inactive`
                  : "PROSPECT, ACTIVE & INACTIVE partners"
              }
              isLoading={isLoading}
            />
          </div>
          <div data-testid="ind-kpi-active-partners">
            <StatCard
              label="Active Industry Partners"
              value={m?.companies.active_partners ?? 0}
              helperText="Current ACTIVE corporate partners"
              isLoading={isLoading}
            />
          </div>
          <div data-testid="ind-kpi-active-mous">
            <StatCard
              label="Active MoUs"
              value={m?.mous.active_count ?? 0}
              helperText={
                m
                  ? `${m.mous.expiring_soon_status_count} in EXPIRING_SOON state`
                  : "ACTIVE & EXPIRING_SOON agreements"
              }
              isLoading={isLoading}
            />
          </div>
          <div data-testid="ind-kpi-expiring-mous">
            <StatCard
              label="Upcoming MoU Expirations (Next 60d)"
              value={m?.mous.expiring_next_60d_count ?? 0}
              helperText={
                data
                  ? `Evaluating next 60 days (${data.tenant_timezone})`
                  : "Next 60 days in institution timezone"
              }
              isLoading={isLoading}
            />
          </div>
        </div>
      </section>

      {/* Row 2 (Cards 5-8): Internships Pipeline & Industry Visits */}
      <section aria-label="Internships pipeline and industry visits">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div data-testid="ind-kpi-open-opportunities">
            <StatCard
              label="Open Internship Opportunities"
              value={m?.internship_opportunities.open_count ?? 0}
              helperText={
                m
                  ? `${m.internship_opportunities.total_openings} open slots available`
                  : "OPEN opportunities and slots"
              }
              isLoading={isLoading}
            />
          </div>

          <Card data-testid="ind-kpi-internship-applications">
            <CardHeader className="pb-2">
              <CardTitle className="text-[13px] font-medium text-[var(--muted-foreground)]">
                Internship Applications
              </CardTitle>
            </CardHeader>
            <CardContent>
              {isLoading ? (
                <div aria-busy="true" className="space-y-2">
                  <Skeleton className="h-7 w-24" />
                  <Skeleton className="h-4 w-36" />
                </div>
              ) : (
                <div className="space-y-1.5">
                  <div className="flex items-baseline justify-between gap-2">
                    <p className="tabular-nums text-[24px] font-semibold leading-8 tracking-[-0.02em] text-[var(--foreground)]">
                      {m?.internship_applications.total ?? 0}
                    </p>
                    <Badge variant="info">
                      {m?.internship_applications.selection_rate_percent ?? "0.00"}%
                      selected
                    </Badge>
                  </div>
                  <p className="text-[12px] text-[var(--muted-foreground)]">
                    Applied {m?.internship_applications.applied ?? 0} · Shortlisted{" "}
                    {m?.internship_applications.shortlisted ?? 0} · Selected{" "}
                    {m?.internship_applications.selected ?? 0} · Rejected{" "}
                    {m?.internship_applications.rejected ?? 0} · Withdrawn{" "}
                    {m?.internship_applications.withdrawn ?? 0}
                  </p>
                </div>
              )}
            </CardContent>
          </Card>

          <Card data-testid="ind-kpi-active-internships">
            <CardHeader className="pb-2">
              <CardTitle className="text-[13px] font-medium text-[var(--muted-foreground)]">
                Active Internships
              </CardTitle>
            </CardHeader>
            <CardContent>
              {isLoading ? (
                <div aria-busy="true" className="space-y-2">
                  <Skeleton className="h-7 w-24" />
                  <Skeleton className="h-4 w-36" />
                </div>
              ) : (
                <div className="space-y-1.5">
                  <div className="flex items-baseline justify-between gap-2">
                    <p className="tabular-nums text-[24px] font-semibold leading-8 tracking-[-0.02em] text-[var(--foreground)]">
                      {m?.student_internships.active_count ?? 0}
                    </p>
                    <Badge variant="success">
                      {m?.student_internships.ppo_count ?? 0} PPOs
                    </Badge>
                  </div>
                  <p className="text-[12px] text-[var(--muted-foreground)]">
                    Offered {m?.student_internships.offered_count ?? 0} · Completed{" "}
                    {m?.student_internships.completed_count ?? 0} · Dropped{" "}
                    {m?.student_internships.dropped_count ?? 0}
                  </p>
                </div>
              )}
            </CardContent>
          </Card>

          <Card data-testid="ind-kpi-industry-visits">
            <CardHeader className="pb-2">
              <CardTitle className="text-[13px] font-medium text-[var(--muted-foreground)]">
                Industry Visits
              </CardTitle>
            </CardHeader>
            <CardContent>
              {isLoading ? (
                <div aria-busy="true" className="space-y-2">
                  <Skeleton className="h-7 w-24" />
                  <Skeleton className="h-4 w-36" />
                </div>
              ) : (
                <div className="space-y-1.5">
                  <div className="flex items-baseline justify-between gap-2">
                    <p className="tabular-nums text-[24px] font-semibold leading-8 tracking-[-0.02em] text-[var(--foreground)]">
                      {m?.visits.total_count ?? 0}
                    </p>
                    <Badge variant="outline">
                      {m?.visits.total_participants ?? 0} participants
                    </Badge>
                  </div>
                  <p className="text-[12px] text-[var(--muted-foreground)]">
                    Planned {m?.visits.planned_count ?? 0} · Completed{" "}
                    {m?.visits.completed_count ?? 0}
                    {(m?.visits.cancelled_count ?? 0) > 0
                      ? ` · Cancelled ${m?.visits.cancelled_count}`
                      : ""}
                  </p>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </section>

      {/* Row 3 (Cards 9-11): Sponsored Projects, Expert Sessions & Collaboration Outcomes */}
      <section
        aria-label="Sponsored research, expert sessions and collaboration outcomes"
        className="grid grid-cols-1 gap-4 lg:grid-cols-3"
      >
        <Card data-testid="ind-kpi-sponsored-projects">
          <CardHeader>
            <CardTitle as="h2">Sponsored Projects</CardTitle>
            <CardDescription>
              Proposed, active, and completed corporate R&amp;D commitments.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {isLoading ? (
              <div aria-busy="true" className="space-y-2">
                <Skeleton className="h-8 w-24" />
                <Skeleton className="h-5 w-48" />
                <Skeleton className="h-5 w-40" />
              </div>
            ) : (
              <div className="space-y-3">
                <div className="flex items-baseline justify-between gap-2">
                  <p className="tabular-nums text-[28px] font-semibold leading-9 tracking-[-0.02em] text-[var(--foreground)]">
                    {sp?.total_count ?? 0}
                  </p>
                  <Badge variant="industryops">
                    Proposed {sp?.proposed_count ?? 0} · Active {sp?.active_count ?? 0} ·
                    Completed {sp?.completed_count ?? 0}
                  </Badge>
                </div>
                <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/40 px-3 py-2 text-[13px]">
                  {showSponsorshipAmount ? (
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[var(--muted-foreground)]">
                        Total Committed Funding
                      </span>
                      <span
                        data-testid="ind-sponsorship-amount-total"
                        className="font-mono font-semibold tabular-nums text-[var(--foreground)]"
                      >
                        {formatPaiseToCurrency(sp?.total_amount_paise ?? 0, "INR")}
                      </span>
                    </div>
                  ) : (
                    <div
                      data-testid="ind-sponsorship-amount-restricted"
                      className="flex items-center gap-2 text-[12px] text-[var(--muted-foreground)]"
                    >
                      <Lock className="size-3.5 shrink-0" aria-hidden="true" />
                      <span>
                        Funding amounts hidden (requires
                        industryops.sponsored_projects.manage)
                      </span>
                    </div>
                  )}
                </div>
              </div>
            )}
          </CardContent>
        </Card>

        <Card data-testid="ind-kpi-expert-sessions">
          <CardHeader>
            <CardTitle as="h2">Expert Sessions</CardTitle>
            <CardDescription>
              Scheduled and completed corporate talks evaluated in institution timezone.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {isLoading ? (
              <div aria-busy="true" className="space-y-2">
                <Skeleton className="h-8 w-24" />
                <Skeleton className="h-5 w-48" />
              </div>
            ) : (
              <div className="space-y-3">
                <div className="flex items-baseline justify-between gap-2">
                  <p className="tabular-nums text-[28px] font-semibold leading-9 tracking-[-0.02em] text-[var(--foreground)]">
                    {m?.expert_sessions.total_count ?? 0}
                  </p>
                  <Badge variant="info">
                    {m?.expert_sessions.total_attendees ?? 0} attendees
                  </Badge>
                </div>
                <p className="text-[13px] text-[var(--muted-foreground)]">
                  Scheduled {m?.expert_sessions.scheduled_count ?? 0} · Completed{" "}
                  {m?.expert_sessions.completed_count ?? 0}
                  {(m?.expert_sessions.cancelled_count ?? 0) > 0
                    ? ` · Cancelled ${m?.expert_sessions.cancelled_count}`
                    : ""}
                </p>
              </div>
            )}
          </CardContent>
        </Card>

        <Card data-testid="ind-kpi-collaboration-outcomes">
          <CardHeader>
            <div className="flex items-center justify-between gap-2">
              <CardTitle as="h2">Collaboration Outcomes</CardTitle>
              <Badge variant="neutral">
                {m?.collaboration_outcomes.total_count ?? 0} Total
              </Badge>
            </div>
            <CardDescription>
              Non-financial collaboration outputs grouped by outcome category.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {isLoading ? (
              <div aria-busy="true" className="space-y-2">
                <Skeleton className="h-5 w-full" />
                <Skeleton className="h-5 w-full" />
                <Skeleton className="h-5 w-3/4" />
              </div>
            ) : (
              <dl className="grid grid-cols-1 gap-2 text-[12px] sm:grid-cols-2">
                {OUTCOME_TYPE_ORDER.map((outcomeType) => (
                  <div
                    key={outcomeType}
                    className="flex items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-[var(--border)] px-2.5 py-1.5"
                  >
                    <dt className="truncate text-[var(--muted-foreground)]">
                      {OUTCOME_TYPE_LABELS[outcomeType]}
                    </dt>
                    <dd className="font-mono font-semibold tabular-nums text-[var(--foreground)]">
                      {m?.collaboration_outcomes.by_type[outcomeType] ?? 0}
                    </dd>
                  </div>
                ))}
              </dl>
            )}
          </CardContent>
        </Card>
      </section>
    </div>
  );
}
