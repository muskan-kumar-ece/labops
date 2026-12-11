# ResearchOps M5.6 — Publications, Patents & Innovation Implementation Plan

- **Milestone:** `M5.6` — Publications, Patents & Innovation
- **Phase:** `PHASE-5` — ResearchOps MVP
- **Plan status:** Revised baseline incorporating independent audit findings; **implementation blocked pending Product Owner decision sign-off (`PO-M56-01`–`PO-M56-06`)**
- **Baseline branch:** `main`
- **Baseline commit:** `47e0afdfe0bec495881756d618801a9ca34b06a6` (M5.5 merge)
- **Authoritative scope:** Master PRD §§4.1B, 10.4, 12.3, 18; `RESEARCHOPS_SPECIFICATION.md` §§2.7–2.9, 4.7–4.9; `API_SPECIFICATION.md` §§1.2–1.3, 5.2; `DATA_DICTIONARY.md` §§5.10–5.14; `DATABASE_CONSTRAINTS.md` §15; `BUSINESS_LOGIC_SPECIFICATION.md` §3; `NOTIFICATION_SPECIFICATION.md` §3.3; `AUTHENTICATION_AUTHORIZATION.md` §30; `PHASE_5_READINESS_AND_KICKOFF_PLAN.md`; `PHASE_5_M5_0_BASELINE_AUDIT.md`; `ACCEPTANCE_CRITERIA.md` `AC-RES-06`; `EPICS_USER_STORIES.md` `US-RES-05`.

---

## 1. Objective

Complete the P0 ResearchOps capability for institutional publication and patent recordkeeping, institutional verification, innovation TRL updates, and prototype records. Deliver the additive schema/constraint migration (`0006`), pre-existing profile-scoping and document-authorization fixes, domain service layer, REST APIs, canonical RBAC/scope enforcement, audit evidence, OpenAPI/TypeScript contract regeneration, and unit plus real PostgreSQL 16 automated tests needed to satisfy `AC-RES-06` and `US-RES-05`.

This milestone is not a publication-indexing service, patent-filing portal, legal/IP case-management system, or advanced innovation analytics product. It records institutional information and verification decisions; it does not replace Scopus, Web of Science, Google Scholar, the Indian Patent Office, or WIPO systems.

---

## 2. Baseline audit — implemented versus missing

The core tables exist from `0003_researchops_m51_core_tables.py` and `0004_researchops_m51_fks_rls_and_triggers.py` and must not be recreated. However, independent audit against `main` (`47e0afdf`) identified concrete schema omissions, pre-existing service bugs, and contract mismatches that M5.6 must resolve cleanly before and during delivery.

| Entity / Component | Existing baseline contract (`47e0afdf`) | Audit-verified gap or defect to resolve |
|---|---|---|
| `Publication` / `publications` | Inherits `TenantCreatedModel` (`created_at` only; **lacks `updated_at` and `verified_at`**); has `campus_id`, `department_id`, optional `research_project_id`, `title`, `publication_type`, `venue_name`, `indexing`, `doi`, `publication_year`, `published_date`, `verification_status`, `verified_by_membership_id`, `created_by_membership_id`; Tier-3 `FORCE RLS` & composite FKs. | Missing `updated_at` (breaks optimistic concurrency), `verified_at`, `publication_year` DB bounds, optional normalized DOI uniqueness decision (`PO-M56-04`), post-verification mutation lock, and create/list/detail/update/verify services & APIs. |
| `PublicationAuthor` / `publication_authors` | Inherits `TenantBaseModel`; ordered rows (`author_order >= 1`, `is_corresponding`), non-deferrable `uq_pub_authors_order`, `chk_pub_authors_single_internal`, `chk_pub_authors_identity_present`. | DB allows internal ID + non-empty `external_author_name` simultaneously; lacks partial unique indexes preventing duplicate internal `(membership_id)` or `(student_profile_id)` rows on one publication; needs atomic parent-locked delete-and-recreate replacement compatible with non-deferrable `uq_pub_authors_order`. |
| `Patent` / `patents` | Inherits `TenantCreatedModel` (`created_at` only; **lacks `updated_at`, `created_by_membership_id`, `verified_by_membership_id`, and `verified_at`**); nullable `lead_inventor_membership_id`; prosecution `status`, `verification_status`, `document_file_id`; Tier-3 `FORCE RLS` & composite FKs. | **Critical:** Creator self-verification denial and verifier DB provenance cannot work without adding `created_by_membership_id` and `verified_by_membership_id` (`0006`); missing `updated_at`, `verified_at`, and normalized `(tenant_id, jurisdiction, application_number)` uniqueness; create/list/detail/update/verify services & APIs missing. |
| `InnovationProject` / `innovation_projects` | Inherits `TenantCreatedModel` (**lacks `updated_at`**); `1:1` `(tenant_id, research_project_id)`, `trl_level` (`1`–`9`), `incubation_stage`, `problem_statement`, `target_sector`. Auto-created in `create_research_project()`, **but** non-`DRAFT` `INNOVATION` projects are hard-blocked by `GOV-004` (`quota_guards.py`). | Missing `updated_at`, scoped read/update services & API, and `API_SPECIFICATION.md` entry (`PO-M56-02`); must clarify operation on `DRAFT` `INNOVATION` projects under active `GOV-004` quota block (`PO-M56-01`). |
| `PrototypeRecord` / `prototype_records` | Inherits `TenantCreatedModel` (**lacks `updated_at`**); `research_project_id`, `name`, `version_label`, `description`, `demonstration_date`, `status`, optional `photo_file_id`. | Missing `updated_at`; **spec conflict** (`RESEARCHOPS_SPECIFICATION.md §4.8` vs `DATA_DICTIONARY.md §5.14` *"research or innovation projects"*) compounded by `GOV-004` blocking non-`DRAFT` `INNOVATION` projects (`PO-M56-01`); missing list/create/detail/update services & API. |
| `ProjectDocument` / shared `FileRecord` | `authorize_researchops_document_access` and `validate_researchops_file_for_linking` exist in `apps/researchops/services/documents.py` (`RESEARCHOPS`, `upload_status == AVAILABLE`, `scan_status != INFECTED`). | Active bugs: (1) `_PATENT_WRITE_PERMS` includes `researchops.patents.verify`, which `apps/documents/services.py` `MODULE_UPLOAD_PERMISSIONS[RESEARCHOPS]` rejects; (2) unlinked `_INNOVATION_RESOURCE_TYPES` reads lack permission check; (3) `validate_researchops_file_for_linking` lacks `s3_key` resource-type and file-extension allowlist checks. |
| URLs, OpenAPI Enums & Profile Aggregates | Only M5.3–M5.5 sub-resource routes exist in `urls.py`; `/projects/`, `/projects/{id}/`, `/faculty-profiles/`, `/student-profiles/` remain unwired. `get_faculty_profile()` exists in `profiles.py`. | **Scope bug in `profiles.py:688-723`:** `pub_agg` and `patent_agg` query `Publication`/`Patent` tenant-wide without `ScopeResolver`. All 5 M5.6 enums are missing from `SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]`. |

