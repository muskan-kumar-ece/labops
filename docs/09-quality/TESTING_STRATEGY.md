# LabOps — Testing Strategy Specification

**Document Status:** Active (Wave 6 — Quality Assurance; Phases 0–6 + Phase 7 `P7.1`/`P7.2` [`PR #36` `12d1da53`]/`P7.3`/`P7.4 Stage A+B` [`PR #38`/`#37` `main` `a2ff0a96`, CI `53331054872` `4/4` green]/`P7.6`/`P7.7` merged on `main`; `INNOVATION` Workflow A & genuine `OWNED_ONLY` Workflow C E2E added in Phase 7 closure remediation; **`P7.5` formally deferred under `GOV-024`**)
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 9.3`, `Sec 17`, `Sec 20`)  
**Architecture, DB & Security Contracts:** [SYSTEM_ARCHITECTURE.md](../01-architecture/SYSTEM_ARCHITECTURE.md) | [MULTI_TENANCY_SPECIFICATION.md](../01-architecture/MULTI_TENANCY_SPECIFICATION.md) | [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md) | [SECURITY_SPECIFICATION.md](../03-security/SECURITY_SPECIFICATION.md)  
**Companion QA Specs:** [ACCEPTANCE_CRITERIA.md](./ACCEPTANCE_CRITERIA.md) | [PERFORMANCE_REQUIREMENTS.md](./PERFORMANCE_REQUIREMENTS.md)

---

## 1. Purpose, Scope & Testing Philosophy

This specification defines the verification strategy across the LabOps modular monolith (`LabOps`, `ResearchOps`, `IndustryOps`, and Shared Core), ensuring tenant isolation, data integrity, concurrency safety, and functional reliability prior to pilot and commercial launches.

### Core Principles
- **Risk-Based Testing:** Highest test depth targets tenant boundary enforcement (RLS + composite FKs), authentication/RBAC, booking exclusion locks, atomic stock ledgers, subscription gating, and cross-module outbox flows.
- **Test Pyramid:** Fast unit tests (domain services, validators, UI components) form the broad base; real-PostgreSQL integration & API contract tests validate persistence, RLS, and transactions; curated Playwright E2E journeys verify end-to-end user paths.
- **Shift-Left Security Testing:** Static security linting, dependency audits, and non-superuser RLS isolation suites run on every pull request—not merely at pre-launch.
- **Automated Regression & Release Smoke:** Every bug fix requires a regression test; every staging/production deployment runs automated non-destructive health and auth smoke checks before traffic promotion.
- **UAT & Pilot Verification:** Institutional pilot administrators validate imported assets and real 3-module workflows in staging/pilot sandboxes prior to full cutover.
- **Tooling & Coverage Note (`GOV-014`, `GOV-032`, `GOV-034`, `2026-11-27`):** Test runners, CI quality/DAG tools (`pytest`, `Vitest`, `Playwright`, `ruff`, `mypy`, `import-linter`), and the `>= 85%` core backend + `100%` endpoint RBAC/RLS isolation coverage baseline are **Approved Engineering Baselines**.

---

## 2. Backend Testing (Django, DRF, PostgreSQL, Celery)

**Approved Tooling (`GOV-032`, `GOV-034`):** `pytest`, `pytest-django`, `factory_boy`, `freezegun` (time-based expiry/calibration/MoU testing), `hypothesis` (stock/quantity property tests), `import-linter` (module boundary DAG enforcement), `drf-spectacular --validate`.

| Layer / Domain | Mandatory Test Coverage |
|---|---|
| **Django Models & DB Constraints** | Field validations, `CHECK` constraints, `UNIQUE` tenant-scoped constraints, composite FKs, immutable triggers (`stock_transactions`, `audit_logs`, history tables) against **real PostgreSQL 16** |
| **Serializers & API Views** | Request schema validation, read-only `tenant_id` enforcement, `API_ERROR_HANDLING.md` envelope & error codes, pagination/filter allowlists, OpenAPI schema compliance |
| **Services & Business Logic** | All 25 lifecycles (`BUSINESS_LOGIC_SPECIFICATION.md`), state machine allowed/blocked transitions, `Idempotency-Key` replay & mismatch (`422`), `ScopeResolver` intersections |
| **Permissions & Auth** | Every endpoint tested across positive + negative roles (`AUTHENTICATION_AUTHORIZATION.md`), `GRANT`/`DENY` overrides (`DENY` wins), `HttpOnly` cookies, CSRF, refresh rotation & family revocation on reuse, mandatory admin MFA gates |
| **Tenant Context & RLS** | `TenantContextMiddleware`, `TenantScopedManager.for_tenant()`, transaction-local `SET LOCAL app.current_tenant_id`, zero session bleed across sequential requests on pooled connections |
| **Transactional Outbox & Celery** | Atomic commit/rollback (`outbox_events` never written on rolled-back tx), `claim_outbox_batch()` skipping locked rows, `outbox_processed_consumers` deduplication, exponential backoff, `DEAD_LETTER` transition |
| **Notifications & Analytics** | Recipient resolution by campus/dept scope, preference muting (while billing/security stay unmuted), `dedup_key` anti-spam, exact KPI formulas (`ANALYTICS_REPORTING_SPECIFICATION.md`) |
| **File Handling & Billing** | Presigner MIME/size limits, storage quota locks (`max_storage_bytes`), quarantine blocking downloads, CSV formula escaping, invoice immutability, `EXPIRED_RESTRICTED` write blocking vs. export access |

---

## 3. Frontend Testing (Next.js, React, TypeScript)

**Approved Tooling (`GOV-032` `2026-11-27`):** `Vitest` + `React Testing Library` (component/hook tests), `MSW` (Mock Service Worker for deterministic API envelope testing), `Playwright` (cross-browser E2E + mobile viewport + accessibility checks via `@axe-core/playwright`).

| Frontend Test Area | Required Scenarios |
|---|---|
| **UI Components & Forms** | `Design System` primitives, `react-hook-form` + `zod` client validation, mapping server `field_errors` & `error.code` envelopes (`BOOKING_CONFLICT`, `QUOTA_EXCEEDED`) |
| **Route Protection & Auth Flows** | SSR `(platform)/layout.tsx` redirecting `401` → `/login`, `MFA_ENROLLMENT_REQUIRED` → `/mfa`, `/q/{qr}` unauthenticated redirect preserving `?next=` |
| **Tenant Switching** | `WorkspaceSwitcher` clearing TanStack Query cache & refreshing SSR routes cleanly on switch (zero Tenant A flash) |
| **Permission-Aware Navigation** | Sidebar & CTA hiding/disabling per role permissions (plus verifying backend remains authoritative) |
| **Data Tables, Filters & URL State** | Debounced search, multi-facet filters synced to URL query params, server pagination, empty/loading/error states |
| **Dashboards & Responsive PWA** | `Recharts` containers rendering populated & zero-data states, `EXPIRED_RESTRICTED` read-only banners, mobile viewport (`360px`) stacked cards & QR scan UX |
| **Accessibility** | Automated `axe` checks targeting WCAG 2.2 AA (contrast, labels, keyboard focus trap on Dialog/Drawer, `aria-sort` tables) |

---

## 4. Database Testing (Real PostgreSQL Mandatory)

> **Mandatory Rule:** Database integration, RLS, `btree_gist` exclusion, composite FK, and concurrency tests **MUST execute against real PostgreSQL 16** using the non-owner, non-superuser **`labops_app`** role. **Never** use SQLite to validate PostgreSQL isolation or constraints.

### 4.1 Multi-Tenant Isolation Test Suite
Every Tier 2 and Tier 3 table must pass explicit cross-tenant attack simulations under `labops_app`:
1. **Unset / Empty Context (Fail-Closed):** Executing raw SQL or ORM query without `SET LOCAL app.current_tenant_id` returns `0` rows on `SELECT` and raises RLS violation (`42501`) on `INSERT`.
2. **Invalid Context:** Passing malformed or non-existent UUID yields `0` rows / blocked writes.
3. **Cross-Tenant Read/Update/Delete:** Authenticated Tenant A user querying, patching, or deleting Tenant B's UUID (assets, tickets, research projects, companies, MoUs, notifications, audit logs) receives `404 RESOURCE_NOT_FOUND` and mutates `0` rows.
4. **Cross-Tenant UUID Guessing & QR Scan:** Scanning Tenant B's `qr_identifier` while logged into Tenant A returns `404`.
5. **Cross-Tenant FK Injection:** Attempting raw SQL or API `POST` linking Tenant B's `laboratory_id`, `research_project_id`, `company_id`, or `student_profile_id` inside Tenant A fails both serializer checks and PostgreSQL composite FKs.
6. **Cross-Tenant File, Export, Analytics & Notifications:** Verifying Tenant A cannot presign/download Tenant B's `file_records` or `data_exports`, read Tenant B's cached KPIs, or dispatch notifications to Tenant B memberships.
7. **Platform Admin Privilege Boundary:** Verifying `labops_app` has `rolbypassrls = false` and cannot switch to `labops_platform_admin` or toggle any client-supplied GUC.

### 4.2 PostgreSQL Constraint Suite
- Composite FKs (`Tenant → Campus → Department → Laboratory → Asset`, `ResearchProject`, and planned M6.3 `mou_agreements.predecessor_mou_id -> mou_agreements(tenant_id, id) ON DELETE RESTRICT` + `fk_mous_campus_department`) reject mismatched `campus_id`/`department_id` or cross-tenant renewal chains.
- Partial unique indexes and normalized uniqueness (`uq_sub_active_per_tenant`, `uq_asset_active_custodian`, `uq_calib_latest`, `uq_maint_current_tech`, `uq_companies_tenant_name_lower`, `uq_mou_tenant_ref_lower` on `(tenant_id, LOWER(BTRIM(reference_number)))`, and planned M6.3 `uq_mou_predecessor` on `(tenant_id, predecessor_mou_id) WHERE predecessor_mou_id IS NOT NULL`).
- `CHECK` constraints (`bookings` exclusive target, `research_project_members` `num_nonnulls=1`, `billing_invoices` GST sum, `subscription_plans.includes_all_modules = true`, `BTRIM(mou_agreements.reference_number) <> ''`, planned M6.3 `chk_mou_dept_requires_campus` `department_id IS NULL OR campus_id IS NOT NULL` & `chk_mou_no_self_predecessor` `predecessor_mou_id IS NULL OR predecessor_mou_id <> id`, non-negative paise & stock quantities, strictly positive `sponsored_projects.sponsorship_amount_paise > 0`).
- Immutability triggers (`prevent_immutable_mutation()` + `REVOKE UPDATE, DELETE` [`+ TRUNCATE` on `mou_status_history`]) block `UPDATE`/`DELETE` on `stock_transactions`, `audit_logs`, `platform_audit_logs`, `asset_status_history`, `project_status_history`, `mou_status_history` (`TenantBaseModel` `changed_at`-only), and `funding_transactions`.
- `assets` deletion fails (`409` / `RESTRICT`) when any operational history exists.
- **Deferred M6.4 `student_internships.status` Default Reconciliation Migration Tests (PG16 `labops_migrator` + `labops_app`):** Verify existing `chk_student_internships_status` already accepts both `'IN_PROGRESS'` and `'OFFERED'`; execute forward migration (updating model/DB default prospectively from `'IN_PROGRESS'` to `'OFFERED'`) and reverse migration against pre-populated historical `'IN_PROGRESS'` records, confirming existing `'IN_PROGRESS'` rows are never rewritten/backfilled, existing records are preserved across both forward and reverse runs without data loss, and composite FKs, `FORCE RLS`, and `CHECK` constraints remain intact.

---

## 5. Booking Concurrency Testing

Executed via parallel threads/connections (`ThreadPoolExecutor` / `asyncio` against PostgreSQL):
1. **Overlapping `PENDING` Requests:** Two users request overlapping slots (`PENDING` allowed simultaneously).
2. **Simultaneous Approval Race (`EXCLUDE USING gist`):** Two concurrent `POST /bookings/{id}/approve/` requests for overlapping intervals on the same asset (or same lab) → **exactly 1 succeeds (`200`), 1 fails deterministically with `409 BOOKING_CONFLICT`**.
3. **`FOLLOW_LAB_LOCK` & `EXCLUSIVE_INDEPENDENT` Conflict Behavior (`GOV-009` `APPROVED`):** Parameterized test suite verifying `FOLLOW_LAB_LOCK` as default (`lock_contained_assets = true` / `booking_mode = 'FOLLOW_LAB_LOCK'`) as well as explicit `EXCLUSIVE_INDEPENDENT` overrides.
4. **Duplicate Submission & Cancellation Race:** Rapid double-click with same payload + cancellation racing with approval leave zero inconsistent `booking_approvals` or orphan locks.
5. **Maintenance Outage Race:** Transitioning asset to `UNDER_MAINTENANCE` during pending approval rejects approval (`400`/`409`) and sets `impact_flagged = true` on existing `APPROVED` bookings.

---

## 6. Inventory Concurrency Testing

1. **Simultaneous Stock Issues:** Ten concurrent threads issue `-5.000` units against an `inventory_balances.current_quantity = 20.000` row → `SELECT ... FOR UPDATE` serializes transactions cleanly: exactly 4 succeed (`balance_after = 15, 10, 5, 0`), 6 fail with `409 INSUFFICIENT_STOCK`; balance never goes negative and `SUM(stock_transactions.delta_quantity) == inventory_balances.current_quantity`.
2. **Concurrent Receipts + Adjustments:** Parallel receipt and approved `stock_adjustments` (`GOV-038` dual-actor maker-checker verified at both service `403` and PostgreSQL `chk_stock_adj_distinct_approver`) preserve exact additive ledger integrity; rolled-back transactions leave zero partial `stock_transactions` or stale `balance_after`. Partial PO receipts support multiple bounded increments up to `purchase_records.quantity`, and migration `labops/0004` forward/fail-closed-reverse guards are exercised against real PG 16 as `labops_migrator`.
3. **Idempotent Retry & Crash Recovery:** Across all 5 M4.5 mutating operations (`purchase-records/`, `stock-transactions/` direct & partial receipt, `stock-adjustments/`, `stock-adjustments/{id}/decide/`), suites verify missing/invalid `Idempotency-Key` (`400`, incl. whitespace/control chars), simulated pre-commit crash retry recovery (`500` rollback leaving key unpoisoned), replay (`X-Idempotent-Replay: true`), `422 IDEMPOTENCY_KEY_MISMATCH`, concurrent `Barrier` dedup, cross-endpoint isolation, and cross-tenant isolation. M4.6 bulk asset imports also verify `.xlsx` zip-bomb limits, `CWE-1236` neutralization, `GOV-003` quota rollback, and idempotent confirm.

---

## 7. Security Testing Matrix (Guided by OWASP ASVS / OWASP Top 10)

*Note: OWASP ASVS and OWASP Top 10 serve as engineering verification baselines; passing internal checks does not constitute external certification.*

| Threat / Scenario | Verification Test Case |
|---|---|
| **Broken Access Control / IDOR / Privilege Escalation** | Automated role matrix test iterating protected endpoints across unauthorized roles (`Lab Tech` patching roles, `Read-only` mutating assets, `Faculty` verifying own publication, `Student` role blocked in MVP) |
| **Cross-Tenant Access & Tenant Switch Abuse** | Tampering `X-Tenant-ID`, `?tenant_id=`, body `tenant_id`, or calling `/auth/switch-tenant/` for unowned tenant → `403` / ignored |
| **Auth Bypass, Session Fixation & Replay** | Expired JWT, tampered signature, replaying rotated `refresh_jwt` cookie (asserts whole `token_family_id` revoked), MFA bypass attempt on Owner/Admin/Platform Admin endpoints |
| **CSRF & CORS** | State-changing cookie request missing `X-CSRFToken` or originating from untrusted `Origin` → `403 CSRF_VALIDATION_FAILED` |
| **XSS & CSV Formula Injection** | Script payloads (`<script>`, SVG upload) blocked/escaped; exported CSV fields starting with `=`, `+`, `-`, `@` prefixed with `'` |
| **SQL Injection & SSRF** | Injection strings in search/filter/ordering query params (`ordering=;DROP TABLE`) rejected by allowlists; no unallowlisted outbound fetches |
| **File Upload & Malware** | Spoofed `.exe` renamed `.pdf` fails magic-byte verification (`415`); oversized file rejected; `QUARANTINED` file returns `403`/`404` on `/download-url/` |
| **Rate-Limit, Brute Force & Password Reset Abuse** | Exceeding `/auth/login/`, `/auth/mfa/verify/`, `/password-reset/request/` thresholds triggers `429` + `Retry-After`; reset never reveals email existence |
| **Insecure Logging & Secrets / Dependencies** | Log scraper test asserts zero JWTs, passwords, cookies, or `mfa_secret_encrypted` in Django stdout logs or Sentry test payloads; `pip-audit` & `npm audit` clean of high/critical CVEs |
| **Platform Admin Isolation** | Non-`is_platform_admin` or MFA-unverified Super Admin rejected (`403`) on `/api/v1/platform/*`; all valid actions emit `platform_audit_logs` |

