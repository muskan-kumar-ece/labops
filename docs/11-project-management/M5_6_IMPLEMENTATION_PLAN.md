# ResearchOps M5.6 — Publications, Patents & Innovation Implementation Plan

- **Milestone:** `M5.6` — Publications, Patents & Innovation
- **Phase:** `PHASE-5` — ResearchOps MVP
- **Plan status:** **Approved Final Implementation Baseline** (`PO-M56-01`, `PO-M56-02`, `PO-M56-03`, `PO-M56-03b`, `PO-M56-04`, `PO-M56-05`, and `PO-M56-06` all **APPROVED** on `2026-12-11`)
- **Baseline branch:** `main`
- **Baseline commit:** `47e0afdfe0bec495881756d618801a9ca34b06a6` (M5.5 merge)
- **Implementation branch:** `feat/researchops-m5.6-publications-patents-innovation`
- **Authoritative scope:** Master PRD §§4.1B, 10.4, 12.3, 18; `RESEARCHOPS_SPECIFICATION.md` §§2.7–2.9, 4.7–4.9; `API_SPECIFICATION.md` §§1.2–1.3, 5.2; `DATA_DICTIONARY.md` §§5.10–5.14; `DATABASE_CONSTRAINTS.md` §§4–6, 12, 15; `BUSINESS_LOGIC_SPECIFICATION.md` §§3–5; `NOTIFICATION_SPECIFICATION.md` §3.3; `AUTHENTICATION_AUTHORIZATION.md` §30; `PHASE_5_READINESS_AND_KICKOFF_PLAN.md`; `PHASE_5_M5_0_BASELINE_AUDIT.md`; `ACCEPTANCE_CRITERIA.md` `AC-RES-06`; `EPICS_USER_STORIES.md` `US-RES-05`.

---

## 1. Objective

Complete the P0 ResearchOps capability for institutional publication and patent recordkeeping, institutional verification and controlled resubmission, innovation TRL updates, and innovation prototype records. Deliver the additive schema/constraint migration (`0006`), pre-existing profile-scoping and document-authorization fixes, domain service layer, REST APIs, canonical RBAC/scope enforcement, dot-delimited audit evidence, OpenAPI/TypeScript contract regeneration, and unit plus real PostgreSQL 16 automated tests needed to satisfy `AC-RES-06` and `US-RES-05`.

This milestone is not a publication-indexing service, patent-filing portal, legal/IP case-management system, or advanced innovation analytics product. It records institutional information and verification decisions; it does not replace Scopus, Web of Science, Google Scholar, the Indian Patent Office, or WIPO systems.

---

## 2. Baseline audit — implemented versus missing

The core tables exist from `0003_researchops_m51_core_tables.py` and `0004_researchops_m51_fks_rls_and_triggers.py` and must not be recreated. Migrations `0001`–`0005` remain immutable. M5.6 closes the verified schema gaps, pre-existing security/scoping defects, and API/domain requirements below.

| Entity / Component | Existing baseline contract (`47e0afdf`) | M5.6 scope & remediation |
|---|---|---|
| `Publication` / `publications` | Inherits `TenantCreatedModel` (`created_at` only; **lacks `updated_at` and `verified_at`**); has `campus_id`, `department_id`, optional `research_project_id`, `title`, `publication_type`, `venue_name`, `indexing`, `doi`, `publication_year`, `published_date`, `verification_status`, `verified_by_membership_id`, `created_by_membership_id`; Tier-3 `FORCE RLS` & composite FKs. | Add `updated_at`, `verified_at`, `chk_publications_year_bounds` (`1900..2100`), normalized non-empty DOI uniqueness (`uq_publications_tenant_doi_lower` per `PO-M56-04`), post-`VERIFIED` immutability, controlled `REJECTED -> SUBMITTED` resubmission (`PO-M56-03b`), and create/list/detail/update/verify/resubmit APIs. |
| `PublicationAuthor` / `publication_authors` | Inherits `TenantBaseModel`; ordered rows (`author_order >= 1`, `is_corresponding`), non-deferrable `uq_pub_authors_order`, `chk_pub_authors_single_internal`, `chk_pub_authors_identity_present`. | Add `chk_pub_authors_exact_one_identity`, `uq_pub_authors_member`, `uq_pub_authors_student`, and `uq_pub_authors_corresponding` (at most 1 corresponding author per `PO-M56-04`); enforce student eligibility (`ACTIVE`/`GRADUATED`/`ALUMNI` allowed, `WITHDRAWN` blocked per `PO-M56-05`); atomic parent-locked delete-and-recreate replacement. |
| `Patent` / `patents` | Inherits `TenantCreatedModel` (`created_at` only; **lacks `updated_at`, `created_by_membership_id`, `verified_by_membership_id`, and `verified_at`**); nullable `lead_inventor_membership_id`; prosecution `status`, `verification_status`, `document_file_id`; Tier-3 `FORCE RLS` & composite FKs. | Add `created_by_membership_id`, `verified_by_membership_id`, `verified_at`, `updated_at`, and normalized `(tenant_id, jurisdiction, application_number)` uniqueness (`uq_patents_tenant_jur_app_num` per `PO-M56-04`); enforce `VERIFIED` bibliographic lock + audited prosecution updates (`PO-M56-03`), controlled `REJECTED -> SUBMITTED` resubmission (`PO-M56-03b`), and create/list/detail/update/verify/resubmit APIs. |
| `InnovationProject` / `innovation_projects` | Inherits `TenantCreatedModel` (**lacks `updated_at`**); `1:1` `(tenant_id, research_project_id)`, `trl_level` (`1`–`9`), `incubation_stage`, `problem_statement`, `target_sector`. Auto-created in `create_research_project()`; non-`DRAFT` `INNOVATION` projects are blocked by `GOV-004` (`quota_guards.py`). | Add `updated_at`, scoped `GET, PATCH projects/{project_id}/innovation/` (`PO-M56-02`), parent-first lock order, and `expected_updated_at` concurrency while preserving `GOV-004` `INNOVATION` restrictions intact. |
| `PrototypeRecord` / `prototype_records` | Inherits `TenantCreatedModel` (**lacks `updated_at`**); `research_project_id`, `name`, `version_label`, `description`, `demonstration_date`, `status`, optional `photo_file_id`. | Add `updated_at`, strict `INNOVATION`-only project eligibility (`PO-M56-01`), scoped `GET, POST projects/{project_id}/prototypes/` & `GET, PATCH .../prototypes/{prototype_id}/` (`PO-M56-02`), image photo checks, and `expected_updated_at`. |
| `ProjectDocument` / shared `FileRecord` | `authorize_researchops_document_access` and `validate_researchops_file_for_linking` exist in `apps/researchops/services/documents.py` (`RESEARCHOPS`, `AVAILABLE`, `scan_status != INFECTED`). | Fix in M5.6.1: (1) align `_PATENT_WRITE_PERMS` (`researchops.patents.manage` only) with `MODULE_UPLOAD_PERMISSIONS[RESEARCHOPS]`; (2) enforce unlinked `_INNOVATION_RESOURCE_TYPES` read permissions; (3) add `s3_key` resource-type and extension allowlists to `validate_researchops_file_for_linking()`. |
| URLs, OpenAPI Enums & Profile Aggregates | Only M5.3–M5.5 sub-resource routes exist in `urls.py`; `/projects/`, `/projects/{id}/`, `/faculty-profiles/`, `/student-profiles/` remain deferred (`PO-M56-02`). `get_faculty_profile()` exists in `profiles.py`. | Fix `profiles.py:688-723` so `pub_agg` and `patent_agg` apply `ScopeResolver` identically to `filter_projects_by_scope()`; register all 5 M5.6 enums in `SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]`. |

