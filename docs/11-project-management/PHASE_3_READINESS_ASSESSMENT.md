# LabOps — Phase-3 Readiness Assessment

**Assessment Date:** 2026-11-29  
**Target Phase:** `PHASE-3` — **Shared Platform Services & Commercial Governance Foundations** ([IMPLEMENTATION_ROADMAP.md §3](./IMPLEMENTATION_ROADMAP.md))  
**Upstream Baseline:** Phase-2 Technically Closed (`fae73210569ffa62a456d1ccdd1af706a9fc5f37`, GitHub CI Run [`46287152110`](https://github.com/muskan-kumar-ece/labops/actions/runs/46287152110))  
**Authorization Status:** **`READINESS ASSESSMENT ONLY — IMPLEMENTATION NOT YET AUTHORIZED`** *(Awaiting Product Owner sign-off)*  
**Primary Sources:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 7`, `8`, `10–14`, `16–17`, `20`, `24`) · [MODULE_DEPENDENCIES.md](../01-architecture/MODULE_DEPENDENCIES.md) · [INTEGRATION_ARCHITECTURE.md](../01-architecture/INTEGRATION_ARCHITECTURE.md) · [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) (`§7–§8`) · [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md) · [API_SPECIFICATION.md](../05-api/API_SPECIFICATION.md) · [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md) · [NOTIFICATION_SPECIFICATION.md](../06-business/NOTIFICATION_SPECIFICATION.md) · [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md)

---

## 1. Exact Phase-3 Scope & Objectives

Per [IMPLEMENTATION_ROADMAP.md §3](./IMPLEMENTATION_ROADMAP.md), **`PHASE-3` (`Shared Platform Services & Commercial Governance Foundations`)** establishes every shared transactional, commercial, storage, async event, notification, and export primitive required before building Modules A–C (`LabOps`, `ResearchOps`, `IndustryOps`):

1. **Transactional Outbox & Celery/Redis Async Engine (`apps/outbox`, `apps/integrations`):** Persist domain events atomically with business mutations in PostgreSQL `outbox_events`, claim batches via `SECURITY DEFINER` `claim_outbox_batch()`, enforce consumer deduplication via `outbox_processed_consumers`, retry failed deliveries with backoff (`10s → 30s → 120s → 600s → 1800s`), and escalate exhausted items (`DEAD_LETTER`).
2. **Private Two-Step S3/R2 Document Pipeline (`apps/documents`):** Pre-signed upload initiation (`upload-url` checking `max_storage_bytes` + filename/extension rules), post-upload confirmation (`confirm` checking actual S3 byte size, magic bytes, SHA-256 checksum, and optional ClamAV `CLEAN`/`QUARANTINED`/`SKIPPED` tracking per `GOV-019`), and short-lived (`60–300s`) `Content-Disposition: attachment` signed download URLs (`download-url`).
3. **Config-Driven All-in-One Subscriptions, Entitlements & Quota Guards (`apps/subscriptions`):** Implement `subscription_plans`, `subscriptions`, and `subscription_entitlements` (enforcing mandatory `includes_all_modules = true`, independent add-ons `GOV-003`, separated `max_research_projects` / `max_student_projects` / `max_innovation_projects` per `GOV-004`, and `15`-day restricted-access `GRACE_PERIOD` per `GOV-005` while keeping numeric pricing/quotas/post-grace suspension DB-configurable), plus `SubscriptionGuard` (`403 SUBSCRIPTION_EXPIRED`, `403 QUOTA_EXCEEDED`) and Celery Beat renewal/expiry sweeps.
4. **Manual Institutional Billing, Payment Settlement & Support Triage (`apps/billing`, `apps/platform_admin`):** Manage tax-exclusive annual GST-configurable invoices (`billing_invoices`, immutable once `ISSUED`/`PAID`, safe `0`/`''` defaults pending CA sign-off `GOV-006`/`007`), institution NEFT/RTGS/IMPS/Cheque UTR submission and Platform Super Admin verification (`payment_transactions`), `Idempotency-Key` protection (`24h` TTL), deferred Razorpay readiness table (`webhook_events`), and `support_tickets`.
5. **In-App & Email Notification Engine (`apps/notifications`):** Build `notifications` inbox APIs + unread tracking + per-category `notification_preferences` (blocking opt-out on `SYSTEM_BILLING` & security events) and async transactional email rendering/delivery across `notifications` Celery queues.
6. **Institutional Data Exports & Shared Frontend Foundation (`apps/reports` `data_exports` + `frontend/`):** Queue/generate sanitized CSV/PDF/`ZIP_JSON` exports (`data_exports` **remaining accessible during `GRACE_PERIOD` & `EXPIRED_RESTRICTED`**), complete `(platform)/billing/`, `/notifications/`, `/organization/exports/`, `(platform-admin)/platform/{plans,tenants/[id],support-tickets}/`, grace/expiry banners, and shared `FileUploader` + paginated `DataTable` primitives (closing `DEF-P2-01`).

> **Phase-2/3 Overlap Adjustment:** `IMPLEMENTATION_ROADMAP.md` (`L150-153`) originally listed `/api/v1/organization/*` (`campuses`, `departments`, `staff invitations`) and `(platform)/organization/*` under Phase 3. Those CRUD routes and UI pages were already delivered in Phase 2 (`fae7321`). **Remaining Phase-3 work inside `organization` is strictly:** (a) wiring `max_campuses` & `max_staff_users` subscription quota guards into campus creation and staff invitations, and (b) delivering `data_exports` (`/api/v1/organization/exports/` + `/organization/exports/` UI).

---

## 2. Dependencies on Phases 0, 1 & 2 (Plus Key Existing Scaffolding)

| Upstream Dependency | Already Verified in Repository (`fae7321` / Run `46287152110`) | How Phase 3 Consumes or Completes It |
|---|---|---|
| **Core Models, Tenancy & Exceptions (`apps/core`)** | `UUID7Field`, `TenantScopedModel`, `TenantCreatedModel`, `tenant_context()`, `sql_migrations.py`, `LabOpsPagination`, `SubscriptionExpiredError` (`403`), `QuotaExceededError` (`403`), `validate_startup_env()` | Phase-3 Tier 2/3 tables inherit `TenantScopedModel` / `tier3_rls_runsql` / `composite_fk_runsql`; `SubscriptionGuard` raises existing `SubscriptionExpiredError` & `QuotaExceededError` cleanly. |
| **Object Storage & Celery Infrastructure (`apps/core`, `config/celery.py`)** | [`core/storage.py`](../../backend/apps/core/storage.py) (`ObjectStorageConfig`, `create_s3_client` supporting S3/Cloudflare R2/MinIO), [`config/celery.py`](../../backend/config/celery.py), `settings/base.py` Celery queues (`outbox`, `notifications`, `imports_exports`, `scheduled`), `DEFAULT_GRACE_PERIOD_DAYS=15`, `MAIL_*`, `MALWARE_SCAN_ENABLED` | `apps/documents` consumes `core/storage.py` (direct `boto3` forbidden outside `documents`/`core`); Celery workers/Beat register tasks on existing `outbox`, `notifications`, `imports_exports`, and `scheduled` queues. |
| **Identity, Hierarchy & RBAC (`apps/accounts`, `organizations`, `permissions`)** | `users`, `tenants`, `campuses`, `departments`, `memberships`, `invitations`, `52` active + `5` `GOV-015` staged permissions (already includes `billing.subscription.view`/`.manage`, `organization.exports.manage`, `platform.subscriptions.manage`, `platform.billing.verify`, `platform.audit.view`, staged `platform.support.manage`) | `billing`/`subscriptions`/`exports`/`support` reuse canonical RBAC codes; `platform_admin` onboarding (`POST /platform/tenants/`) upgrades to create real `subscriptions` + `subscription_entitlements` atomically (`AC-PLT-01`); `create_campus` & `create_invitation` integrate quota enforcement. |
| **Immutable Audit & Platform Control Plane (`apps/audit`, `apps/platform_admin`, `config/db_routers.py`)** | `AuditService.log_tenant_event()`, `AuditService.log_platform_event()`, `PlatformControlPlaneRouter` (`requires_platform_admin_db = True` -> `platform_admin` alias) | Phase-3 `SubscriptionPlan`, `WebhookEvent`, Tier 2 control-plane billing updates (`platform_admin_db_context()`), and outbox DLQ actions emit immutable `audit_logs` / `platform_audit_logs` entries. |
| **Acyclic DAG & `.importlinter` Boundary (`backend/.importlinter`)** | `5/5` contracts enforced: `platform_admin` -> `integrations\|analytics\|reports\|notifications` -> `labops\|industryops` -> `researchops` -> `billing` -> `subscriptions` -> `documents` -> `permissions` -> `organizations` -> `accounts` -> `outbox` -> `audit` -> `core` | **CRITICAL ARCHITECTURAL CONSTRAINT:** `apps.subscriptions` sits **above** `apps.documents`, `apps.permissions`, and `apps.organizations` in [`.importlinter`](../../backend/.importlinter#L11-L24). Therefore `organizations` (`max_campuses`), `permissions` (`max_staff_users`), and `documents` (`max_storage_bytes`) **must NOT import `apps.subscriptions` directly**. Wire quota enforcement via an abstraction/registry interface in `apps.core` implemented & registered at startup by `apps.subscriptions`, or via Layer 1+ view/guard orchestration! |

---

## 3. Required Backend Modules, Database Schema & Migrations

### 3.1 Required Backend Modules & Responsibilities

| Django App | `.importlinter` Layer | Existing State (`fae7321`) | Phase-3 Responsibilities |
|---|---|---|---|
| `apps.outbox` | Layer 0 | App stub only | `OutboxEvent`, `OutboxProcessedConsumer` models; `OutboxService.publish()` asserting `in_atomic_block`; `claim_outbox_batch()` call; `dispatch_outbox_batch` Celery task; exponential backoff retries (`10s → 30s → 120s → 600s → 1800s`); `DEAD_LETTER` transition + redacted alert; 10s Beat fallback sweep + replay admin command. |
| `apps.documents` | Layer 0 (above `permissions`) | App stub only | `FileRecord` model; two-step presigned S3 upload (`upload-url`), `confirm` (object metadata check + magic-byte validation blocking `.svg`/`.exe`/HTML + SHA-256 + optional ClamAV/`SKIPPED` status), short-lived (`60–300s`) `download-url` (`Content-Disposition: attachment`), storage byte accounting hook. |
| `apps.subscriptions` | Layer 1 (above `documents`) | App stub only | `SubscriptionPlan`, `Subscription`, `SubscriptionEntitlement` models; `SubscriptionGuard` (writes blocked during `GRACE_PERIOD` / `EXPIRED_RESTRICTED` with billing/export exemptions; reads allowed); atomic `SELECT ... FOR UPDATE` quota checker across all canonical keys (`max_campuses`, `max_staff_users`, `max_storage_bytes`, etc.); Redis sub state cache + invalidation; Beat renewal reminders (`45d/15d/7d`) & daily expiry state transitions. |
| `apps.billing` | Layer 1 (above `subscriptions`) | App stub only | `BillingInvoice`, `PaymentTransaction`, `SupportTicket`, `WebhookEvent` models; `Idempotency-Key` persistence (`24h` TTL); GST-configurable tax-exclusive invoice issuance (`0` / `''` safe placeholders pending `GOV-007`) + async PDF attachment via `documents`; manual UTR proof submission & Platform Admin atomic verification -> marks Invoice `PAID`, Subscription `ACTIVE` (`12m`), Tenant `ACTIVE`, emits `billing.payment.verified` & `billing.subscription.activated`. |
| `apps.notifications` | Layer 3 | App stub only | `Notification`, `NotificationPreference` models; `/api/v1/notifications/*` inbox + read/read-all + preferences endpoints; outbox consumer (`notifications_v1`) resolving RBAC + scope + non-mutable `SYSTEM_BILLING`/security categories + `dedup_key`; Celery `notifications` queue email delivery via Django `EMAIL_BACKEND` (`GOV-028`). |
| `apps.reports` | Layer 3 | App stub only | `DataExport` model only (full 38 KPI reporting stays Phase 8); `/api/v1/organization/exports/*`; async Celery `imports_exports` export builder (`CSV`/`PDF`/`ZIP_JSON`, incl. `FULL_TENANT_ARCHIVE` enabled during `GRACE_PERIOD` & `EXPIRED_RESTRICTED`); CSV formula neutralization (`=`, `+`, `-`, `@`, `\t`, `\r` `'prefix`); signed download via `documents`. |
| `apps.integrations` | Layer 3 | App stub only | Outbox event router/consumer registration (`consumers.py`) wiring `tenant_context(event.tenant_id)` cleanly before invoking handlers (`notifications`, future `analytics` stub), preventing circular imports across Layer 1/3. |
| `apps.organizations`, `permissions`, `platform_admin` | Layer 0 & Layer 4 | Implemented (Phase 2) | Wire `max_campuses` quota hook in `org_services.create_campus` & `max_staff_users` locked quota hook in `role_services`/`org_views` invitation flow; add `/api/v1/platform/{plans,tenants/{id}/subscription,tenants/{id}/invoices,payments/{id}/verify,support-tickets}/` and wire `POST /platform/tenants/` to persist initial `Subscription` + `SubscriptionEntitlement`s + emit `platform.tenant.onboarded` via outbox. |

### 3.2 Database Models & Reversible PostgreSQL 16 Migrations (`13` New Tables -> `28 / 81` Total)

All migrations execute strictly under `labops_migrator`, preserve expand-and-contract reversibility (passing CI Stage 7a rollback-to-zero & populated-DB rollback), and avoid `labops_app` table ownership:

| Table (`DATA_DICTIONARY.md`) | Owning App | RLS Tier | Critical PostgreSQL 16 Constraints, Indexes & Triggers |
|---|---|---|---|
| `outbox_events` (`§8.8`) | `outbox` | Tier 3 (`FORCE RLS` tenant writes; claimed via `SECURITY DEFINER` `claim_outbox_batch(p_limit INT)`) | `UNIQUE (event_type, idempotency_key)`, partial `INDEX idx_outbox_claimable (next_retry_at, created_at) WHERE processing_status IN ('PENDING','FAILED')`, `retry_count >= 0`, status `CHECK`. |
| `outbox_processed_consumers` (`§8.9`) | `outbox` | Tier 1/System | `UNIQUE (consumer_name, outbox_event_id)`, FK -> `outbox_events(id) ON DELETE CASCADE`. |
| `file_records` (`§8.5`) | `documents` | Tier 3 (`FORCE RLS`) | `UNIQUE (tenant_id, id)`, global `UNIQUE (s3_key)`, `size_bytes > 0`, `upload_status` & `scan_status` `CHECK`s, composite FK -> `memberships(tenant_id, id)`. |
| `subscription_plans` (`§7.1`) | `subscriptions` | Tier 1 (Global Catalog; writes via `labops_platform_admin`, `SELECT` by `labops_app`) | `UNIQUE (code)`, `CHECK (includes_all_modules = true)`, `CHECK (base_price_paise >= 0)`, `CHECK (default_grace_period_days >= 0)`, `CHECK (billing_interval = 'ANNUAL')`. |
| `subscriptions` (`§7.2`) | `subscriptions` | Tier 2 (`FORCE RLS` tenant `SELECT`; control-plane `ALL` via `labops_platform_admin` + controlled grace/expiry updates) | `UNIQUE (tenant_id, id)`, partial unique `uq_sub_active_per_tenant` (`WHERE status IN ('PENDING_ACTIVATION','PILOT','ACTIVE','GRACE_PERIOD')`), `CHECK (expires_at > starts_at)`, `CHECK (grace_period_days >= 0)`. |
| `subscription_entitlements` (`§7.3`) | `subscriptions` | Tier 2 (`FORCE RLS` tenant `SELECT`; `labops_platform_admin` writes) | `UNIQUE (tenant_id, subscription_id, entitlement_key)`, composite FK -> `subscriptions(tenant_id, id) ON DELETE CASCADE`, `CHECK (limit_value >= 0)`, `chk_entitlement_key` incl. `max_student_projects` & `max_innovation_projects` (`GOV-004`). |
| `billing_invoices` (`§7.4`) | `billing` | Tier 2 (`FORCE RLS` tenant `SELECT`; `labops_platform_admin` writes) | `UNIQUE (tenant_id, id)`, global `UNIQUE (invoice_number)`, `chk_invoice_total_sum` (`total_paise = subtotal + cgst + sgst + igst`), immutability trigger guarding `ISSUED`/`PAID` amounts/tax/numbers (`DATABASE_CONSTRAINTS §13`), composite FK -> `file_records(tenant_id, id)`. |
| `payment_transactions` (`§7.5`) | `billing` | Tier 2 (`FORCE RLS` tenant `SELECT` + `INSERT` `PENDING_VERIFICATION`; `labops_platform_admin` verification updates) | `CHECK (amount_paise > 0)`, composite FK -> `billing_invoices(tenant_id, id)`, status/method `CHECK`s. |
| `webhook_events` (`§7.6`) | `billing` | Tier 1 (Schema readiness only; Gateway deferred `P2`) | `UNIQUE (provider, external_event_id)`, status `CHECK`. |
| `support_tickets` (`§8.7`) | `billing` | Tier 2 (`FORCE RLS` tenant create/read; `labops_platform_admin` cross-tenant triage) | Composite FK -> `memberships(tenant_id, id)`, priority/status `CHECK`s, `(tenant_id, status, created_at DESC)` index. |
| `notifications` (`§8.1`) | `notifications` | Tier 3 (`FORCE RLS`) | Composite FK -> `memberships(tenant_id, id) ON DELETE CASCADE`, partial unread index `(tenant_id, recipient_membership_id, created_at DESC) WHERE is_read = false`, partial `UNIQUE (tenant_id, dedup_key) WHERE dedup_key IS NOT NULL`. |
| `notification_preferences` (`§8.2`) | `notifications` | Tier 3 (`FORCE RLS`) | `UNIQUE (tenant_id, membership_id, event_category)`, composite FK -> `memberships(tenant_id, id) ON DELETE CASCADE`. |
| `data_exports` (`§8.6`) | `reports` | Tier 2 (`FORCE RLS` tenant access; control-plane archival read) | Composite FKs -> `memberships(tenant_id, id)` & `file_records(tenant_id, id)`, format/status `CHECK`s. |

*(Plus additive API `idempotency_records` table or Redis+PG idempotency store supporting 24h TTL `Idempotency-Key` enforcement per `API_SPECIFICATION.md §1.3` & `§8.8`, and `GRANT SELECT/UPDATE` adjustments where `labops_platform_admin` writes Tier 2 subscription/billing/support rows alongside `PlatformControlPlaneRouter`! Note: verify `labops_platform_admin` Tier 2 `INSERT`/`UPDATE` policies carefully in `test_migrations_and_sql.py` so Stage 7a rollback + `H-05` privilege revocation stay 100% clean.)*

---

## 4. API, Permissions, Audit & Frontend Requirements

### 4.1 API Surface (`/api/v1/`)
- **Organization Exports:** `GET / POST /api/v1/organization/exports/`, `GET /api/v1/organization/exports/{id}/download/` (`organization.exports.manage`; explicitly **exempt** from `GRACE_PERIOD`/`EXPIRED_RESTRICTED` write blocks).
- **Billing & Subscriptions (Tenant):** `GET /api/v1/billing/subscription/`, `GET /api/v1/billing/invoices/`, `POST /api/v1/billing/invoices/{id}/payments/` (requires `Idempotency-Key`, creates `PENDING_VERIFICATION` proof).
- **Documents:** `POST /api/v1/documents/upload-url/`, `POST /api/v1/documents/{id}/confirm/`, `GET /api/v1/documents/{id}/download-url/`. *(Strict 3-step presigned S3 protocol returning JSON envelope errors `403 QUOTA_EXCEEDED`, `415 UNSUPPORTED_FILE_TYPE`, etc.)*
- **Notifications:** `GET /api/v1/notifications/`, `POST /api/v1/notifications/{id}/read/`, `POST /api/v1/notifications/read-all/`, `GET / PUT /api/v1/notifications/preferences/`.
- **Platform Control Plane (`/api/v1/platform/`):** `GET / POST / PATCH /api/v1/platform/plans/`, `PATCH /api/v1/platform/tenants/{id}/subscription/`, `POST /api/v1/platform/tenants/{id}/invoices/` (`Idempotency-Key`), `POST /api/v1/platform/payments/{id}/verify/` (`Idempotency-Key`), `GET / PATCH /api/v1/platform/support-tickets/`, plus completing `POST /api/v1/platform/tenants/` subscription/entitlement provisioning & `platform.tenant.onboarded` event emission.
- **Tenant Support Tickets Contract Alignment:** `DATA_DICTIONARY.md §8.7` and `US-PLT-05` describe institutional staff submitting `support_tickets` (`submitted_by_membership_id`), whereas `API_SPECIFICATION.md §3.1–3.2` only enumerated `/api/v1/platform/support-tickets/`. Prior to Phase-3 coding, PO/Tech Lead should confirm tenant submission endpoint `/api/v1/support-tickets/` (`GET / POST`, authenticated active member or org admin) in `API_SPECIFICATION.md`.
- **OpenAPI & TypeScript Codegen Sync:** Regenerate `backend/schema/openapi-v1.yaml` and `frontend/lib/api/generated/v1.ts` with `0` `--fail-on-warn` errors, resolving `DEF-P2-04` typed pagination/filter schema wrappers.

### 4.2 Permissions & Role Requirements
- **Canonical Keys Used (`permissions/catalog.py`):**
  - Tenant: `billing.subscription.view`, `billing.subscription.manage`, `organization.exports.manage`, `organization.campuses.manage`, `organization.users.invite`.
  - Platform: `platform.tenants.manage`, `platform.subscriptions.manage`, `platform.billing.verify`, `platform.audit.view`.
  - `GOV-015` Toggle Gate: `/api/v1/platform/support-tickets/` honors `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS`: requires `platform.subscriptions.manage` while toggle is `False` (per `API_SPECIFICATION.md L84`) and switches/adds `platform.support.manage` cleanly once Security Owner approves `GOV-015`.
- **Documents Authorization Rule (`API_SPECIFICATION.md L102`):** Presigned upload/confirm/download checks caller membership permissions mapped to owning `module` + `resource_type` (`billing`, `reports`, and Phase 4+ modules) without exposing unverified/cross-tenant keys.
- **Notifications Authorization Rule:** Any active tenant member (`ctx.membership`) can read/mark their own `notifications` and manage their own `notification_preferences`; cross-user `notification_id` queries return `404`.
- **Quota & State Enforcement (`SubscriptionGuard`):** `PENDING_ACTIVATION`, `GRACE_PERIOD`, and `EXPIRED_RESTRICTED` tenants permit authentication, historical reads, `/billing/*` renewal flows, and `/organization/exports/*`, while rejecting operational writes (`403 SUBSCRIPTION_EXPIRED`).

### 4.3 Audit Requirements
Every state-mutating commercial, file, export, and support action records an immutable audit event:
- `audit_logs` (Tenant): `billing.payment.submitted`, `billing.subscription.grace_entered`, `billing.subscription.expired`, `document.uploaded`, `document.quarantined`, `document.deleted`, `export.requested`, `export.completed`, `support_ticket.created`.
- `platform_audit_logs` (Platform Control Plane, mandatory non-empty `reason`): `plan.created`, `plan.updated`, `tenant.subscription_updated`, `invoice.issued`, `payment.verified`, `payment.rejected`, `support_ticket.updated`, `outbox.dlq_replayed`.
- No S3 presigned secrets, SMTP passwords, tokens, or raw exported PII leak into logs (`SensitiveDataRedactionFilter`).

### 4.4 Frontend Requirements (`frontend/`)
- **New Canonical Routes:**
  - `(platform)/billing/page.tsx` (plan status, all-3-modules active badge, dynamic entitlement usage meters, GST-itemized invoice list, bank transfer UTR proof form).
  - `(platform)/notifications/page.tsx` + topbar `NotificationBell` unread counter/drawer + 10-category preference matrix (`SYSTEM_BILLING` marked non-mutable).
  - `(platform)/organization/exports/page.tsx` (export request launcher, status polling, signed download links — explicitly enabled when `EXPIRED_RESTRICTED`).
  - `(platform-admin)/platform/plans/page.tsx`, `/platform/tenants/[id]/page.tsx` (plan/entitlement/add-on editor, invoice issuance, payment verification), `/platform/support-tickets/page.tsx` (and/or `/platform/billing/` view matching `FRONTEND_ARCHITECTURE.md §2`).
- **Global Shell & Shared Primitives:**
  - Persistent `GRACE_PERIOD` (`15`-day renewal countdown) and `EXPIRED_RESTRICTED` read-only banners in `AppShell`.
  - Shared `FileUploader` (step-by-step presigned PUT, size/extension client pre-check, scan-state indicator), `DataTable` + `ServerPagination` (resolving `DEF-P2-01` across org, platform, billing, notifications & exports views), `DateRangePicker`, `ConfirmDialog`.
  - All TanStack Query keys strictly tenant-namespaced (`tenantQueryKey`); zero optimistic mutations on invoices, payments, quotas, or exports (`GOV-033`).

---

## 5. Background Jobs, Domain Events, Testing, Acceptance & Security Risks

### 5.1 Background Jobs & Domain Events
- **Dedicated Celery Queues (`config/celery.py`):**
  - `outbox`: `dispatch_outbox_batch` (on-commit hint + 10s Beat fallback sweep via `claim_outbox_batch()`).
  - `notifications`: Async SMTP/API transactional email dispatch (`EMAIL_BACKEND`, `mail` headers w/out PII) + retry/DLQ escalation.
  - `imports_exports`: Async `data_exports` generation (`CSV`/`PDF`/`ZIP_JSON` uploaded via `documents` + checksum) and invoice PDF rendering; optional post-confirm ClamAV scan task.
  - `scheduled` (Singleton Beat): Daily subscription expiry/grace sweep (`ACTIVE -> GRACE_PERIOD`, renewal reminders at `45d/15d/7d`, and `GRACE_PERIOD -> EXPIRED_RESTRICTED` safe non-destructive transition pending `GOV-005` post-grace lock); nightly expiration/cleanup of stale `data_exports` & unconfirmed `PENDING_UPLOAD` `file_records`.
- **Phase-3 Outbox Domain Events (`NOTIFICATION_SPECIFICATION.md §3.1`):** `platform.tenant.onboarded`, `organization.invitation.sent`, `billing.invoice.issued`, `billing.payment.verified`, `billing.subscription.activated`, `billing.subscription.renewal_due`, `billing.subscription.grace_entered`, `billing.subscription.expired` (each carrying deterministic `idempotency_key` & consumer receipt in `outbox_processed_consumers`).

### 5.2 Acceptance Criteria & Testing Requirements
- **Acceptance Mapping:** `AC-PLT-01` (atomic onboarding w/ `Subscription` + `SubscriptionEntitlement`s + outbox invite email), `AC-PLT-03` (`max_staff_users` locked `403 QUOTA_EXCEEDED`), `AC-SUB-01` (`includes_all_modules = true`, `400` on module-unbundled plans), `AC-SUB-02` (manual invoice + UTR verification -> `ACTIVE`), `AC-SUB-03` (`15`-day restricted `GRACE_PERIOD`, `EXPIRED_RESTRICTED` read + billing + export access, instant renewal restore), `US-PLT-04` (presigned S3 + magic byte + storage quota), `US-PLT-05` (`support_tickets`), `US-NTF-01`/`02` (outbox rollback, duplicate dedup, 5-retry `DEAD_LETTER`, preference mute + mandatory `SYSTEM_BILLING` override), `US-SEC-01`/`02` (`.svg`/`.exe` `415`, CSV `= + - @ \t \r` escaping).
- **Mandatory PG 16 / Redis / E2E Test Suites:**
  - `>= 85%` coverage (`GOV-014`) across all 6 new Phase-3 apps (`outbox`, `documents`, `subscriptions`, `billing`, `notifications`, `reports`) + `import-linter` (`5/5` kept).
  - Real PG `16.16` RLS tests covering **all 13 new tables** (`labops_app` `FORCE RLS` + `labops_platform_admin` Tier 2 privilege isolation + `claim_outbox_batch()` ownership).
  - Multi-threaded contention tests (`ThreadPoolExecutor`) for `max_staff_users` and `max_storage_bytes` quota races (`SELECT ... FOR UPDATE`), `Idempotency-Key` duplicate/mismatch (`422`), transaction-rollback atomicity of `outbox_events`, duplicate worker delivery (`outbox_processed_consumers`), 5-retry `DEAD_LETTER` fault injection, and `freezegun` Beat sweeps (`45d/15d/7d`, `ACTIVE -> GRACE_PERIOD -> EXPIRED_RESTRICTED`).
  - CI Stage 7a rollback-to-zero & populated-DB rollback updated for all `28` domain tables.
  - Playwright E2E + Axe scans covering `/billing`, UTR submit -> Platform Admin verify -> activation banner transition, `/notifications`, `/organization/exports` (including `EXPIRED_RESTRICTED` export flow), and `FileUploader` flows across desktop + mobile Chromium.

### 5.3 Primary Security & Engineering Risks in Phase 3

| Risk | Severity | Required Mitigation During Phase-3 Build |
|---|---|---|
| **Reverse Import Violating `.importlinter`** (`organizations`/`permissions`/`documents` importing `subscriptions`) | **High** | Define an entitlement/quota port (`QuotaChecker` / `SubscriptionStateProvider`) in `apps/core`, implemented & registered by `apps/subscriptions`, keeping `architecture-layers` strictly top-down. |
| **DB Transaction Holding Long S3 / SMTP / ClamAV I/O** | **High** | Never call S3 HEAD/GET, ClamAV sockets, or SMTP inside `@transaction.atomic()`. Use short transactions for DB locks (`PENDING_UPLOAD` / `Available` swap) and dispatch S3/email/export work outside transactions via `outbox_events` & Celery workers. |
| **Stored XSS / Arbitrary Execution via Uploads & Exports** | **High** | Reject `.svg`, `.html`, `.js`, `.exe`, executables by both extension/MIME and magic-byte inspection on `confirm()`; enforce `Content-Disposition: attachment` + `BlockAllPublicAccess = True` S3 paths; escape `=`, `+`, `-`, `@`, `\t`, `\r` in all CSV/XLSX outputs (`CWE-1236`). |
| **Grace / Expiry Lockout Breaking Renewal or DPDP Exports** | **High** | Write explicit integration tests guaranteeing `/api/v1/auth/*`, `/api/v1/billing/*`, `/api/v1/organization/exports/*`, and GET reads succeed under `GRACE_PERIOD` & `EXPIRED_RESTRICTED` while operational mutations fail with `403 SUBSCRIPTION_EXPIRED`. |
| **`FORCE RLS` vs `labops_platform_admin` / Celery Worker Failures** | **High** | Keep `claim_outbox_batch()` narrowly scoped (`SECURITY DEFINER`, owned by `labops_migrator`, `SET search_path = public, pg_temp`), execute every outbox consumer strictly inside `tenant_context(event.tenant_id)` as `labops_app`, and grant explicit RLS policies for `labops_platform_admin` on Tier 2 billing/subscription/support tables. |
| **Hardcoding Unapproved Commercial or Tax Numbers** | **Medium** | Keep plans, quotas, grace days, `tax_inclusive=false`, `gst_rate_bps=0`, `sac_code=''` strictly DB/config-driven; mark CI/local dev seed plans explicitly as non-production fixtures until `GOV-001`–`007` close. |
| **Celery Broker Eviction / Beat Duplication** | **Medium** | Require `noeviction` policy checks, separate Redis `/0` cache vs `/1` broker URLs (key-prefixed under Upstash), and singleton Beat scheduling. |

---

## 6. Proposed Phase-3 Implementation Sequence & Milestones

| Milestone | Scope | Primary Deliverables | Exit Gate |
|---|---|---|---|
| **M3.1 — Transactional Outbox & Worker Engine** | `apps/outbox`, `apps/integrations`, `config/celery.py` | `outbox_events`, `outbox_processed_consumers`, `claim_outbox_batch()` migration + RLS, `OutboxService.publish()`, retry/backoff/`DEAD_LETTER`, Beat 10s sweep, replay command. | Rollback atomicity, duplicate consumer dedup, & `DEAD_LETTER` tests pass in PG `16` + Redis `7`. |
| **M3.2 — Private S3 Document Pipeline** | `apps/documents`, `core/storage.py` hooks | `file_records` migration + RLS, `upload-url`/`confirm`/`download-url` views, magic-byte & extension guard (`.svg`/`.exe` blocked), ClamAV/`SKIPPED` hook (`GOV-019`), `max_storage_bytes` tracker. | S3/MinIO mock + spoofed `.exe` `415` + cross-tenant `404` + `download-url` attachment headers pass. |
| **M3.3 — Subscriptions, Quotas & `SubscriptionGuard`** | `apps/subscriptions`, `apps/core` port, `organizations`/`permissions`/`documents` quota wiring | `subscription_plans`, `subscriptions`, `subscription_entitlements` migrations + RLS, `SubscriptionGuard`, locked quota checks (`max_campuses`, `max_staff_users`, `max_storage_bytes`, `GOV-004` keys), Beat expiry/reminder sweeps, `POST /platform/tenants/` subscription atomicity (`AC-PLT-01`). | `import-linter` `5/5`, `AC-SUB-01`, `AC-SUB-03` (`15d` grace + expiry), `ThreadPoolExecutor` quota race tests pass. |
| **M3.4 — Manual Billing, Invoicing & Support Triage** | `apps/billing`, `apps/platform_admin` | `billing_invoices`, `payment_transactions`, `webhook_events`, `support_tickets` migrations + RLS, `Idempotency-Key` store, issued-invoice immutability trigger, invoice PDF generator, UTR submission & Platform Admin payment verification (`AC-SUB-02`), tenant/platform support ticket views. | `AC-SUB-02` atomic activation, immutable invoice trigger, & `Idempotency-Key` `422` replay tests pass on PG `16`. |
| **M3.5 — Notifications & Data Exports** | `apps/notifications`, `apps/reports` | `notifications`, `notification_preferences`, `data_exports` migrations + RLS, inbox + preference APIs (non-mutable `SYSTEM_BILLING`), email queue consumer + `dedup_key` sweeps, async CSV/PDF/`ZIP_JSON` export generator (`EXPIRED_RESTRICTED` accessible, CSV escaping). | `dedup_key`, preference override, `EXPIRED_RESTRICTED` archive download, & formula neutralization tests pass. |
| **M3.6 — Phase-3 UI, OpenAPI Sync, Full CI & Audit** | `frontend/`, `backend/schema/`, `.github/workflows/ci.yml` | Shared `FileUploader`, `DataTable`+`ServerPagination` (`DEF-P2-01`), `NotificationBell`, grace/expiry banners, `(platform)` Billing/Notifications/Exports + `(platform-admin)` Plans/Tenant Subscription/Support UIs, `openapi-v1.yaml`/`v1.ts` sync (`DEF-P2-04`), Stage 7a `28`-table rollback, Playwright E2E + Axe, Phase-3 Security Audit. | All CI jobs green on PG `16` + Redis `7`, `>= 85%` coverage, zero `P0`/High defects, Phase-3 Closure Review. |

---

## 7. Complete Register of Unresolved Governance Decisions & External Dependencies

No pending governance or specialist decision may be silently resolved during Phase 3 (`GOVERNANCE_DECISION_REGISTER.md` Guardrails).

### 7.1 Items Directly Shaping Phase-3 Configurability (Code Stays Config/DB-Driven)
- **`GOV-001`–`GOV-005` (`APPROVED` Framework / `PENDING` Sub-Decisions, PO):** Tier model & `15`-day restricted grace are approved; **actual annual tier prices, independent add-on unit rates, all numerical quota limits, `max_companies` & `max_assets` counting filters, `max_student_profiles` rule, final `INNOVATION` project quota handling, and post-grace lockout/suspension policy** remain **`PENDING`**. Phase 3 implements config-driven DB tables and safe non-destructive `EXPIRED_RESTRICTED` fallback behavior with non-commercial dev/CI test fixtures only.
- **`GOV-006`–`GOV-007` (`PENDING SPECIALIST REVIEW`, Chartered Accountant):** PO approved `tax_exclusive = false` display (`GOV-006`), while **CA verification of tax exclusivity, statutory `gst_rate_bps`, `sac_code`, and intra/inter-state split** remains open (`0` / `''` safe placeholders enforced).
- **`GOV-015` (`PENDING SPECIALIST REVIEW`, Security Owner):** **`platform.support.manage`** and the `4` module `.view` keys stay gated behind `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False` (`/api/v1/platform/support-tickets/` enforces `platform.subscriptions.manage` cleanly until approved).
- **`GOV-018`–`GOV-019` (`PENDING SPECIALIST REVIEW`, Security Owner):** Rate limits (`20/min` presign/import, `300/min` API, NAT rules) and **ClamAV enforcement policy (`CLEAN` mandatory vs `SKIPPED` early-pilot deferral)** must stay toggleable via `MALWARE_SCAN_ENABLED`.
- **`GOV-028` (`PENDING`, Infra/Legal):** Provider-neutral Django `EMAIL_BACKEND` (`EMAIL_*`) used in Phase 3; paid vendor + `GOV-023` DPA awaits selection prior to Phase 9/10.

### 7.2 Items Blocking Phase 9 / Phase 10 Production & Commercial Launch (Preserved Open)
- **Security Owner (`GOV-016`, `GOV-017`):** `15m` Access / `7d` Refresh JWT TTL caps & any stricter Super Admin ceiling (`PRC-05-01`).
- **CA + Legal Counsel (`GOV-008`):** Statutory financial invoice/transaction retention duration (`8 years` `PROPOSED — VALIDATION REQUIRED`).
- **Indian Legal Counsel (`GOV-012`, `GOV-020`–`GOV-025`):** Brand `LabOps` trademark/domain clearance (`PRC-01-04`), DPDP Privacy Policy, Institutional Terms of Service, B2B DPA, executed vendor DPAs & Subprocessor Register, `<18` minor student consent warranty/attestation clauses, and statutory DPDP breach-notification SLAs (`PRC-06-03`).
- **Product Owner / Performance (`GOV-013`):** Latency thresholds (`PERFORMANCE_REQUIREMENTS.md §2`) and `8h/day` bookable open hours (`PRC-14-01`) pending Phase 9 `k6` & pilot validation.
- **Infrastructure / SRE (`GOV-026`, `GOV-027`, `GOV-029`, `GOV-030`, `GOV-031`):** Concrete India-region cloud vendor/zone (`PRC-17-01`), commercial Sentry/APM plan + DPA, verified RPO (`<= 5–15m`) / RTO (`<= 2–4h`) SLA targets (`PRC-19-01` via Phase 9 DR drills), and snapshot archival retention alignment.
- **Checklist Summary:** `8` `BLOCKED` specialist/vendor items in [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-01-04`, `PRC-05-01`, `PRC-06-02`, `PRC-06-03`, `PRC-14-01`, `PRC-16-01`, `PRC-17-01`, `PRC-19-01`) remain explicitly unresolved.

---

## 8. Readiness Verdict & Handoff Recommendation

**Readiness Verdict:** **LabOps is technically `READY FOR PHASE-3 AUTHORIZATION`** on top of verified Phase-2 closure commit `fae73210569ffa62a456d1ccdd1af706a9fc5f37` (`Run 46287152110`), subject to:
1. Product Owner formal sign-off on Phase-2 Closure and explicit authorization to begin **Phase-3** (`M3.1`–`M3.6`).
2. Confirming tenant `/api/v1/support-tickets/` API visibility (`DATA_DICTIONARY.md §8.7` vs `API_SPECIFICATION.md §3.1`) prior to `M3.4`.
3. Maintaining strict non-waiver of all `PENDING` and `PENDING SPECIALIST REVIEW` governance items listed in Section 7.
