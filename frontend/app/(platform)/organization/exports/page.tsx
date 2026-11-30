"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Archive, Download, Plus, ShieldCheck } from "lucide-react";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { EmptyState } from "@/components/shared/EmptyState";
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
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { PermissionGate, useAuth } from "@/lib/auth/context";
import { PaginatedResponse } from "@/lib/auth/types";
import {
  DataExportDownloadResponse,
  DataExportRecord,
  ExportType,
} from "@/lib/types/phase3";

const FORMAT_LABELS: Record<ExportType, string> = {
  ORG_STRUCTURE_CSV: "CSV (CWE-1236 Formula-Sanitized)",
  USERS_CSV: "CSV (CWE-1236 Formula-Sanitized)",
  AUDIT_LOGS_CSV: "CSV (CWE-1236 Formula-Sanitized)",
  BILLING_SUMMARY_PDF: "PDF Summary",
  FULL_TENANT_ARCHIVE: "ZIP JSON Exit Archive (Secrets Redacted)",
};

function jobStatusVariant(
  status: string
): "success" | "warning" | "destructive" | "info" {
  if (status === "COMPLETED") {
    return "success";
  }
  if (status === "FAILED" || status === "EXPIRED") {
    return "destructive";
  }
  if (status === "PROCESSING") {
    return "info";
  }
  return "warning";
}

