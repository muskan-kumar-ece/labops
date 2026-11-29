"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, LogOut, ShieldCheck, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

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
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { setPendingMfaChallenge, useAuth } from "@/lib/auth/context";
import { SessionRecord } from "@/lib/auth/types";

export default function SecuritySettingsPage() {
  const { auth, setAuth } = useAuth();
  const router = useRouter();
  const queryClient = useQueryClient();
  const [actionError, setActionError] = useState<string | null>(null);

  const sessionsQuery = useQuery({
    queryKey: ["auth", auth?.user.id ?? "anon", "sessions"],
    queryFn: () => apiFetch<{ results: SessionRecord[] }>("/auth/sessions/"),
  });

  function clearClientSessionAndRedirect() {
    queryClient.clear();
    setAuth(null);
    setPendingMfaChallenge(null);
    router.replace("/login");
  }

  const revokeMutation = useMutation({
    mutationFn: (sessionId: string) =>
      apiFetch(`/auth/sessions/${sessionId}/`, { method: "DELETE" }),
    onSuccess: (_data, revokedSessionId) => {
      setActionError(null);
      if (revokedSessionId === auth?.session_id) {
        clearClientSessionAndRedirect();
        return;
      }
      void queryClient.invalidateQueries({
        queryKey: ["auth", auth?.user.id ?? "anon", "sessions"],
      });
    },
    onError: (err) => {
      setActionError(
        err instanceof LabOpsClientError ? err.message : "Failed to revoke session."
      );
    },
  });

  const logoutAllMutation = useMutation({
    mutationFn: () => apiFetch("/auth/logout-all/", { method: "POST", body: {} }),
    onSuccess: () => {
      setActionError(null);
      clearClientSessionAndRedirect();
    },
    onError: (err) => {
      setActionError(
        err instanceof LabOpsClientError
          ? err.message
          : "Failed to sign out of all sessions."
      );
    },
  });

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-[22px] font-semibold tracking-[-0.02em]">
          Security & Active Sessions
        </h1>
        <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
          Manage your two-factor authenticator status and active device sessions.
        </p>
      </div>

      {actionError ? <ErrorState message={actionError} /> : null}

      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3">
          <div>
            <CardTitle className="flex items-center gap-2">
              <ShieldCheck className="size-4 text-[var(--primary)]" aria-hidden="true" />
              <span>Multi-Factor Authentication (TOTP)</span>
            </CardTitle>
            <CardDescription className="mt-1">
              {auth?.user.mfa_enabled
                ? "Two-factor authenticator protection is active on your account."
                : "Two-factor authentication is not enrolled yet."}
            </CardDescription>
          </div>
          {auth?.user.mfa_enabled ? (
            <Badge variant="success">Enrolled & Active</Badge>
          ) : (
            <Link
              href="/mfa?enroll=1"
              className="inline-flex h-9 items-center gap-1.5 rounded-[var(--radius-md)] bg-[var(--primary)] px-4 text-[13px] font-medium text-[var(--primary-foreground)]"
            >
              <KeyRound className="size-4" aria-hidden="true" />
              <span>Enroll Authenticator</span>
            </Link>
          )}
        </CardHeader>
      </Card>

      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3">
          <div>
            <CardTitle>Active Device Sessions</CardTitle>
            <CardDescription>
              Refresh tokens rotate with reuse-family revocation on every session.
            </CardDescription>
          </div>
          <Button
            type="button"
            variant="destructive"
            size="sm"
            isLoading={logoutAllMutation.isPending}
            onClick={() => logoutAllMutation.mutate()}
          >
            <LogOut className="size-3.5" aria-hidden="true" />
            <span>Sign Out All Devices</span>
          </Button>
        </CardHeader>
        <CardContent>
          {sessionsQuery.isLoading ? (
            <div className="space-y-2">
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
            </div>
          ) : sessionsQuery.error ? (
            <ErrorState
              message="Unable to load active sessions."
              onRetry={() => void sessionsQuery.refetch()}
            />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Device / User Agent</TableHead>
                  <TableHead>IP Address</TableHead>
                  <TableHead>MFA</TableHead>
                  <TableHead>Last Active</TableHead>
                  <TableHead className="text-right">Action</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(sessionsQuery.data?.results ?? []).map((sess) => (
                  <TableRow key={sess.id}>
                    <TableCell className="max-w-xs">
                      <div className="flex items-center gap-2">
                        <span className="truncate font-mono text-[12px]">
                          {sess.user_agent || "HTTP Client"}
                        </span>
                        {sess.is_current ? <Badge variant="info">Current</Badge> : null}
                      </div>
                    </TableCell>
                    <TableCell className="font-mono text-[12px]">
                      {sess.ip_address ?? "—"}
                    </TableCell>
                    <TableCell>
                      <Badge variant={sess.mfa_verified ? "success" : "outline"}>
                        {sess.mfa_verified ? "Verified" : "Standard"}
                      </Badge>
                    </TableCell>
                    <TableCell className="tabular-nums text-[12px] text-[var(--muted-foreground)]">
                      {new Date(sess.last_used_at).toLocaleString()}
                    </TableCell>
                    <TableCell className="text-right">
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        disabled={revokeMutation.isPending}
                        onClick={() => revokeMutation.mutate(sess.id)}
                      >
                        <Trash2 className="size-3.5" aria-hidden="true" />
                        <span>Revoke</span>
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