### Existing integration facts

- Canonical permissions already exist and are seeded in `backend/apps/permissions/catalog.py`: `researchops.publications.manage`, `researchops.publications.verify`, `researchops.patents.manage`, `researchops.patents.verify`, and `researchops.innovation.manage`.
- Role templates in `catalog.py`: `faculty_member` has `default_scope = ScopeLevel.DEPARTMENT` (not `OWNED_ONLY`) and holds `.manage` permissions without `.verify`. `department_head` (`DEPARTMENT`), `research_coordinator` (`DEPARTMENT`), and `research_director` (`TENANT`) hold both `.manage` and `.verify`. Self-verification checks always inspect ownership/authorship explicitly.
- `ScopeResolver.filter_queryset()` / `allows_object()` default to `owner_fields=("created_by_membership_id",)` — every `Patent` and `Publication` scope check must pass explicit owner/participant attributes.
- Shared `confirm_upload()` sets `scan_status = SKIPPED` and `upload_status = AVAILABLE` when `MALWARE_SCAN_ENABLED=False` (dev/CI default) and `CLEAN` + `AVAILABLE` when AV scanning succeeds. File validation checks `upload_status == AVAILABLE` and `scan_status != INFECTED`.
- `GOV-004` (`quota_guards.py`) blocks creating or transitioning non-`DRAFT` `INNOVATION` projects with `403 GOVERNANCE_POLICY_PENDING`. M5.6 preserves `GOV-004` untouched (`DRAFT` `INNOVATION` projects created via `create_research_project()` remain the valid fixture path for M5.6 innovation/prototype flows).

### 2.1 Additive Schema Migration (`0006`) and Migration Verification Scope

Preserve migrations `0001`–`0005` untouched. Add one reversible migration `0006_researchops_m56_schema_and_constraints` in M5.6.1:

| Table | Schema / constraint addition in `0006` | Rationale & preflight / rollback safety |
|---|---|---|
| `patents` | Add `created_by_membership_id` (`UUIDField(null=True, blank=True)`, populated server-side on all M5.6 writes) + composite FK `fk_patents_created_by` `(tenant_id, created_by_membership_id) -> memberships(tenant_id, id)` `ON DELETE RESTRICT`; add `verified_by_membership_id` (`UUIDField(null=True, blank=True)`) + composite FK `fk_patents_verified_by` `ON DELETE SET NULL`; add `verified_at` (`TIMESTAMPTZ`, `NULL`); add normalized functional unique index `uq_patents_tenant_jur_app_num` on `(tenant_id, UPPER(BTRIM(jurisdiction)), UPPER(BTRIM(application_number)))` (`PO-M56-04`). | Nullable columns remain compatible with legacy/CI seed inserts (`ci.yml` rollback job) and support reversible downgrade to `0005`. Preflight fails closed if duplicate normalized `(tenant_id, UPPER(BTRIM(jurisdiction)), UPPER(BTRIM(application_number)))` rows exist before index creation. |
| `publications` | Add `verified_at` (`TIMESTAMPTZ`, `NULL`); add check constraint `chk_publications_year_bounds` (`publication_year BETWEEN 1900 AND 2100`); add partial unique functional index `uq_publications_tenant_doi_lower` on `(tenant_id, LOWER(BTRIM(doi))) WHERE BTRIM(doi) <> ''` (`PO-M56-04`). | Records verification timestamp and enforces `1900..2100` year bounds + tenant-scoped case-insensitive non-empty DOI uniqueness. Preflight checks for year-bound violations or duplicate normalized DOIs and aborts cleanly before altering schema. |
| `publication_authors` | Add `chk_pub_authors_exact_one_identity`: strict 3-way XOR `(membership_id IS NOT NULL AND student_profile_id IS NULL AND external_author_name = '') OR (membership_id IS NULL AND student_profile_id IS NOT NULL AND external_author_name = '') OR (membership_id IS NULL AND student_profile_id IS NULL AND BTRIM(external_author_name) <> '')`; add partial unique indexes `uq_pub_authors_member` `(tenant_id, publication_id, membership_id) WHERE membership_id IS NOT NULL`, `uq_pub_authors_student` `(tenant_id, publication_id, student_profile_id) WHERE student_profile_id IS NOT NULL`, and `uq_pub_authors_corresponding` `(tenant_id, publication_id) WHERE is_corresponding = true` (`PO-M56-04`). | Prevents internal+external coexistence, duplicate internal co-authors, and multiple corresponding authors on one publication. Preflight detects legacy violations before applying constraints. Preserves `uq_pub_authors_order` and prior checks intact. |
| `publications`, `patents`, `innovation_projects`, `prototype_records` | Upgrade all four models from `TenantCreatedModel` to `TenantScopedModel`, adding `updated_at` (`TIMESTAMPTZ NOT NULL`, backfilled via `now()` during `0006` forward). | Standardizes `expected_updated_at` optimistic concurrency parity with M5.2/M5.4 across all `PATCH` endpoints. |

