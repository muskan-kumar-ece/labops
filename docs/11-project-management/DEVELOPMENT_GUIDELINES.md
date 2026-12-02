# LabOps — Development Guidelines

**Document Status:** Active (Wave 7 — Implementation Readiness & Project Management)  
**Primary Architecture Contracts:** [SYSTEM_ARCHITECTURE.md](../01-architecture/SYSTEM_ARCHITECTURE.md) | [MODULE_DEPENDENCIES.md](../01-architecture/MODULE_DEPENDENCIES.md) | [MULTI_TENANCY_SPECIFICATION.md](../01-architecture/MULTI_TENANCY_SPECIFICATION.md) | [INTEGRATION_ARCHITECTURE.md](../01-architecture/INTEGRATION_ARCHITECTURE.md) | [FRONTEND_ARCHITECTURE.md](../07-frontend/FRONTEND_ARCHITECTURE.md)  
**Companion Standards:** [CODING_STANDARDS.md](./CODING_STANDARDS.md) | [TESTING_STRATEGY.md](../09-quality/TESTING_STRATEGY.md)

> **Execution Scope Boundary:** Phases `0–3` (`backend/apps/{core,accounts,organizations,permissions,subscriptions,billing,documents,audit,outbox,notifications,reports,integrations,platform_admin}`, `frontend/`, `schema/`, `infra/postgres/init/`, and `.github/workflows/ci.yml`) are implemented and formally closed (`471a8d8`). Phase `4` (`apps/labops`, minimal foundational `researchops.ResearchProject` per `GOV-036`) and Phases `5–10` remain **`NOT STARTED / NOT AUTHORIZED`** until explicit Product Owner kickoff authorization. Do **not** implement Phase-4+ application modules ahead of authorization.

---

## 1. Repository Organization (`Phases 0–3` Active Layout + `Phases 4–10` Planned Targets)

Monorepo layout keeping documentation, Django modular monolith, Next.js App Router frontend, E2E/load test suites, and infrastructure definitions cleanly separated:

```text
procamp/
  docs/                         # Authoritative Waves 0-7 technical & product documentation
  backend/                      # Django + DRF modular monolith (Python 3.12+)
    config/                     # settings/{base,local,staging,production}.py, urls.py, celery.py, db_routers.py
    apps/
      core/                     # Base models (TenantScopedModel), UUIDv7, middleware, exceptions, health
      accounts/                 # Users, sessions, invite verify/accept, MFA, password reset
      organizations/            # Tenants, campuses, departments, memberships, institution_relationships
      permissions/              # Permissions catalog, roles, overrides, ScopeResolver
      subscriptions/            # Plans, subscriptions, entitlements, SubscriptionGuard
      billing/                  # Invoices, manual payment transactions, UTR verification
      documents/                # file_records, two-step S3 presigner, magic-byte check, optional AV
      audit/                    # audit_logs, platform_audit_logs, redacted AuditService
      outbox/                   # outbox_events, outbox_processed_consumers, claim_outbox_batch()
      notifications/            # Inbox, preferences, email renderer, Beat sweepers
      labops/                   # Layer 2A: laboratories, assets, maintenance, calibration, inventory, bookings, imports
      researchops/              # Layer 2B: faculty/student profiles, projects, guides, milestones, funding, pubs, patents
      industryops/              # Layer 2C: companies, contacts, mous, internships, visits, sponsored_projects, outcomes
      analytics/                # Read-only projections, 38 metrics, Redis metric caching
      reports/                  # Async CSV/XLSX/PDF report builders, formula neutralization, data_exports
      integrations/             # Cross-module orchestrators, outbox consumers, external adapters
      platform_admin/           # Control Plane views/services routing through DATABASES['platform_admin']
    tests/                      # Unit, real PostgreSQL 16 RLS, concurrency, and workflow integration suites
  frontend/                     # Next.js App Router + React + TypeScript + Tailwind + shadcn/ui + Recharts
    app/                        # (auth)/, q/[qrIdentifier]/, (platform)/, (platform-admin)/platform/
    components/                 # ui/, layout/, forms/, tables/, charts/, shared/
    features/                   # auth/, organization/, billing/, labops/, researchops/, industryops/, analytics/, notifications/, platform-admin/
    lib/                        # api/{generated/, client.ts, server-fetch.ts}, auth/, permissions/, formatting/, validation/
    tests/                      # Vitest + React Testing Library + MSW unit/component tests
    e2e/                        # Playwright cross-browser + mobile + @axe-core accessibility suite
  infra/                        # PG init/CI helpers active (`infra/postgres/init/`); production IaC/cloud vendor PENDING (`GOV-026`)
  scripts/                      # Developer bootstrap & OpenAPI-to-TS codegen helpers
```