---

## 8. Cross-Module Integration & Failure-Injection Testing

Automated integration tests verify all **5 Wave 4 workflows (`A`–`E`)** end-to-end plus fault injection:
- **Workflow A (Sponsored IoT Project — `M6-PO-05` & `M6-PO-10-A`–`F`: `P7.7` Limited Acceptance Merged [`PR #34`]; `P7.2 Stage 1` & `Stage 2` Implemented on Feature Branch Pending PG16 CI):** `P7.7` verified connected 4-module `FACULTY_RESEARCH` & `STUDENT_PROJECT` lifecycle (`Company` + `MoU` → `SponsoredProject` → atomic `ResearchProject` + `"Sponsored By"` integration summary `M6-PO-10-A6` + guide/0-seat student team/milestone → `LabOps` asset booking & `ISSUE` stock transaction → `VERIFIED` patent → `CollaborationOutcome`), atomic quota rollback (`403 QUOTA_EXCEEDED`), pre-resolution `GOV-004` fail-closed assertion, and strictly **telemetry-only M6.6 outbox events (`recipient_membership_ids: []`)**. **`P7.2 Stage 1` (`G4-Q7`, `test_phase3_g4q7_unit.py` / `test_phase3_g4q7_postgres.py` + CI Stage 7a step `# 10`):** verifies `subscriptions/0003` reversible migration assigning `LEGACY_UNKNOWN` to pre-existing rows while preserving `limit_value`/`is_unlimited`/`FORCE RLS`, removal of the `25` fallback on explicit commercial plans, fail-closed `update_tenant_subscription` & `verify_payment_transaction` safeguards, plan-sync override preservation, and idempotent/atomic `provision_innovation_entitlements` CLI execution (`--dry-run`, `--verify-only`, actor/reason validation, `PlatformAuditLog`, PG16 concurrency). **`P7.2 Stage 2` (`test_phase7_p72_stage2_unit.py`, `test_phase7_p72_stage2_postgres.py`, reconciled `test_phase5_m51/m52/m57_*`, `test_phase6_m66_stage2a_*`, `test_phase7_p77_workflow_a_postgres.py`, & frontend Vitest/Playwright updates):** verifies hardened `validate_entitlement_record_fields()` / `check_and_reserve_quota()` rejecting malformed provenance/booleans/`PLAN_DEFAULT + is_unlimited=True`, `max_innovation_projects -> count_innovation_projects` binding, inline `INNOVATION` `{DRAFT, PROPOSED}` unlock (still rejecting all `7` disallowed `initial_status` values `400`), `QUOTA_EXCEEDED` atomic rollback + same-`Idempotency-Key` retry vs `422 IDEMPOTENCY_KEY_MISMATCH` rotation, and PG16 `Barrier(2)` concurrency races (`[201, 403 QUOTA_EXCEEDED]`). *(Live PG16 execution & Playwright E2E CI for `P7.2 Stage 1 + Stage 2` remain pending before merge.)*
- **Workflow B (QR → Maintenance → Booking Impact → Restore — Merged `P7.3` [`PR #32`]):** Simulate worker crash mid-outbox notification → assert ticket & `impact_flagged` persist and Beat safety sweep redelivers notification idempotently.
- **Workflow C (Student Innovation Project — `P7.4 Stage A` [`PR #38`] & `Stage B` [`PR #37`] Merged on `main` `a2ff0a96`; Genuine `OWNED_ONLY` E2E Remediated):** Unit, PG16 (`test_phase7_p72_stage2_postgres.py`, `test_phase7_p74_workflow_c_postgres.py`), Vitest, and Playwright E2E suites (`phase7-p74-workflow-c.spec.ts` using genuine `ScopeLevel.OWNED_ONLY`, testing owned project access, unowned same-dept denial, blocked prefill, cross-campus/cross-tenant isolation, booking/cancellation review, and outbox draining) cover dedicated `max_innovation_projects` isolation (`G4-Q1`), uniform `NON_QUOTA_CONSUMING_PROJECT_STATUSES = {DRAFT, CANCELLED, REJECTED}` + `COMPLETED` retention (`G4-Q2`), slot release (`UNDER_REVIEW -> DRAFT/REJECTED`, `IN_PROGRESS -> CANCELLED`), full lifecycle `DRAFT → PROPOSED → UNDER_REVIEW → APPROVED → IN_PROGRESS → ON_HOLD → COMPLETED`, `.approve`/PI direct-start guards, LabOps booking linkability & `/bookings/bookable-assets/` OR RBAC, and `ResearchOps`/`LabOps` UI workflows *(with staging `G4-Q7` `--verify-only` check retained before live activation)*.
- **Workflow D (Internship — `P7.5`, `M6-PO-02`, `M6-PO-06`, & `M6-PO-08-A`–`D`; Nomination/Onboarding Remains Blocked Pending `GOV-024`):** Verify strict `industryops.internships.manage` exclusivity (`403` for `companies.view`, faculty mentors including `faculty_mentor_membership_id`, and `OWNED_ONLY`), narrow read-only `GET /api/v1/industryops/students/` scoping (`9` minimal academic fields only, `WITHDRAWN` blocked, zero cross-tenant/cross-campus leakage, zero company access), fail-closed legal gate blocking student nomination/onboarding pending `GOV-024` adult-eligibility verification (`M6-PO-08-A` — no `DOB`/checkbox verification, while officer opportunities remain manageable), `INACTIVE` company rejection, duplicate application (`409`), hard `openings_count` capacity concurrency (`SELECT FOR UPDATE` -> `FILLED`), explicit post-selection `OFFERED` creation rejecting non-`OFFERED` initial status (`400`) & PG16 forward/reverse migration preservation of historical `'IN_PROGRESS'` rows (`M6-PO-08-D`), PDF-only private S3 certificate security & upload-confirmation regression tests (`M6-PO-08-B`: unauthorized download incl. shared `/api/v1/documents/{file_id}/download-url/` bypass fix, malformed PDF with invalid `obj`/`endobj` structure/missing `%%EOF`/trailing data, truncated upload, spoofed `ContentType`/renamed non-PDF quarantined as `QUARANTINED`/`INFECTED` during `confirm_uploaded_document`, and unauthorized/missing target resource linking), strict `400` student `email`/`phone` rejection + zero student personal data outside `/students/`, and daily Beat deadline reminder suite covering all 12 `M6-PO-02` + `M6-PO-08-C` criteria (`application_deadline - 3 days <= tenant_local_today <= application_deadline` inclusive via configured IANA `tenants.timezone`, exact key `int_dl:{opportunity_id}:{application_deadline}:3d`, `4d`/past/`NULL`/`CLOSED`/`FILLED`/`CANCELLED` skip with no auto-closure, repeat Beat dedup, changed deadline new alert, `In-App` & `Email` at `Normal` priority, null vs non-null `department_id` officer scoping, `DENY` overrides/prefs, and outbox retry/`DEAD_LETTER`).
- **Workflow E (Multi-Campus University vs. Affiliated College — Merged `P7.6` [`PR #33`]):** Verify `campus_admin` isolation within 1 university tenant AND zero cross-tenant visibility across `institution_relationships`.
- **Outbox Fault Injection (`P7.7` PG16 Hardening Suite):** Simulated worker crash with expired `PROCESSING` lease reclaims cleanly after backoff without duplicating already-committed `outbox_processed_consumers` deliveries; multi-tenant batch isolates Tenant A downstream failure inside a savepoint so Tenant B succeeds under `FORCE RLS` without cross-tenant contamination; poison-pill `DEAD_LETTER` exhaustion stops re-claiming until explicit replay while committed sibling consumers stay deduplicated.

