# LabOps — Phase-5 ResearchOps Readiness & Kickoff Plan

**Plan Date:** 2026-12-07  
**Phase:** `PHASE-5` — ResearchOps MVP (Module B)  
**Authorization:** Product Owner explicitly authorized starting the next phase on 2026-12-07.  
**Baseline:** Phase-4 closed for engineering scope at `main` SHA `8b90c056456e4037fb6cecb747231580feb2cec8`; post-merge GitHub Actions Run [#100](https://github.com/muskan-kumar-ece/labops/actions/runs/47824229989) passed `4/4` jobs.  
**Status:** `KICKOFF AUTHORIZED — M5.0 READ-ONLY BASELINE AUDIT COMPLETED`. Phase-5 is active; implementation work packages are now ready to be sequenced against the verified repository gap matrix. Unresolved governance remains unchanged.

## 1. Objective and authoritative scope

Deliver the P0 Research & Innovation Management module as defined by [RESEARCHOPS_SPECIFICATION.md](../04-modules/RESEARCHOPS_SPECIFICATION.md), [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md) (`AC-RES-01`–`AC-RES-07`), [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md), [MODULE_DEPENDENCIES.md](../01-architecture/MODULE_DEPENDENCIES.md), and the [Master PRD](../labops-master-prd-architecture.md).

Phase-5 includes faculty profiles, minimized non-login student profiles, unified research projects, team and guide allocation, milestones and overdue notifications, research funding records and immutable transactions, publication/patent verification, innovation/prototype records, scoped ResearchOps dashboard metrics, API/OpenAPI/TypeScript synchronization, and frontend journeys.

The Phase-4 foundational `researchops.ResearchProject` model and its LabOps referential-integrity contracts are already present under `GOV-036`. Phase-5 must audit and extend that foundation rather than recreate it.

## 2. Strict P0 scope and exclusions

**P0 deliverables**
- Faculty profiles linked to active institutional memberships.
- Student profiles managed by authorized institutional staff; no student login in MVP (`ADR-003`).
- Unified `FACULTY_RESEARCH`, `STUDENT_PROJECT`, and `INNOVATION` project lifecycles (`ADR-008`).
- Project teams, guide assignment, project documents, and immutable status history.
- Milestones, daily overdue transition, approaching/overdue notifications through Celery Beat + outbox.
- Research funding allocation and append-only disbursement/expenditure/refund ledger.
- Publication author ordering and verification; patent records and verification.
- `innovation_projects` (TRL 1–9) and `prototype_records`.
- ResearchOps dashboard metrics and role/scope-aware UI.
- Service contracts for later IndustryOps and cross-module consumers.

**Explicitly deferred / excluded**
- Student self-service login or portal.
- Student CSV/Excel bulk import (`P1`).
- `PSC-03` milestone review/approval workflow, `PSC-04` patent co-inventor join table, and `PSC-05` prototype test logs / prototype-specific multi-attachments.
- `grant_applications` and advanced research workflows (`P2`).
- IndustryOps, cross-module orchestration, Phase-8 analytics/trends/cache, and any production deployment.

## 3. Data model inventory to verify before migrations

The expected 15 ResearchOps P0 tables are:
1. `faculty_profiles`
2. `student_profiles`
3. `research_projects` (Phase-4 foundation exists; audit before extension)
4. `research_project_members`
5. `project_guides`
6. `project_documents`
7. `project_status_history`
8. `research_milestones`
9. `research_funding`
10. `funding_transactions`
11. `publications`
12. `publication_authors`
13. `patents`
14. `innovation_projects`
15. `prototype_records`

**M5.0 first task — baseline/schema audit:** inspect current Django models, migrations, SQL/RLS policies, seeded permissions/roles, service interfaces, outbox consumers, Beat schedules, API schema, and tests. Produce an exact implemented/missing/drift matrix against the authoritative dictionary and specification. Do not generate migrations until this audit proves the delta.

## 4. Governance and privacy gates (must remain visible)

- **GOV-004 — APPROVED:** faculty research projects consume `max_research_projects`; student projects consume `max_student_projects`; innovation quota is separately configurable in principle.
- **GOV-003 — PENDING overall:** numeric tier limits, add-on rates, `max_companies`, optional `max_student_profiles` guardrail, and related quota values remain unresolved. Do not invent or hardcode quota numbers.
- **Innovation quota treatment remains PENDING:** do not silently map `INNOVATION` to either approved quota. Implement only after a Product Owner decision or a configuration contract that does not assume an unapproved default.
- **GOV-024 — PENDING SPECIALIST REVIEW:** Legal review for minor-related privacy/notice/consent requirements remains open. Keep student data minimized as specified; do not onboard or process under-18 student records in a pilot until Legal provides the applicable requirements.
- **GOV-015 — PENDING SPECIALIST REVIEW:** proposed `.view`/support permissions remain unapproved and disabled. Use only canonical approved permissions; do not enable `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS`.
- **GOV-005 — APPROVED:** the 15-day restricted-access grace policy is approved; only post-grace access/suspension behavior remains pending.
- Do not change any governance status, subscription pricing, quota value, daily utilization hours, or deployment configuration as part of Phase-5 kickoff.

## 5. Dependency and architecture constraints

- ResearchOps depends on Shared Core, subscriptions/quota interfaces, documents, audit, outbox, notifications, and its own schema only.
- ResearchOps must not import or mutate LabOps or IndustryOps internal models. Cross-module references use the documented public service/selector contracts.
- LabOps may continue to validate optional `research_project_id` links through ResearchOps read selectors.
- IndustryOps later consumes ResearchOps public services; do not implement IndustryOps tables or routes here.
- All tenant-owned ResearchOps data requires composite tenant FKs, `FORCE ROW LEVEL SECURITY`, fail-closed tenant context, and `ScopeResolver` filtering.
- Append-only funding transactions and project status history must be enforced at both service and database layers where specified.
- Student profiles must not create `users` or consume `max_staff_users`; exclude Aadhaar/national IDs, DOB, home address, health, bank, and other sensitive nonessential attributes.
- Do not modify the protected WIP worktree `c:/workflow/procamp`.

## 6. Proposed execution milestones

| Milestone | Scope | Exit evidence |
|---|---|---|
| **M5.0 — Kickoff & Baseline Audit** | Inventory existing ResearchOps models/migrations/RLS/permissions/services/events/tests and reconcile against the 15-table P0 spec. | Signed gap matrix; no speculative migrations. |
| **M5.1 — Schema, RLS & Core Contracts** | Implement only missing P0 tables, composite FKs, checks, indexes, immutable triggers, quota interfaces, and migration rollback safety. | PG16 migration/rollback, FORCE RLS and cross-tenant tests; DAG contracts pass. |
| **M5.2 — Profiles & Project Lifecycle** | Faculty/student profiles, project types, lifecycle transitions, status history, quota guards where policy is approved. | `AC-RES-01` and `AC-RES-02` pass. |
| **M5.3 — Teams, Guides & Documents** | Staff/student project members, guide allocation/history, authorized document access. | `AC-RES-03`; XOR constraint and cross-tenant document tests pass. |
| **M5.4 — Milestones & Notifications** | Milestone CRUD, approaching/overdue Beat tasks, outbox deduplication and recipient scoping. | `AC-RES-04`; frozen-time, idempotency, and tenant isolation tests pass. |
| **M5.5 — Funding Ledger** | Funding allocation and immutable financial transactions with balance calculations. | `AC-RES-05`; PG16 immutability and arithmetic tests pass. |
| **M5.6 — Publications, Patents & Innovation** | Ordered publication authors, no-self-verification, patents, TRL and prototype records. | `AC-RES-06`; authorization, uniqueness, and data integrity tests pass. |
| **M5.7 — Dashboard, API & Frontend** | Scoped ResearchOps dashboard, API/OpenAPI/TS sync, responsive UI and role-based navigation. | `AC-RES-07`; no unauthorized requests; desktop/mobile E2E + Axe pass. |
| **M5.8 — Full Phase-5 Verification & Closure** | Full backend/frontend/PG16/Redis/Playwright suite, security and documentation review, owner acceptance. | `AC-RES-01`–`AC-RES-07` green; required coverage threshold met; closure report and CI evidence. |

Milestone ordering may be adjusted only when the dependency audit demonstrates a safer sequence; P0 scope and governance boundaries remain unchanged.

## 7. Quality gates and acceptance

- Backend: Ruff, mypy, import-linter, Bandit, dependency audit, OpenAPI validation, migration DAG checks.
- Database: PostgreSQL 16 real integration tests as non-superuser `labops_app`, migration upgrade/rollback/reapply, FORCE RLS, composite FK and immutable-ledger tests.
- Frontend: Prettier, ESLint, strict TypeScript, Vitest, Next production build.
- E2E: Playwright desktop/mobile, repeat-each=3, retries=0, Axe accessibility.
- Coverage: maintain the approved CI branch coverage threshold of at least 85% (`GOV-014`).
- Security: tenant isolation, object-level authorization, student PII minimization, no self-verification, no secrets, bounded uploads, idempotent notifications.
- Phase-5 is an engineering milestone, not commercial or production launch approval.

## 8. M5.0 Audit Result and Immediate Next Action

The read-only M5.0 audit is complete against `main` at `8b90c056456e4037fb6cecb747231580feb2cec8`. See [PHASE_5_M5_0_BASELINE_AUDIT.md](./PHASE_5_M5_0_BASELINE_AUDIT.md).

Key findings:
1. Only the foundational `research_projects` model/table and its tenant/RLS/composite-FK migrations exist; the other 14 P0 ResearchOps tables are not yet implemented.
2. The app currently contains `models.py`, `selectors.py`, `apps.py`, and migrations only. ResearchOps API routing, views, serializers, write services, frontend routes, and milestone automation are absent.
3. Canonical ResearchOps permission codes and role-template mappings are already seeded.
4. Existing Phase-4 tests cover the minimal `ResearchProject` foundation and migration/RLS contracts; no full ResearchOps P0 test suites exist yet.
5. The API specification's project-create quota wording must be reconciled with approved `GOV-004` project-type separation before implementation: faculty research uses `max_research_projects`, student projects use `max_student_projects`, and the innovation quota treatment remains unresolved.
6. `GOV-003` numeric quotas and `GOV-024` Legal review for minor-related student data remain open; no defaults or legal interpretation may be invented.

**Next execution step: M5.1 — Schema, RLS & Core Contracts.** Before coding, create a scoped implementation PR plan from the M5.0 gap matrix. Implement only missing P0 ResearchOps schema/contracts; preserve the Phase-4 `research_projects` foundation and avoid speculative quota behavior. All migrations must be reviewed and tested on real PostgreSQL 16 with forward/rollback/reapply and `FORCE RLS` verification.

The M5.0 audit was read-only. It made no application-code, migration, governance-status, quota, infrastructure, or deployment changes. The protected WIP worktree was not accessed.
