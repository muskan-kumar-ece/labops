import { ApiErrorBody, isApiErrorEnvelope, LabOpsClientError } from "@/lib/api/errors";

const API_BASE_PATH = process.env.NEXT_PUBLIC_API_BASE_PATH ?? "/api/v1";
const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
const UNAUTHENTICATED_AUTH_PATHS = [
  "/auth/refresh/",
  "/auth/login/",
  "/auth/mfa/",
  "/auth/password-reset/",
] as const;

export function shouldSkipAuthRefresh(path: string, explicitSkip?: boolean): boolean {
  if (explicitSkip) {
    return true;
  }
  const withoutOrigin = path.replace(/^https?:\/\/[^/]+/i, "");
  const cleanPath = (withoutOrigin.split(/[?#]/, 1)[0] ?? "").replace(/\/+$/, "");
  const normalized = cleanPath ? `${cleanPath}/` : "/";
  const withoutApiPrefix = normalized.startsWith("/api/v1/")
    ? normalized.slice("/api/v1".length)
    : normalized;
  return UNAUTHENTICATED_AUTH_PATHS.some((prefix) => withoutApiPrefix.startsWith(prefix));
}

let inflightRefreshPromise: Promise<boolean> | null = null;

/** Read csrftoken cookie safely without storing any auth secrets in browser storage. */
export function getCsrfTokenFromDocument(): string | null {
  if (typeof document === "undefined") {
    return null;
  }
  const cookies = document.cookie.split(";");
  for (const part of cookies) {
    const trimmed = part.trim();
    if (trimmed.startsWith("csrftoken=")) {
      return decodeURIComponent(trimmed.slice("csrftoken=".length));
    }
  }
  return null;
}

function resolveApiUrl(path: string): string {
  if (path.startsWith("http://") || path.startsWith("https://")) {
    return path;
  }
  const base = API_BASE_PATH.replace(/\/+$/, "");
  const suffix = path.startsWith("/") ? path : `/${path}`;
  if (suffix.startsWith("/health/")) {
    return suffix;
  }
  return `${base}${suffix}`;
}

async function refreshSessionSingleFlight(): Promise<boolean> {
  if (!inflightRefreshPromise) {
    inflightRefreshPromise = (async () => {
      try {
        let csrfToken = getCsrfTokenFromDocument();
        if (!csrfToken) {
          await fetch(resolveApiUrl("/auth/csrf/"), {
            method: "GET",
            credentials: "include",
          });
          csrfToken = getCsrfTokenFromDocument();
        }
        const headers = new Headers();
        if (csrfToken) {
          headers.set("X-CSRFToken", csrfToken);
        }
        const res = await fetch(resolveApiUrl("/auth/refresh/"), {
          method: "POST",
          credentials: "include",
          headers,
        });
        return res.ok;
      } catch {
        return false;
      } finally {
        inflightRefreshPromise = null;
      }
    })();
  }
  return inflightRefreshPromise;
}

/** Public single-flight cookie refresh helper used by SSR SessionRefreshGate. */
export async function refreshSessionWithCsrf(): Promise<boolean> {
  return refreshSessionSingleFlight();
}

async function parseErrorResponse(response: Response): Promise<LabOpsClientError> {
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }

  if (isApiErrorEnvelope(payload)) {
    return new LabOpsClientError(payload.error);
  }

  const fallback: ApiErrorBody = {
    code: response.status >= 500 ? "INTERNAL_SERVER_ERROR" : "REQUEST_ERROR",
    message: "The server could not process your request.",
    status: response.status,
    request_id: response.headers.get("X-Request-ID") ?? "req_unknown",
    timestamp: new Date().toISOString(),
    details: {},
    field_errors: {},
  };
  return new LabOpsClientError(fallback);
}

export interface ApiFetchOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  skipAuthRefresh?: boolean;
}

/**
 * Same-origin credentialed API fetch client (FRONTEND_ARCHITECTURE.md §4).
 * Enforces cookies (`HttpOnly`), `X-CSRFToken` injection, and single-flight 401 refresh.
 */
export async function apiFetch<TResponse>(
  path: string,
  options: ApiFetchOptions = {}
): Promise<TResponse> {
  const method = (options.method ?? "GET").toUpperCase();
  const baseHeaders = new Headers(options.headers);
  baseHeaders.set("Accept", "application/json");
  const hasExplicitCsrf = baseHeaders.has("X-CSRFToken");

  let serializedBody: BodyInit | undefined;
  if (options.body !== undefined) {
    if (options.body instanceof FormData || typeof options.body === "string") {
      serializedBody = options.body;
    } else {
      if (!baseHeaders.has("Content-Type")) {
        baseHeaders.set("Content-Type", "application/json");
      }
      serializedBody = JSON.stringify(options.body);
    }
  }

  const targetUrl = resolveApiUrl(path);
  const execute = async () => {
    const reqHeaders = new Headers(baseHeaders);
    if (UNSAFE_METHODS.has(method) && !hasExplicitCsrf) {
      let csrfToken = getCsrfTokenFromDocument();
      if (!csrfToken && !path.includes("/auth/csrf/")) {
        await fetch(resolveApiUrl("/auth/csrf/"), {
          method: "GET",
          credentials: "include",
        });
        csrfToken = getCsrfTokenFromDocument();
      }
      if (csrfToken) {
        reqHeaders.set("X-CSRFToken", csrfToken);
      }
    }
    return fetch(targetUrl, {
      ...options,
      method,
      headers: reqHeaders,
      body: serializedBody,
      credentials: "include",
    });
  };

  let response = await execute();

  const skipRefresh = shouldSkipAuthRefresh(path, options.skipAuthRefresh);
  if (response.status === 401 && !skipRefresh) {
    const refreshed = await refreshSessionSingleFlight();
    if (refreshed) {
      response = await execute();
    }
  }

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  if (response.status === 204) {
    return undefined as TResponse;
  }

  return (await response.json()) as TResponse;
}
