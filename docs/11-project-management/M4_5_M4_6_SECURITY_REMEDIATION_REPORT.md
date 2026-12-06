# LabOps M4.5 & M4.6 Targeted Security Remediation Report

**Report Date:** `2026-12-06`  
**Repository:** `muskan-kumar-ece/labops`  
**Author Role:** Implementation & Security Remediation Engineer *(author-side remediation; NOT an independent third-party audit)*  
**Status Classification:** `READY FOR INDEPENDENT REVIEW` *(HOLD on PR #3 Merge, M4.7 Execution, Phase-4 Closure, & Production Launch)*  
**Governance Authority:** [GOVERNANCE_DECISION_REGISTER.md](./GOVERNANCE_DECISION_REGISTER.md) | [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)

---

## A. Finding-by-Finding Remediation Matrix

| Finding ID | Milestone / File(s) | Summary of Defect | Implemented Fix | Verification Evidence | Status |
|---|---|---|---|---|---|
| **`M45-REV-01`** | M4.5 (`backend/apps/labops/services/inventory.py`) | `decide_stock_adjustment` docstring did not reflect enforced GOV-038 distinct-approver peer maker-checker invariant (`requested_by_membership_id` cannot approve/reject own adjustment). | Updated docstring (`L1586-L1596`) to document strict GOV-038 maker-checker policy, active `MembershipStatus.ACTIVE` + `UserStatus.ACTIVE` checks, `labops.inventory.adjust`, and tenant/location scope. Forward-merged cleanly into M4.6 (`3c4a43f`). | M4.5 Commit `1dd6dfd63a0750045e3b0d66eeacefc48cf8c7f2`; CI Run [`47656059125`](https://github.com/muskan-kumar-ece/labops/actions/runs/47656059125) (`4/4` jobs green); `test_phase4_m45_unit.py` + `test_phase4_m45_postgres.py`. | `FIXED (CI Verified on M4.5)` |
| **`M46-REV-01`** | M4.6 (`backend/apps/labops/tasks.py`, `backend/apps/labops/services/imports.py`) | Async Celery import validation/execution trusted queued membership status alone without checking `UserStatus.ACTIVE`, live `evaluate_membership_rbac()` (`labops.assets.import`), institutional `ScopeResolver` / `OWNED_ONLY`, confirming actor identity, or writing security denial audit logs. | Persisted `initiated_by_user_id` & `confirmed_by_membership_id`/`confirmed_by_user_id` on `ImportJob`; hardened `_resolve_active_job_scope` + tasks to re-verify `MembershipStatus.ACTIVE`, `UserStatus.ACTIVE`, user-membership match, task arg parity, live `evaluate_membership_rbac`, `OWNED_ONLY` block, and `import_job_allowed_in_scope`; updated `mark_import_job_failed` to emit `AuditService.log_tenant_event(..., action="labops.import.authorization_denied")` cleanly without cross-tenant disclosures; added `_assert_import_write_scope_not_owned_only` in `_execute_assets_import_job`. | `test_serializers_celery_tasks_and_workflow_action_views`, `test_m46_rev01_and_rev02_unit_guards_and_audit` (`test_phase4_m46_unit.py`); `test_m46_rev01_celery_task_reauthorization_and_audit_on_postgres` (`test_phase4_m46_postgres.py` — 10 PG16 scenarios); CI Run [`47661240623`](https://github.com/muskan-kumar-ece/labops/actions/runs/47661240623) (`4/4` jobs `success`). | `FIXED (CI Verified)` |
| **`M46-REV-02`** | M4.6 (`backend/apps/labops/services/documents.py`) | Generic `/api/v1/documents/{id}/download-url/` and `/upload-url/` routes allowed LabOps users lacking `labops.assets.import` (or holding `OWNED_ONLY` scope) to pass module read checks (`labops.assets.view`, `labops.laboratories.view`) on import source CSVs, error CSVs, or pending `asset_imports` uploads. | Added `_IMPORT_RESOURCE_TYPES` + `_extract_labops_s3_resource_type`; enforced `labops.assets.import` in `authorize_labops_document_access` across `TENANT`, `CAMPUS`, `DEPARTMENT`, `OWNED_ONLY`, unlinked `asset_imports` downloads, and `write=True` upload-URL requests; enforced `labops.assets.import` directly inside `create_asset_import_error_download_url`. | `test_m46_rev01_and_rev02_unit_guards_and_audit` (`test_phase4_m46_unit.py`); `test_m46_rev02_document_routes_import_permission_matrix_on_postgres` (`test_phase4_m46_postgres.py` — 10 PG16 HTTP/RLS scenarios); CI Run [`47661240623`](https://github.com/muskan-kumar-ece/labops/actions/runs/47661240623) (`4/4` jobs `success`). | `FIXED (CI Verified)` |
| **`M46-REV-03`** | M4.6 (`backend/apps/labops/services/imports.py`) | `_inspect_xlsx_zip_safety` previously trusted ZIP header `info.file_size` and `info.compress_size` metadata without streaming entry decompression verification, leaving spoofed-header zip bombs undetected before `openpyxl`. | Added `declared_compressed_total <= len(raw_bytes)` validation and streaming `64 KiB` (`_XLSX_STREAM_CHUNK_BYTES = 65536`) `zf.open(info, mode="r")` decompression accounting comparing actual inflated bytes incrementally against cumulative `50 MiB` (`MAX_XLSX_UNCOMPRESSED_BYTES`), `<= 100:1` ratio (`MAX_XLSX_COMPRESSION_RATIO`), and exact `info.file_size` parity; caught `(zipfile.BadZipFile, zlib.error, EOFError, RuntimeError)` as `ValidationDomainError`. | `test_m46_rev03_xlsx_streaming_zip_bomb_and_metadata_spoof_rejection` (`test_phase4_m46_unit.py` — 8 real binary + streaming bomb cases); CI Run [`47661240623`](https://github.com/muskan-kumar-ece/labops/actions/runs/47661240623) (`4/4` jobs `success`). | `FIXED (CI Verified)` |
| **`M46-REV-04`** | M4.6 (`frontend/components/labops/BookingRequestDialog.tsx`, `BookingActionDialog.tsx`, `app/(platform)/labops/bookings/{page,[id]/page}.tsx`, `assets/import/page.tsx`, `tests/phase4-m46-labops.test.tsx`, `e2e/phase4-m46-labops.spec.ts`) | `BookingRequestDialog` rotated `Idempotency-Key` inside `onError` (breaking safe retries) and loaded `assetsQuery` eagerly for laboratory bookings; `BookingActionDialog` & `assets/import/page.tsx` omitted retry-safe `Idempotency-Key` state; `bookings` and `import` pages fired queries without gating on UI permissions; M4.6 Playwright spec used non-repeat-safe credentials helper and lacked interactive booking/import workflow checks. | Preserved `Idempotency-Key` across `onError` retries in `BookingRequestDialog`, `BookingActionDialog`, and `assets/import/page.tsx` (also caching uploaded `sourceFileId` per file signature until `selectedFile` changes or job creation succeeds); rotated keys on `onSuccess` and material input edits; gated `assetsQuery` (`resourceType === "ASSET"`), `bookingsQuery` (`canAny` approved GOV-015-safe permissions), `detailQuery`, and `jobsQuery` (`canImport`); rendered clean access-restricted panels; upgraded M4.6 E2E spec with `getEnrolledAdminCredentials`/`completePasswordAndMfaSignIn`, scoped `BookingActionDialog` / detail locators & full interactive Booking lifecycle + template check. | `vitest run` (`10` files / `66 passed`), `next build`, Prettier/ESLint/`tsc --noEmit`, and live Playwright + Axe in CI Run [`47661240623`](https://github.com/muskan-kumar-ece/labops/actions/runs/47661240623) (`42 passed` initial + `126 passed` under `--repeat-each=3 --retries=0`). | `FIXED (CI Verified)` |

---

## B. Authorization Model Before vs After & Celery Re-Authorization Design

1. **Before Remediation:**
   - Generic `/api/v1/documents/{id}/download-url/` checked `MODULE_VIEW_PERMISSIONS["labops"]`, which includes `labops.assets.view` and `labops.laboratories.view`. A `TENANT`-scoped user without `labops.assets.import`, or a same-department user with only `labops.assets.view`, could retrieve download URLs for bulk import CSVs or error reports.
   - Celery import tasks (`labops.validate_import_job`, `labops.execute_import_job`) checked only `Membership.status == ACTIVE` on `job.initiated_by_membership_id`, skipping `User.status`, live RBAC role/override evaluation, `OWNED_ONLY` restrictions, target scope verification, confirming actor binding, and audit logging on denial.
2. **After Remediation:**
   - **`authorize_labops_document_access` & `create_asset_import_error_download_url`:** Require `"labops.assets.import"` explicitly for all import-linked files (`ImportJob.source_file_id` / `error_report_file_id`) AND `asset_imports`/`import_job`/`import_error_reports` `s3_key` namespaces across `TENANT`, `CAMPUS`, `DEPARTMENT`, `OWNED_ONLY` (blocked), unlinked files, and presigned upload requests.
   - **`_resolve_active_job_scope` (`apps/labops/tasks.py`) & `imports.py`:** Validates `job` within `tenant_context`, verifies confirming actor parity against persisted `confirmed_by_membership_id`/`confirmed_by_user_id` during execution, verifies `MembershipStatus.ACTIVE`, `UserStatus.ACTIVE`, matching `tenant_id` and `user_id`, live `evaluate_membership_rbac(membership)` containing `"labops.assets.import"`, non-`OWNED_ONLY` `ScopeLevel`, and `import_job_allowed_in_scope`. Denials mark the job `FAILED` (resetting stale validation counts on validation tasks) and record `"labops.import.authorization_denied"` via `AuditService.log_tenant_event` with zero foreign actor/tenant metadata.
3. **Preserved Governance Decisions:**
   - `GOV-015` (`labops.bookings.view`) remains **unapproved and disabled** (`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`); booking view/list gating uses canonical fallback permissions (`labops.bookings.request`, `labops.bookings.approve`, `labops.laboratories.view`, `labops.assets.view`).
   - `GOV-038` maker-checker on `stock_adjustments` (`chk_stock_adj_distinct_approver`) vs authorized manager self-approval on bookings (`research_coordinator` unchanged) remain preserved.
   - `GOV-003` (`max_assets` non-retired quota lock), `GOV-009` (`FOLLOW_LAB_LOCK` / `EXCLUSIVE_INDEPENDENT`), and `GOV-036` (`research_project_id` FK) remain intact.

---

## C. XLSX Zip-Bomb Streaming Defense & `50 MiB` Uncompressed Ceiling

- **Upload Ceiling vs Inflated XML Budget:** Source spreadsheets are capped at `MAX_IMPORT_FILE_BYTES = 20 MB` and `MAX_IMPORT_ROWS = 5000` (`imports.py`). A valid 5,000-row 18-column `.xlsx` workbook consists of XML entries (`xl/worksheets/sheet*.xml`, `xl/sharedStrings.xml`, `xl/styles.xml`, relationships) totaling ~2–10 MiB uncompressed. Setting `MAX_XLSX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024` (`50 MiB`) provides safe headroom for legitimate workbooks with verbose `sharedStrings` or formatting while bounding worst-case inflation before `openpyxl.load_workbook(..., read_only=True, data_only=True)` runs.
- **Anti-Spoof Streaming Enforcement:** `_inspect_xlsx_zip_safety` rejects >256 entries, path traversal (`/` / `\` / `..`), negative sizes, zero-`compress_size` non-empty members, cumulative `compress_size > len(raw_bytes)`, and then streams every entry in `64 KiB` (`65,536`-byte) chunks through `zf.open(info, mode="r")` verifying cumulative actual bytes `<= 50 MiB`, per-entry actual ratio `<= 100:1`, and exact `actual_member_bytes == info.file_size` parity. `zipfile.BadZipFile`, `zlib.error`, `EOFError`, and `RuntimeError` map fail-closed to `ValidationDomainError`.

---

## D. Frontend Idempotency & Query Gating Improvements

- **`BookingRequestDialog.tsx` & `BookingActionDialog.tsx`:** Generate client UUID keys with `createSubmissionIdempotencyKey()`, **preserve** the active key on `onError` so transient network/5xx retries replay idempotently rather than creating duplicate bookings/actions, and rotate keys on `onSuccess` and material field changes (`resourceType`, `laboratoryId`, `assetId`, `startsLocal`, `endsLocal`, `researchProjectId`, `purpose`, `remarks`).
- **`assets/import/page.tsx`:** Retains both `createJobIdemKey` (and the uploaded `sourceFileId` for the unchanged `File` signature) and `confirmIdemKey` across `onError` retries; rotates on `selectedFile` change, `skipInvalidRows` toggle, or `onSuccess`/`applyLoadedJob`.
- **Permission & Lazy Query Gating:** `assetsQuery` fetches only when `resourceType === "ASSET"`; `bookingsQuery`, `detailQuery`, and `jobsQuery` enable only when the authenticated membership holds the corresponding approved permissions (and non-`OWNED_ONLY` scope for bulk imports), rendering clear institutional access notices instead of triggering unauthorized API calls.

---

## E. Environment Scope & GitHub Actions Authority

- Local workstation runs without local PostgreSQL 16 or Redis 7 daemons (`localhost:5432` and `localhost:6379` closed), so `@pytest.mark.postgres_rls`, migration rollback/re-apply, and live Playwright E2E suites cannot execute locally against PG16/Redis.
- **Authoritative Verification Results:**
  - **Local Verified:** Backend `ruff format --check`, `ruff check`, strict `mypy`, `lint-imports` (`5` contracts kept), `bandit`, `manage.py check`, `spectacular --validate --fail-on-warn`, offline `pytest -m "not postgres_rls and not cloud_live"`, plus Frontend Prettier/ESLint/`tsc --noEmit`/Vitest (`10` files, `66` tests).
  - **Authoritative PG16/Redis/E2E CI:**
    - **M4.5 (`1dd6dfd63a0750045e3b0d66eeacefc48cf8c7f2`):** CI Run [`47656059125`](https://github.com/muskan-kumar-ece/labops/actions/runs/47656059125) (`4/4` jobs `success`: `243 passed, 6 deselected` @ **`88.15%`**, Phase-3 `52 passed` @ `89.65%`, Phase-4 `72 passed` @ **`87.77%`**, Vitest `9` files / `56 passed`, Playwright `38 passed` + `114 passed` under `--repeat-each=3 --retries=0`, Bandit `0` issues / `46,737` LOC, Gitleaks `0` leaks).
    - **M4.6 (`7ea72bfa8f17f6baf490a0507a571793ef96c014`, Code & Test Tip):** CI Run [`47661240623`](https://github.com/muskan-kumar-ece/labops/actions/runs/47661240623) (`4/4` jobs `success`: `262 passed, 6 deselected` @ **`87.15%`**, Phase-3 `52 passed` @ `87.98%`, Phase-4 `91 passed` @ **`85.92%`**, `mypy` `0` issues / `205` files, `import-linter` `5` contracts kept / `0` broken, `pip-audit` `No known vulnerabilities found`, Bandit `0` issues / `52,155` LOC, Vitest `10` files / `66 passed`, Playwright `42 passed` + `126 passed` under `--repeat-each=3 --retries=0`, Gitleaks `no leaks found`). *(Followed only by this companion documentation sync commit triggering final branch-tip CI validation.)*

---

## F. Repository Lineage & Forward-Only History

- `origin/main`: `e4a701065c7e144d56c8763bedabe79284521c3f`
- `feat/labops-m4.5-inventory-ledger` (`PR #3` OPEN -> `main`, `reviewDecision: ""`): `1dd6dfd63a0750045e3b0d66eeacefc48cf8c7f2` (forward-only commit over `d2979f23f32a1b9eef5a66ea220db34597c67ff3`; zero force-pushes)
- `feat/labops-m4.6-bookings-bulk-imports`: stacked forward-only atop `1dd6dfd63a0750045e3b0d66eeacefc48cf8c7f2` via merge commit `3c4a43f` -> remediation & PG16/E2E verification commits `e6f47a5..7ea72bf` -> companion docs sync commit; `git merge-base origin/feat/labops-m4.5-inventory-ledger HEAD == 1dd6dfd63a0750045e3b0d66eeacefc48cf8c7f2`.

---

## G. Strict Independence & Merge Status Disclaimer

- This report documents **author-side / implementation-agent remediation and validation**. It must **not** be treated as an independent third-party security audit sign-off.
- Both `feat/labops-m4.5-inventory-ledger` (`PR #3`) and `feat/labops-m4.6-bookings-bulk-imports` remain strictly classified as **`READY FOR INDEPENDENT REVIEW`** (with **HOLD** on merge, `M4.7`, Phase-4 formal closure, and production launch) pending fresh independent review and final docs-tip CI completion.
