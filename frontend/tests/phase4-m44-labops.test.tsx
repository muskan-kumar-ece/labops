import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { mockNavState } = vi.hoisted(() => ({
  mockNavState: {
    pathname: "/labops/maintenance",
    params: { id: "tkt-1" } as Record<string, string>,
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

import CalibrationPage from "@/app/(platform)/labops/calibration/page";
import MaintenanceTicketDetailPage from "@/app/(platform)/labops/maintenance/[id]/page";
import MaintenanceQueuePage from "@/app/(platform)/labops/maintenance/page";
import AssetQrScanPage from "@/app/(platform)/labops/assets/scan/page";
import { AppShell } from "@/components/layout/AppShell";
import { LabOpsClientError } from "@/lib/api/errors";
import * as labopsApi from "@/lib/api/labops";
import { AuthProvider } from "@/lib/auth/context";
import { AuthContextPayload } from "@/lib/auth/types";
import {
  AssetRecord,
  CalibrationProviderRecord,
  CalibrationRecordItem,
  LaboratoryRecord,
  MaintenanceTicketDetailResponse,
  MaintenanceTicketRecord,
} from "@/lib/types/labops";

function buildAuth(overrides: Partial<AuthContextPayload> = {}): AuthContextPayload {
  return {
    user: {
      id: "user-1",
      email: "mgr@iit.edu",
      full_name: "Dr. Lab Manager",
      phone: "",
      is_platform_admin: false,
      mfa_enabled: true,
      status: "ACTIVE",
    },
    active_tenant: {
      id: "tenant-1",
      name: "IIT Optics",
      slug: "iit-optics",
      institution_type: "UNIVERSITY",
      status: "ACTIVE",
      timezone: "Asia/Kolkata",
    },
    membership: {
      id: "mem-mgr",
      scope_level: "DEPARTMENT",
      primary_campus_id: "camp-1",
      primary_department_id: "dept-1",
      scoped_campus_ids: [],
      scoped_department_ids: ["dept-1"],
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
      "labops.assets.view",
      "labops.maintenance.create",
      "labops.maintenance.assign",
      "labops.maintenance.close",
      "labops.calibration.manage",
    ],
    requires_mfa: false,
    mfa_verified: true,
    session_id: "sess-1",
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

const SAMPLE_LAB: LaboratoryRecord = {
  id: "lab-1",
  campus_id: "camp-1",
  campus_name: "Main Campus",
  department_id: "dept-1",
  department_name: "Physics",
  laboratory_type_id: "lt-1",
  laboratory_type_name: "Optics",
  name: "Laser Optics Lab",
  code: "PHY-L1",
  room_number: "101",
  capacity: 12,
  status: "ACTIVE",
  incharge_membership_id: "mem-mgr",
  is_bookable: true,
  lock_contained_assets: false,
  active_asset_count: 1,
  created_at: "2026-12-01T08:00:00Z",
  updated_at: "2026-12-01T08:00:00Z",
};

const SAMPLE_ASSET: AssetRecord = {
  id: "ast-1",
  campus_id: "camp-1",
  department_id: "dept-1",
  laboratory_id: "lab-1",
  laboratory_name: "Laser Optics Lab",
  laboratory_code: "PHY-L1",
  category_id: "cat-1",
  category_name: "Spectrometers",
  supplier_id: null,
  supplier_name: "",
  asset_code: "AST-FTIR-01",
  name: "FTIR Spectrometer",
  model_number: "Nicolet iS50",
  manufacturer: "Thermo",
  serial_number: "SN-900",
  purchase_date: "2025-01-10",
  purchase_cost_paise: 12000000,
  warranty_expiry: "2028-01-10",
  condition: "GOOD",
  operational_status: "UNDER_MAINTENANCE",
  booking_mode: "FOLLOW_LAB_LOCK",
  is_bookable: false,
  effective_is_bookable: false,
  qr_identifier: "LABOPS-QR-FTIR",
  qr_svg: "<svg></svg>",
  specifications: "",
  created_by_membership_id: "mem-mgr",
  active_assignment: null,
  created_at: "2026-12-01T08:00:00Z",
  updated_at: "2026-12-01T08:00:00Z",
};

const SAMPLE_TICKET: MaintenanceTicketRecord = {
  id: "tkt-1",
  tenant_id: "tenant-1",
  asset_id: "ast-1",
  laboratory_id: "lab-1",
  ticket_number: "MNT-2026-0001",
  title: "Turbo vacuum pump oil leak",
  description: "Oil mist visible near foreline collar.",
  priority: "HIGH",
  status: "RESOLVED",
  reported_by_membership_id: "mem-tech",
  reported_at: "2026-12-01T09:00:00Z",
  resolved_at: "2026-12-01T11:30:00Z",
  closed_at: null,
  created_at: "2026-12-01T09:00:00Z",
  updated_at: "2026-12-01T11:30:00Z",
  asset_code: "AST-FTIR-01",
  asset_name: "FTIR Spectrometer",
  asset_operational_status: "UNDER_MAINTENANCE",
  laboratory_code: "PHY-L1",
  laboratory_name: "Laser Optics Lab",
  campus_id: "camp-1",
  department_id: "dept-1",
  reported_by_name: "Riya Verma",
  reported_by_email: "riya@iit.edu",
  current_technician_membership_id: "mem-tech",
  current_technician_name: "Riya Verma",
  current_technician_email: "riya@iit.edu",
  records_count: 1,
  total_repair_cost_paise: 42550,
  total_downtime_minutes: 90,
  attachments_count: 0,
};

describe("M4.4 Maintenance & Calibration Frontend Suite", () => {
  afterEach(() => {
    cleanup();
  });

  beforeEach(() => {
    vi.restoreAllMocks();
    mockNavState.pathname = "/labops/maintenance";
    mockNavState.params = { id: "tkt-1" };
    mockNavState.searchParams = new URLSearchParams();
    mockNavState.routerPush.mockReset();
    mockNavState.routerReplace.mockReset();
  });

  it("Maintenance Queue supports Table/Kanban toggle, creates tickets & enforces RBAC", async () => {
    vi.spyOn(labopsApi, "listMaintenanceTickets").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_TICKET],
    });
    vi.spyOn(labopsApi, "listAssets").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_ASSET],
    });
    const createSpy = vi.spyOn(labopsApi, "createMaintenanceTicket").mockResolvedValue({
      ticket: SAMPLE_TICKET,
      asset: SAMPLE_ASSET,
      assignment: null,
      impacted_bookings_count: 0,
      impacted_booking_ids: [],
    });

    // Read-only auditor sees queue cleanly without Report Maintenance CTA
    const auditorAuth = buildAuth({
      roles: ["auditor"],
      permissions: ["labops.assets.view"],
    });
    const { unmount } = renderWithAuth(<MaintenanceQueuePage />, auditorAuth);
    expect(await screen.findByText("MNT-2026-0001")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Report Maintenance/i })).toBeNull();
    unmount();

    // Manager sees Table -> Kanban toggle -> creates ticket
    renderWithAuth(<MaintenanceQueuePage />, buildAuth());
    expect(await screen.findByText("MNT-2026-0001")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Kanban/i }));
    expect(await screen.findByLabelText("Maintenance Kanban board")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Report Maintenance/i }));
    await screen.findByRole("option", { name: /AST-FTIR-01/i });
    fireEvent.change(screen.getByLabelText("Equipment Asset"), {
      target: { value: "ast-1" },
    });
    fireEvent.change(screen.getByLabelText("Fault Summary Title"), {
      target: { value: "Beam splitter drift" },
    });
    fireEvent.change(screen.getByLabelText("Detailed Fault Description"), {
      target: { value: "Interferogram peak dropped 40%." },
    });
    fireEvent.submit(screen.getByLabelText("Fault Summary Title").closest("form")!);

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledWith({
        asset_id: "ast-1",
        title: "Beam splitter drift",
        description: "Interferogram peak dropped 40%.",
        priority: "MEDIUM",
        attachment_file_ids: [],
      });
    });
    expect(mockNavState.routerPush).toHaveBeenCalledWith("/labops/maintenance/tkt-1");
  });

  it("Ticket Detail workbench logs repair cost in paise, enforces close guards & updates status", async () => {
    const emptyResolvedDetail: MaintenanceTicketDetailResponse = {
      ticket: { ...SAMPLE_TICKET, records_count: 0, total_repair_cost_paise: 0 },
      asset: SAMPLE_ASSET,
      laboratory: SAMPLE_LAB,
      assignments: [],
      records: [],
      attachments: [],
    };
    vi.spyOn(labopsApi, "getMaintenanceTicketDetail").mockResolvedValue(
      emptyResolvedDetail
    );
    const addRecSpy = vi.spyOn(labopsApi, "createMaintenanceRecord").mockResolvedValue({
      id: "rec-1",
      ticket_id: "tkt-1",
      performed_by_membership_id: "mem-mgr",
      performed_by_name: "Dr. Lab Manager",
      performed_by_email: "mgr@iit.edu",
      work_summary: "Swapped O-ring",
      parts_replaced: "KF-25",
      repair_cost_paise: 42550,
      external_vendor_name: "Cryo India",
      downtime_minutes: 45,
      performed_at: "2026-12-01T11:00:00Z",
    });
    const closeSpy = vi.spyOn(labopsApi, "closeMaintenanceTicket").mockResolvedValue({
      ticket: { ...SAMPLE_TICKET, status: "CLOSED" },
      asset: { ...SAMPLE_ASSET, operational_status: "ACTIVE" },
      assignment: null,
      impacted_bookings_count: 0,
      impacted_booking_ids: [],
    });

    // Technician WITHOUT .close permission does NOT see Verify & Close
    const techAuth = buildAuth({
      roles: ["lab_technician"],
      membership: {
        id: "mem-tech",
        scope_level: "DEPARTMENT",
        primary_campus_id: "camp-1",
        primary_department_id: "dept-1",
        scoped_campus_ids: [],
        scoped_department_ids: ["dept-1"],
        permission_version: 1,
      },
      permissions: ["labops.assets.view", "labops.maintenance.create"],
    });
    const { unmount } = renderWithAuth(<MaintenanceTicketDetailPage />, techAuth);
    expect(
      await screen.findByText(/At least one repair log record must be appended/i)
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Verify & Close/i })).toBeNull();
    unmount();

    // Assigned technician sees Start Repair & Waiting Parts in ASSIGNED status
    vi.spyOn(labopsApi, "getMaintenanceTicketDetail").mockResolvedValueOnce({
      ...emptyResolvedDetail,
      ticket: { ...SAMPLE_TICKET, status: "ASSIGNED", records_count: 0 },
    });
    const assignedMount = renderWithAuth(<MaintenanceTicketDetailPage />, techAuth);
    expect(
      await screen.findByRole("button", { name: /Start Repair/i })
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Waiting Parts/i })).toBeInTheDocument();
    assignedMount.unmount();

    // Manager logs INR cost (converted to paise) and invokes Verify & Close with expected_updated_at
    renderWithAuth(<MaintenanceTicketDetailPage />, buildAuth());
    fireEvent.click(await screen.findByRole("button", { name: /Log Repair Work/i }));
    fireEvent.change(screen.getByLabelText("Repair Work Performed"), {
      target: { value: "Replaced turbo seal" },
    });
    fireEvent.change(screen.getByLabelText("Repair Cost (INR ₹)"), {
      target: { value: "425.50" },
    });
    fireEvent.change(screen.getByLabelText("Equipment Downtime (Minutes)"), {
      target: { value: "45" },
    });
    expect(screen.getByText(/42550 paise/i)).toBeInTheDocument();
    fireEvent.submit(screen.getByLabelText("Repair Work Performed").closest("form")!);

    await waitFor(() => {
      expect(addRecSpy).toHaveBeenCalledWith(
        "tkt-1",
        expect.objectContaining({
          work_summary: "Replaced turbo seal",
          repair_cost_paise: 42550,
          downtime_minutes: 45,
        })
      );
    });

    fireEvent.click(screen.getByRole("button", { name: /Verify & Close/i }));
    fireEvent.click(
      await screen.findByRole("button", { name: /Verify & Close Ticket/i })
    );
    await waitFor(() => {
      expect(closeSpy).toHaveBeenCalledWith("tkt-1", {
        expected_updated_at: SAMPLE_TICKET.updated_at,
        restore_asset_active: true,
        closing_notes: "",
      });
    });
  });

  it("Calibration page enforces non-certification boundary, validates dates & handles 409 provider delete", async () => {
    const provider: CalibrationProviderRecord = {
      id: "prov-1",
      tenant_id: "tenant-1",
      name: "NABL Metrology",
      accreditation_reference: "CC-100",
      contact_name: "Anand",
      contact_email: "cal@nabl.in",
      contact_phone: "9999",
      is_active: true,
      created_at: "2026-12-01T08:00:00Z",
    };
    const calItem: CalibrationRecordItem = {
      id: "cal-1",
      tenant_id: "tenant-1",
      asset_id: "ast-1",
      provider_id: "prov-1",
      certificate_number: "CERT-2026-1",
      certificate_file_id: "file-1",
      calibrated_at: "2026-12-01",
      next_due_date: "2026-12-05",
      result: "PASS",
      cost_paise: 150000,
      is_latest: true,
      recorded_by_membership_id: "mem-mgr",
      notes: "",
      created_at: "2026-12-01T08:00:00Z",
      asset_code: "AST-FTIR-01",
      asset_name: "FTIR Spectrometer",
      laboratory_id: "lab-1",
      laboratory_name: "Laser Optics Lab",
      provider_name: "NABL Metrology",
      recorded_by_name: "Dr. Lab Manager",
      certificate_filename: "cert.pdf",
      certificate_mime_type: "application/pdf",
      due_status: "DUE_7D",
      days_until_due: 4,
    };

    vi.spyOn(labopsApi, "getCalibrationAlerts").mockResolvedValue({
      as_of_date: "2026-12-01",
      window_days: 30,
      overdue_count: 0,
      due_soon_count: 1,
      failed_count: 0,
      total_alerts: 1,
      results: [calItem],
    });
    vi.spyOn(labopsApi, "listCalibrationRecords").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [calItem],
    });
    vi.spyOn(labopsApi, "listCalibrationProviders").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [provider],
    });
    vi.spyOn(labopsApi, "listAssets").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_ASSET],
    });
    vi.spyOn(labopsApi, "deleteCalibrationProvider").mockRejectedValueOnce(
      new LabOpsClientError({
        message: "Provider referenced by calibration history.",
        status: 409,
        code: "DUPLICATE_RESOURCE",
        request_id: "req-prov-409",
        timestamp: "2026-12-01T10:00:00Z",
        details: {},
        field_errors: {},
      })
    );

    renderWithAuth(<CalibrationPage />, buildAuth());
    expect(
      await screen.findByText(/does not grant or certify ISO\/NABL/i)
    ).toBeInTheDocument();
    expect(await screen.findByText("Due in 4d")).toBeInTheDocument();

    // Open Record Calibration modal & verify date range validation blocks invalid submission
    fireEvent.click(screen.getByRole("button", { name: /Record Calibration/i }));
    await screen.findByRole("option", { name: /AST-FTIR-01/i });
    fireEvent.change(screen.getByLabelText("Equipment Asset"), {
      target: { value: "ast-1" },
    });
    fireEvent.change(screen.getByLabelText("Calibrated Date"), {
      target: { value: "2026-12-10" },
    });
    fireEvent.change(screen.getByLabelText("Next Due Date"), {
      target: { value: "2026-12-09" },
    });
    fireEvent.submit(screen.getByLabelText("Calibrated Date").closest("form")!);
    expect(
      await screen.findByText(
        /Next calibration due date must be on or after the calibration date/i
      )
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Cancel$/i }));

    // Switch to History & verify append-only indicator
    fireEvent.click(screen.getByRole("tab", { name: /Calibration History/i }));
    expect(await screen.findByText(/Append-only compliance ledger/i)).toBeInTheDocument();

    // Switch to Providers & verify 409 conflict surfaced on delete
    fireEvent.click(screen.getByRole("tab", { name: /Calibration Providers/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Delete/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Delete Provider/i }));
    expect(
      await screen.findByText("Provider referenced by calibration history.")
    ).toBeInTheDocument();
  });

  it("AppShell exposes Maintenance & Calibration links without GOV-015 permissions and QR Scan links to Report Maintenance", async () => {
    vi.spyOn(labopsApi, "resolveAssetQr").mockResolvedValue({
      ...SAMPLE_ASSET,
      operational_status: "ACTIVE",
    });
    mockNavState.pathname = "/labops/assets/scan";
    mockNavState.searchParams = new URLSearchParams("code=LABOPS-QR-FTIR");

    // Auditor with ONLY labops.assets.view sees Maintenance + Calibration nav links
    const auditorAuth = buildAuth({
      roles: ["auditor"],
      permissions: ["labops.assets.view"],
    });
    const { unmount } = renderWithAuth(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      auditorAuth
    );
    expect(await screen.findByRole("link", { name: "Maintenance" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Calibration" })).toBeInTheDocument();
    unmount();

    // QR Scan shows Report Maintenance CTA when caller holds labops.maintenance.create
    renderWithAuth(<AssetQrScanPage />, buildAuth());
    const reportLink = await screen.findByRole("link", {
      name: /Report Maintenance/i,
    });
    expect(reportLink).toHaveAttribute(
      "href",
      "/labops/maintenance?asset_id=ast-1&new=1"
    );
  });

  it("blocks .txt uploads, keeps cancel restore opt-in, filters calibration alerts by asset_id, exposes SCHEDULED & accumulates pages", async () => {
    // 1. Maintenance Kanban multi-page accumulation + .txt/.webp validation in Create Dialog
    vi.spyOn(labopsApi, "listMaintenanceTickets")
      .mockResolvedValueOnce({
        count: 1,
        next: null,
        previous: null,
        results: [SAMPLE_TICKET],
      })
      .mockResolvedValueOnce({
        count: 2,
        next: "/api/v1/labops/maintenance/?page=2",
        previous: null,
        results: [SAMPLE_TICKET],
      })
      .mockResolvedValueOnce({
        count: 2,
        next: null,
        previous: "/api/v1/labops/maintenance/?page=1",
        results: [
          {
            ...SAMPLE_TICKET,
            id: "tkt-2",
            ticket_number: "MNT-2026-0002",
            status: "OPEN",
          },
        ],
      });
    vi.spyOn(labopsApi, "listAssets")
      .mockResolvedValueOnce({
        count: 2,
        next: "/api/v1/labops/assets/?page=2",
        previous: null,
        results: [SAMPLE_ASSET],
      })
      .mockResolvedValueOnce({
        count: 2,
        next: null,
        previous: "/api/v1/labops/assets/?page=1",
        results: [
          { ...SAMPLE_ASSET, id: "ast-2", asset_code: "AST-SEM-02", name: "SEM Scope" },
        ],
      });

    const qMount = renderWithAuth(<MaintenanceQueuePage />, buildAuth());
    expect(await screen.findByText("MNT-2026-0001")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Kanban/i }));
    expect(await screen.findByText("MNT-2026-0002")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Report Maintenance/i }));
    expect(
      await screen.findByRole("option", { name: /AST-SEM-02/i })
    ).toBeInTheDocument();
    const createFileInput = document.querySelector(
      'input[type="file"]'
    ) as HTMLInputElement;
    expect(createFileInput).toHaveAttribute(
      "accept",
      expect.not.stringContaining(".txt")
    );
    const txtFile = new File(["plain text"], "notes.txt", { type: "text/plain" });
    fireEvent.change(createFileInput, { target: { files: [txtFile] } });
    expect(
      await screen.findByText(/Unsupported or dangerous file type '\.txt'/i)
    ).toBeInTheDocument();
    qMount.unmount();

    // 2. Ticket Detail attachment validation & Cancel dialog does not blindly restore asset
    vi.spyOn(labopsApi, "getMaintenanceTicketDetail").mockResolvedValue({
      ticket: { ...SAMPLE_TICKET, status: "ASSIGNED", records_count: 0 },
      asset: { ...SAMPLE_ASSET, operational_status: "UNDER_MAINTENANCE" },
      laboratory: SAMPLE_LAB,
      assignments: [],
      records: [],
      attachments: [],
    });
    const cancelSpy = vi.spyOn(labopsApi, "cancelMaintenanceTicket").mockResolvedValue({
      ticket: { ...SAMPLE_TICKET, status: "CANCELLED" },
      asset: { ...SAMPLE_ASSET, operational_status: "UNDER_MAINTENANCE" },
      assignment: null,
      impacted_bookings_count: 0,
      impacted_booking_ids: [],
    });
    const dMount = renderWithAuth(<MaintenanceTicketDetailPage />, buildAuth());
    fireEvent.click(await screen.findByRole("button", { name: /Cancel Ticket/i }));
    fireEvent.change(screen.getByLabelText(/Cancellation Reason/i), {
      target: { value: "False report" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Confirm Cancellation/i }));
    await waitFor(() => {
      expect(cancelSpy).toHaveBeenCalledWith("tkt-1", {
        expected_updated_at: SAMPLE_TICKET.updated_at,
        reason: "False report",
        restore_asset_active: false,
      });
    });
    dMount.unmount();

    // 3. Calibration Page filters alerts by ?asset_id=, exposes SCHEDULED & paginates providers
    mockNavState.pathname = "/labops/calibration";
    mockNavState.searchParams = new URLSearchParams("asset_id=ast-9");
    const alertsSpy = vi.spyOn(labopsApi, "getCalibrationAlerts").mockResolvedValue({
      as_of_date: "2026-12-01",
      window_days: 30,
      overdue_count: 0,
      due_soon_count: 0,
      failed_count: 0,
      total_alerts: 0,
      results: [],
    });
    const recordsSpy = vi.spyOn(labopsApi, "listCalibrationRecords").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(labopsApi, "listCalibrationProviders").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(labopsApi, "listAssets").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [{ ...SAMPLE_ASSET, id: "ast-9", asset_code: "AST-CAL-9" }],
    });

    renderWithAuth(<CalibrationPage />, buildAuth());
    await waitFor(() => {
      expect(alertsSpy).toHaveBeenCalledWith(
        expect.objectContaining({ asset_id: "ast-9" })
      );
      expect(recordsSpy).toHaveBeenCalledWith(
        expect.objectContaining({ asset_id: "ast-9" })
      );
    });
    expect(screen.getByRole("option", { name: "Scheduled" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Record Calibration/i }));
    const resultSel = await screen.findByLabelText("Result");
    expect(
      Array.from(resultSel.querySelectorAll("option")).map((o) => o.value)
    ).toContain("SCHEDULED");
  });

  it("handles complete pagination, explicit limit overflow, no-next-page, API errors, and UI error surfacing", async () => {
    // 1. Single page with no next page
    const singleFetch = vi.fn().mockResolvedValueOnce({
      count: 1,
      next: null,
      previous: null,
      results: [{ id: "a1" }],
    });
    await expect(labopsApi.fetchAllPages(singleFetch, 3)).resolves.toEqual([
      { id: "a1" },
    ]);
    expect(singleFetch).toHaveBeenCalledTimes(1);

    // 2. Multi-page result set fitting within maxPages (2 of 2 pages, page 2 has next=null)
    const exactFitFetch = vi
      .fn()
      .mockResolvedValueOnce({
        count: 3,
        next: "/api/?page=2",
        previous: null,
        results: [{ id: "1" }, { id: "2" }],
      })
      .mockResolvedValueOnce({
        count: 3,
        next: null,
        previous: "/api/?page=1",
        results: [{ id: "3" }],
      });
    await expect(labopsApi.fetchAllPagesWithMeta(exactFitFetch, 2)).resolves.toEqual({
      count: 3,
      results: [{ id: "1" }, { id: "2" }, { id: "3" }],
    });
    expect(exactFitFetch).toHaveBeenCalledTimes(2);

    // 3. Result set exceeding maxPages throws PaginationLimitExceededError instead of truncating
    const overflowFetch = vi
      .fn()
      .mockResolvedValueOnce({
        count: 5,
        next: "/api/?page=2",
        previous: null,
        results: [{ id: "1" }, { id: "2" }],
      })
      .mockResolvedValueOnce({
        count: 5,
        next: "/api/?page=3",
        previous: "/api/?page=1",
        results: [{ id: "3" }, { id: "4" }],
      });
    let caughtOverflow: unknown;
    try {
      await labopsApi.fetchAllPages(overflowFetch, 2);
    } catch (err) {
      caughtOverflow = err;
    }
    expect(caughtOverflow).toBeInstanceOf(labopsApi.PaginationLimitExceededError);
    expect(caughtOverflow).toMatchObject({
      code: "PAGINATION_LIMIT_EXCEEDED",
      maxPages: 2,
      collectedCount: 4,
      nextPage: "/api/?page=3",
    });

    // 4. API error during pagination propagates instead of swallowing or returning partial items
    const apiErr = new LabOpsClientError({
      code: "SERVER_ERROR",
      message: "Backend timeout on page 2",
      status: 502,
      request_id: "req-page-2",
      timestamp: "2026-12-03T19:00:00Z",
      details: {},
      field_errors: {},
    });
    const failingFetch = vi
      .fn()
      .mockResolvedValueOnce({
        count: 4,
        next: "/api/?page=2",
        previous: null,
        results: [{ id: "1" }],
      })
      .mockRejectedValueOnce(apiErr);
    await expect(labopsApi.fetchAllPages(failingFetch, 5)).rejects.toThrow(
      "Backend timeout on page 2"
    );

    // 5. Invalid maxPages fails fast
    await expect(labopsApi.fetchAllPages(singleFetch, 0)).rejects.toThrow(RangeError);

    // 6. UI callers surface PaginationLimitExceededError explicitly (Kanban & Asset selector)
    mockNavState.pathname = "/labops/maintenance";
    mockNavState.searchParams = new URLSearchParams();
    vi.spyOn(labopsApi, "listMaintenanceTickets").mockImplementation(async (filters) => {
      if (filters?.page_size === 25) {
        return {
          count: 1,
          next: null,
          previous: null,
          results: [SAMPLE_TICKET],
        };
      }
      return {
        count: 6000,
        next: `/api/v1/labops/maintenance/?page=${(filters?.page ?? 1) + 1}`,
        previous: null,
        results: [SAMPLE_TICKET],
      };
    });
    vi.spyOn(labopsApi, "listAssets").mockImplementation(async (filters) => ({
      count: 6000,
      next: `/api/v1/labops/assets/?page=${(filters?.page ?? 1) + 1}`,
      previous: null,
      results: [SAMPLE_ASSET],
    }));

    const qMount = renderWithAuth(<MaintenanceQueuePage />, buildAuth());
    expect(await screen.findByText("MNT-2026-0001")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Kanban/i }));
    expect(
      await screen.findByText(/Unable to load maintenance Kanban board/i)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Result set exceeded the 50-page fetch limit/i)
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Report Maintenance/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /Result set exceeded the 50-page fetch limit/i
    );
    qMount.unmount();

    // 7. CalibrationPage surfaces allProviders truncation instead of falling back silently
    mockNavState.pathname = "/labops/calibration";
    mockNavState.searchParams = new URLSearchParams();
    vi.spyOn(labopsApi, "getCalibrationAlerts").mockResolvedValue({
      as_of_date: "2026-12-01",
      window_days: 30,
      overdue_count: 0,
      due_soon_count: 0,
      failed_count: 0,
      total_alerts: 0,
      results: [],
    });
    vi.spyOn(labopsApi, "listCalibrationRecords").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    const overflowProvider: CalibrationProviderRecord = {
      id: "prov-overflow",
      tenant_id: "tenant-1",
      name: "NABL Metrology",
      accreditation_reference: "CC-100",
      contact_name: "Anand",
      contact_email: "cal@nabl.in",
      contact_phone: "9999",
      is_active: true,
      created_at: "2026-12-01T08:00:00Z",
    };
    vi.spyOn(labopsApi, "listCalibrationProviders").mockImplementation(async (p) => {
      if (p?.page_size === 100) {
        return {
          count: 5500,
          next: `/api/v1/labops/calibration-providers/?page=${(p.page ?? 1) + 1}`,
          previous: null,
          results: [overflowProvider],
        };
      }
      return {
        count: 1,
        next: null,
        previous: null,
        results: [overflowProvider],
      };
    });

    renderWithAuth(<CalibrationPage />, buildAuth());
    expect(
      await screen.findByText(/Unable to load full calibration provider list/i)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Result set exceeded the 50-page fetch limit/i)
    ).toBeInTheDocument();
  });
});
