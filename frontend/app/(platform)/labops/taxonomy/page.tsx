"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Edit3, Plus, ShieldAlert, Tags, Trash2 } from "lucide-react";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Tabs } from "@/components/ui/tabs";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  createAssetCategory,
  createLaboratoryType,
  deleteAssetCategory,
  deleteLaboratoryType,
  listAssetCategories,
  listLaboratoryTypes,
  updateAssetCategory,
  updateLaboratoryType,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import { AssetCategoryRecord, LaboratoryTypeRecord } from "@/lib/types/labops";

interface TaxonomyErrorState {
  message: string;
  code?: string;
  requestId?: string;
}

function toTaxonomyError(err: unknown, fallbackMessage: string): TaxonomyErrorState {
  if (err instanceof LabOpsClientError) {
    return { message: err.message, code: err.code, requestId: err.requestId };
  }
  return { message: fallbackMessage };
}

export default function LabOpsTaxonomyPage() {
  const { auth, can, canAny } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const isTenantAdminScope = auth?.membership?.scope_level === "TENANT";
  const canManageLabTypes = isTenantAdminScope && can("labops.laboratories.manage");
  const canManageCategories =
    isTenantAdminScope && canAny("labops.assets.create", "labops.assets.update");

  const queryClient = useQueryClient();
  const [activeTab, setActiveTab] = useState<"lab-types" | "categories">("lab-types");
  const [bannerError, setBannerError] = useState<{
    message: string;
    requestId?: string;
  } | null>(null);

  const labTypesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-taxonomy-types")
      : ["idle", "labops-taxonomy-types"],
    queryFn: () => listLaboratoryTypes({ page_size: 100 }),
    enabled: Boolean(tenantId && can("labops.laboratories.view")),
  });

  const categoriesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-taxonomy-categories")
      : ["idle", "labops-taxonomy-categories"],
    queryFn: () => listAssetCategories({ page_size: 100 }),
    enabled: Boolean(tenantId && can("labops.assets.view")),
  });

  // Laboratory Type Modal state
  const [ltOpen, setLtOpen] = useState(false);
  const [editingLt, setEditingLt] = useState<LaboratoryTypeRecord | null>(null);
  const [ltCode, setLtCode] = useState("");
  const [ltName, setLtName] = useState("");
  const [ltDesc, setLtDesc] = useState("");
  const [ltActive, setLtActive] = useState(true);
  const [ltError, setLtError] = useState<TaxonomyErrorState | null>(null);

  // Asset Category Modal state
  const [catOpen, setCatOpen] = useState(false);
  const [editingCat, setEditingCat] = useState<AssetCategoryRecord | null>(null);
  const [catCode, setCatCode] = useState("");
  const [catName, setCatName] = useState("");
  const [catParentId, setCatParentId] = useState("");
  const [catCalib, setCatCalib] = useState(false);
  const [catActive, setCatActive] = useState(true);
  const [catError, setCatError] = useState<TaxonomyErrorState | null>(null);

  const saveLtMutation = useMutation({
    mutationFn: () =>
      editingLt
        ? updateLaboratoryType(editingLt.id, {
            code: ltCode.trim(),
            name: ltName.trim(),
            description: ltDesc.trim(),
            is_active: ltActive,
          })
        : createLaboratoryType({
            code: ltCode.trim(),
            name: ltName.trim(),
            description: ltDesc.trim(),
            is_active: ltActive,
          }),
    onSuccess: () => {
      setLtOpen(false);
      setLtError(null);
      setBannerError(null);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "labops-taxonomy-types"),
      });
    },
    onError: (err) => {
      setLtError(toTaxonomyError(err, "Unable to save laboratory type."));
    },
  });

  const deleteLtMutation = useMutation({
    mutationFn: (id: string) => deleteLaboratoryType(id),
    onSuccess: () => {
      setBannerError(null);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "labops-taxonomy-types"),
      });
    },
    onError: (err) => {
      setBannerError(toTaxonomyError(err, "Unable to delete laboratory type."));
    },
  });

  const saveCatMutation = useMutation({
    mutationFn: () =>
      editingCat
        ? updateAssetCategory(editingCat.id, {
            parent_id: catParentId || null,
            code: catCode.trim(),
            name: catName.trim(),
            requires_calibration: catCalib,
            is_active: catActive,
          })
        : createAssetCategory({
            parent_id: catParentId || null,
            code: catCode.trim(),
            name: catName.trim(),
            requires_calibration: catCalib,
            is_active: catActive,
          }),
    onSuccess: () => {
      setCatOpen(false);
      setCatError(null);
      setBannerError(null);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "labops-taxonomy-categories"),
      });
    },
    onError: (err) => {
      setCatError(toTaxonomyError(err, "Unable to save asset category."));
    },
  });

  const deleteCatMutation = useMutation({
    mutationFn: (id: string) => deleteAssetCategory(id),
    onSuccess: () => {
      setBannerError(null);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "labops-taxonomy-categories"),
      });
    },
    onError: (err) => {
      setBannerError(toTaxonomyError(err, "Unable to delete asset category."));
    },
  });

  const labTypes = labTypesQuery.data?.results ?? [];
  const categories = categoriesQuery.data?.results ?? [];
  const categoriesById = new Map(categories.map((c) => [c.id, c]));

  const ltColumns: DataTableColumn<LaboratoryTypeRecord>[] = [
    {
      id: "code",
      header: "Code",
      cell: (row) => <span className="font-mono text-[13px]">{row.code}</span>,
    },
    { id: "name", header: "Name", cell: (row) => row.name },
    {
      id: "desc",
      header: "Description",
      cell: (row) => (
        <span className="text-[var(--muted-foreground)]">{row.description || "—"}</span>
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
    ...(canManageLabTypes
      ? [
          {
            id: "actions",
            header: "Actions",
            align: "right" as const,
            cell: (row: LaboratoryTypeRecord) => (
              <div className="inline-flex items-center gap-1">
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  aria-label={`Edit laboratory type ${row.name}`}
                  onClick={() => {
                    setEditingLt(row);
                    setLtCode(row.code);
                    setLtName(row.name);
                    setLtDesc(row.description);
                    setLtActive(row.is_active);
                    setLtError(null);
                    setLtOpen(true);
                  }}
                >
                  <Edit3 className="size-3.5" aria-hidden="true" />
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  aria-label={`Delete laboratory type ${row.name}`}
                  onClick={() => deleteLtMutation.mutate(row.id)}
                >
                  <Trash2
                    className="size-3.5 text-[var(--destructive)]"
                    aria-hidden="true"
                  />
                </Button>
              </div>
            ),
          },
        ]
      : []),
  ];

  const catColumns: DataTableColumn<AssetCategoryRecord>[] = [
    {
      id: "code",
      header: "Code",
      cell: (row) => <span className="font-mono text-[13px]">{row.code}</span>,
    },
    { id: "name", header: "Category Name", cell: (row) => row.name },
    {
      id: "parent",
      header: "Parent Category",
      cell: (row) =>
        row.parent_id
          ? (categoriesById.get(row.parent_id)?.name ?? row.parent_id)
          : "Root",
    },
    {
      id: "calib",
      header: "Calibration Required",
      cell: (row) => (
        <Badge variant={row.requires_calibration ? "info" : "neutral"}>
          {row.requires_calibration ? "Required" : "Optional"}
        </Badge>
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
    ...(canManageCategories
      ? [
          {
            id: "actions",
            header: "Actions",
            align: "right" as const,
            cell: (row: AssetCategoryRecord) => (
              <div className="inline-flex items-center gap-1">
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  aria-label={`Edit asset category ${row.name}`}
                  onClick={() => {
                    setEditingCat(row);
                    setCatCode(row.code);
                    setCatName(row.name);
                    setCatParentId(row.parent_id ?? "");
                    setCatCalib(row.requires_calibration);
                    setCatActive(row.is_active);
                    setCatError(null);
                    setCatOpen(true);
                  }}
                >
                  <Edit3 className="size-3.5" aria-hidden="true" />
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  aria-label={`Delete asset category ${row.name}`}
                  onClick={() => deleteCatMutation.mutate(row.id)}
                >
                  <Trash2
                    className="size-3.5 text-[var(--destructive)]"
                    aria-hidden="true"
                  />
                </Button>
              </div>
            ),
          },
        ]
      : []),
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Badge variant="labops">LabOps Shared Taxonomy</Badge>
          <h1 className="mt-2 text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
            Laboratory Types &amp; Equipment Categories
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Institution-wide classification standards for laboratories and equipment
            assets.
          </p>
        </div>

        {activeTab === "lab-types" && canManageLabTypes ? (
          <Button
            type="button"
            onClick={() => {
              setEditingLt(null);
              setLtCode("");
              setLtName("");
              setLtDesc("");
              setLtActive(true);
              setLtError(null);
              setLtOpen(true);
            }}
          >
            <Plus className="size-4" aria-hidden="true" />
            <span>New Laboratory Type</span>
          </Button>
        ) : null}

        {activeTab === "categories" && canManageCategories ? (
          <Button
            type="button"
            onClick={() => {
              setEditingCat(null);
              setCatCode("");
              setCatName("");
              setCatParentId("");
              setCatCalib(false);
              setCatActive(true);
              setCatError(null);
              setCatOpen(true);
            }}
          >
            <Plus className="size-4" aria-hidden="true" />
            <span>New Asset Category</span>
          </Button>
        ) : null}
      </div>

      {!isTenantAdminScope ? (
        <div
          role="note"
          className="flex items-start gap-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 p-3.5 text-[13px]"
        >
          <ShieldAlert
            className="mt-0.5 size-4 shrink-0 text-[var(--info)]"
            aria-hidden="true"
          />
          <p className="text-[var(--foreground)]">
            <strong>Read-only access:</strong> Shared taxonomy is managed centrally by
            Tenant Administrators. Campus and department managers can browse and select
            these classifications when registering laboratories or equipment.
          </p>
        </div>
      ) : null}

      {bannerError ? (
        <ErrorState
          title="Taxonomy operation failed"
          message={bannerError.message}
          requestId={bannerError.requestId}
        />
      ) : null}

      <Tabs
        tabs={[
          { id: "lab-types", label: "Laboratory Types", count: labTypes.length },
          { id: "categories", label: "Asset Categories", count: categories.length },
        ]}
        activeTab={activeTab}
        onChange={(id) => setActiveTab(id as "lab-types" | "categories")}
      />

      {activeTab === "lab-types" ? (
        <DataTable
          columns={ltColumns}
          rows={labTypes}
          getRowKey={(r) => r.id}
          isLoading={labTypesQuery.isLoading}
          emptyTitle="No laboratory types configured"
          emptyDescription="Add shared room classifications (for example Teaching Lab, Cleanroom, High Voltage)."
          emptyIcon={<Tags className="size-6" aria-hidden="true" />}
        />
      ) : (
        <DataTable
          columns={catColumns}
          rows={categories}
          getRowKey={(r) => r.id}
          isLoading={categoriesQuery.isLoading}
          emptyTitle="No equipment categories configured"
          emptyDescription="Create hierarchical equipment categories and mark calibration requirements."
          emptyIcon={<Tags className="size-6" aria-hidden="true" />}
        />
      )}

      <Dialog
        open={ltOpen}
        onClose={() => {
          setLtOpen(false);
          setLtError(null);
        }}
        title={editingLt ? "Edit Laboratory Type" : "New Laboratory Type"}
      >
        <form
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            setLtError(null);
            saveLtMutation.mutate();
          }}
          className="space-y-4"
        >
          {ltError ? (
            <ErrorState
              title={
                ltError.code === "DUPLICATE_RESOURCE"
                  ? "Duplicate laboratory type code"
                  : ltError.code === "VALIDATION_ERROR"
                    ? "Invalid laboratory type"
                    : "Unable to save laboratory type"
              }
              message={ltError.message}
              requestId={ltError.requestId}
            />
          ) : null}
          <div className="space-y-1.5">
            <label htmlFor="lt-code" className="block text-[13px] font-medium">
              Type Code
            </label>
            <Input
              id="lt-code"
              variant="monospace"
              required
              maxLength={32}
              value={ltCode}
              onChange={(e) => setLtCode(e.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="lt-name" className="block text-[13px] font-medium">
              Type Name
            </label>
            <Input
              id="lt-name"
              required
              maxLength={100}
              value={ltName}
              onChange={(e) => setLtName(e.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="lt-desc" className="block text-[13px] font-medium">
              Description
            </label>
            <Input
              id="lt-desc"
              value={ltDesc}
              onChange={(e) => setLtDesc(e.target.value)}
            />
          </div>
          <label className="flex items-center gap-2 text-[13px]">
            <input
              type="checkbox"
              checked={ltActive}
              onChange={(e) => setLtActive(e.target.checked)}
            />
            <span>Active for new laboratory selection</span>
          </label>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setLtOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" isLoading={saveLtMutation.isPending}>
              Save Laboratory Type
            </Button>
          </div>
        </form>
      </Dialog>

      <Dialog
        open={catOpen}
        onClose={() => {
          setCatOpen(false);
          setCatError(null);
        }}
        title={editingCat ? "Edit Asset Category" : "New Asset Category"}
      >
        <form
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            setCatError(null);
            saveCatMutation.mutate();
          }}
          className="space-y-4"
        >
          {catError ? (
            <ErrorState
              title={
                catError.code === "DUPLICATE_RESOURCE"
                  ? "Duplicate asset category code"
                  : catError.code === "VALIDATION_ERROR"
                    ? "Invalid category hierarchy"
                    : "Unable to save asset category"
              }
              message={catError.message}
              requestId={catError.requestId}
            />
          ) : null}
          <div className="space-y-1.5">
            <label htmlFor="cat-parent" className="block text-[13px] font-medium">
              Parent Category
            </label>
            <Select
              id="cat-parent"
              value={catParentId}
              onChange={(e) => setCatParentId(e.target.value)}
            >
              <option value="">None (Root Category)</option>
              {categories
                .filter((c) => c.id !== editingCat?.id)
                .map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.code} — {c.name}
                  </option>
                ))}
            </Select>
          </div>
          <div className="space-y-1.5">
            <label htmlFor="cat-code" className="block text-[13px] font-medium">
              Category Code
            </label>
            <Input
              id="cat-code"
              variant="monospace"
              required
              maxLength={40}
              value={catCode}
              onChange={(e) => setCatCode(e.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="cat-name" className="block text-[13px] font-medium">
              Category Name
            </label>
            <Input
              id="cat-name"
              required
              maxLength={120}
              value={catName}
              onChange={(e) => setCatName(e.target.value)}
            />
          </div>
          <div className="space-y-2">
            <label className="flex items-center gap-2 text-[13px]">
              <input
                type="checkbox"
                checked={catCalib}
                onChange={(e) => setCatCalib(e.target.checked)}
              />
              <span>Equipment in this category requires periodic calibration</span>
            </label>
            <label className="flex items-center gap-2 text-[13px]">
              <input
                type="checkbox"
                checked={catActive}
                onChange={(e) => setCatActive(e.target.checked)}
              />
              <span>Active category</span>
            </label>
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setCatOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" isLoading={saveCatMutation.isPending}>
              Save Category
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
