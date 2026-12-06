"use client";

import { useMutation } from "@tanstack/react-query";
import { CheckCircle2, FileUp } from "lucide-react";
import { ChangeEvent, FormEvent, useState } from "react";

import { ErrorState } from "@/components/shared/ErrorState";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  LABOPS_PURCHASE_INVOICE_ALLOWED_EXTENSIONS,
  attachPurchaseInvoice,
  createPurchaseRecord,
  createSubmissionIdempotencyKey,
  createSupplier,
  rupeesInputToPaise,
  updateSupplier,
  uploadPurchaseInvoice,
  validateLabopsUploadFile,
} from "@/lib/api/labops";
import {
  AssetRecord,
  ConsumableRecord,
  InventoryLocationRecord,
  PurchaseRecordItem,
  SupplierRecord,
} from "@/lib/types/labops";

function toFormError(err: unknown, fallback: string) {
  if (err instanceof LabOpsClientError) {
    return { message: err.message, requestId: err.requestId };
  }
  return { message: err instanceof Error ? err.message : fallback };
}

const VALID_3DP_POS_RE = /^\d+(\.\d{1,3})?$/;

function SupplierForm({
  onClose,
  supplier,
  onSuccess,
}: {
  onClose: () => void;
  supplier?: SupplierRecord | null;
  onSuccess: (saved: SupplierRecord) => void;
}) {
  const isEdit = Boolean(supplier);
  const [name, setName] = useState(supplier?.name ?? "");
  const [gstin, setGstin] = useState(supplier?.gstin ?? "");
  const [contactName, setContactName] = useState(supplier?.contact_name ?? "");
  const [email, setEmail] = useState(supplier?.email ?? "");
  const [phone, setPhone] = useState(supplier?.phone ?? "");
  const [address, setAddress] = useState(supplier?.address ?? "");
  const [isActive, setIsActive] = useState(supplier?.is_active ?? true);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const mutation = useMutation({
    mutationFn: () =>
      isEdit && supplier
        ? updateSupplier(supplier.id, {
            name: name.trim(),
            gstin: gstin.trim() || null,
            contact_name: contactName.trim(),
            email: email.trim(),
            phone: phone.trim(),
            address: address.trim(),
            is_active: isActive,
          })
        : createSupplier({
            name: name.trim(),
            gstin: gstin.trim() || null,
            contact_name: contactName.trim(),
            email: email.trim(),
            phone: phone.trim(),
            address: address.trim(),
            is_active: isActive,
          }),
    onSuccess: (saved) => {
      onSuccess(saved);
      onClose();
    },
    onError: (err) => setError(toFormError(err, "Unable to save supplier.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!name.trim()) {
      setError({ message: "Supplier legal or trade name is required." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title="Supplier save failed"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="sup-name"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Vendor Name
          </label>
          <Input
            id="sup-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={180}
            placeholder="Bharat Scientific Instruments Pvt. Ltd."
            required
          />
        </div>
        <div>
          <label
            htmlFor="sup-gstin"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            GSTIN (Optional)
          </label>
          <Input
            id="sup-gstin"
            value={gstin}
            onChange={(e) => setGstin(e.target.value)}
            maxLength={15}
            placeholder="29ABCDE1234F1Z5"
          />
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <div>
          <label
            htmlFor="sup-contact"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Contact Person
          </label>
          <Input
            id="sup-contact"
            value={contactName}
            onChange={(e) => setContactName(e.target.value)}
            maxLength={120}
          />
        </div>
        <div>
          <label
            htmlFor="sup-email"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Email
          </label>
          <Input
            id="sup-email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            maxLength={254}
          />
        </div>
        <div>
          <label
            htmlFor="sup-phone"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Phone
          </label>
          <Input
            id="sup-phone"
            value={phone}
            onChange={(e) => setPhone(e.target.value)}
            maxLength={24}
          />
        </div>
      </div>

      <div>
        <label
          htmlFor="sup-address"
          className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
        >
          Registered Address
        </label>
        <textarea
          id="sup-address"
          rows={2}
          value={address}
          onChange={(e) => setAddress(e.target.value)}
          placeholder="Industrial Estate, Bengaluru 560001"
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
        <span>Active vendor available in asset & purchase forms</span>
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
              ? "Update Supplier"
              : "Create Supplier"}
        </Button>
      </div>
    </form>
  );
}

export function SupplierDialog({
  open,
  onClose,
  supplier,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  supplier?: SupplierRecord | null;
  onSuccess: (saved: SupplierRecord) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={supplier ? "Edit Supplier" : "Add Supplier"}
      description="Manage verified laboratory equipment and consumable suppliers."
      className="max-w-lg"
    >
      {open ? (
        <SupplierForm
          key={supplier?.id ?? "new-supplier"}
          onClose={onClose}
          supplier={supplier}
          onSuccess={onSuccess}
        />
      ) : null}
    </Dialog>
  );
}

function PurchaseRecordForm({
  onClose,
  suppliers,
  consumables,
  assets,
  locations,
  onSuccess,
}: {
  onClose: () => void;
  suppliers: SupplierRecord[];
  consumables: ConsumableRecord[];
  assets: AssetRecord[];
  locations: InventoryLocationRecord[];
  onSuccess: (saved: PurchaseRecordItem) => void;
}) {
  const activeSuppliers = suppliers.filter((s) => s.is_active);
  const activeConsumables = consumables.filter((c) => c.is_active);
  const activeLocations = locations.filter((l) => l.is_active);

  const [itemKind, setItemKind] = useState<"CONSUMABLE" | "ASSET">("CONSUMABLE");
  const [supplierId, setSupplierId] = useState(activeSuppliers[0]?.id ?? "");
  const [consumableId, setConsumableId] = useState(activeConsumables[0]?.id ?? "");
  const [assetId, setAssetId] = useState(assets[0]?.id ?? "");
  const effectiveSupplierId = supplierId || activeSuppliers[0]?.id || "";
  const effectiveConsumableId = consumableId || activeConsumables[0]?.id || "";
  const effectiveAssetId = assetId || assets[0]?.id || "";
  const [locationId, setLocationId] = useState("");
  const [invoiceRef, setInvoiceRef] = useState("");
  const [purchaseDate, setPurchaseDate] = useState(() =>
    new Date().toISOString().slice(0, 10)
  );
  const [quantity, setQuantity] = useState("1.000");
  const [costRupees, setCostRupees] = useState("0.00");
  const [invoiceFileId, setInvoiceFileId] = useState<string | null>(null);
  const [uploadedFilename, setUploadedFilename] = useState("");
  const [uploading, setUploading] = useState(false);
  const [idempotencyKey, setIdempotencyKey] = useState(createSubmissionIdempotencyKey);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  function resetKey() {
    setIdempotencyKey(createSubmissionIdempotencyKey());
  }

  async function handleInvoiceUpload(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) {
      return;
    }
    setError(null);
    try {
      validateLabopsUploadFile(file, LABOPS_PURCHASE_INVOICE_ALLOWED_EXTENSIONS);
      setUploading(true);
      const confirmed = await uploadPurchaseInvoice({ file });
      setInvoiceFileId(confirmed.id);
      setUploadedFilename(confirmed.original_filename);
      resetKey();
    } catch (err) {
      setError(toFormError(err, "Unable to upload purchase invoice PDF."));
    } finally {
      setUploading(false);
    }
  }

  const mutation = useMutation({
    mutationFn: () => {
      const totalPaise = rupeesInputToPaise(costRupees);
      return createPurchaseRecord(
        {
          supplier_id: effectiveSupplierId,
          consumable_id: itemKind === "CONSUMABLE" ? effectiveConsumableId : null,
          asset_id: itemKind === "ASSET" ? effectiveAssetId : null,
          location_id: itemKind === "CONSUMABLE" && locationId ? locationId : null,
          invoice_reference: invoiceRef.trim(),
          purchase_date: purchaseDate,
          quantity: quantity.trim(),
          total_cost_paise: totalPaise,
          invoice_file_id: invoiceFileId,
        },
        { idempotencyKey }
      );
    },
    onSuccess: (saved) => {
      onSuccess(saved);
      onClose();
    },
    onError: (err) => setError(toFormError(err, "Unable to record purchase.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!effectiveSupplierId || !purchaseDate) {
      setError({ message: "Supplier and purchase date are required." });
      return;
    }
    if (itemKind === "CONSUMABLE" && !effectiveConsumableId) {
      setError({ message: "Select a consumable item." });
      return;
    }
    if (itemKind === "ASSET" && !effectiveAssetId) {
      setError({ message: "Select an equipment asset." });
      return;
    }
    const cleanQty = quantity.trim();
    if (!VALID_3DP_POS_RE.test(cleanQty) || Number(cleanQty) <= 0) {
      setError({
        message: "Quantity must be greater than zero (up to 3 decimals).",
      });
      return;
    }
    try {
      rupeesInputToPaise(costRupees);
    } catch (err) {
      setError({
        message:
          err instanceof Error
            ? err.message
            : "Total cost in INR must be a valid non-negative amount.",
      });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title="Purchase record failed"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="po-kind"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Procurement Item Type
          </label>
          <Select
            id="po-kind"
            value={itemKind}
            onChange={(e) => {
              setItemKind(e.target.value as "CONSUMABLE" | "ASSET");
              setLocationId("");
              resetKey();
            }}
          >
            <option value="CONSUMABLE">Consumable Stock</option>
            <option value="ASSET">Equipment Asset</option>
          </Select>
        </div>

        <div>
          <label
            htmlFor="po-supplier"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Supplier
          </label>
          <Select
            id="po-supplier"
            value={effectiveSupplierId}
            onChange={(e) => {
              setSupplierId(e.target.value);
              resetKey();
            }}
            required
          >
            <option value="">Select supplier...</option>
            {activeSuppliers.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </Select>
        </div>
      </div>

      {itemKind === "CONSUMABLE" ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label
              htmlFor="po-consumable"
              className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
            >
              Consumable Item
            </label>
            <Select
              id="po-consumable"
              value={effectiveConsumableId}
              onChange={(e) => {
                setConsumableId(e.target.value);
                resetKey();
              }}
              required
            >
              <option value="">Select consumable...</option>
              {activeConsumables.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.sku} — {c.name} ({c.unit_of_measure})
                </option>
              ))}
            </Select>
          </div>
          <div>
            <label
              htmlFor="po-location"
              className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
            >
              Atomic Stock Receipt Store (Optional)
            </label>
            <Select
              id="po-location"
              value={locationId}
              onChange={(e) => {
                setLocationId(e.target.value);
                resetKey();
              }}
            >
              <option value="">Record PO only (receive later)</option>
              {activeLocations.map((l) => (
                <option key={l.id} value={l.id}>
                  Receive now into {l.code} — {l.name}
                </option>
              ))}
            </Select>
          </div>
        </div>
      ) : (
        <div>
          <label
            htmlFor="po-asset"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Equipment Asset
          </label>
          <Select
            id="po-asset"
            value={effectiveAssetId}
            onChange={(e) => {
              setAssetId(e.target.value);
              resetKey();
            }}
            required
          >
            <option value="">Select equipment asset...</option>
            {assets.map((a) => (
              <option key={a.id} value={a.id}>
                {a.asset_code} — {a.name}
              </option>
            ))}
          </Select>
        </div>
      )}

      <div className="grid gap-3 sm:grid-cols-3">
        <div>
          <label
            htmlFor="po-date"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Purchase Date
          </label>
          <Input
            id="po-date"
            type="date"
            value={purchaseDate}
            onChange={(e) => {
              setPurchaseDate(e.target.value);
              resetKey();
            }}
            required
          />
        </div>
        <div>
          <label
            htmlFor="po-qty"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Quantity
          </label>
          <Input
            id="po-qty"
            value={quantity}
            onChange={(e) => {
              setQuantity(e.target.value);
              resetKey();
            }}
            placeholder="10.000"
            required
          />
        </div>
        <div>
          <label
            htmlFor="po-cost"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Total Cost (INR)
          </label>
          <Input
            id="po-cost"
            value={costRupees}
            onChange={(e) => {
              setCostRupees(e.target.value);
              resetKey();
            }}
            placeholder="4500.00"
            required
          />
        </div>
      </div>

      <div>
        <label
          htmlFor="po-ref"
          className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
        >
          Invoice / PO Reference
        </label>
        <Input
          id="po-ref"
          value={invoiceRef}
          onChange={(e) => {
            setInvoiceRef(e.target.value);
            resetKey();
          }}
          maxLength={100}
          placeholder="PO-2026-0142"
        />
      </div>

      <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/40 p-3">
        <label
          htmlFor="po-invoice-file"
          className="mb-1.5 flex items-center gap-2 text-[13px] font-medium text-[var(--foreground)]"
        >
          <FileUp className="size-4 text-[var(--primary)]" aria-hidden="true" />
          <span>Attach Supplier Bill PDF (Optional)</span>
        </label>
        <Input
          id="po-invoice-file"
          type="file"
          accept=".pdf,.png,.jpg,.jpeg,.webp,application/pdf,image/png,image/jpeg,image/webp"
          onChange={handleInvoiceUpload}
          disabled={uploading}
        />
        {uploading ? (
          <p className="mt-1.5 text-[12px] text-[var(--muted-foreground)]">
            Uploading & verifying bill via private S3 pipeline...
          </p>
        ) : null}
        {uploadedFilename ? (
          <p className="mt-1.5 flex items-center gap-1.5 text-[12px] text-emerald-700">
            <CheckCircle2 className="size-3.5" aria-hidden="true" />
            <span>Verified & ready: {uploadedFilename}</span>
          </p>
        ) : null}
      </div>

      <div className="flex justify-end gap-2 pt-2">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={mutation.isPending || uploading}
        >
          Cancel
        </Button>
        <Button type="submit" disabled={mutation.isPending || uploading}>
          {mutation.isPending ? "Recording..." : "Save Purchase Record"}
        </Button>
      </div>
    </form>
  );
}

export function PurchaseRecordDialog({
  open,
  onClose,
  suppliers,
  consumables,
  assets,
  locations,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  suppliers: SupplierRecord[];
  consumables: ConsumableRecord[];
  assets: AssetRecord[];
  locations: InventoryLocationRecord[];
  onSuccess: (saved: PurchaseRecordItem) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Record Purchase & Invoice"
      description="Log supplier procurement, attach verified PDF bill, and optionally post an atomic stock receipt."
      className="max-w-lg"
    >
      {open ? (
        <PurchaseRecordForm
          onClose={onClose}
          suppliers={suppliers}
          consumables={consumables}
          assets={assets}
          locations={locations}
          onSuccess={onSuccess}
        />
      ) : null}
    </Dialog>
  );
}

export function PurchaseInvoiceAttachDialog({
  open,
  onClose,
  purchase,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  purchase: PurchaseRecordItem | null;
  onSuccess: (updated: PurchaseRecordItem) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const mutation = useMutation({
    mutationFn: async () => {
      if (!purchase || !file) {
        throw new Error("Select a confirmed PDF or receipt file first.");
      }
      validateLabopsUploadFile(file, LABOPS_PURCHASE_INVOICE_ALLOWED_EXTENSIONS);
      const uploaded = await uploadPurchaseInvoice({
        file,
        purchaseId: purchase.id,
      });
      return attachPurchaseInvoice(purchase.id, uploaded.id);
    },
    onSuccess: (updated) => {
      setFile(null);
      setError(null);
      onSuccess(updated);
      onClose();
    },
    onError: (err) => setError(toFormError(err, "Unable to attach purchase invoice.")),
  });

  if (!open || !purchase) {
    return null;
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={`Attach Bill — ${purchase.invoice_reference || purchase.supplier_name}`}
      description="Uploads a private PDF or receipt image and verifies magic bytes before linking."
      className="max-w-md"
    >
      <div className="space-y-4">
        {error ? (
          <ErrorState
            title="Invoice attachment failed"
            message={error.message}
            requestId={error.requestId}
          />
        ) : null}

        <div>
          <label
            htmlFor="attach-po-bill-file"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Select Invoice PDF or Receipt Image
          </label>
          <Input
            id="attach-po-bill-file"
            type="file"
            accept=".pdf,.png,.jpg,.jpeg,.webp,application/pdf,image/png,image/jpeg,image/webp"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
        </div>

        <div className="flex justify-end gap-2 pt-2">
          <Button
            type="button"
            variant="outline"
            onClick={onClose}
            disabled={mutation.isPending}
          >
            Cancel
          </Button>
          <Button
            type="button"
            onClick={() => mutation.mutate()}
            disabled={!file || mutation.isPending}
          >
            {mutation.isPending ? "Uploading & Linking..." : "Upload & Attach Bill"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