### Existing integration facts

- Canonical permissions already exist and are seeded in `backend/apps/permissions/catalog.py`: `researchops.publications.manage`, `researchops.publications.verify`, `researchops.patents.manage`, `researchops.patents.verify`, and `researchops.innovation.manage`.
- Role template realities in `catalog.py`: `faculty_member` has `default_scope = ScopeLevel.DEPARTMENT` (not `OWNED_ONLY`) and holds `.manage` permissions without `.verify`. `department_head` (`DEPARTMENT`), `research_coordinator` (`DEPARTMENT`), and `research_director` (`TENANT`) hold both `.manage` and `.verify`. Self-verification checks must inspect ownership/authorship explicitly rather than relying on role or scope assumptions.
- `ScopeResolver.filter_queryset()` / `allows_object()` default to `owner_fields=("created_by_membership_id",)` — every `Patent` and `Publication` scope call must pass explicit owner/participant attributes.
- Shared `confirm_upload()` sets `scan_status = SKIPPED` and `upload_status = AVAILABLE` when `MALWARE_SCAN_ENABLED=False` (dev/CI default) and `CLEAN` + `AVAILABLE` when AV scanning succeeds. Linking logic must require `upload_status == AVAILABLE` and `scan_status != INFECTED` rather than requiring `CLEAN` exclusively.
- `GOV-004` (`quota_guards.py`) currently blocks creating or transitioning any non-`DRAFT` `INNOVATION` project with `403 GOVERNANCE_POLICY_PENDING`. M5.6 must not alter or bypass `GOV-004`.

### 2.1 Additive Schema Migration (`0006`) and Migration Verification Scope

Preserve migrations `0001`–`0005` untouched. Add one reversible migration (`0006_researchops_m56_schema_and_constraints`) approved alongside M5.6.1:

| Table | Planned schema / constraint addition | Rationale & rollback safety |
|---|---|---|
| `patents` | Add `created_by_membership_id` (`UUID`, `NULL` at DB level for existing rows, mandatory `actor_membership_id` on all M5.6 writes) with composite FK `fk_patents_created_by` `(tenant_id, created_by_membership_id) -> memberships(tenant_id, id)` `ON DELETE RESTRICT`; add `verified_by_membership_id` (`UUID`, `NULL`) with composite FK `fk_patents_verified_by` `ON DELETE SET NULL`; add `verified_at` (`TIMESTAMPTZ`, `NULL`); add normalized functional unique index `uq_patents_tenant_jur_app_num` on `(tenant_id, UPPER(BTRIM(jurisdiction)), UPPER(BTRIM(application_number)))` *(confirm exact deduplication rule in `PO-M56-04`)*. | Required for `US-RES-05` creator self-verification blocking, verifier provenance, and `ScopeResolver` parity with `publications`. Nullable columns keep forward/reverse migrations safe on populated rows. |
| `publications` | Add `verified_at` (`TIMESTAMPTZ`, `NULL`); add `chk_publications_year_bounds` (`publication_year BETWEEN 1900 AND 2100`); optionally add partial unique functional index `uq_publications_tenant_doi_lower` on `(tenant_id, LOWER(BTRIM(doi))) WHERE BTRIM(doi) <> ''` *(only if approved under `PO-M56-04`)*. | Records exact decision timestamp alongside `verified_by_membership_id` and blocks invalid years (`< 1900` or `> 2100`). |
| `publication_authors` | Add `chk_pub_authors_exact_one_identity`: strict XOR requiring `(membership_id IS NOT NULL AND student_profile_id IS NULL AND external_author_name = '') OR (membership_id IS NULL AND student_profile_id IS NOT NULL AND external_author_name = '') OR (membership_id IS NULL AND student_profile_id IS NULL AND BTRIM(external_author_name) <> '')`. Add partial unique indexes `uq_pub_authors_member` `(tenant_id, publication_id, membership_id) WHERE membership_id IS NOT NULL` and `uq_pub_authors_student` `(tenant_id, publication_id, student_profile_id) WHERE student_profile_id IS NOT NULL`. | Closes existing DB gaps allowing internal + external name coexistence and duplicate internal authors at different `author_order`s. Preceded by a legacy-row audit before constraint application. |
| `publications`, `patents`, `innovation_projects`, `prototype_records` | Upgrade all four models from `TenantCreatedModel` to `TenantScopedModel`, adding `updated_at` (`TIMESTAMPTZ`, NOT NULL, migration `now()` backfill default removed cleanly afterward or Django `auto_now=True` semantics). | Enables M5.2/M5.4-consistent `expected_updated_at` optimistic concurrency across all `PATCH` endpoints without custom per-model workarounds. |

