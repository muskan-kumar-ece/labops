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
- **`POST /api/v1/researchops/projects/{project_id}/milestones/`** (`researchops.projects.create`):
  - Enforces `SubscriptionActiveWriteRequired` + service-layer `require_writable_subscription()`, supports optional `Idempotency-Key` (`24h`, `422` on payload mismatch), rejects unknown/spoofed fields (`completed_at`), restricts initial status to `PENDING` or `IN_PROGRESS`, locks parent project row and blocks terminal projects (`COMPLETED`, `CANCELLED`, `REJECTED` -> `409`), and records `AuditService.log_tenant_event("researchops.milestone.created")`.
- **`GET` & `PATCH /api/v1/researchops/projects/{project_id}/milestones/{milestone_id}/`** (`researchops.projects.view` on `SAFE_METHODS` / `researchops.projects.update` on `PATCH`):
  - Enforces `(tenant_id, research_project_id, id)` match (`404` across tenants or across projects) and project `ScopeResolver`.
  - `PATCH` validates `expected_updated_at` (`409 CONFLICT`), rejects unknown/empty updates (`400`), blocks mutations on terminal projects or terminal (`COMPLETED`, `CANCELLED`) milestones (`409`), enforces `ALLOWED_MILESTONE_STATUS_TRANSITIONS`, automatically sets `completed_at = timezone.now()` on `COMPLETED`, and emits canonical `researchops.milestone.updated` / `.completed` / `.cancelled` / `.marked_overdue` audit events.

### B. Scheduled Daily Beat Sweep, Overdue Retry & Deduplication (`tasks.py`, `milestones.py`, `access.py`)
- **Task & Schedule:** `researchops.run_daily_milestone_deadline_sweep` runs via `"researchops-daily-milestone-deadlines"` (`86400.0s`, `"queue": "scheduled"`) and supports deterministic `now` / `as_of_date` injection (`RESEARCHOPS_MILESTONE_APPROACHING_DAYS = 7` default).
- **Bounded Keyset Batching, Retry & Locking:** Sweeps active/pilot tenants in ascending `id__gt` batches inside isolated per-tenant `with tenant_context(tid), transaction.atomic():` transactions, queries open (`PENDING` / `IN_PROGRESS`, `due_date <= horizon_date`) milestones plus un-notified `OVERDUE` milestones (`due_date < ref_date` with `~Exists(...)` matching `OutboxEvent` `ms_over:{id}:{YYYY-MM-DD}` via `Concat` + `TO_CHAR`) in ascending `id__gt` chunks (`batch_size=200`), excludes terminal parent projects (`COMPLETED`, `CANCELLED`, `REJECTED`), and acquires row locks (`select_for_update()`) in sorted `id` order before checking due dates, transitioning newly overdue rows (without duplicating transition/audit on already-`OVERDUE` retries), and publishing outbox events.
- **No-Recipient Deferral & Deduplication Keys:**
  - `researchops.milestone.approaching` -> `ms_due:{milestone_id}:{approaching_days}d:{due_date}` (`0 <= days_left <= approaching_days`).
  - `researchops.milestone.overdue` -> `ms_over:{milestone_id}:{due_date}` (`days_left < 0`).
  - Including `{due_date}` prevents duplicate notifications across daily or concurrent sweeps for the same deadline while permitting a fresh alert if a milestone's `due_date` is rescheduled.
  - Because `notifications_v1` returns early without error on empty `recipient_membership_ids` (which would mark an `OutboxEvent` `PROCESSED` with zero notifications), sweeps skip `OutboxService.publish()` when no eligible recipients exist. The milestone still transitions to `OVERDUE`, avoids false delivery records, and remains selectable by future Beat sweeps via `~Exists(...)` until eligible recipients appear (publishing exactly once under `select_for_update()` + `uq_outbox_tenant_idempotency`).
