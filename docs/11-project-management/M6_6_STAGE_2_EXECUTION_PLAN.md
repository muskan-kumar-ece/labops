# M6.6 Stage 2 — Sponsored Projects & Collaboration Outcomes Execution Plan

- **Status:** **Executed & Merged on `main`** — Documentation reconciled on [PR #24](https://github.com/muskan-kumar-ece/labops/pull/24), followed by Stage 2A (`PR #25`), Stage 2B (`PR #26`), Stage 2C (`PR #28`), M6.7 (`PR #29`), and M6.8 closure verification (`M6_8_PHASE_6_CLOSURE_REPORT.md`).
- **Verified `main` Baseline:** `f3c8b5fa4593eb0a65efd12dda9bc41a0c09daa5` (post-merge CI Run [`50656859895`](https://github.com/muskan-kumar-ece/labops/actions/runs/50656859895) `4/4` green)
- **Stage 1:** Merged via [PR #23](https://github.com/muskan-kumar-ece/labops/pull/23), merge commit `cfc71e2770665908d55be3560fbb0d964ff710ef`; post-merge CI run [`50342961850`](https://github.com/muskan-kumar-ece/labops/actions/runs/50342961850) completed successfully (4/4 jobs).
- **Governance:** M6-PO-05 and M6-PO-10-A1–F3 are approved. All M6.6 Stage 1–2C deliverables are merged; pending governance gates (`GOV-003`, `GOV-004`, `GOV-006`, `GOV-015`, `GOV-024`) remain preserved fail-closed.

---

## 1. Delivery state and boundaries

| Work package | Scope | State |
|---|---|---|
| M6.6 Stage 1 | SponsoredProject hybrid organizational scope, deterministic historical backfill, dedicated SOW upload/confirm/download security, shared-download authorization, fail-closed authorizer behavior, malware-scan lifecycle | **Merged and CI green** (`PR #23`, `cfc71e27`) |
| Stage 2A | SponsoredProject domain services and APIs, bounded ResearchOps delegation, quota/transaction integration, lifecycle, financial amendments, idempotency and outbox | **Merged and CI green** (`PR #25`, `5c934996`) |
| Stage 2B | CollaborationOutcome org-scope migration (`0006_collaboration_outcome_org_scope`), deterministic backfill, services/APIs, strict linked-record scope consistency, audited optimistic updates | **Merged and CI green** (`PR #26`, `65581364`) |
| Stage 2C | Sponsored Projects and Outcomes frontend workspaces, API integration, end-to-end and accessibility verification | **Merged and CI green** (`PR #28`, `198a7711`) |
| M6.7 | IndustryOps analytics/dashboard work | **Merged and CI green** (`PR #29`, `f3c8b5fa`) |
| Phase 7 | ResearchOps “Sponsored By” indicator | Deferred per M6-PO-10-A6 *(unimplemented; awaits Phase-7 authorization)* |

M6.6 (Stages 1 and 2A/2B/2C) and M6.7 have passed their implementation and CI acceptance gates on `main` (`f3c8b5fa`), audited in [M6_8_PHASE_6_CLOSURE_REPORT.md](./M6_8_PHASE_6_CLOSURE_REPORT.md).

## 2. Stage 2A — SponsoredProject backend

**Objective:** Deliver the approved SponsoredProject lifecycle and cross-module project linkage on top of the Stage 1 database and SOW security foundation.

### API surface

- `GET /api/v1/industryops/sponsored-projects/` — paginated, scope-filtered listing.
- `POST /api/v1/industryops/sponsored-projects/` — create with mandatory `Idempotency-Key`.
- `GET /api/v1/industryops/sponsored-projects/{id}/` — detail.
- `PATCH /api/v1/industryops/sponsored-projects/{id}/` — approved metadata/lifecycle/amendment updates only.
- `GET /api/v1/industryops/research-projects/options/` — paginated selector for eligible existing ResearchProjects.
- Existing Stage 1 SOW routes remain:
  - `POST /api/v1/industryops/sponsored-projects/{id}/sow/upload-url/`
  - `POST /api/v1/industryops/sponsored-projects/{id}/sow/confirm/`
  - `GET /api/v1/industryops/sponsored-projects/{id}/sow/download-url/`

### Required behavior

1. **Authorization:** Every SponsoredProject read/write, selector, financial field and SOW operation requires `industryops.sponsored_projects.manage` plus the approved organization scope. Do not add or modify permission-catalog entries; preserve `GOV-015` disabled.
2. **Bounded ResearchOps delegation:** Add the specifically approved `researchops.services.create_project_for_sponsorship(...)` service contract. The IndustryOps officer must not receive `researchops.projects.create` by virtue of this workflow. Do not write directly to ResearchOps tables from IndustryOps.
3. **Create-or-link XOR:** A request creates a new ResearchProject through the bounded adapter OR links one eligible existing ResearchProject, never both.
4. **Inline project types and quotas:** Support `FACULTY_RESEARCH` (PI required; `max_research_projects` is consumed when `PROPOSED`), `STUDENT_PROJECT` (PI optional; `max_student_projects` is consumed when `PROPOSED`), and `INNOVATION` (required TRL/innovation payload; `DRAFT` only under `GOV-004`). New linked ResearchProjects start only in `DRAFT` or `PROPOSED`; preserve the separate quota keys and existing fail-closed treatment of unresolved numeric limits.
5. **Existing project linking:** Permit `DRAFT`, `PROPOSED`, `UNDER_REVIEW`, `APPROVED`, `IN_PROGRESS`, and `ON_HOLD`; allow `COMPLETED` only when creating a direct historical `COMPLETED` SponsoredProject backfill; always exclude `CANCELLED` and `REJECTED`.
6. **Scope consistency:** The linked ResearchProject scope must exactly equal the SponsoredProject scope. A linked MoU must enclose the SponsoredProject scope. Do not infer organizational ownership from company owner membership or company location.
7. **Company/MoU eligibility:** Reject new create/reassignment to an `INACTIVE` company. New MoU links/reassignments must satisfy the approved same-company, scope and status rules; preserve historical records when linked entities later become inactive/expired.
8. **Lifecycle:** Create as `PROPOSED` by default; allow approved initial `ACTIVE` and direct historical `COMPLETED` creation. Reject initial `CANCELLED`. Transitions: `PROPOSED → ACTIVE | CANCELLED`; `ACTIVE → COMPLETED | CANCELLED`; `COMPLETED` and `CANCELLED` terminal. No DELETE (405).
9. **Independent project lifecycle:** Completing/cancelling sponsorship must not complete, cancel, delete or otherwise mutate its linked ResearchProject.
10. **Financial amendments:** Require positive tax-exclusive integer `sponsorship_amount_paise`. Editable in `PROPOSED`; `ACTIVE` changes require matching `expected_updated_at` and a nonblank `amendment_reason`, recorded in audit history; immutable in terminal states.
11. **Atomicity and quotas:** Keep the approved transaction boundary and lock ordering. Quota failure, ResearchOps creation/link failure, or company/MoU validation failure must roll back the complete operation. Exercise concurrent creation and quota races on real PostgreSQL 16.
12. **Idempotency and outbox:** Mandatory creation `Idempotency-Key` with existing 24-hour replay and 422 payload-mismatch behavior. Emit only the approved transactional outbox events: `industryops.sponsored_project.created`, `.completed`, and `.cancelled`. Payloads must exclude amounts, SOW metadata, B2B contact PII and student PII.

## 3. Stage 2B — CollaborationOutcome backend

**Objective:** Deliver scoped, audited, non-financial collaboration-outcome recording.

### Database and API scope

- Add nullable `campus_id` and `department_id` to `collaboration_outcomes`.
- Add `chk_outcomes_dept_requires_campus`, tenant-aware composite organizational foreign keys and required indexes.
- Backfill only from linked ResearchProject, Publication, Patent, SponsoredProject or MoU records when their scopes agree. Conflicts and unresolvable historical rows remain `(NULL, NULL)`; never infer from company ownership or location. ResearchProject, Publication and Patent organizational scope remains non-null as required by M6-PO-10-B2.
- Preserve FORCE RLS, tenant composite-FK protections and all historical records.
- `GET /api/v1/industryops/outcomes/` — paginated listing (`M6-PO-10-A3` scoped non-financial read RBAC).
- `POST /api/v1/industryops/outcomes/` — create audited outcome (supports optional `Idempotency-Key` per `M6-PO-10-F1-A`).
- `GET /api/v1/industryops/outcomes/{id}/` — detail.
- `PATCH /api/v1/industryops/outcomes/{id}/` — audited metadata updates with `expected_updated_at`.

### Required behavior

1. **Read/write split:** Scoped non-financial reads follow M6-PO-10-A3; writes require `industryops.outcomes.manage` only. Never expose sponsorship amounts in outcome responses.
2. **Strict single-scope consistency:** Every linked ResearchProject, Publication, Patent, SponsoredProject and MoU must satisfy B2-C1. Reject conflicting organizational scopes with 400. An enclosing MoU must contain the outcome scope.
3. **Link eligibility:** Publications and patents must be `VERIFIED`; ResearchProjects cannot be `CANCELLED` or `REJECTED`; company and linked SponsoredProject/MoU relationships must obey approved same-company and lifecycle rules.
4. **Standalone outcomes:** Support company-only `CONSULTANCY`, `LAB_SETUP`, `PROTOTYPE_DELIVERED`, `PLACEMENT_CONVERSION`, and `OTHER` outcomes, including manual aggregate `PLACEMENT_CONVERSION`. Require approved explicit organizational placement for non-TENANT callers.
5. **Privacy and separation:** No student PII, no automatic duplication/synchronization with M6.4 `StudentInternship.converted_to_full_time`, and no outcome attachments in M6.6.
6. **Audit and concurrency:** Log-only lifecycle, audit every mutation, require `expected_updated_at` on updates, return 409 on stale writes, and reject DELETE with 405.
7. **Outbox:** Emit `industryops.outcome.recorded` as telemetry only. No P0 notifications; `recipient_membership_ids` remains empty. Payloads exclude financial amounts, SOW metadata and PII.

## 4. Stage 2C — Frontend and end-to-end integration

Deliver permission-aware workspaces:

- `/industryops/sponsored-projects`
- `/industryops/sponsored-projects/[id]`
- `/industryops/outcomes`
- `/industryops/outcomes/[id]`

Sponsored Projects UI includes paginated listing, company/MoU and org-scope selectors, existing ResearchProject selector, bounded inline creation, lifecycle controls, financial amendment confirmation with stale-update handling, and the existing dedicated SOW workflow.

Outcomes UI includes paginated listing, scoped filters, create/edit forms, approved linked-record selectors, and role-appropriate non-financial views. Do not add student-identifying fields or attachments. Do not implement the ResearchOps “Sponsored By” badge (Phase 7) or M6.7 analytics/dashboard scope.

## 5. Cross-cutting invariants

- Preserve tenant isolation, FORCE RLS, composite foreign keys, transactional outbox and audit conventions.
- Preserve module dependency direction: IndustryOps calls documented ResearchOps services/selectors; no direct cross-module ORM writes or circular imports.
- No new permissions or permission-catalog changes.
- No external company portal or partner login.
- No student PII or roster exposure.
- No M6.4/M6.5 behavior changes.
- No M6.7 analytics work.
- No outcome attachments.
- No P0 M6.6 user notifications.
- No DELETE endpoints.
- Do not change pending governance: `GOV-024` remains `PENDING SPECIALIST REVIEW`; student nomination/onboarding stays blocked until the approved legal eligibility mechanism is established. Preserve `GOV-015` disabled and the existing `GOV-003`/`GOV-004` fail-closed quota boundaries.

## 6. Stage 1 audit observations to disposition

The independent Stage 1 re-audit passed and recommended merge. The following non-blocking observations remain tracked for explicit disposition during Stage 2 planning/implementation; they are not retroactive Stage 1 blockers:

| Finding | Planned disposition |
|---|---|
| `AUD-M66S1-04` — optional idempotency for dedicated SOW operations | Decide whether to add optional replay protection in Stage 2A without changing mandatory sponsored-project creation idempotency. |
| `AUD-M66S1-06` — additional defense-in-depth for rare mixed company/SOW document arrangements | Reassess against Stage 1's existing all-linked-entity authorization checks; add only if a concrete uncovered path is demonstrated. |
| `AUD-M66S1-07` — additional test permutations | Incorporate the relevant permutations into Stage 2A security regression coverage (preserving Stage 1 SOW audit action `industryops.sponsored_project.sow_confirmed` and `documents.file.*` logging). |

## 7. Mandatory verification and merge gates

Each implementation stage is a bounded PR with its own tests and independent audit. At minimum:

- Backend lint/type checks, Django checks, import-linter and OpenAPI validation.
- PostgreSQL 16 migration forward/reverse/re-apply, real `labops_app` RLS checks, composite-FK and tenant-isolation tests.
- RBAC positive/negative matrix, org-scope boundary tests, SOW authorization and malware-scan lifecycle regression tests.
- Transaction rollback, mandatory idempotency replay/mismatch, quota contention and optimistic-lock concurrency tests.
- Frontend Vitest, TypeScript, Next.js build, Playwright and accessibility checks for Stage 2C.
- Full M6.6 acceptance audit across all approved M6-PO-05/M6-PO-10 requirements before closure.

A green CI run on one stage does not waive the gates for later stages. Do not merge a stage with unresolved critical/high security or tenant-isolation findings.

## 8. Authorization boundary

This document records the approved Stage 2 scope and order only. It is **not** implementation authorization. No Stage 2 code, migrations, frontend changes, deployment or production action may begin until the Product Owner explicitly authorizes the relevant implementation stage after the documentation PR has passed independent audit.
