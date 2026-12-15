# LabOps — Implementation Roadmap

**Document Status:** Active (Wave 7 — Implementation Readiness & Project Management)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 17`, `Sec 18`, `Sec 24`)  
**Upstream Contracts:** [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) | [SYSTEM_ARCHITECTURE.md](../01-architecture/SYSTEM_ARCHITECTURE.md) | [MODULE_DEPENDENCIES.md](../01-architecture/MODULE_DEPENDENCIES.md) | [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) | [API_SPECIFICATION.md](../05-api/API_SPECIFICATION.md) | [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md)

> **Planning & Governance Disclaimer:** Phases below represent a **dependency-ordered engineering sequence**, **not** committed calendar dates, approved budgets, or staffed headcount schedules. While the Master PRD sets an aggressive **`12-week` initial development target**, actual execution dates depend on staffing and explicit sign-offs across open **`PROPOSED`** and **`UNRESOLVED`** gates listed in Section 2.

---

## 1. Strategic Sequencing & Dependency Logic

LabOps is **one unified modular monolith** (`Django + DRF`, `Next.js App Router`, shared `PostgreSQL 16` with `FORCE RLS`, `Celery + Redis`, private S3 storage) delivering **LabOps**, **ResearchOps**, and **IndustryOps** together under a single all-in-one annual subscription (`ACCEPTED`).

### Key Structural Adjustments from `Master PRD Sec 17`
Based on `MODULE_DEPENDENCIES.md` and `INTEGRATION_ARCHITECTURE.md`:
1. **Layering Precedence:** Shared Core (`Phase 1`–`Phase 3`) precedes operational modules (`Phase 4`–`Phase 6`).
2. **`ResearchOps` Service Contract Sequencing (`GOV-036` `APPROVED` `2026-12-01`):** Because `LabOps` (`bookings.research_project_id`, `stock_transactions.research_project_id`) and `IndustryOps` (`sponsored_projects`, `internship_applications`, `collaboration_outcomes`) depend cleanly on read/service interfaces in `researchops` (`Layer 2B`), minimal foundational `researchops.ResearchProject` schema/RLS and read-only selectors land in **Phase 4 startup (`M4.1`/`M4.2`)** solely for LabOps composite-FK referential integrity, leaving `researchops` dependency-free of `labops`/`industryops` and deferring all Phase-5 ResearchOps workflows/UI/dashboards cleanly.
3. **Commercial Quota Guard Before Operational Modules:** Subscription & entitlement enforcement structures (`Phase 3`) precede operational module builds so quota checks (`max_laboratories`, `max_assets`, `max_research_projects`, `max_companies`, `max_storage_bytes`) and `EXPIRED_RESTRICTED` guards compile cleanly once rather than retrofitting later.

```mermaid
flowchart LR
    P0["Phase 0\nSetup & CI"] --> P1["Phase 1\nDB & Multi-Tenancy"]
    P1 --> P2["Phase 2\nAuth, RBAC & Platform Admin"]
    P2 --> P3["Phase 3\nShared Services & Billing Foundations"]
    P3 --> P4["Phase 4\nLabOps MVP"]
    P3 --> P5["Phase 5\nResearchOps MVP"]
    P5 --> P6["Phase 6\nIndustryOps MVP"]
    P4 --> P7["Phase 7\nCross-Module Workflows A-E"]
    P5 --> P7
    P6 --> P7
    P7 --> P8["Phase 8\nAnalytics & Reporting"]
    P8 --> P9["Phase 9\nQA, Security & DR Hardening"]
    P9 --> P10["Phase 10\nPilot & Production Launch"]