**Migration verification rules:**
- `0006` forward migration runs a preflight `RunPython` check inside PostgreSQL (`migrations.RunPython`) inspecting legacy rows for duplicate non-empty normalized DOIs, duplicate normalized patent `(jurisdiction, application_number)`, >1 corresponding author per publication, duplicate internal authors, non-XOR author identities, and out-of-range publication years — failing closed with an explicit error message before constraint creation.
- Test forward (`0005 -> 0006`), populated-DB rollback (`0006 -> 0005`), and re-apply (`0005 -> 0006`), plus compatibility with CI Stage 7a (`researchops zero`), on real PostgreSQL 16 under non-superuser `labops_app` (`FORCE RLS` active), followed by `python manage.py makemigrations --check --dry-run`.
- Preserve `uq_publications_tenant_id_id` and `uq_patents_tenant_id_id` intact for IndustryOps `collaboration_outcomes` composite `RESTRICT` FKs (`DATABASE_CONSTRAINTS.md §15`).

---

## 3. Scope and work packages

### M5.6-A — Publication records and ordered authors

Deliver:
- Create, list, retrieve, update, verify, and resubmit publication metadata (`title`, `publication_type`, `venue_name`, `indexing`, trimmed `doi`, `publication_year` `1900..2100`, `published_date`, optional `research_project_id`).
- Validate `campus_id` and `department_id` via `require_active_department()` and `assert_campus_department_scope()`. Accept optional `research_project_id` only when the project belongs to the active tenant, passes `get_project_for_scope()`, and is not `CANCELLED` or `REJECTED` (`COMPLETED` projects remain eligible).
- Accept ordered author entries (`>= 1` author required on create and non-empty on replacement) with strict 3-way XOR identity (`membership_id` OR `student_profile_id` OR `external_author_name`), positive unique `author_order`, no duplicate internal `membership_id` or `student_profile_id`, and **at most one `is_corresponding=True`** per publication (`PO-M56-04`).
- Validate internal `membership_id` via `require_active_membership()` (active membership and active user) and `student_profile_id` via `require_student_profile()` enforcing **`PO-M56-05` eligibility**: `ACTIVE`, `GRADUATED`, and `ALUMNI` allowed; `WITHDRAWN` blocked (`400 VALIDATION_ERROR`). Serialize student authors using minimized attribution fields only (`display_name`, `roll_number`, `program`; zero `email`, `phone`, or auth fields, matching `ProjectMemberSerializer` and `GOV-024`).
- Perform atomic author-set replacement safely around PostgreSQL's non-deferrable `uq_pub_authors_order`: acquire `SELECT ... FOR UPDATE` on parent `Publication`, delete prior `PublicationAuthor` rows, and `bulk_create()` the validated list inside `@transaction.atomic()`.
- Support `expected_updated_at` optimistic concurrency (`assert_expected_updated_at` -> `409 CONFLICT`) on `PATCH`; reject client-supplied `tenant_id`, `verification_status`, `verified_by_membership_id`, `verified_at`, or `created_by_membership_id` (`_reject_unexpected_fields`). Map duplicate non-empty DOI `IntegrityError` / pre-check to `409 DUPLICATE_RESOURCE`.

Verification & controlled resubmission (`POST publications/{publication_id}/verify/` & `POST publications/{publication_id}/resubmit/`):
- **Verify (`POST publications/{publication_id}/verify/`):** Lock `Publication` `FOR UPDATE`; transition `SUBMITTED -> VERIFIED` or `SUBMITTED -> REJECTED` with `researchops.publications.verify` inside scope. Block self-verification (`403 PERMISSION_DENIED`) if caller membership equals `created_by_membership_id` OR appears in `PublicationAuthor.membership_id`. Persist `verified_by_membership_id` + `verified_at`, and emit `researchops.publication.verified` or `researchops.publication.rejected` (recording `remarks` when supplied; require non-blank rejection `remarks` when `decision == REJECTED` for clear remediation auditability).
- **Post-`VERIFIED` rule:** Reject `PATCH` or `/resubmit/` or re-`/verify/` on `VERIFIED` publications with `409 INVALID_STATE_TRANSITION`.
- **`REJECTED` editing & controlled resubmission (`PO-M56-03b`):** While `verification_status == REJECTED`, owners with `researchops.publications.manage` may edit metadata/authors via `PATCH publications/{publication_id}/` (emitting `researchops.publication.updated`, keeping `verification_status == REJECTED`). Moving back to review requires calling **`POST publications/{publication_id}/resubmit/`** (`researchops.publications.manage`, `expected_updated_at` & optional `Idempotency-Key` supported, `remarks` optional): locks row `FOR UPDATE`, requires `verification_status == REJECTED` (`409` otherwise), re-validates invariants, transitions `REJECTED -> SUBMITTED`, clears `verified_by_membership_id = None` and `verified_at = None`, and emits `researchops.publication.resubmitted` preserving the prior rejection attribution (`previous_verified_by_membership_id`, `previous_verified_at`) and remarks in the audit diff. Ordinary `PATCH` must never mutate `verification_status`.

### M5.6-B — Patent records and verification

Deliver:
- Create, list, retrieve, update, verify, and resubmit patent records (`campus_id`, `department_id`, optional `research_project_id`, `title`, `application_number`, `patent_number`, `jurisdiction`, `filing_date`, `grant_date`, prosecution `status`, optional `lead_inventor_membership_id`, optional `document_file_id`).
- Populate `created_by_membership_id` server-side from `actor_membership_id` on create; validate non-blank trimmed `application_number` and `jurisdiction`, `grant_date >= filing_date`, active `lead_inventor_membership_id` (when provided), normalized `(tenant_id, UPPER(BTRIM(jurisdiction)), UPPER(BTRIM(application_number)))` uniqueness (`409 DUPLICATE_RESOURCE`, `PO-M56-04`), and optional non-`CANCELLED`/`REJECTED` `research_project_id` scope.
- Support `expected_updated_at` optimistic concurrency (`409 CONFLICT`) under row lock on `PATCH`.
- Validate `document_file_id` via `validate_researchops_file_for_linking(..., lock_for_update=True, check_unlinked_ownership=True, ensure_unattached=...)`: enforce tenant ownership, `DocumentModule.RESEARCHOPS`, `upload_status == AVAILABLE`, `scan_status != INFECTED` (`CLEAN` or `SKIPPED`), `_extract_s3_resource_type` in `_PATENT_RESOURCE_TYPES`, and patent document extension allowlist (`.pdf`, `.docx` via `ALLOWED_FILE_POLICIES`). On `PATCH`, allow keeping an unchanged `document_file_id` cleanly and replacing/clearing while locking newly attached `FileRecord` rows `FOR UPDATE`.
- Keep prosecution `status` (`FILED`, `PUBLISHED`, `EXAMINATION`, `GRANTED`, `ABANDONED`, `REJECTED`) independent of `verification_status` (`SUBMITTED`, `VERIFIED`, `REJECTED`).

