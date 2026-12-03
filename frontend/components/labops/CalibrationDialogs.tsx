"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { Info, ShieldAlert } from "lucide-react";
import { FormEvent, useState } from "react";

import { formatPaiseCurrency } from "@/components/labops/StatusBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ErrorState } from "@/components/shared/ErrorState";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  LABOPS_CALIBRATION_ALLOWED_EXTENSIONS,
  createCalibrationProvider,
  createCalibrationRecord,
  fetchAllPages,
  listAssets,
  rupeesInputToPaise,
  updateCalibrationProvider,
  uploadCalibrationCertificate,
  validateLabopsUploadFile,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import {
  CalibrationProviderRecord,
  CalibrationRecordItem,
  CalibrationResult,
} from "@/lib/types/labops";

function toFormError(err: unknown, fallback: string) {
  if (err instanceof LabOpsClientError) {
    return { message: err.message, requestId: err.requestId };
  }
  return { message: err instanceof Error ? err.message : fallback };
}

function CalibrationProviderForm({
  onClose,
  provider,
  onSuccess,
}: {
  onClose: () => void;
  provider?: CalibrationProviderRecord | null;
  onSuccess: (provider: CalibrationProviderRecord) => void;
}) {
  const isEdit = Boolean(provider);
  const [name, setName] = useState(provider?.name ?? "");
  const [accreditationRef, setAccreditationRef] = useState(
    provider?.accreditation_reference ?? ""
  );
  const [contactName, setContactName] = useState(provider?.contact_name ?? "");
  const [contactEmail, setContactEmail] = useState(provider?.contact_email ?? "");
  const [contactPhone, setContactPhone] = useState(provider?.contact_phone ?? "");
  const [isActive, setIsActive] = useState(provider?.is_active ?? true);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const mutation = useMutation({
    mutationFn: () =>
      isEdit && provider
        ? updateCalibrationProvider(provider.id, {
            name: name.trim(),
            accreditation_reference: accreditationRef.trim(),
            contact_name: contactName.trim(),
            contact_email: contactEmail.trim(),
            contact_phone: contactPhone.trim(),
            is_active: isActive,
          })
        : createCalibrationProvider({
            name: name.trim(),
            accreditation_reference: accreditationRef.trim(),
            contact_name: contactName.trim(),
            contact_email: contactEmail.trim(),
            contact_phone: contactPhone.trim(),
            is_active: isActive,
          }),
    onSuccess: (saved) => {
      onSuccess(saved);
      onClose();
    },
    onError: (err) => setError(toFormError(err, "Unable to save calibration provider.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!name.trim()) {
      setError({ message: "Calibration provider name is required." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title="Provider save failed"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="cal-prov-name"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Provider Name
          </label>
          <Input
            id="cal-prov-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={160}
            placeholder="Precision Metrology Labs"
            required
          />
        </div>
        <div>
          <label
            htmlFor="cal-prov-accred"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Accreditation Reference
          </label>
          <Input
            id="cal-prov-accred"
            value={accreditationRef}
            onChange={(e) => setAccreditationRef(e.target.value)}
            maxLength={100}
            placeholder="CC-2481 / ISO-17025"
          />
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <div>
          <label
            htmlFor="cal-prov-contact"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Contact Person
          </label>
          <Input
            id="cal-prov-contact"
            value={contactName}
            onChange={(e) => setContactName(e.target.value)}
            maxLength={120}
          />
        </div>
        <div>
          <label
            htmlFor="cal-prov-email"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Email
          </label>
          <Input
            id="cal-prov-email"
            type="email"
            value={contactEmail}
            onChange={(e) => setContactEmail(e.target.value)}
            maxLength={254}
          />
        </div>
        <div>
          <label
            htmlFor="cal-prov-phone"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Phone
          </label>
          <Input
            id="cal-prov-phone"
            value={contactPhone}
            onChange={(e) => setContactPhone(e.target.value)}
            maxLength={24}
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
        <span>Active provider available in calibration logging forms</span>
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
              ? "Update Provider"
              : "Create Provider"}
        </Button>
      </div>
    </form>
  );
}

export function CalibrationProviderDialog({
  open,
  onClose,
  provider,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  provider?: CalibrationProviderRecord | null;
  onSuccess: (provider: CalibrationProviderRecord) => void;
}) {
  const isEdit = Boolean(provider);
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={isEdit ? "Edit Calibration Provider" : "Add Calibration Provider"}
      description="Maintain external NABL/ISO agencies or internal metrology laboratories."
      className="max-w-lg"
    >
      {open ? (
        <CalibrationProviderForm
          key={provider?.id ?? "new-provider"}
          onClose={onClose}
          provider={provider}
          onSuccess={onSuccess}
        />
      ) : null}
    </Dialog>
  );
}

function CalibrationRecordForm({
  onClose,
  defaultAssetId,
  providers,
  providersError,
  onSuccess,
}: {
  onClose: () => void;
  defaultAssetId: string;
  providers: CalibrationProviderRecord[];
  providersError?: unknown;
  onSuccess: (record: CalibrationRecordItem) => void;
}) {
  const { auth } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const todayIso = new Date().toISOString().slice(0, 10);

  const [assetId, setAssetId] = useState(defaultAssetId);
  const [providerId, setProviderId] = useState("");
  const [calibratedAt, setCalibratedAt] = useState(todayIso);
  const [nextDueDate, setNextDueDate] = useState("");
  const [result, setResult] = useState<CalibrationResult>("PASS");
  const [certificateNumber, setCertificateNumber] = useState("");
  const [costInr, setCostInr] = useState("");
  const [certFile, setCertFile] = useState<File | null>(null);
  const [notes, setNotes] = useState("");
  const [markOutageOnFail, setMarkOutageOnFail] = useState(false);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const assetsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-calib-create-assets")
      : ["idle", "labops-calib-create-assets"],
    queryFn: () => fetchAllPages((page) => listAssets({ page, page_size: 100 })),
    enabled: Boolean(tenantId),
  });

  const eligibleAssets = (assetsQuery.data ?? []).filter(
    (a) =>
      a.id === defaultAssetId ||
      (a.operational_status !== "DISPOSED" && a.operational_status !== "DECOMMISSIONED")
  );
  const activeProviders = providers.filter((p) => p.is_active);

  let previewPaise = 0;
  let costValid = true;
  try {
    previewPaise = costInr.trim() ? rupeesInputToPaise(costInr) : 0;
  } catch {
    costValid = false;
  }

  const mutation = useMutation({
    mutationFn: async () => {
      let certificateFileId: string | null = null;
      if (certFile) {
        const { mimeType } = validateLabopsUploadFile(
          certFile,
          LABOPS_CALIBRATION_ALLOWED_EXTENSIONS
        );
        const uploaded = await uploadCalibrationCertificate({
          assetId,
          file: certFile,
          mimeType,
        });
        certificateFileId = uploaded.id;
      }
      const paise = costInr.trim() ? rupeesInputToPaise(costInr) : 0;
      return createCalibrationRecord({
        asset_id: assetId,
        provider_id: providerId || null,
        calibrated_at: calibratedAt,
        next_due_date: nextDueDate || null,
        result,
        certificate_number: certificateNumber.trim(),
        certificate_file_id: certificateFileId,
        cost_paise: paise,
        notes: notes.trim(),
        mark_asset_under_maintenance: result === "FAIL" ? markOutageOnFail : false,
      });
    },
    onSuccess: (rec) => {
      onSuccess(rec);
      onClose();
    },
    onError: (err) => setError(toFormError(err, "Unable to record calibration.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!assetId) {
      setError({ message: "Select the calibrated equipment asset." });
      return;
    }
    if (!calibratedAt) {
      setError({ message: "Calibration date is required." });
      return;
    }
    if (nextDueDate && nextDueDate < calibratedAt) {
      setError({
        message: "Next calibration due date must be on or after the calibration date.",
      });
      return;
    }
    if (!costValid) {
      setError({ message: "Calibration cost in INR must be non-negative." });
      return;
    }
    if (certFile) {
      try {
        validateLabopsUploadFile(certFile, LABOPS_CALIBRATION_ALLOWED_EXTENSIONS);
      } catch (err) {
        setError({
          message:
            err instanceof Error ? err.message : "Unsupported certificate file type.",
        });
        return;
      }
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      <div
        role="note"
        className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--info-subtle)] p-3 text-[12px] text-[var(--foreground)]"
      >
        <Info className="mt-0.5 size-4 shrink-0 text-[var(--info)]" aria-hidden="true" />
        <span>
          Calibration records are append-only compliance history and cannot be edited or
          deleted after submission. Only <code>is_latest</code> transitions automatically
          when a newer calibration is logged.
        </span>
      </div>

      {error ? (
        <ErrorState
          title="Could not record calibration"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="cal-rec-asset"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Equipment Asset
          </label>
          <Select
            id="cal-rec-asset"
            value={assetId}
            onChange={(e) => setAssetId(e.target.value)}
            required
          >
            <option value="">Select scoped asset...</option>
            {eligibleAssets.map((a) => (
              <option key={a.id} value={a.id}>
                {a.asset_code} — {a.name}
              </option>
            ))}
          </Select>
          {assetsQuery.isLoading ? (
            <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
              Loading scoped equipment...
            </p>
          ) : assetsQuery.error ? (
            <p role="alert" className="mt-1 text-[12px] text-[var(--destructive)]">
              {toFormError(assetsQuery.error, "Unable to load scoped equipment.").message}
            </p>
          ) : null}
        </div>
        <div>
          <label
            htmlFor="cal-rec-provider"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Calibration Provider (Optional)
          </label>
          <Select
            id="cal-rec-provider"
            value={providerId}
            onChange={(e) => setProviderId(e.target.value)}
          >
            <option value="">Internal / Direct Entry</option>
            {activeProviders.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
                {p.accreditation_reference ? ` (${p.accreditation_reference})` : ""}
              </option>
            ))}
          </Select>
          {providersError ? (
            <p role="alert" className="mt-1 text-[12px] text-[var(--destructive)]">
              {
                toFormError(providersError, "Unable to load full calibration providers.")
                  .message
              }
            </p>
          ) : null}
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <div>
          <label
            htmlFor="cal-rec-date"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Calibrated Date
          </label>
          <Input
            id="cal-rec-date"
            type="date"
            value={calibratedAt}
            onChange={(e) => setCalibratedAt(e.target.value)}
            required
          />
        </div>
        <div>
          <label
            htmlFor="cal-rec-due"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Next Due Date
          </label>
          <Input
            id="cal-rec-due"
            type="date"
            value={nextDueDate}
            onChange={(e) => setNextDueDate(e.target.value)}
          />
        </div>
        <div>
          <label
            htmlFor="cal-rec-result"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Result
          </label>
          <Select
            id="cal-rec-result"
            value={result}
            onChange={(e) => setResult(e.target.value as CalibrationResult)}
          >
            <option value="PASS">Pass</option>
            <option value="CONDITIONAL">Conditional</option>
            <option value="FAIL">Fail</option>
            <option value="SCHEDULED">Scheduled</option>
          </Select>
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="cal-rec-certno"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Certificate Number (Optional)
          </label>
          <Input
            id="cal-rec-certno"
            value={certificateNumber}
            onChange={(e) => setCertificateNumber(e.target.value)}
            maxLength={100}
            placeholder="CAL-2026-8841"
          />
        </div>
        <div>
          <label
            htmlFor="cal-rec-cost"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Calibration Cost (INR ₹)
          </label>
          <Input
            id="cal-rec-cost"
            type="number"
            min="0"
            step="0.01"
            value={costInr}
            onChange={(e) => setCostInr(e.target.value)}
            placeholder="0.00"
          />
          <p className="mt-1 text-[11px] tabular-nums text-[var(--muted-foreground)]">
            {costValid
              ? `${previewPaise} paise (${formatPaiseCurrency(previewPaise)})`
              : "Invalid INR amount"}
          </p>
        </div>
      </div>

      <div>
        <label
          htmlFor="cal-rec-file"
          className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
        >
          Calibration Certificate (PDF or Image, Optional)
        </label>
        <input
          id="cal-rec-file"
          type="file"
          accept=".pdf,.png,.jpg,.jpeg,.webp"
          onChange={(e) => setCertFile(e.target.files?.[0] ?? null)}
          className="block w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--background)] px-3 py-2 text-[13px] text-[var(--foreground)] file:mr-3 file:rounded-[var(--radius-sm)] file:border-0 file:bg-[var(--muted)] file:px-3 file:py-1 file:text-[12px] file:font-medium"
        />
        {certFile ? (
          <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
            Ready to upload to scoped S3 storage: {certFile.name}
          </p>
        ) : null}
      </div>

      {result === "FAIL" ? (
        <label className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--destructive)]/40 bg-[var(--destructive-subtle)] p-3 text-[13px] text-[var(--foreground)]">
          <ShieldAlert
            className="mt-0.5 size-4 shrink-0 text-[var(--destructive)]"
            aria-hidden="true"
          />
          <input
            type="checkbox"
            checked={markOutageOnFail}
            onChange={(e) => setMarkOutageOnFail(e.target.checked)}
            className="mt-0.5 size-4 rounded border-[var(--border)]"
          />
          <span>
            <span className="font-medium">
              Place asset UNDER_MAINTENANCE and flag impacted bookings
            </span>
            <span className="mt-0.5 block text-[12px] text-[var(--muted-foreground)]">
              Recommended when calibration failure makes the instrument unsafe for use.
            </span>
          </span>
        </label>
      ) : null}

      <div>
        <label
          htmlFor="cal-rec-notes"
          className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
        >
          Observations / Uncertainty Notes (Optional)
        </label>
        <textarea
          id="cal-rec-notes"
          rows={2}
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          placeholder="Drift tolerance +/- 0.05 C verified across 3 test points."
          className="w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--background)] px-3 py-2 text-[14px] text-[var(--foreground)] focus:outline-none focus:ring-2 focus:ring-[var(--ring)]"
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
          {mutation.isPending ? "Saving Calibration..." : "Record Calibration"}
        </Button>
      </div>
    </form>
  );
}

export function CalibrationRecordDialog({
  open,
  onClose,
  defaultAssetId = "",
  providers,
  providersError,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  defaultAssetId?: string;
  providers: CalibrationProviderRecord[];
  providersError?: unknown;
  onSuccess: (record: CalibrationRecordItem) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Record Equipment Calibration"
      description="Append an immutable calibration certificate record and update the asset's latest calibration status."
      className="max-w-xl"
    >
      {open ? (
        <CalibrationRecordForm
          key={defaultAssetId || "new-calibration"}
          onClose={onClose}
          defaultAssetId={defaultAssetId}
          providers={providers}
          providersError={providersError}
          onSuccess={onSuccess}
        />
      ) : null}
    </Dialog>
  );
}
