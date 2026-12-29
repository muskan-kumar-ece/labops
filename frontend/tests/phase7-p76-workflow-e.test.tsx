import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import OrganizationProfilePage from "@/app/(platform)/organization/profile/page";
import OrganizationRelationshipDetailPage from "@/app/(platform)/organization/relationships/[id]/page";
import OrganizationRelationshipsPage from "@/app/(platform)/organization/relationships/page";
import { AppShell } from "@/components/layout/AppShell";
import { InstitutionRelationshipRecord } from "@/lib/api/organization";
import { AuthProvider } from "@/lib/auth/context";
import { AuthContextPayload, ScopeLevel } from "@/lib/auth/types";

const mockNav = vi.hoisted(() => ({
  pathname: "/organization/relationships",
  params: { id: "rel-1" },
  push: vi.fn(),
  replace: vi.fn(),
  refresh: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    push: mockNav.push,
    replace: mockNav.replace,
    refresh: mockNav.refresh,
  }),
  usePathname: () => mockNav.pathname,
  useParams: () => mockNav.params,
}));

function buildAuth(
  scopeLevel: ScopeLevel,
  permissions: string[] = ["organization.profile.manage"]
): AuthContextPayload {
  return {
    user: {
      id: "usr-1",
      email: "admin@univ-a.edu.in",
      full_name: "Univ Admin",
      phone: "",
      is_platform_admin: false,
      mfa_enabled: true,
      status: "ACTIVE",
    },
    active_tenant: {
      id: "ten-univ-a",
      name: "Multi-Campus Univ A",
      slug: "univ-a",
      institution_type: "MULTI_CAMPUS_UNIVERSITY",
      status: "ACTIVE",
      timezone: "Asia/Kolkata",
    },
    membership: {
      id: "mem-1",
      scope_level: scopeLevel,
      primary_campus_id: "camp-1",
      primary_department_id: scopeLevel === "DEPARTMENT" ? "dept-1" : null,
      scoped_campus_ids: scopeLevel === "CAMPUS" ? ["camp-1"] : [],
      scoped_department_ids: scopeLevel === "DEPARTMENT" ? ["dept-1"] : [],
      permission_version: 2,
    },
    roles: [scopeLevel === "CAMPUS" ? "campus_admin" : "university_admin"],
    permissions,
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

function renderWithAuth(ui: ReactNode, auth: AuthContextPayload) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider initialAuth={auth}>{ui}</AuthProvider>
    </QueryClientProvider>
  );
}

const SAMPLE_REL: InstitutionRelationshipRecord = {
  id: "rel-1",
  tenant_id: "ten-univ-a",
  related_tenant_id: null,
  related_institution_name: "Affiliated Engineering College B",
  relationship_type: "AFFILIATED_COLLEGE",
  effective_from: "2026-06-01",
  effective_to: "2029-05-31",
  status: "ACTIVE",
  notes: "Autonomous academic charter",
  created_at: "2026-12-01T10:00:00Z",
};

