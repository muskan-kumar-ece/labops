# LabOps Phase 5 — M5.4 Milestones, Deadline Management & Automated Notifications Implementation Report

**Project:** LabOps (Unified Multi-Tenant SaaS Monorepo)  
**Milestone:** M5.4 — Milestones, Deadline Management & Automated Notifications (`AC-RES-04`)  
**Branch:** `feat/researchops-m5.4-milestones-notifications`  
**Base Commit (`origin/main`):** `8a54e2e262f0d0eb103eae3fff19d7de04d6e6c1` *(PR #9 merged `2026-12-10T08:53:29Z`; post-merge CI Run `#128 / 48508969268` green `4/4`)*  
**Date:** 2026-12-10

---

## 1. Stage 1 Architecture Audit & Reconciliation

Before writing M5.4 code, the existing baseline at `8a54e2e2` was audited read-only and documented in [M5_4_IMPLEMENTATION_PLAN.md](./M5_4_IMPLEMENTATION_PLAN.md):

| Component | Baseline State (`8a54e2e2`) | M5.4 Action Taken |
|---|---|---|
| **`research_milestones` Schema & `FORCE RLS`** | Already deployed via `0003_researchops_m51_core_tables.py` & `0004_researchops_m51_fks_rls_and_triggers.py` (columns, `chk_research_milestones_status`, `idx_research_milestones_due`, `idx_research_milestones_proj`, composite FK `(tenant_id, research_project_id) -> research_projects(tenant_id, id) CASCADE`, Tier-3 `FORCE RLS`) | **Zero schema gaps found; zero migrations added.** Kept `0001`–`0005` untouched (`makemigrations --check --dry-run` clean). |
| **Milestone Lifecycle Graph** (`enums.py`) | `ResearchMilestoneStatus` existed (`PENDING`, `IN_PROGRESS`, `COMPLETED`, `OVERDUE`, `CANCELLED`; `PSC-03` excluded) | Added `MILESTONE_TERMINAL_STATUSES`, `MILESTONE_OPEN_DEADLINE_STATUSES`, and `ALLOWED_MILESTONE_STATUS_TRANSITIONS` per `BUSINESS_LOGIC_SPECIFICATION §2.14`. |
| **Domain Services & Access** (`services/milestones.py`, `services/access.py`) | Project scoping (`get_project_for_scope`) & participant notification helper existed; no milestone CRUD or deadline sweep | Created `services/milestones.py` (`list_project_milestones*`, `get_project_milestone`, `create_project_milestone`, `update_project_milestone`, `run_daily_milestone_deadline_sweep`); added `resolve_scoped_project_coordinators` in `access.py` without cross-importing `apps.labops` or `apps.notifications`. |
| **DRF API & OpenAPI** (`serializers.py`, `views.py`, `urls.py`, `schema/openapi-v1.yaml`) | `/members/`, `/guides/`, `/documents/` endpoints only | Exposed `/api/v1/researchops/projects/{project_id}/milestones/` (`GET`, `POST`) and `/{milestone_id}/` (`GET`, `PATCH`), added `ResearchMilestoneStatusEnum`, validated `openapi-v1.yaml`, and synced `frontend/lib/api/generated/v1.ts` only (no workspace UI ahead of M5.7). |
| **Celery Beat & Notifications** (`tasks.py`, `settings/base.py`, `notifications/services.py`) | `notifications_v1` consumer subscribed to `researchops.*`; `RESEARCH_MILESTONES` preference category existed; `_format_event_copy` lacked milestone branches & Beat had no ResearchOps sweep | Added `apps/researchops/tasks.py`, configured `RESEARCHOPS_MILESTONE_APPROACHING_DAYS = 7` (`RESEARCHOPS_SPEC §4.5`, `NOTIFICATION_SPEC §3.3`), routed to `"scheduled"` queue, registered `"researchops-daily-milestone-deadlines"` Beat schedule (`86400.0s`), and added non-PII notification formatters with sanitized `/researchops/projects/{id}` action URLs. |

---

## 2. Implemented Milestone API, Daily Sweep & Notification Behavior

### A. Milestone CRUD & State Machine (`apps/researchops/services/milestones.py`, `views.py`, `serializers.py`)
- **`GET /api/v1/researchops/projects/{project_id}/milestones/`** (`researchops.projects.view`):
  - Enforces tenant context, `ScopeResolver` on parent `ResearchProject`, and `LabOpsPagination`.
  - Supports validated query allowlist (`status`, `due_after`, `due_before`, `overdue_only`, `page`, `page_size`); rejects unknown parameters or `due_after > due_before` with `400 VALIDATION_ERROR`.
- **`POST /api/v1/researchops/projects/{project_id}/milestones/`** (`researchops.projects.update` or `.approve`):
  - Enforces `SubscriptionActiveWriteRequired` + service-layer `require_writable_subscription()`, supports optional `Idempotency-Key` (`24h`, `422` on payload mismatch), rejects unknown/spoofed fields (`completed_at`), restricts initial status to `PENDING` or `IN_PROGRESS`, locks parent project row and blocks terminal projects (`COMPLETED`, `CANCELLED`, `REJECTED` -> `409`), and records `AuditService.log_tenant_event("researchops.milestone_created")`.
- **`GET` & `PATCH /api/v1/researchops/projects/{project_id}/milestones/{milestone_id}/`**:
  - Enforces `(tenant_id, research_project_id, id)` match (`404` across tenants or across projects) and project `ScopeResolver`.
  - `PATCH` validates `expected_updated_at` (`409 CONFLICT`), rejects unknown/empty updates (`400`), blocks mutations on terminal projects or terminal (`COMPLETED`, `CANCELLED`) milestones (`409`), enforces `ALLOWED_MILESTONE_STATUS_TRANSITIONS`, automatically sets `completed_at = timezone.now()` on `COMPLETED`, and emits `researchops.milestone_updated` / `_completed` / `_cancelled` / `_marked_overdue` audit events.

### B. Scheduled Daily Beat Sweep, Concurrency & Deduplication (`tasks.py`, `milestones.py`)
- **Task & Schedule:** `researchops.run_daily_milestone_deadline_sweep` runs via `"researchops-daily-milestone-deadlines"` (`86400.0s`, `"queue": "scheduled"`) and supports deterministic `now` / `as_of_date` injection (`RESEARCHOPS_MILESTONE_APPROACHING_DAYS = 7` default).
- **Bounded Keyset Batching & Locking:** Sweeps active/pilot tenants in ascending `id__gt` batches inside isolated per-tenant `with tenant_context(tid), transaction.atomic():` transactions, queries open (`PENDING` / `IN_PROGRESS`) milestones with ascending `id__gt` chunks (`batch_size=200`, zero offset drift), excludes terminal parent projects (`COMPLETED`, `CANCELLED`, `REJECTED`), batch-preloads guides and active member checks (zero N+1 queries), and acquires row locks (`select_for_update()`) in sorted `id` order before checking due dates / transitioning `OVERDUE` / publishing outbox events.
- **Deduplication Keys & Due-Date Changes:**
  - `researchops.milestone.approaching` -> `ms_due:{milestone_id}:{approaching_days}d:{due_date}` (`0 <= days_left <= approaching_days`).
  - `researchops.milestone.overdue` -> `ms_over:{milestone_id}:{due_date}` (`days_left < 0`).
  - Including `{due_date}` prevents duplicate notifications across daily or concurrent sweeps for the same deadline while cleanly permitting a fresh alert if a milestone's `due_date` is rescheduled.
  - Milestones with empty active recipient sets transition cleanly and record audit entries without consuming an approaching outbox key prematurely.
- **Recipient Scoping & Privacy:**
  - `approaching`: active `Membership` + `User` matching `principal_investigator_id` and active `ProjectGuide` rows (`include_active_team=False`).
  - `overdue`: PI + active guides + active non-`OWNED_ONLY` members holding `"researchops.projects.approve"` whose `ScopeResolver` allows `(campus_id, department_id)`.
  - Notification payloads and formatted alerts omit `description`, student emails/phones/roll numbers, and document contents; `action_url` uses validated internal paths (`/researchops/projects/{project_id}?tab=milestones&milestone_id={milestone_id}`); `NotificationCategory.RESEARCH_MILESTONES` continues to respect member `in_app_enabled` / `email_enabled` preferences.

---

## 3. Stage 5 Independent Review & Remediation Summary

An independent read-only security/PG16 subagent review inspected the complete M5.4 diff (`origin/main..working_tree`):
- **Production application code:** Zero CRITICAL, HIGH, or MEDIUM defects identified.
- **PG16 integration test fixes (`backend/tests/test_phase5_m54_postgres.py`):**
  1. `[HIGH-1]` Updated `Subscription` status toggling (`GRACE_PERIOD` / `ACTIVE` restore in `try ... finally`) to run inside `platform_admin_db_context()` + `transaction.atomic(using="platform_admin")` with `Subscription.objects.filter(...).update(...)` (complying with `REVOKE UPDATE ON subscriptions FROM labops_app`), and added `POST` (`403`) assertion alongside `PATCH` (`403`) and `GET` (`200`).
  2. `[HIGH-2]` Scoped the `app_notifs` verification query by `ms_app_id`'s approaching idempotency prefix (preventing collision with `ms_p2` on `p2`) and explicitly asserted `ms_p2` notified `{m_coord2.id}` separately.
- **Hardening improvements (`serializers.py`, `milestones.py`):**
  - `[LOW-2]` Shared unexpected-field validation across both `ResearchMilestoneCreateSerializer` and `ResearchMilestoneUpdateSerializer`.
  - `[LOW-1]` Skipped `OutboxService.publish` when `recipient_ids` is empty so empty-recipient approaching sweeps do not permanently consume the cycle key before a guide/PI is assigned.

---

## 4. Verification Results

### Executed & Passed Locally
- `python -m ruff check .` & `python -m ruff format --check .`: Passed (`0` lint errors, `278` files already formatted).
- `python -m mypy apps config tests/test_phase5_m54_unit.py tests/test_phase5_m54_postgres.py`: Passed (`0` errors across `226` source files).
- `lint-imports --config .importlinter`: Passed (`5 kept, 0 broken`).
- `python -m bandit -r config apps -c pyproject.toml -q`: Passed (`0` findings).
- `python manage.py check --settings=config.settings.test`: Passed (`0` issues, `5` silenced).
- `python manage.py makemigrations --check --dry-run --settings=config.settings.test`: Passed (`No changes detected`).
- `python manage.py spectacular --settings=config.settings.test --file schema/openapi-v1.yaml --validate --fail-on-warn`: Passed (`0` errors, `0` warnings).
- `pytest tests/test_phase5_m51_unit.py tests/test_phase5_m52_unit.py tests/test_phase5_m53_unit.py tests/test_phase5_m54_unit.py tests/test_phase4_m41_unit.py -q --cov=apps/researchops --cov-branch --cov-fail-under=85`: **58 passed**, `apps/researchops` branch coverage **94.08%** (`milestones.py` **93%**, `serializers.py` **98%**, `views.py` **93%**, `tasks.py` **100%**, `urls.py` **100%**, `enums.py` **100%**).
- `pytest -m "not postgres_rls and not cloud_live" -q --cov=apps --cov-branch`: **304 offline backend tests passed**, `0` failures (`apps` offline-only branch coverage `82%` locally solely because `@pytest.mark.postgres_rls` suites require PostgreSQL 16).
- `pytest --collect-only tests/test_phase5_m54_postgres.py -q`: Collected **1** PostgreSQL 16 integration/concurrency test (`TestPhase5M54PostgresIntegration`).
- Frontend checks (`c:/workflow/procamp-m54/frontend` with `npm ci`):
  - `npx prettier --check --end-of-line auto lib/api/generated/v1.ts`: Passed.
  - `npm run lint` (`eslint .`): Passed (`0` errors).
  - `npm run typecheck` (`next typegen && tsc --noEmit`): Passed.
  - `npm test` (`vitest run`): **11 test files, 75 tests passed**.
  - `npm run build` (`next build`): Passed cleanly.

### Executed & Passed in GitHub Actions CI Run `#131` (`48575056627`, Commit `007c38e3eb74a7c1496a82533b969e92fd8eedbe`)
- Following initial PG16 test-fixture fixes (`959eb0d` using `membership_id`/`role_id` UUID fields in `MembershipRole` fixtures, and `007c38e` using `run_daily_milestone_deadline_sweep(as_of_date=...)` for simulated future dates so `OutboxEvent.next_retry_at <= clock_timestamp()` for PostgreSQL `claim_outbox_batch()`), all **4/4** CI jobs passed:
  - **Backend Lint, Typecheck, DAG, OpenAPI & Real PG 16 Tests** (`149253186035`): `success`
    - Ruff format/lint, `mypy`, `import-linter`, `bandit`/audit, PG16 role setup, Stage 7a migration upgrade/populated-DB rollback/re-apply, and Stage 7b OpenAPI + live PG/Redis connectivity as `labops_app` all passed.
    - Stage 8 full backend + PG16 suite: **`339 passed, 6 deselected, 11 warnings`** with **`88.59%`** total branch coverage (`>= 85%` gate).
    - Stage 8 focused suites: **`52 passed`** (`87.24%`), **`105 passed`** (`86.12%`), and ResearchOps M5.1–M5.4 + PG16 suite **`63 passed`** with **`94.56%`** branch coverage (`milestones.py` `95%`, `serializers.py` `98%`, `views.py` `96%`, `tasks.py` `100%`).
  - **Frontend Format, Lint, Typecheck, Vitest & Next Build** (`149253185182`): `success` (**11 test files, 75 tests passed**, Prettier, ESLint, strict TS, audit, production Next.js build).
  - **Secret Detection (Gitleaks)** (`149253185784`): `success`.
  - **Phase 0-3 Full-Stack Playwright Smoke & Accessibility (PG 16 + Redis)** (`149255815508`): `success` (`50 passed` + `150 passed` E2E/axe checks).

---

## 5. Governance Boundaries Preserved

- **No migrations added or modified:** Existing `0001`–`0005` ResearchOps migrations preserved unchanged.
- **`GOV-004` & Innovation blocker:** Faculty vs student quota separation and unresolved `INNOVATION` quota handling untouched.
- **`GOV-015`:** `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`; canonical `researchops.*` permissions only.
- **`GOV-024`:** Student profiles remain non-login institutional records with zero PII leaked into milestone notification payloads or emails.
- **Scope discipline:** `PSC-03` (`SUBMITTED_FOR_REVIEW`), funding workflows, publications/patents, IndustryOps, advanced analytics, and ResearchOps frontend workspace pages (`M5.7`) excluded.
- **Protected WIP:** Verified `c:/workflow/procamp` M4.5 WIP remained untouched.

---

## 6. Changed Files Inventory

- **Modified:**
  - `backend/apps/notifications/services.py`
  - `backend/apps/researchops/enums.py`
  - `backend/apps/researchops/serializers.py`
  - `backend/apps/researchops/services/__init__.py`
  - `backend/apps/researchops/services/access.py`
  - `backend/apps/researchops/urls.py`
  - `backend/apps/researchops/views.py`
  - `backend/config/settings/base.py`
  - `backend/schema/openapi-v1.yaml`
  - `backend/tests/test_phase4_m41_unit.py`
  - `backend/tests/test_phase5_m51_unit.py`
  - `frontend/lib/api/generated/v1.ts`
  - `docs/05-api/API_SPECIFICATION.md`
  - `docs/00-project-foundation/DOCUMENTATION_INDEX.md`
- **Added:**
  - `backend/apps/researchops/services/milestones.py`
  - `backend/apps/researchops/tasks.py`
  - `backend/tests/test_phase5_m54_unit.py`
  - `backend/tests/test_phase5_m54_postgres.py`
  - `docs/11-project-management/M5_4_IMPLEMENTATION_PLAN.md`
  - `docs/11-project-management/M5_4_IMPLEMENTATION_REPORT.md`
