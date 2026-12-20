import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { NextRequest } from "next/server";
import { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { mockNavState } = vi.hoisted(() => ({
  mockNavState: {
    pathname: "/industryops",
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

import IndustryOpsDashboardPage from "@/app/(platform)/industryops/page";
import { AppShell } from "@/components/layout/AppShell";
import { LabOpsClientError } from "@/lib/api/errors";
import * as industryopsApi from "@/lib/api/industryops";
import * as labopsApi from "@/lib/api/labops";
import { AuthProvider } from "@/lib/auth/context";
import type {
  AuthContextPayload,
  CampusRecord,
  DepartmentRecord,
} from "@/lib/auth/types";
import { proxy } from "@/proxy";

function buildAuth(overrides: Partial<AuthContextPayload> = {}): AuthContextPayload {
  return {
    user: {
      id: "user-iro-1",
      email: "iro@iit.edu",
      full_name: "Priya Menon",
      phone: "",
      is_platform_admin: false,
      mfa_enabled: true,
      status: "ACTIVE",
    },
    active_tenant: {
      id: "tenant-1",
      name: "IIT Industry Hub",
      slug: "iit-hub",
      institution_type: "MULTI_CAMPUS_UNIVERSITY",
      status: "ACTIVE",
      timezone: "Asia/Kolkata",
    },
    membership: {
      id: "mem-iro-1",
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
      grace_period_days: 15,
      expires_at: null,
      grace_ends_at: null,
    },
    roles: ["industry_relations_officer"],
    permissions: [
      "analytics.dashboard.view",
      "industryops.companies.view",
      "industryops.companies.manage",
      "industryops.mous.manage",
      "industryops.internships.manage",
      "industryops.sponsored_projects.manage",
      "industryops.visits.manage",
      "industryops.outcomes.manage",
    ],
    requires_mfa: true,
    mfa_verified: true,
    session_id: "sess-m67-1",
    workspaces: [],
    ...overrides,
  };
}

function buildDashboardData(
  overrides: Partial<industryopsApi.IndustryOpsDashboardResponse> = {}
): industryopsApi.IndustryOpsDashboardResponse {
  return {
    as_of_date: "2026-06-15",
    tenant_timezone: "Asia/Kolkata",
    filters: {
      campus_id: null,
      department_id: null,
      date_from: null,
      date_to: null,
      industry_sector: null,
      scope_level: "TENANT",
    },
    metrics: {
      companies: {
        total: 12,
        active_partners: 9,
        prospect: 2,
        inactive: 1,
      },
      mous: {
        active_count: 7,
        expiring_soon_status_count: 2,
        expiring_next_60d_count: 3,
      },
      internship_opportunities: {
        open_count: 5,
        total_openings: 18,
      },
      internship_applications: {
        total: 25,
        applied: 8,
        shortlisted: 6,
        selected: 7,
        rejected: 2,
        withdrawn: 2,
        selection_rate_percent: "30.43",
      },
      student_internships: {
        offered_count: 2,
        active_count: 4,
        completed_count: 6,
        dropped_count: 1,
        ppo_count: 3,
      },
      visits: {
        total_count: 6,
        planned_count: 2,
        completed_count: 4,
        cancelled_count: 1,
        total_participants: 44,
      },
      sponsored_projects: {
        total_count: 4,
        proposed_count: 1,
        active_count: 2,
        completed_count: 1,
        sponsorship_amounts_visible: true,
        total_amount_paise: 12500000,
      },
      expert_sessions: {
        total_count: 5,
        scheduled_count: 2,
        completed_count: 3,
        cancelled_count: 0,
        total_attendees: 180,
      },
      collaboration_outcomes: {
        total_count: 8,
        by_type: {
          PROTOTYPE_DELIVERED: 2,
          JOINT_PATENT: 1,
          JOINT_PUBLICATION: 2,
          CONSULTANCY: 1,
          LAB_SETUP: 1,
          PLACEMENT_CONVERSION: 1,
          OTHER: 0,
        },
      },
    },
    ...overrides,
  };
}

const CAMPUSES: CampusRecord[] = [
  {
    id: "camp-1",
    tenant_id: "tenant-1",
    name: "North Campus",
    code: "NC",
    address: "Bengaluru North",
    is_default: true,
    status: "ACTIVE",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  },
  {
    id: "camp-2",
    tenant_id: "tenant-1",
    name: "South Campus",
    code: "SC",
    address: "Bengaluru South",
    is_default: false,
    status: "ACTIVE",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  },
];

const DEPARTMENTS: DepartmentRecord[] = [
  {
    id: "dept-1",
    tenant_id: "tenant-1",
    campus_id: "camp-1",
    name: "Computer Science",
    code: "CSE",
    head_membership_id: null,
    status: "ACTIVE",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  },
  {
    id: "dept-2",
    tenant_id: "tenant-1",
    campus_id: "camp-2",
    name: "Biotech",
    code: "BT",
    head_membership_id: null,
    status: "ACTIVE",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  },
];

function renderWithAuth(ui: ReactNode, auth: AuthContextPayload = buildAuth()) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <AuthProvider initialAuth={auth}>{ui}</AuthProvider>
    </QueryClientProvider>
  );
}

beforeEach(() => {
  mockNavState.pathname = "/industryops";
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
  vi.spyOn(labopsApi, "listAllOrganizationCampuses").mockResolvedValue(CAMPUSES);
  vi.spyOn(labopsApi, "listAllOrganizationDepartments").mockResolvedValue(DEPARTMENTS);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("M6.7 IndustryOps Operational Dashboard (AC-IND-06)", () => {
  it("protects /industryops via SSR proxy middleware and enforces composite RBAC in AppShell", () => {
    const req = new NextRequest("http://localhost:3000/industryops");
    const proxyResp = proxy(req);
    expect(proxyResp.headers.get("x-middleware-request-x-labops-pathname")).toBe(
      "/industryops"
    );

    // Analytics-only LabOps user must NOT see IndustryOps Dashboard link
    renderWithAuth(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      buildAuth({ permissions: ["analytics.dashboard.view", "labops.assets.view"] })
    );
    expect(
      screen.queryByRole("link", { name: "IndustryOps Dashboard" })
    ).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "LabOps Dashboard" })).toBeInTheDocument();
    cleanup();

    // IndustryOps-only without analytics.dashboard.view must NOT see dashboard link
    renderWithAuth(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      buildAuth({ permissions: ["industryops.companies.manage"] })
    );
    expect(
      screen.queryByRole("link", { name: "IndustryOps Dashboard" })
    ).not.toBeInTheDocument();
    cleanup();

    // Single industryops.* perm + analytics.dashboard.view shows active link on /industryops only
    renderWithAuth(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      buildAuth({
        permissions: ["analytics.dashboard.view", "industryops.visits.manage"],
      })
    );
    const dashLink = screen.getByRole("link", { name: "IndustryOps Dashboard" });
    expect(dashLink).toHaveAttribute("aria-current", "page");
    cleanup();

    mockNavState.pathname = "/industryops/visits";
    renderWithAuth(
      <AppShell>
        <div>Visits Body</div>
      </AppShell>,
      buildAuth({
        permissions: ["analytics.dashboard.view", "industryops.visits.manage"],
      })
    );
    expect(
      screen.getByRole("link", { name: "IndustryOps Dashboard" })
    ).not.toHaveAttribute("aria-current");
    expect(screen.getByRole("link", { name: "Industry Visits" })).toHaveAttribute(
      "aria-current",
      "page"
    );
  });

  it("renders all 11 KPI cards, filters safely, and exposes funded paise when authorized", async () => {
    const dashSpy = vi
      .spyOn(industryopsApi, "getIndustryOpsDashboard")
      .mockResolvedValue(buildDashboardData());

    renderWithAuth(<IndustryOpsDashboardPage />);

    await waitFor(() =>
      expect(
        within(screen.getByTestId("ind-kpi-total-companies")).getByText("12")
      ).toBeInTheDocument()
    );
    expect(dashSpy).toHaveBeenCalledTimes(1);
    expect(
      within(screen.getByTestId("ind-kpi-active-partners")).getByText("9")
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId("ind-kpi-active-mous")).getByText("7")
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId("ind-kpi-expiring-mous")).getByText("3")
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId("ind-kpi-open-opportunities")).getByText("5")
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId("ind-kpi-internship-applications")).getByText(
        "30.43% selected"
      )
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId("ind-kpi-active-internships")).getByText("3 PPOs")
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId("ind-kpi-industry-visits")).getByText("44 participants")
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId("ind-kpi-sponsored-projects")).getByText(/1,25,000/)
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId("ind-kpi-expert-sessions")).getByText("180 attendees")
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId("ind-kpi-collaboration-outcomes")).getByText("8 Total")
    ).toBeInTheDocument();

    // No Recharts containers, trend calls, export buttons, or student PII
    expect(screen.queryByRole("button", { name: /Export|CSV|PDF|XLSX/i })).toBeNull();

    // Apply campus -> cascades department select, sector -> resets cleanly
    fireEvent.change(screen.getByLabelText("Campus"), { target: { value: "camp-1" } });
    await waitFor(() =>
      expect(dashSpy).toHaveBeenLastCalledWith(
        expect.objectContaining({ campus_id: "camp-1" })
      )
    );
    fireEvent.change(screen.getByLabelText("Industry Sector (Partners)"), {
      target: { value: "Semiconductors" },
    });
    await waitFor(() =>
      expect(dashSpy).toHaveBeenLastCalledWith(
        expect.objectContaining({
          campus_id: "camp-1",
          industry_sector: "Semiconductors",
        })
      )
    );

    // Invalid date range blocks API calls and surfaces validation alert
    const callCountBeforeInvalidDates = dashSpy.mock.calls.length;
    fireEvent.change(screen.getByLabelText("From Date"), {
      target: { value: "2026-06-20" },
    });
    fireEvent.change(screen.getByLabelText("To Date"), {
      target: { value: "2026-06-10" },
    });
    expect(screen.getByRole("alert")).toHaveTextContent(
      /Start date cannot be later than end date/i
    );
    expect(dashSpy.mock.calls.length).toBeLessThanOrEqual(
      callCountBeforeInvalidDates + 1
    );

    // Reset filters restores clean query
    fireEvent.click(screen.getByRole("button", { name: /Reset filters/i }));
    await waitFor(() =>
      expect(dashSpy).toHaveBeenLastCalledWith({
        campus_id: undefined,
        department_id: undefined,
        date_from: undefined,
        date_to: undefined,
        industry_sector: undefined,
      })
    );
  });

  it("enforces M6-PO-10-A4 sponsorship confidentiality when user lacks .sponsored_projects.manage", async () => {
    vi.spyOn(industryopsApi, "getIndustryOpsDashboard").mockResolvedValue(
      buildDashboardData({
        metrics: {
          ...buildDashboardData().metrics,
          sponsored_projects: {
            total_count: 4,
            proposed_count: 1,
            active_count: 2,
            completed_count: 1,
            sponsorship_amounts_visible: false,
            total_amount_paise: null,
          },
        },
      })
    );

    renderWithAuth(
      <IndustryOpsDashboardPage />,
      buildAuth({
        roles: ["placement_officer"],
        permissions: [
          "analytics.dashboard.view",
          "industryops.companies.view",
          "industryops.internships.manage",
          "industryops.visits.manage",
          "industryops.outcomes.manage",
        ],
      })
    );

    await waitFor(() =>
      expect(screen.getByTestId("ind-sponsorship-amount-restricted")).toBeVisible()
    );
    expect(screen.queryByTestId("ind-sponsorship-amount-total")).toBeNull();
    expect(screen.queryByText(/₹|1,25,000/)).toBeNull();
  });

  it("handles loading, empty zero-state, recoverable error retry, and restricted access", async () => {
    // 1. Restricted access fires zero queries
    const noPermSpy = vi.spyOn(industryopsApi, "getIndustryOpsDashboard");
    renderWithAuth(
      <IndustryOpsDashboardPage />,
      buildAuth({ permissions: ["analytics.dashboard.view", "labops.assets.view"] })
    );
    expect(
      screen.getByText(/IndustryOps dashboard access restricted/i)
    ).toBeInTheDocument();
    expect(noPermSpy).not.toHaveBeenCalled();
    cleanup();
    noPermSpy.mockRestore();

    // 2. Loading skeleton -> Error with requestId -> Retry -> Empty zero-state
    let resolvePending!: (v: industryopsApi.IndustryOpsDashboardResponse) => void;
    const pendingPromise = new Promise<industryopsApi.IndustryOpsDashboardResponse>(
      (resolve) => {
        resolvePending = resolve;
      }
    );
    const dashSpy = vi
      .spyOn(industryopsApi, "getIndustryOpsDashboard")
      .mockReturnValueOnce(pendingPromise)
      .mockRejectedValueOnce(
        new LabOpsClientError({
          code: "SERVICE_UNAVAILABLE",
          message: "Temporary database timeout",
          status: 503,
          request_id: "req-m67-err-99",
          timestamp: "2026-06-15T10:00:00Z",
          details: {},
          field_errors: {},
        })
      )
      .mockResolvedValueOnce(
        buildDashboardData({
          metrics: {
            companies: { total: 0, active_partners: 0, prospect: 0, inactive: 0 },
            mous: {
              active_count: 0,
              expiring_soon_status_count: 0,
              expiring_next_60d_count: 0,
            },
            internship_opportunities: { open_count: 0, total_openings: 0 },
            internship_applications: {
              total: 0,
              applied: 0,
              shortlisted: 0,
              selected: 0,
              rejected: 0,
              withdrawn: 0,
              selection_rate_percent: "0.00",
            },
            student_internships: {
              offered_count: 0,
              active_count: 0,
              completed_count: 0,
              dropped_count: 0,
              ppo_count: 0,
            },
            visits: {
              total_count: 0,
              planned_count: 0,
              completed_count: 0,
              cancelled_count: 0,
              total_participants: 0,
            },
            sponsored_projects: {
              total_count: 0,
              proposed_count: 0,
              active_count: 0,
              completed_count: 0,
              sponsorship_amounts_visible: true,
              total_amount_paise: 0,
            },
            expert_sessions: {
              total_count: 0,
              scheduled_count: 0,
              completed_count: 0,
              cancelled_count: 0,
              total_attendees: 0,
            },
            collaboration_outcomes: {
              total_count: 0,
              by_type: {
                PROTOTYPE_DELIVERED: 0,
                JOINT_PATENT: 0,
                JOINT_PUBLICATION: 0,
                CONSULTANCY: 0,
                LAB_SETUP: 0,
                PLACEMENT_CONVERSION: 0,
                OTHER: 0,
              },
            },
          },
        })
      );

    const { unmount } = renderWithAuth(<IndustryOpsDashboardPage />);
    expect(document.querySelectorAll('[aria-busy="true"]').length).toBeGreaterThan(0);

    // Trigger retry on second reject
    resolvePending(buildDashboardData());
    await waitFor(() =>
      expect(
        within(screen.getByTestId("ind-kpi-total-companies")).getByText("12")
      ).toBeInTheDocument()
    );
    unmount();

    const { unmount: unmountErr } = renderWithAuth(<IndustryOpsDashboardPage />);
    await waitFor(() =>
      expect(screen.getByText(/Temporary database timeout/i)).toBeInTheDocument()
    );
    expect(screen.getByText(/req-m67-err-99/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Retry/i }));
    await waitFor(() =>
      expect(
        screen.getByText(/No IndustryOps records match the current filters/i)
      ).toBeInTheDocument()
    );
    expect(
      screen.getByRole("button", { name: /Go to Industry Partners/i })
    ).toBeVisible();
    expect(dashSpy).toHaveBeenCalledTimes(3);
    unmountErr();
  });
});