**Migration verification rules:**
- Confirm legacy/seed rows satisfy new constraints before applying `0006`.
- Test forward (`0005 -> 0006`), populated-DB rollback (`0006 -> 0005`), and re-apply (`0005 -> 0006`) on real PostgreSQL 16 under `labops_app` (`FORCE RLS` active), followed by `python manage.py makemigrations --check --dry-run`.
- Preserve `uq_publications_tenant_id_id` and `uq_patents_tenant_id_id` intact so future IndustryOps `collaboration_outcomes` composite `RESTRICT` FKs (`DATABASE_CONSTRAINTS.md §15`) remain unbroken.

---

## 3. Scope and work packages

### M5.6-A — Publication records and ordered authors

Deliver:
- Create, list, retrieve, and update publication metadata (`title`, `publication_type`, `venue_name`, `indexing`, `doi`, `publication_year` `1900..2100`, `published_date`, optional `research_project_id`).
- Validate `campus_id` and `department_id` via `require_active_department()` and caller scope (`assert_campus_department_scope`). Accept optional `research_project_id` only when the project belongs to the active tenant, passes `get_project_for_scope`, and is not `CANCELLED` or `REJECTED` (linking to `COMPLETED` projects is permitted).
- Accept ordered author entries (`>= 1` author required on creation) with strictly one identity source per row (`membership_id` OR `student_profile_id` OR `external_author_name`), positive unique `author_order`, and no duplicate internal `membership_id` or `student_profile_id` within the same publication.
- Validate internal `membership_id` via `require_active_membership()` (active membership and active user) and `student_profile_id` via `require_student_profile()` (confirming alumni/withdrawn co-author eligibility under `PO-M56-05`). Serialize student author entries using minimized attribution fields only (`display_name`/`full_name`, `roll_number`, `program`; never `email`, `phone`, or auth fields, matching `ProjectMemberSerializer` and `GOV-024`).
- Perform atomic author-set replacement safely around PostgreSQL's non-deferrable `uq_pub_authors_order`: acquire `SELECT ... FOR UPDATE` on parent `Publication`, delete prior `PublicationAuthor` rows, and `bulk_create()` the validated author list inside `@transaction.atomic()`.
- Support `expected_updated_at` optimistic concurrency (`assert_expected_updated_at` -> `409 CONFLICT`) on `PATCH`, and reject client-supplied `tenant_id`, `verification_status`, `verified_by_membership_id`, `verified_at`, or `created_by_membership_id` (`_reject_unexpected_fields`).

Verification (`POST publications/{publication_id}/verify/`):
- Lock `Publication` `FOR UPDATE`; allow transition only from `SUBMITTED -> VERIFIED` or `SUBMITTED -> REJECTED` by a caller with `researchops.publications.verify` inside scope.
- Reject self-verification (`403 PERMISSION_DENIED`) when caller membership equals `created_by_membership_id` OR appears in `PublicationAuthor.membership_id`.
- Record `verified_by_membership_id` and `verified_at = timezone.now()`, and emit structured `AuditLog` diff inside the same `@transaction.atomic()` block.
- **Post-verification & rejected-record mutation rule:** Once `verification_status == VERIFIED`, reject metadata or author-set mutations via `PATCH` with `409 INVALID_STATE_TRANSITION` (`InvalidStateTransitionError`) so verified KPI counts (`AC-RES-06`, `AC-RES-07`) remain tamper-proof. Re-verification from `VERIFIED` returns `409`. Handling of `REJECTED` records (immutable terminal state vs author edit & `REJECTED -> SUBMITTED` resubmission) is gated on **`PO-M56-03`**.

### M5.6-B — Patent records and verification

Deliver:
- Create, list, retrieve, and update patent institutional records (`campus_id`, `department_id`, optional `research_project_id`, `title`, `application_number`, `patent_number`, `jurisdiction`, `filing_date`, `grant_date`, prosecution `status`, optional `lead_inventor_membership_id`, optional `document_file_id`).
- Populate `created_by_membership_id` server-side from `actor_membership_id` on create; validate non-blank trimmed `application_number` and `jurisdiction`, `grant_date >= filing_date`, active `lead_inventor_membership_id` (when provided), normalized `(jurisdiction, application_number)` uniqueness (`PO-M56-04`), and optional non-`CANCELLED`/`REJECTED` `research_project_id` scope.
- Support `expected_updated_at` optimistic concurrency (`409 CONFLICT`) under row lock on `PATCH`.
- Validate `document_file_id` via `validate_researchops_file_for_linking(..., lock_for_update=True, check_unlinked_ownership=True, ensure_unattached=...)`: enforce tenant ownership, `DocumentModule.RESEARCHOPS`, `upload_status == AVAILABLE`, `scan_status != INFECTED` (accepting `CLEAN` or `SKIPPED`), `_extract_s3_resource_type` in `_PATENT_RESOURCE_TYPES`, and patent document extension allowlist (`.pdf`, `.docx` via `ALLOWED_FILE_POLICIES`). On `PATCH`, allow keeping the same `document_file_id` without false `DuplicateResourceError` and allow replacing/clearing cleanly while locking newly attached `FileRecord` rows `FOR UPDATE`.
- Keep prosecution `status` (`FILED`, `PUBLISHED`, `EXAMINATION`, `GRANTED`, `ABANDONED`, `REJECTED`) independent of `verification_status` (`SUBMITTED`, `VERIFIED`, `REJECTED`).
- Lock bibliographic/document `PATCH` edits once `verification_status == VERIFIED` (`409 INVALID_STATE_TRANSITION`). Post-verification prosecution updates (`status`/`grant_date`/`patent_number`) and `REJECTED` resubmission behavior are gated on **`PO-M56-03`**.

Verification (`POST patents/{patent_id}/verify/`):
- Lock `Patent` `FOR UPDATE`; transition only `SUBMITTED -> VERIFIED | REJECTED` with `researchops.patents.verify` inside scope.
- Block self-verification (`403 PERMISSION_DENIED`) if caller membership equals `created_by_membership_id` OR `lead_inventor_membership_id`.
- Populate `verified_by_membership_id` and `verified_at`, preserve prosecution `status`, and emit `AuditLog`.

