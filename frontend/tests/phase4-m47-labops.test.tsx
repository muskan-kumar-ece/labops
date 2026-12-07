import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { mockNavState } = vi.hoisted(() => ({
  mockNavState: {
    pathname: "/labops/dashboard",
    params: {} as Record<string, string>,
    searchParams: new URLSearchParams(),
    routerPush: vi.fn(),
    routerReplace: vi.fn(),
    routerRefresh: vi.fn(),
  },
}));

vi.mock("next/navigation", () => ({
  usePathname: () => mockNavState.pathname,
  useParams: () => mockNavState.params,
  useSearchParams: () => mockNavState.searchParams,
  useRouter: () => ({
    push: mockNavState.routerPush,
    replace: mockNavState.routerReplace,
    refresh: mockNavState.routerRefresh,
  }),
}));

import LabOpsDashboardPage from "@/app/(platform)/labops/dashboard/page";
import { DashboardQuickLinks } from "@/components/labops/LabOpsDashboardSections";
import { AppShell } from "@/components/layout/AppShell";
import { LabOpsClientError } from "@/lib/api/errors";
import * as labopsApi from "@/lib/api/labops";
import { AuthProvider } from "@/lib/auth/context";
import { AuthContextPayload, CampusRecord, DepartmentRecord } from "@/lib/auth/types";
import { LabOpsDashboardResponse } from "@/lib/types/labops";

function buildAuth(overrides: Partial<AuthContextPayload> = {}): AuthContextPayload {
  return {
    user: {
      id: "user-m47",
      email: "director@iit.edu",
      full_name: "Dr. Meera Director",
      phone: "",
      is_platform_admin: false,
      mfa_enabled: true,
      status: "ACTIVE",
    },
    active_tenant: {
      id: "tenant-1",
      name: "IIT Engineering Labs",
      slug: "iit-eng",
      institution_type: "UNIVERSITY",
      status: "ACTIVE",
      timezone: "Asia/Kolkata",
    },
    membership: {
      id: "mem-director",
      scope_level: "TENANT",
      primary_campus_id: "camp-1",
      primary_department_id: "dept-1",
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
    roles: ["lab_manager"],
    permissions: [
      "analytics.dashboard.view",
      "labops.laboratories.view",
      "labops.assets.view",
      "labops.maintenance.create",
      "labops.maintenance.assign",
      "labops.maintenance.close",
      "labops.calibration.manage",
      "labops.inventory.view",
      "labops.inventory.transact",
      "labops.inventory.adjust",
      "labops.bookings.approve",
      "labops.bookings.request",
    ],
    requires_mfa: false,
    mfa_verified: true,
    session_id: "sess-m47",
    workspaces: [],
    ...overrides,
  };
}

function renderWithAuth(ui: ReactNode, auth: AuthContextPayload = buildAuth()) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider initialAuth={auth}>{ui}</AuthProvider>
    </QueryClientProvider>
  );
}

const CAMPUSES: CampusRecord[] = [
  {
    id: "camp-1",
    tenant_id: "tenant-1",
    code: "MAIN",
    name: "Main Campus",
    address: "Hauz Khas, New Delhi",
    is_default: true,
    status: "ACTIVE",
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
  },
  {
    id: "camp-2",
    tenant_id: "tenant-1",
    code: "NORTH",
    name: "North Campus",
    address: "Civil Lines, New Delhi",
    is_default: false,
    status: "ACTIVE",
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
  },
];

const DEPARTMENTS: DepartmentRecord[] = [
  {
    id: "dept-1",
    tenant_id: "tenant-1",
    campus_id: "camp-1",
    code: "ECE",
    name: "Electronics Lab",
    head_membership_id: null,
    status: "ACTIVE",
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
  },
  {
    id: "dept-2",
    tenant_id: "tenant-1",
    campus_id: "camp-2",
    code: "MECH",
    name: "Robotics Workshop",
    head_membership_id: null,
    status: "ACTIVE",
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
  },
];

