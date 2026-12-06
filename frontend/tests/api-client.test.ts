import { beforeEach, describe, expect, it, vi } from "vitest";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  apiFetch,
  getCsrfTokenFromDocument,
  shouldSkipAuthRefresh,
} from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";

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
});
