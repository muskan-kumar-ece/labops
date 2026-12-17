# LabOps Phase 6 — M6.3 Implementation & Verification Report (MoU Lifecycle & Automated Expiry Alerts)

> **Milestone:** Phase 6 — `M6.3` MoU Lifecycle, `D-02`/`D-07`, Renewal Lineage & Automated Expiry Alerts (`AC-IND-02`, `M6-PO-01`, `M6-PO-07`)
> **Worktree & Branch:** `C:/workflow/procamp-m62` · `feat/industryops-m6.2-company-portfolio` (HEAD `c2154f2ef92b2cb05b4015f73fb94c6ba915ae6a` preserved)
> **Report Date:** `2026-12-16`
> **Verification Verdict:** **`BLOCKED — ENVIRONMENT OR TECHNICAL ISSUE`** — All application code, PDF magic-byte & truncated/malformed PDF hardening, offline backend checks (`ruff`, `mypy`, `import-linter`, `bandit`, Django `check`, `makemigrations --check`, `spectacular --validate --fail-on-warn`, OpenAPI/TS sync, `369/369` offline pytest tests, `88.29%` `apps/industryops` branch coverage, `48/48` targeted regression tests), frontend checks (`Prettier`, `ESLint`, `tsc --noEmit`, `101/101` Vitest, `next build`), and live Chromium SSR Playwright+Axe checks (`2 passed`) succeeded locally. **Remaining Blocker:** Completing full **PostgreSQL 16 runtime verification (`6` errors at setup: connection refused on `localhost:5432`)** and **dynamic full-stack Playwright scenarios (`2 skipped`: `isDynamicProvisioningAvailable()` false)** requires a PostgreSQL 16 + Redis runtime (unavailable on this Windows host, with zero local `postgres`/`psql`/`redis-server`/`docker`/`podman`/WSL distros installed) or authorized commit + push to run GitHub Actions CI (`origin/feat/industryops-m6.2-company-portfolio` remains at `c2154f2ef92b2cb05b4015f73fb94c6ba915ae6a` because commit/push is prohibited).

---

## 1. Milestone Scope & Implemented Deliverables

M6.3 delivers the Phase-6 MoU Lifecycle, Authorization (`D-02`), Fail-Closed Organizational Scope (`D-07`), Successor Renewal Lineage (`M6-PO-07C`), Signed PDF Confidentiality & Content Hardening (`M6-PO-07E`), and Daily Expiry Alert Automation (`M6-PO-01`, `M6-PO-07D`/`F`/`G`/`H`), keeping `M6.4`–`M6.8` outside this milestone.

### Database & Additive Migration (`backend/apps/industryops/`)
- **Models (`models.py`):**
  - Added nullable `predecessor_mou_id` (`UUIDField`) on `MouAgreement`, `clean()` org-hierarchy check (`department_id` requires `campus_id`), and self-predecessor guard.
  - Added constraints `chk_mou_dept_requires_campus`, `chk_mou_no_self_predecessor`, and partial unique index `uq_mou_predecessor` on `(tenant_id, predecessor_mou_id)` `WHERE predecessor_mou_id IS NOT NULL` (preserving `uq_mou_tenant_ref_lower`, `chk_mou_ref_nonblank`, `chk_mou_dates`, composite FKs, `FORCE RLS`, and immutable `mou_status_history`).
- **Additive Migration (`migrations/0003_mou_predecessor_and_org_scope.py`):**
  - Backfills `campus_id` from `departments` under `FORCE RLS`-compatible temporary table-owner policies (`_temporary_owner_policies`), verifies zero orphan rows, adds `predecessor_mou_id`, `chk_mou_dept_requires_campus`, `chk_mou_no_self_predecessor`, `uq_mou_predecessor`, and composite FK `fk_mous_predecessor (tenant_id, predecessor_mou_id) REFERENCES mou_agreements (tenant_id, id) ON DELETE RESTRICT` via `composite_fk_runsql`.
  - Preserves `0001_initial` and `0002_industryops_constraints_rls_and_triggers` unmodified. *(Model/migration checks passed offline; live PG16 runtime application remains blocked on host PG16 availability.)*

