# LabOps — Engineering Coding Standards

**Document Status:** Active (Wave 7 — Implementation Readiness & Project Management)  
**Companion Guidelines:** [DEVELOPMENT_GUIDELINES.md](./DEVELOPMENT_GUIDELINES.md) | [API_SPECIFICATION.md](../05-api/API_SPECIFICATION.md) | [API_ERROR_HANDLING.md](../05-api/API_ERROR_HANDLING.md) | [API_VERSIONING.md](../05-api/API_VERSIONING.md) | [DATABASE_DESIGN.md](../02-database/DATABASE_DESIGN.md) | [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md)

> **Tooling Status Notice:** Specific formatter, linter, typechecker, and codegen tools noted below (`ruff`, `mypy`, `eslint`, `prettier`, `pytest`, `Vitest`, `Playwright`, `gitleaks`, `import-linter`, `openapi-typescript`, `TanStack Query`, `UUIDv7`) reflect **`APPROVED`** engineering baselines (`GOV-032`–`GOV-035`, `2026-11-27`) alongside accepted architectural and security standards (`HttpOnly`, RLS, paise money, error envelopes).

---

## 1. Python / Django Standards (`Backend`)

- **Formatting & Linting (`APPROVED` `GOV-034`):** `ruff format` (88-char line width, Python 3.12+ target) + `ruff check` + `import-linter` enforcing `MODULE_DEPENDENCIES.md` acyclic DAG.
- **Type Hints (`APPROVED` `mypy` — `GOV-034`):** Full PEP 484 type annotations required on all `services.py`, `selectors.py`, utilities, and custom DRF permission classes (`disallow_untyped_defs` recommended on core/service modules).
- **Naming Conventions:** `PascalCase` classes/enums, `snake_case` functions/methods/variables/fields, `UPPER_SNAKE_CASE` constants & domain error codes, descriptive verb-noun service names (`assign_technician`, `record_stock_transaction`).
- **Django Model Conventions:**
  - Inherit `TenantScopedModel` for Tier 3 entities (`id = UUID7Field(primary_key=True)`, `tenant_id = models.UUIDField(db_index=True)`).
  - Never name money fields `price` or `cost` with decimals; always suffix `_paise` with `BigIntegerField` (`CHECK >= 0`). Store quantities as `DecimalField(max_digits=14, decimal_places=3)` (`Decimal`, never `float`).
  - Use `TextChoices` mapped cleanly to PostgreSQL `VARCHAR` + `CHECK` constraints (`DATABASE_DESIGN.md §7`). Never rely solely on model `.clean()`; mirror critical invariants in `Meta.constraints`.
- **Service & Selector Conventions:**
  - Put all state mutations inside `services.py` wrapped with `@transaction.atomic()`, validating state transitions explicitly before saving history records (`*_status_history`) and publishing `OutboxService.publish(...)`.
  - Keep `selectors.py` read-only, enforcing `TenantScopedManager.for_tenant(tenant_id)` + `ScopeResolver` filters + explicit `select_related` / `prefetch_related` (no N+1 queries).
- **DRF Serializer & View Conventions:**
  - Declare `tenant_id`, `created_at`, `updated_at`, and server-derived foreign keys (`campus_id`, `department_id` on assets) strictly read-only on write serializers.
  - Explicitly annotate every ViewSet method with `drf-spectacular` `@extend_schema(...)` so generated `openapi-v1.yaml` matches `API_SPECIFICATION.md` cleanly.
  - Attach explicit DRF `permission_classes` + `SubscriptionGuard` on every view; never rely on implicit global defaults alone.
- **Exceptions, Logging & Transactions:**
  - Raise domain exceptions caught by the unified DRF handler (`API_ERROR_HANDLING.md`). Include `request_id` via structured JSON logging; redact `password*`, `token*`, `cookie`, `secret*`, and `mfa_*` automatically.
  - Never suppress bare `Exception` silently around DB writes or outbox publishing.
