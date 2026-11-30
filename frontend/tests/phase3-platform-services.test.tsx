import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import TenantBillingPage from "@/app/(platform)/billing/page";
import NotificationsPage from "@/app/(platform)/notifications/page";
import OrganizationAuditLogsPage from "@/app/(platform)/organization/audit-logs/page";
import OrganizationExportsPage from "@/app/(platform)/organization/exports/page";
import OrganizationProfilePage from "@/app/(platform)/organization/profile/page";
import PlatformAuditLogsPage from "@/app/(platform-admin)/platform/audit-logs/page";
import PlatformPlansPage from "@/app/(platform-admin)/platform/plans/page";
import PlatformSupportTicketsPage from "@/app/(platform-admin)/platform/support-tickets/page";
import PlatformTenantCommercialDetailPage from "@/app/(platform-admin)/platform/tenants/[id]/page";
import { NotificationBell } from "@/components/layout/NotificationBell";
import { SubscriptionBanner } from "@/components/layout/SubscriptionBanner";
import { ConfirmDialog } from "@/components/shared/ConfirmDialog";
import { DataTable } from "@/components/shared/DataTable";
import { DateRangePicker } from "@/components/shared/DateRangePicker";
import { FileUploader } from "@/components/shared/FileUploader";
import { AuthProvider } from "@/lib/auth/context";
import { AuthContextPayload, TenantStatus } from "@/lib/auth/types";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/billing",
  useParams: () => ({ id: "ten-1" }),
}));

function buildAuth(
  status: TenantStatus = "ACTIVE",
  isPlatformAdmin = false,
  permissions: string[] = [
    "billing.subscription.view",
    "billing.subscription.manage",
    "organization.exports.manage",
  ],
  subscription: AuthContextPayload["subscription"] = null
): AuthContextPayload {
  return {
    user: {
      id: "u1",
      email: "owner@iit.edu.in",
      full_name: "Dr. Owner",
      phone: "",
      is_platform_admin: isPlatformAdmin,
      mfa_enabled: true,
      status: "ACTIVE",
    },
    active_tenant: {
      id: "ten-1",
      name: "IIT Madras",
      slug: "iitm",
      institution_type: "UNIVERSITY",
      status,
      timezone: "Asia/Kolkata",
    },
    membership: {
      id: "m1",
      scope_level: "TENANT",
      primary_campus_id: null,
      primary_department_id: null,
      scoped_campus_ids: [],
      scoped_department_ids: [],
      permission_version: 3,
    },
    subscription,
    roles: ["institution_owner"],
    permissions,
    requires_mfa: true,
    mfa_verified: true,
    session_id: "sess-1",
    workspaces: [],
  };
}

function renderWithProviders(
  ui: ReactNode,
  auth: AuthContextPayload = buildAuth("ACTIVE")
) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider initialAuth={auth}>{ui}</AuthProvider>
    </QueryClientProvider>
  );
}

