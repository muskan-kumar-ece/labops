"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { FormEvent, useState } from "react";

import { ErrorState } from "@/components/shared/ErrorState";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  createAsset,
  listAssetCategories,
  listLaboratories,
  listSuppliersSelector,
  updateAsset,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import { AssetBookingMode, AssetCondition, AssetRecord } from "@/lib/types/labops";

export interface AssetFormDialogProps {
  open: boolean;
  onClose: () => void;
  editing: AssetRecord | null;
  defaultLaboratoryId?: string;
  onSuccess: (asset: AssetRecord, impactedBookingsCount?: number) => void;
  onRefreshStale?: () => void;
}

export function AssetFormDialog({
  open,
  onClose,
  editing,
  defaultLaboratoryId,
  onSuccess,
  onRefreshStale,
}: AssetFormDialogProps) {
  const { auth } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";

  const [laboratoryId, setLaboratoryId] = useState(
    editing?.laboratory_id ?? defaultLaboratoryId ?? ""
  );
  const [categoryId, setCategoryId] = useState(editing?.category_id ?? "");
  const [supplierId, setSupplierId] = useState(editing?.supplier_id ?? "");
  const [assetCode, setAssetCode] = useState(editing?.asset_code ?? "");
  const [name, setName] = useState(editing?.name ?? "");
  const [manufacturer, setManufacturer] = useState(editing?.manufacturer ?? "");
  const [modelNumber, setModelNumber] = useState(editing?.model_number ?? "");
  const [serialNumber, setSerialNumber] = useState(editing?.serial_number ?? "");
  const [purchaseDate, setPurchaseDate] = useState(editing?.purchase_date ?? "");
  const [warrantyExpiry, setWarrantyExpiry] = useState(editing?.warranty_expiry ?? "");
  const [costRupees, setCostRupees] = useState(
    editing?.purchase_cost_paise !== null && editing?.purchase_cost_paise !== undefined
      ? String(editing.purchase_cost_paise / 100)
      : ""
  );
  const [condition, setCondition] = useState<AssetCondition>(
    editing?.condition ?? "GOOD"
  );
  const [bookingMode, setBookingMode] = useState<AssetBookingMode>(
    editing?.booking_mode ?? "FOLLOW_LAB_LOCK"
  );
  const [isBookable, setIsBookable] = useState(editing?.is_bookable ?? true);
  const [specifications, setSpecifications] = useState(editing?.specifications ?? "");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<{
    message: string;
    code?: string;
    requestId?: string;
  } | null>(null);

  const labsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-asset-form-labs")
      : ["idle", "asset-form-labs"],
    queryFn: () => listLaboratories({ page_size: 100 }),
    enabled: open && Boolean(tenantId) && !editing,
  });

  const categoriesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-asset-form-categories")
      : ["idle", "asset-form-categories"],
    queryFn: () => listAssetCategories({ page_size: 100, is_active: true }),
    enabled: open && Boolean(tenantId),
  });

  const suppliersQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-asset-form-suppliers")
      : ["idle", "asset-form-suppliers"],
    queryFn: () => listSuppliersSelector(),
    enabled: open && Boolean(tenantId),
  });

  const saveMutation = useMutation({
    mutationFn: async () => {
      const trimmedCost = costRupees.trim();
      const parsedCostPaise =
        trimmedCost === "" ? null : Math.max(0, Math.round(Number(trimmedCost) * 100));

      if (editing) {
        return updateAsset(editing.id, {
          expected_updated_at: editing.updated_at,
          category_id: categoryId || undefined,
          supplier_id: supplierId || null,
          asset_code: assetCode.trim(),
          name: name.trim(),
          manufacturer: manufacturer.trim(),
          model_number: modelNumber.trim(),
          serial_number: serialNumber.trim(),
          purchase_date: purchaseDate || null,
          purchase_cost_paise: parsedCostPaise,
          warranty_expiry: warrantyExpiry || null,
          condition,
          is_bookable: isBookable,
          booking_mode: bookingMode,
          specifications: specifications.trim(),
          reason: reason.trim(),
        });
      }
      const created = await createAsset({
        laboratory_id: laboratoryId,
        category_id: categoryId,
        supplier_id: supplierId || null,
        asset_code: assetCode.trim(),
        name: name.trim(),
        manufacturer: manufacturer.trim(),
        model_number: modelNumber.trim(),
        serial_number: serialNumber.trim(),
        purchase_date: purchaseDate || null,
        purchase_cost_paise: parsedCostPaise,
        warranty_expiry: warrantyExpiry || null,
        condition,
        is_bookable: isBookable,
        booking_mode: bookingMode,
        specifications: specifications.trim(),
      });
      return {
        asset: created,
        history_entry_id: null,
        impacted_bookings_count: 0,
        impacted_booking_ids: [],
      };
    },
    onSuccess: (res) => {
      setError(null);
      onSuccess(res.asset, res.impacted_bookings_count);
    },
    onError: (err) => {
      if (err instanceof LabOpsClientError) {
        setError({
          message: err.message,
          code: err.code,
          requestId: err.requestId,
        });
      } else {
        setError({ message: "Unable to save asset record." });
      }
    },
  });

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    saveMutation.mutate();
  }

  const eligibleLabs = (labsQuery.data?.results ?? []).filter(
    (l) => l.status !== "INACTIVE"
  );
  const categories = categoriesQuery.data?.results ?? [];
  const suppliers = suppliersQuery.data?.results ?? [];

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={editing ? `Edit Asset (${editing.asset_code})` : "Register Equipment Asset"}
      description={
        editing
          ? "Update technical specifications or condition. Use lifecycle actions to change status or move rooms."
          : "Register equipment inside an authorized laboratory. An opaque QR code is generated automatically."
      }
      className="max-w-2xl"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error ? (
          <ErrorState
            title={
              error.code === "QUOTA_EXCEEDED"
                ? "Asset quota reached"
                : error.code === "OPTIMISTIC_CONCURRENCY_CONFLICT"
                  ? "Concurrent edit conflict"
                  : "Unable to save asset"
            }
            message={error.message}
            requestId={error.requestId}
            onRetry={
              error.code === "OPTIMISTIC_CONCURRENCY_CONFLICT"
                ? onRefreshStale
                : undefined
            }
          />
        ) : null}

        <div className="grid gap-3 sm:grid-cols-2">
          {!editing ? (
            <div className="space-y-1.5">
              <label
                htmlFor="asset-lab"
                className="block text-[13px] font-medium text-[var(--foreground)]"
              >
                Laboratory
              </label>
              <Select
                id="asset-lab"
                required
                value={laboratoryId}
                onChange={(e) => setLaboratoryId(e.target.value)}
              >
                <option value="">Select laboratory...</option>
                {eligibleLabs.map((l) => (
                  <option key={l.id} value={l.id}>
                    {l.code} — {l.name}
                  </option>
                ))}
              </Select>
            </div>
          ) : null}

          <div className="space-y-1.5">
            <label
              htmlFor="asset-category"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Equipment Category
            </label>
            <Select
              id="asset-category"
              required
              value={categoryId}
              onChange={(e) => setCategoryId(e.target.value)}
            >
              <option value="">Select category...</option>
              {categories.map((cat) => (
                <option key={cat.id} value={cat.id}>
                  {cat.code} — {cat.name}
                </option>
              ))}
            </Select>
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="asset-supplier"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Supplier (read-only selector)
            </label>
            <Select
              id="asset-supplier"
              value={supplierId}
              onChange={(e) => setSupplierId(e.target.value)}
            >
              <option value="">None specified</option>
              {suppliers.map((sup) => (
                <option key={sup.id} value={sup.id}>
                  {sup.name}
                </option>
              ))}
            </Select>
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-3">
          <div className="space-y-1.5">
            <label
              htmlFor="asset-code"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Asset Code
            </label>
            <Input
              id="asset-code"
              variant="monospace"
              required
              maxLength={64}
              placeholder="AST-SPEC-001"
              value={assetCode}
              onChange={(e) => setAssetCode(e.target.value)}
            />
          </div>
          <div className="space-y-1.5 sm:col-span-2">
            <label
              htmlFor="asset-name"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Asset Name
            </label>
            <Input
              id="asset-name"
              required
              maxLength={200}
              placeholder="Agilent Cary 630 FTIR Spectrometer"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-3">
          <div className="space-y-1.5">
            <label
              htmlFor="asset-manufacturer"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Manufacturer
            </label>
            <Input
              id="asset-manufacturer"
              maxLength={120}
              value={manufacturer}
              onChange={(e) => setManufacturer(e.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <label
              htmlFor="asset-model"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Model Number
            </label>
            <Input
              id="asset-model"
              maxLength={120}
              value={modelNumber}
              onChange={(e) => setModelNumber(e.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <label
              htmlFor="asset-serial"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Serial Number
            </label>
            <Input
              id="asset-serial"
              variant="monospace"
              maxLength={120}
              value={serialNumber}
              onChange={(e) => setSerialNumber(e.target.value)}
            />
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-3">
          <div className="space-y-1.5">
            <label
              htmlFor="asset-purchase-date"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Purchase Date
            </label>
            <Input
              id="asset-purchase-date"
              type="date"
              value={purchaseDate}
              onChange={(e) => setPurchaseDate(e.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <label
              htmlFor="asset-cost"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Cost (INR)
            </label>
            <Input
              id="asset-cost"
              type="number"
              min={0}
              step="0.01"
              placeholder="0.00"
              value={costRupees}
              onChange={(e) => setCostRupees(e.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <label
              htmlFor="asset-warranty"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Warranty Expiry
            </label>
            <Input
              id="asset-warranty"
              type="date"
              value={warrantyExpiry}
              onChange={(e) => setWarrantyExpiry(e.target.value)}
            />
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <label
              htmlFor="asset-condition"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Physical Condition
            </label>
            <Select
              id="asset-condition"
              value={condition}
              onChange={(e) => setCondition(e.target.value as AssetCondition)}
            >
              <option value="EXCELLENT">Excellent</option>
              <option value="GOOD">Good</option>
              <option value="FAIR">Fair</option>
              <option value="POOR">Poor</option>
              <option value="DAMAGED">Damaged</option>
            </Select>
          </div>
          <div className="space-y-1.5">
            <label
              htmlFor="asset-booking-mode"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Booking Lock Mode
            </label>
            <Select
              id="asset-booking-mode"
              value={bookingMode}
              onChange={(e) => setBookingMode(e.target.value as AssetBookingMode)}
            >
              <option value="FOLLOW_LAB_LOCK">Follow Parent Lab Lock</option>
              <option value="EXCLUSIVE_INDEPENDENT">Exclusive Independent Booking</option>
            </Select>
          </div>
        </div>

        <label className="flex cursor-pointer items-center gap-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/40 p-3 text-[13px]">
          <input
            type="checkbox"
            className="size-4 rounded border-[var(--border-strong)]"
            checked={isBookable}
            onChange={(e) => setIsBookable(e.target.checked)}
          />
          <span className="font-medium text-[var(--foreground)]">
            Allow individual asset booking requests
          </span>
        </label>

        <div className="space-y-1.5">
          <label
            htmlFor="asset-specs"
            className="block text-[13px] font-medium text-[var(--foreground)]"
          >
            Technical Specifications
          </label>
          <textarea
            id="asset-specs"
            rows={2}
            value={specifications}
            onChange={(e) => setSpecifications(e.target.value)}
            placeholder="Wavelength range, power rating, calibration tolerance..."
            className="w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[14px] text-[var(--foreground)] placeholder:text-[var(--muted-foreground)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
          />
        </div>

        {editing ? (
          <div className="space-y-1.5">
            <label
              htmlFor="asset-edit-reason"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Update Reason {condition !== editing.condition ? "(logged to history)" : ""}
            </label>
            <Input
              id="asset-edit-reason"
              placeholder="Summary of update or inspection finding"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </div>
        ) : null}

        <div className="flex items-center justify-end gap-2 pt-2">
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" isLoading={saveMutation.isPending}>
            {editing ? "Save Asset" : "Register Asset"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
