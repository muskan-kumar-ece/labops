import "server-only";

import { cookies } from "next/headers";

import { ApiErrorBody, isApiErrorEnvelope, LabOpsClientError } from "@/lib/api/errors";

const INTERNAL_API_BASE_URL =
  process.env.INTERNAL_API_BASE_URL ?? "http://localhost:8000/api/v1";

/**
 * Server-Component-only helper forwarding incoming cookies safely to Django API.
 * Never passes raw HttpOnly tokens into Client Component props.
 */
export async function serverApiFetch<TResponse>(
  path: string,
  init: RequestInit = {}
): Promise<TResponse> {
  const cookieStore = await cookies();
  const cookieHeader = cookieStore
    .getAll()
    .map((entry) => `${entry.name}=${entry.value}`)
    .join("; ");

  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (cookieHeader) {
    headers.set("Cookie", cookieHeader);
  }

  const base = INTERNAL_API_BASE_URL.replace(/\/+$/, "");
  const suffix = path.startsWith("/") ? path : `/${path}`;
  const response = await fetch(`${base}${suffix}`, {
    ...init,
    headers,
    cache: "no-store",
  });

  if (!response.ok) {
    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    if (isApiErrorEnvelope(payload)) {
      throw new LabOpsClientError(payload.error);
    }
    const fallback: ApiErrorBody = {
      code: response.status >= 500 ? "INTERNAL_SERVER_ERROR" : "REQUEST_ERROR",
      message: "Upstream service request failed.",
      status: response.status,
      request_id: response.headers.get("X-Request-ID") ?? "req_ssr_unknown",
      timestamp: new Date().toISOString(),
      details: {},
      field_errors: {},
    };
    throw new LabOpsClientError(fallback);
  }

  return (await response.json()) as TResponse;
}
