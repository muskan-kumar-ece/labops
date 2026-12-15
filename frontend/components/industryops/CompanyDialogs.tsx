"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { AlertTriangle, Building2 } from "lucide-react";
import { FormEvent, useState } from "react";

import {
  CompanyStatusBadge,
  formatSafeHttpUrl,
} from "@/components/industryops/CompanyBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ErrorState } from "@/components/shared/ErrorState";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  CompanyQuotaSummary,
  CompanyRecord,
  CompanyStatus,
  createCompany,
  createIndustryOpsIdempotencyKey,
  listIndustryOpsCandidateMembers,
  toIndustryOpsFormError,
  updateCompany,
} from "@/lib/api/industryops";

function CompanyFormBody({
  tenantId,
  company,
  quota,
  defaultOwnerMembershipId,
  onSuccess,
  onClose,
}: {
  tenantId: string;
  company?: CompanyRecord | null;
  quota?: CompanyQuotaSummary;
  defaultOwnerMembershipId?: string;
  onSuccess: (saved: CompanyRecord, actionLabel: string) => void;
  onClose: () => void;
}) {
  const isEdit = Boolean(company);
  const [name, setName] = useState(company?.name ?? "");
  const [industrySector, setIndustrySector] = useState(company?.industry_sector ?? "");
  const [website, setWebsite] = useState(company?.website ?? "");
  const [city, setCity] = useState(company?.city ?? "");
  const [address, setAddress] = useState(company?.address ?? "");
  const [status, setStatus] = useState<CompanyStatus>(company?.status ?? "ACTIVE");
  const [ownerMembershipId, setOwnerMembershipId] = useState<string>(
    company?.owner_membership_id ?? defaultOwnerMembershipId ?? ""
  );
  const [idempotencyKey] = useState(() => createIndustryOpsIdempotencyKey());
  const [formError, setFormError] = useState<{
    message: string;
    requestId?: string;
  } | null>(null);

  const membersQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-candidate-members")
      : ["idle", "industryops-candidate-members"],
    queryFn: () => listIndustryOpsCandidateMembers({ page_size: 100 }),
    enabled: Boolean(tenantId),
  });

  const quotaBlockedOnCreate =
    !isEdit &&
    quota !== undefined &&
    (!quota.is_configured ||
      (!quota.is_unlimited && quota.remaining !== null && quota.remaining <= 0));

  const quotaBlockedOnReactivate =
    isEdit &&
    company?.status === "INACTIVE" &&
    status !== "INACTIVE" &&
    quota !== undefined &&
    (!quota.is_configured ||
      (!quota.is_unlimited && quota.remaining !== null && quota.remaining <= 0));

  const mutation = useMutation({
    mutationFn: () => {
      if (isEdit && company) {
        return updateCompany(company.id, {
          name: name.trim(),
          industry_sector: industrySector.trim(),
          website: website.trim(),
          city: city.trim(),
          address: address.trim(),
          status,
          owner_membership_id: ownerMembershipId || null,
          expected_updated_at: company.updated_at,
        });
      }
      return createCompany(
        {
          name: name.trim(),
          industry_sector: industrySector.trim(),
          website: website.trim(),
          city: city.trim(),
          address: address.trim(),
          status,
          owner_membership_id: ownerMembershipId || null,
        },
        { idempotencyKey }
      );
    },
    onSuccess: (saved) => {
      onSuccess(
        saved,
        isEdit
          ? `Updated partner company "${saved.name}".`
          : `Registered partner company "${saved.name}".`
      );
      onClose();
    },
    onError: (err) => {
      setFormError(
        toIndustryOpsFormError(
          err,
          isEdit ? "Unable to update company." : "Unable to register company."
        )
      );
    },
  });

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setFormError(null);
    if (!name.trim()) {
      setFormError({ message: "Company legal or brand name is required." });
      return;
    }
    if (website.trim() && !formatSafeHttpUrl(website.trim())) {
      setFormError({ message: "Website must begin with http:// or https://." });
      return;
    }
    mutation.mutate();
  }

  const members = membersQuery.data?.results ?? [];

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {formError ? (
        <ErrorState
          title="Could not save partner company"
          message={formError.message}
          requestId={formError.requestId}
        />
      ) : null}

      {quotaBlockedOnCreate || quotaBlockedOnReactivate ? (
        <div className="flex items-start gap-2 rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-3 py-2.5 text-[12px] text-[var(--foreground)]">
          <AlertTriangle
            className="mt-0.5 size-4 shrink-0 text-[var(--warning)]"
            aria-hidden="true"
          />
          <div>
            <p className="font-semibold">Company capacity limit reached</p>
            <p className="mt-0.5 text-[var(--muted-foreground)]">
              Current usage ({quota?.current_usage ?? 0} /{" "}
              {quota?.is_unlimited
                ? "Unlimited"
                : quota?.is_configured
                  ? (quota.limit_value ?? 0)
                  : "Unconfigured"}
              ) leaves no free Prospect/Active slots. Deactivate an unused partner or
              request an add-on entitlement expansion.
            </p>
          </div>
        </div>
      ) : null}

      <div className="grid gap-4 sm:grid-cols-2">
        <div className="sm:col-span-2">
          <label
            htmlFor="comp-name"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Company Name <span className="text-[var(--destructive)]">*</span>
          </label>
          <Input
            id="comp-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g., Bharat Photonics Pvt Ltd"
            maxLength={200}
            required
          />
          <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
            Must be unique across your institution (case- and whitespace-normalized).
          </p>
        </div>

        <div>
          <label
            htmlFor="comp-status"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Relationship Status
          </label>
          <Select
            id="comp-status"
            value={status}
            onChange={(e) => setStatus(e.target.value as CompanyStatus)}
          >
            <option value="ACTIVE">Active (counts toward quota)</option>
            <option value="PROSPECT">Prospect (counts toward quota)</option>
            {isEdit ? (
              <option value="INACTIVE">Inactive (frees quota, preserves history)</option>
            ) : null}
          </Select>
        </div>

        <div>
          <label
            htmlFor="comp-sector"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Industry Sector
          </label>
          <Input
            id="comp-sector"
            value={industrySector}
            onChange={(e) => setIndustrySector(e.target.value)}
            placeholder="e.g., Semiconductors, FinTech, Biotech"
            maxLength={100}
          />
        </div>

        <div>
          <label
            htmlFor="comp-city"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            City / Location
          </label>
          <Input
            id="comp-city"
            value={city}
            onChange={(e) => setCity(e.target.value)}
            placeholder="e.g., Bengaluru"
            maxLength={100}
          />
        </div>

        <div>
          <label
            htmlFor="comp-website"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Website URL
          </label>
          <Input
            id="comp-website"
            type="url"
            value={website}
            onChange={(e) => setWebsite(e.target.value)}
            placeholder="https://example.com"
            maxLength={255}
          />
        </div>

        <div className="sm:col-span-2">
          <label
            htmlFor="comp-owner"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Internal Institutional Owner
          </label>
          <Select
            id="comp-owner"
            value={ownerMembershipId}
            onChange={(e) => setOwnerMembershipId(e.target.value)}
          >
            <option value="">Unassigned (Tenant-level oversight)</option>
            {members.map((member) => (
              <option key={member.id} value={member.id}>
                {member.full_name}
                {member.employee_code ? ` (${member.employee_code})` : ""}
              </option>
            ))}
          </Select>
          <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
            Assigning an owner enables campus/department-scoped visibility for that
            officer&apos;s unit.
          </p>
        </div>

        <div className="sm:col-span-2">
          <label
            htmlFor="comp-address"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Registered Office Address
          </label>
          <textarea
            id="comp-address"
            rows={3}
            value={address}
            onChange={(e) => setAddress(e.target.value)}
            placeholder="Street address, industrial estate, or campus office details"
            className="flex w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[14px] text-[var(--foreground)] placeholder:text-[var(--muted-foreground)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
          />
        </div>
      </div>

      <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] pt-4">
        <Button variant="outline" onClick={onClose} disabled={mutation.isPending}>
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          {isEdit ? "Save Changes" : "Register Partner"}
        </Button>
      </div>
    </form>
  );
}

