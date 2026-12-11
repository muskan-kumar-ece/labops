# ResearchOps M5.6 — Publications, Patents & Innovation Implementation Plan

**Milestone:** `M5.6` — Publications, Patents & Innovation  
**Phase:** `PHASE-5` — ResearchOps MVP  
**Plan status:** Proposed implementation baseline; implementation has not started  
**Baseline branch:** `main`  
**Baseline commit:** `47e0afdfe0bec495881756d618801a9ca34b06a6` (M5.5 merge)  
**Authoritative scope:** Master PRD §§4.1B, 10.4, 12.3, 18; `RESEARCHOPS_SPECIFICATION.md` §§2.7–2.9, 4.7–4.9; `PHASE_5_READINESS_AND_KICKOFF_PLAN.md`; `ACCEPTANCE_CRITERIA.md` AC-RES-06.

---

## 1. Objective

Complete the P0 ResearchOps capability for institutional publication and patent recordkeeping, institutional verification, innovation TRL updates, and prototype records. Deliver the service layer, REST APIs, authorization, audit evidence, OpenAPI contracts, and automated tests needed to satisfy `AC-RES-06`.

This milestone is not a publication-indexing service, patent-filing portal, legal/IP case-management system, or advanced innovation analytics product. It records institutional information and verification decisions; it does not replace Scopus, Web of Science, Google Scholar, the Indian Patent Office, or WIPO systems.

## 2. Baseline audit — implemented versus missing

The existing schema is already present. M5.6 must reuse it and must not recreate these tables.

| Entity | Existing schema contract | M5.6 gap to close |
|---|---|---|
| `Publication` / `publications` | Campus, department, optional project, title, type, venue, indexing, DOI, year/date, verification status, verifier, creator | Create/list/detail/update services and API; verification decision workflow |
| `PublicationAuthor` / `publication_authors` | Ordered rows; staff membership, student profile, or external author name; unique author order per publication | Atomic author-set creation/replacement, exact-one identity validation, stable ordered read representation |
| `Patent` / `patents` | Filing/application and patent numbers, jurisdiction, dates, prosecution status, verification status, lead inventor, optional project and document file | Create/list/detail/update services and API; verification workflow; safe document association |
| `InnovationProject` / `innovation_projects` | One-to-one project extension, TRL 1–9, incubation stage, problem statement, target sector | Scoped read/update service and API for existing innovation projects |
| `PrototypeRecord` / `prototype_records` | Project, name, version label, description, demo date, status, optional photo file | Create/list/detail/update services and project-nested API |
| `ProjectDocument` / shared `FileRecord` | Project-level document links and shared upload/download authorization | Reuse existing project document pipeline; do not add prototype-specific attachment relations |

### Existing integration facts

- Canonical permissions already exist: `researchops.publications.manage`, `researchops.publications.verify`, `researchops.patents.manage`, `researchops.patents.verify`, and `researchops.innovation.manage`.
- The Faculty Member role has publication/patent manage and innovation manage permissions, but not verification permissions. Research Coordinator and Research Director templates include manage and verify permissions; HOD includes these canonical permissions at department scope.
- Faculty profile aggregation already reads publication and patent data; M5.6 must preserve and test its verified-publication semantics.
- The current ResearchOps URL module contains project members, guides, milestones, documents, and funding routes. It does not yet expose publication, patent, innovation, or prototype endpoints.
- Existing shared document services already recognize patent and prototype resource types. Reuse their tenant, scan-status, scope, and authorization checks rather than creating a parallel file pipeline.

## 3. Scope and work packages

### M5.6-A — Publication records and ordered authors

Deliver:
- Create, list, retrieve, and update publication metadata.
- Accept optional project association only when the project belongs to the active tenant and the caller's campus/department/owned-project scope.
- Accept ordered author entries using exactly one identity source per author: institutional membership, institution-managed student profile, or external author name.
- Validate referenced membership/student profile is tenant-local and eligible for the publication's institutional scope.
- Enforce unique positive `author_order` values and at least one author on creation.
- Replace/reorder author rows atomically; never leave a partially updated publication/author set.
- Keep creator provenance and structured audit diffs. Do not allow clients to write `verification_status`, `verified_by_membership_id`, tenant IDs, or creator IDs.

