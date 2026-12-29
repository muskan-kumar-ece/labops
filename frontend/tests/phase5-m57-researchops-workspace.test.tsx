import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { ReactNode } from "react";
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { mockNavState } = vi.hoisted(() => ({
  mockNavState: {
    pathname: "/researchops",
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

import ResearchOpsFacultyDetailPage from "@/app/(platform)/researchops/faculty/[id]/page";
import ResearchOpsFacultyPage from "@/app/(platform)/researchops/faculty/page";
import ResearchOpsDashboardPage from "@/app/(platform)/researchops/page";
import ResearchOpsPatentsPage from "@/app/(platform)/researchops/patents/page";
import ResearchOpsProjectWorkspacePage from "@/app/(platform)/researchops/projects/[id]/page";
import ResearchOpsProjectsPage from "@/app/(platform)/researchops/projects/page";
import ResearchOpsPublicationsPage from "@/app/(platform)/researchops/publications/page";
import ResearchOpsStudentDetailPage from "@/app/(platform)/researchops/students/[id]/page";
import ResearchOpsStudentsPage from "@/app/(platform)/researchops/students/page";
import { SessionRefreshGate } from "@/components/auth/SessionRefreshGate";
import { ProjectOverviewAndLifecycleTab } from "@/components/researchops/ProjectOverviewAndLifecycleTab";
import * as integrationsApi from "@/lib/api/integrations";
import * as researchopsApi from "@/lib/api/researchops";
import { proxy } from "@/proxy";
import { AuthProvider } from "@/lib/auth/context";
import { AuthContextPayload, CampusRecord, DepartmentRecord } from "@/lib/auth/types";
import { FileRecordItem } from "@/lib/types/phase3";

function buildAuth(overrides: Partial<AuthContextPayload> = {}): AuthContextPayload {
  return {
    user: {
      id: "user-ro-1",
      email: "dean.research@iit.edu",
      full_name: "Dr. Ananya Research",
      phone: "",
      is_platform_admin: false,
      mfa_enabled: true,
      status: "ACTIVE",
    },
    active_tenant: {
      id: "tenant-1",
      name: "IIT Research Hub",
      slug: "iit-research",
      institution_type: "UNIVERSITY",
      status: "ACTIVE",
      timezone: "Asia/Kolkata",
    },
    membership: {
      id: "mem-dean-1",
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
    roles: ["institution_admin"],
    permissions: [
      "analytics.dashboard.view",
      "researchops.profiles.manage",
      "researchops.students.manage",
      "researchops.projects.view",
      "researchops.projects.create",
      "researchops.projects.update",
      "researchops.projects.approve",
      "researchops.funding.manage",
      "researchops.publications.manage",
      "researchops.publications.verify",
      "researchops.patents.manage",
      "researchops.patents.verify",
      "researchops.innovation.manage",
    ],
    requires_mfa: false,
    mfa_verified: true,
    session_id: "sess-ro-1",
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
    name: "Main Campus",
    code: "MAIN",
    address: "Chennai",
    is_default: true,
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
    name: "Electronics & Comm",
    code: "ECE",
    head_membership_id: null,
    status: "ACTIVE",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  },
];

const DASHBOARD_RESPONSE: researchopsApi.ResearchOpsDashboardResponse = {
  as_of_date: "2026-12-13",
  filters: {
    campus_id: null,
    department_id: null,
    project_type: null,
    date_from: null,
    date_to: null,
    currency: "INR",
    scope_level: "TENANT",
  },
  metrics: {
    total_non_draft_projects: 14,
    active_projects_count: 8,
    completed_projects_count: 4,
    project_completion_rate_percent: "28.57",
    projects_by_type: {
      faculty_research: 7,
      student_project: 5,
      innovation: 2,
    },
    overdue_milestones_count: 2,
    open_pending_milestones_count: 9,
    delayed_projects_count: 1,
    faculty_participation_count: 11,
    student_participation_count: 19,
    funding: {
      currency: "INR",
      allocated_amount_paise: 50000000,
      disbursed_paise: 30000000,
      spent_paise: 15000000,
      remaining_allocated_paise: 20000000,
      cash_in_hand_paise: 15000000,
      utilization_percent: "30.00",
    },
    publications: {
      verified_count: 6,
      submitted_pending_count: 2,
    },
    patents: {
      verified_total_count: 3,
      verified_by_status: {
        FILED: 1,
        PUBLISHED: 1,
        EXAMINATION: 0,
        GRANTED: 1,
        ABANDONED: 0,
        REJECTED: 0,
      },
      submitted_pending_count: 1,
    },
    prototypes: {
      total: 4,
      in_build: 1,
      tested: 2,
      demonstrated: 1,
    },
    completed_project_outcomes_count: 4,
  },
};

describe("M5.7 ResearchOps Stage 2 Complete Workspace Suite", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    mockNavState.pathname = "/researchops";
    mockNavState.params = {};
    mockNavState.searchParams = new URLSearchParams();
    vi.spyOn(researchopsApi, "listAllOrganizationCampuses").mockResolvedValue(CAMPUSES);
    vi.spyOn(researchopsApi, "listAllOrganizationDepartments").mockResolvedValue(
      DEPARTMENTS
    );
    vi.spyOn(integrationsApi, "getResearchProjectIntegrationSummary").mockResolvedValue({
      research_project_id: "proj-default",
      tenant_id: "tenant-1",
      campus_id: "camp-1",
      department_id: "dept-1",
      project_code: "RES-DEFAULT",
      title: "Default Research Project",
      project_type: "FACULTY_RESEARCH",
      status: "IN_PROGRESS",
      sponsorship: {
        is_sponsored: false,
        sponsored_project_id: null,
        title: null,
        status: null,
        company_id: null,
        company_name: null,
        mou_id: null,
        mou_reference_number: null,
        start_date: null,
        end_date: null,
      },
      bookings_permitted: false,
      bookings: null,
      inventory_permitted: false,
      inventory: null,
      outcomes_permitted: false,
      outcomes: null,
    });
  });

  afterEach(() => {
    cleanup();
  });

  it("renders all ResearchOps dashboard KPIs, formats selected currency, and guards invalid date ranges with a single alert", async () => {
    const dashSpy = vi
      .spyOn(researchopsApi, "getResearchOpsDashboard")
      .mockResolvedValue(DASHBOARD_RESPONSE);

    renderWithAuth(<ResearchOpsDashboardPage />);

    await waitFor(() => {
      expect(screen.getByTestId("ro-kpi-total-projects")).toHaveTextContent("14");
    });
    expect(screen.getByTestId("ro-kpi-active-projects")).toHaveTextContent("8");
    expect(screen.getByTestId("ro-kpi-completed-projects")).toHaveTextContent(
      "28.57% completion rate"
    );
    expect(screen.getByTestId("ro-kpi-overdue-milestones")).toHaveTextContent("2");
    expect(screen.getByTestId("ro-kpi-funding-allocated")).toHaveTextContent("5,00,000");

    // Currency change re-queries dashboard
    dashSpy.mockResolvedValueOnce({
      ...DASHBOARD_RESPONSE,
      filters: { ...DASHBOARD_RESPONSE.filters, currency: "USD" },
      metrics: {
        ...DASHBOARD_RESPONSE.metrics,
        funding: { ...DASHBOARD_RESPONSE.metrics.funding, currency: "USD" },
      },
    });
    fireEvent.change(screen.getByLabelText(/Grant Currency/i), {
      target: { value: "USD" },
    });
    await waitFor(() => {
      expect(dashSpy).toHaveBeenLastCalledWith(
        expect.objectContaining({ currency: "USD" })
      );
    });

    // Invalid date range shows one alert and blocks the invalid dashboard query
    fireEvent.change(screen.getByLabelText(/From Date/i), {
      target: { value: "2026-12-20" },
    });
    await waitFor(() => {
      expect(dashSpy).toHaveBeenLastCalledWith(
        expect.objectContaining({ date_from: "2026-12-20" })
      );
    });
    const callsBeforeInvalidTo = dashSpy.mock.calls.length;
    fireEvent.change(screen.getByLabelText(/To Date/i), {
      target: { value: "2026-12-01" },
    });
    const alerts = await screen.findAllByRole("alert");
    expect(alerts).toHaveLength(1);
    expect(alerts[0]).toHaveTextContent(/Start date cannot be later than end date/i);
    expect(dashSpy).toHaveBeenCalledTimes(callsBeforeInvalidTo);
  });

  it("uses scoped /researchops/members/ for Faculty create and supports expected_updated_at edit on Faculty Detail", async () => {
    vi.spyOn(researchopsApi, "listFacultyProfiles").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "fac-1",
          membership_id: "mem-fac-1",
          full_name: "Dr. Vikram Scientist",
          employee_code: "FAC-101",
          campus_id: "camp-1",
          department_id: "dept-1",
          designation: "Professor",
          highest_qualification: "Ph.D.",
          research_areas: ["VLSI", "Photonics"],
          orcid_id: "0000-0002-1825-0097",
          scopus_id: "",
          google_scholar_url: "",
          bio: "",
          created_at: "2026-12-01T00:00:00Z",
          updated_at: "2026-12-01T00:00:00Z",
        },
      ],
    });
    const pickerSpy = vi
      .spyOn(researchopsApi, "listAllResearchOpsMembers")
      .mockResolvedValue([
        {
          id: "mem-cand-1",
          full_name: "Dr. Candidate One",
          employee_code: "EMP-909",
          primary_campus_id: "camp-1",
          primary_department_id: "dept-1",
          has_faculty_profile: false,
        },
      ]);
    const createSpy = vi.spyOn(researchopsApi, "createFacultyProfile").mockResolvedValue({
      id: "fac-2",
      membership_id: "mem-cand-1",
      full_name: "Dr. Candidate One",
      employee_code: "EMP-909",
      campus_id: "camp-1",
      department_id: "dept-1",
      designation: "Assistant Professor",
      highest_qualification: "Ph.D.",
      research_areas: ["Robotics"],
      orcid_id: "",
      scopus_id: "",
      google_scholar_url: "",
      bio: "",
      created_at: "2026-12-13T00:00:00Z",
      updated_at: "2026-12-13T00:00:00Z",
    });

    renderWithAuth(<ResearchOpsFacultyPage />);
    await waitFor(() => {
      expect(screen.getByText("Dr. Vikram Scientist")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Add Faculty Profile/i }));
    await waitFor(() => {
      expect(pickerSpy).toHaveBeenCalledWith({ without_faculty_profile: true });
    });
    await screen.findByRole("option", { name: /Dr\. Candidate One/i });

    fireEvent.change(screen.getByLabelText(/Institutional staff member/i), {
      target: { value: "mem-cand-1" },
    });
    fireEvent.change(screen.getByLabelText(/Designation/i), {
      target: { value: "Assistant Professor" },
    });
    fireEvent.change(screen.getByLabelText(/Research areas/i), {
      target: { value: "Robotics, Controls" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Create Faculty Profile/i }));

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          membership_id: "mem-cand-1",
          campus_id: "camp-1",
          department_id: "dept-1",
          research_areas: ["Robotics", "Controls"],
        })
      );
    });

    cleanup();
    mockNavState.params = { id: "fac-1" };
    vi.spyOn(researchopsApi, "getFacultyProfile").mockResolvedValue({
      id: "fac-1",
      membership_id: "mem-fac-1",
      full_name: "Dr. Vikram Scientist",
      employee_code: "FAC-101",
      campus_id: "camp-1",
      department_id: "dept-1",
      designation: "Professor",
      highest_qualification: "Ph.D.",
      research_areas: ["VLSI"],
      orcid_id: "",
      scopus_id: "",
      google_scholar_url: "",
      bio: "",
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-05T10:00:00Z",
      projects: [
        {
          id: "proj-9",
          project_code: "RES-900",
          title: "Silicon Photonics Lab",
          project_type: "FACULTY_RESEARCH",
          status: "IN_PROGRESS",
          roles: ["PI"],
        },
      ],
      active_projects_count: 1,
      completed_projects_count: 0,
      verified_publications_count: 2,
      submitted_publications_count: 1,
      verified_patents_count: 1,
      granted_patents_count: 1,
    });
    const updateFacSpy = vi
      .spyOn(researchopsApi, "updateFacultyProfile")
      .mockResolvedValue({} as researchopsApi.FacultyProfileSummary);

    renderWithAuth(<ResearchOpsFacultyDetailPage />);
    await waitFor(() => {
      expect(screen.getByText("Silicon Photonics Lab")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Edit Profile/i }));
    fireEvent.change(screen.getByLabelText(/Bio/i), {
      target: { value: "Senior chip designer" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save Profile/i }));

    await waitFor(() => {
      expect(updateFacSpy).toHaveBeenCalledWith(
        "fac-1",
        expect.objectContaining({
          bio: "Senior chip designer",
          expected_updated_at: "2026-12-05T10:00:00Z",
        })
      );
    });
  });

  it("enforces zero contact PII and zero DELETE controls across Student Directory and Detail", async () => {
    vi.spyOn(researchopsApi, "listStudentProfiles").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "stu-1",
          campus_id: "camp-1",
          department_id: "dept-1",
          membership_id: null,
          roll_number: "2026ECE101",
          full_name: "Priya Scholar",
          program: "M.Tech VLSI",
          current_semester: 3,
          graduation_year: 2027,
          status: "ACTIVE",
          created_at: "2026-12-01T00:00:00Z",
          updated_at: "2026-12-01T00:00:00Z",
        },
      ],
    });
    renderWithAuth(<ResearchOpsStudentsPage />);

    await waitFor(() => {
      expect(screen.getByText("Priya Scholar")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /delete/i })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Register Student/i }));
    expect(screen.queryByLabelText(/email/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/phone/i)).not.toBeInTheDocument();

    cleanup();
    mockNavState.params = { id: "stu-1" };
    vi.spyOn(researchopsApi, "getStudentProfile").mockResolvedValue({
      id: "stu-1",
      campus_id: "camp-1",
      department_id: "dept-1",
      membership_id: null,
      roll_number: "2026ECE101",
      full_name: "Priya Scholar",
      program: "M.Tech VLSI",
      current_semester: 3,
      graduation_year: 2027,
      status: "ACTIVE",
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-02T00:00:00Z",
      project_participations: [],
    });
    const updateStuSpy = vi
      .spyOn(researchopsApi, "updateStudentProfile")
      .mockResolvedValue({} as researchopsApi.StudentProfile);

    renderWithAuth(<ResearchOpsStudentDetailPage />);
    await waitFor(() => {
      expect(screen.getByLabelText(/Program/i)).toHaveValue("M.Tech VLSI");
    });
    expect(screen.queryByRole("button", { name: /delete/i })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Program/i), {
      target: { value: "M.Tech Embedded" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save changes/i }));
    await waitFor(() => {
      expect(updateStuSpy).toHaveBeenCalledWith(
        "stu-1",
        expect.objectContaining({
          program: "M.Tech Embedded",
          expected_updated_at: "2026-12-02T00:00:00Z",
        })
      );
    });
  });

  it("prevents /researchops/members/ calls for read_only_user on Projects Explorer", async () => {
    const memberSpy = vi.spyOn(researchopsApi, "listAllResearchOpsMembers");
    vi.spyOn(researchopsApi, "listResearchProjects").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });

    renderWithAuth(
      <ResearchOpsProjectsPage />,
      buildAuth({
        roles: ["read_only_user"],
        permissions: ["analytics.dashboard.view", "researchops.projects.view"],
      })
    );

    await waitFor(() => {
      expect(screen.getByText(/No research projects found/i)).toBeInTheDocument();
    });
    expect(memberSpy).not.toHaveBeenCalled();
    expect(
      screen.queryByRole("button", { name: /New Research Project/i })
    ).not.toBeInTheDocument();
  });

  it("enforces COMPLETED lock + audited outcome_summary, immutable funding ledger with Idempotency-Key, and skips LabOps 403 calls", async () => {
    mockNavState.params = { id: "proj-comp-1" };
    vi.spyOn(researchopsApi, "getResearchProject").mockResolvedValue({
      id: "proj-comp-1",
      campus_id: "camp-1",
      department_id: "dept-1",
      project_code: "RES-2026-COMP",
      title: "Completed Quantum Project",
      description: "Finalized study",
      project_type: "FACULTY_RESEARCH",
      principal_investigator_id: "mem-dean-1",
      principal_investigator_name: "Dr. Ananya Research",
      created_by_membership_id: "mem-dean-1",
      created_by_name: "Dr. Ananya Research",
      primary_guide_name: "Dr. Vikram Scientist",
      start_date: "2026-01-01",
      expected_end_date: "2026-06-30",
      actual_end_date: "2026-06-28",
      status: "COMPLETED",
      outcome_summary: "Initial summary",
      active_members_count: 1,
      active_guides_count: 1,
      milestones_count: 1,
      funding_grants_count: 1,
      documents_count: 0,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-07-01T12:00:00Z",
      innovation_profile: null,
      status_history: [],
    });

    const patchProjSpy = vi
      .spyOn(researchopsApi, "updateResearchProject")
      .mockResolvedValue({} as researchopsApi.ResearchProjectSummary);

    vi.spyOn(researchopsApi, "listProjectFundings").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "grant-1",
          research_project_id: "proj-comp-1",
          funding_agency: "SERB Core Grant",
          source_type: "GOVERNMENT_GRANT",
          sanction_reference: "SERB/2026/09",
          sanctioned_date: "2026-01-15",
          allocated_amount_paise: 10000000,
          currency: "INR",
          status: "ACTIVE",
          created_at: "2026-01-15T00:00:00Z",
          disbursed_paise: 5000000,
          spent_paise: 1000000,
          remaining_allocated_paise: 5000000,
          cash_in_hand_paise: 4000000,
        },
      ],
    });
    vi.spyOn(researchopsApi, "listFundingTransactions").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "tx-1",
          research_funding_id: "grant-1",
          transaction_type: "DISBURSEMENT",
          budget_head: "Equipment",
          amount_paise: 5000000,
          transaction_date: "2026-02-01",
          voucher_reference: "VCH-01",
          description: "First tranche",
          recorded_by_membership_id: "mem-dean-1",
          recorded_by_name: "Dr. Ananya Research",
          created_at: "2026-02-01T00:00:00Z",
        },
      ],
    });
    const txSpy = vi
      .spyOn(researchopsApi, "createFundingTransaction")
      .mockResolvedValue({} as researchopsApi.FundingTransactionCreateResponse);

    const bookingsSpy = vi.spyOn(researchopsApi, "listProjectLabBookings");
    const stockSpy = vi.spyOn(researchopsApi, "listProjectStockTransactions");

    // Note: default ResearchOps auth has zero labops.* permissions -> Lab Resources tab shouldn't appear or call bookings
    renderWithAuth(<ResearchOpsProjectWorkspacePage />);

    await waitFor(() => {
      expect(screen.getByText("Completed Quantum Project")).toBeInTheDocument();
    });
    expect(
      screen.queryByRole("button", { name: /Edit Metadata/i })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: /Lab Resources/i })).not.toBeInTheDocument();
    expect(bookingsSpy).not.toHaveBeenCalled();
    expect(stockSpy).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText(/Outcome narrative/i), {
      target: { value: "Published benchmark dataset" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save Outcome Summary/i }));
    await waitFor(() => {
      expect(patchProjSpy).toHaveBeenCalledWith("proj-comp-1", {
        outcome_summary: "Published benchmark dataset",
        expected_updated_at: "2026-07-01T12:00:00Z",
      });
    });

    // Switch to Funding tab & record immutable expenditure with integer paise
    fireEvent.click(screen.getByRole("tab", { name: /Funding/i }));
    await waitFor(() => {
      expect(screen.getByText("SERB Core Grant")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Record Ledger Entry/i }));
    fireEvent.change(screen.getByLabelText(/Movement type/i), {
      target: { value: "EXPENDITURE" },
    });
    fireEvent.change(screen.getByLabelText(/Budget head/i), {
      target: { value: "Consumables" },
    });
    fireEvent.change(screen.getByLabelText(/Amount \(INR\)/i), {
      target: { value: "5000.50" },
    });
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", {
        name: /Record Ledger Entry/i,
      })
    );
    await waitFor(() => {
      expect(txSpy).toHaveBeenCalledWith(
        "grant-1",
        expect.objectContaining({
          transaction_type: "EXPENDITURE",
          budget_head: "Consumables",
          amount_paise: 500050,
        }),
        expect.objectContaining({ idempotencyKey: expect.any(String) })
      );
    });
  });

  it("blocks self-verification on Publications and restricts VERIFIED Patent edits to prosecution status only", async () => {
    vi.spyOn(researchopsApi, "listPublications").mockResolvedValue({
      count: 2,
      next: null,
      previous: null,
      results: [
        {
          id: "pub-self",
          campus_id: "camp-1",
          department_id: "dept-1",
          research_project_id: null,
          title: "Authored By Me Paper",
          publication_type: "JOURNAL",
          venue_name: "IEEE Trans",
          indexing: "SCI",
          doi: "10.1109/SELF1",
          publication_year: 2026,
          published_date: null,
          verification_status: "SUBMITTED",
          verified_by_membership_id: null,
          verified_by_name: "",
          verified_at: null,
          created_by_membership_id: "mem-dean-1",
          created_by_name: "Dr. Ananya Research",
          created_at: "2026-12-01T00:00:00Z",
          updated_at: "2026-12-01T00:00:00Z",
          authors: [
            {
              id: "pa-1",
              publication_id: "pub-self",
              author_type: "STAFF",
              membership_id: "mem-dean-1",
              student_profile_id: null,
              external_author_name: "",
              author_order: 1,
              is_corresponding: true,
              display_name: "Dr. Ananya Research",
              designation: "Dean",
              roll_number: null,
              program: null,
            },
          ],
        },
        {
          id: "pub-peer",
          campus_id: "camp-1",
          department_id: "dept-1",
          research_project_id: null,
          title: "Peer Submitted Paper",
          publication_type: "CONFERENCE",
          venue_name: "NeurIPS",
          indexing: "DBLP",
          doi: "10.5555/PEER1",
          publication_year: 2026,
          published_date: null,
          verification_status: "SUBMITTED",
          verified_by_membership_id: null,
          verified_by_name: "",
          verified_at: null,
          created_by_membership_id: "mem-other",
          created_by_name: "Dr. Peer",
          created_at: "2026-12-01T00:00:00Z",
          updated_at: "2026-12-02T00:00:00Z",
          authors: [],
        },
      ],
    });

    renderWithAuth(<ResearchOpsPublicationsPage />);
    await waitFor(() => {
      expect(screen.getByText("Authored By Me Paper")).toBeInTheDocument();
    });
    expect(screen.getByText(/Self-verify blocked/i)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^Verify$/i })).toHaveLength(1);

    cleanup();
    vi.spyOn(researchopsApi, "listPatents").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "pat-ver-1",
          campus_id: "camp-1",
          department_id: "dept-1",
          research_project_id: null,
          title: "Verified Quantum Patent",
          application_number: "20264100999",
          patent_number: "",
          jurisdiction: "IN",
          filing_date: "2026-03-01",
          grant_date: null,
          status: "FILED",
          verification_status: "VERIFIED",
          lead_inventor_membership_id: "mem-other",
          lead_inventor_name: "Dr. Peer",
          verified_by_membership_id: "mem-dean-1",
          verified_by_name: "Dr. Ananya Research",
          verified_at: "2026-04-01T00:00:00Z",
          created_by_membership_id: "mem-other",
          created_by_name: "Dr. Peer",
          document_file_id: null,
          created_at: "2026-03-01T00:00:00Z",
          updated_at: "2026-04-01T00:00:00Z",
        },
      ],
    });
    const patchPatSpy = vi
      .spyOn(researchopsApi, "updatePatent")
      .mockResolvedValue({} as researchopsApi.Patent);

    renderWithAuth(<ResearchOpsPatentsPage />);
    await waitFor(() => {
      expect(screen.getByText("Verified Quantum Patent")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /^Edit$/i })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Prosecution/i }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(/PO-M56-03 Prosecution Update/i)).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText(/Prosecution stage/i), {
      target: { value: "GRANTED" },
    });
    fireEvent.change(within(dialog).getByLabelText(/Granted patent number/i), {
      target: { value: "IN-999888" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: /Update Prosecution/i }));

    await waitFor(() => {
      expect(patchPatSpy).toHaveBeenCalledWith("pat-ver-1", {
        status: "GRANTED",
        patent_number: "IN-999888",
        grant_date: null,
        expected_updated_at: "2026-04-01T00:00:00Z",
      });
    });
  });

  it("supports Innovation TRL/prototype management, Milestones, and Lab Resources tab without 403s when authorized", async () => {
    mockNavState.params = { id: "proj-inn-1" };
    vi.spyOn(researchopsApi, "getResearchProject").mockResolvedValue({
      id: "proj-inn-1",
      campus_id: "camp-1",
      department_id: "dept-1",
      project_code: "INV-2026-01",
      title: "Edge Neural Sensor",
      description: "Low power edge inference",
      project_type: "INNOVATION",
      principal_investigator_id: "mem-dean-1",
      principal_investigator_name: "Dr. Ananya Research",
      created_by_membership_id: "mem-dean-1",
      created_by_name: "Dr. Ananya Research",
      primary_guide_name: null,
      start_date: null,
      expected_end_date: null,
      actual_end_date: null,
      status: "DRAFT",
      outcome_summary: "",
      active_members_count: 0,
      active_guides_count: 0,
      milestones_count: 1,
      funding_grants_count: 0,
      documents_count: 0,
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
      innovation_profile: {
        id: "inn-1",
        research_project_id: "proj-inn-1",
        problem_statement: "Reduce idle edge power",
        trl_level: 3,
        incubation_stage: "IDEATION",
        target_sector: "IoT",
        created_at: "2026-12-01T00:00:00Z",
        updated_at: "2026-12-01T00:00:00Z",
      },
      status_history: [],
    });
    vi.spyOn(researchopsApi, "getProjectInnovation").mockResolvedValue({
      id: "inn-1",
      research_project_id: "proj-inn-1",
      problem_statement: "Reduce idle edge power",
      trl_level: 3,
      incubation_stage: "IDEATION",
      target_sector: "IoT",
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    });
    vi.spyOn(researchopsApi, "listProjectPrototypes").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    const innPatchSpy = vi
      .spyOn(researchopsApi, "updateProjectInnovation")
      .mockResolvedValue({} as researchopsApi.InnovationProject);
    vi.spyOn(researchopsApi, "listProjectLabBookings").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "bk-1",
          tenant_id: "tenant-1",
          resource_type: "LABORATORY",
          laboratory_id: "lab-1",
          laboratory_code: "VLSI-01",
          laboratory_name: "VLSI Cleanroom",
          asset_id: null,
          asset_code: "",
          asset_name: "",
          campus_id: "camp-1",
          department_id: "dept-1",
          research_project_id: "proj-inn-1",
          research_project_code: "INV-2026-01",
          research_project_title: "Edge Neural Sensor",
          requested_by_membership_id: "mem-dean-1",
          requested_by_name: "Dr. Ananya Research",
          requested_by_email: "",
          starts_at: "2026-12-15T09:00:00Z",
          ends_at: "2026-12-15T11:00:00Z",
          purpose: "Bench validation",
          status: "APPROVED",
          impact_flagged: false,
          approvals: [],
          timeline: [],
          existing_conflict_count: 0,
          created_at: "2026-12-10T00:00:00Z",
          updated_at: "2026-12-10T00:00:00Z",
        },
      ],
    });
    const stockSpy = vi.spyOn(researchopsApi, "listProjectStockTransactions");

    const labAuthorized = buildAuth();
    labAuthorized.permissions.push("labops.laboratories.view");

    renderWithAuth(<ResearchOpsProjectWorkspacePage />, labAuthorized);
    await waitFor(() => {
      expect(screen.getByText("Edge Neural Sensor")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("tab", { name: /Innovation & Prototypes/i }));
    await waitFor(() => {
      expect(screen.getByText("TRL 3")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Edit TRL/i }));
    fireEvent.change(screen.getByLabelText(/TRL Level/i), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: /Save Innovation Profile/i }));
    await waitFor(() => {
      expect(innPatchSpy).toHaveBeenCalledWith(
        "proj-inn-1",
        expect.objectContaining({
          trl_level: 5,
          expected_updated_at: "2026-12-01T00:00:00Z",
        })
      );
    });

    fireEvent.click(screen.getByRole("tab", { name: /Lab Resources/i }));
    await waitFor(() => {
      expect(screen.getByText("VLSI Cleanroom")).toBeInTheDocument();
    });
    expect(stockSpy).not.toHaveBeenCalled();
  });

  it("proxy and SessionRefreshGate preserve ?next= across /researchops and /researchops/* while keeping /dashboard unchanged", async () => {
    const rootReq = new NextRequest("https://app.labops.local/researchops");
    const rootRes = proxy(rootReq);
    expect(rootRes.headers.get("x-middleware-request-x-labops-pathname")).toBe(
      "/researchops"
    );

    const nestedReq = new NextRequest(
      "https://app.labops.local/researchops/projects?status=DRAFT"
    );
    const nestedRes = proxy(nestedReq);
    expect(nestedRes.headers.get("x-middleware-request-x-labops-pathname")).toBe(
      "/researchops/projects?status=DRAFT"
    );

    const dashReq = new NextRequest("https://app.labops.local/dashboard");
    const dashRes = proxy(dashReq);
    expect(dashRes.headers.get("x-middleware-request-x-labops-pathname")).toBeNull();

    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async () => new Response(null, { status: 401 }))
    );

    window.history.pushState({}, "", "/researchops/patents?stage=GRANTED");
    mockNavState.pathname = "/researchops/patents";
    const gate = render(<SessionRefreshGate />);
    await waitFor(() => {
      expect(mockNavState.routerReplace).toHaveBeenCalledWith(
        "/login?next=%2Fresearchops%2Fpatents%3Fstage%3DGRANTED"
      );
    });
    gate.unmount();
  });

  it("enforces Faculty self-vs-colleague authorization and sends null when clearing campus (Findings 1 & 4)", async () => {
    const nonApproverFacultyAuth = buildAuth({
      roles: ["faculty_member"],
      membership: {
        id: "mem-self-1",
        scope_level: "DEPARTMENT",
        primary_campus_id: "camp-1",
        primary_department_id: "dept-1",
        scoped_campus_ids: ["camp-1"],
        scoped_department_ids: ["dept-1"],
        permission_version: 1,
      },
      permissions: [
        "analytics.dashboard.view",
        "researchops.profiles.manage",
        "researchops.projects.view",
      ],
    });

    // 1. Directory create candidate dropdown restricts to self unless .approve is held
    vi.spyOn(researchopsApi, "listFacultyProfiles").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(researchopsApi, "listAllResearchOpsMembers").mockResolvedValue([
      {
        id: "mem-self-1",
        full_name: "Dr. Self Faculty",
        employee_code: "SELF-01",
        primary_campus_id: "camp-1",
        primary_department_id: "dept-1",
        has_faculty_profile: false,
      },
      {
        id: "mem-colleague-2",
        full_name: "Dr. Colleague Member",
        employee_code: "PEER-02",
        primary_campus_id: "camp-1",
        primary_department_id: "dept-1",
        has_faculty_profile: false,
      },
    ]);

    renderWithAuth(<ResearchOpsFacultyPage />, nonApproverFacultyAuth);
    fireEvent.click(await screen.findByRole("button", { name: /Add Faculty Profile/i }));
    await screen.findByRole("option", { name: /Dr\. Self Faculty/i });
    expect(
      screen.queryByRole("option", { name: /Dr\. Colleague Member/i })
    ).not.toBeInTheDocument();

    // Approver sees both self and colleague candidates
    cleanup();
    renderWithAuth(<ResearchOpsFacultyPage />);
    fireEvent.click(await screen.findByRole("button", { name: /Add Faculty Profile/i }));
    await screen.findByRole("option", { name: /Dr\. Colleague Member/i });

    // 2. Detail page: colleague Edit Profile hidden for non-approver, visible for self & approver
    cleanup();
    mockNavState.params = { id: "fac-peer" };
    const peerProfile: researchopsApi.FacultyProfileAggregated = {
      id: "fac-peer",
      membership_id: "mem-colleague-2",
      full_name: "Dr. Colleague Member",
      employee_code: "PEER-02",
      campus_id: "camp-1",
      department_id: "dept-1",
      designation: "Professor",
      highest_qualification: "Ph.D.",
      research_areas: ["Optics"],
      orcid_id: "",
      scopus_id: "",
      google_scholar_url: "",
      bio: "",
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
      projects: [],
      active_projects_count: 0,
      completed_projects_count: 0,
      verified_publications_count: 0,
      submitted_publications_count: 0,
      verified_patents_count: 0,
      granted_patents_count: 0,
    };
    const getFacSpy = vi
      .spyOn(researchopsApi, "getFacultyProfile")
      .mockResolvedValue(peerProfile);

    renderWithAuth(<ResearchOpsFacultyDetailPage />, nonApproverFacultyAuth);
    await screen.findByRole("heading", { level: 1, name: "Dr. Colleague Member" });
    expect(
      screen.queryByRole("button", { name: /Edit Profile/i })
    ).not.toBeInTheDocument();

    // Approver sees Edit Profile on colleague page
    cleanup();
    renderWithAuth(<ResearchOpsFacultyDetailPage />);
    await screen.findByRole("heading", { level: 1, name: "Dr. Colleague Member" });
    expect(screen.getByRole("button", { name: /Edit Profile/i })).toBeInTheDocument();

    // Self profile allows edit & clearing optional campus sends null (not "")
    cleanup();
    mockNavState.params = { id: "fac-self" };
    getFacSpy.mockResolvedValueOnce({
      ...peerProfile,
      id: "fac-self",
      membership_id: "mem-self-1",
      full_name: "Dr. Self Faculty",
    });
    const updateFacSpy = vi
      .spyOn(researchopsApi, "updateFacultyProfile")
      .mockResolvedValue({} as researchopsApi.FacultyProfileSummary);

    renderWithAuth(<ResearchOpsFacultyDetailPage />, nonApproverFacultyAuth);
    fireEvent.click(await screen.findByRole("button", { name: /Edit Profile/i }));
    fireEvent.change(screen.getByLabelText(/Campus/i), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: /Save Profile/i }));
    await waitFor(() => {
      expect(updateFacSpy).toHaveBeenCalledWith(
        "fac-self",
        expect.objectContaining({
          campus_id: null,
          department_id: "dept-1",
        })
      );
    });
  });

  it("synchronizes outcome summary on COMPLETED transition without overwriting active user edits (Finding 2)", async () => {
    mockNavState.params = { id: "proj-sync-1" };
    const inProgressProject: researchopsApi.ResearchProjectDetail = {
      id: "proj-sync-1",
      campus_id: "camp-1",
      department_id: "dept-1",
      project_code: "RES-SYNC-1",
      title: "Synchronized Outcome Study",
      description: "Testing live state synchronization",
      project_type: "FACULTY_RESEARCH",
      principal_investigator_id: "mem-dean-1",
      principal_investigator_name: "Dr. Ananya Research",
      created_by_membership_id: "mem-dean-1",
      created_by_name: "Dr. Ananya Research",
      primary_guide_name: null,
      start_date: "2026-01-01",
      expected_end_date: "2026-12-31",
      actual_end_date: null,
      status: "IN_PROGRESS",
      outcome_summary: "Initial draft summary",
      active_members_count: 1,
      active_guides_count: 0,
      milestones_count: 0,
      funding_grants_count: 0,
      documents_count: 0,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
      innovation_profile: null,
      status_history: [],
    };
    const completedProject: researchopsApi.ResearchProjectDetail = {
      ...inProgressProject,
      status: "COMPLETED",
      actual_end_date: "2026-12-12",
      outcome_summary: "Official completion verdict",
      updated_at: "2026-12-12T08:00:00Z",
    };

    const getProjSpy = vi
      .spyOn(researchopsApi, "getResearchProject")
      .mockResolvedValue(inProgressProject);
    const patchProjSpy = vi
      .spyOn(researchopsApi, "updateResearchProject")
      .mockImplementation(async () => ({}) as researchopsApi.ResearchProjectSummary);

    renderWithAuth(<ResearchOpsProjectWorkspacePage />);
    await waitFor(() => {
      expect(screen.getByLabelText(/Outcome narrative/i)).toHaveValue(
        "Initial draft summary"
      );
    });

    // Unsaved typing must survive unrelated re-renders when server outcome hasn't changed
    fireEvent.change(screen.getByLabelText(/Outcome narrative/i), {
      target: { value: "Unsaved typing in progress" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Edit Metadata/i }));
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: /Cancel/i })
    );
    expect(screen.getByLabelText(/Outcome narrative/i)).toHaveValue(
      "Unsaved typing in progress"
    );

    // Transition to COMPLETED with server-updated outcome_summary
    getProjSpy.mockResolvedValue(completedProject);
    fireEvent.click(screen.getByRole("button", { name: /Transition Status/i }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/Target status/i), {
      target: { value: "COMPLETED" },
    });
    fireEvent.change(within(dialog).getByLabelText(/Outcome summary/i), {
      target: { value: "Official completion verdict" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: /Apply Status Change/i }));

    await waitFor(() => {
      expect(
        screen.queryByRole("button", { name: /Edit Metadata/i })
      ).not.toBeInTheDocument();
    });
    await waitFor(() => {
      expect(screen.getByLabelText(/Outcome narrative/i)).toHaveValue(
        "Official completion verdict"
      );
    });

    // Saving again appends onto newly synced summary rather than reverting to stale value
    fireEvent.change(screen.getByLabelText(/Outcome narrative/i), {
      target: { value: "Official completion verdict + Patent #12" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save Outcome Summary/i }));
    await waitFor(() => {
      expect(patchProjSpy).toHaveBeenLastCalledWith("proj-sync-1", {
        outcome_summary: "Official completion verdict + Patent #12",
        expected_updated_at: "2026-12-12T08:00:00Z",
      });
    });
  });

  it("enforces Project ownership, PI direct-start, APPROVED exemption, and COMPLETED lock UI rules (Finding 3)", () => {
    const baseProject: researchopsApi.ResearchProjectDetail = {
      id: "proj-auth-1",
      campus_id: "camp-1",
      department_id: "dept-1",
      project_code: "RES-AUTH-1",
      title: "Ownership Policy Project",
      description: "",
      project_type: "FACULTY_RESEARCH",
      principal_investigator_id: "mem-pi-2",
      principal_investigator_name: "Dr. PI Two",
      created_by_membership_id: "mem-creator-1",
      created_by_name: "Dr. Creator One",
      primary_guide_name: null,
      start_date: null,
      expected_end_date: null,
      actual_end_date: null,
      status: "DRAFT",
      outcome_summary: "Summary",
      active_members_count: 0,
      active_guides_count: 0,
      milestones_count: 0,
      funding_grants_count: 0,
      documents_count: 0,
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
      innovation_profile: null,
      status_history: [],
    };
    const updateOnlyPerms = ["researchops.projects.view", "researchops.projects.update"];

    // 1. Creator who is NOT PI: can edit metadata, DRAFT allows PROPOSED but NOT IN_PROGRESS
    renderWithAuth(
      <ProjectOverviewAndLifecycleTab project={baseProject} onMutated={vi.fn()} />,
      buildAuth({
        roles: ["faculty_member"],
        membership: {
          id: "mem-creator-1",
          scope_level: "DEPARTMENT",
          primary_campus_id: "camp-1",
          primary_department_id: "dept-1",
          scoped_campus_ids: ["camp-1"],
          scoped_department_ids: ["dept-1"],
          permission_version: 1,
        },
        permissions: updateOnlyPerms,
      })
    );
    expect(screen.getByRole("button", { name: /Edit Metadata/i })).toBeInTheDocument();
    expect(screen.getByLabelText(/Outcome narrative/i)).not.toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /Transition Status/i }));
    expect(screen.getByRole("option", { name: "PROPOSED" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "IN_PROGRESS" })).not.toBeInTheDocument();

    // 2. Principal Investigator (even if not creator): DRAFT allows both PROPOSED & IN_PROGRESS
    cleanup();
    renderWithAuth(
      <ProjectOverviewAndLifecycleTab project={baseProject} onMutated={vi.fn()} />,
      buildAuth({
        roles: ["faculty_member"],
        membership: {
          id: "mem-pi-2",
          scope_level: "DEPARTMENT",
          primary_campus_id: "camp-1",
          primary_department_id: "dept-1",
          scoped_campus_ids: ["camp-1"],
          scoped_department_ids: ["dept-1"],
          permission_version: 1,
        },
        permissions: updateOnlyPerms,
      })
    );
    expect(screen.getByRole("button", { name: /Edit Metadata/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Transition Status/i }));
    expect(screen.getByRole("option", { name: "IN_PROGRESS" })).toBeInTheDocument();

    // 3. Non-owner faculty member on DRAFT: Edit Metadata, Transition, and Outcome save are hidden/disabled
    cleanup();
    const peerAuth = buildAuth({
      roles: ["faculty_member"],
      membership: {
        id: "mem-peer-3",
        scope_level: "DEPARTMENT",
        primary_campus_id: "camp-1",
        primary_department_id: "dept-1",
        scoped_campus_ids: ["camp-1"],
        scoped_department_ids: ["dept-1"],
        permission_version: 1,
      },
      permissions: updateOnlyPerms,
    });
    renderWithAuth(
      <ProjectOverviewAndLifecycleTab project={baseProject} onMutated={vi.fn()} />,
      peerAuth
    );
    expect(
      screen.queryByRole("button", { name: /Edit Metadata/i })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Transition Status/i })
    ).not.toBeInTheDocument();
    expect(screen.getByLabelText(/Outcome narrative/i)).toBeDisabled();

    // 4. Non-owner faculty member on APPROVED: structural edits blocked, IN_PROGRESS start allowed
    cleanup();
    renderWithAuth(
      <ProjectOverviewAndLifecycleTab
        project={{ ...baseProject, status: "APPROVED" }}
        onMutated={vi.fn()}
      />,
      peerAuth
    );
    expect(
      screen.queryByRole("button", { name: /Edit Metadata/i })
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Transition Status/i }));
    expect(screen.getByRole("option", { name: "IN_PROGRESS" })).toBeInTheDocument();

    // 5. Approver on peer PROPOSED project: Edit Metadata & review targets visible
    cleanup();
    renderWithAuth(
      <ProjectOverviewAndLifecycleTab
        project={{ ...baseProject, status: "PROPOSED" }}
        onMutated={vi.fn()}
      />,
      buildAuth({
        roles: ["research_coordinator"],
        membership: {
          id: "mem-approver-9",
          scope_level: "DEPARTMENT",
          primary_campus_id: "camp-1",
          primary_department_id: "dept-1",
          scoped_campus_ids: ["camp-1"],
          scoped_department_ids: ["dept-1"],
          permission_version: 1,
        },
        permissions: ["researchops.projects.view", "researchops.projects.approve"],
      })
    );
    expect(screen.getByRole("button", { name: /Edit Metadata/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Transition Status/i }));
    expect(screen.getByRole("option", { name: "APPROVED" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "REJECTED" })).toBeInTheDocument();

    // 6. Completed project locks metadata while still permitting creator outcome edits
    cleanup();
    renderWithAuth(
      <ProjectOverviewAndLifecycleTab
        project={{ ...baseProject, status: "COMPLETED" }}
        onMutated={vi.fn()}
      />,
      buildAuth({
        membership: {
          id: "mem-creator-1",
          scope_level: "DEPARTMENT",
          primary_campus_id: "camp-1",
          primary_department_id: "dept-1",
          scoped_campus_ids: ["camp-1"],
          scoped_department_ids: ["dept-1"],
          permission_version: 1,
        },
        permissions: updateOnlyPerms,
      })
    );
    expect(
      screen.queryByRole("button", { name: /Edit Metadata/i })
    ).not.toBeInTheDocument();
    expect(screen.getByLabelText(/Outcome narrative/i)).not.toBeDisabled();
  });

  it("drives Documents 3-step upload/attach, 160-char title validation, download, unlink, and Funding pagination", async () => {
    mockNavState.params = { id: "proj-doc-1" };
    vi.spyOn(researchopsApi, "getResearchProject").mockResolvedValue({
      id: "proj-doc-1",
      campus_id: "camp-1",
      department_id: "dept-1",
      project_code: "RES-DOC-1",
      title: "Documents & Ledger Pagination Study",
      description: "",
      project_type: "FACULTY_RESEARCH",
      principal_investigator_id: "mem-dean-1",
      principal_investigator_name: "Dr. Ananya Research",
      created_by_membership_id: "mem-dean-1",
      created_by_name: "Dr. Ananya Research",
      primary_guide_name: null,
      start_date: null,
      expected_end_date: null,
      actual_end_date: null,
      status: "IN_PROGRESS",
      outcome_summary: "",
      active_members_count: 1,
      active_guides_count: 0,
      milestones_count: 0,
      funding_grants_count: 1,
      documents_count: 1,
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
      innovation_profile: null,
      status_history: [],
    });
    vi.spyOn(researchopsApi, "listProjectMilestones").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(researchopsApi, "listProjectDocuments").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "pdoc-1",
          research_project_id: "proj-doc-1",
          milestone_id: null,
          milestone_title: null,
          file_record_id: "file-existing-1",
          document_type: "PROPOSAL",
          title: "Approved Proposal PDF",
          original_filename: "proposal.pdf",
          mime_type: "application/pdf",
          size_bytes: 2048,
          upload_status: "AVAILABLE",
          scan_status: "CLEAN",
          created_at: "2026-12-05T00:00:00Z",
        },
      ],
    });
    const uploadSpy = vi
      .spyOn(researchopsApi, "uploadProjectDocumentFile")
      .mockResolvedValue({
        id: "file-new-1",
        original_filename: "ethics.pdf",
        mime_type: "application/pdf",
        size_bytes: 4096,
        upload_status: "AVAILABLE",
        scan_status: "CLEAN",
        created_at: "2026-12-13T00:00:00Z",
      } as unknown as FileRecordItem);
    const attachSpy = vi
      .spyOn(researchopsApi, "attachProjectDocument")
      .mockResolvedValue({} as researchopsApi.ProjectDocument);
    const dlSpy = vi
      .spyOn(researchopsApi, "getProjectDocumentDownloadUrl")
      .mockResolvedValue({
        download_url: "https://files.example.edu/proposal.pdf",
        expires_in: 300,
      } as unknown as researchopsApi.ProjectDocumentDownloadUrlResponse);
    const unlinkSpy = vi
      .spyOn(researchopsApi, "unlinkProjectDocument")
      .mockResolvedValue(undefined);
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);

    renderWithAuth(<ResearchOpsProjectWorkspacePage />);
    fireEvent.click(await screen.findByRole("tab", { name: /Documents/i }));
    await screen.findByText("Approved Proposal PDF");

    // Download & Unlink flows
    fireEvent.click(screen.getByRole("button", { name: /^Download$/i }));
    await waitFor(() => {
      expect(dlSpy).toHaveBeenCalledWith("proj-doc-1", "pdoc-1");
      expect(openSpy).toHaveBeenCalledWith(
        "https://files.example.edu/proposal.pdf",
        "_blank",
        "noopener,noreferrer"
      );
    });

    fireEvent.click(screen.getByRole("button", { name: /^Unlink$/i }));
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", {
        name: /Unlink Document/i,
      })
    );
    await waitFor(() => {
      expect(unlinkSpy).toHaveBeenCalledWith("proj-doc-1", "pdoc-1");
    });

    // Upload validation (>160 chars rejected) then valid 3-step upload & attach
    fireEvent.click(screen.getByRole("button", { name: /Upload Document/i }));
    const uploadDialog = screen.getByRole("dialog");
    const pdfFile = new File(["%PDF-1.4"], "ethics.pdf", { type: "application/pdf" });
    fireEvent.change(within(uploadDialog).getByLabelText(/Document file/i), {
      target: { files: [pdfFile] },
    });
    fireEvent.change(within(uploadDialog).getByLabelText(/Document title/i), {
      target: { value: "x".repeat(161) },
    });
    fireEvent.click(
      within(uploadDialog).getByRole("button", { name: /Upload & Attach/i })
    );
    await waitFor(() => {
      expect(
        within(uploadDialog).getByText(/must not exceed 160 characters/i)
      ).toBeInTheDocument();
    });
    expect(uploadSpy).not.toHaveBeenCalled();

    fireEvent.change(within(uploadDialog).getByLabelText(/Document title/i), {
      target: { value: "  Ethics Board Clearance  " },
    });
    fireEvent.change(within(uploadDialog).getByLabelText(/Document type/i), {
      target: { value: "ETHICS" },
    });
    fireEvent.click(
      within(uploadDialog).getByRole("button", { name: /Upload & Attach/i })
    );
    await waitFor(() => {
      expect(uploadSpy).toHaveBeenCalledWith({
        projectId: "proj-doc-1",
        file: pdfFile,
        milestoneId: null,
      });
      expect(attachSpy).toHaveBeenCalledWith("proj-doc-1", {
        file_record_id: "file-new-1",
        milestone_id: null,
        document_type: "ETHICS",
        title: "Ethics Board Clearance",
      });
    });

    // Funding server pagination verification
    vi.spyOn(researchopsApi, "listProjectFundings").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "grant-pag-1",
          research_project_id: "proj-doc-1",
          funding_agency: "DST Grant",
          source_type: "GOVERNMENT_GRANT",
          sanction_reference: "DST-99",
          sanctioned_date: "2026-01-01",
          allocated_amount_paise: 1000000,
          currency: "INR",
          status: "ACTIVE",
          created_at: "2026-01-01T00:00:00Z",
          disbursed_paise: 500000,
          spent_paise: 0,
          remaining_allocated_paise: 500000,
          cash_in_hand_paise: 500000,
        },
      ],
    });
    const txListSpy = vi
      .spyOn(researchopsApi, "listFundingTransactions")
      .mockResolvedValue({
        count: 35,
        next: "?page=2",
        previous: null,
        results: [],
      });

    fireEvent.click(screen.getByRole("tab", { name: /Funding/i }));
    await waitFor(() => {
      expect(txListSpy).toHaveBeenCalledWith("grant-pag-1", {
        transaction_type: undefined,
        page: 1,
        page_size: 20,
      });
    });
    const nextPageBtn = await screen.findByRole("button", { name: /Next page/i });
    fireEvent.click(nextPageBtn);
    await waitFor(() => {
      expect(txListSpy).toHaveBeenLastCalledWith("grant-pag-1", {
        transaction_type: undefined,
        page: 2,
        page_size: 20,
      });
    });
  });

  it("validates Publication and Patent rejection remarks, rotates Idempotency-Key, and submits REJECTED -> SUBMITTED resubmissions", async () => {
    vi.spyOn(researchopsApi, "listPublications").mockResolvedValue({
      count: 2,
      next: null,
      previous: null,
      results: [
        {
          id: "pub-sub-1",
          campus_id: "camp-1",
          department_id: "dept-1",
          research_project_id: null,
          title: "Peer Review Candidate Paper",
          publication_type: "JOURNAL",
          venue_name: "IEEE Access",
          indexing: "SCI",
          doi: "10.1109/CAND1",
          publication_year: 2026,
          published_date: null,
          verification_status: "SUBMITTED",
          verified_by_membership_id: null,
          verified_by_name: "",
          verified_at: null,
          created_by_membership_id: "mem-other",
          created_by_name: "Dr. Other",
          created_at: "2026-12-01T00:00:00Z",
          updated_at: "2026-12-02T00:00:00Z",
          authors: [],
        },
        {
          id: "pub-rej-1",
          campus_id: "camp-1",
          department_id: "dept-1",
          research_project_id: null,
          title: "Corrected Rejected Paper",
          publication_type: "CONFERENCE",
          venue_name: "ICML",
          indexing: "",
          doi: "",
          publication_year: 2026,
          published_date: null,
          verification_status: "REJECTED",
          verified_by_membership_id: "mem-other",
          verified_by_name: "Dr. Reviewer",
          verified_at: "2026-12-03T00:00:00Z",
          created_by_membership_id: "mem-dean-1",
          created_by_name: "Dr. Ananya Research",
          created_at: "2026-12-01T00:00:00Z",
          updated_at: "2026-12-03T00:00:00Z",
          authors: [],
        },
      ],
    });
    const verifyPubSpy = vi
      .spyOn(researchopsApi, "verifyPublication")
      .mockRejectedValueOnce(new Error("Transient gateway timeout"))
      .mockRejectedValueOnce(new Error("Transient validation retry"))
      .mockResolvedValue({} as researchopsApi.Publication);
    const resubPubSpy = vi
      .spyOn(researchopsApi, "resubmitPublication")
      .mockResolvedValue({} as researchopsApi.Publication);

    // Caller without publications.verify cannot see Verify / Reject on peer paper
    renderWithAuth(
      <ResearchOpsPublicationsPage />,
      buildAuth({
        roles: ["faculty_member"],
        permissions: ["researchops.projects.view", "researchops.publications.manage"],
      })
    );
    await screen.findByText("Peer Review Candidate Paper");
    expect(
      screen.queryByRole("button", { name: /^(Verify|Reject)$/i })
    ).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Resubmit$/i })).toBeInTheDocument();

    cleanup();
    renderWithAuth(<ResearchOpsPublicationsPage />);
    await screen.findByText("Peer Review Candidate Paper");

    // Verify rejection requires non-empty remarks
    fireEvent.click(screen.getByRole("button", { name: /^Reject$/i }));
    const pubVerDlg = screen.getByRole("dialog");
    fireEvent.change(within(pubVerDlg).getByLabelText(/Reviewer remarks/i), {
      target: { value: "   " },
    });
    fireEvent.click(within(pubVerDlg).getByRole("button", { name: /Submit Decision/i }));
    await waitFor(() => {
      expect(
        within(pubVerDlg).getByText(/Remarks are required when rejecting a publication/i)
      ).toBeInTheDocument();
    });
    expect(verifyPubSpy).not.toHaveBeenCalled();

    // Retry with identical payload reuses key; editing remarks rotates key
    fireEvent.change(within(pubVerDlg).getByLabelText(/Reviewer remarks/i), {
      target: { value: "Verify publisher DOI" },
    });
    fireEvent.click(within(pubVerDlg).getByRole("button", { name: /Submit Decision/i }));
    await waitFor(() => {
      expect(verifyPubSpy).toHaveBeenCalledTimes(1);
    });
    fireEvent.click(within(pubVerDlg).getByRole("button", { name: /Submit Decision/i }));
    await waitFor(() => {
      expect(verifyPubSpy).toHaveBeenCalledTimes(2);
    });
    const keyAttempt1 = verifyPubSpy.mock.calls[0]?.[2]?.idempotencyKey;
    const keyAttempt2 = verifyPubSpy.mock.calls[1]?.[2]?.idempotencyKey;
    expect(keyAttempt1).toBeTruthy();
    expect(keyAttempt2).toBe(keyAttempt1);

    fireEvent.change(within(pubVerDlg).getByLabelText(/Reviewer remarks/i), {
      target: { value: "Verify publisher DOI & volume" },
    });
    fireEvent.click(within(pubVerDlg).getByRole("button", { name: /Submit Decision/i }));
    await waitFor(() => {
      expect(verifyPubSpy).toHaveBeenCalledTimes(3);
    });
    const keyAttempt3 = verifyPubSpy.mock.calls[2]?.[2]?.idempotencyKey;
    expect(keyAttempt3).toBeTruthy();
    expect(keyAttempt3).not.toBe(keyAttempt1);
    expect(verifyPubSpy).toHaveBeenLastCalledWith(
      "pub-sub-1",
      {
        decision: "REJECTED",
        remarks: "Verify publisher DOI & volume",
        expected_updated_at: "2026-12-02T00:00:00Z",
      },
      { idempotencyKey: keyAttempt3 }
    );

    // Resubmit REJECTED publication
    fireEvent.click(await screen.findByRole("button", { name: /^Resubmit$/i }));
    const pubResubDlg = screen.getByRole("dialog");
    fireEvent.change(within(pubResubDlg).getByLabelText(/Resubmission note/i), {
      target: { value: "Attached IEEE Xplore DOI" },
    });
    fireEvent.click(
      within(pubResubDlg).getByRole("button", { name: /Resubmit for Verification/i })
    );
    await waitFor(() => {
      expect(resubPubSpy).toHaveBeenCalledWith(
        "pub-rej-1",
        {
          remarks: "Attached IEEE Xplore DOI",
          expected_updated_at: "2026-12-03T00:00:00Z",
        },
        { idempotencyKey: expect.any(String) }
      );
    });

    // Patents verification remarks validation & REJECTED -> SUBMITTED resubmission
    cleanup();
    vi.spyOn(researchopsApi, "listPatents").mockResolvedValue({
      count: 2,
      next: null,
      previous: null,
      results: [
        {
          id: "pat-sub-1",
          campus_id: "camp-1",
          department_id: "dept-1",
          research_project_id: null,
          title: "Submitted Sensor Patent",
          application_number: "202641001",
          patent_number: "",
          jurisdiction: "IN",
          filing_date: "2026-04-01",
          grant_date: null,
          status: "FILED",
          verification_status: "SUBMITTED",
          lead_inventor_membership_id: "mem-other",
          lead_inventor_name: "Dr. Other",
          verified_by_membership_id: null,
          verified_by_name: "",
          verified_at: null,
          created_by_membership_id: "mem-other",
          created_by_name: "Dr. Other",
          document_file_id: null,
          created_at: "2026-04-01T00:00:00Z",
          updated_at: "2026-04-02T00:00:00Z",
        },
        {
          id: "pat-rej-1",
          campus_id: "camp-1",
          department_id: "dept-1",
          research_project_id: null,
          title: "Corrected Patent Filing",
          application_number: "202641002",
          patent_number: "",
          jurisdiction: "IN",
          filing_date: "2026-04-01",
          grant_date: null,
          status: "FILED",
          verification_status: "REJECTED",
          lead_inventor_membership_id: "mem-dean-1",
          lead_inventor_name: "Dr. Ananya Research",
          verified_by_membership_id: "mem-other",
          verified_by_name: "Dr. Reviewer",
          verified_at: "2026-04-05T00:00:00Z",
          created_by_membership_id: "mem-dean-1",
          created_by_name: "Dr. Ananya Research",
          document_file_id: null,
          created_at: "2026-04-01T00:00:00Z",
          updated_at: "2026-04-05T00:00:00Z",
        },
      ],
    });
    const verifyPatSpy = vi
      .spyOn(researchopsApi, "verifyPatent")
      .mockResolvedValue({} as researchopsApi.Patent);
    const resubPatSpy = vi
      .spyOn(researchopsApi, "resubmitPatent")
      .mockResolvedValue({} as researchopsApi.Patent);

    renderWithAuth(<ResearchOpsPatentsPage />);
    await screen.findByText("Submitted Sensor Patent");
    fireEvent.click(screen.getByRole("button", { name: /^Reject$/i }));
    const patVerDlg = screen.getByRole("dialog");
    fireEvent.change(within(patVerDlg).getByLabelText(/Reviewer remarks/i), {
      target: { value: " " },
    });
    fireEvent.click(within(patVerDlg).getByRole("button", { name: /Submit Decision/i }));
    await waitFor(() => {
      expect(
        within(patVerDlg).getByText(/Remarks are required when rejecting a patent/i)
      ).toBeInTheDocument();
    });
    expect(verifyPatSpy).not.toHaveBeenCalled();

    fireEvent.change(within(patVerDlg).getByLabelText(/Reviewer remarks/i), {
      target: { value: "Provide IPO receipt" },
    });
    fireEvent.click(within(patVerDlg).getByRole("button", { name: /Submit Decision/i }));
    await waitFor(() => {
      expect(verifyPatSpy).toHaveBeenCalledWith(
        "pat-sub-1",
        {
          decision: "REJECTED",
          remarks: "Provide IPO receipt",
          expected_updated_at: "2026-04-02T00:00:00Z",
        },
        { idempotencyKey: expect.any(String) }
      );
    });

    fireEvent.click(await screen.findByRole("button", { name: /^Resubmit$/i }));
    const patResubDlg = screen.getByRole("dialog");
    fireEvent.change(within(patResubDlg).getByLabelText(/Resubmission note/i), {
      target: { value: "Uploaded signed Form-1 receipt" },
    });
    fireEvent.click(
      within(patResubDlg).getByRole("button", { name: /Resubmit Patent Filing/i })
    );
    await waitFor(() => {
      expect(resubPatSpy).toHaveBeenCalledWith(
        "pat-rej-1",
        {
          remarks: "Uploaded signed Form-1 receipt",
          expected_updated_at: "2026-04-05T00:00:00Z",
        },
        { idempotencyKey: expect.any(String) }
      );
    });
  });
});