---

## 2. Backend Development Guidelines (`Django` Modular Monolith)

### 2.1 Domain Layering & 3-Layer App Structure (`MODULE_DEPENDENCIES.md`)
- **Strict Acyclic Hierarchy (`Layer 4 → 3 → 2 → 1 → 0`):**
  - Shared foundation apps (`Layer 0–1`: `core`, `accounts`, `organizations`, `permissions`, `documents`, `audit`, `outbox`, `subscriptions`, `billing`) must **never** import `labops`, `researchops`, `industryops`, `analytics`, `reports`, or `integrations` (quotas use registered protocol/adapters).
  - `researchops` (`Layer 2B`) depends **only** on `Layer 0–1`; it never imports `labops` or `industryops`.
  - `labops` (`Layer 2A`) and `industryops` (`Layer 2C`) may call `researchops.services` / `researchops.selectors` **only** (never `researchops.models` directly for cross-module writes or querying internal private details).
  - Cross-module Django `ForeignKey` relations use lazy string labels (e.g., `'researchops.ResearchProject'`) to prevent import cycles; `import-linter` CI checks fail any forbidden import.
- **Internal Module Structure:**
  1. `views.py` / `serializers.py`: Input parsing, HTTP status codes, OpenAPI decorators (`drf-spectacular`), permission & `SubscriptionGuard` enforcement. Zero multi-table business orchestration in views.
  2. `services.py` & `selectors.py`: Business rules, `@transaction.atomic()`, `SELECT ... FOR UPDATE` concurrency locks, quota checks, `AuditService.log(...)`, `OutboxService.publish(...)`.
  3. `models.py` & `managers.py`: Inherits `TenantScopedModel`, attaches `TenantScopedManager.for_tenant(tenant_id)`, declares explicit composite FKs and PostgreSQL `CHECK` / `UNIQUE` constraints.

### 2.2 Tenant Context, Transactions & Async Work
- **Fail-Closed Manager Usage:** Never call unfiltered `.objects.all()` on Tier 2/3 models inside business endpoints or workers without active `tenant_context(tenant_id)`. `TenantScopedManager.for_tenant()` raises an exception if called outside verified tenant context.
- **Keep Transactions Short & Pure:** Do **not** invoke S3 network calls, SMTP sending, or external HTTP requests inside `@transaction.atomic()`. Perform S3 presign generation or email dispatch strictly outside transactions / post-`on_commit()`.
- **Mandatory Transactional Outbox:** Never invoke `celery_task.delay()` inside a mutable service without persisting an `outbox_events` record inside the same `@transaction.atomic()` block (only ephemeral pre-tenant auth flows like password reset email directly after commit).
- **Control Plane Isolation:** Only explicit `platform_admin` services with verified `user.is_platform_admin == True`, JWT `mfa == True`, and non-empty `reason` may route writes to `DATABASES['platform_admin']`.

