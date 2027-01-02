"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeftRight,
  Boxes,
  CheckCircle2,
  ClipboardEdit,
  Edit3,
  FolderTree,
  Info,
  MapPin,
  PackagePlus,
  Plus,
  Search,
  Trash2,
  XCircle,
} from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import {
  ConsumableDialog,
  InventoryCategoryDialog,
  InventoryLocationDialog,
} from "@/components/labops/InventoryCatalogDialogs";
import {
  StockAdjustmentDecisionDialog,
  StockAdjustmentRequestDialog,
  StockMovementDialog,
} from "@/components/labops/InventoryLedgerDialogs";
import {
  LowStockBadge,
  StockAdjustmentStatusBadge,
  StockTransactionTypeBadge,
  formatLabopsTimestamp,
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
  deleteInventoryCategory,
  deleteInventoryLocation,
  listConsumables,
  listInventoryBalances,
  listInventoryCategories,
  listInventoryLocations,
  listStockAdjustments,
  listStockTransactions,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import {
  ConsumableRecord,
  InventoryBalanceRecord,
  InventoryCategoryRecord,
  InventoryLocationRecord,
  P0PublicMovementType,
  StockAdjustmentRecord,
  StockAdjustmentStatus,
  StockTransactionRecord,
  StockTransactionType,
} from "@/lib/types/labops";

type InventoryTab =
  "consumables" | "balances" | "ledger" | "adjustments" | "locations" | "categories";

const VALID_TABS: InventoryTab[] = [
  "consumables",
  "balances",
  "ledger",
  "adjustments",
  "locations",
  "categories",
];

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

function InventoryContent() {
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);

  const canView = can("labops.inventory.view");
  const canTransact = can("labops.inventory.transact") && !writeRestricted;
  const canAdjust = can("labops.inventory.adjust") && !writeRestricted;
  const canRequestAdjustment = canTransact || canAdjust;
  const canManageCatalog = canAdjust && auth?.membership?.scope_level === "TENANT";
  const activeMembershipId = auth?.membership?.id ?? null;

  const paramConsumableId = searchParams.get("consumable_id")?.trim() ?? "";
  const paramTab = searchParams.get("tab")?.trim() ?? "";
  const initialTab: InventoryTab = VALID_TABS.includes(paramTab as InventoryTab)
    ? (paramTab as InventoryTab)
    : paramConsumableId
      ? "ledger"
      : "consumables";

  const [activeTab, setActiveTab] = useState<InventoryTab>(initialTab);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<{
    message: string;
    requestId?: string;
  } | null>(null);

  // Consumables filters & pagination
  const [consumableSearch, setConsumableSearch] = useState("");
  const [consumableCategoryFilter, setConsumableCategoryFilter] = useState("");
  const [lowStockOnly, setLowStockOnly] = useState(false);
  const [includeInactiveConsumables, setIncludeInactiveConsumables] = useState(false);
  const [consumablePage, setConsumablePage] = useState(1);
  const [consumablePageSize, setConsumablePageSize] = useState(25);

  // Balances filters & pagination
  const [balanceSearch, setBalanceSearch] = useState("");
  const [balanceLocationFilter, setBalanceLocationFilter] = useState("");
  const [nonZeroOnly, setNonZeroOnly] = useState(true);
  const [balancePage, setBalancePage] = useState(1);
  const [balancePageSize, setBalancePageSize] = useState(25);

  // Ledger filters & pagination
  const [ledgerSearch, setLedgerSearch] = useState("");
  const [ledgerTypeFilter, setLedgerTypeFilter] = useState<StockTransactionType | "">("");
  const [ledgerLocationFilter, setLedgerLocationFilter] = useState("");
  const [ledgerPage, setLedgerPage] = useState(1);
  const [ledgerPageSize, setLedgerPageSize] = useState(25);

  // Adjustments filters & pagination
  const [adjustmentSearch, setAdjustmentSearch] = useState("");
  const [adjustmentStatusFilter, setAdjustmentStatusFilter] = useState<
    StockAdjustmentStatus | ""
  >("");
  const [adjustmentLocationFilter, setAdjustmentLocationFilter] = useState("");
  const [adjustmentPage, setAdjustmentPage] = useState(1);
  const [adjustmentPageSize, setAdjustmentPageSize] = useState(25);

  // Locations filters & pagination
  const [locationSearch, setLocationSearch] = useState("");
  const [locationActiveFilter, setLocationActiveFilter] = useState<"" | "true" | "false">(
    ""
  );
  const [locationPage, setLocationPage] = useState(1);
  const [locationPageSize, setLocationPageSize] = useState(25);

  // Categories filters & pagination
  const [categorySearch, setCategorySearch] = useState("");
  const [categoryActiveFilter, setCategoryActiveFilter] = useState<"" | "true" | "false">(
    ""
  );
  const [categoryPage, setCategoryPage] = useState(1);
  const [categoryPageSize, setCategoryPageSize] = useState(25);

  // Dialog states
  const [movementDialogOpen, setMovementDialogOpen] = useState(false);
  const [movementDefaultConsumableId, setMovementDefaultConsumableId] = useState<
    string | undefined
  >(undefined);
  const [movementDefaultLocationId, setMovementDefaultLocationId] = useState<
    string | undefined
  >(undefined);
  const [movementDefaultType, setMovementDefaultType] =
    useState<P0PublicMovementType>("ISSUE");

  const [adjustmentRequestOpen, setAdjustmentRequestOpen] = useState(false);
  const [decisionTarget, setDecisionTarget] = useState<StockAdjustmentRecord | null>(
    null
  );
  const [decisionMode, setDecisionMode] = useState<"APPROVED" | "REJECTED">("APPROVED");

  const [consumableDialogOpen, setConsumableDialogOpen] = useState(false);
  const [editingConsumable, setEditingConsumable] = useState<ConsumableRecord | null>(
    null
  );

  const [locationDialogOpen, setLocationDialogOpen] = useState(false);
  const [editingLocation, setEditingLocation] = useState<InventoryLocationRecord | null>(
    null
  );
  const [deletingLocation, setDeletingLocation] =
    useState<InventoryLocationRecord | null>(null);

  const [categoryDialogOpen, setCategoryDialogOpen] = useState(false);
  const [editingCategory, setEditingCategory] = useState<InventoryCategoryRecord | null>(
    null
  );
  const [deletingCategory, setDeletingCategory] =
    useState<InventoryCategoryRecord | null>(null);

  // Reference catalogs for dropdowns (lazy-loaded bounded selector pages)
  const needsLocationDropdown =
    movementDialogOpen ||
    adjustmentRequestOpen ||
    activeTab === "balances" ||
    activeTab === "ledger" ||
    activeTab === "adjustments";
  const needsConsumableDropdown =
    movementDialogOpen ||
    adjustmentRequestOpen ||
    activeTab === "ledger" ||
    activeTab === "adjustments";

  const allCategoriesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-categories-all")
      : ["idle", "inv-categories-all"],
    queryFn: () => listInventoryCategories({ page: 1, page_size: 100 }),
    enabled:
      Boolean(tenantId) &&
      canView &&
      (activeTab === "consumables" || activeTab === "categories" || consumableDialogOpen),
  });

  const allLocationsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-locations-all")
      : ["idle", "inv-locations-all"],
    queryFn: () => listInventoryLocations({ page: 1, page_size: 100 }),
    enabled: Boolean(tenantId) && canView && needsLocationDropdown,
  });

  const allConsumablesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-consumables-all")
      : ["idle", "inv-consumables-all"],
    queryFn: () => listConsumables({ page: 1, page_size: 100 }),
    enabled: Boolean(tenantId) && canView && needsConsumableDropdown,
  });

  // Lightweight KPI summary count queries (page_size=1 avoids full catalog scans)
  const activeConsumablesCountQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-active-consumables-summary")
      : ["idle", "inv-active-consumables-summary"],
    queryFn: () => listConsumables({ page: 1, page_size: 1, is_active: true }),
    enabled: Boolean(tenantId) && canView,
  });

  const totalConsumablesCountQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-total-consumables-summary")
      : ["idle", "inv-total-consumables-summary"],
    queryFn: () => listConsumables({ page: 1, page_size: 1 }),
    enabled: Boolean(tenantId) && canView,
  });

  const activeLocationsCountQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-active-locations-summary")
      : ["idle", "inv-active-locations-summary"],
    queryFn: () => listInventoryLocations({ page: 1, page_size: 1, is_active: true }),
    enabled: Boolean(tenantId) && canView,
  });

  const totalLocationsCountQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-total-locations-summary")
      : ["idle", "inv-total-locations-summary"],
    queryFn: () => listInventoryLocations({ page: 1, page_size: 1 }),
    enabled: Boolean(tenantId) && canView,
  });

  const lowStockCountQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-low-stock-summary")
      : ["idle", "inv-low-stock-summary"],
    queryFn: () => listConsumables({ page: 1, page_size: 1, low_stock: true }),
    enabled: Boolean(tenantId) && canView,
  });

  const pendingAdjustmentsCountQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-pending-adjustments-summary")
      : ["idle", "inv-pending-adjustments-summary"],
    queryFn: () => listStockAdjustments({ page: 1, page_size: 1, status: "PENDING" }),
    enabled: Boolean(tenantId) && canView,
  });

  // Tab data queries
  const consumablesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-consumables", {
          search: consumableSearch,
          category: consumableCategoryFilter,
          lowStockOnly,
          includeInactiveConsumables,
          page: consumablePage,
          pageSize: consumablePageSize,
        })
      : ["idle", "inv-consumables"],
    queryFn: () =>
      listConsumables({
        page: consumablePage,
        page_size: consumablePageSize,
        search: consumableSearch.trim() || undefined,
        category_id: consumableCategoryFilter || undefined,
        low_stock: lowStockOnly ? true : undefined,
        is_active: includeInactiveConsumables ? undefined : true,
      }),
    enabled: Boolean(tenantId) && canView && activeTab === "consumables",
  });

  const balancesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-balances", {
          search: balanceSearch,
          consumableId: paramConsumableId,
          locationId: balanceLocationFilter,
          nonZeroOnly,
          page: balancePage,
          pageSize: balancePageSize,
        })
      : ["idle", "inv-balances"],
    queryFn: () =>
      listInventoryBalances({
        page: balancePage,
        page_size: balancePageSize,
        search: balanceSearch.trim() || undefined,
        consumable_id: paramConsumableId || undefined,
        location_id: balanceLocationFilter || undefined,
        non_zero_only: nonZeroOnly ? true : undefined,
      }),
    enabled: Boolean(tenantId) && canView && activeTab === "balances",
  });

  const ledgerQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-ledger", {
          search: ledgerSearch,
          consumableId: paramConsumableId,
          type: ledgerTypeFilter,
          locationId: ledgerLocationFilter,
          page: ledgerPage,
          pageSize: ledgerPageSize,
        })
      : ["idle", "inv-ledger"],
    queryFn: () =>
      listStockTransactions({
        page: ledgerPage,
        page_size: ledgerPageSize,
        search: ledgerSearch.trim() || undefined,
        consumable_id: paramConsumableId || undefined,
        transaction_type: ledgerTypeFilter || undefined,
        location_id: ledgerLocationFilter || undefined,
      }),
    enabled: Boolean(tenantId) && canView && activeTab === "ledger",
  });

  const adjustmentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-adjustments", {
          search: adjustmentSearch,
          consumableId: paramConsumableId,
          status: adjustmentStatusFilter,
          locationId: adjustmentLocationFilter,
          page: adjustmentPage,
          pageSize: adjustmentPageSize,
        })
      : ["idle", "inv-adjustments"],
    queryFn: () =>
      listStockAdjustments({
        page: adjustmentPage,
        page_size: adjustmentPageSize,
        search: adjustmentSearch.trim() || undefined,
        consumable_id: paramConsumableId || undefined,
        status: adjustmentStatusFilter || undefined,
        location_id: adjustmentLocationFilter || undefined,
      }),
    enabled: Boolean(tenantId) && canView && activeTab === "adjustments",
  });

  const locationsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-locations", {
          search: locationSearch,
          isActive: locationActiveFilter,
          page: locationPage,
          pageSize: locationPageSize,
        })
      : ["idle", "inv-locations"],
    queryFn: () =>
      listInventoryLocations({
        page: locationPage,
        page_size: locationPageSize,
        search: locationSearch.trim() || undefined,
        is_active:
          locationActiveFilter === "" ? undefined : locationActiveFilter === "true",
      }),
    enabled: Boolean(tenantId) && canView && activeTab === "locations",
  });

  const categoriesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-categories", {
          search: categorySearch,
          isActive: categoryActiveFilter,
          page: categoryPage,
          pageSize: categoryPageSize,
        })
      : ["idle", "inv-categories"],
    queryFn: () =>
      listInventoryCategories({
        page: categoryPage,
        page_size: categoryPageSize,
        search: categorySearch.trim() || undefined,
        is_active:
          categoryActiveFilter === "" ? undefined : categoryActiveFilter === "true",
      }),
    enabled: Boolean(tenantId) && canView && activeTab === "categories",
  });

  function refreshInventory(msg?: string) {
    if (msg) {
      setNotice(msg);
    }
    setActionError(null);
    const keys = [
      "labops-inv-categories",
      "labops-inv-categories-all",
      "labops-inv-locations",
      "labops-inv-locations-all",
      "labops-inv-consumables",
      "labops-inv-consumables-all",
      "labops-inv-active-consumables-summary",
      "labops-inv-total-consumables-summary",
      "labops-inv-active-locations-summary",
      "labops-inv-total-locations-summary",
      "labops-inv-low-stock-summary",
      "labops-inv-pending-adjustments-summary",
      "labops-inv-balances",
      "labops-inv-ledger",
      "labops-inv-adjustments",
    ];
    if (!tenantId) {
      return;
    }
    for (const k of keys) {
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, k),
      });
    }
  }

  const deleteLocationMutation = useMutation({
    mutationFn: (id: string) => deleteInventoryLocation(id),
    onSuccess: () => {
      setDeletingLocation(null);
      refreshInventory("Inventory location removed.");
    },
    onError: (err) => {
      setDeletingLocation(null);
      setActionError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to delete inventory location." }
      );
    },
  });

  const deleteCategoryMutation = useMutation({
    mutationFn: (id: string) => deleteInventoryCategory(id),
    onSuccess: () => {
      setDeletingCategory(null);
      refreshInventory("Inventory category removed.");
    },
    onError: (err) => {
      setDeletingCategory(null);
      setActionError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to delete inventory category." }
      );
    },
  });

  function openMovementModal(opts?: {
    consumableId?: string;
    locationId?: string;
    type?: P0PublicMovementType;
  }) {
    setMovementDefaultConsumableId(
      opts?.consumableId ?? (paramConsumableId || undefined)
    );
    setMovementDefaultLocationId(opts?.locationId);
    setMovementDefaultType(opts?.type ?? "ISSUE");
    setMovementDialogOpen(true);
  }

  if (!canView) {
    return (
      <ErrorState
        title="Inventory access restricted"
        message="You do not hold the labops.inventory.view permission required to inspect laboratory stock ledgers."
      />
    );
  }

  const consumablesRows = consumablesQuery.data?.results ?? [];
  const consumablesTotal = consumablesQuery.data?.count ?? consumablesRows.length;

  const allCategories = allCategoriesQuery.data?.results ?? [];
  const allLocations = allLocationsQuery.data?.results ?? [];
  const rawAllConsumables = allConsumablesQuery.data?.results ?? [];
  const allConsumables =
    rawAllConsumables.length > 0 ? rawAllConsumables : consumablesRows;

  const balancesRows = balancesQuery.data?.results ?? [];
  const balancesTotal = balancesQuery.data?.count ?? balancesRows.length;

  const ledgerRows = ledgerQuery.data?.results ?? [];
  const ledgerTotal = ledgerQuery.data?.count ?? ledgerRows.length;

  const adjustmentRows = adjustmentsQuery.data?.results ?? [];
  const adjustmentsTotal = adjustmentsQuery.data?.count ?? adjustmentRows.length;

  const locationRows = locationsQuery.data?.results ?? [];
  const locationsTotal = locationsQuery.data?.count ?? locationRows.length;

  const categoryRows = categoriesQuery.data?.results ?? [];
  const categoriesTotal = categoriesQuery.data?.count ?? categoryRows.length;

  const activeConsumableCount = activeConsumablesCountQuery.data?.count ?? 0;
  const totalConsumableCount = totalConsumablesCountQuery.data?.count ?? 0;
  const activeLocationCount = activeLocationsCountQuery.data?.count ?? 0;
  const totalLocationCount = totalLocationsCountQuery.data?.count ?? 0;
  const lowStockCount = lowStockCountQuery.data?.count ?? 0;
  const pendingAdjustmentsCount = pendingAdjustmentsCountQuery.data?.count ?? 0;

  const consumableColumns: DataTableColumn<ConsumableRecord>[] = [
    {
      id: "sku",
      header: "Consumable",
      cell: (row) => (
        <div>
          <p className="font-mono text-[12px] font-semibold text-[var(--foreground)]">
            {row.sku}
          </p>
          <p className="text-[13px] font-medium text-[var(--foreground)]">{row.name}</p>
          {row.description ? (
            <p className="line-clamp-1 text-[11px] text-[var(--muted-foreground)]">
              {row.description}
            </p>
          ) : null}
        </div>
      ),
    },
    {
      id: "category",
      header: "Category",
      cell: (row) => (
        <div className="text-[12px]">
          <span className="font-mono font-medium text-[var(--foreground)]">
            {row.category_code}
          </span>
          <p className="text-[var(--muted-foreground)]">{row.category_name}</p>
        </div>
      ),
    },
    {
      id: "stock",
      header: "On Hand / Threshold",
      align: "right",
      cell: (row) => (
        <div className="text-right tabular-nums">
          <p className="text-[13px] font-semibold text-[var(--foreground)]">
            {row.current_quantity} {row.unit_of_measure}
          </p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            Min: {row.minimum_threshold} {row.unit_of_measure} &bull;{" "}
            {row.location_balances.length} store(s)
          </p>
        </div>
      ),
    },
    {
      id: "health",
      header: "Stock Health",
      cell: (row) => (
        <div className="flex flex-col items-start gap-1">
          <LowStockBadge isLowStock={row.is_low_stock} />
          {!row.is_active ? <Badge variant="neutral">Inactive</Badge> : null}
        </div>
      ),
    },
    {
      id: "actions",
      header: "Actions",
      align: "right",
      cell: (row) => (
        <div className="flex flex-wrap justify-end gap-1.5">
          {canTransact && row.is_active ? (
            <>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() =>
                  openMovementModal({ consumableId: row.id, type: "RECEIPT" })
                }
              >
                Receive
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => openMovementModal({ consumableId: row.id, type: "ISSUE" })}
              >
                Issue
              </Button>
            </>
          ) : null}
          {canManageCatalog ? (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              aria-label={`Edit consumable ${row.sku}`}
              onClick={() => {
                setEditingConsumable(row);
                setConsumableDialogOpen(true);
              }}
            >
              <Edit3 className="size-3.5" aria-hidden="true" />
              <span>Edit</span>
            </Button>
          ) : null}
        </div>
      ),
    },
  ];

  const balanceColumns: DataTableColumn<InventoryBalanceRecord>[] = [
    {
      id: "consumable",
      header: "Consumable",
      cell: (row) => (
        <div>
          <p className="font-mono text-[12px] font-semibold text-[var(--foreground)]">
            {row.consumable_sku}
          </p>
          <p className="text-[13px] text-[var(--foreground)]">{row.consumable_name}</p>
        </div>
      ),
    },
    {
      id: "location",
      header: "Storage Location",
      cell: (row) => (
        <div>
          <p className="font-mono text-[12px] font-medium text-[var(--foreground)]">
            {row.location_code}
          </p>
          <p className="text-[12px] text-[var(--muted-foreground)]">
            {row.location_name}
            {!row.is_active_location ? " (Inactive)" : ""}
          </p>
        </div>
      ),
    },
    {
      id: "quantity",
      header: "Store Balance",
      align: "right",
      cell: (row) => (
        <div className="text-right tabular-nums">
          <p className="text-[13px] font-semibold text-[var(--foreground)]">
            {row.current_quantity} {row.unit_of_measure}
          </p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            Item threshold: {row.minimum_threshold}
          </p>
        </div>
      ),
    },
    {
      id: "updated",
      header: "Last Movement",
      cell: (row) => (
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {formatLabopsTimestamp(row.updated_at)}
        </span>
      ),
    },
    {
      id: "actions",
      header: "Actions",
      align: "right",
      cell: (row) =>
        canTransact && row.is_active_location ? (
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() =>
              openMovementModal({
                consumableId: row.consumable_id,
                locationId: row.location_id,
                type: "ISSUE",
              })
            }
          >
            <ArrowLeftRight className="size-3.5" aria-hidden="true" />
            <span>Transact</span>
          </Button>
        ) : null,
    },
  ];

  const ledgerColumns: DataTableColumn<StockTransactionRecord>[] = [
    {
      id: "timestamp",
      header: "Recorded At",
      cell: (row) => (
        <div>
          <p className="text-[12px] font-medium text-[var(--foreground)]">
            {formatLabopsTimestamp(row.created_at)}
          </p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            {row.performed_by_name}
          </p>
        </div>
      ),
    },
    {
      id: "item",
      header: "Consumable & Store",
      cell: (row) => (
        <div>
          <p className="text-[13px] font-medium text-[var(--foreground)]">
            <span className="font-mono text-[12px]">{row.consumable_sku}</span> &mdash;{" "}
            {row.consumable_name}
          </p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            {row.location_code} &mdash; {row.location_name}
          </p>
        </div>
      ),
    },
    {
      id: "movement",
      header: "Type",
      cell: (row) => <StockTransactionTypeBadge type={row.transaction_type} />,
    },
    {
      id: "delta",
      header: "Delta / Balance After",
      align: "right",
      cell: (row) => {
        const isNeg = row.delta_quantity.startsWith("-");
        return (
          <div className="text-right tabular-nums">
            <p
              className={`font-mono text-[13px] font-semibold ${
                isNeg ? "text-[var(--destructive)]" : "text-[var(--success)]"
              }`}
            >
              {isNeg ? row.delta_quantity : `+${row.delta_quantity}`}{" "}
              {row.unit_of_measure}
            </p>
            <p className="text-[11px] text-[var(--muted-foreground)]">
              Bal: {row.balance_after} {row.unit_of_measure}
            </p>
          </div>
        );
      },
    },
    {
      id: "attribution",
      header: "Attribution & Note",
      cell: (row) => (
        <div className="max-w-[260px] space-y-0.5 text-[12px]">
          {row.research_project_code ? (
            <Badge variant="info">Project {row.research_project_code}</Badge>
          ) : null}
          {row.purchase_invoice_reference ? (
            <Badge variant="neutral">PO {row.purchase_invoice_reference}</Badge>
          ) : null}
          {row.reference_note ? (
            <p className="line-clamp-2 text-[var(--muted-foreground)]">
              {row.reference_note}
            </p>
          ) : (
            <span className="text-[var(--muted-foreground)]">—</span>
          )}
        </div>
      ),
    },
  ];

  const adjustmentColumns: DataTableColumn<StockAdjustmentRecord>[] = [
    {
      id: "requested",
      header: "Requested",
      cell: (row) => (
        <div>
          <p className="text-[12px] font-medium text-[var(--foreground)]">
            {formatLabopsTimestamp(row.created_at)}
          </p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            By {row.requested_by_name}
          </p>
        </div>
      ),
    },
    {
      id: "item",
      header: "Consumable & Store",
      cell: (row) => (
        <div>
          <p className="text-[13px] font-medium text-[var(--foreground)]">
            <span className="font-mono text-[12px]">{row.consumable_sku}</span> &mdash;{" "}
            {row.consumable_name}
          </p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            {row.location_code} &mdash; {row.location_name}
          </p>
        </div>
      ),
    },
    {
      id: "qty",
      header: "Requested Delta",
      align: "right",
      cell: (row) => {
        const isNeg = row.adjustment_quantity.startsWith("-");
        return (
          <span
            className={`font-mono text-[13px] font-semibold tabular-nums ${
              isNeg ? "text-[var(--destructive)]" : "text-[var(--success)]"
            }`}
          >
            {isNeg ? row.adjustment_quantity : `+${row.adjustment_quantity}`}{" "}
            {row.unit_of_measure}
          </span>
        );
      },
    },
    {
      id: "reason",
      header: "Reason & Justification",
      cell: (row) => (
        <div className="max-w-[260px]">
          <p className="font-mono text-[11px] font-semibold text-[var(--foreground)]">
            {row.reason_code}
          </p>
          <p className="line-clamp-2 text-[12px] text-[var(--muted-foreground)]">
            {row.justification}
          </p>
        </div>
      ),
    },
    {
      id: "status",
      header: "Governance Status",
      cell: (row) => (
        <div className="space-y-1">
          <StockAdjustmentStatusBadge status={row.status} />
          {row.approved_by_name ? (
            <p className="text-[11px] text-[var(--muted-foreground)]">
              Decided by {row.approved_by_name}
            </p>
          ) : null}
        </div>
      ),
    },
    {
      id: "actions",
      header: "Decision",
      align: "right",
      cell: (row) => {
        if (row.status !== "PENDING" || !canAdjust) {
          return <span className="text-[12px] text-[var(--muted-foreground)]">—</span>;
        }
        const isOwnRequest = Boolean(
          activeMembershipId && row.requested_by_membership_id === activeMembershipId
        );
        if (isOwnRequest) {
          return (
            <div className="flex flex-wrap items-center justify-end gap-1.5">
              <Badge
                variant="neutral"
                title="Maker-checker policy forbids deciding your own stock adjustment request."
              >
                Awaiting Peer Review
              </Badge>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled
                title="Maker-checker policy forbids self-approval"
              >
                <span>Approve</span>
              </Button>
            </div>
          );
        }
        return (
          <div className="flex flex-wrap justify-end gap-1.5">
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => {
                setDecisionTarget(row);
                setDecisionMode("APPROVED");
              }}
            >
              <CheckCircle2
                className="size-3.5 text-[var(--success)]"
                aria-hidden="true"
              />
              <span>Approve</span>
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => {
                setDecisionTarget(row);
                setDecisionMode("REJECTED");
              }}
            >
              <XCircle
                className="size-3.5 text-[var(--destructive)]"
                aria-hidden="true"
              />
              <span>Reject</span>
            </Button>
          </div>
        );
      },
    },
  ];

  const locationColumns: DataTableColumn<InventoryLocationRecord>[] = [
    {
      id: "code",
      header: "Location",
      cell: (row) => (
        <div>
          <p className="font-mono text-[12px] font-semibold text-[var(--foreground)]">
            {row.code}
          </p>
          <p className="text-[13px] font-medium text-[var(--foreground)]">{row.name}</p>
        </div>
      ),
    },
    {
      id: "scope",
      header: "Campus / Department / Lab Scope",
      cell: (row) => (
        <div className="text-[12px]">
          <p className="font-medium text-[var(--foreground)]">{row.campus_name}</p>
          <p className="text-[var(--muted-foreground)]">
            {row.department_name || "Campus-wide store"}
            {row.laboratory_code
              ? ` • ${row.laboratory_code} (${row.laboratory_name})`
              : ""}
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
        canAdjust ? (
          <div className="flex justify-end gap-1.5">
            <Button
              type="button"
              size="sm"
              variant="ghost"
              aria-label={`Edit location ${row.code}`}
              onClick={() => {
                setEditingLocation(row);
                setLocationDialogOpen(true);
              }}
            >
              <Edit3 className="size-3.5" aria-hidden="true" />
              <span>Edit</span>
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              aria-label={`Delete location ${row.code}`}
              onClick={() => setDeletingLocation(row)}
            >
              <Trash2 className="size-3.5 text-[var(--destructive)]" aria-hidden="true" />
            </Button>
          </div>
        ) : null,
    },
  ];

  const categoryColumns: DataTableColumn<InventoryCategoryRecord>[] = [
    {
      id: "code",
      header: "Code",
      cell: (row) => (
        <span className="font-mono text-[12px] font-semibold text-[var(--foreground)]">
          {row.code}
        </span>
      ),
    },
    {
      id: "name",
      header: "Category Name",
      cell: (row) => (
        <span className="text-[13px] font-medium text-[var(--foreground)]">
          {row.name}
        </span>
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
        canManageCatalog ? (
          <div className="flex justify-end gap-1.5">
            <Button
              type="button"
              size="sm"
              variant="ghost"
              aria-label={`Edit category ${row.code}`}
              onClick={() => {
                setEditingCategory(row);
                setCategoryDialogOpen(true);
              }}
            >
              <Edit3 className="size-3.5" aria-hidden="true" />
              <span>Edit</span>
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              aria-label={`Delete category ${row.code}`}
              onClick={() => setDeletingCategory(row)}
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
            Inventory &amp; Atomic Stock Ledger
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Manage laboratory consumables, per-location stock balances, append-only ledger
            movements, and governed variance adjustments.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {canRequestAdjustment ? (
            <Button
              type="button"
              variant="outline"
              className="min-h-10"
              onClick={() => setAdjustmentRequestOpen(true)}
            >
              <ClipboardEdit className="size-4" aria-hidden="true" />
              <span>Request Adjustment</span>
            </Button>
          ) : null}
          {canTransact ? (
            <Button
              type="button"
              className="min-h-10"
              onClick={() => openMovementModal()}
            >
              <ArrowLeftRight className="size-4" aria-hidden="true" />
              <span>Record Stock Movement</span>
            </Button>
          ) : null}
          {canManageCatalog ? (
            <Button
              type="button"
              variant="outline"
              className="min-h-10"
              onClick={() => {
                setEditingConsumable(null);
                setConsumableDialogOpen(true);
              }}
            >
              <PackagePlus className="size-4" aria-hidden="true" />
              <span>Register Consumable</span>
            </Button>
          ) : null}
        </div>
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
            Subscription write restriction is active. Read-only inspection remains
            enabled; stock movements, adjustments, and catalog edits are paused until
            billing is restored.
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
          title="Inventory action failed"
          message={actionError.message}
          requestId={actionError.requestId}
        />
      ) : null}

      {paramConsumableId ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 px-3 py-2 text-[13px]">
          <span>
            Showing stock balances, ledger entries, and adjustments filtered to consumable{" "}
            <code>{paramConsumableId}</code>.
          </span>
          <Link
            href="/labops/inventory"
            className="font-medium text-[var(--primary)] hover:underline"
          >
            Clear consumable filter
          </Link>
        </div>
      ) : null}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Active Consumables"
          value={activeConsumableCount}
          helperText={`${totalConsumableCount} total SKUs configured`}
          isLoading={
            activeConsumablesCountQuery.isLoading || totalConsumablesCountQuery.isLoading
          }
        />
        <StatCard
          label="Low-Stock Alerts"
          value={lowStockCount}
          helperText="At or below minimum threshold"
          isLoading={lowStockCountQuery.isLoading}
        />
        <StatCard
          label="Active Stores"
          value={activeLocationCount}
          helperText={`${totalLocationCount} storage locations`}
          isLoading={
            activeLocationsCountQuery.isLoading || totalLocationsCountQuery.isLoading
          }
        />
        <StatCard
          label="Pending Adjustments"
          value={pendingAdjustmentsCount}
          helperText="Awaiting manager decision"
          isLoading={pendingAdjustmentsCountQuery.isLoading}
        />
      </div>

      <Tabs
        tabs={[
          {
            id: "consumables",
            label: "Consumables Register",
            count: consumablesQuery.data?.count,
          },
          {
            id: "balances",
            label: "Store Balances",
            count: balancesQuery.data?.count,
          },
          {
            id: "ledger",
            label: "Stock Ledger",
            count: ledgerQuery.data?.count,
          },
          {
            id: "adjustments",
            label: "Adjustments",
            count:
              adjustmentsQuery.data?.count ??
              (pendingAdjustmentsCount > 0 ? pendingAdjustmentsCount : undefined),
          },
          {
            id: "locations",
            label: "Storage Locations",
            count: locationsQuery.data?.count,
          },
          {
            id: "categories",
            label: "Categories",
            count: categoriesQuery.data?.count,
          },
        ]}
        activeTab={activeTab}
        onChange={(id) => setActiveTab(id as InventoryTab)}
      />

      {activeTab === "consumables" ? (
        <div className="space-y-4">
          <div className="grid gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="relative lg:col-span-2">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                aria-label="Search consumables"
                placeholder="Search by SKU, consumable name, or description..."
                value={consumableSearch}
                onChange={(e) => {
                  setConsumableSearch(e.target.value);
                  setConsumablePage(1);
                }}
                className="pl-9"
              />
            </div>

            <Select
              aria-label="Filter consumables by category"
              value={consumableCategoryFilter}
              onChange={(e) => {
                setConsumableCategoryFilter(e.target.value);
                setConsumablePage(1);
              }}
            >
              <option value="">All Categories</option>
              {allCategories.map((cat) => (
                <option key={cat.id} value={cat.id}>
                  {cat.code} &mdash; {cat.name}
                </option>
              ))}
            </Select>

            <div className="flex flex-wrap items-center gap-3 rounded-[var(--radius-md)] border border-[var(--border)] px-3 py-2 text-[13px]">
              <label className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={lowStockOnly}
                  onChange={(e) => {
                    setLowStockOnly(e.target.checked);
                    setConsumablePage(1);
                  }}
                  className="size-4 rounded border-[var(--border)]"
                />
                <span>Low Stock</span>
              </label>
              <label className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={includeInactiveConsumables}
                  onChange={(e) => {
                    setIncludeInactiveConsumables(e.target.checked);
                    setConsumablePage(1);
                  }}
                  className="size-4 rounded border-[var(--border)]"
                />
                <span>Include Inactive</span>
              </label>
            </div>
          </div>

          <DataTable
            columns={consumableColumns}
            rows={consumablesRows}
            getRowKey={(row) => row.id}
            isLoading={consumablesQuery.isLoading}
            error={toErrorInfo(
              consumablesQuery.error,
              "Unable to load consumables register."
            )}
            onRetry={() => void consumablesQuery.refetch()}
            emptyTitle="No consumables match your filters"
            emptyDescription="Register consumables and record opening stock to begin tracking lab supplies."
            emptyIcon={<Boxes className="size-6" aria-hidden="true" />}
            pagination={{
              page: consumablePage,
              pageSize: consumablePageSize,
              totalCount: consumablesTotal,
              onPageChange: setConsumablePage,
              onPageSizeChange: (next) => {
                setConsumablePageSize(next);
                setConsumablePage(1);
              },
            }}
          />
        </div>
      ) : null}

      {activeTab === "balances" ? (
        <div className="space-y-4">
          <div className="grid gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="relative lg:col-span-2">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                aria-label="Search store balances"
                placeholder="Search by SKU, consumable, or storage location..."
                value={balanceSearch}
                onChange={(e) => {
                  setBalanceSearch(e.target.value);
                  setBalancePage(1);
                }}
                className="pl-9"
              />
            </div>

            <Select
              aria-label="Filter balances by storage location"
              value={balanceLocationFilter}
              onChange={(e) => {
                setBalanceLocationFilter(e.target.value);
                setBalancePage(1);
              }}
            >
              <option value="">All Storage Locations</option>
              {allLocations.map((loc) => (
                <option key={loc.id} value={loc.id}>
                  {loc.code} &mdash; {loc.name}
                </option>
              ))}
            </Select>

            <label className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border)] px-3 py-2 text-[13px]">
              <input
                type="checkbox"
                checked={nonZeroOnly}
                onChange={(e) => {
                  setNonZeroOnly(e.target.checked);
                  setBalancePage(1);
                }}
                className="size-4 rounded border-[var(--border)]"
              />
              <span>Non-zero balances only</span>
            </label>
          </div>

          <DataTable
            columns={balanceColumns}
            rows={balancesRows}
            getRowKey={(row) => row.id}
            isLoading={balancesQuery.isLoading}
            error={toErrorInfo(
              balancesQuery.error,
              "Unable to load per-location balances."
            )}
            onRetry={() => void balancesQuery.refetch()}
            emptyTitle="No store balances found"
            emptyDescription="Record opening stock or purchase receipts at a storage location to populate store balances."
            emptyIcon={<MapPin className="size-6" aria-hidden="true" />}
            pagination={{
              page: balancePage,
              pageSize: balancePageSize,
              totalCount: balancesTotal,
              onPageChange: setBalancePage,
              onPageSizeChange: (next) => {
                setBalancePageSize(next);
                setBalancePage(1);
              },
            }}
          />
        </div>
      ) : null}

      {activeTab === "ledger" ? (
        <div className="space-y-4">
          <div
            role="note"
            className="flex items-start gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/40 px-3 py-2 text-[12px] text-[var(--muted-foreground)]"
          >
            <Info
              className="mt-0.5 size-4 shrink-0 text-[var(--info)]"
              aria-hidden="true"
            />
            <span>
              Append-only stock ledger: rows are computed atomically under row locks and
              enforced immutable by ORM guards and PostgreSQL triggers.
            </span>
          </div>

          <div className="grid gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="relative lg:col-span-2">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                aria-label="Search stock ledger"
                placeholder="Search by SKU, location, reference note, or project code..."
                value={ledgerSearch}
                onChange={(e) => {
                  setLedgerSearch(e.target.value);
                  setLedgerPage(1);
                }}
                className="pl-9"
              />
            </div>

            <Select
              aria-label="Filter ledger by transaction type"
              value={ledgerTypeFilter}
              onChange={(e) => {
                setLedgerTypeFilter(e.target.value as StockTransactionType | "");
                setLedgerPage(1);
              }}
            >
              <option value="">All Movement Types</option>
              <option value="OPENING">Opening</option>
              <option value="RECEIPT">Receipt</option>
              <option value="ISSUE">Issue</option>
              <option value="RETURN">Return</option>
              <option value="ADJUSTMENT_IN">Adjustment (+)</option>
              <option value="ADJUSTMENT_OUT">Adjustment (-)</option>
            </Select>

            <Select
              aria-label="Filter ledger by storage location"
              value={ledgerLocationFilter}
              onChange={(e) => {
                setLedgerLocationFilter(e.target.value);
                setLedgerPage(1);
              }}
            >
              <option value="">All Storage Locations</option>
              {allLocations.map((loc) => (
                <option key={loc.id} value={loc.id}>
                  {loc.code} &mdash; {loc.name}
                </option>
              ))}
            </Select>
          </div>

          <DataTable
            columns={ledgerColumns}
            rows={ledgerRows}
            getRowKey={(row) => row.id}
            isLoading={ledgerQuery.isLoading}
            error={toErrorInfo(ledgerQuery.error, "Unable to load stock ledger.")}
            onRetry={() => void ledgerQuery.refetch()}
            emptyTitle="No stock ledger transactions yet"
            emptyDescription="Every stock receipt, issue, return, and approved adjustment appends a permanent audit entry here."
            emptyIcon={<ArrowLeftRight className="size-6" aria-hidden="true" />}
            pagination={{
              page: ledgerPage,
              pageSize: ledgerPageSize,
              totalCount: ledgerTotal,
              onPageChange: setLedgerPage,
              onPageSizeChange: (next) => {
                setLedgerPageSize(next);
                setLedgerPage(1);
              },
            }}
          />
        </div>
      ) : null}

      {activeTab === "adjustments" ? (
        <div className="space-y-4">
          <div className="grid gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="relative lg:col-span-2">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                aria-label="Search stock adjustments"
                placeholder="Search by SKU, reason code, justification, or store..."
                value={adjustmentSearch}
                onChange={(e) => {
                  setAdjustmentSearch(e.target.value);
                  setAdjustmentPage(1);
                }}
                className="pl-9"
              />
            </div>

            <Select
              aria-label="Filter adjustments by status"
              value={adjustmentStatusFilter}
              onChange={(e) => {
                setAdjustmentStatusFilter(e.target.value as StockAdjustmentStatus | "");
                setAdjustmentPage(1);
              }}
            >
              <option value="">All Adjustment Statuses</option>
              <option value="PENDING">Pending Approval</option>
              <option value="APPROVED">Approved</option>
              <option value="REJECTED">Rejected</option>
            </Select>

            <Select
              aria-label="Filter adjustments by location"
              value={adjustmentLocationFilter}
              onChange={(e) => {
                setAdjustmentLocationFilter(e.target.value);
                setAdjustmentPage(1);
              }}
            >
              <option value="">All Storage Locations</option>
              {allLocations.map((loc) => (
                <option key={loc.id} value={loc.id}>
                  {loc.code} &mdash; {loc.name}
                </option>
              ))}
            </Select>
          </div>

          <DataTable
            columns={adjustmentColumns}
            rows={adjustmentRows}
            getRowKey={(row) => row.id}
            isLoading={adjustmentsQuery.isLoading}
            error={toErrorInfo(
              adjustmentsQuery.error,
              "Unable to load stock adjustments."
            )}
            onRetry={() => void adjustmentsQuery.refetch()}
            emptyTitle="No stock adjustment requests"
            emptyDescription="Discrepancies discovered during cycle counts require a formal adjustment request and manager sign-off."
            emptyIcon={<ClipboardEdit className="size-6" aria-hidden="true" />}
            pagination={{
              page: adjustmentPage,
              pageSize: adjustmentPageSize,
              totalCount: adjustmentsTotal,
              onPageChange: setAdjustmentPage,
              onPageSizeChange: (next) => {
                setAdjustmentPageSize(next);
                setAdjustmentPage(1);
              },
            }}
          />
        </div>
      ) : null}

      {activeTab === "locations" ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4">
            <div className="relative min-w-[220px] flex-1">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                aria-label="Search storage locations"
                placeholder="Search locations by code, name, or laboratory..."
                value={locationSearch}
                onChange={(e) => {
                  setLocationSearch(e.target.value);
                  setLocationPage(1);
                }}
                className="pl-9"
              />
            </div>
            <Select
              aria-label="Filter locations by status"
              value={locationActiveFilter}
              onChange={(e) => {
                setLocationActiveFilter(e.target.value as "" | "true" | "false");
                setLocationPage(1);
              }}
              className="w-40"
            >
              <option value="">All Statuses</option>
              <option value="true">Active Only</option>
              <option value="false">Inactive Only</option>
            </Select>
            {canAdjust ? (
              <Button
                type="button"
                variant="outline"
                onClick={() => {
                  setEditingLocation(null);
                  setLocationDialogOpen(true);
                }}
              >
                <Plus className="size-4" aria-hidden="true" />
                <span>Add Location</span>
              </Button>
            ) : null}
          </div>

          <DataTable
            columns={locationColumns}
            rows={locationRows}
            getRowKey={(row) => row.id}
            isLoading={locationsQuery.isLoading}
            error={toErrorInfo(
              locationsQuery.error,
              "Unable to load inventory storage locations."
            )}
            onRetry={() => void locationsQuery.refetch()}
            emptyTitle="No storage locations configured"
            emptyDescription="Create campus central stores or laboratory chemical cabinets before posting stock receipts."
            emptyIcon={<MapPin className="size-6" aria-hidden="true" />}
            pagination={{
              page: locationPage,
              pageSize: locationPageSize,
              totalCount: locationsTotal,
              onPageChange: setLocationPage,
              onPageSizeChange: (next) => {
                setLocationPageSize(next);
                setLocationPage(1);
              },
            }}
          />
        </div>
      ) : null}

      {activeTab === "categories" ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4">
            <div className="relative min-w-[220px] flex-1">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                aria-label="Search inventory categories"
                placeholder="Search categories by code or name..."
                value={categorySearch}
                onChange={(e) => {
                  setCategorySearch(e.target.value);
                  setCategoryPage(1);
                }}
                className="pl-9"
              />
            </div>
            <Select
              aria-label="Filter categories by status"
              value={categoryActiveFilter}
              onChange={(e) => {
                setCategoryActiveFilter(e.target.value as "" | "true" | "false");
                setCategoryPage(1);
              }}
              className="w-40"
            >
              <option value="">All Statuses</option>
              <option value="true">Active Only</option>
              <option value="false">Inactive Only</option>
            </Select>
            {canManageCatalog ? (
              <Button
                type="button"
                variant="outline"
                onClick={() => {
                  setEditingCategory(null);
                  setCategoryDialogOpen(true);
                }}
              >
                <Plus className="size-4" aria-hidden="true" />
                <span>Add Category</span>
              </Button>
            ) : null}
          </div>

          <DataTable
            columns={categoryColumns}
            rows={categoryRows}
            getRowKey={(row) => row.id}
            isLoading={categoriesQuery.isLoading}
            error={toErrorInfo(
              categoriesQuery.error,
              "Unable to load inventory categories."
            )}
            onRetry={() => void categoriesQuery.refetch()}
            emptyTitle="No inventory categories yet"
            emptyDescription="Add categories such as Reagents, Glassware, or Cryo Supplies to organize consumables."
            emptyIcon={<FolderTree className="size-6" aria-hidden="true" />}
            pagination={{
              page: categoryPage,
              pageSize: categoryPageSize,
              totalCount: categoriesTotal,
              onPageChange: setCategoryPage,
              onPageSizeChange: (next) => {
                setCategoryPageSize(next);
                setCategoryPage(1);
              },
            }}
          />
        </div>
      ) : null}

      <StockMovementDialog
        open={movementDialogOpen}
        onClose={() => setMovementDialogOpen(false)}
        consumables={allConsumables}
        locations={allLocations}
        defaultConsumableId={movementDefaultConsumableId}
        defaultLocationId={movementDefaultLocationId}
        defaultType={movementDefaultType}
        onSuccess={(tx) =>
          refreshInventory(
            `Posted ${tx.transaction_type} of ${tx.delta_quantity} ${tx.unit_of_measure} for ${tx.consumable_sku}. New balance: ${tx.balance_after}.`
          )
        }
      />

      <StockAdjustmentRequestDialog
        open={adjustmentRequestOpen}
        onClose={() => setAdjustmentRequestOpen(false)}
        consumables={allConsumables}
        locations={allLocations}
        onSuccess={(adj) =>
          refreshInventory(
            `Submitted stock adjustment request (${adj.adjustment_quantity} ${adj.unit_of_measure}) for ${adj.consumable_sku}.`
          )
        }
      />

      <StockAdjustmentDecisionDialog
        key={
          decisionTarget
            ? `${decisionTarget.id}-${decisionMode}`
            : "stock-adjustment-decision"
        }
        open={Boolean(decisionTarget)}
        onClose={() => setDecisionTarget(null)}
        adjustment={decisionTarget}
        decision={decisionMode}
        onSuccess={(updated) =>
          refreshInventory(
            `Adjustment for ${updated.consumable_sku} marked ${updated.status}.`
          )
        }
      />

      <ConsumableDialog
        open={consumableDialogOpen}
        onClose={() => {
          setConsumableDialogOpen(false);
          setEditingConsumable(null);
        }}
        consumable={editingConsumable}
        categories={allCategories}
        onSuccess={(saved) =>
          refreshInventory(`Saved consumable ${saved.sku} (${saved.name}).`)
        }
      />

      <InventoryLocationDialog
        open={locationDialogOpen}
        onClose={() => {
          setLocationDialogOpen(false);
          setEditingLocation(null);
        }}
        location={editingLocation}
        onSuccess={(saved) =>
          refreshInventory(`Saved inventory location ${saved.code} (${saved.name}).`)
        }
      />

      <InventoryCategoryDialog
        open={categoryDialogOpen}
        onClose={() => {
          setCategoryDialogOpen(false);
          setEditingCategory(null);
        }}
        category={editingCategory}
        onSuccess={(saved) =>
          refreshInventory(`Saved inventory category ${saved.code} (${saved.name}).`)
        }
      />

      <ConfirmDialog
        open={Boolean(deletingLocation)}
        onClose={() => setDeletingLocation(null)}
        title={`Delete Location "${deletingLocation?.code ?? ""}"`}
        description="Locations referenced by existing store balances, ledger transactions, or adjustment requests cannot be deleted."
        confirmLabel="Delete Location"
        confirmVariant="destructive"
        isPending={deleteLocationMutation.isPending}
        onConfirm={() => {
          if (deletingLocation) {
            return deleteLocationMutation
              .mutateAsync(deletingLocation.id)
              .then(() => undefined);
          }
        }}
      />

      <ConfirmDialog
        open={Boolean(deletingCategory)}
        onClose={() => setDeletingCategory(null)}
        title={`Delete Category "${deletingCategory?.code ?? ""}"`}
        description="Categories that contain registered consumables cannot be deleted and should be deactivated instead."
        confirmLabel="Delete Category"
        confirmVariant="destructive"
        isPending={deleteCategoryMutation.isPending}
        onConfirm={() => {
          if (deletingCategory) {
            return deleteCategoryMutation
              .mutateAsync(deletingCategory.id)
              .then(() => undefined);
          }
        }}
      />
    </div>
  );
}

export default function InventoryPage() {
  return (
    <Suspense
      fallback={
        <div className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-6 text-[13px] text-[var(--muted-foreground)]">
          Loading laboratory inventory ledger...
        </div>
      }
    >
      <InventoryContent />
    </Suspense>
  );
}