Verification, `VERIFIED` prosecution updates & resubmission (`PO-M56-03`, `PO-M56-03b`):
- **Verify (`POST patents/{patent_id}/verify/`):** Lock `Patent` `FOR UPDATE`; transition `SUBMITTED -> VERIFIED | REJECTED` with `researchops.patents.verify` inside scope. Block self-verification (`403 PERMISSION_DENIED`) if caller membership equals `created_by_membership_id` OR `lead_inventor_membership_id`. Persist `verified_by_membership_id` + `verified_at`, preserve prosecution `status`, require non-blank rejection `remarks` when `REJECTED`, and emit `researchops.patent.verified` or `researchops.patent.rejected`.
- **Verified patent rule (`PO-M56-03`):** Once `verification_status == VERIFIED`, bibliographic/structural fields (`title`, `application_number`, `jurisdiction`, `filing_date`, `research_project_id`, `lead_inventor_membership_id`, and `document_file_id`) are **locked** (`409 INVALID_STATE_TRANSITION` if modified). Callers holding `researchops.patents.manage` inside scope **may still perform audited prosecution-status updates** via `PATCH patents/{patent_id}/` updating `status`, `patent_number`, and `grant_date` (`grant_date >= filing_date`). Updating prosecution fields **never removes or resets `verification_status`** (`VERIFIED`, `verified_by_membership_id`, and `verified_at` stay intact) and emits `researchops.patent.prosecution_updated` with before/after diffs.
- **`REJECTED` editing & controlled resubmission (`PO-M56-03b`):** While `verification_status == REJECTED`, `PATCH patents/{patent_id}/` allows editing fields while keeping `verification_status == REJECTED` (emitting `researchops.patent.updated`). Explicit resubmission via **`POST patents/{patent_id}/resubmit/`** locks row `FOR UPDATE`, enforces `verification_status == REJECTED` (`409` otherwise), transitions `REJECTED -> SUBMITTED`, clears `verified_by_membership_id = None` and `verified_at = None`, and emits `researchops.patent.resubmitted` with full prior-rejection provenance in the audit diff.

### M5.6-C — Innovation and TRL management

Deliver:
- Read and update the existing `1:1` `InnovationProject` extension for a parent `ResearchProject` (`project_type == INNOVATION`) via `GET, PATCH projects/{project_id}/innovation/` (`PO-M56-02`).
- Enforce parent-first lock order (`get_project_for_scope(..., lock_for_update=True)` -> `InnovationProject` `FOR UPDATE`) and `expected_updated_at` (`409 CONFLICT`). Reject non-`INNOVATION` projects (`400 VALIDATION_ERROR`) and `CANCELLED`/`REJECTED` parent projects (`409 INVALID_STATE_TRANSITION`). Fail closed (`404 RESOURCE_NOT_FOUND`) if an `INNOVATION` project lacks its `1:1` extension rather than silently creating orphan rows.
- Validate `trl_level` (`1..9` strict non-bool int), `incubation_stage` (`IncubationStage`), `problem_statement`, and `target_sector` (`max_length=100`), emitting `researchops.innovation.updated`.
- Preserve `GOV-004` untouched (`INNOVATION` project creation remains restricted to `DRAFT`). Do not invent TRL evidence requirements or monotonic stage transitions.

### M5.6-D — Prototype records

Deliver:
- Create, list, retrieve, and update prototype records strictly under an authorized **`INNOVATION`** parent project (`project_type == INNOVATION` per **`PO-M56-01`**; non-`INNOVATION` projects rejected with `400 VALIDATION_ERROR`, preserving `GOV-004` non-`DRAFT` restrictions untouched) via `GET, POST projects/{project_id}/prototypes/` and `GET, PATCH projects/{project_id}/prototypes/{prototype_id}/` (`PO-M56-02`).
- Acquire parent-first lock (`ResearchProject` `FOR UPDATE` -> `PrototypeRecord` `FOR UPDATE` -> optional `FileRecord` `FOR UPDATE`), reject `CANCELLED`/`REJECTED` parent projects (`409 INVALID_STATE_TRANSITION`), and support `expected_updated_at` (`409 CONFLICT`) on `PATCH`.
- Validate `name` (`1..160`), `version_label` (`1..32`), `description`, `demonstration_date`, and `status` (`PrototypeStatus`: `IN_BUILD`, `TESTED`, `DEMONSTRATED`), emitting `researchops.prototype.created` / `researchops.prototype.updated`, without inventing an unapproved state transition graph or version uniqueness rule.
- Validate optional `photo_file_id` via `validate_researchops_file_for_linking(..., lock_for_update=True, check_unlinked_ownership=True, ensure_unattached=...)` enforcing `RESEARCHOPS`, `AVAILABLE`, `scan_status != INFECTED`, `_extract_s3_resource_type` in `_INNOVATION_RESOURCE_TYPES`, and image extension allowlist (`.png`, `.jpg`, `.jpeg`, `.webp`).
- Fix `authorize_researchops_document_access` in `apps/researchops/services/documents.py`: (a) align `_PATENT_WRITE_PERMS = ("researchops.patents.manage",)` with `MODULE_UPLOAD_PERMISSIONS[DocumentModule.RESEARCHOPS]`; and (b) enforce read permissions on unlinked `_INNOVATION_RESOURCE_TYPES` uploads (`("researchops.projects.view", *_INNOVATION_WRITE_PERMS)`).

