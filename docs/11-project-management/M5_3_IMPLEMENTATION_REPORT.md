# LabOps Phase 5 — M5.3 Teams, Guides & Documents Implementation Report

**Project:** LabOps (Unified Multi-Tenant SaaS Monorepo)  
**Milestone:** M5.3 — Teams, Guides & Documents (`AC-RES-03`)  
**Branch:** `feat/researchops-m5.3-team-guides-documents`  
**Base Commit (`origin/main`):** `3c2b45973298e103b51b357751c8248fe6159eac`  
**Date:** 2026-12-09  

---

## 1. Baseline Audit & Gap Matrix

Prior to editing code, existing M5.1/M5.2 ResearchOps models, migrations, services, shared documents, notifications, and frontend workspace components were audited:

| Component | Baseline State (`3c2b4597`) | M5.3 Gap Identified | Action Taken |
|---|---|---|---|
| **Schema, Composite FKs & `FORCE RLS`** (`research_project_members`, `project_guides`, `project_documents`) | Already deployed in `0003_researchops_m51_core_tables.py` & `0004_researchops_m51_fks_rls_and_triggers.py` (with `chk_project_member_participant`, partial unique indexes, composite FKs, and Tier-3 `FORCE RLS`) | **Zero schema gaps** | Preserved existing migrations untouched; **no new migration added**. |
| **Team Membership Services** (`apps/researchops/services/teams.py`) | `add_project_member()` and `deactivate_project_member()` existed | Lacked `list_project_members*()`, `enrich_project_members()`, `require_writable_subscription()`, terminal (`CANCELLED`/`REJECTED`) project guards, and same-day staff reactivation outbox key uniqueness | Extended `teams.py` while keeping all existing write contracts intact. |
| **Guide Allocation Services** (`apps/researchops/services/teams.py`) | `assign_project_guide()` and `deactivate_project_guide()` existed (including atomic `PRIMARY_GUIDE` swap & `researchops.project.guide_assigned` outbox event) | Lacked `list_project_guides*()`, `enrich_project_guides()`, `require_writable_subscription()`, and terminal (`CANCELLED`/`REJECTED`) project guards | Extended `teams.py` while keeping `researchops.projects.approve`-only authorization intact. |
| **Project Document Services** (`apps/researchops/services/documents.py`) | `validate_researchops_file_for_linking()` and `authorize_researchops_document_access()` existed | Lacked `list_project_documents*()`, `enrich_project_documents()`, `create_project_document_upload_url()`, `attach_project_document()`, `detach_project_document()`, `create_project_document_download_url()`, quarantine/cross-project link reuse checks, and non-`TENANT` uploader checks | Extended `documents.py`, delegating upload/download to shared `apps.documents.services` **without bypassing authorization checks**. |
| **DRF Serializers, Views, URLs & OpenAPI** | Deferred through M5.2 (`urls.py`, `views.py`, `serializers.py` absent) | Needed 8 DRF routes under `/api/v1/researchops/projects/{project_id}/...` + `drf-spectacular` enum disambiguation + `openapi-v1.yaml` | Added `serializers.py`, `views.py`, `urls.py`; mounted under `/api/v1/researchops/`; updated `SPECTACULAR_SETTINGS` and `backend/schema/openapi-v1.yaml`. |
| **Frontend Workspace** (`frontend/`) | Zero ResearchOps routes (`app/(platform)/researchops/*`), nav links, or hand-written API client exist (planned for M5.7) | Section 6 prohibits inventing a disconnected/parallel workspace ahead of M5.7 | Synchronized `frontend/lib/api/generated/v1.ts` only; documented M5.7 UI dependency below. |

---

## 2. Implemented Backend Architecture & Endpoints

