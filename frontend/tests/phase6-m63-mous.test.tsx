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
    pathname: "/industryops/mous",
    params: { id: "mou-1" } as Record<string, string>,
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

import MouDetailPage from "@/app/(platform)/industryops/mous/[id]/page";
import IndustryOpsMousPage from "@/app/(platform)/industryops/mous/page";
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

const DRAFT_MOU: industryopsApi.MouAgreementRecord = {
  id: "mou-1",
  tenant_id: "tenant-1",
  company_id: "comp-1",
  company_name: "Acme Semiconductors Pvt Ltd",
  company_status: "ACTIVE",
  campus_id: "camp-1",
  campus_name: "Main Campus",
  department_id: "dept-1",
  department_name: "Electronics & Communication",
  predecessor_mou_id: null,
  predecessor_reference_number: null,
  successor_mou_id: null,
  successor_reference_number: null,
  successor_status: null,
  reference_number: "MOU-IIT-2026-001",
  title: "VLSI Research & Internships Agreement",
  scope_summary: "Annual internship and chip design research collaboration.",
  start_date: "2026-01-01",
  end_date: "2026-12-31",
  days_remaining: 45,
  renewal_status: "NOT_STARTED",
  status: "DRAFT",
  signed_document_id: null,
  signed_document_filename: null,
  signed_document_upload_status: null,
  created_by_membership_id: "mem-iro-1",
  created_by_name: "Priya IndustryOfficer",
  created_at: "2026-01-01T10:00:00Z",
  updated_at: "2026-01-01T10:00:00Z",
};

const ACTIVE_MOU: industryopsApi.MouAgreementRecord = {
  ...DRAFT_MOU,
  status: "EXPIRING_SOON",
  signed_document_id: "file-pdf-1",
  signed_document_filename: "signed-mou.pdf",
  signed_document_upload_status: "AVAILABLE",
  days_remaining: -2,
};