- **Testing Conventions (`APPROVED` `pytest` — `GOV-032`):** Co-locate domain tests (`test_models.py`, `test_services.py`, `test_api.py`, `test_rls.py`, `test_concurrency.py`); assert query counts (`django-assert-num-queries`) on collection/dashboard endpoints.

---

## 2. TypeScript / Next.js Standards (`Frontend`)

- **Strict TypeScript (`tsconfig.json`):** Enforce `"strict": true`, `"noUncheckedIndexedAccess": true`, `"noImplicitAny": true`. Ban `any` (use `unknown` + narrowing or generated OpenAPI DTO types).
- **Naming Conventions:** `PascalCase.tsx` for React components; `camelCase.ts` for utilities & `use*` hooks; `kebab-case` for Next.js route folders (`sponsored-projects`, `expert-sessions`).
- **Component & Server/Client Boundaries:**
  - Default to **React Server Components** inside `app/` pages/layouts for initial session auth (`server-fetch.ts`) and static layout shells.
  - Add `'use client'` strictly at leaf interactive components (tables, drawers, forms, charts, QR camera scanner); never pass secret tokens or sensitive raw cookies into Client Component props.
- **Hooks & State Management:**
  - Isolate server data fetching inside domain hook modules (`features/<module>/hooks.ts`) wrapping `TanStack Query` (`APPROVED` `GOV-033`) with tenant-scoped query keys (`['t', tenantId, ...]`).
  - No global Redux store; separate Auth Context, Query Cache, `useSearchParams` filters, and `react-hook-form` + `zod` form schemas (`FRONTEND_ARCHITECTURE.md §5`).
- **API Client & Forms:** All client requests route through `lib/api/client.ts` (never call raw `fetch` with untyped responses across feature folders). Validate every form schema with `zod` and map server `field_errors` directly to form inputs.
- **Error Handling & Accessibility:** Use Tailwind CSS + `Design System` CSS variables (`--primary`, `--destructive`, etc. — no arbitrary hardcoded hex colors); target WCAG 2.2 AA (`aria-sort`, keyboard focus traps inside Drawers/Dialogs, >= 44×44px mobile touch targets, `prefers-reduced-motion`).

---

## 3. PostgreSQL Conventions (`PostgreSQL 16+`)

- **Identifiers & Naming:** Strict `snake_case` plural table names (`maintenance_tickets`, `mou_agreements`) and singular column names (`operational_status`, `qr_identifier`).
- **Primary Keys & Tenant Columns:**
  - Every table PK: `id UUID PRIMARY KEY` (`pk_<table_name>`), defaulting to Python-generated **UUIDv7** (`APPROVED` `GOV-035`). Never expose `BIGSERIAL` / sequential integers.
  - Every Tier 3 table includes `tenant_id UUID NOT NULL` with composite `UNIQUE (tenant_id, id)` when referenced by child tables (`uq_<table_name>_tenant_id_id`).
- **Standard Constraint & Index Prefixes (`DATABASE_CONSTRAINTS.md`):**
  - Primary keys: `pk_<table>`
  - Foreign keys: `fk_<table>_<target>` (e.g., `fk_assets_laboratory_hierarchy`, composite `(tenant_id, ...)`)
  - Unique constraints/indexes: `uq_<table>_<purpose>` (e.g., `uq_sub_active_per_tenant`, `uq_calib_latest`)
  - Check constraints: `chk_<table>_<rule>` (e.g., `chk_invoice_total_sum`, `chk_project_member_participant`)
  - Exclusion constraints: `excl_<table>_<rule>` (`excl_bookings_asset_overlap`, `excl_bookings_lab_overlap` using `btree_gist`)
  - Non-unique indexes: `idx_<table>_<cols>` (always lead with `tenant_id` on Tier 2/3 tables)
- **Migrations Naming:** Django sequential prefixes (`0001_initial`, `0002_enable_rls_policies`) owning both DDL and explicit `RunSQL` RLS/trigger/exclusion statements under `labops_migrator`. Keep migrations deterministic and backward-compatible (`expand-and-contract`).
- **RLS Policy & GUC Template:**
  - Standard policy on Tier 3 tables: `CREATE POLICY tenant_isolation_policy ON <table_name> AS RESTRICTIVE FOR ALL TO labops_app USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);`
  - Always set context transaction-locally: `SELECT set_config('app.current_tenant_id', %s, true);`.

