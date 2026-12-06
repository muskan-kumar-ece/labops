"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Cpu, Plus, QrCode, Search, Upload } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { AssetFormDialog } from "@/components/labops/AssetFormDialog";
import { AssetConditionBadge, AssetStatusBadge } from "@/components/labops/StatusBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { StatCard } from "@/components/shared/StatCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import { listAssets } from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import { AssetCondition, AssetOperationalStatus, AssetRecord } from "@/lib/types/labops";

export default function AssetsPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const canCreate = can("labops.assets.create");
  const queryClient = useQueryClient();

  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<"" | AssetOperationalStatus>("");
  const [conditionFilter, setConditionFilter] = useState<"" | AssetCondition>("");
  const [createOpen, setCreateOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const assetsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "labops-assets",
          page,
          pageSize,
          search,
          statusFilter,
          conditionFilter
        )
      : ["idle", "labops-assets"],
    queryFn: () =>
      listAssets({
        page,
        page_size: pageSize,
        search: search.trim() || undefined,
        operational_status: statusFilter || undefined,
        condition: conditionFilter || undefined,
      }),
    enabled: Boolean(tenantId),
  });

  const rows = assetsQuery.data?.results ?? [];
  const totalCount = assetsQuery.data?.count ?? 0;
  const activeCount = rows.filter((r) => r.operational_status === "ACTIVE").length;
  const retiredCount = rows.filter(
    (r) =>
      r.operational_status === "DECOMMISSIONED" || r.operational_status === "DISPOSED"
  ).length;

  const queryError =
    assetsQuery.error instanceof LabOpsClientError
      ? { message: assetsQuery.error.message, requestId: assetsQuery.error.requestId }
      : assetsQuery.error
        ? { message: "Unable to load asset registry." }
        : null;

  const columns: DataTableColumn<AssetRecord>[] = [
    {
      id: "code",
      header: "Asset Code",
      cell: (row) => (
        <Link
          href={`/labops/assets/${row.id}`}
          className="font-mono text-[13px] font-semibold text-[var(--primary)] hover:underline"
        >
          {row.asset_code}
        </Link>
      ),
    },
    {
      id: "name",
      header: "Equipment",
      cell: (row) => (
        <div>
          <Link
            href={`/labops/assets/${row.id}`}
            className="font-medium text-[var(--foreground)] hover:underline"
          >
            {row.name}
          </Link>
          <p className="text-[12px] text-[var(--muted-foreground)]">
            {row.category_name} · {row.laboratory_code}
          </p>
        </div>
      ),
    },
    {
      id: "serial",
      header: "Model / Serial",
      cell: (row) => (
        <span className="font-mono text-[12px] text-[var(--muted-foreground)]">
          {[row.model_number, row.serial_number].filter(Boolean).join(" / ") || "—"}
        </span>
      ),
    },
    {
      id: "condition",
      header: "Condition",
      cell: (row) => <AssetConditionBadge condition={row.condition} />,
    },
    {
      id: "status",
      header: "Lifecycle",
      cell: (row) => <AssetStatusBadge status={row.operational_status} />,
    },
    {
      id: "qr",
      header: "QR Identifier",
      cell: (row) => (
        <span className="font-mono text-[11px] text-[var(--muted-foreground)]">
          {row.qr_identifier}
        </span>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Badge variant="labops">Equipment Registry</Badge>
          <h1 className="mt-2 text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
            Equipment &amp; Capital Assets
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Track laboratory equipment lifecycle, opaque QR identifiers, custodians,
            transfers, and supporting manuals.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link
            href="/labops/assets/scan"
            className="inline-flex h-11 items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--card)] px-4 text-[14px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
          >
            <QrCode className="size-4" aria-hidden="true" />
            <span>Scan QR</span>
          </Link>
          {can("labops.assets.import") &&
          auth?.membership?.scope_level !== "OWNED_ONLY" ? (
            <Link
              href="/labops/assets/import"
              className="inline-flex h-11 items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--card)] px-4 text-[14px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
            >
              <Upload className="size-4" aria-hidden="true" />
              <span>Bulk Import</span>
            </Link>
          ) : null}
          {canCreate ? (
            <Button
              type="button"
              className="min-h-11"
              onClick={() => setCreateOpen(true)}
            >
              <Plus className="size-4" aria-hidden="true" />
              <span>Register Asset</span>
            </Button>
          ) : null}
        </div>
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
          label="Scoped Assets"
          value={totalCount}
          helperText="Filtered by your campus/department access"
          isLoading={assetsQuery.isLoading}
        />
        <StatCard
          label="Active on Current Page"
          value={activeCount}
          helperText="Operational equipment within active quota pool"
          isLoading={assetsQuery.isLoading}
        />
        <StatCard
          label="Retired on Page"
          value={retiredCount}
          helperText="DECOMMISSIONED / DISPOSED excluded from max_assets"
          isLoading={assetsQuery.isLoading}
        />
      </div>

      <div className="grid gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4 sm:grid-cols-4">
        <div className="relative sm:col-span-2">
          <Search
            className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
            aria-hidden="true"
          />
          <Input
            aria-label="Search assets"
            placeholder="Search by asset code, name, model, or serial..."
            className="pl-9"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(1);
            }}
          />
        </div>
        <Select
          aria-label="Filter by lifecycle status"
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value as "" | AssetOperationalStatus);
            setPage(1);
          }}
        >
          <option value="">All Statuses</option>
          <option value="ACTIVE">Active</option>
          <option value="UNDER_MAINTENANCE">Under Maintenance</option>
          <option value="INACTIVE">Inactive</option>
          <option value="DECOMMISSIONED">Decommissioned</option>
          <option value="DISPOSED">Disposed</option>
        </Select>
        <Select
          aria-label="Filter by condition"
          value={conditionFilter}
          onChange={(e) => {
            setConditionFilter(e.target.value as "" | AssetCondition);
            setPage(1);
          }}
        >
          <option value="">All Conditions</option>
          <option value="EXCELLENT">Excellent</option>
          <option value="GOOD">Good</option>
          <option value="FAIR">Fair</option>
          <option value="POOR">Poor</option>
          <option value="DAMAGED">Damaged</option>
        </Select>
      </div>

      <DataTable
        columns={columns}
        rows={rows}
        getRowKey={(r) => r.id}
        isLoading={assetsQuery.isLoading}
        error={queryError}
        onRetry={() => void assetsQuery.refetch()}
        emptyTitle="No equipment assets found"
        emptyDescription="Register a new asset or broaden active filter criteria."
        emptyIcon={<Cpu className="size-6" aria-hidden="true" />}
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

      {createOpen ? (
        <AssetFormDialog
          key="new-asset-registry"
          open={createOpen}
          onClose={() => setCreateOpen(false)}
          editing={null}
          onSuccess={(created) => {
            setCreateOpen(false);
            setNotice(
              `Registered ${created.asset_code} (${created.name}) with QR ${created.qr_identifier}.`
            );
            void queryClient.invalidateQueries({
              queryKey: tenantQueryKey(tenantId, "labops-assets"),
            });
          }}
        />
      ) : null}
    </div>
  );
}
