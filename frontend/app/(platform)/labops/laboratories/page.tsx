"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Edit3, FlaskConical, Plus, Search } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { LaboratoryFormDialog } from "@/components/labops/LaboratoryFormDialog";
import { LaboratoryStatusBadge } from "@/components/labops/StatusBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { StatCard } from "@/components/shared/StatCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import { listLaboratories } from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import { LaboratoryRecord, LaboratoryStatus } from "@/lib/types/labops";

export default function LaboratoriesPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const canManage = can("labops.laboratories.manage");
  const queryClient = useQueryClient();

  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<"" | LaboratoryStatus>("");

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<LaboratoryRecord | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const labsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-labs", page, pageSize, search, statusFilter)
      : ["idle", "labops-labs"],
    queryFn: () =>
      listLaboratories({
        page,
        page_size: pageSize,
        search: search.trim() || undefined,
        status: statusFilter || undefined,
      }),
    enabled: Boolean(tenantId),
  });

  const rows = labsQuery.data?.results ?? [];
  const totalCount = labsQuery.data?.count ?? 0;
  const activeCount = rows.filter((r) => r.status === "ACTIVE").length;
  const maintCount = rows.filter((r) => r.status === "UNDER_MAINTENANCE").length;

  const queryError =
    labsQuery.error instanceof LabOpsClientError
      ? { message: labsQuery.error.message, requestId: labsQuery.error.requestId }
      : labsQuery.error
        ? { message: "Unable to load laboratories." }
        : null;

  const columns: DataTableColumn<LaboratoryRecord>[] = [
    {
      id: "code",
      header: "Lab Code",
      cell: (row) => (
        <Link
          href={`/labops/laboratories/${row.id}`}
          className="font-mono text-[13px] font-semibold text-[var(--primary)] hover:underline"
        >
          {row.code}
        </Link>
      ),
    },
    {
      id: "name",
      header: "Laboratory Name",
      cell: (row) => (
        <div>
          <Link
            href={`/labops/laboratories/${row.id}`}
            className="font-medium text-[var(--foreground)] hover:underline"
          >
            {row.name}
          </Link>
          <p className="text-[12px] text-[var(--muted-foreground)]">
            {row.campus_name || row.campus_id} /{" "}
            {row.department_name || row.department_id}
          </p>
        </div>
      ),
    },
    {
      id: "type",
      header: "Type",
      cell: (row) => row.laboratory_type_name || "—",
    },
    {
      id: "room",
      header: "Room",
      cell: (row) => row.room_number || "—",
    },
    {
      id: "assets",
      header: "Active Assets",
      align: "right",
      cell: (row) => <span className="tabular-nums">{row.active_asset_count}</span>,
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => <LaboratoryStatusBadge status={row.status} />,
    },
    ...(canManage
      ? [
          {
            id: "actions",
            header: "Actions",
            align: "right" as const,
            cell: (row: LaboratoryRecord) => (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  setEditing(row);
                  setModalOpen(true);
                }}
              >
                <Edit3 className="size-3.5" aria-hidden="true" />
                <span>Edit</span>
              </Button>
            ),
          },
        ]
      : []),
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Badge variant="labops">LabOps Workspace</Badge>
          <h1 className="mt-2 text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
            Laboratories Registry
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Scoped physical laboratories, seat capacities, booking availability, and asset
            containment locks.
          </p>
        </div>
        {canManage ? (
          <Button
            type="button"
            className="min-h-11"
            onClick={() => {
              setEditing(null);
              setModalOpen(true);
            }}
          >
            <Plus className="size-4" aria-hidden="true" />
            <span>Register Laboratory</span>
          </Button>
        ) : null}
      </div>

      {notice ? (
        <div
          role="status"
          className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--success-subtle)] px-4 py-3 text-[13px] font-medium text-[var(--success)]"
        >
          {notice}
        </div>
      ) : null}

      <div className="grid gap-4 sm:grid-cols-3">
        <StatCard
          label="Scoped Laboratories"
          value={totalCount}
          helperText="Filtered by your campus/department access"
          isLoading={labsQuery.isLoading}
        />
        <StatCard
          label="Active on Current Page"
          value={activeCount}
          helperText="Counted toward commercial max_laboratories"
          isLoading={labsQuery.isLoading}
        />
        <StatCard
          label="Under Maintenance"
          value={maintCount}
          helperText="Also counted in active quota pool"
          isLoading={labsQuery.isLoading}
        />
      </div>

      <div className="grid gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4 sm:grid-cols-3">
        <div className="relative sm:col-span-2">
          <Search
            className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
            aria-hidden="true"
          />
          <Input
            aria-label="Search laboratories"
            placeholder="Search by lab code, name, or room number..."
            className="pl-9"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(1);
            }}
          />
        </div>
        <Select
          aria-label="Filter laboratories by status"
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value as "" | LaboratoryStatus);
            setPage(1);
          }}
        >
          <option value="">All Statuses</option>
          <option value="ACTIVE">Active</option>
          <option value="UNDER_MAINTENANCE">Under Maintenance</option>
          <option value="INACTIVE">Inactive</option>
        </Select>
      </div>

      <DataTable
        columns={columns}
        rows={rows}
        getRowKey={(r) => r.id}
        isLoading={labsQuery.isLoading}
        error={queryError}
        onRetry={() => void labsQuery.refetch()}
        emptyTitle="No laboratories match filters"
        emptyDescription="Register a laboratory or broaden your search and status criteria."
        emptyIcon={<FlaskConical className="size-6" aria-hidden="true" />}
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

      {modalOpen ? (
        <LaboratoryFormDialog
          key={editing?.id ?? "new-lab"}
          open={modalOpen}
          onClose={() => setModalOpen(false)}
          editing={editing}
          onRefreshStale={() => {
            setModalOpen(false);
            void labsQuery.refetch();
          }}
          onSuccess={(impactedCount) => {
            setModalOpen(false);
            setNotice(
              impactedCount && impactedCount > 0
                ? `Laboratory saved. ${impactedCount} upcoming booking(s) flagged & requesters notified.`
                : "Laboratory saved successfully."
            );
            void queryClient.invalidateQueries({
              queryKey: tenantQueryKey(tenantId, "labops-labs"),
            });
          }}
        />
      ) : null}
    </div>
  );
}
