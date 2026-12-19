"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  Award,
  BookOpen,
  Building2,
  Edit3,
  FileBadge2,
  FlaskConical,
  ScrollText,
  ShieldAlert,
} from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import {
  canAccessSponsoredProjects,
  canManageCollaborationOutcomes,
  canQueryMouSelector,
  canReadCollaborationOutcomes,
  OUTCOME_TYPE_LABELS,
} from "@/components/industryops/M66Helpers";
import {
  formatIsoDateShort,
  formatOrgScopeLabel,
  MouStatusBadge,
} from "@/components/industryops/MouBadges";
import { OutcomeTypeBadge } from "@/components/industryops/OutcomeBadges";
import { OutcomeFormDialog } from "@/components/industryops/OutcomeDialogs";
import { SponsoredProjectStatusBadge } from "@/components/industryops/SponsoredProjectBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  formatPublicationType,
  PatentStatusBadge,
  ProjectStatusBadge,
  ProjectTypeBadge,
  VerificationStatusBadge,
} from "@/components/researchops/ResearchOpsBadges";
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
import { Skeleton } from "@/components/ui/skeleton";
import { getCollaborationOutcome, toIndustryOpsFormError } from "@/lib/api/industryops";
import { useAuth } from "@/lib/auth/context";

export default function CollaborationOutcomeDetailPage() {
  const params = useParams<{ id: string }>();
  const outcomeId = params?.id ?? "";
  const { auth, can, canAny } = useAuth();
  const queryClient = useQueryClient();
  const tenantId = auth?.active_tenant?.id ?? "";
  const scopeLevel = auth?.membership?.scope_level ?? null;
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);

  const allowed = canReadCollaborationOutcomes(can, canAny, scopeLevel);
  const canWrite = canManageCollaborationOutcomes(can, scopeLevel, writeRestricted);
  const isReadOnlyReviewer = allowed && !can("industryops.outcomes.manage");

  const canViewCompany = can("industryops.companies.view");
  const canOpenSponsoredProject = canAccessSponsoredProjects(can, scopeLevel);
  const canOpenMou = canQueryMouSelector(canAny);
  const canOpenResearchProject = can("researchops.projects.view");

  const [editOpen, setEditOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const detailQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-outcome-detail", outcomeId)
      : ["idle", "industryops-outcome-detail", outcomeId],
    queryFn: () => getCollaborationOutcome(outcomeId),
    enabled: allowed && Boolean(tenantId) && Boolean(outcomeId),
  });

  function refreshAll() {
    if (!tenantId) {
      return;
    }
    queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-outcome-detail", outcomeId),
    });
    queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-outcomes-list"),
    });
  }

  if (!allowed) {
    return (
      <div className="mx-auto max-w-2xl py-8">
        <Card>
          <CardContent className="space-y-3 py-8 text-center">
            <ShieldAlert
              className="mx-auto size-8 text-[var(--destructive)]"
              aria-hidden="true"
            />
            <h1 className="text-[20px] font-semibold text-[var(--foreground)]">
              Access Restricted — Collaboration Outcome
            </h1>
            <p className="text-[14px] text-[var(--muted-foreground)]">
              Your active role or organizational scope does not grant access to
              Collaboration Outcomes.
            </p>
          </CardContent>
        </Card>
      </div>
    );
  }

  if (detailQuery.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-6 w-48" />
        <Skeleton className="h-32 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (detailQuery.error || !detailQuery.data) {
    const err = toIndustryOpsFormError(
      detailQuery.error,
      "Unable to load collaboration outcome."
    );
    return (
      <div className="space-y-4">
        <Link
          href="/industryops/outcomes"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          <span>Back to Collaboration Outcomes</span>
        </Link>
        <ErrorState
          title="Collaboration outcome unavailable"
          message={err.message}
          requestId={err.requestId}
          onRetry={() => void detailQuery.refetch()}
        />
      </div>
    );
  }

  const outcome = detailQuery.data;

  return (
    <div className="space-y-6">
      <div className="space-y-3">
        <Link
          href="/industryops/outcomes"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          <span>Back to Collaboration Outcomes</span>
        </Link>

        {isReadOnlyReviewer ? (
          <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-4 py-2.5 text-[12px] text-[var(--foreground)]">
            <strong>Non-Financial Read-Only Projection (M6-PO-10-A3 / A4):</strong>{" "}
            Sponsorship monetary amounts and SOW files are intentionally omitted.
          </div>
        ) : null}

        {outcome.outcome_type === "PLACEMENT_CONVERSION" ? (
          <div className="rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-4 py-2.5 text-[12px] text-[var(--foreground)]">
            <strong>Aggregate Placement Policy (GOV-024):</strong> Placement Conversion
            records capture institutional summary outcomes only without storing student
            names, contact info, or eligibility records.
          </div>
        ) : null}

        {notice ? (
          <div
            role="status"
            className="flex items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-4 py-2.5 text-[13px] text-[var(--foreground)]"
          >
            <span>{notice}</span>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => setNotice(null)}
            >
              Dismiss
            </Button>
          </div>
        ) : null}

        <header className="flex flex-wrap items-start justify-between gap-4 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-5">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="industryops">Collaboration Outcome</Badge>
              <OutcomeTypeBadge outcomeType={outcome.outcome_type} />
            </div>
            <h1 className="text-[24px] font-semibold leading-8 tracking-[-0.02em] text-[var(--foreground)]">
              {outcome.title}
            </h1>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] text-[var(--muted-foreground)]">
              {canViewCompany ? (
                <Link
                  href={`/industryops/companies/${outcome.company_id}`}
                  className="inline-flex items-center gap-1.5 font-medium text-[var(--primary)] hover:underline"
                >
                  <Building2 className="size-3.5" aria-hidden="true" />
                  <span>{outcome.company_name || outcome.company_id}</span>
                </Link>
              ) : (
                <span className="inline-flex items-center gap-1.5 font-medium text-[var(--foreground)]">
                  <Building2 className="size-3.5" aria-hidden="true" />
                  <span>{outcome.company_name || outcome.company_id}</span>
                </span>
              )}
              <span>
                Org Scope:{" "}
                {outcome.campus_name || outcome.department_name
                  ? formatOrgScopeLabel(outcome.campus_name, outcome.department_name)
                  : "Institution-wide (Tenant)"}
              </span>
              <span>
                Achieved:{" "}
                <strong className="font-mono font-medium tabular-nums text-[var(--foreground)]">
                  {formatIsoDateShort(outcome.achieved_date)}
                </strong>
              </span>
            </div>
          </div>

          {canWrite ? (
            <Button type="button" variant="outline" onClick={() => setEditOpen(true)}>
              <Edit3 className="size-4" aria-hidden="true" />
              <span>Edit Outcome</span>
            </Button>
          ) : null}
        </header>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle as="h2" className="flex items-center gap-2">
              <Award className="size-4 text-[var(--primary)]" aria-hidden="true" />
              <span>Outcome Details (Log-Only Record)</span>
            </CardTitle>
            <CardDescription>
              Verified metadata, partner context, and institutional impact summary. No
              file attachments or financial records are attached to Collaboration
              Outcomes.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-[13px]">
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Outcome Category</span>
              <span className="font-medium text-[var(--foreground)]">
                {OUTCOME_TYPE_LABELS[outcome.outcome_type] ?? outcome.outcome_type}
              </span>
            </div>
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Achieved Date</span>
              <span className="font-mono tabular-nums text-[var(--foreground)]">
                {formatIsoDateShort(outcome.achieved_date)}
              </span>
            </div>
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Partner Company</span>
              <span className="font-medium text-[var(--foreground)]">
                {outcome.company_name || outcome.company_id}
                {outcome.company_status === "INACTIVE" ? " (INACTIVE)" : ""}
              </span>
            </div>
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Organizational Scope</span>
              <span className="text-right font-medium text-[var(--foreground)]">
                {outcome.campus_name || outcome.department_name
                  ? formatOrgScopeLabel(outcome.campus_name, outcome.department_name)
                  : "Institution-wide (Tenant)"}
              </span>
            </div>
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Recorded By</span>
              <span className="font-medium text-[var(--foreground)]">
                {outcome.recorded_by_name || outcome.recorded_by_membership_id}
              </span>
            </div>
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2 text-[12px] text-[var(--muted-foreground)]">
              <span>Last Updated</span>
              <span className="font-mono tabular-nums">
                {formatIsoDateShort(outcome.updated_at)}
              </span>
            </div>
            <div className="pt-1">
              <p className="mb-1 text-[12px] font-medium text-[var(--muted-foreground)]">
                Impact Summary
              </p>
              <p className="whitespace-pre-wrap text-[var(--foreground)]">
                {outcome.description || "No additional summary provided."}
              </p>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle as="h2" className="flex items-center gap-2">
              <ScrollText className="size-4 text-[var(--primary)]" aria-hidden="true" />
              <span>Linked Institutional & Research Artifacts (Non-Financial)</span>
            </CardTitle>
            <CardDescription>
              Read-only summaries across single-scope IndustryOps and verified ResearchOps
              entities. Financial values and private SOW files are never shown here.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4 text-[13px]">
            <div className="rounded-[var(--radius-md)] border border-[var(--border)] p-3.5">
              <p className="text-[11px] font-semibold uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                Linked Sponsored Project (Title & Status Only)
              </p>
              {outcome.sponsored_project ? (
                <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2">
                  {canOpenSponsoredProject ? (
                    <Link
                      href={`/industryops/sponsored-projects/${outcome.sponsored_project.id}`}
                      className="font-medium text-[var(--primary)] hover:underline"
                    >
                      {outcome.sponsored_project.title}
                    </Link>
                  ) : (
                    <span className="font-medium text-[var(--foreground)]">
                      {outcome.sponsored_project.title}
                    </span>
                  )}
                  <SponsoredProjectStatusBadge
                    status={outcome.sponsored_project.status}
                  />
                </div>
              ) : (
                <p className="mt-1 text-[var(--muted-foreground)]">
                  No sponsored project linked.
                </p>
              )}
            </div>

            <div className="rounded-[var(--radius-md)] border border-[var(--border)] p-3.5">
              <p className="text-[11px] font-semibold uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                Supporting MoU Agreement
              </p>
              {outcome.mou_id ? (
                <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2">
                  <div>
                    {canOpenMou ? (
                      <Link
                        href={`/industryops/mous/${outcome.mou_id}`}
                        className="font-medium text-[var(--primary)] hover:underline"
                      >
                        {outcome.mou_reference_number || outcome.mou_id}
                      </Link>
                    ) : (
                      <span className="font-medium text-[var(--foreground)]">
                        {outcome.mou_reference_number || outcome.mou_id}
                      </span>
                    )}
                    {outcome.mou_title ? (
                      <p className="text-[12px] text-[var(--muted-foreground)]">
                        {outcome.mou_title}
                      </p>
                    ) : null}
                  </div>
                  {outcome.mou_status ? (
                    <MouStatusBadge status={outcome.mou_status} />
                  ) : null}
                </div>
              ) : (
                <p className="mt-1 text-[var(--muted-foreground)]">No MoU linked.</p>
              )}
            </div>

            <div className="rounded-[var(--radius-md)] border border-[var(--border)] p-3.5">
              <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                <FlaskConical className="size-3.5" aria-hidden="true" />
                <span>Linked Research Project</span>
              </p>
              {outcome.research_project ? (
                <div className="mt-1.5 space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    {canOpenResearchProject ? (
                      <Link
                        href={`/researchops/projects/${outcome.research_project.id}`}
                        className="font-medium text-[var(--primary)] hover:underline"
                      >
                        {outcome.research_project.project_code} —{" "}
                        {outcome.research_project.title}
                      </Link>
                    ) : (
                      <span className="font-medium text-[var(--foreground)]">
                        {outcome.research_project.project_code} —{" "}
                        {outcome.research_project.title}
                      </span>
                    )}
                    <div className="flex flex-wrap gap-1.5">
                      <ProjectTypeBadge type={outcome.research_project.project_type} />
                      <ProjectStatusBadge status={outcome.research_project.status} />
                    </div>
                  </div>
                </div>
              ) : (
                <p className="mt-1 text-[var(--muted-foreground)]">
                  No research project linked.
                </p>
              )}
            </div>

            <div className="rounded-[var(--radius-md)] border border-[var(--border)] p-3.5">
              <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                <BookOpen className="size-3.5" aria-hidden="true" />
                <span>Verified Joint Publication</span>
              </p>
              {outcome.publication ? (
                <div className="mt-1.5 space-y-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-medium text-[var(--foreground)]">
                      {outcome.publication.title}
                    </span>
                    <VerificationStatusBadge
                      status={outcome.publication.verification_status}
                    />
                  </div>
                  <p className="text-[12px] text-[var(--muted-foreground)]">
                    {formatPublicationType(outcome.publication.publication_type)} ·{" "}
                    {outcome.publication.venue_name} (
                    {outcome.publication.publication_year})
                    {outcome.publication.doi ? ` · DOI: ${outcome.publication.doi}` : ""}
                  </p>
                </div>
              ) : (
                <p className="mt-1 text-[var(--muted-foreground)]">
                  No publication linked.
                </p>
              )}
            </div>

            <div className="rounded-[var(--radius-md)] border border-[var(--border)] p-3.5">
              <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                <FileBadge2 className="size-3.5" aria-hidden="true" />
                <span>Verified Joint Patent</span>
              </p>
              {outcome.patent ? (
                <div className="mt-1.5 space-y-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-medium text-[var(--foreground)]">
                      {outcome.patent.title}
                    </span>
                    <div className="flex flex-wrap gap-1.5">
                      <PatentStatusBadge status={outcome.patent.status} />
                      <VerificationStatusBadge
                        status={outcome.patent.verification_status}
                      />
                    </div>
                  </div>
                  <p className="text-[12px] text-[var(--muted-foreground)]">
                    Jurisdiction: {outcome.patent.jurisdiction} · Application:{" "}
                    <span className="font-mono">{outcome.patent.application_number}</span>
                    {outcome.patent.patent_number ? (
                      <>
                        {" "}
                        · Patent:{" "}
                        <span className="font-mono">{outcome.patent.patent_number}</span>
                      </>
                    ) : null}
                  </p>
                </div>
              ) : (
                <p className="mt-1 text-[var(--muted-foreground)]">No patent linked.</p>
              )}
            </div>
          </CardContent>
        </Card>
      </div>

      {canWrite ? (
        <OutcomeFormDialog
          open={editOpen}
          auth={auth}
          can={can}
          canAny={canAny}
          outcome={outcome}
          onClose={() => setEditOpen(false)}
          onSaved={(_saved, message) => {
            setEditOpen(false);
            setNotice(message);
            refreshAll();
          }}
        />
      ) : null}
    </div>
  );
}