### Signed-PDF Upload, Extension, MIME, Magic-Byte & Truncated-Content Hardening
- **`backend/apps/documents/validators.py`:**
  - Strengthened `verify_magic_bytes(".pdf", ...)` to require a strict PDF version header (`%PDF-1.[0-7]` or `%PDF-2.0` followed by `[\r\n\t %]`) within the first 1024 bytes, rejecting truncated headers (`%PDF-`, `%PDF-1`, `%PDF-1.4` without separator/body), malformed versions (`%PDF-9.9`, `%PDF-not-a-pdf`), script/executable payloads, and renamed non-PDF files (`MZ`, PNG, PK/DOCX/ZIP, SVG/HTML, plain text).
  - Added `verify_pdf_structure()` and `inspect_stream_and_checksum(..., require_complete_pdf=True)` (O(1) memory streaming with rolling 4KB tail & 64-byte boundary overlap): enforces PDF indirect object structure (`obj`/`endobj`), balanced object termination before end-of-file, mandatory `%%EOF` trailer marker, and absence of truncated trailing content after final `%%EOF`.
- **`backend/apps/documents/services.py` (`confirm_uploaded_document`):**
  - Enables `require_complete_pdf=True` automatically on confirmed IndustryOps `mou` `.pdf` uploads (`_extract_record_resource_type(record) == "mou"`).
  - Rejects and quarantines S3 `head_object` `ContentType` mismatches (if reported non-PDF/non-octet-stream) and stream length truncations (`stream_size != actual_head_size`), quarantining offending records (`FileUploadStatus.QUARANTINED`, `FileScanStatus.INFECTED`) with `415 UnsupportedFileTypeError`.
- **`backend/apps/industryops/services/documents.py`:**
  - Enforces `.pdf` + `application/pdf` on presign (`/mous/{id}/signed-document/upload-url/` and shared `/documents/upload-url/` via `assert_pdf_only_upload_metadata`) and enforces non-zero `size_bytes > 0` plus `AVAILABLE` / non-`QUARANTINED` checks in `validate_signed_mou_pdf_for_linking()`.

### Backend Services, Authorization, Celery Beat & APIs (`backend/`)
- **`D-02` & `D-07` Access & Hierarchy (`apps/industryops/services/access.py`):**
  - `MOU_VIEW_PERMISSIONS` (`industryops.mous.manage`, `industryops.companies.view`) vs `MOU_WRITE_PERMISSIONS` / `MOU_DOCUMENT_MANAGE_PERMISSIONS` (`industryops.mous.manage` ONLY).
  - Strict fail-closed `filter_mous_by_scope()`, `mou_allowed_in_scope()`, `assert_mou_in_scope()`, `get_mou_for_scope()`, `resolve_and_validate_mou_hierarchy()`, and `resolve_industryops_members_with_any_permission()` (honoring `DENY` overrides).
- **Shared Documents Gap Closure (`apps/industryops/services/documents.py`):**
  - `authorize_industryops_document_access()`, `_collect_linked_mou_records()`, `_authorize_linked_company_records()`, and `attach_company_document()` enforce `industryops.mous.manage` + `D-07` MoU org scope on all MoU-linked documents across both `/mous/{id}/signed-document/*` and `/documents/{id}/download-url/` (`companies.view` receives `403`).
