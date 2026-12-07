import { beforeEach, describe, expect, it, vi } from "vitest";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  apiFetch,
  getCsrfTokenFromDocument,
  shouldSkipAuthRefresh,
} from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { getLabOpsDashboard } from "@/lib/api/labops";

describe("Frontend API Client & Query Namespacing", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    document.cookie = "csrftoken=csrf_test_token_123; path=/";
  });

  it("extracts csrftoken cookie and injects X-CSRFToken on unsafe requests", async () => {
    expect(getCsrfTokenFromDocument()).toBe("csrf_test_token_123");

    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );
    vi.stubGlobal("fetch", fetchMock);

    const data = await apiFetch<{ ok: boolean }>("/labops/assets/", {
      method: "POST",
      body: { asset_code: "OSC-01" },
    });

    expect(data.ok).toBe(true);
    const [, requestInit] = fetchMock.mock.calls[0] as [string, RequestInit];
    const headers = requestInit.headers as Headers;
    expect(requestInit.credentials).toBe("include");
    expect(headers.get("X-CSRFToken")).toBe("csrf_test_token_123");
    expect(headers.get("Content-Type")).toBe("application/json");
  });

  it("parses canonical API_ERROR_HANDLING envelope into LabOpsClientError", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          error: {
            code: "QUOTA_EXCEEDED",
            message: "Asset quota reached.",
            status: 403,
            request_id: "req_0193714b",
            timestamp: "2026-11-27T18:00:00Z",
            details: { entitlement_key: "max_assets" },
            field_errors: {},
          },
        }),
        { status: 403, headers: { "Content-Type": "application/json" } }
      )
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      apiFetch("/labops/assets/", { method: "POST", body: {}, skipAuthRefresh: true })
    ).rejects.toMatchObject({
      name: "LabOpsClientError",
      code: "QUOTA_EXCEEDED",
      status: 403,
      requestId: "req_0193714b",
    } satisfies Partial<LabOpsClientError>);
  });

  it("namespaces TanStack Query keys by tenantId and rejects empty tenantId", () => {
    expect(tenantQueryKey("t_0193", "labops", "assets")).toEqual([
      "t",
      "t_0193",
      "labops",
      "assets",
    ]);
    expect(() => tenantQueryKey("", "labops")).toThrow();
  });

  it("refreshes X-CSRFToken after 401 token refresh rotation before retrying unsafe request", async () => {
    document.cookie = "csrftoken=csrf_stale_token; path=/";
    const fetchMock = vi.fn().mockImplementation(async (input: string) => {
      if (input.endsWith("/auth/refresh/")) {
        document.cookie = "csrftoken=csrf_rotated_token; path=/";
        return new Response(JSON.stringify({ authenticated: true }), { status: 200 });
      }
      if (fetchMock.mock.calls.length === 1) {
        return new Response(JSON.stringify({ error: { code: "AUTH_REQUIRED" } }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ saved: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const out = await apiFetch<{ saved: boolean }>("/organization/campuses/", {
      method: "POST",
      body: { name: "North", code: "NTH" },
    });

    expect(out.saved).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(3);
    const firstHeaders = (fetchMock.mock.calls[0]?.[1] as RequestInit).headers as Headers;
    const retryHeaders = (fetchMock.mock.calls[2]?.[1] as RequestInit).headers as Headers;
    expect(firstHeaders.get("X-CSRFToken")).toBe("csrf_stale_token");
    expect(retryHeaders.get("X-CSRFToken")).toBe("csrf_rotated_token");
  });

  it("never triggers /auth/refresh/ on login or MFA challenge 401 responses", async () => {
    expect(shouldSkipAuthRefresh("/auth/login/")).toBe(true);
    expect(shouldSkipAuthRefresh("/auth/mfa/verify/")).toBe(true);
    expect(shouldSkipAuthRefresh("/auth/mfa/enroll/")).toBe(true);
    expect(shouldSkipAuthRefresh("/auth/password-reset/")).toBe(true);
    expect(shouldSkipAuthRefresh("/auth/password-reset/confirm/")).toBe(true);
    expect(shouldSkipAuthRefresh("/auth/refresh/")).toBe(true);
    expect(shouldSkipAuthRefresh("/auth/me/")).toBe(false);
    expect(shouldSkipAuthRefresh("/labops/inventory/")).toBe(false);
    expect(shouldSkipAuthRefresh("/labops/inventory/", true)).toBe(true);

    for (const authPath of ["/auth/login/", "/auth/mfa/enroll/", "/auth/mfa/verify/"]) {
      const fetchMock = vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            error: {
              code: "MFA_CODE_INVALID",
              message: "Invalid 6-digit authenticator verification code.",
              status: 401,
              request_id: "req_mfa_401",
              timestamp: "2026-12-05T16:44:51Z",
              details: {},
              field_errors: {},
            },
          }),
          { status: 401, headers: { "Content-Type": "application/json" } }
        )
      );
      vi.stubGlobal("fetch", fetchMock);

      await expect(
        apiFetch(authPath, {
          method: "POST",
          body: { code: "000000" },
        })
      ).rejects.toMatchObject({
        name: "LabOpsClientError",
        code: "MFA_CODE_INVALID",
        status: 401,
        requestId: "req_mfa_401",
      } satisfies Partial<LabOpsClientError>);

      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(String(fetchMock.mock.calls[0]?.[0])).toContain(authPath);
    }
  });

  it("serializes LabOps operational dashboard filters cleanly without override params", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          as_of_date: "2026-12-07",
          filters: {
            campus_id: "0193714b-0000-7000-8000-000000000001",
            department_id: null,
            date_from: "2026-12-01",
            date_to: "2026-12-07",
            include_retired: true,
            scope_level: "TENANT",
            bookable_hours_per_day: 8,
            days_in_period: 7,
          },
          metrics: {
            total_assets: 12,
            active_assets: 9,
            assets_under_maintenance: 2,
            open_maintenance_requests: 3,
            overdue_calibration_count: 1,
            upcoming_calibration_30d_count: 4,
            low_stock_inventory_count: 2,
            active_bookings_count: 1,
            upcoming_bookings_today_count: 2,
            pending_booking_approvals_count: 1,
            asset_utilization_percent: "25.00",
            bookable_asset_count: 8,
            booked_asset_hours: "112.00",
            bookable_hours_in_period: 448,
            maintenance_expenditure_paise: 150000,
          },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );
    vi.stubGlobal("fetch", fetchMock);

    const out = await getLabOpsDashboard({
      campus_id: "0193714b-0000-7000-8000-000000000001",
      date_from: "2026-12-01",
      date_to: "2026-12-07",
      include_retired: true,
    });

    expect(out.metrics.total_assets).toBe(12);
    expect(out.filters.bookable_hours_per_day).toBe(8);
    const requestedUrl = String(fetchMock.mock.calls[0]?.[0]);
    expect(requestedUrl).toContain(
      "/labops/dashboard/?campus_id=0193714b-0000-7000-8000-000000000001&date_from=2026-12-01&date_to=2026-12-07&include_retired=true"
    );
    expect(requestedUrl).not.toContain("department_id");
    expect(requestedUrl).not.toContain("bookable_hours_per_day");
  });
});