### 8.1 `M6.3` MoU Testing Matrix *(Merged on `main` [`PR #19`])*
Mandatory verification layers verified for M6.3 (`M6-PO-01` & `M6-PO-07` — unit/API in `test_phase6_m63_unit.py`, Vitest `phase6-m63-mous.test.tsx`, PG16 `test_phase6_m63_postgres.py`, & Playwright `phase6-m63-mous.spec.ts` passing in CI):
1. **Backend Unit Tests (`pytest`, `freezegun`):** All 12 lifecycle transitions & invalid transition rejections (`409`); `DRAFT`-start creation & `INACTIVE` company rejection; PDF-only `.pdf` + `application/pdf` MIME/extension validation; `D-02` metadata vs signed PDF permission checks (`companies.view` vs `.mous.manage` + `DENY` overrides); `D-07` `ScopeResolver` fail-closed visibility & dept->campus auto-resolution / mismatch rejection (`400`); exact boundary dates (`61d`, `60d`, `30d`, `7d`, `0d`, past due) evaluated in `tenants.timezone`; `/mous/expiring/` `end_date <= tenant_local_today + days` overdue inclusion.
2. **PostgreSQL 16 Migration, Constraint & Data Preservation Tests (`labops_migrator` + `labops_app`):** Forward/reverse additive M6.3 migration preserving pre-existing M6.1 rows, composite FKs, `uq_mou_tenant_ref_lower`, and immutable `mou_status_history`; DB constraint enforcement for `chk_mou_dept_requires_campus` (`department_id IS NULL OR campus_id IS NOT NULL`), `fk_mous_predecessor` (`ON DELETE RESTRICT`), `chk_mou_no_self_predecessor`, and `uq_mou_predecessor`.
3. **`FORCE RLS` Isolation Tests (`labops_app`):** Unset `app.current_tenant_id` fails closed; cross-tenant MoU read/patch/renew, signed PDF download, `mou_status_history` tamper (`UPDATE`/`DELETE`/`TRUNCATE`), and cross-tenant `predecessor_mou_id` FK injection blocked.
4. **Concurrency Tests (Multi-Thread PG16):** Simultaneous `POST /mous/{id}/renew/` calls -> 1× `201` + 1× `409`; simultaneous Beat expiry sweep invocations on the same threshold -> `SELECT FOR UPDATE` + `mou_exp:{mou_id}:{end_date.isoformat()}:{threshold}` yields exactly 1 `mou_status_history` entry and 1 outbox/notification delivery cycle.
5. **Notification & Outbox Integration Tests:** Dedicated `industryops.mou.expiring` formatter output; `tenants.timezone` boundary tests (UTC vs `Asia/Kolkata`); recipient resolution (`industry_relations_officer`, `institution_admin`, matching `campus_admin` for campus MoUs only; active user/membership + effective `.mous.manage`; `DENY` & out-of-scope exclusions); updated `end_date` re-alerting; per-tenant Beat exception isolation; exponential retry/`DEAD_LETTER`; empty-recipient recovery; `NotificationCategory.INDUSTRY_MOUS` preference honoring.
6. **Frontend Unit & Component Tests (`Vitest` + `RTL` + `MSW`):** MoU directory/detail rendering, `D-02` UI hiding/disabling signed PDF download & write/renewal controls for `companies.view`-only roles, `DRAFT`-only create & PDF-only activation validation, `/mous/expiring/` overdue badges, and successor renewal dialog.
7. **End-to-End Playwright & Accessibility Tests (`desktop 1280×800` + `mobile 390×844` + `@axe-core/playwright`):** Extended `Journey #15` covering `DRAFT` MoU creation, signed PDF upload/activation, `companies.view` negative download check, successor MoU renewal chain, and `0` serious/critical WCAG 2.2 AA violations.