### M5.6-E — API, contracts and profile integration

Authoritative REST surface under `/api/v1/researchops/` (synchronized in `API_SPECIFICATION.md §5.2`):

| Method | Path | Purpose & contract notes |
|---|---|---|
| `GET`, `POST` | `publications/` | Scoped, paginated list (`LabOpsPagination`) and create (`Idempotency-Key` optional on `POST`) |
| `GET`, `PATCH` | `publications/{publication_id}/` | Retrieve and update (`expected_updated_at`; locked once `VERIFIED`; `REJECTED` editable without status bypass) |
| `POST` | `publications/{publication_id}/verify/` | Verify or reject `SUBMITTED` publication (`Idempotency-Key` optional; creator & internal authors blocked) |
| `POST` | `publications/{publication_id}/resubmit/` | Controlled `REJECTED -> SUBMITTED` transition (`Idempotency-Key` & `expected_updated_at` optional) |
| `GET`, `POST` | `patents/` | Scoped, paginated list and create (`Idempotency-Key` optional on `POST`) |
| `GET`, `PATCH` | `patents/{patent_id}/` | Retrieve and update (`expected_updated_at`; bibliographic/doc locked once `VERIFIED` while prosecution updates remain allowed keeping `VERIFIED`; `REJECTED` editable) |
| `POST` | `patents/{patent_id}/verify/` | Verify or reject `SUBMITTED` patent (`Idempotency-Key` optional; creator & `lead_inventor` blocked) |
| `POST` | `patents/{patent_id}/resubmit/` | Controlled `REJECTED -> SUBMITTED` transition (`Idempotency-Key` & `expected_updated_at` optional) |
| `GET`, `PATCH` | `projects/{project_id}/innovation/` | Retrieve and update `1:1` TRL/incubation extension (`INNOVATION` parent only, `expected_updated_at`, per `PO-M56-02`) |
| `GET`, `POST` | `projects/{project_id}/prototypes/` | Paginated list and create under `INNOVATION` project (`PO-M56-01`, `Idempotency-Key` optional on `POST`) |
| `GET`, `PATCH` | `projects/{project_id}/prototypes/{prototype_id}/` | Retrieve and update prototype (`PO-M56-02`, `expected_updated_at`) |

Additional M5.6-E conventions & fixes:
- **Zero `DELETE` / `PUT` endpoints (`405 Method Not Allowed`):** Preserves historical records and future `collaboration_outcomes` composite `RESTRICT` FKs.
- **Deferred parent routes (`PO-M56-02`):** `/projects/`, `/projects/{id}/`, `/faculty-profiles/`, and `/student-profiles/` remain deferred from `urls.py` to M5.7; nested `projects/{project_id}/...` endpoints operate on `ResearchProject` DB rows created by M5.2 services identically to M5.3–M5.5.
- **Pagination, Query & Input Strictness:** Use `LabOpsPagination` (`page_size=25`, `max_page_size=100`), `_assert_supported_query_params` (`400 VALIDATION_ERROR` on unknown filters) for explicit filter allowlists (`campus_id`, `department_id`, `research_project_id`, `publication_type`, `verification_status`, `publication_year`, `search`, `status`, `jurisdiction`, `page`, `page_size`), `_reject_unexpected_fields` across all request serializers, and optional `Idempotency-Key` (`execute_idempotent_operation` / `422 IDEMPOTENCY_KEY_MISMATCH`) across all `POST` endpoints.
- **OpenAPI Enum Registration:** Register `PublicationTypeEnum`, `VerificationStatusEnum`, `PatentStatusEnum`, `IncubationStageEnum`, and `PrototypeStatusEnum` in `SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]` (`backend/config/settings/base.py`), regenerate/validate `backend/schema/openapi-v1.yaml`, and synchronize `frontend/lib/api/generated/v1.ts`.
- **Faculty Profile Aggregation Scope Fix (`apps/researchops/services/profiles.py:688-723`):** Apply caller `ScopeResolver` to `pub_agg` (`Publication`) and `patent_agg` (`Patent`) inside `get_faculty_profile()` (matching `filter_projects_by_scope()` at line 646) so scoped callers never receive tenant-wide counts. Add regression tests.

---

## 4. Authorization matrix

Use only the already-seeded canonical permissions (`backend/apps/permissions/catalog.py`). Zero new permissions and zero `GOV-015` proposed `.view` permissions are permitted. All views use `TenantBoundAPIView` + `SubscriptionActiveWriteRequired` (allowing `SAFE_METHODS` `GET` reads during `GRACE_PERIOD` / `EXPIRED_RESTRICTED` per `GOV-005`, blocking operational writes).

| Operation | Canonical permission tuple (`any-of`) | Scope & domain rule |
|---|---|---|
| List / retrieve publications | `("researchops.projects.view", "researchops.publications.manage", "researchops.publications.verify")` | List filters via `ScopeResolver` (`200`). Detail/write returns `404 RESOURCE_NOT_FOUND` across tenants and `403 PERMISSION_DENIED` same-tenant out-of-scope (`OWNED_ONLY` checks `created_by_membership_id`, internal `PublicationAuthor.membership_id`, or active linked project participation). |
| Create / update / resubmit publication | `("researchops.publications.manage",)` | Active membership, writable subscription, campus/dept scope, non-cancelled optional project scope; `PATCH` locked once `VERIFIED`; `resubmit/` only from `REJECTED`. |
| Verify / reject publication | `("researchops.publications.verify",)` | `SUBMITTED` only (`409` otherwise); blocks creator and any internal staff `PublicationAuthor` (`403 PERMISSION_DENIED`). |
| List / retrieve patents | `("researchops.projects.view", "researchops.patents.manage", "researchops.patents.verify")` | List filters via `ScopeResolver` (`200`). Detail/write returns `404` across tenants and `403` same-tenant out-of-scope (`OWNED_ONLY` checks explicit `created_by_membership_id`, `lead_inventor_membership_id`, or active linked project participation). |
| Create / update / resubmit patent | `("researchops.patents.manage",)` | Active membership, writable subscription, campus/dept scope, non-cancelled optional project scope; `VERIFIED` bibliographic/doc locked while `status`/`patent_number`/`grant_date` remain editable keeping `VERIFIED`; `resubmit/` only from `REJECTED`. |
| Verify / reject patent | `("researchops.patents.verify",)` | `SUBMITTED` only (`409` otherwise); blocks `created_by_membership_id` and `lead_inventor_membership_id` (`403 PERMISSION_DENIED`). |
| Read innovation extension / prototypes | `("researchops.projects.view", "researchops.innovation.manage")` | Enforced via `get_project_for_scope()` (`404` across tenants, `403` same-tenant out-of-scope). |
| Update TRL / innovation extension | `("researchops.innovation.manage",)` | Active membership, writable subscription, parent project `INNOVATION` & non-`CANCELLED`/`REJECTED`. |
| Create / update prototypes | `("researchops.innovation.manage",)` | Active membership, writable subscription, parent project strictly `INNOVATION` (`PO-M56-01`) & non-`CANCELLED`/`REJECTED`, image resource-path/extension checks. |