### M5.6-C — Innovation and TRL management

Deliver:
- Read and update the existing `1:1` `InnovationProject` extension for a parent `ResearchProject` (`project_type == INNOVATION`) via `GET, PATCH projects/{project_id}/innovation/` *(subject to API specification sign-off under `PO-M56-02`)*.
- Enforce parent-first lock order (`get_project_for_scope(..., lock_for_update=True)` -> `InnovationProject` `FOR UPDATE`) and `expected_updated_at` (`409 CONFLICT`). Reject updates when parent project is `CANCELLED` or `REJECTED` (`409 INVALID_STATE_TRANSITION`) or `project_type != INNOVATION` (`400 VALIDATION_ERROR`). If a legacy `INNOVATION` project lacks an `InnovationProject` row, fail closed (`404 RESOURCE_NOT_FOUND`) — do not silently create orphan extensions.
- Validate `trl_level` (`1..9` strict non-bool int), `incubation_stage` (`IncubationStage`), `problem_statement`, and `target_sector` (`max_length=100`), emitting structured audit diffs.
- Preserve `GOV-004` untouched (`INNOVATION` project creation remains restricted to `DRAFT` until PO resolves `INNOVATION` quota rules). Do not invent TRL evidence workflows, monotonic locks, or review boards.

### M5.6-D — Prototype records

Deliver:
- Create, list, retrieve, and update prototype records under an authorized parent project via `GET, POST projects/{project_id}/prototypes/` and `GET, PATCH projects/{project_id}/prototypes/{prototype_id}/` *(confirming eligible project types `PO-M56-01` and `{prototype_id}` path alignment `PO-M56-02`)*.
- Acquire parent-first lock (`ResearchProject` `FOR UPDATE` -> `PrototypeRecord` `FOR UPDATE` -> optional `FileRecord` `FOR UPDATE`), block mutations on `CANCELLED`/`REJECTED` parent projects (`409`), and support `expected_updated_at` (`409 CONFLICT`) on `PATCH`.
- Validate `name` (`1..160`), `version_label` (`1..32`), `description`, `demonstration_date`, and `status` (`PrototypeStatus`: `IN_BUILD`, `TESTED`, `DEMONSTRATED`), without inventing an unapproved state transition graph or version uniqueness rule.
- Validate optional `photo_file_id` using `validate_researchops_file_for_linking(..., lock_for_update=True, check_unlinked_ownership=True, ensure_unattached=...)` enforcing `RESEARCHOPS`, `AVAILABLE`, `scan_status != INFECTED`, `_extract_s3_resource_type` in `_INNOVATION_RESOURCE_TYPES`, and image extension allowlist (`.png`, `.jpg`, `.jpeg`, `.webp`).
- Fix `authorize_researchops_document_access` in `apps/researchops/services/documents.py` to: (a) enforce read permissions on unlinked `_INNOVATION_RESOURCE_TYPES` uploads (`("researchops.projects.view", *_INNOVATION_WRITE_PERMS)`), and (b) align `_PATENT_WRITE_PERMS` (`("researchops.patents.manage",)`) with `MODULE_UPLOAD_PERMISSIONS[DocumentModule.RESEARCHOPS]`.

### M5.6-E — API, contracts and profile integration

Planned REST surface under `/api/v1/researchops/` (aligned with `API_SPECIFICATION.md §5.2`):

| Method | Path | Purpose & alignment note |
|---|---|---|
| `GET`, `POST` | `publications/` | Scoped, paginated publication list (`LabOpsPagination`) and create (`Idempotency-Key` optional on `POST`) |
| `GET`, `PATCH` | `publications/{publication_id}/` | Retrieve and update publication metadata/authors (`expected_updated_at` supported; locked once `VERIFIED`) |
| `POST` | `publications/{publication_id}/verify/` | Submit verification decision (`VERIFIED` / `REJECTED`; canonical `/verify/` path per `API_SPECIFICATION.md §5.2`; `Idempotency-Key` optional) |
| `GET`, `POST` | `patents/` | Scoped, paginated patent list and create (`Idempotency-Key` optional on `POST`) |
| `GET`, `PATCH` | `patents/{patent_id}/` | Retrieve and update patent metadata (`expected_updated_at` supported; locked per `PO-M56-03`) |
| `POST` | `patents/{patent_id}/verify/` | Submit verification decision (`VERIFIED` / `REJECTED`; canonical `/verify/` path per `API_SPECIFICATION.md §5.2`; `Idempotency-Key` optional) |
| `GET`, `PATCH` | `projects/{project_id}/innovation/` | Retrieve and update `1:1` TRL/incubation fields (**Requires `PO-M56-02` sign-off + sync to `API_SPECIFICATION.md §5.2`**) |
| `GET`, `POST` | `projects/{project_id}/prototypes/` | List (paginated) and create project prototypes (`Idempotency-Key` optional on `POST`) |
| `GET`, `PATCH` | `projects/{project_id}/prototypes/{prototype_id}/` | Retrieve and update a prototype (**Sync `{prototype_id}` route shape into `API_SPECIFICATION.md §5.2`**) |