### 8.2 `M6.5` Visits & Expert Sessions Testing Matrix *(Merged on `main` [`PR #21`, `fa02a290`, CI Run `50288600354` `4/4` Green])*
Verification layers covering M6.5 (`M6-PO-09-A`–`H` & 4 lifecycle rulings, zero DB migrations):
1. **Backend Unit Tests (`pytest`, `freezegun`):** Direct `COMPLETED` historical backfill (`summary`/count requirements, `AuditService` logs) vs `PLANNED`/`SCHEDULED` past-date rejection (`400`) & future `COMPLETED` block (`400`); naive `ExpertSession.session_date` rejection (`400`) & offset/`Z` parsing; `tenants.timezone` day-boundary `?date_from`/`?date_to` filtering; `participant_count = 0` & `attendee_count = 0` valid across all states (`>= 0` DB checks); `COMPLETED` controlled audited corrections with `expected_updated_at` (`400`/`409` on missing/stale, immutable status/org/company FKs); terminal `COMPLETED`/`CANCELLED` reopenings blocked (`409`); `DELETE` `405`; `INACTIVE` company block (`400`) + historical preservation; `15`-role + custom-role `D-02` RBAC matrix & `DENY` overrides; `faculty_member` / `OWNED_ONLY` self-ownership enforcement + peer block (`403`); active-tenant cross-scope partner linking (`Department` HOD/faculty referencing IRO company via `/companies/options/`) & standalone `Membership` eligibility without `FacultyProfile`; `D-04` doc fail-closed (`M6-PO-09-C`), zero P1 notification dispatch (`M6-PO-09-G`), & zero student PII (`GOV-024`).
2. **PostgreSQL 16 `FORCE RLS`, Concurrency & Isolation Tests (`labops_app`):** Unset `app.current_tenant_id` returns `0` rows; cross-tenant GET/PATCH returns `404`; composite FKs block cross-tenant `company_id`/`department_id`/`membership_id`; DB `CHECK` (`chk_visits_participants_nonneg`, `chk_sessions_attendees_nonneg`) rejects `< 0`; concurrent `PATCH` updates under `SELECT ... FOR UPDATE` enforce `expected_updated_at` `409`; `Idempotency-Key` replay/mismatch `422`.
3. **Frontend Unit & Component Tests (`Vitest` + `RTL` + `MSW`):** `/industryops/visits` and `/industryops/expert-sessions` rendering, permission-aware nav & button visibility (`.visits.manage`, `.companies.manage`, `.companies.view`), backfill vs forward schedule date guards, controlled `COMPLETED` correction conflict UX (`409`), loading/empty/populated/error states, zero `PSC-07`/`08` inputs.
4. **End-to-End Playwright & Accessibility Tests (`desktop 1280×800` + `mobile 390×844` + `@axe-core/playwright`):** Extended `Journey #15` M6.5 Visits & Sessions spec covering scheduling, `COMPLETED` historical backfill, controlled audited corrections, `.companies.view` negative write checks, `faculty_member` self-scoping, and `0` serious/critical WCAG 2.2 AA violations.