---

## 5. Domain invariants, concurrency and data integrity

1. **Tenant & Scope Fail-Closed Guards:** All services open with `require_matching_tenant(tenant_id)` and `.for_tenant(...)`; list queries filter via `ScopeResolver`; detail/action lookups return `404` across tenants and `403` same-tenant out-of-scope.
2. **Active Campus/Department, Staff & Eligible Students:** Validated via `require_active_department()`, `require_active_membership()`, and `require_student_profile()` (`ACTIVE`/`GRADUATED`/`ALUMNI` allowed; `WITHDRAWN` rejected per `PO-M56-05`).
3. **Immutable Client Provenance:** Client input cannot set `tenant_id`, `created_by_membership_id`, `verified_by_membership_id`, `verified_at`, `verification_status` (managed strictly via `/verify/` and `/resubmit/`), or audit fields.
4. **Author Set Atomicity & DB Constraints:** Exact-one author identity (`chk_pub_authors_exact_one_identity`), `uq_pub_authors_order`, `uq_pub_authors_member`, `uq_pub_authors_student`, and `<= 1` corresponding author (`uq_pub_authors_corresponding`); atomic replacement locks parent `Publication` `FOR UPDATE`, deletes existing rows, and `bulk_create()` inside `@transaction.atomic()`.
5. **Natural-Key Deduplication (`PO-M56-04`):** `uq_publications_tenant_doi_lower` enforces tenant-scoped case-insensitive uniqueness for non-empty `doi`; `uq_patents_tenant_jur_app_num` enforces tenant-scoped normalized `(jurisdiction, application_number)` uniqueness (`409 DUPLICATE_RESOURCE`).
6. **Deterministic Parent-First Lock Order:** Lock strictly in order:
   1. `pg_advisory_xact_lock` on HTTP `Idempotency-Key` (when supplied)
   2. Parent `ResearchProject` `FOR UPDATE` (when nested or linked)
   3. Target record (`Publication` / `Patent` / `InnovationProject` / `PrototypeRecord`) `FOR UPDATE`
   4. Newly attached `FileRecord` `FOR UPDATE`
7. **Optimistic Concurrency & Lifecycle State Rules:** All `PATCH` endpoints verify optional `expected_updated_at` (`assert_expected_updated_at` -> `409 CONFLICT`) under row lock; `/verify/` requires `SUBMITTED` (`409`); `/resubmit/` requires `REJECTED` (`409`); `VERIFIED` publications lock all edits (`409`); `VERIFIED` patents lock bibliographic + `document_file_id` fields (`409`) while permitting audited `status`/`patent_number`/`grant_date` prosecution updates keeping `verification_status == VERIFIED`.
8. **Self-Verification Denial:** Publication creator + internal staff `PublicationAuthor` blocked on `publications/{id}/verify/`; patent `created_by_membership_id` + `lead_inventor_membership_id` blocked on `patents/{id}/verify/`.
9. **File Readiness & Extension Separation:** Patent and prototype files require `DocumentModule.RESEARCHOPS`, `upload_status == AVAILABLE`, `scan_status != INFECTED` (`CLEAN` or `SKIPPED`), matching `s3_key` resource path, extension allowlist, `check_unlinked_ownership`, and non-attachment across entities.
10. **Deferred `P1` Schemas & Immutable History Preserved:** `PSC-04`, `PSC-05`, `project_status_history`, and `funding_transactions` append-only protections remain intact.

---

## 6. Audit and event behavior

Per **`PO-M56-06`**, M5.6 standardizes on **dot-delimited** ResearchOps audit event names aligned with M5.4 (`milestones.py`) and `NOTIFICATION_SPECIFICATION.md §3.3` (noting M5.1–M5.3 and M5.5 used underscore-delimited names that remain untouched for backward compatibility):

- **Publications:** `researchops.publication.created`, `researchops.publication.updated`, `researchops.publication.verified`, `researchops.publication.rejected`, `researchops.publication.resubmitted`
- **Patents:** `researchops.patent.created`, `researchops.patent.updated`, `researchops.patent.prosecution_updated`, `researchops.patent.verified`, `researchops.patent.rejected`, `researchops.patent.resubmitted`
- **Innovation:** `researchops.innovation.updated`
- **Prototypes:** `researchops.prototype.created`, `researchops.prototype.updated`

Every audit log executes inside the same `@transaction.atomic()` block as the mutation, records tenant/resource IDs, actor membership, and safe before/after diffs (including prior rejection metadata and remarks on `/resubmit/`), and excludes unnecessary student PII (`email`/`phone`), file secrets, or presigned URLs. `NOTIFICATION_SPECIFICATION.md §3.3` marks publication/patent/prototype notification events as `P1`; no outbox/email consumers are added in M5.6.

---

## 7. Test and verification plan