API conventions & fixes required in M5.6-E:
- **Zero `DELETE` / `PUT` endpoints** (`405 Method Not Allowed`), preserving historical institutional outputs and future `collaboration_outcomes` composite `RESTRICT` FKs.
- **Unwired M5.2 routes note:** `/projects/`, `/projects/{id}/`, `/faculty-profiles/`, and `/student-profiles/` remain deferred from `urls.py` until M5.7 (or separate explicit exposure authorization); nested `projects/{project_id}/...` routes operate cleanly on `ResearchProject` records created by M5.2 services just like M5.3–M5.5.
- **Pagination, Query & Input Strictness:** Use `LabOpsPagination` (`page_size=25`, `max_page_size=100`); enforce `_assert_supported_query_params` (`400 VALIDATION_ERROR` on unknown filters) for allowlisted filters (`campus_id`, `department_id`, `research_project_id`, `publication_type`, `verification_status`, `publication_year`, `search`, `status`, `jurisdiction`, `page`, `page_size`) and deterministic orderings; enforce `_reject_unexpected_fields` across all request serializers; support optional `Idempotency-Key` (`execute_idempotent_operation` / `422 IDEMPOTENCY_KEY_MISMATCH`) on all `POST` endpoints.
- **OpenAPI Enum Registration:** Register `PublicationTypeEnum`, `VerificationStatusEnum`, `PatentStatusEnum`, `IncubationStageEnum`, and `PrototypeStatusEnum` in `SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]` (`backend/config/settings/base.py`) before regenerating `backend/schema/openapi-v1.yaml` and `frontend/lib/api/generated/v1.ts`.
- **Faculty Profile Aggregation Scope Fix (`apps/researchops/services/profiles.py:688-723`):** Apply caller `ScopeResolver` to `pub_agg` (`Publication`) and `patent_agg` (`Patent`) inside `get_faculty_profile()` (matching `filter_projects_by_scope` on line 646) so `DEPARTMENT`/`CAMPUS`/`OWNED_ONLY` callers never receive tenant-wide counts. Add dedicated regression tests.

---

## 4. Authorization matrix

Use only the already-seeded canonical permissions (`backend/apps/permissions/catalog.py`). Zero new permissions and zero `GOV-015` proposed `.view` permissions are permitted. All views enforce `TenantBoundAPIView` + `SubscriptionActiveWriteRequired` (permitting `SAFE_METHODS` `GET` reads during `GRACE_PERIOD` / `EXPIRED_RESTRICTED` per `GOV-005`, blocking operational writes).

| Operation | Canonical permission tuple (`any-of`) | Scope & domain rule |
|---|---|---|
| List / retrieve publications | `("researchops.projects.view", "researchops.publications.manage", "researchops.publications.verify")` | List filters queryset via `ScopeResolver` (`200`). Detail/write returns `404 RESOURCE_NOT_FOUND` across tenants and `403 PERMISSION_DENIED` same-tenant out-of-scope (`OWNED_ONLY` checks `created_by_membership_id`, internal `PublicationAuthor.membership_id`, or active linked project participation). |
| Create / update publication & authors | `("researchops.publications.manage",)` | Active membership, writable subscription, campus/dept scope, non-cancelled optional project scope, exact-one authors, locked once `VERIFIED`. |
| Verify / reject publication | `("researchops.publications.verify",)` | `SUBMITTED` only (`409` otherwise); blocks creator and any internal staff `PublicationAuthor` (`403 PERMISSION_DENIED`). |
| List / retrieve patents | `("researchops.projects.view", "researchops.patents.manage", "researchops.patents.verify")` | List filters queryset via `ScopeResolver` (`200`). Detail/write returns `404` across tenants and `403` same-tenant out-of-scope (`OWNED_ONLY` checks explicit `created_by_membership_id`, `lead_inventor_membership_id`, or active linked project participation). |
| Create / update patent | `("researchops.patents.manage",)` | Active membership, writable subscription, campus/dept scope, non-cancelled optional project scope, patent resource-path/extension file checks, `VERIFIED`/`REJECTED` rules per `PO-M56-03`. |
| Verify / reject patent | `("researchops.patents.verify",)` | `SUBMITTED` only (`409` otherwise); blocks `created_by_membership_id` and `lead_inventor_membership_id` (`403 PERMISSION_DENIED`). |
| Read innovation extension / prototypes | `("researchops.projects.view", "researchops.innovation.manage")` | Enforced through `get_project_for_scope()` (`404` across tenants, `403` same-tenant out-of-scope). |
| Update TRL / innovation extension | `("researchops.innovation.manage",)` | Active membership, writable subscription, parent project `INNOVATION` & non-`CANCELLED`/`REJECTED`. |
| Create / update prototypes | `("researchops.innovation.manage",)` | Active membership, writable subscription, parent project eligible (`PO-M56-01`) & non-`CANCELLED`/`REJECTED`, image resource-path/extension file checks. |

---

## 5. Domain invariants, concurrency and data integrity

1. **Tenant & Scope Fail-Closed Guards:** All services open with `require_matching_tenant(tenant_id)` and use `.for_tenant(...)`; all list queries filter via `ScopeResolver`, and object lookups return `404` across tenants and `403` same-tenant out-of-scope (`access.py` parity).
2. **Active Campus/Department & Membership:** Target campus/department validated via `require_active_department()`; actor, lead inventor, and staff authors validated via `require_active_membership()`; student co-authors validated via `require_student_profile()` (`PO-M56-05`).
3. **Immutable Client Provenance:** Client input cannot set `tenant_id`, `created_by_membership_id`, `verified_by_membership_id`, `verified_at`, `verification_status` (except `decision` in `/verify/`), or audit fields.
4. **Author Set Atomicity & DB XOR:** Publication authors satisfy `chk_pub_authors_exact_one_identity`, `uq_pub_authors_order`, `uq_pub_authors_member`, and `uq_pub_authors_student`; replacements lock parent `Publication` `FOR UPDATE`, delete prior rows, and `bulk_create()` inside `@transaction.atomic()`.
5. **Deterministic Parent-First Lock Order:** Across all operations locking multiple rows, lock strictly in order:
   1. `pg_advisory_xact_lock` on HTTP `Idempotency-Key` (when supplied)
   2. Parent `ResearchProject` `FOR UPDATE` (when project-nested or linked)
   3. Target record (`Publication` / `Patent` / `InnovationProject` / `PrototypeRecord`) `FOR UPDATE`
   4. Newly attached `FileRecord` `FOR UPDATE`
