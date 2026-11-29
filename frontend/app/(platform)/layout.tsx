import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { ReactNode } from "react";

import { SessionRefreshGate } from "@/components/auth/SessionRefreshGate";
import { AppShell } from "@/components/layout/AppShell";
import { LabOpsClientError } from "@/lib/api/errors";
import { serverApiFetch } from "@/lib/api/server-fetch";
import { AuthProvider } from "@/lib/auth/context";
import { AuthContextPayload } from "@/lib/auth/types";

export const dynamic = "force-dynamic";

export default async function PlatformWorkspaceLayout({
  children,
}: {
  children: ReactNode;
}) {
  let auth: AuthContextPayload | null = null;
  let shouldAttemptRefresh = false;
  try {
    auth = await serverApiFetch<AuthContextPayload>("/auth/me/");
  } catch (err) {
    const cookieStore = await cookies();
    const hasSessionHint = Boolean(
      cookieStore.get("labops_session")?.value || cookieStore.get("labops_refresh")?.value
    );
    if (hasSessionHint && err instanceof LabOpsClientError && err.status === 401) {
      shouldAttemptRefresh = true;
    }
  }

  if (shouldAttemptRefresh) {
    return <SessionRefreshGate redirectOnFail="/login" />;
  }

  if (!auth) {
    redirect("/login");
  }

  if ((auth.requires_mfa || auth.user.mfa_enabled) && !auth.mfa_verified) {
    redirect(auth.user.mfa_enabled ? "/mfa" : "/mfa?enroll=1");
  }

  if (auth.user.is_platform_admin && !auth.active_tenant) {
    redirect("/platform/tenants");
  }

  return (
    <AuthProvider initialAuth={auth}>
      <AppShell>{children}</AppShell>
    </AuthProvider>
  );
}
