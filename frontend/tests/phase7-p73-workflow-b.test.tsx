import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { NextRequest } from "next/server";
import { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import BookingsWorkspacePage from "@/app/(platform)/labops/bookings/page";
import BookingDetailPage from "@/app/(platform)/labops/bookings/[id]/page";
import QrIdentifierResolvePage from "@/app/(platform)/q/[qrIdentifier]/page";
import { LabOpsClientError } from "@/lib/api/errors";
import * as labopsApi from "@/lib/api/labops";
import { AuthProvider } from "@/lib/auth/context";
import { AuthContextPayload } from "@/lib/auth/types";
import { AssetRecord, BookingRecord } from "@/lib/types/labops";
import { proxy } from "@/proxy";

const mockNavState = vi.hoisted(() => ({
  pathname: "/q/LABOPS-QR-WF73",
  params: { qrIdentifier: "LABOPS-QR-WF73", id: "bkg-1" },
  searchParams: new URLSearchParams(),
  routerPush: vi.fn(),
  routerReplace: vi.fn(),
  routerRefresh: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    push: mockNavState.routerPush,
    replace: mockNavState.routerReplace,
    refresh: mockNavState.routerRefresh,
  }),
  usePathname: () => mockNavState.pathname,
  useParams: () => mockNavState.params,
  useSearchParams: () => mockNavState.searchParams,
}));

function buildAuth(perms: string[]): AuthContextPayload {
  return {
    user: {
      id: "usr-1",
      email: "researcher@iit.edu.in",
      full_name: "Dr. Rao",
      phone: "",
      is_platform_admin: false,
      mfa_enabled: true,
      status: "ACTIVE",
    },
    active_tenant: {
      id: "ten-1",
      name: "IIT Madras",
      slug: "iitm",
      institution_type: "PRIVATE_UNIVERSITY",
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
    roles: ["lab_manager"],
    permissions: perms,
    subscription: {
      status: "ACTIVE",
      is_write_restricted: false,
      grace_period_days: 0,
      expires_at: null,
      grace_ends_at: null,
    },
    requires_mfa: true,
    mfa_verified: true,
    session_id: "sess-1",
    workspaces: [],
  };
}

function makeAsset(overrides?: Partial<AssetRecord>): AssetRecord {
  return {
    id: "ast-73",
    campus_id: "camp-1",
    department_id: "dept-1",
    laboratory_id: "lab-73",
    laboratory_code: "PHY-101",
    laboratory_name: "Photonics Lab",
    category_id: "cat-1",
    category_name: "Spectrometers",
    supplier_id: null,
    supplier_name: "",
    asset_code: "AST-WF73",
    name: "Raman Spectrometer",
    manufacturer: "Horiba",
    model_number: "LabRAM",
    serial_number: "SN-7301",
    purchase_date: null,
    purchase_cost_paise: null,
    warranty_expiry: null,
    condition: "GOOD",
    operational_status: "ACTIVE",
    qr_identifier: "LABOPS-QR-WF73",
    qr_url: "https://app.labops.in/q/LABOPS-QR-WF73",
    qr_svg: "<svg><rect/></svg>",
    is_bookable: true,
    booking_mode: "FOLLOW_LAB_LOCK",
    effective_is_bookable: true,
    specifications: "",
    created_by_membership_id: "mem-1",
    active_assignment: null,
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-02T10:00:00Z",
    ...overrides,
  };
}

function makeBooking(overrides?: Partial<BookingRecord>): BookingRecord {
  return {
    id: "bkg-1",
    tenant_id: "ten-1",
    resource_type: "ASSET",
    laboratory_id: "lab-73",
    laboratory_code: "PHY-101",
    laboratory_name: "Photonics Lab",
    asset_id: "ast-73",
    asset_code: "AST-WF73",
    asset_name: "Raman Spectrometer",
    campus_id: "camp-1",
    department_id: "dept-1",
    research_project_id: "proj-1",
    research_project_code: "RP-2026-01",
    research_project_title: "Photonic Sensing",
    requested_by_membership_id: "mem-1",
    requested_by_name: "Dr. Rao",
    requested_by_email: "rao@iit.edu.in",
    starts_at: "2027-01-10T09:00:00Z",
    ends_at: "2027-01-10T11:00:00Z",
    purpose: "Laser spectroscopy characterization",
    status: "APPROVED",
    impact_flagged: false,
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-02T10:00:00Z",
    approvals: [],
    timeline: [],
    existing_conflict_count: 0,
    ...overrides,
  };
}

function renderWithAuth(auth: AuthContextPayload, node: ReactNode) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider initialAuth={auth}>{node}</AuthProvider>
    </QueryClientProvider>
  );
}

