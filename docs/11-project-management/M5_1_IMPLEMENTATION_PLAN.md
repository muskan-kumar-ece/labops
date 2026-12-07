# LabOps — Phase-5 M5.1 Technical Design & Implementation Plan

**Plan Date:** 2026-12-07  
**Branch:** `feat/labops-m5.1-schema-rls-contracts` *(worktree `c:/workflow/procamp-m51`; protected WIP `c:/workflow/procamp` untouched)*  
**Base Commit (`origin/main`):** `d6eb1d68db4579f4dc4222a4d308210ae08d6dbd` *(PR #6 merged `2026-12-07T16:14:18Z` atop `8b90c056456e4037fb6cecb747231580feb2cec8`)*  
**Primary Sources:** [DATA_DICTIONARY.md §5](../02-database/DATA_DICTIONARY.md) · [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md) · [RESEARCHOPS_SPECIFICATION.md](../04-modules/RESEARCHOPS_SPECIFICATION.md) · [API_SPECIFICATION.md §5](../05-api/API_SPECIFICATION.md) · [MODULE_DEPENDENCIES.md](../01-architecture/MODULE_DEPENDENCIES.md) · [BUSINESS_LOGIC_SPECIFICATION.md §2.13–2.14](../06-business/BUSINESS_LOGIC_SPECIFICATION.md) · [GOVERNANCE_DECISION_REGISTER.md](./GOVERNANCE_DECISION_REGISTER.md) · [PHASE_5_M5_0_BASELINE_AUDIT.md](./PHASE_5_M5_0_BASELINE_AUDIT.md) · [PHASE_5_READINESS_AND_KICKOFF_PLAN.md](./PHASE_5_READINESS_AND_KICKOFF_PLAN.md)

---

## 1. Verified Baseline Summary (Milestone 1)

1. **`origin/main` Verified:** `d6eb1d68db4579f4dc4222a4d308210ae08d6dbd` (`docs(labops): close Phase 4 and kick off Phase 5`, PR #6 `MERGED`).
2. **Post-Merge GitHub Actions Status (`Run #103 / 47863925223`):**
   - `Backend Lint, Typecheck, DAG, OpenAPI & Real PG 16 Tests`: `success` (`2m45s`)
   - `Frontend Format, Lint, Typecheck, Vitest & Next Build`: `success` (`1m6s`)
   - `Secret Detection (Gitleaks)`: `success` (`11s`)
   - `Phase 0-3 Full-Stack Playwright Smoke & Accessibility (PG 16 + Redis)`: `failure` (`5m12s`) — initial `50 passed`, `--repeat-each=3` `149 passed, 1 failed` in existing M4.5 spec `frontend/e2e/phase4-m45-labops.spec.ts:73` (`[mobile-chromium] repeat1` `5000ms` visibility timeout after creating category in shared tenant; prior Run `#100` at `8b90c056` passed `4/4`). Noted cleanly; unrelated M4.5 files remain untouched in M5.1.
3. **ResearchOps Baseline Inventory (`apps/researchops/`):**
   - Foundational `research_projects` table + `migrations/0001_initial.py` + `migrations/0002_research_project_constraints_rls.py` + `selectors.py` (`GOV-036`) exist and pass baseline checks (`9 passed in 2.83s` with `Django 5.2.19`).
   - All `14` remaining P0 ResearchOps tables are missing.
   - `API_SPECIFICATION.md §5.1` project-create quota text was reconciled ahead of coding to match approved `GOV-004` (`FACULTY_RESEARCH` -> `max_research_projects`, `STUDENT_PROJECT` -> `max_student_projects`, `INNOVATION` -> separate configurable quota currently `PENDING`).

---

## 2. Authoritative 15-Table Model & Relationship Map (Milestone 2)

```mermaid
erDiagram
    tenants ||--o{ faculty_profiles : "tenant_id"
    tenants ||--o{ student_profiles : "tenant_id"
    tenants ||--o{ research_projects : "tenant_id"
    departments ||--o{ faculty_profiles : "tenant,campus,dept"
    departments ||--o{ student_profiles : "tenant,campus,dept"
    departments ||--o{ research_projects : "tenant,campus,dept"
    departments ||--o{ publications : "tenant,campus,dept"
    departments ||--o{ patents : "tenant,campus,dept"
    memberships ||--o| faculty_profiles : "1:1 per tenant"
    memberships ||--o| student_profiles : "reserved NULL MVP"
    memberships ||--o{ research_projects : "PI / creator"
    research_projects ||--o{ research_project_members : "CASCADE"
    memberships ||--o{ research_project_members : "staff XOR"
    student_profiles ||--o{ research_project_members : "student XOR"
    research_projects ||--o{ project_guides : "CASCADE"
    memberships ||--o{ project_guides : "guide / assigner"
    research_projects ||--o{ research_milestones : "CASCADE"
    research_projects ||--o{ project_status_history : "RESTRICT append-only"
    research_projects ||--o{ research_funding : "RESTRICT"
    research_funding ||--o{ funding_transactions : "RESTRICT append-only"
    research_projects ||--o{ publications : "SET NULL"
    publications ||--o{ publication_authors : "CASCADE"
    research_projects ||--o{ patents : "SET NULL"
    file_records ||--o{ patents : "SET NULL"
    research_projects ||--o| innovation_projects : "1:1 CASCADE"
    research_projects ||--o{ prototype_records : "CASCADE"
    file_records ||--o{ prototype_records : "SET NULL"
    research_projects ||--o{ project_documents : "CASCADE"
    research_milestones ||--o{ project_documents : "tenant,proj,ms SET NULL"
    file_records ||--o{ project_documents : "RESTRICT"
```

### Schema & Integrity Matrix

| # | Table (`db_table`) | Django Base Class & Manager | Composite Unique Keys | Key Constraints & PostgreSQL Enforcement |
|---|---|---|---|---|
| 1 | `faculty_profiles` | `TenantScopedModel` (`TenantScopedManager`) | `(tenant_id, id)`, `(tenant_id, membership_id)` | Dept composite FK `(tenant_id, campus_id, department_id)` `RESTRICT`; member FK `(tenant_id, membership_id)` `RESTRICT`; Tier-3 `FORCE RLS` |
| 2 | `student_profiles` | `TenantScopedModel` (`TenantScopedManager`) | `(tenant_id, id)`, `(tenant_id, roll_number)`, partial `(tenant_id, membership_id) WHERE membership_id IS NOT NULL` | Strict minimized PII (`ADR-003` / `GOV-024`, no DOB/govt ID/health/bank/login); `status` check; `current_semester >= 1` check; `FORCE RLS` |
| 3 | `research_projects` | *(Preserved M4.1 `TenantScopedModel`)* | `(tenant_id, id)`, `(tenant_id, project_code)` | Existing `0001` + `0002` preserved cleanly; zero breaking DDL changes |
| 4 | `research_project_members` | `TenantBaseModel` (`joined_at = localdate`) | Partial `(tenant_id, research_project_id, membership_id)` & partial `(tenant_id, research_project_id, student_profile_id)` | DB XOR check `chk_project_member_participant` (`membership_id` XOR `student_profile_id`); `member_role` check; project `CASCADE`; `FORCE RLS` |
| 5 | `project_guides` | `TenantBaseModel` (`assigned_at = now`) | `(tenant_id, research_project_id, guide_membership_id)`, partial active primary `(tenant_id, research_project_id) WHERE guide_role='PRIMARY_GUIDE' AND is_active=true` | `guide_role` check (`PRIMARY_GUIDE`, `CO_GUIDE`); project `CASCADE`; guide/assigner `RESTRICT`; `FORCE RLS` |
| 6 | `research_milestones` | `TenantScopedModel` (`TenantScopedManager`) | `(tenant_id, id)`, `(tenant_id, research_project_id, id)` | `status` check (`PENDING`, `IN_PROGRESS`, `COMPLETED`, `OVERDUE`, `CANCELLED` — no `PSC-03`); project `CASCADE`; `FORCE RLS` |
| 7 | `project_status_history` | `TenantBaseModel` + **`AppendOnlyTenantManager`** (`changed_at = now`) | — | **`REVOKE UPDATE, DELETE FROM labops_app` + `trg_project_status_history_immutable` + `SELECT`/`INSERT` `FORCE RLS`**; project `RESTRICT`; actor `RESTRICT` |
| 8 | `research_funding` | `TenantCreatedModel` (`TenantScopedManager`) | `(tenant_id, id)` | `allocated_amount_paise >= 0`; `source_type` & `status` checks; project `RESTRICT` protecting financial records; `FORCE RLS` |
| 9 | `funding_transactions` | `TenantCreatedModel` + **`AppendOnlyTenantManager`** | — | **`REVOKE UPDATE, DELETE FROM labops_app` + `trg_funding_transactions_immutable` + `SELECT`/`INSERT` `FORCE RLS`**; `amount_paise > 0`; `transaction_type` check; grant & recorder `RESTRICT` |
| 10 | `publications` | `TenantCreatedModel` (`TenantScopedManager`) | `(tenant_id, id)` | Dept composite FK `RESTRICT`; project `SET NULL`; verifier `SET NULL`; creator `RESTRICT`; `publication_type` & `verification_status` checks; `FORCE RLS` |
| 11 | `publication_authors` | `TenantBaseModel` (`TenantScopedManager`) | `(tenant_id, publication_id, author_order)` | `author_order >= 1`; `~(membership_id IS NOT NULL AND student_profile_id IS NOT NULL)`; identity presence check; publication `CASCADE`; `FORCE RLS` |
| 12 | `patents` | `TenantCreatedModel` (`TenantScopedManager`) | `(tenant_id, id)` | `status` & `verification_status` checks; `grant_date IS NULL OR grant_date >= filing_date`; dept `RESTRICT`; project/inventor/file `SET NULL`; `FORCE RLS` |
| 13 | `innovation_projects` | `TenantCreatedModel` (`TenantScopedManager`) | `(tenant_id, research_project_id)` (`1:1`) | `trl_level BETWEEN 1 AND 9`; `incubation_stage` check (`IDEATION`..`COMMERCIALIZED`); project `CASCADE`; `FORCE RLS` |
| 14 | `prototype_records` | `TenantCreatedModel` (`TenantScopedManager`) | — | `status` check (`IN_BUILD`, `TESTED`, `DEMONSTRATED`); project `CASCADE`; photo `SET NULL`; `FORCE RLS` |
| 15 | `project_documents` | `TenantCreatedModel` (`TenantScopedManager`) | `(tenant_id, research_project_id, file_record_id)` | `document_type` check; project `CASCADE`; milestone `(tenant_id, research_project_id, milestone_id) -> research_milestones(tenant_id, research_project_id, id) SET NULL (milestone_id)`; file `RESTRICT`; `FORCE RLS` |

---

## 3. Core Service, Quota & Security Contracts (M5.1 Scope Boundary)

1. **Additive Migrations (`0003` + `0004`):** Preserve `0001_initial` and `0002_research_project_constraints_rls` untouched; depend only on `researchops/0002`, `organizations/0002`, `documents/0002`, and `audit/0002` (zero dependency on `labops` or `industryops`, keeping `.importlinter` 5/5 clean).
2. **Quota Contract (`apps/researchops/quota_guards.py` & `apps.py`):**
   - Register usage counters at startup for `EntitlementKey.MAX_RESEARCH_PROJECTS` (`project_type='FACULTY_RESEARCH'`, non-draft `status NOT IN ('DRAFT', 'CANCELLED', 'REJECTED')`) and `EntitlementKey.MAX_STUDENT_PROJECTS` (`project_type='STUDENT_PROJECT'`, non-draft `status NOT IN ('DRAFT', 'CANCELLED', 'REJECTED')`).
   - Provide explicit `GOV-004` project-type resolver: `FACULTY_RESEARCH` -> `max_research_projects`; `STUDENT_PROJECT` -> `max_student_projects`; `INNOVATION` -> explicitly returns unresolved `PENDING` policy (`GovernanceBlockerError` if active quota enforcement is requested without explicit PO policy), refusing silent fallback.
3. **Domain Foundation Service Contracts (`apps/researchops/services/`):**
   - `access.py`: Reuse canonical `ScopeResolver` and `researchops.*` permissions from `apps/permissions/catalog.py` without inventing permissions or activating `GOV-015`.
   - `teams.py`: Project membership (`add_project_member`, `deactivate_project_member` preserving XOR & tenant membership/student checks) and guide assignment/reassignment (`assign_project_guide` atomic swap marking prior `PRIMARY_GUIDE` `is_active=False`, audit + `researchops.project.guide_assigned` outbox).
   - `projects.py`: Validated lifecycle transition contract (`ALLOWED_PROJECT_STATUS_TRANSITIONS`), atomic `ProjectStatusHistory` append, `AuditService.log_tenant_event`, and `OutboxService.publish`.
   - `funding.py`: `create_research_funding`, `record_funding_transaction`, and `get_funding_balance_summary` computing integer-paise `disbursed_paise` (`DISBURSEMENT - REFUND`), `spent_paise` (`EXPENDITURE`), `remaining_allocated_paise` (`allocated - spent`), and `cash_in_hand_paise` (`disbursed - spent`).
4. **Deferred Beyond M5.1:** HTTP DRF endpoints/routers/serializers (`M5.2`–`M5.7`), Celery Beat milestone tasks (`M5.4`), `PSC-03`–`PSC-05` (`P1`), `GOV-003` hardcoded limits, `GOV-024` minor onboarding policies, and `GOV-015` disabled view permissions.


---

## 4. M5.1 Deliverables & Observed Verification Status (Milestone 6/7)

- **Schema & Migrations (`backend/apps/researchops/`):**
  - `enums.py`, `exceptions.py`, `models.py`: Preserved `ResearchProject` (`0001`/`0002`) intact and added all 14 P0 ResearchOps models (`FacultyProfile`, `StudentProfile`, `ResearchProjectMember`, `ProjectGuide`, `ResearchMilestone`, `ProjectStatusHistory`, `ResearchFunding`, `FundingTransaction`, `Publication`, `PublicationAuthor`, `Patent`, `InnovationProject`, `PrototypeRecord`, `ProjectDocument`).
  - `migrations/0003_researchops_m51_core_tables.py` & `migrations/0004_researchops_m51_fks_rls_and_triggers.py`: Reversible core DDL + tenant FKs + composite FKs (including `project_documents(tenant_id, research_project_id, milestone_id) -> research_milestones(tenant_id, research_project_id, id) ON DELETE SET NULL (milestone_id)`) + Tier-3 `FORCE RLS` on all 14 new tables (`15` total) + strict append-only (`REVOKE UPDATE, DELETE FROM labops_app`, `trg_project_status_history_immutable`, `trg_funding_transactions_immutable`).
- **Quota, AppConfig & Service Contracts:**
  - `quota_guards.py` & `apps.py`: Registered `max_research_projects` (`FACULTY_RESEARCH`) and `max_student_projects` (`STUDENT_PROJECT`) usage counters and `DocumentModule.RESEARCHOPS` authorizer in `ResearchOpsConfig.ready()`; kept `max_innovation_projects` unbound and raised `GovernanceBlockerError` (`GOVERNANCE_POLICY_PENDING`, `GOV-004`) on quota-consuming `INNOVATION` requests.
  - `services/`: `access.py`, `projects.py`, `teams.py`, `funding.py`, `documents.py`, `__init__.py`.
- **Verification Status:**
  - **Local Offline Gates (Verified):** `ruff check .` (0 errors), `ruff format --check .` (`265` files clean), `mypy config apps tests/test_phase5_m51_unit.py tests/test_phase5_m51_postgres.py` (`219` files clean), `lint-imports` (`5/5` contracts kept), `bandit -r config apps` (`0` issues across `57,466` LOC), `pip-audit --local` (`0` vulnerabilities), Django `check` / `makemigrations --check --dry-run` / `spectacular --validate --fail-on-warn`, `pytest tests/test_phase5_m51_unit.py tests/test_phase4_m41_unit.py tests/test_phase4_m42_unit.py tests/test_migrations_and_sql.py -v --cov=apps/researchops --cov-branch --cov-fail-under=85` (`28 passed`, `93.48%` `apps/researchops` branch coverage), `pytest --collect-only -q tests/test_phase5_m51_postgres.py` (`2` PG16 integration tests collected), and `pytest -m "not postgres_rls and not cloud_live"` (`263 passed, 34 deselected in 27.75s`).
  - **Live PostgreSQL 16 + Redis 7 CI Verification:** Local workstation lacks local PostgreSQL 16 / Redis 7 instances; `@pytest.mark.postgres_rls`, Stage 7a (`63` `FORCE RLS` / `70` domain tables + populated `15`-table ResearchOps rollback/re-apply), and Stage 8 (`pytest --reuse-db tests/test_phase5_*.py`) execute via GitHub Actions on `feat/labops-m5.1-schema-rls-contracts`.
