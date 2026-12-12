# LabOps Phase 5 — M5.7 ResearchOps Core Management & Workspace Plan

**Document status:** Product Owner approved planning baseline — independent architecture/security review required before implementation  
**Milestone:** M5.7 — ResearchOps Core Management & Workspace  
**Baseline:** M5.6 merged to `main` via PR #13, squash commit `49d3fd50910c8d14cb19a12917d9f6055067a938`  
**Planning date:** 2026-12-12  
**Implementation status:** Not started; this document authorizes planning/review only, not feature implementation.

---

## 1. Purpose

M5.7 completes the remaining ResearchOps P0 management surface by exposing the already-built profile and project domain services through secured REST APIs, delivering the ResearchOps dashboard contract, and integrating the existing M5.1–M5.6 capabilities into the Next.js ResearchOps workspace.

The milestone must reuse existing models, domain services, permissions, tenant isolation, and sub-resource APIs. It must not recreate workflows that already exist.

## 2. Verified baseline and gap audit

### 2.1 Existing implementation to reuse

The following are present on the M5.6 merged baseline:

- ResearchOps data models for faculty profiles, institution-managed student profiles, unified research projects, project members, guides, milestones, funding, publications, patents, innovation, prototypes, and project documents.
- Profile domain services in `backend/apps/researchops/services/profiles.py`: create/update/get/list faculty profiles; create/update/get/list student profiles; scoped faculty project/publication/patent aggregates; student scope filtering and audit diffs.
- Project domain services in `backend/apps/researchops/services/projects.py`: create, update, retrieve, list, and transition research projects, including validation, status history, permissions, and quota guards.
- Existing sub-resource API views/routes for members, guides, milestones, documents, funding, funding transactions, publications, patents, innovation, and prototypes.
- Canonical permissions already seeded, including `researchops.profiles.manage`, `researchops.students.manage`, `researchops.projects.view`, `researchops.projects.create`, `researchops.projects.update`, and `researchops.projects.approve`.
- OpenAPI and generated TypeScript contracts for M5.1–M5.6.

### 2.2 Confirmed API gaps

The current `backend/apps/researchops/urls.py` contains sub-resource routes but does not yet expose these parent/profile endpoints:

- `/api/v1/researchops/faculty-profiles/` and detail.
- `/api/v1/researchops/student-profiles/` and detail.
- `/api/v1/researchops/projects/` and detail.
- `/api/v1/researchops/dashboard/`.

The corresponding service functions exist; profile serializers/views and parent project/profile HTTP views remain to be implemented.

### 2.3 Confirmed frontend gap

The ResearchOps workspace pages are deferred. The approved UI/UX and frontend architecture specifications already define the intended route structure. M5.7 should implement those routes and reuse the existing M5.3–M5.6 APIs rather than duplicate their workflows.

### 2.4 Product Owner decisions (approved 2026-12-12)

1. **PO-M57-01 — Dashboard KPI mapping (APPROVED):** Preserve all 11 canonical `AC-RES-07` metric definitions. Explicitly map the 13 UI display cards to those definitions by splitting presentation only; do not create new formulas or alter canonical calculations.
2. **PO-M57-02 — IndustryOps boundary (APPROVED):** ResearchOps dashboard metrics may count ResearchOps-owned completed-project outcomes and verified research outputs only. Do not query/import `industryops.collaboration_outcomes`; cross-module outcomes remain deferred to the Phase-7/8 composition layer.
3. **PO-M57-03 — Student profile response privacy (APPROVED):** Ordinary student detail and list responses exclude optional `email` and `phone`. Do not expose student contact fields in project-member summaries, author payloads, dashboard responses, logs, or notifications. Preserve academic/operational fields and participation history within authorized scope. This does not waive GOV-024 or its outstanding legal review.
4. **PO-M57-04 — Student profile HTTP contract (APPROVED):** Collection supports `GET/POST`; detail supports `GET/PATCH`; no `DELETE`. Preserve student records and historical participation.
5. **PO-M57-05 — LabOps workspace links (APPROVED):** The ResearchOps project workspace may display LabOps booking/usage information only through existing read-only contracts. No LabOps model/service imports or new backend cross-module dependency.
6. **Innovation quota constraint (UNCHANGED):** `GOV-004` remains fail-closed for non-DRAFT Innovation projects. Do not map the unresolved Innovation quota to faculty or student quotas.

---

## 3. Proposed milestone scope

### M5.7-A — Faculty profile API

Implement the existing API contract:

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/v1/researchops/faculty-profiles/` | Scoped, paginated faculty directory with approved department/search filters |
| POST | `/api/v1/researchops/faculty-profiles/` | Create a profile for an eligible active faculty membership |
| GET | `/api/v1/researchops/faculty-profiles/{id}/` | Retrieve scoped faculty profile and scoped aggregates |
| PATCH | `/api/v1/researchops/faculty-profiles/{id}/` | Update approved profile fields with audit history |

Reuse `create_faculty_profile`, `update_faculty_profile`, `get_faculty_profile`, and `list_faculty_profiles`. Preserve the one-profile-per-membership constraint, target department/campus validation, scope checks, and faculty aggregate filtering.

### M5.7-B — Institution-managed student profile API

Implement:

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/v1/researchops/student-profiles/` | Scoped, paginated student directory with department, graduation year, status, and search filters |
| POST | `/api/v1/researchops/student-profiles/` | Create an institution-managed non-login student profile |
| GET | `/api/v1/researchops/student-profiles/{id}/` | Retrieve a scoped student profile and permitted participation history |
| PATCH | `/api/v1/researchops/student-profiles/{id}/` | Update approved academic/status fields with audit history |