```

---

## 2. Decision & Approval Gates Controlling Execution

No engineering phase may ship unapproved defaults silently into production. Unresolved items are tracked under standard Wave 7 labels:

| Unresolved / Proposed Item | Governance Label | Blocked Phase(s) |
|---|---|---|
| Cloud hosting pattern (`Option A` / India residency / SMTP / Sentry / WAL PITR) adopted; **concrete vendor contracts, region IDs, retention & RPO/RTO SLA targets (`PROPOSED — VALIDATION REQUIRED`)** (`GOV-026`–`031`) | **`PENDING`** / **`REQUIRES PROCUREMENT + PHASE 9 DR VALIDATION`** | `Phase 9` (Staging stress/DR), `Phase 10` (Production provisioning) |
| API/dashboard latency benchmarks & `8h/day` utilization default (`PERFORMANCE_REQUIREMENTS.md §2`, `GOV-013`) | **`PENDING` (`PROPOSED — VALIDATION REQUIRED`)** | `Phase 9` (`k6` empirical release validation), `Phase 8` config default validation |
| Commercial pricing & limits (`GOV-001`–`005`): models/tiers/add-ons/project-separation/`15d` restricted grace **APPROVED**; **actual prices, add-on rates, numeric quotas, `INNOVATION` quota rule & post-grace suspension policy remain unresolved** | **`PENDING` Sub-Decisions** (`GOV-001`–`005`) | `Phase 10` (Commercial billing & live pilot plan seeding; code builds config-driven from `Phase 3`) |
| `tax_inclusive = false` (`GOV-006` PO Approved); **`gst_rate_bps`, `sac_code`, CA GST review & statutory retention (`GOV-006`–`008`)** | **`PENDING SPECIALIST REVIEW`** *(CA / Legal Review)* | `Phase 10` (Paid invoicing launch) |
| `FOLLOW_LAB_LOCK` booking default (`ADR-011`, `GOV-009`), `PSC-01`–`PSC-09` P1 deferral (`GOV-010`), `>=85%` coverage (`GOV-014`), testing/linting/`k6`/`TanStack Query`/`UUIDv7` (`GOV-032`–`035`), Design tokens (`GOV-011`) | **`APPROVED` (`2026-11-27`)** | **Unblocked** — Ready for `Phase 0`–`Phase 4` engineering execution |
| Proposed RBAC additions (`API_SPECIFICATION.md §10`, `GOV-015`), Access JWT (`15m`)/Refresh (`7d`) TTLs, rate limits, ClamAV policy (`GOV-016`–`019`) | **`PENDING SPECIALIST REVIEW`** *(Security Owner)* | `Phase 2`, `Phase 3` (Documents), `Phase 9` (Security sign-off) |
| Brand trademark clearance (`GOV-012`), DPDP Privacy Policy, Terms of Service, DPA, Subprocessor Register, minor (`<18`) clauses, breach SLA (`GOV-020`–`025`) | **`PENDING SPECIALIST REVIEW`** *(Legal Counsel)* | `Phase 10` (External pilot onboarding & public launch) |

---

## 3. Dependency-Ordered Phase Specifications

### Phase 0 — Project Setup and Engineering Foundation

| Field | Specification |
|---|---|
| **Phase ID** | `PHASE-0` |
| **Objective** | Establish monorepo/project layout, locked toolchains, containerized PostgreSQL 16 + Redis dev parity, environment validation stubs, and blocking CI checks without weakening production parity. |
| **Scope** | Repository structure, local Python/Django + Next.js/TypeScript setup, PostgreSQL 16 w/ `btree_gist` & 3 DB roles (`labops_migrator`, `labops_app`, `labops_platform_admin`), Redis 7+, local S3-compatible emulator (MinIO), `import-linter` contract skeleton, `drf-spectacular` config, CI lint/type/test pipeline (`PROPOSED` tools in `TESTING_STRATEGY.md`). |
| **Dependencies** | None (Specification Waves 0–6 active). |
| **Backend work** | Bootstrap Django + DRF modular monolith layout (`config/`, `apps/`), health endpoints (`/health/live/`, `/health/ready/`), fail-fast `AppConfig.ready()` env validator, custom JSON exception handler matching `API_ERROR_HANDLING.md`, base `TenantScopedModel` & `TenantScopedManager`. |
| **Frontend work** | Bootstrap Next.js App Router + strict TypeScript + Tailwind CSS + initial `shadcn/ui` primitives + Design System CSS custom properties (`PROPOSED` tokens in `DESIGN_SYSTEM.md`), `openapi-typescript` codegen pipeline stub, Vitest + Playwright harness. |
| **Database work** | Local PostgreSQL 16 init script installing `btree_gist`, creating non-superuser `labops_app` (`NOBYPASSRLS`), `labops_migrator`, and `labops_platform_admin`, PgBouncer local transaction-pool config test. |
| **Security work** | Pre-commit/CI `gitleaks`, `bandit`, `ruff`, `eslint`, `.gitignore` blocking `.env`/secrets, zero secrets in `NEXT_PUBLIC_*`, `DEBUG=False` guard. |
| **Testing work** | Smoke CI pipeline executing dummy `pytest` against real PG 16 as `labops_app`, `vitest`, `tsc --noEmit`, `import-linter`, and `spectacular --validate`. |
| **Deliverables** | Runnable local workspace, passing skeleton CI workflow, generated base OpenAPI schema, baseline Design System UI kit. |
| **Exit criteria** | Fresh engineer boots full stack locally; CI passes lint/typecheck/DAG checks/PG-16 `labops_app` verification (`rolbypassrls = false`). |
| **Risks** | Developer machines skipping PostgreSQL 16 for SQLite (mitigated by strict prohibition in CI and dev tooling); local S3 CORS mismatch. |
| **Approval dependencies** | Engineering alignment on `PROPOSED` dev/CI tools (`pytest`, `Vitest`, `Playwright`, `ruff`, `import-linter`, TanStack Query). |

#### Phase 0 Exit-Criteria Verification Matrix (`2026-11-28`)
*(Full evidence ledger: [PHASE_0_RUNTIME_VERIFICATION_REPORT.md](./PHASE_0_RUNTIME_VERIFICATION_REPORT.md))*

| Exit Criterion | Status | Exact Blocker / Evidence | Required Action | Responsible Party | Blocks `PHASE-1`? |
|---|---|---|---|---|---|
| Monorepo layout, Django/DRF + Next.js static checks, unit suites, security audits & OpenAPI codegen (`ruff`, `mypy`, `lint-imports`, `bandit`, `pip-audit`, `eslint`, `tsc`, `vitest`, `next build`, `npm audit`) | **`PASSED`** | Locally executed and verified exit `0` across backend and frontend | Re-run cleanly on every PR in CI | Engineering | No *(Cleared)* |
| Fresh engineer boots full Docker/PostgreSQL 16/Redis/MinIO/PgBouncer stack locally (`docker compose up -d`, `01-init-roles-and-extensions.sql`, `migrate`, `runserver`) | **`BLOCKED`** | Docker Desktop, WSL2 Linux distro, PostgreSQL 16, and Redis are absent on verification host; `manage.py runserver` fails at `check_migrations()` | Install WSL2 distro + Docker Desktop (or native PG 16 + Redis), run Compose stack & apply `01-init-roles-and-extensions.sql` | Workstation / SRE / Dev Lead | **Yes** |
| Real PostgreSQL 16 role, extension (`btree_gist`, `pgcrypto`), migration consistency & RLS integration (`test_postgres_rls.py`) | **`BLOCKED`** | `pytest -m postgres_rls` fails with `psycopg.errors.ConnectionTimeout` on `localhost:5432` | Run Stage 6–8 in Docker PG 16 or GitHub Actions runner against `test_labops_ci` under `labops_app` | SRE / Backend Lead | **Yes** |
| Full-stack Playwright E2E smoke suite (`npm run test:e2e`) desktop + mobile Chromium | **`FAILED` / Partial** | UI/WCAG & frontend 404 passed (`4/4`); API-proxy health & JSON error checks failed `500` (`4/4`) because Django dev server cannot start without PG 16 | Boot Docker PG 16 + Redis, run `runserver` + `next start`, re-run `npm run test:e2e` | Frontend / QA / Dev Lead | **Yes** *(for full-stack baseline)* |
| GitHub Actions CI workflow (`.github/workflows/ci.yml`) remote execution | **`NOT RUN`** | Local-only repository (`no remote` configured); workflow audited statically and fixed for `test_labops_ci` + `labops_migrator` vs `labops_app` role split + `e2e-smoke` job | Push authorized repo to GitHub and verify green `backend-checks`, `frontend-checks`, `e2e-smoke`, and `secret-scan` | Engineering Lead | **Yes** |

---

### Phase 1 — Database and Multi-Tenant Foundation

| Field | Specification |
|---|---|
| **Phase ID** | `PHASE-1` |
| **Objective** | Implement the core 81-table DDL hierarchy foundations, PostgreSQL `FORCE ROW LEVEL SECURITY`, transaction-local tenant binding, PgBouncer safety, and immutable audit primitives. |
| **Scope** | Shared Core tables (Tier 1 & Tier 2/3 foundations: `users`, `user_sessions`, `permissions`, `tenants`, `campuses`, `departments`, `memberships`, `invitations`, `roles`, `role_permissions`, `membership_roles`, `membership_permissions`, `institution_relationships`, `audit_logs`, `platform_audit_logs`), `UUIDv7` PKs, composite FKs, `SECURITY DEFINER` pre-tenant functions, and DB connection routers. |
| **Dependencies** | `PHASE-0`. |
| **Backend work** | `TenantContextMiddleware`, `tenant_context(tenant_id)` context manager (`SELECT set_config('app.current_tenant_id', %s, true)`), `DATABASES['platform_admin']` Django router, immutable `AuditService.log(...)`, redacted logging filter. |
| **Frontend work** | Base error/loading/empty states, structured API envelope error mapper (`API_ERROR_HANDLING.md`). |
| **Database work** | Author initial schema migrations under `labops_migrator`; apply `ENABLE` + `FORCE ROW LEVEL SECURITY` (`AS RESTRICTIVE FOR ALL TO labops_app`) across Tier 2/3 tables; create `prevent_immutable_mutation()` trigger + `REVOKE UPDATE, DELETE` on `audit_logs`/`platform_audit_logs`; enforce `Tenant -> Campus -> Department` composite FKs; create `auth_get_user_memberships` and `auth_lookup_invitation`. |
| **Security work** | Reject/ignore client `X-Tenant-ID`/`?tenant_id=`; ensure zero `app.is_platform_admin` GUC exists; test PG fail-closed behavior (`NULLIF` returns empty set / blocks inserts when unset). |
| **Testing work** | Cross-tenant isolation suite under `labops_app`, PgBouncer transaction-mode session bleed test across sequential tenant requests, composite FK violation tests, immutability trigger tests. |
| **Deliverables** | Migrated Tier 1–3 foundation schema, verified `TenantContextMiddleware`, passing non-superuser RLS isolation test suite. |
| **Exit criteria** | Zero failing RLS isolation tests; Tenant A queries under Tenant B context return 0 rows (`404`); cross-tenant FK injection rejected by PostgreSQL. |
| **Risks** | Django model defaults bypassing `SET LOCAL` outside explicit `transaction.atomic()`; migrations accidentally granting table ownership to `labops_app`. |
| **Approval dependencies** | Confirmation of `UUIDv7` & trigger-based immutability implementation defaults (`DATABASE_CONSTRAINTS.md`). |

#### Phase 1 Closure & Verification Matrix (`2026-11-29` — Formally Closed & Approved for Phase-2)
*(Baseline strategy: [PHASE_1_PROGRESS_REPORT.md](./PHASE_1_PROGRESS_REPORT.md) · Remediation: [PHASE_1_REMEDIATION_REPORT.md](./PHASE_1_REMEDIATION_REPORT.md) · Live Cloud Acceptance: [PHASE_1_LIVE_INFRASTRUCTURE_ACCEPTANCE_REPORT.md](./PHASE_1_LIVE_INFRASTRUCTURE_ACCEPTANCE_REPORT.md) · GitHub CI Execution: [PHASE_1_GITHUB_CI_EXECUTION_REPORT.md](./PHASE_1_GITHUB_CI_EXECUTION_REPORT.md))*

> **Formal Phase-1 Closure (`2026-11-29`):** Following green GitHub Actions CI Run [`46237235233`](https://github.com/muskan-kumar-ece/labops/actions/runs/46237235233) on `origin/main` (`5583693b596dcc3ee4b5bbbfd42164c27af98f70`) alongside verified Neon PG `18.7` + Upstash Redis TLS live dev infrastructure, **Phase-1 is formally closed (`PASS`)** with Product Owner authorization to begin **Phase-2**. All external specialist approvals (`GOV-006`–`008`, `GOV-012`, `GOV-015`–`025`), vendor/numeric commercial locks (`GOV-003`, `GOV-013`, `GOV-026`–`031`), and full production readiness gates remain open in [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`1 PASSED | 0 FAILED | 8 IN PROGRESS | 26 NOT STARTED | 8 BLOCKED`).

| Verification Gate | Status | Exact Verified Evidence |
|---|---|---|
| **Phase-1 technical implementation** | **PASS** | `15` Shared Core Tier 1–3 tables, reversible migrations, `TenantContextMiddleware`, `VerifiedSessionTenantMiddleware`, `PlatformControlPlaneRouter`, and `AuditService` redaction (`ruff`, `mypy` 87 files, `import-linter` 5 contracts, `bandit`, `pip-audit`, OpenAPI `--fail-on-warn`) |
| **PostgreSQL 16 CI verification** | **PASS** | GitHub Actions `postgres:16-alpine` (`PostgreSQL 16.16`) initialized `labops_ci` & `test_labops_ci` with `btree_gist`, `pgcrypto`, `labops_migrator`, `labops_app`, and `labops_platform_admin` (`Stage 6`, `Stage 7b`, `Stage 8` in Run `46237235233`) |
| **RLS integration tests** | **PASS** | Real PostgreSQL `16.16` `TestPostgresRLSIntegration` (`FORCE RLS` across 11 tenant tables, fail-closed `0`-row checks, cross-tenant `INSERT`/`UPDATE`/`DELETE` blocks, composite FKs, `H-04` triggers, immutable audit logs, savepoint recovery) + 74 unit tests = **`76 passed, 6 deselected`** (`91%` coverage) |
| **Migration rollback** | **PASS** | Ordered rollback `audit zero` -> `permissions zero` -> `organizations 0001` -> `H-05` privilege revocation check -> `organizations zero` -> `accounts zero` -> full re-apply onto `labops_ci` and `test_labops_ci` (`Stage 7a`, Run `46237235233`) |
| **Redis integration** | **PASS** | CI `Redis 7.4.12` (`REDIS_URL` `/0` + `CELERY_BROKER_URL` `/1` ping & `/health/ready/` `"status":"ready"`) + live Upstash TLS `rediss://` cache & Celery worker task execution |
| **Frontend & Playwright** | **PASS** | Prettier, ESLint, `tsc --noEmit`, Vitest (`6/6`), `npm audit` (`0` CVEs), `next build`, and full-stack Playwright **`8 passed (3.3s)`** across desktop & mobile Chromium with `@axe-core/playwright` (`0` WCAG serious/critical violations) |
| **Gitleaks** | **PASS** | `gitleaks/gitleaks-action@v2` + full repository history scan (`6 commits`, `2.26 MB`, **`no leaks found`**) with two verified Phase-0 doc prose false positives fingerprinted cleanly in `.gitleaksignore` |