6. **Optimistic Concurrency & Terminal Locks:** All `PATCH` endpoints verify optional `expected_updated_at` (`assert_expected_updated_at` -> `409 CONFLICT`) after row locking; verification endpoints require `verification_status == SUBMITTED` (`409 INVALID_STATE_TRANSITION` otherwise) and lock `VERIFIED` bibliographic/author/document mutations (`409`).
7. **Self-Verification Denial:** Publication creator + internal authors blocked on `publications/{id}/verify/`; patent `created_by_membership_id` + `lead_inventor_membership_id` blocked on `patents/{id}/verify/`.
8. **File Readiness & Extension Separation:** Linked patent and prototype files must satisfy `DocumentModule.RESEARCHOPS`, `upload_status == AVAILABLE`, `scan_status != INFECTED` (`CLEAN` or `SKIPPED`), resource-path match (`_PATENT_RESOURCE_TYPES` vs `_INNOVATION_RESOURCE_TYPES`), extension allowlist (document vs image), `check_unlinked_ownership`, and non-attachment across other entities.
9. **Deferred `P1` Schemas & Immutable History Preserved:** `PSC-04` (`patent_inventors`), `PSC-05` (`prototype_test_logs`, `project_documents.prototype_id`), `project_status_history`, and `funding_transactions` append-only invariants remain untouched.

---

## 6. Audit and event behavior

- **Correction of prior baseline misstatement:** In the current `main` (`47e0afdf`) codebase, M5.1–M5.3 (`profiles.py`, `projects.py`, `teams.py`, `documents.py`) and M5.5 (`funding.py`: `researchops.funding_created`, `researchops.funding_transaction_recorded`) use **underscore-delimited** audit actions, whereas M5.4 (`milestones.py`: `researchops.milestone.created`, etc.) uses **dot-delimited** audit actions aligned with `BUSINESS_LOGIC_SPECIFICATION.md §2.14` and `NOTIFICATION_SPECIFICATION.md §3.3`.
- **Planned M5.6 audit convention (`PO-M56-06`):** Emit structured tenant `AuditService.log_tenant_event()` records inside `@transaction.atomic()` using dot-delimited names aligned with M5.4 and `NOTIFICATION_SPECIFICATION.md §3.3` *(subject to Architecture/PO confirmation vs legacy underscore convention)*:
  - `researchops.publication.created`, `researchops.publication.updated`, `researchops.publication.verified`, `researchops.publication.rejected`
  - `researchops.patent.created`, `researchops.patent.updated`, `researchops.patent.verified`, `researchops.patent.rejected`
  - `researchops.innovation.updated`
  - `researchops.prototype.created`, `researchops.prototype.updated`
- Audit payloads include tenant/resource IDs, actor membership, and safe before/after diffs without student PII (`email`/`phone`), file secrets, or presigned URLs.
- **Notifications (`P1` deferred):** `NOTIFICATION_SPECIFICATION.md §3.3` explicitly marks `researchops.publication.verified`, `researchops.patent.updated`, and `researchops.prototype.updated` as **`P1`**. M5.6 must **not** add outbox notification consumers or email workflows.

---

## 7. Test and verification plan

### Unit/service, serializer & view tests (`tests/test_phase5_m56_unit.py`)
- **Publications & Authors:** Creation, `1900..2100` year validation, ordered author output, strict 3-way author identity XOR, duplicate internal author rejection, atomic replacement/reordering rollback on invalid row, optional non-cancelled project association, minimized student PII serialization (`no email/phone`), `LabOpsPagination`, query-param allowlisting (`400`), `_reject_unexpected_fields`, `Idempotency-Key` replay/`422` mismatch, `expected_updated_at` (`409 CONFLICT`).
- **Verification & Post-Verification Locks:** `SUBMITTED -> VERIFIED | REJECTED`, `verified_by_membership_id` + `verified_at` population, creator & internal-author self-verification denied (`403`), unauthorized/department-head self-verification boundaries, terminal re-verification denied (`409`), post-`VERIFIED` `PATCH` blocked (`409`), `PO-M56-03` `REJECTED` behavior, `AuditService` event assertions.
- **Patents:** Create/list/detail/update, `created_by_membership_id` population, `grant_date >= filing_date`, normalized `(jurisdiction, application_number)` duplicate rejection (`409`), prosecution `status` vs `verification_status` isolation, creator & `lead_inventor_membership_id` self-verification denied (`403`), document `s3_key` resource-path/extension rejection (`400`/`415`), `AVAILABLE` with `SKIPPED` vs `QUARANTINED`/`INFECTED` (`403 DOCUMENT_QUARANTINED`), unchanged-file `PATCH` idempotency & clearing.
- **Innovation & Prototypes:** `TRL` bounds (`0`, `1`, `9`, `10`), `IncubationStage` & `PrototypeStatus` enums, missing `1:1` `InnovationProject` fail-closed `404`, parent `CANCELLED`/`REJECTED` project rejection (`409`), `PrototypeRecord` project-type validation (`PO-M56-01`), photo `s3_key`/image-extension checks, unlinked `_INNOVATION_RESOURCE_TYPES` & `_PATENT_WRITE_PERMS` document authorization fixes (`documents.py`).
- **Profile Aggregation & Permissions:** Scoped `get_faculty_profile()` regression tests (`TENANT`, `CAMPUS`, `DEPARTMENT`, `OWNED_ONLY`) verifying `pub_agg` & `patent_agg` do not leak out-of-scope counts; `SubscriptionActiveWriteRequired` (`SAFE_METHODS` allowed, writes `403 SUBSCRIPTION_EXPIRED` in `GRACE_PERIOD`); `GOV-015` disabled assertions.

