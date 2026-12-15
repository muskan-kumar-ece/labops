# LabOps Phase 6 — M6.2 Implementation Report (Company Portfolio)

> **Milestone:** Phase 6 — `M6.2` Company Portfolio (`AC-IND-01`: Companies, Contacts, Interactions & `D-04` Documents)
> **Worktree & Branch:** `C:/workflow/procamp-m62` · `feat/industryops-m6.2-company-portfolio`
> **Base Commit:** `95961e4dde72a17a16035c79023ac0ce077aea57`
> **Report Date:** `2026-12-15`
> **Verification Verdict:** **Offline Backend, OpenAPI/TypeScript Sync, Vitest (`96/96`), Lint, Mypy, Security Static Scans & Next.js Production Build PASSED Locally; PostgreSQL 16 (`test_phase6_m62_postgres.py`) and Full-Stack Playwright/Axe (`phase6-m62-companies.spec.ts`) Suites Are Implemented & Collected — Awaiting Authorized Push / CI Execution (No Local PG16/Redis Instance Installed on Host)**

---

## 1. Milestone Scope & Implemented Deliverables

M6.2 delivers the complete Phase-6 Company Portfolio vertical (`AC-IND-01`, `M6-PO-04` Option A, and `D-04`), keeping `M6.3`–`M6.8` (MoUs, internships, visits, expert sessions, sponsored projects, outcomes, and `/industryops/dashboard/`) outside this milestone and requiring **zero database migrations** (building directly on the M6.1 `0001_initial` and `0002_industryops_constraints_rls_and_triggers` schema).

### Backend Modules (`backend/`)
- **Domain Exceptions (`apps/industryops/exceptions.py`):** `DuplicateResourceError` (`409 DUPLICATE_RESOURCE`), `InvalidStateTransitionError` (`409 INVALID_STATE_TRANSITION`), and `ResourceInUseError` (`409 RESOURCE_IN_USE`).
- **Quota Enforcement & Read Selector (`apps/industryops/quota_guards.py`):**
  - Preserves `COMPANY_QUOTA_KEY = "max_companies"` and `count_billable_companies()` (`PROSPECT` + `ACTIVE`, excluding `INACTIVE`).
  - Adds fail-closed `assert_company_quota()` enforcing active `tenant_context()`, registered quota provider & counter (`503 SERVICE_UNAVAILABLE` otherwise), and `@transaction.atomic()` advisory lock via `assert_entitlement_quota(..., fail_closed=True)` against DB-backed `subscription_entitlements` (supporting add-on `limit_value` expansion without tier upgrade and preserving `GOV-003` pending numeric limits/pricing). Both `DatabaseCommercialQuotaProvider.check_and_reserve_quota()` (`apps/subscriptions/services.py`) and `get_company_quota_status()` explicitly fail closed on malformed `limit_value` (`None`, `bool`, non-`int`, or negative values).
  - Adds `get_company_quota_status()` returning safe company capacity readout without billing pricing secrets.
- **Scoped Access, `ScopeResolver` & PII Hygiene (`apps/industryops/services/access.py`):**
  - Fail-closed `require_matching_tenant()`, `require_writable_subscription()`, `require_active_membership()`, `assert_expected_updated_at()` (`409 CONFLICT`), and `run_model_clean()`.
  - Indirect `ScopeResolver` semantics for `Company` (which has no `campus_id`/`department_id` column):
    - `TENANT`: full tenant access.
    - `OWNED_ONLY`: restricted to `owner_membership_id == caller.membership.id`.
    - `CAMPUS` / `DEPARTMENT`: resolved via `owner_membership_id -> Membership.(primary_campus_id | primary_department_id)`, excluding unscoped `NULL`-owner rows fail-closed (re-verified across multi-campus/multi-dept callers, unset `primary_*`, inactive/out-of-tenant owner rejection, and missing scope fail-closed consistency with `LabOps`/`ResearchOps`).
    - Non-`TENANT` company creation auto-defaults omitted `owner_membership_id` to `actor_membership.id` (when in scope) and blocks clearing/assigning owners outside scope.
  - `mask_contact_audit_changes()` strips raw corporate `email` and `phone` strings, writing only boolean/change indicators (`email_updated`, `phone_updated`, `has_email`, `has_phone`) into `audit_logs.changes` (`SECURITY_SPECIFICATION.md §26`, `DATA_PRIVACY.md §5`).
