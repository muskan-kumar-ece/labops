# LabOps — ResearchOps M5.7 Stage 1 Independent Review Remediation Report

- **Repository:** `muskan-kumar-ece/labops`
- **Pull Request:** [#15 — `feat(researchops): M5.7 Stage 1 backend core APIs, hardening & dashboard`](https://github.com/muskan-kumar-ece/labops/pull/15) (`MERGED` to `main`)
- **Branch:** `feat/researchops-m5.7-api-dashboard`
- **Previously Reviewed Stage 1 Baseline SHA:** `d8fd8fa728c2aa52c41571e56a9c677fbd420418`
- **Stage 1 Code + Test Remediation Commit SHAs:** `f80327fb185f1c2b64c29febd8f5b8221935c7b9`, `f57a08a4f104f8cc6622d7c71c462a222f789b3c`, `8312bc0a8d0d567975652deaf091e9afc19b0d84`
- **`OWNED_ONLY` Project Creation HIGH-Severity Remediation Commit SHA:** `077b0f8b0ef0e019f1de55b9c01bfb20cfbcb217`
- **Status:** Backend remediation merged in PR #15; M5.7 frontend subsequently merged in PR #16. Exact-head and post-merge CI evidence is recorded below and in the M5.8 formal closure report. No production deployment performed.

---

## 1. Original Independent Review Findings

The independent review comment on PR #15 (`d8fd8fa728c2aa52c41571e56a9c677fbd420418`) flagged two blockers prior to merge:

1. **[HIGH] `OWNED_ONLY` profile reads do not bind profile campus/department placement to the caller's scope (`backend/apps/researchops/services/profiles.py`):**
   - `_filter_students_by_scope()` and `_assert_student_in_scope()` granted read access based on project participation without intersecting/checking the student profile's `campus_id` and `department_id` against the caller's assigned `OWNED_ONLY` scope placement.
   - Faculty profile list/detail paths passed `owner_fields=("membership_id",)` / `owner_attrs=("membership_id",)` to `ScopeResolver`, which treated ownership as sufficient under `OWNED_ONLY` and bypassed campus/department placement verification required by Approved Gate #4.
2. **[MEDIUM] Student `email` / `phone` prohibition enforced only at the HTTP serializer boundary (`backend/apps/researchops/services/profiles.py`, `backend/tests/test_phase5_m57_unit.py`):**
   - HTTP serializers rejected student contact inputs, but `create_student_profile()` and `update_student_profile()` still accepted, validated, and persisted `email` and `phone` when invoked directly at the Python service layer, conflicting with Approved Gate #1 and `GOV-024`.

---

## 2. Root Cause Analysis

1. **`OWNED_ONLY` Placement Bypass (`apps/permissions/evaluator.py` + `apps/researchops/services/profiles.py`):**
   - `ScopeResolver.filter_queryset()` and `ScopeResolver.allows_object()` in [`backend/apps/permissions/evaluator.py`](../../backend/apps/permissions/evaluator.py) prioritize ownership matching over campus/department filtering when `scope_level == ScopeLevel.OWNED_ONLY`.
   - While write/move validation used `_assert_campus_department_with_owned_scope()`, list/detail/update/candidate paths in `profiles.py` relied directly on `ScopeResolver` (or skipped placement checks for `OWNED_ONLY` student participation queries), allowing an `OWNED_ONLY` user associated with a project or own faculty record placed outside their assigned `(campus_id, department_id)` to enumerate or read/update out-of-placement profiles or bypass via query parameters.
2. **Service-Layer Contact Field Persistence (`apps/researchops/services/profiles.py`):**
   - Previous M5.2 service signatures on `create_student_profile()` and `update_student_profile()` accepted, validated (`validate_student_email` / `validate_student_phone`), and saved `email` / `phone`, and `update_student_profile()` emitted redacted diffs (`{"old": "<REDACTED>", "new": "<REDACTED>"}`). M5.7 Gate #1 restricted collection/storage pending `GOV-024` legal review, initially blocking `email`/`phone` only in DRF serializers.

---

## 3. Files Changed Across Remediation Commits

Code and test remediation spans commits `f80327fb185f1c2b64c29febd8f5b8221935c7b9` and `f57a08a4f104f8cc6622d7c71c462a222f789b3c` across **6 files**:

| File | Scope / Role | Commit(s) |
|---|---|---|
| [`backend/apps/researchops/services/profiles.py`](../../backend/apps/researchops/services/profiles.py) | `OWNED_ONLY` campus/department placement helpers & enforcement across faculty/student/candidate services + `GOV-024` service-boundary rejection in `create_student_profile` & `update_student_profile` | `f80327fb` |
| [`backend/tests/test_phase5_m57_unit.py`](../../backend/tests/test_phase5_m57_unit.py) | Unit regression matrix for service-boundary `email`/`phone` rejection (`""`, `None`, non-empty) + `OWNED_ONLY` faculty/student list/detail/update & `?campus_id=`/`?department_id=` tampering | `f80327fb` |
| [`backend/tests/test_phase5_m57_postgres.py`](../../backend/tests/test_phase5_m57_postgres.py) | Real PostgreSQL 16 + FORCE RLS integration test `test_m57_pg16_owned_only_placement_and_student_pii_service_boundaries` + `SubscriptionEntitlement` fixture key fix (`entitlement_key`) | `f80327fb`, `f57a08a4` |
| [`backend/tests/test_phase5_m52_unit.py`](../../backend/tests/test_phase5_m52_unit.py) | Updated legacy M5.2 unit expectations to assert `GOV-024` service-level rejection on `create_student_profile` and `update_student_profile` | `f80327fb` |
| [`backend/tests/test_phase5_m52_postgres.py`](../../backend/tests/test_phase5_m52_postgres.py) | Updated M5.2 PG16 student fixture and added PG16 `GOV-024` service-boundary rejection assertions with zero-write & audit checks | `f80327fb` |
| [`backend/tests/test_phase5_m54_postgres.py`](../../backend/tests/test_phase5_m54_postgres.py) | Updated M5.4 PG16 fixture away from deprecated student `email`/`phone` creation args and replaced empty-string `stu.email` notification assertion with an explicit private marker + empty-field assertions | `f80327fb`, `f57a08a4` |
| [`docs/11-project-management/M5_7_REVIEW_REMEDIATION_REPORT.md`](./M5_7_REVIEW_REMEDIATION_REPORT.md) | This verification & remediation closure report (docs-only follow-up commit atop `f57a08a4f104f8cc6622d7c71c462a222f789b3c`) | Follow-up docs commit |

Zero database migrations were modified or added (`0001`–`0006` remain untouched). Zero OpenAPI schema or TypeScript contract drift occurred.

---

## 4. Implementation Details

### A. Finding 1 (HIGH) — `OWNED_ONLY` Profile & Candidate Scope Enforcement

Implemented in [`backend/apps/researchops/services/profiles.py`](../../backend/apps/researchops/services/profiles.py):

- **Shared fail-closed placement helpers:**
  - [`_has_owned_scope_placement()`](../../backend/apps/researchops/services/profiles.py#L316-L327): Requires non-null `campus_id` and `department_id` to both belong to the caller's `scope.campus_ids` and `scope.department_ids`.
  - [`_filter_owned_scope_placement()`](../../backend/apps/researchops/services/profiles.py#L330-L345): Returns `queryset.none()` if either `scope.campus_ids` or `scope.department_ids` is empty; otherwise intersects `campus_id__in=scope.campus_ids` and `department_id__in=scope.department_ids` (parameterized by field names).
  - [`_assert_campus_department_with_owned_scope()`](../../backend/apps/researchops/services/profiles.py#L461-L491): Preserves fail-closed placement checks on create and update/move operations.
- **Faculty profile reads & updates:**
  - [`_assert_faculty_profile_in_scope()`](../../backend/apps/researchops/services/profiles.py#L348-L377) and [`_filter_faculty_by_scope()`](../../backend/apps/researchops/services/profiles.py#L380-L412) apply `ScopeResolver` checks AND explicitly enforce `OWNED_ONLY` placement across:
    - [`list_faculty_profiles_queryset()`](../../backend/apps/researchops/services/profiles.py#L1083-L1130) (and therefore `list_faculty_profiles()`)
    - [`get_faculty_profile()`](../../backend/apps/researchops/services/profiles.py#L908)
    - [`update_faculty_profile()`](../../backend/apps/researchops/services/profiles.py#L740)
    - [`create_faculty_profile()`](../../backend/apps/researchops/services/profiles.py#L595)
- **Student profile reads, creates, & updates:**
  - [`_assert_student_in_scope()`](../../backend/apps/researchops/services/profiles.py#L271-L313) checks BOTH `_has_owned_scope_placement(...)` AND owned-project participation (`_owned_project_student_ids_subquery(...)`) when `scope.scope_level == ScopeLevel.OWNED_ONLY`.
  - [`_filter_students_by_scope()`](../../backend/apps/researchops/services/profiles.py#L494-L531) filters by owned-project student IDs AND intersects `_filter_owned_scope_placement(...)`, ensuring query parameters (`campus_id`, `department_id`) can only narrow — never expand — `OWNED_ONLY` results.
  - Applied consistently across `list_student_profiles_queryset()`, `list_student_profiles()`, `get_student_profile()`, `get_student_profile_detail()`, `create_student_profile()`, and `update_student_profile()`.
- **ResearchOps candidate member picker (`GET /api/v1/researchops/members/`):**
  - [`list_researchops_candidate_members_queryset()`](../../backend/apps/researchops/services/profiles.py#L1805-L1895) applies `_filter_owned_scope_placement(..., campus_field="primary_campus_id", department_field="primary_department_id")` when `scope.scope_level == ScopeLevel.OWNED_ONLY`.

### B. Finding 2 (MEDIUM) — Service-Boundary Student Contact Rejection (`GOV-024`)

Implemented in [`backend/apps/researchops/services/profiles.py`](../../backend/apps/researchops/services/profiles.py):

- **Shared sentinel guard [`_reject_restricted_student_contact_inputs()`](../../backend/apps/researchops/services/profiles.py#L415-L435):**
  - Checks whether `email` or `phone` is passed as anything other than `_UNSET` (rejecting non-empty values, empty string `""`, and explicit `None`).
  - Raises `ValidationDomainError` with `details={field_name: "Student contact details (email/phone) are restricted pending GOV-024 legal review."}` without embedding caller-supplied values into exception messages or logs.
- **Enforced in both write services before DB mutations or audit writes:**
  - [`create_student_profile()`](../../backend/apps/researchops/services/profiles.py#L1237-L1350): Calls `_reject_restricted_student_contact_inputs(email=email, phone=phone)` at line `1289` and explicitly stores `email=""` and `phone=""` at lines `1344`–`1345`.
  - [`update_student_profile()`](../../backend/apps/researchops/services/profiles.py#L1385-L1435): Calls `_reject_restricted_student_contact_inputs(email=email, phone=phone)` at line `1431` and omits `email`/`phone` from update dictionaries and audit diffs.
- **Defense-in-depth preserved:**
  - Serializer input rejection, serializer output exclusion of `email`/`phone`, notification PII exclusion, and legacy `StudentProfile` row immutability/no-search comments (`# PO-M57-03: never search student email or phone fields` at line `1766`) remain intact.

---

## 5. Regression Tests Added & Updated

1. **Unit tests ([`backend/tests/test_phase5_m57_unit.py`](../../backend/tests/test_phase5_m57_unit.py)):**
   - `test_student_serializers_reject_email_phone_and_scrub_outputs_logs()` (`L342+`): Verifies HTTP serializer rejection and additionally exercises `create_student_profile()` and `update_student_profile()` with `{"email": "..."}`, `{"email": ""}`, `{"email": None}`, `{"phone": "..."}`, `{"phone": ""}`, `{"phone": None}`, and combined inputs, asserting `ValidationDomainError`, zero submitted PII in exception text/logs, and zero DB/audit mutations.
   - `test_gate4_profile_owned_only_and_faculty_self_only_hardening()` (`L589+`): Tests `OWNED_ONLY` campus/department queryset filtering (`list_faculty_profiles_queryset`, `list_student_profiles_queryset`) and detail/update denial (`get_faculty_profile`, `update_faculty_profile`, `get_student_profile`, `get_student_profile_detail`, `update_student_profile`) when placement is outside caller's assigned campus/department.
2. **Real PostgreSQL 16 + FORCE RLS integration tests ([`backend/tests/test_phase5_m57_postgres.py`](../../backend/tests/test_phase5_m57_postgres.py)):**
   - `test_m57_pg16_owned_only_placement_and_student_pii_service_boundaries()` (`L1204-L1730`): Exercises end-to-end PG16 service + DRF API behavior for:
     - `OWNED_ONLY` faculty list/detail/PATCH with in-scope `(c1, d1)` placement vs. own profile placed out-of-scope `(c2, d2)` vs. collaborator faculty on authorized project placed in `(c2, d2)` (`403` detail/PATCH, excluded from list).
     - `OWNED_ONLY` student list/detail/PATCH with in-scope project-linked student `(c1, d1)` vs. project-linked out-of-placement student `(c2, d2)` (`403` detail/PATCH, excluded from list) vs. unlinked same-department student (`403`).
     - Query parameter filter manipulation (`?campus_id=<c2>&department_id=<d2>`) returning empty `200` lists rather than leaking out-of-placement records.
     - Direct service-layer `create_student_profile()` and `update_student_profile()` rejection across all 7 blocked PII permutations against a legacy DB `StudentProfile` row (`stu_legacy`), confirming unchanged `StudentProfile` count, unchanged `AuditLog` count, and intact legacy `email`/`phone`/`full_name` columns.
     - Tenant B `FORCE RLS` isolation verification (`FacultyProfile`, `StudentProfile`, `ResearchProject` counts `== 0`).
3. **Reconciled baseline Phase 5 tests:**
   - [`backend/tests/test_phase5_m52_unit.py`](../../backend/tests/test_phase5_m52_unit.py) & [`backend/tests/test_phase5_m52_postgres.py`](../../backend/tests/test_phase5_m52_postgres.py): Replaced legacy service-layer `email`/`phone` write fixtures with `GOV-024` `ValidationDomainError` assertions (zero student rows & zero audit logs created on rejection).
   - [`backend/tests/test_phase5_m54_postgres.py`](../../backend/tests/test_phase5_m54_postgres.py): Removed deprecated `email`/`phone` args from `create_student_profile()` (`stu.email == ""`, `stu.phone == ""`) and asserted an explicit sensitive marker + `stu.roll_number` never leak into milestone notification bodies.

---

## 6. PostgreSQL 16 & RLS Test Evidence (`CI Run 49010244495`)

Executed in GitHub Actions against real PostgreSQL 16 (`labops_app` non-superuser runtime role with `FORCE ROW LEVEL SECURITY`) and Redis 7 on commit `f57a08a4f104f8cc6622d7c71c462a222f789b3c`:

- **Stage 7a — Migration Upgrade & Populated-DB Rollback/Re-apply:** Passed (`0` leaked policies/tables/privileges).
- **Stage 7b — OpenAPI Schema & Live PG/Redis Connectivity (`labops_app`):** Passed (`No changes detected`, `spectacular --validate --fail-on-warn` clean).
- **Stage 8 — Sequential Single-DB Unit + Real PostgreSQL 16 Pytest Suites:**
  - **Phase 5 (`tests/test_phase5_*.py -m "not cloud_live"` with `--cov=apps/researchops --cov-branch`):**
    - **`97 passed in 25.50s`**
    - `apps/researchops` total branch coverage: **`90.08%`** (Required: `85%`)
    - `apps/researchops/services/profiles.py` branch coverage: **`93%`** (`540` statements, `212` branches)
  - Both [`test_m57_pg16_profiles_members_projects_gate1_to_gate4_and_dashboard`](../../backend/tests/test_phase5_m57_postgres.py#L160) and [`test_m57_pg16_owned_only_placement_and_student_pii_service_boundaries`](../../backend/tests/test_phase5_m57_postgres.py#L1204) passed under real PostgreSQL 16 `FORCE RLS`.

---

## 7. Backend Test & Quality Gate Results

### Local Validation (on `f57a08a4f104f8cc6622d7c71c462a222f789b3c`, SQLite offline suite + static gates)

| Check | Result |
|---|---|
| `ruff format tests/test_phase5_m54_postgres.py tests/test_phase5_m57_postgres.py` & `ruff format --check .` | Passed (`290 files already formatted`) |
| `ruff check .` | Passed (`All checks passed!`) |
| `mypy config apps tests/test_phase5_m52_unit.py tests/test_phase5_m52_postgres.py tests/test_phase5_m54_postgres.py tests/test_phase5_m57_unit.py tests/test_phase5_m57_postgres.py` | Passed (`Success: no issues found in 235 source files`) |
| `lint-imports` | Passed (`Contracts: 5 kept, 0 broken.`) |
| `bandit -r config apps -c pyproject.toml` | Passed (`No issues identified.` across `73,727` LOC) |
| `manage.py makemigrations --check --dry-run` | Passed (`No changes detected`) |
| `manage.py spectacular --file schema/openapi-v1.yaml --validate --fail-on-warn` | Passed (exit `0`) |
| `pytest -m "not postgres_rls and not cloud_live"` | Passed (`330 passed, 49 deselected, 11 warnings in 31.15s`; `postgres_rls` tests run in CI PG16) |

### Remote CI Backend Job (`150747396768`, Real PG 16 + Redis 7 on `f57a08a4f104f8cc6622d7c71c462a222f789b3c`)

| Sub-Suite | Result | Coverage (`>= 85%` branch gate) |
|---|---|---|
| Full backend (`pytest --reuse-db -m "not cloud_live" --cov=apps --cov-branch`) | `373 passed, 6 deselected, 11 warnings in 61.47s` | **`88.25%`** |
| Phase 3 (`tests/test_phase3_*.py -m "not cloud_live"`) | `52 passed in 5.77s` | `86.51%` |
| Phase 4 (`tests/test_phase4_*.py -m "not cloud_live" --cov=apps/labops --cov-branch`) | `105 passed in 19.91s` | `86.13%` |
| Phase 5 (`tests/test_phase5_*.py -m "not cloud_live" --cov=apps/researchops --cov-branch`) | `97 passed in 25.50s` | **`90.08%`** |

*(The `6 deselected` markers correspond to `-m "not cloud_live"` live Neon/Upstash cloud tests.)*

---

## 8. Frontend & Full-Stack Playwright Validation Results

### Local Frontend Validation (on `f57a08a4f104f8cc6622d7c71c462a222f789b3c`)

| Check | Result |
|---|---|
| `npx prettier --check lib/api/generated/v1.ts` | Passed (`All matched files use Prettier code style!`) |
| `npm run lint` (`eslint .`) | Passed (exit `0`) |
| `npm run typecheck` (`next typegen && tsc --noEmit`) | Passed (`✓ Types generated successfully`) |
| `npm test` (`vitest run`) | Passed (`11` test files, `75` tests passed in `11.79s`) |
| `npm run build` (`next build`) | Passed (`✓ Generating static pages using 11 workers (8/8)`) |

### Remote CI Frontend & E2E Jobs (on `f57a08a4f104f8cc6622d7c71c462a222f789b3c`)

- **`Frontend Format, Lint, Typecheck, Vitest & Next Build` (`150747396932`):** `success` (`1m16s`)
- **`Phase 0-3 Full-Stack Playwright Smoke & Accessibility (PG 16 + Redis)` (`150748888015`):** `success` (`7m10s`; Playwright log summary shows `50 passed (1.4m)` + `150 passed (4.1m)` E2E suites)

---

## 9. Verified CI Workflow Runs (`f57a08a4f104f8cc6622d7c71c462a222f789b3c`)

Both GitHub Actions runs on code+test head `f57a08a4f104f8cc6622d7c71c462a222f789b3c` passed **4/4 jobs**:

- **Push Run [`49010244495`](https://github.com/muskan-kumar-ece/labops/actions/runs/49010244495):** `completed` / **`success`**
  - `Backend Lint, Typecheck, DAG, OpenAPI & Real PG 16 Tests` (`150747396768`): `success` (`4m7s`)
  - `Frontend Format, Lint, Typecheck, Vitest & Next Build` (`150747396932`): `success` (`1m16s`)
  - `Secret Detection (Gitleaks)` (`150747396999`): `success` (`11s`)
  - `Phase 0-3 Full-Stack Playwright Smoke & Accessibility (PG 16 + Redis)` (`150748888015`): `success` (`7m10s`)
- **Pull Request Run [`49010250154`](https://github.com/muskan-kumar-ece/labops/actions/runs/49010250154):** `completed` / **`success`** (`4/4` jobs green)

> **Documentation Commit Note:** This report (`M5_7_REVIEW_REMEDIATION_REPORT.md`) is committed as a standalone documentation-only follow-up commit atop `f57a08a4f104f8cc6622d7c71c462a222f789b3c` so that it records the actual verified CI Run IDs/URLs above without circularity, and the documentation commit itself is re-verified via GitHub Actions CI before final handover.

---

## 10. Remaining Limitations, Risks & Governance Safeguards Preserved

- **Legacy Database Columns (`StudentProfile.email`, `StudentProfile.phone`):** Database columns remain in place without altering historical schema/migrations (`0001`–`0006` frozen per rules). Existing legacy rows are preserved untouched and remain unsearchable, unexposed by HTTP response serializers, and unmutable through both HTTP serializers and Python service write contracts pending `GOV-024` legal sign-off.
- **Stage 2 Frontend Workspace Deferred:** ResearchOps Next.js pages (`M5.7 Stage 2`) remain intentionally unimplemented until Stage 1 backend PR #15 completes review and receives explicit merge approval.
- **Preserved Governance & Architecture Boundaries:**
  - `GOV-004`: Faculty research / student project quota separation and Innovation fail-closed blocker preserved.
  - `GOV-015`: `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False` preserved; no proposed RBAC permissions activated.
  - `GOV-024`: Minimized student schema enforced at model, serializer, service, audit, search, and notification layers; no student user login or under-18 onboarding introduced.
  - `GOV-036`: Transactional outbox, lock ordering, and non-LabOps/non-IndustryOps module boundaries preserved (`lint-imports`: `5 kept, 0 broken`).

---

## 11. Explicit Authorization & Handover Statement

- **Remediated Code + PG16 Test Commit SHA:** `f57a08a4f104f8cc6622d7c71c462a222f789b3c`
- **Pull Request:** [#15 (`feat/researchops-m5.7-api-dashboard` -> `main`)](https://github.com/muskan-kumar-ece/labops/pull/15) — remains **`OPEN`**
- **Confirmations:**
  - PR #15 has **NOT** been merged.
  - Nothing has been deployed.
  - Stage 2 frontend UI implementation has **NOT** started.
  - Protected WIP worktree `c:/workflow/procamp` remains **untouched**.

---

## 12. Addendum — HIGH-Severity Remediation: `OWNED_ONLY` Project Creation Campus & Department Scope Bypass (`8312bc0a` -> `077b0f8b`)

### 12.1 Finding Description

During broader M5.7 security review against baseline `8312bc0a8d0d567975652deaf091e9afc19b0d84`, an additional **HIGH-severity** finding was identified in [`backend/apps/researchops/services/projects.py`](../../backend/apps/researchops/services/projects.py): callers holding `ScopeLevel.OWNED_ONLY` could invoke `preflight_research_project_create()` and `create_research_project()` targeting a campus or department outside their authorized `(scope.campus_ids, scope.department_ids)` placement, provided self-ownership (`actor == scope.membership` and optional `principal_investigator_id == scope.membership`) held.

### 12.2 Root Cause

- [`ScopeResolver.allows_location()`](../../backend/apps/permissions/evaluator.py#L209-L227) evaluates `ScopeLevel.OWNED_ONLY` strictly on `owner_membership_id == self.membership.id` without inspecting `campus_id` or `department_id` (intentionally preserving ownership-based visibility across other operations).
- Both `preflight_research_project_create()` and `create_research_project()` called `assert_campus_department_scope()` plus an `OWNED_ONLY` actor/PI ownership check, but omitted explicit validation of the requested campus, requested department, and department-to-campus relationship against `scope.campus_ids` and `scope.department_ids`.

### 12.3 Why Previous Checks Did Not Detect It

- Earlier M5.2/M5.7 unit and PostgreSQL integration suites verified cross-location denial for `CAMPUS` and `DEPARTMENT` scopes and verified `OWNED_ONLY` peer-PI denial on project creation, while testing positive `OWNED_ONLY` creation only inside the user's own assigned `(c1, d1)` placement.
- The preceding M5.7 remediation hardened `OWNED_ONLY` placement checks in [`profiles.py`](../../backend/apps/researchops/services/profiles.py), leaving `projects.py` project creation without equivalent pre-DB/post-resolution `OWNED_ONLY` placement checks.

### 12.4 Exact Files Changed (Commit `077b0f8b0ef0e019f1de55b9c01bfb20cfbcb217`)

| File | Change Summary |
|---|---|
| [`backend/apps/researchops/services/projects.py`](../../backend/apps/researchops/services/projects.py) | Added [`_normalize_location_identifier()`](../../backend/apps/researchops/services/projects.py#L336), [`_extract_authorized_scope_ids()`](../../backend/apps/researchops/services/projects.py#L347), [`_assert_owned_project_create_scope_precheck()`](../../backend/apps/researchops/services/projects.py#L367), and [`_validate_research_project_create_access()`](../../backend/apps/researchops/services/projects.py#L412); wired both `preflight_research_project_create()` (`L525`) and `create_research_project()` (`L564`) through this single validation path |
| [`backend/tests/test_phase5_m57_unit.py`](../../backend/tests/test_phase5_m57_unit.py) | Added [`test_owned_only_project_create_placement_fail_closed_and_idempotency_unit()`](../../backend/tests/test_phase5_m57_unit.py#L1784) covering Sections 4A–4H |
| [`backend/tests/test_phase5_m57_postgres.py`](../../backend/tests/test_phase5_m57_postgres.py) | Added [`test_m57_pg16_owned_only_project_create_placement_and_idempotency()`](../../backend/tests/test_phase5_m57_postgres.py#L1740) covering real PG16 `FORCE RLS`, HTTP API, direct service calls, idempotency replay ordering, scope compatibility, and `GOV-004` |
| [`docs/11-project-management/M5_7_REVIEW_REMEDIATION_REPORT.md`](./M5_7_REVIEW_REMEDIATION_REPORT.md) | Added Section 12 remediation report & CI evidence (docs-only follow-up commit atop `077b0f8b0ef0e019f1de55b9c01bfb20cfbcb217`) |

Zero database migrations modified/added; zero OpenAPI schema or TypeScript contract drift (`npm run api:generate` produced zero diff).

### 12.5 Authorization Logic Implemented

- **Fail-closed `OWNED_ONLY` placement & ownership pre-check ([`_assert_owned_project_create_scope_precheck()`](../../backend/apps/researchops/services/projects.py#L367-L409)):**
  - Verifies `scope.membership.id` exists and matches both `actor.id` and optional `principal_investigator_id`.
  - Extracts `scope.campus_ids` and `scope.department_ids` via [`_extract_authorized_scope_ids()`](../../backend/apps/researchops/services/projects.py#L347), failing closed with `PermissionDeniedDomainError` (HTTP `403`) if missing, `None`, bare `str`/`bytes`, empty, or containing invalid/blank entries.
  - Validates requested `department_id` (and requested `campus_id` if provided) against the caller's authorized sets **before** calling `require_active_department()` or `require_active_membership(pi_uuid)` — preventing `404` / `400` location-enumeration oracles between non-existent UUIDs, inactive foreign org units, and valid foreign departments.
- **Post-resolution consistency validation ([`_validate_research_project_create_access()`](../../backend/apps/researchops/services/projects.py#L412-L522)):**
  - Converts unresolvable `ResourceNotFoundDomainError` under `OWNED_ONLY` into `PermissionDeniedDomainError` (`403`).
  - Re-validates resolved `(dept.id, dept.campus_id)` against `(authorized_depts, authorized_campuses)` AND requires `resolved_campus_id == req_campus_id` when `campus_id` is supplied (denying inconsistent multi-campus/department pairs with `403`).
  - Preserves `ScopeResolver.allows_location()`, `assert_campus_department_scope()`, `TENANT`/`CAMPUS`/`DEPARTMENT` creation semantics, `OWNED_ONLY` project read visibility, direct-start PI/approver checks, and `GOV-004` fail-closed `INNOVATION` quota guards.

### 12.6 Preflight & Service Enforcement + Idempotency Ordering Protection

- [`preflight_research_project_create()`](../../backend/apps/researchops/services/projects.py#L525) invokes `_validate_research_project_create_access()` inside [`ResearchProjectListCreateView.post()`](../../backend/apps/researchops/views.py#L2977) **prior to** `execute_idempotent_operation()`.
- Replaying a previously succeeding `Idempotency-Key` (exact same payload or tampered payload) after an `OWNED_ONLY` caller's placement no longer authorizes the target location is denied HTTP `403` without `X-Idempotent-Replay`, stored project payload exposure, or `422` payload-mismatch oracle.
- [`create_research_project()`](../../backend/apps/researchops/services/projects.py#L564) executes the exact same `_validate_research_project_create_access()` check **prior to** `with transaction.atomic():`, blocking direct Python service callers that bypass HTTP serializers/preflight with zero DB mutations.

### 12.7 Unit, Frontend & Static Verification Evidence (`077b0f8b0ef0e019f1de55b9c01bfb20cfbcb217`)

- **Local Backend Static, Schema & Offline Suite:**
  - `ruff format --check .` (`290 files already formatted`) & `ruff check .` (`All checks passed!`)
  - `mypy config apps tests/test_phase5_m52_unit.py tests/test_phase5_m57_unit.py tests/test_phase5_m57_postgres.py` (`Success: no issues found in 233 source files`)
  - `lint-imports` (`Contracts: 5 kept, 0 broken.`)
  - `bandit -r config apps -c pyproject.toml` (`No issues identified.` across `73,818` LOC)
  - `manage.py makemigrations --check --dry-run` (`No changes detected`) & `manage.py spectacular --file schema/openapi-v1.yaml --validate --fail-on-warn` (exit `0`)
  - `pytest -m "not postgres_rls and not cloud_live"`: **`331 passed, 50 deselected, 11 warnings in 29.11s`** (includes [`test_owned_only_project_create_placement_fail_closed_and_idempotency_unit`](../../backend/tests/test_phase5_m57_unit.py#L1784)).
- **Local Frontend & Contract Sync:**
  - `npm run api:generate` (zero drift on `frontend/lib/api/generated/v1.ts`) & `npx prettier --check lib/api/generated/v1.ts`
  - `npm run lint`, `npm run typecheck` (`next typegen && tsc --noEmit`), `npm test` (**`11` files, `75` tests passed in `12.23s`**), and `npm run build` (`8/8` static pages built).

### 12.8 PostgreSQL 16 + FORCE RLS & Full CI Evidence (`077b0f8b0ef0e019f1de55b9c01bfb20cfbcb217`)

- **Push CI Run [`49015083932`](https://github.com/muskan-kumar-ece/labops/actions/runs/49015083932) & Pull Request CI Run [`49015088775`](https://github.com/muskan-kumar-ece/labops/actions/runs/49015088775):** Both completed **`4/4` `success`** on `077b0f8b0ef0e019f1de55b9c01bfb20cfbcb217`:
  - **`Backend Lint, Typecheck, DAG, OpenAPI & Real PG 16 Tests`** (`150763174891`, `5m45s`):
    - Full backend (`-m "not cloud_live"`): **`375 passed, 6 deselected, 11 warnings in 91.81s`**, total branch coverage **`88.24%`** (`>= 85%`)
    - Phase 3 (`tests/test_phase3_*.py`): `52 passed in 9.10s`, coverage `86.51%`
    - Phase 4 (`tests/test_phase4_*.py`): `105 passed in 28.30s`, LabOps coverage `86.12%`
    - Phase 5 (`tests/test_phase5_*.py`, `--cov=apps/researchops --cov-branch`): **`99 passed in 40.60s`**, ResearchOps branch coverage **`90.05%`**, [`projects.py`](../../backend/apps/researchops/services/projects.py) branch coverage **`92%`** (`543` statements, `242` branches)
    - [`test_m57_pg16_owned_only_project_create_placement_and_idempotency`](../../backend/tests/test_phase5_m57_postgres.py#L1740) verified all 8 required real PG16 `FORCE RLS` criteria (`labops_app` role, cross-campus, same-campus foreign-department, empty scope, direct service bypass denial, idempotency replay ordering, `CAMPUS`/`DEPARTMENT` + ownership-based read compatibility, `GOV-004`, and Tenant B `0`-row `FORCE RLS` isolation).
  - **`Frontend Format, Lint, Typecheck, Vitest & Next Build`** (`150763175123`, `1m20s`): `success`
  - **`Secret Detection (Gitleaks)`** (`150763175177`, `13s`): `success`
  - **`Phase 0-3 Full-Stack Playwright Smoke & Accessibility (PG 16 + Redis)`** (`150765126257`, `7m4s`): `success` (`50 passed (1.3m)` + `150 passed (4.1m)` E2E suites)

> **Final Commit Note:** This Section 12 documentation update is committed as a standalone docs-only commit atop `077b0f8b0ef0e019f1de55b9c01bfb20cfbcb217` and verified via GitHub Actions CI before final handover.

### 12.9 Remaining Limitations, Risks & PR Authorization State

- **Scope boundary by design:** `ResearchProject` campus/department remains immutable in `update_research_project()`, so no project location-move path exists; `ScopeResolver.allows_location()` remains unchanged for read visibility and unrelated modules.
- **Historical note:** At the time this Stage-1 remediation report was authored, ResearchOps UI Stage 2 had not yet started. The frontend workspace was subsequently delivered and merged in PR #16; see the M5.8 closure report.
- **Authorization status:** PR [#15](https://github.com/muskan-kumar-ece/labops/pull/15) is merged; PR [#16](https://github.com/muskan-kumar-ece/labops/pull/16) completed the frontend workspace. No deployment was performed.


### 12.10 Final M5.7 Merge & Post-Merge Verification (2026-12-14)

- Backend PR #15 merged to `main` as `0c3649ad0da0c00a58dad93ffb349360ce8acd0a`; post-merge CI Run [#194](https://github.com/muskan-kumar-ece/labops/actions/runs/49124921369) completed `4/4` green.
- Frontend PR #16 merged to `main` as `cc790e9e6d5590afd194fe500b21d8924f2c4591`; post-merge CI Run [#253](https://github.com/muskan-kumar-ece/labops/actions/runs/49205355655) completed `4/4` green.
- The current `main` branch is identical to the PR #16 merge commit. The full Phase-5 regression suite and Playwright E2E/accessibility command passed on the merged mainline.
- Formal Phase-5 engineering acceptance is recorded in [M5_8_PHASE_5_FORMAL_CLOSURE_REPORT.md](./M5_8_PHASE_5_FORMAL_CLOSURE_REPORT.md). GOV-024 legal review, GOV-015 Security Owner review, unresolved quota decisions, Phase 6 and production readiness remain open and are not waived by this report.