### 2.3 Error Handling
- Raise typed domain exceptions (`BookingConflictError`, `QuotaExceededError`, `InsufficientStockError`, `AssetHasHistoryError`, `InvalidStateTransitionError`) mapped centrally to `API_ERROR_HANDLING.md` JSON envelopes. Never leak raw SQL exceptions (`42501`), stack traces, or cross-tenant record existence (`404 RESOURCE_NOT_FOUND`).

---

## 3. Frontend Development Guidelines (`Next.js App Router`)

### 3.1 Server vs. Client Architecture & Zero-Token Storage (`FRONTEND_ARCHITECTURE.md`)
- **Cookie-Forwarded SSR:** `(platform)/layout.tsx` uses server-only `server-fetch.ts` (`INTERNAL_API_BASE_URL`) forwarding incoming `cookies()` to `/api/v1/auth/me/`. Redirect to `/login` on `401` or `/mfa` on `MFA_ENROLLMENT_REQUIRED` **before** rendering workspace shells.
- **Zero Token Persistence:** Never store JWTs in `localStorage`, `sessionStorage`, `IndexedDB`, or `NEXT_PUBLIC_*`. Do not cache authenticated `/api/v1/*` JSON payloads inside PWA service workers.
- **Canonical Routes (`ADR-002`):** Follow `/organization/*`, `/labops/assets/*` (UI label *"Equipment & Assets"* allowed), `/researchops/*`, `/industryops/*`, and `(platform-admin)/platform/*`. Never introduce unaligned `/equipment` or `/engagements` routes.

### 3.2 Client API Fetching, Caching & Form Boundaries
- **Typed API Layer:** Regenerate `lib/api/generated/` automatically from Django's `openapi-v1.yaml` via CI sync checks. Use `client.ts` (`credentials: 'include'`) injecting `X-CSRFToken` on unsafe HTTP methods and coordinating silent single-flight `POST /api/v1/auth/refresh/` on `401 TOKEN_EXPIRED`.
- **Server State (`TanStack Query` — `APPROVED` `GOV-033` `2026-11-27`):** Namespace every query key with `active_tenant.id` (`['t', tenantId, ...]`). On tenant switch, invoke `queryClient.clear()` + `router.refresh()`. **Prohibit optimistic updates** on bookings, stock transactions, billing, quotas, or state transitions.
- **Forms & Validation:** Build all operational forms with `react-hook-form` + `zod`, displaying server `field_errors` and structured banner errors (`QUOTA_EXCEEDED`, `BOOKING_CONFLICT`, `SUBSCRIPTION_EXPIRED`) cleanly alongside `request_id` on unexpected `500` errors.
- **UX-Only Permission Hiding:** Use `<PermissionGate>` / `can()` solely to avoid dead controls; never trust frontend gating for security. Always wrap heavy charts (`Recharts`), QR scanners (`html5-qrcode`/`zxing`), and Excel previewers with `next/dynamic` (`ssr: false` where browser media APIs require).
- **Mandatory UI States:** Every page and panel must handle loading (`Skeleton`), empty (`EmptyState`: setup vs zero-filters vs permission-restricted), error (`ErrorState`), `GRACE_PERIOD` warnings, and `EXPIRED_RESTRICTED` read-only banners (`DESIGN_SYSTEM.md`).

---

## 4. Database Development Guidelines (`PostgreSQL 16+`)