- **Company CRUD & Lifecycle (`apps/industryops/services/companies.py`):**
  - `create_company()` validates `PROSPECT` | `ACTIVE` initial statuses, normalizes whitespace, checks `max_companies` quota under lock, prevents normalized case/trim duplicates (`LOWER(BTRIM(name))`, `409 DUPLICATE_RESOURCE` pre-check + inner savepoint `IntegrityError`), and logs `industryops.company.created`.
  - `update_company()` locks the company row (`SELECT FOR UPDATE`), checks `expected_updated_at`, enforces `max_companies` quota (`delta=1`) only on `INACTIVE -> PROSPECT | ACTIVE` reactivation (`PROSPECT <-> ACTIVE` and deactivation `-> INACTIVE` never over-charge or block freeing slots), preserves all history on `INACTIVE`, and logs `industryops.company.updated` / `industryops.company.status_changed`.
- **Non-Login B2B Contacts (`apps/industryops/services/contacts.py`):**
  - `create_company_contact()` & `update_company_contact()` lock the parent `Company` + target contact inside `@transaction.atomic()`.
  - Enforces at most one active primary contact (`uq_company_contacts_primary`) via atomic demotion of prior active primaries.
  - Soft deactivation (`is_active=false`) atomically clears `is_primary=false`, blocks explicit `is_active=false` + `is_primary=true` (`400`), and raises **`409 RESOURCE_IN_USE`** (`ResourceInUseError`) when the contact is referenced by `CompanyInteraction`.
- **Create-Only Interactions (`apps/industryops/services/interactions.py`):**
  - `log_company_interaction()` appends chronological `CALL`, `EMAIL`, `MEETING`, `CAMPUS_VISIT`, or `FOLLOW_UP` logs, validates optional `contact_id` belongs to `(tenant_id, company_id)` (`404`) and `is_active=true` (`400`), records `logged_by_membership_id`, and exposes zero `PUT`/`PATCH`/`DELETE` routes (`405`).
- **`D-04` Document Fix & Company Documents (`apps/documents/validators.py`, `apps/documents/services.py`, `apps/documents/views.py`, `apps/industryops/apps.py`, `apps/industryops/services/documents.py`):**
  - Added `"industryops.sponsored_projects.manage"` to `MODULE_UPLOAD_PERMISSIONS[DocumentModule.INDUSTRYOPS]` (`MODULE_VIEW_PERMISSIONS` unpacks it automatically).
  - Registered `authorize_industryops_document_access` in `IndustryOpsConfig.ready()` via `register_module_document_authorizer` alongside the `MAX_COMPANIES` usage counter.
  - Enforced resource-specific write RBAC consistently across presign, confirmation, and attachment: `CompanyDocumentUploadUrlView` and `create_company_document_upload_url()` require `COMPANY_WRITE_PERMISSIONS` (`industryops.companies.manage`), `authorize_industryops_document_access(write=True)` maps `company` -> `.companies.manage`, `mou` -> `.mous.manage`, `sponsored_project` -> `.sponsored_projects.manage`, `internship` -> `.internships.manage` and rejects blank/unknown `resource_type` fail-closed (`400`), `_parse_industryops_s3_key()` / `_extract_s3_resource_type()` enforce canonical 5-segment storage keys (`tenants/{tenant_uuid}/industryops/{safe_resource_type}/{object_name}`) and reject malformed keys/identifiers, `confirm_uploaded_document()` unconditionally invokes `authorize_industryops_document_access` for `DocumentModule.INDUSTRYOPS` even when `caller_scope` or extracted resource type is missing/empty (while preserving existing LabOps/ResearchOps confirmation behavior), `DocumentConfirmView.post` & `coerce_domain_uuid()` fail closed on missing context (`403`) or malformed UUIDs (`400`), and `attach_company_document()` independently validates both `mou_id` and `sponsored_project_id` permissions when both FKs are supplied.
  - Implemented `validate_industryops_file_for_linking()` (blocks `QUARANTINED`/`INFECTED` with `403 DOCUMENT_QUARANTINED`, non-`INDUSTRYOPS` or `PENDING_UPLOAD`, disallowed extensions/resource prefixes, duplicate attachment with `409 DUPLICATE_RESOURCE`, and unlinked non-`TENANT` cross-user files) and `create_company_document_download_url()` (signed 60–300s private URLs).
