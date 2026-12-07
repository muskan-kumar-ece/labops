# LabOps — Phase-5 M5.0 Read-Only Baseline Audit

**Audit Date:** 2026-12-07  
**Repository Baseline:** `main` at `8b90c056456e4037fb6cecb747231580feb2cec8` (PR #5 merge commit)  
**Audit Type:** Read-only repository and specification inventory  
**Result:** `M5.0 COMPLETE — PHASE-5 IMPLEMENTATION GAP CONFIRMED`  
**Changes Made During Audit:** None to application source, migrations, CI, database, governance decisions, quota values, or deployment.

## 1. Executive finding

The Phase-4 implementation contains only the minimal foundational `researchops.ResearchProject` entity and read-only selector contract approved by `GOV-036`. It does **not** contain the ResearchOps P0 workflows. The repository is ready to begin M5.1 design/implementation after reconciling one API-spec quota inconsistency and maintaining the open governance guardrails below.

## 2. ResearchOps app inventory

Current `backend/apps/researchops/` contents:
- `apps.py`
- `models.py`
- `selectors.py`
- `migrations/0001_initial.py`
- `migrations/0002_research_project_constraints_rls.py`
- `migrations/__init__.py`

No ResearchOps `services.py`, `serializers.py`, `views.py`, `urls.py`, or `tasks.py` exists at this baseline.

### Existing foundation
- `ResearchProjectType`: `FACULTY_RESEARCH`, `STUDENT_PROJECT`, `INNOVATION`.
- `ResearchProjectStatus`: `DRAFT`, `PROPOSED`, `UNDER_REVIEW`, `APPROVED`, `IN_PROGRESS`, `ON_HOLD`, `COMPLETED`, `CANCELLED`, `REJECTED`.
- `ResearchProject` includes tenant-scoped campus/department, project code/title/description/type, PI and creator membership IDs, start/expected/actual end dates, status, and outcome summary.
- `selectors.py` provides tenant-context-checked read-only lookups, linkability validation, scope-aware list operations, and batch summaries for LabOps.
- Migration `0002` applies tenant FK, composite department FK, composite PI/creator membership FKs, and Tier-3 `FORCE RLS`.
- The Phase-4 unit suite explicitly checks the minimal model, selector fail-closed behavior, migration graph, constraints, and rollback SQL.

## 3. Fifteen-table P0 implementation matrix

| P0 table | Baseline status | Notes |
|---|---|---|
| `faculty_profiles` | **MISSING** | No model/migration/API |
| `student_profiles` | **MISSING** | No model/migration/API; preserve ADR-003 no-login and minimized PII |
| `research_projects` | **FOUNDATION EXISTS** | One model/table and two migrations; workflow services/history not yet present |
| `research_project_members` | **MISSING** | XOR participant check and staff/student association not implemented |
| `project_guides` | **MISSING** | Guide allocation/history not implemented |
| `project_documents` | **MISSING** | Project-to-private-file linkage not implemented |
| `project_status_history` | **MISSING** | Immutable transition history not implemented |
| `research_milestones` | **MISSING** | Milestone lifecycle and overdue automation not implemented |
| `research_funding` | **MISSING** | Grant/budget records not implemented |
| `funding_transactions` | **MISSING** | Append-only financial ledger not implemented |
| `publications` | **MISSING** | Publication metadata/verification not implemented |
| `publication_authors` | **MISSING** | Ordered authorship relation not implemented |
| `patents` | **MISSING** | Patent record/verification not implemented |
| `innovation_projects` | **MISSING** | TRL/incubation extension not implemented |
| `prototype_records` | **MISSING** | Prototype version/demo records not implemented |

**Summary:** 1 foundational table exists; 14 P0 tables are missing. This is a source-tree/model/migration inventory, not a live database introspection. Real PostgreSQL verification is required during M5.1.

## 4. API, frontend, background jobs, and tests

### API
The root `backend/config/urls.py` includes auth, organization, documents, billing, notifications, LabOps, and platform routes. It does not include a ResearchOps URL namespace. There are no ResearchOps views, serializers, or write services at the audited app path.

### Frontend
No `frontend/app/(platform)/researchops/*` routes were found. Current references are design/marketing or specification references, not an implemented ResearchOps workspace.

### Notifications and scheduled work
The shared notification app has generic email-delivery tasks and outbox infrastructure. No ResearchOps milestone approaching/overdue task or ResearchOps-specific Beat schedule was found in the inspected app/config paths. M5.1/M5.4 must reuse the transactional outbox and established Celery conventions rather than direct pre-commit `.delay()` calls.

### Tests
- Existing Phase-4 M4.1 unit coverage includes the minimal ResearchProject model/selectors and migration/RLS contract checks.
- Existing Phase-4 M4.1 PostgreSQL integration coverage is the starting point for real PG16 foundation regression.
- No Phase-5-specific test module or full ResearchOps P0 workflow suite exists yet.

## 5. Permissions and role templates

Canonical ResearchOps permission codes are already present in `backend/apps/permissions/catalog.py` and seeded by `0005_seed_canonical_permissions.py`:
- `researchops.profiles.manage`
- `researchops.students.manage`
- `researchops.projects.view`
- `researchops.projects.create`
- `researchops.projects.update`
- `researchops.projects.approve`
- `researchops.funding.manage`
- `researchops.publications.manage`
- `researchops.publications.verify`
- `researchops.patents.manage`
- `researchops.patents.verify`
- `researchops.innovation.manage`

Role templates include ResearchOps grants for `faculty_member`, `research_coordinator`, `research_director`, and broader administrative roles. M5.1 must verify the exact permission-to-action matrix against `AUTHENTICATION_AUTHORIZATION.md` and ensure every endpoint uses canonical permissions and ScopeResolver enforcement. Do not introduce proposed `.view` permissions under `GOV-015`.

## 6. Specification and governance findings

### GOV-004 quota split vs API spec inconsistency
- Approved `GOV-004`: `FACULTY_RESEARCH` uses `max_research_projects`; `STUDENT_PROJECT` uses `max_student_projects`; innovation quota is separately configurable in principle.
- `RESEARCHOPS_SPECIFICATION.md` reflects the project-type separation.
- The current `API_SPECIFICATION.md` project-create row still says non-draft project creation checks `max_research_projects`, without reflecting the student quota split and unresolved innovation treatment.

**Action:** Reconcile the API specification before implementing project creation. Do not use `max_research_projects` for all project types by default.

### Open governance and privacy gates
- `GOV-003` remains pending overall: numeric plan limits, add-on rates, `max_companies`, optional `max_student_profiles`, and quota values are unresolved.
- `GOV-004` project-type separation is approved; exact numeric values are not.
- Innovation quota treatment remains unresolved; no fallback quota mapping may be invented.
- `GOV-024` remains `PENDING SPECIALIST REVIEW` for minor-related privacy/notice/consent. Maintain minimized student data; do not include Aadhaar/national IDs, DOB, home address, health, bank, or other unnecessary sensitive data. Do not onboard under-18 student records in any pilot until Legal guidance is obtained.
- `GOV-015` proposed permissions remain unapproved and disabled.
- `GOV-005` is approved for 15-day restricted access; only post-grace access/suspension behavior remains pending.

No governance status or quota value was changed during this audit.

## 7. M5.1 readiness recommendations

1. Reconcile the API quota wording with `GOV-004` and document the innovation quota as blocked pending owner decision.
2. Build the schema delta from the authoritative 15-table matrix, preserving the existing `research_projects` table and migrations.
3. Define tenant composite FKs, `FORCE RLS`, XOR constraints, uniqueness, immutability triggers, and rollback behavior before exposing APIs.
4. Add model/service tests and real PG16 RLS tests before proceeding to endpoint/UI work.
5. Verify permissions and role grants; enforce `ScopeResolver` at every list/detail/write boundary.
6. Design student profile fields against `DATA_PRIVACY.md` and the `GOV-024` legal boundary.
7. Define milestone task idempotency and transactional outbox event contracts before enabling Beat schedules.

## 8. M5.0 exit decision

**M5.0 is complete.** The read-only baseline inventory is sufficiently clear to begin M5.1 planning. The first implementation PR should be schema/RLS/core-contract focused, should not add the deferred `PSC-03`–`PSC-05` features, and must not ship unresolved innovation quota behavior.

No application code, migrations, test files, CI workflows, deployment resources, production databases, or protected WIP worktrees were modified during M5.0.
