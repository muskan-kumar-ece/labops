import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import fs from "node:fs";
import path from "node:path";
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

import BookingDetailPage from "@/app/(platform)/labops/bookings/[id]/page";
import BookingsPage from "@/app/(platform)/labops/bookings/page";
import { PaginatedSearchSelect as IndustryOpsPaginatedSearchSelect } from "@/components/industryops/PaginatedSearchSelect";
import { AssetFormDialog } from "@/components/labops/AssetFormDialog";
import { BookingRequestDialog } from "@/components/labops/BookingRequestDialog";
import { StockMovementDialog } from "@/components/labops/InventoryLedgerDialogs";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ProjectLabResourcesTab } from "@/components/researchops/ProjectOutputsAndLabResourcesTab";
import { PaginatedSearchSelect } from "@/components/shared/PaginatedSearchSelect";
import { SearchableSelect } from "@/components/shared/SearchableSelect";
import * as labopsApi from "@/lib/api/labops";
import * as researchopsApi from "@/lib/api/researchops";
import { AuthProvider } from "@/lib/auth/context";
import { AuthContextPayload } from "@/lib/auth/types";
import {
  AssetRecord,
  BookableAssetOptionRecord,
  BookingRecord,
  LaboratoryRecord,
  LinkableResearchProjectRecord,
} from "@/lib/types/labops";

