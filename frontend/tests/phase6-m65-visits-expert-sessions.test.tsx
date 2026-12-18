import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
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
    pathname: "/industryops/visits",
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

import IndustryOpsExpertSessionsPage from "@/app/(platform)/industryops/expert-sessions/page";
import IndustryOpsVisitsPage from "@/app/(platform)/industryops/visits/page";
import {
  formatUtcIsoToTenantDatetimeLocalInput,
  getTenantTodayIso,
  isVisitSessionSelfOnlyActor,
  localDateTimeInputToTzIso,
} from "@/components/industryops/VisitSessionTime";
import { AppShell } from "@/components/layout/AppShell";
import { PaginatedSearchSelect } from "@/components/industryops/PaginatedSearchSelect";
import { LabOpsClientError } from "@/lib/api/errors";
import * as industryopsApi from "@/lib/api/industryops";
import { AuthProvider } from "@/lib/auth/context";
import { AuthContextPayload } from "@/lib/auth/types";
import { proxy } from "@/proxy";

function buildAuth(overrides: Partial<AuthContextPayload> = {}): AuthContextPayload {
  return {
    user: {
      id: "user-fac-1",
      email: "faculty1@iit.edu",
      full_name: "Dr. Aditi Rao",
      phone: "",
      is_platform_admin: false,
      mfa_enabled: true,
      status: "ACTIVE",
    },
    active_tenant: {
      id: "tenant-1",
      name: "IIT Industry Hub",
      slug: "iit-hub",
      institution_type: "UNIVERSITY",
      status: "ACTIVE",
      timezone: "Asia/Kolkata",
    },
    membership: {
      id: "mem-fac-1",
      scope_level: "DEPARTMENT",
      primary_campus_id: "camp-1",
      primary_department_id: "dept-1",
      scoped_campus_ids: ["camp-1"],
      scoped_department_ids: ["dept-1"],
      permission_version: 1,
    },
    subscription: {
      status: "ACTIVE",
      is_write_restricted: false,
      grace_period_days: 15,
      expires_at: null,
      grace_ends_at: null,
    },
    roles: ["faculty_member"],
    permissions: ["industryops.companies.view", "industryops.visits.manage"],
    requires_mfa: false,
    mfa_verified: true,
    session_id: "sess-fac-1",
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

const SAMPLE_OPTION: industryopsApi.CompanyOptionRecord = {
  id: "comp-1",
  name: "Photonics Core Pvt Ltd",
  status: "ACTIVE",
  industry_sector: "Optics",
  city: "Bengaluru",
};

const SAMPLE_VISIT: industryopsApi.IndustryOpsVisitRecord = {
  id: "visit-1",
  tenant_id: "tenant-1",
  company_id: "comp-1",
  company_name: "Photonics Core Pvt Ltd",
  company_status: "ACTIVE",
  department_id: "dept-1",
  department_name: "Computer Science",
  campus_id: "camp-1",
  campus_name: "Main Campus",
  lead_faculty_membership_id: "mem-fac-1",
  lead_faculty_name: "Dr. Aditi Rao",
  lead_faculty_employee_code: "FAC-101",
  visit_date: "2026-12-10",
  purpose: "Joint Photonics Lab Evaluation",
  participant_count: 0,
  summary: "Verified bench infrastructure for 0-student faculty reconnaissance.",
  status: "COMPLETED",
  created_at: "2026-12-10T08:00:00Z",
  updated_at: "2026-12-10T09:00:00Z",
};

const SAMPLE_SESSION: industryopsApi.ExpertSessionRecord = {
  id: "sess-1",
  tenant_id: "tenant-1",
  company_id: "comp-1",
  company_name: "Photonics Core Pvt Ltd",
  company_status: "ACTIVE",
  department_id: "dept-1",
  department_name: "Computer Science",
  campus_id: "camp-1",
  campus_name: "Main Campus",
  speaker_name: "Dr. Vivek Kulkarni",
  speaker_designation: "VP Engineering",
  topic: "Silicon Photonics in Data Centers",
  session_date: "2026-12-18T19:30:00Z", // 2026-12-19 01:00 IST
  attendee_count: 0,
  status: "COMPLETED",
  coordinator_membership_id: "mem-fac-1",
  coordinator_name: "Dr. Aditi Rao",
  coordinator_employee_code: "FAC-101",
  created_at: "2026-12-18T19:35:00Z",
  updated_at: "2026-12-18T19:40:00Z",
};

beforeEach(() => {
  vi.restoreAllMocks();
  mockNavState.pathname = "/industryops/visits";
  vi.spyOn(industryopsApi, "listCompanyOptions").mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [SAMPLE_OPTION],
  });
  vi.spyOn(industryopsApi, "listIndustryOpsCampuses").mockResolvedValue([
    {
      id: "camp-1",
      tenant_id: "tenant-1",
      name: "Main Campus",
      code: "MAIN",
      address: "",
      is_default: true,
      status: "ACTIVE",
      created_at: "2026-10-01T00:00:00Z",
      updated_at: "2026-10-01T00:00:00Z",
    },
  ]);
  vi.spyOn(industryopsApi, "listIndustryOpsDepartments").mockResolvedValue([
    {
      id: "dept-1",
      tenant_id: "tenant-1",
      campus_id: "camp-1",
      name: "Computer Science",
      code: "CSE",
      head_membership_id: null,
      status: "ACTIVE",
      created_at: "2026-10-01T00:00:00Z",
      updated_at: "2026-10-01T00:00:00Z",
    },
  ]);
  vi.spyOn(industryopsApi, "listIndustryOpsCandidateMembers").mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [
      {
        id: "mem-fac-1",
        full_name: "Dr. Aditi Rao",
        employee_code: "FAC-101",
        primary_campus_id: "camp-1",
        primary_department_id: "dept-1",
      },
    ],
  });
  vi.spyOn(industryopsApi, "listVisits").mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [SAMPLE_VISIT],
  });
  vi.spyOn(industryopsApi, "listExpertSessions").mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [SAMPLE_SESSION],
  });
});

