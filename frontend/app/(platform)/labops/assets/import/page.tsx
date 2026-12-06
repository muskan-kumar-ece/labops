"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  RefreshCw,
  Upload,
} from "lucide-react";
import Link from "next/link";
import { ChangeEvent, useId, useRef, useState } from "react";

import {
  ImportJobStatusBadge,
  formatLabopsTimestamp,
} from "@/components/labops/StatusBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { StatCard } from "@/components/shared/StatCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  confirmImportJob,
  createImportJob,
  createSubmissionIdempotencyKey,
  downloadAssetImportTemplate,
  getImportErrorReportDownloadUrl,
  getImportJob,
  listImportJobs,
  retryImportJob,
  uploadAssetImportFile,
  validateImportJob,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import {
  CANONICAL_ASSET_IMPORT_FIELDS,
  ImportJobRecord,
  ImportRowError,
  ImportSampleAssetRow,
} from "@/lib/types/labops";

export default function AssetBulkImportPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();
  const fileInputId = useId();
  const canImport =
    can("labops.assets.import") && auth?.membership?.scope_level !== "OWNED_ONLY";

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [activeJob, setActiveJob] = useState<ImportJobRecord | null>(null);
  const [columnMapping, setColumnMapping] = useState<Record<string, string>>({});
  const [skipInvalidRows, setSkipInvalidRows] = useState(false);
  const [inspectingJobId, setInspectingJobId] = useState<string | null>(null);
  const [templateBusy, setTemplateBusy] = useState<"csv" | "xlsx" | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [createJobIdemKey, setCreateJobIdemKey] = useState(() =>
    createSubmissionIdempotencyKey()
  );
  const [confirmIdemKey, setConfirmIdemKey] = useState(() =>
    createSubmissionIdempotencyKey()
  );
  const stagedSourceRef = useRef<{ fileKey: string; fileId: string } | null>(null);

  const jobsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-asset-imports")
      : ["idle", "asset-imports"],
    queryFn: () => listImportJobs({ import_type: "ASSETS", page_size: 20 }),
    enabled: Boolean(tenantId) && canImport,
  });

  function applyLoadedJob(job: ImportJobRecord) {
    setActiveJob(job);
    setColumnMapping(job.column_mapping ?? {});
    setSkipInvalidRows(false);
    setConfirmIdemKey(createSubmissionIdempotencyKey());
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-asset-imports"),
    });
  }

  const uploadAndValidateMutation = useMutation({
    mutationFn: async () => {
      if (!selectedFile) {
        throw new Error("Please select a .csv or .xlsx spreadsheet first.");
      }
      const fileSignature = `${selectedFile.name}:${selectedFile.size}:${selectedFile.lastModified}`;
      let sourceFileId =
        stagedSourceRef.current?.fileKey === fileSignature
          ? stagedSourceRef.current.fileId
          : null;
      if (!sourceFileId) {
        const uploaded = await uploadAssetImportFile({
          file: selectedFile,
          mimeType: selectedFile.type || undefined,
        });
        sourceFileId = uploaded.id;
        stagedSourceRef.current = { fileKey: fileSignature, fileId: sourceFileId };
      }
      return createImportJob(
        {
          source_file_id: sourceFileId,
          import_type: "ASSETS",
        },
        { idempotencyKey: createJobIdemKey }
      );
    },
    onSuccess: (job) => {
      stagedSourceRef.current = null;
      setCreateJobIdemKey(createSubmissionIdempotencyKey());
      setErrorMsg(null);
      setNotice(`Uploaded & validated ${job.total_rows} row(s).`);
      applyLoadedJob(job);
    },
    onError: (err) => {
      setErrorMsg(
        err instanceof LabOpsClientError
          ? err.message
          : err instanceof Error
            ? err.message
            : "Unable to upload and validate import file."
      );
    },
  });

  const revalidateMutation = useMutation({
    mutationFn: async () => {
      if (!activeJob) {
        throw new Error("No active import job.");
      }
      const cleanMap: Record<string, string> = {};
      for (const [k, v] of Object.entries(columnMapping)) {
        if (v) {
          cleanMap[k] = v;
        }
      }
      return activeJob.status === "FAILED"
        ? retryImportJob(activeJob.id, { column_mapping: cleanMap })
        : validateImportJob(activeJob.id, { column_mapping: cleanMap });
    },
    onSuccess: (job) => {
      setErrorMsg(null);
      setNotice("Re-validated sheet with updated column mapping.");
      applyLoadedJob(job);
    },
    onError: (err) => {
      setErrorMsg(
        err instanceof LabOpsClientError ? err.message : "Re-validation failed."
      );
    },
  });

  const confirmMutation = useMutation({
    mutationFn: async () => {
      if (!activeJob) {
        throw new Error("No active import job.");
      }
      return confirmImportJob(
        activeJob.id,
        {
          skip_invalid_rows: skipInvalidRows,
        },
        { idempotencyKey: confirmIdemKey }
      );
    },
    onSuccess: (job) => {
      setErrorMsg(null);
      setNotice(`Imported ${job.imported_rows} asset(s) atomically.`);
      applyLoadedJob(job);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "labops-assets"),
      });
    },
    onError: (err) => {
      // Keep confirmIdemKey unchanged so transient retries replay idempotently.
      setErrorMsg(
        err instanceof LabOpsClientError
          ? err.message
          : "Atomic import confirmation failed; no assets were created."
      );
    },
  });

  async function handleDownloadErrorCsv(jobId: string) {
    setErrorMsg(null);
    try {
      const dl = await getImportErrorReportDownloadUrl(jobId);
      window.open(dl.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setErrorMsg(
        err instanceof LabOpsClientError
          ? err.message
          : "Unable to generate error CSV download URL."
      );
    }
  }

  async function handleDownloadTemplate(fileFormat: "csv" | "xlsx") {
    setErrorMsg(null);
    setTemplateBusy(fileFormat);
    try {
      await downloadAssetImportTemplate(fileFormat);
    } catch (err) {
      setErrorMsg(
        err instanceof LabOpsClientError
          ? err.message
          : "Unable to download import starter template."
      );
    } finally {
      setTemplateBusy(null);
    }
  }

  async function handleInspectJob(jobId: string) {
    setErrorMsg(null);
    setInspectingJobId(jobId);
    try {
      const latest = await getImportJob(jobId);
      applyLoadedJob(latest);
    } catch (err) {
      setErrorMsg(
        err instanceof LabOpsClientError
          ? err.message
          : "Unable to load import job details."
      );
    } finally {
      setInspectingJobId(null);
    }
  }

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    setErrorMsg(null);
    setNotice(null);
    stagedSourceRef.current = null;
    setCreateJobIdemKey(createSubmissionIdempotencyKey());
    const nextFile = event.target.files?.[0] ?? null;
    if (nextFile) {
      const lowerName = nextFile.name.trim().toLowerCase();
      if (!lowerName.endsWith(".csv") && !lowerName.endsWith(".xlsx")) {
        setSelectedFile(null);
        setErrorMsg("Only .csv or .xlsx spreadsheet files are supported.");
        return;
      }
    }
    setSelectedFile(nextFile);
  }

  const sampleColumns: DataTableColumn<ImportSampleAssetRow>[] = [
    {
      id: "row",
      header: "Row",
      cell: (r) => <span className="tabular-nums">{r.row_number}</span>,
    },
    {
      id: "code",
      header: "Asset Code",
      cell: (r) => <span className="font-mono font-semibold">{r.asset_code}</span>,
    },
    { id: "name", header: "Equipment", cell: (r) => r.name },
    { id: "lab", header: "Lab", cell: (r) => r.laboratory_code },
    { id: "cat", header: "Category", cell: (r) => r.category_code },
    { id: "status", header: "Status", cell: (r) => r.operational_status },
  ];

  const errorColumns: DataTableColumn<ImportRowError>[] = [
    {
      id: "row",
      header: "Row",
      cell: (e) => <span className="tabular-nums">{e.row_number}</span>,
    },
    {
      id: "code",
      header: "Asset Code",
      cell: (e) => <span className="font-mono">{e.asset_code || "—"}</span>,
    },
    {
      id: "field",
      header: "Column",
      cell: (e) => <span className="font-mono text-[12px]">{e.field}</span>,
    },
    { id: "reason", header: "Validation Issue", cell: (e) => e.message },
  ];

  const historyColumns: DataTableColumn<ImportJobRecord>[] = [
    {
      id: "file",
      header: "Source File",
      cell: (j) => (
        <div>
          <p className="font-medium text-[var(--foreground)]">
            {j.source_filename || j.id.slice(0, 8)}
          </p>
          <p className="text-[12px] text-[var(--muted-foreground)]">
            {formatLabopsTimestamp(j.created_at)}
          </p>
        </div>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (j) => <ImportJobStatusBadge status={j.status} />,
    },
    {
      id: "counts",
      header: "Rows (Valid / Imported / Failed)",
      cell: (j) => (
        <span className="tabular-nums text-[13px]">
          {j.valid_rows} / {j.imported_rows} / {j.failed_rows} (of {j.total_rows})
        </span>
      ),
    },
    {
      id: "actions",
      header: "Actions",
      cell: (j) => (
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={inspectingJobId === j.id}
            onClick={() => void handleInspectJob(j.id)}
          >
            <span>{inspectingJobId === j.id ? "Loading..." : "Inspect"}</span>
          </Button>
          {j.error_report_file_id ? (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => void handleDownloadErrorCsv(j.id)}
            >
              <Download className="size-3.5" aria-hidden="true" />
              <span>Errors CSV</span>
            </Button>
          ) : null}
        </div>
      ),
    },
  ];

  const jobsQueryError =
    jobsQuery.error instanceof LabOpsClientError
      ? {
          message: jobsQuery.error.message,
          requestId: jobsQuery.error.requestId,
        }
      : jobsQuery.error
        ? { message: "Unable to load recent import jobs." }
        : null;

  const isJobBusy =
    activeJob?.status === "VALIDATING" || activeJob?.status === "IMPORTING";
  const quota = activeJob?.quota_preview ?? null;
  const canConfirm = Boolean(
    canImport &&
    activeJob &&
    activeJob.status === "PREVIEW_READY" &&
    activeJob.valid_rows > 0 &&
    (activeJob.failed_rows === 0 || skipInvalidRows) &&
    !quota?.would_exceed
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Link
            href="/labops/assets"
            className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
          >
            <ArrowLeft className="size-4" aria-hidden="true" />
            <span>Equipment Registry</span>
          </Link>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <Badge variant="labops">Institutional Data Onboarding</Badge>
            <h1 className="text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
              Bulk Asset Import Wizard
            </h1>
          </div>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Import equipment inventories from CSV or Excel (.xlsx) with column mapping,
            quota preview, formula-safe error reports, and atomic batch commit.
          </p>
        </div>

        {canImport ? (
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={templateBusy !== null}
              onClick={() => void handleDownloadTemplate("csv")}
            >
              <Download className="size-4" aria-hidden="true" />
              <span>{templateBusy === "csv" ? "Downloading..." : "CSV Template"}</span>
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={templateBusy !== null}
              onClick={() => void handleDownloadTemplate("xlsx")}
            >
              <FileSpreadsheet className="size-4" aria-hidden="true" />
              <span>{templateBusy === "xlsx" ? "Downloading..." : "Excel Template"}</span>
            </Button>
          </div>
        ) : null}
      </div>

      {Boolean(auth) && !canImport ? (
        <Card>
          <CardHeader>
            <CardTitle className="text-[15px]">
              Bulk Asset Import access restricted
            </CardTitle>
          </CardHeader>
          <CardContent className="text-[13px] text-[var(--muted-foreground)]">
            Bulk asset onboarding requires the{" "}
            <code className="font-mono">labops.assets.import</code> permission and
            Department, Campus, or Tenant institutional scope.
          </CardContent>
        </Card>
      ) : (
        <>
          {notice ? (
            <div
              role="status"
              className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--success-subtle)] px-4 py-3 text-[13px] font-medium text-[var(--success)]"
            >
              {notice}
            </div>
          ) : null}

          {errorMsg ? (
            <div
              role="alert"
              className="rounded-[var(--radius-md)] border border-[var(--destructive)] bg-[var(--destructive-subtle)] px-4 py-3 text-[13px] font-medium text-[var(--destructive)]"
            >
              {errorMsg}
            </div>
          ) : null}

          {/* Step 1: Upload CSV / XLSX */}
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-[15px]">
                <Badge variant="neutral">Step 1</Badge>
                <span>Upload Equipment Spreadsheet (.csv or .xlsx, max 20 MB)</span>
              </CardTitle>
            </CardHeader>
            <CardContent className="flex flex-wrap items-end gap-4">
              <div className="min-w-[260px] flex-1">
                <label
                  htmlFor={fileInputId}
                  className="mb-1.5 block text-[13px] font-medium text-[var(--foreground)]"
                >
                  Spreadsheet File
                </label>
                <input
                  id={fileInputId}
                  type="file"
                  accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                  onChange={handleFileChange}
                  disabled={!canImport || uploadAndValidateMutation.isPending}
                  className="block w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[13px] text-[var(--foreground)] file:mr-3 file:rounded-[var(--radius-sm)] file:border-0 file:bg-[var(--muted)] file:px-3 file:py-1 file:text-[12px] file:font-medium"
                />
              </div>
              <Button
                type="button"
                className="min-h-11"
                disabled={
                  !canImport || !selectedFile || uploadAndValidateMutation.isPending
                }
                onClick={() => uploadAndValidateMutation.mutate()}
              >
                <Upload className="size-4" aria-hidden="true" />
                <span>
                  {uploadAndValidateMutation.isPending
                    ? "Uploading & Validating..."
                    : "Upload & Validate Sheet"}
                </span>
              </Button>
            </CardContent>
          </Card>

          {/* Step 2 & 3: Active Import Preview, Column Mapping & Commit */}
          {activeJob ? (
            <div className="space-y-6">
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <StatCard label="Total Data Rows" value={activeJob.total_rows} />
                <StatCard label="Valid Rows" value={activeJob.valid_rows} />
                <StatCard label="Invalid Rows" value={activeJob.failed_rows} />
                <StatCard
                  label="Quota Projection"
                  value={
                    quota
                      ? quota.limit_value !== null
                        ? `${quota.projected_usage} / ${quota.limit_value}`
                        : `${quota.projected_usage}`
                      : "—"
                  }
                  helperText={
                    quota
                      ? `${quota.incoming_billable_count} billable non-retired asset(s)`
                      : undefined
                  }
                />
              </div>

              {activeJob.fatal_error ? (
                <div
                  role="alert"
                  className="rounded-[var(--radius-md)] border border-[var(--destructive)] bg-[var(--destructive-subtle)] px-4 py-3 text-[13px] font-medium text-[var(--destructive)]"
                >
                  {activeJob.fatal_error}
                </div>
              ) : null}

              {quota?.would_exceed ? (
                <div
                  role="alert"
                  className="flex items-start gap-3 rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-4 py-3 text-[13px]"
                >
                  <AlertTriangle
                    className="mt-0.5 size-4 shrink-0 text-[var(--warning)]"
                    aria-hidden="true"
                  />
                  <div>
                    <p className="font-semibold">Non-Retired Asset Quota Exceeded</p>
                    <p className="mt-0.5 text-[var(--muted-foreground)]">
                      {quota.message ||
                        `Projected active asset count (${quota.projected_usage}) exceeds plan capacity.`}
                    </p>
                  </div>
                </div>
              ) : null}

              {activeJob.status === "COMPLETED" ? (
                <div
                  role="status"
                  className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-4 py-3 text-[13px]"
                >
                  <div className="flex items-center gap-2 font-medium text-[var(--success)]">
                    <CheckCircle2 className="size-4" aria-hidden="true" />
                    <span>
                      Commit succeeded: {activeJob.imported_rows} asset(s) created
                      atomically.
                    </span>
                  </div>
                  <Link
                    href="/labops/assets"
                    className="inline-flex h-9 items-center rounded-[var(--radius-md)] bg-[var(--card)] px-3 text-[12px] font-semibold text-[var(--foreground)] hover:bg-[var(--muted)]"
                  >
                    View Equipment Registry
                  </Link>
                </div>
              ) : null}

              {activeJob.detected_headers.length > 0 &&
              activeJob.status !== "COMPLETED" ? (
                <Card>
                  <CardHeader className="flex flex-row items-center justify-between gap-3">
                    <CardTitle className="flex items-center gap-2 text-[15px]">
                      <Badge variant="neutral">Step 2</Badge>
                      <span>Column Mapping &amp; Re-Validation</span>
                    </CardTitle>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={
                        !canImport ||
                        isJobBusy ||
                        revalidateMutation.isPending ||
                        confirmMutation.isPending
                      }
                      onClick={() => revalidateMutation.mutate()}
                    >
                      <RefreshCw className="size-3.5" aria-hidden="true" />
                      <span>
                        {revalidateMutation.isPending
                          ? "Validating..."
                          : "Apply Mapping & Re-Validate"}
                      </span>
                    </Button>
                  </CardHeader>
                  <CardContent className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    {CANONICAL_ASSET_IMPORT_FIELDS.map((spec) => {
                      const selId = `map-${spec.key}`;
                      return (
                        <div key={spec.key}>
                          <label
                            htmlFor={selId}
                            className="mb-1 flex items-center gap-1.5 text-[12px] font-medium text-[var(--foreground)]"
                          >
                            <span>{spec.label}</span>
                            {spec.required ? (
                              <Badge variant="warning" className="text-[10px]">
                                Required
                              </Badge>
                            ) : null}
                          </label>
                          <Select
                            id={selId}
                            disabled={
                              !canImport ||
                              isJobBusy ||
                              revalidateMutation.isPending ||
                              confirmMutation.isPending
                            }
                            value={columnMapping[spec.key] ?? ""}
                            onChange={(e) =>
                              setColumnMapping((prev) => ({
                                ...prev,
                                [spec.key]: e.target.value,
                              }))
                            }
                          >
                            <option value="">(Unmapped / Default)</option>
                            {activeJob.detected_headers.map((hdr) => (
                              <option key={hdr} value={hdr}>
                                {hdr}
                              </option>
                            ))}
                          </Select>
                        </div>
                      );
                    })}
                  </CardContent>
                </Card>
              ) : null}

              {activeJob.row_errors.length > 0 ? (
                <Card>
                  <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3">
                    <div>
                      <CardTitle className="text-[15px]">
                        Validation Errors ({activeJob.failed_rows})
                      </CardTitle>
                      {activeJob.errors_truncated ? (
                        <p className="mt-0.5 text-[12px] text-[var(--muted-foreground)]">
                          Showing first 100 errors in preview; download the CSV for every
                          row.
                        </p>
                      ) : null}
                    </div>
                    {activeJob.error_report_file_id ? (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => void handleDownloadErrorCsv(activeJob.id)}
                      >
                        <Download className="size-3.5" aria-hidden="true" />
                        <span>Download Error CSV</span>
                      </Button>
                    ) : null}
                  </CardHeader>
                  <CardContent>
                    <DataTable
                      columns={errorColumns}
                      rows={activeJob.row_errors}
                      getRowKey={(r) =>
                        `${r.row_number}-${r.field}-${r.error_code}-${r.asset_code}`
                      }
                    />
                  </CardContent>
                </Card>
              ) : null}

              {activeJob.sample_valid_rows.length > 0 ? (
                <Card>
                  <CardHeader>
                    <CardTitle className="text-[15px]">
                      Validated Asset Preview (First {activeJob.sample_valid_rows.length})
                    </CardTitle>
                  </CardHeader>
                  <CardContent>
                    <DataTable
                      columns={sampleColumns}
                      rows={activeJob.sample_valid_rows}
                      getRowKey={(r) => `${r.row_number}-${r.asset_code}`}
                    />
                  </CardContent>
                </Card>
              ) : null}

              {activeJob.status === "PREVIEW_READY" ? (
                <Card>
                  <CardHeader>
                    <CardTitle className="flex items-center gap-2 text-[15px]">
                      <Badge variant="neutral">Step 3</Badge>
                      <span>Atomic Batch Confirmation</span>
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="flex flex-wrap items-center justify-between gap-4">
                    <div className="space-y-2 text-[13px]">
                      <p className="text-[var(--muted-foreground)]">
                        All valid rows commit inside one atomic transaction. Any race
                        conflict or quota failure rolls back the entire batch with zero
                        partial inserts.
                      </p>
                      {activeJob.failed_rows > 0 && activeJob.valid_rows > 0 ? (
                        <label className="flex cursor-pointer items-center gap-2 font-medium text-[var(--foreground)]">
                          <input
                            type="checkbox"
                            checked={skipInvalidRows}
                            onChange={(e) => {
                              setSkipInvalidRows(e.target.checked);
                              setConfirmIdemKey(createSubmissionIdempotencyKey());
                            }}
                          />
                          <span>
                            Skip {activeJob.failed_rows} invalid row(s) and import{" "}
                            {activeJob.valid_rows} valid row(s) only
                          </span>
                        </label>
                      ) : null}
                    </div>
                    <Button
                      type="button"
                      className="min-h-11"
                      disabled={!canConfirm || confirmMutation.isPending}
                      onClick={() => confirmMutation.mutate()}
                    >
                      <CheckCircle2 className="size-4" aria-hidden="true" />
                      <span>
                        {confirmMutation.isPending
                          ? "Committing Batch..."
                          : "Confirm & Import Assets"}
                      </span>
                    </Button>
                  </CardContent>
                </Card>
              ) : null}
            </div>
          ) : null}

          <Card>
            <CardHeader>
              <CardTitle className="text-[15px]">Recent Bulk Asset Import Jobs</CardTitle>
            </CardHeader>
            <CardContent>
              <DataTable
                columns={historyColumns}
                rows={jobsQuery.data?.results ?? []}
                getRowKey={(j) => j.id}
                isLoading={jobsQuery.isLoading}
                error={jobsQueryError}
                onRetry={() => void jobsQuery.refetch()}
                emptyTitle="No import jobs yet"
                emptyDescription="Upload a CSV or Excel asset batch above to preview and commit assets."
                emptyIcon={<FileSpreadsheet className="size-6" aria-hidden="true" />}
              />
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}
