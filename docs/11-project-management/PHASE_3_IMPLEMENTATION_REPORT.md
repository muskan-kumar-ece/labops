# LabOps — Phase-3 Implementation Report

**Date:** 2026-11-30  
**Scope:** Phase 3 — Shared Platform Services & Commercial Governance Foundations (`M3.1`–`M3.6` + Audit Remediation)  
**Baseline Commit (Unmodified `HEAD`):** `fae73210569ffa62a456d1ccdd1af706a9fc5f37` (`main`)  
**Master PRD SHA-256:** `E1E42ACE48537281A15A95CDB0BC2067B063673E3FC3628EFE852A2C87F0E1C1` *(Unchanged)*  
**Status:** **REMEDIATED & OFFLINE-VERIFIED — READY FOR AUTHORIZED PUSH TO REMOTE PG 16 / E2E CI**

---

## 1. Delivered Architecture & Backend Modules (`backend/`)

All Phase-3 modules respect `backend/.importlinter` layer contracts (`5 kept, 0 broken` across `158` files / `322` dependencies):

1. **M3.1 — Transactional Outbox & Worker Engine (`apps/outbox/`, `apps/integrations/`):**
   - `OutboxEvent` and `OutboxProcessedConsumer` tables with tenant FK, `FORCE ROW LEVEL SECURITY` (Tier-3 incl. composite FK & tenant trigger on `outbox_processed_consumers`), immutability rules, and `SECURITY DEFINER` `claim_outbox_batch()` (`EXECUTE` restricted strictly to `labops_platform_admin`, with lease-expiry poison-pill escalation to `DEAD_LETTER`).
   - `OutboxService.publish()` enforces active `transaction.atomic()`, handles tenant-scoped vs. global idempotency collisions via inner savepoints, keeps independent consumers isolated during delivery errors, runs exponential backoff with jitter (`10s -> 30s -> 120s -> 600s -> 1800s`), and supports `replay_outbox_dlq`.
2. **M3.2 — Private Object Storage Document Pipeline (`apps/documents/`, `apps/core/quotas.py`):**
   - Layer-0 `apps/core/quotas.py` dependency-inversion port eliminates circular imports across operational and billing apps.
   - `FileRecord` model supports explicit `platform_admin` routing alongside composite uploader FK `(tenant_id, uploaded_by_membership_id)` and Tier-3 `FORCE RLS`.
   - `validators.py` rejects dangerous extensions (`.svg`, `.exe`, `.html`, `.js`, etc. with `415`), enforces byte caps against `max_storage_bytes` (`413`/`403`), checks active-subscription write permissions + S3 ETag/size consistency under row lock on `/confirm/`, runs streaming 64 KB magic-byte + SHA-256 verification, issues 60–300s `Content-Disposition: attachment` download URLs, and normalizes `\x00`-terminated TCP `INSTREAM` ClamAV replies with transient Celery retries (`SKIPPED` recorded transparently under `GOV-019` when disabled). `cleanup_stale_pending_uploads` queries via `.unscoped_for_admin().using("platform_admin")` cleanly.
3. **M3.3 — Commercial Plans, Subscriptions & Quota Enforcement (`apps/subscriptions/`, `organizations/`, `permissions/`, `platform_admin/`):**
   - `PlatformUserPermission` (`platform_user_permissions`, `permissions/migrations/0006_platform_user_permissions.py`) + `evaluate_platform_rbac()` + `require_platform_permissions()` enforce granular `platform.*` permissions across all control-plane views.
   - `SubscriptionPlan`, `Subscription`, and `SubscriptionEntitlement` (`0002_subscriptions_constraints_and_rls.py`) enforce Tier-2 `REVOKE INSERT, UPDATE, DELETE FROM labops_app`, `FORCE RLS`, `uq_sub_active_per_tenant`, and `chk_entitlement_key` (`GOV-004` `max_student_projects` / `max_innovation_projects`).
   - `DatabaseCommercialQuotaProvider` binds `tenant_context(tenant_id)` safely inside `compute_entitlement_usage()`, synchronizes `plan_id` `default_limits` on `onboard_tenant()` and `update_tenant_subscription()`, enforces boundary-clamped Redis cache TTLs, locks `max_staff_users` (incl. reactivation and bootstrap owner exception) & `max_campuses` reactivation via `pg_advisory_xact_lock`, and runs `run_daily_subscription_sweep` with `Tenant.status` sync.