---

## 4. API Design Standards (`/api/v1/`)

- **REST & Versioning:** Uniform `/api/v1/<module>/<resource>/` trailing-slash URLs across all modules (`API_SPECIFICATION.md`, `API_VERSIONING.md`). Breaking schema/URL changes strictly require `/api/v2/` + `Deprecation` / `Sunset` headers (`>= 90d` internal, `>= 180d` external).
- **Pagination, Filtering & Sorting:** Standard `?page=1&page_size=25` (`default = 25`, `max = 100`) returning `{ count, next, previous, results }`. Reject non-allowlisted `?ordering=` or filter parameters with `400 VALIDATION_ERROR`.
- **Idempotency:** Support UUID `Idempotency-Key` header (24h TTL scoped to `(tenant_id, endpoint, key)`) on invoicing, payment verification, UTR submission, stock transactions/adjustments, bulk imports, funding transactions, and sponsored project creation; mismatch payload returns `422 IDEMPOTENCY_KEY_MISMATCH`.
- **Error Envelope & OpenAPI:** Return uniform `{ "error": { "code", "message", "status", "request_id", "timestamp", "details", "field_errors" } }` on all `4xx`/`5xx`. CI fails if `manage.py spectacular --validate --fail-on-warn` fails or `frontend/lib/api/generated/` drifts from `openapi-v1.yaml`.

---

## 5. Security Coding Standards

- **Zero Secrets in Code or Telemetry:** Never commit `.env`, private keys, DB passwords, or `NEXT_PUBLIC_*` secrets. Enable `gitleaks`, `bandit`, `pip-audit`, `npm audit`, and Sentry PII scrubbing (`send_default_pii = False`).
- **Cookies & CSRF:** Authentication uses strictly `HttpOnly; Secure; SameSite=Lax` cookies (`labops_access`, `labops_refresh`) + `csrftoken` (`X-CSRFToken` enforced on all unsafe methods).
- **Tenant & Permission Checks:** Never read client `X-Tenant-ID`; wrap every DB transaction in `tenant_context`; validate permissions server-side (`permission_classes` + `ScopeResolver`); enforce non-superuser `labops_app` (`rolbypassrls = false`) via startup check.
- **File Uploads, Formula Safety & Audit/Privacy:** Two-step S3 upload (`upload-url` → `PUT` → `confirm`) rejecting `.svg`/executables via magic-byte checks; issue `60–300s` `Content-Disposition: attachment` URLs; escape `= + - @ \t \r` in exported CSV cells; log mutations atomically to immutable `audit_logs` / `platform_audit_logs`; enforce `student_profiles` data minimization (`DATA_PRIVACY.md`).

---

## 6. Git & Workflow Conventions (`APPROVED` `GOV-032`/`034` Engineering Rules)

- **Branch Naming:** `<type>/<story-id>-<short-kebab-summary>` (e.g., `feat/US-LAB-07-booking-exclusion`, `fix/US-AUT-02-refresh-race`, `docs/wave7-index`). Allowed types: `feat`, `fix`, `refactor`, `test`, `docs`, `chore`, `hotfix`.
- **Commit Messages (`Conventional Commits`):** `<type>(<scope>): <imperative summary> [US-XXX-NN]` (e.g., `feat(labops): add btree_gist overlap constraint [US-LAB-07]`).
- **Pull Requests:** Must reference Story ID (`US-*`), acceptance criteria (`AC-*`), migration safety check (`expand-only` verification if DB changed), and test evidence summary. Force-pushes to `main` forbidden; squash-or-clean merge only after green CI & required reviews.
- **Release Tagging:** Semantic annotated Git tags (`vMAJOR.MINOR.PATCH` / `vMAJOR.MINOR.PATCH-rc.N` per `RELEASE_MANAGEMENT.md`) cut strictly from green `main` / release stabilization commits.