---

### Phase 2 — Authentication and Platform Governance

| Field | Specification |
|---|---|
| **Phase ID** | `PHASE-2` |
| **Execution Status** | **`FORMALLY CLOSED (PASS — 2026-11-29)` (see [PHASE_2_FORMAL_CLOSURE_REPORT.md](./PHASE_2_FORMAL_CLOSURE_REPORT.md)):** Full Auth/TOTP MFA/CSRF/Session Rotation (`auth_services.py` commit-before-raise refresh reuse revocation fix in `29a8ef2`), 15-role RBAC + `ScopeResolver` (`org_services.py` `is_default` `403` fix in `eb8b3e3`), Organization Admin CRUD/UI, Isolated Platform Control Plane (`PlatformControlPlaneRouter`, `accounts/0003`, `permissions/0005`), and `17` compiled Next.js App Router entries completed and verified end-to-end on baseline commit `fae73210569ffa62a456d1ccdd1af706a9fc5f37` in green GitHub Actions CI Run [`46287152110`](https://github.com/muskan-kumar-ece/labops/actions/runs/46287152110) (`4/4` jobs green: PG `16.16` Stage 7a populated rollback & rollback-to-zero, Stage 8 `118 passed, 6 deselected` @ `93%` total coverage across `4,753` stmts, Redis `7`, `Vitest 21/21`, `Next build`, `Playwright 14/14` desktop/mobile + Axe, `Gitleaks 12 commits / 0 leaks`). Deferred polish items (`DEF-P2-01` pagination UI, `DEF-P2-04` OpenAPI paginated schemas) track into Phase 3; external specialist reviews (`GOV-015`–`019`) remain open (`NOT` waived). |
| **Objective** | Deliver invite-only authentication, rotating cookie JWT sessions, CSRF, mandatory admin TOTP MFA, server-side tenant switching, 15-role RBAC + overrides, and Platform Super Admin Control Plane. |
| **Scope** | Login/logout/logout-all, refresh token family reuse detection, password reset, invite verify/accept (`72h` token), MFA enroll/verify/backup codes, tenant membership switcher, custom roles & `GRANT`/`DENY` overrides, `ScopeResolver`, `Platform Control Plane` tenant/plan/audit/support APIs. |
| **Dependencies** | `PHASE-1`; **`REQUIRES SECURITY APPROVAL`** on proposed RBAC keys (`API_SPECIFICATION.md §10`) & JWT/TTL defaults (`AUTH §4`). |
| **Backend work** | Argon2id password hashing; `HttpOnly` cookie issuer (`labops_access`, `labops_refresh`, `csrftoken`); single-use refresh rotation + family revocation; `ScopeResolver` (`TENANT`, `CAMPUS`, `DEPARTMENT`, `OWNED_ONLY`); permission evaluator (`permission_version` cache invalidation); `/api/v1/auth/*` & `/api/v1/platform/*` endpoints; rate-limit decorators. |
| **Frontend work** | `(auth)` routes (`/login`, `/mfa`, `/accept-invite`, `/forgot-password`, `/reset-password`), `(platform)/layout.tsx` SSR cookie forwarding (`server-fetch.ts`), `client.ts` CSRF header + single-flight `401` refresh lock, `WorkspaceSwitcher`, `(platform-admin)/platform/*` UI, Role & Permission management screens. |
| **Database work** | Seed global `permissions` catalog, 15 default role templates + inactive `student_portal_user`, `platform_audit_logs` write constraints, `user_sessions` indexes. |
| **Security work** | Enforce mandatory MFA gate (`MFA_ENROLLMENT_REQUIRED`) for `platform_super_admin`, `institution_owner`, `institution_admin`/`university_admin`; verify `mfa=true` & `reason` requirement on `/api/v1/platform/*`; block `platform.*` permissions inside tenant custom roles; validate CSRF & Origin. |
| **Testing work** | Full RBAC permission matrix suite (positive + negative per role), refresh reuse revocation test, CSRF rejection test, MFA bypass test, rate-limit `429` test, Playwright login/MFA/invite/switch-tenant journeys. |
| **Deliverables** | Complete zero-trust Auth/RBAC system, Control Plane tenant provisioner (atomically creating Tenant + Default Main Campus + 15 Roles + Owner Invite). |
| **Exit criteria** | Invited owner enrolls MFA, logs in, switches tenants safely (`queryClient.clear()`), delegates scoped custom role, and unauthorized roles receive `403`. |
| **Risks** | Race conditions on concurrent SSR/client silent token refresh; incomplete Redis permission cache invalidation (`permission_version` drift). |
| **Approval dependencies** | **Security Approval** for `15m`/`7d` JWT TTLs, proposed rate limits (`SEC §12`), and 5 proposed `.view`/support permissions (`API_SPECIFICATION.md §10`). |

---

### Phase 3 — Shared Platform Services & Commercial Governance Foundations

| Field | Specification |
|---|---|
| **Phase ID** | `PHASE-3` |
| **Execution Status** | **`FORMALLY CLOSED (PASS — 2026-12-01)` (see [PHASE_3_FORMAL_CLOSURE_REPORT.md](./PHASE_3_FORMAL_CLOSURE_REPORT.md) & [PHASE_3_RELEASE_EXECUTION_REPORT.md](./PHASE_3_RELEASE_EXECUTION_REPORT.md)):** All Phase-3 deliverables (`M3.1`–`M3.6`: `apps/outbox`, `apps/integrations`, `apps/documents`, `apps/core/quotas`, `apps/subscriptions`, `apps/billing`, `apps/notifications`, `apps/reports`, `PlatformUserPermission`, OpenAPI/TS `v1.ts` sync, shared UI components, and 6 new App Router pages totaling `23` compiled routes) are implemented, remediated across independent security/architecture audits, and verified green on `origin/main` at CI-verified HEAD `471a8d87c1f033aae9a28746e07694a7d7929652` (docs commit `143cd8bfd3640f0fcc0a5fb210c21635bcb742e0`) via GitHub Actions Run [`46480466827`](https://github.com/muskan-kumar-ece/labops/actions/runs/46480466827) (`4/4` jobs green: PG `16.16` Stage 7a populated rollback/re-apply across `30` tables & `23` `FORCE RLS` policies, Redis `7`, `168 passed, 6 deselected` @ `91%` overall coverage, `49 passed` @ `89.79%` Phase-3 coverage, `Vitest 28/28`, `npm audit 0`, `pip-audit 0`, `Playwright 24 passed + 2 initially flaky passed on retry` + Axe, `Gitleaks 0 leaks`). Production deployment was **NOT** performed; `GOV-006`–`025` specialist approvals and `GOV-003`/`013`/`026`–`031` commercial/infra locks remain open. |
| **Objective** | Build private S3 document pipeline, transactional outbox + Celery/Redis async engine, in-app/email notifications, institutional data exports, and config-driven subscription/billing/quota foundations (plus organization quota wiring). |
| **Scope** | Campuses, departments, staff invitations & `max_staff_users` check (`ADR-003`), two-step presigned S3 upload/confirm/download (`file_records`), `outbox_events` + `outbox_processed_consumers` + Beat safety sweep, notifications & preferences, `data_exports` + formula sanitization, `subscription_plans`, `subscriptions`, `subscription_entitlements`, `billing_invoices`, `payment_transactions`, `SubscriptionGuard`. |
| **Dependencies** | `PHASE-2`. |
| **Backend work** | `/api/v1/organization/*`, `/api/v1/documents/*`, `/api/v1/notifications/*`, `/api/v1/billing/*`, `/api/v1/platform/tenants/{id}/invoices/`, `/payments/{id}/verify/`; `SubscriptionGuard` (`403 SUBSCRIPTION_EXPIRED`, `403 QUOTA_EXCEEDED`); `Idempotency-Key` storage (24h TTL); `claim_outbox_batch()` Celery worker & Beat tasks (`ACTIVE → GRACE_PERIOD → EXPIRED_RESTRICTED`); PDF invoice/export generator. |
| **Frontend work** | `(platform)/organization/*` (profile, campuses, departments, members, audit logs, exports), `NotificationBell` & preferences, `(platform)/billing/` (UTR submission + invoice history), Platform Admin invoice/payment UI, `GRACE_PERIOD` & `EXPIRED_RESTRICTED` read-only banners, shared reusable `FileUploader`, `DataTable`, `StatCard`, `Drawer`, `Dialog`. |
| **Database work** | DDL for Billing/Subscriptions (6 tables), Notifications (2 tables), `file_records`, `data_exports`, `support_tickets`, `outbox_events`, `outbox_processed_consumers`; PG checks (`includes_all_modules = true`, invoice GST sum `CHECK`, active subscription partial unique index). |
| **Security work** | Block `.svg`/executables, verify magic bytes on `confirm`, enforce `max_storage_bytes` quota, generate 60–300s `Content-Disposition: attachment` URLs, CSV `= + - @` prefix escaping, atomic quota locking (`SELECT ... FOR UPDATE`), confirm `data_exports` works during `EXPIRED_RESTRICTED`. |
| **Testing work** | Outbox rollback atomicity + `DEAD_LETTER` fault injection, duplicate consumer dedup test, quota race test on concurrent invites, expiry read-only integration test, S3 upload spoofed `.exe` rejection (`415`). |
| **Deliverables** | End-to-end onboarding + billing settlement + document upload/download + outbox notification + data export engine ready for modules. |
| **Exit criteria** | Manual invoice issued → UTR verified → tenant becomes `ACTIVE` with all 3 modules unlocked; notification arrives via outbox; expired tenant blocks operational writes while exporting data cleanly. |
| **Risks** | Long DB locks if S3 calls accidentally wrap inside transactions; duplicate Beat runs without singleton RedBeat/DB lock; GST formula/rounding ambiguity. |
| **Approval dependencies** | **Security Approval** for ClamAV optional staging vs production activation (`ENVIRONMENT_CONFIGURATION.md`); **PO/CA awareness** (code remains DB-driven while GST/pricing/grace remain unconfirmed until `Phase 10`). |

---

### Phase 4 — LabOps MVP (Module A)

| Field | Specification |
|---|---|
| **Phase ID** | `PHASE-4` |
| **Execution Status** | **`PASS — FORMALLY CLOSED (ENGINEERING SCOPE)`** — `M4.1`–`M4.7` merged to `main`; final merge SHA `8b90c056456e4037fb6cecb747231580feb2cec8`; post-merge CI Run [#100](https://github.com/muskan-kumar-ece/labops/actions/runs/47824229989) passed `4/4` jobs. Production readiness remains separate and is not established. |
| **Objective** | Deliver complete P0 Laboratory Operations Management: labs, equipment/assets, authenticated QR, maintenance, calibration, atomic inventory, suppliers/purchases, `btree_gist` bookings, bulk `.csv`/`.xlsx` asset import, and the Phase-4 basic operational dashboard (`AC-LAB-10` per `GOV-037` / `LABOPS_SPECIFICATION.md §3.8`). |
| **Scope** | All 25 LabOps tables (`LABOPS_SPECIFICATION.md` §1–§4 `P0`), minimal foundational `researchops.ResearchProject` model & read selector solely for `bookings`/`stock_transactions` composite FK integrity (`GOV-036`; ResearchOps workflows/UI/dashboards remain `PHASE-5`), all `/api/v1/labops/*` endpoints including `GET /api/v1/labops/dashboard/` (`11` basic operational summary cards), mobile-first QR workflows (`/q/[qrIdentifier]`, `/labops/scan`), CSV/XLSX bulk asset import (`import_jobs`), and LabOps operational UI (`M4.1`–`M4.7`). *(Defers `PSC-01`, `PSC-02`, `TRANSFER_IN`/`OUT` workflow, Phase-5 ResearchOps, and Phase-8 advanced trends/charts/Redis analytics cache.)* |
| **Dependencies** | `PHASE-3` (plus `GOV-036` minimal foundational `researchops.ResearchProject` table & read selector contract landed in `M4.1`/`M4.2` so `bookings.research_project_id` / `stock_transactions.research_project_id` composite FKs apply cleanly without implementing ResearchOps workflows). |
| **Backend work** | Minimal `researchops.ResearchProject` model/RLS/read selector (`GOV-036`); Layer-0 `max_laboratories` & non-retired `max_assets` (`operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')`, `GOV-003`) quota registration; services & ViewSets for laboratories, categories, assets (`128-bit+` `qr_identifier`, PNG/SVG label generator), assignments, atomic transfers, operational lifecycle guards (`409 ASSET_HAS_OPERATIONAL_HISTORY`), maintenance tickets/records, append-only calibration + Beat due alerts, `SELECT ... FOR UPDATE` stock ledger + adjustments, suppliers/purchases, `bookings` `EXCLUDE` + deterministic `FOLLOW_LAB_LOCK` service check (`GOV-009`), Celery `import_jobs` (`PREVIEW_READY` → commit), and basic operational dashboard summary view (`GOV-037`). |
| **Frontend work** | `/labops/*` operational pages (basic operational summary dashboard per `LABOPS §3.8`, laboratories, assets + printable QR labels, asset detail tabs, mobile `/scan` + `/q/[qrIdentifier]`, maintenance kanban/table + resolution form, calibration compliance log, consumables + ledger/adjustments, suppliers/purchases, booking calendar + conflict alert UI, 3-step import wizard). *(No Phase-8 trends/Recharts analytics views.)* |
| **Database work** | All 25 LabOps tables + minimal foundational `research_projects` table (`GOV-036`) with `FORCE RLS`, composite hierarchy FKs, partial unique indexes (`uq_asset_active_custodian`, `uq_calib_latest`, `uq_maint_current_tech`), `excl_bookings_asset_overlap` & `excl_bookings_lab_overlap` (`btree_gist`), immutable triggers on `stock_transactions`, `booking_approvals`, and `asset_status_history`. |
| **Security work** | Unauthenticated QR `/q/{qr}` redirects to `/login?next=` with zero asset disclosure; cross-tenant QR/UUID yields `404`; scoped `ScopeResolver` checks on labs/depts; strict `import_jobs` zip/size/row caps, safe `.xlsx` streaming & formula neutralization; non-bypassable booking/inventory state checks; independent pre-closure security review. |
| **Testing work** | Booking concurrency race test (`ThreadPoolExecutor` → 1 `200`, N `409 BOOKING_CONFLICT`), inventory 10-thread exhaustion test (`4` pass, `6` `409 INSUFFICIENT_STOCK`), `FOLLOW_LAB_LOCK` vs `EXCLUSIVE_INDEPENDENT` parameterized tests, `max_assets` lifecycle recalculation tests (`DECOMMISSIONED`/`DISPOSED` excluded while records preserved), asset delete protection test, maintenance-to-booking impact test, `AC-LAB-10` basic dashboard scoped query test, PG16 Stage 7a/8 CI verification, Playwright desktop/mobile E2E + Axe journeys. |
| **Deliverables** | Executed `M4.1`–`M4.7` LabOps MVP module capable of importing institutional spreadsheets, running day-to-day lab/asset/QR/stock/maintenance/booking workflows, and displaying Phase-4 basic operational dashboard summaries. |
| **Exit criteria** | All `AC-LAB-01` through `AC-LAB-10` (basic Phase-4 scope per `GOV-037`) pass in automated CI tests (`>= 85%` coverage, PG 16.16 RLS & contention clean, zero stock/double-booking failures, independent security review passed). |
| **Risks** | Deadlock ordering under simultaneous `FOLLOW_LAB_LOCK` lab-vs-asset booking approvals; `.xlsx` archive/memory spikes on Celery workers; scope bleed into Phase-5 ResearchOps or Phase-8 advanced analytics. |
| **Approval dependencies** | Engineering blockers `GOV-009` (`FOLLOW_LAB_LOCK`), `GOV-036` (`ResearchProject` minimal dependency), `GOV-037` (Phase-4 basic dashboard split), `GOV-038` (`2026-12-05` mandatory stock-adjustment maker-checker), and `GOV-003` sub-decisions (`2026-11-27` independent add-ons & `2026-12-01` non-retired `max_assets` counting rule `operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')`) are **`APPROVED`**. Overall **`GOV-003` (`PENDING`:** numeric quotas, `max_companies`, optional `max_student_profiles` guardrail & add-on pricing unresolved), **`GOV-006` (`PENDING SPECIALIST REVIEW`:** PO `tax_exclusive` / `tax_inclusive=false` w/ itemized GST approved `2026-11-27`, CA verification outstanding), **`GOV-013` (`PENDING`)**, **`GOV-015` (`PENDING SPECIALIST REVIEW` / unapproved**, `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`), and `GOV-007`–`008`/`012`/`016`–`031` continue gating commercial/production launch without halting authorized Phase-4 build. |

---

### Phase 5 — ResearchOps MVP (Module B)

| Field | Specification |
|---|---|
| **Phase ID** | `PHASE-5` |
| **Execution Status** | **`M5.1–M5.7 IMPLEMENTED & MERGED; M5.8 ACCEPTANCE AUDIT PASS (2026-12-14) — PHASE-5 ENGINEERING CLOSURE`** *(All `AC-RES-01`–`07` pass against merged mainline; see `M5_8_PHASE_5_FORMAL_CLOSURE_REPORT.md`. Phase 6 remains a separate, not-yet-started authorization.)* |
| **Objective** | Complete the ResearchOps P0 institutional management surface: faculty profiles, non-login student profiles (`ADR-003`), unified 3-type research projects (`ADR-008`), guides, milestones, funding ledger, publications, patents, innovation/prototypes, scoped dashboard, and integrated workspace. |
| **Scope** | All 15 ResearchOps P0 tables and service contracts; profile, `/members/` candidate picker, and parent-project REST APIs; ResearchOps dashboard (`AC-RES-07`); ResearchOps UI routes and workspace; Beat milestone overdue transition/alerts. M5.1–M5.6 deliver the profile/project domain services and sub-resource workflows; M5.7 completes the remaining parent/profile/member/dashboard API and frontend surface. *(Defers student CSV bulk import and `PSC-03`, `PSC-04`, `PSC-05`, `grant_applications` to `P1`/`P2`.)* |
| **Dependencies** | `PHASE-3` (parallelizable with `PHASE-4` once `Phase 3` passes; must expose `researchops.services` / `selectors` for `Phase 6` & `Phase 7`). |
| **Backend work** | **Completed M5.1–M5.7:** schema/RLS and core services; faculty/student profiles; unified projects; teams/guides/documents; milestones/Beat alerts; integer-paise funding ledger; publications/patents/innovation/prototypes; M5.7 profile/member/project/dashboard APIs, security hardening, OpenAPI/TS sync and full ResearchOps workspace. M5.7 backend PR #15 and frontend PR #16 are merged; M5.7 added no migration (`0001`–`0006` preserved). |
| **Frontend work** | M5.7 frontend is complete and merged in PR #16: permission-gated ResearchOps navigation and dashboard; faculty/student directories and profiles; unified project explorer/workspace; Team/Guides, Milestones, Funding, Documents, Publications/Patents, Innovation/Prototypes and permission-gated read-only LabOps links. |
| **Database work** | All 15 ResearchOps tables with `FORCE RLS`, `chk_project_member_participant` (`num_nonnulls = 1`), `innovation_projects` TRL `1–9` check, `project_status_history` & `funding_transactions` immutability triggers + `REVOKE UPDATE, DELETE`. |
| **Security work** | Student PII minimization (`DATA_PRIVACY.md` & `PO-M57-03` + `Gate #1` — API rejects `email`/`phone` until `GOV-024`, zero contact PII in responses/search/logs/audit/notifications/UI), self-only `faculty_member` profile edits vs `.approve` oversight, `OWNED_ONLY` `scope.campus_ids`/`scope.department_ids` enforcement, peer PI & `COMPLETED` structural immutability (`Gate #4`), scoped minimum-field `/members/` picker (`Gate #2`), composite dashboard RBAC (`Gate #3` preserving `GOV-015` disabled), block self-verification on own publications/patents, enforce `GOV-004` quota separation & fail-closed `INNOVATION` blocker, strict `ScopeResolver` isolation, zero `403` LabOps requests in UI. |
| **Testing work** | Student serializer contact rejection tests (`400`), `/members/` scope/min-field tests, composite dashboard RBAC (`analytics.dashboard.view` + `researchops.projects.view`), peer PI hijack `403` & `COMPLETED` structural lock `409` vs authorized `outcome_summary` `200`, `OWNED_ONLY` placement `403`, XOR member check constraint tests, self-verification block (`403`), milestone overdue Beat sweep (`freezegun`), funding immutability & balance math tests, student zero-seat-consumption & contact non-disclosure tests, `<= 15` dashboard SQL query-budget & formula tests, Playwright desktop/mobile + `@axe-core` project/milestone/dashboard journeys. |
| **Deliverables** | Complete ResearchOps module supporting faculty, student capstone, and TRL innovation workflows end-to-end. |
| **Exit criteria** | All `AC-RES-01` through `AC-RES-07` pass on merged mainline; M5.1–M5.7 regression remains green under PostgreSQL 16/RLS, frontend, Playwright/Axe and Gitleaks CI; `researchops.services` interface remains ready for separately authorized Phase-6 IndustryOps integration. |
| **Risks** | Unresolved numeric tier limits (`GOV-003`/`GOV-004`), fail-closed Innovation quota treatment, and `<18` minor-data / student contact legal determinations (`GOV-024`). Reconciled `11` canonical KPIs to `13` display cards (`PO-M57-01`); zero IndustryOps `collaboration_outcomes` queries (`PO-M57-02`); strict UI LabOps permission gating (`PO-M57-05`); all M5.7 PO Confirmation Gates (`#1–#4`) resolved (`2026-12-12`). |
| **Approval dependencies** | M5.7 Product Owner Confirmation Gates #1–#4 are implemented and verified. `GOV-004` numeric limits/Innovation treatment remain pending and fail-closed; `GOV-024` Legal review remains open for minor consent and future student contact collection. Phase 6 remains `PLANNED — NOT STARTED` pending its own scope review and explicit authorization. |

---

### Phase 6 — IndustryOps MVP (Module C)

| Field | Specification |
|---|---|
| **Phase ID** | `PHASE-6` |
| **Execution Status** | **`M6.0` MERGED; `M6.1` SCHEMA & RLS VERIFIED (CI RUN `49442258053` `4/4` GREEN); `M6.2` COMPANY PORTFOLIO IMPLEMENTED LOCALLY (OFFLINE UNIT/VITEST/BUILD VERIFIED; PG16 & PLAYWRIGHT E2E CI PENDING); `M6.3`–`M6.8` NOT YET IMPLEMENTED`** *(Phase 5 closed; `M6.0` PR #18 merged; `M6.1` delivers `apps/industryops` 13 P0 tables, `0001_initial` + `0002_industryops_constraints_rls_and_triggers`, `60` tenant/composite FKs, `FORCE RLS`, immutable `mou_status_history`, and `MAX_COMPANIES` counter hook. `M6.2` (`AC-IND-01` + `D-04`) delivers `companies` / `company_contacts` / create-only `company_interactions` / private `industry_documents` services, `/companies/quota/` + `/members/` endpoints, `D-04` upload permission & `authorize_industryops_document_access`, Next.js `/industryops/companies` & `/industryops/companies/[id]` workspaces, OpenAPI/TS sync, unit/Vitest tests (`>= 90%` `apps/industryops` branch coverage locally), and staged PG16/Playwright E2E tests (`M6_2_IMPLEMENTATION_REPORT.md`). `M6.3`–`M6.8` await milestone execution while `GOV-003` numeric limits, `GOV-004` `INNOVATION` quota, `GOV-015` proposed perms, and `GOV-024` minor/contact legal review stay `PENDING`/fail-closed.)* |
| **Objective** | Deliver complete P0 Industry Collaboration Management: companies, business contacts, interactions, MoU lifecycle + expiry alerts, officer-managed internships, industrial visits, expert sessions, sponsored collaborations, outcomes, and operational KPI dashboard (`AC-IND-06` under `M6-PO-03`). |
| **Scope** | All 13 IndustryOps tables (`INDUSTRYOPS_SPECIFICATION.md` `P0`), `/api/v1/industryops/*` endpoints including `GET /api/v1/industryops/students/` (`D-03` / `M6-PO-06`) and `GET /api/v1/industryops/dashboard/` (`9` canonical metrics backing `11` cards via live bounded PG16 queries `<= 15`, composite RBAC `analytics.dashboard.view AND ANY(industryops.*)` preserving `GOV-015` disabled, zero student/contact PII), `/industryops/*` UI including dashboard loading/empty/populated/error states, daily Beat MoU expiry (60d/30d/7d/`EXPIRED`) & 3-day internship deadline sweeps (`M6-PO-01`, `M6-PO-02`, `M6-PO-03`). *(Defers Unified dashboard, trends, Recharts, Redis analytics cache, 4 exports to Phase 8; `PSC-06`, `PSC-07`, `PSC-08`, and external partner portal to `P1`/`P2`.)* |
| **Dependencies** | `PHASE-3`, `PHASE-5` (needs minimized non-contact `student_profiles` selector for internships and `researchops.services.create_project_for_sponsorship` for sponsored projects & outcomes). |
| **Backend work** | `companies` (`M6-PO-04` Option A: `PROSPECT` & `ACTIVE` consume `max_companies` quota, `INACTIVE` excluded, reactivation checked via `subscription_entitlements`, normalized company name uniqueness, `company_contacts` consume 0 quota, non-hardcoded `GOV-003`), non-login `company_contacts` (`ADR-009`), `company_interactions` timeline, `mou_agreements` (mandatory non-blank trimmed `reference_number`, normalized `LOWER(BTRIM(reference_number))` uniqueness preserving cross-tenant isolation & history) + `MouStatusHistory(TenantBaseModel)` (`changed_at`-only matching `ProjectStatusHistory`) + Beat `EXPIRING_SOON` (60d/30d/7d) & `EXPIRED` sweeps, officer-managed `internship_opportunities` (`INTERNAL_OFFICER`) + narrow read-only `GET /api/v1/industryops/students/` selector (`D-03` / `M6-PO-06`: `9` documented academic fields w/ `roll_number`/`full_name` personal data allowed solely here, `WITHDRAWN` & `OWNED_ONLY` restricted) + Beat daily `industryops.internship.deadline_approaching` sweep (`M6-PO-02` Option A: `application_deadline - 3 days <= tenant_local_today <= application_deadline` inclusive via configured IANA `tenants.timezone` rather than UTC/server-local, `int_dl:{opportunity_id}:{application_deadline}:3d`, changed deadline permits new alert, skip `CLOSED`/`FILLED`/`CANCELLED`/null/past with no auto-close, `In-App`+`Email` `Normal` priority to active `placement_officer` & `industry_relations_officer` enforcing tenant isolation, department/role scope, `industryops.internships.manage` permission checks, `NotificationCategory.INDUSTRY_MOUS` preferences, existing retry/dead-letter pipeline, zero student PII), `internship_applications`, `student_internships` (`student_profile_id` UUID only outside selector, PPO & certificate attachment, `<18` blocked pending `GOV-024`), `faculty_industry_visits`, `expert_sessions`, `sponsored_projects` + mandatory `Idempotency-Key` (`M6-PO-05` Option A: strictly positive `sponsorship_amount_paise > 0` tax-exclusive integer paise per `GOV-006` w/ in-kind-only deferred, XOR link existing OR `create_project_for_sponsorship` `DRAFT`/`PROPOSED` only [`INNOVATION` `DRAFT`-only per `GOV-004`], pre-`M6.6` confirm `researchops.projects.create` vs bounded internal adapter, independent cancellation, atomic rollback), `collaboration_outcomes`, `D-04` document upload permission (`industryops.sponsored_projects.manage`) + `authorize_industryops_document_access`, and `M6.7` `GET /api/v1/industryops/dashboard/` (`9` metrics / `11` cards, live bounded PG16 aggregation `<= 15` queries, indirect `ScopeResolver` FK traversal, `analytics.dashboard.view AND ANY(industryops.*)`). |
| **Frontend work** | `/industryops/*` pages: operational `/industryops` dashboard (`11` KPI cards with loading/empty/populated/recoverable-error states, zero Recharts/Phase-8 trends), company directory & timeline detail (`M6-PO-04` quota notices), MoU registry w/ expiry alert badges, internship board & placement pipeline (`GET /industryops/students/` non-contact picker, `<18` block notice) + PPO tracking, industrial visits, expert sessions, sponsored projects drawer (link vs create `DRAFT`/`PROPOSED`), collaboration outcomes log. |
| **Database work** | **`[Implemented in M6.1]`** All 13 IndustryOps tables (`D-06` hardened with `updated_at`/`created_at`, `uq_companies_tenant_name_lower`, `uq_company_contacts_primary`, `uq_mou_tenant_ref_lower` on `(tenant_id, LOWER(BTRIM(reference_number)))`, `chk_mou_ref_nonblank` `BTRIM(reference_number) <> ''`, `chk_sponsored_projects_amount_pos` `sponsorship_amount_paise > 0`, `chk_sponsored_projects_dates`) with `FORCE RLS`, composite FKs (`ON DELETE SET NULL (<column>)` on `companies.owner_membership_id`, `mou_agreements.signed_document_id`, `student_internships.faculty_mentor_membership_id`, `student_internships.certificate_file_id`; `ON DELETE RESTRICT` elsewhere including `fk_mous_campus_department`, `fk_sponsored_research_project` preserving `ResearchProject`, and `mou_status_history`), unique `(opportunity_id, student_profile_id)`, `uq_sponsored_research_project` partial unique index, `mou_status_history` (`TenantBaseModel` `changed_at`-only matching `ProjectStatusHistory` without `created_at`/`updated_at`, `SELECT`/`INSERT` `FORCE RLS`, `REVOKE UPDATE, DELETE, TRUNCATE`, `trg_mou_status_history_immutable` -> `prevent_immutable_mutation()`), `end_date >= start_date` checks, and `MAX_COMPANIES` usage-counter registration via `IndustryOpsConfig.ready()`. |
| **Security work** | Confirm zero external company/student login routes (`ADR-003`, `ADR-009`), protect corporate contact PII (masked in `audit_logs.changes`) & unpublished MoU/SOW/certificate PDFs behind `authorize_industryops_document_access` 60–300s signed URLs (`D-04`), recognize `full_name` & `roll_number` as personal data restricted strictly to `/industryops/students/` (`9` fields, internal officer purpose limitation, tenant+campus/dept scope), reject student `email`/`phone` (`400`) & prohibit `DOB`/Aadhaar and student-identifying personal data across all other IndustryOps APIs (`student_profile_id` UUID only)/company payloads/notifications (`student_name` removed from `industryops.internship.completed`)/dashboard/exports/audit diffs/logs while blocking `<18` onboarding pending unresolved `GOV-024` (`M6-PO-06`), block LabOps-only roles (`lab_manager`, `lab_technician`, `inventory_manager`) on `/api/v1/industryops/dashboard/` via `analytics.dashboard.view AND ANY(industryops.*)` (`GOV-015` disabled), and enforce indirect `ScopeResolver` isolation (`M6.7`). |
| **Testing work** | **`[M6.1 Implemented]`** Schema/ORM/migration unit tests (`test_phase6_m61_unit.py`), real PostgreSQL 16 isolation/constraint/composite-FK/deletion/immutability/quota tests as `labops_app` (`test_phase6_m61_postgres.py`), and CI Stage 7a (`83` domain tables / `76` `FORCE RLS` / populated rollback) & Stage 8 checks (`>= 85%` branch coverage per `GOV-014`). **`[M6.2–M6.8 Pending]`** Quota `PROSPECT`/`ACTIVE` create & `INACTIVE -> ACTIVE` reactivation race (`403 QUOTA_EXCEEDED`), duplicate normalized name `409`, single primary contact switch, duplicate application (`409`), duplicate sponsorship link (`409`), ResearchOps failure atomic rollback (`M6-PO-05`), `CANCELLED` sponsorship preserves `ResearchProject`, strictly positive `sponsorship_amount_paise > 0` API checks (`0`/negative/float/bool/string rejected `400`), MoU blank/whitespace `reference_number` (`400`) + normalized `(tenant_id, LOWER(BTRIM(reference_number)))` collision (`409`) w/ cross-tenant reuse, MoU date/expiry Beat transitions (`freezegun`) at 60d/30d/7d/`EXPIRED` with zero dupes, internship deadline Beat sweep (all 12 `M6-PO-02` criteria across `tenants.timezone` boundaries: `3d` & `0d` inclusive, `4d`/past/`NULL`/`CLOSED`/`FILLED`/`CANCELLED` skip without auto-close, repeat Beat dedup, changed deadline re-alert, `int_dl:{opportunity_id}:{application_deadline}:3d`, tenant/department/role scope, preferences/permissions, retry/`DEAD_LETTER` fault injection, zero student PII), `<18`/student-PII non-disclosure tests (`M6-PO-06`), dashboard `9`-metric/`11`-card math (`0.00%` safe division) + indirect `ScopeResolver` + composite RBAC `403` + `<= 15` SQL budget + zero PII + UI states (`AC-IND-06`), Playwright MoU, internship & dashboard journeys + Axe. |
| **Deliverables** | Complete IndustryOps module managing the full partner lifecycle and operational KPI dashboard without external portal exposure or governance bypass. |
| **Exit criteria** | All `AC-IND-01` through `AC-IND-06` pass (`M6-PO-01`–`M6-PO-06` compliant; live bounded PG16 operational dashboard without Phase-8 trends/Recharts/Redis cache); zero cross-module ORM table mutations (strictly uses `researchops.services` / `selectors`). |
| **Risks** | `D-02` non-`.manage` role read tuples requiring explicit pre-implementation alignment (`catalog.py` unchanged), indirect `ScopeResolver` semantics ([M6_0_PHASE_6_READINESS_AUDIT.md](./M6_0_PHASE_6_READINESS_AUDIT.md) §5 `M6.7` `ScopeResolver` prerequisites), corporate B2B PII audit scrubbing ([SECURITY_SPECIFICATION.md](../03-security/SECURITY_SPECIFICATION.md) §26 & [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md) §5), and preserving `GOV-004` fail-closed `INNOVATION` restrictions. |
| **Approval dependencies** | Standard P0 scope (`ADR-009`) and **`M6-PO-01`–`M6-PO-06` APPROVED** (`M6-PO-01` & `M6-PO-03`–`06` dated `2026-12-14`; `M6-PO-02` explicit Product Owner approval without a separate recorded calendar date); `M6.1` & `M6.2` Product Owner authorizations granted (`M6.1` CI `#282` green; `M6.2` pending PG16/Playwright CI; `M6.3`–`M6.8` unimplemented); `GOV-003` numeric limits/rates, `GOV-004` `INNOVATION` quota, `GOV-015` proposed perms, and `GOV-024` `<18`/contact legal review remain `PENDING`/fail-closed; `PSC-06`–`PSC-08` remain `PROPOSED` (`P1`). |

---

### Phase 7 — Cross-Module Integration (`Workflows A–E`)

| Field | Specification |
|---|---|
| **Phase ID** | `PHASE-7` |
| **Objective** | Wire and verify all 5 end-to-end cross-module workflows (`A`–`E`), boundary DAG rules, atomic rollbacks, outbox consumer deduplication, and failure recovery across `IndustryOps ↔ ResearchOps ↔ LabOps`. |
| **Scope** | Workflows **A** (Sponsored IoT Project), **B** (QR → Maintenance → Booking Impact → Restore), **C** (Student Innovation Project), **D** (Industry Internship + PPO + Outcome), **E** (Multi-Campus University vs. Isolated Affiliated College metadata); `apps/integrations/` orchestrators & outbox consumers. |
| **Dependencies** | `PHASE-4`, `PHASE-5`, `PHASE-6`. |
| **Backend work** | Atomic `industryops -> researchops.services.create_project_for_sponsorship(...)` linking; `bookings.research_project_id` & `stock_transactions.research_project_id` project cost/usage attribution + selectors; asset outage webhook/service flagging `impact_flagged = true` on upcoming `APPROVED`/`PENDING` bookings; outbox consumers for notifications & analytics version invalidation; multi-campus `university_admin` vs `campus_admin` isolation verification. |
| **Frontend work** | Linked badges/navigation deep links across modules (Sponsored Project ↔ Research Project ↔ Lab Bookings & Consumable Usage ↔ Collaboration Outcomes); booking impact warning indicator UI; multi-campus filter & `institution_relationships` admin view. |
| **Database work** | Verify cross-module composite FKs (`ON DELETE RESTRICT` / `SET NULL`), single-writer authority audit across schemas, `outbox_events` & `outbox_processed_consumers` indexes. |
| **Security work** | Verify cross-tenant cross-module FK injection fails (e.g., linking Tenant B's `research_project_id` on Tenant A's `booking` or `sponsored_project`), confirm zero cross-tenant data leaks through `institution_relationships` (`ADR-007`), enforce caller permissions on both sides of linked workflows. |
| **Testing work** | Full integration & failure-injection suite (`TESTING_STRATEGY.md §8`): quota failure mid-sponsorship rollback test, worker crash mid-outbox redelivery test, duplicate outbox delivery dedup test, `import-linter` strict DAG check, `AC-XMOD-A`–`E` verification. |
| **Deliverables** | End-to-end verified Workflows A–E matching the 10-minute integrated product demo (`Master PRD Sec 21.4`). |
| **Exit criteria** | All 5 cross-module workflows (`AC-XMOD-A`–`E`) and failure-injection tests pass cleanly in PostgreSQL CI; zero `import-linter` violations. |
| **Risks** | Accidental bidirectional Python imports violating `MODULE_DEPENDENCIES.md`; partial UI failure messaging when quota blocks mid-workflow. |
| **Approval dependencies** | None (cross-module contracts `ADR-006`, `ADR-007`, `ADR-010` are **ACCEPTED**). |

---

### Phase 8 — Analytics and Reporting

| Field | Specification |
|---|---|
| **Phase ID** | `PHASE-8` |
| **Objective** | Deliver the unified institutional dashboard, full cross-module & advanced analytics across all `38` canonical metrics (`6` Unified + `12` LabOps KPIs + `11` ResearchOps KPIs + `9` IndustryOps KPIs in `ANALYTICS_REPORTING_SPECIFICATION.md §4`, adding historical trends, cross-module correlations, and LabOps utilization/resolution/cancellation analysis beyond Phase-4/5/6 operational module dashboards per `GOV-037`, `M5.7` & `M6-PO-03`), Recharts visualizations, Redis metric caching + outbox invalidation, and asynchronous CSV/XLSX/PDF report exports. |
| **Scope** | `/api/v1/analytics/dashboard/`, `/analytics/trends/`, cached/trend-integrated upgrades over `/labops/dashboard/`, `/researchops/dashboard/`, `/industryops/dashboard/`, 4 standard `P0` reports (`Institutional Executive Summary`, `LabOps`, `ResearchOps`, `IndustryOps`), `analytics` Redis caching (`60–300s` TTL + version counter), Celery `imports_exports` report generation. *(Module operational KPIs land live in Phase 4 `AC-LAB-10`, Phase 5 `AC-RES-07`, and Phase 6 `M6.7` `AC-IND-06`; Phase 8 retains Unified/cross-module analytics, trends, Recharts, caching, and exports, excluding `P2` Wave 5 recurring emailed digests & read replicas.)* |
| **Dependencies** | `PHASE-7` (requires all operational modules + outbox events populating metrics cleanly). |
| **Backend work** | Single-pass bounded SQL aggregations (`COUNT FILTER`, `SUM`, `AVG`, `COALESCE`) strictly inside `tenant_context` + `ScopeResolver`; date-range filters; Redis tenant-scoped cache layer invalidated via outbox consumer; async PDF/CSV/XLSX export generator with formula neutralization (`= + - @ \t \r`). |
| **Frontend work** | `(platform)/dashboard/` 8-widget institutional home, dynamic-imported `Recharts` visualizations (`barChart`, `trendLine`, `donutSummary`) with populated & zero-data states, `/reports/` export launcher + download status poller, module dashboard KPI ribbons matching exact `ScopeResolver` role ceilings. |
| **Database work** | Verify tenant-first composite & partial indexes cover every dashboard & trend query via `EXPLAIN ANALYZE`; enforce pagination/bounded windows. |
| **Security work** | `ScopeResolver` ceiling tests ensuring Dept Head never sees other departments' metrics/exports; verify Redis cache keys always isolate by `{tenant_id}:{scope_hash}`; verify zero unauthenticated export URLs & formula neutralization in CSV outputs. |
| **Testing work** | Exact formula unit tests across all `38` canonical analytics metrics (`ANALYTICS_REPORTING_SPECIFICATION.md §4.1–§4.4`: `6` Unified metrics in `§4.1` [noted gap: no standalone `AC-*` ID exists in `ACCEPTANCE_CRITERIA.md` beyond `AC-XMOD-A`/`E` cross-module outcome checks] + `12` LabOps KPIs in `§4.2` [extending Phase-4 `AC-LAB-10`'s `11` basic operational cards per `GOV-037`] + `11` ResearchOps KPIs [reconciled with Phase-5 `AC-RES-07`] + `9` IndustryOps KPIs [reconciled with Phase-6 `M6.7` `AC-IND-06` per `M6-PO-03`]), N+1 query-count CI assertions (`<= 15` queries max), empty/populated Recharts UI tests, Playwright dashboard + export download (`Journey #20`). |
| **Deliverables** | Live scoped institutional and module dashboards + 4 downloadable sanitized report formats. |
| **Exit criteria** | All 38 canonical metrics reconcile against database state; cache invalidates deterministically on outbox mutations; CSV/PDF exports pass security review. |
| **Risks** | Subtle metric divergence between Wave 4 module notes and Wave 5 Metric Dictionary (Wave 5 `ANALYTICS_REPORTING_SPECIFICATION.md` 38 metrics is authoritative); slow unindexed trend aggregations under larger synthetic tenants. |
| **Approval dependencies** | Confirmation of configurable assumptions (e.g., default daily bookable hours `8h/day` for Utilization %). |

---

### Phase 9 — Quality Assurance, Security and Operational Hardening

| Field | Specification |
|---|---|
| **Phase ID** | `PHASE-9` |
| **Objective** | Execute full regression, Playwright E2E, OWASP-guided security verification, `k6`/`Locust` performance load testing, WCAG 2.2 AA accessibility checks, staging provisioning, and live PostgreSQL + S3 backup/DR drills. |
| **Scope** | Staging deployment mirroring production topology (`India region`), full 20 Playwright desktop/mobile E2E journeys, `@axe-core/playwright` checks, security matrix audit (`TESTING_STRATEGY.md §7`), load/stress/contention/soak suites (`PERFORMANCE_REQUIREMENTS.md §7`), Sentry PII-scrubbed monitoring + readiness probes, DR restore drills (`BACKUP_DISASTER_RECOVERY.md §8`). |
| **Dependencies** | `PHASE-8`; **`REQUIRES INFRASTRUCTURE APPROVAL`** for staging/prod cloud hosting, email, monitoring vendors, and RPO/RTO targets; **`REQUIRES SECURITY APPROVAL`** for security test baseline & AV stance. |
| **Backend work** | Finalize `manage.py check --deploy`, OpenAPI drift verification, Sentry `SensitiveExceptionReporterFilter` & PII scrubbing, Celery worker timeouts & `noeviction` Redis verification, single-tenant recovery extraction dry-run script verification. |
| **Frontend work** | Production `next build` bundle/dynamic-import audit, PWA service worker verification (confirming zero cached tenant API responses), responsive mobile (`360px`–`390px`) & keyboard accessibility fixes (`@axe-core/playwright`). |
| **Database work** | Staging PITR WAL restore drill under `labops_app` (`pg_checksums` + RLS suite + `EXCLUDE` constraint validation), S3 versioning skew reconciliation test, `pg_stat_statements` scan audit (>10k synthetic rows), pre-deploy snapshot automation test. |
| **Security work** | Execute all 10 OWASP-guided verification tests + 6-layer isolation/IDOR/QR/CSRF/upload checks; dependency audit (`pip-audit`, `npm audit`, `bandit`, `gitleaks`); verify zero real customer PII exists in staging. |
| **Testing work** | Full green CI (`Stages 1–13`), all `38` `AC-*` specs verified in staging, multi-hour soak & peak burst `k6`/`Locust` benchmarks measured against `Mandatory Release Thresholds`. |
| **Deliverables** | Signed staging QA report, measured load benchmark report, signed DR drill evidence log, clean security finding log. |
| **Exit criteria** | Zero `P0` defects, zero failing `labops_app` RLS tests, zero Critical/High CVEs, passing baseline load test, and verified staging PostgreSQL + S3 restore drill. |
| **Risks** | Unresolved vendor/budget sign-off delaying staging parity; performance bottlenecks on multi-campus report queries discovered late; `pg_stat_statements` finding missing composite index. |
| **Approval dependencies** | **Infrastructure Approval** (hosting/email/Sentry/RPO-RTO), **Security Approval** (security sign-off), **Product Owner Approval** (performance gates). |

---

### Phase 10 — Pilot Onboarding and Production Launch

| Field | Specification |
|---|---|
| **Phase ID** | `PHASE-10` |
| **Objective** | Provision production environment in India region, execute controlled institutional pilots (>=2 pilot colleges/universities), validate real data imports & 3-module workflows, obtain Go/No-Go sign-off, and transition to paid annual subscriptions. |
| **Scope** | Production infrastructure deployment, legal documents publication (Privacy Policy, Terms, DPA, Subprocessor Register), final commercial/GST/grace configuration seeding, pilot onboarding & `.csv`/`.xlsx` dry-run/live asset migration, role-based staff training, structured UAT, defect triage, formal Go/No-Go gate, and post-launch `SEV-1`–`SEV-4` monitoring (`PILOT_ROLLOUT_PLAN.md` & `PRODUCTION_READINESS_CHECKLIST.md`). |
| **Dependencies** | `PHASE-9` complete + ALL blocking **`REQUIRES PRODUCT OWNER APPROVAL`**, **`REQUIRES SECURITY APPROVAL`**, **`REQUIRES LEGAL REVIEW`**, and **`REQUIRES INFRASTRUCTURE APPROVAL`** gates signed. |
| **Backend work** | Seed approved commercial plans, limits, GST rules, and `grace_period_days`; provision production pilot tenants via Control Plane; verify email SPF/DKIM/DMARC deliverability & Beat schedules. |
| **Frontend work** | Publish final approved brand/Design System tokens (pending trademark/brand clearance), legal notice links at invite acceptance, production PWA & support feedback intake links. |
| **Database work** | Trigger pre-launch production baseline snapshot + PITR verification; monitor live `pg_stat_statements` & connection pool metrics; execute monthly DR staging drills on schedule. |
| **Security work** | Enforce production TLS 1.2/1.3, HSTS, strict `CSP`, `COOKIE_SECURE=True`, KMS backup encryption, non-superuser `labops_app` startup assertions, emergency key rotation readiness. |
| **Testing work** | Production read-only live/ready health smoke check, pilot institution UAT sign-off (`>=80%` pilot assets imported cleanly, `>=70%` pilot staff activated, >=1 real workflow in all 3 modules per `Master PRD Sec 20`). |
| **Deliverables** | Active production LabOps SaaS, >=2 active/completed institutional pilots, >=1 converted annual paying customer (`Master PRD Sec 25`), signed Production Readiness Checklist & operational runbooks. |
| **Exit criteria** | Completed `PRODUCTION_READINESS_CHECKLIST.md` with zero open `BLOCKER` items, formal Go decision, repeatable onboarding & billing pipeline verified. |
| **Risks** | Delayed CA/legal tax or DPDP reviews blocking commercial invoicing; poor legacy spreadsheet hygiene at pilot colleges slowing asset import; single-campus vs multi-campus university expectation drift. |
| **Approval dependencies** | **ALL remaining gates:** Final Pricing/Quotas/Grace/Tax CA approval (**PO + Legal/Tax**), DPA/Privacy/Terms/Minor clauses (**Legal**), Production Infra/DR SLA (**Infra**), Final Security & Go/No-Go Release Sign-Off (**PO + Engineering/Security Lead**). |

---

## 4. Critical Path, Parallelization & Priority Scope Partition

### Critical Path (`Strict Sequential Bottleneck`)
`PHASE-0 (CI + Real PG 16)` → `PHASE-1 (81-table Tiering, FORCE RLS, Composite FKs)` → `PHASE-2 (Cookie JWT/MFA/RBAC/Control Plane)` → `PHASE-3 (Billing Guard, S3 Presign, Outbox/Celery)` → `PHASE-5 core research_projects/student_profiles` → `PHASE-6 (IndustryOps Sponsored & Internships)` → `PHASE-7 (Cross-Module Workflows A–E)` → `PHASE-8 (Unified Analytics & Exports)` → `PHASE-9 (E2E + Load + Security + DR Drills)` → `PHASE-10 (Pilot + Production Launch)`.

### High-Value Parallelizable Streams
- **After `PHASE-0`:** Frontend Design System primitives & Auth route layouts can develop alongside `PHASE-1` DB RLS migrations using OpenAPI contract mocks (`MSW`).
- **After `PHASE-3`:** Minimal foundational `researchops.ResearchProject` schema/RLS/selectors land in `PHASE-4` (`M4.1`/`M4.2`) per `GOV-036` (`APPROVED` `2026-12-01`) solely for LabOps composite-FK referential integrity; full `PHASE-5` (ResearchOps workflows/UI/profiles) remains unstarted and separately authorized.
- **Frontend vs Backend inside `PHASE-4`–`PHASE-8`:** OpenAPI schema generation (`drf-spectacular`) allows frontend TypeScript generation & TanStack Query hooks to advance concurrently with backend integration tests.
- **External Non-Engineering Work (Parallel from `PHASE-0` onward):** Trademark/brand clearance, CA GST/SAC review, DPDP Privacy/Terms/DPA drafting, cloud vendor benchmarking, and pilot college outreach (`Master PRD Sec 17 Phase 0`: 15 stakeholder interviews, >=3 EOIs, >=2 pilot commitments) MUST start in parallel at `Phase 0` so legal/commercial gates never stall `Phase 10`.

### High-Risk Engineering Tasks
1. **Non-`BYPASSRLS` Connection Pooling (`PgBouncer` + `SET LOCAL`):** Any ORM query escaping `@transaction.atomic()` or relying on session state breaks fail-closed RLS or leaks context across pooled connections.
2. **`btree_gist` Concurrency & `FOLLOW_LAB_LOCK` Locking:** Simultaneous booking approvals and room-vs-asset containment require lock ordering free of PostgreSQL deadlocks.
3. **Atomic Stock Ledger (`inventory_balances` + `stock_transactions`):** Partial failures or floating-point rounding breaks stock invariants.
4. **Transactional Outbox & Singleton Beat:** Unmonitored Redis loss or duplicate Beat schedulers causes missed/duplicate alerts (`outbox_processed_consumers` & `dedup_key` mandatory).
5. **Single-Tenant Recovery Isolation:** Shared DB cluster precludes naive whole-cluster PITR for a single institution's data mistake (`BACKUP_DISASTER_RECOVERY.md §6`).

### P0 Launch Requirements vs. P1 / P2 Deferred Capabilities

| Scope Classification | Included Capabilities | Source Authority |
|---|---|---|
| **`P0` (Mandatory Simultaneous MVP Launch)** | Shared core (Auth, MFA for admins, 15 roles + overrides, Campuses/Depts, S3 presign docs, Outbox In-App+Email 30 events, Audit logs, Annual manual invoice/bank-transfer billing, Quotas, Grace + `EXPIRED_RESTRICTED` exports); **LabOps MVP** (Labs, Assets/QR, Transfers, Corrective Maintenance, Calibration recordkeeping, Stock Ledger/Adjustments, Suppliers/Purchases, Bookings w/ `EXCLUDE`, CSV/XLSX bulk asset import); **ResearchOps MVP** (Faculty/Student non-login profiles, Unified 3-type projects, Guides, Milestones, Funding Ledger, Pubs/Patents verification, TRL & Prototypes); **IndustryOps MVP** (Companies/Contacts/Interactions, MoUs + expiry, Officer internships + PPOs, Visits, Sessions, Sponsored projects, Outcomes); **Workflows A–E**; **38 Analytics metrics & 4 exports**. | `Master PRD Sec 4, 17, 24`; Wave 4–6 Specs |
| **`P1` (Post-Launch Stabilization / Wave 1)** | `PSC-01` (`laboratory_documents`), `PSC-02` `ticket_type` manual PM tagging, Inter-location inventory `TRANSFER_IN`/`OUT`, Student CSV/Excel bulk import (`import_jobs`), `PSC-03` (Milestone review/approval flow), `PSC-04` (`patent_inventors`), `PSC-05` (`prototype_test_logs`), `PSC-06` (Internship eligibility/feedback fields), `PSC-07` (`visit_participants`/HOD approval), `PSC-08` (`terms_summary`/session report), `PSC-09` (`TRIAL`/`PAST_DUE` enum states), Downgrade pre-check queue, 90% quota alerts, 14 `P1` notification events, Bounded impersonation & ClamAV strict enforcement if deferred in pilot. | `LABOPS`, `RESEARCHOPS`, `INDUSTRYOPS`, `SUBSCRIPTION_BILLING`, `NOTIFICATION`, `BUSINESS_LOGIC §5` |
| **`P2` / Future Expansion (Waves 2–5)** | `PSC-02` recurring `preventive_maintenance_schedules`, Grant pre-sanction pipeline (`grant_applications`), External Company Portal (`external_partner`, `ADR-009`), Self-service Student Portal (`student_portal_user`, `ADR-003`), Institutional SSO (Google/Entra/SAML/OIDC), Mandatory MFA for all staff, Online payment gateway (Razorpay + `webhook_events`), SMS/WhatsApp channels (DLT), Scheduled recurring emailed digests, Read replicas & materialized analytics views, AI-assisted reporting. | `Master PRD Sec 13.1, 16, 18`; `ADR-003`, `ADR-004`, `ADR-009` |