Verification:
- `SUBMITTED → VERIFIED` or `SUBMITTED → REJECTED` by an authorized verifier.
- Reject verification of a publication by its creator or by a verifier who is one of its internal authors (staff membership). This prevents author self-verification even if the author also holds a coordinator/HOD role.
- Record verifier and decision timestamp only if an existing schema field or established audit convention supports it; do not add a schema field without proving it is required by the source-of-truth contract. The existing model has `verified_by_membership_id`; the audit log must preserve the decision event and actor.
- Do not permit direct client status mutation or re-verification from terminal `VERIFIED` / `REJECTED` states unless the authoritative state contract is explicitly amended.

### M5.6-B — Patent records and verification

Deliver:
- Create, list, retrieve, and update patent institutional records.
- Validate application number, jurisdiction, filing/grant date ordering, optional research-project relation, and lead inventor membership.
- Keep prosecution status (`FILED`, `PUBLISHED`, `EXAMINATION`, `GRANTED`, `ABANDONED`, `REJECTED`) distinct from institutional `verification_status` (`SUBMITTED`, `VERIFIED`, `REJECTED`). A rejected verification decision must not silently rewrite the prosecution status.
- Reuse shared `FileRecord` upload/link authorization for the existing single `document_file_id` field. Require the file to be tenant-owned, ResearchOps-authorized, scan-clean/available, and within the allowed patent resource path.
- Verify via the canonical patent verification permission. Block the creator and lead inventor from verifying their own patent record.
- Audit record changes and verification decisions.

### M5.6-C — Innovation and TRL management

Deliver:
- Read and update the existing one-to-one `InnovationProject` extension only when its parent `ResearchProject.project_type = INNOVATION`.
- Validate `trl_level` as an integer from 1 through 9 and `incubation_stage` against the existing enum.
- Support `problem_statement` and `target_sector` updates with field bounds and structured audit diffs.
- Enforce tenant, campus, department, and owned-project scope through the existing ResearchOps access helpers.
- Preserve the existing project-creation behavior that creates the innovation extension. Do not create orphan extensions or silently create innovation projects through this endpoint.
- Do not invent TRL evidence requirements, mandatory monotonic progression, review boards, or external TRL certification; the current P0 specification defines a bounded TRL value and incubation stage, not those workflows.

### M5.6-D — Prototype records

Deliver:
- Create, list, retrieve, and update prototype records under an authorized `INNOVATION` research project.
- Support the existing fields: `name`, `version_label`, `description`, `demonstration_date`, `status` (`IN_BUILD`, `TESTED`, `DEMONSTRATED`), and optional `photo_file_id`.
- Validate project type and scope; validate any photo against the shared document/file authorization and scan pipeline.
- Record actor and structured audit events for create/update.
- Permit only enum-valid status changes. Do not invent a mandatory status transition graph or version uniqueness rule that is absent from the approved P0 specification.

### M5.6-E — API, contracts and profile integration

Proposed REST surface under the existing `/api/v1/researchops/` prefix:

| Method | Path | Purpose |
|---|---|---|
| GET, POST | `publications/` | Scoped publication list and create |
| GET, PATCH | `publications/{publication_id}/` | Retrieve and update publication metadata/authors |
| POST | `publications/{publication_id}/verification/` | Submit a verification decision |
| GET, POST | `patents/` | Scoped patent list and create |
| GET, PATCH | `patents/{patent_id}/` | Retrieve and update patent metadata |
| POST | `patents/{patent_id}/verification/` | Submit a verification decision |
| GET, PATCH | `projects/{project_id}/innovation/` | Retrieve and update TRL/incubation fields |
| GET, POST | `projects/{project_id}/prototypes/` | List and create project prototypes |
| GET, PATCH | `projects/{project_id}/prototypes/{prototype_id}/` | Retrieve and update a prototype |

The route shapes above are the M5.6 implementation proposal aligned with the canonical resource paths in the Master PRD and AC-RES-06. Keep response envelopes, pagination, error codes, idempotency, tenant-bound view conventions, and OpenAPI documentation consistent with existing ResearchOps M5.3–M5.5 APIs.

M5.6 may update the existing faculty profile aggregation to expose verified publication and patent summaries if the baseline audit shows a gap. It must not implement the ResearchOps dashboard endpoint or advanced dashboard analytics; those remain M5.7 / Phase 8 scope as specified by the roadmap.

## 4. Authorization matrix

Use only the already-seeded canonical permissions. No new permissions and no GOV-015 proposed permissions are needed.

