# LabOps — Phase-3 Independent Adversarial Audit Report

**Audit Date:** 2026-11-30  
**Repository:** `c:\workflow\procamp`  
**Audit Scope:** Independent, read-only adversarial verification of Phase-3 (`M3.1`–`M3.6`) local uncommitted changes before any Git staging, commit, push, or CI execution.  
**Baseline Commit (`HEAD`):** `fae73210569ffa62a456d1ccdd1af706a9fc5f37` (`main`)  
**Master PRD SHA-256 (`docs/labops-master-prd-architecture.md`):** `E1E42ACE48537281A15A95CDB0BC2067B063673E3FC3628EFE852A2C87F0E1C1` *(Unchanged)*  
**Final Verdict:** **`HOLD`**

---

## Executive Summary

An independent code, schema, security, business-logic, frontend, and CI readiness audit of LabOps Phase 3 (`outbox`, `integrations`, `documents`, `subscriptions`, `billing`, `notifications`, `reports`, `platform_admin`, `permissions`/`organizations` hooks, `frontend/`, `schema/openapi-v1.yaml`, `.github/workflows/ci.yml`, and docs) uncovered **9 Critical**, **11 High**, **8 Medium**, and **5 Low** findings.

While modular monolith boundaries (`.importlinter` `5/5` contracts), offline unit suites (`140 passed` offline backend; `27/27` Vitest), static type/lint gates, and baseline RLS scaffolding are well structured, **Phase 3 cannot be committed, pushed, or signed off in its current state**:

1. **PostgreSQL 16 Migration Blocker (`P3-AUDIT-C01`):** `billing/migrations/0002_billing_constraints_rls_and_triggers.py` passes `for_actions="SELECT, INSERT, UPDATE"` to `tier3_rls_runsql()`, generating invalid PostgreSQL `CREATE POLICY ... FOR SELECT, INSERT, UPDATE` grammar that will abort `python manage.py migrate --noinput` in CI Stages 7a, 8, and `e2e-smoke`.
2. **Guaranteed HTTP 500 Control-Plane & Cross-DB Alias Failures (`P3-AUDIT-C02`, `C03`, `C04`, `C05`):** Mocked unit tests masked live runtime failures across `PlatformTenantInvoiceListCreateView.post()`, `PlatformPaymentVerifyView.post()`, `PlatformTenantSubscriptionView.get()/patch()`, `PlatformPlanDetailView.patch()`, `issue_tenant_invoice()` PDF persistence (`FileRecord` `FORCE RLS` rejection + leaked S3 files), `cleanup_stale_pending_uploads()`, and `cleanup_expired_exports()` (`TenantContextMissingError` / `TransactionManagementError`).
3. **Authorization & Privilege Escalation Gaps (`P3-AUDIT-C06`, `H09`, `M01`):** Control-plane views lack granular `platform.*` RBAC enforcement (rendering `GOV-015` `resolve_support_triage_permission_code()` an informational response header only); `DataExportListCreateView` / `DataExportDownloadView` allow non-export roles (`analytics.reports.export`) and `campus_admin` to retrieve tenant-wide DPDP/audit archives without `ScopeResolver`; and `claim_outbox_batch()` `SECURITY DEFINER` grants `EXECUTE` to `labops_app`.
4. **Financial, Quota, AV & Pipeline Logic Defects (`P3-AUDIT-C07`, `C08`, `H02`–`H08`):** Unbounded `verify_payment_transaction()` allows double-extension (`+730d`), `PAID`/`VOID` settlement, and `1`-paisa proof activation; `execute_idempotent_operation()` aborts PostgreSQL transactions on duplicate-key races and permanently breaks after 24h TTL on tenant routes; `scan_stream_with_clamav()` fails `.endswith("OK")` on NUL-terminated `clamd` replies (`"stream: OK\x00"`); `notifications_v1` omits `organization.*`/`platform.*`/`auth.*`/`security.*` consumers; and `update_tenant_subscription()` / `onboard_tenant()` never sync `plan_id` `default_limits` onto `SubscriptionEntitlement` rows.
5. **Frontend Contract Mismatches & Broken PG 16 / E2E Tests (`P3-AUDIT-C09`, `H10`, `H11`):** Platform Plan and Tenant Quota UIs hardcode invalid `EntitlementKey` slugs (`max_labs`, `max_users`, `max_storage_gb` -> guaranteed 400s); `phase3.ts` drifts across `NotificationCategory`, `RenewalStatus`, `SupportTicketStatus`, and `InvoiceStatus`; `PermissionGate` renders blank screens on `/billing` and `/organization/exports` for legitimate secondary permissions; 4 of 5 Phase-3 `@postgres_rls` files fail immediately (`InstitutionType.UNIVERSITY_INSTITUTE`, disallowed `EXPIRED_RESTRICTED` onboard status, `plan_id` quota setup); and the Playwright Phase-3 spec targets a non-existent MFA button label.

---

## Independent Verification Scope & Honest Runtime Boundaries

The following **read-only** local checks ran during this audit against the unmodified working tree:

| Check | Command (Read-Only) | Observed Result |
|---|---|---|
| Backend formatting | `ruff format --check .` | Passed (`198 files already formatted`) |
| Backend lint | `ruff check .` | Passed (`All checks passed!`) |
| Static typing | `mypy config apps` | Passed (`Success: no issues found in 168 source files`) |
| Layer DAG boundaries | `lint-imports` | Passed (`Contracts: 5 kept, 0 broken`, `155` files, `306` deps) |
| Static security scan | `bandit -r config apps -c pyproject.toml` | Passed (`0` issues across `22,583` LoC) |
| Migration drift | `python manage.py makemigrations --check --dry-run` | Passed (`No changes detected`) |
| Django system & OpenAPI v1 | `manage.py check` & `manage.py spectacular --validate --fail-on-warn` | Exited `0` (writes OpenAPI schema with 0 errors/warnings; semantic mismatches remain — see `M08`) |
| Backend offline unit tests | `pytest -m "not postgres_rls and not cloud_live" -ra` | **`140 passed, 17 deselected`** (`11` `postgres_rls`, `6` `cloud_live`) — relies heavily on mocked DB managers/services |
| PG 16 test collection | `pytest -m postgres_rls --collect-only -q` | `11` tests collected (`8` files) — **NOT executed locally** (no local PostgreSQL 16) |
| Frontend lint & types | `npm run lint` & `npm run typecheck` | Passed (`eslint .` 0 errors; `next typegen && tsc --noEmit` 0 errors) |
| Frontend Vitest | `npm test` | **`5` files, `27 passed`** (mocked `fetch`) |
| Master PRD integrity | `Get-FileHash -Algorithm SHA256 docs/labops-master-prd-architecture.md` | `E1E42ACE48537281A15A95CDB0BC2067B063673E3FC3628EFE852A2C87F0E1C1` |

> [!IMPORTANT]
> **Runtime Execution Boundary:** Real PostgreSQL 16 migrations/triggers/RLS tests (`11` `@pytest.mark.postgres_rls` tests), Redis `7` runtime operations, ClamAV TCP scanning, S3/R2 I/O, Celery Beat tasks, and live Chromium Playwright tests have **never executed** against Phase-3 code locally. Claims in local closure docs implying PG 16 readiness were derived from `--collect-only` and mocked unit suites rather than live database runs.

---

## Separate Verdicts by Assessment Area

| # | Assessment Area | Verdict | Core Basis |
|---|---|---|---|
| 1 | **Architecture** | **CONDITIONAL PASS** | Layer DAG (`5/5` `.importlinter`), `apps/core/quotas.py` DIP port, and Celery queue separation are clean; however, cross-DB routing (`PlatformControlPlaneRouter` + `TenantScopedManager` + `requires_platform_admin_db = False` on shared Tier-2/3 models) causes runtime crashes across control-plane and Beat paths. |
| 2 | **Database and RLS** | **HOLD** | Invalid PG `CREATE POLICY ... FOR SELECT, INSERT, UPDATE` grammar blocks all migrations (`P3-AUDIT-C01`); `billing_invoices` trigger permits `PAID -> DRAFT` mutation (`H02`); `support_tickets` retains `DELETE` for `labops_app` (`H01`); `outbox_processed_consumers` lacks tenant & composite FKs (`M05`). |
| 3 | **Backend Security** | **HOLD** | Zero granular `platform.*` permission enforcement (`GOV-015` header-only); `analytics.reports.export` & `campus_admin` expose tenant-wide DPDP archives (`H09`); `claim_outbox_batch()` executable by `labops_app` (`M01`); `proof_file_id` accepts quarantined/unconfirmed files (`H04`); S3 post-confirm overwrite TOCTOU & document confirm subscription guard gap (`M06`). |
| 4 | **Business Logic** | **HOLD** | Invoice settlement double-extension & `1`-paisa bug (`C08`); idempotency subtransaction abort + 24h key lockout (`C07`); selected `plan_id` ignored on quota seeding (`H03`); `max_staff_users` & reactivation quota bypasses (`H05`); ClamAV `\x00` bug (`H07`); unwired `organization.*`/`platform.*` outbox alerts (`H06`); `execute_data_export_job()` `FAILED` rollback (`H09`). |
| 5 | **Frontend** | **HOLD** | Invalid `EntitlementKey` payloads (`max_labs`, `max_users`, `max_storage_gb`) cause 400s (`H10`); drifted enums (`phase3.ts`); `PermissionGate` blank screens on `/billing` & `/exports` (`H11`); `SubscriptionBanner` ignores `is_write_restricted`; `DataTable` traps users on empty pages + unpaginated lists + WCAG dark-mode contrast failures (`M07`, `M08`). |
| 6 | **Automated Testing** | **HOLD** | Offline mocks masked every `500` DB crash and ClamAV `\x00` defect; 4/5 Phase-3 `@postgres_rls` files fail immediately on PG 16 (`UNIVERSITY_INSTITUTE`, invalid onboard status, `plan_id` quotas, `500`s, `--reuse-db` outbox starvation); E2E MFA selector fails (`C09`). |
| 7 | **Production Readiness** | **HOLD** | Migrations cannot run cleanly on PG 16; multiple Core/Control-Plane/Beat paths crash at runtime; security boundaries on platform admin roles and archives are incomplete. |