describe("M6.3 IndustryOps MoU Lifecycle & Automated Alerts UI", () => {
  beforeEach(() => {
    mockNavState.pathname = "/industryops/mous";
    mockNavState.params = { id: "mou-1" };
    mockNavState.searchParams = new URLSearchParams();
    mockNavState.routerPush.mockReset();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("renders MoU Agreements nav link, protects proxy path, and switches to Expiring & Overdue horizon", async () => {
    const req = new NextRequest("http://localhost:3000/industryops/mous");
    expect(proxy(req).headers.get("x-middleware-request-x-labops-pathname")).toBe(
      "/industryops/mous"
    );

    renderWithAuth(
      <AppShell>
        <div>Body</div>
      </AppShell>
    );
    expect(screen.getByRole("link", { name: "MoU Agreements" })).toHaveAttribute(
      "href",
      "/industryops/mous"
    );
    cleanup();

    vi.spyOn(industryopsApi, "listMous").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [DRAFT_MOU],
    });
    const expiringSpy = vi.spyOn(industryopsApi, "listExpiringMous").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [ACTIVE_MOU],
    });
    vi.spyOn(industryopsApi, "listCompanies").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "comp-1",
          tenant_id: "tenant-1",
          name: "Acme Semiconductors Pvt Ltd",
          industry_sector: "Semiconductors",
          website: "",
          city: "Bengaluru",
          address: "",
          status: "ACTIVE",
          owner_membership_id: "mem-iro-1",
          owner_name: "Priya IndustryOfficer",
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
        },
      ],
    });
    vi.spyOn(industryopsApi, "listIndustryOpsCampuses").mockResolvedValue([]);

    renderWithAuth(<IndustryOpsMousPage />);

    await waitFor(() => {
      expect(screen.getByText("MOU-IIT-2026-001")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Expiring & Overdue Horizon/i }));
    await waitFor(() => {
      expect(expiringSpy).toHaveBeenCalledWith(expect.objectContaining({ days: 60 }));
      expect(screen.getByText("Overdue by 2d")).toBeInTheDocument();
    });
  });

  it("enforces D-02 metadata vs hidden PDF download & write controls for companies.view users", async () => {
    mockNavState.pathname = "/industryops/mous/mou-1";
    vi.spyOn(industryopsApi, "getMou").mockResolvedValue(ACTIVE_MOU);
    vi.spyOn(industryopsApi, "listMouStatusHistory").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "hist-1",
          tenant_id: "tenant-1",
          mou_id: "mou-1",
          from_status: "ACTIVE",
          to_status: "EXPIRING_SOON",
          changed_by_membership_id: null,
          changed_by_name: "Automated Beat Sweep",
          changed_by_employee_code: null,
          remarks: "60d expiry threshold triggered.",
          changed_at: "2026-05-01T00:00:00Z",
        },
      ],
    });

    const viewOnlyAuth = buildAuth({
      roles: ["faculty_member"],
      permissions: ["industryops.companies.view"],
    });
    renderWithAuth(<MouDetailPage />, viewOnlyAuth);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { level: 1, name: ACTIVE_MOU.title })
      ).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(screen.getByText(/Automated Beat Sweep/i)).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /Download Signed PDF/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Renew MoU/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Edit MoU/i })).toBeNull();
    expect(screen.getByText(/restricted to/i)).toBeInTheDocument();
  });

  it("enforces PDF-only upload guard, DRAFT activation requirement, and atomic renewal navigation", async () => {
    mockNavState.pathname = "/industryops/mous/mou-1";
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);
    vi.spyOn(industryopsApi, "getMou").mockResolvedValue(DRAFT_MOU);
    vi.spyOn(industryopsApi, "listMouStatusHistory").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "hist-0",
          tenant_id: "tenant-1",
          mou_id: "mou-1",
          from_status: null,
          to_status: "DRAFT",
          changed_by_membership_id: "mem-iro-1",
          changed_by_name: "Priya IndustryOfficer",
          changed_by_employee_code: "EMP-1",
          remarks: "Created in DRAFT",
          changed_at: "2026-01-01T10:00:00Z",
        },
      ],
    });

    renderWithAuth(<MouDetailPage />);

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Activate MoU/i })).toBeInTheDocument();
    });

    // Activating without PDF warns client-side immediately
    fireEvent.click(screen.getByRole("button", { name: /Activate MoU/i }));
    const actDialog = screen.getByRole("dialog");
    fireEvent.click(within(actDialog).getByRole("button", { name: /^Activate MoU$/i }));
    await waitFor(() => {
      expect(
        within(actDialog).getByText(/requires attaching a valid signed PDF/i)
      ).toBeInTheDocument();
    });

    // Selecting non-PDF .docx rejects immediately without network upload
    const input = actDialog.querySelector("#mou-signed-pdf-file") as HTMLInputElement;
    const docx = new File(["docx"], "evil.docx", {
      type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    });
    fireEvent.change(input, { target: { files: [docx] } });
    await waitFor(() => {
      expect(within(actDialog).getByText(/must be PDF files/i)).toBeInTheDocument();
    });
    fireEvent.click(within(actDialog).getByRole("button", { name: /Cancel/i }));

    // Test signed PDF download & atomic renewal on ACTIVE_MOU
    cleanup();
    vi.spyOn(industryopsApi, "getMou").mockResolvedValue({
      ...ACTIVE_MOU,
      predecessor_mou_id: "mou-0",
      predecessor_reference_number: "MOU-IIT-2025-000",
    });
    vi.spyOn(industryopsApi, "listMouStatusHistory").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(industryopsApi, "getMouSignedDocumentDownloadUrl").mockResolvedValue({
      file_record_id: "file-pdf-1",
      download_url: "https://s3.labops.test/signed-mou.pdf",
      expires_in: 120,
      expires_in_seconds: 120,
      original_filename: "signed-mou.pdf",
      mime_type: "application/pdf",
    });
    const renewSpy = vi.spyOn(industryopsApi, "renewMou").mockResolvedValue({
      predecessor: { ...ACTIVE_MOU, status: "RENEWED", renewal_status: "RENEWED" },
      successor: {
        ...DRAFT_MOU,
        id: "mou-2",
        predecessor_mou_id: "mou-1",
        reference_number: "MOU-IIT-2027-001",
      },
    });

    renderWithAuth(<MouDetailPage />);
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Download Signed PDF/i })
      ).toBeInTheDocument();
    });
    expect(screen.getByText("MOU-IIT-2025-000")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Download Signed PDF/i }));
    await waitFor(() => {
      expect(openSpy).toHaveBeenCalledWith(
        "https://s3.labops.test/signed-mou.pdf",
        "_blank",
        "noopener,noreferrer"
      );
    });

    fireEvent.click(screen.getByRole("button", { name: /Renew MoU/i }));
    const renewDialog = screen.getByRole("dialog");
    fireEvent.change(renewDialog.querySelector("#mou-renew-ref") as HTMLInputElement, {
      target: { value: "MOU-IIT-2027-001" },
    });
    fireEvent.change(renewDialog.querySelector("#mou-renew-start") as HTMLInputElement, {
      target: { value: "2027-01-01" },
    });
    fireEvent.click(
      within(renewDialog).getByRole("button", { name: /Renew & Create Successor/i })
    );
    await waitFor(() => {
      expect(renewSpy).toHaveBeenCalledTimes(1);
      expect(mockNavState.routerPush).toHaveBeenCalledWith("/industryops/mous/mou-2");
    });
  });

  it("handles API 403 / 409 error envelopes cleanly inside dialogs", async () => {
    vi.spyOn(industryopsApi, "listMous").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(industryopsApi, "listExpiringMous").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(industryopsApi, "listCompanies").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "comp-1",
          tenant_id: "tenant-1",
          name: "Acme",
          industry_sector: "",
          website: "",
          city: "",
          address: "",
          status: "ACTIVE",
          owner_membership_id: null,
          owner_name: null,
          owner_employee_code: null,
          primary_contact_id: null,
          primary_contact_name: null,
          primary_contact_designation: null,
          contacts_count: 0,
          active_contacts_count: 0,
          interactions_count: 0,
          documents_count: 0,
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        },
      ],
    });
    vi.spyOn(industryopsApi, "listIndustryOpsCampuses").mockResolvedValue([]);
    vi.spyOn(industryopsApi, "listIndustryOpsDepartments").mockResolvedValue([]);
    vi.spyOn(industryopsApi, "createMou").mockRejectedValue(
      new LabOpsClientError({
        message: "An MoU with reference 'MOU-1' already exists.",
        code: "DUPLICATE_RESOURCE",
        status: 409,
        request_id: "req-m63-dup",
        timestamp: "2026-01-01T00:00:00Z",
        details: {},
        field_errors: {},
      })
    );

    renderWithAuth(<IndustryOpsMousPage />);
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Create Draft MoU/i })
      ).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Create Draft MoU/i }));
    const dlg = screen.getByRole("dialog");
    await within(dlg).findByRole("option", { name: /Acme/i });
    fireEvent.change(dlg.querySelector("#mou-create-company") as HTMLSelectElement, {
      target: { value: "comp-1" },
    });
    fireEvent.change(dlg.querySelector("#mou-create-ref") as HTMLInputElement, {
      target: { value: "MOU-1" },
    });
    fireEvent.change(dlg.querySelector("#mou-create-title") as HTMLInputElement, {
      target: { value: "Duplicate Test" },
    });
    fireEvent.change(dlg.querySelector("#mou-create-start") as HTMLInputElement, {
      target: { value: "2026-01-01" },
    });
    fireEvent.click(within(dlg).getByRole("button", { name: /^Create Draft MoU$/i }));
    await waitFor(() => {
      expect(within(dlg).getByRole("alert")).toHaveTextContent(/already exists/i);
      expect(within(dlg).getByText(/req-m63-dup/)).toBeInTheDocument();
    });
  });
});
