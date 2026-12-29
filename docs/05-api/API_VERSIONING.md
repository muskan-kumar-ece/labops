# LabOps — API Versioning & Lifecycle Specification

**Document Status:** Active (Wave 5 — API Architecture)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 12`)  
**Companion Specs:** [API_SPECIFICATION.md](./API_SPECIFICATION.md) | [API_ERROR_HANDLING.md](./API_ERROR_HANDLING.md)

---

## 1. Versioning Strategy

LabOps uses **unified URL path versioning** across the entire platform (`shared`, `platform`, `auth`, `labops`, `researchops`, `industryops`, `notifications`, `analytics`):

`/api/v1/...`

All three operational modules and shared services advance under **one unified platform API version**. LabOps does **not** fragment versioning per module (e.g., no `labops/v2` alongside `researchops/v1`).

---

## 2. Backward Compatibility & Change Classification

### Non-Breaking Changes (Permitted Within `/api/v1/`)
1. Adding new endpoints or resource sub-routes.
2. Adding new **optional** request query parameters or optional JSON body fields with safe defaults.
3. Adding new **nullable or additive** fields to response payloads (clients must ignore unknown JSON keys).
4. Adding new enum values only where documented as extensible (clients must tolerate unknown enum strings gracefully, e.g., new notification event types or outcome types).
5. Tightening server performance or pagination defaults within documented bounds.

### Breaking Changes (Strictly Prohibited in `/api/v1/` — Require `/api/v2/`)
1. Removing or renaming an existing URL path, HTTP method, response JSON property, or `error.code`.
2. Changing a field's JSON data type (e.g., string to integer, object to array, integer paise to float rupees).
3. Making a previously optional request field mandatory.
4. Removing an enum value or altering semantic units (e.g., money paise vs. INR).
5. Tightening RBAC or validation rules in a way that breaks documented `v1` contracts unless required to remediate a confirmed security vulnerability (documented in release notes).

---

## 3. Deprecation & Sunset Policy

When a future `v2` contract or endpoint replacement becomes necessary:

1. **Announcement & Changelog:** Document deprecation in API changelog and OpenAPI `deprecated: true` flag, naming the replacement endpoint and migration guide.
2. **HTTP Deprecation Headers (RFC 8594 / Draft):** Deprecated `v1` responses emit:
   - `Deprecation: true` (or ISO date)
   - `Sunset: <HTTP-date>` (minimum **90 days** notice for internal/browser endpoints; minimum **180 days** notice once external institutional API consumers are onboarded)
   - `Link: </api/v2/...>; rel="successor-version"`
3. **Coexistence:** `v1` and `v2` share the same PostgreSQL tables and service layer (`Layer 2`), using separate thin DRF serializer/adapter modules (`v1/` vs `v2/`) during the transition window.
4. **Sunset Removal:** After the announced sunset window and telemetry verification showing zero active institutional callers, deprecated endpoints return `410 Gone` (`API_VERSION_SUNSET`).

---

## 4. OpenAPI, Contract Testing & Schema Sync

- **Single Schema Generator:** `drf-spectacular` exports the authoritative OpenAPI 3.0.3 YAML specification (`backend/schema/openapi-v1.yaml`) directly from Django REST Framework serializers and viewsets (`python manage.py spectacular --validate --fail-on-warn`).
- **CI Contract Drift Gate (`P7.7` Automated Semantic Parity):** GitHub Actions runs `python scripts/check_openapi_drift.py` (validating with `spectacular --validate --fail-on-warn` and performing semantic comparison of `paths` and `components.schemas` against `backend/schema/openapi-v1.yaml`) and `npm run api:check` (running pinned `openapi-typescript` to a temp file and verifying TypeScript Compiler API AST parity against `frontend/lib/api/generated/v1.ts`), failing CI on any uncommitted API or client schema drift regardless of formatter whitespace or OS line endings.
- **Frontend Type Generation:** Next.js TypeScript DTOs (`frontend/lib/api/generated/v1.ts`) regenerate deterministically via `npm run api:generate` inside `frontend/` from `backend/schema/openapi-v1.yaml` and are verified offline via `npm run api:check`, ensuring compile-time detection of any API payload mismatch before deployment.

---

## 5. Database Migration & Release Coordination

Because LabOps is a modular monolith serving Next.js SSR + PWA clients that may lag briefly across rolling deployments:
1. **Expand-and-Contract Migrations:** Database migrations introducing breaking column renames/removals execute in two releases (Release N adds new column & dual-writes / accepts both; Release N+1 drops legacy column after frontend & API `v1` deploy completes).
2. **Versioned Header Visibility:** Responses may optionally include `X-API-Version: v1` and `X-App-Release: <git-sha>` (non-sensitive build tag) to correlate client error reports in Sentry.
