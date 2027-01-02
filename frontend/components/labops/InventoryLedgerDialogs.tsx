"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FormEvent, useState } from "react";

import { ErrorState } from "@/components/shared/ErrorState";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  createStockTransaction,
  createSubmissionIdempotencyKey,
  decideStockAdjustment,
  listLinkableResearchProjects,
  listPurchaseRecords,
  requestStockAdjustment,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import {
  ConsumableRecord,
  InventoryLocationRecord,
  P0PublicMovementType,
  PurchaseRecordItem,
  StockAdjustmentRecord,
  StockTransactionRecord,
} from "@/lib/types/labops";

function toFormError(err: unknown, fallback: string) {
  if (err instanceof LabOpsClientError) {
    return { message: err.message, requestId: err.requestId };
  }
  return { message: err instanceof Error ? err.message : fallback };
}

const VALID_3DP_POS_RE = /^\d+(\.\d{1,3})?$/;
const VALID_3DP_SIGNED_RE = /^-?\d+(\.\d{1,3})?$/;

function StockMovementForm({
  onClose,
  consumables,
  locations,
  defaultConsumableId,
  defaultLocationId,
  defaultType,
  defaultPurchaseRecordId,
  defaultRemainingQuantity,
  onSuccess,
}: {
  onClose: () => void;
  consumables: ConsumableRecord[];
  locations: InventoryLocationRecord[];
  defaultConsumableId?: string;
  defaultLocationId?: string;
  defaultType?: P0PublicMovementType;
  defaultPurchaseRecordId?: string;
  defaultRemainingQuantity?: string;
  onSuccess: (tx: StockTransactionRecord) => void;
}) {
  const { auth } = useAuth();
  const queryClient = useQueryClient();
  const tenantId = auth?.active_tenant?.id ?? "";
  const activeConsumables = consumables.filter((c) => c.is_active);
  const activeLocations = locations.filter((l) => l.is_active);

  const [txType, setTxType] = useState<P0PublicMovementType>(defaultType ?? "ISSUE");
  const [consumableId, setConsumableId] = useState(
    defaultConsumableId || activeConsumables[0]?.id || ""
  );
  const [locationId, setLocationId] = useState(
    defaultLocationId || activeLocations[0]?.id || ""
  );
  const effectiveConsumableId =
    consumableId || defaultConsumableId || activeConsumables[0]?.id || "";
  const effectiveLocationId =
    locationId || defaultLocationId || activeLocations[0]?.id || "";
  const [quantityInput, setQuantityInput] = useState(
    defaultRemainingQuantity?.trim() ? defaultRemainingQuantity.trim() : "1.000"
  );
  const [quantityTouched, setQuantityTouched] = useState(false);
  const [researchProjectId, setResearchProjectId] = useState("");
  const [purchaseRecordId, setPurchaseRecordId] = useState(defaultPurchaseRecordId ?? "");
  const [referenceNote, setReferenceNote] = useState("");
  const [idempotencyKey, setIdempotencyKey] = useState(createSubmissionIdempotencyKey);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const projectsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-linkable-projects")
      : ["idle", "inv-linkable-projects"],
    queryFn: () => listLinkableResearchProjects(),
    enabled: Boolean(tenantId) && txType === "ISSUE",
  });

  const purchasesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-inv-unlinked-purchases", effectiveConsumableId)
      : ["idle", "inv-unlinked-purchases", effectiveConsumableId],
    queryFn: () =>
      listPurchaseRecords({
        page_size: 100,
        consumable_id: effectiveConsumableId || undefined,
      }),
    enabled: Boolean(tenantId) && txType === "RECEIPT",
    refetchOnMount: "always",
  });

  const selectedConsumable = consumables.find((c) => c.id === effectiveConsumableId);
  const currentLocationBalance = selectedConsumable?.location_balances.find(
    (b) => b.location_id === effectiveLocationId
  );
  const linkableProjects = projectsQuery.data?.results ?? [];
  const pendingReceiptPurchases = (purchasesQuery.data?.results ?? []).filter(
    (p: PurchaseRecordItem) => {
      if (p.item_kind !== "CONSUMABLE") {
        return false;
      }
      const remaining = Number(
        p.remaining_quantity ?? (p.is_stock_received ? "0" : p.quantity)
      );
      return Number.isFinite(remaining) && remaining > 0;
    }
  );
  const selectedPurchase = pendingReceiptPurchases.find((p) => p.id === purchaseRecordId);
  const effectiveQuantityInput =
    !quantityTouched &&
    defaultPurchaseRecordId &&
    purchaseRecordId === defaultPurchaseRecordId
      ? defaultRemainingQuantity ||
        selectedPurchase?.remaining_quantity ||
        selectedPurchase?.quantity ||
        quantityInput
      : quantityInput;

  function resetKey() {
    setIdempotencyKey(createSubmissionIdempotencyKey());
  }

  const mutation = useMutation({
    mutationFn: () => {
      const cleanQty = effectiveQuantityInput.trim();
      const signedDelta = txType === "ISSUE" ? `-${cleanQty}` : cleanQty;
      return createStockTransaction(
        {
          consumable_id: effectiveConsumableId,
          location_id: effectiveLocationId,
          transaction_type: txType,
          delta_quantity: signedDelta,
          research_project_id:
            txType === "ISSUE" && researchProjectId ? researchProjectId : null,
          purchase_record_id:
            txType === "RECEIPT" && purchaseRecordId ? purchaseRecordId : null,
          reference_note: referenceNote.trim(),
        },
        { idempotencyKey }
      );
    },
    onSuccess: (saved) => {
      if (tenantId) {
        void queryClient.invalidateQueries({
          queryKey: tenantQueryKey(tenantId, "labops-inv-unlinked-purchases"),
        });
      }
      onSuccess(saved);
      onClose();
    },
    onError: (err) => setError(toFormError(err, "Unable to record stock movement.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!effectiveConsumableId || !effectiveLocationId) {
      setError({ message: "Consumable and inventory location are required." });
      return;
    }
    const cleanQty = effectiveQuantityInput.trim();
    if (!VALID_3DP_POS_RE.test(cleanQty) || Number(cleanQty) <= 0) {
      setError({
        message: "Quantity must be greater than zero with up to 3 decimal places.",
      });
      return;
    }
    if (txType === "RECEIPT" && purchaseRecordId) {
      const remStr =
        purchaseRecordId === defaultPurchaseRecordId && defaultRemainingQuantity
          ? defaultRemainingQuantity
          : (selectedPurchase?.remaining_quantity ?? selectedPurchase?.quantity);
      if (remStr !== undefined) {
        const remQty = Number(remStr);
        if (Number(cleanQty) > remQty) {
          setError({
            message: `Receipt quantity cannot exceed remaining PO quantity (${remStr}).`,
          });
          return;
        }
      }
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title="Stock transaction rejected"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="stock-mv-type"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Movement Type
          </label>
          <Select
            id="stock-mv-type"
            value={txType}
            onChange={(e) => {
              setTxType(e.target.value as P0PublicMovementType);
              setResearchProjectId("");
              setPurchaseRecordId("");
              resetKey();
            }}
          >
            <option value="ISSUE">Issue Stock (-)</option>
            <option value="RECEIPT">Receive Stock (+)</option>
            <option value="RETURN">Return Unused Stock (+)</option>
            <option value="OPENING">Opening Balance (+)</option>
          </Select>
        </div>

        <div>
          <label
            htmlFor="stock-mv-qty"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Quantity ({selectedConsumable?.unit_of_measure ?? "UNITS"})
          </label>
          <Input
            id="stock-mv-qty"
            value={effectiveQuantityInput}
            onChange={(e) => {
              setQuantityTouched(true);
              setQuantityInput(e.target.value);
              resetKey();
            }}
            placeholder="16.000"
            required
          />
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="stock-mv-consumable"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Consumable
          </label>
          <Select
            id="stock-mv-consumable"
            value={effectiveConsumableId}
            onChange={(e) => {
              setConsumableId(e.target.value);
              setPurchaseRecordId("");
              resetKey();
            }}
            required
          >
            <option value="">Select consumable...</option>
            {activeConsumables.map((c) => (
              <option key={c.id} value={c.id}>
                {c.sku} — {c.name}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label
            htmlFor="stock-mv-location"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Store Location
          </label>
          <Select
            id="stock-mv-location"
            value={effectiveLocationId}
            onChange={(e) => {
              setLocationId(e.target.value);
              resetKey();
            }}
            required
          >
            <option value="">Select store...</option>
            {activeLocations.map((l) => (
              <option key={l.id} value={l.id}>
                {l.code} — {l.name}
              </option>
            ))}
          </Select>
        </div>
      </div>

      {selectedConsumable ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 px-3 py-2 text-[12px]">
          <span className="text-[var(--muted-foreground)]">
            Store On-Hand:{" "}
            <strong className="tabular-nums text-[var(--foreground)]">
              {currentLocationBalance?.current_quantity ?? "0.000"}{" "}
              {selectedConsumable.unit_of_measure}
            </strong>
          </span>
          <span className="text-[var(--muted-foreground)]">
            Active Total:{" "}
            <strong className="tabular-nums text-[var(--foreground)]">
              {selectedConsumable.current_quantity}
            </strong>{" "}
            / Min{" "}
            <strong className="tabular-nums text-[var(--foreground)]">
              {selectedConsumable.minimum_threshold}
            </strong>
          </span>
        </div>
      ) : null}

      {txType === "ISSUE" ? (
        <div>
          <label
            htmlFor="stock-mv-project"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Research Project Attribution (Optional)
          </label>
          <Select
            id="stock-mv-project"
            value={researchProjectId}
            onChange={(e) => {
              setResearchProjectId(e.target.value);
              resetKey();
            }}
          >
            <option value="">None / General Laboratory Consumption</option>
            {linkableProjects.map((proj) => (
              <option key={proj.id} value={proj.id}>
                {proj.project_code} — {proj.title} ({proj.status})
              </option>
            ))}
          </Select>
        </div>
      ) : null}

      {txType === "RECEIPT" && pendingReceiptPurchases.length > 0 ? (
        <div>
          <label
            htmlFor="stock-mv-purchase"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Link to Open Purchase Record (Optional)
          </label>
          <Select
            id="stock-mv-purchase"
            value={purchaseRecordId}
            onChange={(e) => {
              const selectedPoId = e.target.value;
              setPurchaseRecordId(selectedPoId);
              const po = pendingReceiptPurchases.find((p) => p.id === selectedPoId);
              if (po) {
                setQuantityTouched(true);
                setQuantityInput(po.remaining_quantity || po.quantity);
              }
              resetKey();
            }}
          >
            <option value="">Standalone Stock Receipt (No PO Link)</option>
            {pendingReceiptPurchases.map((po) => (
              <option key={po.id} value={po.id}>
                {po.invoice_reference || po.purchase_date} — {po.supplier_name}{" "}
                (Remaining: {po.remaining_quantity ?? po.quantity} / {po.quantity}{" "}
                {po.consumable_uom})
              </option>
            ))}
          </Select>
          {selectedPurchase ? (
            <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
              Ordered: {selectedPurchase.quantity} {selectedPurchase.consumable_uom}{" "}
              &bull; Already Received: {selectedPurchase.received_quantity ?? "0.000"}{" "}
              &bull; Remaining:{" "}
              {selectedPurchase.remaining_quantity ?? selectedPurchase.quantity}
            </p>
          ) : null}
        </div>
      ) : null}

      <div>
        <label
          htmlFor="stock-mv-note"
          className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
        >
          Reference Note
        </label>
        <Input
          id="stock-mv-note"
          value={referenceNote}
          onChange={(e) => {
            setReferenceNote(e.target.value);
            resetKey();
          }}
          maxLength={255}
          placeholder="Batch lot #, experiment run, or delivery challan"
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
        <Button type="submit" disabled={mutation.isPending}>
          {mutation.isPending ? "Posting Ledger..." : "Commit Transaction"}
        </Button>
      </div>
    </form>
  );
}

export function StockMovementDialog({
  open,
  onClose,
  consumables,
  locations,
  defaultConsumableId,
  defaultLocationId,
  defaultType,
  defaultPurchaseRecordId,
  defaultRemainingQuantity,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  consumables: ConsumableRecord[];
  locations: InventoryLocationRecord[];
  defaultConsumableId?: string;
  defaultLocationId?: string;
  defaultType?: P0PublicMovementType;
  defaultPurchaseRecordId?: string;
  defaultRemainingQuantity?: string;
  onSuccess: (tx: StockTransactionRecord) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Record Stock Movement"
      description="Atomically lock store balance, append immutable ledger entry, and emit low-stock alerts if threshold crossed."
      className="max-w-lg"
    >
      {open ? (
        <StockMovementForm
          key={`${defaultConsumableId ?? "any"}-${defaultLocationId ?? "any"}-${defaultType ?? "ISSUE"}-${defaultPurchaseRecordId ?? "none"}-${defaultRemainingQuantity ?? "auto"}`}
          onClose={onClose}
          consumables={consumables}
          locations={locations}
          defaultConsumableId={defaultConsumableId}
          defaultLocationId={defaultLocationId}
          defaultType={defaultType}
          defaultPurchaseRecordId={defaultPurchaseRecordId}
          defaultRemainingQuantity={defaultRemainingQuantity}
          onSuccess={onSuccess}
        />
      ) : null}
    </Dialog>
  );
}

function StockAdjustmentRequestForm({
  onClose,
  consumables,
  locations,
  onSuccess,
}: {
  onClose: () => void;
  consumables: ConsumableRecord[];
  locations: InventoryLocationRecord[];
  onSuccess: (adj: StockAdjustmentRecord) => void;
}) {
  const activeConsumables = consumables.filter((c) => c.is_active);
  const activeLocations = locations.filter((l) => l.is_active);

  const [consumableId, setConsumableId] = useState(activeConsumables[0]?.id ?? "");
  const [locationId, setLocationId] = useState(activeLocations[0]?.id ?? "");
  const effectiveConsumableId = consumableId || activeConsumables[0]?.id || "";
  const effectiveLocationId = locationId || activeLocations[0]?.id || "";
  const [varianceInput, setVarianceInput] = useState("-1.000");
  const [reasonCode, setReasonCode] = useState("AUDIT_VARIANCE");
  const [justification, setJustification] = useState("");
  const [idempotencyKey, setIdempotencyKey] = useState(createSubmissionIdempotencyKey);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  function resetKey() {
    setIdempotencyKey(createSubmissionIdempotencyKey());
  }

  const mutation = useMutation({
    mutationFn: () =>
      requestStockAdjustment(
        {
          consumable_id: effectiveConsumableId,
          location_id: effectiveLocationId,
          adjustment_quantity: varianceInput.trim(),
          reason_code: reasonCode,
          justification: justification.trim(),
        },
        { idempotencyKey }
      ),
    onSuccess: (saved) => {
      onSuccess(saved);
      onClose();
    },
    onError: (err) => setError(toFormError(err, "Unable to submit adjustment request.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!effectiveConsumableId || !effectiveLocationId) {
      setError({ message: "Consumable and location are required." });
      return;
    }
    const cleanQty = varianceInput.trim();
    if (!VALID_3DP_SIGNED_RE.test(cleanQty) || Number(cleanQty) === 0) {
      setError({
        message:
          "Adjustment quantity must be a non-zero signed decimal (e.g. -2.000 or 1.500).",
      });
      return;
    }
    if (!justification.trim()) {
      setError({ message: "Justification is mandatory for variance requests." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title="Adjustment request failed"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="adj-consumable"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Consumable
          </label>
          <Select
            id="adj-consumable"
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
                {c.sku} — {c.name}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label
            htmlFor="adj-location"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Store Location
          </label>
          <Select
            id="adj-location"
            value={effectiveLocationId}
            onChange={(e) => {
              setLocationId(e.target.value);
              resetKey();
            }}
            required
          >
            <option value="">Select store...</option>
            {activeLocations.map((l) => (
              <option key={l.id} value={l.id}>
                {l.code} — {l.name}
              </option>
            ))}
          </Select>
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="adj-qty"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Signed Variance Quantity
          </label>
          <Input
            id="adj-qty"
            value={varianceInput}
            onChange={(e) => {
              setVarianceInput(e.target.value);
              resetKey();
            }}
            placeholder="-2.000 or 3.500"
            required
          />
          <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
            Negative (-) reduces stock; positive (+) increases stock upon manager
            approval.
          </p>
        </div>
        <div>
          <label
            htmlFor="adj-reason"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Reason Code
          </label>
          <Select
            id="adj-reason"
            value={reasonCode}
            onChange={(e) => {
              setReasonCode(e.target.value);
              resetKey();
            }}
          >
            <option value="AUDIT_VARIANCE">Audit Count Variance</option>
            <option value="DAMAGED">Damaged / Breakage</option>
            <option value="EXPIRED">Expired Shelf Life</option>
            <option value="SPILLAGE">Spillage / Loss</option>
            <option value="FOUND">Physical Stock Found</option>
          </Select>
        </div>
      </div>

      <div>
        <label
          htmlFor="adj-justification"
          className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
        >
          Mandatory Justification
        </label>
        <textarea
          id="adj-justification"
          rows={3}
          value={justification}
          onChange={(e) => {
            setJustification(e.target.value);
            resetKey();
          }}
          placeholder="Physical stock audit discrepancy verified against shelf bin label."
          required
          className="w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[13px] text-[var(--foreground)] focus:outline-none focus:ring-2 focus:ring-[var(--ring)]"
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
        <Button type="submit" disabled={mutation.isPending}>
          {mutation.isPending ? "Submitting..." : "Submit Adjustment Request"}
        </Button>
      </div>
    </form>
  );
}

export function StockAdjustmentRequestDialog({
  open,
  onClose,
  consumables,
  locations,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  consumables: ConsumableRecord[];
  locations: InventoryLocationRecord[];
  onSuccess: (adj: StockAdjustmentRecord) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Request Stock Adjustment"
      description="Creates a PENDING adjustment request; balance changes only when approved by an authorized manager."
      className="max-w-lg"
    >
      {open ? (
        <StockAdjustmentRequestForm
          onClose={onClose}
          consumables={consumables}
          locations={locations}
          onSuccess={onSuccess}
        />
      ) : null}
    </Dialog>
  );
}

export function StockAdjustmentDecisionDialog({
  open,
  onClose,
  adjustment,
  decision,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  adjustment: StockAdjustmentRecord | null;
  decision: "APPROVED" | "REJECTED";
  onSuccess: (updated: StockAdjustmentRecord) => void;
}) {
  const { auth } = useAuth();
  const [reviewNote, setReviewNote] = useState("");
  const [idempotencyKey, setIdempotencyKey] = useState(createSubmissionIdempotencyKey);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const isOwnAdjustment = Boolean(
    adjustment &&
    auth?.membership?.id &&
    adjustment.requested_by_membership_id === auth.membership.id
  );

  const mutation = useMutation({
    mutationFn: () => {
      if (!adjustment) {
        throw new Error("No adjustment selected.");
      }
      if (isOwnAdjustment) {
        throw new Error(
          "Maker-checker policy forbids deciding your own stock adjustment request."
        );
      }
      return decideStockAdjustment(
        adjustment.id,
        {
          decision,
          review_note: reviewNote.trim(),
        },
        { idempotencyKey }
      );
    },
    onSuccess: (updated) => {
      setReviewNote("");
      setError(null);
      onSuccess(updated);
      onClose();
    },
    onError: (err) => setError(toFormError(err, "Unable to decide adjustment.")),
  });

  if (!open || !adjustment) {
    return null;
  }

  const isApprove = decision === "APPROVED";
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={isApprove ? "Approve Stock Adjustment" : "Reject Stock Adjustment"}
      description={
        isApprove
          ? "Approving permanently appends an immutable ledger adjustment entry and updates store balance."
          : "Rejecting marks the variance request closed without modifying store balance."
      }
      className="max-w-md"
    >
      <div className="space-y-4">
        {error ? (
          <ErrorState
            title="Decision failed"
            message={error.message}
            requestId={error.requestId}
          />
        ) : null}

        {isOwnAdjustment ? (
          <div
            role="alert"
            className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--warning-subtle)] px-3 py-2 text-[12px] text-[var(--foreground)]"
          >
            Maker-checker policy prevents the requester from deciding their own stock
            adjustment. Another authorized reviewer must approve or reject.
          </div>
        ) : null}

        <div className="space-y-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 p-3 text-[13px]">
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono font-semibold text-[var(--foreground)]">
              {adjustment.consumable_sku}
            </span>
            <Badge variant={isApprove ? "warning" : "destructive"}>
              {adjustment.adjustment_quantity} {adjustment.unit_of_measure}
            </Badge>
          </div>
          <p className="text-[var(--foreground)]">{adjustment.consumable_name}</p>
          <p className="text-[12px] text-[var(--muted-foreground)]">
            Store: {adjustment.location_code} — {adjustment.location_name}
          </p>
          <p className="text-[12px] text-[var(--muted-foreground)]">
            Justification: {adjustment.justification}
          </p>
        </div>

        <div>
          <label
            htmlFor="adj-decision-note"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Manager Review Remarks (Optional)
          </label>
          <Input
            id="adj-decision-note"
            value={reviewNote}
            onChange={(e) => {
              setReviewNote(e.target.value);
              setIdempotencyKey(createSubmissionIdempotencyKey());
            }}
            maxLength={255}
            placeholder={
              isApprove ? "Audit variance verified." : "Insufficient supporting evidence."
            }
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
            variant={isApprove ? "primary" : "destructive"}
            onClick={() => mutation.mutate()}
            disabled={mutation.isPending || isOwnAdjustment}
          >
            {mutation.isPending
              ? "Processing..."
              : isApprove
                ? "Confirm Approval & Post Ledger"
                : "Confirm Rejection"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