- **MoU Lifecycle, Renewal & Daily Expiry Sweep (`apps/industryops/services/mous.py`):**
  - `create_mou()` (`DRAFT`-only create, rejects `INACTIVE` companies, normalized trimmed `reference_number` `409` uniqueness), `update_mou()` (`SELECT FOR UPDATE`, `expected_updated_at`, 12-transition state machine requiring valid signed PDF on `DRAFT -> ACTIVE`, `EXPIRING_SOON -> ACTIVE` iff `end_date > tenant_local_today + 60 days`), and `renew_mou()` (`SELECT FOR UPDATE` predecessor `-> RENEWED` + linked `DRAFT` successor via `predecessor_mou_id`).
  - `run_daily_mou_expiry_sweep()` & `_sweep_tenant_mou_expiry()`: tenant IANA `tenants.timezone` evaluation (`61d/60d/30d/7d/0d/<0d` + scheduler recovery), `mou_exp:{mou_id}:{end_date.isoformat()}:{threshold}`, per-tenant isolation, scoped `.mous.manage` recipients (`industry_relations_officer`, `institution_admin`, matching `campus_admin` when `campus_id IS NOT NULL`), and empty-recipient recovery.
- **Notifications, Celery Beat, APIs & OpenAPI (`backend/`):**
  - Dedicated `industryops.mou.expiring` copy formatter in `apps/notifications/services.py` (`NotificationCategory.INDUSTRY_MOUS`).
  - Celery Beat schedule `"industryops-daily-mou-expiry"` (`apps/industryops/tasks.py`, `config/settings/base.py`), `MouStatusEnum` & `MouRenewalStatusEnum` OpenAPI overrides, O(1) batched `selectors.py`, 7 `/api/v1/industryops/mous/*` endpoints (`views.py`, `urls.py`), and regenerated `backend/schema/openapi-v1.yaml` (`OPENAPI_MATCH=True`).

### Frontend Workspace (`frontend/`)
- Regenerated OpenAPI TypeScript contract (`lib/api/generated/v1.ts`), typed M6.3 API client + `validateMouSignedPdfFile()` (`lib/api/industryops.ts`), and `"MoU Agreements"` nav item (`components/layout/AppShell.tsx`).
- Built `components/industryops/MouBadges.tsx`, `components/industryops/MouDialogs.tsx` (`MouCreateDialog`, `MouEditDialog`, `MouSignedPdfDialog`, `MouRenewDialog`, `MouTerminateDialog`), `/industryops/mous` registry (`app/(platform)/industryops/mous/page.tsx`), and `/industryops/mous/[id]` workbench (`app/(platform)/industryops/mous/[id]/page.tsx`).
- Expanded `e2e/phase6-m63-mous.spec.ts` to exercise Expiring & Overdue tab, PDF presign/confirm/attach/activation, atomic renewal + predecessor/successor navigation, and `D-02` `403` signed-PDF download rejection (alongside existing SSR + Axe checks).

---

## 2. Verification Results (Observed After Final Edits)

### Backend Static, Schema & Offline Test Results (`C:/workflow/procamp-m62/backend`)
- `.\.venv\Scripts\python.exe -m ruff format --check .`: **PASS** (`316 files already formatted`)
- `.\.venv\Scripts\python.exe -m ruff check .`: **PASS** (`All checks passed!`)
- `.\.venv\Scripts\python.exe -m mypy config apps tests/test_phase6_m61_unit.py tests/test_phase6_m62_unit.py tests/test_phase6_m63_unit.py tests/test_phase6_m63_postgres.py`: **PASS** (`Success: no issues found in 254 source files`)
- `.\.venv\Scripts\lint-imports.exe`: **PASS** (`Analyzed 237 files, 834 dependencies`; `Contracts: 5 kept, 0 broken`)
- `.\.venv\Scripts\python.exe -m bandit -q -r config apps -c pyproject.toml`: **PASS** (exit `0`)
- `.\.venv\Scripts\python.exe manage.py check --settings=config.settings.test`: **PASS** (`System check identified no issues (5 silenced)`)
- `.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run --settings=config.settings.test`: **PASS** (`No changes detected`)
- `.\.venv\Scripts\python.exe manage.py spectacular --validate --fail-on-warn --settings=config.settings.test`: **PASS** (`OPENAPI_MATCH=True` against `schema/openapi-v1.yaml`)
- Targeted regression suite (`pytest tests\test_phase3_documents_unit.py tests\test_phase3_remediation_regressions_unit.py tests\test_phase6_m61_unit.py tests\test_phase6_m62_unit.py tests\test_phase6_m63_unit.py -v`): **PASS** (**`48 passed in 11.67s`**, including `15` M6.3 unit tests covering `test_m63_signed_pdf_magic_bytes_mime_extension_and_truncation`)
- Full offline backend suite (`.\.venv\Scripts\python.exe -m pytest -m "not postgres_rls and not cloud_live" --cov=apps/industryops --cov-branch --cov-fail-under=85`): **PASS** (**`369 passed, 56 deselected` in 89.07s**; `apps/industryops` branch coverage = **`88.29%`** >= `85%`)