export function CompanyFormDialog({
  open,
  onClose,
  tenantId,
  company,
  quota,
  defaultOwnerMembershipId,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  tenantId: string;
  company?: CompanyRecord | null;
  quota?: CompanyQuotaSummary;
  defaultOwnerMembershipId?: string;
  onSuccess: (saved: CompanyRecord, noticeMessage: string) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={company ? `Edit ${company.name}` : "Register Partner Company"}
      description={
        company
          ? "Update corporate metadata, institutional owner, or portfolio status."
          : "Add an industry partner to your institutional portfolio (M6-PO-04 quota applies)."
      }
      className="max-w-xl"
    >
      {open ? (
        <CompanyFormBody
          key={company ? `${company.id}:${company.updated_at}` : "create-company"}
          tenantId={tenantId}
          company={company}
          quota={quota}
          defaultOwnerMembershipId={defaultOwnerMembershipId}
          onSuccess={onSuccess}
          onClose={onClose}
        />
      ) : null}
    </Dialog>
  );
}

function StatusTransitionBody({
  company,
  targetStatus,
  quota,
  onSuccess,
  onClose,
}: {
  company: CompanyRecord;
  targetStatus: CompanyStatus;
  quota?: CompanyQuotaSummary;
  onSuccess: (saved: CompanyRecord, noticeMessage: string) => void;
  onClose: () => void;
}) {
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );
  const isReactivating = company.status === "INACTIVE" && targetStatus !== "INACTIVE";
  const willFreeSlot = company.status !== "INACTIVE" && targetStatus === "INACTIVE";

  const mutation = useMutation({
    mutationFn: () =>
      updateCompany(company.id, {
        status: targetStatus,
        expected_updated_at: company.updated_at,
      }),
    onSuccess: (saved) => {
      onSuccess(saved, `"${saved.name}" transitioned to ${saved.status}.`);
      onClose();
    },
    onError: (err) => setError(toIndustryOpsFormError(err, "Status transition failed.")),
  });

  return (
    <div className="space-y-4">
      {error ? (
        <ErrorState
          title="Transition blocked"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 p-3 text-[13px]">
        <div className="flex flex-wrap items-center gap-2">
          <Building2
            className="size-4 text-[var(--muted-foreground)]"
            aria-hidden="true"
          />
          <span className="font-medium text-[var(--foreground)]">{company.name}</span>
          <CompanyStatusBadge status={company.status} />
          <span aria-hidden="true">→</span>
          <CompanyStatusBadge status={targetStatus} />
        </div>
        <p className="mt-2 text-[12px] text-[var(--muted-foreground)]">
          {willFreeSlot
            ? "Moving this partner to INACTIVE releases one max_companies quota slot while preserving all contacts, interactions, and attached documents."
            : isReactivating
              ? `Reactivating from INACTIVE to ${targetStatus} consumes one max_companies entitlement slot (current usage: ${quota?.current_usage ?? 0} / ${quota?.is_unlimited ? "Unlimited" : (quota?.limit_value ?? "?")}).`
              : `Both PROSPECT and ACTIVE statuses consume one max_companies quota slot.`}
        </p>
      </div>

      <div className="flex items-center justify-end gap-2">
        <Button variant="outline" onClick={onClose} disabled={mutation.isPending}>
          Cancel
        </Button>
        <Button
          variant={targetStatus === "INACTIVE" ? "destructive" : "primary"}
          onClick={() => {
            setError(null);
            mutation.mutate();
          }}
          isLoading={mutation.isPending}
        >
          Confirm Transition
        </Button>
      </div>
    </div>
  );
}

export function CompanyStatusTransitionDialog({
  open,
  onClose,
  company,
  targetStatus,
  quota,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  company: CompanyRecord | null;
  targetStatus: CompanyStatus | null;
  quota?: CompanyQuotaSummary;
  onSuccess: (saved: CompanyRecord, noticeMessage: string) => void;
}) {
  return (
    <Dialog
      open={open && Boolean(company && targetStatus)}
      onClose={onClose}
      title="Confirm Partner Status Change"
      description="Lifecycle changes are audit logged and respect M6-PO-04 quota rules."
      className="max-w-md"
    >
      {open && company && targetStatus ? (
        <StatusTransitionBody
          key={`${company.id}:${targetStatus}:${company.updated_at}`}
          company={company}
          targetStatus={targetStatus}
          quota={quota}
          onSuccess={onSuccess}
          onClose={onClose}
        />
      ) : null}
    </Dialog>
  );
}
