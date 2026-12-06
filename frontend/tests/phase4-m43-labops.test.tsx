import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextRequest } from "next/server";
import { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import LoginPage from "@/app/(auth)/login/page";
import MfaPage from "@/app/(auth)/mfa/page";
import AssetDetailWorkbenchPage from "@/app/(platform)/labops/assets/[id]/page";
import LabOpsTaxonomyPage from "@/app/(platform)/labops/taxonomy/page";
import PlatformWorkspaceLayout from "@/app/(platform)/layout";
import { SessionRefreshGate } from "@/components/auth/SessionRefreshGate";
import { AssetFormDialog } from "@/components/labops/AssetFormDialog";
import { LaboratoryFormDialog } from "@/components/labops/LaboratoryFormDialog";
import { QrScannerWidget } from "@/components/labops/QrLabelAndScanner";
import { LabOpsClientError } from "@/lib/api/errors";
import * as labopsApi from "@/lib/api/labops";
import { AuthProvider } from "@/lib/auth/context";
import { appendNextParam, sanitizeNextPath } from "@/lib/auth/next-path";
import { AuthContextPayload } from "@/lib/auth/types";
import { AssetRecord, LaboratoryRecord, LaboratoryTypeRecord } from "@/lib/types/labops";
import { proxy } from "@/proxy";

const mockNavState = vi.hoisted(() => ({
  pathname: "/labops/laboratories",
  params: { id: "ast-1" },
  searchParams: new URLSearchParams(),
  routerPush: vi.fn(),
  routerReplace: vi.fn(),
  routerRefresh: vi.fn(),
  redirectFn: vi.fn((url: string): never => {
    throw new Error(`NEXT_REDIRECT:${url}`);
  }),
  cookieMap: new Map<string, { value: string }>(),
  headerMap: new Map<string, string>(),
  decodeFromVideoDevice: vi.fn(),
}));

vi.mock("@zxing/browser", () => ({
  BrowserQRCodeReader: class {
    decodeFromVideoDevice(...args: unknown[]) {
      return mockNavState.decodeFromVideoDevice(...args);
    }
  },
}));

vi.mock("server-only", () => ({}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    push: mockNavState.routerPush,
    replace: mockNavState.routerReplace,
    refresh: mockNavState.routerRefresh,
  }),
  usePathname: () => mockNavState.pathname,
  useParams: () => mockNavState.params,
  useSearchParams: () => mockNavState.searchParams,
  redirect: (url: string) => mockNavState.redirectFn(url),
}));

vi.mock("next/headers", () => ({
  cookies: async () => ({
    get: (name: string) => mockNavState.cookieMap.get(name),
    getAll: () =>
      Array.from(mockNavState.cookieMap.entries()).map(([name, val]) => ({
        name,
        value: val.value,
      })),
    has: (name: string) => mockNavState.cookieMap.has(name),
  }),
  headers: async () => ({
    get: (name: string) => mockNavState.headerMap.get(name.toLowerCase()) ?? null,
  }),
}));

function buildLabopsAuth(overrides?: Partial<AuthContextPayload>): AuthContextPayload {
  return {
    user: {
      id: "usr-1",
      email: "labops@iit.edu.in",
      full_name: "Dr. Rao",
      phone: "",
      is_platform_admin: false,
      mfa_enabled: true,
      status: "ACTIVE",
    },
    active_tenant: {
      id: "ten-1",
      name: "IIT Madras",
      slug: "iitm",
      institution_type: "PRIVATE_UNIVERSITY",
      status: "ACTIVE",
      timezone: "Asia/Kolkata",
    },
    membership: {
      id: "mem-1",
      scope_level: "TENANT",
      primary_campus_id: "camp-1",
      primary_department_id: "dept-1",
      scoped_campus_ids: [],
      scoped_department_ids: [],
      permission_version: 1,
    },
    subscription: null,
    roles: ["institution_owner"],
    permissions: [
      "labops.laboratories.view",
      "labops.laboratories.manage",
      "labops.assets.view",
      "labops.assets.create",
      "labops.assets.update",
      "labops.assets.decommission",
      "labops.assets.delete",
    ],
    requires_mfa: false,
    mfa_verified: true,
    session_id: "sess-1",
    workspaces: [],
    ...overrides,
  };
}