4. **M3.4 — Manual Invoicing, UTR Settlement, Idempotency & Support Triage (`apps/billing/`, `apps/platform_admin/`):**
   - `BillingInvoice`, `PaymentTransaction`, `WebhookEvent`, `SupportTicket`, and `IdempotencyRecord` (`0002_billing_constraints_rls_and_triggers.py`) enforce single-command RLS policies, `REVOKE DELETE` on `support_tickets`, `seq_billing_invoice_number` PG sequence, GST sum `CHECK`, `guard_billing_invoice_immutability` trigger (blocking finalized `PAID`/`VOID` tampering), and `PENDING_VERIFICATION` RLS insert constraint.
   - Pure-Python stdlib `%PDF-1.4` invoice rendering (`apps/billing/pdf.py`) uploaded before DB create with rollback cleanup, advisory-locked + savepoint `24h` `Idempotency-Key` enforcement (`platform_admin_db_context` + expired key cleanup), `AVAILABLE`/`CLEAN` same-tenant `proof_file_id` binding, exact invoice settlement validation + sibling rejection in `verify_payment_transaction()`, and `SupportTicketService` actively gated by `GOV-015` permission (`platform.support.manage` toggleable -> fallback `platform.subscriptions.manage`).
   - Endpoints: `/api/v1/billing/` (`subscription/`, `invoices/`, `invoices/<id>/payments/`, `support-tickets/` exempt from write locks) and `/api/v1/platform/{tenants/<id>/invoices,payments/<id>/verify,support-tickets,support-tickets/<id>}/`.
5. **M3.5 — Notifications & Data Exports (`apps/notifications/`, `apps/reports/`):**
   - `Notification` (length-safe SHA-256 `dedup_key` suffixing + atomic duplicate handling) and `NotificationPreference` (`SYSTEM_BILLING` & `SECURITY` non-mutable), `notifications_v1` handling billing, invite, security (`role_changed`), `organization.*`, `platform.*`, `auth.*`, and module events plus pre-membership contact email dispatch (`send_contact_email`).
   - `DataExport` (`0001`/`0002` `FORCE RLS`), `organization.exports.manage` + `ScopeLevel.TENANT` caller gate, `sanitize_csv_cell` (`= + - @ \t \r \n` `'prefix`, `CWE-1236`), stdlib `%PDF-1.4` & `ZIP_JSON` exit archives generated prior to DB update, S3 artifact deletion on expiration (`cleanup_expired_exports`), and `/api/v1/organization/exports/` open during `EXPIRED_RESTRICTED`.

## 2. Schema & OpenAPI Synchronization (`M3.6`)

- **Schema Scope:** Total domain models across `apps.*`: **`30` physical tables** (`15` Phase-1/2 + `1` `platform_user_permissions` + `13` canonical Phase-3 Data Dictionary tables + `api_idempotency_records`), with **`23` tables enforced under `FORCE ROW LEVEL SECURITY`** (`11` Phase-1/2 + `12` Phase-3).
- **OpenAPI v1 & TypeScript Sync:** `backend/schema/openapi-v1.yaml` re-validated cleanly (`0` warnings / `0` errors) and `frontend/lib/api/generated/v1.ts` regenerated via `openapi-typescript`.

## 3. Frontend & CI Pipeline Deliverables (`M3.6`)

- **Shared Primitives & Design Tokens (`frontend/`):** `DataTable` + `ServerPagination` (preserving pagination on empty `page > 1` + page-size selector), `ConfirmDialog`, `DateRangePicker` (`useId`), `FileUploader` (accessible `<button>` + extension MIME fallback), `NotificationBell`, `SubscriptionBanner` (`is_write_restricted` + dedicated expiry/cancelled/suspended banners), `AppShell` MFA gate suppression, and `--warning-solid` / `--destructive-solid` WCAG AA dark-mode tokens.
- **App Router Pages (`23` compiled Next.js routes):**
  - Workspace: `/billing`, `/notifications`, `/organization/exports`, plus `/organization/{audit-logs,campuses,departments,members,roles}` pagination & error hardening
  - Control Plane: `/platform/plans`, `/platform/support-tickets`, `/platform/tenants`, `/platform/tenants/[id]` (aligned to all 10 `ENTITLEMENT_KEYS`, `max_storage_bytes` GiB toggle, `addonUnlimited`, issued invoices & PDF download, and `WAITING_TENANT` triage)
- **CI Workflow (`.github/workflows/ci.yml`):** Stage 7a upgraded to populate Phase-1/2/3 data (incl. `PlatformUserPermission` `permissions/0006`), assert all `30` domain tables and `23` `FORCE RLS` policies, verify `claim_outbox_batch` `EXECUTE` & `seq_billing_invoice_number` `USAGE` grants + Tier-2 `REVOKE` privileges on `labops_app`, roll back Phase-3 -> Phase-2 on a populated database with zero leaked `_tmp_migrator_*` policies, and test full rollback-to-zero + re-apply. Stage 8 enforces `>= 85%` Phase-3 coverage, and `e2e-smoke` provisions an active subscription for Playwright E2E routes (`/(Verify & Continue|Activate MFA & Continue)/i` selector aligned).

## 4. Non-Modification & Commercial Governance Attestation

- **Git / Master PRD / Neon:** Local-only edits (`STAGED_COUNT = 0`, `HEAD = fae73210569ffa62a456d1ccdd1af706a9fc5f37`); Master PRD SHA-256 unchanged; Neon PG `18.7` untouched (`read-only`).
- **Placeholder Commercial Values Preserved:** `tax_inclusive=false`, `gst_rate_bps=0`, `sac_code=""`, `ENV_CONFIG` AV/SMTP defaults kept non-fabricated pending specialist `GOV-001`–`031` sign-offs.
