"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Banknote, Lock, Plus, ReceiptText } from "lucide-react";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  FundingStatusBadge,
  formatResearchOpsDate,
} from "@/components/researchops/ResearchOpsBadges";
import { RESEARCHOPS_TEXTAREA_CLASS } from "@/components/researchops/ResearchOpsHelpers";
import {
  DataTable,
  DataTableColumn,
  ServerPagination,
} from "@/components/shared/DataTable";
import { EmptyState } from "@/components/shared/EmptyState";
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
import { LabOpsClientError } from "@/lib/api/errors";
import {
  createFundingTransaction,
  createProjectFunding,
  createSubmissionIdempotencyKey,
  formatPaiseToCurrency,
  listFundingTransactions,
  listProjectFundings,
  rupeesInputToPaise,
  toResearchOpsFormError,
} from "@/lib/api/researchops";
import type {
  FundingSourceTypeEnum,
  FundingTransaction,
  FundingTransactionTypeEnum,
  ResearchFunding,
  ResearchOpsFormError,
  ResearchProjectDetail,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const SOURCE_TYPES: FundingSourceTypeEnum[] = [
  "INTERNAL_INSTITUTION",
  "GOVERNMENT_GRANT",
  "INDUSTRY_SPONSORSHIP",
  "OTHER_EXTERNAL",
];
const TX_TYPES: FundingTransactionTypeEnum[] = ["DISBURSEMENT", "EXPENDITURE", "REFUND"];
const CURRENCIES = ["INR", "USD", "EUR", "GBP"] as const;

function GrantCreateForm({
  projectId,
  onClose,
  onSuccess,
}: {
  projectId: string;
  onClose: () => void;
  onSuccess: () => void;
}) {
  const [fundingAgency, setFundingAgency] = useState("");
  const [sourceType, setSourceType] =
    useState<FundingSourceTypeEnum>("INTERNAL_INSTITUTION");
  const [sanctionReference, setSanctionReference] = useState("");
  const [sanctionedDate, setSanctionedDate] = useState("");
  const [allocatedMajor, setAllocatedMajor] = useState("");
  const [currency, setCurrency] = useState("INR");
  const [status, setStatus] = useState<"SANCTIONED" | "PROPOSED">("SANCTIONED");
  const [idempotencyKey, setIdempotencyKey] = useState(() =>
    createSubmissionIdempotencyKey()
  );
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const rotateKey = () => setIdempotencyKey(createSubmissionIdempotencyKey());

  const mutation = useMutation({
    mutationFn: () => {
      const paise = rupeesInputToPaise(allocatedMajor);
      if (paise <= 0) {
        throw new Error("Allocated grant amount must be strictly positive.");
      }
      return createProjectFunding(
        projectId,
        {
          funding_agency: fundingAgency.trim(),
          source_type: sourceType,
          sanction_reference: sanctionReference.trim(),
          sanctioned_date: sanctionedDate || null,
          allocated_amount_paise: paise,
          currency,
          status,
        },
        { idempotencyKey }
      );
    },
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) => setError(toResearchOpsFormError(err, "Unable to allocate grant.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!fundingAgency.trim()) {
      setError({ message: "Funding agency name is required." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? <ErrorState message={error.message} requestId={error.requestId} /> : null}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="sm:col-span-2">
          <label htmlFor="grant-agency" className="mb-1 block text-[12px] font-medium">
            Funding agency / sponsor
          </label>
          <Input
            id="grant-agency"
            required
            maxLength={180}
            placeholder="e.g. DST SERB / Institutional Seed Fund"
            value={fundingAgency}
            onChange={(e) => {
              setFundingAgency(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label htmlFor="grant-source" className="mb-1 block text-[12px] font-medium">
            Source classification
          </label>
          <Select
            id="grant-source"
            value={sourceType}
            onChange={(e) => {
              setSourceType(e.target.value as FundingSourceTypeEnum);
              rotateKey();
            }}
          >
            {SOURCE_TYPES.map((st) => (
              <option key={st} value={st}>
                {st}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label htmlFor="grant-status" className="mb-1 block text-[12px] font-medium">
            Initial grant status
          </label>
          <Select
            id="grant-status"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value as "SANCTIONED" | "PROPOSED");
              rotateKey();
            }}
          >
            <option value="SANCTIONED">SANCTIONED</option>
            <option value="PROPOSED">PROPOSED</option>
          </Select>
        </div>

        <div>
          <label htmlFor="grant-amount" className="mb-1 block text-[12px] font-medium">
            Allocated amount ({currency})
          </label>
          <Input
            id="grant-amount"
            required
            inputMode="decimal"
            placeholder="e.g. 250000.00"
            value={allocatedMajor}
            onChange={(e) => {
              setAllocatedMajor(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label htmlFor="grant-currency" className="mb-1 block text-[12px] font-medium">
            Currency
          </label>
          <Select
            id="grant-currency"
            value={currency}
            onChange={(e) => {
              setCurrency(e.target.value);
              rotateKey();
            }}
          >
            {CURRENCIES.map((cur) => (
              <option key={cur} value={cur}>
                {cur}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label htmlFor="grant-ref" className="mb-1 block text-[12px] font-medium">
            Sanction reference
          </label>
          <Input
            id="grant-ref"
            variant="monospace"
            maxLength={100}
            placeholder="e.g. CRG/2026/001234"
            value={sanctionReference}
            onChange={(e) => {
              setSanctionReference(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label htmlFor="grant-date" className="mb-1 block text-[12px] font-medium">
            Sanctioned date (optional)
          </label>
          <Input
            id="grant-date"
            type="date"
            value={sanctionedDate}
            onChange={(e) => {
              setSanctionedDate(e.target.value);
              rotateKey();
            }}
          />
        </div>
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
        <Button type="submit" isLoading={mutation.isPending}>
          Allocate Grant
        </Button>
      </div>
    </form>
  );
}

function TransactionCreateForm({
  grant,
  onClose,
  onSuccess,
}: {
  grant: ResearchFunding;
  onClose: () => void;
  onSuccess: () => void;
}) {
  const [txType, setTxType] = useState<FundingTransactionTypeEnum>("DISBURSEMENT");
  const [budgetHead, setBudgetHead] = useState("");
  const [amountMajor, setAmountMajor] = useState("");
  const [txDate, setTxDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [voucherReference, setVoucherReference] = useState("");
  const [description, setDescription] = useState("");
  const [idempotencyKey, setIdempotencyKey] = useState(() =>
    createSubmissionIdempotencyKey()
  );
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const rotateKey = () => setIdempotencyKey(createSubmissionIdempotencyKey());

  const mutation = useMutation({
    mutationFn: () => {
      const amountPaise = rupeesInputToPaise(amountMajor);
      if (amountPaise <= 0) {
        throw new Error("Transaction amount must be strictly positive.");
      }
      return createFundingTransaction(
        grant.id,
        {
          transaction_type: txType,
          budget_head: budgetHead.trim(),
          amount_paise: amountPaise,
          transaction_date: txDate,
          voucher_reference: voucherReference.trim(),
          description: description.trim(),
        },
        { idempotencyKey }
      );
    },
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) =>
      setError(toResearchOpsFormError(err, "Unable to record ledger entry.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!budgetHead.trim() || !txDate) {
      setError({ message: "Budget head and transaction date are required." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      <div className="rounded-[var(--radius-md)] border border-[var(--info)] bg-[var(--info-subtle)] px-3 py-2 text-[12px]">
        Ledger entries are append-only and protected by mandatory Idempotency-Key (
        <span className="font-mono">{idempotencyKey.slice(0, 8)}</span>). Remaining
        allocation:{" "}
        <strong>
          {formatPaiseToCurrency(grant.remaining_allocated_paise, grant.currency)}
        </strong>{" "}
        · Cash in hand:{" "}
        <strong>{formatPaiseToCurrency(grant.cash_in_hand_paise, grant.currency)}</strong>
      </div>

      {error ? <ErrorState message={error.message} requestId={error.requestId} /> : null}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label htmlFor="tx-form-type" className="mb-1 block text-[12px] font-medium">
            Movement type
          </label>
          <Select
            id="tx-form-type"
            value={txType}
            onChange={(e) => {
              setTxType(e.target.value as FundingTransactionTypeEnum);
              rotateKey();
            }}
          >
            {TX_TYPES.map((tt) => (
              <option key={tt} value={tt}>
                {tt}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label htmlFor="tx-form-head" className="mb-1 block text-[12px] font-medium">
            Budget head
          </label>
          <Input
            id="tx-form-head"
            required
            maxLength={64}
            placeholder="e.g. Equipment / Consumables / Travel"
            value={budgetHead}
            onChange={(e) => {
              setBudgetHead(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label htmlFor="tx-form-amount" className="mb-1 block text-[12px] font-medium">
            Amount ({grant.currency})
          </label>
          <Input
            id="tx-form-amount"
            required
            inputMode="decimal"
            placeholder="e.g. 5000.50"
            value={amountMajor}
            onChange={(e) => {
              setAmountMajor(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label htmlFor="tx-form-date" className="mb-1 block text-[12px] font-medium">
            Transaction date
          </label>
          <Input
            id="tx-form-date"
            type="date"
            required
            value={txDate}
            onChange={(e) => {
              setTxDate(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div className="sm:col-span-2">
          <label htmlFor="tx-form-voucher" className="mb-1 block text-[12px] font-medium">
            Voucher / receipt reference
          </label>
          <Input
            id="tx-form-voucher"
            variant="monospace"
            placeholder="e.g. VCH-2026-884"
            value={voucherReference}
            onChange={(e) => {
              setVoucherReference(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div className="sm:col-span-2">
          <label htmlFor="tx-form-desc" className="mb-1 block text-[12px] font-medium">
            Description
          </label>
          <textarea
            id="tx-form-desc"
            className={RESEARCHOPS_TEXTAREA_CLASS}
            value={description}
            onChange={(e) => {
              setDescription(e.target.value);
              rotateKey();
            }}
          />
        </div>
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
        <Button type="submit" isLoading={mutation.isPending}>
          Record Ledger Entry
        </Button>
      </div>
    </form>
  );
}

export function ProjectFundingTab({
  project,
  onMutated,
}: {
  project: ResearchProjectDetail;
  onMutated: () => void;
}) {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();

  const isLockedTerminal =
    project.status === "CANCELLED" || project.status === "REJECTED";
  const canManageFunding = can("researchops.funding.manage") && !isLockedTerminal;

  const [selectedGrantId, setSelectedGrantId] = useState("");
  const [grantCreateOpen, setGrantCreateOpen] = useState(false);
  const [txModalOpen, setTxModalOpen] = useState(false);
  const [txTypeFilter, setTxTypeFilter] = useState<"" | FundingTransactionTypeEnum>("");
  const [grantsPage, setGrantsPage] = useState(1);
  const [txPage, setTxPage] = useState(1);

  const grantsQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(tenantId, "researchops", "project", project.id, "funding"),
          grantsPage,
        ]
      : ["idle"],
    queryFn: () => listProjectFundings(project.id, { page: grantsPage, page_size: 20 }),
    enabled: Boolean(tenantId),
  });

  const grants = grantsQuery.data?.results ?? [];
  const grantsTotal = grantsQuery.data?.count ?? grants.length;
  const activeGrant = grants.find((g) => g.id === selectedGrantId) ?? grants[0] ?? null;

  const txQuery = useQuery({
    queryKey:
      tenantId && activeGrant
        ? [
            ...tenantQueryKey(
              tenantId,
              "researchops",
              "funding",
              activeGrant.id,
              "transactions"
            ),
            txTypeFilter,
            txPage,
          ]
        : ["idle"],
    queryFn: () =>
      listFundingTransactions(activeGrant!.id, {
        transaction_type: txTypeFilter || undefined,
        page: txPage,
        page_size: 20,
      }),
    enabled: Boolean(tenantId && activeGrant),
  });

  const txColumns: DataTableColumn<FundingTransaction>[] = [
    {
      id: "type",
      header: "Movement",
      cell: (row) => (
        <Badge
          variant={
            row.transaction_type === "EXPENDITURE"
              ? "warning"
              : row.transaction_type === "DISBURSEMENT"
                ? "success"
                : "info"
          }
        >
          {row.transaction_type}
        </Badge>
      ),
    },
    {
      id: "head",
      header: "Budget Head & Reference",
      cell: (row) => (
        <div>
          <p className="font-medium text-[var(--foreground)]">{row.budget_head}</p>
          <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
            {row.voucher_reference || "—"}
          </p>
        </div>
      ),
    },
    {
      id: "amount",
      header: "Amount",
      align: "right",
      cell: (row) => (
        <span className="font-mono font-medium">
          {formatPaiseToCurrency(row.amount_paise, activeGrant?.currency ?? "INR")}
        </span>
      ),
    },
    {
      id: "date",
      header: "Date & Recorder",
      cell: (row) => (
        <div className="text-[12px] text-[var(--muted-foreground)]">
          <p>{formatResearchOpsDate(row.transaction_date)}</p>
          <p>{row.recorded_by_name}</p>
        </div>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader className="flex flex-wrap items-start justify-between gap-3 sm:flex-row">
          <div>
            <CardTitle as="h2">Grant Allocations</CardTitle>
            <CardDescription>
              Sanctioned and institutional grants linked to this project with live
              integer-paise accounting.
            </CardDescription>
          </div>
          {canManageFunding ? (
            <Button size="sm" onClick={() => setGrantCreateOpen(true)}>
              <Plus className="size-3.5" aria-hidden="true" />
              <span>Allocate Grant</span>
            </Button>
          ) : null}
        </CardHeader>

        <CardContent className="space-y-4">
          {grantsQuery.isError ? (
            <ErrorState
              message={
                grantsQuery.error instanceof Error
                  ? grantsQuery.error.message
                  : "Unable to load funding grants."
              }
              requestId={
                grantsQuery.error instanceof LabOpsClientError
                  ? grantsQuery.error.requestId
                  : undefined
              }
              onRetry={() => void grantsQuery.refetch()}
            />
          ) : null}

          {grants.length ? (
            <div className="space-y-3">
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                {grants.map((grant) => {
                  const selected = activeGrant?.id === grant.id;
                  return (
                    <button
                      key={grant.id}
                      type="button"
                      onClick={() => {
                        setSelectedGrantId(grant.id);
                        setTxPage(1);
                      }}
                      className={`rounded-[var(--radius-md)] border p-4 text-left transition-colors ${
                        selected
                          ? "border-[var(--primary)] bg-[var(--primary)]/5"
                          : "border-[var(--border)] hover:bg-[var(--muted)]/40"
                      }`}
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <p className="font-semibold text-[var(--foreground)]">
                            {grant.funding_agency}
                          </p>
                          <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
                            {grant.source_type}
                            {grant.sanction_reference
                              ? ` · ${grant.sanction_reference}`
                              : ""}
                          </p>
                        </div>
                        <FundingStatusBadge status={grant.status} />
                      </div>
                      <div className="mt-3 grid grid-cols-2 gap-2 text-[12px]">
                        <div>
                          <span className="text-[var(--muted-foreground)]">
                            Allocated
                          </span>
                          <p className="font-semibold tabular-nums">
                            {formatPaiseToCurrency(
                              grant.allocated_amount_paise,
                              grant.currency
                            )}
                          </p>
                        </div>
                        <div>
                          <span className="text-[var(--muted-foreground)]">
                            Disbursed
                          </span>
                          <p className="font-semibold tabular-nums">
                            {formatPaiseToCurrency(grant.disbursed_paise, grant.currency)}
                          </p>
                        </div>
                        <div>
                          <span className="text-[var(--muted-foreground)]">Spent</span>
                          <p className="font-semibold tabular-nums">
                            {formatPaiseToCurrency(grant.spent_paise, grant.currency)}
                          </p>
                        </div>
                        <div>
                          <span className="text-[var(--muted-foreground)]">
                            Cash in Hand
                          </span>
                          <p className="font-semibold tabular-nums text-[var(--success)]">
                            {formatPaiseToCurrency(
                              grant.cash_in_hand_paise,
                              grant.currency
                            )}
                          </p>
                        </div>
                      </div>
                    </button>
                  );
                })}
              </div>
              {grantsTotal > 20 || grantsPage > 1 ? (
                <ServerPagination
                  page={grantsPage}
                  pageSize={20}
                  totalCount={grantsTotal}
                  onPageChange={setGrantsPage}
                />
              ) : null}
            </div>
          ) : !grantsQuery.isLoading ? (
            <EmptyState
              icon={<Banknote className="size-5" aria-hidden="true" />}
              title="No grants allocated"
              description="Allocate an institutional or external sponsored grant to begin ledger tracking."
            />
          ) : null}
        </CardContent>
      </Card>

      {activeGrant ? (
        <Card>
          <CardHeader className="flex flex-wrap items-start justify-between gap-3 sm:flex-row">
            <div>
              <div className="flex items-center gap-2">
                <CardTitle as="h2">
                  Immutable Expenditure Ledger — {activeGrant.funding_agency}
                </CardTitle>
                <Badge variant="outline">
                  <Lock className="size-3" aria-hidden="true" />
                  Append-Only
                </Badge>
              </div>
              <CardDescription>
                Remaining allocation:{" "}
                {formatPaiseToCurrency(
                  activeGrant.remaining_allocated_paise,
                  activeGrant.currency
                )}{" "}
                · Cash in hand:{" "}
                {formatPaiseToCurrency(
                  activeGrant.cash_in_hand_paise,
                  activeGrant.currency
                )}
              </CardDescription>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Select
                aria-label="Filter ledger by transaction type"
                value={txTypeFilter}
                onChange={(e) => {
                  setTxTypeFilter(e.target.value as "" | FundingTransactionTypeEnum);
                  setTxPage(1);
                }}
                className="w-44"
              >
                <option value="">All movements</option>
                {TX_TYPES.map((tt) => (
                  <option key={tt} value={tt}>
                    {tt}
                  </option>
                ))}
              </Select>
              {canManageFunding && activeGrant.status !== "CLOSED" ? (
                <Button size="sm" onClick={() => setTxModalOpen(true)}>
                  <Plus className="size-3.5" aria-hidden="true" />
                  <span>Record Ledger Entry</span>
                </Button>
              ) : null}
            </div>
          </CardHeader>

          <CardContent>
            <DataTable
              columns={txColumns}
              rows={txQuery.data?.results ?? []}
              getRowKey={(r) => r.id}
              isLoading={txQuery.isLoading}
              error={
                txQuery.isError
                  ? {
                      message:
                        txQuery.error instanceof Error
                          ? txQuery.error.message
                          : "Unable to load funding transactions.",
                      requestId:
                        txQuery.error instanceof LabOpsClientError
                          ? txQuery.error.requestId
                          : undefined,
                    }
                  : null
              }
              onRetry={() => void txQuery.refetch()}
              emptyIcon={<ReceiptText className="size-5" aria-hidden="true" />}
              emptyTitle="No ledger entries yet"
              emptyDescription="Record a disbursement or expenditure with an Idempotency-Key."
              pagination={
                txQuery.data
                  ? {
                      page: txPage,
                      pageSize: 20,
                      totalCount:
                        txQuery.data.count ?? (txQuery.data.results ?? []).length,
                      onPageChange: setTxPage,
                    }
                  : undefined
              }
            />
          </CardContent>
        </Card>
      ) : null}

      <Dialog
        open={grantCreateOpen}
        onClose={() => setGrantCreateOpen(false)}
        title="Allocate Research Grant"
        description="Record an institutional or external sponsored grant for this project."
      >
        {grantCreateOpen ? (
          <GrantCreateForm
            projectId={project.id}
            onClose={() => setGrantCreateOpen(false)}
            onSuccess={() => {
              void queryClient.invalidateQueries({
                queryKey: tenantQueryKey(
                  tenantId,
                  "researchops",
                  "project",
                  project.id,
                  "funding"
                ),
              });
              onMutated();
            }}
          />
        ) : null}
      </Dialog>

      <Dialog
        open={txModalOpen && Boolean(activeGrant)}
        onClose={() => setTxModalOpen(false)}
        title="Record Append-Only Ledger Entry"
        description="Financial ledger rows cannot be updated or deleted once recorded."
      >
        {txModalOpen && activeGrant ? (
          <TransactionCreateForm
            key={activeGrant.id}
            grant={activeGrant}
            onClose={() => setTxModalOpen(false)}
            onSuccess={() => {
              void queryClient.invalidateQueries({
                queryKey: tenantQueryKey(
                  tenantId,
                  "researchops",
                  "project",
                  project.id,
                  "funding"
                ),
              });
              void queryClient.invalidateQueries({
                queryKey: tenantQueryKey(
                  tenantId,
                  "researchops",
                  "funding",
                  activeGrant.id,
                  "transactions"
                ),
              });
              onMutated();
            }}
          />
        ) : null}
      </Dialog>
    </div>
  );
}
