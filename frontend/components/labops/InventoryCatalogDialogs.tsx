"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { FormEvent, useState } from "react";

import { ErrorState } from "@/components/shared/ErrorState";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  createConsumable,
  createInventoryCategory,
  createInventoryLocation,
  listLaboratories,
  updateConsumable,
  updateInventoryCategory,
  updateInventoryLocation,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import { CampusRecord, DepartmentRecord, PaginatedResponse } from "@/lib/auth/types";
import {
  ConsumableRecord,
  InventoryCategoryRecord,
  InventoryLocationRecord,
} from "@/lib/types/labops";

function toFormError(err: unknown, fallback: string) {
  if (err instanceof LabOpsClientError) {
    return { message: err.message, requestId: err.requestId };
  }
  return { message: err instanceof Error ? err.message : fallback };
}

const VALID_3DP_NONNEG_RE = /^\d+(\.\d{1,3})?$/;

function InventoryCategoryForm({
  onClose,
  category,
  onSuccess,
}: {
  onClose: () => void;
  category?: InventoryCategoryRecord | null;
  onSuccess: (saved: InventoryCategoryRecord) => void;
}) {
  const isEdit = Boolean(category);
  const [code, setCode] = useState(category?.code ?? "");
  const [name, setName] = useState(category?.name ?? "");
  const [isActive, setIsActive] = useState(category?.is_active ?? true);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const mutation = useMutation({
    mutationFn: () =>
      isEdit && category
        ? updateInventoryCategory(category.id, {
            code: code.trim(),
            name: name.trim(),
            is_active: isActive,
          })
        : createInventoryCategory({
            code: code.trim(),
            name: name.trim(),
            is_active: isActive,
          }),
    onSuccess: (saved) => {
      onSuccess(saved);
      onClose();
    },
    onError: (err) => setError(toFormError(err, "Unable to save inventory category.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!code.trim() || !name.trim()) {
      setError({ message: "Category code and name are required." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title="Category save failed"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="inv-cat-code"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Category Code
          </label>
          <Input
            id="inv-cat-code"
            value={code}
            onChange={(e) => setCode(e.target.value)}
            maxLength={32}
            placeholder="REAGENT"
            required
          />
        </div>
        <div>
          <label
            htmlFor="inv-cat-name"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Category Name
          </label>
          <Input
            id="inv-cat-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={120}
            placeholder="Analytical Reagents"
            required
          />
        </div>
      </div>

      <label className="flex items-center gap-2 text-[13px] text-[var(--foreground)]">
        <input
          type="checkbox"
          checked={isActive}
          onChange={(e) => setIsActive(e.target.checked)}
          className="size-4 rounded border-[var(--border)]"
        />
        <span>Active category available for consumables</span>
      </label>

      <div className="flex justify-end gap-2 pt-2">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={mutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" disabled={mutation.isPending}>
          {mutation.isPending
            ? "Saving..."
            : isEdit
              ? "Update Category"
              : "Create Category"}
        </Button>
      </div>
    </form>
  );
}

export function InventoryCategoryDialog({
  open,
  onClose,
  category,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  category?: InventoryCategoryRecord | null;
  onSuccess: (saved: InventoryCategoryRecord) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={category ? "Edit Inventory Category" : "Add Inventory Category"}
      description="Organize laboratory consumables for procurement and reorder tracking."
      className="max-w-lg"
    >
      {open ? (
        <InventoryCategoryForm
          key={category?.id ?? "new-inv-category"}
          onClose={onClose}
          category={category}
          onSuccess={onSuccess}
        />
      ) : null}
    </Dialog>
  );
}

function ConsumableForm({
  onClose,
  consumable,
  categories,
  onSuccess,
}: {
  onClose: () => void;
  consumable?: ConsumableRecord | null;
  categories: InventoryCategoryRecord[];
  onSuccess: (saved: ConsumableRecord) => void;
}) {
  const isEdit = Boolean(consumable);
  const activeCategories = categories.filter(
    (c) => c.is_active || c.id === consumable?.category_id
  );
  const [categoryId, setCategoryId] = useState(
    consumable?.category_id ?? activeCategories[0]?.id ?? ""
  );
  const [sku, setSku] = useState(consumable?.sku ?? "");
  const [name, setName] = useState(consumable?.name ?? "");
  const [uom, setUom] = useState(consumable?.unit_of_measure ?? "UNITS");
  const [minThreshold, setMinThreshold] = useState(
    consumable?.minimum_threshold ?? "0.000"
  );
  const [description, setDescription] = useState(consumable?.description ?? "");
  const [isActive, setIsActive] = useState(consumable?.is_active ?? true);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const mutation = useMutation({
    mutationFn: () =>
      isEdit && consumable
        ? updateConsumable(consumable.id, {
            expected_updated_at: consumable.updated_at,
            category_id: categoryId,
            sku: sku.trim(),
            name: name.trim(),
            unit_of_measure: uom.trim(),
            minimum_threshold: minThreshold.trim(),
            description: description.trim(),
            is_active: isActive,
          })
        : createConsumable({
            category_id: categoryId,
            sku: sku.trim(),
            name: name.trim(),
            unit_of_measure: uom.trim() || "UNITS",
            minimum_threshold: minThreshold.trim() || "0.000",
            description: description.trim(),
            is_active: isActive,
          }),
    onSuccess: (saved) => {
      onSuccess(saved);
      onClose();
    },
    onError: (err) => setError(toFormError(err, "Unable to save consumable item.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!categoryId || !sku.trim() || !name.trim()) {
      setError({ message: "Category, SKU, and item name are required." });
      return;
    }
    const cleanThresh = minThreshold.trim() || "0.000";
    if (!VALID_3DP_NONNEG_RE.test(cleanThresh)) {
      setError({
        message:
          "Minimum threshold must be a non-negative decimal with up to 3 decimal places.",
      });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title="Consumable save failed"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="cons-sku"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            SKU / Item Code
          </label>
          <Input
            id="cons-sku"
            value={sku}
            onChange={(e) => setSku(e.target.value)}
            maxLength={64}
            placeholder="CHEM-HCL-500ML"
            required
          />
        </div>
        <div>
          <label
            htmlFor="cons-cat"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Category
          </label>
          <Select
            id="cons-cat"
            value={categoryId}
            onChange={(e) => setCategoryId(e.target.value)}
            required
          >
            <option value="">Select category...</option>
            {activeCategories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.code} — {c.name}
              </option>
            ))}
          </Select>
        </div>
      </div>

      <div>
        <label
          htmlFor="cons-name"
          className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
        >
          Item Name
        </label>
        <Input
          id="cons-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={180}
          placeholder="Hydrochloric Acid (AR Grade)"
          required
        />
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="cons-uom"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Unit of Measure
          </label>
          <Input
            id="cons-uom"
            value={uom}
            onChange={(e) => setUom(e.target.value)}
            maxLength={24}
            placeholder="UNITS / ML / GRAMS"
            required
          />
        </div>
        <div>
          <label
            htmlFor="cons-threshold"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Minimum Stock Threshold
          </label>
          <Input
            id="cons-threshold"
            value={minThreshold}
            onChange={(e) => setMinThreshold(e.target.value)}
            placeholder="5.000"
            required
          />
        </div>
      </div>

      <div>
        <label
          htmlFor="cons-desc"
          className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
        >
          Storage & Handling Notes
        </label>
        <textarea
          id="cons-desc"
          rows={2}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          placeholder="Store in acid-resistant ventilated cabinet below 25C."
          className="w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[13px] text-[var(--foreground)] focus:outline-none focus:ring-2 focus:ring-[var(--ring)]"
        />
      </div>

      <label className="flex items-center gap-2 text-[13px] text-[var(--foreground)]">
        <input
          type="checkbox"
          checked={isActive}
          onChange={(e) => setIsActive(e.target.checked)}
          className="size-4 rounded border-[var(--border)]"
        />
        <span>Active consumable open for stock movements</span>
      </label>

      <div className="flex justify-end gap-2 pt-2">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={mutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" disabled={mutation.isPending}>
          {mutation.isPending
            ? "Saving..."
            : isEdit
              ? "Update Consumable"
              : "Create Consumable"}
        </Button>
      </div>
    </form>
  );
}

export function ConsumableDialog({
  open,
  onClose,
  consumable,
  categories,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  consumable?: ConsumableRecord | null;
  categories: InventoryCategoryRecord[];
  onSuccess: (saved: ConsumableRecord) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={consumable ? "Edit Consumable" : "Register Consumable"}
      description="Define item specifications, 3-decimal stock units, and low-stock alert threshold."
      className="max-w-lg"
    >
      {open ? (
        <ConsumableForm
          key={consumable?.id ?? "new-consumable"}
          onClose={onClose}
          consumable={consumable}
          categories={categories}
          onSuccess={onSuccess}
        />
      ) : null}
    </Dialog>
  );
}

function InventoryLocationForm({
  onClose,
  location,
  onSuccess,
}: {
  onClose: () => void;
  location?: InventoryLocationRecord | null;
  onSuccess: (saved: InventoryLocationRecord) => void;
}) {
  const { auth } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const isEdit = Boolean(location);

  const [campusId, setCampusId] = useState(
    location?.campus_id ?? auth?.membership?.primary_campus_id ?? ""
  );
  const [departmentId, setDepartmentId] = useState(
    location?.department_id ?? auth?.membership?.primary_department_id ?? ""
  );
  const [laboratoryId, setLaboratoryId] = useState(location?.laboratory_id ?? "");
  const [code, setCode] = useState(location?.code ?? "");
  const [name, setName] = useState(location?.name ?? "");
  const [isActive, setIsActive] = useState(location?.is_active ?? true);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const campusesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-loc-campuses")
      : ["idle", "inv-loc-campuses"],
    queryFn: () =>
      apiFetch<PaginatedResponse<CampusRecord>>("/organization/campuses/?page_size=100"),
    enabled: Boolean(tenantId) && !isEdit,
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-loc-depts", campusId)
      : ["idle", "inv-loc-depts", campusId],
    queryFn: () =>
      apiFetch<PaginatedResponse<DepartmentRecord>>(
        `/organization/departments/?page_size=100${campusId ? `&campus_id=${encodeURIComponent(campusId)}` : ""}`
      ),
    enabled: Boolean(tenantId),
  });

  const labsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-loc-labs", campusId, departmentId)
      : ["idle", "inv-loc-labs", campusId, departmentId],
    queryFn: () =>
      listLaboratories({
        page_size: 100,
        campus_id: campusId || undefined,
        department_id: departmentId || undefined,
      }),
    enabled: Boolean(tenantId),
  });

  const campuses = campusesQuery.data?.results ?? [];
  const departments = departmentsQuery.data?.results ?? [];
  const labs = labsQuery.data?.results ?? [];

  const mutation = useMutation({
    mutationFn: () =>
      isEdit && location
        ? updateInventoryLocation(location.id, {
            department_id: departmentId || null,
            laboratory_id: laboratoryId || null,
            code: code.trim(),
            name: name.trim(),
            is_active: isActive,
          })
        : createInventoryLocation({
            campus_id: campusId,
            department_id: departmentId || null,
            laboratory_id: laboratoryId || null,
            code: code.trim(),
            name: name.trim(),
            is_active: isActive,
          }),
    onSuccess: (saved) => {
      onSuccess(saved);
      onClose();
    },
    onError: (err) => setError(toFormError(err, "Unable to save inventory location.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!campusId || !code.trim() || !name.trim()) {
      setError({ message: "Campus, location code, and name are required." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title="Location save failed"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="inv-loc-code"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Store Code
          </label>
          <Input
            id="inv-loc-code"
            value={code}
            onChange={(e) => setCode(e.target.value)}
            maxLength={32}
            placeholder="STORE-A"
            required
          />
        </div>
        <div>
          <label
            htmlFor="inv-loc-name"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Store / Cabinet Name
          </label>
          <Input
            id="inv-loc-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={140}
            placeholder="Central Chemistry Store"
            required
          />
        </div>
      </div>

      {!isEdit ? (
        <div>
          <label
            htmlFor="inv-loc-campus"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Campus
          </label>
          <Select
            id="inv-loc-campus"
            value={campusId}
            onChange={(e) => {
              setCampusId(e.target.value);
              setDepartmentId("");
              setLaboratoryId("");
            }}
            required
          >
            <option value="">Select campus...</option>
            {campuses.map((c) => (
              <option key={c.id} value={c.id}>
                {c.code} — {c.name}
              </option>
            ))}
          </Select>
        </div>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="inv-loc-dept"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Department (Optional)
          </label>
          <Select
            id="inv-loc-dept"
            value={departmentId}
            onChange={(e) => {
              setDepartmentId(e.target.value);
              setLaboratoryId("");
            }}
          >
            <option value="">Campus-wide central store</option>
            {departments.map((d) => (
              <option key={d.id} value={d.id}>
                {d.code} — {d.name}
              </option>
            ))}
          </Select>
        </div>
        <div>
          <label
            htmlFor="inv-loc-lab"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Laboratory (Optional)
          </label>
          <Select
            id="inv-loc-lab"
            value={laboratoryId}
            onChange={(e) => setLaboratoryId(e.target.value)}
          >
            <option value="">None / Standalone Store</option>
            {labs.map((l) => (
              <option key={l.id} value={l.id}>
                {l.code} — {l.name}
              </option>
            ))}
          </Select>
        </div>
      </div>

      <label className="flex items-center gap-2 text-[13px] text-[var(--foreground)]">
        <input
          type="checkbox"
          checked={isActive}
          onChange={(e) => setIsActive(e.target.checked)}
          className="size-4 rounded border-[var(--border)]"
        />
        <span>Active location (included in low-stock totals & stock movements)</span>
      </label>

      <div className="flex justify-end gap-2 pt-2">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={mutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" disabled={mutation.isPending}>
          {mutation.isPending
            ? "Saving..."
            : isEdit
              ? "Update Location"
              : "Create Location"}
        </Button>
      </div>
    </form>
  );
}

export function InventoryLocationDialog({
  open,
  onClose,
  location,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  location?: InventoryLocationRecord | null;
  onSuccess: (saved: InventoryLocationRecord) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={location ? "Edit Inventory Location" : "Add Inventory Location"}
      description="Configure campus, department, or laboratory storage cabinets."
      className="max-w-lg"
    >
      {open ? (
        <InventoryLocationForm
          key={location?.id ?? "new-inv-location"}
          onClose={onClose}
          location={location}
          onSuccess={onSuccess}
        />
      ) : null}
    </Dialog>
  );
}
