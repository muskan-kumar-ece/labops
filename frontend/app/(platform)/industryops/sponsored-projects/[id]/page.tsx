"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  Building2,
  Download,
  Edit3,
  FileCheck2,
  FlaskConical,
  Lock,
  ShieldAlert,
  Upload,
} from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import {
  canAccessSponsoredProjects,
  canQueryMouSelector,
} from "@/components/industryops/M66Helpers";
import {
  formatIsoDateShort,
  formatOrgScopeLabel,
  MouStatusBadge,
} from "@/components/industryops/MouBadges";
import {
  SponsoredProjectSowStatusBadge,
  SponsoredProjectStatusBadge,
} from "@/components/industryops/SponsoredProjectBadges";
import {
  SponsoredProjectEditDialog,
  SponsoredProjectSowDialog,
} from "@/components/industryops/SponsoredProjectDialogs";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  ProjectStatusBadge,
  ProjectTypeBadge,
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
import {
  getSponsoredProject,
  getSponsoredProjectSowDownloadUrl,
  type IndustryOpsFormError,
  toIndustryOpsFormError,
} from "@/lib/api/industryops";
import { formatPaiseToCurrency } from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) {
    return "0 B";
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export default function SponsoredProjectDetailPage() {
  const params = useParams<{ id: string }>();
  const projectId = params?.id ?? "";
  const { auth, can, canAny } = useAuth();
  const queryClient = useQueryClient();
  const tenantId = auth?.active_tenant?.id ?? "";
  const scopeLevel = auth?.membership?.scope_level ?? null;
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);

  const allowed = canAccessSponsoredProjects(can, scopeLevel);
  const canPickMous = allowed && canQueryMouSelector(canAny);
  const canViewCompany = can("industryops.companies.view");
  const canViewResearchProject = can("researchops.projects.view");

  const [editOpen, setEditOpen] = useState(false);
  const [sowOpen, setSowOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<IndustryOpsFormError | null>(null);

  const detailQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-sponsored-project-detail", projectId)
      : ["idle", "industryops-sponsored-project-detail", projectId],
    queryFn: () => getSponsoredProject(projectId),
    enabled: allowed && Boolean(tenantId) && Boolean(projectId),
  });

  const downloadMutation = useMutation({
    mutationFn: () => getSponsoredProjectSowDownloadUrl(projectId),
    onMutate: () => setDownloadError(null),
    onSuccess: (res) => {
      if (typeof window !== "undefined") {
        window.open(res.download_url, "_blank", "noopener,noreferrer");
      }
    },
    onError: (err) => {
      setDownloadError(
        toIndustryOpsFormError(err, "Unable to authorize SOW PDF download.")
      );
    },
  });

  function refreshAll() {
    if (!tenantId) {
      return;
    }
    queryClient.invalidateQueries({
      queryKey: tenantQueryKey(
        tenantId,
        "industryops-sponsored-project-detail",
        projectId
      ),
    });
    queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-sponsored-projects-list"),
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
              Access Restricted — Sponsored Project Workspace
            </h1>
            <p className="text-[14px] text-[var(--muted-foreground)]">
              Your active role or organizational scope does not grant{" "}
              <code>industryops.sponsored_projects.manage</code> (non-
              <code>OWNED_ONLY</code>).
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
      "Unable to load sponsored project workspace."
    );
    return (
      <div className="space-y-4">
        <Link
          href="/industryops/sponsored-projects"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          <span>Back to Sponsored Projects</span>
        </Link>
        <ErrorState
          title="Sponsored project unavailable"
          message={err.message}
          requestId={err.requestId}
          onRetry={() => void detailQuery.refetch()}
        />
      </div>
    );
  }

  const project = detailQuery.data;
  const isEditable = project.status === "PROPOSED" || project.status === "ACTIVE";
  const isCancelled = project.status === "CANCELLED";
  const canUploadSow = !writeRestricted && !isCancelled;
  const sowDoc = project.sow_document;
  const isSowDownloadReady = sowDoc?.upload_status === "AVAILABLE";

  return (
    <div className="space-y-6">
      <div className="space-y-3">
        <Link
          href="/industryops/sponsored-projects"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          <span>Back to Sponsored Projects</span>
        </Link>

        {writeRestricted ? (
          <div className="rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-4 py-2.5 text-[12px] text-[var(--foreground)]">
            Subscription write restriction active (<code>GOV-005</code>): updates,
            transitions, and SOW uploads are temporarily paused.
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
              <Badge variant="industryops">Sponsored Project</Badge>
              <SponsoredProjectStatusBadge status={project.status} />
              <SponsoredProjectSowStatusBadge sowDocument={project.sow_document} />
            </div>
            <h1 className="text-[24px] font-semibold leading-8 tracking-[-0.02em] text-[var(--foreground)]">
              {project.title}
            </h1>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] text-[var(--muted-foreground)]">
              {canViewCompany ? (
                <Link
                  href={`/industryops/companies/${project.company_id}`}
                  className="inline-flex items-center gap-1.5 font-medium text-[var(--primary)] hover:underline"
                >
                  <Building2 className="size-3.5" aria-hidden="true" />
                  <span>{project.company_name || project.company_id}</span>
                </Link>
              ) : (
                <span className="inline-flex items-center gap-1.5 font-medium text-[var(--foreground)]">
                  <Building2 className="size-3.5" aria-hidden="true" />
                  <span>{project.company_name || project.company_id}</span>
                </span>
              )}
              <span>
                Org Scope:{" "}
                {project.campus_name || project.department_name
                  ? formatOrgScopeLabel(project.campus_name, project.department_name)
                  : "Institution-wide (Tenant)"}
              </span>
              <span>
                Commitment:{" "}
                <strong className="font-semibold tabular-nums text-[var(--foreground)]">
                  {formatPaiseToCurrency(project.sponsorship_amount_paise)}
                </strong>
              </span>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {isEditable && !writeRestricted ? (
              <Button type="button" variant="outline" onClick={() => setEditOpen(true)}>
                <Edit3 className="size-4" aria-hidden="true" />
                <span>
                  {project.status === "ACTIVE"
                    ? "Amend / Transition"
                    : "Edit / Transition"}
                </span>
              </Button>
            ) : null}

            {canUploadSow ? (
              <Button type="button" variant="outline" onClick={() => setSowOpen(true)}>
                <Upload className="size-4" aria-hidden="true" />
                <span>{project.sow_document ? "Replace SOW PDF" : "Upload SOW PDF"}</span>
              </Button>
            ) : null}

            {isCancelled ? (
              <span className="inline-flex items-center gap-1.5 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--muted)] px-3 py-1.5 text-[12px] text-[var(--muted-foreground)]">
                <Lock className="size-3.5" aria-hidden="true" />
                <span>Cancelled sponsorships are terminal & read-only</span>
              </span>
            ) : null}
          </div>
        </header>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle as="h2">Sponsorship Agreement & Governance Metadata</CardTitle>
            <CardDescription>
              Financial amounts, lifecycle status, partner MoU, and D-07 organizational
              ownership.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-[13px]">
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Commitment Amount</span>
              <span className="font-semibold tabular-nums text-[var(--foreground)]">
                {formatPaiseToCurrency(project.sponsorship_amount_paise)}
              </span>
            </div>
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Lifecycle Status</span>
              <SponsoredProjectStatusBadge status={project.status} />
            </div>
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Timeline</span>
              <span className="font-mono tabular-nums text-[var(--foreground)]">
                {project.start_date ? formatIsoDateShort(project.start_date) : "Unset"} –{" "}
                {project.end_date ? formatIsoDateShort(project.end_date) : "Open-ended"}
              </span>
            </div>
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Partner Company</span>
              <span className="text-right font-medium text-[var(--foreground)]">
                {project.company_name || project.company_id}
                {project.company_status === "INACTIVE" ? " (INACTIVE)" : ""}
              </span>
            </div>
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Supporting MoU</span>
              {project.mou_id ? (
                <div className="flex flex-wrap items-center justify-end gap-2">
                  {canPickMous ? (
                    <Link
                      href={`/industryops/mous/${project.mou_id}`}
                      className="font-medium text-[var(--primary)] hover:underline"
                    >
                      {project.mou_reference_number || project.mou_id}
                    </Link>
                  ) : (
                    <span className="font-medium text-[var(--foreground)]">
                      {project.mou_reference_number || project.mou_id}
                    </span>
                  )}
                  {project.mou_status ? (
                    <MouStatusBadge status={project.mou_status} />
                  ) : null}
                </div>
              ) : (
                <span className="text-[var(--muted-foreground)]">
                  None attached (Optional)
                </span>
              )}
            </div>
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Organizational Scope</span>
              <span className="text-right font-medium text-[var(--foreground)]">
                {project.campus_name || project.department_name
                  ? formatOrgScopeLabel(project.campus_name, project.department_name)
                  : "Institution-wide (Tenant)"}
              </span>
            </div>
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Managed By</span>
              <span className="font-medium text-[var(--foreground)]">
                {project.managed_by_name || project.managed_by_membership_id}
              </span>
            </div>
            <div className="flex justify-between gap-4 text-[12px] text-[var(--muted-foreground)]">
              <span>Last Updated</span>
              <span className="font-mono tabular-nums">
                {formatIsoDateShort(project.updated_at)}
              </span>
            </div>
          </CardContent>
        </Card>

        <div className="space-y-6">
          <Card>
            <CardHeader>
              <CardTitle as="h2" className="flex items-center gap-2">
                <FlaskConical
                  className="size-4 text-[var(--primary)]"
                  aria-hidden="true"
                />
                <span>Linked ResearchOps Project (1:1)</span>
              </CardTitle>
              <CardDescription>
                Read-only projection across the bounded IndustryOps–ResearchOps contract.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3 text-[13px]">
              {project.research_project ? (
                <>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono text-[12px] font-medium text-[var(--foreground)]">
                      {project.research_project.project_code}
                    </span>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <ProjectTypeBadge type={project.research_project.project_type} />
                      <ProjectStatusBadge status={project.research_project.status} />
                    </div>
                  </div>
                  <p className="font-medium text-[var(--foreground)]">
                    {project.research_project.title}
                  </p>
                  {canViewResearchProject ? (
                    <Link
                      href={`/researchops/projects/${project.research_project.id}`}
                      className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
                    >
                      <span>Open Linked Research Project</span>
                    </Link>
                  ) : (
                    <p className="text-[12px] text-[var(--muted-foreground)]">
                      Opening the full ResearchOps workspace requires{" "}
                      <code>researchops.projects.view</code> permission.
                    </p>
                  )}
                </>
              ) : (
                <p className="text-[var(--muted-foreground)]">
                  No ResearchProject summary linked.
                </p>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle as="h2" className="flex items-center gap-2">
                <FileCheck2 className="size-4 text-[var(--primary)]" aria-hidden="true" />
                <span>Statement of Work PDF (Isolated /sow/* Vault)</span>
              </CardTitle>
              <CardDescription>
                SOW documents use dedicated PDF-only endpoints and are never exposed
                through company document lists or ResearchOps pages.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {downloadError ? (
                <ErrorState
                  title="SOW download blocked"
                  message={downloadError.message}
                  requestId={downloadError.requestId}
                />
              ) : null}

              <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] p-4 text-[13px]">
                {sowDoc ? (
                  <div className="space-y-1.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-medium text-[var(--foreground)]">
                        {sowDoc.title || sowDoc.original_filename}
                      </span>
                      <SponsoredProjectSowStatusBadge sowDocument={sowDoc} />
                    </div>
                    <p className="text-[12px] text-[var(--muted-foreground)]">
                      File:{" "}
                      <span className="font-mono text-[var(--foreground)]">
                        {sowDoc.original_filename}
                      </span>{" "}
                      ({formatBytes(sowDoc.size_bytes)})
                    </p>
                    <p className="text-[12px] text-[var(--muted-foreground)]">
                      Upload:{" "}
                      <span className="font-mono text-[var(--foreground)]">
                        {sowDoc.upload_status}
                      </span>{" "}
                      · Scan:{" "}
                      <span className="font-mono text-[var(--foreground)]">
                        {sowDoc.scan_status}
                      </span>
                    </p>
                  </div>
                ) : (
                  <div className="space-y-1">
                    <p className="font-medium text-[var(--foreground)]">
                      No SOW PDF uploaded yet
                    </p>
                    <p className="text-[12px] text-[var(--muted-foreground)]">
                      Attach a verified PDF Statement of Work before finalizing{" "}
                      <code>ACTIVE</code> sponsorship operations.
                    </p>
                  </div>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {isSowDownloadReady ? (
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => downloadMutation.mutate()}
                    isLoading={downloadMutation.isPending}
                  >
                    <Download className="size-4" aria-hidden="true" />
                    <span>Download SOW PDF</span>
                  </Button>
                ) : sowDoc ? (
                  <p className="text-[12px] text-[var(--muted-foreground)]">
                    Download becomes available once upload completes and antivirus scan
                    clears (current status: <code>{sowDoc.upload_status}</code> /{" "}
                    <code>{sowDoc.scan_status}</code>).
                  </p>
                ) : null}

                {canUploadSow ? (
                  <Button
                    type="button"
                    variant="primary"
                    onClick={() => setSowOpen(true)}
                  >
                    <Upload className="size-4" aria-hidden="true" />
                    <span>
                      {sowDoc ? "Upload Replacement SOW PDF" : "Upload SOW PDF"}
                    </span>
                  </Button>
                ) : null}
              </div>
            </CardContent>
          </Card>
        </div>
      </div>

      <SponsoredProjectEditDialog
        open={editOpen}
        tenantId={tenantId}
        project={project}
        canPickMous={canPickMous}
        onClose={() => setEditOpen(false)}
        onSaved={(_updated, message) => {
          setEditOpen(false);
          setNotice(message);
          refreshAll();
        }}
      />

      <SponsoredProjectSowDialog
        open={sowOpen}
        project={project}
        onClose={() => setSowOpen(false)}
        onUploaded={(confirmed) => {
          setSowOpen(false);
          setNotice(
            `SOW PDF "${confirmed.original_filename}" verified (${confirmed.scan_status}) and linked to sponsorship.`
          );
          refreshAll();
        }}
      />
    </div>
  );
}
