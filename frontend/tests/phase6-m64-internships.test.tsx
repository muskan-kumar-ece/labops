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
    pathname: "/industryops/internships",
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

import IndustryOpsInternshipsPage from "@/app/(platform)/industryops/internships/page";
import { AppShell } from "@/components/layout/AppShell";
import { LabOpsClientError } from "@/lib/api/errors";
import * as industryopsApi from "@/lib/api/industryops";
import { AuthProvider } from "@/lib/auth/context";
import { AuthContextPayload } from "@/lib/auth/types";
import { proxy } from "@/proxy";

function buildAuth(overrides: Partial<AuthContextPayload> = {}): AuthContextPayload {
  return {
    user: {
      id: "user-po-1",
      email: "placement@iit.edu",
      full_name: "Arjun PlacementOfficer",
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
      id: "mem-po-1",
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
    roles: ["placement_officer"],
    permissions: ["industryops.companies.view", "industryops.internships.manage"],
    requires_mfa: false,
    mfa_verified: true,
    session_id: "sess-po-1",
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

const ACTIVE_COMPANY: industryopsApi.CompanyRecord = {
  id: "comp-1",
  tenant_id: "tenant-1",
  name: "Vega Silicon Pvt Ltd",
  industry_sector: "Semiconductors",
  website: "",
  city: "Bengaluru",
  address: "",
  status: "ACTIVE",
  owner_membership_id: "mem-po-1",
  owner_name: "Arjun PlacementOfficer",
  owner_employee_code: "EMP-1",
  primary_contact_id: null,
  primary_contact_name: null,
  primary_contact_designation: null,
  contacts_count: 0,
  active_contacts_count: 0,
  interactions_count: 0,
  documents_count: 0,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const INACTIVE_COMPANY: industryopsApi.CompanyRecord = {
  ...ACTIVE_COMPANY,
  id: "comp-inactive",
  name: "Dormant Legacy Corp",
  status: "INACTIVE",
};

const SAMPLE_OPPORTUNITY: industryopsApi.InternshipOpportunityRecord = {
  id: "opp-1",
  tenant_id: "tenant-1",
  company_id: "comp-1",
  company_name: "Vega Silicon Pvt Ltd",
  company_status: "ACTIVE",
  mou_id: null,
  mou_reference_number: null,
  department_id: "dept-1",
  department_name: "Computer Science",
  campus_id: "camp-1",
  title: "VLSI Verification Intern",
  description: "RTL simulation and UVa verification.",
  openings_count: 5,
  selected_count: 3,
  remaining_openings: 2,
  stipend_paise: 2000000,
  application_deadline: "2026-12-31",
  source_channel: "INTERNAL_OFFICER",
  status: "OPEN",
  created_by_membership_id: "mem-po-1",
  applications_count: 4,
  created_at: "2026-02-01T09:00:00Z",
  updated_at: "2026-02-01T09:00:00Z",
};

const SAMPLE_STUDENT: industryopsApi.IndustryOpsStudentSelectorRecord = {
  id: "stu-1",
  roll_number: "CS22B001",
  full_name: "Aarav Verma",
  campus_id: "camp-1",
  department_id: "dept-1",
  program: "B.Tech CSE",
  current_semester: 7,
  graduation_year: 2027,
  status: "ACTIVE",
};

const SAMPLE_APPLICATION: industryopsApi.InternshipApplicationRecord = {
  id: "app-1",
  tenant_id: "tenant-1",
  opportunity_id: "opp-1",
  opportunity_title: "VLSI Verification Intern",
  opportunity_status: "OPEN",
  company_id: "comp-1",
  company_name: "Vega Silicon Pvt Ltd",
  department_id: "dept-1",
  campus_id: "camp-1",
  student_profile_id: "stu-1",
  status: "SHORTLISTED",
  applied_at: "2026-02-05T10:00:00Z",
  recorded_by_membership_id: "mem-po-1",
  notes: "Cleared screening test.",
  student_internship_id: null,
  created_at: "2026-02-05T10:00:00Z",
  updated_at: "2026-02-05T10:00:00Z",
};

const SAMPLE_PLACEMENT: industryopsApi.StudentInternshipRecord = {
  id: "place-1",
  tenant_id: "tenant-1",
  student_profile_id: "stu-1",
  company_id: "comp-1",
  company_name: "Vega Silicon Pvt Ltd",
  opportunity_id: "opp-1",
  opportunity_title: "VLSI Verification Intern",
  application_id: "app-1",
  faculty_mentor_membership_id: null,
  faculty_mentor_name: null,
  role_title: "VLSI Verification Intern",
  start_date: "2026-05-15",
  end_date: "2026-07-15",
  status: "COMPLETED",
  converted_to_full_time: true,
  certificate_file_id: "file-cert-1",
  has_certificate: true,
  certificate_filename: "aarav-cert.pdf",
  certificate_upload_status: "AVAILABLE",
  department_id: "dept-1",
  campus_id: "camp-1",
  created_at: "2026-05-01T10:00:00Z",
  updated_at: "2026-07-20T12:00:00Z",
};

function stubDefaultListApis() {
  vi.spyOn(industryopsApi, "listIndustryOpsDepartments").mockResolvedValue([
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
  ]);
  vi.spyOn(industryopsApi, "listCompanies").mockResolvedValue({
    count: 2,
    next: null,
    previous: null,
    results: [ACTIVE_COMPANY, INACTIVE_COMPANY],
  });
  vi.spyOn(industryopsApi, "listMous").mockResolvedValue({
    count: 0,
    next: null,
    previous: null,
    results: [],
  });
  vi.spyOn(industryopsApi, "listInternshipOpportunities").mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [SAMPLE_OPPORTUNITY],
  });
  vi.spyOn(industryopsApi, "listInternshipApplications").mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [SAMPLE_APPLICATION],
  });
  vi.spyOn(industryopsApi, "listStudentInternships").mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [SAMPLE_PLACEMENT],
  });
  vi.spyOn(industryopsApi, "listIndustryOpsStudents").mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [SAMPLE_STUDENT],
  });
}

