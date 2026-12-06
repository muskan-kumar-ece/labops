"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Building2,
  Download,
  Edit3,
  FilePlus2,
  Plus,
  Receipt,
  Search,
  Trash2,
} from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { StockMovementDialog } from "@/components/labops/InventoryLedgerDialogs";
import {
  PurchaseInvoiceAttachDialog,
  PurchaseRecordDialog,
  SupplierDialog,
} from "@/components/labops/ProcurementDialogs";
import { formatPaiseCurrency } from "@/components/labops/StatusBadges";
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
  deleteSupplier,
  getPurchaseInvoiceDownloadUrl,
  listAssets,
  listConsumables,
  listInventoryLocations,
  listPurchaseRecords,
  listSuppliers,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import { PurchaseRecordItem, SupplierRecord } from "@/lib/types/labops";

type ProcurementTab = "purchases" | "suppliers";

function toErrorInfo(
  err: unknown,
  fallback: string
): { message: string; requestId?: string } | null {
  if (!err) return null;
  if (err instanceof LabOpsClientError) {
    return { message: err.message, requestId: err.requestId };
  }
  if (err instanceof PaginationLimitExceededError) {
    return { message: err.message };
  }
  return { message: fallback };
}

function SuppliersProcurementContent() {
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();
  const { auth, can, canAny } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);

  const canManage = can("labops.suppliers.manage") && !writeRestricted;
  const canViewPurchases = canAny("labops.suppliers.manage", "labops.inventory.view");
  const canViewSuppliers = canAny(
    "labops.suppliers.manage",
    "labops.assets.view",
    "labops.inventory.view"
  );

  const paramTab = searchParams.get("tab")?.trim();
  const defaultTab: ProcurementTab =
    paramTab === "suppliers" || !canViewPurchases ? "suppliers" : "purchases";

  const [activeTab, setActiveTab] = useState<ProcurementTab>(defaultTab);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<{
    message: string;
    requestId?: string;
  } | null>(null);

  // Purchases filters & pagination
  const [purchaseSearch, setPurchaseSearch] = useState("");
  const [purchaseSupplierFilter, setPurchaseSupplierFilter] = useState("");
  const [purchaseKindFilter, setPurchaseKindFilter] = useState<
    "" | "CONSUMABLE" | "ASSET"
  >("");
  const [purchaseDateFrom, setPurchaseDateFrom] = useState("");
  const [purchaseDateTo, setPurchaseDateTo] = useState("");
  const [purchasePage, setPurchasePage] = useState(1);
  const [purchasePageSize, setPurchasePageSize] = useState(25);

  // Suppliers filters & pagination
  const [supplierSearch, setSupplierSearch] = useState("");
  const [includeInactiveSuppliers, setIncludeInactiveSuppliers] = useState(false);
  const [supplierPage, setSupplierPage] = useState(1);
  const [supplierPageSize, setSupplierPageSize] = useState(25);

  // Dialog states
  const [supplierDialogOpen, setSupplierDialogOpen] = useState(false);
  const [editingSupplier, setEditingSupplier] = useState<SupplierRecord | null>(null);
  const [deletingSupplier, setDeletingSupplier] = useState<SupplierRecord | null>(null);
  const [purchaseDialogOpen, setPurchaseDialogOpen] = useState(false);
  const [attachingPurchase, setAttachingPurchase] = useState<PurchaseRecordItem | null>(
    null
  );
  const [receivingPurchase, setReceivingPurchase] = useState<PurchaseRecordItem | null>(
    null
  );
  const canReceiveStock =
    can("labops.inventory.transact") && canManage && !writeRestricted;

  // Catalog lists (bounded selector pages, lazy-loaded when dialogs open)
  const allSuppliersQuery = useQuery({
    queryKey: tenantQueryKey(tenantId, "labops-suppliers-all"),
    queryFn: () => listSuppliers({ page: 1, page_size: 100, include_inactive: true }),
    enabled: Boolean(tenantId) && canViewSuppliers,
  });

  const needsPoLineCatalogs = purchaseDialogOpen || Boolean(receivingPurchase);
  const allConsumablesQuery = useQuery({
    queryKey: tenantQueryKey(tenantId, "labops-inv-consumables-for-po"),
    queryFn: () => listConsumables({ page: 1, page_size: 100, is_active: true }),
    enabled: Boolean(tenantId) && canManage && needsPoLineCatalogs,
  });

  const allAssetsQuery = useQuery({
    queryKey: tenantQueryKey(tenantId, "labops-assets-for-po"),
    queryFn: () => listAssets({ page: 1, page_size: 100 }),
    enabled: Boolean(tenantId) && canManage && purchaseDialogOpen,
  });

  const allLocationsQuery = useQuery({
    queryKey: tenantQueryKey(tenantId, "labops-inv-locations-for-po"),
    queryFn: () => listInventoryLocations({ page: 1, page_size: 100, is_active: true }),
    enabled: Boolean(tenantId) && canManage && needsPoLineCatalogs,
  });

  // Tab queries
  const purchasesQuery = useQuery({
    queryKey: tenantQueryKey(tenantId, "labops-purchase-records", {
      search: purchaseSearch,
      supplierId: purchaseSupplierFilter,
      itemKind: purchaseKindFilter,
      dateFrom: purchaseDateFrom,
      dateTo: purchaseDateTo,
      page: purchasePage,
      pageSize: purchasePageSize,
    }),
    queryFn: () =>
      listPurchaseRecords({
        page: purchasePage,
        page_size: purchasePageSize,
        search: purchaseSearch.trim() || undefined,
        supplier_id: purchaseSupplierFilter || undefined,
        item_kind: purchaseKindFilter || undefined,
        date_from: purchaseDateFrom || undefined,
        date_to: purchaseDateTo || undefined,
      }),
    enabled: Boolean(tenantId) && canViewPurchases && activeTab === "purchases",
  });

  const suppliersQuery = useQuery({
    queryKey: tenantQueryKey(tenantId, "labops-suppliers-directory", {
      search: supplierSearch,
      includeInactive: includeInactiveSuppliers,
      page: supplierPage,
      pageSize: supplierPageSize,
    }),
    queryFn: () =>
      listSuppliers({
        page: supplierPage,
        page_size: supplierPageSize,
        search: supplierSearch.trim() || undefined,
        include_inactive: includeInactiveSuppliers ? true : undefined,
        is_active: includeInactiveSuppliers ? undefined : true,
      }),
    enabled: Boolean(tenantId) && canViewSuppliers && activeTab === "suppliers",
  });

  function refreshProcurement(msg?: string) {
    if (msg) {
      setNotice(msg);
    }
    setActionError(null);
    const keys = [
      "labops-suppliers-all",
      "labops-suppliers-directory",
      "labops-purchase-records",
      "labops-inv-consumables",
      "labops-inv-balances",
      "labops-inv-ledger",
      "labops-inv-unlinked-purchases",
    ];
    for (const k of keys) {
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, k),
      });
    }
  }

  const deleteSupplierMutation = useMutation({
    mutationFn: (id: string) => deleteSupplier(id),
    onSuccess: () => {
      setDeletingSupplier(null);
      refreshProcurement("Supplier deleted.");
    },
    onError: (err) => {
      setDeletingSupplier(null);
      setActionError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to delete supplier." }
      );
    },
  });

  async function handleDownloadInvoice(purchaseId: string) {
    try {
      const res = await getPurchaseInvoiceDownloadUrl(purchaseId);
      window.open(res.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setActionError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to generate invoice download link." }
      );
    }
  }

  if (!canViewSuppliers && !canViewPurchases) {
    return (
      <ErrorState
        title="Procurement access restricted"
        message="You do not have permission to view laboratory suppliers or purchase records."
      />
    );
  }

  const allSuppliers = allSuppliersQuery.data?.results ?? [];
  const totalSuppliers = allSuppliersQuery.data?.count ?? allSuppliers.length;
  const purchaseRows = purchasesQuery.data?.results ?? [];
  const purchasesTotal = purchasesQuery.data?.count ?? purchaseRows.length;
  const supplierRows = suppliersQuery.data?.results ?? [];
  const suppliersTotal = suppliersQuery.data?.count ?? supplierRows.length;

  const activeSupplierCount = allSuppliers.filter((s) => s.is_active).length;
  const attachedInvoiceCount = purchaseRows.filter((p) =>
    Boolean(p.invoice_file_id)
  ).length;

  const purchaseColumns: DataTableColumn<PurchaseRecordItem>[] = [
    {
      id: "date",
      header: "Purchase Date & Ref",
      cell: (row) => (
        <div>
          <p className="text-[13px] font-medium text-[var(--foreground)] tabular-nums">
            {row.purchase_date}
          </p>
          <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
            {row.invoice_reference || "No invoice ref"}
          </p>
        </div>
      ),
    },
    {
      id: "supplier",
      header: "Supplier",
      cell: (row) => (
        <div>
          <p className="text-[13px] font-medium text-[var(--foreground)]">
            {row.supplier_name}
          </p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            Logged by {row.recorded_by_name}
          </p>
        </div>
      ),
    },
    {
      id: "item",
      header: "Procured Item",
      cell: (row) => (
        <div className="space-y-1">
          <Badge variant={row.item_kind === "CONSUMABLE" ? "info" : "labops"}>
            {row.item_kind === "CONSUMABLE" ? "Consumable" : "Equipment"}
          </Badge>
          {row.consumable_id ? (
            <p className="text-[13px]">
              <Link
                href={`/labops/inventory?consumable_id=${row.consumable_id}&tab=ledger`}
                className="font-medium text-[var(--primary)] hover:underline"
              >
                <span className="font-mono text-[12px]">{row.consumable_sku}</span>{" "}
                &mdash; {row.consumable_name}
              </Link>
            </p>
          ) : row.asset_id ? (
            <p className="text-[13px]">
              <Link
                href={`/labops/assets/${row.asset_id}`}
                className="font-medium text-[var(--primary)] hover:underline"
              >
                <span className="font-mono text-[12px]">{row.asset_code}</span> &mdash;{" "}
                {row.asset_name}
              </Link>
            </p>
          ) : null}
        </div>
      ),
    },
    {
      id: "qty",
      header: "Quantity & Cost",
      align: "right",
      cell: (row) => (
        <div className="text-right tabular-nums">
          <p className="text-[13px] font-semibold text-[var(--foreground)]">
            {formatPaiseCurrency(row.total_cost_paise)}
          </p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            Qty: {row.quantity} {row.consumable_uom || "unit"}
          </p>
        </div>
      ),
    },
    {
      id: "receipt",
      header: "Stock Receipt",
      cell: (row) => {
        if (row.item_kind === "ASSET") {
          return <Badge variant="neutral">Equipment PO</Badge>;
        }
        const remaining = Number(
          row.remaining_quantity ?? (row.is_stock_received ? "0" : row.quantity)
        );
        const canReceiveMore = canReceiveStock && remaining > 0;
        const badge =
          row.receipt_status === "RECEIVED" || row.is_stock_received ? (
            <Badge variant="success">
              {row.linked_receipt_count > 1
                ? `Received (${row.linked_receipt_count} batches)`
                : `Received @ ${row.linked_location_code || "Store"}`}
            </Badge>
          ) : row.receipt_status === "PARTIALLY_RECEIVED" ? (
            <Badge variant="warning">
              Partial ({row.received_quantity}/{row.quantity})
            </Badge>
          ) : (
            <Badge variant="warning">Receipt Pending</Badge>
          );
        return (
          <div className="flex flex-wrap items-center gap-1.5">
            {badge}
            {canReceiveMore ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setReceivingPurchase(row)}
              >
                <span>
                  {row.receipt_status === "PARTIALLY_RECEIVED"
                    ? "Receive Remaining"
                    : "Receive Stock"}
                </span>
              </Button>
            ) : null}
          </div>
        );
      },
    },
    {
      id: "invoice",
      header: "Invoice Bill",
      align: "right",
      cell: (row) => (
        <div className="flex justify-end gap-1.5">
          {row.invoice_file_id ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => void handleDownloadInvoice(row.id)}
            >
              <Download className="size-3.5" aria-hidden="true" />
              <span>{row.invoice_filename || "Download Bill"}</span>
            </Button>
          ) : canManage ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => setAttachingPurchase(row)}
            >
              <FilePlus2 className="size-3.5" aria-hidden="true" />
              <span>Attach Bill</span>
            </Button>
          ) : (
            <span className="text-[12px] text-[var(--muted-foreground)]">No bill</span>
          )}
        </div>
      ),
    },
  ];

  const supplierColumns: DataTableColumn<SupplierRecord>[] = [
    {
      id: "name",
      header: "Supplier",
      cell: (row) => (
        <div>
          <p className="text-[13px] font-medium text-[var(--foreground)]">{row.name}</p>
          {row.address ? (
            <p className="line-clamp-1 text-[11px] text-[var(--muted-foreground)]">
              {row.address}
            </p>
          ) : null}
        </div>
      ),
    },
    {
      id: "gstin",
      header: "GSTIN",
      cell: (row) => (
        <span className="font-mono text-[12px] text-[var(--foreground)]">
          {row.gstin || "—"}
        </span>
      ),
    },
    {
      id: "contact",
      header: "Contact Details",
      cell: (row) => (
        <div className="text-[12px]">
          <p className="font-medium text-[var(--foreground)]">
            {row.contact_name || "—"}
          </p>
          <p className="text-[var(--muted-foreground)]">
            {[row.email, row.phone].filter(Boolean).join(" • ") || "No contact info"}
          </p>
        </div>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => (
        <Badge variant={row.is_active ? "success" : "neutral"}>
          {row.is_active ? "Active" : "Inactive"}
        </Badge>
      ),
    },
    {
      id: "actions",
      header: "Actions",
      align: "right",
      cell: (row) =>
        canManage ? (
          <div className="flex justify-end gap-1.5">
            <Button
              type="button"
              size="sm"
              variant="ghost"
              aria-label={`Edit supplier ${row.name}`}
              onClick={() => {
                setEditingSupplier(row);
                setSupplierDialogOpen(true);
              }}
            >
              <Edit3 className="size-3.5" aria-hidden="true" />
              <span>Edit</span>
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              aria-label={`Delete supplier ${row.name}`}
              onClick={() => setDeletingSupplier(row)}
            >
              <Trash2 className="size-3.5 text-[var(--destructive)]" aria-hidden="true" />
            </Button>
          </div>
        ) : null,
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
            Suppliers &amp; Purchase Records
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Maintain verified laboratory vendors, consumable and equipment purchase logs,
            private invoice documents, and linked stock receipts.
          </p>
        </div>

        {canManage ? (
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="outline"
              className="min-h-10"
              onClick={() => {
                setEditingSupplier(null);
                setSupplierDialogOpen(true);
              }}
            >
              <Building2 className="size-4" aria-hidden="true" />
              <span>Add Supplier</span>
            </Button>
            <Button
              type="button"
              className="min-h-10"
              onClick={() => setPurchaseDialogOpen(true)}
            >
              <Plus className="size-4" aria-hidden="true" />
              <span>Record Purchase</span>
            </Button>
          </div>
        ) : null}
      </div>

      {writeRestricted ? (
        <div
          role="note"
          className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--warning-subtle)] px-4 py-3 text-[12px] text-[var(--foreground)]"
        >
          <AlertTriangle
            className="mt-0.5 size-4 shrink-0 text-[var(--warning)]"
            aria-hidden="true"
          />
          <span>
            Subscription write restriction is active. Supplier edits, purchase logging,
            and invoice uploads are paused.
          </span>
        </div>
      ) : null}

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
          title="Procurement operation failed"
          message={actionError.message}
          requestId={actionError.requestId}
        />
      ) : null}

      <div className="grid gap-4 sm:grid-cols-3">
        <StatCard
          label="Active Suppliers"
          value={activeSupplierCount}
          helperText={`${totalSuppliers} total vendors`}
          isLoading={allSuppliersQuery.isLoading}
        />
        <StatCard
          label="Purchase Records"
          value={canViewPurchases ? purchasesTotal : 0}
          helperText={
            canViewPurchases
              ? "Consumable & equipment procurement"
              : "Requires inventory or procurement access"
          }
          isLoading={canViewPurchases ? purchasesQuery.isLoading : false}
        />
        <StatCard
          label="Attached Bills (Page)"
          value={canViewPurchases ? attachedInvoiceCount : 0}
          helperText="Verified private S3 documents"
          isLoading={canViewPurchases ? purchasesQuery.isLoading : false}
        />
      </div>

      <Tabs
        tabs={[
          ...(canViewPurchases
            ? [
                {
                  id: "purchases",
                  label: "Purchase History",
                  count: purchasesQuery.data?.count,
                },
              ]
            : []),
          {
            id: "suppliers",
            label: "Suppliers Directory",
            count:
              suppliersQuery.data?.count ??
              (allSuppliersQuery.data ? totalSuppliers : undefined),
          },
        ]}
        activeTab={activeTab}
        onChange={(id) => setActiveTab(id as ProcurementTab)}
      />

      {activeTab === "purchases" && canViewPurchases ? (
        <div className="space-y-4">
          <div className="grid gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4 sm:grid-cols-2 lg:grid-cols-5">
            <div className="relative lg:col-span-2">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                aria-label="Search purchase records"
                placeholder="Search invoice ref, supplier, SKU, or equipment..."
                value={purchaseSearch}
                onChange={(e) => {
                  setPurchaseSearch(e.target.value);
                  setPurchasePage(1);
                }}
                className="pl-9"
              />
            </div>

            <Select
              aria-label="Filter purchases by supplier"
              value={purchaseSupplierFilter}
              onChange={(e) => {
                setPurchaseSupplierFilter(e.target.value);
                setPurchasePage(1);
              }}
            >
              <option value="">All Suppliers</option>
              {allSuppliers.map((sup) => (
                <option key={sup.id} value={sup.id}>
                  {sup.name}
                </option>
              ))}
            </Select>

            <Select
              aria-label="Filter purchases by item type"
              value={purchaseKindFilter}
              onChange={(e) => {
                setPurchaseKindFilter(e.target.value as "" | "CONSUMABLE" | "ASSET");
                setPurchasePage(1);
              }}
            >
              <option value="">All Item Types</option>
              <option value="CONSUMABLE">Consumables</option>
              <option value="ASSET">Equipment Assets</option>
            </Select>

            <div className="grid grid-cols-2 gap-2">
              <Input
                type="date"
                aria-label="Purchases from date"
                value={purchaseDateFrom}
                onChange={(e) => {
                  setPurchaseDateFrom(e.target.value);
                  setPurchasePage(1);
                }}
              />
              <Input
                type="date"
                aria-label="Purchases to date"
                value={purchaseDateTo}
                onChange={(e) => {
                  setPurchaseDateTo(e.target.value);
                  setPurchasePage(1);
                }}
              />
            </div>
          </div>

          <DataTable
            columns={purchaseColumns}
            rows={purchaseRows}
            getRowKey={(row) => row.id}
            isLoading={purchasesQuery.isLoading}
            error={toErrorInfo(purchasesQuery.error, "Unable to load purchase history.")}
            onRetry={() => void purchasesQuery.refetch()}
            emptyTitle="No purchase records recorded"
            emptyDescription="Record supplier purchases for consumables or equipment assets and attach vendor invoices."
            emptyIcon={<Receipt className="size-6" aria-hidden="true" />}
            pagination={{
              page: purchasePage,
              pageSize: purchasePageSize,
              totalCount: purchasesTotal,
              onPageChange: setPurchasePage,
              onPageSizeChange: (next) => {
                setPurchasePageSize(next);
                setPurchasePage(1);
              },
            }}
          />
        </div>
      ) : null}

      {activeTab === "suppliers" ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4">
            <div className="relative min-w-[240px] flex-1">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                aria-label="Search suppliers"
                placeholder="Search by supplier name, GSTIN, contact person, or email..."
                value={supplierSearch}
                onChange={(e) => {
                  setSupplierSearch(e.target.value);
                  setSupplierPage(1);
                }}
                className="pl-9"
              />
            </div>

            <label className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border)] px-3 py-2 text-[13px]">
              <input
                type="checkbox"
                checked={includeInactiveSuppliers}
                onChange={(e) => {
                  setIncludeInactiveSuppliers(e.target.checked);
                  setSupplierPage(1);
                }}
                className="size-4 rounded border-[var(--border)]"
              />
              <span>Include Inactive</span>
            </label>
          </div>

          <DataTable
            columns={supplierColumns}
            rows={supplierRows}
            getRowKey={(row) => row.id}
            isLoading={suppliersQuery.isLoading}
            error={toErrorInfo(suppliersQuery.error, "Unable to load suppliers.")}
            onRetry={() => void suppliersQuery.refetch()}
            emptyTitle="No laboratory suppliers found"
            emptyDescription="Add approved vendors with GSTIN and contact details for purchase logging and asset tracking."
            emptyIcon={<Building2 className="size-6" aria-hidden="true" />}
            pagination={{
              page: supplierPage,
              pageSize: supplierPageSize,
              totalCount: suppliersTotal,
              onPageChange: setSupplierPage,
              onPageSizeChange: (next) => {
                setSupplierPageSize(next);
                setSupplierPage(1);
              },
            }}
          />
        </div>
      ) : null}

      <SupplierDialog
        open={supplierDialogOpen}
        onClose={() => {
          setSupplierDialogOpen(false);
          setEditingSupplier(null);
        }}
        supplier={editingSupplier}
        onSuccess={(saved) => refreshProcurement(`Saved supplier ${saved.name}.`)}
      />

      <PurchaseRecordDialog
        open={purchaseDialogOpen}
        onClose={() => setPurchaseDialogOpen(false)}
        suppliers={allSuppliers}
        consumables={allConsumablesQuery.data?.results ?? []}
        assets={allAssetsQuery.data?.results ?? []}
        locations={allLocationsQuery.data?.results ?? []}
        onSuccess={(saved) =>
          refreshProcurement(
            `Recorded purchase ${saved.invoice_reference || saved.id.slice(0, 8)} (${formatPaiseCurrency(saved.total_cost_paise)}).`
          )
        }
      />

      <StockMovementDialog
        open={Boolean(receivingPurchase)}
        onClose={() => setReceivingPurchase(null)}
        consumables={allConsumablesQuery.data?.results ?? []}
        locations={allLocationsQuery.data?.results ?? []}
        defaultConsumableId={receivingPurchase?.consumable_id ?? undefined}
        defaultType="RECEIPT"
        defaultPurchaseRecordId={receivingPurchase?.id}
        defaultRemainingQuantity={
          receivingPurchase?.remaining_quantity ?? receivingPurchase?.quantity
        }
        onSuccess={(tx) =>
          refreshProcurement(
            `Received ${tx.delta_quantity} ${tx.unit_of_measure} of ${tx.consumable_sku} into ${tx.location_code}.`
          )
        }
      />

      <PurchaseInvoiceAttachDialog
        key={attachingPurchase?.id ?? "attach-invoice"}
        open={Boolean(attachingPurchase)}
        onClose={() => setAttachingPurchase(null)}
        purchase={attachingPurchase}
        onSuccess={(updated) =>
          refreshProcurement(
            `Attached verified bill to purchase ${updated.invoice_reference || updated.id.slice(0, 8)}.`
          )
        }
      />

      <ConfirmDialog
        open={Boolean(deletingSupplier)}
        onClose={() => setDeletingSupplier(null)}
        title={`Delete Supplier "${deletingSupplier?.name ?? ""}"`}
        description="Suppliers referenced by purchase records or equipment assets cannot be deleted and should be deactivated instead."
        confirmLabel="Delete Supplier"
        confirmVariant="destructive"
        isPending={deleteSupplierMutation.isPending}
        onConfirm={() => {
          if (deletingSupplier) {
            return deleteSupplierMutation
              .mutateAsync(deletingSupplier.id)
              .then(() => undefined);
          }
        }}
      />
    </div>
  );
}

export default function SuppliersPage() {
  return (
    <Suspense
      fallback={
        <div className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-6 text-[13px] text-[var(--muted-foreground)]">
          Loading suppliers and purchase ledger...
        </div>
      }
    >
      <SuppliersProcurementContent />
    </Suspense>
  );
}
