# LabOps Phase 6 — M6.0 IndustryOps Readiness & Baseline Audit

- **Status:** Planning/readiness audit complete; implementation not authorized
- **Phase:** `PHASE-6` — IndustryOps MVP (Module C)
- **Milestone:** `M6.0` — Baseline, dependency and decision-gate audit
- **Audit date:** 2026-12-14
- **Mainline baseline:** `3d3bec2a07514eee41dbe3af8ab72e44c2edaa40` (M5.8 closure merge)
- **Previous phase:** Phase 5 ResearchOps — M5.8 closure merged in PR #17
- **Scope:** Planning only. No application code, migrations, runtime settings, production resources or Phase-6 implementation are changed.

---

## 1. Phase-6 entry status

Phase 5 is formally closed for the approved engineering scope. The next roadmap phase is IndustryOps MVP.

**M6.0 result: READY TO PLAN; NOT YET READY TO IMPLEMENT.**

The repository contains an IndustryOps module shell and pre-seeded permission definitions, but the IndustryOps domain implementation has not started. Before implementation authorization, the product and architecture baseline must reconcile the open decisions in Section 5.

IndustryOps remains one module of the unified LabOps platform. It is not a separate product or an external partner portal. The approved MVP boundary excludes external company login under `ADR-009`; the future partner portal remains P2.

---

## 2. Current repository baseline

| Area | Verified mainline state | Phase-6 implication |
|---|---|---|
| Django app registration | `apps.industryops.apps.IndustryOpsConfig` is registered in `INSTALLED_APPS`; `apps/industryops/__init__.py` and `apps.py` are module-shell files. | Layer/module boundary exists; domain implementation is absent. |
| Domain models and migrations | No `backend/apps/industryops/models.py` or IndustryOps migration package/initial migration exists at the expected app paths. | The 13 P0 IndustryOps tables still require a reviewed schema/RLS migration set. |
| Services, selectors and API | No IndustryOps `services`, `selectors`, `views.py` or `urls.py` exists at the expected app paths. Root `config/urls.py` does not mount `/api/v1/industryops/`. | No IndustryOps API/workflow is currently implemented. |
| Frontend | No `frontend/app/(platform)/industryops/*` route exists. | IndustryOps UI remains unimplemented. |
| Tests | No `backend/tests/test_phase6_industryops_unit.py` exists. | Phase-6 unit, PG16/RLS, Beat, API, E2E and accessibility suites must be created. |
| Permissions and roles | `permissions.catalog` already defines the `industryops.*` permission family and role mappings for `industry_relations_officer` and `placement_officer`. | Reuse canonical seeded permissions; do not invent new global permission keys. |
| Notification category | The generic `industryops.` event prefix currently maps to `NotificationCategory.INDUSTRY_MOUS`. | Confirm category semantics and add event-specific copy/dedup behavior as part of implementation. |
| ResearchOps integration | `apps.researchops.services` publicly exports `create_research_project`; no `create_project_for_sponsorship` contract currently exists. The existing creation service accepts actor, scope and permission context and enforces ResearchOps quota rules. | A safe public sponsorship adapter/contract must be designed before sponsored-project implementation. IndustryOps must not import or mutate ResearchOps models directly. |
| Module boundaries | `.importlinter` places IndustryOps alongside LabOps and preserves ResearchOps independence; the module dependency spec permits IndustryOps to use the ResearchOps public services/selectors only. | Keep all cross-module writes behind the ResearchOps service interface. |

### Existing IndustryOps permission catalogue

The current permission catalogue already contains:

- `industryops.companies.view`
- `industryops.companies.manage`
- `industryops.mous.manage`
- `industryops.internships.manage`
- `industryops.sponsored_projects.manage`
- `industryops.visits.manage`
- `industryops.outcomes.manage`

The `industry_relations_officer` and `placement_officer` role definitions already reference the relevant permissions. This audit does not authorize additional permission keys; `GOV-015` specialist review remains open and proposed global permissions remain disabled.

---

## 3. Approved P0 scope to carry into Phase 6

The current `INDUSTRYOPS_SPECIFICATION.md` defines 13 P0 tables and these capabilities:

1. **Companies, business contacts and interactions** — institutional partner directory, non-login contacts and engagement timeline.
2. **MoUs** — registration, signed documents, lifecycle, immutable status history and expiry alerts.
3. **Internships** — officer-managed opportunities, student-profile nominations/applications, selection, active internship tracking, certificate attachment and PPO conversion.
4. **Industry visits** — faculty/department-linked visits and participant counts.
5. **Sponsored projects** — create a linked ResearchOps project through a public service contract or link an existing tenant project; store sponsorship metadata and SOW documents.
6. **Expert sessions** — speaker, company, hosting department, schedule, attendee counts and completion status.
7. **Collaboration outcomes** — tenant-scoped links to companies, MoUs, sponsored projects, ResearchOps projects, publications and patents.
8. **IndustryOps dashboard** — the specification lists 11 display-card summaries backed by 9 canonical IndustryOps metrics.

P1/P2 boundaries remain unchanged:

- `PSC-06`: structured internship eligibility/skills and feedback — P1.
- `PSC-07`: student visit rosters, HOD approval and direct visit-document links — P1.
- `PSC-08`: sponsored-project terms summary and expert-session feedback/report fields — P1.
- External partner portal — P2 and excluded from MVP by `ADR-009`.

---

## 4. Mandatory privacy, security and architecture constraints

- No external company login, company self-service API or student portal in the MVP.
- `company_contacts` may contain corporate contact name, designation, email and phone; protect this business-contact PII through scoped access, safe audit/log handling and signed document access.
- Student internship/application records must reference the existing `student_profiles` records. Do not add student `email` or `phone` fields or expose them through APIs, search, logs, audit diffs, notifications or UI.
- `GOV-024` remains pending Legal review for student data minimization and under-18 consent. Do not onboard under-18 students into internship workflows until the legal gate is resolved.
- Protect unpublished MoU/SOW/certificate documents behind existing signed-download authorization patterns; no public object URLs.
- Enforce tenant isolation, `ScopeResolver`, department/tenant officer scope, composite tenant FKs and PostgreSQL FORCE RLS.
- Keep MoU status history immutable and enforce duplicate/unique constraints at the database boundary.
- Store all financial amounts as integer paise; never use floating-point currency.
- Sponsored-project creation/linking must be atomic and idempotent. Cross-module writes go through `researchops.services`; ResearchOps must never import IndustryOps.
- No direct ORM mutation of LabOps or ResearchOps tables from IndustryOps.
- `GOV-004` Innovation quota remains fail-closed; a sponsorship-created Innovation project cannot bypass ResearchOps quota checks.
- `GOV-015` remains pending specialist review; reuse already seeded IndustryOps permission codes and do not add proposed global permission keys.

---

## 5. Product-owner and governance decisions required before implementation

The following decision is approved and the remaining gates are still open. This approval resolves the MoU specification conflict only; it does not authorize implementation.

### Approved Product Owner Decision — M6-PO-01 (MoU Expiry Policy)

- **Status:** `APPROVED — OPTION B` (Product Owner direction, 2026-12-14)
- **Decision:** Transition an `ACTIVE` MoU to `EXPIRING_SOON` when its `end_date` is within **60 calendar days (inclusive)**. The daily Celery Beat sweep emits deduplicated notifications at **60, 30 and 7 calendar days** before expiry, plus one **`EXPIRED`** notification after `end_date`.
- **Idempotency:** Each threshold alert is independently deduplicated; repeated daily sweeps must not duplicate alerts. The status transition and append-only `mou_status_history` entry occur once.
- **Consistency:** `AC-IND-02`, `INDUSTRYOPS_SPECIFICATION.md`, `BUSINESS_LOGIC_SPECIFICATION.md`, `EPICS_USER_STORIES.md`, roadmap and the 60-day dashboard horizon must use this same policy.
- **Rationale:** Gives institutions a longer renewal lead time while preserving 30-day and 7-day reminders.
- **Scope:** Documentation/product decision only. It does not implement or schedule a Beat task.

### Remaining Product Owner / Governance Gates

The remaining gates are not approved by this decision and must be resolved or explicitly deferred before implementation authorization.