Mounted in [backend/config/urls.py](file:///c:/workflow/procamp-m53/backend/config/urls.py) at `/api/v1/researchops/` via [backend/apps/researchops/urls.py](file:///c:/workflow/procamp-m53/backend/apps/researchops/urls.py):

| Route | Methods | Permissions | Behavior |
|---|---|---|---|
| `/api/v1/researchops/projects/{project_id}/members/` | `GET`, `POST` | `.projects.view` / `.create`, `.update`, `.approve` | Paginated roster (`?include_inactive=true` returns deactivated history); batch-enriched `STAFF` (`designation`) vs `STUDENT` (`roll_number`, `program`, zero user accounts); `POST` validates XOR (`membership_id` vs `student_profile_id`), supports optional `Idempotency-Key` (`24h`), reactivates inactive participants, emits `researchops.project.assigned` outbox notice for staff |
| `/api/v1/researchops/projects/{project_id}/members/{member_id}/` | `DELETE` | `.create`, `.update`, `.approve` | Marks `is_active = False` while preserving history + logs audit event (`204`, `409` if already inactive) |
| `/api/v1/researchops/projects/{project_id}/guides/` | `GET`, `POST` | `.projects.view` / `.approve` | Paginated faculty guides (`?include_inactive=true`); `POST` restricts strictly to `.projects.approve`, atomically deactivates prior active `PRIMARY_GUIDE` preserving history, records `assigned_by_membership_id`/`assigned_at`, audits & publishes `researchops.project.guide_assigned`, supports optional `Idempotency-Key` |
| `/api/v1/researchops/projects/{project_id}/guides/{guide_id}/` | `DELETE` | `.approve` | Marks guide `is_active = False` without deleting history (`204`) |
| `/api/v1/researchops/projects/{project_id}/documents/upload-url/` | `POST` | `.create`, `.update` | Validates scoped project & optional `milestone_id`, then delegates to shared `create_presigned_upload(module=RESEARCHOPS)` |
| `/api/v1/researchops/projects/{project_id}/documents/` | `GET`, `POST` | `.projects.view` / `.create`, `.update`, `.approve` | Paginated enriched links (`?milestone_id=&document_type=`); `POST` validates `AVAILABLE` `RESEARCHOPS` `FileRecord` (blocks `QUARANTINED`/`INFECTED` `403 DOCUMENT_QUARANTINED`, rejects cross-project `milestone_id` `400`, blocks non-`TENANT` hijack of another user's unlinked upload `403`, blocks duplicate/cross-record link reuse `409`), logs audit event |
| `/api/v1/researchops/projects/{project_id}/documents/{document_id}/` | `DELETE` | `.create`, `.update`, `.approve` | Unlinks `ProjectDocument` row (`204`) and logs audit event **without deleting `FileRecord` or S3 object** |
| `/api/v1/researchops/projects/{project_id}/documents/{document_id}/download-url/` | `GET` | `.projects.view` | Enforces project `ScopeResolver` and calls shared `create_download_url(..., skip_permission_check=False, required_module="RESEARCHOPS", caller_scope=scope, caller_membership_id=...)` |

---

## 3. Security, Migration, RLS & Governance Compliance

- **Migrations:** Zero new migrations added; existing schema constraints (`chk_project_member_participant`, partial unique indexes `uq_proj_members_staff`/`uq_proj_members_student`/`uq_project_guides_active_primary`, composite FKs, and Tier-3 `FORCE RLS`) verified intact via `manage.py makemigrations --check --dry-run`.
- **Import Boundaries:** Verified `import-linter` (`5 kept, 0 broken`) — `apps.researchops` remains strictly decoupled from `apps.labops`, `apps.industryops`, `apps.notifications`, `apps.analytics`, `apps.reports`, and `apps.integrations`.
- **Governance Invariants Preserved:**
  - `GOV-004`: Faculty research vs student project quota separation and unresolved Innovation quota blocker remain untouched.
  - `GOV-015`: `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`; canonical `researchops.*` permissions only (`labops.bookings.view` verified absent from OpenAPI schema).
  - `GOV-024`: Institution-managed `student_profiles` create zero `User` rows, consume zero licensed staff seats, and onboard zero under-18 pilot records; `GET /members/` excludes student `email`/`phone` from roster DTOs.
  - `GOV-005`: `SubscriptionActiveWriteRequired` + service-layer `require_writable_subscription()` block `POST`/`DELETE` mutations during `GRACE_PERIOD` and `EXPIRED_RESTRICTED` while preserving read-only `GET` endpoints.
  - **M5.4+ Scope Boundary:** Verified `tasks.py` and all milestone CRUD, Beat tasks, funding APIs, publication/patent/prototype APIs, dashboard APIs, and IndustryOps remain unexposed.

---

## 4. Frontend Dependency Note (`M5.7`)

- Audited `frontend/`: no ResearchOps workspace (`app/(platform)/researchops/*`), ResearchOps navigation entries, or hand-written ResearchOps API client exist in the codebase yet. Parent `ResearchProject` creation, listing, detail workspace, and ResearchOps navigation are scoped to **M5.7 — ResearchOps Dashboard, API & Frontend**.
- Per M5.3 Section 6 instructions, no disconnected/parallel project workspace was invented. Only `frontend/lib/api/generated/v1.ts` was regenerated cleanly (LF line endings) via `npm run api:generate` so M5.7 inherits typed OpenAPI contracts for all 8 M5.3 routes.

---

## 5. Verification Results (Local)

### Passed Locally

- `python manage.py check --settings=config.settings.test`: `0` issues (`5` silenced).
- `python manage.py makemigrations --check --dry-run --settings=config.settings.test`: Passed (`0` pending migrations).
- `python manage.py spectacular --settings=config.settings.test --file schema/openapi-v1.yaml --validate --fail-on-warn`: Passed (`0` warnings, `0` errors).
- `ruff check .` & `ruff format --check .`: Passed (`274 files already formatted`, `0` lint issues).
- `mypy apps tests/test_phase5_m53_unit.py tests/test_phase5_m53_postgres.py`: Passed (`0` errors across `211`+ checked files).
- `lint-imports --config .importlinter`: Passed (`5 kept, 0 broken`).
- `bandit -r config apps -c pyproject.toml -q`: Passed (`0` findings).
- `pip-audit --local --progress-spinner off`: Passed (`No known vulnerabilities found`).
- `pytest tests/test_phase5_m51_unit.py tests/test_phase5_m52_unit.py tests/test_phase5_m53_unit.py tests/test_phase4_m41_unit.py -q --cov=apps/researchops --cov-branch --cov-fail-under=85`: **50 passed**, `apps/researchops` branch coverage **94.26%**.
- `pytest tests/test_phase5_m51_unit.py tests/test_phase5_m52_unit.py tests/test_phase5_m53_unit.py -q --cov=apps/researchops --cov-branch --cov-fail-under=85`: **46 passed**, `apps/researchops` branch coverage **92.67%**.
- `pytest -m "not postgres_rls and not cloud_live" -q --cov=apps --cov-branch`: **296 offline tests passed**, `0` failures (`apps` aggregate branch coverage reported `81.27%` locally only because `@pytest.mark.postgres_rls` DB integration suites were deselected due to absence of local PostgreSQL 16).
- `pytest --collect-only tests/test_phase5_m53_postgres.py -q`: Collected **2** PG16 integration/concurrency test cases (not executed locally; requires PG16).
- Frontend checks (`c:/workflow/procamp-m53/frontend` using read-only junction to installed dependencies, removed immediately after):
  - `npx prettier --check --end-of-line auto lib/api/generated/v1.ts`: Passed.
  - `npm run lint` (`eslint .`): Passed (`0` errors).
  - `npm run typecheck` (`next typegen && tsc --noEmit`): Passed.
  - `npm test` (`vitest run`): **11 test files, 75 tests passed**.

### Pending Remote CI Verification (Unavailable Locally)

- Local Windows environment does not run PostgreSQL 16 or Redis 7 services, and Next.js 16 Turbopack rejects cross-root `node_modules` worktree junctions during `next build`. Therefore, the following require the GitHub Actions CI pipeline triggered upon pushing `feat/researchops-m5.3-team-guides-documents`:
  - **PostgreSQL 16 (`labops_app`) + Redis 7**: Migration upgrade/rollback/reapply (`0001`–`0005`), `FORCE RLS`, real PG16 `tests/test_phase5_m53_postgres.py` (API RBAC/scope/tenant isolation, DB XOR constraint, concurrent member/guide/document races), and combined `>= 85%` branch coverage across `apps` & `apps/researchops`.
  - **Next.js production build (`npm run build`)** with `npm ci` materialized cleanly in the workspace.
  - **Gitleaks** secret scan and **Playwright + Accessibility** E2E suite.

---

## 6. Changed Files Inventory

- Backend application:
  - `backend/apps/researchops/services/teams.py`
  - `backend/apps/researchops/services/documents.py`
  - `backend/apps/researchops/services/__init__.py`
  - `backend/apps/researchops/serializers.py` *(new)*
  - `backend/apps/researchops/views.py` *(new)*
  - `backend/apps/researchops/urls.py` *(new)*
  - `backend/config/urls.py`
  - `backend/config/settings/base.py`
  - `backend/schema/openapi-v1.yaml`
- Tests:
  - `backend/tests/test_phase4_m41_unit.py`
  - `backend/tests/test_phase5_m51_unit.py`
  - `backend/tests/test_phase5_m53_unit.py` *(new)*
  - `backend/tests/test_phase5_m53_postgres.py` *(new)*
- Frontend generated contract & docs:
  - `frontend/lib/api/generated/v1.ts`
  - `docs/05-api/API_SPECIFICATION.md`
  - `docs/00-project-foundation/DOCUMENTATION_INDEX.md`
  - `docs/11-project-management/M5_3_IMPLEMENTATION_REPORT.md` *(new)*

---

## 7. Remaining Risks & Next Milestone

1. **Remote PG16 & Full CI Confirmation:** Confirm green execution of all 4 GitHub Actions jobs (including `test_phase5_m53_postgres.py` concurrency races and `85%+` whole-app branch coverage) after push.
2. **M5.7 Frontend Workspace Integration:** Implement the ResearchOps Team & Guides and Documents React panels against `/api/v1/researchops/projects/{id}/members/`, `/guides/`, and `/documents/` once M5.7 delivers parent `researchops/projects` pages and manual client wrappers.
3. **Next Milestone:** **M5.4 — Milestones & Overdue Notifications (`AC-RES-04`)** following independent review of M5.3.