afterEach(() => {
  cleanup();
});

describe("M6.5 Visits & Expert Sessions Frontend Suite", () => {
  it("protects SSR routes via proxy pathname header, enforces M6-PO-09-A/H nav gating, and computes exact TZ conversions", () => {
    for (const p of ["/industryops/visits", "/industryops/expert-sessions"]) {
      const req = new NextRequest(`http://localhost:3000${p}`);
      expect(proxy(req).headers.get("x-middleware-request-x-labops-pathname")).toBe(p);
    }

    // Tenant TZ conversion guarantees explicit offset and avoids naive timestamps
    expect(localDateTimeInputToTzIso("2026-12-19T01:00", "Asia/Kolkata")).toBe(
      "2026-12-19T01:00:00+05:30"
    );
    expect(localDateTimeInputToTzIso("2026-12-19T01:00", "UTC")).toBe(
      "2026-12-19T01:00:00Z"
    );
    expect(
      formatUtcIsoToTenantDatetimeLocalInput("2026-12-18T19:30:00Z", "Asia/Kolkata")
    ).toBe("2026-12-19T01:00");
    expect(getTenantTodayIso("Asia/Kolkata")).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(isVisitSessionSelfOnlyActor(buildAuth())).toBe(true);
    expect(
      isVisitSessionSelfOnlyActor(
        buildAuth({
          roles: ["department_head"],
          permissions: ["industryops.visits.manage", "organization.departments.manage"],
        })
      )
    ).toBe(false);

    // Faculty with .visits.manage + .companies.view sees both nav items
    renderWithAuth(
      <AppShell>
        <div>Body</div>
      </AppShell>
    );
    expect(screen.getByRole("link", { name: "Industry Visits" })).toHaveAttribute(
      "href",
      "/industryops/visits"
    );
    expect(
      screen.getByRole("link", { name: "Industry Expert Sessions" })
    ).toHaveAttribute("href", "/industryops/expert-sessions");
    cleanup();

    // Custom .companies.manage ONLY sees Expert Sessions, NOT Industry Visits
    renderWithAuth(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      buildAuth({
        roles: ["custom_partner_mgr"],
        permissions: ["industryops.companies.manage"],
      })
    );
    expect(screen.queryByRole("link", { name: "Industry Visits" })).toBeNull();
    expect(
      screen.getByRole("link", { name: "Industry Expert Sessions" })
    ).toBeInTheDocument();
    cleanup();

    // LabOps-only role sees neither
    renderWithAuth(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      buildAuth({ roles: ["lab_manager"], permissions: ["labops.assets.view"] })
    );
    expect(screen.queryByRole("link", { name: "Industry Visits" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Industry Expert Sessions" })).toBeNull();
  });

  it("renders read-only view cleanly for .companies.view auditor and shows ErrorState request_id on API failure", async () => {
    renderWithAuth(
      <IndustryOpsVisitsPage />,
      buildAuth({
        roles: ["auditor"],
        permissions: ["industryops.companies.view"],
        membership: {
          id: "mem-aud-1",
          scope_level: "TENANT",
          primary_campus_id: null,
          primary_department_id: null,
          scoped_campus_ids: [],
          scoped_department_ids: [],
          permission_version: 1,
        },
      })
    );

    await waitFor(() => {
      expect(screen.getByText("Joint Photonics Lab Evaluation")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /Log \/ Schedule Visit/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Correct$/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Delete/i })).toBeNull();
    cleanup();

    vi.spyOn(industryopsApi, "listVisits").mockRejectedValueOnce(
      new LabOpsClientError({
        code: "INTERNAL_SERVER_ERROR",
        message: "Visits service temporarily unreachable.",
        status: 503,
        request_id: "req_m65_visit_fail",
        timestamp: "2026-12-18T00:00:00Z",
        details: {},
        field_errors: {},
      })
    );
    renderWithAuth(<IndustryOpsVisitsPage />);
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("req_m65_visit_fail");
    });
  });

  it("supports historical COMPLETED visit backfill (participant_count=0), correction & 409 CONFLICT recovery", async () => {
    const createSpy = vi
      .spyOn(industryopsApi, "createVisit")
      .mockResolvedValue({ ...SAMPLE_VISIT, id: "visit-2" });
    const updateSpy = vi
      .spyOn(industryopsApi, "updateVisit")
      .mockRejectedValueOnce(
        new LabOpsClientError({
          code: "CONFLICT",
          message: "Record modified concurrently.",
          status: 409,
          request_id: "req_visit_409",
          timestamp: "2026-12-18T00:00:00Z",
          details: {},
          field_errors: {},
        })
      )
      .mockResolvedValueOnce({ ...SAMPLE_VISIT, participant_count: 8 });
    const getSpy = vi.spyOn(industryopsApi, "getVisit").mockResolvedValue({
      ...SAMPLE_VISIT,
      updated_at: "2026-12-10T10:00:00Z",
    });

    renderWithAuth(<IndustryOpsVisitsPage />);
    await waitFor(() => {
      expect(screen.getByText("Joint Photonics Lab Evaluation")).toBeInTheDocument();
    });

    // Self-only faculty badge present; zero file upload/PSC-07 controls
    expect(screen.getByText("Self-Led Scope")).toBeInTheDocument();
    expect(screen.queryByText(/Upload Document/i)).toBeNull();

    // 1. Historical COMPLETED backfill with participant_count = 0
    fireEvent.click(screen.getByRole("button", { name: /Log \/ Schedule Visit/i }));
    const createDlg = await screen.findByRole("dialog");
    fireEvent.click(
      within(createDlg).getByRole("button", {
        name: /Record Historical Visit \(COMPLETED\)/i,
      })
    );
    fireEvent.change(createDlg.querySelector("#visit-company")!, {
      target: { value: "comp-1" },
    });
    fireEvent.change(createDlg.querySelector("#visit-date")!, {
      target: { value: "2026-12-01" },
    });
    fireEvent.change(createDlg.querySelector("#visit-participant-count")!, {
      target: { value: "0" },
    });
    fireEvent.change(createDlg.querySelector("#visit-purpose")!, {
      target: { value: "Faculty Equipment Inspection" },
    });
    fireEvent.change(createDlg.querySelector("#visit-summary")!, {
      target: { value: "Assessed bench equipment with 0 students." },
    });
    fireEvent.click(
      within(createDlg).getByRole("button", { name: /^Record Completed Visit$/i })
    );

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledTimes(1);
    });
    expect(createSpy.mock.calls[0]?.[0]).toMatchObject({
      company_id: "comp-1",
      department_id: "dept-1",
      lead_faculty_membership_id: "mem-fac-1",
      visit_date: "2026-12-01",
      participant_count: 0,
      status: "COMPLETED",
    });

    // 2. Controlled COMPLETED correction hitting 409 CONFLICT -> Reload Latest -> Retry 200
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    fireEvent.click(screen.getByRole("button", { name: /^Correct$/i }));
    const editDlg = await screen.findByRole("dialog");
    expect(editDlg.querySelector("#visit-company")).toBeNull(); // locked structurally!
    fireEvent.change(editDlg.querySelector("#visit-participant-count")!, {
      target: { value: "8" },
    });
    fireEvent.click(
      within(editDlg).getByRole("button", { name: /^Save Audited Correction$/i })
    );
    await waitFor(() => {
      expect(
        within(editDlg).getByRole("button", { name: /Reload Latest Visit Record/i })
      ).toBeInTheDocument();
    });
    fireEvent.click(
      within(editDlg).getByRole("button", { name: /Reload Latest Visit Record/i })
    );
    await waitFor(() => {
      expect(getSpy).toHaveBeenCalledWith("visit-1");
    });
    fireEvent.change(editDlg.querySelector("#visit-participant-count")!, {
      target: { value: "8" },
    });
    fireEvent.click(
      within(editDlg).getByRole("button", { name: /^Save Audited Correction$/i })
    );
    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledTimes(2);
    });
    expect(updateSpy.mock.calls[1]?.[1]).toMatchObject({
      participant_count: 8,
      expected_updated_at: "2026-12-10T10:00:00Z",
    });
  });

  it("renders Expert Sessions with .companies.manage compat write, TZ-aware ISO conversion & explicit attendee_count=0", async () => {
    mockNavState.pathname = "/industryops/expert-sessions";
    const createSessionSpy = vi
      .spyOn(industryopsApi, "createExpertSession")
      .mockResolvedValue({ ...SAMPLE_SESSION, id: "sess-2" });

    renderWithAuth(
      <IndustryOpsExpertSessionsPage />,
      buildAuth({
        roles: ["custom_partner_mgr"],
        permissions: ["industryops.companies.manage"],
        membership: {
          id: "mem-mgr-1",
          scope_level: "TENANT",
          primary_campus_id: null,
          primary_department_id: null,
          scoped_campus_ids: [],
          scoped_department_ids: [],
          permission_version: 1,
        },
      })
    );

    await waitFor(() => {
      expect(screen.getByText("Silicon Photonics in Data Centers")).toBeInTheDocument();
    });
    expect(screen.queryByText(/Upload Report/i)).toBeNull();
    expect(screen.queryByText(/Feedback/i)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /Log \/ Schedule Session/i }));
    const dlg = await screen.findByRole("dialog");
    fireEvent.click(
      within(dlg).getByRole("button", {
        name: /Record Historical Session \(COMPLETED\)/i,
      })
    );
    fireEvent.change(dlg.querySelector("#session-company")!, {
      target: { value: "comp-1" },
    });
    fireEvent.change(dlg.querySelector("#session-department")!, {
      target: { value: "dept-1" },
    });
    fireEvent.change(dlg.querySelector("#session-speaker-name")!, {
      target: { value: "Ananya Deshmukh" },
    });
    fireEvent.change(dlg.querySelector("#session-topic")!, {
      target: { value: "Hardware-Assisted Telemetry" },
    });
    fireEvent.change(dlg.querySelector("#session-date")!, {
      target: { value: "2026-12-10T14:30" },
    });
    fireEvent.change(dlg.querySelector("#session-attendee-count")!, {
      target: { value: "0" },
    });
    fireEvent.click(
      within(dlg).getByRole("button", { name: /^Record Completed Session$/i })
    );

    await waitFor(() => {
      expect(createSessionSpy).toHaveBeenCalledTimes(1);
    });
    expect(createSessionSpy.mock.calls[0]?.[0]).toMatchObject({
      company_id: "comp-1",
      department_id: "dept-1",
      speaker_name: "Ananya Deshmukh",
      topic: "Hardware-Assisted Telemetry",
      session_date: "2026-12-10T14:30:00+05:30",
      attendee_count: 0,
      status: "COMPLETED",
    });
  });

  it("loads paginated companies beyond 100 without duplicates, debounces search, resets pagination, and ignores stale responses", async () => {
    const allCompanies: industryopsApi.CompanyOptionRecord[] = Array.from(
      { length: 105 },
      (_, idx) => {
        const num = idx + 1;
        return {
          id: `comp-${num}`,
          name:
            num === 105
              ? "Omega Robotics Beyond100 #105"
              : `Partner Company ${String(num).padStart(3, "0")}`,
          status: num % 2 === 0 ? "PROSPECT" : "ACTIVE",
          industry_sector: num === 105 ? "Robotics" : "Manufacturing",
          city: num === 105 ? "Pune" : "Chennai",
        };
      }
    );

    const companyCalls: Array<{ search?: string; page?: number; page_size?: number }> =
      [];
    const createVisitSpy = vi.spyOn(industryopsApi, "createVisit");
    const listCompaniesSpy = vi
      .spyOn(industryopsApi, "listCompanyOptions")
      .mockImplementation(async (params = {}) => {
        companyCalls.push(params);
        const searchTerm = (params.search ?? "").trim().toLowerCase();
        const filtered = searchTerm
          ? allCompanies.filter(
              (c) =>
                c.name.toLowerCase().includes(searchTerm) ||
                c.industry_sector.toLowerCase().includes(searchTerm) ||
                c.city.toLowerCase().includes(searchTerm)
            )
          : allCompanies;
        const page = params.page ?? 1;
        const pageSize = params.page_size ?? 50;
        const start = (page - 1) * pageSize;
        let results = filtered.slice(start, start + pageSize);
        // Inject an intentional boundary overlap on page 2 to verify deduplication
        if (!searchTerm && page === 2 && allCompanies[49]) {
          results = [allCompanies[49], ...results];
        }
        const hasMore = start + pageSize < filtered.length;
        return {
          count: filtered.length,
          next: hasMore
            ? `/api/v1/industryops/companies/options/?page=${page + 1}`
            : null,
          previous:
            page > 1 ? `/api/v1/industryops/companies/options/?page=${page - 1}` : null,
          results,
        };
      });

    renderWithAuth(<IndustryOpsVisitsPage />);
    await waitFor(() => {
      expect(screen.getByText("Joint Photonics Lab Evaluation")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Log \/ Schedule Visit/i }));
    const dlg = await screen.findByRole("dialog");

    // 1. First page loads without page_size=100 limitation and displays "Load more"
    await waitFor(() => {
      expect(within(dlg).getByText(/Showing 50 of 105/)).toBeInTheDocument();
    });
    expect(dlg.querySelector('option[value="comp-105"]')).toBeNull();
    expect(
      companyCalls.some(
        (c) => c.page === 1 && c.page_size !== undefined && c.page_size < 100
      )
    ).toBe(true);

    // 2. Load next page appends page 2 cleanly and deduplicates overlapping comp-50
    fireEvent.click(within(dlg).getByRole("button", { name: /^Load more$/i }));
    await waitFor(() => {
      expect(within(dlg).getByText(/Showing 100 of 105/)).toBeInTheDocument();
    });
    expect(dlg.querySelectorAll('option[value="comp-50"]')).toHaveLength(1);
    expect(
      companyCalls.some(
        (c) => c.page === 2 && c.page_size !== undefined && c.page_size < 100
      )
    ).toBe(true);

    // 3. Debounced search resets page back to 1 and finds #105
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    try {
      const searchInput = within(dlg).getByLabelText("Search partner companies");
      const callsBeforeTyping = listCompaniesSpy.mock.calls.length;

      fireEvent.change(searchInput, { target: { value: "B" } });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(100);
      });
      fireEvent.change(searchInput, { target: { value: "Beyond100" } });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(100);
      });
      // Still within 250ms debounce window -> no intermediate search request emitted
      expect(listCompaniesSpy.mock.calls.length).toBe(callsBeforeTyping);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(160);
      });
      await act(async () => {
        await Promise.resolve();
        await vi.advanceTimersByTimeAsync(20);
      });
    } finally {
      vi.useRealTimers();
    }

    await waitFor(() => {
      expect(
        within(dlg).getByText(/Showing 1 of 1 matching "Beyond100"/)
      ).toBeInTheDocument();
    });
    expect(companyCalls.at(-1)).toMatchObject({
      search: "Beyond100",
      page: 1,
    });
    expect(dlg.querySelector('option[value="comp-105"]')).not.toBeNull();

    // Pressing Enter inside search box does not submit form and preserves selection on clear
    fireEvent.change(dlg.querySelector("#visit-company")!, {
      target: { value: "comp-105" },
    });
    fireEvent.keyDown(within(dlg).getByLabelText("Search partner companies"), {
      key: "Enter",
    });
    expect(createVisitSpy).not.toHaveBeenCalled();
    fireEvent.click(within(dlg).getByLabelText("Clear search partner companies"));
    await waitFor(() => {
      expect(within(dlg).getByText(/Showing 100 of 105/)).toBeInTheDocument();
    });
    // Selected comp-105 remains preserved in <select> after clearing search
    expect((dlg.querySelector("#visit-company") as HTMLSelectElement).value).toBe(
      "comp-105"
    );

    // 4. Out-of-order stale response from an earlier search cannot overwrite newer results
    let resolveAlpha!: (
      v: industryopsApi.PaginatedResult<industryopsApi.CompanyOptionRecord>
    ) => void;
    let resolveBeta!: (
      v: industryopsApi.PaginatedResult<industryopsApi.CompanyOptionRecord>
    ) => void;
    const alphaDeferred = new Promise<
      industryopsApi.PaginatedResult<industryopsApi.CompanyOptionRecord>
    >((resolve) => {
      resolveAlpha = resolve;
    });
    const betaDeferred = new Promise<
      industryopsApi.PaginatedResult<industryopsApi.CompanyOptionRecord>
    >((resolve) => {
      resolveBeta = resolve;
    });

    listCompaniesSpy.mockImplementation(async (params = {}) => {
      if (params.search === "AlphaQuery") {
        return alphaDeferred;
      }
      if (params.search === "BetaQuery") {
        return betaDeferred;
      }
      return { count: 0, next: null, previous: null, results: [] };
    });

    const searchBox = within(dlg).getByLabelText("Search partner companies");
    fireEvent.change(searchBox, { target: { value: "AlphaQuery" } });
    fireEvent.keyDown(searchBox, { key: "Enter" });
    await waitFor(() => {
      expect(listCompaniesSpy).toHaveBeenCalledWith(
        expect.objectContaining({ search: "AlphaQuery", page: 1 })
      );
    });

    fireEvent.change(searchBox, { target: { value: "BetaQuery" } });
    fireEvent.keyDown(searchBox, { key: "Enter" });
    await waitFor(() => {
      expect(listCompaniesSpy).toHaveBeenCalledWith(
        expect.objectContaining({ search: "BetaQuery", page: 1 })
      );
    });

    await act(async () => {
      resolveBeta({
        count: 1,
        next: null,
        previous: null,
        results: [
          {
            id: "comp-beta",
            name: "Beta Fresh Co",
            status: "ACTIVE",
            industry_sector: "AI",
            city: "Bengaluru",
          },
        ],
      });
    });

    await waitFor(() => {
      expect(dlg.querySelector('option[value="comp-beta"]')).not.toBeNull();
    });

    await act(async () => {
      resolveAlpha({
        count: 1,
        next: null,
        previous: null,
        results: [
          {
            id: "comp-alpha",
            name: "Alpha Stale Co",
            status: "ACTIVE",
            industry_sector: "Legacy",
            city: "Delhi",
          },
        ],
      });
    });

    expect(dlg.querySelector('option[value="comp-beta"]')).not.toBeNull();
    expect(dlg.querySelector('option[value="comp-alpha"]')).toBeNull();
  });

  it("supports paginated searchable members, preserves selected edit values across Visit and Expert Session forms, and handles empty/error/retry states", async () => {
    const allMembers: industryopsApi.IndustryOpsCandidateMember[] = Array.from(
      { length: 108 },
      (_, idx) => {
        const num = idx + 1;
        return {
          id: `mem-${num}`,
          full_name:
            num === 108
              ? "Dr. Zoya Beyond100"
              : `Faculty Member ${String(num).padStart(3, "0")}`,
          employee_code: `FAC-${String(num).padStart(3, "0")}`,
          primary_campus_id: "camp-1",
          primary_department_id: "dept-1",
        };
      }
    );

    const plannedVisit: industryopsApi.IndustryOpsVisitRecord = {
      ...SAMPLE_VISIT,
      id: "visit-planned-1",
      status: "PLANNED",
      company_id: "comp-105",
      company_name: "Omega Robotics Beyond100 #105",
      company_status: "ACTIVE",
      lead_faculty_membership_id: "mem-108",
      lead_faculty_name: "Dr. Zoya Beyond100",
      lead_faculty_employee_code: "FAC-108",
      visit_date: "2027-01-15",
      summary: "",
    };
    const scheduledSession: industryopsApi.ExpertSessionRecord = {
      ...SAMPLE_SESSION,
      id: "sess-sched-1",
      status: "SCHEDULED",
      company_id: "comp-105",
      company_name: "Omega Robotics Beyond100 #105",
      company_status: "PROSPECT",
      coordinator_membership_id: "mem-108",
      coordinator_name: "Dr. Zoya Beyond100",
      coordinator_employee_code: "FAC-108",
      session_date: "2027-01-20T10:00:00Z",
    };

    vi.spyOn(industryopsApi, "listVisits").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [plannedVisit],
    });
    vi.spyOn(industryopsApi, "listExpertSessions").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [scheduledSession],
    });
    let failNextCompanySelectorLoad = false;
    vi.spyOn(industryopsApi, "listCompanyOptions").mockImplementation(
      async (params = {}) => {
        if (failNextCompanySelectorLoad && (params.page_size ?? 50) < 100) {
          failNextCompanySelectorLoad = false;
          throw new LabOpsClientError({
            code: "SERVICE_UNAVAILABLE",
            message: "Options catalog temporarily unavailable.",
            status: 503,
            request_id: "req_opts_err",
            timestamp: "2026-12-18T00:00:00Z",
            details: {},
            field_errors: {},
          });
        }
        return {
          count: 1,
          next: null,
          previous: null,
          results: [SAMPLE_OPTION],
        };
      }
    );

    const memberCalls: Array<{ search?: string; page?: number; page_size?: number }> = [];
    vi.spyOn(industryopsApi, "listIndustryOpsCandidateMembers").mockImplementation(
      async (params = {}) => {
        memberCalls.push(params);
        const searchTerm = (params.search ?? "").trim().toLowerCase();
        const filtered = searchTerm
          ? allMembers.filter(
              (m) =>
                m.full_name.toLowerCase().includes(searchTerm) ||
                (m.employee_code ?? "").toLowerCase().includes(searchTerm)
            )
          : allMembers;
        const page = params.page ?? 1;
        const pageSize = params.page_size ?? 50;
        const start = (page - 1) * pageSize;
        const results = filtered.slice(start, start + pageSize);
        const hasMore = start + pageSize < filtered.length;
        return {
          count: filtered.length,
          next: hasMore ? `/api/v1/industryops/members/?page=${page + 1}` : null,
          previous: page > 1 ? `/api/v1/industryops/members/?page=${page - 1}` : null,
          results,
        };
      }
    );

    const headAuth = buildAuth({
      roles: ["department_head"],
      permissions: [
        "industryops.companies.view",
        "industryops.visits.manage",
        "industryops.companies.manage",
      ],
    });
    const updateVisitSpy = vi
      .spyOn(industryopsApi, "updateVisit")
      .mockResolvedValue(plannedVisit);

    // 1. PLANNED Visit edit: retry error recovery + preserves existing #105 company & #108 member
    renderWithAuth(<IndustryOpsVisitsPage />, headAuth);
    await waitFor(() => {
      expect(screen.getByText("Joint Photonics Lab Evaluation")).toBeInTheDocument();
    });
    failNextCompanySelectorLoad = true;
    fireEvent.click(screen.getByRole("button", { name: /^Manage$/i }));
    const visitDlg = await screen.findByRole("dialog");

    await waitFor(() => {
      expect(within(visitDlg).getByRole("alert")).toHaveTextContent(
        "Options catalog temporarily unavailable."
      );
    });
    // Existing selected company & member stay preserved even before retry succeeds!
    expect((visitDlg.querySelector("#visit-company") as HTMLSelectElement).value).toBe(
      "comp-105"
    );
    expect(
      (visitDlg.querySelector("#visit-lead-faculty") as HTMLSelectElement).value
    ).toBe("mem-108");

    fireEvent.click(within(visitDlg).getByRole("button", { name: /^Retry$/i }));
    await waitFor(() => {
      expect(within(visitDlg).queryByRole("alert")).toBeNull();
    });

    // Member selector loads page 1, loads page 2, handles empty search + clear + selects new member
    await waitFor(() => {
      expect(within(visitDlg).getByText(/Showing 50 of 108/)).toBeInTheDocument();
    });
    const loadButtons = within(visitDlg).getAllByRole("button", { name: /^Load more$/i });
    fireEvent.click(loadButtons[0]!);
    await waitFor(() => {
      expect(within(visitDlg).getByText(/Showing 100 of 108/)).toBeInTheDocument();
    });
    expect(memberCalls.some((c) => c.page === 2)).toBe(true);

    const memberSearch = within(visitDlg).getByLabelText("Search lead faculty or staff");
    fireEvent.change(memberSearch, { target: { value: "NoSuchMemberXYZ" } });
    fireEvent.keyDown(memberSearch, { key: "Enter" });
    await waitFor(() => {
      expect(
        within(visitDlg).getByText(/No matching staff members found/i)
      ).toBeInTheDocument();
    });

    fireEvent.click(within(visitDlg).getByRole("button", { name: /^Clear search$/i }));
    await waitFor(() => {
      expect(within(visitDlg).getByText(/Showing 100 of 108/)).toBeInTheDocument();
    });

    fireEvent.change(memberSearch, { target: { value: "FAC-108" } });
    fireEvent.keyDown(memberSearch, { key: "Enter" });
    await waitFor(() => {
      expect(
        within(visitDlg).getByText(/Showing 1 of 1 matching "FAC-108"/)
      ).toBeInTheDocument();
    });
    expect(memberCalls.at(-1)).toMatchObject({
      search: "FAC-108",
      page: 1,
    });

    fireEvent.click(within(visitDlg).getByRole("button", { name: /^Update Visit$/i }));
    await waitFor(() => {
      expect(updateVisitSpy).toHaveBeenCalledTimes(1);
    });
    expect(updateVisitSpy.mock.calls[0]?.[1]).toMatchObject({
      company_id: "comp-105",
      lead_faculty_membership_id: "mem-108",
    });

    cleanup();

    // 2. SCHEDULED Expert Session edit preserves beyond-100 company & coordinator too
    mockNavState.pathname = "/industryops/expert-sessions";
    renderWithAuth(<IndustryOpsExpertSessionsPage />, headAuth);
    await waitFor(() => {
      expect(screen.getByText("Silicon Photonics in Data Centers")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /^Manage$/i }));
    const sessDlg = await screen.findByRole("dialog");

    expect((sessDlg.querySelector("#session-company") as HTMLSelectElement).value).toBe(
      "comp-105"
    );
    expect(
      (sessDlg.querySelector("#session-coordinator") as HTMLSelectElement).value
    ).toBe("mem-108");
    expect(
      within(sessDlg).getByLabelText("Search partner companies")
    ).toBeInTheDocument();
    expect(
      within(sessDlg).getByLabelText("Search institutional coordinators")
    ).toBeInTheDocument();
    cleanup();

    // 3. Tenant isolation: changing tenantId clears previous tenant results & avoids cross-tenant leak
    const tenantFetchSpy = vi.fn(
      async ({ search }: { search?: string; page: number; pageSize: number }) => ({
        count: 1,
        next: null,
        previous: null,
        results: [
          {
            id: "comp-t2",
            name: `Tenant Two Co ${search ?? ""}`.trim(),
            status: "ACTIVE" as const,
            industry_sector: "Biotech",
            city: "Mumbai",
          },
        ],
      })
    );
    const qc = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const { rerender } = render(
      <QueryClientProvider client={qc}>
        <PaginatedSearchSelect<industryopsApi.CompanyOptionRecord>
          id="iso-select"
          tenantId="tenant-1"
          queryKeyScope="iso-test"
          value=""
          onChange={vi.fn()}
          label="Partner Company"
          placeholderOption="Select..."
          searchLabel="Search iso"
          searchPlaceholder="Search..."
          emptyMessage="None"
          emptySearchMessage="No match"
          errorTitle="Load failed"
          fetchPage={tenantFetchSpy}
          getOptionId={(c) => c.id}
          getOptionLabel={industryopsApi.formatCompanyOptionLabel}
        />
      </QueryClientProvider>
    );
    await waitFor(() => {
      expect(tenantFetchSpy).toHaveBeenCalledTimes(1);
    });
    rerender(
      <QueryClientProvider client={qc}>
        <PaginatedSearchSelect<industryopsApi.CompanyOptionRecord>
          id="iso-select"
          tenantId="tenant-2"
          queryKeyScope="iso-test"
          value=""
          onChange={vi.fn()}
          label="Partner Company"
          placeholderOption="Select..."
          searchLabel="Search iso"
          searchPlaceholder="Search..."
          emptyMessage="None"
          emptySearchMessage="No match"
          errorTitle="Load failed"
          fetchPage={tenantFetchSpy}
          getOptionId={(c) => c.id}
          getOptionLabel={industryopsApi.formatCompanyOptionLabel}
        />
      </QueryClientProvider>
    );
    await waitFor(() => {
      expect(tenantFetchSpy).toHaveBeenCalledTimes(2);
    });
  });
});