### Real PostgreSQL 16 / RLS tests (`tests/test_phase5_m56_postgres.py`)
- Executed as non-superuser `labops_app` inside explicit `tenant_context()`.
- Cross-tenant `404` vs same-tenant out-of-scope `403` matrix across `TENANT`, `CAMPUS`, `DEPARTMENT`, `OWNED_ONLY` for `faculty_member`, `department_head`, `research_coordinator`, and `research_director`.
- Migration `0005 -> 0006` forward on populated DB, downgrade `0006 -> 0005`, re-apply `0005 -> 0006`, plus legacy-row validation audit, new composite FKs, and `FORCE RLS` checks on all 5 tables.
- DB constraints under PG16: `chk_pub_authors_exact_one_identity`, `uq_pub_authors_order`, `uq_pub_authors_member`, `uq_pub_authors_student`, `chk_publications_year_bounds`, `uq_patents_tenant_jur_app_num` (`PO-M56-04`), optional `uq_publications_tenant_doi_lower`.
- Real concurrency barriers (`ThreadPoolExecutor` + DB row locks): competing `verify/` calls serialize without overwriting decision; concurrent `PATCH` + author replacement leaves zero orphan/partial `PublicationAuthor` rows; concurrent `expected_updated_at` stale update returns `409`; concurrent attachment of the same `FileRecord` to two patents/prototypes rejects cleanly via `FileRecord` `FOR UPDATE`.
- `GOV-004` regression confirming non-`DRAFT` `INNOVATION` project creation remains blocked (`403 GOVERNANCE_POLICY_PENDING`).

### CI gates
- Ruff format/lint, Mypy strict, `import-linter` (5/5 contracts), Bandit, dependency audit, `makemigrations --check --dry-run`.
- `drf-spectacular --validate --fail-on-warn` verifying zero enum collisions across `ENUM_NAME_OVERRIDES`; `openapi-v1.yaml` and `frontend/lib/api/generated/v1.ts` in sync.
- Backend unit + PG16 suites with `apps.researchops` branch coverage **>= 85%**.
- Frontend Prettier/ESLint/TypeScript/Vitest/Next production build + Gitleaks + Redis + Phase 0–3 Playwright smoke & accessibility gates remain green.

---

## 8. Explicit exclusions, governance boundaries & pending Product Owner decisions

### Governance & scope boundaries preserved unchanged

| Item | Mandatory M5.6 boundary |
|---|---|
| `GOV-003` (Capacity & Numeric Caps) | Preserved untouched; no numeric caps or pricing values introduced. |
| `GOV-004` (Separated Quotas & `INNOVATION` Blocker) | `FACULTY_RESEARCH` (`max_research_projects`), `STUDENT_PROJECT` (`max_student_projects`), and blocked non-`DRAFT` `INNOVATION` projects (`403 GOVERNANCE_POLICY_PENDING`) preserved untouched. |
| `GOV-015` (Proposed RBAC `.view` Permissions) | `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`; zero proposed `.view` permissions activated or created. |
| `GOV-024` (Minor Data & `ADR-003` Non-Login Students) | No student accounts, zero `max_staff_users` consumption, minimized student PII in author responses and audit logs, no under-18 onboarding workflow. |
| `GOV-036` (Foundational `ResearchProject` Contract) | Existing `ResearchProject` table/lifecycle preserved untouched. |
| `PSC-04` (`patent_inventors`) & `PSC-05` (`prototype_test_logs`, `project_documents.prototype_id`) | Deferred `P1`; retain single `lead_inventor_membership_id` and single `photo_file_id` + `project_documents`. |
| M5.7 Dashboard, `/projects/` & `/faculty-profiles/` URLs & FE UI | No `/researchops/dashboard/`, no `/researchops/*` frontend workspace, no unscheduled M5.2 URL exposure (`API` TS codegen sync only). |
| IndustryOps (`collaboration_outcomes`), P1 Notifications & Deployments | Out of scope; no production/staging deployment or PR merge authorized. |

### Product Owner Decisions Required Before M5.6 Coding Starts (`PO-M56-*`)

Do **not** resolve these silently in implementation code; obtain explicit sign-off during M5.6.0:

| Decision ID | Unresolved Question | Options & Technical Impact |
|---|---|---|
| **`PO-M56-01`** | **Prototype Project-Type Eligibility & `GOV-004` Interaction:** Can `PrototypeRecord` be created only on `INNOVATION` projects (`RESEARCHOPS_SPECIFICATION.md §4.8`), or on `FACULTY_RESEARCH` / `STUDENT_PROJECT` as well (`DATA_DICTIONARY.md §5.14`: *"research or innovation projects"*)? | Under active `GOV-004`, non-`DRAFT` `INNOVATION` projects are blocked (`403`), so `INNOVATION`-only prototypes can only be attached to `DRAFT` `INNOVATION` projects until `GOV-004` resolves. Clarify whether `FACULTY_RESEARCH`/`STUDENT_PROJECT` prototypes are allowed or `DRAFT`-only `INNOVATION` prototyping is expected for M5.6. |
| **`PO-M56-02`** | **Innovation Endpoint & Spec Sync:** Authorize adding `GET, PATCH /api/v1/researchops/projects/{project_id}/innovation/` (present in Master PRD §12.3, absent from `API_SPECIFICATION.md §5.2`) and updating `API_SPECIFICATION.md §5.2` with `/{prototype_id}/`? | Syncing `API_SPECIFICATION.md` avoids specification drift between PRD, `urls.py`, and OpenAPI. |
| **`PO-M56-03`** | **Post-Verification Patent Prosecution Edits & `REJECTED` Resubmission:** (a) After a `Patent` is `VERIFIED`, can prosecution fields (`status`, `patent_number`, `grant_date`, certificate file) still be updated via `PATCH` while keeping `VERIFIED`, or should edits reset `verification_status -> SUBMITTED`, or stay locked (`409`)? (b) Are `REJECTED` publications/patents immutable terminal records (`409`, requiring a new record), or editable (`REJECTED -> SUBMITTED`)? | Directly controls `PATCH` guard logic in `publications` and `patents` update services and KPI accuracy (`AC-RES-06`). Default baseline if unamended: lock `VERIFIED` & `REJECTED` records (`409`). |
| **`PO-M56-04`** | **Normalized Uniqueness Rules & Corresponding Authors:** (a) Enforce unique non-empty normalized DOI per tenant (`uq_publications_tenant_doi_lower`)? (b) Enforce case-insensitive normalized `(tenant_id, jurisdiction, application_number)` uniqueness on `patents` (`uq_patents_tenant_jur_app_num`)? (c) Enforce at most one `is_corresponding=True` per publication, or allow multiple corresponding authors? | Determines `0006` unique indexes/constraints and whether multi-corresponding publications fail `400`. |
| **`PO-M56-05`** | **Student Co-Author Status Eligibility:** When linking `student_profile_id` in `PublicationAuthor`, allow `ACTIVE`, `GRADUATED`, and `ALUMNI` statuses (blocking `WITHDRAWN`), or `ACTIVE` only? | Affects retrospective thesis/paper submissions by recent graduates. |
| **`PO-M56-06`** | **Audit Action Delimiter Confirmation:** Confirm dot-delimited M5.6 audit event names (`researchops.publication.created`, `researchops.patent.verified`, etc., aligned with M5.4 & `NOTIFICATION_SPECIFICATION.md §3.3`) rather than M5.1–M5.3/M5.5 underscore names (`researchops.funding_created`). | Ensures consistent forensic log schemas before constants are frozen. |

