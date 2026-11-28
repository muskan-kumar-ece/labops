import { beforeEach, describe, expect, it, vi } from "vitest";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { apiFetch, getCsrfTokenFromDocument } from "@/lib/api/client";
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
});