- **Selectors, Serializers, Views, URLs & OpenAPI (`apps/industryops/selectors.py`, `serializers.py`, `views.py`, `urls.py`, `config/urls.py`, `config/settings/base.py`, `schema/openapi-v1.yaml`):**
  - Batched O(1) enrichment queries (`enrich_companies`, `enrich_company_interactions`, `enrich_company_documents`) preventing N+1 loops and withholding B2B contact `email`/`phone` from interaction payloads.
  - Mounted `/api/v1/industryops/` routes:
    - `GET /api/v1/industryops/companies/quota/`
    - `GET /api/v1/industryops/members/`
    - `GET / POST /api/v1/industryops/companies/` (optional `Idempotency-Key`, `LabOpsPagination`)
    - `GET / PATCH /api/v1/industryops/companies/{company_id}/` (detail `GET` enforces `_assert_supported_query_params(request, allowed=frozenset())`)
    - `GET / POST /api/v1/industryops/companies/{company_id}/contacts/` (optional `Idempotency-Key`)
    - `GET / PATCH /api/v1/industryops/companies/{company_id}/contacts/{contact_id}/` (detail `GET` enforces `_assert_supported_query_params(request, allowed=frozenset())`)
    - `GET / POST /api/v1/industryops/companies/{company_id}/interactions/` (optional `Idempotency-Key`)
    - `POST /api/v1/industryops/companies/{company_id}/documents/upload-url/`
    - `GET / POST /api/v1/industryops/companies/{company_id}/documents/` (optional `Idempotency-Key`)
    - `GET /api/v1/industryops/companies/{company_id}/documents/{document_id}/download-url/`
  - Registered `CompanyStatusEnum` and `InteractionTypeEnum` in `SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]` and regenerated `backend/schema/openapi-v1.yaml`.

### Frontend Modules (`frontend/`)
- Generated OpenAPI TypeScript contract (`lib/api/generated/v1.ts`) and typed API helpers (`lib/api/industryops.ts`).
- Protected SSR routes under `/industryops` and `/industryops/:path*` in `proxy.ts`.
- Added permission-gated `"Industry Partners"` (`/industryops/companies`) navigation item in `components/layout/AppShell.tsx`.
- Built partner directory `/industryops/companies` (`app/(platform)/industryops/companies/page.tsx`) with live `QuotaUsageStrip`, filters (`search`, `status`, `industry_sector`), server pagination, permission-aware controls, and lifecycle modals (`CompanyDialogs.tsx`).
- Built partner workspace `/industryops/companies/[id]` (`app/(platform)/industryops/companies/[id]/page.tsx`) with KPI summary cards, quota indicator, Overview tab, B2B Contacts directory drawer & `409 RESOURCE_IN_USE` deactivation dialog (`CompanyContactsTab.tsx`), create-only Chronological Interactions feed & logger drawer (`CompanyInteractionsTab.tsx`), and private S3 Documents tab (`CompanyDocumentsTab.tsx`, aligned to `canManageDocs = canManageCompany` matching `industryops.companies.manage`).
- Extended E2E dynamic provisioning helpers (`e2e/helpers/auth.ts`, `e2e/helpers/provision_e2e_user.py`) cleanly for `industry_relations_officer` and `placement_officer`.

---

## 2. Final Security Gate — Document Confirmation Hardening

- **Root Cause Identified:** In `confirm_uploaded_document()` (`backend/apps/documents/services.py`), invoking `_MODULE_DOCUMENT_AUTHORIZERS[record.module]` was previously gated on `if authorizer is not None and caller_scope is not None:` and `if extracted_rtype:`, allowing IndustryOps confirmation to skip resource-level authorization if `caller_scope` were absent or if `s3_key` omitted/mangled its resource segment; additionally, `DocumentConfirmView.post` (`views.py`) used `assert` for context checks, `FileRecord.uploaded_by_membership_id=None` wasn't explicitly rejected for IndustryOps, and `coerce_uuid()` raised unhandled `ValueError` (`500`) on malformed UUID identifiers rather than `400 VALIDATION_ERROR`.
- **Final Resolution:**
  1. `confirm_uploaded_document()` now enforces non-null tenant/record-tenant/membership context, non-null uploader attribution (`uploaded_by_membership_id`) on IndustryOps records, and **unconditionally** invokes the registered `DocumentModule.INDUSTRYOPS` authorizer (`authorize_industryops_document_access`) without skipping on `caller_scope is None` or empty extracted resource types — while preserving existing `LabOps`, `ResearchOps`, `Billing`, and `Reports` confirmation behavior.
  2. `authorize_industryops_document_access()` and `_parse_industryops_s3_key()` validate `caller_scope` (`403`), `caller_membership_id` & `scope.membership` consistency (`403`), canonical 5-segment storage keys (`tenants/{tenant_uuid}/industryops/{safe_resource_type}/{object_name}`), tenant UUID alignment (`403` on cross-tenant keys), resource-specific write RBAC (`403`), cross-company linked `AVAILABLE` re-confirm isolation (`403`), and missing/empty/unknown/malformed storage keys (`400`) without consulting untrusted client request bodies.
  3. `coerce_domain_uuid()` (`apps/documents/validators.py`) + explicit runtime context guards in `DocumentConfirmView.post` map malformed UUIDs cleanly to `400 VALIDATION_ERROR` and missing context to `403`.
  4. Verified by new real-boundary regression test `test_m62_final_security_gate_document_confirmation` (`tests/test_phase6_m62_unit.py`, covering all 11 positive/negative scenarios) and added PG16 negative confirmation assertions in `tests/test_phase6_m62_postgres.py`.