### Unit/service, serializer & view tests (`tests/test_phase5_m56_unit.py`)
- **Publications & Authors:** Creation, `1900..2100` year checks, ordered author responses, strict 3-way XOR author identity, duplicate internal author blocked, `<= 1` corresponding author rule, student status matrix (`ACTIVE`, `GRADUATED`, `ALUMNI` allowed; `WITHDRAWN` blocked), non-empty case-insensitive DOI uniqueness (`409`), atomic replacement rollback, minimized student PII serialization (`no email/phone`), `LabOpsPagination`, query allowlists (`400`), `_reject_unexpected_fields`, `Idempotency-Key` replay/`422` mismatch, `expected_updated_at` (`409 CONFLICT`).
- **Verification & Controlled Resubmission:** `SUBMITTED -> VERIFIED | REJECTED` (`/verify/`), `verified_by_membership_id` + `verified_at` persisted, creator & internal-author self-verification denied (`403`), terminal `VERIFIED` `PATCH` blocked (`409`), `REJECTED` editable via `PATCH` without status bypass, `POST .../resubmit/` `REJECTED -> SUBMITTED` preserving rejection attribution & remarks in `AuditLog`, invalid `/resubmit/` from `SUBMITTED`/`VERIFIED` rejected (`409`), dot-delimited audit actions asserted.
- **Patents:** Create/list/detail/update, `created_by_membership_id` stored, `grant_date >= filing_date`, normalized `(jurisdiction, application_number)` duplicate rejected (`409`), creator & `lead_inventor_membership_id` self-verification denied (`403`), `VERIFIED` bibliographic + `document_file_id` edits locked (`409`) while audited prosecution updates (`status`, `patent_number`, `grant_date`) succeed preserving `VERIFIED` + emitting `researchops.patent.prosecution_updated`, `REJECTED` edits + `/resubmit/`, file `s3_key` resource-path/extension rejection (`400`/`415`), `AVAILABLE` with `SKIPPED` vs `QUARANTINED`/`INFECTED` (`403 DOCUMENT_QUARANTINED`), unchanged-file `PATCH` safety.
- **Innovation & Prototypes:** `TRL` bounds (`0`, `1`, `9`, `10`), `IncubationStage` & `PrototypeStatus`, `INNOVATION`-only prototype enforcement (`FACULTY_RESEARCH`/`STUDENT_PROJECT` rejected with `400`), `GOV-004` non-`DRAFT` `INNOVATION` blocker preserved (`403`), missing `1:1` extension fail-closed `404`, `CANCELLED`/`REJECTED` project rejection (`409`), photo `s3_key`/image-extension checks, unlinked `_INNOVATION_RESOURCE_TYPES` & `_PATENT_WRITE_PERMS` document authorization fixes (`documents.py`).
- **Profile Aggregation & Permissions:** Scoped `get_faculty_profile()` regression tests (`TENANT`, `CAMPUS`, `DEPARTMENT`, `OWNED_ONLY`) verifying `pub_agg` & `patent_agg` honor caller `ScopeResolver`; `SubscriptionActiveWriteRequired`; `GOV-015` disabled.

### Real PostgreSQL 16 / RLS tests (`tests/test_phase5_m56_postgres.py`)
- Non-superuser `labops_app` inside explicit `tenant_context()`.
- Cross-tenant `404` vs same-tenant out-of-scope `403` matrix across `TENANT`, `CAMPUS`, `DEPARTMENT`, `OWNED_ONLY` for `faculty_member`, `department_head`, `research_coordinator`, and `research_director`.
- Migration `0005 -> 0006` forward (including preflight failure when seeded dirty duplicates exist, and success on clean populated tables), rollback `0006 -> 0005`, re-apply `0005 -> 0006`, composite FKs, and `FORCE RLS`.
- PG16 constraint enforcement: `chk_pub_authors_exact_one_identity`, `uq_pub_authors_order`, `uq_pub_authors_member`, `uq_pub_authors_student`, `uq_pub_authors_corresponding`, `chk_publications_year_bounds`, `uq_publications_tenant_doi_lower`, `uq_patents_tenant_jur_app_num`.
- Concurrency barriers (`ThreadPoolExecutor` + PG row locks): competing `/verify/` serialization, concurrent `PATCH` + author replacement atomicity, stale `expected_updated_at` (`409`), concurrent `FileRecord` attachment lock, and `VERIFIED` patent prosecution update + `/resubmit/` serialization.

### CI gates
- Ruff format/lint, Mypy strict, `import-linter` (5/5 contracts), Bandit, `pip-audit`, `makemigrations --check --dry-run`.
- `drf-spectacular --validate --fail-on-warn` verifying zero enum collisions across `ENUM_NAME_OVERRIDES`; `openapi-v1.yaml` and `frontend/lib/api/generated/v1.ts` in sync.
- Full offline + PG16 suite with `apps.researchops` branch coverage **>= 85%**.
- Frontend Prettier/ESLint/TypeScript/Vitest/Next build + Gitleaks + Redis + Phase 0–3 Playwright smoke & accessibility gates remain green.

---

## 8. Explicit exclusions, governance boundaries & approved PO baseline

### Governance & scope boundaries preserved unchanged

| Item | Mandatory M5.6 boundary |
|---|---|
| `GOV-003` (Capacity & Numeric Caps) | Preserved untouched; no numeric caps or pricing values introduced. |
| `GOV-004` (Separated Quotas & `INNOVATION` Blocker) | `FACULTY_RESEARCH` (`max_research_projects`), `STUDENT_PROJECT` (`max_student_projects`), and blocked non-`DRAFT` `INNOVATION` projects (`403 GOVERNANCE_POLICY_PENDING`) preserved untouched. |
| `GOV-015` (Proposed RBAC `.view` Permissions) | `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`; zero proposed `.view` permissions activated or created. |
| `GOV-024` (Minor Data & `ADR-003` Non-Login Students) | No student accounts, zero `max_staff_users` consumption, minimized student PII in author responses and audit logs, no under-18 onboarding workflow. |
| `GOV-036` (Foundational `ResearchProject` Contract) | Existing `ResearchProject` table/lifecycle and `0001`–`0005` migrations preserved untouched. |
| `PSC-04` (`patent_inventors`) & `PSC-05` (`prototype_test_logs`, `project_documents.prototype_id`) | Deferred `P1`; retain single `lead_inventor_membership_id` and single `photo_file_id` + `project_documents`. |
| M5.7 Dashboard, `/projects/` & `/faculty-profiles/` URLs & FE UI | No `/researchops/dashboard/`, no `/researchops/*` frontend workspace, no unscheduled M5.2 URL exposure (`API` TS codegen sync only). |
| IndustryOps (`collaboration_outcomes`), P1 Notifications & Deployments | Out of scope; no production/staging deployment or unapproved PR merge. |

### Approved Product Owner Decisions Incorporated (`PO-M56-01`–`PO-M56-06`)

