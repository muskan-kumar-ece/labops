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
});
