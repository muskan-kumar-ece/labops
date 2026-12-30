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
    pathname: "/industryops/sponsored-projects",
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

import IndustryOpsCollaborationOutcomesPage from "@/app/(platform)/industryops/outcomes/page";
import CollaborationOutcomeDetailPage from "@/app/(platform)/industryops/outcomes/[id]/page";
import IndustryOpsSponsoredProjectsPage from "@/app/(platform)/industryops/sponsored-projects/page";
import SponsoredProjectDetailPage from "@/app/(platform)/industryops/sponsored-projects/[id]/page";
import { AppShell } from "@/components/layout/AppShell";
import { LabOpsClientError } from "@/lib/api/errors";
import * as industryopsApi from "@/lib/api/industryops";
import * as researchopsApi from "@/lib/api/researchops";
import { AuthProvider } from "@/lib/auth/context";
import type { AuthContextPayload } from "@/lib/auth/types";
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
      institution_type: "UNIVERSITY",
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
      "industryops.companies.view",
      "industryops.companies.manage",
      "industryops.mous.manage",
      "industryops.sponsored_projects.manage",
      "industryops.outcomes.manage",
      "researchops.projects.view",
      "researchops.publications.verify",
      "researchops.patents.verify",
      "researchops.profiles.manage",
      "analytics.dashboard.view",
    ],
    requires_mfa: false,
    mfa_verified: true,
    session_id: "sess-iro-1",
    workspaces: [],
    ...overrides,
  };
}

function renderWithProviders(ui: ReactNode, initialAuth: AuthContextPayload) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider initialAuth={initialAuth}>{ui}</AuthProvider>
    </QueryClientProvider>
  );
}

const SAMPLE_CAMPUS: industryopsApi.CampusRecord = {
  id: "camp-1",
  tenant_id: "tenant-1",
  name: "Main Campus",
  code: "MAIN",
  address: "",
  is_default: true,
  status: "ACTIVE",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const SAMPLE_DEPT: industryopsApi.DepartmentRecord = {
  id: "dept-1",
  tenant_id: "tenant-1",
  campus_id: "camp-1",
  name: "Robotics Engineering",
  code: "ROB",
  head_membership_id: null,
  status: "ACTIVE",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const SAMPLE_COMPANY: industryopsApi.CompanyOptionRecord = {
  id: "comp-1",
  name: "Apex Robotics Ltd",
  industry_sector: "Automation",
  city: "Bengaluru",
  status: "ACTIVE",
};

const SAMPLE_SPONSORED_PROJECT: industryopsApi.SponsoredProjectRecord = {
  id: "sp-1",
  tenant_id: "tenant-1",
  company_id: "comp-1",
  company_name: "Apex Robotics Ltd",
  company_status: "ACTIVE",
  mou_id: "mou-1",
  mou_reference_number: "MOU-2026-001",
  mou_title: "Apex Research Collaboration MoU",
  mou_status: "ACTIVE",
  research_project_id: "rp-1",
  research_project: {
    id: "rp-1",
    project_code: "RP-2026-011",
    title: "Autonomous Sensor Fusion Bench",
    project_type: "INNOVATION",
    status: "DRAFT",
    campus_id: "camp-1",
    department_id: "dept-1",
  },
  campus_id: "camp-1",
  campus_name: "Main Campus",
  department_id: "dept-1",
  department_name: "Robotics Engineering",
  title: "Sensor Fusion Co-Innovation Grant",
  sponsorship_amount_paise: 50000000,
  start_date: "2026-04-01",
  end_date: "2027-03-31",
  status: "ACTIVE",
  managed_by_membership_id: "mem-iro-1",
  managed_by_name: "Priya Menon",
  sow_document: {
    document_id: "doc-sow-1",
    file_record_id: "file-sow-1",
    title: "Signed SOW PDF",
    original_filename: "apex-sow.pdf",
    mime_type: "application/pdf",
    size_bytes: 20480,
    upload_status: "AVAILABLE",
    scan_status: "CLEAN",
    created_at: "2026-04-02T10:00:00Z",
  },
  created_at: "2026-04-01T09:00:00Z",
  updated_at: "2026-04-05T11:00:00Z",
};

const SAMPLE_OUTCOME: industryopsApi.CollaborationOutcomeRecord = {
  id: "out-1",
  tenant_id: "tenant-1",
  company_id: "comp-1",
  company_name: "Apex Robotics Ltd",
  company_status: "ACTIVE",
  campus_id: "camp-1",
  campus_name: "Main Campus",
  department_id: "dept-1",
  department_name: "Robotics Engineering",
  sponsored_project_id: "sp-1",
  sponsored_project: {
    id: "sp-1",
    title: "Sensor Fusion Co-Innovation Grant",
    status: "ACTIVE",
  },
  mou_id: "mou-1",
  mou_reference_number: "MOU-2026-001",
  mou_title: "Apex Research Collaboration MoU",
  mou_status: "ACTIVE",
  research_project_id: "rp-1",
  research_project: {
    id: "rp-1",
    project_code: "RP-2026-011",
    title: "Autonomous Sensor Fusion Bench",
    project_type: "INNOVATION",
    status: "DRAFT",
    campus_id: "camp-1",
    department_id: "dept-1",
  },
  publication_id: "pub-1",
  publication: {
    id: "pub-1",
    title: "Verified LiDAR Odometry Study",
    publication_type: "JOURNAL",
    venue_name: "IEEE RA-L",
    doi: "10.1109/LRA.2026.0001",
    publication_year: 2026,
    verification_status: "VERIFIED",
  },
  patent_id: null,
  patent: null,
  outcome_type: "JOINT_PUBLICATION",
  title: "IEEE Co-Authored Calibration Paper",
  description: "Published joint benchmark dataset without student PII or financials.",
  achieved_date: "2026-05-10",
  recorded_by_membership_id: "mem-iro-1",
  recorded_by_name: "Priya Menon",
  created_at: "2026-05-10T12:00:00Z",
  updated_at: "2026-05-10T12:00:00Z",
};

function stubBaselineApi() {
  vi.spyOn(industryopsApi, "listIndustryOpsCampuses").mockResolvedValue([SAMPLE_CAMPUS]);
  vi.spyOn(industryopsApi, "listIndustryOpsDepartments").mockResolvedValue([SAMPLE_DEPT]);
  vi.spyOn(industryopsApi, "listCompanyOptions").mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [SAMPLE_COMPANY],
  });
  vi.spyOn(industryopsApi, "listMous").mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [
      {
        id: "mou-1",
        reference_number: "MOU-2026-001",
        title: "Apex Research Collaboration MoU",
        status: "ACTIVE",
      } as industryopsApi.MouAgreementRecord,
    ],
  });
  vi.spyOn(industryopsApi, "listSponsorableResearchProjectOptions").mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [
      {
        id: "rp-opt-1",
        project_code: "RP-2026-099",
        title: "Edge Vision Actuator",
        project_type: "INNOVATION",
        status: "DRAFT",
        campus_id: "camp-1",
        campus_name: "Main Campus",
        department_id: "dept-1",
        department_name: "Robotics Engineering",
        start_date: null,
        expected_end_date: null,
      },
    ],
  });
  vi.spyOn(researchopsApi, "listFacultyProfiles").mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [
      {
        id: "fac-1",
        membership_id: "mem-fac-1",
        full_name: "Dr. Vikram Joshi",
        employee_code: "FAC-104",
        campus_id: "camp-1",
        department_id: "dept-1",
        designation: "Associate Professor",
        highest_qualification: "Ph.D.",
        research_areas: ["Robotics"],
        orcid_id: "",
        scopus_id: "",
        google_scholar_url: "",
        bio: "",
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ],
  });
  vi.spyOn(researchopsApi, "listResearchProjects").mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [
      {
        id: "rp-1",
        project_code: "RP-2026-011",
        title: "Autonomous Sensor Fusion Bench",
        project_type: "INNOVATION",
        status: "DRAFT",
      } as researchopsApi.ResearchProjectSummary,
    ],
  });
  vi.spyOn(researchopsApi, "listPublications").mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [
      {
        id: "pub-1",
        title: "Verified LiDAR Odometry Study",
        publication_type: "JOURNAL",
        publication_year: 2026,
        doi: "10.1109/LRA.2026.0001",
      } as researchopsApi.Publication,
    ],
  });
  vi.spyOn(researchopsApi, "listPatents").mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [
      {
        id: "pat-1",
        title: "Optical Gripper Mechanism",
        application_number: "IN202600123",
        patent_number: "",
        jurisdiction: "IN",
      } as researchopsApi.Patent,
    ],
  });
}