### 8.3 `M6.6` Stage 2 Testing Matrix *(Implemented & Merged in `PR #25`, `PR #26`, `PR #28`)*
**Delivery evidence on `main` (`f3c8b5fa`, CI Run `50656859895` `4/4` Green; audited in [M6_8_PHASE_6_CLOSURE_REPORT.md](../11-project-management/M6_8_PHASE_6_CLOSURE_REPORT.md)):** Stage 1 (`test_phase6_m66_sow_scope_unit.py` / `_postgres.py`, `PR #23`), Stage 2A (`test_phase6_m66_stage2a_unit.py` / `_postgres.py`, `PR #25`), Stage 2B (`0006_collaboration_outcome_org_scope`, `test_phase6_m66_stage2b_unit.py` / `_postgres.py`, `PR #26`), and Stage 2C (`phase6-m66-sponsored-projects-outcomes.test.tsx`, Playwright `phase6-m66-sponsored-projects-outcomes.spec.ts`, `PR #28`) plus `M6.7` dashboard (`test_phase6_m67_*`, `phase6-m67-*`, `PR #29`) and `M6.8` closure acceptance (`test_phase6_m68_acceptance_unit.py`) satisfy the `M6-PO-05` & `M6-PO-10-A1`–`F3` verification matrix below:
1. **Backend Unit Tests (`pytest`, `freezegun`):** Bounded `create_project_for_sponsorship(...)` (`A1`: `.sponsored_projects.manage` succeeds without `researchops.projects.create`; `/researchops/*` still `403`; `OWNED_ONLY`, scope escapes, & non-`DRAFT` `INNOVATION` blocked `GOV-004`); strict `15`-role + `DENY` matrix for `.sponsored_projects.manage` (`A2`/`A4`/`A5`) vs scoped `CollaborationOutcome` reads (`A3`: `.outcomes.manage`, `department_head`, `research_coordinator`, `research_director`, `auditor` without financials); `B1`/`B2`/`B2-C1` hybrid org scope & single-scope consistency (incl. negative company-owner/city inference); `C1-B` all 3 inline types & `C2-B` selector statuses incl. direct `COMPLETED` backfill (`CANCELLED`/`REJECTED` excluded); `D1-B`/`D2-A` creation/lifecycle + `ACTIVE` amendment (`expected_updated_at` + audited `amendment_reason`); `D3` non-`INACTIVE` company & enclosing MoU; `D4-A`/`A5` regression coverage preserving Stage 1 `/sow/upload-url/` & `/sow/confirm/` PDF-only + `require_complete_pdf=True` (rejecting `sow`/`sponsored_project` on generic `/documents/upload-url/`, `/documents/{file_id}/confirm/`, and `/companies/{id}/documents/`, retaining shared `/documents/{file_id}/download-url/` behind `.sponsored_projects.manage` + sponsorship org scope, preserving `company`/`mou`/`certificate` flows, & failing closed on unknown/unlinked/outcome resources in `industryops/services/documents.py`); `E1-A`/`E2-A`/`E3`/`E4-A` `VERIFIED`-only pub/patent links, manual/aggregate non-PII `PLACEMENT_CONVERSION` decoupling, & deferred outcome docs; `F1-A`/`F2`/`F3-B` mandatory `Idempotency-Key` (`400`/`422`) & telemetry-only outbox events (`recipient_membership_ids: []` -> `0` user notifications/emails, zero amount/SOW/PII).
2. **PostgreSQL 16 Migration, Constraint, `FORCE RLS` & Concurrency Tests (`labops_migrator` + `labops_app`):** Stage 1 SponsoredProject migration `0005_sponsored_project_org_scope` is already merged and covered by Stage 1 PG16 tests; Stage 2B forward/reverse additive CollaborationOutcome migration (`_temporary_owner_policies` backfill, `chk_outcomes_dept_requires_campus`, composite org FKs `ON DELETE RESTRICT`) must preserve M6.1–M6.6 Stage 1 rows & `FORCE RLS`; `D-07` non-widening (`TENANT` sees `(NULL, NULL)` legacy; non-`TENANT` excluded); `labops_app` unset GUC `0` rows & cross-tenant `404`/composite FK rejections; concurrent `POST` link & `ACTIVE` amendment race (`SELECT FOR UPDATE` / advisory lock / `uq_sponsored_research_project` `409`).
3. **Frontend Unit & Component Tests (`Vitest` + `RTL` + `MSW`):** `/industryops/sponsored-projects`, `/industryops/sponsored-projects/[id]`, `/industryops/outcomes`, & `/industryops/outcomes/[id]` rendering, permission-aware controls (`A2`/`A3`/`A4`/`A5`), XOR existing vs inline project drawer, `ACTIVE` `amendment_reason` modal & `409` conflict UX, PDF-only SOW controls, `VERIFIED`-only output pickers, zero M6.6 "Sponsored By" badge on `/researchops/projects/[id]` (`A6`), loading/empty/populated/error states.
4. **End-to-End Playwright & Accessibility Tests (`desktop 1280×800` + `mobile 390×844` + `@axe-core/playwright`):** `Journey #16` M6.6 sponsorship/SOW/outcome lifecycle, `companies.view` negative checks, `COMPLETED`/`CANCELLED` immutability, & `0` serious/critical WCAG 2.2 AA violations.