---

## Findings Register

### CRITICAL Findings (9)

#### `[P3-AUDIT-C01]` Invalid PostgreSQL `CREATE POLICY` comma syntax on `support_tickets` blocks all PG 16 migrations
- **Location:** `backend/apps/billing/migrations/0002_billing_constraints_rls_and_triggers.py:243`; `backend/apps/core/sql_migrations.py:47-71`; `.github/workflows/ci.yml:111, 278, 417`
- **Technical Explanation:** `billing/migrations/0002` invokes `tier3_rls_runsql("support_tickets", for_actions="SELECT, INSERT, UPDATE")`. `tier3_rls_runsql()` (`core/sql_migrations.py:58-62`) interpolates `for_actions` directly into `CREATE POLICY app_role_base_access ON support_tickets AS PERMISSIVE FOR SELECT, INSERT, UPDATE TO labops_app USING (true);`. PostgreSQL 16 grammar only permits a single command keyword (`ALL | SELECT | INSERT | UPDATE | DELETE`), rejecting comma-separated commands with `syntax error at or near ","`. In addition, line `61` only appends `WITH CHECK (true)` when `for_actions in {"ALL", "INSERT"}`, omitting `WITH CHECK` on `UPDATE`.
- **Evidence / Reproduction:** Running `python manage.py migrate --noinput` (CI Stages 7a, 8, `e2e-smoke`) against PostgreSQL 16 immediately fails on `billing/0002` with `ProgrammingError: syntax error at or near ","`.
- **Impact:** 100% schema initialization failure across CI, local PG 16, staging, and production.
- **Remediation:** Issue separate per-command `CREATE POLICY` statements (`FOR SELECT`, `FOR INSERT ... WITH CHECK (true)`, `FOR UPDATE USING (true) WITH CHECK (true)`) or use `for_actions="ALL"` paired with explicit `REVOKE DELETE ON support_tickets FROM labops_app;`, and add SQL-grammar/PG migration execution tests.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-C02]` Platform invoice & payment-verify endpoints crash HTTP 500 `TenantContextMissingError`
- **Location:** `backend/apps/platform_admin/views.py:592-598, 641-647`; `backend/apps/billing/services.py:76-94, 127`; `backend/apps/billing/models.py:16`; `backend/apps/subscriptions/models.py:157-169`; `backend/apps/core/middleware.py:22-26, 130-138`
- **Technical Explanation:** `/api/v1/platform/*` intentionally bypasses `TenantContextMiddleware` (`active_tenant_id()` is `None`). Both `PlatformTenantInvoiceListCreateView.post()` (`platform_admin/views.py:592`) and `PlatformPaymentVerifyView.post()` (`platform_admin/views.py:641`) call `execute_idempotent_operation(tenant_id=None, ...)` outside `platform_admin_db_context()`. Inside `execute_idempotent_operation()`, `_lookup()` (`billing/services.py:76-94`) queries `IdempotencyRecord.objects.filter(...)` before wrapping anything in `platform_admin_db_context()`. Because `IdempotencyRecord` uses `Tier2SubscriptionManager` (`billing/models.py:16`, `subscriptions/models.py:160-169`), `get_queryset()` finds both `active_tenant_id() is None` and `is_platform_admin_db_context() is False` and raises `TenantContextMissingError`.
- **Evidence / Reproduction:** Any unmocked `POST /api/v1/platform/tenants/{id}/invoices/` or `POST /api/v1/platform/payments/{id}/verify/` with an `Idempotency-Key` fails before `handler()` runs. (`test_phase3_billing_unit.py:594, 626` patched `execute_idempotent_operation`, hiding this crash.)
- **Impact:** Complete breakage of platform invoicing and manual UTR verification APIs (`500 INTERNAL_SERVER_ERROR`).
- **Remediation:** Enter `platform_admin_db_context()` around `_lookup()` and all platform `IdempotencyRecord` operations inside `execute_idempotent_operation()` when `tenant_id is None`.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-C03]` `PlatformTenantSubscriptionView` (`GET` and `PATCH`) crashes HTTP 500 `TenantContextMissingError`
- **Location:** `backend/apps/platform_admin/views.py:461-475, 490-510`; `backend/apps/subscriptions/services.py:122-145, 653-689`; `backend/apps/core/models.py:39-50`
- **Technical Explanation:** `PlatformTenantSubscriptionView.get()` (`views.py:463-464`) and `.patch()` invoke `get_tenant_subscription_overview(tenant_id=tenant_id)` inside `platform_admin_db_context()` (`active_tenant_id()` is `None`). `get_tenant_subscription_overview()` explicitly permits `is_platform_admin_db_context()` on line `656`, then calls `compute_entitlement_usage(tenant_id=tenant_id, ...)` (`668`), which queries `Campus.objects`, `Membership.objects`, `Invitation.objects`, and `get_tenant_storage_usage_bytes()` -> `FileRecord.objects` (`subscriptions/services.py:129-144`). All four models use `TenantScopedManager`, which fails closed with `TenantContextMissingError` whenever `active_tenant_id()` is `None` (`core/models.py:44-48`).
- **Evidence / Reproduction:** Unmocked `GET` or `PATCH /api/v1/platform/tenants/{tenant_id}/subscription/` raises `TenantContextMissingError`. (`test_phase3_subscriptions_unit.py:625` patched `get_tenant_subscription_overview`.)
- **Impact:** Platform Admins cannot inspect tenant usage or configure subscription/quota add-ons via HTTP.
- **Remediation:** Bind `with tenant_context(tenant_id):` inside `compute_entitlement_usage()` (or explicitly enter `tenant_context(tenant_id)` in `get_tenant_subscription_overview()` for `"default"` `labops_app` RLS reads) after validating control-plane access.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-C04]` `PlatformPlanDetailView.patch` (`update_subscription_plan`) crashes HTTP 500 `TransactionManagementError`
- **Location:** `backend/apps/subscriptions/models.py:77-80`; `backend/config/db_routers.py:31-53`; `backend/apps/subscriptions/services.py:385-389`; `backend/apps/platform_admin/views.py:428-450`
- **Technical Explanation:** `SubscriptionPlan` (`subscriptions/models.py:80`) declares `requires_platform_admin_db = False` and uses the default `models.Manager()`. Under `PlatformControlPlaneRouter.db_for_read()` (`config/db_routers.py:41-44`), reads for `app_label == "subscriptions"` with `requires_platform_admin_db = False` always route to `"default"` even inside `platform_admin_db_context()`. When `update_subscription_plan()` (`subscriptions/services.py:385-386`) opens `with platform_admin_db_context(), transaction.atomic(using="platform_admin"):` and runs `SubscriptionPlan.objects.select_for_update().filter(id=plan_id).first()`, the query hits `"default"` where no transaction is open, raising `TransactionManagementError: select_for_update cannot be used outside of a transaction`.
- **Evidence / Reproduction:** Direct inspection of `SubscriptionPlan.requires_platform_admin_db = False` (`80`), `db_for_read()` (`44`), and `select_for_update()` without `.using("platform_admin")` (`386`).
- **Impact:** Updating any commercial plan via `PATCH /api/v1/platform/plans/{plan_id}/` crashes with HTTP 500.
- **Remediation:** Use `.using("platform_admin")` on control-plane `SubscriptionPlan` `select_for_update()` reads/writes (or declare a dedicated `Tier1` read/write manager enforcing `platform_admin` inside `platform_admin_db_context()`).
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-C05]` `FileRecord` cross-DB routing / `TenantScopedManager` failure breaks invoice PDFs (leaking S3 objects) and crashes both Beat cleanup tasks
- **Location:** `backend/apps/documents/models.py:49, 82, 127-162`; `backend/apps/billing/services.py:306-322`; `backend/apps/documents/services.py:550-597`; `backend/apps/documents/tasks.py:100-109`; `backend/apps/reports/models.py:46`; `backend/apps/reports/services.py:393-405`; `backend/apps/core/models.py:39-50`
- **Technical Explanation:**
  1. `FileRecord` sets `requires_platform_admin_db = False` (`documents/models.py:49`), `objects = TenantScopedManager()` (`82`), and omits `kwargs.setdefault("using", "platform_admin")` in `save()` (`136-148`) when `is_platform_admin_db_context()` is `True`.
  2. In `issue_tenant_invoice()` (`billing/services.py:306-322`), `store_generated_file()` (`documents/services.py:575-584`) uploads the PDF to S3 inside `with platform_admin_db_context(), transaction.atomic(using="platform_admin"):` (`active_tenant_id()` is `None`), then calls `FileRecord.objects.create(...)`. Because `PlatformControlPlaneRouter.db_for_write()` routes `FileRecord` to `"default"` (`labops_app`) with `app.current_tenant_id` unset, PostgreSQL `FORCE RLS` rejects the `INSERT`. `billing/services.py:321-322` catches and swallows `Exception`, leaving `pdf_file_id=None` and leaking an orphaned PDF object in S3. (Moreover, `billing.invoice.issued` outbox event was already emitted in the first transaction at `271` before the PDF was generated.)
  3. `cleanup_stale_pending_uploads()` (`documents/tasks.py:103-109`) and `cleanup_expired_exports()` (`reports/services.py:396-404`) query `FileRecord.objects.filter(...)` and `DataExport.objects.filter(...).select_related("file_record")` under `platform_admin_db_context()` with `active_tenant_id() is None`. Both models use `TenantScopedManager`, immediately raising `TenantContextMissingError`.
- **Evidence / Reproduction:** Verified across `documents/models.py:49, 82, 136-148`, `billing/services.py:306-322`, `documents/tasks.py:103-109`, and `reports/services.py:396-404`. Offline tests mocked `FileRecord.objects` and `DataExport.objects` (`test_phase3_documents_unit.py:552, 636`).
- **Impact:** Invoice PDFs never attach when S3 is configured while accumulating orphaned S3 objects; both scheduled Beat retention/cleanup tasks fail 100% of the time, allowing abandoned `PENDING_UPLOAD` rows to consume tenant `max_storage_bytes` quota indefinitely.
- **Remediation:** Support explicit `platform_admin` routing in `FileRecord.save()` (`using="platform_admin"` when `is_platform_admin_db_context()`), generate invoice PDFs before committing/attaching or reconcile safely, and expose opt-in `allow_platform_admin_read = True` via `.objects.unscoped_for_admin().using("platform_admin")` (with proper platform read grants) for Beat cleanup candidate queries.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-C06]` Total absence of granular `platform.*` RBAC enforcement & cosmetic `GOV-015` support gate
- **Location:** `backend/apps/permissions/catalog.py:68-87, 181-187`; `backend/apps/permissions/evaluator.py:327-349`; `backend/apps/platform_admin/views.py:82, 226, 301, 336, 370, 421, 457, 519-530, 609, 658, 671, 690, 695, 703, 708, 714, 747`; `docs/05-api/API_SPECIFICATION.md:75-85`
- **Technical Explanation:** Five canonical platform permissions are seeded (`platform.tenants.manage`, `platform.subscriptions.manage`, `platform.billing.verify`, `platform.audit.view`, and proposed `platform.support.manage`), and `API_SPECIFICATION.md §3.1` maps distinct `platform.*` permissions per control-plane endpoint. Yet every `/api/v1/platform/` view enforces only `PlatformAdminMFARequired` (`user.is_platform_admin == True` + `mfa_verified == True`). No platform role/permission assignment model or evaluator exists, and `resolve_support_triage_permission_code()` (`platform_admin/views.py:519-523, 671, 708, 747`) only populates an informational HTTP response header `X-LabOps-Support-Gate` without blocking unauthorized actors.
- **Evidence / Reproduction:** Direct inspection of all 11 views in `platform_admin/views.py` and `PlatformAdminMFARequired` (`evaluator.py:327-349`).
- **Impact:** Zero least-privilege / separation of duties across support staff, finance payment verifiers, audit viewers, MFA reset operators, and tenant provisioners.
- **Remediation:** Implement platform-plane role/permission resolution (or explicit per-operator `platform.*` capability assignments evaluated in DRF permission classes before executing views) and enforce the active `GOV-015` permission gate on `PlatformSupportTicket*View`.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-C07]` `execute_idempotent_operation()` aborts PostgreSQL transactions on `IntegrityError`, locks out keys after 24h TTL, and permits concurrent double-execution
- **Location:** `backend/apps/billing/services.py:76-135`; `backend/apps/billing/views.py:37-42, 165-171`; `backend/apps/billing/migrations/0002_billing_constraints_rls_and_triggers.py:143`
- **Technical Explanation:**
  1. **PG Subtransaction Breakage & 24h Expiry Lockout:** `BillingInvoicePaymentSubmitView.post()` executes inside `TenantBillingBaseView.dispatch()` -> `with tenant_context(ctx.tenant_id):` (an active `transaction.atomic()`). `execute_idempotent_operation()` (`billing/services.py:104-127`) inserts into `api_idempotency_records` without an inner `with transaction.atomic():` savepoint. Moreover, `_lookup()` (`87-91`) only deletes expired records (`expires_at <= now`) `if tenant_id is None:` because `labops_app` has `REVOKE DELETE` on `api_idempotency_records` (`billing/0002:143`). Reusing an expired tenant key after 24h returns `None`, runs `handler()` (`submit_payment_proof` writes a new `PaymentTransaction`), triggers `IntegrityError` on `uq_idempotency_tenant_key`, aborts the PostgreSQL transaction, and causes `replay = _lookup()` (`127`) to crash with `InFailedSqlTransaction` / `TransactionManagementError` (`500`) — rolling back the transaction (or failing on concurrent replays).
  2. **Concurrent Execution Race:** Two simultaneous requests with an unused `Idempotency-Key` both pass `_lookup()` (`94`) before either inserts `IdempotencyRecord`, executing `handler()` (creating duplicate invoices/payments) concurrently.
- **Evidence / Reproduction:** Verified directly in `billing/services.py:76-135` and `billing/views.py:37-42, 165-171`.
- **Impact:** Concurrent retries fail with HTTP 500 or cause duplicate financial mutations; expired tenant idempotency keys permanently poison reuse after 24h.
- **Remediation:** Perform expired-record cleanup or overwrite under controlled savepoint/advisory lock (or `platform_admin_db_context` / `ON CONFLICT` upserts with state locking `IN_PROGRESS` -> `COMPLETED`) and always wrap `IdempotencyRecord.objects.create()` in an inner `with transaction.atomic():` savepoint.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-C08]` Payment verification allows double-extension (`+730d`), `PAID`/`VOID` invoice settlement, `1`-paisa underpayment, and reactivating `SUSPENDED` tenants
- **Location:** `backend/apps/billing/services.py:350-395, 422-507`
- **Technical Explanation:**
  1. `submit_payment_proof()` (`350-379`) neither locks the `BillingInvoice` nor rejects multiple `PENDING_VERIFICATION` proofs on the same `ISSUED` invoice, and only validates `amount_paise <= 0` (`350`) without validating against `invoice.total_paise`.
  2. `verify_payment_transaction()` (`480-507`) locks `invoice` with `select_for_update()`, **never checks `if invoice.status != InvoiceStatus.ISSUED:`**, sets `invoice.status = InvoiceStatus.PAID`, adds `+ timedelta(days=365)` to `sub.expires_at`, and unconditionally sets `sub.status = SubscriptionStatus.ACTIVE` and `Tenant.status = TenantStatus.ACTIVE`.
  3. Verifying a second pending proof for an already-`PAID` invoice (or a pending proof for an invoice later marked `VOID`) succeeds and extends `sub.expires_at` by another 365 days (`+730d` total). Verifying a `1`-paisa proof marks the full invoice `PAID`. Unconditionally forcing `Tenant.status = ACTIVE` can also reactivate an admin-`SUSPENDED` tenant or collide with `uq_sub_active_per_tenant` if `sub.status == CANCELLED`.
- **Evidence / Reproduction:** Direct trace of `submit_payment_proof()` (`350-395`) and `verify_payment_transaction()` (`422-507`).
- **Impact:** Critical commercial billing & revenue integrity vulnerability (fraudulent/duplicate 12-month extensions and underpaid activation).
- **Remediation:** Enforce `invoice.status == InvoiceStatus.ISSUED` inside `verify_payment_transaction()` under row lock, validate settled totals (`amount_paise == invoice.total_paise` or explicit cumulative settlement policy), prevent `SUSPENDED`/`TERMINATED` auto-reactivation and `CANCELLED` subscription reactivation, and auto-reject/block sibling pending proofs once an invoice is settled.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-C09]` Phase-3 PostgreSQL 16 integration suites & Playwright E2E spec contain guaranteed CI failures
- **Location:** `backend/tests/test_phase3_documents_postgres.py:66`; `backend/tests/test_phase3_subscriptions_postgres.py:115-173, 212-280`; `backend/tests/test_phase3_billing_postgres.py:110, 124, 208-292`; `backend/tests/test_phase3_notifications_reports_postgres.py:113, 127`; `backend/apps/organizations/models.py:17-27`; `backend/apps/platform_admin/serializers.py:61-66`; `frontend/e2e/phase3-commercial-and-shared-services.spec.ts:96`; `frontend/app/(auth)/mfa/page.tsx:303`; `.github/workflows/ci.yml:293-294, 522`
- **Technical Explanation:** Even after fixing `P3-AUDIT-C01`–`C05`, executing the staged PG 16 and E2E suites in CI fails deterministically due to 5 test/contract bugs:
  1. **Nonexistent Enum:** All four tenant-onboarding Phase-3 PG tests (`documents:66`, `subscriptions:160`, `billing:124`, `notifications_reports:127`) reference `InstitutionType.UNIVERSITY_INSTITUTE`, raising `AttributeError` (`InstitutionType` defines `PRIVATE_UNIVERSITY`, `DEEMED_UNIVERSITY`, `MULTI_CAMPUS_UNIVERSITY`, etc.).
  2. **Invalid Initial Status:** `billing_postgres:110` and `notifications_reports_postgres:113` pass `status=TenantStatus.EXPIRED_RESTRICTED` to `POST /api/v1/platform/tenants/`, which rejects non-`PENDING_ACTIVATION|PILOT|ACTIVE` with HTTP 400 (`platform_admin/serializers.py:61-66`).
  3. **Quota Test Setup Mismatch & Double-Counted Owner:** `test_phase3_subscriptions_postgres.py:146, 224-232` passes `plan_id` expecting `MAX_CAMPUSES=1` and `MAX_STAFF_USERS=2`, but `onboard_tenant()` leaves `_DEV_FALLBACK_LIMITS` (`3` / `25`, see `P3-AUDIT-H03`), so `create_campus` succeeds instead of raising `QuotaExceededError`. Additionally, `onb_a` creates a `PENDING` owner `Invitation` (`1` seat) while lines `212-220` manually insert an `ACTIVE` `Membership` (`+1 = 2` seats), leaving `0` headroom for `_race_invite`.
  4. **Shared `--reuse-db` Outbox Starvation:** CI Stage 8 runs `pytest --reuse-db` twice against `test_labops_ci` (`ci.yml:293-294`) while `_fixture_teardown()` leaves accumulated `PENDING` `outbox_events` (`platform.tenant.onboarded` from earlier tests) unconsumed. `claim_outbox_batch(limit=4)` / `dispatch_outbox_batch(limit=25)` claims older leftover rows first, starving assertions in `test_phase3_outbox_postgres.py:144-156` and `test_phase3_notifications_reports_postgres.py:254-262`.
  5. **Broken Playwright MFA Button Selector:** `phase3-commercial-and-shared-services.spec.ts:96` clicks `/Verify Authenticator Code/i`, whereas `mfa/page.tsx:303` renders `"Verify & Continue"` (`"Activate MFA & Continue"` on enroll). Locally masked by `test.skip` when `PLAYWRIGHT_E2E_ADMIN_*` is unset; times out in CI `e2e-smoke`.
- **Impact:** Remote GitHub Actions CI (`backend-checks` and `e2e-smoke`) is guaranteed to fail red.
- **Remediation:** Fix all invalid enums/statuses, isolate PG test DB state or consume/scope test outbox assertions, sync `plan_id` quotas cleanly, align Playwright selector (`phase2-auth-flows.spec.ts` uses `"Verify & Continue"`), and run full CI verification after remediation.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

### HIGH Findings (11)

#### `[P3-AUDIT-H01]` Missing `REVOKE DELETE` on `support_tickets` (`labops_app`)
- **Location:** `backend/apps/billing/migrations/0002_billing_constraints_rls_and_triggers.py:123-137, 243-247`; `infra/postgres/init/01-init-roles-and-extensions.sql:60-61`
- **Technical Explanation:** `01-init-roles-and-extensions.sql` configures `ALTER DEFAULT PRIVILEGES FOR ROLE labops_migrator` granting `SELECT, INSERT, UPDATE, DELETE ON TABLES TO labops_app`. Unlike `payment_transactions` and `api_idempotency_records`, `billing/migrations/0002` never revokes `DELETE` on `support_tickets` from `labops_app`.
- **Impact:** Compromised or buggy app code running inside an active `tenant_context` can hard-delete tenant support tickets (`DELETE`), bypassing operational auditability.
- **Remediation:** Add `REVOKE DELETE ON support_tickets FROM labops_app;` (with matching `GRANT DELETE` on reverse) in `billing/0002` and assert it in CI Stage 7a.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-H02]` `guard_billing_invoice_immutability()` status-downgrade bypass, unguarded `VOID`/`created_at`/`pdf_file_id`, & global `invoice_number` race
- **Location:** `backend/apps/billing/migrations/0002_billing_constraints_rls_and_triggers.py:21-56`; `backend/apps/billing/services.py:138-152, 222-240`; `backend/apps/billing/migrations/0001_initial.py:290-294`
- **Technical Explanation:**
  1. `guard_billing_invoice_immutability()` checks `IF OLD.status IN ('ISSUED', 'PAID')` (`28`) and locks financial columns (`29-43`), **but omits `NEW.status`**, permitting `labops_platform_admin` to `UPDATE billing_invoices SET status = 'DRAFT'`, then freely rewrite `total_paise`/`subtotal_paise`/`invoice_number` when `OLD.status = 'DRAFT'`, then set `PAID`. It also leaves `VOID`, `created_at`, and overwriting a non-null `pdf_file_id` unprotected, and omits `SET search_path = public, pg_temp`.
  2. `_next_invoice_number()` (`billing/services.py:138-152, 236`) derives `INV-YYYY-NNNNNN` inside `issue_tenant_invoice()` (`222-240`) while locking only the target tenant's `Subscription` row. Because `uq_billing_invoices_number` (`billing/0001:290-294`) is global across all tenants, concurrent invoice generation for Tenant A and Tenant B generates identical numbers and fails with `500 IntegrityError`.
- **Impact:** Financial immutability guarantee is bypassable via status transition; multi-tenant concurrency crashes invoice issuance.
- **Remediation:** Enforce a strict forward-only state machine in the PG trigger (`DRAFT -> ISSUED | VOID`, `ISSUED -> PAID | VOID`, immutable terminal `PAID` & `VOID`, immutable non-null `pdf_file_id` and `created_at`, explicit `SET search_path`), and generate `invoice_number` from a PostgreSQL sequence or globally serialized counter/lock.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-H03]` Selected `plan_id` / `plan_code` ignored for `SubscriptionEntitlement` quotas on onboarding & plan upgrades
- **Location:** `backend/apps/platform_admin/views.py:123-173`; `backend/apps/platform_admin/services.py:254-258`; `backend/apps/subscriptions/services.py:459-515, 558-563, 602-626`
- **Technical Explanation:** `onboard_tenant()` always invokes `provision_subscription_for_tenant()` with `plan_id=None`, seeding `_DEV_FALLBACK_LIMITS` (`max_campuses=3`, `max_staff_users=25`, etc.). Afterward, `PlatformTenantListCreateView.post()` (`platform_admin/views.py:153-173`) calls `update_tenant_subscription(plan_id=...)`, which updates `sub.plan = plan` (`subscriptions/services.py:562`) **without updating `SubscriptionEntitlement` limits or `grace_period_days`** from `plan.default_limits`. Furthermore, passing an unknown `plan_code` at `views.py:162-165` silently falls back instead of raising 404.
- **Impact:** Onboarding tenants with a chosen tier or upgrading/downgrading plans fails to apply commercial entitlement limits.
- **Remediation:** Pass resolved `plan_id` directly into `onboard_tenant()` / `provision_subscription_for_tenant()`, validate `plan_code` upfront (`404` if missing), and optionally/explicitly sync `SubscriptionEntitlement` rows from `plan.default_limits` when changing plans.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-H04]` Unvalidated `proof_file_id` allows cross-tenant `500` FK crashes and attaching quarantined/pending files
- **Location:** `backend/apps/billing/services.py:337, 368-379`; `backend/apps/billing/serializers.py:88`; `backend/apps/billing/migrations/0002_billing_constraints_rls_and_triggers.py:218-225`
- **Technical Explanation:** `submit_payment_proof()` passes `proof_file_id` straight into `PaymentTransaction.objects.create(...)` without checking `FileRecord`. Cross-tenant or nonexistent UUIDs hit composite FK `fk_payments_proof_file` (`500 IntegrityError` instead of `404`), while same-tenant `PENDING_UPLOAD`, `QUARANTINED` (`INFECTED`), `DELETED`, or non-`billing` files attach cleanly.
- **Impact:** Leaks existence via 500 vs non-500 behavior, breaks `404` non-disclosure, and lets users attach infected/unconfirmed files to financial proofs.
- **Remediation:** Query `FileRecord.objects.for_tenant(tenant_id).filter(id=proof_file_id).first()` inside `submit_payment_proof()`, returning `404` if missing and validating `module == DocumentModule.BILLING` and `upload_status == FileUploadStatus.AVAILABLE` (`409`/`400`/`403` otherwise).
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-H05]` `MAX_STAFF_USERS` / `MAX_CAMPUSES` quota bypasses, `accept_invitation` snapshot skew & missing reactivation checks
- **Location:** `backend/apps/subscriptions/services.py:122-157`; `backend/apps/permissions/auth_services.py:856-950`; `backend/apps/permissions/role_services.py:706-707`; `backend/apps/organizations/org_services.py:318-319`; `docs/06-business/BUSINESS_LOGIC_SPECIFICATION.md:64`
- **Technical Explanation:**
  1. `accept_invitation_and_login()` (`auth_services.py:856-950`) never acquires `pg_advisory_xact_lock("quota:{tid}:max_staff_users")`, never enforces `assert_entitlement_quota(..., "max_staff_users")`, and never checks subscription write restriction. Meanwhile, `compute_entitlement_usage()` (`subscriptions/services.py:133-142`) issues two separate `COUNT(*)` queries (`Membership(ACTIVE)` then `Invitation(PENDING)`). Under PostgreSQL `READ COMMITTED`, if `accept_invitation_and_login()` commits between those two queries inside `create_invitation()` (`Membership += 1`, `Invitation -= 1`), `create_invitation()` reads the old `Membership` count + new lower `Invitation` count, undercounting seats by 1 and bypassing `max_staff_users`.
  2. `compute_entitlement_usage()` omits `MembershipStatus.INVITED` and ignores `counts_toward_seat_limit=True`.
  3. `update_membership_access()` (`role_services.py:706-707`) reactivating `SUSPENDED`/`REVOKED` -> `ACTIVE` skips `max_staff_users` (violating `BUSINESS_LOGIC_SPECIFICATION.md §2.4` line 64), and `update_campus()` (`org_services.py:318-319`) reactivating `INACTIVE` -> `ACTIVE` skips `max_campuses`.
- **Impact:** Seat and campus commercial entitlements can be exceeded concurrently or via reactivation/pending invites.
- **Remediation:** Acquire `_acquire_quota_lock` + enforce `assert_entitlement_quota` (for seat delta / reactivation) on `accept_invitation_and_login()`, `update_membership_access()` (`-> ACTIVE`), and `update_campus()` (`-> ACTIVE`); compute seat usage via `status IN ('INVITED','ACTIVE') AND counts_toward_seat_limit=True` aligned with spec.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-H06]` Outbox `uq_outbox_idempotency` missing `tenant_id` & unwired `organization.*` / `platform.*` notification consumers
- **Location:** `backend/apps/outbox/models.py:119-121`; `backend/apps/outbox/migrations/0001_initial.py:103-108`; `backend/apps/outbox/services.py:160-170, 238-271`; `backend/apps/notifications/consumers.py:11-18`; `backend/apps/integrations/consumers.py:8-12`; `backend/apps/organizations/org_services.py:768-782`; `backend/apps/platform_admin/services.py:235-248`
- **Technical Explanation:**
  1. `uq_outbox_idempotency` is defined on `(event_type, idempotency_key)` without `tenant_id`. In `OutboxService.publish()` (`outbox/services.py:160-170`), `except IntegrityError:` queries `.filter(event_type=clean_type, idempotency_key=clean_key).first()` **without `tenant_id=resolved_tenant`**. Under `tenant_context(tenant_b)`, Tenant A colliding keys become invisible under `FORCE RLS`, re-raising `IntegrityError` (`500`); under `platform_admin_db_context()`, Tenant B receives Tenant A's `OutboxEvent`.
  2. `notifications/consumers.py:13` registers `notifications_v1` only on `("billing.*", "labops.*", "researchops.*", "industryops.*")` (`integrations/consumers.py` registers nothing), omitting `"organization.*"`, `"platform.*"`, `"auth.*"`, and `"security.*"` despite `notifications/services.py:31-34` mapping all four. Published `"organization.invitation.sent"` and `"platform.tenant.onboarded"` events match `[]` handlers and mark `PROCESSED` silently with zero notifications.
- **Impact:** Cross-tenant outbox key collisions crash or leak events; staff invitation and onboarding alerts published via outbox are silently dropped.
- **Remediation:** Scope `OutboxService.publish()` `IntegrityError` fallback by `tenant_id` (and partition unique index `(tenant_id, event_type, idempotency_key)` + partial global index `tenant_id IS NULL`), and register dedicated `organization.*`/`platform.*`/`security.*` email/in-app handlers or remove unused outbox promises cleanly.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-H07]` ClamAV `zINSTREAM` NUL-byte parsing bug quarantines every clean upload, plus error/OOM gaps
- **Location:** `backend/apps/documents/services.py:529-547`; `backend/apps/documents/tasks.py:24-92`; `backend/tests/test_phase3_documents_unit.py:528`
- **Technical Explanation:** `scan_stream_with_clamav()` sends `b"zINSTREAM\0"`. By `clamd` protocol, `z`-prefixed commands terminate responses with a NUL byte (`b"stream: OK\x00"`). Line `543` runs `.decode(...).strip()`, which strips ASCII whitespace **but not `\x00`**, so `reply.endswith("OK")` (`545`) evaluates to **`False`** for every clean `clamd` response. Additionally, timeouts/daemon errors return `(False, detail)` causing `scan_uploaded_document()` (`tasks.py:77-92`) to permanently quarantine & delete S3 objects rather than retry (`ignore_result=True`, no `retry` policy), while `tasks.py:55-56` buffers entire `Body.read()` payloads into RAM without closing the stream.
- **Evidence / Reproduction:** Directly observed in `documents/services.py:537-547`; unit test (`test_phase3_documents_unit.py:528`) mocked `b"stream: OK\n"` rather than `b"stream: OK\x00"`.
- **Impact:** Enabling ClamAV (`MALWARE_SCAN_ENABLED=True`) in any live environment will immediately quarantine and delete 100% of valid institutional documents.
- **Remediation:** Strip `\x00` (`reply.rstrip("\x00").strip()`), validate exact `"OK"` protocol token (`reply == "stream: OK"`), distinguish scanner errors (`ERROR` / socket exceptions -> Celery retry with backoff) from actual `FOUND` detections, and stream S3 `Body` chunks directly into `sock.sendall` inside `try...finally: body.close()`.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-H08]` Notification `dedup_key` truncation drops recipients, `EMAIL`-only rows leak into inbox, `role_changed` is mutable, & billing recipients omit/over-notify
- **Location:** `backend/apps/notifications/services.py:29-51, 77-84, 230-295, 307, 372-396`; `backend/apps/notifications/models.py:89-93`; `docs/06-business/NOTIFICATION_SPECIFICATION.md:45-51`
- **Technical Explanation:**
  1. `dedup = f"{base_dedup}:{mid}"[:160]` (`services.py:254, 386`) pairs with `uq_notifications_dedup_key` on `(tenant_id, dedup_key)` (`notifications/models.py:89-93`) without `recipient_membership_id`. Whenever `len(base_dedup) > 123`, truncation drops `:{mid}` so Recipient 2+ hits `IntegrityError` and receives Recipient 1's alert without delivery (`261-268`), which also silently masks cross-tenant membership FK `IntegrityError`s. (`billing.invoice.issued` also formats `f"inv:{inv_num}"` instead of ID-based dedup.)
  2. Creating `channel=NotificationChannel.EMAIL` (`in_app_enabled=False, email_enabled=True`) still writes rows surfaced by `list_member_notifications()` (`77-84`) because it does not exclude `channel=NotificationChannel.EMAIL`.
  3. `"organization."` maps all events (`33`) to mutable `ORGANIZATION`, letting users mute security-sensitive role changes (`NOTIFICATION_SPECIFICATION.md:45`).
  4. `_resolve_billing_recipient_memberships()` (`272-295`) ignores `Role.is_active=True` and `MembershipPermission` `GRANT`/`DENY` overrides, notifies `auditor` and `campus_admin` (because both hold `billing.subscription.view` in `permissions/catalog.py:306, 436`), and ignores `tenants.billing_email`; `raw_recipients` also omits `Membership.status == ACTIVE` checks (`372-377`).
- **Impact:** Dropped alerts on long idempotency keys, muted in-app preferences ignored in inbox UI, and inaccurate financial alert targeting.
- **Remediation:** Hash or include `(tenant_id, recipient_membership_id, dedup_key)` in `uq_notifications_dedup_key`, filter `IntegrityError` handling away from FK violations (`pgcode`/specific constraint check), filter `channel__in=[IN_APP, BOTH]` in inbox queries, treat security-critical org events as `SECURITY`, and resolve recipients via evaluated active permissions/overrides + `billing_email`.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-H09]` Over-broad export permissions leak DPDP archives, and `execute_data_export_job()` rolls back `FAILED` state & holds S3 I/O in DB transaction
- **Location:** `backend/apps/reports/views.py:42-47, 96-100`; `backend/apps/reports/services.py:151-199, 227-297, 301-355`; `backend/apps/permissions/catalog.py:232, 256, 276, 302-306, 375, 393, 409, 426`; `docs/05-api/API_SPECIFICATION.md:99`
- **Technical Explanation:**
  1. `DataExportListCreateView` (`GET`) and `DataExportDownloadView` (`GET`) allow `"analytics.reports.export"` (`reports/views.py:44, 98`). That permission is held by `department_head`, `lab_manager`, `research_coordinator`, `research_director`, `industry_relations_officer`, `placement_officer`, and `inventory_manager` (`permissions/catalog.py`). Meanwhile `campus_admin` holds `"organization.exports.manage"` with `CAMPUS` scope (`catalog.py:302-306`). Without `ScopeResolver` or export-type authorization, non-tenant roles and campus-scoped admins can list/download tenant-wide `FULL_TENANT_ARCHIVE` DPDP ZIPs, `USERS_CSV`, `AUDIT_LOGS_CSV`, and `BILLING_SUMMARY_PDF` (note: documented `documents` download paths share similar coarse module gating).
  2. `execute_data_export_job()` (`reports/services.py:303-355`) wraps the entire job (payload DB queries + S3 `put_object` upload) inside `with tenant_context(tenant_id):` (`transaction.atomic()`). On failure (`351-355`), `job.status = ExportJobStatus.FAILED; job.save(...)` executes inside the failing atomic block before `raise`, which **rolls back `FAILED` to `QUEUED`** (or hits `InFailedSqlTransaction`) while risking orphaned S3 blobs.
- **Impact:** Unauthorized intra-tenant exposure of full DPDP exports and audit logs; failed exports remain stuck `QUEUED` forever while exhausting S3/DB pool connections.
- **Remediation:** Restrict `FULL_TENANT_ARCHIVE`/`USERS_CSV`/`AUDIT_LOGS_CSV`/`BILLING_SUMMARY_PDF` list/queue/download strictly to `organization.exports.manage` with `ScopeLevel.TENANT` (matching `API_SPECIFICATION.md §3.2`), run S3 uploads outside open DB transactions, and persist `FAILED` status in a separate committed `tenant_context` block after cleanup.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-H10]` Frontend Plan & Quota UIs send invalid `EntitlementKey` slugs (400 error) and `phase3.ts` drifts across 4 enums
- **Location:** `frontend/app/(platform-admin)/platform/plans/page.tsx:17-24, 88-98`; `frontend/app/(platform-admin)/platform/tenants/[id]/page.tsx:55, 118-126, 370-377`; `frontend/lib/types/phase3.ts:11, 13, 20-30, 46, 104`; `frontend/app/(platform-admin)/platform/support-tickets/page.tsx:188-193, 270-274`; `backend/apps/subscriptions/models.py:62-75`; `backend/schema/openapi-v1.yaml:2323-2335, 2971-2983`
- **Technical Explanation:**
  1. `PlatformPlansPage` and `PlatformTenantCommercialDetailPage` hardcode `"max_labs"`, `"max_users"`, and `"max_storage_gb"` (with `tenants/[id]/page.tsx:55` defaulting `addonKey` to `"max_users"`). Backend `EntitlementKey` and OpenAPI define `"max_laboratories"`, `"max_staff_users"`, `"max_storage_bytes"`, plus `max_assets`, `max_student_profiles`, `max_research_projects`, `max_companies`. Sending `max_labs`/`max_users`/`max_storage_gb` fails DRF validation (`400 Bad Request`). Furthermore, `tenants/[id]/page.tsx:123` forces `is_unlimited: Number(addonLimit) === 0`, making explicit `0` caps impossible.
  2. `frontend/lib/types/phase3.ts` mismatches backend/OpenAPI on:
     - `NotificationCategory`: 7 of 10 names are wrong (`LABOPS_EQUIPMENT`, etc. vs `MAINTENANCE`, `CALIBRATION`, `INVENTORY`, `BOOKINGS`, `RESEARCH_PROJECTS`, `RESEARCH_MILESTONES`, `INDUSTRY_MOUS`).
     - `RenewalStatus`: `"NONE"` / `"LAPSED"` do not exist (`"NOT_RENEWING"` omitted).
     - `SupportTicketStatus` & `support-tickets/page.tsx`: omits `"WAITING_TENANT"`.
     - `InvoiceStatus`: omits `"DRAFT"`; `PaymentTransactionRecord.payment_method` lists non-existent `"WIRE"` and omits `"MANUAL_ADJUSTMENT"`.
- **Impact:** Plan limit forms and add-on quota overrides are non-functional from UI; support tickets in `WAITING_TENANT` and notification category types are misaligned.
- **Remediation:** Import/align TS union types directly against `schema/openapi-v1.yaml` (`generated/v1.ts`), replace all 10 `EntitlementKey` keys with explicit `is_unlimited` checkbox and human MiB/GiB-to-bytes conversion, and add `WAITING_TENANT` to support triage filters/modals.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

#### `[P3-AUDIT-H11]` Frontend `PermissionGate` blank-page defects, `switchTenant` MFA query race, & `SubscriptionBanner` lock blindness
- **Location:** `frontend/app/(platform)/billing/page.tsx:70-74, 94, 105, 317-327`; `frontend/app/(platform)/organization/exports/page.tsx:57-61, 76, 199-209`; `frontend/lib/auth/context.tsx:133-138`; `frontend/components/layout/AppShell.tsx:233-245`; `frontend/components/layout/SubscriptionBanner.tsx:46-49, 84-88`
- **Technical Explanation:**
  1. Both `TenantBillingPage` (`billing/page.tsx:318`) and `OrganizationExportsPage` (`exports/page.tsx:200`) check multi-permission `canViewBilling` / `canViewExports`, yet wrap UI in single-permission `<PermissionGate permission="billing.subscription.view">` / `<PermissionGate permission="organization.exports.manage">` with `fallback={!canView ? <EmptyState /> : undefined}` — rendering an empty `undefined` screen if a user holds `billing.subscription.manage` or `analytics.reports.export` alone.
  2. `switchTenant()` (`context.tsx:133-138`) updates `auth` state before `router.push("/mfa...")` completes while `AppShell` mounts `{children}` underneath the MFA alert banner. Unlike `NotificationBell.tsx:22` and `SubscriptionBanner.tsx:42`, workspace queries on `billing`, `exports`, `campuses`, `members`, `audit-logs`, etc. omit `!auth?.requires_mfa || auth?.mfa_verified` in `enabled`, firing guaranteed 403 calls during redirect.
  3. `SubscriptionBanner.tsx:46-49` returns `null` whenever DB `status` is `"ACTIVE"` or `"PILOT"`, ignoring `subQuery.data?.is_write_restricted` (which activates immediately once `expires_at <= now` before Beat runs), mislabels `CANCELLED`/`SUSPENDED`/`TERMINATED` as `"Subscription Pending Activation"`, and cannot warn non-billing members during `GRACE_PERIOD` (`Tenant.status` remains `ACTIVE` — see `P3-AUDIT-M02`).
- **Impact:** Blank pages for valid permission holders, avoidable 403 error bursts on MFA-gated workspace switches, and missing lock banners when subscriptions expire before Beat runs.
- **Remediation:** Support `anyOf` on `PermissionGate`, gate tenant workspace queries on MFA satisfaction (`!auth?.requires_mfa || auth?.mfa_verified` or shell-level child suppression), and render banner warnings when `subQuery.data?.is_write_restricted` is `true` plus dedicated state copy.
- **Blocks Phase-3 Sign-Off / Push:** **YES — Release-Blocking**

---

### MEDIUM Findings (8)

#### `[P3-AUDIT-M01]` `claim_outbox_batch()` executable by `labops_app` (`SECURITY DEFINER`), infinite poison-pill lease loop, & missing partial index coverage
- **Location:** `backend/apps/outbox/migrations/0002_outbox_constraints_rls_and_claim_fn.py:31-33, 128-195`; `backend/apps/outbox/migrations/0001_initial.py:135`; `backend/apps/outbox/services.py:185, 258-262`
- **Technical Explanation:** `claim_outbox_batch(INTEGER)` runs `SECURITY DEFINER` as `labops_migrator` (`migrator_outbox_claim_access USING (true)`) and grants `EXECUTE` to `labops_app`, letting any `labops_app` SQL context claim/read all tenants' outbox payloads. Additionally, reclaiming timed-out `PROCESSING` leases (`0002:163-173`) resets `next_retry_at + 5m` without incrementing `retry_count` (causing worker-OOM poison pills to loop forever without `DEAD_LETTER`), `idx_outbox_claimable` (`0001:135`) excludes `'PROCESSING'`, and `outbox/services.py:258-260` `break`s on the first failed handler, blocking unrelated downstream consumers for that event.
- **Impact:** Excessive web-tier SQL surface across all tenants' event payloads and stalled/looping worker recovery.
- **Remediation:** Separate Celery worker claim credentials (or revoke `EXECUTE` from web `labops_app` in multi-role split while using `platform_admin` claim context cleanly), increment/bound lease-reclaim attempts toward `DEAD_LETTER`, extend `idx_outbox_claimable` to include `'PROCESSING'`, and isolate per-consumer error handling so unrelated handlers still execute.
- **Blocks Phase-3 Sign-Off / Push:** **No — Non-Blocking if documented for immediate hardening (`labops_app` worker-role split), EXCEPT infinite poison-pill reclaim should be fixed promptly**

---

#### `[P3-AUDIT-M02]` `Tenant.status` / `Subscription.status` desync, cache TTL overshoot, & unsafe unused `SubscriptionActiveWriteRequired`
- **Location:** `backend/apps/subscriptions/services.py:61, 148-157, 204-233, 248-259, 551-583, 761-778`; `backend/apps/platform_admin/services.py:293-379`; `backend/apps/subscriptions/guards.py:14-31`
- **Technical Explanation:**
  1. `run_daily_subscription_sweep()` transitions `sub.status` to `GRACE_PERIOD` (`762`) without setting `Tenant.status = GRACE_PERIOD` (unlike `EXPIRED_RESTRICTED` on `782`/`811`); `update_tenant_subscription()` omits `TenantStatus.GRACE_PERIOD` when restoring `Tenant.status` (`570-574`) and selects `.order_by("-created_at").first()` (`551`) rather than `_load_effective_subscription`; `update_tenant_status()` never calls `invalidate_subscription_cache(tenant_id)` or syncs `Subscription`.
  2. `get_subscription_state()` caches `is_write_restricted: False` for full `SUB_CACHE_TTL_SECONDS = 120` regardless of `sub.expires_at`, omits `Tenant.status` checks when a subscription exists, and `check_and_reserve_quota()` reads cached `get_subscription_state()` even while querying live DB rows (and `_acquire_quota_lock` does not assert `in_atomic_block`).
  3. `SubscriptionActiveWriteRequired` (`subscriptions/guards.py`) is unused across views and returns `True` when `ctx is None` (footgun if mounted standalone).
- **Impact:** Up to 2-minute write window past expiry, stale banners/metadata during `GRACE_PERIOD`, and inconsistent status restoration.
- **Remediation:** Clamp Redis cache TTL to `min(120, seconds_until_expires_at)`, check live subscription/tenant status inside locked quota reservations, synchronize `Tenant.status = GRACE_PERIOD` & cache invalidation across both services, and fail-closed in `SubscriptionActiveWriteRequired`.
- **Blocks Phase-3 Sign-Off / Push:** **No — Strongly Recommended Before Sign-Off**

---

#### `[P3-AUDIT-M03]` Stdlib PDF layout/Unicode/`WinAnsiEncoding` defects & CSV CWE-1236 multiline/truncation gaps
- **Location:** `backend/apps/billing/pdf.py:8-16, 59-78`; `backend/apps/reports/exporters.py:11-23, 36-58`; `backend/apps/reports/services.py:105, 183, 278`
- **Technical Explanation:**
  1. `_escape_pdf_text()` (`billing/pdf.py:8-10`, `reports/exporters.py:36-38`) escapes `\`, `(`, `)`, but does not normalize `\r`/`\n` (allowing `CharField` strings like `institution_name` to split raw PDF `( ... ) Tj` operators across lines), replaces non-Latin-1 Unicode (`₹`) with `?`, and omits `/Encoding /WinAnsiEncoding` on Type1 `/Helvetica` (`billing/pdf.py:78`, `exporters.py:58`).
  2. `sanitize_csv_cell()` (`reports/exporters.py:11-23`) omits `\n` from `_FORMULA_PREFIXES` and strips only ASCII space (`" "`) in `.lstrip(" ")`, allowing `\n=cmd` or `\xa0=cmd` payloads. Additionally, `DataExport` `filters_applied` (`reports/services.py:105`) is stored without applying any filter, `AUDIT_LOGS_CSV` (`183`) truncates silently at 500 rows (`FULL_TENANT_ARCHIVE` at 1000), and `render_summary_pdf_bytes` (`exporters.py:43`) truncates silently at 34 lines.
- **Impact:** Corrupted or truncated invoices/PDF summaries and partial CSV injection bypasses on multiline values.
- **Remediation:** Normalize `\r`/`\n` in `_escape_pdf_text()`, add `/Encoding /WinAnsiEncoding` + ASCII/INR-safe mapping (`INR` / ASCII), expand CSV formula detection across `string.whitespace`/`\xa0` and embedded newlines, and paginate or explicitly indicate truncation/filters in exports.
- **Blocks Phase-3 Sign-Off / Push:** **No — Recommended Remediation**

---

#### `[P3-AUDIT-M04]` `SupportTicketService.update_ticket` unvalidated assignee & `DocumentUploadUrlView` drops `resource_id` / empty `file.type`
- **Location:** `backend/apps/billing/services.py:635-640`; `backend/apps/billing/migrations/0002_billing_constraints_rls_and_triggers.py:124-126`; `backend/apps/documents/views.py:103-114`; `backend/apps/documents/serializers.py:20`; `frontend/components/shared/FileUploader.tsx:95-105`
- **Technical Explanation:** `SupportTicketService.update_ticket()` persists arbitrary `assigned_platform_user_id` without checking `User.objects.filter(id=..., is_platform_admin=True, status=ACTIVE)` (causing raw `500` FK violations or assigning regular tenant users). Separately, `FileUploader.tsx` sends `resource_id` (`UploadUrlRequestSerializer` accepts it), which `DocumentUploadUrlView.post()` never passes onward (`FileUploader` also falls back to `"application/octet-stream"` when browser `file.type` is empty, returning 415).
- **Impact:** `500`/incorrect support assignment; client attachment `resource_id` silently discarded and `.csv`/`.xlsx` uploads failing in browsers omitting `file.type`.
- **Remediation:** Validate platform assignee existence & `is_platform_admin=True, status=ACTIVE`; wire `resource_id` auditing/linking; derive MIME fallback cleanly from allowed extension when `file.type` is blank.
- **Blocks Phase-3 Sign-Off / Push:** **No — Recommended Remediation**

---

#### `[P3-AUDIT-M05]` `outbox_processed_consumers` missing tenant/composite FK & `bulk_create()` platform bug
- **Location:** `backend/apps/outbox/migrations/0001_initial.py:69-98`; `backend/apps/outbox/migrations/0002_outbox_constraints_rls_and_claim_fn.py:49-71`; `backend/apps/outbox/models.py:215-230`
- **Technical Explanation:** Despite enforcing Tier-3 `FORCE RLS` on `tenant_id`, `outbox_processed_consumers` lacks `tenant_id -> tenants(id)` FK and composite FK `(tenant_id, outbox_event_id) -> outbox_events(tenant_id, id)`. Meanwhile, `OutboxConsumerReceiptManager.bulk_create()` (`outbox/models.py:220`) rejects `tenant_id is not None` when `active_tenant_id()` is `None` even under `platform_admin_db_context()`.
- **Impact:** Relational `tenant_id` agreement between outbox events and consumer receipts isn't enforced at DB layer.
- **Remediation:** Add `UNIQUE (tenant_id, id)` on `outbox_events` and tenant + composite FKs on `outbox_processed_consumers` (nullable `tenant_id` handled via composite match simple or trigger).
- **Blocks Phase-3 Sign-Off / Push:** **No — Recommended Schema Hardening**

---

#### `[P3-AUDIT-M06]` Document AV scan / cleanup race & `DocumentConfirmView` missing subscription restriction guard
- **Location:** `backend/apps/documents/tasks.py:59-86, 115-128`; `backend/apps/documents/services.py:325-462` *(per pre-summary inspection + task review)*; `backend/apps/documents/views.py:91-94, 141-160`
- **Technical Explanation:**
  1. In `scan_uploaded_document()` (`documents/tasks.py:59-68`), after locking `target = FileRecord.objects.select_for_update().filter(tenant_id=tid, id=fid).first()`, the code checks `if target is None:` without re-checking `target.upload_status == FileUploadStatus.PENDING_UPLOAD`, permitting stale scans to resurrect `DELETED` rows. Conversely, `cleanup_stale_pending_uploads()` (`tasks.py:115-128`) deletes the S3 object before updating `FileRecord` and swallows S3 errors, risking orphan S3 files or broken DB state.
  2. Unlike `DocumentUploadUrlView.post()`, `DocumentConfirmView.post()` does not enforce active subscription write-restriction checks (nor does `DocumentUploadUrlView` block user uploads to `DocumentModule.REPORTS` under `EXPIRED_RESTRICTED` because `_EXEMPT_UPLOAD_MODULES` includes `REPORTS`).
- **Impact:** Stale task / cleanup races and ability to finalize non-billing document uploads while subscription is write-locked.
- **Remediation:** Re-check `upload_status == PENDING_UPLOAD` inside every locked update (`confirm`, `_quarantine`, `scan`), restrict `REPORTS` uploads for end users under `EXPIRED_RESTRICTED` (exempting only server-generated exports), and validate `upload_status` transition consistency on `confirm` when `MALWARE_SCAN_ENABLED=True` + checksum/ETag binding on S3.
- **Blocks Phase-3 Sign-Off / Push:** **No — Strongly Recommended Security Hardening**

---

#### `[P3-AUDIT-M07]` Frontend pagination gaps (`DEF-P2-01`), `DataTable` empty-page trap, & commercial UI state bugs
- **Location:** `frontend/components/shared/DataTable.tsx:35-77, 135-198`; `frontend/app/(platform)/dashboard/page.tsx:85-96`; `frontend/app/(platform)/organization/{members,campuses,departments,profile}/page.tsx`; `frontend/app/(platform)/billing/page.tsx:375, 504-614`; `frontend/app/(platform)/organization/exports/page.tsx:91-98`; `frontend/app/(platform-admin)/platform/tenants/page.tsx:50-65`; `frontend/app/(platform-admin)/platform/tenants/[id]/page.tsx:91-104, 136-141, 328-399`
- **Technical Explanation:**
  1. `DataTable.tsx:135-139` returns `<EmptyState />` directly when `rows.length === 0`, omitting `<ServerPagination />` and trapping users on `page > 1`; `ServerPagination` supports no `page_size` selector; sorting UI renders buttons without any page wiring `onSortChange` or backend `ordering` support.
  2. Multiple collections remain unpaginated (default `page_size=25` truncation): `campuses`, `memberships`, `invitations`, `relationships`, `/platform/tenants/`, `/platform/tenants/{id}/invoices/` (no invoice table/PDF link rendered on tenant detail), plus `dashboard/page.tsx:85-96` displaying `.results.length` rather than `.count`, and `tenants/[id]` lacking `custom_annual_price_paise` / `expires_at` / `renewal_status` controls.
  3. `billing/page.tsx:129-134, 614` fails to reset `proofFile`, `referenceNumber`, `notes`, `paymentMethod`, and `paidOn` on dialog cancel (leaking proof state onto the next invoice); `billing/page.tsx:375` treats `custom_annual_price_paise === 0` as falsy; `exports/page.tsx:91-98` does not call `setPage(1)` after queueing from `page > 1`; and error banners render behind open `<Dialog>` overlays on `tenants`, `campuses`, `departments`, `members`, and `roles` pages.
- **Impact:** Truncated admin directories beyond 25 records, stuck pagination states, missing invoice/contract management on control plane, and cross-invoice state leakage.
- **Remediation:** Render `<ServerPagination />` alongside `<EmptyState />` whenever `page > 1`, paginate all collections & add `page_size=100` for dropdowns, fix `custom_annual_price_paise !== null`, reset modal state on close/cancel, and expose full tenant commercial controls & invoice table on `/platform/tenants/[id]`.
- **Blocks Phase-3 Sign-Off / Push:** **No — Strongly Recommended UI Quality Fix**

---

#### `[P3-AUDIT-M08]` Dark-mode WCAG 2.2 AA contrast failures, A11y semantics, & OpenAPI / `DATA_DICTIONARY.md` schema drift
- **Location:** `frontend/components/layout/NotificationBell.tsx:70`; `frontend/components/layout/AppShell.tsx:214`; `frontend/components/layout/PlatformAdminShell.tsx:37, 86-97`; `frontend/app/globals.css:68-70`; `frontend/components/shared/FileUploader.tsx:166-188`; `frontend/components/shared/DateRangePicker.tsx:33,40,49,55`; `backend/schema/openapi-v1.yaml:475-502, 1432-1460, 1684-1711, 3280-3315`; `docs/02-database/DATA_DICTIONARY.md:1474-1797`; `backend/apps/permissions/auth_services.py:220-248`
- **Technical Explanation:**
  1. **WCAG 2.2 AA Contrast & A11y:** In `.dark` (`globals.css:68-70`), `--warning` (`#fbbf24`) and `--destructive` (`#f87171`) paired with `text-white` (`NotificationBell.tsx:70`, `AppShell.tsx:214`, `PlatformAdminShell.tsx:37`) drop below 4.5:1 / 3:1 contrast ratios; `FileUploader.tsx:166-188` attaches two `<label htmlFor>` tags to an `sr-only` `<input>` lacking visible focus styling; `DateRangePicker.tsx` uses static duplicate IDs; `PlatformAdminShell.tsx:86` checks exact `pathname === item.href` (inactive on `/platform/tenants/[id]`) and omits `aria-current="page"`.
  2. **OpenAPI & Spec Drift:** `openapi-v1.yaml:3280-3292` `PaginatedNotificationList` omits `unread_count` (`notifications/views.py:79`); `POST/GET /platform/tenants/` schemas (`1684-1711`) omit wrapper keys (`default_campus`, `metrics`, `members`); `Idempotency-Key` header & filter query params (`is_read`, `status`, `priority`, `tenant_id`, `action`, `search`) are missing on several paths; `GET /auth/me/` omits `subscription` banner fields and `PATCH /auth/me/`, tenant `POST /support-tickets/`, and `GET /platform/plans/{id}/` are absent (`API_SPECIFICATION.md`); and `DATA_DICTIONARY.md §7–§8` differs on indexes/statuses (`COMPLETED` vs `READY`, `WAITING_TENANT` vs `WAITING_CUSTOMER`, `subscriptions` `'TERMINATED'`, `billing_invoices` `'OVERDUE'`, `outbox_processed_consumers` Tier-3 RLS).
- **Impact:** Dark-mode Axe contrast failures, focus indicator issues, inaccurate generated TypeScript OpenAPI types (`v1.ts`), and doc-to-DDL mismatch.
- **Remediation:** Fix dark-mode badge/CTA foreground contrast & `FileUploader` focus/label pairing, annotate `views.py` with explicit `@extend_schema` parameters/response serializers + regenerate `openapi-v1.yaml` & `v1.ts`, and reconcile `DATA_DICTIONARY.md` / `API_SPECIFICATION.md`.
- **Blocks Phase-3 Sign-Off / Push:** **No — Recommended Accessibility & Contract Hygiene**

---

### LOW Findings (5)

1. **`[P3-AUDIT-L01]` Notification email retry, active-member checks & PII in logs (`backend/apps/notifications/tasks.py:40-48, 71-75`; `services.py:372-377`):** `send_notification_email` skips checking `Membership.status == ACTIVE` / `User.status == ACTIVE`, calls `logger.exception` (risking SMTP recipient email PII in logs), and marks transient failures `FAILED` permanently without Celery retry/backoff.
2. **`[P3-AUDIT-L02]` Incomplete CI Stage 7a & offline DDL test coverage (`.github/workflows/ci.yml:112`; `backend/tests/test_migrations_and_sql.py:13-319`):** CI Stage 7a checks `has_table_privilege` leaks on only 2 tables (`billing_invoices UPDATE`, `subscriptions INSERT`), skipping `subscription_plans`, `subscription_entitlements`, `payment_transactions`, `webhook_events`, `support_tickets` (`DELETE`), `outbox_events` (`DELETE`), `outbox_processed_consumers`, and `api_idempotency_records`. Meanwhile `test_migrations_and_sql.py` has zero Phase-3 migration assertions (`support_tickets` syntax error went uncaught offline).
3. **`[P3-AUDIT-L03]` No retention cleanup Beat task for expired `api_idempotency_records` (`backend/config/settings/base.py`; `billing/models.py`):** 24h expired keys accumulate monotonically (and compound `P3-AUDIT-C07`).
4. **`[P3-AUDIT-L04]` DLQ replay & Beat sweep rough edges (`backend/apps/outbox/services.py:373-433`; `apps/subscriptions/services.py:726-754`):** Calling `replay_dead_letter_event(..., actor_user_id=None)` from CLI discards the mandatory `--reason` audit entry; if daily Beat sweep skips days when `remaining_days <= 7`, `run_daily_subscription_sweep()` fires all three `45d`, `15d`, `7d` reminders in one run.
5. **`[P3-AUDIT-L05]` Stale / overstated assertions in Phase-3 closure documentation (`docs/11-project-management/PHASE_3_PROGRESS_REPORT.md:53`, `PHASE_3_SECURITY_REVIEW.md:12-13`, `PHASE_3_PROGRESS_REPORT.md:14-27`):**
   - `PHASE_3_PROGRESS_REPORT.md:53` misnames `0002_subscriptions_constraints_and_rls.py` as `0002_subscriptions_constraints_rls_and_lockdown.py`.
   - `PHASE_3_SECURITY_REVIEW.md:12` inaccurately claims `guard_billing_invoice_immutability` permits only valid `ISSUED -> PAID`, `ISSUED -> VOID`, or `pdf_file_id` backfill (in reality `NEW.status` is unchecked — see `H02`), and Phase-3 progress/security docs overstate PG 16 readiness before live PG 16 execution.

---

### INFORMATIONAL Observations

1. **Governance Placeholder Preservation Verified (`P3-AUDIT-I01`):** Specialist-pending commercial values (`tax_inclusive=False`, `gst_rate_bps=0`, `sac_code=""`, `MALWARE_SCAN_ENABLED=False` recorded as `SKIPPED`, `_DEV_FALLBACK_LIMITS` non-committed baseline) were preserved honestly without fabricating statutory rates or CA approvals.
2. **Strong Foundational Controls Already In Place (`P3-AUDIT-I02`):**
   - Modular monolith layer hierarchy enforced cleanly (`lint-imports` `5/5`).
   - `OutboxService.publish()` properly enforces `in_atomic_block`, per-consumer savepoints (`OutboxProcessedConsumer`), exponential jittered backoff, and 10s Beat fallback sweep.
   - `NotificationPreference` cleanly blocks muting `SYSTEM_BILLING` and `SECURITY` across model, service, and UI layers.
   - `DataExport` ZIP JSON archives omit `password_hash`, MFA secrets, and tokens, and enforce `410 EXPORT_EXPIRED`; `EXPIRED_RESTRICTED` write-block exemptions preserve billing/notifications/exports while `SUSPENDED`/`TERMINATED` tenants revoke sessions cleanly.
   - File upload validation checks extensions, `BLOCKED_EXTENSIONS`, 64KB chunked magic bytes + whole-stream SHA-256, and short-lived `60-300s` `Content-Disposition: attachment` download URLs.
   - `tenant_context()` cleanly restores `ContextVar` tokens in `finally:` and uses transaction-local `set_config(..., true)`.

---

## 8-Domain Audit Coverage Matrix

| # | Audit Domain | Key Findings Mapped | Status |
|---|---|---|---|
| 1 | **Multi-Tenancy & PostgreSQL Security** | `P3-AUDIT-C01`, `C05`, `H01`, `M01`, `M05`, `L02` | **HOLD** |
| 2 | **Transactional Outbox** | `P3-AUDIT-H06`, `M01`, `M05`, `L04` | **HOLD** |
| 3 | **Document Pipeline** | `P3-AUDIT-C05`, `H07`, `M04`, `M06` | **HOLD** |
| 4 | **Subscriptions & Quotas** | `P3-AUDIT-C03`, `C04`, `H03`, `H05`, `M02` | **HOLD** |
| 5 | **Billing, Invoices, Payments & Support** | `P3-AUDIT-C02`, `C06`, `C07`, `C08`, `H01`, `H02`, `H04`, `M03`, `M04`, `L03` | **HOLD** |
| 6 | **Notifications & Data Exports** | `P3-AUDIT-C05`, `H06`, `H08`, `H09`, `M03`, `L01` | **HOLD** |
| 7 | **Frontend & API Contract Consistency** | `P3-AUDIT-C09`, `H10`, `H11`, `M04`, `M07`, `M08` | **HOLD** |
| 8 | **Migrations & CI Compatibility** | `P3-AUDIT-C01`, `C09`, `L02`, `L05` | **HOLD** |

---

## Final Release Recommendation

**Verdict: `HOLD` — Do NOT stage, commit, push, or sign off Phase 3.**

Authorize a focused **Phase-3 Security, PostgreSQL 16 & Contract Remediation Cycle** addressing all **9 Critical** and **11 High** blockers (and prioritized Medium fixes) followed by an independent post-remediation audit before committing and triggering remote GitHub Actions PostgreSQL 16 + Playwright CI.