export default function OrganizationExportsPage() {
  const { auth, can } = useAuth();
  const queryClient = useQueryClient();
  const tenantId = auth?.active_tenant?.id ?? "";
  const mfaSatisfied = !auth?.requires_mfa || auth?.mfa_verified;
  const canViewExports = can("organization.exports.manage");
  const canQueueExports = can("organization.exports.manage");

  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [exportType, setExportType] = useState<ExportType>("FULL_TENANT_ARCHIVE");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const exportsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "organization", "exports", page, pageSize)
      : ["idle", "organization", "exports"],
    queryFn: () =>
      apiFetch<PaginatedResponse<DataExportRecord>>(
        `/organization/exports/?page=${page}&page_size=${pageSize}`
      ),
    enabled: Boolean(tenantId && canViewExports && mfaSatisfied),
    refetchInterval: (query) => {
      const hasInFlight = (query.state.data?.results ?? []).some(
        (j) => j.status === "QUEUED" || j.status === "PROCESSING"
      );
      return hasInFlight ? 5000 : false;
    },
  });

  const queueMutation = useMutation({
    mutationFn: () =>
      apiFetch<DataExportRecord>("/organization/exports/", {
        method: "POST",
        body: { export_type: exportType },
      }),
    onSuccess: async (created) => {
      setError(null);
      setPage(1);
      setNotice(`Export job queued (${created.export_type} / ${created.export_format}).`);
      if (tenantId) {
        await queryClient.invalidateQueries({
          queryKey: tenantQueryKey(tenantId, "organization", "exports"),
        });
      }
    },
    onError: (err) => {
      setNotice(null);
      setError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to queue institutional export."
      );
    },
  });

  const handleQueueSubmit = (event: FormEvent) => {
    event.preventDefault();
    queueMutation.mutate();
  };

  const handleDownload = async (exportId: string) => {
    try {
      const link = await apiFetch<DataExportDownloadResponse>(
        `/organization/exports/${exportId}/download/`
      );
      window.open(link.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to issue export download URL."
      );
    }
  };

  const columns: DataTableColumn<DataExportRecord>[] = [
    {
      id: "export_type",
      header: "Archive Type",
      cell: (row) => (
        <div>
          <p className="font-mono text-[13px] font-medium">{row.export_type}</p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            Format: {row.export_format}
          </p>
        </div>
      ),
    },
    {
      id: "status",
      header: "Job Status",
      cell: (row) => <Badge variant={jobStatusVariant(row.status)}>{row.status}</Badge>,
    },
    {
      id: "created",
      header: "Requested At",
      cell: (row) => (
        <span className="tabular-nums text-[12px] text-[var(--muted-foreground)]">
          {new Date(row.created_at).toLocaleString()}
        </span>
      ),
    },
    {
      id: "expires",
      header: "Retention TTL",
      cell: (row) => (
        <span className="tabular-nums text-[12px] text-[var(--muted-foreground)]">
          {row.expires_at ? new Date(row.expires_at).toLocaleDateString() : "—"}
        </span>
      ),
    },
    {
      id: "action",
      header: "Download",
      align: "right",
      cell: (row) =>
        row.status === "COMPLETED" && row.file_record_id ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void handleDownload(row.id)}
          >
            <Download className="size-3.5" aria-hidden="true" />
            <span>Download</span>
          </Button>
        ) : (
          <span className="text-[11px] text-[var(--muted-foreground)]">{row.status}</span>
        ),
    },
  ];

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-[22px] font-semibold tracking-[-0.02em]">
          Institutional Data Exports & Portability
        </h1>
        <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
          Generate formula-sanitized CSVs, tax invoice summaries, or full JSON exit
          archives. Remains enabled during EXPIRED_RESTRICTED non-renewal lockouts.
        </p>
      </div>

      <PermissionGate
        permission="organization.exports.manage"
        fallback={
          <EmptyState
            title="Export access restricted"
            description="Requires tenant-wide organization.exports.manage permission."
            icon={<Archive className="size-5" aria-hidden="true" />}
          />
        }
      >
        {canQueueExports ? (
          <Card>
            <CardHeader>
              <CardTitle as="h2">Request New Data Export</CardTitle>
              <CardDescription>
                Async export archives automatically expire and delete from S3 after 7 days
                (GOV-028 placeholder).
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form
                onSubmit={handleQueueSubmit}
                className="flex flex-wrap items-end gap-3"
              >
                <div className="min-w-64 flex-1 space-y-1">
                  <label
                    htmlFor="export-type-select"
                    className="block text-[12px] font-medium text-[var(--foreground)]"
                  >
                    Export Bundle
                  </label>
                  <Select
                    id="export-type-select"
                    value={exportType}
                    onChange={(e) => setExportType(e.target.value as ExportType)}
                  >
                    <option value="FULL_TENANT_ARCHIVE">
                      Full Tenant Exit Archive (ZIP JSON)
                    </option>
                    <option value="ORG_STRUCTURE_CSV">
                      Campuses & Departments Structure (CSV)
                    </option>
                    <option value="USERS_CSV">Institutional Staff Directory (CSV)</option>
                    <option value="AUDIT_LOGS_CSV">Tenant Audit Logs (CSV)</option>
                    <option value="BILLING_SUMMARY_PDF">Billing Summary (PDF)</option>
                  </Select>
                </div>
                <p className="flex items-center gap-1.5 text-[12px] text-[var(--muted-foreground)]">
                  <ShieldCheck
                    className="size-4 text-[var(--success)]"
                    aria-hidden="true"
                  />
                  <span>{FORMAT_LABELS[exportType]}</span>
                </p>
                <Button type="submit" isLoading={queueMutation.isPending}>
                  <Plus className="size-4" aria-hidden="true" />
                  <span>Queue Export Job</span>
                </Button>
              </form>
              {notice ? (
                <p role="status" className="mt-3 text-[12px] text-[var(--success)]">
                  {notice}
                </p>
              ) : null}
              {error ? (
                <p role="alert" className="mt-3 text-[12px] text-[var(--destructive)]">
                  {error}
                </p>
              ) : null}
            </CardContent>
          </Card>
        ) : null}

        <DataTable
          columns={columns}
          rows={exportsQuery.data?.results ?? []}
          getRowKey={(row) => row.id}
          isLoading={exportsQuery.isLoading}
          error={
            exportsQuery.error
              ? {
                  message:
                    exportsQuery.error instanceof LabOpsClientError
                      ? exportsQuery.error.message
                      : "Unable to load export jobs.",
                  requestId:
                    exportsQuery.error instanceof LabOpsClientError
                      ? exportsQuery.error.requestId
                      : undefined,
                }
              : null
          }
          onRetry={() => void exportsQuery.refetch()}
          emptyTitle="No export jobs queued yet"
          emptyDescription="Queue your first CSV, PDF, or full JSON exit archive above."
          emptyIcon={<Archive className="size-5" aria-hidden="true" />}
          pagination={
            exportsQuery.data?.count !== undefined
              ? {
                  page,
                  pageSize,
                  totalCount: exportsQuery.data.count,
                  onPageChange: setPage,
                  onPageSizeChange: (nextSize) => {
                    setPageSize(nextSize);
                    setPage(1);
                  },
                }
              : undefined
          }
        />
      </PermissionGate>
    </div>
  );
}