describe("M6.4 IndustryOps Internships & GOV-024 Legal Gate UI", () => {
  beforeEach(() => {
    mockNavState.pathname = "/industryops/internships";
    mockNavState.params = {};
    mockNavState.searchParams = new URLSearchParams();
    mockNavState.routerPush.mockReset();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("protects /industryops/internships proxy path and strictly gates AppShell nav on industryops.internships.manage", () => {
    const req = new NextRequest("http://localhost:3000/industryops/internships");
    expect(proxy(req).headers.get("x-middleware-request-x-labops-pathname")).toBe(
      "/industryops/internships"
    );

    renderWithAuth(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      buildAuth()
    );
    expect(screen.getByRole("link", { name: "Internships" })).toHaveAttribute(
      "href",
      "/industryops/internships"
    );
    cleanup();

    // Viewer with only industryops.companies.view (without .internships.manage) must NOT see the Internships link
    renderWithAuth(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      buildAuth({
        roles: ["faculty_member"],
        permissions: ["industryops.companies.view"],
      })
    );
    expect(screen.queryByRole("link", { name: "Internships" })).toBeNull();
  });

  it("enforces fail-closed access barriers for missing permission and OWNED_ONLY scope without firing API queries", () => {
    const oppsSpy = vi.spyOn(industryopsApi, "listInternshipOpportunities");

    renderWithAuth(
      <IndustryOpsInternshipsPage />,
      buildAuth({
        roles: ["faculty_member"],
        permissions: ["industryops.companies.view"],
      })
    );
    expect(
      screen.getByRole("heading", {
        level: 1,
        name: "Internship Management Access Restricted",
      })
    ).toBeInTheDocument();
    expect(screen.getByText(/industryops\.internships\.manage/i)).toBeInTheDocument();
    expect(oppsSpy).not.toHaveBeenCalled();
    cleanup();

    renderWithAuth(
      <IndustryOpsInternshipsPage />,
      buildAuth({
        membership: {
          id: "mem-owned",
          scope_level: "OWNED_ONLY",
          primary_campus_id: "camp-1",
          primary_department_id: "dept-1",
          scoped_campus_ids: [],
          scoped_department_ids: [],
          permission_version: 1,
        },
      })
    );
    expect(screen.getByText(/OWNED_ONLY memberships are denied/i)).toBeInTheDocument();
    expect(oppsSpy).not.toHaveBeenCalled();
  });

  it("renders workspace tabs, excludes INACTIVE companies on create, exercises 9-field selector and GOV-024 notices", async () => {
    stubDefaultListApis();
    const createSpy = vi
      .spyOn(industryopsApi, "createInternshipOpportunity")
      .mockResolvedValue({
        ...SAMPLE_OPPORTUNITY,
        id: "opp-2",
        title: "SoC Firmware Intern",
        openings_count: 2,
        selected_count: 0,
        remaining_openings: 2,
        stipend_paise: 1500000,
      });

    renderWithAuth(<IndustryOpsInternshipsPage />);

    await waitFor(() => {
      expect(screen.getByText("VLSI Verification Intern")).toBeInTheDocument();
    });
    expect(screen.getByText("3 / 5 filled")).toBeInTheDocument();
    expect(screen.getByText("2 remaining")).toBeInTheDocument();

    // Open New Opportunity dialog & verify INACTIVE company is excluded
    fireEvent.click(screen.getByRole("button", { name: /New Opportunity/i }));
    const dlg = await screen.findByRole("dialog");
    expect(
      await within(dlg).findByText(/Vega Silicon Pvt Ltd \(ACTIVE\)/i)
    ).toBeInTheDocument();
    expect(within(dlg).queryByText(/Dormant Legacy Corp/i)).toBeNull();

    fireEvent.change(dlg.querySelector("#opp-create-company")!, {
      target: { value: "comp-1" },
    });
    fireEvent.change(dlg.querySelector("#opp-create-title")!, {
      target: { value: "SoC Firmware Intern" },
    });
    fireEvent.change(dlg.querySelector("#opp-create-openings")!, {
      target: { value: "2" },
    });
    fireEvent.change(dlg.querySelector("#opp-create-stipend")!, {
      target: { value: "15000" },
    });
    fireEvent.change(dlg.querySelector("#opp-create-deadline")!, {
      target: { value: "2026-12-15" },
    });
    fireEvent.click(within(dlg).getByRole("button", { name: /^Create Opportunity$/i }));

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          company_id: "comp-1",
          title: "SoC Firmware Intern",
          openings_count: 2,
          stipend_paise: 1500000,
          application_deadline: "2026-12-15",
        }),
        expect.objectContaining({ idempotencyKey: expect.any(String) })
      );
    });

    // Switch to 9-field Student Selector tab
    fireEvent.click(screen.getByRole("tab", { name: /Student Selector/i }));
    await waitFor(() => {
      expect(screen.getByText("Aarav Verma")).toBeInTheDocument();
    });
    expect(screen.getByLabelText("Student Privacy Policy Notice")).toBeInTheDocument();
    expect(screen.getByText("CS22B001")).toBeInTheDocument();

    // Switch to Applications tab -> GOV-024 gate rendered with no DOB or nomination submit form
    fireEvent.click(screen.getByRole("tab", { name: /Applications/i }));
    await waitFor(() => {
      expect(screen.getByLabelText("GOV-024 Fail-Closed Legal Gate")).toBeInTheDocument();
    });
    expect(screen.getByText("Shortlisted")).toBeInTheDocument();

    // Switch to Student Internships tab -> GOV-024 banner + PPO badge + Certificate trigger
    fireEvent.click(screen.getByRole("tab", { name: /Student Internships/i }));
    await waitFor(() => {
      expect(screen.getByText("PPO Converted")).toBeInTheDocument();
    });
    expect(screen.getByText("aarav-cert.pdf")).toBeInTheDocument();
  });

  it("validates PDF-only certificates client-side, uploads PDF when valid, and handles download URL", async () => {
    const badExt = new File(["hello"], "certificate.docx", {
      type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    });
    expect("error" in industryopsApi.validateInternshipCertificatePdfFile(badExt)).toBe(
      true
    );
    const badMime = new File(["hello"], "certificate.pdf", { type: "text/plain" });
    expect("error" in industryopsApi.validateInternshipCertificatePdfFile(badMime)).toBe(
      true
    );
    const emptyPdf = new File([], "empty.pdf", { type: "application/pdf" });
    expect("error" in industryopsApi.validateInternshipCertificatePdfFile(emptyPdf)).toBe(
      true
    );
    const goodPdf = new File(["%PDF-1.4\n%%EOF\n"], "completion.pdf", {
      type: "application/pdf",
    });
    expect(industryopsApi.validateInternshipCertificatePdfFile(goodPdf)).toEqual({
      mimeType: "application/pdf",
    });

    stubDefaultListApis();
    const uploadSpy = vi
      .spyOn(industryopsApi, "uploadAndLinkInternshipCertificatePdf")
      .mockResolvedValue({
        ...SAMPLE_PLACEMENT,
        certificate_filename: "completion.pdf",
      });
    const downloadSpy = vi
      .spyOn(industryopsApi, "getInternshipCertificateDownloadUrl")
      .mockResolvedValue({
        file_record_id: "file-cert-1",
        download_url: "https://s3.example.test/signed-cert.pdf",
        expires_in: 300,
        expires_in_seconds: 300,
        original_filename: "aarav-cert.pdf",
        mime_type: "application/pdf",
      });
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);

    renderWithAuth(<IndustryOpsInternshipsPage />);
    await waitFor(() => {
      expect(screen.getByText("VLSI Verification Intern")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("tab", { name: /Student Internships/i }));
    const certBtn = await screen.findByRole("button", { name: /^Certificate$/i });
    fireEvent.click(certBtn);

    const dlg = await screen.findByRole("dialog");
    fireEvent.click(within(dlg).getByRole("button", { name: /Download Signed PDF/i }));
    await waitFor(() => {
      expect(downloadSpy).toHaveBeenCalledWith("place-1");
      expect(openSpy).toHaveBeenCalledWith(
        "https://s3.example.test/signed-cert.pdf",
        "_blank",
        "noopener,noreferrer"
      );
    });

    const input = dlg.querySelector("#internship-cert-file") as HTMLInputElement;
    fireEvent.change(input, { target: { files: [badExt] } });
    fireEvent.click(
      within(dlg).getByRole("button", { name: /Upload & Link Certificate/i })
    );
    await waitFor(() => {
      expect(within(dlg).getByRole("alert")).toHaveTextContent(/PDF files/i);
    });
    expect(uploadSpy).not.toHaveBeenCalled();

    fireEvent.change(input, { target: { files: [goodPdf] } });
    fireEvent.click(
      within(dlg).getByRole("button", { name: /Upload & Link Certificate/i })
    );
    await waitFor(() => {
      expect(uploadSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          internshipId: "place-1",
          file: goodPdf,
          expectedUpdatedAt: SAMPLE_PLACEMENT.updated_at,
        })
      );
    });
  });

  it("honors read-only subscription grace notice and surfaces server errors inside OpportunityEditDialog", async () => {
    stubDefaultListApis();
    renderWithAuth(
      <IndustryOpsInternshipsPage />,
      buildAuth({
        subscription: {
          status: "GRACE_READ_ONLY",
          is_write_restricted: true,
          grace_period_days: 15,
          expires_at: "2026-01-01T00:00:00Z",
          grace_ends_at: "2026-01-16T00:00:00Z",
        },
      })
    );

    await waitFor(() => {
      expect(screen.getByText("VLSI Verification Intern")).toBeInTheDocument();
    });
    expect(screen.getByLabelText("Subscription Read-Only Notice")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /New Opportunity/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /^Edit$/i })).toBeDisabled();

    // Certificate dialog hides upload form during grace read-only while keeping Download button
    fireEvent.click(screen.getByRole("tab", { name: /Student Internships/i }));
    fireEvent.click(await screen.findByRole("button", { name: /^Certificate$/i }));
    const certDlg = await screen.findByRole("dialog");
    expect(
      within(certDlg).getByRole("button", { name: /Download Signed PDF/i })
    ).toBeInTheDocument();
    expect(
      within(certDlg).queryByRole("button", { name: /Upload & Link Certificate/i })
    ).toBeNull();
    cleanup();

    // Active subscription can open OpportunityEditDialog and displays backend errors in [role="alert"]
    stubDefaultListApis();
    vi.spyOn(industryopsApi, "updateInternshipOpportunity").mockRejectedValue(
      new LabOpsClientError({
        status: 409,
        code: "CONFLICT",
        message: "Cannot reduce openings below selected count (3).",
        request_id: "req-m64-1",
        timestamp: "2026-02-01T10:00:00Z",
        details: {},
        field_errors: {},
      })
    );
    renderWithAuth(<IndustryOpsInternshipsPage />);
    const editBtn = await screen.findByRole("button", { name: /^Edit$/i });
    fireEvent.click(editBtn);

    const editDlg = await screen.findByRole("dialog");
    fireEvent.click(within(editDlg).getByRole("button", { name: /Save Changes/i }));
    await waitFor(() => {
      expect(within(editDlg).getByRole("alert")).toHaveTextContent(
        /Cannot reduce openings below selected count/i
      );
    });
  });
});