| Operation | Required permission | Additional rule |
|---|---|---|
| List/retrieve publications | Existing scoped ResearchOps read contract; where no dedicated view permission exists, follow the established module read permission convention and fail closed | Scope-filter before lookup; cross-tenant/out-of-scope IDs return non-disclosing 404 |
| Create/update publication and authors | `researchops.publications.manage` | Active membership, writable subscription, scope, project and author validation |
| Verify/reject publication | `researchops.publications.verify` | Cannot verify own record or a publication authored by the verifier |
| List/retrieve patents | Existing scoped ResearchOps read contract; fail closed if caller lacks the established read permission | Scope-filter before lookup |
| Create/update patent | `researchops.patents.manage` | Active membership, writable subscription, scope and file checks |
| Verify/reject patent | `researchops.patents.verify` | Cannot verify own record or patent where caller is lead inventor |
| Read/update TRL and innovation extension | `researchops.innovation.manage` for writes; existing scoped project read permission for reads | Parent must be an INNOVATION project |
| Create/update prototypes | `researchops.innovation.manage` | Parent must be an INNOVATION project; project scope and file checks |

**Permission audit prerequisite:** confirm the exact view permission policy against `ScopeResolver`, `require_tenant_permissions`, and existing view classes before implementing list/detail routes. Do not add `.view` permission codes: proposed GOV-015 permissions remain disabled. A read route must use an already-approved canonical permission or remain unavailable until Product/Security resolves the policy.

## 5. Domain invariants and data integrity

1. All operations require matching active `tenant_context()`; all querysets are tenant-scoped and then filtered through `ScopeResolver`.
2. Campus and department must be active and consistent. Optional project references must belong to the same tenant and allowed scope.
3. All writes require an active membership and writable subscription, following current access/service conventions.
4. Client input cannot set tenant, creator, verifier, verification state, or audit provenance fields.
5. Publication author rows are validated as exactly one of membership/student/external name; unique positive order is guaranteed by the existing unique/check constraints. The baseline DB check currently prevents both internal IDs at once and requires some identity, but does not itself make external name mutually exclusive with an internal ID. Confirm whether existing rows violate exact-one semantics; if so, add a safe, reversible DB constraint migration only after an explicit data audit. Do not rely solely on serializer validation if the source contract requires a DB invariant.
6. Publication and patent verification are state transitions, not ordinary metadata updates. Use atomic locking/conditional update to prevent concurrent decisions from overwriting one another.
7. No self-verification: publication creator and any internal staff author cannot verify; patent creator and lead inventor cannot verify.
8. Patent prosecution status is independent from institutional verification status.
9. TRL is always 1–9; only `INNOVATION` projects may have the innovation extension/prototypes.
10. Prototype file references must resolve to the same tenant and pass the existing shared document authorization and malware-scan readiness checks.
11. No P1 schema changes: `PSC-04` patent co-inventor table and `PSC-05` prototype test logs/prototype-specific multi-attachments remain deferred.
12. Preserve all existing append-only ledger and project status history behavior from M5.5 and earlier milestones.

## 6. Audit and event behavior

- Emit structured tenant audit events for publication create/update, author-set changes, publication verification/rejection, patent create/update, patent verification/rejection, TRL/incubation updates, and prototype create/update.
- Use the canonical dot-delimited ResearchOps event naming convention established in M5.4–M5.5. Confirm exact names against existing audit constants before coding; document them in the implementation report.
- Audit events must include tenant/resource identifiers, actor membership, and safe before/after diffs. Never log unnecessary student PII, file secrets, presigned URLs, or sensitive document content.
- Do not introduce notifications unless a notification trigger is specified by the P0 source contract. No email/outbox workflow is required for these records in this milestone.

## 7. Test and verification plan

### Unit/service tests
- Publication creation, validation, author ordering, exact-one author identity, author replacement atomicity, optional project association, pagination/filtering, update concurrency, audit emission.
- Publication verification success, rejected decision, creator self-verification denied, internal-author self-verification denied, unauthorized role denied, terminal/repeated decision denied, concurrent competing decisions serialized.
- Patent creation/update/list/detail, date validation, status-vs-verification separation, lead-inventor self-verification denial, creator self-verification denial, document tenant/scope/scan rejection.
- Innovation project read/update, TRL boundaries (0, 1, 9, 10), non-INNOVATION project rejection, cross-tenant/out-of-scope project rejection.
- Prototype create/update/list/detail, enum validation, wrong-project type rejection, photo file authorization, audit emission.
- Faculty profile verified-publication/patent aggregation regression tests.
- Serializer rejects unknown/read-only fields and unsupported query parameters consistently with current API conventions.