| Decision ID | Approved Resolution (`2026-12-11`) |
|---|---|
| **`PO-M56-01`** | Prototypes permitted strictly under `INNOVATION` projects (`project_type == INNOVATION`); `GOV-004` non-`DRAFT` restrictions preserved untouched. |
| **`PO-M56-02`** | Document `GET`/`PATCH projects/{project_id}/innovation/` and split `projects/{project_id}/prototypes/{prototype_id}/` in `API_SPECIFICATION.md §5.2`; keep `/projects/`, `/faculty-profiles/`, and `/student-profiles/` deferred to M5.7. |
| **`PO-M56-03`** | Verified patent bibliographic/structural/document fields stay locked (`409`); audited prosecution updates (`status`, `patent_number`, `grant_date`) remain allowed without removing `VERIFIED` status. |
| **`PO-M56-03b`** | `REJECTED` publications and patents are editable via `PATCH` (without altering status) and explicitly resubmitted via controlled `REJECTED -> SUBMITTED` transition (`POST .../resubmit/`), preserving rejection & edit history in `AuditLog`. |
| **`PO-M56-04`** | Enforce DB-backed constraints (with preflight duplicate detection in `0006`): case-insensitive unique non-empty DOI (`uq_publications_tenant_doi_lower`), normalized `(tenant_id, jurisdiction, application_number)` uniqueness (`uq_patents_tenant_jur_app_num`), and at most one `is_corresponding=True` author (`uq_pub_authors_corresponding`). |
| **`PO-M56-05`** | Student co-authors allowed for `ACTIVE`, `GRADUATED`, and `ALUMNI`; `WITHDRAWN` blocked. |
| **`PO-M56-06`** | Use dot-delimited M5.6 audit event names under `researchops.publication.*`, `researchops.patent.*`, `researchops.innovation.*`, and `researchops.prototype.*`. |

---

## 9. Implementation sequence and PR boundaries

1. **M5.6.0 — Finalize Documentation & Baseline Sync (`PR #12`):** Reconcile `M5_6_IMPLEMENTATION_PLAN.md`, `API_SPECIFICATION.md`, `RESEARCHOPS_SPECIFICATION.md`, `DATA_DICTIONARY.md`, `DATABASE_CONSTRAINTS.md`, `ACCEPTANCE_CRITERIA.md`, `EPICS_USER_STORIES.md`, and `DOCUMENTATION_INDEX.md` on `docs/researchops-m5.6-implementation-plan` (keep documentation logically separated; do not merge PR #12 without explicit owner approval).
2. **M5.6.1 — Schema & Security Foundation (`feat/researchops-m5.6-publications-patents-innovation`):** Add `0006_researchops_m56_schema_and_constraints` (with preflight checks) & model updates; fix `get_faculty_profile()` scoped publication/patent aggregates (`profiles.py`) and `documents.py` authorization/path/extension defects; verify forward/rollback/re-apply on PG16.
3. **M5.6.2 — Publications & Ordered Authors (`M5.6-A`):** Implement publication CRUD, ordered author atomic replacement, student eligibility, DOI uniqueness, max-1 corresponding author constraint, `/verify/`, `/resubmit/`, creator/author no-self-verification, and unit/PG16 tests.
4. **M5.6.3 — Patents (`M5.6-B`):** Implement patent CRUD, creator/verifier provenance, normalized `(jurisdiction, application_number)` uniqueness, document validation, verified bibliographic locking + audited prosecution updates, `/verify/`, `/resubmit/`, and unit/PG16 tests.
5. **M5.6.4 — Innovation & Prototypes (`M5.6-C` & `M5.6-D`):** Implement `InnovationProject` TRL/stage endpoints and `INNOVATION`-only `PrototypeRecord` endpoints with parent-first locking and `GOV-004`-safe tests.
6. **M5.6.5 — Contract Synchronization & Final Verification:** Register all 5 enums in `ENUM_NAME_OVERRIDES`, regenerate/validate `openapi-v1.yaml` and `frontend/lib/api/generated/v1.ts`, verify full unit + PG16 + CI suites (`>= 85%` ResearchOps branch coverage), and complete independent security review before requesting merge authorization.

---

## 10. Acceptance and exit criteria

M5.6 is complete only when all of the following are evidenced on `feat/researchops-m5.6-publications-patents-innovation`:

- **`AC-RES-06` & `US-RES-05` pass:** publications (with ordered authors, `<= 1` corresponding author, unique DOI, `ACTIVE`/`GRADUATED`/`ALUMNI` student co-authors), patents (with unique normalized `(jurisdiction, application_number)`, creator/verifier provenance, PDF attachments, `VERIFIED` bibliographic locking + prosecution updates), `INNOVATION` TRL updates, and `INNOVATION`-only prototypes work end-to-end; coordinators verify (`SUBMITTED -> VERIFIED | REJECTED`) and submitters resubmit (`REJECTED -> SUBMITTED` via `/resubmit/`); faculty/creators/authors/lead-inventors cannot self-verify.
- **Database constraints & reversible migration `0006` verified on PG16:** preflight duplicate checks, forward `0005 -> 0006`, populated rollback `0006 -> 0005`, re-apply `0005 -> 0006`, `FORCE RLS`, composite FKs, and all new constraints pass under non-superuser `labops_app`.
- **Security & pre-existing defects resolved:** `get_faculty_profile()` aggregates strictly inside `ScopeResolver`; `documents.py` permission/path/extension checks pass; cross-tenant `404` vs same-tenant `403`, `expected_updated_at` (`409`), optional `Idempotency-Key`, dot-delimited `AuditLog` trails, and `SubscriptionActiveWriteRequired` pass real PG16 concurrency and isolation tests.
- **Contracts & CI green:** `ENUM_NAME_OVERRIDES` updated, `openapi-v1.yaml` and `frontend/lib/api/generated/v1.ts` synced without warnings, full CI passes with `apps.researchops` branch coverage >= 85%.
- **Governance & PR boundaries preserved:** `GOV-003`, `GOV-004`, `GOV-015`, `GOV-024`, `GOV-036`, `PSC-04`, `PSC-05`, M5.7 exclusions, historical migrations `0001`–`0005`, and unmerged/undeployed PR gates remain strictly intact.
