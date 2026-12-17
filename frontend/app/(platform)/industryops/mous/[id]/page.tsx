"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  ArrowRight,
  Building2,
  CheckCircle2,
  Download,
  Edit3,
  FileText,
  History,
  Lock,
  Power,
  RefreshCw,
  Upload,
} from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";

import { formatDateTimeShort } from "@/components/industryops/CompanyBadges";
import {
  formatIsoDateShort,
  formatOrgScopeLabel,
  MouDaysRemainingBadge,
  MouRenewalStatusBadge,
  MouSignedPdfIndicator,
  MouStatusBadge,
} from "@/components/industryops/MouBadges";
import {
  MouEditDialog,
  MouRenewDialog,
  MouSignedPdfDialog,
  MouTerminateDialog,
} from "@/components/industryops/MouDialogs";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ServerPagination } from "@/components/shared/DataTable";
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
import { Skeleton } from "@/components/ui/skeleton";
import {
  getMou,
  getMouSignedDocumentDownloadUrl,
  listMouStatusHistory,
  toIndustryOpsFormError,
} from "@/lib/api/industryops";
import { useAuth } from "@/lib/auth/context";

export default function MouDetailPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const mouId = params?.id ?? "";
  const queryClient = useQueryClient();
  const { auth, canAny } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);

  const canView = canAny("industryops.mous.manage", "industryops.companies.view");
  const canManageMous = canAny("industryops.mous.manage") && !writeRestricted;
  const canDownloadSignedPdf = canAny("industryops.mous.manage");

  const [historyPage, setHistoryPage] = useState(1);
  const [historyPageSize, setHistoryPageSize] = useState(25);
  const [editOpen, setEditOpen] = useState(false);
  const [pdfDialogMode, setPdfDialogMode] = useState<"attach" | "activate" | null>(null);
  const [renewOpen, setRenewOpen] = useState(false);
  const [terminateOpen, setTerminateOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<{
    message: string;
    requestId?: string;
  } | null>(null);

  const mouQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-mou-detail", mouId)
      : ["idle", "industryops-mou-detail", mouId],
    queryFn: () => getMou(mouId),
    enabled: Boolean(tenantId && mouId && canView),
  });

  const historyQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "industryops-mou-history",
          mouId,
          historyPage,
          historyPageSize
        )
      : ["idle", "industryops-mou-history", mouId],
    queryFn: () =>
      listMouStatusHistory(mouId, { page: historyPage, page_size: historyPageSize }),
    enabled: Boolean(tenantId && mouId && canView),
  });

  const downloadMutation = useMutation({
    mutationFn: () => getMouSignedDocumentDownloadUrl(mouId),
    onSuccess: (res) => {
      setDownloadError(null);
      if (typeof window !== "undefined") {
        window.open(res.download_url, "_blank", "noopener,noreferrer");
      }
      setNotice(
        `Issued signed download link for '${res.original_filename}' (valid ${res.expires_in}s).`
      );
    },
    onError: (err) =>
      setDownloadError(
        toIndustryOpsFormError(err, "Unable to authorize signed PDF download.")
      ),
  });

  function refreshDetail() {
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-mou-detail", mouId),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-mou-history", mouId),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-mous-list"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-mous-expiring-summary"),
    });
  }

  if (auth && !canView) {
    return (
      <div className="space-y-4">
        <Link
          href="/industryops/mous"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          <span>Back to MoU Agreements</span>
        </Link>
        <ErrorState
          title="Access restricted"
          message="Your role does not include industryops.mous.manage or industryops.companies.view permission."
        />
      </div>
    );
  }

  if (mouQuery.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-32 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (mouQuery.error || !mouQuery.data) {
    const err = toIndustryOpsFormError(mouQuery.error, "Unable to load MoU workspace.");
    return (
      <div className="space-y-4">
        <Link
          href="/industryops/mous"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          <span>Back to MoU Agreements</span>
        </Link>
        <ErrorState
          title="MoU agreement unavailable"
          message={err.message}
          requestId={err.requestId}
          onRetry={() => void mouQuery.refetch()}
        />
      </div>
    );
  }

  const mou = mouQuery.data;
  const isTerminal = mou.status === "RENEWED" || mou.status === "TERMINATED";
  const isEditable =
    mou.status === "DRAFT" || mou.status === "ACTIVE" || mou.status === "EXPIRING_SOON";
  const isRenewable =
    mou.status === "ACTIVE" || mou.status === "EXPIRING_SOON" || mou.status === "EXPIRED";

  const historyRows = historyQuery.data?.results ?? [];
  const historyCount = historyQuery.data?.count ?? 0;

  return (
    <div className="space-y-6">
      <div className="space-y-3">
        <Link
          href="/industryops/mous"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          <span>Back to MoU Agreements</span>
        </Link>

        <header className="flex flex-wrap items-start justify-between gap-4 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-5">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="industryops">{mou.reference_number}</Badge>
              <MouStatusBadge status={mou.status} />
              <MouRenewalStatusBadge renewalStatus={mou.renewal_status} />
            </div>
            <h1 className="text-[24px] font-semibold leading-8 tracking-[-0.02em] text-[var(--foreground)]">
              {mou.title}
            </h1>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] text-[var(--muted-foreground)]">
              <Link
                href={`/industryops/companies/${mou.company_id}`}
                className="inline-flex items-center gap-1.5 font-medium text-[var(--primary)] hover:underline"
              >
                <Building2 className="size-3.5" aria-hidden="true" />
                <span>{mou.company_name || mou.company_id}</span>
              </Link>
              <span>
                Org Scope: {formatOrgScopeLabel(mou.campus_name, mou.department_name)}
              </span>
              <span>
                Validity: {formatIsoDateShort(mou.start_date)} –{" "}
                {mou.end_date ? formatIsoDateShort(mou.end_date) : "Open-ended"}
              </span>
            </div>
          </div>

          {canManageMous ? (
            <div className="flex flex-wrap items-center gap-2">
              {isEditable ? (
                <>
                  <Button variant="outline" onClick={() => setEditOpen(true)}>
                    <Edit3 className="size-4" aria-hidden="true" />
                    <span>Edit MoU</span>
                  </Button>
                  <Button variant="outline" onClick={() => setPdfDialogMode("attach")}>
                    <Upload className="size-4" aria-hidden="true" />
                    <span>
                      {mou.signed_document_id
                        ? "Replace Signed PDF"
                        : "Upload Signed PDF"}
                    </span>
                  </Button>
                </>
              ) : null}

              {mou.status === "DRAFT" ? (
                <Button onClick={() => setPdfDialogMode("activate")}>
                  <CheckCircle2 className="size-4" aria-hidden="true" />
                  <span>Activate MoU</span>
                </Button>
              ) : null}

              {isRenewable ? (
                <Button onClick={() => setRenewOpen(true)}>
                  <RefreshCw className="size-4" aria-hidden="true" />
                  <span>Renew MoU</span>
                </Button>
              ) : null}

              {isEditable ? (
                <Button variant="destructive" onClick={() => setTerminateOpen(true)}>
                  <Power className="size-4" aria-hidden="true" />
                  <span>Terminate</span>
                </Button>
              ) : null}
            </div>
          ) : null}
        </header>
      </div>

      {notice ? (
        <div className="rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-4 py-2.5 text-[13px] text-[var(--foreground)]">
          {notice}
        </div>
      ) : null}

      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Status"
          value={mou.status}
          helperText={
            isTerminal
              ? "Terminal record preserved read-only"
              : "Active lifecycle workflow"
          }
        />
        <StatCard
          label="Expiry Countdown"
          value={
            mou.end_date && mou.days_remaining !== null
              ? mou.days_remaining < 0
                ? `${Math.abs(mou.days_remaining)}d overdue`
                : `${mou.days_remaining}d left`
              : "Open-ended"
          }
          helperText={
            mou.end_date
              ? `Ends ${formatIsoDateShort(mou.end_date)}`
              : "No fixed expiration date"
          }
        />
        <StatCard
          label="Signed PDF"
          value={mou.signed_document_id ? "Attached" : "Missing"}
          helperText={mou.signed_document_filename || "Required to activate DRAFT"}
        />
        <StatCard
          label="Status Transitions"
          value={String(historyCount)}
          helperText="Immutable mou_status_history ledger"
        />
      </section>

      {mou.predecessor_mou_id || mou.successor_mou_id ? (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle as="h2" className="text-[15px]">
              Renewal Lineage
            </CardTitle>
            <CardDescription>
              Linear 1:1 predecessor/successor continuity preserving independent reference
              numbers, validity windows, and signed PDFs.
            </CardDescription>
          </CardHeader>
          <CardContent className="grid gap-3 sm:grid-cols-2">
            {mou.predecessor_mou_id ? (
              <Link
                href={`/industryops/mous/${mou.predecessor_mou_id}`}
                className="flex items-center justify-between rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-4 py-3 hover:border-[var(--primary)]"
              >
                <div>
                  <p className="text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                    Predecessor Agreement
                  </p>
                  <p className="mt-0.5 font-mono text-[13px] font-semibold text-[var(--primary)]">
                    {mou.predecessor_reference_number || mou.predecessor_mou_id}
                  </p>
                </div>
                <ArrowLeft className="size-4 text-[var(--primary)]" aria-hidden="true" />
              </Link>
            ) : null}

            {mou.successor_mou_id ? (
              <Link
                href={`/industryops/mous/${mou.successor_mou_id}`}
                className="flex items-center justify-between rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-4 py-3 hover:border-[var(--primary)]"
              >
                <div>
                  <p className="text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                    Successor Agreement ({mou.successor_status || "DRAFT"})
                  </p>
                  <p className="mt-0.5 font-mono text-[13px] font-semibold text-[var(--primary)]">
                    {mou.successor_reference_number || mou.successor_mou_id}
                  </p>
                </div>
                <ArrowRight className="size-4 text-[var(--primary)]" aria-hidden="true" />
              </Link>
            ) : null}
          </CardContent>
        </Card>
      ) : null}

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle as="h2">Agreement Metadata &amp; Scope</CardTitle>
            <CardDescription>
              Authoritative D-07 organizational placement and collaboration terms.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-[13px]">
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Campus</span>
              <span className="font-medium text-[var(--foreground)]">
                {mou.campus_name || "Institution-wide (All Campuses)"}
              </span>
            </div>
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Department</span>
              <span className="font-medium text-[var(--foreground)]">
                {mou.department_name || "Campus / Institution-wide"}
              </span>
            </div>
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Countdown</span>
              <MouDaysRemainingBadge
                daysRemaining={mou.days_remaining}
                status={mou.status}
                endDate={mou.end_date}
              />
            </div>
            <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
              <span className="text-[var(--muted-foreground)]">Registered By</span>
              <span className="font-medium text-[var(--foreground)]">
                {mou.created_by_name || mou.created_by_membership_id}
              </span>
            </div>
            <div className="pt-1">
              <p className="mb-1 text-[12px] font-medium text-[var(--muted-foreground)]">
                Scope Summary
              </p>
              <p className="whitespace-pre-wrap text-[var(--foreground)]">
                {mou.scope_summary || "No scope summary recorded."}
              </p>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle as="h2">Signed Agreement PDF (D-02 Confidential)</CardTitle>
            <CardDescription>
              Signed MoU PDFs are restricted exclusively to users holding{" "}
              <code>industryops.mous.manage</code> and D-07 organizational scope.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {downloadError ? (
              <ErrorState
                title="Signed PDF download blocked"
                message={downloadError.message}
                requestId={downloadError.requestId}
              />
            ) : null}

            <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] p-4">
              <MouSignedPdfIndicator
                signedDocumentId={mou.signed_document_id}
                filename={mou.signed_document_filename}
              />
              {mou.signed_document_id ? (
                <p className="mt-1.5 text-[12px] text-[var(--muted-foreground)]">
                  Storage status:{" "}
                  <span className="font-mono text-[var(--foreground)]">
                    {mou.signed_document_upload_status || "AVAILABLE"}
                  </span>
                </p>
              ) : (
                <p className="mt-1.5 text-[12px] text-[var(--muted-foreground)]">
                  Attach a verified <code>.pdf</code> agreement before transitioning this
                  MoU from <code>DRAFT</code> to <code>ACTIVE</code>.
                </p>
              )}
            </div>

            {canDownloadSignedPdf ? (
              mou.signed_document_id ? (
                <Button
                  variant="outline"
                  onClick={() => downloadMutation.mutate()}
                  isLoading={downloadMutation.isPending}
                >
                  <Download className="size-4" aria-hidden="true" />
                  <span>Download Signed PDF</span>
                </Button>
              ) : null
            ) : (
              <div className="flex items-start gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2.5 text-[12px] text-[var(--muted-foreground)]">
                <Lock className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <span>
                  Signed MoU PDF downloads are restricted to{" "}
                  <code>industryops.mous.manage</code>. You are viewing MoU metadata in
                  read-only mode.
                </span>
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle as="h2" className="inline-flex items-center gap-2">
                <History className="size-4 text-[var(--primary)]" aria-hidden="true" />
                <span>Immutable Status History</span>
              </CardTitle>
              <CardDescription>
                Chronological append-only ledger of manual transitions and automated Beat
                expiry updates.
              </CardDescription>
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          {historyQuery.isLoading ? (
            <Skeleton className="h-32 w-full" />
          ) : historyQuery.error ? (
            <ErrorState
              title="Unable to load status history"
              message={
                toIndustryOpsFormError(historyQuery.error, "Status history failed.")
                  .message
              }
              onRetry={() => void historyQuery.refetch()}
            />
          ) : historyRows.length === 0 ? (
            <p className="text-[13px] text-[var(--muted-foreground)]">
              No status transitions recorded.
            </p>
          ) : (
            <ol className="space-y-3">
              {historyRows.map((entry) => (
                <li
                  key={entry.id}
                  className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] p-3.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <FileText
                        className="size-3.5 text-[var(--muted-foreground)]"
                        aria-hidden="true"
                      />
                      {entry.from_status ? (
                        <>
                          <MouStatusBadge status={entry.from_status} />
                          <span className="text-[12px] text-[var(--muted-foreground)]">
                            →
                          </span>
                        </>
                      ) : (
                        <span className="text-[12px] font-medium text-[var(--muted-foreground)]">
                          Initial
                        </span>
                      )}
                      <MouStatusBadge status={entry.to_status} />
                    </div>
                    <time
                      dateTime={entry.changed_at}
                      className="font-mono text-[11px] tabular-nums text-[var(--muted-foreground)]"
                    >
                      {formatDateTimeShort(entry.changed_at)}
                    </time>
                  </div>
                  <p className="mt-2 text-[13px] text-[var(--foreground)]">
                    {entry.remarks || "Lifecycle status transition recorded."}
                  </p>
                  <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
                    Actor:{" "}
                    {entry.changed_by_name
                      ? `${entry.changed_by_name}${
                          entry.changed_by_employee_code
                            ? ` (${entry.changed_by_employee_code})`
                            : ""
                        }`
                      : "Automated Beat Sweep"}
                  </p>
                </li>
              ))}
            </ol>
          )}

          {historyCount > historyPageSize ? (
            <ServerPagination
              page={historyPage}
              pageSize={historyPageSize}
              totalCount={historyCount}
              onPageChange={setHistoryPage}
              onPageSizeChange={(next) => {
                setHistoryPageSize(next);
                setHistoryPage(1);
              }}
            />
          ) : null}
        </CardContent>
      </Card>

      <MouEditDialog
        mou={editOpen ? mou : null}
        onClose={() => setEditOpen(false)}
        onSaved={(updated) => {
          setEditOpen(false);
          setNotice(`Updated MoU '${updated.reference_number}'.`);
          refreshDetail();
        }}
      />

      <MouSignedPdfDialog
        mou={pdfDialogMode ? mou : null}
        activateOnLink={pdfDialogMode === "activate"}
        onClose={() => setPdfDialogMode(null)}
        onCompleted={(updated) => {
          const wasActivate = pdfDialogMode === "activate";
          setPdfDialogMode(null);
          setNotice(
            wasActivate
              ? `MoU '${updated.reference_number}' activated with signed PDF.`
              : `Attached signed PDF to MoU '${updated.reference_number}'.`
          );
          refreshDetail();
        }}
      />

      <MouRenewDialog
        mou={renewOpen ? mou : null}
        onClose={() => setRenewOpen(false)}
        onRenewed={(result) => {
          setRenewOpen(false);
          refreshDetail();
          router.push(`/industryops/mous/${result.successor.id}`);
        }}
      />

      <MouTerminateDialog
        mou={terminateOpen ? mou : null}
        onClose={() => setTerminateOpen(false)}
        onTerminated={(updated) => {
          setTerminateOpen(false);
          setNotice(`MoU '${updated.reference_number}' has been permanently terminated.`);
          refreshDetail();
        }}
      />
    </div>
  );
}