### Real PostgreSQL 16 / RLS tests
- Run as non-superuser `labops_app` with tenant context.
- Cross-tenant publication, author, patent, innovation, prototype, project and FileRecord access returns non-disclosing 404/permission failure.
- Department/campus/OWNED_ONLY scope matrix across faculty, HOD, Research Coordinator and Research Director.
- Unique `(tenant_id, publication_id, author_order)` and author-order check constraints.
- Author identity integrity; include legacy-row audit before any constraint migration.
- Concurrent verification requests cannot produce conflicting final decisions.
- Concurrent author replacement and publication update cannot leave orphan/partial rows.
- Migration upgrade, populated-database rollback, and re-apply if a schema delta is required.
- Verify existing FORCE RLS, composite FKs, and shared file scan/authorization rules remain intact.

### CI gates
- Ruff, mypy, import-linter, Bandit, dependency audit, migration DAG checks.
- OpenAPI schema generation and validation; generated frontend TypeScript API contracts in sync.
- Backend unit + PostgreSQL 16 suites; ResearchOps branch coverage remains at least 85%.
- Frontend formatting/lint/typecheck/Vitest/Next production build remain green even though M5.7 UI journeys are deferred.
- Gitleaks and full existing CI pipeline, including Redis and Phase 0–3 Playwright smoke/accessibility.
- No CI bypasses, skipped security tests, or weakened coverage thresholds.

## 8. Explicit exclusions and governance boundaries

| Item | M5.6 treatment |
|---|---|
| `PSC-04` multi-inventor patent relation | Deferred P1; retain lead inventor only |
| `PSC-05` structured prototype test logs and prototype-specific multi-attachments | Deferred P1; retain one prototype photo field and parent project documents |
| Publication indexing integration / DOI lookup | Out of scope; metadata recordkeeping only |
| Patent office filing, prosecution actions, legal/IP advice | Out of scope |
| Advanced patent lifecycle tracking | P2 / Wave 3 |
| Grant application workflows | P2 |
| ResearchOps dashboard endpoint and advanced analytics | M5.7 / Phase 8 |
| ResearchOps frontend workspace | M5.7 |
| IndustryOps and cross-module workflows | Later phases |
| Student login/portal or expanded student PII | Prohibited in MVP; preserve ADR-003/GOV-024 |
| New quota behavior or numerical quota values | Prohibited; preserve GOV-003/GOV-004 unresolved decisions |
| Proposed GOV-015 permissions | Remain disabled |
| Production/staging deployment | Not authorized by this plan |

## 9. Delivery sequence and PR boundaries

1. **M5.6.0 — Baseline verification:** re-fetch current `main`; inspect exact model fields, migrations/constraints, route/view/service conventions, permission evaluation, file authorization, faculty aggregates, API schema, and existing tests. Record any drift from this plan before implementation.
2. **M5.6.1 — Publications:** implement publication + ordered author service contracts, serializers, views, routes, OpenAPI and tests.
3. **M5.6.2 — Verification and patents:** implement atomic verification decisions, self-verification rules, patent record APIs, document integration, audit and tests.
4. **M5.6.3 — Innovation and prototypes:** implement TRL extension and prototype services/APIs with shared file authorization and tests.
5. **M5.6.4 — Contract and regression pass:** regenerate/validate OpenAPI and TS types, run full CI, inspect permission catalog and profile aggregate regressions.
6. **Independent review:** review complete diff, migrations, lock ordering, authorization matrix, audit events, test quality and CI evidence. Fix all critical/high findings before requesting merge authorization.

Use a dedicated implementation branch and a single reviewable PR unless a schema change or independent concern warrants a separate PR. Do not merge without explicit Product Owner approval after review. No deployment.

## 10. Acceptance and exit criteria

M5.6 is complete only when all of the following are evidenced:

- `AC-RES-06` passes: publication records with ordered authors, patent records, prototype records and project documents are usable; an authorized Research Coordinator can verify publication/patent records; verified KPI source counts reflect the state; faculty cannot self-verify their own publication.
- Author order uniqueness is enforced by PostgreSQL and invalid author identities are rejected.
- Publication and patent verification permissions and no-self-verification checks are enforced server-side.
- Innovation TRL values remain within 1–9; prototypes are project-scoped and file-safe.
- Tenant RLS, campus/department/OWNED_ONLY scope and subscription write guards pass real PG16 tests.
- Audit evidence is emitted for all material mutations and decisions.
- OpenAPI and TypeScript contracts are current.
- Full CI passes with ResearchOps branch coverage at least 85%.
- No P1/P2 scope, unresolved governance, deployment, or student-privacy boundaries are changed.

**M5.6 exit status:** not started until this plan is accepted and an implementation PR is authorized. This plan itself does not alter application code, database schema, governance status, quotas, infrastructure, or deployment state.
