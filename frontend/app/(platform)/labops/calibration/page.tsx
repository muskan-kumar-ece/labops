"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Building2,
  ClipboardCheck,
  Download,
  Edit3,
  Info,
  Plus,
  Search,
  Trash2,
} from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import {
  CalibrationProviderDialog,
  CalibrationRecordDialog,
} from "@/components/labops/CalibrationDialogs";
import {
  CalibrationDueBadge,
  CalibrationResultBadge,
  formatLabopsTimestamp,
  formatPaiseCurrency,
} from "@/components/labops/StatusBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ConfirmDialog } from "@/components/shared/ConfirmDialog";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { ErrorState } from "@/components/shared/ErrorState";
import { StatCard } from "@/components/shared/StatCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Tabs } from "@/components/ui/tabs";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  PaginationLimitExceededError,
  deleteCalibrationProvider,
  fetchAllPages,
  getCalibrationAlerts,
  getCalibrationCertificateDownloadUrl,
  listCalibrationProviders,
  listCalibrationRecords,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import {
  CalibrationProviderRecord,
  CalibrationRecordItem,
  CalibrationResult,
} from "@/lib/types/labops";

function CalibrationContent() {
  const searchParams = useSearchParams();
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);
  const canManage = can("labops.calibration.manage") && !writeRestricted;
  const queryClient = useQueryClient();

  const paramAssetId = searchParams.get("asset_id") ?? "";

  const [activeTab, setActiveTab] = useState<"alerts" | "history" | "providers">(
    paramAssetId ? "history" : "alerts"
  );
  const [windowDays, setWindowDays] = useState(30);
  const [alertSearch, setAlertSearch] = useState("");

  const [historySearch, setHistorySearch] = useState("");
  const [resultFilter, setResultFilter] = useState<CalibrationResult | "">("");
  const [latestOnly, setLatestOnly] = useState(false);
  const [historyPage, setHistoryPage] = useState(1);
  const [historyPageSize, setHistoryPageSize] = useState(25);

  const [providerSearch, setProviderSearch] = useState("");
  const [providerPage, setProviderPage] = useState(1);
  const [providerPageSize, setProviderPageSize] = useState(25);

  const [recordDialogOpen, setRecordDialogOpen] = useState(false);
  const [rowDefaultAssetId, setRowDefaultAssetId] = useState<string | null>(null);
  const [providerDialogOpen, setProviderDialogOpen] = useState(false);
  const [editingProvider, setEditingProvider] =
    useState<CalibrationProviderRecord | null>(null);
  const [deletingProvider, setDeletingProvider] =
    useState<CalibrationProviderRecord | null>(null);

  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<{
    message: string;
    requestId?: string;
  } | null>(null);

  const alertsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-calibration-alerts", {
          windowDays,
          asset_id: paramAssetId || undefined,
          alertSearch,
        })
      : ["idle", "labops-calibration-alerts"],
    queryFn: () =>
      getCalibrationAlerts({
        window_days: windowDays,
        include_overdue: true,
        include_failed: true,
        asset_id: paramAssetId || undefined,
        search: alertSearch || undefined,
      }),
    enabled: Boolean(tenantId),
  });

  const historyQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-calibration-history", {
          page: historyPage,
          pageSize: historyPageSize,
          asset_id: paramAssetId || undefined,
          resultFilter,
          latestOnly,
          historySearch,
        })
      : ["idle", "labops-calibration-history"],
    queryFn: () =>
      listCalibrationRecords({
        page: historyPage,
        page_size: historyPageSize,
        asset_id: paramAssetId || undefined,
        result: resultFilter || undefined,
        is_latest: latestOnly ? true : undefined,
        search: historySearch || undefined,
      }),
    enabled: Boolean(tenantId),
  });

  const providersQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-calibration-providers", {
          page: providerPage,
          pageSize: providerPageSize,
          providerSearch,
        })
      : ["idle", "labops-calibration-providers"],
    queryFn: () =>
      listCalibrationProviders({
        page: providerPage,
        page_size: providerPageSize,
        search: providerSearch || undefined,
      }),
    enabled: Boolean(tenantId),
  });

  const allProvidersQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-calibration-providers-all")
      : ["idle", "labops-calibration-providers-all"],
    queryFn: () =>
      fetchAllPages((page) => listCalibrationProviders({ page, page_size: 100 })),
    enabled: Boolean(tenantId),
  });

  const providers = providersQuery.data?.results ?? [];
  const providersTotal = providersQuery.data?.count ?? providers.length;
  const allProviders =
    allProvidersQuery.data ?? (allProvidersQuery.isError ? [] : providers);
  const allProvidersError =
    allProvidersQuery.error instanceof LabOpsClientError
      ? {
          message: allProvidersQuery.error.message,
          requestId: allProvidersQuery.error.requestId,
        }
      : allProvidersQuery.error instanceof PaginationLimitExceededError
        ? { message: allProvidersQuery.error.message }
        : allProvidersQuery.error
          ? { message: "Unable to load full calibration provider catalog." }
          : null;
  const alertsData = alertsQuery.data;
  const alertRows = alertsData?.results ?? [];
  const historyRows = historyQuery.data?.results ?? [];
  const historyTotal = historyQuery.data?.count ?? historyRows.length;

  function refreshCalibration(msg?: string) {
    if (msg) {
      setNotice(msg);
    }
    setActionError(null);
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-calibration-alerts"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-calibration-history"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-calibration-providers"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-calibration-providers-all"),
    });
  }

  const deleteProviderMutation = useMutation({
    mutationFn: (providerId: string) => deleteCalibrationProvider(providerId),
    onSuccess: () => {
      setDeletingProvider(null);
      refreshCalibration("Calibration provider deleted.");
    },
    onError: (err) => {
      setDeletingProvider(null);
      setActionError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to delete calibration provider." }
      );
    },
  });

  async function handleDownloadCertificate(calibrationId: string) {
    try {
      const res = await getCalibrationCertificateDownloadUrl(calibrationId);
      window.open(res.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setActionError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to issue calibration certificate download link." }
      );
    }
  }

  const recordColumns: DataTableColumn<CalibrationRecordItem>[] = [
    {
      id: "asset",
      header: "Equipment",
      cell: (r) => (
        <div>
          <Link
            href={`/labops/assets/${r.asset_id}`}
            className="text-[13px] font-medium text-[var(--primary)] hover:underline"
          >
            {r.asset_code} — {r.asset_name}
          </Link>
          <p className="text-[12px] text-[var(--muted-foreground)]">
            {r.laboratory_name}
          </p>
        </div>
      ),
    },
    {
      id: "dates",
      header: "Calibration & Due",
      cell: (r) => (
        <div className="space-y-1 text-[12px] tabular-nums">
          <div>
            <strong>Calibrated:</strong> {r.calibrated_at}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <span>
              <strong>Due:</strong> {r.next_due_date ?? "Not set"}
            </span>
            <CalibrationDueBadge
              dueStatus={r.due_status}
              daysUntilDue={r.days_until_due}
            />
          </div>
        </div>
      ),
    },
    {
      id: "result",
      header: "Result",
      cell: (r) => (
        <div className="flex flex-wrap items-center gap-1.5">
          <CalibrationResultBadge result={r.result} />
          {r.is_latest ? <Badge variant="info">Latest</Badge> : null}
        </div>
      ),
    },
    {
      id: "provider",
      header: "Provider & Certificate",
      cell: (r) => (
        <div className="text-[12px]">
          <div className="font-medium text-[var(--foreground)]">
            {r.provider_name || "Internal / Self-Calibrated"}
          </div>
          <div className="font-mono text-[var(--muted-foreground)]">
            {r.certificate_number || "No certificate #"}
          </div>
        </div>
      ),
    },
    {
      id: "cost",
      header: "Cost",
      align: "right",
      cell: (r) => (
        <span className="tabular-nums text-[13px] font-medium text-[var(--foreground)]">
          {formatPaiseCurrency(r.cost_paise)}
        </span>
      ),
    },
    {
      id: "actions",
      header: "Certificate / Action",
      align: "right",
      cell: (r) => (
        <div className="flex items-center justify-end gap-2">
          {r.certificate_file_id ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => void handleDownloadCertificate(r.id)}
            >
              <Download className="size-4" aria-hidden="true" />
              <span>Certificate</span>
            </Button>
          ) : (
            <span className="text-[12px] text-[var(--muted-foreground)]">No file</span>
          )}
          {canManage ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => {
                setRowDefaultAssetId(r.asset_id);
                setRecordDialogOpen(true);
              }}
            >
              <Plus className="size-4" aria-hidden="true" />
              <span>Log New</span>
            </Button>
          ) : null}
        </div>
      ),
    },
  ];

  const providerColumns: DataTableColumn<CalibrationProviderRecord>[] = [
    {
      id: "name",
      header: "Provider",
      cell: (p) => (
        <div>
          <p className="text-[13px] font-medium text-[var(--foreground)]">{p.name}</p>
          <p className="text-[12px] text-[var(--muted-foreground)]">
            Added {formatLabopsTimestamp(p.created_at)}
          </p>
        </div>
      ),
    },
    {
      id: "accred",
      header: "Accreditation Ref",
      cell: (p) => (
        <span className="font-mono text-[12px] text-[var(--foreground)]">
          {p.accreditation_reference || "—"}
        </span>
      ),
    },
    {
      id: "contact",
      header: "Contact Details",
      cell: (p) => (
        <div className="text-[12px] text-[var(--muted-foreground)]">
          <div className="font-medium text-[var(--foreground)]">
            {p.contact_name || "—"}
          </div>
          <div>
            {[p.contact_email, p.contact_phone].filter(Boolean).join(" · ") || "—"}
          </div>
        </div>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (p) => (
        <Badge variant={p.is_active ? "success" : "neutral"}>
          {p.is_active ? "Active" : "Inactive"}
        </Badge>
      ),
    },
    {
      id: "actions",
      header: "Manage",
      align: "right",
      cell: (p) =>
        canManage ? (
          <div className="flex items-center justify-end gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => {
                setEditingProvider(p);
                setProviderDialogOpen(true);
              }}
            >
              <Edit3 className="size-4" aria-hidden="true" />
              <span>Edit</span>
            </Button>
            <Button
              type="button"
              size="sm"
              variant="destructive"
              onClick={() => setDeletingProvider(p)}
            >
              <Trash2 className="size-4" aria-hidden="true" />
              <span>Delete</span>
            </Button>
          </div>
        ) : (
          <span className="text-[12px] text-[var(--muted-foreground)]">Read-only</span>
        ),
    },
  ];

  const historyError =
    historyQuery.error instanceof LabOpsClientError
      ? {
          message: historyQuery.error.message,
          requestId: historyQuery.error.requestId,
        }
      : historyQuery.error
        ? { message: "Unable to load calibration history." }
        : null;

  const alertsError =
    alertsQuery.error instanceof LabOpsClientError
      ? {
          message: alertsQuery.error.message,
          requestId: alertsQuery.error.requestId,
        }
      : alertsQuery.error
        ? { message: "Unable to load calibration alerts." }
        : null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
            Calibration Compliance &amp; Providers
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Track instrument calibration certificates, upcoming 30-day / 7-day due
            windows, overdue equipment, and approved metrology providers.
          </p>
        </div>
        {canManage ? (
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                setEditingProvider(null);
                setProviderDialogOpen(true);
              }}
            >
              <Building2 className="size-4" aria-hidden="true" />
              <span>Add Provider</span>
            </Button>
            <Button
              type="button"
              onClick={() => {
                setRowDefaultAssetId(null);
                setRecordDialogOpen(true);
              }}
            >
              <Plus className="size-4" aria-hidden="true" />
              <span>Record Calibration</span>
            </Button>
          </div>
        ) : null}
      </div>

      <div
        role="note"
        className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 px-4 py-3 text-[12px] text-[var(--muted-foreground)]"
      >
        <Info className="mt-0.5 size-4 shrink-0 text-[var(--info)]" aria-hidden="true" />
        <span>
          <strong className="text-[var(--foreground)]">
            Operational Tracking Boundary:
          </strong>{" "}
          This module logs equipment calibration events, certificates, and due-date alerts
          for institutional laboratory governance; it does not grant or certify ISO/NABL
          laboratory accreditation.
        </span>
      </div>

      {notice ? (
        <div
          role="status"
          className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--success-subtle)] px-4 py-3 text-[13px] font-medium text-[var(--success)]"
        >
          {notice}
        </div>
      ) : null}

      {actionError ? (
        <ErrorState
          title="Calibration operation failed"
          message={actionError.message}
          requestId={actionError.requestId}
        />
      ) : null}

      {allProvidersError ? (
        <ErrorState
          title="Unable to load full calibration provider list"
          message={allProvidersError.message}
          requestId={allProvidersError.requestId}
          onRetry={() => void allProvidersQuery.refetch()}
        />
      ) : null}

      {paramAssetId ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 px-3 py-2 text-[13px]">
          <span>
            Alerts and calibration history filtered to specific equipment asset (
            <code>{paramAssetId}</code>).
          </span>
          <Link
            href="/labops/calibration"
            className="font-medium text-[var(--primary)] hover:underline"
          >
            Clear asset filter
          </Link>
        </div>
      ) : null}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Overdue Calibrations"
          value={alertsData?.overdue_count ?? 0}
          helperText="Latest calibration past next_due_date"
          isLoading={alertsQuery.isLoading}
        />
        <StatCard
          label={`Due Within ${windowDays} Days`}
          value={alertsData?.due_soon_count ?? 0}
          helperText="Upcoming automated Beat alert targets"
          isLoading={alertsQuery.isLoading}
        />
        <StatCard
          label="Failed Latest Checks"
          value={alertsData?.failed_count ?? 0}
          helperText="Requires inspection or maintenance"
          isLoading={alertsQuery.isLoading}
        />
        <StatCard
          label="Configured Providers"
          value={allProviders.filter((p) => p.is_active).length}
          helperText={`${allProviders.length} total providers`}
          isLoading={providersQuery.isLoading && allProvidersQuery.isLoading}
        />
      </div>

      <Tabs
        tabs={[
          {
            id: "alerts",
            label: "Due & Overdue Alerts",
            count: alertsData?.total_alerts ?? 0,
          },
          {
            id: "history",
            label: "Calibration History",
            count: historyTotal,
          },
          {
            id: "providers",
            label: "Calibration Providers",
            count: providersTotal,
          },
        ]}
        activeTab={activeTab}
        onChange={(id) => setActiveTab(id as "alerts" | "history" | "providers")}
      />

      {activeTab === "alerts" ? (
        <div className="space-y-4">
          <div className="grid gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4 sm:grid-cols-3">
            <div className="relative sm:col-span-2">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                aria-label="Search calibration alerts"
                placeholder="Search by asset code, asset name, or certificate number..."
                value={alertSearch}
                onChange={(e) => setAlertSearch(e.target.value)}
                className="pl-9"
              />
            </div>
            <Select
              aria-label="Alert lookahead window"
              value={String(windowDays)}
              onChange={(e) => setWindowDays(Number(e.target.value))}
            >
              <option value="7">Next 7 Days + Overdue</option>
              <option value="30">Next 30 Days + Overdue</option>
              <option value="60">Next 60 Days + Overdue</option>
              <option value="90">Next 90 Days + Overdue</option>
            </Select>
          </div>

          <DataTable
            columns={recordColumns}
            rows={alertRows}
            getRowKey={(row) => row.id}
            isLoading={alertsQuery.isLoading}
            error={alertsError}
            onRetry={() => void alertsQuery.refetch()}
            emptyTitle="All calibrated equipment is compliant"
            emptyDescription="No latest calibration records are overdue, failed, or approaching their due window."
            emptyIcon={<ClipboardCheck className="size-6" aria-hidden="true" />}
          />
        </div>
      ) : null}

      {activeTab === "history" ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/40 px-3 py-2 text-[12px] text-[var(--muted-foreground)]">
            <span>
              Append-only compliance ledger: historical calibration rows are read-only and
              enforced immutable in API, ORM, and PostgreSQL triggers.
            </span>
            {paramAssetId ? (
              <Link
                href="/labops/calibration"
                className="font-medium text-[var(--primary)] hover:underline"
              >
                Clear asset filter
              </Link>
            ) : null}
          </div>

          <div className="grid gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4 sm:grid-cols-4">
            <div className="relative sm:col-span-2">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                aria-label="Search calibration history"
                placeholder="Search by certificate #, asset code, or name..."
                value={historySearch}
                onChange={(e) => {
                  setHistorySearch(e.target.value);
                  setHistoryPage(1);
                }}
                className="pl-9"
              />
            </div>
            <Select
              aria-label="Filter by calibration result"
              value={resultFilter}
              onChange={(e) => {
                setResultFilter(e.target.value as CalibrationResult | "");
                setHistoryPage(1);
              }}
            >
              <option value="">All Results</option>
              <option value="PASS">Pass</option>
              <option value="CONDITIONAL">Conditional</option>
              <option value="FAIL">Fail</option>
              <option value="SCHEDULED">Scheduled</option>
            </Select>
            <label className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border)] px-3 text-[13px] text-[var(--foreground)]">
              <input
                type="checkbox"
                checked={latestOnly}
                onChange={(e) => {
                  setLatestOnly(e.target.checked);
                  setHistoryPage(1);
                }}
                className="size-4 rounded border-[var(--border)]"
              />
              <span>Latest Only</span>
            </label>
          </div>

          <DataTable
            columns={recordColumns}
            rows={historyRows}
            getRowKey={(row) => row.id}
            isLoading={historyQuery.isLoading}
            error={historyError}
            onRetry={() => void historyQuery.refetch()}
            emptyTitle="No calibration records found"
            emptyDescription="Record an instrument calibration event to establish verifiable due dates."
            pagination={{
              page: historyPage,
              pageSize: historyPageSize,
              totalCount: historyTotal,
              onPageChange: setHistoryPage,
              onPageSizeChange: (nextSize) => {
                setHistoryPageSize(nextSize);
                setHistoryPage(1);
              },
            }}
          />
        </div>
      ) : null}

      {activeTab === "providers" ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4">
            <div className="relative min-w-[240px] flex-1">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                aria-label="Search calibration providers"
                placeholder="Search by provider name, accreditation ref, or contact..."
                value={providerSearch}
                onChange={(e) => {
                  setProviderSearch(e.target.value);
                  setProviderPage(1);
                }}
                className="pl-9"
              />
            </div>
            {canManage ? (
              <Button
                type="button"
                onClick={() => {
                  setEditingProvider(null);
                  setProviderDialogOpen(true);
                }}
              >
                <Plus className="size-4" aria-hidden="true" />
                <span>Add Provider</span>
              </Button>
            ) : null}
          </div>

          <DataTable
            columns={providerColumns}
            rows={providers}
            getRowKey={(row) => row.id}
            isLoading={providersQuery.isLoading}
            emptyTitle="No calibration providers registered"
            emptyDescription="Add NABL/ISO metrology partners or internal calibration units."
            pagination={{
              page: providerPage,
              pageSize: providerPageSize,
              totalCount: providersTotal,
              onPageChange: setProviderPage,
              onPageSizeChange: (nextSize) => {
                setProviderPageSize(nextSize);
                setProviderPage(1);
              },
            }}
          />
        </div>
      ) : null}

      <CalibrationProviderDialog
        open={providerDialogOpen}
        onClose={() => {
          setProviderDialogOpen(false);
          setEditingProvider(null);
        }}
        provider={editingProvider}
        onSuccess={(saved) =>
          refreshCalibration(
            editingProvider
              ? `Updated calibration provider "${saved.name}".`
              : `Added calibration provider "${saved.name}".`
          )
        }
      />

      <CalibrationRecordDialog
        open={recordDialogOpen}
        onClose={() => {
          setRecordDialogOpen(false);
          setRowDefaultAssetId(null);
        }}
        defaultAssetId={rowDefaultAssetId ?? paramAssetId}
        providers={allProviders}
        providersError={allProvidersQuery.error}
        onSuccess={(rec) =>
          refreshCalibration(
            `Recorded ${rec.result} calibration for ${rec.asset_code || "asset"}.`
          )
        }
      />

      <ConfirmDialog
        open={Boolean(deletingProvider)}
        onClose={() => setDeletingProvider(null)}
        title={`Delete Provider "${deletingProvider?.name ?? ""}"`}
        description="Providers referenced by historical calibration records cannot be deleted and should be deactivated instead."
        confirmLabel="Delete Provider"
        confirmVariant="destructive"
        isPending={deleteProviderMutation.isPending}
        onConfirm={() => {
          if (deletingProvider) {
            return deleteProviderMutation
              .mutateAsync(deletingProvider.id)
              .then(() => undefined);
          }
        }}
      />
    </div>
  );
}

export default function CalibrationPage() {
  return (
    <Suspense
      fallback={
        <div className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-6 text-[13px] text-[var(--muted-foreground)]">
          Loading calibration compliance workbench...
        </div>
      }
    >
      <CalibrationContent />
    </Suspense>
  );
}
