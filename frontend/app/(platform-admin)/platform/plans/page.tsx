"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CreditCard, Layers, Pencil, Plus } from "lucide-react";
import { FormEvent, useState } from "react";

import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { PaginatedResponse } from "@/lib/auth/types";
import {
  ENTITLEMENT_KEYS,
  formatEntitlementLabel,
  formatEntitlementQuantity,
  formatPaiseToInr,
  SubscriptionPlanRecord,
} from "@/lib/types/phase3";

export default function PlatformPlansPage() {
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingPlan, setEditingPlan] = useState<SubscriptionPlanRecord | null>(null);

  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [basePriceInr, setBasePriceInr] = useState("0");
  const [isCustomPricing, setIsCustomPricing] = useState(false);
  const [graceDays, setGraceDays] = useState("15");
  const [limits, setLimits] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const plansQuery = useQuery({
    queryKey: ["platform", "plans", page, pageSize],
    queryFn: () =>
      apiFetch<PaginatedResponse<SubscriptionPlanRecord>>(
        `/platform/plans/?page=${page}&page_size=${pageSize}`
      ),
  });

  const openCreate = () => {
    setEditingPlan(null);
    setCode("");
    setName("");
    setBasePriceInr("0");
    setIsCustomPricing(false);
    setGraceDays("15");
    setLimits({});
    setReason("");
    setError(null);
    setDialogOpen(true);
  };

  const openEdit = (plan: SubscriptionPlanRecord) => {
    setEditingPlan(plan);
    setCode(plan.code);
    setName(plan.name);
    setBasePriceInr(((plan.base_price_paise || 0) / 100).toString());
    setIsCustomPricing(plan.is_custom_pricing);
    setGraceDays(
      plan.default_grace_period_days !== null
        ? String(plan.default_grace_period_days)
        : "15"
    );
    const mapped: Record<string, string> = {};
    for (const key of ENTITLEMENT_KEYS) {
      if (plan.default_limits?.[key] !== undefined) {
        mapped[key] = String(plan.default_limits[key]);
      }
    }
    setLimits(mapped);
    setReason("");
    setError(null);
    setDialogOpen(true);
  };

  const saveMutation = useMutation({
    mutationFn: async () => {
      const cleanLimits: Record<string, number> = {};
      for (const key of ENTITLEMENT_KEYS) {
        const raw = limits[key]?.trim();
        if (raw !== undefined && raw !== "") {
          const parsed = Number(raw);
          if (!Number.isInteger(parsed) || parsed < 0) {
            throw new Error(`Invalid integer limit for ${key}.`);
          }
          cleanLimits[key] = parsed;
        }
      }
      const pricePaise = Math.max(0, Math.round(Number(basePriceInr || 0) * 100));
      const payload = {
        name: name.trim(),
        base_price_paise: pricePaise,
        is_custom_pricing: isCustomPricing,
        default_grace_period_days: graceDays.trim() ? Number(graceDays) : 15,
        default_limits: cleanLimits,
        includes_all_modules: true,
        reason: reason.trim(),
      };
      if (editingPlan) {
        return apiFetch<SubscriptionPlanRecord>(`/platform/plans/${editingPlan.id}/`, {
          method: "PATCH",
          body: payload,
        });
      }
      return apiFetch<SubscriptionPlanRecord>("/platform/plans/", {
        method: "POST",
        body: { ...payload, code: code.trim().toUpperCase() },
      });
    },
    onSuccess: async (saved) => {
      setDialogOpen(false);
      setError(null);
      setNotice(`Saved commercial plan ${saved.code} (${saved.name}).`);
      await queryClient.invalidateQueries({ queryKey: ["platform", "plans"] });
    },
    onError: (err) => {
      setError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : err instanceof Error
            ? err.message
            : "Unable to save subscription plan."
      );
    },
  });

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    saveMutation.mutate();
  };

  const columns: DataTableColumn<SubscriptionPlanRecord>[] = [
    {
      id: "plan",
      header: "Plan",
      cell: (row) => (
        <div>
          <p className="font-medium text-[var(--foreground)]">{row.name}</p>
          <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
            {row.code} · {row.billing_interval}
          </p>
        </div>
      ),
    },
    {
      id: "bundle",
      header: "Bundled Modules",
      cell: (row) => (
        <Badge variant={row.includes_all_modules ? "success" : "destructive"}>
          <Layers className="size-3" aria-hidden="true" />
          {row.includes_all_modules ? "All 3 Modules Included" : "Invalid Bundle"}
        </Badge>
      ),
    },
    {
      id: "pricing",
      header: "Base Annual Value",
      align: "right",
      cell: (row) =>
        row.is_custom_pricing
          ? "Custom Negotiated"
          : formatPaiseToInr(row.base_price_paise),
    },
    {
      id: "limits",
      header: "Default Entitlement Caps",
      cell: (row) => (
        <span className="font-mono text-[11px] text-[var(--muted-foreground)]">
          {Object.keys(row.default_limits || {}).length > 0
            ? JSON.stringify(row.default_limits)
            : "Configurable per institution"}
        </span>
      ),
    },
    {
      id: "actions",
      header: "Manage",
      align: "right",
      cell: (row) => (
        <Button type="button" variant="outline" size="sm" onClick={() => openEdit(row)}>
          <Pencil className="size-3.5" aria-hidden="true" />
          <span>Edit</span>
        </Button>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em]">
            Commercial Subscription Plans
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Configure all-in-one annual institutional tiers bundling LabOps, ResearchOps,
            and IndustryOps (GOV-002).
          </p>
        </div>
        <Button type="button" onClick={openCreate}>
          <Plus className="size-4" aria-hidden="true" />
          <span>Create Plan</span>
        </Button>
      </div>

      {notice ? (
        <p role="status" className="text-[13px] text-[var(--success)]">
          {notice}
        </p>
      ) : null}

      <DataTable
        columns={columns}
        rows={plansQuery.data?.results ?? []}
        getRowKey={(row) => row.id}
        isLoading={plansQuery.isLoading}
        error={
          plansQuery.error
            ? {
                message:
                  plansQuery.error instanceof LabOpsClientError
                    ? plansQuery.error.message
                    : "Unable to load subscription plans.",
                requestId:
                  plansQuery.error instanceof LabOpsClientError
                    ? plansQuery.error.requestId
                    : undefined,
              }
            : null
        }
        onRetry={() => void plansQuery.refetch()}
        emptyTitle="No commercial plans defined"
        emptyDescription="Create an institutional tier with configurable entitlements and annual custom/standard pricing."
        emptyIcon={<CreditCard className="size-5" aria-hidden="true" />}
        pagination={
          plansQuery.data?.count !== undefined
            ? {
                page,
                pageSize,
                totalCount: plansQuery.data.count,
                onPageChange: setPage,
                onPageSizeChange: (nextSize) => {
                  setPageSize(nextSize);
                  setPage(1);
                },
              }
            : undefined
        }
      />

      <Dialog
        open={dialogOpen}
        onClose={() => setDialogOpen(false)}
        title={
          editingPlan
            ? `Update Plan (${editingPlan.code})`
            : "Create All-In-One Commercial Plan"
        }
        description="Unbundled module tiers are forbidden under GOV-002; includes_all_modules remains locked true."
        className="max-w-2xl"
      >
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {!editingPlan ? (
              <div className="space-y-1">
                <label htmlFor="plan-code" className="block text-[12px] font-medium">
                  Plan Code
                </label>
                <Input
                  id="plan-code"
                  required
                  maxLength={32}
                  placeholder="INSTITUTIONAL_UNIFIED"
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                />
              </div>
            ) : null}
            <div className="space-y-1">
              <label htmlFor="plan-name" className="block text-[12px] font-medium">
                Plan Name
              </label>
              <Input
                id="plan-name"
                required
                maxLength={100}
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <label htmlFor="plan-price-inr" className="block text-[12px] font-medium">
                Base Annual Price (INR; 0 if placeholder)
              </label>
              <Input
                id="plan-price-inr"
                type="number"
                step="0.01"
                min="0"
                value={basePriceInr}
                onChange={(e) => setBasePriceInr(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <label htmlFor="plan-grace" className="block text-[12px] font-medium">
                Default Grace Window (days)
              </label>
              <Input
                id="plan-grace"
                type="number"
                min="0"
                value={graceDays}
                onChange={(e) => setGraceDays(e.target.value)}
              />
            </div>
          </div>

          <label className="inline-flex items-center gap-2 text-[13px]">
            <input
              type="checkbox"
              checked={isCustomPricing}
              onChange={(e) => setIsCustomPricing(e.target.checked)}
            />
            <span>Negotiated Custom Institutional Quote (no public list price)</span>
          </label>

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            {ENTITLEMENT_KEYS.map((key) => {
              const rawVal = limits[key];
              const parsedBytes =
                key === "max_storage_bytes" && rawVal && !Number.isNaN(Number(rawVal))
                  ? Number(rawVal)
                  : null;
              return (
                <div key={key} className="space-y-1">
                  <label htmlFor={`lim-${key}`} className="block text-[11px] font-medium">
                    <span className="font-mono">{key}</span>{" "}
                    <span className="text-[var(--muted-foreground)]">
                      ({formatEntitlementLabel(key)})
                    </span>
                  </label>
                  <Input
                    id={`lim-${key}`}
                    type="number"
                    min="0"
                    placeholder={
                      key === "max_storage_bytes"
                        ? "Bytes (e.g. 10737418240 = 10 GiB)"
                        : "Unlimited / unset"
                    }
                    value={limits[key] ?? ""}
                    onChange={(e) =>
                      setLimits((prev) => ({ ...prev, [key]: e.target.value }))
                    }
                  />
                  {parsedBytes !== null && parsedBytes > 0 ? (
                    <p className="text-[10px] text-[var(--muted-foreground)] tabular-nums">
                      ≈ {formatEntitlementQuantity(key, parsedBytes)}
                    </p>
                  ) : null}
                </div>
              );
            })}
          </div>

          <div className="space-y-1">
            <label htmlFor="plan-reason" className="block text-[12px] font-medium">
              Mandatory Audit Reason
            </label>
            <Input
              id="plan-reason"
              required
              minLength={3}
              placeholder="Document pricing or entitlement cap decision"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </div>

          {error ? (
            <p role="alert" className="text-[12px] text-[var(--destructive)]">
              {error}
            </p>
          ) : null}

          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setDialogOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" isLoading={saveMutation.isPending}>
              {editingPlan ? "Save Plan Changes" : "Create Plan"}
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