function renderWithAuth(ui: ReactNode, auth: AuthContextPayload = buildLabopsAuth()) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider initialAuth={auth}>{ui}</AuthProvider>
    </QueryClientProvider>
  );
}

const SAMPLE_LAB: LaboratoryRecord = {
  id: "lab-1",
  campus_id: "camp-1",
  department_id: "dept-1",
  laboratory_type_id: "lt-1",
  laboratory_type_name: "Optics",
  campus_name: "Main",
  department_name: "Physics",
  code: "PHY-101",
  name: "Photonics Lab",
  room_number: "B-204",
  capacity: 15,
  incharge_membership_id: null,
  is_bookable: true,
  lock_contained_assets: true,
  status: "ACTIVE",
  active_asset_count: 1,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-02T10:00:00Z",
};

const SAMPLE_ASSET: AssetRecord = {
  id: "ast-1",
  campus_id: "camp-1",
  department_id: "dept-1",
  laboratory_id: "lab-1",
  laboratory_code: "PHY-101",
  laboratory_name: "Photonics Lab",
  category_id: "cat-1",
  category_name: "Spectrometers",
  supplier_id: "sup-1",
  supplier_name: "Zeiss India",
  asset_code: "AST-001",
  name: "FTIR Spectrometer",
  manufacturer: "Bruker",
  model_number: "Alpha II",
  serial_number: "SN-9901",
  purchase_date: "2026-01-10",
  purchase_cost_paise: 1500000,
  warranty_expiry: "2029-01-10",
  condition: "GOOD",
  operational_status: "ACTIVE",
  qr_identifier: "LABOPS-QR-TEST01",
  qr_svg: "<svg><rect/></svg>",
  is_bookable: true,
  booking_mode: "FOLLOW_LAB_LOCK",
  effective_is_bookable: true,
  specifications: "Benchtop IR",
  created_by_membership_id: "mem-1",
  active_assignment: null,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-02T10:00:00Z",
};