const EXTRA_CAMPUS: CampusRecord = {
  id: "camp-3",
  tenant_id: "tenant-1",
  code: "SOUTH",
  name: "South Campus",
  address: "Okhla, New Delhi",
  is_default: false,
  status: "ACTIVE",
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
};

const EXTRA_DEPARTMENT: DepartmentRecord = {
  id: "dept-3",
  tenant_id: "tenant-1",
  campus_id: "camp-3",
  code: "BIOTECH",
  name: "Bioengineering Lab",
  head_membership_id: null,
  status: "ACTIVE",
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
};

const SAMPLE_DASHBOARD: LabOpsDashboardResponse = {
  as_of_date: "2026-12-07",
  filters: {
    campus_id: null,
    department_id: null,
    date_from: "2026-11-08",
    date_to: "2026-12-07",
    include_retired: false,
    scope_level: "TENANT",
    bookable_hours_per_day: 8,
    days_in_period: 30,
  },
  metrics: {
    total_assets: 18,
    active_assets: 14,
    assets_under_maintenance: 2,
    open_maintenance_requests: 3,
    overdue_calibration_count: 1,
    upcoming_calibration_30d_count: 4,
    low_stock_inventory_count: 2,
    active_bookings_count: 5,
    upcoming_bookings_today_count: 6,
    pending_booking_approvals_count: 3,
    asset_utilization_percent: "20.00",
    bookable_asset_count: 5,
    booked_asset_hours: "240.00",
    bookable_hours_in_period: 1200,
    maintenance_expenditure_paise: 125050,
  },
};