Reuse `create_student_profile`, `update_student_profile`, `get_student_profile`, and `list_student_profiles`. Keep `membership_id = NULL` in MVP; do not create a `User`, `Membership`, login credential, or staff seat for a student.

### M5.7-C — Unified project API

Implement:

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/v1/researchops/projects/` | Scoped, paginated project list with allowlisted project type, status, department, guide, and search filters |
| POST | `/api/v1/researchops/projects/` | Create a `FACULTY_RESEARCH`, `STUDENT_PROJECT`, or `INNOVATION` project through the existing domain service |
| GET | `/api/v1/researchops/projects/{id}/` | Retrieve project details and permitted summary data |
| PATCH | `/api/v1/researchops/projects/{id}/` | Update approved project metadata and invoke valid lifecycle transitions through existing service rules |

Reuse `create_research_project`, `update_research_project`, `get_research_project`, `list_research_projects`, and `transition_research_project_status`. Do not bypass the existing project status history, quota guards, parent/child locking rules, or tenant/scope validation.

No `PUT` or project `DELETE` endpoint is included in this milestone.

### M5.7-D — ResearchOps dashboard API

Implement `GET /api/v1/researchops/dashboard/` for the 11 canonical metrics in `AC-RES-07`, with tenant, campus, department, project-type, and date filters only where supported by the approved metric definitions.

Requirements:

- Every aggregate is scoped through the existing tenant context and `ScopeResolver`.
- Metric formulas are deterministic and tested against populated PostgreSQL 16 fixtures.
- Funding totals use integer paise and existing ledger semantics.
- Verified publication/patent counts use verification state, not unverified submissions.
- No ResearchOps-to-IndustryOps import or direct table query.
- No Phase-8 advanced trend engine, Redis analytics cache, cross-module dashboard, scheduled digest, or report-export work.

The API response must document the mapping between canonical metrics and the dashboard display cards. If the 13-card presentation cannot be reconciled without changing formulas, ship only the cards supported by the approved 11 metrics and record the remaining card as deferred rather than inventing a calculation.

### M5.7-E — ResearchOps frontend workspace

Implement the routes defined in `UI_UX_SPECIFICATION.md §4.2` and `FRONTEND_ARCHITECTURE.md §2`:

- `/researchops` — scoped ResearchOps dashboard.
- `/researchops/faculty` and `/researchops/faculty/[id]` — faculty directory/profile.
- `/researchops/students` — institution-managed student directory.
- `/researchops/projects` — unified project explorer with All / Faculty Research / Student Projects / Innovation filters.
- `/researchops/projects/[id]` — unified project workspace.

The project workspace should compose existing capabilities: overview/status, team/guides, milestones, funding, documents, publications, patents, innovation/prototypes, and relevant LabOps links where existing read contracts permit. Do not create duplicate client-side workflow logic.

Frontend requirements:

- Use generated API types and existing authenticated API client/query patterns.
- Server-side permission checks remain authoritative; hiding controls is not authorization.
- Include loading, empty, error, stale-data, and forbidden states.
- Invalidate relevant queries after writes and on tenant switch.
- Display an explicit “No student login required in MVP” indicator in student records.
- Never expose a student portal, student login, or self-service student workflow.

### M5.7-F — OpenAPI and generated TypeScript synchronization

- Add the approved route and serializer schemas to `backend/schema/openapi-v1.yaml`.
- Validate with `drf-spectacular --validate --fail-on-warn`.
- Regenerate `frontend/lib/api/generated/v1.ts` from the validated schema.
- Add contract tests ensuring the documented methods, filters, permissions, and response fields match the implementation.
- Do not enable proposed `GOV-015` RBAC permissions.

### M5.7-G — Security, integration and regression verification

Required coverage:

- Unit tests for serializers, filters, allowlists, pagination, service-to-view mapping, and error envelopes.
- Real PostgreSQL 16 tests as non-superuser `labops_app`, with FORCE RLS.
- Cross-tenant IDs return non-disclosing `404`; same-tenant out-of-scope records return `403`.
- Scope matrix for TENANT, CAMPUS, DEPARTMENT, and OWNED_ONLY where supported.
- Profile uniqueness, active membership, department/campus consistency, student status, and student PII response allowlists.
- Project lifecycle transition and quota tests, including fail-closed Innovation quota behavior.
- Dashboard formula tests and query-count/N+1 regression checks.
- Frontend tests for role-aware navigation, all project types, empty/loading/error states, responsive behavior, and accessible controls.
- Full CI: backend lint/typecheck/import boundaries/security/OpenAPI/PG16 tests; frontend format/lint/typecheck/Vitest/build; Gitleaks; Playwright smoke/accessibility.

Maintain the repository's existing minimum branch-coverage gate; do not lower it to make the milestone pass.

---

## 4. API permission and method contract

Use only existing canonical permissions:

| Resource/action | Permission |
|---|---|
| Faculty list/detail | `researchops.projects.view` |
| Faculty create/update | `researchops.profiles.manage` |
| Student list/detail/create/update | `researchops.students.manage` (project-team display remains governed by its existing project read contract) |
| Project list/detail | `researchops.projects.view` |
| Project create | `researchops.projects.create` |
| Project metadata update | `researchops.projects.update` |
| Approval/status transition requiring approval | `researchops.projects.approve` |
| Dashboard | `analytics.dashboard.view` |

Read behavior during restricted subscription states must follow the existing `SubscriptionActiveWriteRequired`/subscription guard contract. Writes remain blocked where required. All API views use the existing tenant-bound base view and centralized error handling.

No new permission codes, roles, or student account capabilities are proposed.

---

## 5. Governance and architecture constraints

| Decision / governance | M5.7 rule |
|---|---|
| ADR-003 / GOV-024 | Student profiles remain institution-managed, non-login records; minimize PII; no under-18 records in pilot until the outstanding legal review is complete. |
| GOV-004 | Keep `FACULTY_RESEARCH` on `max_research_projects`, `STUDENT_PROJECT` on `max_student_projects`; Innovation quota remains unresolved and fail-closed. |
| GOV-015 | Proposed RBAC additions remain disabled; use only seeded canonical permissions. |
| GOV-036 | Preserve the foundational `ResearchProject` contract and module dependency direction; ResearchOps must not import LabOps or IndustryOps models. |
| GOV-003 | Do not invent numeric subscription limits or add-on prices. |
| M5.1–M5.6 | Preserve existing migrations and implemented sub-resource workflows; no regressions or duplicate implementations. |

No schema migration is expected from the current baseline. If implementation reveals a genuine schema deficiency, stop and document the required migration and governance impact for separate review before adding it.

---

## 6. Explicit exclusions

- Student login, portal, student self-service, student seats, and public student registration.
- IndustryOps implementation or IndustryOps dashboard.
- Cross-module workflows A–E (Phase 7).
- Cross-module analytics, advanced trends, Redis analytics caching, recurring digests, and report exports (Phase 8).
- Student bulk import (`P1`).
- Proposed schema changes `PSC-03`, `PSC-04`, `PSC-05`, and grant applications.
- Any change to pricing, numeric quotas, Innovation quota policy, or proposed RBAC permissions.
- Staging or production deployment.

---

## 7. Delivery sequence and PR boundaries

1. **M5.7 planning baseline:** This document plus synchronized API/UI/acceptance references; no implementation code.
2. **Independent review:** Architecture, authorization, tenant/RLS, student privacy, quota, dashboard formula, and module-boundary review. Resolve findings before implementation.
3. **Backend API PR:** Profiles, projects, dashboard, OpenAPI, generated TS, unit and PG16 tests.
4. **Frontend PR:** Dashboard, directories, project explorer/workspace, accessibility and E2E tests.
5. **Integration hardening:** Full Phase-5 regression, migration graph check (no new migration expected), CI on exact final head.
6. **Phase-5 acceptance:** Verify AC-RES-01 through AC-RES-07, document residual deferrals, and obtain explicit Product Owner acceptance.

PRs remain unmerged until their exact-head CI is green and the final review/merge authorization is recorded. No deployment is implied.

---

## 8. Acceptance criteria and exit gates

M5.7 is complete when:

- `AC-RES-01`: Faculty and student profiles are accessible through the authorized APIs with the required privacy and zero-seat guarantees.
- `AC-RES-02`: All three project types can be listed, created, retrieved, updated, and transitioned through the approved service rules and quota guards.
- `AC-RES-07`: ResearchOps dashboard metrics match the approved canonical definitions and respect tenant/scope boundaries.
- ResearchOps dashboard, faculty, student, project list, and project workspace routes work end-to-end for authorized roles.
- Existing `AC-RES-03` through `AC-RES-06` workflows continue to pass regression tests.
- OpenAPI and generated TypeScript are synchronized with no schema warnings.
- PostgreSQL 16 FORCE RLS, security, privacy, concurrency, accessibility, and full CI gates pass.
- No unresolved critical security, tenant-isolation, or data-integrity finding remains.
- Product Owner formally accepts Phase 5 closure.

---

## 9. Approval and remaining gates

The Product Owner approved PO-M57-01 through PO-M57-05 on 2026-12-12. These decisions close the four M5.7 planning questions and are binding implementation constraints.

**Remaining gate:** An independent architecture/security review must assess the approved plan, especially dashboard formula mapping, student PII allowlists and authorization, PostgreSQL RLS/scope behavior, project lifecycle/quota enforcement, and the read-only LabOps contract boundary. Resolve all findings before implementation begins.

Approval authorizes planning/documentation updates and independent review only. It does not authorize M5.7 implementation, PR merge, Phase 6 IndustryOps, or any deployment.
