import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { mockNavState } = vi.hoisted(() => ({
  mockNavState: {
    pathname: "/researchops/projects/proj-wf-a",
    params: { id: "proj-wf-a" } as Record<string, string>,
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

import ResearchOpsProjectWorkspacePage from "@/app/(platform)/researchops/projects/[id]/page";
import { LabOpsClientError } from "@/lib/api/errors";
import * as integrationsApi from "@/lib/api/integrations";
import * as researchopsApi from "@/lib/api/researchops";
import { AuthProvider } from "@/lib/auth/context";
import { AuthContextPayload } from "@/lib/auth/types";

import {
  analyzeTypeScriptSchemaDrift,
  verifyOpenApiTypeScriptDrift,
} from "../scripts/check-openapi-drift.mjs";

function buildAuth(overrides: Partial<AuthContextPayload> = {}): AuthContextPayload {
  return {
    user: {
      id: "user-wfa-1",
      email: "iro@uni.edu",
      full_name: "Priya Officer",
      phone: "",
      is_platform_admin: false,
      mfa_enabled: true,
      status: "ACTIVE",
    },
    active_tenant: {
      id: "tenant-1",
      name: "Uni Tech",
      slug: "uni-tech",
      institution_type: "MULTI_CAMPUS_UNIVERSITY",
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
      "researchops.projects.view",
      "industryops.sponsored_projects.manage",
      "industryops.outcomes.manage",
    ],
    requires_mfa: false,
    mfa_verified: true,
    session_id: "sess-wfa-1",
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

const SAMPLE_PROJECT: researchopsApi.ResearchProjectDetail = {
  id: "proj-wf-a",
  campus_id: "camp-1",
  department_id: "dept-1",
  project_code: "FAC-WFA-01",
  title: "Industrial IoT Sensor Telemetry Mesh",
  description: "Cross-module edge telemetry validation project.",
  project_type: "FACULTY_RESEARCH",
  principal_investigator_id: "mem-fac-1",
  principal_investigator_name: "Dr. Ravi Kumar",
  created_by_membership_id: "mem-iro-1",
  created_by_name: "Priya Officer",
  primary_guide_name: "Dr. Anita Guide",
  start_date: "2026-01-10",
  expected_end_date: "2026-12-31",
  actual_end_date: null,
  status: "IN_PROGRESS",
  outcome_summary: "",
  active_members_count: 2,
  active_guides_count: 1,
  milestones_count: 1,
  funding_grants_count: 0,
  documents_count: 0,
  created_at: "2026-01-10T00:00:00Z",
  updated_at: "2026-02-01T00:00:00Z",
  innovation_profile: null,
  status_history: [],
};

const SPONSORED_SUMMARY: integrationsApi.ResearchProjectIntegrationSummary = {
  research_project_id: "proj-wf-a",
  tenant_id: "tenant-1",
  campus_id: "camp-1",
  department_id: "dept-1",
  project_code: "FAC-WFA-01",
  title: "Industrial IoT Sensor Telemetry Mesh",
  project_type: "FACULTY_RESEARCH",
  status: "IN_PROGRESS",
  sponsorship: {
    is_sponsored: true,
    sponsored_project_id: "spon-wf-a",
    title: "VoltEdge Substation Grant",
    status: "ACTIVE",
    company_id: "comp-wf-a",
    company_name: "VoltEdge Robotics Pvt Ltd",
    mou_id: "mou-wf-a",
    mou_reference_number: "MOU-VE-2026",
    start_date: "2026-01-15",
    end_date: "2027-01-14",
  },
  bookings_permitted: true,
  bookings: {
    total_bookings: 2,
    active_bookings: 1,
    completed_bookings: 1,
    impact_flagged_bookings: 0,
  },
  inventory_permitted: true,
  inventory: {
    total_stock_transactions: 1,
    issue_transactions_count: 1,
    return_transactions_count: 0,
    total_issued_quantity: "3.500",
    total_returned_quantity: "0.000",
  },
  outcomes_permitted: true,
  outcomes: {
    total_outcomes: 1,
    by_type: { JOINT_PATENT: 1 },
  },
};

describe("P7.7 Workflow A — ResearchOps Sponsored By Indicator & OpenAPI TS Drift Gate", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    mockNavState.pathname = "/researchops/projects/proj-wf-a";
    mockNavState.params = { id: "proj-wf-a" };
    mockNavState.searchParams = new URLSearchParams();
    vi.spyOn(researchopsApi, "listAllOrganizationCampuses").mockResolvedValue([
      {
        id: "camp-1",
        tenant_id: "tenant-1",
        name: "Main Campus",
        code: "MAIN",
        address: "Bengaluru",
        is_default: true,
        status: "ACTIVE",
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ]);
    vi.spyOn(researchopsApi, "listAllOrganizationDepartments").mockResolvedValue([
      {
        id: "dept-1",
        tenant_id: "tenant-1",
        campus_id: "camp-1",
        name: "IoT & Embedded",
        code: "IOT",
        head_membership_id: null,
        status: "ACTIVE",
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ]);
    vi.spyOn(researchopsApi, "getResearchProject").mockResolvedValue(SAMPLE_PROJECT);
  });

  afterEach(() => {
    cleanup();
  });

  it("renders non-financial Sponsored By indicator and conditional sponsorship link for IRO", async () => {
    vi.spyOn(integrationsApi, "getResearchProjectIntegrationSummary").mockResolvedValue(
      SPONSORED_SUMMARY
    );

    renderWithAuth(<ResearchOpsProjectWorkspacePage />, buildAuth());

    await waitFor(() => {
      expect(screen.getByTestId("researchops-sponsored-by-badge")).toBeInTheDocument();
    });
    expect(screen.getAllByText(/Sponsored By:/i)).toHaveLength(1);
    expect(screen.getByTestId("researchops-sponsored-by-badge")).toHaveTextContent(
      "Sponsored By: VoltEdge Robotics Pvt Ltd"
    );
    const banner = screen.getByTestId("researchops-sponsorship-banner");
    expect(banner).not.toHaveTextContent(/Sponsored By:/i);
    expect(banner).toHaveTextContent("VoltEdge Substation Grant");
    expect(banner).toHaveTextContent("ACTIVE");
    expect(banner).toHaveTextContent("MoU MOU-VE-2026");
    expect(banner).toHaveTextContent(/Term:/i);
    expect(banner).toHaveTextContent("Lab bookings: 2");
    expect(banner).toHaveTextContent("Consumables issued: 3.500");
    expect(banner).toHaveTextContent("Recorded outcomes: 1");
    expect(banner).toHaveTextContent(
      "Non-financial sponsorship visibility (M6-PO-10-A6 / A4)"
    );

    const openLink = screen.getByRole("link", { name: /Open Sponsored Project/i });
    expect(openLink).toHaveAttribute("href", "/industryops/sponsored-projects/spon-wf-a");
    expect(document.body.textContent).not.toMatch(/paise|₹|INR/i);
  });

  it("hides sponsorship link and restricted outcome/inventory counts from non-IndustryOps faculty", async () => {
    vi.spyOn(integrationsApi, "getResearchProjectIntegrationSummary").mockResolvedValue({
      ...SPONSORED_SUMMARY,
      bookings_permitted: true,
      inventory_permitted: false,
      inventory: null,
      outcomes_permitted: false,
      outcomes: null,
    });

    const facultyAuth = buildAuth({
      roles: ["faculty_member"],
      permissions: ["researchops.projects.view", "labops.bookings.request"],
      membership: {
        id: "mem-fac-1",
        scope_level: "DEPARTMENT",
        primary_campus_id: "camp-1",
        primary_department_id: "dept-1",
        scoped_campus_ids: ["camp-1"],
        scoped_department_ids: ["dept-1"],
        permission_version: 1,
      },
    });
    renderWithAuth(<ResearchOpsProjectWorkspacePage />, facultyAuth);

    await waitFor(() => {
      expect(screen.getByTestId("researchops-sponsored-by-badge")).toHaveTextContent(
        "Sponsored By: VoltEdge Robotics Pvt Ltd"
      );
    });
    expect(
      screen.queryByRole("link", { name: /Open Sponsored Project/i })
    ).not.toBeInTheDocument();
    const banner = screen.getByTestId("researchops-sponsorship-banner");
    expect(banner).not.toHaveTextContent(/Consumables issued/i);
    expect(banner).not.toHaveTextContent(/Recorded outcomes/i);
  });

  it("hides sponsorship link for OWNED_ONLY callers even with permission and fails closed on 403", async () => {
    vi.spyOn(
      integrationsApi,
      "getResearchProjectIntegrationSummary"
    ).mockRejectedValueOnce(
      new LabOpsClientError({
        status: 403,
        code: "PERMISSION_DENIED",
        message: "Denied",
        request_id: "req_test_403",
        timestamp: "2026-12-29T00:00:00Z",
        details: {},
        field_errors: {},
      })
    );

    renderWithAuth(
      <ResearchOpsProjectWorkspacePage />,
      buildAuth({
        membership: {
          id: "mem-own-1",
          scope_level: "OWNED_ONLY",
          primary_campus_id: "camp-1",
          primary_department_id: "dept-1",
          scoped_campus_ids: ["camp-1"],
          scoped_department_ids: ["dept-1"],
          permission_version: 1,
        },
      })
    );

    await waitFor(() => {
      expect(screen.getByText(SAMPLE_PROJECT.title)).toBeInTheDocument();
    });
    expect(screen.queryByTestId("researchops-sponsored-by-badge")).toBeNull();
    expect(screen.queryByTestId("researchops-sponsorship-banner")).toBeNull();
    expect(screen.queryByTestId("researchops-sponsorship-unavailable")).toBeNull();
  });

  it("renders non-blocking retry state on transient 5xx and supports unsponsored projects", async () => {
    const summarySpy = vi
      .spyOn(integrationsApi, "getResearchProjectIntegrationSummary")
      .mockRejectedValueOnce(
        new LabOpsClientError({
          status: 503,
          code: "SERVICE_UNAVAILABLE",
          message: "Busy",
          request_id: "req_test_503",
          timestamp: "2026-12-29T00:00:00Z",
          details: {},
          field_errors: {},
        })
      )
      .mockResolvedValueOnce({
        ...SPONSORED_SUMMARY,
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
      });

    renderWithAuth(<ResearchOpsProjectWorkspacePage />);

    const unavailable = await screen.findByTestId("researchops-sponsorship-unavailable");
    expect(unavailable).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Retry$/i }));

    await waitFor(() => {
      expect(summarySpy).toHaveBeenCalledTimes(2);
      expect(screen.queryByTestId("researchops-sponsorship-unavailable")).toBeNull();
    });
    expect(screen.queryByTestId("researchops-sponsored-by-badge")).toBeNull();
  });

  it("verifies OpenAPI -> TypeScript semantic AST matches backend/schema/openapi-v1.yaml", () => {
    const result = verifyOpenApiTypeScriptDrift();
    expect(result.inSync).toBe(true);

    const baseTs = `
      export interface paths { "/api/v1/a/": { get: operations["a_list"]; }; }
      export interface operations { a_list: { responses: { 200: { content: unknown } } }; }
      export interface components { schemas: { Thing: { readonly id: string; }; }; }
    `;
    const reformatted = `// comment\r\nexport interface paths {\r\n  "/api/v1/a/": {\r\n    get: operations["a_list"];\r\n  };\r\n}\r\nexport interface operations { a_list: { responses: { 200: { content: unknown } } }; }\r\nexport interface components { schemas: { Thing: { readonly id: string }; }; }\r\n`;
    expect(analyzeTypeScriptSchemaDrift(reformatted, baseTs).inSync).toBe(true);

    const drifted = `
      export interface paths { "/api/v1/a/": { get: operations["a_list"]; }; "/api/v1/b/": { get: operations["b_list"]; }; }
      export interface operations { a_list: { responses: { 200: { content: unknown } } }; }
      export interface components { schemas: { Thing: { readonly id: string; readonly count: number; }; }; }
    `;
    const driftReport = analyzeTypeScriptSchemaDrift(drifted, baseTs);
    expect(driftReport.inSync).toBe(false);
    expect(driftReport.pathsDiff.removed).toEqual(["/api/v1/b/"]);
    expect(driftReport.schemasDiff.modified).toEqual(["Thing"]);

    const enumBase = `
      export interface paths { "/api/v1/x/": { get: operations["x_get"]; }; }
      export interface operations { x_get: { parameters: { query?: { status?: "ACTIVE" } }; responses: { 200: { content: unknown } } }; }
      export interface components { schemas: { XStatus: "ACTIVE" | "PROPOSED"; }; }
    `;
    const enumDrifted = `
      export interface paths { "/api/v1/x/": { get: operations["x_get"]; }; }
      export interface operations { x_get: { parameters: { query?: { status?: "ACTIVE"; page?: number } }; responses: { 200: { content: unknown } } }; }
      export interface components { schemas: { XStatus: "ACTIVE" | "COMPLETED"; }; }
    `;
    const enumReport = analyzeTypeScriptSchemaDrift(enumDrifted, enumBase);
    expect(enumReport.inSync).toBe(false);
    expect(enumReport.operationsDiff.modified).toEqual(["x_get"]);
    expect(enumReport.schemasDiff.modified).toEqual(["XStatus"]);
  }, 20_000);

  it("renders strictly one Sponsored By badge for faculty without banner duplication and fails cleanly on invalid drift inputs", async () => {
    vi.spyOn(integrationsApi, "getResearchProjectIntegrationSummary").mockResolvedValue(
      SPONSORED_SUMMARY
    );
    renderWithAuth(
      <ResearchOpsProjectWorkspacePage />,
      buildAuth({ permissions: ["researchops.projects.view"] })
    );
    await waitFor(() => {
      expect(screen.getByTestId("researchops-sponsored-by-badge")).toBeInTheDocument();
    });
    expect(screen.getAllByText(/Sponsored By:/i)).toHaveLength(1);
    expect(screen.getByTestId("researchops-sponsorship-banner")).not.toHaveTextContent(
      /Sponsored By:/i
    );
    expect(
      screen.queryByRole("link", { name: /Open Sponsored Project/i })
    ).not.toBeInTheDocument();

    const fs = await import("node:fs");
    const os = await import("node:os");
    const path = await import("node:path");
    const { generateFreshOpenApiTypeScript } =
      await import("../scripts/check-openapi-drift.mjs");

    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "labops-drift-"));
    const badSchema = path.join(tmpDir, "bad-openapi.yaml");
    fs.writeFileSync(badSchema, "not_openapi: [\n", "utf8");
    try {
      expect(() =>
        verifyOpenApiTypeScriptDrift({ schemaPath: path.join(tmpDir, "missing.yaml") })
      ).toThrow(/not found|ENOENT/i);
      expect(() => generateFreshOpenApiTypeScript(badSchema)).toThrow();
    } finally {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  }, 20_000);
});
