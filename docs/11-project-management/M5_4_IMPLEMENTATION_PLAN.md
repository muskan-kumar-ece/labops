# LabOps — Phase-5 M5.4 Technical Design & Implementation Plan
## Milestones, Deadline Management & Automated Notifications (`AC-RES-04`)

**Plan Date:** 2026-12-10  
**Branch:** `feat/researchops-m5.4-milestones-notifications` *(worktree `c:/workflow/procamp-m54`; protected WIP `c:/workflow/procamp` untouched)*  
**Base Commit (`origin/main`):** `8a54e2e262f0d0eb103eae3fff19d7de04d6e6c1` *(PR #9 merged `2026-12-10T08:53:29Z`; CI Run `#128 / 48508969268` green `4/4`)*  
**Primary Acceptance Criterion:** `AC-RES-04`  
**Authoritative References:** [PHASE_5_READINESS_AND_KICKOFF_PLAN.md](./PHASE_5_READINESS_AND_KICKOFF_PLAN.md) · [RESEARCHOPS_SPECIFICATION.md §4.5](../04-modules/RESEARCHOPS_SPECIFICATION.md) · [BUSINESS_LOGIC_SPECIFICATION.md §2.14](../06-business/BUSINESS_LOGIC_SPECIFICATION.md) · [NOTIFICATION_SPECIFICATION.md §3.3 & §4](../06-business/NOTIFICATION_SPECIFICATION.md) · [API_SPECIFICATION.md §5.1](../05-api/API_SPECIFICATION.md) · [DATA_DICTIONARY.md §5.6](../02-database/DATA_DICTIONARY.md) · [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md)

---

## 1. Stage 1 Architecture Audit Summary

| Component | Existing Baseline (`8a54e2e2`) | Verified M5.4 Gap | Planned Action |
|---|---|---|---|
| **Database Schema & RLS (`research_milestones`)** | Already created in `0003_researchops_m51_core_tables.py` & `0004_researchops_m51_fks_rls_and_triggers.py` (`id` UUID7, `tenant_id`, `research_project_id`, `title VARCHAR(180)`, `description`, `due_date`, `completed_at`, `status` check `PENDING\|IN_PROGRESS\|COMPLETED\|OVERDUE\|CANCELLED`, `sort_order`, indexes `(tenant_id, status, due_date)` & `(tenant_id, research_project_id)`, composite FK `(tenant_id, research_project_id) -> research_projects(tenant_id, id) CASCADE`, `uq_research_milestones_tenant_proj_id`, Tier-3 `FORCE RLS`) | **Zero schema gaps** | **No migration added.** Keep `0001`–`0005` untouched; verify `makemigrations --check --dry-run`. |
| **Milestone Enums & State Machine (`apps/researchops/enums.py`)** | `ResearchMilestoneStatus` defined (`PENDING`, `IN_PROGRESS`, `COMPLETED`, `OVERDUE`, `CANCELLED`; `PSC-03` excluded) | Lacks `ALLOWED_MILESTONE_STATUS_TRANSITIONS` & `MILESTONE_TERMINAL_STATUSES` | Add canonical P0 transition graph from `BUSINESS_LOGIC_SPECIFICATION §2.14`. |
| **Domain Services (`apps/researchops/services/`)** | `access.py` provides `get_project_for_scope`, `require_writable_subscription`, `resolve_project_notification_recipients`; `milestones.py` does not exist | Needs milestone list/detail/create/update, terminal-project & terminal-milestone guards, scoped coordinator recipient helper, and daily deadline sweep | Add `apps/researchops/services/milestones.py`, export via `services/__init__.py`, extend `access.py` with scoped coordinator permission resolution (without cross-app `labops` imports). |
| **DRF API & OpenAPI (`apps/researchops/`)** | `urls.py`, `views.py`, `serializers.py` expose `/members/`, `/guides/`, `/documents/` only | Needs `/projects/{project_id}/milestones/` (`GET`, `POST`) and `/projects/{project_id}/milestones/{milestone_id}/` (`GET`, `PATCH`) | Add milestone serializers/views/routes + `ResearchMilestoneStatusEnum` in `SPECTACULAR_SETTINGS`, regenerate `openapi-v1.yaml` and `frontend/lib/api/generated/v1.ts`. |
| **Celery & Beat (`apps/researchops/tasks.py`, `config/settings/base.py`)** | No `apps/researchops/tasks.py`; `CELERY_BEAT_SCHEDULE` runs LabOps daily calibration sweep on `queue="scheduled"` | Needs `researchops.run_daily_milestone_deadline_sweep` task, `"scheduled"` route, daily Beat entry, and `RESEARCHOPS_MILESTONE_APPROACHING_DAYS = 7` | Follow `labops/tasks.py` & `calibration.py` sweep architecture (`now` / `as_of_date` injection, bounded batches, tenant iteration). |
| **Outbox & Notifications (`apps/outbox/`, `apps/notifications/`)** | `notifications_v1` consumer already subscribes to `"researchops.*"`; `_EVENT_CATEGORY_MAP` already maps `"researchops.milestone." -> RESEARCH_MILESTONES` (user-configurable preferences); `uq_notifications_dedup_key` exists | `_format_event_copy()` falls back to generic `"LabOps Alert"` for milestone events | Add explicit formatters for `researchops.milestone.approaching` and `researchops.milestone.overdue` with non-PII templates and validated `/researchops/projects/{id}` action URLs. |

---

## 2. Exact Files Planned for Modification / Addition

- **Backend application:**
  - `backend/apps/researchops/enums.py` *(milestone transition & terminal status constants)*
  - `backend/apps/researchops/services/access.py` *(scoped permission-filtered coordinator/approver recipient helper + shared helper exports)*
  - `backend/apps/researchops/services/milestones.py` *(new: milestone CRUD, lifecycle updates, daily deadline sweep & idempotent notification publishing)*
  - `backend/apps/researchops/services/__init__.py` *(export milestone service contracts)*
  - `backend/apps/researchops/tasks.py` *(new: `run_daily_milestone_deadline_sweep_task` on `queue="scheduled"`)*
  - `backend/apps/researchops/serializers.py` *(milestone read, create, and patch serializers)*
  - `backend/apps/researchops/views.py` *(scoped milestone list/create and retrieve/update API views)*
  - `backend/apps/researchops/urls.py` *(2 M5.4 routes under `/api/v1/researchops/projects/<uuid:project_id>/milestones/...`)*
  - `backend/apps/notifications/services.py` *(`_format_event_copy` formatting & sanitized action URLs for `researchops.milestone.approaching` and `researchops.milestone.overdue`)*
  - `backend/config/settings/base.py` *(`RESEARCHOPS_MILESTONE_APPROACHING_DAYS = 7`, `CELERY_TASK_ROUTES`, `CELERY_BEAT_SCHEDULE`, `SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]`)*
  - `backend/schema/openapi-v1.yaml` *(validated schema regeneration)*
- **Frontend generated contract only (no ResearchOps workspace UI ahead of M5.7):**
  - `frontend/lib/api/generated/v1.ts`
- **Tests & Documentation:**
  - `backend/tests/test_phase5_m54_unit.py` *(new: offline unit, service, serializer, view, notification formatter/preference, `freezegun` sweep & dedup tests)*
  - `backend/tests/test_phase5_m54_postgres.py` *(new: real PG16 FORCE RLS, API RBAC/scope, cross-tenant `404`, `freezegun` daily Beat sweep, concurrent execution race safety, preference & outbox dispatch tests)*
  - `docs/11-project-management/M5_4_IMPLEMENTATION_PLAN.md` *(this plan)*
  - `docs/11-project-management/M5_4_IMPLEMENTATION_REPORT.md` *(Stage 6 completion report)*
  - `docs/00-project-foundation/DOCUMENTATION_INDEX.md` *(register M5.4 docs)*

---

## 3. Domain Rules, Approaching Window & Lifecycle State Machine

1. **Approved Approaching Window:** `RESEARCHOPS_SPECIFICATION.md §4.5` (`L92`) and `NOTIFICATION_SPECIFICATION.md §3.3` (`L81`) both establish **`7` days prior to `due_date`** (`RESEARCHOPS_MILESTONE_APPROACHING_DAYS = 7`, `0 <= (due_date - ref_date).days <= approaching_days` for `PENDING` / `IN_PROGRESS` milestones). Catching any `0..approaching_days` window guarantees delayed creation or missed Beat windows still notify once while deduplication prevents repeats on subsequent days.
2. **Milestone State Graph (`BUSINESS_LOGIC_SPECIFICATION §2.14`):**
   - Allowed transitions:
     - `PENDING -> IN_PROGRESS | COMPLETED | OVERDUE | CANCELLED`
     - `IN_PROGRESS -> COMPLETED | OVERDUE | CANCELLED`
     - `OVERDUE -> COMPLETED | CANCELLED`
     - `COMPLETED -> ∅` *(terminal)*
     - `CANCELLED -> ∅` *(terminal)*
   - Initial creation allows `PENDING` *(default)* or `IN_PROGRESS`. Attempting to create in `COMPLETED`, `OVERDUE`, or `CANCELLED` fails validation (`400 VALIDATION_ERROR`).
   - Transitioning to `COMPLETED` atomically sets `completed_at = timezone.now()`.
   - Updating or creating milestones on terminal projects (`COMPLETED`, `CANCELLED`, `REJECTED`) or mutating terminal milestones (`COMPLETED`, `CANCELLED`) fails with `InvalidStateTransitionError` (`409 INVALID_STATE_TRANSITION`).
3. **API Contract (`API_SPECIFICATION §5.1`):**
   - `GET /api/v1/researchops/projects/{project_id}/milestones/` (`researchops.projects.view`): paginated (`LabOpsPagination`), supports `?status=`, `?due_before=`, `?due_after=`, `?overdue_only=`, `?page=`, `?page_size=`; rejects unknown query parameters (`400`).
   - `POST /api/v1/researchops/projects/{project_id}/milestones/` (`researchops.projects.create`): supports optional `Idempotency-Key` (`24h`), validates trimmed `title` (`1..180`), `description`, `due_date`, `sort_order >= 0`, `status`; writes `researchops.milestone.created` audit log; returns `201`.
   - `GET /api/v1/researchops/projects/{project_id}/milestones/{milestone_id}/` (`researchops.projects.view`): enforces `ScopeResolver` and `(tenant_id, project_id, milestone_id)` match (`404` across tenants or mismatched project); returns `200`.
   - `PATCH /api/v1/researchops/projects/{project_id}/milestones/{milestone_id}/` (`researchops.projects.update`): supports partial update + optimistic concurrency (`expected_updated_at` -> `409 CONFLICT`), enforces transition rules, sets `completed_at` on `COMPLETED`, writes `AuditLog` (`researchops.milestone.updated` / `.completed` / `.cancelled` / `.marked_overdue`); returns `200`.

---

## 4. Scheduled Deadline Sweep, Deduplication & Notification Design

1. **Celery Task & Scheduling:**
   - `@shared_task(name="researchops.run_daily_milestone_deadline_sweep", queue="scheduled", ignore_result=True)` in `apps/researchops/tasks.py`.
   - Routed to `"scheduled"` queue in `CELERY_TASK_ROUTES` and scheduled daily (`86400.0s`) under `"researchops-daily-milestone-deadlines"` in `CELERY_BEAT_SCHEDULE`.
   - Domain entrypoint `run_daily_milestone_deadline_sweep(*, now=None, as_of_date=None, approaching_days=None, batch_size=200)` supports deterministic `now` / `as_of_date` injection (or `freezegun`).
2. **Bounded Tenant & Keyset Batch Execution:**
   - If `active_tenant_id()` is already bound, sweeps only that tenant; otherwise queries active/pilot tenants in ascending UUID keyset batches via `platform_admin_db_context()` and enters `with tenant_context(tid), transaction.atomic():` per tenant.
   - Inside each tenant, identifies non-terminal projects (`status NOT IN ('COMPLETED', 'CANCELLED', 'REJECTED')`) and scans `ResearchMilestone` rows (`status IN ('PENDING', 'IN_PROGRESS')` with `due_date <= ref_date + timedelta(days=approaching_days)`, plus un-notified `OVERDUE` rows with `due_date < ref_date` lacking `ms_over:{id}:{due_date}` in `outbox_events`) via ascending `id__gt=last_id` keyset pagination (`batch_size=200`), preventing offset drift when statuses transition mid-sweep and retrying recipient resolution if initial overdue transition had no eligible recipients.
   - Each due/overdue candidate milestone is row-locked in sorted `id` order (`select_for_update()`) immediately before checking existing outbox dedup state / mutating `status` to `OVERDUE`, eliminating concurrent worker double-transition and deadlock hazards.
3. **Deduplication Across Cycles & Changed Due Dates:**
   - Approaching key: `ms_due:{milestone.id}:{approaching_days}d:{milestone.due_date.isoformat()}`
   - Overdue key: `ms_over:{milestone.id}:{milestone.due_date.isoformat()}`
   - Why include `{due_date}` in both keys:
     - Guarantees repeated daily or concurrent sweeps for the **same** deadline never emit duplicate `OutboxEvent` (`uq_outbox_tenant_idempotency`) or per-member `Notification` (`uq_notifications_dedup_key`, `ms_due:...:mid` / `ms_over:...:mid`) rows.
     - Guarantees that if a milestone's `due_date` is later adjusted on a `PENDING`/`IN_PROGRESS` milestone, the new deadline cycle triggers the appropriate new approaching/overdue alert cleanly without manual cleanup.
4. **Recipient Scoping, Preferences & Student Privacy:**
   - `researchops.milestone.approaching`: notifies active scoped `Membership` + active `User` matching the project's `principal_investigator_id` and active `ProjectGuide` rows (`include_active_team=False`).
   - `researchops.milestone.overdue`: notifies active scoped PI + active scoped `ProjectGuide` rows + active non-`OWNED_ONLY` members holding the canonical `research_coordinator` role (with `researchops.projects.view` intact) whose `ScopeResolver` covers `(project.campus_id, project.department_id)`. Unrelated staff holding broad permissions (`institution_admin`, `department_head`, `research_director`, custom `.approve`) are excluded.
   - `NotificationCategory.RESEARCH_MILESTONES` remains user-mutable (`in_app_enabled` / `email_enabled` respected automatically in `dispatch_notification_to_member()`).
   - Payloads contain only non-sensitive metadata (`project_id`, `project_code`, `project_title`, `milestone_id`, `milestone_title`, `due_date`, `days_remaining`/`days_overdue`, `action_url`) — **never** student PII, `description`, or document contents.

---

## 5. Governance & Security Invariants Checklist

- **Database isolation:** Fail-closed `tenant_context()`, `ResearchMilestone.objects.for_tenant()`, PostgreSQL `FORCE RLS` (`labops_app`), composite FKs, no cross-tenant selectors.
- **DAG boundary:** `.importlinter` kept 5/5 green (`apps.researchops` never imports `apps.notifications` or `apps.labops`).
- **Governance boundaries preserved:**
  - `GOV-004` quota separation and blocked `INNOVATION` quota handling untouched.
  - `GOV-015` disabled (`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`); canonical `researchops.*` permissions only.
  - `GOV-024` zero student login/portal/staff seat creation and strict PII minimization.
  - `PSC-03` milestone review/approval states excluded (`P1`); no funding/publication/patent/IndustryOps/workspace UI implemented here.

---

## 6. Verification Strategy (`AC-RES-04`)

1. Static gates: `ruff format --check`, `ruff check`, `mypy`, `lint-imports`, `bandit`, `pip-audit`, `manage.py check`, `makemigrations --check --dry-run`, `spectacular --validate --fail-on-warn`, Frontend `prettier`/`eslint`/`typecheck`/`vitest`.
2. Unit & service suite (`test_phase5_m54_unit.py`): validation, state transitions, `completed_at`, terminal locks, `freezegun` approaching/overdue/completed/cancelled/repeated/due-date-changed sweeps, payload privacy, formatter copy, preferences & dedup keys, serializer/view RBAC & error envelopes, plus `apps/researchops` `>= 85%` branch coverage.
3. Real PostgreSQL 16 integration & concurrency suite (`test_phase5_m54_postgres.py` in CI as `labops_app`): CRUD + `PATCH` + optimistic concurrency + cross-tenant/cross-project `404` + `ScopeResolver` + `FORCE RLS` + `freezegun` Beat sweep + `OutboxService` -> `notifications_v1` consumer delivery + `NotificationPreference` + multi-thread concurrent sweep race safety + full populated-DB migration rollback/reapply checks.
