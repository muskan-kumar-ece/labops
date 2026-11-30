"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, CheckCheck, Lock, Save } from "lucide-react";
import { useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { useAuth } from "@/lib/auth/context";
import {
  NotificationListResponse,
  NotificationPreferenceRow,
  NotificationRecord,
} from "@/lib/types/phase3";

export default function NotificationsPage() {
  const { auth } = useAuth();
  const queryClient = useQueryClient();
  const tenantId = auth?.active_tenant?.id ?? "";
  const mfaSatisfied = !auth?.requires_mfa || auth?.mfa_verified;

  const [filterUnread, setFilterUnread] = useState(false);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [editedPrefs, setEditedPrefs] = useState<NotificationPreferenceRow[] | null>(
    null
  );
  const [prefMessage, setPrefMessage] = useState<string | null>(null);
  const [prefError, setPrefError] = useState<string | null>(null);

  const listQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "notifications", "inbox", filterUnread, page, pageSize)
      : ["idle", "notifications", "inbox"],
    queryFn: () =>
      apiFetch<NotificationListResponse>(
        `/notifications/?page=${page}&page_size=${pageSize}${filterUnread ? "&is_read=false" : ""}`
      ),
    enabled: Boolean(tenantId && mfaSatisfied),
  });

  const prefsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "notifications", "preferences")
      : ["idle", "notifications", "preferences"],
    queryFn: () =>
      apiFetch<{ preferences: NotificationPreferenceRow[] }>(
        "/notifications/preferences/"
      ),
    enabled: Boolean(tenantId && mfaSatisfied),
  });

  const draftPrefs = editedPrefs ?? prefsQuery.data?.preferences ?? [];

  const markReadMutation = useMutation({
    mutationFn: (id: string) =>
      apiFetch(`/notifications/${id}/read/`, { method: "POST", body: {} }),
    onSuccess: async () => {
      if (tenantId) {
        await queryClient.invalidateQueries({
          queryKey: tenantQueryKey(tenantId, "notifications"),
        });
      }
    },
  });

  const markAllMutation = useMutation({
    mutationFn: () => apiFetch("/notifications/read-all/", { method: "POST", body: {} }),
    onSuccess: async () => {
      if (tenantId) {
        await queryClient.invalidateQueries({
          queryKey: tenantQueryKey(tenantId, "notifications"),
        });
      }
    },
  });

  const savePrefsMutation = useMutation({
    mutationFn: () =>
      apiFetch<{ preferences: NotificationPreferenceRow[] }>(
        "/notifications/preferences/",
        {
          method: "PUT",
          body: {
            preferences: draftPrefs.map((row) => ({
              event_category: row.event_category,
              in_app_enabled: row.is_mutable === false ? true : row.in_app_enabled,
              email_enabled: row.is_mutable === false ? true : row.email_enabled,
            })),
          },
        }
      ),
    onSuccess: async () => {
      setPrefError(null);
      setEditedPrefs(null);
      setPrefMessage("Notification channel preferences saved.");
      if (tenantId) {
        await queryClient.invalidateQueries({
          queryKey: tenantQueryKey(tenantId, "notifications", "preferences"),
        });
      }
    },
    onError: (err) => {
      setPrefMessage(null);
      setPrefError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to save notification preferences."
      );
    },
  });

  const togglePrefField = (
    category: string,
    field: "in_app_enabled" | "email_enabled"
  ) => {
    const base = editedPrefs ?? prefsQuery.data?.preferences ?? [];
    setEditedPrefs(
      base.map((row) => {
        if (row.event_category !== category || row.is_mutable === false) {
          return row;
        }
        return { ...row, [field]: !row[field] };
      })
    );
  };

  const columns: DataTableColumn<NotificationRecord>[] = [
    {
      id: "alert",
      header: "Notification",
      cell: (row) => (
        <div>
          <div className="flex items-center gap-2">
            <span className="font-medium text-[var(--foreground)]">{row.title}</span>
            {!row.is_read ? <Badge variant="info">Unread</Badge> : null}
          </div>
          <p className="mt-0.5 text-[12px] text-[var(--muted-foreground)]">{row.body}</p>
        </div>
      ),
    },
    {
      id: "event",
      header: "Event Type",
      cell: (row) => (
        <Badge variant="outline" className="font-mono text-[11px]">
          {row.event_type}
        </Badge>
      ),
    },
    {
      id: "delivery",
      header: "Delivery",
      cell: (row) => (
        <span className="font-mono text-[11px] text-[var(--muted-foreground)]">
          {row.channel} · {row.delivery_status}
        </span>
      ),
    },
    {
      id: "created_at",
      header: "Timestamp",
      cell: (row) => (
        <span className="tabular-nums text-[12px] text-[var(--muted-foreground)]">
          {new Date(row.created_at).toLocaleString()}
        </span>
      ),
    },
    {
      id: "action",
      header: "Action",
      align: "right",
      cell: (row) =>
        row.is_read ? (
          <span className="text-[11px] text-[var(--muted-foreground)]">Read</span>
        ) : (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => markReadMutation.mutate(row.id)}
          >
            Mark Read
          </Button>
        ),
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em]">
            Notification Inbox & Channel Preferences
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Tenant-isolated alerts for billing, security, governance, and lab workflows.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant={filterUnread ? "primary" : "outline"}
            size="sm"
            onClick={() => {
              setPage(1);
              setFilterUnread((prev) => !prev);
            }}
          >
            {filterUnread ? "Showing Unread Only" : "Filter Unread"}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            isLoading={markAllMutation.isPending}
            onClick={() => markAllMutation.mutate()}
          >
            <CheckCheck className="size-3.5" aria-hidden="true" />
            <span>Mark all read</span>
          </Button>
        </div>
      </div>

      <DataTable
        columns={columns}
        rows={listQuery.data?.results ?? []}
        getRowKey={(row) => row.id}
        isLoading={listQuery.isLoading}
        error={
          listQuery.error
            ? {
                message:
                  listQuery.error instanceof LabOpsClientError
                    ? listQuery.error.message
                    : "Unable to load notifications.",
                requestId:
                  listQuery.error instanceof LabOpsClientError
                    ? listQuery.error.requestId
                    : undefined,
              }
            : null
        }
        onRetry={() => void listQuery.refetch()}
        emptyTitle="Inbox clear"
        emptyDescription="No alerts match the current filter in your active institutional workspace."
        emptyIcon={<Bell className="size-5" aria-hidden="true" />}
        pagination={
          listQuery.data?.count !== undefined
            ? {
                page,
                pageSize,
                totalCount: listQuery.data.count,
                onPageChange: setPage,
                onPageSizeChange: (nextSize) => {
                  setPageSize(nextSize);
                  setPage(1);
                },
              }
            : undefined
        }
      />

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <CardTitle as="h2">10-Category Delivery Matrix</CardTitle>
              <CardDescription>
                Configure in-app and email delivery preferences. SYSTEM_BILLING and
                SECURITY alerts are compliance-mandated and cannot be muted.
              </CardDescription>
            </div>
            <Button
              type="button"
              size="sm"
              isLoading={savePrefsMutation.isPending}
              onClick={() => savePrefsMutation.mutate()}
            >
              <Save className="size-3.5" aria-hidden="true" />
              <span>Save Preferences</span>
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          {prefMessage ? (
            <p role="status" className="text-[12px] text-[var(--success)]">
              {prefMessage}
            </p>
          ) : null}
          {prefError ? (
            <p role="alert" className="text-[12px] text-[var(--destructive)]">
              {prefError}
            </p>
          ) : null}

          <div className="divide-y divide-[var(--border)] rounded-[var(--radius-md)] border border-[var(--border)]">
            {draftPrefs.map((pref) => {
              const locked = pref.is_mutable === false;
              return (
                <div
                  key={pref.event_category}
                  className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-[13px]"
                >
                  <div className="flex items-center gap-2">
                    <span className="font-medium text-[var(--foreground)]">
                      {pref.label ?? pref.event_category}
                    </span>
                    <span className="font-mono text-[11px] text-[var(--muted-foreground)]">
                      {pref.event_category}
                    </span>
                    {locked ? (
                      <Badge variant="warning">
                        <Lock className="size-3" aria-hidden="true" />
                        Mandatory (Locked)
                      </Badge>
                    ) : null}
                  </div>
                  <div className="flex items-center gap-5 text-[12px]">
                    <label className="inline-flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={pref.in_app_enabled}
                        disabled={locked}
                        onChange={() =>
                          togglePrefField(pref.event_category, "in_app_enabled")
                        }
                        aria-label={`${pref.event_category} In-App alerts`}
                      />
                      <span>In-App</span>
                    </label>
                    <label className="inline-flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={pref.email_enabled}
                        disabled={locked}
                        onChange={() =>
                          togglePrefField(pref.event_category, "email_enabled")
                        }
                        aria-label={`${pref.event_category} Email alerts`}
                      />
                      <span>Email</span>
                    </label>
                  </div>
                </div>
              );
            })}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