- **Recipient Scoping & Privacy:**
  - `approaching`: active scoped `Membership` + `User` matching `principal_investigator_id` and active scoped `ProjectGuide` rows (`include_active_team=False`).
  - `overdue`: deduplicated set of active scoped PI + active scoped `ProjectGuide` rows + active non-`OWNED_ONLY` members holding the active canonical `research_coordinator` role (plus effective `researchops.projects.view`) whose `ScopeResolver` allows `(campus_id, department_id)`. Broad non-coordinator staff (`institution_admin`, `institution_owner`, `department_head`, `research_director`, custom `.approve`) and out-of-scope PIs/guides are excluded.
  - Notification payloads and formatted alerts omit `description`, student emails/phones/roll numbers, and document contents; `action_url` uses validated internal paths (`/researchops/projects/{project_id}?tab=milestones&milestone_id={milestone_id}`); `NotificationCategory.RESEARCH_MILESTONES` continues to respect member `in_app_enabled` / `email_enabled` preferences.

---

## 3. Independent Review Remediation Summary

### A. Initial Stage 5 Audit (`14a3c04` / `959eb0d` / `007c38e`)
- `test_phase5_m54_postgres.py`: wrapped `Subscription` toggles in `platform_admin_db_context()`, isolated approaching alert assertions by `ms_app_id` prefix, fixed `MembershipRole` UUID keyword arguments (`959eb0d`), and switched future simulated sweep dates to `as_of_date=date(...)` (`007c38e`) so `OutboxEvent.next_retry_at <= clock_timestamp()` for PostgreSQL `claim_outbox_batch()`.
- `serializers.py` & `milestones.py`: shared unknown-field validation across create/update serializers and skipped premature approaching outbox publish on empty recipient lists.

### B. PR #10 Independent Review Remediation (Findings 1–4)
| Finding | Root Cause | Resolution & Design Decision |
|---|---|---|
| **Finding 1 — Audit Event Naming** | Milestone CRUD and Beat sweep emitted underscore-delimited action names (`researchops.milestone_created`, `_updated`, `_completed`, `_cancelled`, `_marked_overdue`) instead of canonical `BUSINESS_LOGIC_SPEC §2.14` dot notation. | Aligned all M5.4 emissions to `researchops.milestone.created`, `.updated`, `.completed`, `.cancelled`, and `.marked_overdue` in `milestones.py` (without altering historical non-milestone audit events or existing stored rows). |
| **Finding 2 — Overdue Recipient Scoping** | `resolve_scoped_project_coordinators()` matched any active non-`OWNED_ONLY` member holding `"researchops.projects.approve"`, sweeping in `institution_admin`, `institution_owner`, `department_head`, `research_director`, and custom `.approve` holders; PI/guides lacked explicit non-`OWNED_ONLY` scope filtering. | Restricted coordinator lookup to active canonical `Role(slug="research_coordinator", is_active=True, is_portal_role=False)` memberships (excluding `OWNED_ONLY`) with effective `researchops.projects.view` and `ScopeResolver` location coverage; enforced `ScopeResolver` on non-`OWNED_ONLY` PI/guides; deduplicated `stakeholder_ids \| coordinators`. |
| **Finding 3 — Milestone Permission Mapping** | `MILESTONE_WRITE_PERMISSIONS` (`update` + `approve`) allowed `.update` / `.approve` users to create milestones while rejecting `.create`-only callers, diverging from `researchops.projects.create` vs `.update`. | Separated `MILESTONE_CREATE_PERMISSIONS = ("researchops.projects.create",)` and `MILESTONE_UPDATE_PERMISSIONS = ("researchops.projects.update",)` across both DRF views (`views.py`, using `SAFE_METHODS` for `read`) and domain services (`milestones.py`). Rejected `.approve`-only callers on both `POST` and `PATCH`. |
| **Finding 4 — Overdue No-Recipient Reliability** | When an overdue milestone transitioned to `OVERDUE` with zero eligible recipients, skipping `OutboxService.publish()` prevented false delivery, but subsequent Beat sweeps filtered only `PENDING`/`IN_PROGRESS` and permanently stranded the milestone. Meanwhile `notifications_v1` silently ignores empty recipient arrays and marks `OutboxEvent` `PROCESSED`. | Retained atomic skip of empty-recipient outbox publish, and extended `_build_milestone_sweep_queryset()` with `Q(status=OVERDUE, due_date__lt=ref_date) & ~Exists(overdue_published_subquery)` (`Concat` + `TO_CHAR(due_date, 'YYYY-MM-DD')` with `output_field=TextField()`). Subsequent sweeps re-select un-notified `OVERDUE` rows without re-emitting transitions/audits and publish exactly once under `select_for_update()` + `uq_outbox_tenant_idempotency` once eligible recipients exist. |

