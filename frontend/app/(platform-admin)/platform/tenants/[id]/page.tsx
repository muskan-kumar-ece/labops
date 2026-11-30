"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  CheckCircle2,
  Download,
  FilePlus2,
  FileText,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { FormEvent, useState } from "react";

import { ConfirmDialog } from "@/components/shared/ConfirmDialog";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { ErrorState } from "@/components/shared/ErrorState";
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
import { PaginatedResponse, PlatformTenantRecord } from "@/lib/auth/types";
import {
  BillingInvoiceRecord,
  createIdempotencyKey,
  DownloadUrlResponse,
  ENTITLEMENT_KEYS,
  formatEntitlementLabel,
  formatEntitlementQuantity,
  formatPaiseToInr,
  PaymentTransactionRecord,
  RenewalStatus,
  SubscriptionPlanRecord,
  SubscriptionStatus,
  TenantSubscriptionOverview,
} from "@/lib/types/phase3";

interface TenantDetailResponse {
  tenant: PlatformTenantRecord;
  metrics: { campus_count: number; member_count: number };
}

export default function PlatformTenantCommercialDetailPage() {
  const params = useParams<{ id: string }>();
  const tenantId = params?.id ?? "";
  const queryClient = useQueryClient();

  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Subscription PATCH form state
  const [nextPlanId, setNextPlanId] = useState("");
  const [nextSubStatus, setNextSubStatus] = useState<SubscriptionStatus | "">("");
  const [nextRenewalStatus, setNextRenewalStatus] = useState<RenewalStatus | "">("");
  const [customPriceInr, setCustomPriceInr] = useState("");
  const [nextExpiresDate, setNextExpiresDate] = useState("");
  const [graceDays, setGraceDays] = useState("");
  const [addonKey, setAddonKey] = useState("max_staff_users");
  const [addonLimit, setAddonLimit] = useState("");
  const [addonStorageUnit, setAddonStorageUnit] = useState<"bytes" | "gib">("gib");
  const [addonUnlimited, setAddonUnlimited] = useState(false);
  const [subReason, setSubReason] = useState("");
  const [invPage, setInvPage] = useState(1);
  const [invPageSize, setInvPageSize] = useState(25);

  // Invoice modal state
  const [invoiceOpen, setInvoiceOpen] = useState(false);
  const [invoiceModalError, setInvoiceModalError] = useState<string | null>(null);
  const [subtotalInr, setSubtotalInr] = useState("10000");
  const [gstBps, setGstBps] = useState("0");
  const [sacCode, setSacCode] = useState("");
  const [isInterstate, setIsInterstate] = useState(false);
  const [dueDate, setDueDate] = useState(() => {
    const d = new Date();
    d.setDate(d.getDate() + 30);
    return d.toISOString().slice(0, 10);
  });
  const [invReason, setInvReason] = useState("");

  // Payment verification ConfirmDialog state
  const [verifyTarget, setVerifyTarget] = useState<{
    payment: PaymentTransactionRecord;
    decision: "VERIFIED" | "REJECTED";
  } | null>(null);

  const detailQuery = useQuery({
    queryKey: ["platform", "tenant-detail", tenantId],
    queryFn: () => apiFetch<TenantDetailResponse>(`/platform/tenants/${tenantId}/`),
    enabled: Boolean(tenantId),
  });

  const subQuery = useQuery({
    queryKey: ["platform", "tenant-subscription", tenantId],
    queryFn: () =>
      apiFetch<TenantSubscriptionOverview>(`/platform/tenants/${tenantId}/subscription/`),
    enabled: Boolean(tenantId),
  });

  const plansQuery = useQuery({
    queryKey: ["platform", "plans", "all"],
    queryFn: () =>
      apiFetch<PaginatedResponse<SubscriptionPlanRecord>>(
        "/platform/plans/?page_size=100"
      ),
  });

  const invoicesQuery = useQuery({
    queryKey: ["platform", "tenant-invoices", tenantId, invPage, invPageSize],
    queryFn: () =>
      apiFetch<PaginatedResponse<BillingInvoiceRecord>>(
        `/platform/tenants/${tenantId}/invoices/?page=${invPage}&page_size=${invPageSize}`
      ),
    enabled: Boolean(tenantId),
  });

  const patchSubMutation = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = { reason: subReason.trim() };
      if (nextPlanId) {
        body.plan_id = nextPlanId;
      }
      if (nextSubStatus) {
        body.status = nextSubStatus;
      }
      if (nextRenewalStatus) {
        body.renewal_status = nextRenewalStatus;
      }
      if (customPriceInr.trim() !== "") {
        const parsedPaise = Math.max(0, Math.round(Number(customPriceInr) * 100));
        body.custom_annual_price_paise = parsedPaise;
      }
      if (nextExpiresDate.trim() !== "") {
        body.expires_at = `${nextExpiresDate}T23:59:59Z`;
      }
      if (graceDays.trim() !== "") {
        body.grace_period_days = Number(graceDays);
      }
      if (addonUnlimited || addonLimit.trim() !== "") {
        const rawNum = addonUnlimited ? 0 : Number(addonLimit);
        const computedValue =
          !addonUnlimited &&
          addonKey === "max_storage_bytes" &&
          addonStorageUnit === "gib"
            ? Math.round(rawNum * 1024 * 1024 * 1024)
            : rawNum;
        body.entitlements = [
          {
            entitlement_key: addonKey,
            limit_value: computedValue,
            is_unlimited: addonUnlimited,
          },
        ];
      }
      return apiFetch<TenantSubscriptionOverview>(
        `/platform/tenants/${tenantId}/subscription/`,
        { method: "PATCH", body }
      );
    },
    onSuccess: async () => {
      setError(null);
      setNotice("Tenant subscription & quota overrides saved.");
      setSubReason("");
      setCustomPriceInr("");
      setNextExpiresDate("");
      setAddonLimit("");
      setAddonUnlimited(false);
      await queryClient.invalidateQueries({
        queryKey: ["platform", "tenant-subscription", tenantId],
      });
      await queryClient.invalidateQueries({
        queryKey: ["platform", "tenant-detail", tenantId],
      });
    },
    onError: (err) => {
      setError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to update subscription."
      );
    },
  });

  const issueInvoiceMutation = useMutation({
    mutationFn: () => {
      const subtotalPaise = Math.max(0, Math.round(Number(subtotalInr) * 100));
      return apiFetch<BillingInvoiceRecord>(`/platform/tenants/${tenantId}/invoices/`, {
        method: "POST",
        headers: { "Idempotency-Key": createIdempotencyKey("inv") },
        body: {
          subscription_id: subQuery.data?.subscription.id,
          subtotal_paise: subtotalPaise,
          tax_inclusive: false,
          gst_rate_bps: Number(gstBps || 0),
          sac_code: sacCode.trim(),
          is_interstate: isInterstate,
          due_date: dueDate,
          reason: invReason.trim(),
        },
      });
    },
    onSuccess: async (inv) => {
      setInvoiceOpen(false);
      setInvoiceModalError(null);
      setInvReason("");
      setError(null);
      setNotice(`Issued immutable tax invoice ${inv.invoice_number}.`);
      await queryClient.invalidateQueries({
        queryKey: ["platform", "tenant-invoices", tenantId],
      });
    },
    onError: (err) => {
      setInvoiceModalError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to issue invoice."
      );
    },
  });

  const verifyPaymentMutation = useMutation({
    mutationFn: ({
      payment,
      decision,
      reason,
    }: {
      payment: PaymentTransactionRecord;
      decision: "VERIFIED" | "REJECTED";
      reason: string;
    }) =>
      apiFetch<PaymentTransactionRecord>(`/platform/payments/${payment.id}/verify/`, {
        method: "POST",
        headers: { "Idempotency-Key": createIdempotencyKey("verify") },
        body: { decision, reason },
      }),
    onSuccess: async (updated) => {
      setVerifyTarget(null);
      setError(null);
      setNotice(
        `Payment ${updated.reference_number} marked ${updated.verification_status}.`
      );
      await queryClient.invalidateQueries({
        queryKey: ["platform", "tenant-invoices", tenantId],
      });
      await queryClient.invalidateQueries({
        queryKey: ["platform", "tenant-subscription", tenantId],
      });
      await queryClient.invalidateQueries({
        queryKey: ["platform", "tenant-detail", tenantId],
      });
    },
    onError: (err) => {
      setVerifyTarget(null);
      setError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to verify payment transaction."
      );
    },
  });

  const handlePatchSubscription = (event: FormEvent) => {
    event.preventDefault();
    patchSubMutation.mutate();
  };

  const handleIssueInvoice = (event: FormEvent) => {
    event.preventDefault();
    setInvoiceModalError(null);
    issueInvoiceMutation.mutate();
  };

  const handleDownloadInvoicePdf = async (pdfFileId: string) => {
    try {
      const link = await apiFetch<DownloadUrlResponse>(
        `/platform/tenants/${tenantId}/documents/${pdfFileId}/download-url/`
      );
      window.open(link.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setError(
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
          <p className="font-mono text-[13px] font-medium">{row.invoice_number}</p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            {row.sac_code ? `SAC ${row.sac_code}` : "Annual Institutional Agreement"}
          </p>
        </div>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => (
        <Badge
          variant={
            row.status === "PAID"
              ? "success"
              : row.status === "ISSUED"
                ? "info"
                : row.status === "VOID"
                  ? "destructive"
                  : "outline"
          }
        >
          {row.status}
        </Badge>
      ),
    },
    {
      id: "total",
      header: "Total",
      align: "right",
      cell: (row) => (
        <span className="font-semibold tabular-nums">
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
      id: "actions",
      header: "PDF",
      align: "right",
      cell: (row) =>
        row.pdf_file_id ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void handleDownloadInvoicePdf(row.pdf_file_id!)}
          >
            <Download className="size-3.5" aria-hidden="true" />
            <span>PDF</span>
          </Button>
        ) : (
          <span className="text-[11px] text-[var(--muted-foreground)]">—</span>
        ),
    },
  ];

  const pendingPayments = (invoicesQuery.data?.results ?? []).flatMap((inv) =>
    inv.payments
      .filter((p) => p.verification_status === "PENDING_VERIFICATION")
      .map((p) => ({ invoiceNumber: inv.invoice_number, payment: p }))
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <Link
            href="/platform/tenants"
            className="mb-1 inline-flex items-center gap-1 text-[12px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
          >
            <ArrowLeft className="size-3.5" aria-hidden="true" />
            <span>Back to Institution Tenants</span>
          </Link>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em]">
            {detailQuery.data?.tenant.name ?? "Tenant Commercial Console"}
          </h1>
          <p className="text-[12px] text-[var(--muted-foreground)]">
            {detailQuery.data?.tenant.slug} · {detailQuery.data?.tenant.status}
          </p>
        </div>
        {subQuery.data?.subscription ? (
          <Button
            type="button"
            onClick={() => {
              setInvoiceModalError(null);
              setInvoiceOpen(true);
            }}
          >
            <FilePlus2 className="size-4" aria-hidden="true" />
            <span>Issue Annual Invoice</span>
          </Button>
        ) : null}
      </div>

      {notice ? (
        <div
          role="status"
          className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-4 py-3 text-[13px]"
        >
          <CheckCircle2 className="size-4 text-[var(--success)]" aria-hidden="true" />
          <span>{notice}</span>
        </div>
      ) : null}

      {error ? <ErrorState message={error} onRetry={() => setError(null)} /> : null}

      {subQuery.isLoading ? (
        <Skeleton className="h-56 w-full" />
      ) : subQuery.data ? (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <CardTitle as="h2">
                  Active Subscription ({subQuery.data.subscription.plan_name})
                </CardTitle>
                <Badge variant="info">{subQuery.data.subscription.status}</Badge>
              </div>
              <CardDescription>
                Live commercial state & entitlement usage (expires{" "}
                {new Date(subQuery.data.subscription.expires_at).toLocaleDateString()})
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2 text-[12px]">
              {subQuery.data.entitlements.map((e) => (
                <div
                  key={e.id}
                  className="flex items-center justify-between rounded-[var(--radius-sm)] border border-[var(--border)] px-3 py-2"
                >
                  <span className="font-medium">
                    {formatEntitlementLabel(e.entitlement_key)}
                  </span>
                  <span className="tabular-nums text-[var(--muted-foreground)]">
                    {e.is_unlimited
                      ? `${formatEntitlementQuantity(e.entitlement_key, e.current_usage)} / Unlimited`
                      : `${formatEntitlementQuantity(e.entitlement_key, e.current_usage)} / ${formatEntitlementQuantity(e.entitlement_key, e.limit_value)}`}
                  </span>
                </div>
              ))}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle as="h2">Override Subscription or Quota Add-Ons</CardTitle>
              <CardDescription>
                Updates Plan, lifecycle state, grace window, or entitlement ceiling with
                PlatformAuditLog entry
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form onSubmit={handlePatchSubscription} className="space-y-3">
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                  <Select
                    aria-label="Select commercial plan"
                    value={nextPlanId}
                    onChange={(e) => setNextPlanId(e.target.value)}
                  >
                    <option value="">Keep current plan</option>
                    {(plansQuery.data?.results ?? []).map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.code} — {p.name}
                      </option>
                    ))}
                  </Select>
                  <Select
                    aria-label="Subscription lifecycle status"
                    value={nextSubStatus}
                    onChange={(e) =>
                      setNextSubStatus(e.target.value as SubscriptionStatus | "")
                    }
                  >
                    <option value="">Keep current status</option>
                    <option value="PENDING_ACTIVATION">PENDING_ACTIVATION</option>
                    <option value="PILOT">PILOT</option>
                    <option value="ACTIVE">ACTIVE</option>
                    <option value="GRACE_PERIOD">GRACE_PERIOD</option>
                    <option value="EXPIRED_RESTRICTED">EXPIRED_RESTRICTED</option>
                    <option value="CANCELLED">CANCELLED</option>
                  </Select>
                  <Select
                    aria-label="Renewal status"
                    value={nextRenewalStatus}
                    onChange={(e) =>
                      setNextRenewalStatus(e.target.value as RenewalStatus | "")
                    }
                  >
                    <option value="">Keep renewal status</option>
                    <option value="UPCOMING">UPCOMING</option>
                    <option value="INVOICE_ISSUED">INVOICE_ISSUED</option>
                    <option value="RENEWED">RENEWED</option>
                    <option value="NOT_RENEWING">NOT_RENEWING</option>
                  </Select>
                  <Input
                    type="number"
                    min="0"
                    step="0.01"
                    aria-label="Custom annual price INR"
                    placeholder="Custom price (INR; 0 allowed)"
                    value={customPriceInr}
                    onChange={(e) => setCustomPriceInr(e.target.value)}
                  />
                  <Input
                    type="date"
                    aria-label="Subscription expiry date"
                    value={nextExpiresDate}
                    onChange={(e) => setNextExpiresDate(e.target.value)}
                  />
                  <Input
                    type="number"
                    min="0"
                    aria-label="Grace window days"
                    placeholder="Grace window days"
                    value={graceDays}
                    onChange={(e) => setGraceDays(e.target.value)}
                  />
                  <div className="space-y-2 sm:col-span-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <Select
                        aria-label="Entitlement key"
                        value={addonKey}
                        onChange={(e) => setAddonKey(e.target.value)}
                        className="flex-1"
                      >
                        {ENTITLEMENT_KEYS.map((key) => (
                          <option key={key} value={key}>
                            {key} — {formatEntitlementLabel(key)}
                          </option>
                        ))}
                      </Select>
                      {addonKey === "max_storage_bytes" ? (
                        <Select
                          aria-label="Storage cap unit"
                          value={addonStorageUnit}
                          onChange={(e) =>
                            setAddonStorageUnit(e.target.value as "bytes" | "gib")
                          }
                          className="w-24"
                        >
                          <option value="gib">GiB</option>
                          <option value="bytes">Bytes</option>
                        </Select>
                      ) : null}
                      <Input
                        type="number"
                        min="0"
                        step={
                          addonKey === "max_storage_bytes" && addonStorageUnit === "gib"
                            ? "0.1"
                            : "1"
                        }
                        disabled={addonUnlimited}
                        aria-label="Entitlement cap limit"
                        placeholder={
                          addonKey === "max_storage_bytes" && addonStorageUnit === "gib"
                            ? "GiB cap"
                            : "New cap (0 allowed)"
                        }
                        value={addonLimit}
                        onChange={(e) => setAddonLimit(e.target.value)}
                        className="w-32"
                      />
                    </div>
                    <label className="inline-flex items-center gap-2 text-[12px]">
                      <input
                        type="checkbox"
                        checked={addonUnlimited}
                        onChange={(e) => setAddonUnlimited(e.target.checked)}
                      />
                      <span>Unlimited quota override (`is_unlimited = true`)</span>
                    </label>
                  </div>
                </div>
                <Input
                  required
                  minLength={3}
                  placeholder="Mandatory audit reason (min 3 chars)"
                  value={subReason}
                  onChange={(e) => setSubReason(e.target.value)}
                />
                <Button type="submit" size="sm" isLoading={patchSubMutation.isPending}>
                  Apply Commercial Override
                </Button>
              </form>
            </CardContent>
          </Card>
        </div>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle as="h2">
            Pending Manual Payment Proofs ({pendingPayments.length})
          </CardTitle>
          <CardDescription>
            Verify NEFT/RTGS/IMPS/Cheque UTR proofs atomically to mark invoice PAID and
            activate institutional subscription for 12 months.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-2">
          {pendingPayments.length === 0 ? (
            <p className="text-[13px] text-[var(--muted-foreground)]">
              No pending UTR proofs awaiting verification for this tenant.
            </p>
          ) : (
            pendingPayments.map(({ invoiceNumber, payment }) => (
              <div
                key={payment.id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--border)] p-3 text-[13px]"
              >
                <div>
                  <p className="font-medium">
                    {invoiceNumber} ·{" "}
                    <span className="font-mono">{payment.reference_number}</span>
                  </p>
                  <p className="text-[12px] text-[var(--muted-foreground)] tabular-nums">
                    {payment.payment_method} · {formatPaiseToInr(payment.amount_paise)} ·
                    Paid on {payment.paid_on}
                  </p>
                </div>
                <div className="flex gap-2">
                  {payment.proof_file_id ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() =>
                        void handleDownloadInvoicePdf(payment.proof_file_id!)
                      }
                    >
                      <Download className="size-3.5" aria-hidden="true" />
                      <span>Proof</span>
                    </Button>
                  ) : null}
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => setVerifyTarget({ payment, decision: "VERIFIED" })}
                  >
                    <ShieldCheck className="size-3.5" aria-hidden="true" />
                    <span>Verify &amp; Activate</span>
                  </Button>
                  <Button
                    type="button"
                    variant="destructive"
                    size="sm"
                    onClick={() => setVerifyTarget({ payment, decision: "REJECTED" })}
                  >
                    <XCircle className="size-3.5" aria-hidden="true" />
                    <span>Reject</span>
                  </Button>
                </div>
              </div>
            ))
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle as="h2">
            Institutional Invoices ({invoicesQuery.data?.count ?? 0})
          </CardTitle>
          <CardDescription>
            Issued tax invoices and printable PDF download links.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <DataTable
            columns={invoiceColumns}
            rows={invoicesQuery.data?.results ?? []}
            getRowKey={(row) => row.id}
            isLoading={invoicesQuery.isLoading}
            emptyTitle="No invoices issued"
            emptyDescription="Issue an annual institutional invoice above to generate a printable PDF."
            emptyIcon={<FileText className="size-5" aria-hidden="true" />}
            pagination={
              invoicesQuery.data?.count !== undefined
                ? {
                    page: invPage,
                    pageSize: invPageSize,
                    totalCount: invoicesQuery.data.count,
                    onPageChange: setInvPage,
                    onPageSizeChange: (nextSize) => {
                      setInvPageSize(nextSize);
                      setInvPage(1);
                    },
                  }
                : undefined
            }
          />
        </CardContent>
      </Card>

      <Dialog
        open={invoiceOpen}
        onClose={() => {
          setInvoiceModalError(null);
          setInvoiceOpen(false);
        }}
        title="Issue Immutable Tax Invoice"
        description="Invoices are tax-exclusive (GOV-006) and protected against modification by PostgreSQL triggers."
      >
        <form onSubmit={handleIssueInvoice} className="space-y-4">
          {invoiceModalError ? <ErrorState message={invoiceModalError} /> : null}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label htmlFor="inv-sub-inr" className="block text-[12px] font-medium">
                Subtotal (INR)
              </label>
              <Input
                id="inv-sub-inr"
                type="number"
                step="0.01"
                min="0"
                required
                value={subtotalInr}
                onChange={(e) => setSubtotalInr(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <label htmlFor="inv-gst-bps" className="block text-[12px] font-medium">
                GST Rate (basis points; e.g. 1800 = 18%, 0 = placeholder)
              </label>
              <Input
                id="inv-gst-bps"
                type="number"
                min="0"
                value={gstBps}
                onChange={(e) => setGstBps(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <label htmlFor="inv-sac" className="block text-[12px] font-medium">
                SAC Code (GOV-006)
              </label>
              <Input
                id="inv-sac"
                maxLength={16}
                placeholder="Blank until Finance lock"
                value={sacCode}
                onChange={(e) => setSacCode(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <label htmlFor="inv-due" className="block text-[12px] font-medium">
                Due Date
              </label>
              <Input
                id="inv-due"
                type="date"
                required
                value={dueDate}
                onChange={(e) => setDueDate(e.target.value)}
              />
            </div>
          </div>
          <label className="inline-flex items-center gap-2 text-[13px]">
            <input
              type="checkbox"
              checked={isInterstate}
              onChange={(e) => setIsInterstate(e.target.checked)}
            />
            <span>Interstate supply (apply IGST instead of split CGST + SGST)</span>
          </label>
          <div className="space-y-1">
            <label htmlFor="inv-reason" className="block text-[12px] font-medium">
              Mandatory Audit Reason
            </label>
            <Input
              id="inv-reason"
              required
              minLength={3}
              placeholder="Annual renewal agreement reference"
              value={invReason}
              onChange={(e) => setInvReason(e.target.value)}
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setInvoiceOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" isLoading={issueInvoiceMutation.isPending}>
              Issue Immutable Invoice
            </Button>
          </div>
        </form>
      </Dialog>

      <ConfirmDialog
        open={Boolean(verifyTarget)}
        onClose={() => setVerifyTarget(null)}
        title={
          verifyTarget?.decision === "VERIFIED"
            ? "Verify Payment & Activate Subscription"
            : "Reject Payment Settlement Proof"
        }
        description={
          verifyTarget
            ? `UTR ${verifyTarget.payment.reference_number} for ${formatPaiseToInr(verifyTarget.payment.amount_paise)}`
            : ""
        }
        confirmLabel={
          verifyTarget?.decision === "VERIFIED" ? "Verify & Activate" : "Reject Proof"
        }
        confirmVariant={verifyTarget?.decision === "REJECTED" ? "destructive" : "primary"}
        requireReason
        isPending={verifyPaymentMutation.isPending}
        onConfirm={async (reason) => {
          if (!verifyTarget) {
            return;
          }
          await verifyPaymentMutation.mutateAsync({
            payment: verifyTarget.payment,
            decision: verifyTarget.decision,
            reason,
          });
        }}
      />
    </div>
  );
}
