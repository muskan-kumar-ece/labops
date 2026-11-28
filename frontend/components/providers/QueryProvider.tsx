"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ReactNode, useState } from "react";

/**
 * Enforce tenant-namespaced TanStack Query keys (`['t', tenantId, ...]`) per
 * FRONTEND_ARCHITECTURE.md §4 & GOV-033 APPROVED.
 */
export function tenantQueryKey(
  tenantId: string,
  ...segments: ReadonlyArray<
    string | number | boolean | Record<string, unknown> | undefined
  >
): readonly unknown[] {
  if (!tenantId) {
    throw new Error("tenantQueryKey requires an active tenantId namespace.");
  }
  return ["t", tenantId, ...segments];
}

export function QueryProvider({ children }: { children: ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 30_000,
            retry: 1,
            refetchOnWindowFocus: false,
          },
          mutations: {
            retry: 0,
          },
        },
      })
  );

  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}