---

## 9. Delivery sequence and PR boundaries

1. **M5.6.0 — Product Owner Sign-Off & Baseline Sync (Gate):** Re-fetch `main`, obtain written PO resolutions for `PO-M56-01`–`PO-M56-06`, and synchronize `API_SPECIFICATION.md §5.2` (and `DATA_DICTIONARY.md` notes if `0006` / `PO-M56-01`–`04` update them).
2. **M5.6.1 — Additive `0006` Migration, Model Updates & Pre-Existing Security Fixes:** Implement `0006_researchops_m56_schema_and_constraints` (`Patent` creator/verifier/`verified_at`, `Publication.verified_at`, `updated_at` on all 4 models, `PublicationAuthor`/`Publication`/`Patent` constraints after legacy-row audit) + PG16 upgrade/rollback/re-apply tests; fix `profiles.py` scoped `pub_agg`/`patent_agg` leakage and `documents.py` (`_PATENT_WRITE_PERMS`, unlinked `_INNOVATION_RESOURCE_TYPES`, resource-path/extension validation).
3. **M5.6.2 — Publications & Ordered Authors (`M5.6-A` + verify):** Implement publication/author services, atomic author replacement, creator/internal-author self-verification denial, `/verify/`, serializers, views, OpenAPI, unit & PG16 tests.
4. **M5.6.3 — Patents & Document Verification (`M5.6-B` + verify):** Implement patent CRUD/verify services, creator/lead-inventor self-verification denial, file path/extension checks, `/verify/`, serializers, views, OpenAPI, unit & PG16 tests.
5. **M5.6.4 — Innovation & Prototypes (`M5.6-C` + `M5.6-D`):** Implement TRL extension and prototype services/APIs with parent-first locking, photo validation, OpenAPI, unit & PG16 tests.
6. **M5.6.5 — Contract Sync, Full CI & Independent Review:** Register all 5 OpenAPI enums in `ENUM_NAME_OVERRIDES`, regenerate/validate `openapi-v1.yaml` and `frontend/lib/api/generated/v1.ts`, run full CI (>= 85% ResearchOps branch coverage), and complete independent security/concurrency review before requesting merge approval.

Use a dedicated implementation branch (`feat/researchops-m5.6-publications-patents-innovation`, separate from documentation PR #12) and do not merge or deploy without explicit Product Owner authorization.

---

## 10. Acceptance and exit criteria

M5.6 is ready for coding only after **`PO-M56-01`–`PO-M56-06`** are resolved, and M5.6 implementation is complete only when all of the following are evidenced:

- **`AC-RES-06` & `US-RES-05` pass:** publication records with ordered authors, patent records with PDFs, innovation TRL/stage updates, and prototype records with images work end-to-end; authorized coordinators verify publications/patents (`verified_by_membership_id` & `verified_at` persisted); verified KPI source totals update accurately; faculty/submitters/authors/lead-inventors cannot self-verify.
- **Database constraints & reversible migration `0006` verified on PG16:** upgrade, populated rollback, re-apply, `FORCE RLS`, composite FKs, `chk_pub_authors_exact_one_identity`, `uq_pub_authors_order`, internal author uniqueness, `updated_at`, and `Patent` creator/verifier fields pass under non-superuser `labops_app`.
- **Security & pre-existing defects resolved:** `get_faculty_profile()` aggregates publications/patents strictly within caller `ScopeResolver`; `documents.py` resource-path/extension/`_PATENT_WRITE_PERMS`/unlinked innovation checks pass; cross-tenant `404` vs same-tenant out-of-scope `403`, `expected_updated_at` (`409`), post-verification `PATCH` locks, optional `Idempotency-Key`, and `SubscriptionActiveWriteRequired` pass real PG16 tests.
- **Contracts & CI green:** `ENUM_NAME_OVERRIDES` updated, `openapi-v1.yaml` and `frontend/lib/api/generated/v1.ts` current without warnings, all CI checks pass, and `apps.researchops` branch coverage is at least 85%.
- **Governance boundaries preserved:** `GOV-003`, `GOV-004`, `GOV-015`, `GOV-024`, `GOV-036`, `PSC-04`, `PSC-05`, M5.7 dashboard/UI exclusions, and deployment prohibitions remain strictly intact.

**M5.6 exit status:** plan revised to resolve all independent-audit engineering findings; **implementation remains blocked pending Product Owner resolution of `PO-M56-01`–`PO-M56-06` and explicit M5.6 implementation kickoff authorization.**