### Frontend Static, Unit, Build & Live Chromium Playwright Results (`C:/workflow/procamp-m62/frontend`)
- `npx prettier --check` (all 9 M6.3 files): **PASS** (`All matched files use Prettier code style!`)
- `npm run lint` (`eslint .`): **PASS** (`0` errors, `0` warnings)
- `npm run typecheck` (`next typegen && tsc --noEmit`): **PASS** (`✓ Types generated successfully`)
- `npm test` (`vitest run`): **PASS** (`Test Files 15 passed (15)`, **`Tests 101 passed (101)`**, including `4` tests in `tests/phase6-m63-mous.test.tsx`)
- `npm run build` (`next build`): **PASS** (`Next.js 16.4.6` compiled `/industryops/mous` and `/industryops/mous/[id]`)
- **Live Playwright Execution (`npx playwright test e2e/phase6-m63-mous.spec.ts --reporter=list` against live `next start -p 3000`):**
  - **`2 passed` (4.6s):** `SSR gate protects /industryops/mous deep link cleanly with zero Axe violations` executed live in Chromium on both `desktop-chromium` (`1280×800`, `2.0s`) and `mobile-chromium` (`390×844`, `2.0s`).
  - **`2 skipped`:** `IRO creates Draft MoU, enforces PDF-only, renews atomically, while faculty sees D-02 metadata only` (`desktop-chromium` & `mobile-chromium`) skipped because `!isDynamicProvisioningAvailable()` (no PostgreSQL 16 + Redis + Django runtime on host).

### Blocked Runtime Acceptance Gates (Environment / No-Push Restriction)
- **PostgreSQL 16 Runtime Execution (`pytest tests/test_phase6_m61_postgres.py tests/test_phase6_m62_postgres.py tests/test_phase6_m63_postgres.py`):** **FAILED AT SETUP (`PG16_EXIT=1` — `6` setup errors)** with `django.db.utils.OperationalError: connection failed: connection to server at "127.0.0.1", port 5432 failed: Connection refused (0x0000274D/10061)`. Host has no `psql`, `postgres`, `pg_ctl`, `initdb`, `redis-server`, `docker`, `podman`, or WSL Linux distribution, and `git push` is prohibited by scope rules (so remote CI cannot evaluate local M6.3 changes until pushed).
- **Dynamic Full-Stack Playwright Workflows (`2` scenarios in `phase6-m63-mous.spec.ts`):** **SKIPPED (`!isDynamicProvisioningAvailable()`)** due to the same missing PostgreSQL 16 + Redis backend environment.

---

## 3. Repository Safety & Boundary Verification
- All M6.3 changes reside exclusively inside `C:/workflow/procamp-m62` on branch `feat/industryops-m6.2-company-portfolio` (`HEAD` unchanged at `c2154f2ef92b2cb05b4015f73fb94c6ba915ae6a`).
- Protected worktrees (`C:/workflow/procamp`, `C:/workflow/procamp-m60`, `C:/workflow/procamp-m61`) and `.github/` CI files remained untouched.
- Zero commits, pushes, PR creations/updates, merges, rebases, or deployments performed.
