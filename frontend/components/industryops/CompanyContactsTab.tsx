"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Mail, Phone, Plus, Shield, Star, UserMinus, UserPen } from "lucide-react";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ConfirmDialog } from "@/components/shared/ConfirmDialog";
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
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Sheet } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import {
  CompanyContactRecord,
  createCompanyContact,
  createIndustryOpsIdempotencyKey,
  listCompanyContacts,
  toIndustryOpsFormError,
  updateCompanyContact,
} from "@/lib/api/industryops";

function ContactDrawerForm({
  companyId,
  contact,
  onSaved,
  onClose,
}: {
  companyId: string;
  contact?: CompanyContactRecord | null;
  onSaved: (message: string) => void;
  onClose: () => void;
}) {
  const isEdit = Boolean(contact);
  const [fullName, setFullName] = useState(contact?.full_name ?? "");
  const [designation, setDesignation] = useState(contact?.designation ?? "");
  const [department, setDepartment] = useState(contact?.department ?? "");
  const [email, setEmail] = useState(contact?.email ?? "");
  const [phone, setPhone] = useState(contact?.phone ?? "");
  const [isPrimary, setIsPrimary] = useState(contact?.is_primary ?? false);
  const [idempotencyKey] = useState(() => createIndustryOpsIdempotencyKey());
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const mutation = useMutation({
    mutationFn: () => {
      if (isEdit && contact) {
        return updateCompanyContact(companyId, contact.id, {
          full_name: fullName.trim(),
          designation: designation.trim(),
          department: department.trim(),
          email: email.trim(),
          phone: phone.trim(),
          is_primary: contact.is_active ? isPrimary : false,
          expected_updated_at: contact.updated_at,
        });
      }
      return createCompanyContact(
        companyId,
        {
          full_name: fullName.trim(),
          designation: designation.trim(),
          department: department.trim(),
          email: email.trim(),
          phone: phone.trim(),
          is_primary: isPrimary,
          is_active: true,
        },
        { idempotencyKey }
      );
    },
    onSuccess: (saved) => {
      onSaved(
        isEdit
          ? `Updated contact "${saved.full_name}".`
          : `Added contact "${saved.full_name}".`
      );
      onClose();
    },
    onError: (err) =>
      setError(toIndustryOpsFormError(err, "Unable to save company contact.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!fullName.trim()) {
      setError({ message: "Contact full name is required." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title="Could not save contact"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 p-3 text-[12px] text-[var(--muted-foreground)]">
        B2B contact records do not create external login credentials (`ADR-009`) and
        consume zero company quota slots.
      </div>

      <div>
        <label
          htmlFor="contact-full-name"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Full Name <span className="text-[var(--destructive)]">*</span>
        </label>
        <Input
          id="contact-full-name"
          value={fullName}
          onChange={(e) => setFullName(e.target.value)}
          placeholder="e.g., Priya Nair"
          maxLength={150}
          required
        />
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="contact-designation"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Designation
          </label>
          <Input
            id="contact-designation"
            value={designation}
            onChange={(e) => setDesignation(e.target.value)}
            placeholder="University Relations Lead"
            maxLength={100}
          />
        </div>
        <div>
          <label
            htmlFor="contact-department"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Department
          </label>
          <Input
            id="contact-department"
            value={department}
            onChange={(e) => setDepartment(e.target.value)}
            placeholder="Talent Acquisition"
            maxLength={100}
          />
        </div>
      </div>

      <div>
        <label
          htmlFor="contact-email"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Corporate Email
        </label>
        <Input
          id="contact-email"
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="name@company.com"
          maxLength={254}
        />
      </div>

      <div>
        <label
          htmlFor="contact-phone"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Corporate Phone
        </label>
        <Input
          id="contact-phone"
          value={phone}
          onChange={(e) => setPhone(e.target.value)}
          placeholder="+91 9845012345"
          maxLength={24}
        />
      </div>

      <div className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--border)] px-3 py-2.5">
        <input
          id="contact-primary"
          type="checkbox"
          checked={isPrimary}
          disabled={Boolean(contact && !contact.is_active)}
          onChange={(e) => setIsPrimary(e.target.checked)}
          className="mt-1 h-4 w-4 rounded border-[var(--border)] text-[var(--primary)]"
        />
        <label htmlFor="contact-primary" className="text-[13px] text-[var(--foreground)]">
          <span className="font-medium">Primary partner point of contact</span>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            Setting a new active primary contact automatically updates any previous
            primary contact for this company.
          </p>
        </label>
      </div>

      <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] pt-4">
        <Button variant="outline" onClick={onClose} disabled={mutation.isPending}>
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          {isEdit ? "Save Contact" : "Add Contact"}
        </Button>
      </div>
    </form>
  );
}

export function CompanyContactsTab({
  tenantId,
  companyId,
  canManage,
  onCompanyStatsChanged,
}: {
  tenantId: string;
  companyId: string;
  canManage: boolean;
  onCompanyStatsChanged: () => void;
}) {
  const queryClient = useQueryClient();
  const [statusFilter, setStatusFilter] = useState<"all" | "active" | "inactive">("all");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [editing, setEditing] = useState<CompanyContactRecord | null>(null);
  const [deactivatingTarget, setDeactivatingTarget] =
    useState<CompanyContactRecord | null>(null);
  const [deactivateError, setDeactivateError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<{
    message: string;
    requestId?: string;
  } | null>(null);

  const contactsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-company-contacts", companyId, statusFilter)
      : ["idle", "industryops-company-contacts"],
    queryFn: () =>
      listCompanyContacts(companyId, {
        is_active:
          statusFilter === "active"
            ? true
            : statusFilter === "inactive"
              ? false
              : undefined,
        page_size: 100,
      }),
    enabled: Boolean(tenantId && companyId),
  });

  function refreshAll() {
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-company-contacts", companyId),
    });
    onCompanyStatsChanged();
  }

  const promoteMutation = useMutation({
    mutationFn: (ct: CompanyContactRecord) =>
      updateCompanyContact(companyId, ct.id, {
        is_primary: true,
        expected_updated_at: ct.updated_at,
      }),
    onSuccess: (saved) => {
      setActionError(null);
      setNotice(`"${saved.full_name}" is now the primary contact.`);
      refreshAll();
    },
    onError: (err) =>
      setActionError(toIndustryOpsFormError(err, "Unable to set primary contact.")),
  });

  const deactivateMutation = useMutation({
    mutationFn: (ct: CompanyContactRecord) =>
      updateCompanyContact(companyId, ct.id, {
        is_active: false,
        expected_updated_at: ct.updated_at,
      }),
    onSuccess: (saved) => {
      setDeactivateError(null);
      setDeactivatingTarget(null);
      setNotice(`Deactivated contact "${saved.full_name}".`);
      refreshAll();
    },
    onError: (err) => {
      const parsed = toIndustryOpsFormError(err, "Unable to deactivate contact.");
      setDeactivateError(
        parsed.requestId
          ? `${parsed.message} (request_id: ${parsed.requestId})`
          : parsed.message
      );
    },
  });

  const rows = contactsQuery.data?.results ?? [];

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle as="h2">Partner Contacts Directory</CardTitle>
          <CardDescription>
            Non-login institutional points of contact (`ADR-009`). Unmasked emails and
            phones are withheld from audit logs.
          </CardDescription>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="w-40">
            <label htmlFor="contacts-active-filter" className="sr-only">
              Filter contacts by status
            </label>
            <Select
              id="contacts-active-filter"
              value={statusFilter}
              onChange={(e) =>
                setStatusFilter(e.target.value as "all" | "active" | "inactive")
              }
            >
              <option value="all">All contacts</option>
              <option value="active">Active only</option>
              <option value="inactive">Inactive only</option>
            </Select>
          </div>
          {canManage ? (
            <Button
              onClick={() => {
                setEditing(null);
                setDrawerOpen(true);
              }}
            >
              <Plus className="size-4" aria-hidden="true" />
              <span>Add Contact</span>
            </Button>
          ) : null}
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        {notice ? (
          <div className="rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-3 py-2 text-[13px] text-[var(--foreground)]">
            {notice}
          </div>
        ) : null}

        {actionError ? (
          <ErrorState
            title="Contact action failed"
            message={actionError.message}
            requestId={actionError.requestId}
          />
        ) : null}

        {contactsQuery.isLoading ? (
          <div className="space-y-2.5">
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-16 w-full" />
          </div>
        ) : contactsQuery.error ? (
          <ErrorState
            title="Unable to load partner contacts"
            message={
              toIndustryOpsFormError(contactsQuery.error, "Failed to load contacts.")
                .message
            }
            requestId={
              toIndustryOpsFormError(contactsQuery.error, "Failed to load contacts.")
                .requestId
            }
            onRetry={() => void contactsQuery.refetch()}
          />
        ) : rows.length === 0 ? (
          <EmptyState
            title="No partner contacts recorded"
            description="Add corporate HR, R&D, or engineering representatives so officers can link interactions accurately."
            actionLabel={canManage ? "Add Contact" : undefined}
            onAction={
              canManage
                ? () => {
                    setEditing(null);
                    setDrawerOpen(true);
                  }
                : undefined
            }
          />
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {rows.map((ct) => (
              <article
                key={ct.id}
                className="flex flex-col justify-between rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4"
              >
                <div className="space-y-2">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <h3 className="text-[14px] font-semibold text-[var(--foreground)]">
                        {ct.full_name}
                      </h3>
                      <p className="text-[12px] text-[var(--muted-foreground)]">
                        {[ct.designation, ct.department].filter(Boolean).join(" · ") ||
                          "No designation recorded"}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {ct.is_primary && ct.is_active ? (
                        <Badge variant="industryops">Primary</Badge>
                      ) : null}
                      <Badge variant={ct.is_active ? "success" : "neutral"}>
                        {ct.is_active ? "Active" : "Inactive"}
                      </Badge>
                    </div>
                  </div>

                  <div className="space-y-1 text-[12px] text-[var(--muted-foreground)]">
                    <p className="flex items-center gap-1.5">
                      <Mail className="size-3.5 shrink-0" aria-hidden="true" />
                      <span>{ct.email || "No email provided"}</span>
                    </p>
                    <p className="flex items-center gap-1.5">
                      <Phone className="size-3.5 shrink-0" aria-hidden="true" />
                      <span className="font-mono">{ct.phone || "No phone provided"}</span>
                    </p>
                  </div>
                </div>

                {canManage ? (
                  <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-[var(--border)] pt-3">
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        setEditing(ct);
                        setDrawerOpen(true);
                      }}
                    >
                      <UserPen className="size-3.5" aria-hidden="true" />
                      <span>Edit</span>
                    </Button>
                    {ct.is_active && !ct.is_primary ? (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={promoteMutation.isPending}
                        onClick={() => {
                          setNotice(null);
                          setActionError(null);
                          promoteMutation.mutate(ct);
                        }}
                      >
                        <Star className="size-3.5" aria-hidden="true" />
                        <span>Set Primary</span>
                      </Button>
                    ) : null}
                    {ct.is_active ? (
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => {
                          setDeactivateError(null);
                          setDeactivatingTarget(ct);
                        }}
                      >
                        <UserMinus className="size-3.5" aria-hidden="true" />
                        <span>Deactivate</span>
                      </Button>
                    ) : (
                      <span className="inline-flex items-center gap-1 text-[11px] text-[var(--muted-foreground)]">
                        <Shield className="size-3" aria-hidden="true" />
                        Historical record preserved
                      </span>
                    )}
                  </div>
                ) : null}
              </article>
            ))}
          </div>
        )}
      </CardContent>

      <Sheet
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        side="right"
        title={editing ? `Edit ${editing.full_name}` : "Add Partner Contact"}
      >
        {drawerOpen ? (
          <ContactDrawerForm
            key={editing ? `${editing.id}:${editing.updated_at}` : "create-contact"}
            companyId={companyId}
            contact={editing}
            onSaved={(msg) => {
              setNotice(msg);
              setActionError(null);
              refreshAll();
            }}
            onClose={() => setDrawerOpen(false)}
          />
        ) : null}
      </Sheet>

      <ConfirmDialog
        open={Boolean(deactivatingTarget)}
        onClose={() => {
          setDeactivateError(null);
          setDeactivatingTarget(null);
        }}
        title="Deactivate Company Contact?"
        description={
          deactivatingTarget
            ? `Deactivating "${deactivatingTarget.full_name}" marks the contact inactive and clears any primary flag. Contacts referenced by existing interaction history cannot be deactivated (409 RESOURCE_IN_USE).`
            : ""
        }
        confirmLabel="Deactivate Contact"
        confirmVariant="destructive"
        isPending={deactivateMutation.isPending}
        onConfirm={() => {
          if (deactivatingTarget) {
            deactivateMutation.mutate(deactivatingTarget);
          }
        }}
      >
        {deactivateError ? (
          <p role="alert" className="text-[12px] text-[var(--destructive)]">
            {deactivateError}
          </p>
        ) : null}
      </ConfirmDialog>
    </Card>
  );
}