describe("Phase-3 Shared Services & Commercial UI Primitives", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    Object.defineProperty(document, "cookie", {
      writable: true,
      value: "csrftoken=csrf-test-token",
    });
  });

  it("renders DataTable sorting + ServerPagination and validates ConfirmDialog + DateRangePicker", async () => {
    const onSortChange = vi.fn();
    const onPageChange = vi.fn();
    render(
      <DataTable
        columns={[{ id: "code", header: "Code", sortKey: "code", cell: (r) => r.code }]}
        rows={[{ id: "1", code: "PLAN-A" }]}
        getRowKey={(r) => r.id}
        sortBy="code"
        sortDirection="asc"
        onSortChange={onSortChange}
        pagination={{ page: 1, pageSize: 25, totalCount: 60, onPageChange }}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: /Code/i }));
    expect(onSortChange).toHaveBeenCalledWith("code");
    fireEvent.click(screen.getByRole("button", { name: /Next page/i }));
    expect(onPageChange).toHaveBeenCalledWith(2);

    const onPageSizeChange = vi.fn();
    render(
      <DataTable
        columns={[
          {
            id: "code",
            header: "Code",
            cell: (r: { id: string; code: string }) => r.code,
          },
        ]}
        rows={[]}
        getRowKey={(r) => r.id}
        pagination={{
          page: 2,
          pageSize: 25,
          totalCount: 30,
          onPageChange,
          onPageSizeChange,
        }}
      />
    );
    expect(screen.getByText(/Page 2 of 2/i)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Rows per page/i), {
      target: { value: "50" },
    });
    expect(onPageSizeChange).toHaveBeenCalledWith(50);

    const onConfirm = vi.fn();
    render(
      <ConfirmDialog
        open
        onClose={() => {}}
        title="Approve Proof"
        description="Verify settlement"
        requireReason
        onConfirm={onConfirm}
      />
    );
    fireEvent.change(screen.getByLabelText(/Audit Reason/i), {
      target: { value: "Matched bank UTR ledger" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() =>
      expect(onConfirm).toHaveBeenCalledWith("Matched bank UTR ledger")
    );

    const onDateChange = vi.fn();
    render(
      <DateRangePicker
        value={{ from: "2026-12-10", to: "2026-12-01" }}
        onChange={onDateChange}
      />
    );
    expect(
      screen.getByText(/Start date cannot be later than end date/i)
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Clear date range/i }));
    expect(onDateChange).toHaveBeenCalledWith({ from: "", to: "" });
  });

  it("blocks disallowed SVG extensions in FileUploader and runs presign -> PUT -> confirm", async () => {
    const onUploaded = vi.fn();
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/documents/upload-url/")) {
        return new Response(
          JSON.stringify({
            file_record_id: "file-1",
            upload_url: "https://s3.example.test/presigned",
            headers: { "Content-Type": "application/pdf" },
            expires_in: 300,
            s3_key: "tenants/ten-1/billing/file-1.pdf",
          }),
          { status: 201 }
        );
      }
      if (url === "https://s3.example.test/presigned") {
        return new Response(null, { status: 200 });
      }
      return new Response(
        JSON.stringify({
          id: "file-1",
          tenant_id: "ten-1",
          module: "billing",
          original_filename: "utr.pdf",
          s3_key: "tenants/ten-1/billing/file-1.pdf",
          mime_type: "application/pdf",
          size_bytes: 120,
          sha256_checksum: "abc123",
          upload_status: "AVAILABLE",
          scan_status: "SKIPPED",
          uploaded_by_membership_id: "m1",
          created_at: "2026-11-29T10:00:00Z",
        }),
        { status: 200 }
      );
    });

    const { container } = render(
      <FileUploader
        module="billing"
        resourceType="payment_proofs"
        onUploaded={onUploaded}
      />
    );
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    expect(input).toHaveAttribute("tabindex", "-1");
    expect(screen.getByRole("button", { name: /Choose File/i })).not.toHaveAttribute(
      "tabindex",
      "-1"
    );

    const svgFile = new File(["<svg></svg>"], "evil.svg", { type: "image/svg+xml" });
    fireEvent.change(input, { target: { files: [svgFile] } });
    expect(
      await screen.findByText(/Unsupported or dangerous file type/i)
    ).toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalled();

    const pdfFile = new File(["%PDF-1.4\n"], "utr.pdf", { type: "" });
    fireEvent.change(input, { target: { files: [pdfFile] } });
    expect(await screen.findByText(/AV Skipped \(GOV-019\)/i)).toBeInTheDocument();
    expect(onUploaded).toHaveBeenCalledWith(
      expect.objectContaining({ id: "file-1", upload_status: "AVAILABLE" })
    );
    const uploadReqInit = fetchSpy.mock.calls.find((c) =>
      String(c[0]).includes("/documents/upload-url/")
    )?.[1] as RequestInit;
    expect(JSON.parse(String(uploadReqInit.body)).mime_type).toBe("application/pdf");
  });

  it("renders NotificationBell unread badge & SubscriptionBanner GRACE_PERIOD / EXPIRED_RESTRICTED states", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/notifications/")) {
        return new Response(
          JSON.stringify({
            count: 1,
            unread_count: 2,
            results: [
              {
                id: "n-1",
                tenant_id: "ten-1",
                recipient_membership_id: "m1",
                event_type: "billing.invoice.issued",
                channel: "BOTH",
                title: "Invoice INV-2026-000001 Issued",
                body: "Annual invoice ready.",
                action_url: "/billing",
                is_read: false,
                read_at: null,
                delivery_status: "SENT",
                created_at: "2026-11-29T10:00:00Z",
              },
            ],
          }),
          { status: 200 }
        );
      }
      return new Response(
        JSON.stringify({
          subscription: {
            id: "sub-1",
            tenant_id: "ten-1",
            plan_id: "p1",
            plan_code: "UNIFIED",
            plan_name: "Unified Campus",
            includes_all_modules: true,
            base_price_paise: 0,
            status: "GRACE_PERIOD",
            starts_at: "2025-11-20T00:00:00Z",
            expires_at: new Date(Date.now() - 2 * 86400_000).toISOString(),
            grace_period_days: 15,
            renewal_status: "NOT_RENEWING",
            custom_annual_price_paise: null,
            activated_by_user_id: null,
            created_at: "2025-11-20T00:00:00Z",
            updated_at: "2026-11-29T00:00:00Z",
          },
          entitlements: [],
          is_write_restricted: true,
          all_modules_enabled: true,
        }),
        { status: 200 }
      );
    });

    renderWithProviders(
      <>
        <NotificationBell />
        <SubscriptionBanner />
      </>,
      buildAuth("GRACE_PERIOD")
    );

    expect(
      await screen.findByText(/Subscription In Renewal Grace Period/i)
    ).toBeInTheDocument();
    expect(
      await screen.findByRole("button", { name: /Notifications \(2 unread\)/i })
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Notifications \(2 unread\)/i }));
    expect(
      await screen.findByText(/Invoice INV-2026-000001 Issued/i)
    ).toBeInTheDocument();

    renderWithProviders(<SubscriptionBanner />, buildAuth("EXPIRED_RESTRICTED"));
    expect(
      screen.getByText(/Subscription Expired — Read-Only & Export Access Only/i)
    ).toBeInTheDocument();

    renderWithProviders(
      <SubscriptionBanner />,
      buildAuth("ACTIVE", false, ["labops.assets.view"], {
        status: "ACTIVE",
        is_write_restricted: true,
        grace_period_days: 15,
        expires_at: new Date(Date.now() - 86400_000).toISOString(),
        grace_ends_at: null,
      })
    );
    expect(
      screen.getAllByText(/Subscription Expired — Read-Only & Export Access Only/i).length
    ).toBeGreaterThanOrEqual(2);
  });

  it("renders TenantBillingPage with 3-module bundle and submits UTR with Idempotency-Key", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/billing/subscription/")) {
        return new Response(
          JSON.stringify({
            subscription: {
              id: "sub-1",
              tenant_id: "ten-1",
              plan_id: "p1",
              plan_code: "UNIFIED",
              plan_name: "Institutional Unified",
              includes_all_modules: true,
              base_price_paise: 1200000,
              status: "ACTIVE",
              starts_at: "2026-01-01T00:00:00Z",
              expires_at: "2027-01-01T00:00:00Z",
              grace_period_days: 15,
              renewal_status: "UPCOMING",
              custom_annual_price_paise: 0,
              activated_by_user_id: null,
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
            },
            entitlements: [
              {
                id: "e1",
                entitlement_key: "max_campuses",
                limit_value: 3,
                is_unlimited: false,
                current_usage: 1,
                remaining: 2,
              },
            ],
            is_write_restricted: false,
            all_modules_enabled: true,
          }),
          { status: 200 }
        );
      }
      if (url.includes("/payments/")) {
        return new Response(JSON.stringify({ id: "pay-1" }), { status: 201 });
      }
      return new Response(
        JSON.stringify({
          count: 1,
          results: [
            {
              id: "inv-1",
              tenant_id: "ten-1",
              subscription_id: "sub-1",
              invoice_number: "INV-2026-000042",
              sac_code: "",
              institution_gstin: "",
              tax_inclusive: false,
              gst_rate_bps: 0,
              subtotal_paise: 1000000,
              cgst_paise: 0,
              sgst_paise: 0,
              igst_paise: 0,
              total_paise: 1000000,
              issued_at: "2026-11-29T00:00:00Z",
              due_date: "2026-12-31",
              status: "ISSUED",
              pdf_file_id: null,
              created_at: "2026-11-29T00:00:00Z",
              payments: [],
            },
          ],
        }),
        { status: 200 }
      );
    });

    renderWithProviders(
      <TenantBillingPage />,
      buildAuth("ACTIVE", false, ["billing.subscription.manage"])
    );
    expect(await screen.findByText(/All 3 Modules Active/i)).toBeInTheDocument();
    expect(screen.getByText("₹0.00")).toBeInTheDocument();
    expect(await screen.findByText("INV-2026-000042")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Submit UTR/i }));
    fireEvent.change(screen.getByLabelText(/UTR \/ Reference Number/i), {
      target: { value: "UTR99887766" },
    });
    // Closing via Cancel resets form state for subsequent openings
    const proofDialog = screen.getByRole("dialog", {
      name: /Submit Payment Proof/i,
    });
    fireEvent.click(within(proofDialog).getByRole("button", { name: /^Cancel$/i }));
    fireEvent.click(screen.getByRole("button", { name: /Submit UTR/i }));
    expect(
      (screen.getByLabelText(/UTR \/ Reference Number/i) as HTMLInputElement).value
    ).toBe("");
    fireEvent.change(screen.getByLabelText(/UTR \/ Reference Number/i), {
      target: { value: "UTR99887766" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Submit Proof for Verification/i })
    );

    await waitFor(() => {
      const call = fetchSpy.mock.calls.find((c) => String(c[0]).includes("/payments/"));
      expect(call).toBeDefined();
      const hdrs = new Headers((call?.[1] as RequestInit | undefined)?.headers);
      expect(hdrs.get("Idempotency-Key")).toMatch(/^pay-/);
    });
  });

  it("enforces mandatory locked categories on NotificationsPage & queues export on OrganizationExportsPage", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/notifications/preferences/")) {
        return new Response(
          JSON.stringify({
            preferences: [
              {
                event_category: "SYSTEM_BILLING",
                label: "Billing & Invoices",
                in_app_enabled: true,
                email_enabled: true,
                is_mutable: false,
              },
              {
                event_category: "SECURITY",
                label: "Security",
                in_app_enabled: true,
                email_enabled: true,
                is_mutable: false,
              },
              {
                event_category: "ORGANIZATION",
                label: "Organization",
                in_app_enabled: true,
                email_enabled: true,
                is_mutable: true,
              },
            ],
          }),
          { status: 200 }
        );
      }
      if (url.includes("/notifications/")) {
        return new Response(JSON.stringify({ count: 0, unread_count: 0, results: [] }), {
          status: 200,
        });
      }
      if (url.includes("/organization/exports/") && !url.includes("download")) {
        return new Response(
          JSON.stringify({
            count: 0,
            results: [],
            id: "exp-1",
            export_type: "FULL_TENANT_ARCHIVE",
            export_format: "ZIP_JSON",
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({ count: 0, results: [] }), { status: 200 });
    });

    renderWithProviders(<NotificationsPage />);
    const sysCheckbox = await screen.findByLabelText(/SYSTEM_BILLING In-App alerts/i);
    const orgCheckbox = await screen.findByLabelText(/ORGANIZATION Email alerts/i);
    expect(sysCheckbox).toBeDisabled();
    expect(orgCheckbox).not.toBeDisabled();

    renderWithProviders(<OrganizationExportsPage />, buildAuth("EXPIRED_RESTRICTED"));
    fireEvent.click(screen.getByRole("button", { name: /Queue Export Job/i }));
    await waitFor(() =>
      expect(
        fetchSpy.mock.calls.some(
          (c) =>
            String(c[0]).includes("/organization/exports/") &&
            (c[1] as RequestInit | undefined)?.method === "POST"
        )
      ).toBe(true)
    );
  });

  it("renders Platform Control-Plane Plans, Support Tickets & Tenant Commercial Console", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/platform/plans/")) {
        return new Response(
          JSON.stringify({
            count: 1,
            results: [
              {
                id: "p1",
                code: "UNIFIED",
                name: "Unified Campus",
                billing_interval: "ANNUAL",
                base_price_paise: 0,
                is_custom_pricing: true,
                default_grace_period_days: 15,
                default_limits: { max_campuses: 5 },
                includes_all_modules: true,
                is_active: true,
                sort_order: 1,
                created_at: "2026-01-01T00:00:00Z",
                updated_at: "2026-01-01T00:00:00Z",
              },
            ],
          }),
          { status: 200 }
        );
      }
      if (url.includes("/platform/support-tickets/")) {
        return new Response(
          JSON.stringify({
            count: 1,
            results: [
              {
                id: "tkt-1",
                tenant_id: "ten-1",
                submitted_by_membership_id: "m1",
                subject: "Need campus quota bump",
                description: "Adding North Campus",
                priority: "HIGH",
                status: "OPEN",
                assigned_platform_user_id: null,
                created_at: "2026-11-29T00:00:00Z",
                updated_at: "2026-11-29T00:00:00Z",
              },
            ],
          }),
          { status: 200 }
        );
      }
      if (url.includes("/subscription/")) {
        return new Response(
          JSON.stringify({
            subscription: {
              id: "sub-1",
              tenant_id: "ten-1",
              plan_id: "p1",
              plan_code: "UNIFIED",
              plan_name: "Unified Campus",
              includes_all_modules: true,
              base_price_paise: 0,
              status: "ACTIVE",
              starts_at: "2026-01-01T00:00:00Z",
              expires_at: "2027-01-01T00:00:00Z",
              grace_period_days: 15,
              renewal_status: "UPCOMING",
              custom_annual_price_paise: 0,
              activated_by_user_id: null,
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
            },
            entitlements: [],
            is_write_restricted: false,
            all_modules_enabled: true,
          }),
          { status: 200 }
        );
      }
      if (url.includes("/documents/file-inv-1/download-url/")) {
        return new Response(
          JSON.stringify({
            file_record_id: "file-inv-1",
            original_filename: "INV-2026-000042.pdf",
            mime_type: "application/pdf",
            size_bytes: 512,
            download_url: "https://s3.example.test/signed-platform-invoice.pdf",
            expires_in: 120,
          }),
          { status: 200 }
        );
      }
      if (url.includes("/invoices/")) {
        return new Response(
          JSON.stringify({
            count: 1,
            results: [
              {
                id: "inv-plat-1",
                tenant_id: "ten-1",
                subscription_id: "sub-1",
                invoice_number: "INV-2026-000777",
                sac_code: "998314",
                institution_gstin: "",
                tax_inclusive: false,
                gst_rate_bps: 0,
                subtotal_paise: 1000000,
                cgst_paise: 0,
                sgst_paise: 0,
                igst_paise: 0,
                total_paise: 1000000,
                issued_at: "2026-11-29T00:00:00Z",
                due_date: "2026-12-31",
                status: "ISSUED",
                pdf_file_id: "file-inv-1",
                created_at: "2026-11-29T00:00:00Z",
                payments: [],
              },
            ],
          }),
          { status: 200 }
        );
      }
      return new Response(
        JSON.stringify({
          tenant: buildAuth("ACTIVE", true).active_tenant,
          metrics: { campus_count: 1, member_count: 4 },
        }),
        { status: 200 }
      );
    });

    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);
    const platformAuth = buildAuth("ACTIVE", true);
    renderWithProviders(
      <>
        <PlatformPlansPage />
        <PlatformSupportTicketsPage />
        <PlatformTenantCommercialDetailPage />
      </>,
      platformAuth
    );

    expect(await screen.findByText(/All 3 Modules Included/i)).toBeInTheDocument();
    expect(await screen.findByText("Need campus quota bump")).toBeInTheDocument();
    expect(
      await screen.findByRole("button", { name: /Issue Annual Invoice/i })
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/Filter ticket status/i)).toHaveTextContent(
      /WAITING_TENANT/
    );
    expect(screen.getByLabelText(/Entitlement key/i)).toHaveTextContent(
      /max_laboratories/
    );
    expect(screen.getByLabelText(/Entitlement key/i)).toHaveTextContent(
      /max_storage_bytes/
    );
    expect(screen.getByText(/Institutional Invoices/i)).toBeInTheDocument();
    expect(await screen.findByText("INV-2026-000777")).toBeInTheDocument();

    const pdfButtons = screen.getAllByRole("button", { name: /^PDF$/i });
    const lastPdfButton = pdfButtons.at(-1);
    expect(lastPdfButton).toBeDefined();
    fireEvent.click(lastPdfButton!);
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        expect.stringContaining(
          "/platform/tenants/ten-1/documents/file-inv-1/download-url/"
        ),
        expect.anything()
      );
      expect(openSpy).toHaveBeenCalledWith(
        "https://s3.example.test/signed-platform-invoice.pdf",
        "_blank",
        "noopener,noreferrer"
      );
    });
    const calledUrls = fetchSpy.mock.calls.map((c: unknown[]) => String(c[0]));
    expect(calledUrls.some((u: string) => /\/api\/v1\/documents\//.test(u))).toBe(false);
  });

  it("handles OrganizationProfilePage relationship errors & pagination plus audit-log pagination on empty pages", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init as RequestInit | undefined)?.method ?? "GET";
      if (url.includes("/organization/profile/")) {
        return new Response(
          JSON.stringify({
            id: "ten-1",
            name: "IIT Madras",
            slug: "iitm",
            institution_type: "ENGINEERING_COLLEGE",
            legal_name: "IIT Madras",
            registration_identifier: "REG-1",
            gstin: "",
            billing_email: "bill@iitm.ac.in",
            address: "Chennai",
            state_code: "TN",
            timezone: "Asia/Kolkata",
            status: "ACTIVE",
          }),
          { status: 200 }
        );
      }
      if (url.includes("/organization/relationships/") && method === "GET") {
        return new Response(
          JSON.stringify({
            error: {
              code: "UPSTREAM_FAIL",
              message: "Rel DB error",
              status: 500,
              request_id: "req-rel-1",
              timestamp: "2026-11-30T00:00:00Z",
              details: {},
              field_errors: {},
            },
          }),
          { status: 500 }
        );
      }
      if (url.includes("/organization/audit-logs/")) {
        return new Response(
          JSON.stringify({ count: 30, next: null, previous: null, results: [] }),
          { status: 200 }
        );
      }
      if (url.includes("/platform/audit-logs/")) {
        return new Response(
          JSON.stringify({ count: 30, next: null, previous: null, results: [] }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({ count: 0, results: [] }), { status: 200 });
    });

    const auth = buildAuth("ACTIVE", true, [
      "organization.profile.manage",
      "organization.audit.view",
    ]);
    renderWithProviders(
      <>
        <OrganizationProfilePage />
        <OrganizationAuditLogsPage />
        <PlatformAuditLogsPage />
      </>,
      auth
    );

    expect(await screen.findByText(/Rel DB error/i)).toBeInTheDocument();
    expect(await screen.findByText(/No matching audit events/i)).toBeInTheDocument();
    expect(
      await screen.findByText(/No platform audit entries recorded/i)
    ).toBeInTheDocument();
    expect(
      screen.getAllByText(
        (_, node) => node?.tagName === "P" && (node.textContent ?? "").includes("of 30")
      ).length
    ).toBeGreaterThanOrEqual(2);
  });
});