#### Permission Mapping (`views.py`, `milestones.py`)
| Operation | HTTP / Entrypoint | View & Service Authorization | Scope |
|---|---|---|---|
| List / Retrieve milestones | `GET` / `HEAD` / `OPTIONS` | `researchops.projects.view` (`MILESTONE_VIEW_PERMISSIONS`) | Tenant + Project `ScopeResolver` |
| Create milestone | `POST` | `researchops.projects.create` (`MILESTONE_CREATE_PERMISSIONS`) | Tenant + Project `ScopeResolver` |
| Update / Complete / Cancel milestone | `PATCH` | `researchops.projects.update` (`MILESTONE_UPDATE_PERMISSIONS`) | Tenant + Project `ScopeResolver` |
| Automated overdue sweep | Celery Beat / `run_daily_milestone_deadline_sweep` | `trusted_internal` per-tenant `tenant_context()` + `FORCE RLS` | Tenant + `(campus_id, department_id)` scoped notifications |

---

## 4. Verification Results & Limitations

### Executed & Passed Locally (Post-Remediation)
- `ruff format --check .` & `ruff check .`: Passed (`278` files formatted, `0` lint issues).
- `mypy apps config tests/test_phase5_m54_unit.py tests/test_phase5_m54_postgres.py`: Passed (`0` issues in `226` source files).
- `lint-imports --config .importlinter`: Passed (`5 kept, 0 broken`).
- `bandit -r config apps -c pyproject.toml -q`: Passed (`0` findings).
- `manage.py check --settings=config.settings.test`: Passed (`0` issues, `5` silenced).
- `manage.py makemigrations --check --dry-run --settings=config.settings.test`: Passed (`No changes detected`).
- `manage.py spectacular --settings=config.settings.test --file schema/openapi-v1.yaml --validate --fail-on-warn`: Passed (`0` warnings/errors, zero schema diff).
- `pytest tests/test_phase5_m51_unit.py tests/test_phase5_m52_unit.py tests/test_phase5_m53_unit.py tests/test_phase5_m54_unit.py tests/test_phase4_m41_unit.py --cov=apps/researchops --cov-branch --cov-fail-under=85 -q`: **58 passed**, `apps/researchops` branch coverage **94.06%** (`milestones.py` **93%**, `access.py` **87%**, `serializers.py` **98%**, `views.py` **93%**, `tasks.py` **100%**).
- `pytest -m "not postgres_rls and not cloud_live" -q --tb=short`: **304 offline backend tests passed**, `0` failures (`postgres_rls` & `cloud_live` deselected locally).
- `pytest tests/test_phase5_m54_postgres.py --collect-only -q`: Collected **1** PostgreSQL 16 integration/concurrency test (`TestPhase5M54PostgresIntegration`).
- Frontend checks (`prettier`, `npm run lint`, `npm run typecheck`, `vitest run` — **11 test files, 75 tests**, `npm run build`): Passed (`0` frontend files modified afterward).

