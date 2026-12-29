"use client";

import { ArrowUpRight, FileCheck2, Handshake } from "lucide-react";
import Link from "next/link";

import { formatResearchOpsDate } from "@/components/researchops/ResearchOpsBadges";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { LabOpsClientError } from "@/lib/api/errors";
import type { ResearchProjectIntegrationSummary } from "@/lib/api/integrations";
import { useAuth } from "@/lib/auth/context";

interface ProjectSponsorshipBannerProps {
  summary: ResearchProjectIntegrationSummary | undefined;
  isLoading: boolean;
  error: unknown;
  onRetry: () => void;
}

function formatEngagementDates(
  startDate: string | null,
  endDate: string | null
): string | null {
  if (!startDate && !endDate) {
    return null;
  }
  const startLabel = startDate ? formatResearchOpsDate(startDate) : "Open start";
  const endLabel = endDate ? formatResearchOpsDate(endDate) : "Ongoing";
  return `${startLabel} -> ${endLabel}`;
}

export function ProjectSponsorshipBanner({
  summary,
  isLoading,
  error,
  onRetry,
}: ProjectSponsorshipBannerProps) {
  const { auth, can } = useAuth();
  const canOpenSponsoredProject =
    can("industryops.sponsored_projects.manage") &&
    auth?.membership?.scope_level !== "OWNED_ONLY";

  if (isLoading) {
    return (
      <div
        role="status"
        aria-live="polite"
        data-testid="researchops-sponsorship-loading"
        className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/40 px-4 py-2.5 text-[12px] text-[var(--muted-foreground)]"
      >
        Checking cross-module industry sponsorship linkage...
      </div>
    );
  }

  if (error) {
    // Fail closed silently on 403/404 so scoped boundaries reveal zero sponsorship details.
    if (
      error instanceof LabOpsClientError &&
      (error.status === 403 || error.status === 404)
    ) {
      return null;
    }
    return (
      <div
        role="status"
        data-testid="researchops-sponsorship-unavailable"
        className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/40 px-4 py-2.5 text-[12px] text-[var(--muted-foreground)]"
      >
        <span>
          Industry sponsorship indicator is temporarily unavailable. Research workspace
          actions remain unaffected.
        </span>
        <Button type="button" variant="outline" size="sm" onClick={onRetry}>
          Retry
        </Button>
      </div>
    );
  }

  const sponsorship = summary?.sponsorship;
  if (!summary || !sponsorship?.is_sponsored) {
    return null;
  }

  const engagementDates = formatEngagementDates(
    sponsorship.start_date,
    sponsorship.end_date
  );
  const crossModuleCounts: string[] = [];
  if (summary.bookings_permitted && summary.bookings) {
    crossModuleCounts.push(`Lab bookings: ${summary.bookings.total_bookings}`);
  }
  if (summary.inventory_permitted && summary.inventory) {
    crossModuleCounts.push(
      `Consumables issued: ${summary.inventory.total_issued_quantity}`
    );
  }
  if (summary.outcomes_permitted && summary.outcomes) {
    crossModuleCounts.push(`Recorded outcomes: ${summary.outcomes.total_outcomes}`);
  }

  return (
    <Card
      aria-label="Industry Sponsorship Summary"
      data-testid="researchops-sponsorship-banner"
      className="border-[var(--border)] bg-[var(--card)]"
    >
      <CardContent className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="industryops">
              <Handshake className="size-3.5" aria-hidden="true" />
              <span>Sponsored By: {sponsorship.company_name ?? "Industry Partner"}</span>
            </Badge>
            {sponsorship.status ? (
              <Badge variant="outline">{sponsorship.status}</Badge>
            ) : null}
            {sponsorship.mou_reference_number ? (
              <Badge variant="neutral">
                <FileCheck2 className="size-3.5" aria-hidden="true" />
                <span>MoU {sponsorship.mou_reference_number}</span>
              </Badge>
            ) : null}
          </div>

          <p className="text-[13px] font-medium text-[var(--foreground)]">
            {sponsorship.title ?? "Industry Sponsored Research Engagement"}
          </p>

          <p className="text-[12px] text-[var(--muted-foreground)]">
            {[
              engagementDates ? `Term: ${engagementDates}` : null,
              ...crossModuleCounts,
              "Non-financial sponsorship visibility (M6-PO-10-A6 / A4)",
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
        </div>

        {canOpenSponsoredProject && sponsorship.sponsored_project_id ? (
          <div className="shrink-0">
            <Link
              href={`/industryops/sponsored-projects/${sponsorship.sponsored_project_id}`}
              className="inline-flex min-h-9 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--background)] px-3 text-[12px] font-medium text-[var(--foreground)] transition-colors hover:bg-[var(--muted)]"
            >
              <span>Open Sponsored Project</span>
              <ArrowUpRight className="size-3.5" aria-hidden="true" />
            </Link>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
