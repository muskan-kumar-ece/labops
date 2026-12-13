"use client";

import { RefreshCw } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { refreshSessionWithCsrf } from "@/lib/api/client";
import { appendNextParam, sanitizeNextPath } from "@/lib/auth/next-path";

export interface SessionRefreshGateProps {
  redirectOnFail?: string;
}

function resolveFailRedirect(redirectOnFail: string): string {
  if (redirectOnFail !== "/login" || typeof window === "undefined") {
    return redirectOnFail;
  }
  const current = `${window.location.pathname}${window.location.search}`;
  if (!current.startsWith("/labops") && !current.startsWith("/researchops")) {
    return redirectOnFail;
  }
  return appendNextParam(redirectOnFail, sanitizeNextPath(current));
}

/**
 * Recover expired short-lived HttpOnly access JWT transparently via single-flight
 * refresh cookie rotation before re-running Server Component auth checks.
 */
export function SessionRefreshGate({
  redirectOnFail = "/login",
}: SessionRefreshGateProps) {
  const router = useRouter();

  useEffect(() => {
    let active = true;
    let fallbackTimer: ReturnType<typeof setTimeout> | null = null;
    const failTarget = resolveFailRedirect(redirectOnFail);
    void (async () => {
      const ok = await refreshSessionWithCsrf();
      if (!active) {
        return;
      }
      if (ok) {
        router.refresh();
        fallbackTimer = setTimeout(() => {
          if (active) {
            router.replace(failTarget);
          }
        }, 2500);
      } else {
        router.replace(failTarget);
      }
    })();
    return () => {
      active = false;
      if (fallbackTimer !== null) {
        clearTimeout(fallbackTimer);
      }
    };
  }, [redirectOnFail, router]);

  return (
    <div
      role="status"
      aria-live="polite"
      className="flex min-h-screen items-center justify-center bg-[var(--background)] px-4"
    >
      <div className="flex items-center gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] px-5 py-4 shadow-[var(--shadow-sm)]">
        <RefreshCw
          className="size-4 animate-spin text-[var(--primary)]"
          aria-hidden="true"
        />
        <span className="text-[13px] font-medium text-[var(--foreground)]">
          Restoring secure institutional session...
        </span>
      </div>
    </div>
  );
}
