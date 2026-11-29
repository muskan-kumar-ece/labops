"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import {
  createContext,
  ReactNode,
  useCallback,
  useContext,
  useMemo,
  useState,
} from "react";

import { apiFetch } from "@/lib/api/client";
import { AuthContextPayload, ScopeLevel } from "@/lib/auth/types";

interface PendingMfaChallenge {
  challengeToken: string;
  enrollmentRequired: boolean;
}

let inMemoryChallenge: PendingMfaChallenge | null = null;

export function setPendingMfaChallenge(challenge: PendingMfaChallenge | null): void {
  inMemoryChallenge = challenge;
}

export function getPendingMfaChallenge(): PendingMfaChallenge | null {
  return inMemoryChallenge;
}

export interface AuthContextValue {
  auth: AuthContextPayload | null;
  isSwitching: boolean;
  setAuth: (next: AuthContextPayload | null) => void;
  refreshAuth: () => Promise<AuthContextPayload | null>;
  can: (permission: string) => boolean;
  canAny: (...permissions: string[]) => boolean;
  hasScope: (level: ScopeLevel, resourceId?: string | null) => boolean;
  switchTenant: (tenantId: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({
  initialAuth,
  children,
}: {
  initialAuth: AuthContextPayload | null;
  children: ReactNode;
}) {
  const [auth, setAuth] = useState<AuthContextPayload | null>(initialAuth);
  const [isSwitching, setIsSwitching] = useState(false);
  const queryClient = useQueryClient();
  const router = useRouter();

  const permissionSet = useMemo(
    () => new Set(auth?.permissions ?? []),
    [auth?.permissions]
  );

  const can = useCallback(
    (permission: string) => permissionSet.has(permission),
    [permissionSet]
  );

  const canAny = useCallback(
    (...permissions: string[]) => permissions.some((p) => permissionSet.has(p)),
    [permissionSet]
  );

  const hasScope = useCallback(
    (level: ScopeLevel, resourceId?: string | null): boolean => {
      const m = auth?.membership;
      if (!m) {
        return false;
      }
      if (m.scope_level === "TENANT") {
        return true;
      }
      if (level === "CAMPUS") {
        if (m.scope_level !== "CAMPUS") {
          return false;
        }
        const allowedCampuses =
          m.scoped_campus_ids.length > 0
            ? m.scoped_campus_ids
            : m.primary_campus_id
              ? [m.primary_campus_id]
              : [];
        return !resourceId || allowedCampuses.includes(resourceId);
      }
      if (level === "DEPARTMENT") {
        if (m.scope_level === "CAMPUS") {
          return true;
        }
        if (m.scope_level === "DEPARTMENT") {
          const allowedDepts =
            m.scoped_department_ids.length > 0
              ? m.scoped_department_ids
              : m.primary_department_id
                ? [m.primary_department_id]
                : [];
          return !resourceId || allowedDepts.includes(resourceId);
        }
        return false;
      }
      return m.scope_level === "OWNED_ONLY";
    },
    [auth?.membership]
  );

  const refreshAuth = useCallback(async () => {
    try {
      const latest = await apiFetch<AuthContextPayload>("/auth/me/");
      setAuth(latest);
      return latest;
    } catch {
      setAuth(null);
      return null;
    }
  }, []);

  const switchTenant = useCallback(
    async (tenantId: string) => {
      setIsSwitching(true);
      try {
        const updated = await apiFetch<AuthContextPayload>("/auth/switch-tenant/", {
          method: "POST",
          body: { tenant_id: tenantId },
        });
        queryClient.clear();
        setAuth(updated);
        if (updated.requires_mfa && !updated.mfa_verified) {
          router.push(updated.user.mfa_enabled ? "/mfa" : "/mfa?enroll=1");
          return;
        }
        router.refresh();
      } finally {
        setIsSwitching(false);
      }
    },
    [queryClient, router]
  );

  const logout = useCallback(async () => {
    try {
      await apiFetch("/auth/logout/", { method: "POST", body: {} });
    } finally {
      queryClient.clear();
      setAuth(null);
      setPendingMfaChallenge(null);
      router.push("/login");
    }
  }, [queryClient, router]);

  const value = useMemo<AuthContextValue>(
    () => ({
      auth,
      isSwitching,
      setAuth,
      refreshAuth,
      can,
      canAny,
      hasScope,
      switchTenant,
      logout,
    }),
    [auth, isSwitching, refreshAuth, can, canAny, hasScope, switchTenant, logout]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider.");
  }
  return ctx;
}

export function PermissionGate({
  permission,
  anyOf,
  fallback = null,
  children,
}: {
  permission?: string;
  anyOf?: string[];
  fallback?: ReactNode;
  children: ReactNode;
}) {
  const { can, canAny } = useAuth();
  if (permission && !can(permission)) {
    return <>{fallback}</>;
  }
  if (anyOf && anyOf.length > 0 && !canAny(...anyOf)) {
    return <>{fallback}</>;
  }
  return <>{children}</>;
}