describe("M6.6 Stage 2C — Sponsored Projects & Collaboration Outcomes UI", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    mockNavState.pathname = "/industryops/sponsored-projects";
    mockNavState.params = {};
    mockNavState.searchParams = new URLSearchParams();
  });

  afterEach(() => {
    cleanup();
  });

  it("sets x-labops-pathname header via Next.js proxy for M6.6 routes", () => {
    for (const targetPath of [
      "/industryops/sponsored-projects",
      "/industryops/sponsored-projects/sp-1",
      "/industryops/outcomes",
      "/industryops/outcomes/out-1",
    ]) {
      const req = new NextRequest(`http://localhost:3000${targetPath}`);
      const res = proxy(req);
      expect(res.headers.get("x-middleware-request-x-labops-pathname")).toBe(targetPath);
    }
  });

  it("enforces M6-PO-10-A/B AppShell sidebar visibility for IRO, Placement Officer, Research Director, Auditor, and OWNED_ONLY", () => {
    const iroAuth = buildAuth();
    renderWithProviders(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      iroAuth
    );
    expect(
      screen.getAllByRole("link", { name: /^Sponsored Projects$/i }).length
    ).toBeGreaterThan(0);
    expect(
      screen.getAllByRole("link", { name: /^Collaboration Outcomes$/i }).length
    ).toBeGreaterThan(0);

    cleanup();

    renderWithProviders(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      buildAuth({
        roles: ["placement_officer"],
        permissions: [
          "industryops.companies.view",
          "industryops.companies.manage",
          "industryops.outcomes.manage",
          "analytics.dashboard.view",
        ],
      })
    );
    expect(screen.queryByRole("link", { name: /^Sponsored Projects$/i })).toBeNull();
    expect(
      screen.getAllByRole("link", { name: /^Collaboration Outcomes$/i }).length
    ).toBeGreaterThan(0);

    cleanup();

    renderWithProviders(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      buildAuth({
        roles: ["research_director"],
        permissions: [
          "analytics.dashboard.view",
          "researchops.publications.verify",
          "researchops.patents.verify",
        ],
      })
    );
    expect(screen.queryByRole("link", { name: /^Sponsored Projects$/i })).toBeNull();
    expect(
      screen.getAllByRole("link", { name: /^Collaboration Outcomes$/i }).length
    ).toBeGreaterThan(0);

    cleanup();

    renderWithProviders(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      buildAuth({
        roles: ["auditor"],
        permissions: ["analytics.dashboard.view", "organization.audit.view"],
      })
    );
    expect(screen.queryByRole("link", { name: /^Sponsored Projects$/i })).toBeNull();
    expect(
      screen.getAllByRole("link", { name: /^Collaboration Outcomes$/i }).length
    ).toBeGreaterThan(0);

    cleanup();

    renderWithProviders(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      buildAuth({
        membership: {
          id: "mem-owned",
          scope_level: "OWNED_ONLY",
          primary_campus_id: null,
          primary_department_id: null,
          scoped_campus_ids: [],
          scoped_department_ids: [],
          permission_version: 1,
        },
      })
    );
    expect(screen.queryByRole("link", { name: /^Sponsored Projects$/i })).toBeNull();
    expect(screen.queryByRole("link", { name: /^Collaboration Outcomes$/i })).toBeNull();
  });

  it("renders loading, error (with requestId), empty, populated, and RBAC/GOV-005 states on /industryops/sponsored-projects", async () => {
    stubBaselineApi();
    const listSpy = vi.spyOn(industryopsApi, "listSponsoredProjects");

    // Loading state
    listSpy.mockReturnValueOnce(new Promise(() => {}));
    renderWithProviders(<IndustryOpsSponsoredProjectsPage />, buildAuth());
    expect(screen.getByLabelText(/Loading table data/i)).toBeInTheDocument();
    cleanup();

    // Error state with request_id
    listSpy.mockRejectedValueOnce(
      new LabOpsClientError({
        code: "INTERNAL_ERROR",
        message: "Simulated sponsorship query outage.",
        status: 500,
        request_id: "req-sp-500",
        timestamp: "2026-06-01T00:00:00Z",
        details: {},
        field_errors: {},
      })
    );
    renderWithProviders(<IndustryOpsSponsoredProjectsPage />, buildAuth());
    await waitFor(() => {
      expect(
        screen.getByText(/Simulated sponsorship query outage\./i)
      ).toBeInTheDocument();
    });
    expect(screen.getByText(/req-sp-500/i)).toBeInTheDocument();
    cleanup();

    // Empty state + GOV-005 write_restricted hides create button
    listSpy.mockResolvedValueOnce({ count: 0, next: null, previous: null, results: [] });
    renderWithProviders(
      <IndustryOpsSponsoredProjectsPage />,
      buildAuth({
        subscription: {
          status: "EXPIRED_RESTRICTED",
          is_write_restricted: true,
          grace_period_days: 15,
          expires_at: null,
          grace_ends_at: null,
        },
      })
    );
    await waitFor(() => {
      expect(screen.getByText(/No sponsored projects found/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/GOV-005/i)).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Create Sponsored Project/i })
    ).toBeNull();
    cleanup();

    // Populated state + zero Delete buttons
    listSpy.mockResolvedValueOnce({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_SPONSORED_PROJECT],
    });
    renderWithProviders(<IndustryOpsSponsoredProjectsPage />, buildAuth());
    await waitFor(() => {
      expect(
        screen.getByRole("link", { name: /Sensor Fusion Co-Innovation Grant/i })
      ).toBeInTheDocument();
    });
    expect(screen.getByText(/RP-2026-011/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /delete/i })).toBeNull();
    cleanup();

    // Denied state for OWNED_ONLY and .companies.view-only user
    renderWithProviders(
      <IndustryOpsSponsoredProjectsPage />,
      buildAuth({
        membership: {
          id: "mem-owned",
          scope_level: "OWNED_ONLY",
          primary_campus_id: null,
          primary_department_id: null,
          scoped_campus_ids: [],
          scoped_department_ids: [],
          permission_version: 1,
        },
      })
    );
    expect(
      screen.getByText(/Access Restricted — Sponsored Projects/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/OWNED_ONLY/i)).toBeInTheDocument();
    cleanup();

    renderWithProviders(
      <IndustryOpsSponsoredProjectsPage />,
      buildAuth({
        permissions: ["industryops.companies.view"],
      })
    );
    expect(
      screen.getByText(/industryops\.sponsored_projects\.manage/i)
    ).toBeInTheDocument();
  });

  it("handles mandatory Idempotency-Key + 403 QUOTA_EXCEEDED same-key retry + 422 rotation + unlocked inline INNOVATION + permission-gated pickers on create", async () => {
    stubBaselineApi();
    vi.spyOn(industryopsApi, "listSponsoredProjects").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    const facultySpy = vi.spyOn(researchopsApi, "listFacultyProfiles");
    const mouSpy = vi.spyOn(industryopsApi, "listMous");
    const createSpy = vi.spyOn(industryopsApi, "createSponsoredProject");

    // 1. Custom user with sponsored_projects.manage + companies.view ONLY (no researchops.projects.view or mous.manage)
    //Wait: custom role without researchops.projects.view/profiles.manage -> uses UUID fallback, zero faculty 403!
    const customAuth = buildAuth({
      permissions: [
        "industryops.sponsored_projects.manage",
        "industryops.companies.view",
      ],
    });
    renderWithProviders(<IndustryOpsSponsoredProjectsPage />, customAuth);
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Create Sponsored Project/i })
      ).toBeEnabled();
    });
    fireEvent.click(screen.getByRole("button", { name: /Create Sponsored Project/i }));
    const dialog = await screen.findByRole("dialog");

    // Switch to inline mode -> should NOT invoke listFacultyProfiles since permission absent
    fireEvent.click(
      within(dialog).getByRole("button", { name: /^Create Inline Project$/i })
    );
    expect(facultySpy).not.toHaveBeenCalled();

    // Verify GOV-004 unlock: INNOVATION allows DRAFT & PROPOSED selection and shows
    // Incubation Stage; switching to FACULTY_RESEARCH hides Innovation metadata
    fireEvent.change(within(dialog).getByLabelText(/Project Type/i), {
      target: { value: "INNOVATION" },
    });
    expect(within(dialog).getByLabelText(/Inline Initial Status/i)).not.toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText(/Inline Initial Status/i), {
      target: { value: "PROPOSED" },
    });
    expect(within(dialog).getByLabelText(/Inline Initial Status/i)).toHaveValue(
      "PROPOSED"
    );
    expect(within(dialog).getByLabelText(/Incubation Stage/i)).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText(/Project Type/i), {
      target: { value: "FACULTY_RESEARCH" },
    });
    expect(within(dialog).getByLabelText(/Inline Initial Status/i)).not.toBeDisabled();
    expect(within(dialog).queryByLabelText(/Incubation Stage/i)).toBeNull();

    // Switch back to existing link & submit: 403 QUOTA_EXCEEDED keeps the exact
    // same Idempotency-Key for retry, whereas 422 rotates it cleanly
    const firstKeyText = within(dialog).getByText(/^Request Idempotency-Key:/i)
      .parentElement?.textContent;
    fireEvent.click(within(dialog).getByRole("button", { name: /^Link Existing$/i }));
    fireEvent.change(within(dialog).getByLabelText(/Partner Company/i), {
      target: { value: "comp-1" },
    });
    fireEvent.change(within(dialog).getByLabelText(/Sponsorship Title/i), {
      target: { value: "Joint AI Testbench" },
    });
    fireEvent.change(within(dialog).getByLabelText(/Committed Amount/i), {
      target: { value: "250000" },
    });
    fireEvent.change(
      within(dialog).getByLabelText(/Eligible Existing Research Project/i),
      {
        target: { value: "rp-opt-1" },
      }
    );

    createSpy.mockRejectedValueOnce(
      new LabOpsClientError({
        code: "QUOTA_EXCEEDED",
        message: "Capacity limit reached for max_innovation_projects (1/1).",
        status: 403,
        request_id: "req-403-quota",
        timestamp: "2026-06-01T00:00:00Z",
        details: { entitlement_key: "max_innovation_projects", limit_value: 1 },
        field_errors: {},
      })
    );
    fireEvent.click(
      within(dialog).getByRole("button", { name: /^Create Sponsored Project$/i })
    );
    await waitFor(() => {
      expect(within(dialog).getByText(/req-403-quota/i)).toBeInTheDocument();
    });
    expect(
      within(dialog).getByText(/^Request Idempotency-Key:/i).parentElement?.textContent
    ).toBe(firstKeyText);

    // Same-key retry on 403 QUOTA_EXCEEDED sends the identical key, then 422
    // IDEMPOTENCY_KEY_MISMATCH rotates the key before the third retry succeeds
    createSpy.mockRejectedValueOnce(
      new LabOpsClientError({
        code: "IDEMPOTENCY_KEY_MISMATCH",
        message: "Payload conflicts with previous Idempotency-Key.",
        status: 422,
        request_id: "req-422-idemp",
        timestamp: "2026-06-01T00:00:00Z",
        details: {},
        field_errors: {},
      })
    );
    fireEvent.click(
      within(dialog).getByRole("button", { name: /^Create Sponsored Project$/i })
    );
    await waitFor(() => {
      expect(within(dialog).getByText(/req-422-idemp/i)).toBeInTheDocument();
    });
    const regeneratedKeyText = within(dialog).getByText(/^Request Idempotency-Key:/i)
      .parentElement?.textContent;
    expect(regeneratedKeyText).not.toBe(firstKeyText);

    // Retry succeeds with rotated key
    createSpy.mockResolvedValueOnce(SAMPLE_SPONSORED_PROJECT);
    fireEvent.click(
      within(dialog).getByRole("button", { name: /^Create Sponsored Project$/i })
    );
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(createSpy).toHaveBeenCalledTimes(3);
    expect(createSpy.mock.calls[1]?.[1]?.idempotencyKey).toBe(
      createSpy.mock.calls[0]?.[1]?.idempotencyKey
    );
    expect(createSpy.mock.calls[2]?.[1]?.idempotencyKey).not.toBe(
      createSpy.mock.calls[0]?.[1]?.idempotencyKey
    );
    expect(createSpy.mock.calls[2]?.[0]).toMatchObject({
      company_id: "comp-1",
      research_project_id: "rp-opt-1",
      sponsorship_amount_paise: 25000000,
    });
    // industryops.companies.view legitimately authorizes reading MoU dropdown options;
    // researchops faculty profiles remains suppressed since permission is absent.
    expect(mouSpy).toHaveBeenCalled();
    expect(facultySpy).not.toHaveBeenCalled();
    cleanup();

    // Verify inline PI dropdown uses membership_id (mem-fac-1), not FacultyProfile id (fac-1)
    facultySpy.mockClear();
    createSpy.mockClear();
    createSpy.mockResolvedValueOnce(SAMPLE_SPONSORED_PROJECT);
    renderWithProviders(<IndustryOpsSponsoredProjectsPage />, buildAuth());
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Create Sponsored Project/i })
      ).toBeEnabled();
    });
    fireEvent.click(screen.getByRole("button", { name: /Create Sponsored Project/i }));
    const iroDlg = await screen.findByRole("dialog");
    fireEvent.click(
      within(iroDlg).getByRole("button", { name: /^Create Inline Project$/i })
    );
    await waitFor(() => {
      expect(
        within(iroDlg)
          .getByLabelText(/Principal Investigator/i)
          .querySelector('option[value="mem-fac-1"]')
      ).not.toBeNull();
    });
    expect(
      within(iroDlg)
        .getByLabelText(/Principal Investigator/i)
        .querySelector('option[value="fac-1"]')
    ).toBeNull();
  });

  it("handles ACTIVE amendment_reason, 409 CONFLICT Reload Latest, and strictly isolated SOW /sow/* PDF flow on detail workspace", async () => {
    stubBaselineApi();
    mockNavState.pathname = "/industryops/sponsored-projects/sp-1";
    mockNavState.params = { id: "sp-1" };

    const updatedProject: industryopsApi.SponsoredProjectRecord = {
      ...SAMPLE_SPONSORED_PROJECT,
      title: "Sensor Fusion Co-Innovation Grant v2",
      sponsorship_amount_paise: 75000000,
      updated_at: "2026-04-06T09:00:00Z",
    };
    const amendedProject: industryopsApi.SponsoredProjectRecord = {
      ...updatedProject,
      sponsorship_amount_paise: 85000000,
      updated_at: "2026-04-06T09:05:00Z",
    };
    vi.spyOn(industryopsApi, "getSponsoredProject")
      .mockResolvedValueOnce(SAMPLE_SPONSORED_PROJECT)
      .mockResolvedValueOnce(updatedProject)
      .mockResolvedValue(amendedProject);
    const updateSpy = vi
      .spyOn(industryopsApi, "updateSponsoredProject")
      .mockRejectedValueOnce(
        new LabOpsClientError({
          code: "CONFLICT",
          message: "Record updated by another user.",
          status: 409,
          request_id: "req-sp-409",
          timestamp: "2026-06-01T00:00:00Z",
          details: {},
          field_errors: {},
        })
      )
      .mockResolvedValueOnce(amendedProject);

    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("", { status: 200 }));
    const sowPresignSpy = vi
      .spyOn(industryopsApi, "requestSponsoredProjectSowUploadUrl")
      .mockResolvedValue({
        file_record_id: "file-sow-2",
        upload_url: "https://s3.local/put-sow-2",
        headers: { "Content-Type": "application/pdf" },
        expires_in: 300,
        s3_key: "tenants/t1/sow/amended-sow.pdf",
      });
    const sowConfirmSpy = vi
      .spyOn(industryopsApi, "confirmSponsoredProjectSowUpload")
      .mockResolvedValue({
        document_id: "doc-sow-2",
        sponsored_project_id: "sp-1",
        file_record_id: "file-sow-2",
        title: "Signed Statement of Work (SOW)",
        original_filename: "amended-sow.pdf",
        mime_type: "application/pdf",
        size_bytes: 16,
        upload_status: "AVAILABLE",
        scan_status: "CLEAN",
        created_at: "2026-04-06T09:05:00Z",
      });
    const downloadUrlSpy = vi
      .spyOn(industryopsApi, "getSponsoredProjectSowDownloadUrl")
      .mockResolvedValue({
        document_id: "doc-sow-1",
        sponsored_project_id: "sp-1",
        file_record_id: "file-sow-1",
        download_url: "https://s3.local/sow-signed.pdf",
        expires_in: 120,
        original_filename: "apex-sow.pdf",
        mime_type: "application/pdf",
      });
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);

    renderWithProviders(<SponsoredProjectDetailPage />, buildAuth());
    await waitFor(() => {
      expect(
        screen.getByRole("heading", {
          level: 1,
          name: /Sensor Fusion Co-Innovation Grant/i,
        })
      ).toBeInTheDocument();
    });

    // Zero DELETE buttons anywhere on detail page
    expect(screen.queryByRole("button", { name: /delete/i })).toBeNull();

    // Test ACTIVE amendment_reason + 409 CONFLICT recovery
    fireEvent.click(screen.getByRole("button", { name: /Amend \/ Transition/i }));
    const editDlg = await screen.findByRole("dialog");
    fireEvent.change(within(editDlg).getByLabelText(/Financial Commitment \(INR\)/i), {
      target: { value: "750000" },
    });
    // Missing amendment_reason blocked before PATCH when submitting ACTIVE financial change
    const editForm = editDlg.querySelector("form");
    expect(editForm).not.toBeNull();
    if (editForm) {
      fireEvent.submit(editForm);
    }
    await waitFor(() => {
      expect(
        within(editDlg).getByText(
          /An audited amendment reason is required to amend an ACTIVE sponsorship amount/i
        )
      ).toBeInTheDocument();
    });
    expect(updateSpy).not.toHaveBeenCalled();

    fireEvent.change(within(editDlg).getByLabelText(/Amendment Reason/i), {
      target: { value: "Approved phase-2 equipment expansion" },
    });
    fireEvent.click(within(editDlg).getByRole("button", { name: /Save Changes/i }));

    await waitFor(() => {
      expect(
        within(editDlg).getByRole("button", { name: /Reload Latest/i })
      ).toBeInTheDocument();
    });
    fireEvent.click(within(editDlg).getByRole("button", { name: /Reload Latest/i }));
    await waitFor(() => {
      expect(
        within(editDlg).queryByRole("button", { name: /Reload Latest/i })
      ).toBeNull();
    });

    // Submit new amended figure against refreshed expected_updated_at
    fireEvent.change(within(editDlg).getByLabelText(/Financial Commitment \(INR\)/i), {
      target: { value: "850000" },
    });
    fireEvent.change(within(editDlg).getByLabelText(/Amendment Reason/i), {
      target: { value: "Approved phase-2 equipment expansion" },
    });
    fireEvent.click(within(editDlg).getByRole("button", { name: /Save Changes/i }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(updateSpy.mock.calls[1]?.[1]).toMatchObject({
      expected_updated_at: "2026-04-06T09:00:00Z",
      sponsorship_amount_paise: 85000000,
      amendment_reason: "Approved phase-2 equipment expansion",
    });

    // Test isolated SOW PDF-only upload + download (never calls generic /documents/ confirm)
    const replaceBtn = screen.getAllByRole("button", { name: /Replace SOW PDF/i })[0];
    expect(replaceBtn).toBeDefined();
    if (replaceBtn) {
      fireEvent.click(replaceBtn);
    }
    const sowDlg = await screen.findByRole("dialog");
    const fileInput = within(sowDlg).getByLabelText(/Select Statement of Work PDF/i);

    fireEvent.change(fileInput, {
      target: { files: [new File(["hello"], "bad.txt", { type: "text/plain" })] },
    });
    expect(
      within(sowDlg).getByText(/Statement of Work documents must be PDF files/i)
    ).toBeInTheDocument();
    expect(sowPresignSpy).not.toHaveBeenCalled();

    const validPdf = new File(["%PDF-1.4\n%%EOF"], "amended-sow.pdf", {
      type: "application/pdf",
    });
    fireEvent.change(fileInput, { target: { files: [validPdf] } });
    fireEvent.click(
      within(sowDlg).getByRole("button", { name: /Upload & Confirm SOW PDF/i })
    );
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(sowPresignSpy).toHaveBeenCalledWith(
      "sp-1",
      expect.objectContaining({
        original_filename: "amended-sow.pdf",
        mime_type: "application/pdf",
      }),
      expect.any(Object)
    );
    expect(sowConfirmSpy).toHaveBeenCalledWith(
      "sp-1",
      expect.objectContaining({ file_record_id: "file-sow-2" }),
      expect.any(Object)
    );
    expect(fetchSpy.mock.calls.some(([url]) => String(url).includes("/documents/"))).toBe(
      false
    );

    fireEvent.click(screen.getByRole("button", { name: /Download SOW PDF/i }));
    await waitFor(() => {
      expect(openSpy).toHaveBeenCalledWith(
        "https://s3.local/sow-signed.pdf",
        "_blank",
        "noopener,noreferrer"
      );
    });
    expect(downloadUrlSpy).toHaveBeenCalledWith("sp-1");
  });

  it("renders non-financial read-only Outcomes for Research Director & Auditor, and gates Placement Officer selectors cleanly without 403s", async () => {
    stubBaselineApi();
    mockNavState.pathname = "/industryops/outcomes";
    vi.spyOn(industryopsApi, "listCollaborationOutcomes").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_OUTCOME],
    });
    const spSpy = vi.spyOn(industryopsApi, "listSponsoredProjects");
    const mouSpy = vi.spyOn(industryopsApi, "listMous");
    const rpSpy = vi.spyOn(researchopsApi, "listResearchProjects");
    const pubSpy = vi.spyOn(researchopsApi, "listPublications");
    const patSpy = vi.spyOn(researchopsApi, "listPatents");

    // 1. Research Director read-only outcomes -> zero create button, zero INR/financial strings
    renderWithProviders(
      <IndustryOpsCollaborationOutcomesPage />,
      buildAuth({
        roles: ["research_director"],
        permissions: [
          "analytics.dashboard.view",
          "researchops.publications.verify",
          "researchops.patents.verify",
        ],
      })
    );
    await waitFor(() => {
      expect(
        screen.getByRole("link", { name: /IEEE Co-Authored Calibration Paper/i })
      ).toBeInTheDocument();
    });
    expect(screen.getByText(/Non-Financial Read-Only Access/i)).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Record Collaboration Outcome/i })
    ).toBeNull();
    expect(screen.queryByText(/₹|paise/i)).toBeNull();
    cleanup();

    // 2. Placement Officer (outcomes.manage + companies.manage ONLY) opens Create dialog:
    // NO 403 calls to sponsored-projects, mous, researchops projects, publications, or patents!
    const createOutcomeSpy = vi
      .spyOn(industryopsApi, "createCollaborationOutcome")
      .mockResolvedValue({
        ...SAMPLE_OUTCOME,
        id: "out-plc-1",
        outcome_type: "PLACEMENT_CONVERSION",
        title: "2026 Robotics Aggregate Internship Conversions",
      });
    renderWithProviders(
      <IndustryOpsCollaborationOutcomesPage />,
      buildAuth({
        roles: ["placement_officer"],
        permissions: [
          "industryops.companies.view",
          "industryops.companies.manage",
          "industryops.outcomes.manage",
          "analytics.dashboard.view",
        ],
      })
    );
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Record Collaboration Outcome/i })
      ).toBeEnabled();
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Record Collaboration Outcome/i })
    );
    const outDlg = await screen.findByRole("dialog");

    // Placement Officer holds companies.view (so MoU view is permitted) but lacks
    // sponsored_projects.manage, researchops.projects.view, publications/patents.verify -> zero 403 calls!
    expect(spSpy).not.toHaveBeenCalled();
    expect(rpSpy).not.toHaveBeenCalled();
    expect(pubSpy).not.toHaveBeenCalled();
    expect(patSpy).not.toHaveBeenCalled();
    expect(mouSpy).toHaveBeenCalled();

    fireEvent.change(within(outDlg).getByLabelText(/Outcome Type/i), {
      target: { value: "PLACEMENT_CONVERSION" },
    });
    expect(
      within(outDlg).getByText(/Aggregate Outcomes Only \(GOV-024\)/i)
    ).toBeInTheDocument();
    expect(
      within(outDlg).queryByLabelText(/Student (Name|Roll|Profile|Email|Phone|Eligible)/i)
    ).toBeNull();
    expect(within(outDlg).queryByLabelText(/Amount|₹/i)).toBeNull();

    fireEvent.change(within(outDlg).getByLabelText(/Partner Company/i), {
      target: { value: "comp-1" },
    });
    fireEvent.change(within(outDlg).getByLabelText(/Outcome Title/i), {
      target: { value: "2026 Robotics Aggregate Internship Conversions" },
    });
    fireEvent.change(within(outDlg).getByLabelText(/Outcome Summary/i), {
      target: { value: "6 interns converted into R&D FTE roles across campus cohort." },
    });
    fireEvent.click(
      within(outDlg).getByRole("button", { name: /^Record Collaboration Outcome$/i })
    );
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(createOutcomeSpy).toHaveBeenCalledTimes(1);
    cleanup();

    // 2b. Custom role with ONLY industryops.outcomes.manage renders Partner Company UUID fallback & zero secondary 403s
    const companySpy = vi.spyOn(industryopsApi, "listCompanyOptions");
    companySpy.mockClear();
    mouSpy.mockClear();
    renderWithProviders(
      <IndustryOpsCollaborationOutcomesPage />,
      buildAuth({
        roles: ["custom_outcomes_recorder"],
        permissions: ["industryops.outcomes.manage"],
      })
    );
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Record Collaboration Outcome/i })
      ).toBeEnabled();
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Record Collaboration Outcome/i })
    );
    const minDlg = await screen.findByRole("dialog");
    expect(within(minDlg).getByLabelText(/Partner Company ID/i)).toBeInTheDocument();
    expect(companySpy).not.toHaveBeenCalled();
    expect(mouSpy).not.toHaveBeenCalled();
    expect(spSpy).not.toHaveBeenCalled();
    expect(rpSpy).not.toHaveBeenCalled();
    expect(pubSpy).not.toHaveBeenCalled();
    expect(patSpy).not.toHaveBeenCalled();
    cleanup();

    // 3. Outcome detail view as IRO: verifies VERIFIED-only publication/patent queries & 409 recovery
    mockNavState.pathname = "/industryops/outcomes/out-1";
    mockNavState.params = { id: "out-1" };
    vi.spyOn(industryopsApi, "getCollaborationOutcome")
      .mockResolvedValueOnce(SAMPLE_OUTCOME)
      .mockResolvedValueOnce({
        ...SAMPLE_OUTCOME,
        updated_at: "2026-05-11T08:00:00Z",
      })
      .mockResolvedValue({
        ...SAMPLE_OUTCOME,
        title: "IEEE Co-Authored Calibration Paper (Revised)",
        updated_at: "2026-05-11T09:00:00Z",
      });
    const updateOutcomeSpy = vi
      .spyOn(industryopsApi, "updateCollaborationOutcome")
      .mockRejectedValueOnce(
        new LabOpsClientError({
          code: "CONFLICT",
          message: "Outcome stale conflict.",
          status: 409,
          request_id: "req-out-409",
          timestamp: "2026-06-01T00:00:00Z",
          details: {},
          field_errors: {},
        })
      )
      .mockResolvedValueOnce({
        ...SAMPLE_OUTCOME,
        title: "IEEE Co-Authored Calibration Paper (Revised)",
        updated_at: "2026-05-11T09:00:00Z",
      });

    renderWithProviders(<CollaborationOutcomeDetailPage />, buildAuth());
    await waitFor(() => {
      expect(
        screen.getByRole("heading", {
          level: 1,
          name: /IEEE Co-Authored Calibration Paper/i,
        })
      ).toBeInTheDocument();
    });
    expect(screen.queryByText(/5,00,000|₹/)).toBeNull();
    expect(screen.queryByRole("button", { name: /delete/i })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /Edit Outcome/i }));
    const editOutDlg = await screen.findByRole("dialog");
    await waitFor(() => {
      expect(pubSpy).toHaveBeenCalledWith(
        expect.objectContaining({ verification_status: "VERIFIED" })
      );
      expect(patSpy).toHaveBeenCalledWith(
        expect.objectContaining({ verification_status: "VERIFIED" })
      );
    });

    fireEvent.change(within(editOutDlg).getByLabelText(/Outcome Title/i), {
      target: { value: "IEEE Co-Authored Calibration Paper (Revised)" },
    });
    fireEvent.click(
      within(editOutDlg).getByRole("button", { name: /Save Outcome Changes/i })
    );
    await waitFor(() => {
      expect(
        within(editOutDlg).getByRole("button", { name: /Reload Latest Outcome/i })
      ).toBeInTheDocument();
    });
    fireEvent.click(
      within(editOutDlg).getByRole("button", { name: /Reload Latest Outcome/i })
    );
    await waitFor(() => {
      expect(
        within(editOutDlg).queryByRole("button", { name: /Reload Latest Outcome/i })
      ).toBeNull();
    });
    fireEvent.change(within(editOutDlg).getByLabelText(/Outcome Title/i), {
      target: { value: "IEEE Co-Authored Calibration Paper (Revised)" },
    });
    fireEvent.click(
      within(editOutDlg).getByRole("button", { name: /Save Outcome Changes/i })
    );
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(updateOutcomeSpy.mock.calls[1]?.[1]).toMatchObject({
      expected_updated_at: "2026-05-11T08:00:00Z",
    });
  });

  it("omits undefined campus_id and department_id keys in createCollaborationOutcome and createSponsoredProject API payloads while preserving explicit null", async () => {
    document.cookie = "csrftoken=test-csrf-token";
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(
      async () =>
        new Response(JSON.stringify(SAMPLE_OUTCOME), {
          status: 201,
          headers: { "Content-Type": "application/json" },
        })
    );

    await industryopsApi.createCollaborationOutcome({
      company_id: "comp-1",
      publication_id: "pub-1",
      outcome_type: "JOINT_PUBLICATION",
      title: "Inherited Scope Publication Outcome",
      achieved_date: "2026-05-10",
    });
    const omittedOutcomeBody = JSON.parse(
      String(fetchSpy.mock.calls[0]?.[1]?.body ?? "{}")
    ) as Record<string, unknown>;
    expect("campus_id" in omittedOutcomeBody).toBe(false);
    expect("department_id" in omittedOutcomeBody).toBe(false);

    await industryopsApi.createCollaborationOutcome({
      company_id: "comp-1",
      campus_id: null,
      department_id: null,
      outcome_type: "OTHER",
      title: "Unlinked Institution-wide Outcome",
      achieved_date: "2026-05-10",
    });
    const explicitNullOutcomeBody = JSON.parse(
      String(fetchSpy.mock.calls[1]?.[1]?.body ?? "{}")
    ) as Record<string, unknown>;
    expect("campus_id" in explicitNullOutcomeBody).toBe(true);
    expect(explicitNullOutcomeBody.campus_id).toBeNull();
    expect("department_id" in explicitNullOutcomeBody).toBe(true);
    expect(explicitNullOutcomeBody.department_id).toBeNull();

    fetchSpy.mockResolvedValueOnce(
      new Response(JSON.stringify(SAMPLE_SPONSORED_PROJECT), {
        status: 201,
        headers: { "Content-Type": "application/json" },
      })
    );
    await industryopsApi.createSponsoredProject(
      {
        company_id: "comp-1",
        research_project_id: "rp-opt-1",
        title: "Omitted Scope Sponsorship",
        sponsorship_amount_paise: 100000,
      },
      { idempotencyKey: "k-omit-sp-1" }
    );
    const omittedSpBody = JSON.parse(
      String(fetchSpy.mock.calls[2]?.[1]?.body ?? "{}")
    ) as Record<string, unknown>;
    expect("campus_id" in omittedSpBody).toBe(false);
    expect("department_id" in omittedSpBody).toBe(false);
  });

  it("omits campus_id and department_id when a TENANT user creates a linked outcome without manually selecting scope, while preserving unlinked and explicit scope payloads", async () => {
    stubBaselineApi();
    mockNavState.pathname = "/industryops/outcomes";
    vi.spyOn(industryopsApi, "listCollaborationOutcomes").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    const createOutcomeSpy = vi
      .spyOn(industryopsApi, "createCollaborationOutcome")
      .mockResolvedValue(SAMPLE_OUTCOME);

    // 1. Linked publication with default Campus Scope -> omits campus_id and department_id
    renderWithProviders(<IndustryOpsCollaborationOutcomesPage />, buildAuth());
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Record Collaboration Outcome/i })
      ).toBeEnabled();
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Record Collaboration Outcome/i })
    );
    const linkedDlg = await screen.findByRole("dialog");
    await waitFor(() => {
      expect(
        within(linkedDlg)
          .getByLabelText(/Partner Company/i)
          .querySelector('option[value="comp-1"]')
      ).not.toBeNull();
      expect(
        within(linkedDlg)
          .getByLabelText(/Linked Verified Publication/i)
          .querySelector('option[value="pub-1"]')
      ).not.toBeNull();
    });
    fireEvent.change(within(linkedDlg).getByLabelText(/Partner Company/i), {
      target: { value: "comp-1" },
    });
    fireEvent.change(within(linkedDlg).getByLabelText(/Outcome Title/i), {
      target: { value: "Linked Publication Outcome Without Manual Scope" },
    });
    fireEvent.change(within(linkedDlg).getByLabelText(/Linked Verified Publication/i), {
      target: { value: "pub-1" },
    });
    expect(
      within(linkedDlg)
        .getByLabelText(/Campus Scope/i)
        .querySelector('option[value=""]')?.textContent
    ).toMatch(/Inherit from Linked Record/i);
    fireEvent.click(
      within(linkedDlg).getByRole("button", { name: /^Record Collaboration Outcome$/i })
    );
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(createOutcomeSpy).toHaveBeenCalledTimes(1);
    const linkedPayload = createOutcomeSpy.mock.calls[0]?.[0] as unknown as Record<
      string,
      unknown
    >;
    expect(linkedPayload?.publication_id).toBe("pub-1");
    expect("campus_id" in linkedPayload).toBe(false);
    expect("department_id" in linkedPayload).toBe(false);

    // 2. Unlinked outcome with default Campus Scope -> preserves explicit null institution-wide placement
    createOutcomeSpy.mockClear();
    fireEvent.click(
      screen.getByRole("button", { name: /Record Collaboration Outcome/i })
    );
    const unlinkedDlg = await screen.findByRole("dialog");
    await waitFor(() => {
      expect(
        within(unlinkedDlg)
          .getByLabelText(/Partner Company/i)
          .querySelector('option[value="comp-1"]')
      ).not.toBeNull();
    });
    fireEvent.change(within(unlinkedDlg).getByLabelText(/Partner Company/i), {
      target: { value: "comp-1" },
    });
    fireEvent.change(within(unlinkedDlg).getByLabelText(/Outcome Title/i), {
      target: { value: "Intentional Institution-wide Outcome" },
    });
    fireEvent.click(
      within(unlinkedDlg).getByRole("button", { name: /^Record Collaboration Outcome$/i })
    );
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(createOutcomeSpy).toHaveBeenCalledTimes(1);
    const unlinkedPayload = createOutcomeSpy.mock.calls[0]?.[0];
    expect(unlinkedPayload?.campus_id).toBeNull();
    expect(unlinkedPayload?.department_id).toBeNull();

    // 3. Explicit Campus Scope selected alongside a link -> preserves explicit selection
    createOutcomeSpy.mockClear();
    fireEvent.click(
      screen.getByRole("button", { name: /Record Collaboration Outcome/i })
    );
    const explicitDlg = await screen.findByRole("dialog");
    await waitFor(() => {
      expect(
        within(explicitDlg)
          .getByLabelText(/Campus Scope/i)
          .querySelector('option[value="camp-1"]')
      ).not.toBeNull();
    });
    fireEvent.change(within(explicitDlg).getByLabelText(/Campus Scope/i), {
      target: { value: "camp-1" },
    });
    await waitFor(() => {
      expect(
        within(explicitDlg)
          .getByLabelText(/Partner Company/i)
          .querySelector('option[value="comp-1"]')
      ).not.toBeNull();
      expect(
        within(explicitDlg)
          .getByLabelText(/Linked Verified Publication/i)
          .querySelector('option[value="pub-1"]')
      ).not.toBeNull();
    });
    fireEvent.change(within(explicitDlg).getByLabelText(/Partner Company/i), {
      target: { value: "comp-1" },
    });
    fireEvent.change(within(explicitDlg).getByLabelText(/Outcome Title/i), {
      target: { value: "Explicit Campus Scope Linked Outcome" },
    });
    fireEvent.change(within(explicitDlg).getByLabelText(/Linked Verified Publication/i), {
      target: { value: "pub-1" },
    });
    fireEvent.click(
      within(explicitDlg).getByRole("button", { name: /^Record Collaboration Outcome$/i })
    );
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(createOutcomeSpy).toHaveBeenCalledTimes(1);
    expect(createOutcomeSpy.mock.calls[0]?.[0]).toMatchObject({
      campus_id: "camp-1",
      department_id: null,
      publication_id: "pub-1",
    });
  });

  it("tracks existing ResearchProject selection cleanly and enforces campus-only mismatch validation on Sponsored Project create", async () => {
    stubBaselineApi();
    const campus2: industryopsApi.CampusRecord = {
      ...SAMPLE_CAMPUS,
      id: "camp-2",
      name: "North Campus",
      code: "NORTH",
      is_default: false,
    };
    const dept2: industryopsApi.DepartmentRecord = {
      ...SAMPLE_DEPT,
      id: "dept-2",
      campus_id: "camp-2",
      name: "Quantum Lab",
      code: "QLAB",
    };
    vi.spyOn(industryopsApi, "listIndustryOpsCampuses").mockResolvedValue([
      SAMPLE_CAMPUS,
      campus2,
    ]);
    vi.spyOn(industryopsApi, "listIndustryOpsDepartments").mockResolvedValue([
      SAMPLE_DEPT,
      dept2,
    ]);
    vi.spyOn(industryopsApi, "listSponsoredProjects").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    const createSpy = vi
      .spyOn(industryopsApi, "createSponsoredProject")
      .mockResolvedValue(SAMPLE_SPONSORED_PROJECT);

    renderWithProviders(<IndustryOpsSponsoredProjectsPage />, buildAuth());
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Create Sponsored Project/i })
      ).toBeEnabled();
    });

    // 1. Default unselected TENANT scope + existing ResearchProject -> omits campus_id/department_id
    fireEvent.click(screen.getByRole("button", { name: /Create Sponsored Project/i }));
    const dlg1 = await screen.findByRole("dialog");
    await waitFor(() => {
      expect(
        within(dlg1)
          .getByLabelText(/Partner Company/i)
          .querySelector('option[value="comp-1"]')
      ).not.toBeNull();
      expect(
        within(dlg1)
          .getByLabelText(/Eligible Existing Research Project/i)
          .querySelector('option[value="rp-opt-1"]')
      ).not.toBeNull();
    });
    fireEvent.change(within(dlg1).getByLabelText(/Sponsorship Title/i), {
      target: { value: "Inherited Existing RP Sponsorship" },
    });
    fireEvent.change(within(dlg1).getByLabelText(/Partner Company/i), {
      target: { value: "comp-1" },
    });
    fireEvent.change(within(dlg1).getByLabelText(/Committed Amount/i), {
      target: { value: "300000" },
    });
    fireEvent.change(within(dlg1).getByLabelText(/Eligible Existing Research Project/i), {
      target: { value: "rp-opt-1" },
    });
    fireEvent.click(
      within(dlg1).getByRole("button", { name: /^Create Sponsored Project$/i })
    );
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(createSpy).toHaveBeenCalledTimes(1);
    const spOmittedPayload = createSpy.mock.calls[0]?.[0] as unknown as Record<
      string,
      unknown
    >;
    expect(spOmittedPayload?.research_project_id).toBe("rp-opt-1");
    expect("campus_id" in spOmittedPayload).toBe(false);
    expect("department_id" in spOmittedPayload).toBe(false);

    // 2. Mismatched Campus Scope ONLY (Department left blank) -> rejected client-side before API call
    createSpy.mockClear();
    fireEvent.click(screen.getByRole("button", { name: /Create Sponsored Project/i }));
    const dlg2 = await screen.findByRole("dialog");
    await waitFor(() => {
      expect(
        within(dlg2)
          .getByLabelText(/Campus Scope/i)
          .querySelector('option[value="camp-2"]')
      ).not.toBeNull();
    });
    fireEvent.change(within(dlg2).getByLabelText(/Sponsorship Title/i), {
      target: { value: "Mismatched Campus Only Sponsorship" },
    });
    fireEvent.change(within(dlg2).getByLabelText(/Partner Company/i), {
      target: { value: "comp-1" },
    });
    fireEvent.change(within(dlg2).getByLabelText(/Committed Amount/i), {
      target: { value: "300000" },
    });
    fireEvent.change(within(dlg2).getByLabelText(/Campus Scope/i), {
      target: { value: "camp-2" },
    });
    await waitFor(() => {
      expect(
        within(dlg2)
          .getByLabelText(/Eligible Existing Research Project/i)
          .querySelector('option[value="rp-opt-1"]')
      ).not.toBeNull();
    });
    fireEvent.change(within(dlg2).getByLabelText(/Eligible Existing Research Project/i), {
      target: { value: "rp-opt-1" },
    });
    fireEvent.click(
      within(dlg2).getByRole("button", { name: /^Create Sponsored Project$/i })
    );
    await waitFor(() => {
      expect(
        within(dlg2).getByText(
          /Selected sponsorship campus must match the linked ResearchProject campus\./i
        )
      ).toBeInTheDocument();
    });
    expect(createSpy).not.toHaveBeenCalled();

    // 3. Matching Campus Scope (Department left blank) -> resolves matching project scope & submits
    fireEvent.change(within(dlg2).getByLabelText(/Campus Scope/i), {
      target: { value: "camp-1" },
    });
    await waitFor(() => {
      expect(
        within(dlg2)
          .getByLabelText(/Eligible Existing Research Project/i)
          .querySelector('option[value="rp-opt-1"]')
      ).not.toBeNull();
    });
    fireEvent.change(within(dlg2).getByLabelText(/Eligible Existing Research Project/i), {
      target: { value: "rp-opt-1" },
    });
    fireEvent.click(
      within(dlg2).getByRole("button", { name: /^Create Sponsored Project$/i })
    );
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(createSpy).toHaveBeenCalledTimes(1);
    expect(createSpy.mock.calls[0]?.[0]).toMatchObject({
      campus_id: "camp-1",
      department_id: "dept-1",
      research_project_id: "rp-opt-1",
    });
  });

  it("disables collaboration outcomes query when invalidDateOrder is true and resumes once date range is valid", async () => {
    stubBaselineApi();
    mockNavState.pathname = "/industryops/outcomes";
    const listSpy = vi
      .spyOn(industryopsApi, "listCollaborationOutcomes")
      .mockResolvedValue({
        count: 1,
        next: null,
        previous: null,
        results: [SAMPLE_OUTCOME],
      });

    renderWithProviders(<IndustryOpsCollaborationOutcomesPage />, buildAuth());
    await waitFor(() => {
      expect(listSpy).toHaveBeenCalledTimes(1);
    });

    const fromInput = screen.getByLabelText(/From Achieved Date/i);
    const toInput = screen.getByLabelText(/To Achieved Date/i);

    fireEvent.change(fromInput, { target: { value: "2026-06-15" } });
    await waitFor(() => {
      expect(listSpy).toHaveBeenCalledWith(
        expect.objectContaining({ date_from: "2026-06-15" })
      );
    });

    listSpy.mockClear();
    fireEvent.change(toInput, { target: { value: "2026-06-01" } });
    expect(
      screen.getByText(/Start date cannot be later than end date\./i)
    ).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 40));
    expect(listSpy).not.toHaveBeenCalled();

    fireEvent.change(toInput, { target: { value: "2026-06-30" } });
    await waitFor(() => {
      expect(listSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          date_from: "2026-06-15",
          date_to: "2026-06-30",
        })
      );
    });
  });
});