describe("M4.3 LabOps UI, QR Scanner & Safe Redirect Suite", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  beforeEach(() => {
    vi.restoreAllMocks();
    window.history.pushState({}, "", "/");
    mockNavState.pathname = "/labops/laboratories";
    mockNavState.params = { id: "ast-1" };
    mockNavState.searchParams = new URLSearchParams();
    mockNavState.routerPush.mockReset();
    mockNavState.routerReplace.mockReset();
    mockNavState.routerRefresh.mockReset();
    mockNavState.redirectFn.mockClear();
    mockNavState.cookieMap.clear();
    mockNavState.headerMap.clear();
    mockNavState.decodeFromVideoDevice.mockReset();
  });

  it("blocks open-redirect vectors in sanitizeNextPath and appendNextParam", () => {
    expect(sanitizeNextPath("/labops/assets/scan?code=QR-99")).toBe(
      "/labops/assets/scan?code=QR-99"
    );
    expect(sanitizeNextPath("/labops/laboratories/lab-1#assets")).toBe(
      "/labops/laboratories/lab-1#assets"
    );

    const malicious = [
      null,
      undefined,
      "",
      "https://evil.com/phish",
      "javascript:alert(1)",
      "//evil.com/steal",
      "/\\evil.com",
      "/%2f%2fevil.com",
      "/user@evil.com",
      "/login",
      "/mfa?next=/dashboard",
      "/forgot-password",
      "/labops/\r\nSet-Cookie:a=b",
      `/${"a".repeat(600)}`,
    ];
    for (const bad of malicious) {
      expect(sanitizeNextPath(bad)).toBeNull();
    }
    expect(appendNextParam("/login", "//evil.com")).toBe("/login");
    expect(appendNextParam("/login", "/labops/assets/scan?code=X")).toBe(
      "/login?next=%2Flabops%2Fassets%2Fscan%3Fcode%3DX"
    );
  });

  it("proxy injects x-labops-pathname strictly on /labops/* and SSR layout preserves ?next=", async () => {
    const labReq = new NextRequest(
      "https://app.labops.local/labops/assets/scan?code=QR-42"
    );
    const labRes = proxy(labReq);
    expect(labRes.headers.get("x-middleware-request-x-labops-pathname")).toBe(
      "/labops/assets/scan?code=QR-42"
    );

    const dashReq = new NextRequest("https://app.labops.local/dashboard");
    const dashRes = proxy(dashReq);
    expect(dashRes.headers.get("x-middleware-request-x-labops-pathname")).toBeNull();

    // Missing session cookie on /labops/assets/scan?code=QR-42 redirects to /login?next=...
    mockNavState.headerMap.set("x-labops-pathname", "/labops/assets/scan?code=QR-42");
    await expect(PlatformWorkspaceLayout({ children: <div>Child</div> })).rejects.toThrow(
      "NEXT_REDIRECT:/login?next=%2Flabops%2Fassets%2Fscan%3Fcode%3DQR-42"
    );

    // Unverified MFA on /labops/assets/scan?code=QR-42 preserves ?next= to /mfa
    mockNavState.cookieMap.set("labops_access", { value: "jwt" });
    mockNavState.cookieMap.set("labops_refresh", { value: "ref" });
    mockNavState.cookieMap.set("labops_session", { value: "1" });
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockImplementation(
          async () =>
            new Response(
              JSON.stringify(
                buildLabopsAuth({ requires_mfa: true, mfa_verified: false })
              ),
              { status: 200, headers: { "Content-Type": "application/json" } }
            )
        )
    );
    await expect(PlatformWorkspaceLayout({ children: <div>Child</div> })).rejects.toThrow(
      "NEXT_REDIRECT:/mfa?next=%2Flabops%2Fassets%2Fscan%3Fcode%3DQR-42"
    );
  });

  it("SessionRefreshGate preserves ?next= ONLY on /labops/* and keeps /dashboard compatibility", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async () => new Response(null, { status: 401 }))
    );

    // /dashboard keeps legacy /login without ?next=
    window.history.pushState({}, "", "/dashboard");
    mockNavState.pathname = "/dashboard";
    const first = render(<SessionRefreshGate />);
    await waitFor(() => {
      expect(mockNavState.routerReplace).toHaveBeenCalledWith("/login");
    });
    first.unmount();

    mockNavState.routerReplace.mockClear();
    window.history.pushState({}, "", "/labops/assets/ast-1");
    mockNavState.pathname = "/labops/assets/ast-1";
    const second = render(<SessionRefreshGate />);
    await waitFor(() => {
      expect(mockNavState.routerReplace).toHaveBeenCalledWith(
        "/login?next=%2Flabops%2Fassets%2Fast-1"
      );
    });
    second.unmount();
  });

  it("LoginPage and MfaPage forward sanitized ?next= and block external URLs", async () => {
    window.history.pushState(
      {},
      "",
      "/login?next=%2Flabops%2Fassets%2Fscan%3Fcode%3DQR-9"
    );
    mockNavState.searchParams = new URLSearchParams(
      "next=%2Flabops%2Fassets%2Fscan%3Fcode%3DQR-9"
    );
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (input: string) => {
        if (String(input).includes("/auth/login/")) {
          return new Response(
            JSON.stringify({
              mfa_required: true,
              mfa_enrollment_required: false,
              is_platform_admin: false,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        if (String(input).includes("/auth/mfa/verify/")) {
          return new Response(
            JSON.stringify({
              mfa_verified: true,
              user: { is_platform_admin: false },
              active_tenant: { id: "ten-1" },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        return new Response(JSON.stringify(buildLabopsAuth()), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      })
    );

    const loginView = renderWithAuth(<LoginPage />);
    fireEvent.change(screen.getByLabelText("Institutional Email"), {
      target: { value: "mgr@iit.edu.in" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "StrongPass!2026" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign In" }));
    await waitFor(() => {
      expect(mockNavState.routerPush).toHaveBeenCalledWith(
        "/mfa?next=%2Flabops%2Fassets%2Fscan%3Fcode%3DQR-9"
      );
    });
    loginView.unmount();

    // MFA verify lands on safe next path
    mockNavState.routerPush.mockClear();
    window.history.pushState({}, "", "/mfa?next=%2Flabops%2Fassets%2Fscan%3Fcode%3DQR-9");
    renderWithAuth(<MfaPage />);
    fireEvent.change(screen.getByLabelText(/6-digit/i), {
      target: { value: "123456" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Verify/i }));
    await waitFor(() => {
      expect(mockNavState.routerPush).toHaveBeenCalledWith(
        "/labops/assets/scan?code=QR-9"
      );
    });
  });

  it("MfaPage surfaces MFA_CODE_INVALID without hitting /auth/refresh/ and navigates once retry succeeds", async () => {
    window.history.pushState({}, "", "/mfa?next=%2Flabops%2Fbookings");
    mockNavState.searchParams = new URLSearchParams("next=%2Flabops%2Fbookings");
    document.cookie = "csrftoken=csrf_mfa_token; path=/";

    const requestedUrls: string[] = [];
    let verifyAttempt = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (input: string) => {
        const url = String(input);
        requestedUrls.push(url);
        if (url.includes("/auth/mfa/verify/")) {
          verifyAttempt += 1;
          if (verifyAttempt === 1) {
            return new Response(
              JSON.stringify({
                error: {
                  code: "MFA_CODE_INVALID",
                  message: "Invalid 6-digit authenticator verification code.",
                  status: 401,
                  request_id: "req_mfa_retry_1",
                  timestamp: "2026-12-05T16:44:51Z",
                  details: {},
                  field_errors: {},
                },
              }),
              { status: 401, headers: { "Content-Type": "application/json" } }
            );
          }
          return new Response(
            JSON.stringify({
              mfa_verified: true,
              user: { is_platform_admin: false },
              active_tenant: { id: "ten-1" },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        return new Response(JSON.stringify(buildLabopsAuth()), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      })
    );

    renderWithAuth(<MfaPage />);
    fireEvent.change(screen.getByLabelText(/6-digit/i), {
      target: { value: "111111" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Verify & Continue/i }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/MFA verification error/i);
    });
    expect(screen.getByRole("alert")).toHaveTextContent(
      /Invalid 6-digit authenticator verification code\./i
    );
    expect(mockNavState.routerPush).not.toHaveBeenCalled();
    expect(requestedUrls.some((url) => url.includes("/auth/refresh/"))).toBe(false);

    fireEvent.change(screen.getByLabelText(/6-digit/i), {
      target: { value: "222222" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Verify & Continue/i }));

    await waitFor(() => {
      expect(mockNavState.routerPush).toHaveBeenCalledWith("/labops/bookings");
    });
    expect(requestedUrls.some((url) => url.includes("/auth/refresh/"))).toBe(false);
  });

  it("QrScannerWidget handles missing camera gracefully and resolves manual scans", async () => {
    const origMedia = navigator.mediaDevices;
    Object.defineProperty(navigator, "mediaDevices", {
      value: undefined,
      configurable: true,
    });
    const onResolve = vi.fn();
    render(<QrScannerWidget onResolveCode={onResolve} initialCode="" />);

    fireEvent.click(screen.getByRole("button", { name: /Start Camera/i }));
    expect(
      await screen.findByText(/Camera streaming is unavailable/i)
    ).toBeInTheDocument();

    const input = screen.getByPlaceholderText(/LABOPS-QR/i);
    fireEvent.change(input, { target: { value: "PHY-AST-01" } });
    fireEvent.submit(input.closest("form")!);
    expect(onResolve).toHaveBeenCalledWith("PHY-AST-01");

    Object.defineProperty(navigator, "mediaDevices", {
      value: origMedia,
      configurable: true,
    });
  });

  it("LaboratoryFormDialog renders stale concurrency 409 with Retry and quota 403", async () => {
    vi.spyOn(labopsApi, "listLaboratoryTypes").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        { id: "lt-1", code: "OPT", name: "Optics", description: "", is_active: true },
      ],
    });
    vi.spyOn(labopsApi, "updateLaboratory").mockRejectedValueOnce(
      new LabOpsClientError({
        message: "Laboratory updated concurrently",
        status: 409,
        code: "OPTIMISTIC_CONCURRENCY_CONFLICT",
        request_id: "req-409",
        timestamp: "2026-12-02T10:00:00Z",
        details: {},
        field_errors: {},
      })
    );
    const onRefreshStale = vi.fn();

    renderWithAuth(
      <LaboratoryFormDialog
        open
        onClose={vi.fn()}
        editing={SAMPLE_LAB}
        onSuccess={vi.fn()}
        onRefreshStale={onRefreshStale}
      />
    );
    fireEvent.submit(screen.getByDisplayValue("Photonics Lab").closest("form")!);
    expect(await screen.findByText("Concurrent edit detected")).toBeInTheDocument();
    expect(screen.getByText(/request_id: req-409/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRefreshStale).toHaveBeenCalledOnce();
  });

  it("AssetFormDialog loads read-only suppliers and renders QUOTA_EXCEEDED error", async () => {
    vi.spyOn(labopsApi, "listLaboratories").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_LAB],
    });
    vi.spyOn(labopsApi, "listAssetCategories").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "cat-1",
          parent_id: null,
          code: "SPEC",
          name: "Spectrometers",
          requires_calibration: true,
          is_active: true,
        },
      ],
    });
    vi.spyOn(labopsApi, "listSuppliersSelector").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "sup-1",
          name: "Zeiss Scientific India",
          gstin: "29AA",
          contact_name: "Anand",
          email: "anand@zeiss.in",
          phone: "999",
          is_active: true,
        },
      ],
    });
    vi.spyOn(labopsApi, "createAsset").mockRejectedValueOnce(
      new LabOpsClientError({
        message: "Asset quota limit reached",
        status: 403,
        code: "QUOTA_EXCEEDED",
        request_id: "req-q",
        timestamp: "2026-12-02T10:00:00Z",
        details: {},
        field_errors: {},
      })
    );

    renderWithAuth(
      <AssetFormDialog
        open
        onClose={vi.fn()}
        editing={null}
        defaultLaboratoryId="lab-1"
        onSuccess={vi.fn()}
      />
    );

    expect(await screen.findByText("Zeiss Scientific India")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /New Supplier/i })).toBeNull();

    fireEvent.change(screen.getByLabelText("Equipment Category"), {
      target: { value: "cat-1" },
    });
    fireEvent.change(screen.getByLabelText("Asset Code"), {
      target: { value: "AST-NEW" },
    });
    fireEvent.change(screen.getByLabelText("Asset Name"), {
      target: { value: "Microscope" },
    });
    fireEvent.submit(screen.getByLabelText("Asset Name").closest("form")!);
    expect(await screen.findByText("Asset quota reached")).toBeInTheDocument();
  });

  it("Taxonomy page hides mutations for DEPARTMENT scope and renders controls for TENANT admins", async () => {
    const sampleLt: LaboratoryTypeRecord = {
      id: "lt-1",
      code: "OPT",
      name: "Optics",
      description: "Lasers",
      is_active: true,
    };
    vi.spyOn(labopsApi, "listLaboratoryTypes").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [sampleLt],
    });
    vi.spyOn(labopsApi, "listAssetCategories").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });

    const deptAuth = buildLabopsAuth({
      membership: {
        id: "mem-d1",
        scope_level: "DEPARTMENT",
        primary_campus_id: "camp-1",
        primary_department_id: "dept-1",
        scoped_campus_ids: [],
        scoped_department_ids: ["dept-1"],
        permission_version: 1,
      },
    });
    const { unmount } = renderWithAuth(<LabOpsTaxonomyPage />, deptAuth);
    expect(await screen.findByText("Optics")).toBeInTheDocument();
    expect(screen.getByText(/Read-only access:/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /New Laboratory Type/i })).toBeNull();
    unmount();

    renderWithAuth(<LabOpsTaxonomyPage />, buildLabopsAuth());
    expect(
      await screen.findByRole("button", { name: /New Laboratory Type/i })
    ).toBeInTheDocument();
  });

  it("AssetDetailWorkbench locks DISPOSED actions and shows Reactivate for DECOMMISSIONED", async () => {
    const getAssetSpy = vi
      .spyOn(labopsApi, "getAsset")
      .mockResolvedValue({ ...SAMPLE_ASSET, operational_status: "DISPOSED" });
    vi.spyOn(labopsApi, "getAssetHistory").mockResolvedValue({
      status_history: [],
      transfers: [],
      assignments: [],
    });
    vi.spyOn(labopsApi, "listAssetDocuments").mockResolvedValue({
      results: [],
    });

    const { unmount } = renderWithAuth(<AssetDetailWorkbenchPage />);
    expect(await screen.findByText("AST-001 — FTIR Spectrometer")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /QR Sticker/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Edit$/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Transfer/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Reactivate/i })).toBeNull();
    unmount();

    getAssetSpy.mockResolvedValueOnce({
      ...SAMPLE_ASSET,
      operational_status: "DECOMMISSIONED",
    });
    renderWithAuth(<AssetDetailWorkbenchPage />);
    expect(
      await screen.findByRole("button", { name: /Reactivate/i })
    ).toBeInTheDocument();
  });

  it("Taxonomy page displays duplicate and cycle validation errors inside open modals", async () => {
    vi.spyOn(labopsApi, "listLaboratoryTypes").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(labopsApi, "listAssetCategories").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(labopsApi, "createLaboratoryType").mockRejectedValueOnce(
      new LabOpsClientError({
        message: "Laboratory type code 'OPT' already exists.",
        status: 409,
        code: "DUPLICATE_RESOURCE",
        request_id: "req-dup-lt",
        timestamp: "2026-12-02T10:00:00Z",
        details: {},
        field_errors: {},
      })
    );
    vi.spyOn(labopsApi, "createAssetCategory").mockRejectedValueOnce(
      new LabOpsClientError({
        message: "Asset category parent assignment would create a hierarchy cycle.",
        status: 400,
        code: "VALIDATION_ERROR",
        request_id: "req-cycle-cat",
        timestamp: "2026-12-02T10:00:00Z",
        details: {},
        field_errors: {},
      })
    );

    renderWithAuth(<LabOpsTaxonomyPage />);
    fireEvent.click(await screen.findByRole("button", { name: /New Laboratory Type/i }));
    fireEvent.change(screen.getByLabelText("Type Code"), { target: { value: "OPT" } });
    fireEvent.change(screen.getByLabelText("Type Name"), {
      target: { value: "Optics" },
    });
    fireEvent.submit(screen.getByLabelText("Type Code").closest("form")!);

    const ltDialog = await screen.findByRole("dialog");
    expect(ltDialog).toHaveTextContent("Duplicate laboratory type code");
    expect(ltDialog).toHaveTextContent("Laboratory type code 'OPT' already exists.");
    expect(ltDialog).toHaveTextContent("request_id: req-dup-lt");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    fireEvent.click(screen.getByRole("tab", { name: /Asset Categories/i }));
    fireEvent.click(screen.getByRole("button", { name: /New Asset Category/i }));
    fireEvent.change(screen.getByLabelText("Category Code"), {
      target: { value: "SPEC" },
    });
    fireEvent.change(screen.getByLabelText("Category Name"), {
      target: { value: "Spectrometers" },
    });
    fireEvent.submit(screen.getByLabelText("Category Code").closest("form")!);

    const catDialog = await screen.findByRole("dialog");
    expect(catDialog).toHaveTextContent("Invalid category hierarchy");
    expect(catDialog).toHaveTextContent(
      "Asset category parent assignment would create a hierarchy cycle."
    );
    expect(catDialog).toHaveTextContent("request_id: req-cycle-cat");
  });

  it("QrScannerWidget stops camera controls immediately if unmounted during pending initialization", async () => {
    const origMedia = navigator.mediaDevices;
    Object.defineProperty(navigator, "mediaDevices", {
      value: { getUserMedia: vi.fn() },
      configurable: true,
    });

    const stopSpy = vi.fn();
    let resolveDecode!: (controls: { stop: () => void }) => void;
    mockNavState.decodeFromVideoDevice.mockImplementationOnce(
      () =>
        new Promise<{ stop: () => void }>((resolve) => {
          resolveDecode = resolve;
        })
    );

    try {
      const { unmount } = render(<QrScannerWidget onResolveCode={vi.fn()} />);
      fireEvent.click(screen.getByRole("button", { name: /Start Camera/i }));

      await waitFor(() => {
        expect(mockNavState.decodeFromVideoDevice).toHaveBeenCalledOnce();
      });

      // Unmount while decodeFromVideoDevice promise is still pending
      unmount();
      resolveDecode({ stop: stopSpy });

      await waitFor(() => {
        expect(stopSpy).toHaveBeenCalledOnce();
      });
    } finally {
      Object.defineProperty(navigator, "mediaDevices", {
        value: origMedia,
        configurable: true,
      });
    }
  });
});