describe("Phase 7 P7.6 — Workflow E & Institution Relationship Lifecycle UI", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    mockNav.pathname = "/organization/relationships";
    mockNav.params = { id: "rel-1" };
    Object.defineProperty(document, "cookie", {
      writable: true,
      value: "csrftoken=test-csrf-p76",
    });
  });

  afterEach(() => {
    cleanup();
  });

  it("exposes Affiliated Institutions nav link strictly to TENANT scope + profile.manage and hides from CAMPUS admin", () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ unread_count: 0, results: [] }), { status: 200 })
    );

    const { unmount } = renderWithAuth(
      <AppShell>
        <div>Content</div>
      </AppShell>,
      buildAuth("TENANT", ["organization.profile.manage"])
    );
    expect(screen.getAllByRole("link", { name: /Affiliated Institutions/i }).length).toBe(
      1
    );
    unmount();

    // CAMPUS-scoped campus_admin holds organization.profile.manage in catalog
    // but must NOT see institution-wide relationship navigation!
    renderWithAuth(
      <AppShell>
        <div>Content</div>
      </AppShell>,
      buildAuth("CAMPUS", ["organization.profile.manage"])
    );
    expect(screen.queryByRole("link", { name: /Affiliated Institutions/i })).toBeNull();
  });

  it("prevents CAMPUS-scoped campus_admin from triggering 403 /relationships/ calls on OrganizationProfilePage", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/organization/profile/")) {
        return new Response(
          JSON.stringify({
            id: "ten-univ-a",
            name: "Multi-Campus Univ A",
            slug: "univ-a",
            institution_type: "MULTI_CAMPUS_UNIVERSITY",
            legal_name: "Univ Trust",
            registration_identifier: "U-1",
            gstin: null,
            billing_email: "bill@univ-a.edu.in",
            address: "Campus Road",
            state_code: "TN",
            timezone: "Asia/Kolkata",
            status: "ACTIVE",
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({ count: 0, results: [] }), { status: 200 });
    });

    renderWithAuth(
      <OrganizationProfilePage />,
      buildAuth("CAMPUS", ["organization.profile.manage"])
    );

    expect(await screen.findByDisplayValue("Multi-Campus Univ A")).toBeInTheDocument();
    const urls = fetchSpy.mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes("/organization/relationships/"))).toBe(false);
    expect(screen.queryByRole("button", { name: /Add Relationship/i })).toBeNull();
  });

  it("creates metadata relationship, validates dates, and surfaces uniform non-enumerable 400 error on invalid tenant UUID", async () => {
    let records: InstitutionRelationshipRecord[] = [SAMPLE_REL];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/organization/relationships/") && method === "GET") {
        return new Response(
          JSON.stringify({
            count: records.length,
            next: null,
            previous: null,
            results: records,
          }),
          { status: 200 }
        );
      }
      if (url.includes("/organization/relationships/") && method === "POST") {
        const parsed = JSON.parse(String(init?.body ?? "{}")) as {
          related_tenant_id?: string;
          related_institution_name: string;
          relationship_type: "AFFILIATED_COLLEGE";
          effective_from?: string | null;
          effective_to?: string | null;
          notes?: string;
        };
        if (parsed.related_tenant_id) {
          return new Response(
            JSON.stringify({
              error: {
                code: "VALIDATION_ERROR",
                message:
                  "Referenced external tenant is unavailable or cannot be linked from this workspace.",
                status: 400,
                request_id: "req-probe-400",
                timestamp: "2026-12-22T00:00:00Z",
                details: {},
                field_errors: {},
              },
            }),
            { status: 400 }
          );
        }
        const created: InstitutionRelationshipRecord = {
          id: "rel-2",
          tenant_id: "ten-univ-a",
          related_tenant_id: null,
          related_institution_name: parsed.related_institution_name,
          relationship_type: parsed.relationship_type,
          effective_from: parsed.effective_from ?? null,
          effective_to: parsed.effective_to ?? null,
          status: "ACTIVE",
          notes: parsed.notes ?? "",
          created_at: "2026-12-22T00:00:00Z",
        };
        records = [created, ...records];
        return new Response(JSON.stringify(created), { status: 201 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    renderWithAuth(
      <OrganizationRelationshipsPage />,
      buildAuth("TENANT", ["organization.profile.manage"])
    );

    expect(
      await screen.findByText("Affiliated Engineering College B")
    ).toBeInTheDocument();
    expect(screen.getByText(/Strict Tenant Isolation \(ADR-007\)/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Add Relationship/i }));

    fireEvent.change(screen.getByLabelText(/Related Institution Name/i), {
      target: { value: "Probed External College" },
    });
    fireEvent.change(screen.getByLabelText(/Effective From/i), {
      target: { value: "2026-08-01" },
    });
    fireEvent.change(screen.getByLabelText(/Effective To/i), {
      target: { value: "2026-01-01" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Create Relationship/i }));
    expect(
      await screen.findByText(/Effective end date cannot be earlier than start date/i)
    ).toBeInTheDocument();

    // Fix date & probe unauthorized/nonexistent UUID -> surfaces generic 400 + req_id
    fireEvent.change(screen.getByLabelText(/Effective To/i), {
      target: { value: "2027-08-01" },
    });
    fireEvent.change(screen.getByLabelText(/Partner LabOps Tenant UUID/i), {
      target: { value: "11111111-1111-4111-8111-111111111111" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Create Relationship/i }));
    expect(
      await screen.findByText(/Referenced external tenant is unavailable/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/req-probe-400/)).toBeInTheDocument();

    // Clear external UUID -> succeeds cleanly (201)
    fireEvent.change(screen.getByLabelText(/Partner LabOps Tenant UUID/i), {
      target: { value: "" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Create Relationship/i }));
    expect(await screen.findByText("Probed External College")).toBeInTheDocument();
  });

  it("supports relationship detail PATCH transitions and locks UI when terminal ENDED state is reached", async () => {
    let currentRel: InstitutionRelationshipRecord = { ...SAMPLE_REL };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/organization/relationships/rel-1/") && method === "GET") {
        return new Response(JSON.stringify(currentRel), { status: 200 });
      }
      if (url.includes("/organization/relationships/rel-1/") && method === "PATCH") {
        const body = JSON.parse(
          String(init?.body ?? "{}")
        ) as Partial<InstitutionRelationshipRecord>;
        currentRel = {
          ...currentRel,
          related_institution_name:
            body.related_institution_name ?? currentRel.related_institution_name,
          status: body.status ?? currentRel.status,
          effective_to:
            body.effective_to !== undefined ? body.effective_to : currentRel.effective_to,
          notes: body.notes ?? currentRel.notes,
        };
        return new Response(JSON.stringify(currentRel), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    renderWithAuth(
      <OrganizationRelationshipDetailPage />,
      buildAuth("TENANT", ["organization.profile.manage"])
    );

    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "Affiliated Engineering College B",
      })
    ).toBeInTheDocument();

    // Transition ACTIVE -> ENDED & clear effective_to
    fireEvent.change(screen.getByLabelText(/Effective To/i), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText(/Lifecycle Status/i), {
      target: { value: "ENDED" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save Changes/i }));

    expect(await screen.findByText(/Terminal State: Ended/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Save Changes/i })).toBeNull();
    expect(screen.getByLabelText(/Related Institution Name/i)).toBeDisabled();
  });
});