describe("P7.3 Workflow B Frontend QR Route & Booking Impact UX", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  beforeEach(() => {
    mockNavState.pathname = "/q/LABOPS-QR-WF73";
    mockNavState.params = { qrIdentifier: "LABOPS-QR-WF73", id: "bkg-1" };
    mockNavState.searchParams = new URLSearchParams();
  });

  it("injects x-labops-pathname for /q/* routes so SSR gate preserves return path", () => {
    const req = new NextRequest("https://app.labops.in/q/LABOPS-QR-99?source=sticker");
    const res = proxy(req);
    expect(res.headers.get("x-middleware-request-x-labops-pathname")).toBe(
      "/q/LABOPS-QR-99?source=sticker"
    );
  });

  it("resolves authorized /q/[qrIdentifier] equipment with maintenance & booking actions", async () => {
    const resolveSpy = vi.spyOn(labopsApi, "resolveAssetQr").mockResolvedValue(
      makeAsset({
        operational_status: "UNDER_MAINTENANCE",
        effective_is_bookable: false,
      })
    );

    renderWithAuth(
      buildAuth([
        "labops.assets.view",
        "labops.maintenance.create",
        "labops.bookings.request",
      ]),
      <QrIdentifierResolvePage />
    );

    await waitFor(() => {
      expect(screen.getByText(/AST-WF73 — Raman Spectrometer/i)).toBeInTheDocument();
    });
    expect(resolveSpy).toHaveBeenCalledWith("LABOPS-QR-WF73");
    expect(
      screen.getByText(/Equipment Currently Under Maintenance/i)
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open Asset Workbench/i })).toHaveAttribute(
      "href",
      "/labops/assets/ast-73"
    );
    expect(
      screen.getByRole("link", { name: /Report Maintenance \/ Fault/i })
    ).toHaveAttribute("href", "/labops/maintenance?asset_id=ast-73&new=1");
    expect(screen.queryByRole("link", { name: /Book Equipment/i })).toBeNull();
  });

  it("fails closed on cross-tenant/404/unpermitted /q/[qrIdentifier] without leaking details", async () => {
    vi.spyOn(labopsApi, "resolveAssetQr").mockRejectedValue(
      new LabOpsClientError({
        code: "RESOURCE_NOT_FOUND",
        message: "No matching asset found for scanned code.",
        status: 404,
        request_id: "req-opaque-404",
        timestamp: "2026-06-01T10:00:00Z",
        details: {},
        field_errors: {},
      })
    );

    renderWithAuth(buildAuth(["labops.assets.view"]), <QrIdentifierResolvePage />);

    await waitFor(() => {
      expect(screen.getByText(/Equipment QR Not Accessible/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/Request ID: req-opaque-404/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open QR Scanner/i })).toHaveAttribute(
      "href",
      "/labops/assets/scan"
    );
  });

  it("fails closed without invoking resolveAssetQr when user lacks labops.assets.view", async () => {
    const resolveSpy = vi.spyOn(labopsApi, "resolveAssetQr");
    renderWithAuth(buildAuth(["labops.bookings.request"]), <QrIdentifierResolvePage />);

    await waitFor(() => {
      expect(
        screen.getByText(/Equipment Unavailable or Restricted/i)
      ).toBeInTheDocument();
    });
    expect(resolveSpy).not.toHaveBeenCalled();
  });

  it("displays non-cancellation outage warning and cleared restored state in Bookings UI", async () => {
    const impactedBooking = makeBooking({ impact_flagged: true, status: "APPROVED" });
    const restoredBooking = makeBooking({
      id: "bkg-2",
      purpose: "Follow-up Raman Run",
      impact_flagged: false,
      status: "APPROVED",
      timeline: [
        {
          event_type: "IMPACT_CLEARED",
          timestamp: "2026-12-03T10:00:00Z",
          actor_membership_id: "mem-1",
          actor_name: "Manager",
          actor_email: "mgr@iit.edu.in",
          remarks: "Repair verified",
        },
      ],
    });

    vi.spyOn(labopsApi, "listBookings").mockResolvedValue({
      count: 2,
      next: null,
      previous: null,
      results: [impactedBooking, restoredBooking],
    });

    renderWithAuth(
      buildAuth(["labops.bookings.approve", "labops.assets.view"]),
      <BookingsWorkspacePage />
    );

    await waitFor(() => {
      expect(
        screen.getByText(/Laser spectroscopy characterization/i)
      ).toBeInTheDocument();
    });
    expect(
      screen.getByText(/Impacted reservations remain active \(not cancelled\)/i)
    ).toBeInTheDocument();
    expect(screen.getByText("Outage Impact", { exact: true })).toBeInTheDocument();
    expect(screen.getByText(/^Restored$/i)).toBeInTheDocument();
    expect(screen.getByText(/Outage cleared after restoration/i)).toBeInTheDocument();

    cleanup();

    vi.spyOn(labopsApi, "getBooking").mockResolvedValue(impactedBooking);
    renderWithAuth(
      buildAuth(["labops.bookings.approve", "labops.assets.view"]),
      <BookingDetailPage />
    );
    await waitFor(() => {
      expect(
        screen.getByText(/Your reservation has NOT been cancelled/i)
      ).toBeInTheDocument();
    });
    expect(
      screen.getByRole("link", { name: /Inspect Maintenance Status/i })
    ).toHaveAttribute("href", "/labops/maintenance?asset_id=ast-73");

    cleanup();

    vi.spyOn(labopsApi, "getBooking").mockResolvedValue(restoredBooking);
    renderWithAuth(
      buildAuth(["labops.bookings.approve", "labops.assets.view"]),
      <BookingDetailPage />
    );
    await waitFor(() => {
      expect(
        screen.getByText(/Equipment Restored — Outage Impact Cleared/i)
      ).toBeInTheDocument();
    });
    expect(screen.queryByText(/Your reservation has NOT been cancelled/i)).toBeNull();
  });
});