function buildAuth(overrides: Partial<AuthContextPayload> = {}): AuthContextPayload {
  return {
    user: {
      id: "user-p74-1",
      email: "guide@univ.edu",
      full_name: "Dr. Kabir Rao",
      phone: "",
      is_platform_admin: false,
      mfa_enabled: true,
      status: "ACTIVE",
    },
    active_tenant: {
      id: "tenant-a",
      name: "Uni Research",
      slug: "uni-research",
      institution_type: "UNIVERSITY",
      status: "ACTIVE",
      timezone: "Asia/Kolkata",
    },
    membership: {
      id: "mem-guide-1",
      scope_level: "OWNED_ONLY",
      primary_campus_id: "camp-1",
      primary_department_id: "dept-1",
      scoped_campus_ids: ["camp-1", "camp-2"],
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
    roles: ["faculty_member"],
    permissions: [
      "labops.laboratories.view",
      "labops.assets.view",
      "labops.bookings.request",
      "researchops.projects.view",
    ],
    requires_mfa: false,
    mfa_verified: true,
    session_id: "sess-p74-1",
    workspaces: [],
    ...overrides,
  };
}

function renderWithAuth(
  ui: ReactNode,
  auth: AuthContextPayload = buildAuth(),
  queryClient?: QueryClient
) {
  const qc =
    queryClient ??
    new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
  return {
    qc,
    ...render(
      <QueryClientProvider client={qc}>
        <AuthProvider initialAuth={auth}>{ui}</AuthProvider>
      </QueryClientProvider>
    ),
  };
}

const LAB_C1_ID = "01950000-0000-7000-8000-000000000101";
const ASSET_C1_A_ID = "01950000-0000-7000-8000-000000000201";
const ASSET_C1_B_ID = "01950000-0000-7000-8000-000000000202";
const ASSET_C2_ID = "01950000-0000-7000-8000-000000000203";
const PROJ_C1_ID = "01950000-0000-7000-8000-000000000301";
const PROJ_C2_ID = "01950000-0000-7000-8000-000000000302";
const STALE_PROJ_ID = "01950000-0000-7000-8000-000000000999";

const SAMPLE_LAB: LaboratoryRecord = {
  id: LAB_C1_ID,
  campus_id: "camp-1",
  campus_name: "North Campus",
  department_id: "dept-1",
  department_name: "Robotics",
  laboratory_type_id: "lt-1",
  laboratory_type_name: "Robotics Bay",
  name: "Autonomous Systems Lab",
  code: "ROB-101",
  room_number: "R-12",
  capacity: 15,
  status: "ACTIVE",
  is_bookable: true,
  lock_contained_assets: true,
  incharge_membership_id: "mem-mgr",
  active_asset_count: 3,
  created_at: "2026-12-01T08:00:00Z",
  updated_at: "2026-12-01T08:00:00Z",
};

const ASSET_C1_A: BookableAssetOptionRecord = {
  id: ASSET_C1_A_ID,
  asset_code: "LIDAR-01",
  name: "Velodyne 3D Lidar",
  laboratory_id: LAB_C1_ID,
  laboratory_code: "ROB-101",
  laboratory_name: "Autonomous Systems Lab",
  campus_id: "camp-1",
  department_id: "dept-1",
  operational_status: "ACTIVE",
  is_bookable: true,
  booking_mode: "FOLLOW_LAB_LOCK",
  effective_is_bookable: true,
};

const ASSET_C1_B: BookableAssetOptionRecord = {
  id: ASSET_C1_B_ID,
  asset_code: "DRONE-02",
  name: "Hexacopter Test Rig",
  laboratory_id: LAB_C1_ID,
  laboratory_code: "ROB-101",
  laboratory_name: "Autonomous Systems Lab",
  campus_id: "camp-1",
  department_id: "dept-1",
  operational_status: "ACTIVE",
  is_bookable: true,
  booking_mode: "FOLLOW_LAB_LOCK",
  effective_is_bookable: true,
};

const PROJ_C1: LinkableResearchProjectRecord = {
  id: PROJ_C1_ID,
  project_code: "INNO-201",
  title: "Edge Lidar Mapping",
  project_type: "INNOVATION",
  status: "IN_PROGRESS",
  campus_id: "camp-1",
  department_id: "dept-1",
};

const PROJ_C2: LinkableResearchProjectRecord = {
  id: PROJ_C2_ID,
  project_code: "INNO-202",
  title: "Campus 2 Hydro Sensor",
  project_type: "INNOVATION",
  status: "APPROVED",
  campus_id: "camp-2",
  department_id: "dept-2",
};

const BASE_BOOKING: BookingRecord = {
  id: "bk-1",
  tenant_id: "tenant-a",
  resource_type: "ASSET",
  laboratory_id: null,
  laboratory_code: "ROB-101",
  laboratory_name: "Autonomous Systems Lab",
  asset_id: ASSET_C1_A_ID,
  asset_code: "LIDAR-01",
  asset_name: "Velodyne 3D Lidar",
  campus_id: "camp-1",
  department_id: "dept-1",
  research_project_id: PROJ_C1_ID,
  research_project_code: "INNO-201",
  research_project_title: "Edge Lidar Mapping",
  requested_by_membership_id: "mem-guide-1",
  requested_by_name: "Dr. Kabir Rao",
  requested_by_email: "guide@univ.edu",
  starts_at: "2027-02-10T09:00:00Z",
  ends_at: "2027-02-10T11:00:00Z",
  purpose: "Autonomous corridor flight calibration",
  status: "APPROVED",
  impact_flagged: true,
  impact_reason: "RESEARCH_PROJECT_CANCELLED",
  created_at: "2027-02-01T08:00:00Z",
  updated_at: "2027-02-01T08:00:00Z",
  approvals: [],
  timeline: [
    {
      event_type: "IMPACT_FLAGGED",
      timestamp: "2027-02-02T10:00:00Z",
      actor_membership_id: null,
      actor_name: "System",
      actor_email: "",
      remarks: "ResearchProject INNO-201 cancelled",
    },
  ],
  existing_conflict_count: 0,
};

describe("P7.4 Stage B Workflow C Frontend Suite", () => {
  beforeEach(() => {
    mockNavState.pathname = "/labops/bookings";
    mockNavState.params = { id: "bk-1" };
    mockNavState.searchParams = new URLSearchParams();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("re-exports PaginatedSearchSelect identically and supports client filtering & retry in SearchableSelect", async () => {
    expect(IndustryOpsPaginatedSearchSelect).toBe(PaginatedSearchSelect);

    const retrySpy = vi.fn();
    const changeSpy = vi.fn();
    const { rerender } = render(
      <SearchableSelect<LinkableResearchProjectRecord>
        id="proj-sel"
        items={[PROJ_C1, PROJ_C2]}
        value=""
        onChange={changeSpy}
        isError
        errorTitle="Load failed"
        errorMessage="Backend timeout"
        onRetry={retrySpy}
        label="Project"
        placeholderOption="Select..."
        searchLabel="Search projects"
        searchPlaceholder="Search..."
        emptyMessage="None"
        emptySearchMessage="No matches"
        getOptionId={(p) => p.id}
        getOptionLabel={(p) => `${p.project_code} — ${p.title}`}
      />
    );

    expect(screen.getByRole("alert")).toHaveTextContent(/Load failed: Backend timeout/);
    fireEvent.click(screen.getByRole("button", { name: /Retry/i }));
    expect(retrySpy).toHaveBeenCalledTimes(1);

    rerender(
      <SearchableSelect<LinkableResearchProjectRecord>
        id="proj-sel"
        items={[PROJ_C1, PROJ_C2]}
        value=""
        onChange={changeSpy}
        label="Project"
        placeholderOption="Select..."
        searchLabel="Search projects"
        searchPlaceholder="Search..."
        emptyMessage="None"
        emptySearchMessage="No matches"
        getOptionId={(p) => p.id}
        getOptionLabel={(p) => `${p.project_code} — ${p.title}`}
      />
    );

    fireEvent.change(screen.getByLabelText("Search projects"), {
      target: { value: "Hydro" },
    });
    expect(screen.getByText(/Showing 1 of 2 matching "Hydro"/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Project"), {
      target: { value: PROJ_C2.id },
    });
    expect(changeSpy).toHaveBeenCalledWith(PROJ_C2.id);
  });

  it("handles SearchableSelect projects, bookable-assets pagination, project-linked availability, and state reset on project change", async () => {
    vi.spyOn(labopsApi, "listLinkableResearchProjects").mockResolvedValue({
      results: [PROJ_C1, PROJ_C2],
    });
    vi.spyOn(labopsApi, "listLaboratories").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_LAB],
    });
    const assetC2: BookableAssetOptionRecord = {
      ...ASSET_C1_A,
      id: ASSET_C2_ID,
      asset_code: "HYDRO-01",
      name: "Acoustic Hydro Sensor",
      laboratory_id: "01950000-0000-7000-8000-000000000102",
      laboratory_code: "HYD-201",
      laboratory_name: "Hydro Lab",
      campus_id: "camp-2",
      department_id: "dept-2",
    };
    const bookableSpy = vi
      .spyOn(labopsApi, "listBookableAssets")
      .mockImplementation(async (params) => {
        if (params?.research_project_id === PROJ_C2.id) {
          return {
            count: 1,
            next: null,
            previous: null,
            results: [assetC2],
          };
        }
        if (params?.search) {
          return {
            count: 1,
            next: null,
            previous: null,
            results: [ASSET_C1_B],
          };
        }
        if ((params?.page ?? 1) === 1) {
          return {
            count: 2,
            next: "/api/v1/labops/bookings/bookable-assets/?page=2",
            previous: null,
            results: [ASSET_C1_A],
          };
        }
        return {
          count: 2,
          next: null,
          previous: "/api/v1/labops/bookings/bookable-assets/?page=1",
          results: [ASSET_C1_B],
        };
      });
    const availSpy = vi.spyOn(labopsApi, "checkBookingAvailability").mockResolvedValue({
      available: true,
      resource_bookable: true,
      follow_lab_lock_active: false,
      resource_type: "ASSET",
      laboratory_id: "lab-c1",
      asset_id: "ast-c1-1",
      reason: "",
      blocking_conflict_count: 0,
      conflicts: [],
    });
    const reqSpy = vi.spyOn(labopsApi, "requestBooking").mockResolvedValue(BASE_BOOKING);
    const idemSpy = vi.spyOn(labopsApi, "createSubmissionIdempotencyKey");

    renderWithAuth(<BookingRequestDialog open onClose={vi.fn()} onSuccess={vi.fn()} />);

    // Non-paginated selector receives zero pagination params and renders loaded projects
    await waitFor(() => {
      expect(labopsApi.listLinkableResearchProjects).toHaveBeenCalledWith();
      expect(screen.getByRole("option", { name: /INNO-201/ })).toBeInTheDocument();
      expect(screen.getByRole("option", { name: /INNO-202/ })).toBeInTheDocument();
    });
    // bookable-assets stays lazy until ASSET chosen
    expect(bookableSpy).not.toHaveBeenCalled();

    // Select PROJ_C1 and switch to ASSET
    fireEvent.change(screen.getByLabelText("Linked Research Project (Optional)"), {
      target: { value: PROJ_C1.id },
    });
    fireEvent.change(screen.getByLabelText("Resource Type"), {
      target: { value: "ASSET" },
    });

    await waitFor(() => {
      expect(bookableSpy).toHaveBeenCalledWith(
        expect.objectContaining({ research_project_id: PROJ_C1.id, page: 1 })
      );
      expect(screen.getByRole("option", { name: /LIDAR-01/ })).toBeInTheDocument();
    });

    // Load more loads page 2
    fireEvent.click(screen.getByRole("button", { name: /Load more/i }));
    await waitFor(() => {
      expect(bookableSpy).toHaveBeenCalledWith(
        expect.objectContaining({ page: 2, research_project_id: PROJ_C1.id })
      );
      expect(screen.getByRole("option", { name: /DRONE-02/ })).toBeInTheDocument();
    });

    // Select asset, run Check Availability -> forwards research_project_id
    fireEvent.change(screen.getByLabelText("Equipment Asset"), {
      target: { value: ASSET_C1_A.id },
    });
    fireEvent.click(screen.getByRole("button", { name: /Check Availability/i }));

    await waitFor(() => {
      expect(availSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          resource_type: "ASSET",
          asset_id: ASSET_C1_A.id,
          research_project_id: PROJ_C1.id,
        })
      );
      expect(screen.getByText(/Slot available for approval/i)).toBeInTheDocument();
    });

    // Changing to PROJ_C2 (campus-2) clears stale availability, clears incompatible asset, & rotates idemKey
    const callsBeforeChange = idemSpy.mock.calls.length;
    fireEvent.change(screen.getByLabelText("Linked Research Project (Optional)"), {
      target: { value: PROJ_C2.id },
    });
    expect(screen.queryByText(/Slot available for approval/i)).not.toBeInTheDocument();
    expect((screen.getByLabelText("Equipment Asset") as HTMLSelectElement).value).toBe(
      ""
    );
    expect(idemSpy.mock.calls.length).toBeGreaterThan(callsBeforeChange);

    // Wait for Campus-2 bookable asset option to render, then select & submit
    await waitFor(() => {
      expect(bookableSpy).toHaveBeenCalledWith(
        expect.objectContaining({ research_project_id: PROJ_C2.id })
      );
      expect(screen.getByRole("option", { name: /HYDRO-01/ })).toBeInTheDocument();
    });
    fireEvent.change(screen.getByLabelText("Equipment Asset"), {
      target: { value: assetC2.id },
    });
    fireEvent.change(screen.getByLabelText(/Purpose/i), {
      target: { value: "Cross-campus sensor calibration" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Submit Booking Request/i }));
    await waitFor(() => {
      expect(reqSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          research_project_id: PROJ_C2.id,
          asset_id: assetC2.id,
        }),
        expect.objectContaining({ idempotencyKey: expect.any(String) })
      );
    });
  });

  it("defaults booking resource type to ASSET when lacking labops.laboratories.view while preserving LABORATORY option notice", async () => {
    const labSpy = vi.spyOn(labopsApi, "listLaboratories").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(labopsApi, "listLinkableResearchProjects").mockResolvedValue({
      results: [PROJ_C1],
    });
    const bookableSpy = vi.spyOn(labopsApi, "listBookableAssets").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [ASSET_C1_A],
    });

    const requesterOnlyAuth = buildAuth({
      permissions: ["labops.bookings.request"],
    });
    renderWithAuth(
      <BookingRequestDialog open onClose={vi.fn()} onSuccess={vi.fn()} />,
      requesterOnlyAuth
    );

    // Defaults immediately to ASSET when labops.laboratories.view is absent
    expect((screen.getByLabelText("Resource Type") as HTMLSelectElement).value).toBe(
      "ASSET"
    );
    await waitFor(() => {
      expect(bookableSpy).toHaveBeenCalled();
      expect(screen.getByRole("option", { name: /LIDAR-01/ })).toBeInTheDocument();
    });
    expect(labSpy).not.toHaveBeenCalled();

    // Switching manually to LABORATORY renders guidance banner without calling listLaboratories
    fireEvent.change(screen.getByLabelText("Resource Type"), {
      target: { value: "LABORATORY" },
    });
    expect(screen.getByText(/Browsing laboratories requires the/i)).toBeInTheDocument();
    expect(labSpy).not.toHaveBeenCalled();
  });

  it("rejects malformed UUID prefill and blocks silent general-use fallback on stale/inaccessible project prefill (AUD-M74SB-01/02/03)", async () => {
    vi.spyOn(labopsApi, "listBookings").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(labopsApi, "listLinkableResearchProjects").mockResolvedValue({
      results: [PROJ_C1, PROJ_C2],
    });
    const bookableSpy = vi.spyOn(labopsApi, "listBookableAssets").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [ASSET_C1_A],
    });
    const sampleAssetRecord: AssetRecord = {
      id: ASSET_C1_A.id,
      campus_id: ASSET_C1_A.campus_id,
      department_id: ASSET_C1_A.department_id,
      laboratory_id: ASSET_C1_A.laboratory_id,
      laboratory_code: ASSET_C1_A.laboratory_code,
      laboratory_name: ASSET_C1_A.laboratory_name,
      category_id: "01950000-0000-7000-8000-000000000401",
      category_name: "Lidar",
      supplier_id: null,
      supplier_name: "",
      asset_code: ASSET_C1_A.asset_code,
      name: ASSET_C1_A.name,
      manufacturer: "",
      model_number: "",
      serial_number: "",
      purchase_date: null,
      purchase_cost_paise: null,
      warranty_expiry: null,
      condition: "GOOD",
      operational_status: "ACTIVE",
      qr_identifier: "QR-1",
      qr_url: "/q/QR-1",
      qr_svg: "",
      is_bookable: true,
      booking_mode: "FOLLOW_LAB_LOCK",
      effective_is_bookable: true,
      specifications: "3D Lidar",
      created_by_membership_id: "mem-guide-1",
      active_assignment: null,
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    };
    const getAssetSpy = vi
      .spyOn(labopsApi, "getAsset")
      .mockResolvedValue(sampleAssetRecord);
    const reqSpy = vi.spyOn(labopsApi, "requestBooking").mockResolvedValue(BASE_BOOKING);

    // 1. Malformed URL params (research_project_id & asset_id) rejected before API calls & block submit
    mockNavState.searchParams = new URLSearchParams(
      "new=1&resource_type=ASSET&research_project_id=not-a-uuid&asset_id=bad-asset-id"
    );
    renderWithAuth(
      <BookingsPage />,
      buildAuth({ permissions: ["labops.bookings.request", "labops.assets.view"] })
    );

    await waitFor(() => {
      expect(
        screen.getByText(/deep-linked research project identifier is not a valid UUID/i)
      ).toBeInTheDocument();
      expect(
        screen.getByText(/deep-linked equipment asset identifier is not a valid UUID/i)
      ).toBeInTheDocument();
    });
    expect(bookableSpy).not.toHaveBeenCalled();
    expect(getAssetSpy).not.toHaveBeenCalled();
    expect(
      screen.getByRole("button", { name: /Submit Booking Request/i })
    ).toBeDisabled();

    // Explicit opt-in clears the invalid project block and unlocks general academic booking
    fireEvent.click(
      screen.getByRole("button", { name: /Continue without linked project/i })
    );
    await waitFor(() => {
      expect(bookableSpy).toHaveBeenCalledWith(
        expect.objectContaining({ research_project_id: undefined })
      );
    });
    expect(
      screen.getByRole("button", { name: /Submit Booking Request/i })
    ).not.toBeDisabled();

    cleanup();
    bookableSpy.mockClear();

    // 2. Syntactically valid UUID that is stale / inaccessible must NOT trigger bookable-assets with stale UUID
    mockNavState.searchParams = new URLSearchParams(
      `new=1&resource_type=ASSET&research_project_id=${STALE_PROJ_ID}`
    );
    renderWithAuth(<BookingsPage />);

    await waitFor(() => {
      expect(
        screen.getByText(/deep-linked research project is unavailable, non-linkable/i)
      ).toBeInTheDocument();
    });
    expect(bookableSpy).not.toHaveBeenCalledWith(
      expect.objectContaining({ research_project_id: STALE_PROJ_ID })
    );
    expect(
      screen.getByRole("button", { name: /Submit Booking Request/i })
    ).toBeDisabled();

    fireEvent.click(
      screen.getByRole("button", { name: /Continue without linked project/i })
    );
    await waitFor(() => {
      expect(bookableSpy).toHaveBeenCalled();
    });

    cleanup();
    bookableSpy.mockClear();
    getAssetSpy.mockClear();

    // 3. AUD-M74SB-02: Prefilled asset resolves campus, retains compatible project, & clears unloaded/mismatched asset
    let resolveAssetPromise: ((val: AssetRecord) => void) | undefined;
    getAssetSpy.mockImplementationOnce(
      () =>
        new Promise((res) => {
          resolveAssetPromise = res;
        })
    );
    renderWithAuth(
      <BookingRequestDialog
        open
        defaultResourceType="ASSET"
        defaultAssetId={ASSET_C1_A.id}
        onClose={vi.fn()}
        onSuccess={vi.fn()}
      />
    );
    await waitFor(() => {
      expect(getAssetSpy).toHaveBeenCalledWith(ASSET_C1_A.id);
    });
    // Switching project BEFORE prefilled asset campus resolves conservatively clears assetId
    fireEvent.change(screen.getByLabelText("Linked Research Project (Optional)"), {
      target: { value: PROJ_C1.id },
    });
    expect((screen.getByLabelText("Equipment Asset") as HTMLSelectElement).value).toBe(
      ""
    );
    expect(reqSpy).not.toHaveBeenCalled();
    resolveAssetPromise?.(sampleAssetRecord);

    cleanup();
    getAssetSpy.mockResolvedValueOnce(sampleAssetRecord);
    renderWithAuth(
      <BookingRequestDialog
        open
        defaultResourceType="ASSET"
        defaultAssetId={ASSET_C1_A.id}
        onClose={vi.fn()}
        onSuccess={vi.fn()}
      />
    );
    await waitFor(() => {
      expect((screen.getByLabelText("Equipment Asset") as HTMLSelectElement).value).toBe(
        ASSET_C1_A.id
      );
    });
    // Matching campus preserves prefilled asset; mismatched campus clears it
    fireEvent.change(screen.getByLabelText("Linked Research Project (Optional)"), {
      target: { value: PROJ_C1.id },
    });
    expect((screen.getByLabelText("Equipment Asset") as HTMLSelectElement).value).toBe(
      ASSET_C1_A.id
    );
    fireEvent.change(screen.getByLabelText("Linked Research Project (Optional)"), {
      target: { value: PROJ_C2.id },
    });
    expect((screen.getByLabelText("Equipment Asset") as HTMLSelectElement).value).toBe(
      ""
    );

    cleanup();

    // 4. AUD-M74SB-03: + Request Booking defaults to ASSET without labs.view and LABORATORY with labs.view
    mockNavState.searchParams = new URLSearchParams();
    renderWithAuth(
      <BookingsPage />,
      buildAuth({ permissions: ["labops.bookings.request"] })
    );
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Request Booking/i })
      ).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Request Booking/i }));
    await waitFor(() => {
      expect((screen.getByLabelText("Resource Type") as HTMLSelectElement).value).toBe(
        "ASSET"
      );
    });

    cleanup();
    renderWithAuth(<BookingsPage />);
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Request Booking/i })
      ).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Request Booking/i }));
    await waitFor(() => {
      expect((screen.getByLabelText("Resource Type") as HTMLSelectElement).value).toBe(
        "LABORATORY"
      );
    });
  });

  it("renders Project Cancelled Review badge & link vs Outage Impact cleanly on Bookings list & detail and honors URL prefill", async () => {
    const maintBooking: BookingRecord = {
      ...BASE_BOOKING,
      id: "bk-2",
      impact_flagged: true,
      impact_reason: "ASSET_UNDER_MAINTENANCE",
    };
    vi.spyOn(labopsApi, "listBookings").mockResolvedValue({
      count: 2,
      next: null,
      previous: null,
      results: [BASE_BOOKING, maintBooking],
    });
    vi.spyOn(labopsApi, "listLinkableResearchProjects").mockResolvedValue({
      results: [PROJ_C1],
    });
    vi.spyOn(labopsApi, "listLaboratories").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    const bookableSpy = vi.spyOn(labopsApi, "listBookableAssets").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [ASSET_C1_A],
    });

    mockNavState.searchParams = new URLSearchParams(
      `new=1&resource_type=ASSET&research_project_id=${PROJ_C1.id}`
    );

    renderWithAuth(<BookingsPage />);

    await waitFor(() => {
      expect(screen.getByText("Project Cancelled Review")).toBeInTheDocument();
      expect(screen.getByText("Outage Impact")).toBeInTheDocument();
    });
    expect(
      screen.getByRole("link", { name: /Inspect project cancellation/i })
    ).toHaveAttribute(
      "href",
      `/researchops/projects/${BASE_BOOKING.research_project_id}`
    );
    expect(screen.getByRole("link", { name: /Inspect maintenance/i })).toHaveAttribute(
      "href",
      `/labops/maintenance?asset_id=${maintBooking.asset_id}`
    );

    // Dialog auto-opened with prefilled resource_type=ASSET & research_project_id
    await waitFor(() => {
      expect(bookableSpy).toHaveBeenCalledWith(
        expect.objectContaining({ research_project_id: PROJ_C1.id })
      );
      expect(
        (screen.getByLabelText("Linked Research Project (Optional)") as HTMLSelectElement)
          .value
      ).toBe(PROJ_C1.id);
    });

    cleanup();

    vi.spyOn(labopsApi, "getBooking").mockResolvedValue(BASE_BOOKING);
    renderWithAuth(<BookingDetailPage />);
    await waitFor(() => {
      expect(
        screen.getByText(/Project Cancelled Review — Reservation Requires Attention/i)
      ).toBeInTheDocument();
    });
    expect(
      screen.getByRole("link", { name: /Inspect Linked Research Project/i })
    ).toHaveAttribute(
      "href",
      `/researchops/projects/${BASE_BOOKING.research_project_id}`
    );
  });

  it("exposes Request Asset Booking deep link from ResearchOps Lab tab only for authorized linkable projects", async () => {
    vi.spyOn(researchopsApi, "listProjectLabBookings").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(researchopsApi, "listProjectStockTransactions").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });

    renderWithAuth(
      <ProjectLabResourcesTab projectId="proj-inno-9" projectStatus="IN_PROGRESS" />
    );
    await waitFor(() => {
      expect(
        screen.getByRole("link", { name: /Request Asset Booking/i })
      ).toHaveAttribute(
        "href",
        "/labops/bookings?new=1&resource_type=ASSET&research_project_id=proj-inno-9"
      );
    });

    cleanup();
    renderWithAuth(
      <ProjectLabResourcesTab projectId="proj-inno-9" projectStatus="CANCELLED" />
    );
    await waitFor(() => {
      expect(
        screen.getByRole("link", { name: /Open Lab Bookings/i })
      ).toBeInTheDocument();
    });
    expect(
      screen.queryByRole("link", { name: /Request Asset Booking/i })
    ).not.toBeInTheDocument();
  });

  it("isolates all B-03 dialog and inventory queries behind guarded tenantQueryKey", async () => {
    const repoFiles = [
      "components/labops/AssetFormDialog.tsx",
      "components/labops/AssetLifecycleDialogs.tsx",
      "components/labops/InventoryCatalogDialogs.tsx",
      "components/labops/InventoryLedgerDialogs.tsx",
      "components/labops/LaboratoryFormDialog.tsx",
      "app/(platform)/labops/inventory/page.tsx",
    ];
    for (const rel of repoFiles) {
      const src = fs.readFileSync(path.resolve(process.cwd(), rel), "utf8");
      expect(src).not.toMatch(/queryKey:\s*\[\s*["']labops-/);
      expect(src).not.toMatch(/invalidateQueries\(\{\s*queryKey:\s*\[["']labops-/);
    }

    const labSpy = vi.spyOn(labopsApi, "listLaboratories").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(labopsApi, "listAssetCategories").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(labopsApi, "listSuppliersSelector").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(labopsApi, "listLinkableResearchProjects").mockResolvedValue({
      results: [],
    });
    vi.spyOn(labopsApi, "listPurchaseRecords").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });

    const sharedQc = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });

    const { unmount } = renderWithAuth(
      <AssetFormDialog open editing={null} onClose={vi.fn()} onSuccess={vi.fn()} />,
      buildAuth({
        active_tenant: {
          id: "tenant-1",
          name: "T1",
          slug: "t1",
          institution_type: "UNIVERSITY",
          status: "ACTIVE",
          timezone: "Asia/Kolkata",
        },
      }),
      sharedQc
    );
    await waitFor(() => expect(labSpy).toHaveBeenCalledTimes(1));
    unmount();

    renderWithAuth(
      <AssetFormDialog open editing={null} onClose={vi.fn()} onSuccess={vi.fn()} />,
      buildAuth({
        active_tenant: {
          id: "tenant-2",
          name: "T2",
          slug: "t2",
          institution_type: "UNIVERSITY",
          status: "ACTIVE",
          timezone: "Asia/Kolkata",
        },
      }),
      sharedQc
    );
    await waitFor(() => expect(labSpy).toHaveBeenCalledTimes(2));

    expect(
      sharedQc.getQueryState(tenantQueryKey("tenant-1", "labops-asset-form-labs"))
    ).toBeDefined();
    expect(
      sharedQc.getQueryState(tenantQueryKey("tenant-2", "labops-asset-form-labs"))
    ).toBeDefined();

    cleanup();
    renderWithAuth(
      <StockMovementDialog
        open
        defaultType="ISSUE"
        onClose={vi.fn()}
        consumables={[]}
        locations={[]}
        onSuccess={vi.fn()}
      />,
      buildAuth(),
      sharedQc
    );
    expect(
      sharedQc.getQueryState(tenantQueryKey("tenant-a", "labops-inv-linkable-projects"))
    ).toBeDefined();
  });
});
