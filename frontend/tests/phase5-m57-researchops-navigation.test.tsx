import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { navState } = vi.hoisted(() => ({
  navState: { pathname: "/dashboard" },
}));

vi.mock("next/navigation", () => ({
  usePathname: () => navState.pathname,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
}));

import { AppShell } from "@/components/layout/AppShell";
import { AuthProvider } from "@/lib/auth/context";
import { AuthContextPayload } from "@/lib/auth/types";

function authWith(permissions: string[]): AuthContextPayload {
  return {
    user: {
      id: "user-researchops",
      email: "faculty@example.edu",
      full_name: "Faculty Member",
      phone: "",
      is_platform_admin: false,
      mfa_enabled: false,
      status: "ACTIVE",
    },
    active_tenant: {
      id: "tenant-researchops",
      name: "Example University",
      slug: "example-university",
      institution_type: "UNIVERSITY",
      status: "ACTIVE",
      timezone: "Asia/Kolkata",
    },
    membership: {
      id: "membership-researchops",
      scope_level: "DEPARTMENT",
      primary_campus_id: "campus-1",
      primary_department_id: "department-1",
      scoped_campus_ids: [],
      scoped_department_ids: [],
      permission_version: 1,
    },
    subscription: {
      status: "ACTIVE",
      is_write_restricted: false,
      grace_period_days: 7,
      expires_at: null,
      grace_ends_at: null,
    },
    roles: ["faculty_member"],
    permissions,
    requires_mfa: false,
    mfa_verified: true,
    session_id: "session-researchops",
    workspaces: [],
  };
}

function renderShell(permissions: string[]) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider initialAuth={authWith(permissions)}>
        <AppShell>
          <div>Workspace test content</div>
        </AppShell>
      </AuthProvider>
    </QueryClientProvider>
  );
}

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn(
      async () =>
        new Response(JSON.stringify({ count: 0, results: [], unread_count: 0 }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
    )
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("M5.7 ResearchOps navigation governance", () => {
  it("shows ResearchOps dashboard only when both composite permissions are present", () => {
    renderShell(["analytics.dashboard.view", "researchops.projects.view"]);
    expect(
      screen.getByRole("link", { name: "ResearchOps Dashboard" })
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Research Projects" })).toBeInTheDocument();
  });

  it("does not expose ResearchOps dashboard to analytics-only users", () => {
    renderShell(["analytics.dashboard.view"]);
    expect(
      screen.queryByRole("link", { name: "ResearchOps Dashboard" })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Research Projects" })
    ).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "LabOps Dashboard" })).toBeInTheDocument();
  });

  it("allows placement-style student record access without revealing the ResearchOps dashboard", () => {
    renderShell(["researchops.students.manage", "analytics.dashboard.view"]);
    expect(screen.getByRole("link", { name: "Student Profiles" })).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "ResearchOps Dashboard" })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Research Projects" })
    ).not.toBeInTheDocument();
  });
});
