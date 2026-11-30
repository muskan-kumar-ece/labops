"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, CheckCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Sheet } from "@/components/ui/sheet";
import { apiFetch } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/context";
import { NotificationListResponse } from "@/lib/types/phase3";

export function NotificationBell() {
  const { auth } = useAuth();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);

  const tenantId = auth?.active_tenant?.id ?? "";
  const canQuery = Boolean(tenantId && (!auth?.requires_mfa || auth?.mfa_verified));

  const notificationsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "notifications", "bell")
      : ["idle", "notifications", "bell"],
    queryFn: () => apiFetch<NotificationListResponse>("/notifications/?page_size=5"),
    enabled: canQuery,
  });

  const markReadMutation = useMutation({
    mutationFn: (notificationId: string) =>
      apiFetch(`/notifications/${notificationId}/read/`, { method: "POST", body: {} }),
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

  const unreadCount = notificationsQuery.data?.unread_count ?? 0;
  const recent = notificationsQuery.data?.results ?? [];

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label={
          unreadCount > 0 ? `Notifications (${unreadCount} unread)` : "Notifications"
        }
        className="relative inline-flex size-9 items-center justify-center rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] text-[var(--foreground)] hover:bg-[var(--muted)]"
      >
        <Bell className="size-4" aria-hidden="true" />
        {unreadCount > 0 ? (
          <span className="absolute -right-1 -top-1 inline-flex min-w-4 items-center justify-center rounded-full bg-[var(--destructive-solid)] px-1 text-[10px] font-semibold leading-4 text-white tabular-nums">
            {unreadCount > 99 ? "99+" : unreadCount}
          </span>
        ) : null}
      </button>

      <Sheet
        open={open}
        onClose={() => setOpen(false)}
        title="Institutional Notifications"
        side="right"
      >
        <div className="space-y-4">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[12px] text-[var(--muted-foreground)] tabular-nums">
              {unreadCount} unread alert{unreadCount === 1 ? "" : "s"}
            </span>
            {unreadCount > 0 ? (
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
            ) : null}
          </div>

          {recent.length === 0 ? (
            <p className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/40 p-4 text-[13px] text-[var(--muted-foreground)]">
              No recent notifications for this institutional workspace.
            </p>
          ) : (
            <div className="space-y-2.5">
              {recent.map((item) => (
                <div
                  key={item.id}
                  className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] p-3 text-[13px]"
                >
                  <div className="flex items-start justify-between gap-2">
                    <p className="font-medium text-[var(--foreground)]">{item.title}</p>
                    {!item.is_read ? <Badge variant="info">New</Badge> : null}
                  </div>
                  <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
                    {item.body}
                  </p>
                  <div className="mt-2 flex items-center justify-between gap-2">
                    <span className="text-[11px] text-[var(--muted-foreground)] tabular-nums">
                      {new Date(item.created_at).toLocaleString()}
                    </span>
                    {!item.is_read ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => markReadMutation.mutate(item.id)}
                      >
                        Mark read
                      </Button>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          )}

          <div className="border-t border-[var(--border)] pt-3">
            <Link
              href="/notifications"
              onClick={() => setOpen(false)}
              className="inline-flex h-9 w-full items-center justify-center rounded-[var(--radius-md)] bg-[var(--primary)] px-4 text-[13px] font-medium text-[var(--primary-foreground)] hover:opacity-95"
            >
              View Inbox & Preferences
            </Link>
          </div>
        </div>
      </Sheet>
    </>
  );
}
