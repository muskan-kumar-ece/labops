import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { mockNavState } = vi.hoisted(() => ({
  mockNavState: {
    pathname: "/labops/bookings",
    params: { id: "bk-1" } as Record<string, string>,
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

import AssetBulkImportPage from "@/app/(platform)/labops/assets/import/page";
import BookingDetailPage from "@/app/(platform)/labops/bookings/[id]/page";
import BookingsPage from "@/app/(platform)/labops/bookings/page";
import { AppShell } from "@/components/layout/AppShell";
import { LabOpsClientError } from "@/lib/api/errors";
import * as labopsApi from "@/lib/api/labops";
import { AuthProvider } from "@/lib/auth/context";
import { AuthContextPayload } from "@/lib/auth/types";
import {
  AssetRecord,
  BookingRecord,
  ImportJobRecord,
  LaboratoryRecord,
} from "@/lib/types/labops";

function buildAuth(overrides: Partial<AuthContextPayload> = {}): AuthContextPayload {
  return {
    user: {
      id: "user-1",
      email: "incharge@iit.edu",
      full_name: "Dr. Meera Nair",
      phone: "",
      is_platform_admin: false,
      mfa_enabled: true,
      status: "ACTIVE",
    },
    active_tenant: {
      id: "tenant-1",
      name: "IIT Research Ops",
      slug: "iit-research",
      institution_type: "UNIVERSITY",
      status: "ACTIVE",
      timezone: "Asia/Kolkata",
    },
    membership: {
      id: "mem-1",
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
      "labops.laboratories.view",
      "labops.assets.view",
      "labops.assets.import",
      "labops.bookings.request",
      "labops.bookings.approve",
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
  department_name: "ECE",
  laboratory_type_id: "lt-1",
  laboratory_type_name: "VLSI Lab",
  name: "VLSI Cleanroom",
  code: "ECE-101",
  room_number: "B-101",
  capacity: 20,
  status: "ACTIVE",
  is_bookable: true,
  lock_contained_assets: true,
  incharge_membership_id: "mem-1",
  active_asset_count: 4,
  created_at: "2026-12-01T08:00:00Z",
  updated_at: "2026-12-01T08:00:00Z",
};

const SAMPLE_ASSET: AssetRecord = {
  id: "ast-1",
  campus_id: "camp-1",
  department_id: "dept-1",
  laboratory_id: "lab-1",
  laboratory_code: "ECE-101",
  laboratory_name: "VLSI Cleanroom",
  category_id: "cat-1",
  category_name: "Test Equipment",
  supplier_id: null,
  supplier_name: "",
  asset_code: "EQP-100",
  name: "Network Analyzer",
  manufacturer: "Keysight",
  model_number: "E5071C",
  serial_number: "SN-99",
  purchase_date: "2025-01-15",
  purchase_cost_paise: 1200000,
  warranty_expiry: "2028-01-15",
  condition: "GOOD",
  operational_status: "ACTIVE",
  qr_identifier: "QR-100",
  qr_svg: "<svg></svg>",
  is_bookable: true,
  effective_is_bookable: true,
  booking_mode: "FOLLOW_LAB_LOCK",
  specifications: "",
  created_by_membership_id: "mem-1",
  active_assignment: null,
  created_at: "2026-12-01T08:00:00Z",
  updated_at: "2026-12-01T08:00:00Z",
};

const SAMPLE_BOOKING: BookingRecord = {
  id: "bk-1",
  tenant_id: "tenant-1",
  resource_type: "ASSET",
  laboratory_id: null,
  laboratory_code: "ECE-101",
  laboratory_name: "VLSI Cleanroom",
  asset_id: "ast-1",
  asset_code: "EQP-100",
  asset_name: "Network Analyzer",
  campus_id: "camp-1",
  department_id: "dept-1",
  research_project_id: "proj-1",
  research_project_code: "RP-2026",
  research_project_title: "6G Antenna Arrays",
  requested_by_membership_id: "mem-1",
  requested_by_name: "Dr. Meera Nair",
  requested_by_email: "incharge@iit.edu",
  starts_at: "2026-12-10T09:00:00Z",
  ends_at: "2026-12-10T11:00:00Z",
  purpose: "Antenna S11 sweep calibration",
  status: "PENDING",
  impact_flagged: true,
  created_at: "2026-12-05T10:00:00Z",
  updated_at: "2026-12-05T10:00:00Z",
  approvals: [],
  timeline: [
    {
      event_type: "REQUESTED",
      timestamp: "2026-12-05T10:00:00Z",
      actor_membership_id: "mem-1",
      actor_name: "Dr. Meera Nair",
      actor_email: "incharge@iit.edu",
      remarks: "Antenna S11 sweep calibration",
    },
  ],
  existing_conflict_count: 0,
};

const SAMPLE_IMPORT_JOB: ImportJobRecord = {
  id: "imp-1",
  tenant_id: "tenant-1",
  import_type: "ASSETS",
  source_file_id: "file-src-1",
  source_filename: "ece-assets.csv",
  source_size_bytes: 512,
  error_report_file_id: "file-err-1",
  error_report_filename: "asset-import-errors-imp-1.csv",
  initiated_by_membership_id: "mem-1",
  initiated_by_name: "Dr. Meera Nair",
  initiated_by_email: "incharge@iit.edu",
  status: "PREVIEW_READY",
  total_rows: 2,
  valid_rows: 1,
  imported_rows: 0,
  failed_rows: 1,
  file_format: "CSV",
  detected_headers: ["Code", "Name", "LabCode", "CatCode"],
  column_mapping: {
    asset_code: "Code",
    name: "Name",
    laboratory_code: "LabCode",
    category_code: "CatCode",
  },
  quota_preview: {
    quota_key: "max_assets",
    current_usage: 5,
    incoming_billable_count: 1,
    projected_usage: 6,
    limit_value: 50,
    would_exceed: false,
    message: "",
  },
  sample_valid_rows: [
    {
      row_number: 2,
      asset_code: "EQP-NEW-1",
      name: "Digital Scope",
      laboratory_code: "ECE-101",
      category_code: "INST",
      operational_status: "ACTIVE",
      condition: "GOOD",
      purchase_cost_paise: 150000,
    },
  ],
  row_errors: [
    {
      row_number: 3,
      asset_code: "EQP-BAD",
      field: "laboratory_code",
      error_code: "UNKNOWN_LABORATORY",
      message: "Laboratory code 'NOPE' was not found.",
    },
  ],
  errors_truncated: false,
  fatal_error: "",
  error_report_note: "",
  created_at: "2026-12-05T10:00:00Z",
  completed_at: null,
};

beforeEach(() => {
  vi.clearAllMocks();
  mockNavState.pathname = "/labops/bookings";
  mockNavState.params = { id: "bk-1" };
  mockNavState.searchParams = new URLSearchParams();
});

afterEach(() => {
  cleanup();
});

describe("M4.6 Bookings & Bulk Asset Imports Frontend", () => {
  it("renders bookings schedule, availability check with FOLLOW_LAB_LOCK, request, and approve", async () => {
    vi.spyOn(labopsApi, "listBookings").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_BOOKING],
    });
    vi.spyOn(labopsApi, "listLaboratories").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_LAB],
    });
    vi.spyOn(labopsApi, "listBookableAssets").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_ASSET],
    });
    vi.spyOn(labopsApi, "listLinkableResearchProjects").mockResolvedValue({
      results: [],
    });
    const availSpy = vi.spyOn(labopsApi, "checkBookingAvailability").mockResolvedValue({
      available: false,
      resource_bookable: true,
      follow_lab_lock_active: true,
      resource_type: "ASSET",
      laboratory_id: "lab-1",
      asset_id: "ast-1",
      reason: "Parent lab reserved.",
      blocking_conflict_count: 1,
      conflicts: [
        {
          booking_id: "bk-conflict",
          resource_type: "LABORATORY",
          laboratory_id: "lab-1",
          asset_id: null,
          starts_at: "2026-12-10T09:00:00Z",
          ends_at: "2026-12-10T11:00:00Z",
          status: "APPROVED",
          conflict_source: "FOLLOW_LAB_LOCK",
        },
      ],
    });
    const reqSpy = vi
      .spyOn(labopsApi, "requestBooking")
      .mockRejectedValueOnce(
        new LabOpsClientError({
          code: "GATEWAY_TIMEOUT",
          message: "Temporary upstream timeout",
          status: 504,
          request_id: "req-504",
          timestamp: "2026-12-05T10:00:00Z",
          details: {},
          field_errors: {},
        })
      )
      .mockResolvedValue({
        ...SAMPLE_BOOKING,
        id: "bk-2",
        existing_conflict_count: 1,
      });
    const approveSpy = vi
      .spyOn(labopsApi, "approveBooking")
      .mockRejectedValueOnce(
        new LabOpsClientError({
          code: "INTERNAL_SERVER_ERROR",
          message: "Transient approve timeout",
          status: 500,
          request_id: "req-500",
          timestamp: "2026-12-05T10:01:00Z",
          details: {},
          field_errors: {},
        })
      )
      .mockResolvedValue({
        ...SAMPLE_BOOKING,
        status: "APPROVED",
      });

    renderWithAuth(<BookingsPage />);

    await waitFor(() => {
      expect(screen.getByText(/EQP-100 — Network Analyzer/)).toBeInTheDocument();
    });
    expect(screen.getByText("Outage Impact")).toBeInTheDocument();

    // Open Request dialog -> bookable-assets stays lazy until Resource Type switches to ASSET
    fireEvent.click(screen.getByRole("button", { name: /Request Booking/i }));
    await waitFor(() => {
      expect(screen.getByLabelText("Resource Type")).toBeInTheDocument();
    });
    expect(labopsApi.listBookableAssets).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Resource Type"), {
      target: { value: "ASSET" },
    });
    await waitFor(() => {
      expect(screen.getByRole("option", { name: /EQP-100/i })).toBeInTheDocument();
    });
    fireEvent.change(screen.getByLabelText("Equipment Asset"), {
      target: { value: "ast-1" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Check Availability/i }));

    await waitFor(() => {
      expect(availSpy).toHaveBeenCalled();
      expect(screen.getByText("FOLLOW_LAB_LOCK")).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText(/Purpose/i), {
      target: { value: "VNA Impedance Sweep" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Submit Booking Request/i }));
    await waitFor(() => {
      expect(screen.getByText("Temporary upstream timeout")).toBeInTheDocument();
    });

    // Retry immediately -> preserves the EXACT same Idempotency-Key across transient failure
    fireEvent.click(screen.getByRole("button", { name: /Submit Booking Request/i }));
    await waitFor(() => {
      expect(reqSpy).toHaveBeenCalledTimes(2);
    });
    const firstReqKey = reqSpy.mock.calls[0]?.[1]?.idempotencyKey;
    const retryReqKey = reqSpy.mock.calls[1]?.[1]?.idempotencyKey;
    expect(firstReqKey).toEqual(expect.any(String));
    expect(retryReqKey).toBe(firstReqKey);

    // Self-approve row on list -> retry preserves same key after transient failure
    fireEvent.click(screen.getByRole("button", { name: /^Approve$/i }));
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Confirm Approval/i })
      ).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Confirm Approval/i }));
    await waitFor(() => {
      expect(screen.getByText("Transient approve timeout")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Confirm Approval/i }));
    await waitFor(() => {
      expect(approveSpy).toHaveBeenCalledTimes(2);
    });
    const approveKey1 = approveSpy.mock.calls[0]?.[2]?.idempotencyKey;
    const approveKey2 = approveSpy.mock.calls[1]?.[2]?.idempotencyKey;
    expect(approveKey1).toEqual(expect.any(String));
    expect(approveKey2).toBe(approveKey1);
    expect(approveSpy).toHaveBeenLastCalledWith(
      "bk-1",
      expect.objectContaining({ expected_updated_at: SAMPLE_BOOKING.updated_at }),
      { idempotencyKey: approveKey1 }
    );
  });

  it("renders BookingDetailPage with outage impact alert, immutable approvals & audit timeline", async () => {
    vi.spyOn(labopsApi, "getBooking").mockResolvedValue({
      ...SAMPLE_BOOKING,
      status: "COMPLETED",
      approvals: [
        {
          id: "appr-1",
          decision: "APPROVED",
          remarks: "Cleared for test bench",
          decided_at: "2026-12-05T10:15:00Z",
          decided_by_membership_id: "mem-1",
          decided_by_name: "Dr. Meera Nair",
          decided_by_email: "incharge@iit.edu",
        },
      ],
      timeline: [
        ...SAMPLE_BOOKING.timeline,
        {
          event_type: "APPROVED",
          timestamp: "2026-12-05T10:15:00Z",
          actor_membership_id: "mem-1",
          actor_name: "Dr. Meera Nair",
          actor_email: "incharge@iit.edu",
          remarks: "Cleared for test bench",
        },
        {
          event_type: "CHECKED_IN",
          timestamp: "2026-12-10T09:01:00Z",
          actor_membership_id: "mem-1",
          actor_name: "Dr. Meera Nair",
          actor_email: "incharge@iit.edu",
          remarks: "",
        },
        {
          event_type: "COMPLETED",
          timestamp: "2026-12-10T10:55:00Z",
          actor_membership_id: "mem-1",
          actor_name: "Dr. Meera Nair",
          actor_email: "incharge@iit.edu",
          remarks: "Complete",
        },
      ],
    });

    renderWithAuth(<BookingDetailPage />);

    await waitFor(() => {
      expect(
        screen.getByText("Resource Outage or Status Impact Flagged")
      ).toBeInTheDocument();
    });
    expect(screen.getByText(/Decided by Dr\. Meera Nair/)).toBeInTheDocument();
    expect(screen.getByText("CHECKED_IN")).toBeInTheDocument();
    expect(screen.getByText("COMPLETED")).toBeInTheDocument();
  });

  it("drives the 3-step Bulk Asset Import wizard with column mapping, error CSV & atomic confirm", async () => {
    vi.spyOn(labopsApi, "listImportJobs").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(labopsApi, "uploadAssetImportFile").mockResolvedValue({
      id: "file-src-1",
      tenant_id: "tenant-1",
      module: "labops",
      original_filename: "ece-assets.csv",
      s3_key: "tenants/tenant-1/labops/ece-assets.csv",
      mime_type: "text/csv",
      size_bytes: 512,
      upload_status: "AVAILABLE",
      scan_status: "CLEAN",
      sha256_checksum: "0".repeat(64),
      uploaded_by_membership_id: "mem-1",
      created_at: "2026-12-05T10:00:00Z",
    });
    vi.spyOn(labopsApi, "createImportJob").mockResolvedValue(SAMPLE_IMPORT_JOB);
    const revalSpy = vi.spyOn(labopsApi, "validateImportJob").mockResolvedValue({
      ...SAMPLE_IMPORT_JOB,
      failed_rows: 1,
    });
    const dlSpy = vi
      .spyOn(labopsApi, "getImportErrorReportDownloadUrl")
      .mockResolvedValue({
        import_job_id: "imp-1",
        file_record_id: "file-err-1",
        original_filename: "errors.csv",
        mime_type: "text/csv",
        size_bytes: 120,
        download_url: "https://s3.local/errors.csv",
        expires_in: 300,
      });
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);
    const confirmSpy = vi
      .spyOn(labopsApi, "confirmImportJob")
      .mockRejectedValueOnce(
        new LabOpsClientError({
          code: "CONFLICT",
          message: "Asset code collision",
          status: 409,
          request_id: "req-1",
          timestamp: "2026-12-05T10:02:00Z",
          details: {},
          field_errors: {},
        })
      )
      .mockResolvedValueOnce({
        ...SAMPLE_IMPORT_JOB,
        status: "COMPLETED",
        imported_rows: 1,
        completed_at: "2026-12-05T10:05:00Z",
      });

    renderWithAuth(<AssetBulkImportPage />);

    const fileInput = screen.getByLabelText("Spreadsheet File");
    const csvFile = new File(["Code,Name,LabCode,CatCode\n"], "ece-assets.csv", {
      type: "text/csv",
    });
    fireEvent.change(fileInput, { target: { files: [csvFile] } });
    fireEvent.click(screen.getByRole("button", { name: /Upload & Validate Sheet/i }));

    await waitFor(() => {
      expect(screen.getByText(/Validation Errors \(1\)/)).toBeInTheDocument();
    });
    expect(screen.getByText("EQP-NEW-1")).toBeInTheDocument();

    // Update a column mapping and re-validate
    fireEvent.click(screen.getByRole("button", { name: /Apply Mapping & Re-Validate/i }));
    await waitFor(() => {
      expect(revalSpy).toHaveBeenCalled();
    });

    // Download sanitized error CSV
    fireEvent.click(screen.getByRole("button", { name: /Download Error CSV/i }));
    await waitFor(() => {
      expect(dlSpy).toHaveBeenCalledWith("imp-1");
      expect(openSpy).toHaveBeenCalledWith(
        "https://s3.local/errors.csv",
        "_blank",
        "noopener,noreferrer"
      );
    });

    // Skip invalid rows -> test atomic failure surfacing then success
    fireEvent.click(screen.getByLabelText(/Skip 1 invalid row\(s\)/i));
    fireEvent.click(screen.getByRole("button", { name: /Confirm & Import Assets/i }));
    await waitFor(() => {
      expect(screen.getByText("Asset code collision")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Confirm & Import Assets/i }));
    await waitFor(() => {
      expect(confirmSpy).toHaveBeenCalledTimes(2);
      expect(
        screen.getByText(/Commit succeeded: 1 asset\(s\) created atomically\./)
      ).toBeInTheDocument();
    });
    const confirmKey1 = confirmSpy.mock.calls[0]?.[2]?.idempotencyKey;
    const confirmKey2 = confirmSpy.mock.calls[1]?.[2]?.idempotencyKey;
    expect(confirmKey1).toEqual(expect.any(String));
    expect(confirmKey2).toBe(confirmKey1);
    expect(confirmSpy).toHaveBeenLastCalledWith(
      "imp-1",
      { skip_invalid_rows: true },
      { idempotencyKey: confirmKey1 }
    );
    openSpy.mockRestore();
  });

  it("gates Bookings & Bulk Asset Import links in AppShell by RBAC permissions and OWNED_ONLY scope", () => {
    renderWithAuth(
      <AppShell>
        <div>Body</div>
      </AppShell>
    );
    expect(screen.getAllByRole("link", { name: "Bookings" }).length).toBeGreaterThan(0);
    expect(
      screen.getAllByRole("link", { name: "Bulk Asset Import" }).length
    ).toBeGreaterThan(0);

    cleanup();
    renderWithAuth(
      <AppShell>
        <div>Owned Only</div>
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
    expect(screen.getAllByRole("link", { name: "Bookings" }).length).toBeGreaterThan(0);
    expect(
      screen.queryByRole("link", { name: "Bulk Asset Import" })
    ).not.toBeInTheDocument();

    cleanup();
    renderWithAuth(
      <AppShell>
        <div>Restricted</div>
      </AppShell>,
      buildAuth({ permissions: ["research.projects.view"] })
    );
    expect(screen.queryByRole("link", { name: "Bookings" })).not.toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Bulk Asset Import" })
    ).not.toBeInTheDocument();
  });

  it("enforces required rejection remarks, OWNED_ONLY approve gate & template/inspect error handling", async () => {
    // 1. OWNED_ONLY with custom approve perm never sees Approve/Reject controls on bookings
    vi.spyOn(labopsApi, "listBookings").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_BOOKING],
    });
    renderWithAuth(
      <BookingsPage />,
      buildAuth({
        membership: {
          id: "mem-other",
          scope_level: "OWNED_ONLY",
          primary_campus_id: null,
          primary_department_id: null,
          scoped_campus_ids: [],
          scoped_department_ids: [],
          permission_version: 1,
        },
      })
    );
    await waitFor(() => {
      expect(screen.getByText(/EQP-100 — Network Analyzer/)).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /^Approve$/i })).not.toBeInTheDocument();

    cleanup();

    // 2. Reject action requires non-empty remarks before submitting
    vi.spyOn(labopsApi, "listBookings").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_BOOKING],
    });
    const rejSpy = vi.spyOn(labopsApi, "rejectBooking").mockResolvedValue({
      ...SAMPLE_BOOKING,
      status: "REJECTED",
    });
    renderWithAuth(<BookingsPage />);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /^Reject$/i })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /^Reject$/i }));
    const confirmRejectBtn = screen.getByRole("button", { name: /Reject Request/i });
    expect(confirmRejectBtn).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/Rejection Reason \(Required\)/i), {
      target: { value: "Bench under maintenance" },
    });
    expect(confirmRejectBtn).not.toBeDisabled();
    fireEvent.click(confirmRejectBtn);
    await waitFor(() => {
      expect(rejSpy).toHaveBeenCalledWith(
        "bk-1",
        {
          remarks: "Bench under maintenance",
          expected_updated_at: SAMPLE_BOOKING.updated_at,
        },
        { idempotencyKey: expect.any(String) }
      );
    });

    cleanup();

    // 3. Import wizard handles template download button & inspect failure cleanly
    vi.spyOn(labopsApi, "listImportJobs").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_IMPORT_JOB],
    });
    const tplSpy = vi.spyOn(labopsApi, "downloadAssetImportTemplate").mockResolvedValue();
    vi.spyOn(labopsApi, "getImportJob").mockRejectedValue(
      new LabOpsClientError({
        code: "NOT_FOUND",
        message: "Import job unavailable",
        status: 404,
        request_id: "req-404",
        timestamp: "2026-12-05T10:05:00Z",
        details: {},
        field_errors: {},
      })
    );
    renderWithAuth(<AssetBulkImportPage />);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /^Inspect$/i })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /CSV Template/i }));
    await waitFor(() => {
      expect(tplSpy).toHaveBeenCalledWith("csv");
    });
    fireEvent.click(screen.getByRole("button", { name: /^Inspect$/i }));
    await waitFor(() => {
      expect(screen.getByText("Import job unavailable")).toBeInTheDocument();
    });
  });

  it("gates bookings/import queries by RBAC permissions & OWNED_ONLY and rotates idempotency keys on input edits", async () => {
    const blockedListBookingsSpy = vi.spyOn(labopsApi, "listBookings");
    const blockedGetBookingSpy = vi.spyOn(labopsApi, "getBooking");
    const blockedListImportsSpy = vi.spyOn(labopsApi, "listImportJobs");

    renderWithAuth(
      <BookingsPage />,
      buildAuth({ permissions: ["research.projects.view"] })
    );
    expect(screen.getByText("Booking workspace access restricted")).toBeInTheDocument();
    expect(blockedListBookingsSpy).not.toHaveBeenCalled();

    cleanup();
    renderWithAuth(
      <BookingDetailPage />,
      buildAuth({ permissions: ["research.projects.view"] })
    );
    expect(screen.getByText("Booking access restricted")).toBeInTheDocument();
    expect(blockedGetBookingSpy).not.toHaveBeenCalled();

    cleanup();
    renderWithAuth(
      <AssetBulkImportPage />,
      buildAuth({ permissions: ["labops.assets.view"] })
    );
    expect(screen.getByText("Bulk Asset Import access restricted")).toBeInTheDocument();
    expect(blockedListImportsSpy).not.toHaveBeenCalled();

    cleanup();
    renderWithAuth(
      <AssetBulkImportPage />,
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
    expect(screen.getByText("Bulk Asset Import access restricted")).toBeInTheDocument();
    expect(blockedListImportsSpy).not.toHaveBeenCalled();

    // Changing remarks in BookingActionDialog after an error rotates to a new Idempotency-Key
    cleanup();
    vi.spyOn(labopsApi, "listBookings").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_BOOKING],
    });
    const rejSpy = vi
      .spyOn(labopsApi, "rejectBooking")
      .mockRejectedValueOnce(
        new LabOpsClientError({
          code: "CONFLICT",
          message: "Initial failure",
          status: 409,
          request_id: "req-409",
          timestamp: "2026-12-05T10:02:00Z",
          details: {},
          field_errors: {},
        })
      )
      .mockResolvedValue({
        ...SAMPLE_BOOKING,
        status: "REJECTED",
      });
    renderWithAuth(<BookingsPage />);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /^Reject$/i })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /^Reject$/i }));
    fireEvent.change(screen.getByLabelText(/Rejection Reason \(Required\)/i), {
      target: { value: "First reason" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Reject Request/i }));
    await waitFor(() => {
      expect(screen.getByText("Initial failure")).toBeInTheDocument();
    });
    fireEvent.change(screen.getByLabelText(/Rejection Reason \(Required\)/i), {
      target: { value: "Updated reason" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Reject Request/i }));
    await waitFor(() => {
      expect(rejSpy).toHaveBeenCalledTimes(2);
    });
    const k1 = rejSpy.mock.calls[0]?.[2]?.idempotencyKey;
    const k2 = rejSpy.mock.calls[1]?.[2]?.idempotencyKey;
    expect(k1).toEqual(expect.any(String));
    expect(k2).toEqual(expect.any(String));
    expect(k2).not.toBe(k1);
  });

  it("rejects non-CSV/XLSX files client-side before upload", async () => {
    vi.spyOn(labopsApi, "listImportJobs").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    const uploadSpy = vi.spyOn(labopsApi, "uploadAssetImportFile");
    renderWithAuth(<AssetBulkImportPage />);

    const fileInput = screen.getByLabelText("Spreadsheet File");
    const badFile = new File(["plain text"], "notes.txt", { type: "text/plain" });
    fireEvent.change(fileInput, { target: { files: [badFile] } });

    expect(
      screen.getByText(/Only \.csv or \.xlsx spreadsheet files are supported\./)
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Upload & Validate Sheet/i })
    ).toBeDisabled();
    expect(uploadSpy).not.toHaveBeenCalled();
  });
});
