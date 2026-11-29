import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { describe, expect, it, vi } from "vitest";

import ForgotPasswordPage from "@/app/(auth)/forgot-password/page";
import { SessionRefreshGate } from "@/components/auth/SessionRefreshGate";
import { WorkspaceSwitcher } from "@/components/layout/WorkspaceSwitcher";
import { ErrorState } from "@/components/shared/ErrorState";
import { Dialog } from "@/components/ui/dialog";
import { AuthProvider, PermissionGate, useAuth } from "@/lib/auth/context";
import { AuthContextPayload } from "@/lib/auth/types";

const mockPush = vi.fn();
const mockRefresh = vi.fn();
const mockReplace = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    push: mockPush,
    refresh: mockRefresh,
    replace: mockReplace,
  }),
  usePathname: () => "/dashboard",
}));

const sampleAuth: AuthContextPayload = {
  user: {
    id: "u1",
    email: "owner@iit.edu.in",
    full_name: "Alice Owner",
    phone: "",
    is_platform_admin: false,
    mfa_enabled: true,
    status: "ACTIVE",
  },
  active_tenant: {
    id: "t1",
    name: "IIT Alpha",
    slug: "iit-alpha",
    institution_type: "ENGINEERING_COLLEGE",
    status: "ACTIVE",
    timezone: "Asia/Kolkata",
  },
  membership: {
    id: "m1",
    scope_level: "CAMPUS",
    primary_campus_id: "c1",
    primary_department_id: null,
    scoped_campus_ids: ["c1"],
    scoped_department_ids: [],
    permission_version: 2,
  },
  roles: ["campus_admin"],
  permissions: ["organization.campuses.manage", "labops.assets.view"],
  requires_mfa: false,
  mfa_verified: true,
  session_id: "s1",
  workspaces: [
    {
      membership_id: "m1",
      tenant_id: "t1",
      tenant_name: "IIT Alpha",
      tenant_slug: "iit-alpha",
      tenant_status: "ACTIVE",
      membership_status: "ACTIVE",
    },
    {
      membership_id: "m2",
      tenant_id: "t2",
      tenant_name: "NIT Beta",
      tenant_slug: "nit-beta",
      tenant_status: "ACTIVE",
      membership_status: "ACTIVE",
    },
  ],
};

function ScopeProbe() {
  const { can, hasScope } = useAuth();
  return (
    <div>
      <span>{can("labops.assets.view") ? "can-view" : "no-view"}</span>
      <span>{hasScope("CAMPUS", "c1") ? "scope-c1-ok" : "scope-c1-deny"}</span>
      <span>{hasScope("CAMPUS", "c2") ? "scope-c2-ok" : "scope-c2-deny"}</span>
    </div>
  );
}

