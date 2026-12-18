# LabOps Phase 6 — M6.5 Implementation & Verification Report (Industry Visits & Expert Sessions)

> **Milestone:** Phase 6 — `M6.5` Industry Visits & Expert Sessions (`AC-IND-04`, `M6-PO-09-A`–`H` + 4 Lifecycle Rulings)
> **Worktree & Branch:** `C:/workflow/procamp-m62` · `feature/m6-5-industryops-visits-expert-sessions` (branched from `main` at `2e1c7491bf0edc50daebbe77bbae1268438ab79c`, PR #20 merge)
> **Report Date:** `2026-12-18`
> **Local Verification Verdict:** **PASS (`Offline Backend, Static, OpenAPI/TS Sync & Frontend Suites`) · `PG16` & Dynamic Playwright Staged for GitHub Actions CI**

---

## 1. Milestone Scope & Implemented Deliverables

`M6.5` delivers institutional management of `faculty_industry_visits` and `expert_sessions` in strict compliance with `M6-PO-09-A` through `M6-PO-09-H` and all four lifecycle rulings (`AC-IND-04`), without database migrations (`0001`–`0004` preserved), without modifying `backend/apps/permissions/catalog.py`, without enabling `GOV-015`, without weakening `GOV-010`/`GOV-024`, and without emitting outbox notifications (`OutboxEvent` = `0`, `visit.scheduled`/`expert_session.scheduled` deferred at `P1`).

### Database & OpenAPI Configuration (`backend/`)
- **Zero Migrations:** Reuses M6.1 `faculty_industry_visits` (`chk_visits_participants` `>= 0`) and `expert_sessions` (`TIMESTAMPTZ session_date`, `chk_sessions_attendees` `>= 0`), composite tenant/org/company/member FKs, and PostgreSQL `FORCE ROW LEVEL SECURITY` (`0001`–`0004` unchanged).
- **Enum Registration (`config/settings/base.py`):** Registered `IndustryVisitStatusEnum` and `ExpertSessionStatusEnum` in `SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]`.

### Backend Access Control, Selectors, Lifecycle Services & APIs (`backend/apps/industryops/`)
- **RBAC, Org Scope, Faculty Self-Ownership & Eligibility (`services/access.py`):**
  - `VISIT_VIEW_PERMISSIONS` (`industryops.visits.manage`, `industryops.companies.view`) vs `VISIT_WRITE_PERMISSIONS` (`industryops.visits.manage` ONLY).
  - `EXPERT_SESSION_VIEW_PERMISSIONS` (`industryops.visits.manage`, `industryops.companies.manage`, `industryops.companies.view`) vs `EXPERT_SESSION_WRITE_PERMISSIONS` (`industryops.visits.manage`, `industryops.companies.manage`).
  - `COMPANY_OPTIONS_VIEW_PERMISSIONS` and `MEMBER_SELECTOR_VIEW_PERMISSIONS` extending `.companies.view` / `.companies.manage` with `.visits.manage`.
  - `ScopeResolver` org enforcement via `Department.campus_id` and `department_id` (`filter_visits_by_scope`, `visit_allowed_in_scope`, `get_visit_for_scope`, `filter_expert_sessions_by_scope`, `expert_session_allowed_in_scope`, `get_expert_session_for_scope`), plus non-oversight `faculty_member` and `OWNED_ONLY` self-ownership enforcement (`lead_faculty_membership_id == caller` / `coordinator_membership_id == caller`) while `department_head` manages all rows in `scope.department_ids`.
  - Cross-scope non-`INACTIVE` active-tenant partner validation (`resolve_and_validate_non_inactive_company`) and standalone active `Membership` + `User` eligibility (`resolve_and_validate_visit_session_member`) without requiring a ResearchOps `FacultyProfile`.
- **Visit Lifecycle & Audited Corrections (`services/visits.py`):**
  - `create_visit()` & `update_visit()` supporting `PLANNED` (`visit_date >= tenant_local_today` in `tenants.timezone`) and direct `COMPLETED` historical backfill (`visit_date <= tenant_local_today`, mandatory non-blank `summary`, rejecting `CANCELLED` on create `400`).
  - Transitions `PLANNED -> COMPLETED | CANCELLED`, terminal `CANCELLED` immutability (`409`), `DELETE` blocked (`405`), controlled audited `COMPLETED` corrections (`purpose`, `summary`, `visit_date <= tenant_local_today`, `participant_count >= 0` with required `expected_updated_at` and immutable structural FKs -> `409 CONFLICT`), and `participant_count = 0` valid across all states including `COMPLETED`.
- **Expert Session Lifecycle, TZ Rules & Audited Corrections (`services/expert_sessions.py`):**
  - `validate_aware_session_datetime()`, `create_expert_session()`, & `update_expert_session()` rejecting naive `session_date` timestamps (`400`), allowing `SCHEDULED` (`session_date >= now`) or direct `COMPLETED` backfill (`session_date <= now`, explicit `attendee_count >= 0`, rejecting `CANCELLED` on create `400`), transitioning `SCHEDULED -> COMPLETED | CANCELLED`, and supporting controlled audited `COMPLETED` corrections with `expected_updated_at` -> `409 CONFLICT`.
- **Selectors, Serializers, Views & OpenAPI (`selectors.py`, `serializers.py`, `views.py`, `urls.py`, `schema/openapi-v1.yaml`):**
  - Added `GET /api/v1/industryops/companies/options/` (returning strictly `id`, `name`, `status`, `industry_sector`, `city` for non-`INACTIVE` active-tenant companies across `Company.owner_membership_id` CRM boundaries).
  - Extended `GET /api/v1/industryops/members/` with `?campus_id=`/`?department_id=` intersected within caller scope and `[caller]` cap for non-oversight `faculty_member`/`OWNED_ONLY`.
  - Added `GET/POST /api/v1/industryops/visits/`, `GET/PATCH /api/v1/industryops/visits/{id}/`, `GET/POST /api/v1/industryops/expert-sessions/`, and `GET/PATCH /api/v1/industryops/expert-sessions/{id}/` (`StrictTimezoneAwareDateTimeField`, `?date_from`/`?date_to` evaluated in `tenants.timezone`, optional `Idempotency-Key` support, `DELETE` -> `405`).

### Frontend Workspaces (`frontend/`)
- Regenerated OpenAPI TypeScript schema (`lib/api/generated/v1.ts`) and added typed M6.5 client methods/types (`lib/api/industryops.ts`).
- Added permission-gated navigation entries `"Industry Visits"` (`CalendarClock`) and `"Industry Expert Sessions"` (`Presentation`) in `components/layout/AppShell.tsx`.
- Created TZ conversion helpers (`components/industryops/VisitSessionTime.ts`), status/count badges (`VisitBadges.tsx`, `ExpertSessionBadges.tsx`), create/edit/transition/correction/read-only dialogs (`VisitDialogs.tsx`, `ExpertSessionDialogs.tsx`), `/industryops/visits` (`app/(platform)/industryops/visits/page.tsx`), and `/industryops/expert-sessions` (`app/(platform)/industryops/expert-sessions/page.tsx`) with loading/empty/populated/error (`request_id`) states, zero `PSC-07`/`08` fields or uploads, zero `DELETE`, and zero M6.7 KPI cards.

### Test Suites (`backend/tests/`, `frontend/tests/`, `frontend/e2e/`)
- `backend/tests/test_phase6_m65_unit.py` (`10` unit tests covering RBAC, CRM/document/notification/PII non-escalation, org & self-only scoping, backfill, TZ day boundaries, `0` counts, `COMPLETED` corrections, view/serializer contracts, and zero migrations beyond `0004`).
- `backend/tests/test_phase6_m65_postgres.py` (`2` PG16 `postgres_rls` tests exercising end-to-end roles, `DENY` overrides, `Asia/Kolkata` vs `UTC` `TIMESTAMPTZ` midnight boundaries, composite FKs, DB `CHECK` `>= 0`, `FORCE RLS`, cross-tenant `404`, `GRACE_PERIOD`, `Idempotency-Key`, zero `OutboxEvent`s, and concurrent `409` optimistic lock race).
- `frontend/tests/phase6-m65-visits-expert-sessions.test.tsx` (`4` Vitest + RTL tests covering proxy pathname header, nav gating, TZ conversion math, `.companies.view` read-only view + `ErrorState`, `COMPLETED` backfill/correction/`409` recovery, and `.companies.manage` compat write).
- `frontend/e2e/phase6-m65-visits-expert-sessions.spec.ts` (`4` desktop `1280×800` & mobile `390×844` Playwright + `@axe-core/playwright` scenarios covering SSR auth redirect and full backfill/correction/read-only lifecycle).

---

## 2. Local Verification Summary (Observed After Final Edits)

- **Backend (`C:/workflow/procamp-m62/backend`):**
  - `.\.venv\Scripts\python.exe -m ruff format --check .`: **PASS** (`324 files already formatted`)
  - `.\.venv\Scripts\python.exe -m ruff check .`: **PASS** (`All checks passed!`)
  - `.\.venv\Scripts\python.exe -m mypy config apps tests/test_phase6_m65_unit.py tests/test_phase6_m65_postgres.py`: **PASS** (`Success: no issues found in 256 source files`)
  - `.\.venv\Scripts\lint-imports.exe`: **PASS** (`Analyzed 241 files, 878 dependencies`; `Contracts: 5 kept, 0 broken`)
  - `.\.venv\Scripts\python.exe -m bandit -q -r config apps -c pyproject.toml`: **PASS** (exit `0`)
  - `.\.venv\Scripts\python.exe manage.py check --settings=config.settings.test`: **PASS** (`System check identified no issues (5 silenced)`)
  - `.\.venv\Scripts\python.exe manage.py spectacular --validate --fail-on-warn --settings=config.settings.test`: **PASS** (exit `0`)
  - `.\.venv\Scripts\python.exe -m pytest -m "not postgres_rls and not cloud_live" --cov=apps/industryops --cov-branch --cov-fail-under=85`: **PASS** (`395 passed, 61 deselected in 97.16s`; `apps/industryops` branch coverage = **`85.74%`** >= `85%`)
- **Frontend (`C:/workflow/procamp-m62/frontend`):**
  - `npx prettier --check` (all 12 M6.5 modified/created files): **PASS** (`All matched files use Prettier code style!`)
  - `npm run lint`: **PASS** (`0` errors, `0` warnings)
  - `npm run typecheck` (`next typegen && tsc --noEmit`): **PASS** (`Types generated successfully`)
  - `npm run test` (`vitest run`): **PASS** (`17` test files, `110` tests passed, incl. `4` in `tests/phase6-m65-visits-expert-sessions.test.tsx`)
  - `npm run build` (`next build`): **PASS** (compiled `/industryops/visits` and `/industryops/expert-sessions`)
  - `npx playwright test e2e/phase6-m65-visits-expert-sessions.spec.ts --list`: **PASS** (`4` tests collected across `desktop-chromium` & `mobile-chromium`)
- **Pending GitHub Actions CI Gates (Local Host Lacks PG 16 / Redis / Docker):**
  - Live PostgreSQL 16 integration tests (`test_phase6_m65_postgres.py`), `postgres_rls` full suite, and full-stack Playwright + `@axe-core/playwright` E2E execute via GitHub Actions CI on PR push/pull_request.