---

## 9. End-to-End Playwright User Journeys (20 Critical Paths)

Automated browser suite (desktop `1280×800` + mobile `390×844`):
1. Platform Admin institution onboarding & initial invoice issuance
2. Institution Owner invite acceptance & mandatory first-login TOTP MFA enrollment
3. Staff invitation acceptance & custom role assignment
4. Multi-tenant user workspace switching (`WorkspaceSwitcher`)
5. Campus & department creation
6. Laboratory creation & in-charge assignment
7. Equipment asset registration + QR label generation
8. Mobile viewport authenticated QR scan lookup (`/q/{qrIdentifier}`)
9. Booking request & Lab Manager approval (plus conflict error display)
10. Fault report via QR → technician assignment → repair expense log → verification & closure
11. Consumable receipt, issue linked to research project, and low-stock warning
12. CSV/Excel asset bulk import dry-run preview & commit
13. Research project creation (`FACULTY_RESEARCH` / `STUDENT_PROJECT` / `INNOVATION`)
14. Guide assignment, team setup (`student_profiles`), and milestone completion
15. Industry company portfolio (`M6.2`: non-login contacts, `409 RESOURCE_IN_USE`, create-only interactions, `M6-PO-04` quota & `D-04` PDF upload in `phase6-m62-companies.spec.ts`) + **M6.3 MoU Extension:** `DRAFT` MoU registration, PDF-only activation, `D-02` metadata vs signed PDF download authorization, `D-07` campus/dept scope, expiring alerts, and successor renewal flow (`M6-PO-07`, `phase6-m63-mous.spec.ts`) + **M6.5 Visits & Sessions Extension (`§8.2`, `phase6-m65-visits-expert-sessions.spec.ts`):** `PLANNED`/`SCHEDULED` creation, direct `COMPLETED` historical backfill, controlled `expected_updated_at` corrections, `faculty_member` self-scoping & `.companies.view` read-only checks (`M6-PO-09`)
16. Industry-sponsored project (`M6.6`: bounded `create_project_for_sponsorship`, SOW PDF, `VERIFIED` outcome link, telemetry-only outbox) & Phase-7 linked ResearchOps/LabOps booking flow (`A6` badge in Phase 7)
17. Officer-managed internship opportunity creation (`M6-PO-08` compliant), `M6-PO-08-A` fail-closed `GOV-024` nomination/onboarding block notice (and post-clearance selection `→` explicit `OFFERED` completion conversion)
18. Bank transfer UTR submission & Platform Admin payment verification activating subscription
19. Post-grace `EXPIRED_RESTRICTED` state blocking operational writes while allowing read & `data_exports`
20. Unified institutional dashboard & CSV/PDF report export download