describe("Phase 2 Auth Context, RBAC Gate & Workspace Switcher", () => {
  it("enforces PermissionGate and ScopeResolver boundaries accurately", () => {
    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <AuthProvider initialAuth={sampleAuth}>
          <PermissionGate permission="organization.campuses.manage">
            <button type="button">Add Campus</button>
          </PermissionGate>
          <PermissionGate
            permission="platform.tenants.manage"
            fallback={<span>Blocked Control Plane</span>}
          >
            <button type="button">Global Admin</button>
          </PermissionGate>
          <ScopeProbe />
        </AuthProvider>
      </QueryClientProvider>
    );

    expect(screen.getByRole("button", { name: "Add Campus" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Global Admin" })).toBeNull();
    expect(screen.getByText("Blocked Control Plane")).toBeInTheDocument();
    expect(screen.getByText("can-view")).toBeInTheDocument();
    expect(screen.getByText("scope-c1-ok")).toBeInTheDocument();
    expect(screen.getByText("scope-c2-deny")).toBeInTheDocument();
  });

  it("clears TanStack Query cache cleanly when switching workspaces", async () => {
    const qc = new QueryClient();
    qc.setQueryData(["t", "t1", "campuses"], [{ id: "c1" }]);
    const clearSpy = vi.spyOn(qc, "clear");

    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          ...sampleAuth,
          active_tenant: { ...sampleAuth.active_tenant, id: "t2", name: "NIT Beta" },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );

    render(
      <QueryClientProvider client={qc}>
        <AuthProvider initialAuth={sampleAuth}>
          <WorkspaceSwitcher />
        </AuthProvider>
      </QueryClientProvider>
    );

    fireEvent.change(screen.getByLabelText("Active institutional workspace"), {
      target: { value: "t2" },
    });

    await waitFor(() => {
      expect(clearSpy).toHaveBeenCalledTimes(1);
    });
    expect(mockRefresh).toHaveBeenCalled();
    fetchMock.mockRestore();
  });

  it("closes accessible Dialog on Escape key", () => {
    const onClose = vi.fn();
    render(
      <Dialog open={true} onClose={onClose} title="Create Role">
        <p>Modal body</p>
      </Dialog>
    );
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("SessionRefreshGate refreshes SSR route on 200 and redirects on 401", async () => {
    mockRefresh.mockClear();
    mockReplace.mockClear();
    document.cookie = "csrftoken=csrf_test_token; path=/";
    const fetchOk = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "ok" }), { status: 200 })
      );

    const { unmount } = render(<SessionRefreshGate redirectOnFail="/login" />);
    await waitFor(() => {
      expect(mockRefresh).toHaveBeenCalledTimes(1);
    });
    expect(mockReplace).not.toHaveBeenCalled();
    fetchOk.mockRestore();
    unmount();

    const fetchFail = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response("{}", { status: 401 }));
    render(<SessionRefreshGate redirectOnFail="/login" />);
    await waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith("/login");
    });
    fetchFail.mockRestore();
  });

  it("renders accessible ErrorState with request_id and Retry handler", () => {
    const onRetry = vi.fn();
    render(
      <ErrorState
        title="Scoped failure"
        message="Campus lies outside scope."
        requestId="req_abc123"
        onRetry={onRetry}
      />
    );
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.getByText(/request_id: req_abc123/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("SessionRefreshGate works cleanly under React StrictMode double-mount and falls back on persistent loop", async () => {
    mockRefresh.mockClear();
    mockReplace.mockClear();
    document.cookie = "csrftoken=csrf_strict_token; path=/";
    vi.useFakeTimers();

    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response(JSON.stringify({ detail: "ok" }), { status: 200 }));

    const { unmount } = render(
      <StrictMode>
        <SessionRefreshGate redirectOnFail="/login" />
      </StrictMode>
    );

    await vi.waitFor(() => {
      expect(mockRefresh).toHaveBeenCalledTimes(1);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(mockReplace).not.toHaveBeenCalled();

    // If SSR keeps rendering SessionRefreshGate past 2500ms, fallback redirects cleanly
    await vi.advanceTimersByTimeAsync(2600);
    expect(mockReplace).toHaveBeenCalledWith("/login");

    vi.useRealTimers();
    fetchMock.mockRestore();
    unmount();
  });

  it("renders Reset Password heading matching Playwright smoke check and resolves primary scope fallback", () => {
    render(<ForgotPasswordPage />);
    expect(
      screen.getByRole("heading", { name: /^Reset Password$/i })
    ).toBeInTheDocument();

    const qc = new QueryClient();
    const fallbackAuth: AuthContextPayload = {
      ...sampleAuth,
      membership: {
        ...sampleAuth.membership!,
        scoped_campus_ids: [],
        primary_campus_id: "c_primary",
      },
    };
    function FallbackProbe() {
      const { hasScope } = useAuth();
      return (
        <span>{hasScope("CAMPUS", "c_primary") ? "primary-ok" : "primary-deny"}</span>
      );
    }
    render(
      <QueryClientProvider client={qc}>
        <AuthProvider initialAuth={fallbackAuth}>
          <FallbackProbe />
        </AuthProvider>
      </QueryClientProvider>
    );
    expect(screen.getByText("primary-ok")).toBeInTheDocument();
  });
});