function stubOrgAndBellFetch() {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/organization/campuses/")) {
      return new Response(
        JSON.stringify({
          count: CAMPUSES.length,
          next: null,
          previous: null,
          results: CAMPUSES,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }
    if (url.includes("/organization/departments/")) {
      return new Response(
        JSON.stringify({
          count: DEPARTMENTS.length,
          next: null,
          previous: null,
          results: DEPARTMENTS,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }
    if (url.includes("/notifications/")) {
      return new Response(
        JSON.stringify({
          count: 0,
          next: null,
          previous: null,
          results: [],
          unread_count: 0,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }
    return new Response(JSON.stringify({}), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("M4.7 Operational Dashboard Frontend (AC-LAB-10, GOV-013, GOV-015, GOV-037)", () => {
  beforeEach(() => {
    mockNavState.pathname = "/labops/dashboard";
    mockNavState.searchParams = new URLSearchParams();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders all live operational KPIs, INR spend formatting, and central GOV-013 policy without chart bloat", async () => {
    stubOrgAndBellFetch();
    vi.spyOn(labopsApi, "getLabOpsDashboard").mockResolvedValue(SAMPLE_DASHBOARD);

    const { container } = renderWithAuth(<LabOpsDashboardPage />);

    expect(
      await screen.findByRole("heading", { level: 1, name: /Operational Dashboard/i })
    ).toBeInTheDocument();

    expect(await screen.findByText("18")).toBeInTheDocument();
    expect(screen.getByText("14")).toBeInTheDocument();
    expect(screen.getByText("20.00%")).toBeInTheDocument();
    expect(screen.getByText("₹1,250.50")).toBeInTheDocument();
    expect(
      screen.getByText(/240\.00h booked \/ 1200h capacity \(5 bookable\)/i)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Capacity policy: 8h\/day \(GOV-013 central default\)/i)
    ).toBeInTheDocument();

    expect(
      screen.getByText(/6 upcoming later today \(UTC\) · Approved or checked-in now/i)
    ).toBeInTheDocument();

    for (const label of [
      "Total Assets",
      "Active Assets",
      "Assets Under Maintenance",
      "Maintenance Requests (Open / Pending)",
      "Overdue Calibration",
      "Upcoming Calibration (Next 30 Days)",
      "Low-Stock Inventory",
      "Current / Active Bookings",
      "Pending Booking Approvals",
      "Asset Utilization (%)",
      "Maintenance Expenditure",
    ]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }

    // GOV-013 & GOV-037 negative assertions: no bookable_hours override input and no chart containers
    expect(screen.queryByLabelText(/bookable hours/i)).not.toBeInTheDocument();
    expect(container.querySelector(".recharts-wrapper")).toBeNull();
  });

  it("cascades Campus and Department selectors, toggles include_retired, and resets filters", async () => {
    stubOrgAndBellFetch();
    const getDashSpy = vi
      .spyOn(labopsApi, "getLabOpsDashboard")
      .mockResolvedValue(SAMPLE_DASHBOARD);

    renderWithAuth(<LabOpsDashboardPage />);
    expect(await screen.findByText("18")).toBeInTheDocument();

    // Wait for campuses & departments to hydrate
    const campusSelect = screen.getByLabelText(/^Campus$/i) as HTMLSelectElement;
    const deptSelect = screen.getByLabelText(/^Department$/i) as HTMLSelectElement;
    expect(await screen.findByText(/MAIN · Main Campus/i)).toBeInTheDocument();

    // Selecting North Campus filters out Electronics Lab (camp-1)
    fireEvent.change(campusSelect, { target: { value: "camp-2" } });
    await waitFor(() =>
      expect(getDashSpy).toHaveBeenLastCalledWith(
        expect.objectContaining({ campus_id: "camp-2" })
      )
    );
    expect(screen.queryByText(/ECE · Electronics Lab/i)).not.toBeInTheDocument();
    expect(screen.getByText(/MECH · Robotics Workshop/i)).toBeInTheDocument();

    fireEvent.change(deptSelect, { target: { value: "dept-2" } });
    await waitFor(() =>
      expect(getDashSpy).toHaveBeenLastCalledWith(
        expect.objectContaining({ campus_id: "camp-2", department_id: "dept-2" })
      )
    );

    // Switching back to camp-1 clears stale dept-2 cleanly
    fireEvent.change(campusSelect, { target: { value: "camp-1" } });
    await waitFor(() => {
      expect(deptSelect.value).toBe("");
      expect(getDashSpy).toHaveBeenLastCalledWith({
        campus_id: "camp-1",
        department_id: undefined,
        date_from: undefined,
        date_to: undefined,
        include_retired: undefined,
      });
    });

    // Toggle include_retired switch and date bounds
    const switchBtn = screen.getByRole("switch", {
      name: /Include retired assets/i,
    });
    expect(switchBtn).toHaveAttribute("aria-checked", "false");
    fireEvent.click(switchBtn);
    expect(switchBtn).toHaveAttribute("aria-checked", "true");

    fireEvent.change(screen.getByLabelText(/From Date/i), {
      target: { value: "2026-12-01" },
    });
    fireEvent.change(screen.getByLabelText(/To Date/i), {
      target: { value: "2026-12-07" },
    });

    await waitFor(() =>
      expect(getDashSpy).toHaveBeenLastCalledWith({
        campus_id: "camp-1",
        department_id: undefined,
        date_from: "2026-12-01",
        date_to: "2026-12-07",
        include_retired: true,
      })
    );

    // Reset filters returns to default clean call
    fireEvent.click(screen.getByRole("button", { name: /Reset filters/i }));
    await waitFor(() =>
      expect(getDashSpy).toHaveBeenLastCalledWith({
        campus_id: undefined,
        department_id: undefined,
        date_from: undefined,
        date_to: undefined,
        include_retired: undefined,
      })
    );
  });

  it("blocks invalid date order with a single alert and Clear dates preserves other filters", async () => {
    stubOrgAndBellFetch();
    const getDashSpy = vi
      .spyOn(labopsApi, "getLabOpsDashboard")
      .mockResolvedValue(SAMPLE_DASHBOARD);

    renderWithAuth(<LabOpsDashboardPage />);
    expect(await screen.findByText("18")).toBeInTheDocument();
    expect(await screen.findByText(/MAIN · Main Campus/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/^Campus$/i), {
      target: { value: "camp-1" },
    });
    const switchBtn = screen.getByRole("switch", { name: /Include retired assets/i });
    fireEvent.click(switchBtn);
    expect(switchBtn).toHaveAttribute("aria-checked", "true");

    fireEvent.change(screen.getByLabelText(/From Date/i), {
      target: { value: "2026-12-10" },
    });
    await waitFor(() =>
      expect(getDashSpy).toHaveBeenLastCalledWith(
        expect.objectContaining({
          campus_id: "camp-1",
          date_from: "2026-12-10",
          include_retired: true,
        })
      )
    );
    const callCountBeforeInvalid = getDashSpy.mock.calls.length;

    fireEvent.change(screen.getByLabelText(/To Date/i), {
      target: { value: "2026-12-01" },
    });

    const alerts = await screen.findAllByRole("alert");
    expect(alerts).toHaveLength(1);
    expect(alerts[0]).toHaveTextContent(/Start date cannot be later than end date/i);
    expect(screen.queryByRole("button", { name: /^Retry$/i })).not.toBeInTheDocument();
    expect(getDashSpy).toHaveBeenCalledTimes(callCountBeforeInvalid);

    // Clear dates clears ONLY date bounds while preserving campus and include_retired
    fireEvent.click(screen.getByRole("button", { name: /^Clear dates$/i }));
    await waitFor(() =>
      expect(getDashSpy).toHaveBeenLastCalledWith({
        campus_id: "camp-1",
        department_id: undefined,
        date_from: undefined,
        date_to: undefined,
        include_retired: true,
      })
    );
    expect((screen.getByLabelText(/^Campus$/i) as HTMLSelectElement).value).toBe(
      "camp-1"
    );
    expect(switchBtn).toHaveAttribute("aria-checked", "true");
  });

  it("paginates campuses and departments until next === null, deduplicates ids, and recovers from errors", async () => {
    let failFirstCampus = true;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/organization/campuses/")) {
        if (failFirstCampus) {
          failFirstCampus = false;
          return new Response(
            JSON.stringify({
              error: {
                code: "INTERNAL_SERVER_ERROR",
                message: "Campus catalog timeout.",
                status: 503,
                request_id: "req_camp_err",
                timestamp: "2026-12-07T00:00:00Z",
                details: {},
                field_errors: {},
              },
            }),
            { status: 503, headers: { "Content-Type": "application/json" } }
          );
        }
        if (url.includes("page=2")) {
          return new Response(
            JSON.stringify({
              count: 3,
              next: null,
              previous: "/api/v1/organization/campuses/?page=1",
              results: [CAMPUSES[1], EXTRA_CAMPUS],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        return new Response(
          JSON.stringify({
            count: 3,
            next: "/api/v1/organization/campuses/?page=2",
            previous: null,
            results: [CAMPUSES[0], CAMPUSES[1]],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/organization/departments/")) {
        if (url.includes("page=2")) {
          return new Response(
            JSON.stringify({
              count: 3,
              next: null,
              previous: "/api/v1/organization/departments/?page=1",
              results: [DEPARTMENTS[0], EXTRA_DEPARTMENT],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        return new Response(
          JSON.stringify({
            count: 3,
            next: "/api/v1/organization/departments/?page=2",
            previous: null,
            results: [DEPARTMENTS[0], DEPARTMENTS[1]],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(
        JSON.stringify({
          count: 0,
          next: null,
          previous: null,
          results: [],
          unread_count: 0,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    });
    vi.stubGlobal("fetch", fetchMock);
    vi.spyOn(labopsApi, "getLabOpsDashboard").mockResolvedValue({
      ...SAMPLE_DASHBOARD,
      metrics: {
        ...SAMPLE_DASHBOARD.metrics,
        asset_utilization_percent: "150.00",
        booked_asset_hours: "360.00",
        bookable_hours_in_period: 240,
      },
    });

    renderWithAuth(<LabOpsDashboardPage />);
    expect(await screen.findByText("150.00%")).toBeInTheDocument();

    const filterAlert = await screen.findByRole("alert");
    expect(filterAlert).toHaveTextContent(/Campus catalog timeout/i);
    expect(filterAlert).toHaveTextContent(/req_camp_err/);

    fireEvent.click(screen.getByRole("button", { name: /^Retry$/i }));
    expect(await screen.findByText(/SOUTH · South Campus/i)).toBeInTheDocument();
    expect(await screen.findByText(/BIOTECH · Bioengineering Lab/i)).toBeInTheDocument();

    // Overlapping page items were deduplicated by id
    expect(screen.getAllByRole("option", { name: /NORTH · North Campus/i })).toHaveLength(
      1
    );
    expect(
      screen.getAllByRole("option", { name: /ECE · Electronics Lab/i })
    ).toHaveLength(1);
  });

  it("enforces canonical GOV-015-compliant role permissions across Quick Links and section links", async () => {
    const roleCases: Array<{
      role: string;
      permissions: string[];
      expectedVisible: string[];
      expectedHidden: string[];
    }> = [
      {
        role: "institution_admin",
        permissions: [
          "analytics.dashboard.view",
          "labops.laboratories.view",
          "labops.assets.view",
          "labops.maintenance.create",
          "labops.calibration.manage",
          "labops.inventory.view",
          "labops.bookings.request",
          "labops.bookings.approve",
        ],
        expectedVisible: [
          "Maintenance Queue",
          "Inventory & Ledger",
          "Bookings & Approvals",
          "Open Asset Registry",
          "Review Calibrations",
          "Open Bookings",
        ],
        expectedHidden: ["Review Inventory"],
      },
      {
        role: "department_head",
        permissions: [
          "analytics.dashboard.view",
          "labops.laboratories.view",
          "labops.assets.view",
          "labops.maintenance.create",
          "labops.maintenance.assign",
          "labops.maintenance.close",
          "labops.calibration.manage",
          "labops.inventory.view",
          "labops.bookings.request",
          "labops.bookings.approve",
        ],
        expectedVisible: [
          "Maintenance Queue",
          "Inventory & Ledger",
          "Bookings & Approvals",
          "Open Asset Registry",
          "Review Calibrations",
          "Open Bookings",
        ],
        expectedHidden: ["Review Inventory"],
      },
      {
        role: "lab_manager",
        permissions: [
          "analytics.dashboard.view",
          "labops.laboratories.view",
          "labops.assets.view",
          "labops.maintenance.create",
          "labops.calibration.manage",
          "labops.inventory.view",
          "labops.bookings.request",
          "labops.bookings.approve",
        ],
        expectedVisible: [
          "Maintenance Queue",
          "Inventory & Ledger",
          "Bookings & Approvals",
          "Open Asset Registry",
          "Review Calibrations",
          "Open Bookings",
        ],
        expectedHidden: ["Review Inventory"],
      },
      {
        role: "lab_technician",
        permissions: [
          "analytics.dashboard.view",
          "labops.laboratories.view",
          "labops.assets.view",
          "labops.maintenance.create",
          "labops.calibration.manage",
          "labops.inventory.view",
          "labops.inventory.transact",
          "labops.bookings.request",
        ],
        expectedVisible: [
          "Maintenance Queue",
          "Inventory & Ledger",
          "Bookings & Approvals",
          "Open Asset Registry",
          "Review Calibrations",
          "Open Bookings",
        ],
        expectedHidden: [],
      },
      {
        role: "inventory_only_viewer",
        permissions: ["analytics.dashboard.view", "labops.inventory.view"],
        expectedVisible: ["Inventory & Ledger", "Review Inventory"],
        expectedHidden: [
          "Maintenance Queue",
          "Bookings & Approvals",
          "Open Asset Registry",
          "Review Calibrations",
          "Open Bookings",
        ],
      },
    ];

    for (const tc of roleCases) {
      stubOrgAndBellFetch();
      vi.spyOn(labopsApi, "getLabOpsDashboard").mockResolvedValue(SAMPLE_DASHBOARD);
      const rendered = renderWithAuth(
        <LabOpsDashboardPage />,
        buildAuth({ roles: [tc.role], permissions: tc.permissions })
      );
      expect(await screen.findByText("18")).toBeInTheDocument();
      for (const label of tc.expectedVisible) {
        expect(screen.getByRole("link", { name: label })).toBeInTheDocument();
      }
      for (const hiddenLabel of tc.expectedHidden) {
        expect(screen.queryByRole("link", { name: hiddenLabel })).not.toBeInTheDocument();
      }
      rendered.unmount();
      vi.restoreAllMocks();
    }

    // QuickLinks alone renders null when user holds no module permissions
    const emptyLinks = renderWithAuth(
      <DashboardQuickLinks can={() => false} />,
      buildAuth({ permissions: ["analytics.dashboard.view"] })
    );
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    emptyLinks.unmount();
  });

  it("supports error retry recovery and filtered zero-asset guidance", async () => {
    stubOrgAndBellFetch();
    const emptyResponse: LabOpsDashboardResponse = {
      ...SAMPLE_DASHBOARD,
      filters: {
        ...SAMPLE_DASHBOARD.filters,
        campus_id: "camp-2",
      },
      metrics: {
        ...SAMPLE_DASHBOARD.metrics,
        total_assets: 0,
        active_assets: 0,
        assets_under_maintenance: 0,
        open_maintenance_requests: 0,
        overdue_calibration_count: 0,
        upcoming_calibration_30d_count: 0,
        low_stock_inventory_count: 0,
        active_bookings_count: 0,
        upcoming_bookings_today_count: 0,
        pending_booking_approvals_count: 0,
        asset_utilization_percent: "0.00",
        bookable_asset_count: 0,
        booked_asset_hours: "0.00",
        bookable_hours_in_period: 0,
        maintenance_expenditure_paise: 0,
      },
    };
    const getDashSpy = vi
      .spyOn(labopsApi, "getLabOpsDashboard")
      .mockRejectedValueOnce(
        new LabOpsClientError({
          code: "INTERNAL_SERVER_ERROR",
          message: "Transient dashboard timeout.",
          status: 503,
          request_id: "req_m47_err",
          timestamp: "2026-12-07T00:00:00Z",
          details: {},
          field_errors: {},
        })
      )
      .mockResolvedValueOnce(emptyResponse);

    renderWithAuth(<LabOpsDashboardPage />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Transient dashboard timeout/i);
    expect(alert).toHaveTextContent(/req_m47_err/);

    fireEvent.click(screen.getByRole("button", { name: /^Retry$/i }));
    await waitFor(() => expect(getDashSpy).toHaveBeenCalledTimes(2));
    expect(
      await screen.findByText(/No laboratory assets in your active scope yet/i)
    ).toBeInTheDocument();
    expect(screen.getByText("₹0.00")).toBeInTheDocument();
  });

  it("enforces analytics.dashboard.view permission gate with zero API calls and hides nav item", async () => {
    const fetchMock = stubOrgAndBellFetch();
    const getDashSpy = vi.spyOn(labopsApi, "getLabOpsDashboard");

    const restrictedAuth = buildAuth({
      roles: ["student_portal_user"],
      permissions: ["labops.bookings.request"],
    });

    const dashRender = renderWithAuth(<LabOpsDashboardPage />, restrictedAuth);
    expect(
      await screen.findByText(/Operational dashboard access required/i)
    ).toBeInTheDocument();
    expect(screen.getByRole("status")).toBeInTheDocument();
    expect(getDashSpy).not.toHaveBeenCalled();
    expect(fetchMock).not.toHaveBeenCalled();
    dashRender.unmount();

    const restrictedShell = renderWithAuth(
      <AppShell>
        <div>Child</div>
      </AppShell>,
      restrictedAuth
    );
    expect(
      screen.queryByRole("link", { name: /LabOps Dashboard/i })
    ).not.toBeInTheDocument();
    restrictedShell.unmount();

    const permittedShell = renderWithAuth(
      <AppShell>
        <div>Child</div>
      </AppShell>,
      buildAuth()
    );
    const navLink = screen.getByRole("link", { name: /LabOps Dashboard/i });
    expect(navLink).toHaveAttribute("href", "/labops/dashboard");
    expect(navLink).toHaveAttribute("aria-current", "page");
    permittedShell.unmount();
  });
});