1. **Dual-Role Migration Separation:** Write and apply all schema/RLS migrations as `labops_migrator` (table owner). Runtime web and Celery processes **must** run exclusively as `labops_app` (`NOSUPERUSER NOBYPASSRLS`).
2. **Tiered RLS Checklist on Every New Table:** Every new tenant-owned table requires `tenant_id UUID NOT NULL`, `UNIQUE (tenant_id, id)`, composite `(tenant_id, ...)` foreign keys referencing parent tables, `ENABLE ROW LEVEL SECURITY`, and `FORCE ROW LEVEL SECURITY` (`AS RESTRICTIVE FOR ALL TO labops_app`). Also revoke `UPDATE, DELETE` from `labops_app` and attach `prevent_immutable_mutation()` on append-only history/ledger tables.
3. **PgBouncer Transaction Pooling Discipline:** Keep `DATABASE_CONN_MAX_AGE = 0`. Never execute session-level `SET app.current_tenant_id = ...` or `PREPARE` statements; always use transaction-local `SET LOCAL` (`set_config(..., true)`).
4. **Indexing Discipline:** Lead hot indexes with `tenant_id` (e.g., `(tenant_id, campus_id, department_id, status)`). Add partial indexes for active/alert queues (`WHERE is_latest = true`, `WHERE is_read = false`).
5. **Expand-and-Contract Migrations:** Never issue breaking `DROP COLUMN`, `RENAME COLUMN`, or destructive `NOT NULL` alterations in the same deployment as active legacy containers. Add nullable/default columns in Release N, backfill, deploy reading code, and contract in Release N+1 (`RELEASE_MANAGEMENT.md`).

---

## 5. Protecting Tenant Isolation & Cross-Module Boundaries (Developer Guardrails)

| Anti-Pattern (Strictly Forbidden) | Required Safe Practice | Enforcement Gate |
|---|---|---|
| Reading `X-Tenant-ID` header or body `tenant_id` in views | Derive `tenant_id` solely from signed JWT + verified active membership | Middleware audit + Security test suite |
| Querying Tier 2/3 tables without `tenant_context` | Bind `SET LOCAL app.current_tenant_id` per transaction; test under `labops_app` | PostgreSQL `FORCE RLS` fail-closed + CI PG 16 tests |
| Writing directly to another module's models (`industryops` → `ResearchProject.objects.create()`) | Invoke `researchops.services.create_project_for_sponsorship(...)` interface | `import-linter` CI block + PR review |
| Calling `celery_task.delay()` before DB commit | Write `outbox_events` row inside `@transaction.atomic()` + `on_commit()` hint | Code review + Outbox rollback test |
| Storing raw tokens/JWTs in `localStorage` or S3 public ACLs | `HttpOnly` cookies + `BlockAllPublicAccess = True` + 60–300s presigned GET URLs | `ENVIRONMENT_CONFIGURATION` + Playwright security test |
| Testing DB behavior on SQLite | Execute integration & concurrency suites against real **PostgreSQL 16** | Blocking CI Stage 6 |

---

## 6. General Engineering Workflow & Governance

- **Branching & PRs:** Feature branches off protected `main`; small, cohesive PRs linking Story IDs (`US-*`) and Acceptance Criteria (`AC-*`).
- **Automated PR Gates:** Formatting, linting, strict typing, `import-linter` DAG, OpenAPI validation (`spectacular --validate`), unit tests, real-PG RLS/concurrency suite, and dependency/secret scans must pass before review approval (`TESTING_STRATEGY.md §10`).
- **Code Review Rules:** At least 1 peer review; security-sensitive changes (RLS, auth, RBAC, billing, S3 presign, cross-module FKs, migrations) require Senior Architect / Security Lead sign-off.
- **Documentation Sync:** Any change to API routes, error codes, environment variables, or schema must update the matching Wave 2–6 spec and regenerate `openapi-v1.yaml` / TypeScript DTOs in the same PR. Never modify `labops-master-prd-architecture.md` without formal product governance.
- **Definition of Ready (DoR):** Story references unambiguous accepted specification, resolved PO/Security/Infra dependencies (no hidden **`UNRESOLVED`** blocker), clear API/DB impact, and testable `Given/When/Then` criteria.
- **Definition of Done (DoD):** Code + unit/negative tests + real PG 16 RLS/constraint tests pass; zero `import-linter`/OpenAPI drift; UI covers loading/empty/error/responsive/accessibility states; audit log & outbox hooks verified; PR reviewed and merged cleanly.
