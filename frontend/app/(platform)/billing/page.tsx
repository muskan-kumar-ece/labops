"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  CreditCard,
  Download,
  FileText,
  Layers,
  Upload,
} from "lucide-react";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { FileUploader } from "@/components/shared/FileUploader";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { PermissionGate, useAuth } from "@/lib/auth/context";
import { PaginatedResponse } from "@/lib/auth/types";
import {
  BillingInvoiceRecord,
  createIdempotencyKey,
  DownloadUrlResponse,
  FileRecordItem,
  formatEntitlementLabel,
  formatPaiseToInr,
  PaymentMethod,
  TenantSubscriptionOverview,
} from "@/lib/types/phase3";

function statusBadgeVariant(
  status: string
): "success" | "warning" | "destructive" | "info" {
  if (status === "ACTIVE" || status === "PAID" || status === "VERIFIED") {
    return "success";
  }
  if (status === "PILOT" || status === "ISSUED" || status === "PENDING_VERIFICATION") {
    return "info";
  }
  if (
    status === "EXPIRED_RESTRICTED" ||
    status === "REJECTED" ||
    status === "CANCELLED"
  ) {
    return "destructive";
  }
  return "warning";
}

export default function TenantBillingPage() {
  const { auth, canAny } = useAuth();
  const queryClient = useQueryClient();
  const tenantId = auth?.active_tenant?.id ?? "";
  const canViewBilling = canAny(
    "billing.subscription.view",
    "billing.subscription.manage"
  );
  const canManageBilling = canAny("billing.subscription.manage");

  const mfaSatisfied = !auth?.requires_mfa || auth?.mfa_verified;
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [selectedInvoice, setSelectedInvoice] = useState<BillingInvoiceRecord | null>(
    null
  );
  const [paymentMethod, setPaymentMethod] = useState<PaymentMethod>("BANK_TRANSFER_NEFT");
  const [amountInr, setAmountInr] = useState("");
  const [referenceNumber, setReferenceNumber] = useState("");
  const [paidOn, setPaidOn] = useState(() => new Date().toISOString().slice(0, 10));
  const [notes, setNotes] = useState("");
  const [proofFile, setProofFile] = useState<FileRecordItem | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [pageError, setPageError] = useState<string | null>(null);

  const resetProofDialog = () => {
    setSelectedInvoice(null);
    setPaymentMethod("BANK_TRANSFER_NEFT");
    setAmountInr("");
    setReferenceNumber("");
    setPaidOn(new Date().toISOString().slice(0, 10));
    setNotes("");
    setProofFile(null);
    setFormError(null);
  };

  const subQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "billing", "subscription")
      : ["idle", "billing", "subscription"],
    queryFn: () => apiFetch<TenantSubscriptionOverview>("/billing/subscription/"),
    enabled: Boolean(tenantId && canViewBilling && mfaSatisfied),
  });

  const invoicesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "billing", "invoices", page, pageSize)
      : ["idle", "billing", "invoices"],
    queryFn: () =>
      apiFetch<PaginatedResponse<BillingInvoiceRecord>>(
        `/billing/invoices/?page=${page}&page_size=${pageSize}`
      ),
    enabled: Boolean(tenantId && canViewBilling && mfaSatisfied),
  });

  const submitProofMutation = useMutation({
    mutationFn: async (invoice: BillingInvoiceRecord) => {
      const parsedAmount = Math.round(Number(amountInr) * 100);
      if (!Number.isFinite(parsedAmount) || parsedAmount <= 0) {
        throw new Error("Enter a valid positive settlement amount in INR.");
      }
      return apiFetch(`/billing/invoices/${invoice.id}/payments/`, {
        method: "POST",
        headers: {
          "Idempotency-Key": createIdempotencyKey("pay"),
        },
        body: {
          payment_method: paymentMethod,
          amount_paise: parsedAmount,
          reference_number: referenceNumber.trim(),
          paid_on: paidOn,
          proof_file_id: proofFile?.id ?? null,
          notes: notes.trim(),
        },
      });
    },
    onSuccess: async () => {
      resetProofDialog();
      setNotice(
        "Payment settlement proof submitted for Platform Control-Plane verification."
      );
      if (tenantId) {
        await queryClient.invalidateQueries({
          queryKey: tenantQueryKey(tenantId, "billing"),
        });
      }
    },
    onError: (err) => {
      setFormError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : err instanceof Error
            ? err.message
            : "Unable to submit payment proof."
      );
    },
  });

  const handleOpenProofDialog = (inv: BillingInvoiceRecord) => {
    setPaymentMethod("BANK_TRANSFER_NEFT");
    setReferenceNumber("");
    setPaidOn(new Date().toISOString().slice(0, 10));
    setNotes("");
    setProofFile(null);
    setFormError(null);
    setSelectedInvoice(inv);
    setAmountInr(((inv.total_paise || 0) / 100).toFixed(2));
  };

  const handleSubmitProof = (event: FormEvent) => {
    event.preventDefault();
    if (!selectedInvoice) {
      return;
    }
    setFormError(null);
    submitProofMutation.mutate(selectedInvoice);
  };

  const handleDownloadPdf = async (pdfFileId: string) => {
    setPageError(null);
    try {
      const res = await apiFetch<DownloadUrlResponse>(
        `/documents/${pdfFileId}/download-url/`
      );
      window.open(res.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setPageError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to generate invoice PDF link."
      );
    }
  };

  const invoiceColumns: DataTableColumn<BillingInvoiceRecord>[] = [
    {
      id: "invoice_number",
      header: "Invoice",
      cell: (row) => (
        <div>
          <p className="font-mono text-[13px] font-medium text-[var(--foreground)]">
            {row.invoice_number}
          </p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            {row.sac_code ? `SAC ${row.sac_code}` : "Annual Institutional Agreement"}
          </p>
        </div>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => <Badge variant={statusBadgeVariant(row.status)}>{row.status}</Badge>,
    },
    {
      id: "breakdown",
      header: "Tax Breakdown (Exclusive)",
      cell: (row) => (
        <div className="text-[12px] text-[var(--muted-foreground)] tabular-nums">
          <span>Sub: {formatPaiseToInr(row.subtotal_paise)}</span>
          {row.gst_rate_bps > 0 ? (
            <p className="text-[11px]">
              {row.igst_paise > 0
                ? `IGST: ${formatPaiseToInr(row.igst_paise)}`
                : `CGST ${formatPaiseToInr(row.cgst_paise)} + SGST ${formatPaiseToInr(row.sgst_paise)}`}
            </p>
          ) : (
            <p className="text-[11px]">
              GST rate: {(row.gst_rate_bps / 100).toFixed(2)}%
            </p>
          )}
        </div>
      ),
    },
    {
      id: "total",
      header: "Total",
      align: "right",
      cell: (row) => (
        <span className="font-semibold text-[var(--foreground)]">
          {formatPaiseToInr(row.total_paise)}
        </span>
      ),
    },
    {
      id: "due_date",
      header: "Due Date",
      cell: (row) => (
        <span className="tabular-nums text-[12px] text-[var(--muted-foreground)]">
          {row.due_date}
        </span>
      ),
    },
    {
      id: "payments",
      header: "Settlement Proofs",
      cell: (row) =>
        row.payments.length === 0 ? (
          <span className="text-[12px] text-[var(--muted-foreground)]">None yet</span>
        ) : (
          <div className="space-y-1">
            {row.payments.map((p) => (
              <div key={p.id} className="flex items-center gap-1.5 text-[11px]">
                <Badge variant={statusBadgeVariant(p.verification_status)}>
                  {p.verification_status}
                </Badge>
                <span className="font-mono text-[var(--muted-foreground)]">
                  {p.reference_number}
                </span>
              </div>
            ))}
          </div>
        ),
    },
    {
      id: "actions",
      header: "Actions",
      align: "right",
      cell: (row) => (
        <div className="flex justify-end gap-1.5">
          {row.pdf_file_id ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void handleDownloadPdf(row.pdf_file_id!)}
            >
              <Download className="size-3.5" aria-hidden="true" />
              <span>PDF</span>
            </Button>
          ) : null}
          {row.status === "ISSUED" && canManageBilling ? (
            <Button type="button" size="sm" onClick={() => handleOpenProofDialog(row)}>
              <Upload className="size-3.5" aria-hidden="true" />
              <span>Submit UTR</span>
            </Button>
          ) : null}
        </div>
      ),
    },
  ];

  const sub = subQuery.data?.subscription;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-[22px] font-semibold tracking-[-0.02em]">
          Subscription, Quotas & Billing
        </h1>
        <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
          Unified all-in-one institutional plan covering LabOps, ResearchOps, and
          IndustryOps.
        </p>
      </div>

      {notice ? (
        <div
          role="status"
          className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-4 py-3 text-[13px] text-[var(--foreground)]"
        >
          <CheckCircle2 className="size-4 text-[var(--success)]" aria-hidden="true" />
          <span>{notice}</span>
        </div>
      ) : null}

      {pageError ? (
        <ErrorState message={pageError} onRetry={() => setPageError(null)} />
      ) : null}

      <PermissionGate
        anyOf={["billing.subscription.view", "billing.subscription.manage"]}
        fallback={
          <EmptyState
            title="Billing visibility restricted"
            description="Ask your institutional owner or finance delegate to grant billing.subscription.view permission."
            icon={<CreditCard className="size-5" aria-hidden="true" />}
          />
        }
      >
        {subQuery.isLoading ? (
          <Skeleton className="h-44 w-full" />
        ) : subQuery.error ? (
          <ErrorState
            message={
              subQuery.error instanceof LabOpsClientError
                ? subQuery.error.message
                : "Unable to load institutional subscription."
            }
            requestId={
              subQuery.error instanceof LabOpsClientError
                ? subQuery.error.requestId
                : undefined
            }
            onRetry={() => void subQuery.refetch()}
          />
        ) : sub ? (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
            <Card>
              <CardHeader>
                <div className="flex items-center justify-between gap-2">
                  <CardTitle as="h2">{sub.plan_name}</CardTitle>
                  <Badge variant={statusBadgeVariant(sub.status)}>{sub.status}</Badge>
                </div>
                <CardDescription>
                  Annual Institutional License ({sub.plan_code})
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3 text-[13px]">
                <div className="flex flex-wrap gap-1.5">
                  <Badge variant="labops">LabOps</Badge>
                  <Badge variant="researchops">ResearchOps</Badge>
                  <Badge variant="industryops">IndustryOps</Badge>
                </div>
                <p className="flex items-center gap-1.5 text-[12px] text-[var(--success)]">
                  <Layers className="size-3.5" aria-hidden="true" />
                  <span>
                    {subQuery.data?.all_modules_enabled
                      ? "All 3 Modules Active (Bundled)"
                      : "Standard Module Access"}
                  </span>
                </p>
                <div className="grid grid-cols-2 gap-2 border-t border-[var(--border)] pt-3 text-[12px]">
                  <div>
                    <p className="text-[var(--muted-foreground)]">Contract Value</p>
                    <p className="font-semibold tabular-nums">
                      {sub.custom_annual_price_paise !== null
                        ? formatPaiseToInr(sub.custom_annual_price_paise)
                        : sub.base_price_paise > 0
                          ? formatPaiseToInr(sub.base_price_paise)
                          : "Custom Quote Pending"}
                    </p>
                  </div>
                  <div>
                    <p className="text-[var(--muted-foreground)]">Valid Until</p>
                    <p className="font-medium tabular-nums">
                      {new Date(sub.expires_at).toLocaleDateString()}
                    </p>
                  </div>
                </div>
              </CardContent>
            </Card>

            <Card className="lg:col-span-2">
              <CardHeader>
                <CardTitle as="h2">Institutional Quota Utilization</CardTitle>
                <CardDescription>
                  Live usage metered server-side under transaction advisory locks
                </CardDescription>
              </CardHeader>
              <CardContent>
                {(subQuery.data?.entitlements.length ?? 0) === 0 ? (
                  <p className="text-[13px] text-[var(--muted-foreground)]">
                    No active quota overrides configured on this plan.
                  </p>
                ) : (
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    {subQuery.data?.entitlements.map((ent) => {
                      const pct =
                        ent.is_unlimited || ent.limit_value <= 0
                          ? 0
                          : Math.min(
                              100,
                              Math.round((ent.current_usage / ent.limit_value) * 100)
                            );
                      return (
                        <div
                          key={ent.id}
                          className="rounded-[var(--radius-md)] border border-[var(--border)] p-3"
                        >
                          <div className="flex items-center justify-between gap-2 text-[12px]">
                            <span className="font-medium text-[var(--foreground)]">
                              {formatEntitlementLabel(ent.entitlement_key)}
                            </span>
                            <span className="tabular-nums text-[var(--muted-foreground)]">
                              {ent.is_unlimited
                                ? `${ent.current_usage} / Unlimited`
                                : `${ent.current_usage} / ${ent.limit_value}`}
                            </span>
                          </div>
                          {!ent.is_unlimited ? (
                            <div
                              role="progressbar"
                              aria-label={formatEntitlementLabel(ent.entitlement_key)}
                              aria-valuenow={pct}
                              aria-valuemin={0}
                              aria-valuemax={100}
                              className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-[var(--muted)]"
                            >
                              <div
                                className={
                                  pct >= 90
                                    ? "h-full bg-[var(--destructive)]"
                                    : "h-full bg-[var(--primary)]"
                                }
                                style={{ width: `${pct}%` }}
                              />
                            </div>
                          ) : null}
                        </div>
                      );
                    })}
                  </div>
                )}
              </CardContent>
            </Card>
          </div>
        ) : null}

        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-[16px] font-semibold tracking-[-0.01em]">
              Annual Tax Invoices & Manual Settlement Proofs
            </h2>
            <span className="text-[12px] text-[var(--muted-foreground)]">
              Tax-exclusive invoicing (GOV-006)
            </span>
          </div>
          <DataTable
            columns={invoiceColumns}
            rows={invoicesQuery.data?.results ?? []}
            getRowKey={(row) => row.id}
            isLoading={invoicesQuery.isLoading}
            error={
              invoicesQuery.error
                ? {
                    message:
                      invoicesQuery.error instanceof LabOpsClientError
                        ? invoicesQuery.error.message
                        : "Unable to load billing invoices.",
                    requestId:
                      invoicesQuery.error instanceof LabOpsClientError
                        ? invoicesQuery.error.requestId
                        : undefined,
                  }
                : null
            }
            onRetry={() => void invoicesQuery.refetch()}
            emptyTitle="No invoices issued yet"
            emptyDescription="Annual invoices issued by Platform Finance will appear here with GST details and payment proof upload controls."
            emptyIcon={<FileText className="size-5" aria-hidden="true" />}
            pagination={
              invoicesQuery.data?.count !== undefined
                ? {
                    page,
                    pageSize,
                    totalCount: invoicesQuery.data.count,
                    onPageChange: setPage,
                    onPageSizeChange: (nextSize) => {
                      setPageSize(nextSize);
                      setPage(1);
                    },
                  }
                : undefined
            }
          />
        </div>
      </PermissionGate>

      <Dialog
        open={Boolean(selectedInvoice)}
        onClose={resetProofDialog}
        title={`Submit Payment Proof${selectedInvoice ? ` (${selectedInvoice.invoice_number})` : ""}`}
        description="Submit NEFT/RTGS/IMPS/Cheque UTR settlement details cleanly. Idempotency-Key protection prevents double submission."
      >
        <form onSubmit={handleSubmitProof} className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label
                htmlFor="pay-method"
                className="block text-[12px] font-medium text-[var(--foreground)]"
              >
                Settlement Mode
              </label>
              <Select
                id="pay-method"
                value={paymentMethod}
                onChange={(e) => setPaymentMethod(e.target.value as PaymentMethod)}
              >
                <option value="BANK_TRANSFER_NEFT">NEFT Bank Transfer</option>
                <option value="BANK_TRANSFER_RTGS">RTGS Bank Transfer</option>
                <option value="BANK_TRANSFER_IMPS">IMPS Transfer</option>
                <option value="CHEQUE">Cheque</option>
                <option value="DD">Demand Draft</option>
              </Select>
            </div>
            <div className="space-y-1">
              <label
                htmlFor="pay-amount-inr"
                className="block text-[12px] font-medium text-[var(--foreground)]"
              >
                Amount Paid (INR)
              </label>
              <Input
                id="pay-amount-inr"
                type="number"
                step="0.01"
                min="0.01"
                required
                value={amountInr}
                onChange={(e) => setAmountInr(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <label
                htmlFor="pay-utr"
                className="block text-[12px] font-medium text-[var(--foreground)]"
              >
                UTR / Reference Number
              </label>
              <Input
                id="pay-utr"
                required
                maxLength={120}
                placeholder="UTR20261129HDFC001"
                value={referenceNumber}
                onChange={(e) => setReferenceNumber(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <label
                htmlFor="pay-date"
                className="block text-[12px] font-medium text-[var(--foreground)]"
              >
                Payment Date
              </label>
              <Input
                id="pay-date"
                type="date"
                required
                value={paidOn}
                onChange={(e) => setPaidOn(e.target.value)}
              />
            </div>
          </div>

          <FileUploader
            module="billing"
            resourceType="payment_proofs"
            resourceId={selectedInvoice?.id ?? null}
            label="Bank Receipt / NEFT Advice (Optional)"
            onUploaded={(rec) => setProofFile(rec)}
          />

          <div className="space-y-1">
            <label
              htmlFor="pay-notes"
              className="block text-[12px] font-medium text-[var(--foreground)]"
            >
              Remittance Remarks (Optional)
            </label>
            <Input
              id="pay-notes"
              placeholder="Treasury voucher or bank branch note"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
            />
          </div>

          {formError ? (
            <p role="alert" className="text-[12px] text-[var(--destructive)]">
              {formError}
            </p>
          ) : null}

          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={resetProofDialog}>
              Cancel
            </Button>
            <Button type="submit" isLoading={submitProofMutation.isPending}>
              Submit Proof for Verification
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