---

## 3. Governance, Security & Scope Compliance Matrix

| Control / Governance Gate | M6.2 Implementation & Evidence |
|---|---|
| `M6-PO-04` Option A (Company Quota) | `PROSPECT` & `ACTIVE` count toward `max_companies`; `INACTIVE` excluded with full history retained; quota enforced with PG advisory lock on `POST` creation and `PATCH` `INACTIVE -> PROSPECT | ACTIVE`; contacts consume 0 slots; limits read dynamically from `subscription_entitlements` (supporting add-ons without tier change). |
| `GOV-003` (Numeric Limits & Pricing) | Zero hardcoded tier quotas or add-on prices introduced; fail closed when `max_companies` entitlement is unconfigured or quota provider is unavailable. |
| `GOV-015` (Disabled Proposed RBAC View Perms) | `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False` preserved; no `catalog.py` edits; no `.view` permissions invented (`openapi-v1.yaml` free of proposed permissions). |
| `GOV-024` & `M6-PO-06` (Student PII) | Zero student fields, endpoints, or student-portal logic added in M6.2. |
| `ADR-009` (No External Partner Portal) | B2B `company_contacts` have no `user_id`, password, session, or login flow. |
| `D-04` (Document Authorization) | `"industryops.sponsored_projects.manage"` added to `MODULE_UPLOAD_PERMISSIONS[DocumentModule.INDUSTRYOPS]`; `authorize_industryops_document_access` registered on `IndustryOpsConfig.ready()`. |
| `SECURITY_SPEC §26` & `DATA_PRIVACY §5` | Unmasked B2B contact `email` and `phone` explicitly excluded from `audit_logs.changes`, interaction API payloads, and structured logs. |
| Cross-Module Boundaries (`GOV-034`) | `lint-imports` verifies 5/5 contracts kept, zero direct `labops` imports in `industryops` and zero reverse imports from `researchops`. |
| Migrations & Historical Integrity | `0` new migrations; `0001_initial` and `0002_industryops_constraints_rls_and_triggers` untouched. |

---

## 4. Verification Results (Observed After Final Code Edits)

### Backend Static, Schema & Unit Checks (Executed Locally in `C:/workflow/procamp-m62/backend`)
- `manage.py check`: **PASS** (`0` issues, `5` silenced).
- `manage.py makemigrations --check --dry-run`: **PASS** (`No changes detected`; `default` DB connection unavailable on host emitted expected warning cleanly).
- `manage.py spectacular --validate --fail-on-warn`: **PASS** (`0` errors, `0` warnings; `OPENAPI_MATCH=True` exact match with `schema/openapi-v1.yaml`).
- `ruff format --check .`: **PASS** (`311 files already formatted`).
- `ruff check .`: **PASS** (`All checks passed`).
- `mypy config apps tests/test_phase6_m62_unit.py tests/test_phase6_m62_postgres.py`: **PASS** (`Success: no issues found in 249 source files`).
- `lint-imports`: **PASS** (`Analyzed 234 files, 815 dependencies`; `Contracts: 5 kept, 0 broken`).
- `bandit -r config apps/industryops apps/documents apps/subscriptions -c pyproject.toml`: **PASS** (`0` issues identified across `11,488` lines scanned).
- Targeted regression batch (`pytest tests/test_phase6_m62_unit.py tests/test_phase6_m61_unit.py tests/test_phase3_documents_unit.py tests/test_phase3_remediation_regressions_unit.py tests/test_phase4_m44_unit.py tests/test_phase5_m56_unit.py -k "not postgres_rls"`): **PASS** (`59 passed in 10.34s`).
- `pytest -m "not postgres_rls and not cloud_live" --cov=apps/industryops --cov-branch --cov-fail-under=85`: **PASS** (`354 passed, 53 deselected` across offline unit/API suites; `23 passed` across `test_phase6_m61_unit.py` + `test_phase6_m62_unit.py`; `apps/industryops` branch coverage = **`92.33%`** against `85%` `GOV-014` threshold).
- `pytest --collect-only -q tests/test_phase6_m61_postgres.py tests/test_phase6_m62_postgres.py`: **3 tests collected** cleanly (`1` M6.1, `2` M6.2).