---

## 10. CI Quality Gates (GitHub Actions — Proposed Pipeline)

| Stage | Checks | Blocking Gate? |
|---|---|---|
| 1. Formatting | `ruff format --check` (backend), `prettier --check` (frontend) | **Blocking** |
| 2. Linting | `ruff check`, `eslint` | **Blocking** |
| 3. Static Type Checking | `mypy` / `pyright`, `tsc --noEmit` | **Blocking** |
| 4. Backend Unit & Boundary Tests | `pytest` unit suite + `import-linter` module DAG checks | **Blocking** |
| 5. Frontend Unit Tests | `vitest` + `React Testing Library` | **Blocking** |
| 6. PostgreSQL Integration & RLS Tests | Real PostgreSQL 16 service container running as non-superuser `labops_app` (Stage 7a populated rollback across `83` domain tables / `76` `FORCE RLS` tables incl. Phase-6 `M6.1` `industryops` + Stage 8 `pytest --reuse-db` constraints, concurrency, outbox) | **Blocking** |
| 7. Security & Dependency Checks | `bandit`, `pip-audit`, `npm audit`, secret scan (`gitleaks`), Django `manage.py check --deploy` | **Blocking (Critical/High)** |
| 8. API Contract Validation | `python manage.py spectacular --validate --fail-on-warn`, semantic OpenAPI drift gate (`python scripts/check_openapi_drift.py`), & frontend TypeScript AST codegen parity gate (`npm run api:generate` regenerated, `npm run api:check` verified) | **Blocking** |
| 9–10. App Builds | `next build` + backend container/package build | **Blocking** |
| 11. E2E Playwright Suite | Desktop + mobile Playwright + `@axe-core` suite executed initially and with `--repeat-each=3 --retries=0` using isolated per-spec/dynamic TOTP users (`CI` secrets masked via `::add-mask::`) | **Blocking on Release / Main / `feat/**`** |
| 12–13. Artifacts & Deployment | Versioned container/image artifact + manual approval for Production | **Blocking** |

*(Approved Coverage Gate (`GOV-014` **`APPROVED`** `2026-11-27`): `>= 85%` line/branch coverage across core backend service modules [`core`, `accounts`, `organizations`, `permissions`, `subscriptions`, `billing`, `documents`, `outbox`, `labops`, `researchops`, `industryops`] and `100%` of API endpoints covered by RBAC & PostgreSQL RLS isolation tests.)*

---

## 11. Test Data Management

- **Synthetic Only:** Test suites use deterministic `factory_boy` / Faker-generated Indian institutional fixtures (`"Aarav Sharma"`, synthetic `TEST-LAB-01`, synthetic GSTIN format placeholders).
- **Strict Production Isolation:** Real student, faculty, or corporate PII from pilot/production tenants **must never** be copied into automated test suites, local laptops, or staging environments without an approved anonymization pipeline (`DATA_PRIVACY.md`).
