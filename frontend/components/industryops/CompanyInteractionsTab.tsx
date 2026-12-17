"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Lock, Plus, Search } from "lucide-react";
import { FormEvent, useState } from "react";

import {
  InteractionTypeBadge,
  InteractionTypeIcon,
  formatDateTimeShort,
} from "@/components/industryops/CompanyBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ServerPagination } from "@/components/shared/DataTable";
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
  InteractionType,
  createIndustryOpsIdempotencyKey,
  listCompanyContacts,
  listCompanyInteractions,
  logCompanyInteraction,
  toIndustryOpsFormError,
} from "@/lib/api/industryops";

function toLocalDateTimeInput(date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(
    date.getHours()
  )}:${pad(date.getMinutes())}`;
}

function LogInteractionDrawerBody({
  tenantId,
  companyId,
  onSaved,
  onClose,
}: {
  tenantId: string;
  companyId: string;
  onSaved: (message: string) => void;
  onClose: () => void;
}) {
  const [interactionType, setInteractionType] = useState<InteractionType>("MEETING");
  const [contactId, setContactId] = useState<string>("");
  const [subject, setSubject] = useState("");
  const [notes, setNotes] = useState("");
  const [occurredAtLocal, setOccurredAtLocal] = useState(() => toLocalDateTimeInput());
  const [idempotencyKey] = useState(() => createIndustryOpsIdempotencyKey());
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const activeContactsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-company-active-contacts", companyId)
      : ["idle", "industryops-company-active-contacts"],
    queryFn: () => listCompanyContacts(companyId, { is_active: true, page_size: 100 }),
    enabled: Boolean(tenantId && companyId),
  });

  const mutation = useMutation({
    mutationFn: () => {
      const occurredIso = occurredAtLocal
        ? new Date(occurredAtLocal).toISOString()
        : undefined;
      return logCompanyInteraction(
        companyId,
        {
          interaction_type: interactionType,
          contact_id: contactId || null,
          subject: subject.trim(),
          notes: notes.trim(),
          occurred_at: occurredIso,
        },
        { idempotencyKey }
      );
    },
    onSuccess: (saved) => {
      onSaved(
        `Logged ${saved.interaction_type.toLowerCase()} interaction "${saved.subject}".`
      );
      onClose();
    },
    onError: (err) =>
      setError(toIndustryOpsFormError(err, "Unable to log company interaction.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!subject.trim()) {
      setError({ message: "Interaction subject is required." });
      return;
    }
    if (occurredAtLocal && Number.isNaN(new Date(occurredAtLocal).getTime())) {
      setError({ message: "Please provide a valid date and time." });
      return;
    }
    mutation.mutate();
  }

  const activeContacts = activeContactsQuery.data?.results ?? [];

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title="Could not log interaction"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div className="flex items-start gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 p-3 text-[12px] text-[var(--muted-foreground)]">
        <Lock className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
        <span>
          Interactions form a chronological institutional activity trail and are
          create-only once recorded.
        </span>
      </div>

      <div>
        <label
          htmlFor="int-type"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Interaction Channel
        </label>
        <Select
          id="int-type"
          value={interactionType}
          onChange={(e) => setInteractionType(e.target.value as InteractionType)}
        >
          <option value="MEETING">Meeting</option>
          <option value="CALL">Call</option>
          <option value="EMAIL">Email</option>
          <option value="CAMPUS_VISIT">Campus Visit</option>
          <option value="FOLLOW_UP">Follow Up</option>
        </Select>
      </div>

      <div>
        <label
          htmlFor="int-contact"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Partner Contact (Active)
        </label>
        <Select
          id="int-contact"
          value={contactId}
          onChange={(e) => setContactId(e.target.value)}
        >
          <option value="">General company engagement (no specific contact)</option>
          {activeContacts.map((ct) => (
            <option key={ct.id} value={ct.id}>
              {ct.full_name}
              {ct.designation ? ` — ${ct.designation}` : ""}
            </option>
          ))}
        </Select>
      </div>

      <div>
        <label
          htmlFor="int-occurred-at"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Occurred At
        </label>
        <Input
          id="int-occurred-at"
          type="datetime-local"
          value={occurredAtLocal}
          onChange={(e) => setOccurredAtLocal(e.target.value)}
        />
      </div>

      <div>
        <label
          htmlFor="int-subject"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Subject <span className="text-[var(--destructive)]">*</span>
        </label>
        <Input
          id="int-subject"
          value={subject}
          onChange={(e) => setSubject(e.target.value)}
          placeholder="e.g., Campus Hiring & Sponsored Lab Review"
          maxLength={200}
          required
        />
      </div>

      <div>
        <label
          htmlFor="int-notes"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Meeting Summary & Action Items
        </label>
        <textarea
          id="int-notes"
          rows={4}
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          placeholder="Key discussion outcomes, commitments, or follow-up timeline..."
          className="flex w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[14px] text-[var(--foreground)] placeholder:text-[var(--muted-foreground)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
        />
      </div>

      <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] pt-4">
        <Button variant="outline" onClick={onClose} disabled={mutation.isPending}>
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          Log Interaction
        </Button>
      </div>
    </form>
  );
}

export function CompanyInteractionsTab({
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
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [typeFilter, setTypeFilter] = useState<"" | InteractionType>("");
  const [search, setSearch] = useState("");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const interactionsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "industryops-company-interactions",
          companyId,
          page,
          pageSize,
          typeFilter,
          search
        )
      : ["idle", "industryops-company-interactions"],
    queryFn: () =>
      listCompanyInteractions(companyId, {
        page,
        page_size: pageSize,
        interaction_type: typeFilter || undefined,
        search: search.trim() || undefined,
      }),
    enabled: Boolean(tenantId && companyId),
  });

  const rows = interactionsQuery.data?.results ?? [];
  const totalCount = interactionsQuery.data?.count ?? 0;

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle as="h2">Chronological Interaction History</CardTitle>
          <CardDescription>
            Immutable institutional engagement timeline (`create-only`). Ordered most
            recent first.
          </CardDescription>
        </div>

        {canManage ? (
          <Button onClick={() => setDrawerOpen(true)}>
            <Plus className="size-4" aria-hidden="true" />
            <span>Log Interaction</span>
          </Button>
        ) : null}
      </CardHeader>

      <CardContent className="space-y-4">
        {notice ? (
          <div className="rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-3 py-2 text-[13px] text-[var(--foreground)]">
            {notice}
          </div>
        ) : null}

        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-[200px] flex-1">
            <label
              htmlFor="int-search"
              className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
            >
              Search Subject or Notes
            </label>
            <div className="relative">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                id="int-search"
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setPage(1);
                }}
                placeholder="Search interactions..."
                className="pl-9"
              />
            </div>
          </div>

          <div className="w-48">
            <label
              htmlFor="int-type-filter"
              className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
            >
              Channel
            </label>
            <Select
              id="int-type-filter"
              value={typeFilter}
              onChange={(e) => {
                setTypeFilter(e.target.value as "" | InteractionType);
                setPage(1);
              }}
            >
              <option value="">All channels</option>
              <option value="MEETING">Meeting</option>
              <option value="CALL">Call</option>
              <option value="EMAIL">Email</option>
              <option value="CAMPUS_VISIT">Campus Visit</option>
              <option value="FOLLOW_UP">Follow Up</option>
            </Select>
          </div>
        </div>

        {interactionsQuery.isLoading ? (
          <div className="space-y-3">
            <Skeleton className="h-20 w-full" />
            <Skeleton className="h-20 w-full" />
          </div>
        ) : interactionsQuery.error ? (
          <ErrorState
            title="Unable to load interaction timeline"
            message={
              toIndustryOpsFormError(
                interactionsQuery.error,
                "Failed to fetch interaction log."
              ).message
            }
            requestId={
              toIndustryOpsFormError(
                interactionsQuery.error,
                "Failed to fetch interaction log."
              ).requestId
            }
            onRetry={() => void interactionsQuery.refetch()}
          />
        ) : rows.length === 0 ? (
          <EmptyState
            title="No interactions logged yet"
            description="Record calls, campus visits, meetings, and emails to preserve institutional continuity across officers."
            actionLabel={canManage ? "Log First Interaction" : undefined}
            onAction={canManage ? () => setDrawerOpen(true) : undefined}
          />
        ) : (
          <div className="space-y-3">
            <ol className="space-y-3">
              {rows.map((entry) => (
                <li
                  key={entry.id}
                  className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="flex items-start gap-2.5">
                      <span className="mt-0.5 rounded-[var(--radius-sm)] bg-[var(--muted)] p-1.5">
                        <InteractionTypeIcon type={entry.interaction_type} />
                      </span>
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="text-[14px] font-semibold text-[var(--foreground)]">
                            {entry.subject}
                          </h3>
                          <InteractionTypeBadge type={entry.interaction_type} />
                          {entry.contact_name ? (
                            <Badge variant="outline">
                              With {entry.contact_name}
                              {entry.contact_designation
                                ? ` (${entry.contact_designation})`
                                : ""}
                            </Badge>
                          ) : null}
                        </div>
                        <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
                          Logged by{" "}
                          <span className="font-medium text-[var(--foreground)]">
                            {entry.logged_by_name || entry.logged_by_membership_id}
                          </span>
                          {entry.logged_by_employee_code
                            ? ` (${entry.logged_by_employee_code})`
                            : ""}
                        </p>
                      </div>
                    </div>

                    <time
                      dateTime={entry.occurred_at}
                      className="font-mono text-[12px] tabular-nums text-[var(--muted-foreground)]"
                    >
                      {formatDateTimeShort(entry.occurred_at)}
                    </time>
                  </div>

                  {entry.notes ? (
                    <p className="mt-3 whitespace-pre-wrap text-[13px] leading-relaxed text-[var(--foreground)]">
                      {entry.notes}
                    </p>
                  ) : null}
                </li>
              ))}
            </ol>

            {totalCount > pageSize || page > 1 ? (
              <ServerPagination
                page={page}
                pageSize={pageSize}
                totalCount={totalCount}
                onPageChange={setPage}
                onPageSizeChange={(next) => {
                  setPageSize(next);
                  setPage(1);
                }}
              />
            ) : null}
          </div>
        )}
      </CardContent>

      <Sheet
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        side="right"
        title="Log Partner Interaction"
      >
        {drawerOpen ? (
          <LogInteractionDrawerBody
            tenantId={tenantId}
            companyId={companyId}
            onSaved={(msg) => {
              setNotice(msg);
              void queryClient.invalidateQueries({
                queryKey: tenantQueryKey(
                  tenantId,
                  "industryops-company-interactions",
                  companyId
                ),
              });
              onCompanyStatsChanged();
            }}
            onClose={() => setDrawerOpen(false)}
          />
        ) : null}
      </Sheet>
    </Card>
  );
}