### Executed & Passed in GitHub Actions CI (`cb156bd0a6dd8181259de25727589e833f5ca225`)
- **Push Run `#134` (`48609463669`) & PR #10 `pull_request` Run `#135` (`48609478875`):** **4/4 jobs `success`** on both runs with zero reruns required:
  - **Backend Lint, Typecheck, DAG, OpenAPI & Real PG 16 Tests** (`149377496993` / `149377558263`): `success`
    - Ruff format/lint, `mypy`, `import-linter` (`5 kept, 0 broken`), Bandit/audit, Stage 7a migration upgrade/populated-DB rollback/re-apply, and Stage 7b OpenAPI + live PG16/Redis connectivity as `labops_app` all passed.
    - Stage 8 full backend + PG16 suite: **`339 passed, 6 deselected, 11 warnings`** with **`88.62%`** total branch coverage (`>= 85%` gate).
    - Stage 8 focused suites: **`52 passed`** (`87.24%`), **`105 passed`** (`86.19%`), and ResearchOps M5.1–M5.4 + PG16 suite **`63 passed`** at **`94.66%`** branch coverage (`milestones.py` `96%`, `access.py` `93%`, `serializers.py` `98%`, `views.py` `96%`, `tasks.py` `100%`).
  - **Frontend Format, Lint, Typecheck, Vitest & Next Build** (`149377497377` / `149377550982`): `success` (**11 test files, 75 tests passed**, Prettier, ESLint, strict TS, audit, production Next.js build).
  - **Secret Detection (Gitleaks)** (`149377497380` / `149377551699`): `success`.
  - **Phase 0-3 Full-Stack Playwright Smoke & Accessibility (PG 16 + Redis)** (`149379874022` / `149380818482`): `success` (`50 passed` + `150 passed` E2E/axe checks).
- **Pre-Remediation Baseline CI (`d5b4af51876fa91216e24c64713f0bf6b2219fbb`):** Push Run `#132` (`48577639293`) and PR `#10` Run `#133` (`48581220715`) passed `4/4` jobs.
- **Remaining Limitations:**
  - Local Windows environment has no PostgreSQL 16 or Redis 7 service, so `@pytest.mark.postgres_rls` execution, populated-DB migration upgrade/rollback/re-apply, Gitleaks, and Playwright + Axe checks execute in GitHub Actions.
  - Broad ResearchOps frontend workspace/dashboard UI remains scoped to M5.7.

---

## 5. Governance Boundaries Preserved

- **No migrations added or modified:** Existing `0001`–`0005` ResearchOps migrations preserved unchanged.
- **`GOV-004` & Innovation blocker:** Faculty vs student quota separation and unresolved `INNOVATION` quota handling untouched.
- **`GOV-015`:** `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`; canonical `researchops.*` permissions only.
- **`GOV-024`:** Student profiles remain non-login institutional records with zero PII leaked into milestone notification payloads or emails.
- **Scope discipline:** `PSC-03` (`SUBMITTED_FOR_REVIEW`), funding workflows, publications/patents, IndustryOps, advanced analytics, and ResearchOps frontend workspace pages (`M5.7`) excluded.
- **Protected WIP:** Verified `c:/workflow/procamp` M4.5 WIP remained untouched.

---

## 6. Changed Files Inventory (Branch `origin/main..HEAD`, Including Remediation)

- **Modified:**
  - `backend/apps/notifications/services.py`
  - `backend/apps/researchops/enums.py`
  - `backend/apps/researchops/serializers.py`
  - `backend/apps/researchops/services/__init__.py`
  - `backend/apps/researchops/services/access.py` *(updated in PR #10 remediation)*
  - `backend/apps/researchops/urls.py`
  - `backend/apps/researchops/views.py` *(updated in PR #10 remediation)*
  - `backend/config/settings/base.py`
  - `backend/schema/openapi-v1.yaml`
  - `backend/tests/test_phase4_m41_unit.py`
  - `backend/tests/test_phase5_m51_unit.py`
  - `frontend/lib/api/generated/v1.ts`
  - `docs/05-api/API_SPECIFICATION.md` *(updated in PR #10 remediation)*
  - `docs/00-project-foundation/DOCUMENTATION_INDEX.md`
- **Added (Updated in PR #10 Remediation where noted):**
  - `backend/apps/researchops/services/milestones.py` *(updated in PR #10 remediation)*
  - `backend/apps/researchops/tasks.py`
  - `backend/tests/test_phase5_m54_unit.py` *(updated in PR #10 remediation)*
  - `backend/tests/test_phase5_m54_postgres.py` *(updated in PR #10 remediation)*
  - `docs/11-project-management/M5_4_IMPLEMENTATION_PLAN.md` *(updated in PR #10 remediation)*
  - `docs/11-project-management/M5_4_IMPLEMENTATION_REPORT.md` *(updated in PR #10 remediation)*
