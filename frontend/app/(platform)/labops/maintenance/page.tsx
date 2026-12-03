"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Kanban, Plus, Search, Table2, Wrench } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { MaintenanceCreateDialog } from "@/components/labops/MaintenanceDialogs";
import {
  MaintenancePriorityBadge,
  MaintenanceTicketStatusBadge,
  formatLabopsTimestamp,
  formatPaiseCurrency,
} from "@/components/labops/StatusBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { ErrorState } from "@/components/shared/ErrorState";
import { StatCard } from "@/components/shared/StatCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  PaginationLimitExceededError,
  fetchAllPagesWithMeta,
  listMaintenanceTickets,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import {
  MaintenancePriority,
  MaintenanceTicketRecord,
  MaintenanceTicketStatus,
} from "@/lib/types/labops";

const KANBAN_GROUPS: {
  key: string;
  label: string;
  statuses: MaintenanceTicketStatus[];
}[] = [
  { key: "OPEN", label: "Open", statuses: ["OPEN"] },
  { key: "IN_REVIEW", label: "In Review", statuses: ["IN_REVIEW"] },
  { key: "ASSIGNED", label: "Assigned", statuses: ["ASSIGNED"] },
  { key: "IN_PROGRESS", label: "In Progress", statuses: ["IN_PROGRESS"] },
  { key: "WAITING_PARTS", label: "Waiting Parts", statuses: ["WAITING_PARTS"] },
  { key: "RESOLVED", label: "Resolved", statuses: ["RESOLVED"] },
  { key: "TERMINAL", label: "Closed / Cancelled", statuses: ["CLOSED", "CANCELLED"] },
];

function MaintenanceQueueContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);
  const canCreate = can("labops.maintenance.create") && !writeRestricted;
  const queryClient = useQueryClient();

  const paramAssetId = searchParams.get("asset_id") ?? "";
  const paramOpenNew = searchParams.get("new") === "1";

  const [viewMode, setViewMode] = useState<"table" | "kanban">("table");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [priorityFilter, setPriorityFilter] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [createOpen, setCreateOpen] = useState(false);
  const [queryDialogDismissed, setQueryDialogDismissed] = useState(false);

  const isCreateDialogOpen =
    createOpen || (paramOpenNew && canCreate && !queryDialogDismissed);

  const effectivePageSize = viewMode === "kanban" ? 100 : pageSize;
  const effectivePage = viewMode === "kanban" ? 1 : page;

  const ticketsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-maintenance-tickets", {
          page: effectivePage,
          pageSize: effectivePageSize,
          search,
          statusFilter,
          priorityFilter,
          asset_id: paramAssetId || undefined,
        })
      : ["idle", "labops-maintenance-tickets"],
    queryFn: async () => {
      if (viewMode !== "kanban") {
        return listMaintenanceTickets({
          page: effectivePage,
          page_size: effectivePageSize,
          search: search || undefined,
          status: statusFilter || undefined,
          priority: priorityFilter || undefined,
          asset_id: paramAssetId || undefined,
        });
      }
      const { results, count } = await fetchAllPagesWithMeta((p) =>
        listMaintenanceTickets({
          page: p,
          page_size: 100,
          search: search || undefined,
          status: statusFilter || undefined,
          priority: priorityFilter || undefined,
          asset_id: paramAssetId || undefined,
        })
      );
      return {
        count,
        next: null,
        previous: null,
        results,
      };
    },
    enabled: Boolean(tenantId),
  });

  const rows = ticketsQuery.data?.results ?? [];
  const totalCount = ticketsQuery.data?.count ?? rows.length;
  const openCount = rows.filter(
    (t) => t.status === "OPEN" || t.status === "IN_REVIEW"
  ).length;
  const activeCount = rows.filter(
    (t) =>
      t.status === "ASSIGNED" ||
      t.status === "IN_PROGRESS" ||
      t.status === "WAITING_PARTS"
  ).length;
  const resolvedCount = rows.filter((t) => t.status === "RESOLVED").length;
  const totalSpendPaise = rows.reduce((acc, t) => acc + t.total_repair_cost_paise, 0);

  const columns: DataTableColumn<MaintenanceTicketRecord>[] = [
    {
      id: "ticket",
      header: "Ticket",
      cell: (t) => (
        <div>
          <Link
            href={`/labops/maintenance/${t.id}`}
            className="font-mono text-[13px] font-semibold text-[var(--primary)] hover:underline"
          >
            {t.ticket_number}
          </Link>
          <p className="mt-0.5 max-w-[260px] truncate text-[13px] font-medium text-[var(--foreground)]">
            {t.title}
          </p>
        </div>
      ),
    },
    {
      id: "asset",
      header: "Equipment",
      cell: (t) => (
        <div>
          <Link
            href={`/labops/assets/${t.asset_id}`}
            className="text-[13px] font-medium text-[var(--foreground)] hover:text-[var(--primary)] hover:underline"
          >
            {t.asset_code} — {t.asset_name}
          </Link>
          <p className="text-[12px] text-[var(--muted-foreground)]">
            {t.laboratory_code} — {t.laboratory_name}
          </p>
        </div>
      ),
    },
    {
      id: "priority",
      header: "Priority",
      cell: (t) => <MaintenancePriorityBadge priority={t.priority} />,
    },
    {
      id: "status",
      header: "Status",
      cell: (t) => <MaintenanceTicketStatusBadge status={t.status} />,
    },
    {
      id: "assignee",
      header: "Technician",
      cell: (t) => (
        <span className="text-[13px] text-[var(--foreground)]">
          {t.current_technician_name || "Unassigned"}
        </span>
      ),
    },
    {
      id: "cost",
      header: "Repair Cost / Logs",
      align: "right",
      cell: (t) => (
        <div className="tabular-nums">
          <div className="text-[13px] font-medium text-[var(--foreground)]">
            {formatPaiseCurrency(t.total_repair_cost_paise)}
          </div>
          <div className="text-[11px] text-[var(--muted-foreground)]">
            {t.records_count} {t.records_count === 1 ? "log" : "logs"} ·{" "}
            {t.attachments_count} files
          </div>
        </div>
      ),
    },
    {
      id: "reported",
      header: "Reported",
      cell: (t) => (
        <div className="text-[12px] text-[var(--muted-foreground)]">
          <div>{formatLabopsTimestamp(t.reported_at)}</div>
          <div className="truncate">{t.reported_by_name}</div>
        </div>
      ),
    },
    {
      id: "action",
      header: "Workbench",
      align: "right",
      cell: (t) => (
        <Link
          href={`/labops/maintenance/${t.id}`}
          className="inline-flex h-8 items-center rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-2.5 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
        >
          Open
        </Link>
      ),
    },
  ];

  const errObj =
    ticketsQuery.error instanceof LabOpsClientError
      ? {
          message: ticketsQuery.error.message,
          requestId: ticketsQuery.error.requestId,
        }
      : ticketsQuery.error instanceof PaginationLimitExceededError
        ? { message: ticketsQuery.error.message }
        : ticketsQuery.error
          ? { message: "Unable to load maintenance queue." }
          : null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
            Corrective Maintenance Queue
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Asset-linked fault reports, triage, technician assignments, repair expenses,
            and outage booking impact tracking.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div
            role="group"
            aria-label="Maintenance queue view mode"
            className="inline-flex rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] p-0.5"
          >
            <button
              type="button"
              aria-pressed={viewMode === "table"}
              onClick={() => setViewMode("table")}
              className={`inline-flex items-center gap-1.5 rounded-[var(--radius-sm)] px-3 py-1.5 text-[13px] font-medium transition-colors ${
                viewMode === "table"
                  ? "bg-[var(--primary)] text-[var(--primary-foreground)]"
                  : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
              }`}
            >
              <Table2 className="size-4" aria-hidden="true" />
              <span>Table</span>
            </button>
            <button
              type="button"
              aria-pressed={viewMode === "kanban"}
              onClick={() => setViewMode("kanban")}
              className={`inline-flex items-center gap-1.5 rounded-[var(--radius-sm)] px-3 py-1.5 text-[13px] font-medium transition-colors ${
                viewMode === "kanban"
                  ? "bg-[var(--primary)] text-[var(--primary-foreground)]"
                  : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
              }`}
            >
              <Kanban className="size-4" aria-hidden="true" />
              <span>Kanban</span>
            </button>
          </div>
          {canCreate ? (
            <Button type="button" onClick={() => setCreateOpen(true)}>
              <Plus className="size-4" aria-hidden="true" />
              <span>Report Maintenance</span>
            </Button>
          ) : null}
        </div>
      </div>

      {paramAssetId ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 px-3 py-2 text-[13px]">
          <span>
            Filtered to specific equipment asset (<code>{paramAssetId}</code>).
          </span>
          <Link
            href="/labops/maintenance"
            className="font-medium text-[var(--primary)] hover:underline"
          >
            Clear asset filter
          </Link>
        </div>
      ) : null}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Open / In Review"
          value={openCount}
          helperText="Awaiting triage or technician dispatch"
          isLoading={ticketsQuery.isLoading}
        />
        <StatCard
          label="In Progress / Waiting Parts"
          value={activeCount}
          helperText="Active repairs on visible page"
          isLoading={ticketsQuery.isLoading}
        />
        <StatCard
          label="Resolved (Pending Close)"
          value={resolvedCount}
          helperText="Ready for manager verification"
          isLoading={ticketsQuery.isLoading}
        />
        <StatCard
          label="Repair Spend (Visible)"
          value={formatPaiseCurrency(totalSpendPaise)}
          helperText={`Showing ${rows.length} of ${totalCount} scoped tickets`}
          isLoading={ticketsQuery.isLoading}
        />
      </div>

      <div className="grid gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4 sm:grid-cols-4">
        <div className="relative sm:col-span-2">
          <Search
            className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
            aria-hidden="true"
          />
          <Input
            aria-label="Search maintenance tickets"
            placeholder="Search by ticket number, title, asset code, or name..."
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(1);
            }}
            className="pl-9"
          />
        </div>
        <Select
          aria-label="Filter by ticket status"
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value);
            setPage(1);
          }}
        >
          <option value="">All Ticket Statuses</option>
          {(
            [
              "OPEN",
              "IN_REVIEW",
              "ASSIGNED",
              "IN_PROGRESS",
              "WAITING_PARTS",
              "RESOLVED",
              "CLOSED",
              "CANCELLED",
            ] as MaintenanceTicketStatus[]
          ).map((s) => (
            <option key={s} value={s}>
              {s.replace("_", " ")}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Filter by ticket priority"
          value={priorityFilter}
          onChange={(e) => {
            setPriorityFilter(e.target.value as MaintenancePriority | "");
            setPage(1);
          }}
        >
          <option value="">All Priorities</option>
          <option value="CRITICAL">Critical</option>
          <option value="HIGH">High</option>
          <option value="MEDIUM">Medium</option>
          <option value="LOW">Low</option>
        </Select>
      </div>

      {viewMode === "table" ? (
        <DataTable
          columns={columns}
          rows={rows}
          getRowKey={(row) => row.id}
          isLoading={ticketsQuery.isLoading}
          error={errObj}
          onRetry={() => void ticketsQuery.refetch()}
          emptyTitle="No maintenance tickets match these filters"
          emptyDescription="Report a corrective fault on an equipment asset or broaden your status filter."
          emptyIcon={<Wrench className="size-6" aria-hidden="true" />}
          pagination={{
            page,
            pageSize,
            totalCount,
            onPageChange: setPage,
            onPageSizeChange: (nextSize) => {
              setPageSize(nextSize);
              setPage(1);
            },
          }}
        />
      ) : errObj ? (
        <ErrorState
          title="Unable to load maintenance Kanban board"
          message={errObj.message}
          requestId={errObj.requestId}
          onRetry={() => void ticketsQuery.refetch()}
        />
      ) : (
        <div
          aria-label="Maintenance Kanban board"
          className="grid gap-4 overflow-x-auto pb-2 md:grid-cols-3 xl:grid-cols-6"
        >
          {KANBAN_GROUPS.map((col) => {
            const colItems = rows.filter((t) => col.statuses.includes(t.status));
            return (
              <div
                key={col.key}
                className="flex min-w-[230px] flex-col rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--muted)]/40 p-3"
              >
                <div className="mb-3 flex items-center justify-between gap-2">
                  <h2 className="text-[13px] font-semibold text-[var(--foreground)]">
                    {col.label}
                  </h2>
                  <Badge variant="outline" className="tabular-nums">
                    {colItems.length}
                  </Badge>
                </div>
                <div className="space-y-2.5">
                  {colItems.length === 0 ? (
                    <p className="rounded-[var(--radius-md)] border border-dashed border-[var(--border)] px-3 py-6 text-center text-[12px] text-[var(--muted-foreground)]">
                      No tickets
                    </p>
                  ) : (
                    colItems.map((ticket) => (
                      <Card
                        key={ticket.id}
                        className="border-[var(--border)] bg-[var(--card)] transition-shadow hover:shadow-sm"
                      >
                        <CardContent className="space-y-2 p-3">
                          <div className="flex items-center justify-between gap-2">
                            <Link
                              href={`/labops/maintenance/${ticket.id}`}
                              className="font-mono text-[12px] font-semibold text-[var(--primary)] hover:underline"
                            >
                              {ticket.ticket_number}
                            </Link>
                            <MaintenancePriorityBadge priority={ticket.priority} />
                          </div>
                          <Link
                            href={`/labops/maintenance/${ticket.id}`}
                            className="block text-[13px] font-medium leading-snug text-[var(--foreground)] hover:text-[var(--primary)]"
                          >
                            {ticket.title}
                          </Link>
                          <p className="text-[12px] text-[var(--muted-foreground)]">
                            {ticket.asset_code} · {ticket.laboratory_code}
                          </p>
                          <div className="flex items-center justify-between border-t border-[var(--border)] pt-2 text-[11px] text-[var(--muted-foreground)]">
                            <span className="truncate">
                              {ticket.current_technician_name || "Unassigned"}
                            </span>
                            <span className="shrink-0 font-medium tabular-nums text-[var(--foreground)]">
                              {formatPaiseCurrency(ticket.total_repair_cost_paise)}
                            </span>
                          </div>
                        </CardContent>
                      </Card>
                    ))
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      <MaintenanceCreateDialog
        open={isCreateDialogOpen}
        onClose={() => {
          setCreateOpen(false);
          setQueryDialogDismissed(true);
        }}
        defaultAssetId={paramAssetId}
        onCreated={(res) => {
          void queryClient.invalidateQueries({
            queryKey: tenantQueryKey(tenantId, "labops-maintenance-tickets"),
          });
          router.push(`/labops/maintenance/${res.ticket.id}`);
        }}
      />
    </div>
  );
}

export default function MaintenanceQueuePage() {
  return (
    <Suspense
      fallback={
        <div className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-6 text-[13px] text-[var(--muted-foreground)]">
          Loading maintenance queue...
        </div>
      }
    >
      <MaintenanceQueueContent />
    </Suspense>
  );
}