| Gate | Current evidence | Decision needed |
|---|---|---|
| **M6-PO-02 — Internship deadline alert window** | Module spec says alerts before deadline; the user story specifies a 3-day alert; roadmap only says daily deadline sweep. | Confirm whether the P0 notification is 3 days before deadline, another interval, or a configurable schedule. |
| **M6-PO-03 — IndustryOps dashboard acceptance** | `INDUSTRYOPS_SPECIFICATION.md §5.8` labels the dashboard P0; `ACCEPTANCE_CRITERIA.md` contains `AC-IND-06`; the Phase-6 roadmap and epic completion text currently list only `AC-IND-01`–`AC-IND-05`. | Reconcile the roadmap/epic exit criteria with the existing P0 `AC-IND-06` criterion. Recommendation: include `AC-IND-06` in Phase-6 exit criteria because it is already in the P0 module specification and acceptance register. |
| **M6-PO-04 — Company quota** | Company creation consumes `max_companies`; numeric subscription tier limits remain unresolved under `GOV-003`. | Confirm quota behavior while numeric caps are pending; no tier limits may be hard-coded or invented. |
| **M6-PO-05 — Sponsored-project ResearchOps type** | P0 permits either creating a linked ResearchOps project or linking an existing tenant project. New-project flow requires department and PI; ResearchOps supports `FACULTY_RESEARCH`, `STUDENT_PROJECT` and `INNOVATION` with separate quota behavior. | Confirm allowed project types and whether the officer selects the type/PI or only links an existing project. Innovation remains fail-closed under `GOV-004`. |
| **M6-PO-06 — Student internship legal boundary** | `student_profiles` are institution-managed and contain no student contact fields; `GOV-024` legal review for minors remains pending. | Confirm the P0 student data fields and eligibility boundary after Legal review. Until then, preserve the student PII prohibition and block under-18 onboarding. |

---

## 6. Proposed implementation sequencing (tentative; not yet approved)

The following is a planning proposal, not an implementation authorization:

1. **M6.1 — Schema, tenant isolation and domain foundation:** 13 P0 tables, UUIDv7 keys, composite tenant FKs, FORCE RLS, checks, unique constraints, immutable MoU history and migration verification.
2. **M6.2 — Company portfolio:** company quota, contacts, interactions, scoped documents and company directory APIs/UI.
3. **M6.3 — MoU lifecycle:** signed-document access, state machine, immutable history, daily expiry sweep and deduplicated notifications.
4. **M6.4 — Internship workflow:** officer-created opportunities, duplicate-safe nominations, selection, active internships, certificates and PPO conversion; no student/company login.
5. **M6.5 — Visits and expert sessions:** department-scoped visit/session records, safe attachments and aggregate counts.
6. **M6.6 — Sponsored projects and outcomes:** public ResearchOps service contract, atomic create-or-link behavior, idempotency, quota rollback and tenant-safe outcome links.
7. **M6.7 — IndustryOps dashboard and workspace:** 9 canonical metrics, 11 presentation cards, role/scope gating and the approved P0 routes.
8. **M6.8 — Full acceptance and formal closure:** `AC-IND-01`–`AC-IND-06` (subject to M6-PO-03), PostgreSQL 16/FORCE RLS, Beat, API, unit, Playwright/Axe, security and regression evidence.

Milestone ordering may be adjusted after the PO gates and implementation contract review. Phase 7 cross-module workflows and Phase 8 unified analytics remain separate.

---

## 7. M6.0 verdict and next gate

**M6.0 planning audit: IN PROGRESS. M6-PO-01 approved; M6-PO-02 through M6-PO-06 remain open. Phase-6 implementation: NOT AUTHORIZED YET.**

Phase 5 is closed. Phase 6 can proceed through specification reconciliation and Product Owner approvals. Before coding begins:

1. Resolve M6-PO-02 through M6-PO-06 or explicitly mark which are deferred; M6-PO-01 is approved as recorded above.
2. Review the ResearchOps sponsorship service contract and quota/transaction boundaries.
3. Finalize the Phase-6 milestone plan and AC-IND exit criteria.
4. Obtain explicit Phase-6 implementation authorization.

No production deployment, external partner portal, P1 schema extension or Phase-7/8 work is included.