### Frontend Static, Unit, Build & E2E Collection Checks (Executed Locally in `C:/workflow/procamp-m62/frontend`)
- `openapi-typescript ../backend/schema/openapi-v1.yaml` sync verification: **PASS** (`TS_SYNC_MATCH=True`; no frontend files changed during Final Security Gate).
- `prettier --check` on all 14 M6.2 new/modified frontend TS/TSX files: **PASS** (`All matched files use Prettier code style`). *(Note: repo-wide `npm run format:check` exited `1` warning on CRLF vs LF line endings in 128 untouched Windows checkout files not modified in M6.2.)*
- `npm run lint`: **PASS** (`eslint .`, `0` errors / `0` warnings).
- `npm run typecheck`: **PASS** (`next typegen && tsc --noEmit`).
- `npm test`: **PASS** (`Test Files: 14 passed (14)`, `Tests: 96 passed (96)`, including `5` M6.2 tests in `tests/phase6-m62-companies.test.tsx`).
- `npm run build`: **PASS** (Next.js `16.4.6` production build compiled all routes including `/industryops/companies` and `/industryops/companies/[id]`).
- `npx playwright test e2e/phase6-m62-companies.spec.ts --list`: **4 tests collected** (`desktop-chromium` + `mobile-chromium`).

### Checks NOT Executed Locally (Pending CI / Owner Push Authorization)
- **PostgreSQL 16 Runtime Integration & Concurrency (`tests/test_phase6_m62_postgres.py` + `tests/test_phase6_m61_postgres.py`):** **NOT EXECUTED LOCALLY** — no PostgreSQL 16 service, `psql`, `docker`, or WSL distribution is installed on this Windows host. Tests are authored, type-checked with Mypy, and collected (`2 tests collected` in `test_phase6_m62_postgres.py`), and are automatically included in CI Stage 8 (`pytest --reuse-db tests/test_phase6_*.py`).
- **Live Full-Stack Playwright + Axe E2E (`frontend/e2e/phase6-m62-companies.spec.ts`):** **NOT EXECUTED LOCALLY** — requires live PostgreSQL 16 + Redis + Django + Next.js CI environment (`isDynamicProvisioningAvailable()`). Collected cleanly (`4` tests across desktop and mobile viewports) for CI execution upon authorized push.

---

## 5. Documentation Synchronized
- `docs/04-modules/INDUSTRYOPS_SPECIFICATION.md` (`§5.1` scope, helpers, `D-04`)
- `docs/05-api/API_SPECIFICATION.md` (`§6.1` M6.2 endpoints, query allowlists, `409 RESOURCE_IN_USE`, `upload-url/` & `download-url/`)
- `docs/09-quality/ACCEPTANCE_CRITERIA.md` (`AC-IND-01` honest local status & details)
- `docs/09-quality/TESTING_STRATEGY.md` (Journey #15 M6.2 boundary)
- `docs/11-project-management/IMPLEMENTATION_ROADMAP.md` (`PHASE-6` status updated for M6.1 verified & M6.2 implemented locally)
- `docs/11-project-management/PRODUCTION_READINESS_CHECKLIST.md` (`PRC-04-02`, `PRC-09-01`, execution gate tallies)
- `docs/00-project-foundation/DOCUMENTATION_INDEX.md` (M6.0 status + M6.2 report row)
- `docs/11-project-management/M6_2_IMPLEMENTATION_REPORT.md` (this report)

---

## 6. Repository Safety & Boundary Verification
- All work performed strictly inside `C:/workflow/procamp-m62` on branch `feat/industryops-m6.2-company-portfolio`.
- Protected worktrees (`C:/workflow/procamp`, `C:/workflow/procamp-m60`, `C:/workflow/procamp-m61`) remained untouched.
- Zero commits, pushes, PR creations/updates, merges, rebases, or deployments performed; awaiting Product Owner review and explicit push authorization.
