# LabOps — API Error Handling Specification

**Document Status:** Active (Wave 5 — API Architecture)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 12.5`)  
**Companion Specs:** [API_SPECIFICATION.md](./API_SPECIFICATION.md) | [API_VERSIONING.md](./API_VERSIONING.md) | [SECURITY_SPECIFICATION.md](../03-security/SECURITY_SPECIFICATION.md)

---

## 1. Purpose and Scope

This document defines the uniform error contract, machine-readable error code catalog, HTTP status mapping, safe-disclosure rules, logging behavior, and client retry guidance across all `/api/v1/` endpoints (`auth`, `organization` incl. `exports`, `platform`, `billing`, `documents`, `labops`, `researchops`, `industryops`, `notifications`, and `analytics`).

---

## 2. Standard Error Response Envelope

Every `4xx` and `5xx` API response (generated via DRF views, custom middleware, CSRF rejections, rate limiters, or uncaught exception handlers) **must** return `Content-Type: application/json` using this exact envelope:

```json
{
  "error": {
    "code": "BOOKING_CONFLICT",
    "message": "The selected resource is already reserved during the requested time slot.",
    "status": 409,
    "request_id": "req_0193714b8e7270008c31a9f2d4e11024",
    "timestamp": "2026-11-27T16:45:12Z",
    "details": {
      "resource_type": "ASSET",
      "resource_id": "01937011-aaaa-7000-8000-000000000042"
    },
    "field_errors": {}
  }
}
```

### Envelope Field Specification

| Field | Type | Required | Rules |
|---|---|---|---|
| `error.code` | `string` | Yes | Stable `UPPER_SNAKE_CASE` identifier; clients branch logic strictly on `code`, never `message` |
| `error.message` | `string` | Yes | Safe, human-readable summary suitable for UI banners/toasts; no internal stack/SQL details |
| `error.status` | `integer` | Yes | Exact HTTP status code mirrored inside payload |
| `error.request_id` | `string` | Yes | Correlation UUID echoed from `X-Request-ID` header for Sentry & log triage |
| `error.timestamp` | `string (ISO 8601 UTC)` | Yes | Server UTC timestamp (`Z`) |
| `error.details` | `object` | Yes (`{}` if none) | Structured non-sensitive context (e.g., `entitlement_key`, `retry_after_seconds`) |
| `error.field_errors` | `object` | Yes (`{}` if none) | Map of `field_name` (or `"non_field_errors"`) → list of `{ "code": "...", "message": "..." }` |

---

## 3. Safe Error Disclosure & Logging Rules

### Strictly Prohibited in API Responses
1. Python/Django stack traces (`Traceback`), file paths, module names, or line numbers.
2. PostgreSQL SQL statements, constraint names exposing internal schema layout, or RLS policy messages (`42501`).
3. JWT signing secrets, `csrftoken` internals, `mfa_secret_encrypted`, S3 bucket credentials, or Redis connection strings.
4. Existence confirmation of cross-tenant UUIDs or email addresses on anonymous password-reset/login flows.

### Internal Logging Requirements
- Custom DRF exception handler logs `5xx` and security-relevant `4xx` events (`401`, `403`, `429`) as structured JSON to stdout + Sentry with `request_id`, `tenant_id`, `user_id`, `path`, `method`, `error.code`, and sanitized diagnostic cause (stripping `Cookie`, `Authorization`, `X-CSRFToken`, passwords, and PII).

---

## 4. Comprehensive Error Catalog & HTTP Mapping

| Error Category | HTTP Status | Stable `error.code` | Retryable? | Client & UI Behavior |
|---|---|---|---|---|
| **Validation Error** | `400` / `422` | `VALIDATION_ERROR` | No (fix input) | Map `field_errors` directly to form inputs; show summary banner |
| **Invalid State Transition** | `400` / `409` | `INVALID_STATE_TRANSITION` | No | Reload entity state and inform user of allowed transitions |
| **Malformed JSON / Query** | `400` | `MALFORMED_REQUEST` | No | Fix payload syntax or query filter |
| **Idempotency Mismatch** | `422` | `IDEMPOTENCY_KEY_MISMATCH` | No | Same `Idempotency-Key` reused with a different request body; generate new key |
| **Unauthenticated** | `401` | `AUTHENTICATION_REQUIRED` | After refresh | Attempt single `POST /api/v1/auth/refresh/`; if that fails, redirect to `/login` |
| **Invalid Credentials** | `401` | `INVALID_CREDENTIALS` | After user fix | Display generic message (`"Invalid email or password"`); never disclose account existence |
| **Token Expired / Revoked** | `401` | `TOKEN_EXPIRED` / `SESSION_REVOKED` | Refresh once / Re-login | Trigger refresh flow; `SESSION_REVOKED` forces clean re-authentication |
| **MFA Required / Invalid** | `401` / `403` | `MFA_REQUIRED` / `MFA_ENROLLMENT_REQUIRED` / `INVALID_MFA_CODE` | User input | Redirect to TOTP verification or mandatory MFA enrollment gate |
| **CSRF Validation Failed** | `403` | `CSRF_VALIDATION_FAILED` | Refresh CSRF & retry once | Re-fetch CSRF cookie / reload session and retry |
| **Permission Denied (RBAC)** | `403` | `PERMISSION_DENIED` | No | Show access denied state; never expose hidden resource metadata |
| **Tenant Scope / Inactive** | `403` | `TENANT_ACCESS_DENIED` / `TENANT_SUSPENDED` | No | Clear workspace cache or redirect to `/select-workspace` |
| **Subscription Grace / Expired (Restricted)** | `403` | `SUBSCRIPTION_EXPIRED` | No (billing action) | Blocks operational writes during `15-day` restricted `GRACE_PERIOD` (`GOV-005`) and `EXPIRED_RESTRICTED`; show read-only banner + direct link to `/billing` and `/organization/exports` |
| **Plan Quota Exceeded** | `403` | `QUOTA_EXCEEDED` | No (admin upgrade) | Display `details.entitlement_key`, `limit`, and `current_usage` with upgrade guidance |
| **Resource Not Found / Cross-Tenant IDOR** | `404` | `RESOURCE_NOT_FOUND` | No | Display standard 404 empty/not-found screen (`404` masks cross-tenant UUIDs identically) |
| **Invitation Gone / Expired** | `410` | `INVITATION_EXPIRED` | No | Instruct user to request a fresh invitation from their Institution Admin |
| **Unsupported Media / Magic Byte Fail** | `415` | `UNSUPPORTED_FILE_TYPE` | No | Inform user of allowed file formats (`.pdf`, `.png`, `.jpg`, `.xlsx`, `.csv`) |
| **File Too Large** | `413` | `FILE_TOO_LARGE` | No | Show max MB limit from `details.max_size_bytes` |
| **Duplicate Natural Key** | `409` | `DUPLICATE_RESOURCE` | No | Highlight conflicting unique field (e.g., `asset_code`, `project_code`, `reference_number`) |
| **Booking Overlap Conflict** | `409` | `BOOKING_CONFLICT` | Choose new slot | Triggered by PostgreSQL `EXCLUDE USING gist` or approved `FOLLOW_LAB_LOCK` default (`GOV-009`, w/ `EXCLUSIVE_INDEPENDENT` override); prompt user to pick another slot |
| **Asset History Protects Delete** | `409` | `ASSET_HAS_OPERATIONAL_HISTORY` | No | Guide user to **Decommission** or **Dispose** instead of delete |
| **Inventory Stock Conflict** | `409` | `INSUFFICIENT_STOCK` / `CONCURRENT_MODIFICATION` | Refresh & retry | Refresh current `inventory_balances` and retry with valid quantity |
| **Rate Limit Exceeded** | `429` | `RATE_LIMIT_EXCEEDED` | **Yes** (after `Retry-After`) | Respect `Retry-After` header; disable duplicate form clicks |
| **External Dependency Failure** | `502` / `503` | `STORAGE_UNAVAILABLE` / `SERVICE_UNAVAILABLE` | **Yes** (exponential backoff) | Show temporary retry banner; do not lose user form input |
| **Unexpected Server Error** | `500` | `INTERNAL_SERVER_ERROR` | **Yes** (safe `GET` / idempotent only) | Show `request_id` for support ticket triage |

---

## 5. Field-Level Validation Example (`400 Bad Request`)

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "One or more input fields failed validation.",
    "status": 400,
    "request_id": "req_0193714e001170009b44100234567890",
    "timestamp": "2026-11-27T16:46:00Z",
    "details": {},
    "field_errors": {
      "ends_at": [
        {
          "code": "INVALID_RANGE",
          "message": "Booking end time must be strictly after start time."
        }
      ],
      "asset_code": [
        {
          "code": "REQUIRED",
          "message": "This field is required."
        }
      ]
    }
  }
}
```

---

## 6. Client Retry & Idempotency Rules

- **Safe to Retry Automatically (`GET`, `HEAD`, `OPTIONS`):** Retry up to 2 times on `502`/`503` or network timeout with jittered backoff (`500ms`, `1500ms`).
- **Safe to Retry With `Idempotency-Key` Header (`POST` on billing/imports/stock/sponsorships):** Client generates a UUIDv4/v7 `Idempotency-Key` per user submit attempt so retries return the original `201`/`200` response instead of duplicating financial or stock ledger entries.
- **Never Auto-Retry:** `400`, `401` (except single silent token refresh), `403`, `404`, `409`, `413`, `415`, `422`. `429` retries only after `Retry-After` seconds elapse.
