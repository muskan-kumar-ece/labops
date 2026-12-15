# LabOps — REST API Specification (`/api/v1/`)

**Document Status:** Active (Wave 5 — API Architecture)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 12`)  
**Companion API Specs:** [API_ERROR_HANDLING.md](./API_ERROR_HANDLING.md) | [API_VERSIONING.md](./API_VERSIONING.md)  
**Authoritative Contracts:** [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) | [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md) | [BUSINESS_LOGIC_SPECIFICATION.md](../06-business/BUSINESS_LOGIC_SPECIFICATION.md)

---

## 1. API Foundations & Conventions

### 1.1 Base Path & Namespace Architecture
- **Base URL:** `/api/v1/` (served via same-origin reverse proxy or same-site TLS API origin; `HTTPS` mandatory in staging/production).
- **Canonical Namespaces (`ADR-002`):**
  - `/api/v1/auth/` — Identity, MFA, cookies, sessions, tenant switching, invitations
  - `/api/v1/platform/` — Isolated Super Admin control plane (`is_platform_admin` + MFA + `platform_audit_logs`)
  - `/api/v1/organization/` — Tenant profile, campuses, departments, memberships, roles, audit logs, exports *(Note: `/api/v1/tenants/current/` aliases tenant self-inspection cleanly without separate unaligned routes)*
  - `/api/v1/billing/` — Tenant subscription status, entitlements, invoices, payment proof submission
  - `/api/v1/documents/` — S3 pre-signed upload/download & `file_records` confirmation
  - `/api/v1/notifications/` — In-app inbox, read controls, notification preferences
  - `/api/v1/labops/` — Laboratories, assets, QR lookup, maintenance, calibration, inventory, suppliers, bookings, CSV imports
  - `/api/v1/researchops/` — Faculty profiles, student profiles, research/student/innovation projects, milestones, funding, publications, patents, prototypes
  - `/api/v1/industryops/` — Companies, contacts, interactions, MoUs, internships, visits, sponsored projects, expert sessions, outcomes
  - `/api/v1/analytics/` — Unified institutional & module KPIs + CSV/PDF reporting (`ANALYTICS_REPORTING_SPECIFICATION.md`)

### 1.2 Serialization, Types & Query Conventions
- **Identifiers:** UUID strings (`uuidv7` / `uuidv4`) on all primary and foreign keys. Sequential integers never appear in resource URLs.
- **Date/Time:** ISO 8601 UTC (`"2026-11-27T16:30:00Z"`) for all `TIMESTAMPTZ` fields; `YYYY-MM-DD` for pure `DATE` fields.
- **Money:** All monetary amounts use integer paise (`BIGINT`, field names ending in `_paise`, e.g., `1999900`). Never float/decimal strings for currency.
- **Quantities:** Inventory `NUMERIC(14,3)` values serialize as decimal strings (`"12.500"`) in JSON to preserve exact precision.
- **Pagination:** Standard envelope on list endpoints:
  - Query params: `?page=1&page_size=25` (default `25`, max `100`; cursor pagination optional on `audit_logs` / `notifications`).
  - Response wrapper: `{ "count": 142, "next": "...", "previous": null, "results": [...] }`.
- **Filtering, Sorting & Search:** Explicit allowlisted query parameters (`?status=ACTIVE&department_id=<uuid>&search=oscilloscope&ordering=-created_at`). Unlisted ordering/filter keys are rejected with `400 VALIDATION_ERROR`.
- **Sparse Fieldsets (`fields`):** Deferred (`OUT OF SCOPE` for MVP `v1`) to keep OpenAPI schemas and TypeScript codegen deterministic.

### 1.3 Security, Tenancy, CSRF & Concurrency Rules
- **Authentication:** `HttpOnly; Secure; SameSite=Lax` cookies (`labops_access`, `labops_refresh`). Never expose raw JWTs in JSON bodies or `localStorage`.
- **CSRF:** Unsafe methods (`POST`, `PUT`, `PATCH`, `DELETE`) require valid `X-CSRFToken` matching `csrftoken` cookie + valid `Origin`.
- **Tenant Resolution:** Derived exclusively from server-signed `tid` claim inside `labops_access` (and bound via `SET LOCAL app.current_tenant_id`). Client headers (`X-Tenant-ID`) or `?tenant_id=` overrides are ignored completely.
- **Cross-Tenant 404 Non-Disclosure:** Accessing another tenant's UUID or `qr_identifier` always returns `404 RESOURCE_NOT_FOUND`.
- **Subscription Guard:** Any operational write when tenant is in the approved `15-day` restricted `GRACE_PERIOD` (`GOV-005` `APPROVED` `2026-11-27`) or `EXPIRED_RESTRICTED` returns `403 SUBSCRIPTION_EXPIRED`; `/auth/*`, `/billing/*` renewal/proofs, and `/organization/exports/*` remain accessible *(post-grace access/suspension policy remains `PENDING` under `GOV-005`)*.
- **Idempotency (`Idempotency-Key` header):** Mandatory on M4.5 stock/procurement `POST` mutations (`/labops/stock-transactions/`, `/labops/stock-adjustments/`, `/labops/stock-adjustments/{id}/decide/`, `/labops/purchase-records/`), M5.5 funding ledger `POST` mutations (`/researchops/funding/{id}/transactions/`), and billing/sponsorship `POST` mutations (`payment_transactions`, `billing_invoices`, `/industryops/sponsored-projects/`), with strict whitespace/control-char rejection (`400`), and supported optionally on M4.6 booking/import, M5.3–M5.7 ResearchOps, and M6.1–M6.6 IndustryOps `POST` mutations (`/labops/bookings/`, `/labops/bookings/{id}/{approve,reject,cancel,check-in,complete}/`, `/labops/assets/imports/`, `/labops/assets/imports/{id}/confirm/`, `/researchops/faculty-profiles/`, `/researchops/student-profiles/`, `/researchops/projects/`, `/researchops/projects/{id}/members/`, `/researchops/projects/{id}/guides/`, `/researchops/projects/{id}/milestones/`, `/researchops/projects/{id}/documents/`, `/researchops/projects/{id}/funding/`, `/researchops/publications/`, `/researchops/publications/{id}/verify/`, `/researchops/publications/{id}/resubmit/`, `/researchops/patents/`, `/researchops/patents/{id}/verify/`, `/researchops/patents/{id}/resubmit/`, `/researchops/projects/{id}/prototypes/`, `/industryops/companies/`, `/industryops/mous/`, `/industryops/internships/`, `/industryops/internship-applications/`, `/industryops/student-internships/`, `/industryops/visits/`, `/industryops/expert-sessions/`, `/industryops/outcomes/`). Key TTL = 24 hours scoped to `(tenant_id, endpoint, idempotency_key)` (`422 IDEMPOTENCY_KEY_MISMATCH` on payload conflict).
- **File Uploads (`documents`):** Two-step presigned S3 workflow (`upload-url` → direct S3 `PUT` → `confirm`) so large binaries never transit Gunicorn workers.

---

## 2. Authentication & Tenant Context APIs (`/api/v1/auth/`)

| Method & URL | Purpose & Rules | Auth / Perm / Scope | Request / Query | Response (`2xx`) & Errors |
|---|---|---|---|---|
| `POST /api/v1/auth/login/` | Authenticate email + password; gate MFA if enabled/mandatory; bind single tenant or prompt switch | Anonymous; CSRF exempt or initial CSRF cookie issued; Global | `{ "email", "password" }` | `200`: `{ "authenticated": true, "mfa_required": false, "active_tenant": {...}, "memberships": [...] }` OR `{ "mfa_required": true, "challenge_token": "..." }` + sets `HttpOnly` cookies. Errors: `401 INVALID_CREDENTIALS`, `403 TENANT_ACCESS_DENIED`, `429 RATE_LIMIT_EXCEEDED` |
| `POST /api/v1/auth/mfa/enroll/` | Generate TOTP secret + provisioning URI + 10 recovery codes | Auth required (including pre-workspace MFA setup gate); User-scoped | `{}` | `200`: `{ "otpauth_uri": "...", "manual_secret": "...", "recovery_codes": [...] }`. Errors: `401`, `409` (already enrolled) |
| `POST /api/v1/auth/mfa/verify/` | Complete login MFA challenge OR activate new MFA enrollment | Anonymous w/ `challenge_token` OR Auth user; Global | `{ "code": "123456", "challenge_token": "..." }` (or recovery code) | `200`: Issues full `HttpOnly` access/refresh cookies; returns user + active tenant. Errors: `401 INVALID_MFA_CODE`, `429` |
| `POST /api/v1/auth/refresh/` | Single-use refresh rotation; detects token reuse and kills entire family | `labops_refresh` cookie + CSRF; User-scoped | Empty `{}` | `200`: `{ "refreshed": true }` + rotated cookies. Errors: `401 TOKEN_EXPIRED`, `401 SESSION_REVOKED` |
| `POST /api/v1/auth/logout/` | Revoke current `user_sessions` row and clear cookies | Auth + CSRF; User-scoped | Empty `{}` | `200 OK` |
| `POST /api/v1/auth/logout-all/` | Revoke all active sessions for user across devices | Auth + CSRF; User-scoped | Empty `{}` | `200 OK` |
| `GET /api/v1/auth/me/` | Return current user, active tenant, subscription status/banner, roles, tenant permissions & platform permissions | Auth (`labops_access`); Active membership optional for platform operators | None | `200`: `{ "user": {...}, "active_tenant": {...}, "membership": {...}, "subscription": { "status", "is_write_restricted", "grace_period_days", "expires_at", "grace_ends_at" }, "roles": [...], "permissions": [...], "platform_permissions": [...] }` |
| `PATCH /api/v1/auth/me/` | Update caller's own `full_name` or `phone` (strict serializer allowlist; never role/admin fields) | Auth + CSRF; User-scoped | `{ "full_name"?, "phone"? }` | `200`: Updated user profile. Errors: `400 VALIDATION_ERROR` |
| `GET /api/v1/auth/memberships/` | Discover all `ACTIVE` institutional workspaces user belongs to | Auth; User-scoped (`auth_get_user_memberships`) | None | `200`: `{ "results": [{ "membership_id", "tenant_id", "tenant_name", "tenant_slug", "tenant_status", "membership_status" }] }` |
| `POST /api/v1/auth/switch-tenant/` | Server-verified workspace switch; validates active membership and rotates cookies with new `tid` | Auth + CSRF; User-scoped | `{ "tenant_id": "<uuid>" }` | `200`: `{ "active_tenant": {...}, "permissions": [...] }` + rotated cookies. Errors: `403 TENANT_ACCESS_DENIED`, `403 TENANT_SUSPENDED` |
| `POST /api/v1/auth/invitations/verify/` | Validate invite token before showing accept-invite form | Anonymous; `auth_lookup_invitation(hash)` | `{ "token": "..." }` | `200`: `{ "valid": true, "email", "full_name", "tenant_id", "tenant_name", "tenant_slug", "existing_account", "expires_at" }`. Errors: `400 INVITATION_EXPIRED`, `404`, `409` |
| `POST /api/v1/auth/invitations/accept/` | Accept invite, set password (if new user) or attach membership (if existing user), bind initial session | Anonymous (new) or Auth (existing) + CSRF | `{ "token", "full_name"?, "password"? }` | `200`: `{ "user": {...}, "active_tenant": {...}, "mfa_enrollment_required": true/false }` + sets cookies. Errors: `400 INVITATION_EXPIRED`, `409` |
| `POST /api/v1/auth/password-reset/request/` | Send reset email (always emits non-disclosing generic message to prevent email enumeration) | Anonymous | `{ "email" }` | `200 OK` (`{ "detail": "..." }`). Errors: `429 RATE_LIMIT_EXCEEDED` |
| `POST /api/v1/auth/password-reset/confirm/` | Verify reset token, update `password_hash`, revoke all `user_sessions` | Anonymous | `{ "token", "new_password" }` | `200 OK`. Errors: `400 VALIDATION_ERROR` |
| `GET /api/v1/auth/sessions/` & `DELETE /api/v1/auth/sessions/{id}/` | List user's active device sessions / revoke specific session | Auth (+ CSRF on `DELETE`); User-scoped | Path: `id` | `200` list / `200` revoked. Errors: `404 RESOURCE_NOT_FOUND` |

---

## 3. Platform Super Admin & Organization / Billing APIs

### 3.1 Platform Control Plane (`/api/v1/platform/`)
*Strict Gate: Requires `user.is_platform_admin == true` + verified MFA (`mfa: true` in JWT) + isolated `labops_platform_admin` DB alias + mandatory `reason` written to `platform_audit_logs`.*

| Method & URL | Purpose | Required Permission | Request / Response Summary | Errors & Rules |
|---|---|---|---|---|
| `GET / POST /api/v1/platform/tenants/` | List tenants or onboard new institution (auto-creates `"Main Campus"`, seeds 15 roles, creates `Subscription`, invites Owner) | `platform.tenants.manage` | `POST`: `{ "name", "slug", "institution_type", "legal_name", "billing_email", "plan_id"?, "owner_email", "owner_full_name", "status": "PENDING_ACTIVATION"\|"PILOT"\|"ACTIVE", "reason" }` | `201`: Tenant + subscription + owner invite created atomically; `409 DUPLICATE_RESOURCE` |
| `GET / PATCH /api/v1/platform/tenants/{id}/` | Inspect tenant metadata or suspend/reactivate/terminate (`reason` required on status changes) | `platform.tenants.manage` | `PATCH`: `{ "status"?, "reason" }` | `200`: Updated; emits `platform_audit_logs`; `404` |
| `GET / POST /api/v1/platform/plans/` & `GET / PATCH /.../plans/{id}/` | Manage configurable commercial `subscription_plans` (`includes_all_modules` fixed `true`) | `platform.subscriptions.manage` | `POST`/`PATCH`: `{ "code", "name", "base_price_paise", "default_grace_period_days", "default_limits", "is_active", "reason" }` | `200`/`201`; `400` if `includes_all_modules=false` |
| `GET / PATCH /api/v1/platform/tenants/{id}/subscription/` | Inspect or configure `subscription_entitlements`, `grace_period_days`, `custom_annual_price_paise`, or upgrade plan | `platform.subscriptions.manage` | `{ "plan_id"?, "status"?, "expires_at"?, "grace_period_days"?, "entitlements"?, "custom_annual_price_paise"?, "reason" }` | `200`: Updates Tier 2 tables + clears tenant Redis sub cache; `400` |
| `GET / POST /api/v1/platform/tenants/{id}/invoices/` | List or generate annual `billing_invoices` with configurable GST config (`subtotal_paise`, `tax_inclusive`, `gst_rate_bps`, `sac_code`, `due_date`) | `platform.billing.verify` | `POST`: `{ "subscription_id", "subtotal_paise", "tax_inclusive", "gst_rate_bps", "sac_code", "is_interstate", "due_date", "reason" }` + `Idempotency-Key` | `200` list / `201`: Immutable `ISSUED` invoice + PDF stored |
| `GET /api/v1/platform/tenants/{id}/documents/{file_id}/download-url/` | Issue short-lived (`60–300s`) download URL strictly for tenant billing invoices or payment proofs | `platform.billing.verify` | Query: `?expires_in=120` | `200`: `{ "file_record_id", "original_filename", "mime_type", "size_bytes", "download_url", "expires_in" }`; `403` for non-billing/unlinked files |
| `POST /api/v1/platform/payments/{id}/verify/` | Verify manual NEFT/RTGS/IMPS/Cheque proof → marks `Invoice=PAID`, `Subscription=ACTIVE`, `Tenant=ACTIVE` | `platform.billing.verify` | `{ "decision": "VERIFIED"\|"REJECTED", "notes", "reason" }` + `Idempotency-Key` | `200`: Atomic activation + outbox `billing.payment.verified` & `billing.subscription.activated` |
| `GET /api/v1/platform/audit-logs/` | Inspect immutable `platform_audit_logs` (`?target_tenant_id=&action=`) | `platform.audit.view` | Query filters + pagination | `200`: Paginated list |
| `GET /api/v1/platform/support-tickets/` & `GET / PATCH /.../support-tickets/{id}/` | Manage cross-tenant `support_tickets` (`WAITING_TENANT` supported) | `platform.support.manage` with dynamic fallback `platform.subscriptions.manage` (`GOV-015`) | Standard triage fields (`status`, `priority`, `assigned_platform_user_id`, `reason`) | `200`: List/Detail/Updated (`400` if assignee is not an active platform admin) |

### 3.2 Organization, Billing & Shared Workspace APIs (`/api/v1/organization/`, `/billing/`, `/documents/`, `/notifications/`)

| Method & URL | Purpose & Scope | Required Permission | Request / Response / Errors |
|---|---|---|---|
| `GET / PATCH /api/v1/organization/profile/` | Read/update current tenant legal profile, `gstin`, `billing_email`, `timezone` (`TENANT`) | `organization.profile.manage` (`V` for read, `M` for `PATCH`) | `200`: Tenant fields; `PATCH` audited in `audit_logs` |
| `GET / POST / PATCH /api/v1/organization/campuses/` | List/create/update `campuses` (enforces `max_campuses` on `POST`; blocks deactivating sole active campus) | `organization.campuses.manage` (`V` read, `M` write) | `POST`: `{ "name", "code", "address" }` → `201`; Errors: `403 QUOTA_EXCEEDED`, `409 DUPLICATE_RESOURCE` |
| `GET / POST / PATCH /api/v1/organization/departments/` | List/create/update `departments` (`CAMPUS`/`DEPARTMENT` scoped; composite FK to `campus_id`) | `organization.departments.manage` (`V` read, `M` write) | `POST`: `{ "campus_id", "name", "code", "head_membership_id"? }` → `201`; `409` duplicate code |
| `GET / POST / DELETE /api/v1/organization/invitations/` | List pending invites, invite staff (`max_staff_users` locked check), or revoke invite | `organization.users.invite` *(`organization.users.view` staged behind `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False` per `GOV-015`)* | `POST`: `{ "email", "full_name", "intended_role_ids", "primary_campus_id", "primary_department_id" }` → `201`; `403 QUOTA_EXCEEDED` |
| `GET / PATCH /api/v1/organization/memberships/` & `/{id}/` | List staff memberships, update roles/scope/status (`ACTIVE`/`SUSPENDED`/`REVOKED`; protects sole owner; bumps `permission_version`) | `organization.users.invite` / `organization.roles.manage` *(`organization.users.view` staged behind `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False` per `GOV-015`)* | `PATCH`: `{ "status"?, "scope_level"?, "scoped_campus_ids"?, "scoped_department_ids"?, "role_ids"? }` → `200`; `409` last owner |
| `GET / POST / PATCH / DELETE /api/v1/organization/roles/` | List predefined/custom roles, create/edit custom roles & `role_permissions` (blocks deleting `is_system_role=true` or active roles; blocks `platform.*`) | `organization.roles.manage` | `POST`/`PATCH`: `{ "name", "slug", "default_scope", "permission_codes": [...] }` → `201`/`200`; `403`, `409` |
| `PUT /api/v1/organization/memberships/{id}/overrides/` | Set per-membership `GRANT` / `DENY` `membership_permissions` overrides | `organization.roles.manage` | `{ "overrides": [{ "permission_code", "effect": "GRANT"\|"DENY", "reason" }] }` → `200`; bumps `permission_version` |
| `GET / POST /api/v1/organization/relationships/` | List/manage metadata-only `institution_relationships` (`ADR-007`; zero cross-tenant access) | `organization.profile.manage` | `POST`: `{ "related_institution_name", "relationship_type", "effective_from"?, "notes"? }` → `201` |
| `GET /api/v1/organization/audit-logs/` | Query immutable tenant `audit_logs` (`?action=&resource_type=&page=&page_size=`) | `organization.audit.view` | `200`: Paginated audit events |
| `GET / POST /api/v1/organization/exports/` & `/{id}/download/` | Queue/list `data_exports` (`CSV`/`PDF`/`ZIP_JSON`); **explicitly allowed during `GRACE_PERIOD` (`GOV-005`) and `EXPIRED_RESTRICTED`** | `organization.exports.manage` (`V` read) | `POST`: `{ "export_type", "export_format", "filters_applied"? }` → `202 Accepted` (`data_exports` job) |
| `GET /api/v1/billing/subscription/` | View active subscription, all 3 modules enabled, `subscription_entitlements` + live usage counts | `billing.subscription.view` | `200`: `{ "subscription": {...}, "entitlements": [...], "usage": {...} }` |
| `GET /api/v1/billing/invoices/` & `POST /api/v1/billing/invoices/{id}/payments/` | View `billing_invoices` and submit bank UTR proof (`PENDING_VERIFICATION`) | `billing.subscription.view` / `.manage` | `POST` + `Idempotency-Key`: `{ "payment_method", "amount_paise", "reference_number", "paid_on", "proof_file_id"? }` → `201` (`400` on amount/payload validation error; `409` on non-`ISSUED` invoice, unconfirmed file, or duplicate pending proof; `422` on idempotency mismatch) |
| `GET / POST /api/v1/billing/support-tickets/` | List tenant support tickets or submit new support escalation (open during `EXPIRED_RESTRICTED`) | Authenticated active workspace member (billing/profile admins see tenant-wide tickets; members see own) | `POST`: `{ "subject", "description", "priority"? }` → `201` SupportTicket |
| `POST /api/v1/documents/upload-url/`, `POST /api/v1/documents/{id}/confirm/`, `GET /api/v1/documents/{id}/download-url/` | Presigned S3 upload (checks `max_storage_bytes`, extension/MIME), confirm magic bytes, generate 60–300s signed download URL | Caller's module permission (`labops.*` / `researchops.*` / `industryops.*` / `billing.*` / `reports`) | `POST upload-url`: `{ "original_filename", "mime_type", "size_bytes", "module", "resource_type", "resource_id" }` → `201` `{ "file_record_id", "upload_url", "headers" }` |
| `GET /api/v1/notifications/`, `POST /.../read/`, `POST /.../read-all/`, `GET / PUT /api/v1/notifications/preferences/` | List in-app alerts + unread count, mark read, update per-category preferences | Authenticated active member (own notifications only) | `200` across inbox, mark-read (`Notification`), mark-all-read (`updated_count`), and preferences |

---

## 4. LabOps APIs (`/api/v1/labops/`)

All endpoints require authenticated session + tenant RLS + `SubscriptionGuard` (writes blocked during `GRACE_PERIOD` per `GOV-005` & `EXPIRED_RESTRICTED`) + `ScopeResolver` (`campus_ids` / `department_ids` / `laboratory_id`).

### 4.1 Laboratories (`P0`)

| Method & URL | Purpose | Required Permission | Params / Body / Validation | Response & Errors |
|---|---|---|---|---|
| `GET /api/v1/labops/laboratory-types/` & `POST /.../laboratory-types/` | List/create `laboratory_types` | `labops.laboratories.view` / `.manage` | `{ "name", "code", "description"? }` | `200`/`201`; `409 DUPLICATE_RESOURCE` |
| `GET /api/v1/labops/laboratories/` | List scoped `laboratories` (`?campus_id=&department_id=&status=&is_bookable=&search=`) | `labops.laboratories.view` | Paginated query | `200`: `{ "count", "results": [...] }` |
| `POST /api/v1/labops/laboratories/` | Register new laboratory (`max_laboratories` checked) | `labops.laboratories.manage` | `{ "department_id", "laboratory_type_id", "code", "name", "room_number", "capacity", "incharge_membership_id"?, "is_bookable": true, "lock_contained_assets": true }` | `201`: Auto-derives `campus_id` from `department_id`; `403 QUOTA_EXCEEDED`, `409 DUPLICATE_RESOURCE` |
| `GET / PATCH /api/v1/labops/laboratories/{id}/` | Retrieve or update laboratory details, in-charge, capacity, `status` | `labops.laboratories.view` / `.manage` | `PATCH` partial fields; `capacity >= 0` | `200`; `404 RESOURCE_NOT_FOUND` |

### 4.2 Assets, QR, Assignments, Transfers & Lifecycle (`P0`)

| Method & URL | Purpose | Required Permission | Request / Query / Validation | Response & Errors & Rules |
|---|---|---|---|---|
| `GET /api/v1/labops/asset-categories/` & `POST /.../` | List/create hierarchical `asset_categories` | `labops.assets.view` / `.create` | `{ "name", "code", "parent_id"?, "requires_calibration" }` | `200`/`201`; checks `parent_id <> id` |
| `GET /api/v1/labops/assets/` | List scoped `assets` (`?campus_id=&department_id=&laboratory_id=&category_id=&operational_status=&search=`) | `labops.assets.view` | Paginated list | `200`: Paginated assets with `qr_identifier` & current lab summary |
| `POST /api/v1/labops/assets/` | Register asset (`max_assets` non-retired quota lock excluding `DECOMMISSIONED`/`DISPOSED` per `GOV-003` `2026-12-01`; server creates 128-bit+ `qr_identifier` + `asset_status_history`) | `labops.assets.create` | `{ "laboratory_id", "category_id", "asset_code", "name", "manufacturer"?, "model_number"?, "serial_number"?, "purchase_date"?, "purchase_cost_paise"?, "warranty_expiry"?, "supplier_id"?, "condition", "is_bookable", "booking_mode"?, "specifications"? }` | `201`: Created asset (`campus_id`/`department_id` auto-derived). Errors: `403 QUOTA_EXCEEDED`, `409 DUPLICATE_RESOURCE` |
| `GET / PATCH / DELETE /api/v1/labops/assets/{id}/` | View, update metadata, or delete history-free draft mistake (`409` if any history exists!) | `.view` / `.update` / `.delete` | `DELETE` strictly validates 0 tickets/calibrations/bookings/transfers/assignments | `200` / `204`; `409 ASSET_HAS_OPERATIONAL_HISTORY`, `404` |
| `GET /api/v1/labops/assets/qr/{qr_identifier}/` & `GET /api/v1/labops/assets/{id}/qr/` | Authenticated QR lookup (`qr_identifier`) OR download printable QR PNG/SVG image (`{id}/qr/`) | `labops.assets.view` | Path: `qr_identifier` or `id` | `200`: Asset summary, calibration status, quick action flags (`can_report_maintenance`); `404` on unknown or cross-tenant QR |
| `GET / POST /api/v1/labops/assets/{id}/assignments/` | View custodian history or assign new custodian (`asset_assignments`; closes prior active assignment atomically) | `.view` / `.update` | `POST`: `{ "assignee_membership_id", "notes"? }` | `201`: New active custodian |
| `POST /api/v1/labops/assets/{id}/transfer/` | Transfer asset to another `laboratory_id` (requires permission across source & target; writes `asset_transfers`) | `labops.assets.update` | `{ "to_laboratory_id", "reason" }` (`from <> to`) | `200`: Updated asset + transfer record; emits `labops.asset.transferred` |
| `POST /api/v1/labops/assets/{id}/status/` | Transition `operational_status` (`ACTIVE`, `UNDER_MAINTENANCE`, `INACTIVE`, `DECOMMISSIONED`, `DISPOSED`; preserves retired records & recalculates `max_assets` headroom per `GOV-003`) | `labops.assets.decommission` (or `.update` for `UNDER_MAINTENANCE`/`INACTIVE`) | `{ "to_status", "to_condition"?, "reason" }` | `200`: Appends `asset_status_history`, flags impacted bookings if outage, emits `labops.asset.status_changed`; `403 QUOTA_EXCEEDED` on reactivation over cap; `409 INVALID_STATE_TRANSITION` |
| `GET /api/v1/labops/assets/{id}/history/` & `POST /.../documents/` | Combined asset timeline (`status_history`, `transfers`, `assignments`, `maintenance`, `calibration`) & attach `file_records` | `labops.assets.view` / `.update` | `POST`: `{ "file_record_id", "document_type", "title" }` | `200` / `201` |
| `GET /api/v1/labops/assets/imports/template/` & `POST /api/v1/labops/assets/imports/upload-url/` | Download formula-safe CSV/XLSX import template (`?file_format=csv\|xlsx`) or issue private presigned S3 upload URL for `.csv`/`.xlsx` workbook | `labops.assets.import` (blocked for `OWNED_ONLY`) | `GET`: `?file_format=`; `POST`: `{ "original_filename", "mime_type", "size_bytes" }` | `200` binary template (`CWE-1236`-safe) / `201` upload metadata; `415` unsupported extension/MIME |
| `GET / POST /api/v1/labops/assets/imports/`, `GET /.../imports/{id}/`, `POST /.../validate/`, `/retry/`, `/confirm/`, `GET /.../error-report/download-url/` | List/retrieve bulk import jobs, stage & validate `.csv`/`.xlsx` sheets (`max_assets` non-retired headroom per `GOV-003`), remap columns/retry, download `CWE-1236`-neutralized error CSV, and execute atomic batch commit (`run_async` Celery `imports_exports` or sync) | `labops.assets.import` (enforced on all import job endpoints, error CSV download, and `/api/v1/documents/` import source/error files; writes require `.import` & non-`OWNED_ONLY`, and async Celery tasks re-verify active user/membership, `evaluate_membership_rbac`, & scope) | `POST` create/confirm support `Idempotency-Key`; confirm `{ "skip_invalid_rows"?, "run_async"? }` | `201`/`202`/`200`: `PREVIEW_READY` / `COMPLETED` / `FAILED` (`imported_rows`, `failed_rows`, `error_report_file_id`); `403 QUOTA_EXCEEDED`, `409 DUPLICATE_RESOURCE` (atomic rollback) |

### 4.3 Maintenance, Calibration, Inventory & Suppliers (`P0`)

| Method & URL | Purpose | Required Permission | Key Request / Rules | Response & Errors |
|---|---|---|---|---|
| `GET / POST /api/v1/labops/maintenance/` | List scoped tickets (`?status=&priority=&asset_id=`) or report new fault (`OPEN`) | `GET`: `labops.assets.view` or `labops.maintenance.{create,assign,close}` (`labops.maintenance.view` staged behind `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False` per `GOV-015`); `POST`: `labops.maintenance.create` | `POST`: `{ "asset_id", "title", "description", "priority", "attachment_file_ids"? }` | `201`: Auto `MNT-YYYY-NNNN` + `outbox` `labops.maintenance.reported` |
| `GET / PATCH /api/v1/labops/maintenance/{id}/` | Inspect ticket + worklogs or update status (`IN_PROGRESS`, `WAITING_PARTS`, `RESOLVED`, `CANCELLED`) | `GET`: `labops.assets.view` or `labops.maintenance.*` (`GOV-015` `.view` staged); `PATCH`: `.assign` / `.close` / Tech `OWNED_ONLY` | `PATCH`: `{ "status", "mark_asset_under_maintenance"? }` | `200`; `409 INVALID_STATE_TRANSITION` |
| `POST /api/v1/labops/maintenance/{id}/assign/` | Assign `technician_membership_id` (`maintenance_assignments`, flips `is_current`) | `labops.maintenance.assign` | `{ "technician_membership_id", "notes"? }` | `200`: Status → `ASSIGNED` + outbox notification |
| `POST /api/v1/labops/maintenance/{id}/records/` | Log repair work (`maintenance_records`, `repair_cost_paise`, `downtime_minutes`, attachments) | `labops.maintenance.assign` or assigned `lab_technician` | `{ "work_summary", "parts_replaced"?, "repair_cost_paise", "external_vendor_name"?, "downtime_minutes", "attachment_file_ids"? }` | `201`: Immutable repair record |
| `POST /api/v1/labops/maintenance/{id}/close/` | Verify repair and transition `RESOLVED → CLOSED` (requires `>=1` repair record; optional restore asset `ACTIVE`) | `labops.maintenance.close` | `{ "restore_asset_active": true, "closing_notes"? }` | `200`: Closed + asset restored + outbox event; `400` if no repair record |
| `GET / POST /api/v1/labops/calibration-providers/` | List/register `calibration_providers` | `GET`: `labops.assets.view` or `labops.calibration.manage` (`labops.calibration.view` staged behind `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False` per `GOV-015`); `POST`: `labops.calibration.manage` | `{ "name", "accreditation_reference"?, "contact_name"?, "contact_email"?, "contact_phone"? }` | `200`/`201` |
| `GET / POST /api/v1/labops/calibration/` & `GET /.../calibration/alerts/` | List/record immutable `calibration_records` (auto-updates `is_latest` w/ row lock) and query due/overdue assets (`?days=30`) | `GET`: `labops.assets.view` or `labops.calibration.manage` (`labops.calibration.view` staged per `GOV-015`); `POST`: `labops.calibration.manage` | `POST`: `{ "asset_id", "provider_id"?, "calibrated_at", "next_due_date"?, "result", "certificate_number"?, "certificate_file_id"?, "cost_paise"? }` | `201`; `400` if `next_due_date < calibrated_at` |
| `GET / POST /api/v1/labops/inventory-categories/`, `inventory-locations/`, `consumables/` | Manage inventory taxonomy, physical stores (`inventory_locations`), and consumables (`minimum_threshold`) | `labops.inventory.view` / `labops.inventory.transact` | `consumables`: `{ "category_id", "sku", "name", "unit_of_measure", "minimum_threshold" }` | `200`/`201`; returns aggregate `current_quantity` + `is_low_stock` |
| `GET / POST /api/v1/labops/stock-transactions/` | View immutable ledger (`?consumable_id=&location_id=&transaction_type=&research_project_id=&purchase_record_id=&search=`) or post `OPENING`/`RECEIPT`/`ISSUE`/`RETURN` (optional `TRANSFER_IN`/`OUT` `P1`) | `labops.inventory.view` / `.transact` (+ `labops.suppliers.manage` when `purchase_record_id` supplied) | `POST` + **Mandatory `Idempotency-Key`**: `{ "consumable_id", "location_id", "transaction_type", "delta_quantity", "research_project_id"?, "purchase_record_id"?, "reference_note"? }` | `201`: Locks `inventory_balances` (+ `purchase_records` if linked) `FOR UPDATE`, supports multi-partial PO receipts up to `purchase.quantity`, writes `balance_after`. Errors: `400` missing `Idempotency-Key`/unsupported filter/over-receipt, `409` `INSUFFICIENT_STOCK`/PO fully received, `422` key mismatch |
| `POST /api/v1/labops/stock-adjustments/` | Submit a `PENDING` variance adjustment request | `labops.inventory.transact` or `.adjust` | `POST` + **Mandatory `Idempotency-Key`**: `{ "consumable_id", "location_id", "adjustment_quantity", "reason_code"?, "justification" }` | `201`: Creates `PENDING` adjustment. Errors: `400`/`422` |
| `POST /api/v1/labops/stock-adjustments/{id}/decide/` | Approve or reject a `PENDING` stock adjustment (`GOV-038` maker-checker) | `labops.inventory.adjust` + distinct peer member | `POST` + **Mandatory `Idempotency-Key`**: `{ "decision": "APPROVED" \| "REJECTED", "review_note"? }` | `200`: Distinct peer approves (writes ledger) or rejects (`stock_transaction_id=null`). Errors: `400` missing key, `403` self-decision or missing `.adjust`/scope, `409` non-PENDING |
| `GET / POST /api/v1/labops/purchase-records/` | View scoped purchase records (incl. `received_quantity`, `remaining_quantity`, `receipt_status`, `linked_receipt_count`, `linked_receipts`) or log consumable/asset PO | `labops.inventory.view` / `.suppliers.manage` | `POST` + **Mandatory `Idempotency-Key`**: `{ "supplier_id", "consumable_id"\|"asset_id", "location_id"?, "purchase_date", "quantity", "total_cost_paise", ... }` | `201`: Persists PO & optional atomic stock receipt. Errors: `400` missing key/unsupported filter, `409`/`422` |
| `GET / POST / PATCH / DELETE /api/v1/labops/suppliers/` & `/suppliers/{id}/` | Manage vendors and procurement contacts | `labops.inventory.view` / `labops.suppliers.manage` | Normalized case/whitespace uniqueness per tenant (`uq_suppliers_tenant_name_lower`) | `200`/`201`/`204`; `409` on duplicate name or linked purchase history |

### 4.4 Laboratory & Asset Bookings (`P0`)

| Method & URL | Purpose | Required Permission | Request / Validation | Response / Concurrency / Errors |
|---|---|---|---|---|
| `GET /api/v1/labops/bookings/` & `GET /.../bookings/{id}/` | List calendar/table bookings (`?resource_type=&laboratory_id=&asset_id=&research_project_id=&status=&from=&to=`) or retrieve booking timeline & `booking_approvals` | `labops.laboratories.view`, `labops.assets.view`, or `labops.bookings.{request,approve}` (`labops.bookings.view` staged behind `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False` per `GOV-015`) | `from`/`to` UTC range (`OWNED_ONLY` limited to requester) | `200`: Paginated bookings or detail w/ `impact_flagged` & `approvals` |
| `GET / POST /api/v1/labops/bookings/availability/` | Preview non-conflicting availability & `FOLLOW_LAB_LOCK` cross-level collisions prior to request | Same read perms as bookings list | `{ "resource_type", "laboratory_id"?, "asset_id"?, "starts_at", "ends_at", "exclude_booking_id"? }` | `200`: `{ "available", "follow_lab_lock_active", "blocking_conflict_count", "conflicts" }` |
| `POST /api/v1/labops/bookings/` | Request exclusive `LABORATORY` or `ASSET` slot (`PENDING`; supports `Idempotency-Key`) | `labops.bookings.request` | `{ "resource_type": "LABORATORY"\|"ASSET", "laboratory_id"?, "asset_id"?, "research_project_id"?, "starts_at", "ends_at", "purpose" }` | `201` (`PENDING`): Validates `resource_type` exclusivity, active bookable target, `ends_at > starts_at`; emits `labops.booking.requested`. Errors: `400 VALIDATION_ERROR` |
| `POST /api/v1/labops/bookings/{id}/approve/` | Approve `PENDING` booking (`APPROVED` + `booking_approvals` row; supports `Idempotency-Key` & `expected_updated_at`; non-`OWNED_ONLY` manager self-approval permitted unlike `GOV-038` stock adjustments) | `labops.bookings.approve` | `{ "remarks"?, "expected_updated_at"? }` | `200`: Locks Lab -> Asset -> Booking & checks approved `FOLLOW_LAB_LOCK` default (`GOV-009`, w/ `EXCLUSIVE_INDEPENDENT` override) + PostgreSQL `EXCLUDE USING gist`. Errors: `409 BOOKING_CONFLICT`, `409 INVALID_STATE_TRANSITION`, `409 CONCURRENT_MODIFICATION` |
| `POST /api/v1/labops/bookings/{id}/reject/` | Reject `PENDING` booking (`REJECTED` + `booking_approvals`; supports `Idempotency-Key`) | `labops.bookings.approve` | `{ "remarks", "expected_updated_at"? }` (remarks mandatory) | `200`: Emits `labops.booking.rejected` |
| `POST /api/v1/labops/bookings/{id}/cancel/` | Cancel `PENDING`/`APPROVED` booking before start (supports `Idempotency-Key`) | Requester (`OWNED_ONLY`) or `labops.bookings.approve` | `{ "remarks"?, "expected_updated_at"? }` | `200`: Frees exclusion range immediately + emits `labops.booking.cancelled` |
| `POST /api/v1/labops/bookings/{id}/check-in/` & `/complete/` | Transition `APPROVED → CHECKED_IN → COMPLETED` (supports `Idempotency-Key`) | `labops.bookings.approve` or requester | `{ "expected_updated_at"? }` | `200` |
| `GET /api/v1/labops/dashboard/` | LabOps module dashboard (**Phase 4 / `AC-LAB-10` per `GOV-037`:** `11` basic scoped operational summary cards per `LABOPS_SPECIFICATION.md §3.8`; **Phase 8:** full `12` KPIs per `ANALYTICS_REPORTING_SPECIFICATION.md §4.2`, trends & Redis cache) | `analytics.dashboard.view` | Query allowlist: `?campus_id=&department_id=&date_from=&date_to=&include_retired=` (`date_from <= date_to`, max span `3650` days, UTC date bounds; rejects unsupported/override params such as `?bookable_hours_per_day=` with `400 VALIDATION_ERROR` per centralized `GOV-013` setting; valid out-of-scope or foreign UUID filters return zeroed metrics `200` to prevent enumeration) | `200`: `{ "as_of_date", "filters": { "campus_id", "department_id", "date_from", "date_to", "include_retired", "scope_level", "bookable_hours_per_day", "days_in_period" }, "metrics": { "total_assets", "active_assets", "assets_under_maintenance", "open_maintenance_requests", "overdue_calibration_count", "upcoming_calibration_30d_count", "low_stock_inventory_count", "active_bookings_count", "upcoming_bookings_today_count", "pending_booking_approvals_count", "asset_utilization_percent", "bookable_asset_count", "booked_asset_hours", "bookable_hours_in_period", "maintenance_expenditure_paise" } }` (`asset_utilization_percent` uses nominal `bookable_hours_per_day` denominator without a `100%` upper cap and guards `0` denominator -> `0.00`; `ScopeResolver` + `FORCE RLS` enforced; grace-period reads allowed) |

---

## 5. ResearchOps APIs (`/api/v1/researchops/`)

All endpoints enforce authenticated tenant RLS, `SubscriptionGuard` (writes blocked during `GRACE_PERIOD` per `GOV-005` & `EXPIRED_RESTRICTED`), `ScopeResolver`, and canonical RBAC permissions (`researchops.*`). Student profiles never expose login credentials, **strictly reject `email`/`phone` inputs at API serializer level (`400 VALIDATION_ERROR`) until `GOV-024` completes**, exclude `email`/`phone` from ordinary responses, search, logs, notifications, and `AuditLog` changes (`PO-M57-03` + Gate #1), disallow `DELETE` (`PO-M57-04`), and are accessible only to authorized internal roles (`researchops.students.manage`, with project-team summaries via `researchops.projects.view` omitting contact PII).

### 5.1 Profiles, Projects, Teams & Milestones (`P0`)

| Method & URL | Purpose | Required Permission | Request / Query / Validation | Response, Concurrency & Errors |
|---|---|---|---|---|
| `GET /api/v1/researchops/faculty-profiles/` & `POST` & `GET/PATCH /{id}/` | List/create/retrieve/update `faculty_profiles` (`?campus_id=&department_id=&search=&page=&page_size=`); `faculty_member` lacking `researchops.projects.approve` may create/edit own profile only; `OWNED_ONLY` enforces `scope.campus_ids`/`scope.department_ids` | `researchops.projects.view` or `.profiles.manage` / `researchops.profiles.manage` | `POST` (optional `Idempotency-Key`): `{ "membership_id", "department_id", "campus_id"?, "designation"?, "highest_qualification"?, "research_areas"?, "orcid_id"?, "scopus_id"?, "google_scholar_url"?, "bio"? }`; `PATCH` accepts `expected_updated_at` (`405` on `PUT`/`DELETE`) | `200` paginated (`full_name`, `employee_code`) / `201` / `200` (`GET /{id}/` returns scoped projects/pubs/patents); `403` non-self `faculty_member`/out-of-scope/`OWNED_ONLY` foreign placement; `409 DUPLICATE_RESOURCE` or `CONFLICT` |
| `GET /api/v1/researchops/student-profiles/` & `GET / PATCH /{id}/` & `POST` | List/create/retrieve/update institution-managed `student_profiles` (`?campus_id=&department_id=&graduation_year=&status=&search=&page=&page_size=`; `graduation_year` `1950..2100`; `search` matches `roll_number`/`full_name`/`program` only; zero `DELETE` per `PO-M57-04`; `OWNED_ONLY` enforces `scope.campus_ids`/`scope.department_ids`) | `researchops.students.manage` | `POST` (optional `Idempotency-Key`): `{ "department_id", "campus_id"?, "roll_number", "full_name", "program"?, "current_semester"?, "graduation_year"?, "status"? }`; `PATCH` accepts `expected_updated_at`; **both serializers reject `email`/`phone` inputs (`400`) until `GOV-024` completes** | `200` paginated / `201` / `200` (**`email`/`phone` never collected, stored, or returned across responses/logs/audit/notifications per `PO-M57-03` + Gate #1**; `membership_id` always `NULL` in MVP; `GET /{id}/` includes scoped ResearchOps participation history); `400` contact fields/invalid input; `403` out-of-scope/`OWNED_ONLY` foreign placement; `405` on `PUT`/`DELETE`; `409` duplicate case-insensitive `roll_number` or stale timestamp |
| `GET /api/v1/researchops/members/` | Scoped candidate staff member picker for faculty profiles, project PIs, guides, and research teams (zero dependency on admin-only `organization.users.invite`/`organization.roles.manage`) | Any of `researchops.profiles.manage`, `.projects.create`, `.projects.update`, `.projects.approve` | Query allowlist: `?campus_id=&department_id=&search=&without_faculty_profile=&eligible_guide_only=&page=&page_size=` (`search` matches `full_name`/`employee_code` only; `ScopeResolver` ceiling `TENANT`/`CAMPUS`/`DEPARTMENT`/`OWNED_ONLY` self-only; out-of-scope filter UUIDs return empty `200`) | `200` paginated minimum projection `{ "id", "full_name", "employee_code", "primary_campus_id", "primary_department_id", "has_faculty_profile" }` ONLY (zero email/phone/roles/MFA/platform metadata); `403` lacking ResearchOps write/oversight perms |
| `GET /api/v1/researchops/projects/` | List scoped unified `research_projects` (`?project_type=FACULTY_RESEARCH\|STUDENT_PROJECT\|INNOVATION&status=&campus_id=&department_id=&guide_id=&principal_investigator_id=&search=&page=&page_size=`) | `researchops.projects.view` | Paginated (`LabOpsPagination`) + O(1) enrichment (PI & primary guide summary) | `200`: Paginated scoped projects |
| `POST /api/v1/researchops/projects/` | Create `FACULTY_RESEARCH`, `STUDENT_PROJECT`, or `INNOVATION` project (`1:1` `innovation_projects` created automatically for `INNOVATION`; when non-`DRAFT`, enforces `GOV-004` separated project quotas: `FACULTY_RESEARCH` -> `max_research_projects`, `STUDENT_PROJECT` -> `max_student_projects`, and `INNOVATION` -> separate configurable quota rule currently `PENDING` Product Owner resolution — never mapped silently to faculty/student limits) | `researchops.projects.create` | Optional `Idempotency-Key`: `{ "project_type", "department_id", "campus_id"?, "project_code", "title", "description"?, "principal_investigator_id"?, "start_date"?, "expected_end_date"?, "status"?: "DRAFT"\|"PROPOSED"\|"IN_PROGRESS", "remarks"?, "innovation"?: { "problem_statement"?, "trl_level"?, "incubation_stage"?, "target_sector"? } }` | `201`: Project + `project_status_history` + `outbox_events` (`researchops.project.created`). Errors: `403 GOVERNANCE_POLICY_PENDING` (non-`DRAFT` `INNOVATION`), `403 QUOTA_EXCEEDED`, `403 PERMISSION_DENIED` (direct `IN_PROGRESS` without `.approve`/PI), `409 DUPLICATE_RESOURCE` (case-insensitive `project_code`) |
| `GET / PATCH /api/v1/researchops/projects/{id}/` | Retrieve full scoped project workspace (`innovation_profile`, `status_history`, summary counts) or atomically edit details and/or transition `status` (`PROPOSED`/`UNDER_REVIEW`/`APPROVED`/`REJECTED` gating `researchops.projects.approve`; `DRAFT -> IN_PROGRESS` requires `.approve` or active pre-patch PI; blocks unauthorized peer PI reassignment & peer edits; locks `COMPLETED` structural fields while preserving authorized audited `outcome_summary` edits) | `researchops.projects.view` / `.update` / `.approve` | `PATCH` supports `expected_updated_at` (`title`, `description`, `principal_investigator_id`, `start_date`, `expected_end_date`, `outcome_summary`, `status`?, `remarks`?, `actual_end_date`?); writes `project_status_history`, `audit_logs` & `outbox_events` atomically; `405` on `PUT`/`DELETE` | `200`; `403` unauthorized peer PI/edit; `409 INVALID_STATE_TRANSITION` (`CANCELLED`/`REJECTED` immutable, `COMPLETED` structural fields locked) or `CONFLICT` (stale `expected_updated_at`); `403` `GOVERNANCE_POLICY_PENDING` / `QUOTA_EXCEEDED` |
| `GET / POST /api/v1/researchops/projects/{id}/members/` & `DELETE /.../members/{member_id}/` | Manage `research_project_members` (links either `membership_id` OR `student_profile_id`, never both; `?include_inactive=true` returns history) | `researchops.projects.view` / `.create`, `.update`, `.approve` | `POST` (supports optional `Idempotency-Key`): `{ "membership_id"?, "student_profile_id"?, "member_role" }` (`CHECK num_nonnulls=1`); `DELETE` marks `is_active = false` | `200` paginated / `201` / `204`; `400 VALIDATION_ERROR` if both or neither provided |
| `GET / POST /api/v1/researchops/projects/{id}/guides/` & `DELETE /.../guides/{guide_id}/` | Assign/reassign `project_guides` (`PRIMARY_GUIDE`, `CO_GUIDE`; swaps/deactivates prior `PRIMARY_GUIDE` preserving history; `?include_inactive=true`) | `researchops.projects.view` / `researchops.projects.approve` | `POST` (supports optional `Idempotency-Key`): `{ "guide_membership_id", "guide_role": "PRIMARY_GUIDE"\|"CO_GUIDE" }` | `200` paginated / `201` / `204`: Emits `researchops.project.guide_assigned` |
| `GET / POST / PATCH /api/v1/researchops/projects/{id}/milestones/` & `/{mid}/` | Manage `research_milestones` (`PENDING` → `IN_PROGRESS` → `COMPLETED` / `OVERDUE` / `CANCELLED`; `?status=&due_after=&due_before=&overdue_only=true`) | `researchops.projects.view` / `.create` (`POST`) / `.update` (`PATCH`) | `POST` (supports optional `Idempotency-Key`): `{ "title", "description"?, "due_date", "sort_order"?, "status"?: "PENDING"\|"IN_PROGRESS" }`; `PATCH` supports `expected_updated_at` & rejects unknown/spoofed fields (`completed_at`) | `200` paginated / `201` / `200`; sets `completed_at` on `COMPLETED`; `409 INVALID_STATE_TRANSITION` or stale timestamp |
| `GET / POST /api/v1/researchops/projects/{id}/documents/`, `POST /.../upload-url/`, `DELETE /.../{doc_id}/`, `GET /.../{doc_id}/download-url/` | Presign upload URL (`RESEARCHOPS`), attach confirmed `AVAILABLE` `file_records` (`project_documents`, optional `milestone_id`), unlink without deleting `FileRecord`/S3 object, or issue shared-authorized signed download URL (`?milestone_id=&document_type=&expires_in=`) | `researchops.projects.view` / `.create`, `.update`, `.approve` (`.create`/`.update` on upload-url) | `POST` (supports optional `Idempotency-Key`): `{ "file_record_id", "milestone_id"?, "document_type", "title" }` | `200` paginated / `201` / `204`; `403 DOCUMENT_QUARANTINED`, `409 DUPLICATE_RESOURCE` |

### 5.2 Funding, Publications, Patents, Prototypes & Dashboard (`P0`)

| Method & URL | Purpose | Required Permission | Key Request / Rules | Response & Errors |
|---|---|---|---|---|
| `GET / POST /api/v1/researchops/projects/{id}/funding/` | List/create `research_funding` grants (`allocated_amount_paise >= 0`, `source_type`, `sanction_reference`) with batch-computed `disbursed_paise`, `spent_paise`, `remaining_allocated_paise`, `cash_in_hand_paise` (`?status=&source_type=&page=&page_size=`) | `researchops.projects.view` (or `.funding.manage`) / `researchops.funding.manage` | `POST` (supports optional `Idempotency-Key`): `{ "funding_agency", "source_type", "sanction_reference"?, "sanctioned_date"?, "allocated_amount_paise", "currency"?: "INR", "status"?: "SANCTIONED"\|"PROPOSED" }` (strict JSON integer paise) | `200` paginated / `201`: Grant record + balances; `400` negative/non-integer amount or invalid params; `409` `CANCELLED`/`REJECTED` project |
| `GET / POST /api/v1/researchops/funding/{fid}/transactions/` | View/append immutable `funding_transactions` (`DISBURSEMENT`, `EXPENDITURE`, `REFUND` in integer `amount_paise > 0`; zero `UPDATE`/`DELETE` endpoints -> `405`; `?transaction_type=&budget_head=&date_from=&date_to=`) | `researchops.projects.view` (or `.funding.manage`) / `researchops.funding.manage` | `POST` + mandatory `Idempotency-Key`: `{ "transaction_type", "budget_head", "amount_paise", "transaction_date", "voucher_reference"?, "description"? }` (strict JSON integer paise) | `200` paginated / `201`: Immutable ledger entry + updated `grant_status`, `balance`, `warnings`; `400` missing/malformed `Idempotency-Key`, non-positive/non-integer amount, strict allocation/cash-in-hand/excess-refund validation error; `409` `PROPOSED`/`CLOSED` or `EXHAUSTED` on expenditure; `422` `IDEMPOTENCY_KEY_MISMATCH` |
| `GET / POST /api/v1/researchops/publications/`, `GET / PATCH /api/v1/researchops/publications/{id}/`, `POST /.../verify/`, `POST /.../resubmit/` | Register/list/edit `publications` + ordered `publication_authors` (`author_order`, internal/eligible-student/external XOR, `<= 1` `is_corresponding`), verify (`VERIFIED`/`REJECTED`), and controlled `REJECTED → SUBMITTED` resubmission via `/resubmit/` (`PATCH` never resets status; supports `?department_id=&research_project_id=&publication_type=&verification_status=&publication_year=&search=`) | `researchops.projects.view` (or `.publications.manage`/`.verify`) / `.publications.manage` / `.publications.verify` | `POST` (optional `Idempotency-Key`): `{ "department_id", "research_project_id"?, "title", "publication_type", "venue_name", "indexing"?, "doi"?, "publication_year", "published_date"?, "authors": [...] }` (`PATCH` accepts `expected_updated_at`; `ACTIVE`/`GRADUATED`/`ALUMNI` students allowed, `WITHDRAWN` rejected; max 1 `is_corresponding=true`; `/verify/` blocks creator + internal authors) | `200` paginated / `201` / `200`; `400` invalid author/student/year; `403` self-verify/out-of-scope; `404` cross-tenant; `409 DUPLICATE_RESOURCE` (DOI) or `INVALID_STATE_TRANSITION` (`VERIFIED` locked) or stale `expected_updated_at` |
| `GET / POST /api/v1/researchops/patents/`, `GET / PATCH /api/v1/researchops/patents/{id}/`, `POST /.../verify/`, `POST /.../resubmit/` | Register/list/edit `patents` (`application_number`, `filing_date`, `jurisdiction`, `status`, `lead_inventor_membership_id`, `document_file_id`), verify (`VERIFIED`/`REJECTED`), and controlled `REJECTED → SUBMITTED` resubmission via `/resubmit/` (`VERIFIED` locks bibliographic + `document_file_id` fields while permitting audited `status`/`patent_number`/`grant_date` prosecution updates keeping `VERIFIED`) | `researchops.projects.view` (or `.patents.manage`/`.verify`) / `.patents.manage` / `.patents.verify` | `POST` (optional `Idempotency-Key`): `{ "department_id", "research_project_id"?, "title", "application_number", "patent_number"?, "jurisdiction"?, "filing_date", "grant_date"?, "status"?, "lead_inventor_membership_id"?, "document_file_id"? }` (`PATCH` accepts `expected_updated_at`; `/verify/` blocks creator + `lead_inventor`) | `200` paginated / `201` / `200`; `403` self-verify/quarantined file; `404` cross-tenant; `409 DUPLICATE_RESOURCE` (`jurisdiction`, `application_number`) or `INVALID_STATE_TRANSITION` |
| `GET / PATCH /api/v1/researchops/projects/{id}/innovation/` | Inspect and update `1:1` `innovation_projects` TRL (`1`–`9`), `incubation_stage`, `problem_statement`, and `target_sector` on an `INNOVATION` project | `researchops.projects.view` (or `.innovation.manage`) / `researchops.innovation.manage` | `PATCH` (supports `expected_updated_at`): `{ "problem_statement"?, "trl_level"?, "incubation_stage"?, "target_sector"?, "expected_updated_at"? }` | `200`; `400` non-`INNOVATION` project / invalid TRL; `403` out-of-scope; `404` cross-tenant; `409 INVALID_STATE_TRANSITION` (`CANCELLED`/`REJECTED`) or stale `expected_updated_at` |
| `GET / POST /api/v1/researchops/projects/{id}/prototypes/` & `GET / PATCH /api/v1/researchops/projects/{id}/prototypes/{prototype_id}/` | List, register, inspect, and update `prototype_records` (`IN_BUILD`, `TESTED`, `DEMONSTRATED`, `photo_file_id`) permitted strictly under `INNOVATION` projects (`PO-M56-01`, preserving `GOV-004` restrictions) | `researchops.projects.view` (or `.innovation.manage`) / `researchops.innovation.manage` | `POST` (optional `Idempotency-Key`): `{ "name", "version_label"?, "description"?, "status"?, "demonstration_date"?, "photo_file_id"? }`; `PATCH` accepts `expected_updated_at` | `200` paginated / `201` / `200`; `400` non-`INNOVATION` project or invalid photo; `403` `DOCUMENT_QUARANTINED`/out-of-scope; `409 INVALID_STATE_TRANSITION` or stale `expected_updated_at` |
| `GET /api/v1/researchops/dashboard/` | ResearchOps module dashboard (**`11` canonical KPIs per `ANALYTICS_REPORTING_SPECIFICATION.md §4.3` + `13` presentation card splits per `RESEARCHOPS_SPECIFICATION.md §4.9` (`PO-M57-01`)**; ResearchOps-owned completed-project outcomes only — zero `industryops.collaboration_outcomes` queries (`PO-M57-02`); `GOV-015` disabled) | **Both** `analytics.dashboard.view` **AND** `researchops.projects.view` *(Gate #3)* | Query allowlist: `?campus_id=&department_id=&project_type=&date_from=&date_to=&currency=` (`currency` defaults to `INR`; rejects unknown params `400`; `date_from`/`date_to` `<= 3650` days; `date_to` without `date_from` -> `400`; valid foreign/out-of-scope UUID filter returns zeroed `200` to prevent enumeration; `<= 15` SQL queries) | `200`: `{ "as_of_date", "filters": { "campus_id", "department_id", "project_type", "date_from", "date_to", "currency", "scope_level" }, "metrics": { "total_non_draft_projects", "active_projects_count", "completed_projects_count", "project_completion_rate_percent", "projects_by_type", "overdue_milestones_count", "open_pending_milestones_count", "delayed_projects_count", "faculty_participation_count", "student_participation_count", "funding": { "currency", "allocated_amount_paise", "disbursed_paise", "spent_paise", "remaining_allocated_paise", "cash_in_hand_paise", "utilization_percent" }, "publications", "patents", "prototypes", "completed_project_outcomes_count" } }` (grace-period reads allowed; `403` if missing either required permission) |

---

## 6. IndustryOps APIs (`/api/v1/industryops/`)

Internal institutional officers manage all company, MoU, internship, visit, sponsorship, and outcome endpoints (`ADR-009`). External partner accounts and student login/self-service accounts do **not** exist in MVP.

- **RBAC Reconciliation Prerequisite (`D-02`):** Read-access notations marked `(V — Prereq D-02)` require verifying custom/non-officer read permissions against seeded `backend/apps/permissions/catalog.py` before M6.x implementation without modifying `GOV-015` (`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`) or inventing unauthorized global permissions.
- **Document & Audit Hygiene (`D-04` / `D-06` / `M6-PO-06`):** IndustryOps document attachment and download routes must authorize through dedicated `authorize_industryops_document_access` including `industryops.sponsored_projects.manage` (`D-04`). `company_contacts` supports B2B institutional contact fields only, uses soft deactivation (`is_active=false`) instead of hard deletion, consumes zero `max_companies` quota (`M6-PO-04`), and excludes/masks B2B email/phone from raw `audit_events` diffs (`SECURITY_SPECIFICATION.md §26`). Student `email`, `phone`, DOB, Aadhaar, and home address are strictly rejected/omitted across **all** IndustryOps endpoints (`M6-PO-06`; **`GOV-024` remains `PENDING SPECIALIST REVIEW`**). `full_name` and `roll_number` are recognized as minimized student personal data permitted **solely** on the read-only `GET /api/v1/industryops/students/` selector (`industryops.internships.manage`, internal officer purpose limitation, tenant+campus/dept scope, zero external/company access); all **other** IndustryOps APIs, notifications, dashboards, exports, `audit_events` diffs, and logs exclude student-identifying personal data (`student_profile_id` UUID only).

### 6.1 Companies, Contacts, Interactions & MoUs (`P0`)

| Method & URL | Purpose | Required Permission | Request / Validation / Rules | Response & Errors |
|---|---|---|---|---|
| `GET / POST / PATCH /api/v1/industryops/companies/` & `/{id}/` | Manage `companies` (**`M6-PO-04` Option A:** `PROSPECT` & `ACTIVE` count toward `max_companies` read from `subscription_entitlements`; `INACTIVE` excluded while preserving history; quota enforced on `POST` creation and `PATCH` reactivation `INACTIVE -> PROSPECT` or `ACTIVE`; capacity add-ons supported without tier upgrade; normalized tenant-scoped name uniqueness; indirect `ScopeResolver` via `owner_membership_id` [`TENANT` full, `CAMPUS`/`DEPARTMENT`/`OWNED_ONLY` fail-closed excluding unowned `NULL` owners]; `?status=&industry_sector=&owner_membership_id=&search=`) | `industryops.companies.view` / `.manage` | `POST` (optional `Idempotency-Key`): `{ "name", "industry_sector"?, "website"?, "city"?, "address"?, "status": "PROSPECT" or "ACTIVE", "owner_membership_id"? }`; `PATCH` accepts `expected_updated_at`; detail `GET /{id}/` allows only `?format=` (`400 VALIDATION_ERROR` on unsupported query params) | `200`/`201`; `403 QUOTA_EXCEEDED`; `409 DUPLICATE_RESOURCE` (`uq_companies_tenant_name_lower`) or `CONFLICT`; `GOV-003` numeric limits/pricing stay `PENDING` |
| `GET /api/v1/industryops/companies/quota/` & `GET /api/v1/industryops/members/` | Read-only safe `max_companies` capacity summary (`current_usage`, `limit_value`, `is_unlimited`, `remaining`, `is_configured`, `is_write_restricted` — zero billing pricing secrets) & scoped active institutional staff selector (`id`, `full_name`, `employee_code`, `primary_campus_id`, `primary_department_id`) for `owner_membership_id` assignment without `billing.subscription.view` or `organization.users.invite` | `industryops.companies.view` / `.manage` | `GET` only (`?search=` on `/members/`) | `200` paginated (`/members/`) / quota object (`/quota/`); `403` out-of-scope / missing permission |
| `GET / POST / PATCH /api/v1/industryops/companies/{id}/contacts/` & `/{contact_id}/` | Manage non-login B2B `company_contacts` (`is_primary` atomic switch under lock, soft deactivate `is_active=false` clearing `is_primary=false`; zero `max_companies` quota; contact email/phone masked in `audit_logs.changes` & logs) | `.companies.view` / `industryops.companies.manage` | `POST` (optional `Idempotency-Key`): `{ "full_name", "designation"?, "department"?, "email"?, "phone"?, "is_primary"?, "is_active"? }`; `PATCH` accepts `expected_updated_at` & blocks deactivating contacts referenced by `company_interactions`; detail `GET /{contact_id}/` allows only `?format=` (`400 VALIDATION_ERROR` on unsupported query params) | `201`/`200`; `409 RESOURCE_IN_USE` (`company_interactions` reference) or `DUPLICATE_RESOURCE` (`uq_company_contacts_primary`) |
| `GET / POST /api/v1/industryops/companies/{id}/interactions/` | Log chronological create-only `company_interactions` (`CALL`, `EMAIL`, `MEETING`, `CAMPUS_VISIT`, `FOLLOW_UP`; zero `PUT`/`PATCH`/`DELETE` -> `405`) | `.companies.view` / `industryops.companies.manage` | `POST` (optional `Idempotency-Key`): `{ "contact_id"?, "interaction_type", "subject", "notes"?, "occurred_at"? }`; `?interaction_type=&contact_id=&occurred_from=&occurred_to=&search=` | `201` / `200` paginated; `400` inactive contact; `404` missing/other-company contact |
| `POST /.../documents/upload-url/`, `GET / POST /api/v1/industryops/companies/{id}/documents/`, `GET /.../documents/{doc_id}/download-url/` | Presign (`upload-url/` for `company` docs), attach (`file_records` via `industry_documents`: `company_id` / `mou_id` / `sponsored_project_id`), and sign short-lived private downloads (`60`–`300s`; authorized via `authorize_industryops_document_access` per `D-04`, shared `POST /api/v1/documents/upload-url/` & `POST /api/v1/documents/{file_id}/confirm/` enforce resource-specific RBAC per `resource_type`) | `GET`: `.companies.view`; `upload-url/` (company): `.companies.manage`; attach `POST /documents/`: `.companies.manage` (company-only), `.mous.manage` (if `mou_id`), `.sponsored_projects.manage` (if `sponsored_project_id`, both checked independently if both supplied) | `{ "file_record_id", "mou_id"?, "sponsored_project_id"?, "title" }` (`upload-url/` takes `{ "original_filename", "mime_type", "size_bytes" }`; shared `/documents/upload-url/` & `/confirm/` map `company` -> `.companies.manage`, `mou` -> `.mous.manage`, `sponsored_project` -> `.sponsored_projects.manage`, `internship` -> `.internships.manage` and reject unknown `resource_type` `400`; attach validates matching S3 resource prefix) | `201`/`200`; `400 VALIDATION_ERROR`; `403` `DOCUMENT_QUARANTINED` / missing permission; `409 DUPLICATE_RESOURCE` |
| `GET / POST / PATCH /api/v1/industryops/mous/` & `/{id}/` & `GET /.../mous/expiring/` | Manage `mou_agreements` + append-only `mou_status_history` (`TenantBaseModel` `changed_at`-only matching `ProjectStatusHistory`, zero `created_at`/`updated_at`, `REVOKE UPDATE, DELETE` + trigger; **`M6-PO-01` Option B:** daily Beat sweep moves `ACTIVE -> EXPIRING_SOON` when `end_date` within 60 calendar days inclusive, emits deduplicated 60/30/7d + `EXPIRED` alerts under `INDUSTRY_MOUS`; `?days=60`) | `industryops.mous.manage` (`V — Prereq D-02`) | `POST`: `{ "company_id", "reference_number", "title", "start_date", "end_date"?, "signed_document_id"?, "status" }` (trims whitespace on `reference_number`; enforces mandatory non-blank `<= 80` chars and tenant-scoped `LOWER(BTRIM(reference_number))` uniqueness `uq_mou_tenant_ref_lower` preserving cross-tenant isolation and history) | `201`/`200`; `409 DUPLICATE_RESOURCE` (`uq_mou_tenant_ref_lower` case/whitespace collision in tenant); `400 VALIDATION_ERROR` if blank/whitespace `reference_number` or `end_date < start_date` |

### 6.2 Internships, Visits, Sponsored Projects, Expert Sessions, Outcomes & Dashboard (`P0`)

| Method & URL | Purpose | Required Permission | Request / Validation / Rules | Response & Errors |
|---|---|---|---|---|
| `GET /api/v1/industryops/students/` | Scoped institutional academic student picker for internship nominations and placement tracking (**`M6-PO-06` Option A & `D-03`:** backed by `researchops.selectors`; `roll_number` and `full_name` are personal data permitted ONLY here under internal officer purpose limitation; returns strictly the `9` documented fields `id`, `roll_number`, `full_name`, `campus_id`, `department_id`, `program`, `current_semester`, `graduation_year`, `status`; no field added without documented necessity; excludes `WITHDRAWN` by default and blocks `WITHDRAWN` nominations; `<18` blocked pending `GOV-024`; zero `email`, `phone`, DOB, Aadhaar; zero company sharing or student login) | `industryops.internships.manage` (`D-03`; seeded on `placement_officer`, `industry_relations_officer`, `TENANT`/`CAMPUS` admins; `OWNED_ONLY` denied fail closed) | Query: `?campus_id=&department_id=&graduation_year=&status=&search=` (respects `ScopeResolver`; `WITHDRAWN` blocked for nomination; `email`/`phone` never searched) | `200`: Paginated 9-field academic picker list; `403` for `OWNED_ONLY` or roles lacking `.internships.manage` |
| `GET / POST / PATCH /api/v1/industryops/internships/` & `/{id}/` | List/create/update officer-entered `internship_opportunities` (`source_channel` forced `INTERNAL_OFFICER`; **`M6-PO-02` Option A:** daily Beat sweep on `OPEN` opportunities with non-null `application_deadline` calculates `tenant_local_today` using the tenant's configured IANA `tenants.timezone` [never UTC or server local] and alerts active `placement_officer`/`industry_relations_officer` [`In-App` & `Email`, `Normal` priority, tenant isolation, department/role recipient scope, preferences & permission checks, retry/dead-letter pipeline] when `application_deadline - 3 days <= tenant_local_today <= application_deadline` [inclusive] with key `int_dl:{opportunity_id}:{application_deadline}:3d`, no auto-closure, `INDUSTRY_MOUS`, zero student personal data) | `industryops.internships.manage` (`V — Prereq D-02`) | `POST`: `{ "company_id", "mou_id"?, "department_id"?, "title", "description", "openings_count", "stipend_paise"?, "application_deadline"?, "status": "OPEN" }` | `201`/`200` |
| `GET / POST / PATCH /api/v1/industryops/internship-applications/` | Nominate `student_profiles` (`APPLIED`) and update stage (`SHORTLISTED`, `SELECTED`, `REJECTED`, `WITHDRAWN`; **`M6-PO-06` Option A:** `<18` & `WITHDRAWN` blocked; serializer rejects any `email`/`phone` fields `400`; references strictly `student_profile_id` UUID only — zero student-identifying personal data in response, audit diffs, or notification payloads pending unresolved `GOV-024`) | `industryops.internships.manage` (`V — Prereq D-02`) | `POST`: `{ "opportunity_id", "student_profile_id", "notes"? }` | `201`/`200`; `409 DUPLICATE_RESOURCE`; `400` on `<18` block / `WITHDRAWN` / forbidden contact fields |
| `GET / POST / PATCH /api/v1/industryops/student-internships/` | Track active/completed `student_internships`, `converted_to_full_time`, `certificate_file_id` (**`M6-PO-06` Option A:** returns `student_profile_id` UUID only without student contact/identifying PII; `industryops.internship.completed` omits `student_name`/`roll_number`; `<18` minor onboarding blocked pending `GOV-024`) | `industryops.internships.manage` (`V — Prereq D-02`) | `POST`: `{ "student_profile_id", "company_id", "opportunity_id"?, "application_id"?, "faculty_mentor_membership_id"?, "role_title", "start_date", "end_date"? }` | `201`/`200`; `400` if `end_date < start_date` or `<18` / PII violation |
| `GET / POST / PATCH /api/v1/industryops/visits/` | Plan/complete `faculty_industry_visits` (`participant_count >= 0`, `summary`, `status`) | `industryops.visits.manage` (`V — Prereq D-02`) | `POST`: `{ "company_id", "department_id", "lead_faculty_membership_id", "visit_date", "purpose", "participant_count", "summary"? }` | `201`/`200` |
| `GET / POST / PATCH /api/v1/industryops/sponsored-projects/` & `/{id}/` | Create/link `sponsored_projects` (**`M6-PO-05` Option A:** supply XOR of existing `research_project_id` OR `create_research_project` invoking `researchops.services.create_project_for_sponsorship` for unapproved `DRAFT` or `PROPOSED` project [`INNOVATION` restricted to `DRAFT` while `GOV-004` stays `PENDING`, with required `innovation` TRL payload]; strict positive integer `sponsorship_amount_paise > 0` in tax-exclusive paise per `GOV-006` — `0`/negatives invalid and in-kind-only deferred pending separate model; `chk_sponsored_projects_dates`; cancelling sponsorship preserves `ResearchProject`; returns `ResearchProjectSummary` when created; pre-`M6.6` confirm whether `.projects.create` vs bounded internal adapter applies) | `industryops.sponsored_projects.manage` (`V — Prereq D-02`; pre-`M6.6` resolve `researchops.projects.create` gate) | `POST` + `Idempotency-Key`: `{ "company_id", "mou_id"?, "title", "sponsorship_amount_paise", "start_date"?, "end_date"?, "research_project_id"?, "create_research_project"?: { "department_id", "project_code", "title"?, "principal_investigator_id"?, "project_type": "FACULTY_RESEARCH" or "INNOVATION", "initial_status": "DRAFT" or "PROPOSED", "innovation"?: { "problem_statement", "trl_level", "incubation_stage", "target_sector" }, "start_date"?, "expected_end_date"? } }` | `201`: Atomic creation + outbox `industryops.sponsored_project.created` + rollback on failure; `403` `GovernanceBlockerError` on quota-consuming `INNOVATION` (`GOV-004`); `409` if project already sponsored; `400 VALIDATION_ERROR` if both `research_project_id` & `create_research_project` supplied, `sponsorship_amount_paise <= 0`/non-integer, or `end_date < start_date` |
| `GET / POST / PATCH /api/v1/industryops/expert-sessions/` | Schedule/complete `expert_sessions` (`speaker_name`, `topic`, `session_date`, `attendee_count >= 0`) | `industryops.visits.manage` or `industryops.companies.manage` (`V — Prereq D-02`) | `POST`: `{ "company_id", "department_id", "speaker_name", "speaker_designation"?, "topic", "session_date", "attendee_count"?, "coordinator_membership_id" }` | `201`/`200` |
| `GET / POST /api/v1/industryops/outcomes/` | Record `collaboration_outcomes` linking `company_id` + optional `sponsored_project_id`, `mou_id`, `research_project_id`, `publication_id`, `patent_id` (`M6-PO-05` / `AC-IND-05`: tenant-scoped FK verification; unapproved `PROPOSED` academic projects flagged/distinguished in metrics) | `industryops.outcomes.manage` (`V — Prereq D-02`) | `POST`: `{ "company_id", "sponsored_project_id"?, "mou_id"?, "research_project_id"?, "publication_id"?, "patent_id"?, "outcome_type", "title", "description"?, "achieved_date" }` | `201`: Cross-module composite FKs verified; emits `industryops.outcome.recorded` |
| `GET /api/v1/industryops/dashboard/` | IndustryOps operational module dashboard (**Phase-6 `M6.7` / `M6-PO-03` Option A:** `9` canonical metrics per `ANALYTICS_REPORTING_SPECIFICATION.md §4.4` backing `11` presentation cards per `INDUSTRYOPS_SPECIFICATION.md §5.8`; live bounded PostgreSQL aggregations `<= 15` SQL queries inside `tenant_context` + indirect `ScopeResolver` traversal across visits/sessions/internships/sponsored/unlinked entities; safe `0.00%` rate division; zero student-identifying or contact PII; Unified dashboard, `/analytics/trends/`, Recharts, Redis analytics caching & exports remain Phase 8) | **Composite RBAC prerequisite (`GOV-015` disabled):** `analytics.dashboard.view` AND ANY canonical `industryops.*` permission in `catalog.py` (blocks LabOps-only roles `lab_manager`/`lab_technician`/`inventory_manager` `403`, never relies on `companies.view` alone so all `12` legitimate roles retain access, preserves `GOV-015` disabled — pre-`M6.7` locks unlinked/nullable `ScopeResolver` & filter rules) | Query: `?campus_id=&department_id=&date_from=&date_to=&industry_sector=` (validated allowlist; `date_from <= date_to` -> `400` on invalid range/UUID; foreign/out-of-scope UUID returns zeroed `200`; grace/expired read-only allowed) | `200`: Scoped KPI JSON (zero student/contact PII, `<= 15` SQL queries); `403` if missing composite RBAC |

---

## 7. Cross-Module API Behavior (Workflows A–E)

| Workflow | Owning Service per Step | Initiating API → Downstream Call | Sync vs. Async & Outbox Events | Failure, Idempotency & Isolation Rules |
|---|---|---|---|---|
| **A. Sponsored IoT Project** | `industryops` (sponsorship/outcome) → `researchops` (project/milestones) → `labops` (bookings/stock) → `analytics` (KPIs) | 1. `POST /api/v1/industryops/sponsored-projects/` invokes public `researchops.services.create_project_for_sponsorship` (unapproved `DRAFT`/`PROPOSED`; `INNOVATION` `DRAFT`-only per `GOV-004`) or links existing `research_project_id`.<br>2. `POST /api/v1/labops/bookings/` links `research_project_id`.<br>3. `POST /api/v1/labops/stock-transactions/` links `research_project_id`.<br>4. `POST /api/v1/industryops/outcomes/` links `research_project_id`/`patent_id`. | **Sync:** Atomic project creation (`M6-PO-05`), booking `EXCLUDE` lock, stock balance lock.<br>**Async (`outbox_events`):** `industryops.sponsored_project.created`, `labops.booking.approved`, `researchops.project.status_changed`, `industryops.outcome.recorded`. | If `research_projects` creation fails (`403` `GovernanceBlockerError` on quota-consuming `INNOVATION` per `GOV-004` / `403 QUOTA_EXCEEDED` / `409`), entire sponsorship rolls back atomically. Cancelling sponsorship never deletes/cancels linked `ResearchProject`. `Idempotency-Key` prevents duplicate sponsored projects; `outbox_processed_consumers` prevents duplicate emails. All FKs carry `(tenant_id, id)` + `FORCE RLS`. |
| **B. Equipment Maintenance & Booking Impact** | `labops` (QR lookup, tickets, asset status, bookings, repairs) → `notifications` | 1. `GET /api/v1/labops/assets/qr/{qr}/`<br>2. `POST /api/v1/labops/maintenance/`<br>3. `POST /.../assets/{id}/status/` (`UNDER_MAINTENANCE`)<br>4. `POST /.../maintenance/{id}/close/` | **Sync:** Ticket creation, setting `UNDER_MAINTENANCE`, flagging upcoming bookings `impact_flagged = true`.<br>**Async:** `labops.maintenance.reported`, `labops.asset.status_changed`, `labops.booking.conflict_flagged`, `labops.maintenance.closed`. | Future bookings blocked (`400`/`409`) while `UNDER_MAINTENANCE`; notification failures retry up to 5x via outbox without affecting ticket persistence; QR lookup enforces tenant + `404` non-disclosure. |
| **C. Student Innovation Project** | `researchops` (`student_profiles`, `research_projects`, `innovation_projects`, `prototype_records`) → `labops` (`bookings`) | 1. `POST /api/v1/researchops/student-profiles/`<br>2. `POST /api/v1/researchops/projects/` (`INNOVATION`)<br>3. `POST /.../bookings/` (`research_project_id`) | **Sync:** Student profiles, innovation project, guide assignment, booking approval.<br>**Async:** `researchops.project.created`, `researchops.project.guide_assigned`, `researchops.milestone.overdue`. | Students consume 0 `max_staff_users` seats. Cross-module booking check reads `researchops.selectors` only (no circular import into `labops`). |
| **D. Industry Internship** | `industryops` (`companies`, `internship_*`) reading `researchops.selectors` | 1. `GET /api/v1/industryops/students/` (`D-03`, `industryops.internships.manage` picker returning ONLY `id`, `roll_number`, `full_name`, `campus_id`, `department_id`, `program`, `current_semester`, `graduation_year`, `status`; zero `email`/`phone`/DOB/Aadhaar).<br>2. `POST /api/v1/industryops/internships/` (`M6-PO-02` daily Beat sweep: `application_deadline - 3 days <= tenant_local_today <= application_deadline` in configured IANA `tenants.timezone`, `Normal` priority `In-App`/`Email`, department/role scope, `int_dl:{opportunity_id}:{application_deadline}:3d`).<br>3. `POST /api/v1/industryops/internship-applications/` (`<18` blocked pending `GOV-024`; UUID-only elsewhere).<br>4. `POST /api/v1/industryops/student-internships/` & `/outcomes/`. | **Sync:** Opportunity, application uniqueness, internship conversion.<br>**Async:** `industryops.internship.deadline_approaching` (`INDUSTRY_MOUS`), `industryops.internship.completed` (zero `student_name`/`roll_number` per `M6-PO-06`), `industryops.outcome.recorded`. | `IndustryOps` calls public `researchops.selectors` (`D-03`, zero company sharing, zero student contact PII; student personal data limited strictly to `/students/` picker); duplicate application fails cleanly with `409 DUPLICATE_RESOURCE`; `<18` minor onboarding blocked fail-closed (`GOV-024`); tenant RLS blocks cross-college student lookup. |
| **E. Multi-Campus University vs. Affiliated Colleges** | `organizations` (`tenants`, `campuses`, `departments`, `institution_relationships`) + `analytics` | `POST /api/v1/organization/campuses/` & `/departments/` → module APIs (`?campus_id=`) → `GET /api/v1/analytics/dashboard/` | **Sync:** Campus/dept composite FK enforcement + `ScopeResolver` intersection.<br>**Async:** Cache invalidation across `labops:v1:t:{tid}:analytics:*`. | Affiliated colleges run on completely separate `tenant_id`s (`institution_relationships` metadata-only); `campus_admin` scoped strictly to `scoped_campus_ids` via ORM + `ScopeResolver`; `university_admin` sees unified tenant dashboard. |

---

## 8. API Contract Examples

### 8.1 Successful Response (`201 Created` — Asset Registration)
```json
{
  "id": "01937180-51a0-7000-8812-3f9910000001",
  "tenant_id": "01937000-0001-7000-8000-000000000001",
  "campus_id": "01937000-0002-7000-8000-000000000002",
  "department_id": "01937000-0003-7000-8000-000000000003",
  "laboratory_id": "01937000-0004-7000-8000-000000000004",
  "category_id": "01937000-0005-7000-8000-000000000005",
  "asset_code": "CSE-IOT-OSC-014",
  "name": "Digital Storage Oscilloscope 100MHz",
  "purchase_cost_paise": 4850000,
  "operational_status": "ACTIVE",
  "condition": "EXCELLENT",
  "qr_identifier": "qrv1_7fKmP9xR2wL8nV4cT1bZ9qA3",
  "is_bookable": true,
  "booking_mode": "FOLLOW_LAB_LOCK",
  "created_at": "2026-11-27T16:50:00Z"
}
```

### 8.2 Validation Failure (`400 Bad Request`)
```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "One or more input fields failed validation.",
    "status": 400,
    "request_id": "req_01937181aabb70008000112233445566",
    "timestamp": "2026-11-27T16:51:00Z",
    "details": {},
    "field_errors": {
      "next_due_date": [{ "code": "INVALID_DATE_RANGE", "message": "next_due_date must be on or after calibrated_at." }]
    }
  }
}
```

### 8.3 Permission Failure (`403 Forbidden`)
```json
{
  "error": {
    "code": "PERMISSION_DENIED",
    "message": "You do not have permission to approve inventory stock adjustments.",
    "status": 403,
    "request_id": "req_01937182ccdd70008000112233445566",
    "timestamp": "2026-11-27T16:51:15Z",
    "details": { "required_permission": "labops.inventory.adjust" },
    "field_errors": {}
  }
}
```

### 8.4 Tenant-Scope / Cross-Tenant Violation (`404 Not Found` — Non-Disclosure)
```json
{
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "The requested resource was not found.",
    "status": 404,
    "request_id": "req_01937183eeff70008000112233445566",
    "timestamp": "2026-11-27T16:51:30Z",
    "details": {},
    "field_errors": {}
  }
}
```

### 8.5 Resource Conflict (`409 Conflict` — Asset With Operational History Cannot Delete)
```json
{
  "error": {
    "code": "ASSET_HAS_OPERATIONAL_HISTORY",
    "message": "Assets with maintenance, calibration, booking, or transfer history cannot be deleted. Transition status to DECOMMISSIONED or DISPOSED instead.",
    "status": 409,
    "request_id": "req_01937184001170008000112233445566",
    "timestamp": "2026-11-27T16:52:00Z",
    "details": { "asset_id": "01937180-51a0-7000-8812-3f9910000001" },
    "field_errors": {}
  }
}
```

### 8.6 Booking Conflict (`409 Conflict` — `EXCLUDE USING gist` / `FOLLOW_LAB_LOCK` per `GOV-009`)
```json
{
  "error": {
    "code": "BOOKING_CONFLICT",
    "message": "The requested resource or its parent laboratory is already booked during 2026-11-28T09:00:00Z to 2026-11-28T11:00:00Z.",
    "status": 409,
    "request_id": "req_01937185223370008000112233445566",
    "timestamp": "2026-11-27T16:52:30Z",
    "details": {
      "resource_type": "ASSET",
      "asset_id": "01937180-51a0-7000-8812-3f9910000001",
      "conflict_source": "POSTGRES_EXCLUDE_OR_LAB_LOCK"
    },
    "field_errors": {}
  }
}
```

### 8.7 Restricted Grace / Expired Subscription Restriction (`403 Forbidden`)
```json
{
  "error": {
    "code": "SUBSCRIPTION_EXPIRED",
    "message": "Your institution's subscription is in restricted grace or expired mode. Operational writes are paused; read access, billing renewal, and data exports remain available.",
    "status": 403,
    "request_id": "req_01937186445570008000112233445566",
    "timestamp": "2026-11-27T16:53:00Z",
    "details": { "tenant_status": "GRACE_PERIOD | EXPIRED_RESTRICTED", "billing_url": "/billing", "export_url": "/organization/exports" },
    "field_errors": {}
  }
}
```

### 8.8 Idempotent Retry (`POST /api/v1/labops/stock-transactions/` with `Idempotency-Key`)
*Second identical call with `Idempotency-Key: 99a1b2c3-d4e5-4f67-8901-abcdef123456` returns the exact stored `201` payload (`X-Idempotent-Replay: true`) without deducting `inventory_balances` twice; sending a different body under that key returns `422 IDEMPOTENCY_KEY_MISMATCH`.*
```json
{
  "id": "01937187667770008000112233445566",
  "consumable_id": "01937000-0010-7000-8000-000000000010",
  "location_id": "01937000-0011-7000-8000-000000000011",
  "transaction_type": "ISSUE",
  "delta_quantity": "-5.000",
  "balance_after": "45.000",
  "research_project_id": "01937000-0020-7000-8000-000000000020",
  "created_at": "2026-11-27T16:54:00Z"
}
```

### 8.9 File Upload Metadata (`201 Created` — `POST /api/v1/documents/upload-url/`)
```json
{
  "file_record_id": "01937188889970008000112233445566",
  "upload_url": "https://s3.ap-south-1.example.com/...",
  "headers": { "Content-Type": "application/pdf" },
  "expires_in": 300,
  "s3_key": "tenants/01937000-0001-7000-8000-000000000001/labops/calibration/01937188889970008000112233445566_nabl_cert.pdf"
}
```

---

## 9. Schema Dependency Register (`PSC-01` – `PSC-09` — All `PROPOSED`)

None of the `P0` endpoints above depend on unapproved schema changes. The following future/`P1`/`P2` API enhancements remain blocked on approving the corresponding Proposed Schema Changes:

| PSC ID | Affected Feature / Endpoint Candidate | Status | Dependency Summary |
|---|---|---|---|
| `PSC-01` | `POST /api/v1/labops/laboratories/{id}/documents/` | **Proposed (`P1`)** | Requires `laboratory_documents` join table |
| `PSC-02` | Preventive maintenance ticket filter / `/labops/pm-schedules/` | **Proposed (`P1`/`P2`)** | Requires `maintenance_tickets.ticket_type` (`P1`) / `preventive_maintenance_schedules` (`P2`) |
| `PSC-03` | `POST /api/v1/researchops/milestones/{id}/submit/` & `/approve/` | **Proposed (`P1`)** | Requires `SUBMITTED_FOR_REVIEW` status + reviewer columns on `research_milestones` |
| `PSC-04` | Multi-inventor patent authorship endpoint fields | **Proposed (`P1`)** | Requires `patent_inventors` table |
| `PSC-05` | `POST /api/v1/researchops/prototypes/{id}/test-logs/` | **Proposed (`P1`)** | Requires `prototype_test_logs` table + `project_documents.prototype_id` |
| `PSC-06` | Structured eligibility/skills & post-internship feedback API fields | **Proposed (`P1`)** | Requires new columns on `internship_opportunities` & `student_internships` |
| `PSC-07` | `POST /api/v1/industryops/visits/{id}/participants/` & `/approve/` | **Proposed (`P1`)** | Requires `visit_participants` table & `faculty_industry_visits` approval columns |
| `PSC-08` | Structured `terms_summary` & expert session report/feedback fields | **Proposed (`P1`)** | Requires columns on `sponsored_projects` & `expert_sessions` |
| `PSC-09` | Explicit `TRIAL` / `PAST_DUE` subscription status filters | **Proposed (`P1`)** | Requires expanding `subscriptions.status` check constraint |

---

## 10. Proposed Permission Register (Read-Granularity & Control-Plane Additions)

Per Section 12.2 consistency rules, the `52` canonical permissions from [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md) are used above without silent modifications. The following finer-grained permissions remain **Proposed** (`GOV-015`: **`PENDING SPECIALIST REVIEW`** by Security Owner; gated behind `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False` across Phases 2–4 while runtime `GET` endpoints fall back to existing canonical view/manage keys):

| Proposed Permission Name | Owning Module | Business Reason | Roles Affected | Risk If Not Added |
|---|---|---|---|---|
| `organization.users.view` | `organizations` | Separate read-only directory/membership inspection from `organization.users.invite` mutation | `institution_owner`, `institution_admin`, `department_head`, `auditor` | Viewers would either lack directory access or require invite privileges |
| `labops.maintenance.view` | `labops` | Separate viewing maintenance queues from creating tickets (`labops.maintenance.create`) | `auditor`, `read_only_user`, all scoped lab staff | Read-only users/auditors rely on indirect `labops.assets.view` |
| `labops.calibration.view` | `labops` | Separate viewing calibration compliance from `labops.calibration.manage` | `auditor`, `read_only_user`, `faculty_member` | Read-only users rely on asset summary view instead of dedicated calibration log read |
| `labops.bookings.view` | `labops` | Allow `auditor` & `read_only_user` to inspect booking schedules without `labops.bookings.request` | `auditor`, `read_only_user`, `lab_manager` | Read-only users either cannot view calendar or gain request privileges |
| `platform.support.manage` | `platform_admin` | Isolate support ticket triage from `platform.subscriptions.manage` | `platform_super_admin` (future support staff) | Support operators require broader subscription permissions |
