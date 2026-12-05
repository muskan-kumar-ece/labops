"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, CalendarDays, Cpu, Edit3, Plus } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { AssetFormDialog } from "@/components/labops/AssetFormDialog";
import { LaboratoryFormDialog } from "@/components/labops/LaboratoryFormDialog";
import {
  AssetConditionBadge,
  AssetStatusBadge,
  LaboratoryStatusBadge,
  formatLabopsTimestamp,
} from "@/components/labops/StatusBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { LabOpsClientError } from "@/lib/api/errors";
import { getLaboratory, listAssets } from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import { AssetRecord } from "@/lib/types/labops";

export default function LaboratoryDetailPage() {
  const params = useParams<{ id: string }>();
  const labId = params.id;
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();

  const canManageLab = can("labops.laboratories.manage");
  const canCreateAsset = can("labops.assets.create");

  const [editOpen, setEditOpen] = useState(false);
  const [newAssetOpen, setNewAssetOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const labQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-lab-detail", labId)
      : ["idle", "labops-lab-detail"],
    queryFn: () => getLaboratory(labId),
    enabled: Boolean(tenantId && labId),
  });

  const assetsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-lab-assets", labId)
      : ["idle", "labops-lab-assets"],
    queryFn: () => listAssets({ laboratory_id: labId, page_size: 50 }),
    enabled: Boolean(tenantId && labId),
  });

  if (labQuery.error) {
    const err = labQuery.error;
    return (
      <div className="space-y-4">
        <Link
          href="/labops/laboratories"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          <span>Back to Laboratories</span>
        </Link>
        <ErrorState
          title="Unable to load laboratory"
          message={
            err instanceof LabOpsClientError ? err.message : "Laboratory unavailable."
          }
          requestId={err instanceof LabOpsClientError ? err.requestId : undefined}
          onRetry={() => void labQuery.refetch()}
        />
      </div>
    );
  }

  const lab = labQuery.data;
  const assetColumns: DataTableColumn<AssetRecord>[] = [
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
    { id: "name", header: "Asset Name", cell: (row) => row.name },
    {
      id: "category",
      header: "Category",
      cell: (row) => row.category_name || "—",
    },
    {
      id: "condition",
      header: "Condition",
      cell: (row) => <AssetConditionBadge condition={row.condition} />,
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => <AssetStatusBadge status={row.operational_status} />,
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Link
            href="/labops/laboratories"
            className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
          >
            <ArrowLeft className="size-4" aria-hidden="true" />
            <span>All Laboratories</span>
          </Link>
          <div className="mt-2 flex flex-wrap items-center gap-2.5">
            <h1 className="text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
              {lab ? `${lab.code} — ${lab.name}` : "Loading laboratory..."}
            </h1>
            {lab ? <LaboratoryStatusBadge status={lab.status} /> : null}
          </div>
          {lab ? (
            <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
              {lab.campus_name || lab.campus_id} ·{" "}
              {lab.department_name || lab.department_id} · {lab.laboratory_type_name}
            </p>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {lab &&
          lab.status === "ACTIVE" &&
          lab.is_bookable &&
          can("labops.bookings.request") ? (
            <Link
              href={`/labops/bookings?new=1&resource_type=LABORATORY&laboratory_id=${lab.id}`}
              className="inline-flex h-10 items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3.5 text-[13px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
            >
              <CalendarDays className="size-4" aria-hidden="true" />
              <span>Book Laboratory</span>
            </Link>
          ) : null}
          {canManageLab && lab ? (
            <Button type="button" variant="outline" onClick={() => setEditOpen(true)}>
              <Edit3 className="size-4" aria-hidden="true" />
              <span>Edit Laboratory</span>
            </Button>
          ) : null}
          {canCreateAsset && lab && lab.status !== "INACTIVE" ? (
            <Button type="button" onClick={() => setNewAssetOpen(true)}>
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

      {lab ? (
        <Card>
          <CardHeader>
            <CardTitle className="text-[15px]">Laboratory Configuration</CardTitle>
          </CardHeader>
          <CardContent className="grid gap-4 text-[13px] sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <p className="text-[var(--muted-foreground)]">Room / Location</p>
              <p className="mt-0.5 font-medium">{lab.room_number || "Not specified"}</p>
            </div>
            <div>
              <p className="text-[var(--muted-foreground)]">Bench Capacity</p>
              <p className="mt-0.5 font-medium tabular-nums">{lab.capacity}</p>
            </div>
            <div>
              <p className="text-[var(--muted-foreground)]">Booking Policy</p>
              <div className="mt-1 flex flex-wrap gap-1.5">
                <Badge variant={lab.is_bookable ? "success" : "neutral"}>
                  {lab.is_bookable ? "Room Bookable" : "Bookings Paused"}
                </Badge>
                <Badge variant={lab.lock_contained_assets ? "info" : "neutral"}>
                  {lab.lock_contained_assets ? "Locks Assets" : "No Asset Lock"}
                </Badge>
              </div>
            </div>
            <div>
              <p className="text-[var(--muted-foreground)]">Last Updated</p>
              <p className="mt-0.5 font-medium">
                {formatLabopsTimestamp(lab.updated_at)}
              </p>
            </div>
          </CardContent>
        </Card>
      ) : null}

      <div className="space-y-3">
        <h2 className="text-[16px] font-semibold text-[var(--foreground)]">
          Equipment Assigned to This Laboratory
        </h2>
        <DataTable
          columns={assetColumns}
          rows={assetsQuery.data?.results ?? []}
          getRowKey={(r) => r.id}
          isLoading={assetsQuery.isLoading}
          emptyTitle="No equipment registered here"
          emptyDescription="Register new assets inside this laboratory or transfer equipment in."
          emptyIcon={<Cpu className="size-6" aria-hidden="true" />}
        />
      </div>

      {editOpen && lab ? (
        <LaboratoryFormDialog
          key={lab.updated_at}
          open={editOpen}
          onClose={() => setEditOpen(false)}
          editing={lab}
          onRefreshStale={() => {
            setEditOpen(false);
            void labQuery.refetch();
          }}
          onSuccess={(impacted) => {
            setEditOpen(false);
            setNotice(
              impacted && impacted > 0
                ? `Laboratory updated. ${impacted} upcoming booking(s) flagged.`
                : "Laboratory updated successfully."
            );
            void queryClient.invalidateQueries({
              queryKey: tenantQueryKey(tenantId, "labops-lab-detail", labId),
            });
          }}
        />
      ) : null}

      {newAssetOpen && lab ? (
        <AssetFormDialog
          key="new-lab-asset"
          open={newAssetOpen}
          onClose={() => setNewAssetOpen(false)}
          editing={null}
          defaultLaboratoryId={lab.id}
          onSuccess={(created) => {
            setNewAssetOpen(false);
            setNotice(`Registered asset ${created.asset_code} (${created.name}).`);
            void queryClient.invalidateQueries({
              queryKey: tenantQueryKey(tenantId, "labops-lab-assets", labId),
            });
          }}
        />
      ) : null}
    </div>
  );
}
