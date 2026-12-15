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
    pathname: "/industryops/companies",
    params: { id: "comp-1" } as Record<string, string>,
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

import CompanyDetailPage from "@/app/(platform)/industryops/companies/[id]/page";
import IndustryOpsCompaniesPage from "@/app/(platform)/industryops/companies/page";
import { AppShell } from "@/components/layout/AppShell";
import { LabOpsClientError } from "@/lib/api/errors";
import * as industryopsApi from "@/lib/api/industryops";
import { AuthProvider } from "@/lib/auth/context";
import { AuthContextPayload } from "@/lib/auth/types";
import { proxy } from "@/proxy";

function buildAuth(overrides: Partial<AuthContextPayload> = {}): AuthContextPayload {
  return {
    user: {
      id: "user-iro-1",
      email: "iro@iit.edu",
      full_name: "Priya IndustryOfficer",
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
    ],
    requires_mfa: false,
    mfa_verified: true,
    session_id: "sess-iro-1",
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

const SAMPLE_QUOTA: industryopsApi.CompanyQuotaSummary = {
  entitlement_key: "max_companies",
  current_usage: 1,
  limit_value: 5,
  is_unlimited: false,
  remaining: 4,
  is_configured: true,
  is_write_restricted: false,
};

const SAMPLE_COMPANY: industryopsApi.CompanyRecord = {
  id: "comp-1",
  tenant_id: "tenant-1",
  name: "Acme Semiconductors Pvt Ltd",
  industry_sector: "Semiconductors",
  website: "https://acme-semi.example.com",
  city: "Bengaluru",
  address: "100 Whitefield Main Road",
  status: "ACTIVE",
  owner_membership_id: "mem-iro-1",
  owner_name: "Priya IndustryOfficer",
  owner_employee_code: "IRO-01",
  primary_contact_id: "ct-1",
  primary_contact_name: "Kiran Rao",
  primary_contact_designation: "VP Engineering",
  contacts_count: 2,
  active_contacts_count: 1,
  interactions_count: 1,
  documents_count: 1,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-10T10:00:00Z",
};

const SAMPLE_PRIMARY_CONTACT: industryopsApi.CompanyContactRecord = {
  id: "ct-1",
  tenant_id: "tenant-1",
  company_id: "comp-1",
  full_name: "Kiran Rao",
  designation: "VP Engineering",
  department: "R&D",
  email: "kiran@acme-semi.example.com",
  phone: "+91 9845011111",
  is_primary: true,
  is_active: true,
  created_at: "2026-12-01T10:05:00Z",
  updated_at: "2026-12-01T10:05:00Z",
};

const SAMPLE_SECONDARY_CONTACT: industryopsApi.CompanyContactRecord = {
  id: "ct-2",
  tenant_id: "tenant-1",
  company_id: "comp-1",
  full_name: "Anita Sharma",
  designation: "Campus Hiring Lead",
  department: "HR",
  email: "anita@acme-semi.example.com",
  phone: "+91 9845022222",
  is_primary: false,
  is_active: true,
  created_at: "2026-12-02T10:05:00Z",
  updated_at: "2026-12-02T10:05:00Z",
};

const SAMPLE_INTERACTION: industryopsApi.CompanyInteractionRecord = {
  id: "int-1",
  tenant_id: "tenant-1",
  company_id: "comp-1",
  contact_id: "ct-1",
  contact_name: "Kiran Rao",
  contact_designation: "VP Engineering",
  interaction_type: "MEETING",
  subject: "VLSI Sponsored Lab Kickoff",
  notes: "Reviewed equipment timeline and summer internship cohorts.",
  occurred_at: "2026-12-08T11:30:00Z",
  logged_by_membership_id: "mem-iro-1",
  logged_by_name: "Priya IndustryOfficer",
  logged_by_employee_code: "IRO-01",
  created_at: "2026-12-08T12:00:00Z",
};

const SAMPLE_DOCUMENT: industryopsApi.CompanyDocumentRecord = {
  id: "doc-1",
  tenant_id: "tenant-1",
  company_id: "comp-1",
  mou_id: null,
  sponsored_project_id: null,
  file_record_id: "file-1",
  title: "Corporate Partnership Profile 2026",
  original_filename: "acme-profile.pdf",
  mime_type: "application/pdf",
  size_bytes: 204800,
  upload_status: "AVAILABLE",
  scan_status: "CLEAN",
  uploaded_by_membership_id: "mem-iro-1",
  uploaded_by_name: "Priya IndustryOfficer",
  created_at: "2026-12-09T09:00:00Z",
};

describe("M6.2 IndustryOps Company Portfolio Frontend", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    mockNavState.pathname = "/industryops/companies";
    mockNavState.params = { id: "comp-1" };
    mockNavState.searchParams = new URLSearchParams();
  });

  afterEach(() => {
    cleanup();
  });

  it("forwards x-labops-pathname in proxy SSR gate across /industryops routes", () => {
    const req = new NextRequest(
      "https://labops.test/industryops/companies?status=ACTIVE"
    );
    const res = proxy(req);
    expect(res.headers.get("x-middleware-request-x-labops-pathname")).toBe(
      "/industryops/companies?status=ACTIVE"
    );

    const reqDetail = new NextRequest("https://labops.test/industryops/companies/comp-1");
    const resDetail = proxy(reqDetail);
    expect(resDetail.headers.get("x-middleware-request-x-labops-pathname")).toBe(
      "/industryops/companies/comp-1"
    );
  });

  it("gates AppShell Industry Partners navigation entry strictly by permission", () => {
    renderWithAuth(
      <AppShell>
        <div>Workspace content</div>
      </AppShell>,
      buildAuth({ permissions: ["industryops.companies.view"] })
    );
    expect(
      screen.getAllByRole("link", { name: /Industry Partners/i }).length
    ).toBeGreaterThan(0);

    cleanup();
    renderWithAuth(
      <AppShell>
        <div>Workspace content</div>
      </AppShell>,
      buildAuth({ permissions: ["labops.assets.view"] })
    );
    expect(screen.queryByRole("link", { name: /Industry Partners/i })).toBeNull();
  });

  it("renders directory, quota strip, filters, permission controls & handles quota/duplicate errors cleanly", async () => {
    vi.spyOn(industryopsApi, "getCompanyQuota").mockResolvedValue(SAMPLE_QUOTA);
    const listSpy = vi.spyOn(industryopsApi, "listCompanies").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_COMPANY],
    });
    vi.spyOn(industryopsApi, "listIndustryOpsCandidateMembers").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "mem-iro-1",
          full_name: "Priya IndustryOfficer",
          employee_code: "IRO-01",
          primary_campus_id: "camp-1",
          primary_department_id: "dept-1",
        },
      ],
    });

    renderWithAuth(<IndustryOpsCompaniesPage />);

    await waitFor(() => {
      expect(screen.getByText("Acme Semiconductors Pvt Ltd")).toBeInTheDocument();
    });
    expect(screen.getByText("1 / 5")).toBeInTheDocument();
    expect(screen.getByText(/4 slots remaining/i)).toBeInTheDocument();

    // Filter triggers API reload and Clear button resets
    fireEvent.change(screen.getByLabelText(/Status/i), {
      target: { value: "PROSPECT" },
    });
    await waitFor(() => {
      expect(listSpy).toHaveBeenLastCalledWith(
        expect.objectContaining({ status: "PROSPECT" })
      );
    });
    fireEvent.click(screen.getByRole("button", { name: /Clear/i }));
    await waitFor(() => {
      expect(listSpy).toHaveBeenLastCalledWith(
        expect.objectContaining({ status: undefined })
      );
    });

    // Open Register Company dialog and test 409 DUPLICATE_RESOURCE single alert
    vi.spyOn(industryopsApi, "createCompany").mockRejectedValueOnce(
      new LabOpsClientError({
        code: "DUPLICATE_RESOURCE",
        message: "A partner company named 'Acme' already exists in this institution.",
        status: 409,
        request_id: "req_dup_001",
        timestamp: "2026-12-15T00:00:00Z",
        details: {},
        field_errors: {},
      })
    );

    fireEvent.click(screen.getByRole("button", { name: /Register Company/i }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/Company Name/i), {
      target: { value: "Acme Semiconductors Pvt Ltd" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: /Register Partner/i }));

    await waitFor(() => {
      expect(within(dialog).getByText(/req_dup_001/i)).toBeInTheDocument();
    });
    expect(within(dialog).getAllByRole("alert")).toHaveLength(1);

    // Read-only user sees listing without create/deactivate controls
    cleanup();
    renderWithAuth(
      <IndustryOpsCompaniesPage />,
      buildAuth({
        roles: ["faculty_member"],
        permissions: ["industryops.companies.view"],
      })
    );
    await waitFor(() => {
      expect(screen.getByText("Acme Semiconductors Pvt Ltd")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /Register Company/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Deactivate/i })).toBeNull();
  });

  it("renders recoverable directory error state and blocks unprivileged viewers", async () => {
    renderWithAuth(
      <IndustryOpsCompaniesPage />,
      buildAuth({ roles: ["lab_technician"], permissions: ["labops.assets.view"] })
    );
    expect(screen.getByText(/industryops\.companies\.view/i)).toBeInTheDocument();

    cleanup();
    vi.spyOn(industryopsApi, "getCompanyQuota").mockResolvedValue(SAMPLE_QUOTA);
    vi.spyOn(industryopsApi, "listCompanies").mockRejectedValueOnce(
      new LabOpsClientError({
        code: "INTERNAL_ERROR",
        message: "Temporary directory outage",
        status: 500,
        request_id: "req_err_500",
        timestamp: "2026-12-15T00:00:00Z",
        details: {},
        field_errors: {},
      })
    );
    renderWithAuth(<IndustryOpsCompaniesPage />);
    await waitFor(() => {
      expect(screen.getByText(/req_err_500/i)).toBeInTheDocument();
    });
  });

  it("operates detail workspace tabs: contacts (409 RESOURCE_IN_USE), create-only interactions, and private documents", async () => {
    mockNavState.pathname = "/industryops/companies/comp-1";
    vi.spyOn(industryopsApi, "getCompanyQuota").mockResolvedValue(SAMPLE_QUOTA);
    vi.spyOn(industryopsApi, "getCompany").mockResolvedValue(SAMPLE_COMPANY);
    vi.spyOn(industryopsApi, "listIndustryOpsCandidateMembers").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(industryopsApi, "listCompanyContacts").mockResolvedValue({
      count: 2,
      next: null,
      previous: null,
      results: [SAMPLE_PRIMARY_CONTACT, SAMPLE_SECONDARY_CONTACT],
    });
    const updateContactSpy = vi
      .spyOn(industryopsApi, "updateCompanyContact")
      .mockRejectedValueOnce(
        new LabOpsClientError({
          code: "RESOURCE_IN_USE",
          message:
            "Cannot deactivate a contact referenced by existing company interactions.",
          status: 409,
          request_id: "req_in_use_409",
          timestamp: "2026-12-15T00:00:00Z",
          details: {},
          field_errors: {},
        })
      )
      .mockResolvedValueOnce({ ...SAMPLE_SECONDARY_CONTACT, is_primary: true });

    vi.spyOn(industryopsApi, "listCompanyInteractions").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_INTERACTION],
    });
    const logIntSpy = vi
      .spyOn(industryopsApi, "logCompanyInteraction")
      .mockResolvedValue({
        ...SAMPLE_INTERACTION,
        id: "int-2",
        interaction_type: "CALL",
        subject: "Follow-up call",
      });

    vi.spyOn(industryopsApi, "listCompanyDocuments").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_DOCUMENT],
    });
    const downloadSpy = vi
      .spyOn(industryopsApi, "getCompanyDocumentDownloadUrl")
      .mockResolvedValue({
        file_record_id: "file-1",
        download_url: "https://s3.labops.test/signed-get",
        expires_in: 180,
        original_filename: "acme-profile.pdf",
        mime_type: "application/pdf",
      });
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);

    renderWithAuth(<CompanyDetailPage />);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { level: 1, name: "Acme Semiconductors Pvt Ltd" })
      ).toBeInTheDocument();
    });

    // Contacts Tab: deactivate referenced contact -> 409 RESOURCE_IN_USE
    fireEvent.click(screen.getByRole("tab", { name: /Contacts/i }));
    await waitFor(() => {
      expect(screen.getByText("Kiran Rao")).toBeInTheDocument();
    });
    // Zero password/login fields (ADR-009)
    expect(document.querySelector('input[type="password"]')).toBeNull();

    const deactivateButtons = screen.getAllByRole("button", { name: /Deactivate/i });
    // First "Deactivate" in header or contact cards: click contact card's Deactivate inside Kiran Rao's card
    const kiranCard = screen.getByText("Kiran Rao").closest("article")!;
    fireEvent.click(within(kiranCard).getByRole("button", { name: /^Deactivate$/i }));
    const confirmDialog = screen.getByRole("dialog");
    fireEvent.click(
      within(confirmDialog).getByRole("button", { name: /Deactivate Contact/i })
    );
    await waitFor(() => {
      expect(within(confirmDialog).getByText(/req_in_use_409/i)).toBeInTheDocument();
    });
    fireEvent.click(within(confirmDialog).getByRole("button", { name: /Cancel/i }));
    void deactivateButtons;

    // Promote Anita Sharma -> Set Primary
    const anitaCard = screen.getByText("Anita Sharma").closest("article")!;
    fireEvent.click(within(anitaCard).getByRole("button", { name: /Set Primary/i }));
    await waitFor(() => {
      expect(updateContactSpy).toHaveBeenCalledWith(
        "comp-1",
        "ct-2",
        expect.objectContaining({ is_primary: true })
      );
    });

    // Interactions Tab: chronological display & create-only log drawer
    fireEvent.click(screen.getByRole("tab", { name: /Interactions/i }));
    await waitFor(() => {
      expect(screen.getByText("VLSI Sponsored Lab Kickoff")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Log Interaction/i }));
    const intDialog = screen.getByRole("dialog");
    fireEvent.change(within(intDialog).getByLabelText(/Interaction Channel/i), {
      target: { value: "CALL" },
    });
    fireEvent.change(within(intDialog).getByLabelText(/Subject/i), {
      target: { value: "Follow-up call" },
    });
    fireEvent.click(
      within(intDialog).getByRole("button", {
        name: /^Log Interaction$/i,
      })
    );
    await waitFor(() => {
      expect(logIntSpy).toHaveBeenCalledWith(
        "comp-1",
        expect.objectContaining({ interaction_type: "CALL", subject: "Follow-up call" }),
        expect.anything()
      );
    });

    // Documents Tab: private signed download & upload file validation blocking .svg
    fireEvent.click(screen.getByRole("tab", { name: /Documents/i }));
    await waitFor(() => {
      expect(screen.getByText("Corporate Partnership Profile 2026")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /^Download$/i }));
    await waitFor(() => {
      expect(downloadSpy).toHaveBeenCalledWith("comp-1", "doc-1");
      expect(openSpy).toHaveBeenCalledWith(
        "https://s3.labops.test/signed-get",
        "_blank",
        "noopener,noreferrer"
      );
    });

    fireEvent.click(screen.getByRole("button", { name: /Upload Document/i }));
    const uploadDialog = screen.getByRole("dialog");
    const svgFile = new File(["<svg></svg>"], "malicious.svg", {
      type: "image/svg+xml",
    });
    fireEvent.change(within(uploadDialog).getByLabelText(/Select File/i), {
      target: { files: [svgFile] },
    });
    await waitFor(() => {
      expect(
        within(uploadDialog).getByText(/Unsupported or blocked file type/i)
      ).toBeInTheDocument();
    });

    // Users holding only .mous.manage / .sponsored_projects.manage without
    // industryops.companies.manage cannot trigger plain company document uploads
    cleanup();
    const mouOnlyAuth = buildAuth({
      roles: ["custom_mou_role"],
      permissions: ["industryops.companies.view", "industryops.mous.manage"],
    });
    renderWithAuth(<CompanyDetailPage />, mouOnlyAuth);
    await waitFor(() => {
      expect(
        screen.getByRole("heading", { level: 1, name: "Acme Semiconductors Pvt Ltd" })
      ).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("tab", { name: /Documents/i }));
    await waitFor(() => {
      expect(screen.getByText("Corporate Partnership Profile 2026")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /Upload Document/i })).toBeNull();
  });

  it("renders a single Add Contact button in empty Contacts state and preserves read-only visibility", async () => {
    mockNavState.pathname = "/industryops/companies/comp-1";
    vi.spyOn(industryopsApi, "getCompanyQuota").mockResolvedValue(SAMPLE_QUOTA);
    vi.spyOn(industryopsApi, "getCompany").mockResolvedValue({
      ...SAMPLE_COMPANY,
      contacts_count: 0,
      active_contacts_count: 0,
      primary_contact_id: null,
      primary_contact_name: "",
      primary_contact_designation: "",
    });
    vi.spyOn(industryopsApi, "listIndustryOpsCandidateMembers").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(industryopsApi, "listCompanyContacts").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });

    renderWithAuth(<CompanyDetailPage />);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { level: 1, name: "Acme Semiconductors Pvt Ltd" })
      ).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("tab", { name: /Contacts/i }));
    await waitFor(() => {
      expect(screen.getByText("No partner contacts recorded")).toBeInTheDocument();
    });

    const addButtons = screen.getAllByRole("button", { name: /Add Contact/i });
    expect(addButtons).toHaveLength(1);

    fireEvent.click(addButtons[0]!);
    expect(
      screen.getByRole("dialog", { name: /Add Partner Contact/i })
    ).toBeInTheDocument();

    // Read-only viewer sees empty-state guidance without any Add Contact action button
    cleanup();
    renderWithAuth(
      <CompanyDetailPage />,
      buildAuth({
        roles: ["faculty_member"],
        permissions: ["industryops.companies.view"],
      })
    );
    await waitFor(() => {
      expect(
        screen.getByRole("heading", { level: 1, name: "Acme Semiconductors Pvt Ltd" })
      ).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("tab", { name: /Contacts/i }));
    await waitFor(() => {
      expect(screen.getByText("No partner contacts recorded")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /Add Contact/i })).toBeNull();
  });
});
