import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { mockRedirect, mockCookiesGet, mockServerApiFetch } = vi.hoisted(() => ({
  mockRedirect: vi.fn((path: string) => {
    throw new Error(`NEXT_REDIRECT:${path}`);
  }),
  mockCookiesGet: vi.fn(),
  mockServerApiFetch: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  redirect: mockRedirect,
  useRouter: () => ({
    push: vi.fn(),
    refresh: vi.fn(),
    replace: vi.fn(),
  }),
  usePathname: () => "/dashboard",
}));

vi.mock("next/headers", () => ({
  cookies: async () => ({
    get: mockCookiesGet,
  }),
}));

vi.mock("@/lib/api/server-fetch", () => ({
  serverApiFetch: mockServerApiFetch,
}));

vi.mock("@/components/auth/SessionRefreshGate", () => ({
  SessionRefreshGate: ({ redirectOnFail }: { redirectOnFail: string }) => (
    <div data-testid="refresh-gate">{redirectOnFail}</div>
  ),
}));

vi.mock("@/components/layout/AppShell", () => ({
  AppShell: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="app-shell">{children}</div>
  ),
}));

import LoginPage from "@/app/(auth)/login/page";
import PlatformWorkspaceLayout from "@/app/(platform)/layout";
import { Dialog } from "@/components/ui/dialog";
import { Sheet } from "@/components/ui/sheet";
import { LabOpsClientError } from "@/lib/api/errors";
import { AuthContextPayload } from "@/lib/auth/types";

const baseAuthPayload: AuthContextPayload = {
  user: {
    id: "u1",
    email: "owner@iit.edu.in",
    full_name: "Alice Owner",
    phone: "",
    is_platform_admin: false,
    mfa_enabled: false,
    status: "ACTIVE",
  },
  session_id: "s1",
  mfa_verified: false,
  requires_mfa: true,
  active_tenant: {
    id: "t1",
    name: "IIT Madras LabOps",
    slug: "iitm",
    institution_type: "ENGINEERING_COLLEGE",
    status: "ACTIVE",
    timezone: "Asia/Kolkata",
  },
  membership: {
    id: "m1",
    scope_level: "TENANT",
    primary_campus_id: null,
    primary_department_id: null,
    scoped_campus_ids: [],
    scoped_department_ids: [],
    permission_version: 1,
  },
  roles: ["institution_owner"],
  permissions: ["org.tenant.read"],
  workspaces: [],
};

describe("PlatformWorkspaceLayout SSR MFA & Auth Guard (AUDIT-MED-04)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("redirects pre-enrollment mandatory-MFA users away from /dashboard to /mfa?enroll=1", async () => {
    mockServerApiFetch.mockResolvedValueOnce({
      ...baseAuthPayload,
      user: { ...baseAuthPayload.user, mfa_enabled: false },
      requires_mfa: true,
      mfa_verified: false,
    });

    await expect(
      PlatformWorkspaceLayout({ children: <div>Dashboard</div> })
    ).rejects.toThrow("NEXT_REDIRECT:/mfa?enroll=1");
    expect(mockRedirect).toHaveBeenCalledWith("/mfa?enroll=1");
  });

  it("redirects MFA-enabled but unverified users away from /dashboard to /mfa", async () => {
    mockServerApiFetch.mockResolvedValueOnce({
      ...baseAuthPayload,
      user: { ...baseAuthPayload.user, mfa_enabled: true },
      requires_mfa: true,
      mfa_verified: false,
    });

    await expect(
      PlatformWorkspaceLayout({ children: <div>Dashboard</div> })
    ).rejects.toThrow("NEXT_REDIRECT:/mfa");
    expect(mockRedirect).toHaveBeenCalledWith("/mfa");
  });

  it("renders AppShell once MFA is verified", async () => {
    mockServerApiFetch.mockResolvedValueOnce({
      ...baseAuthPayload,
      user: { ...baseAuthPayload.user, mfa_enabled: true },
      requires_mfa: true,
      mfa_verified: true,
    });

    const node = await PlatformWorkspaceLayout({
      children: <span>Authorized Content</span>,
    });
    const qc = new QueryClient();
    render(<QueryClientProvider client={qc}>{node}</QueryClientProvider>);
    expect(screen.getByTestId("app-shell")).toBeInTheDocument();
    expect(screen.getByText("Authorized Content")).toBeInTheDocument();
  });

  it("renders SessionRefreshGate when access token expired (401) with active session cookie", async () => {
    mockServerApiFetch.mockRejectedValueOnce(
      new LabOpsClientError({
        code: "UNAUTHORIZED",
        message: "Expired access cookie",
        status: 401,
        request_id: "req_1",
        timestamp: "2026-11-29T00:00:00Z",
        details: {},
        field_errors: {},
      })
    );
    mockCookiesGet.mockReturnValueOnce({ value: "1" });

    const node = await PlatformWorkspaceLayout({
      children: <span>Secret</span>,
    });
    render(node);
    expect(screen.getByTestId("refresh-gate")).toHaveTextContent("/login");
  });
});

describe("Heading Hierarchy & Accessible Modal/Drawer Focus Management (AUDIT-LOW-04)", () => {
  it("renders primary auth page title as h1 heading", () => {
    render(<LoginPage />);
    expect(
      screen.getByRole("heading", { level: 1, name: /Sign in to LabOps/i })
    ).toBeInTheDocument();
  });

  it("assigns distinct aria-labelledby IDs across multiple Dialogs and traps/restores focus", () => {
    const trigger = document.createElement("button");
    trigger.textContent = "Launch";
    document.body.appendChild(trigger);
    trigger.focus();

    const onClose = vi.fn();
    const { rerender } = render(
      <>
        <Dialog open onClose={onClose} title="First Modal">
          <button type="button">Action One</button>
        </Dialog>
        <Dialog open onClose={onClose} title="Second Modal">
          <button type="button">Action Two</button>
        </Dialog>
      </>
    );

    const dialogs = screen.getAllByRole("dialog");
    expect(dialogs).toHaveLength(2);
    const [dialog0, dialog1] = dialogs;
    expect(dialog0).toBeDefined();
    expect(dialog1).toBeDefined();
    const id0 = dialog0?.getAttribute("aria-labelledby");
    const id1 = dialog1?.getAttribute("aria-labelledby");
    expect(id0).toBeTruthy();
    expect(id1).toBeTruthy();
    expect(id0).not.toEqual(id1);

    // Isolate single dialog to verify Tab/Shift+Tab wrap & Escape + focus restoration
    rerender(
      <Dialog open onClose={onClose} title="First Modal">
        <button type="button">Action One</button>
      </Dialog>
    );
    const closeBtn1 = screen.getByRole("button", { name: "Close modal" });
    const actionBtn1 = screen.getByRole("button", { name: "Action One" });
    actionBtn1.focus();
    fireEvent.keyDown(window, { key: "Tab" });
    expect(document.activeElement).toBe(closeBtn1);
    fireEvent.keyDown(window, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(actionBtn1);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();

    rerender(
      <Dialog open={false} onClose={onClose} title="First Modal">
        <button type="button">Action One</button>
      </Dialog>
    );
    expect(document.activeElement).toBe(trigger);
    trigger.remove();
  });

  it("renders Sheet with aria-labelledby heading and closes on Escape", () => {
    const onClose = vi.fn();
    render(
      <Sheet open onClose={onClose} title="Mobile Navigation">
        <a href="/dashboard">Overview</a>
      </Sheet>
    );
    const drawer = screen.getByRole("dialog", { name: "Mobile Navigation" });
    expect(drawer).toHaveAttribute("aria-labelledby");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });
});
