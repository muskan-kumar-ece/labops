# LabOps M4.5 & M4.6 Final Integration, Hardening & Review Package Report

**Report Date:** `2026-12-06`  
**Repository:** `muskan-kumar-ece/labops`  
**Status Classification:** `READY FOR INDEPENDENT REVIEW` *(Both M4.5 and M4.6; **`HOLD` on Merge, `M4.7`/Phase-4 Closure, & Production Launch**)*  
**Primary Governance Authority:** [GOVERNANCE_DECISION_REGISTER.md](./GOVERNANCE_DECISION_REGISTER.md) | [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`UNCHANGED`)

---

## 1. Executive Summary

Milestones **M4.5 (Inventory Ledger, Adjustments & Procurement APIs)** and **M4.6 (Laboratory/Asset Bookings w/ `btree_gist` + `FOLLOW_LAB_LOCK` & Bulk CSV/XLSX Asset Imports)** have completed remediation, forward baseline integration, full documentation synchronization, and full remote PostgreSQL 16 + Redis 7 + Playwright E2E CI validation without rewriting published branch history or relaxing any coverage or security gate.

**Strict Release Honesty Notice:** Neither milestone has received an independent human or external automated GitHub pull-request review approval yet (`reviewDecision` on PR #3 is empty; only an earlier quota-errored Copilot comment exists on superseded commit `f559ec08`). Therefore, internal engineering and automated CI gates classify both milestones strictly as **`READY FOR INDEPENDENT REVIEW`**, **not** `READY FOR MERGE APPROVAL` and **not** `PRODUCTION READY`.

---

## 2. Branch, Commit, Merge & Pull Request Inventory

| Reference | Commit SHA | Relationship / Status |
|---|---|---|
| `origin/main` | `e4a701065c7e144d56c8763bedabe79284521c3f` | Clean Phase 4 baseline through M4.4 (`PR #1` & `PR #2` merged) |
| Common Ancestor `merge-base(M4.5, M4.6)` | `e73d9db12ef0e6073cc92ea2b6d4354c6185a0f7` | Prior stacked point before M4.5 remediation (`f3aa36f` / `d2979f2`) |
| `feat/labops-m4.5-inventory-ledger` *(Final M4.5)* | `9981f73cbc3879fb871e963e58a2963215b18937` | Forward-only remediation over `1dd6dfd6` (`M45-SEC-01`, `M45-SEC-02`, doc design note); `PR #3` `OPEN` (`isDraft: false`, target `main`, `reviewDecision: ""`, zero force-push); CI Run [`47673516163`](https://github.com/muskan-kumar-ece/labops/actions/runs/47673516163) (`4/4` jobs `success`) |
| Original Published M4.6 Tip *(Pre-Merge)* | `33eae7e3e25285a2fc493bf47023921c91b7203b` | Preserved intact inside merge history (all 7 original M4.6 commits `9719d1c..33eae7e` untouched) |
| `feat/labops-m4.6-bookings-bulk-imports` *(Integrated Code Tip)* | `47c53d950770ab30d2f82426d8f4ecd66fcec4e9` | Clean `--no-ff` forward merges (`138cde2`, `9981f73`) + M4.6 security/task/XLSX/E2E hardening (`M46-REV-01`–`04`, `M46-REL-01`, `M46-SEC-01`); `merge-base(M4.5, M4.6) == 9981f73cbc3879fb871e963e58a2963215b18937`; CI Run [`47677176858`](https://github.com/muskan-kumar-ece/labops/actions/runs/47677176858) (`4/4` jobs `success`) *(followed only by final handover docs sync commit)* |
| `feat/labops-m4.6-bookings-bulk-imports` *(PR Status)* | *No PR opened yet* | Stacked cleanly on `feat/labops-m4.5-inventory-ledger` (future PR should target `feat/labops-m4.5-inventory-ledger` until PR #3 merges) |

---

## 3. Architecture & Schema Migration Safety (`labops/0001..0004`)

Both branches reconcile onto one linear migration graph (`M4.5` contributed `0003` and `0004`; `M4.6` introduced zero conflicting migrations):

1. `labops/0001_initial` — Canonical 25 LabOps MVP tables.
2. `labops/0002_labops_constraints_rls_and_triggers` — Composite tenant FKs, 25 Tier-3 `FORCE RLS` policies, `btree_gist` exclusion constraints (`excl_bookings_asset_overlap`, `excl_bookings_lab_overlap`), and strict append-only revocations + `prevent_immutable_mutation()` triggers on `stock_transactions`, `booking_approvals`, `asset_transfers`, `maintenance_records`, and `asset_status_history`.
3. `labops/0003_labops_m45_review_constraints` — Deduplicates legacy per-tenant normalized supplier names under per-tenant `set_config` RLS scope, adds `uq_suppliers_tenant_name_lower` (`LOWER(BTRIM(name))`) and `chk_purchase_records_exclusive_target`.
4. `labops/0004_labops_m45_partial_receipts_and_maker_checker` — Replaces `uq_stock_tx_tenant_purchase_record` with partial index `idx_stock_tx_purchase_record` and adds `chk_stock_adj_distinct_approver` (`GOV-038`).
   - **Forward Safety Guard (`_verify_safe_forward_0004`):** Uses temporary owner read-only `SELECT` policy (`_tmp_migrator_0004_adj_check`, dropped in `finally:`) under `FORCE RLS` to scan `stock_adjustments` before adding `chk_stock_adj_distinct_approver`; fails closed cleanly if legacy self-approved rows exist without mutating/deleting audit rows.
   - **Fail-Closed Reverse Guard (`_verify_safe_downgrade_from_0004`):** Runs before any constraint/index reversal on `0004 -> 0003`; fails closed if any PO has `COUNT(stock_transactions) > 1`, keeping schema at `0004` and 100% of ledger rows untouched. Clean environments (`<= 1` receipt/PO) reverse cleanly.
   - **Operator Recovery Documentation & CI Gate:** Documented in [BACKUP_DISASTER_RECOVERY.md §7.1](../10-deployment/BACKUP_DISASTER_RECOVERY.md#71-labops-0004-partial-receipt--maker-checker-recovery-procedure) and continuously executed via an isolated `labops_mig0004_test` database as `labops_migrator` in CI Stage 7a.

---

## 4. M4.5 Remediation Verification Matrix (`F01–F09`, `F13–F15` + Phase B Hardening)

| Finding / Gate | Implemented Control & File Evidence | Automated Test Evidence | Status |
|---|---|---|---|
| **M45-F01** *(Cross-Dept PO Ownership & Invoice IDOR)* | `purchase_allowed_in_scope` + `_scoped_purchase_records_queryset` + `labops.suppliers.manage` check in `services/documents.py`, `services/inventory.py`, `selectors.py`, `documents/views.py` | `test_m45_scope_isolation_permissions_and_invoice_locking` (`test_phase4_m45_postgres.py`) | `FIXED` |
| **M45-F02 / F03** *(Purchase & Adjustment Idempotency)* | Mandatory `_execute_idempotent_post` on `POST /purchase-records/`, `/stock-transactions/`, `/stock-adjustments/`, `/stock-adjustments/{id}/decide/`; FE helpers generate submission keys; `billing/services.py` rejects whitespace/control chars in `Idempotency-Key` | `test_idempotency_replay_and_422_payload_mismatch` (`test_phase3_billing_unit.py`), `test_m45_migration_0004_guards_and_invalid_idempotency_keys` (`test_phase4_m45_unit.py`), `test_m45_idempotency_all_five_ops_retry_cross_tenant_and_0004_guards` (`test_phase4_m45_postgres.py`: all 9 scenarios across all 5 M4.5 ops) | `FIXED` |
| **M45-F04** *(Delete Conflict Handling)* | Explicit `409 DUPLICATE_RESOURCE` / `CONFLICT` mapping on referenced category/location/supplier delete (`inventory.py`, `procurement.py`) | `test_m45_f04_f05_f06_integrity_error_handlers_and_constraints` (`test_phase4_m45_unit.py`) | `FIXED` |
| **M45-F05** *(Normalized Supplier Uniqueness)* | `uq_suppliers_tenant_name_lower` + `0003` RLS-safe deduplication | PG16 functional index + `IntegrityError` test (`test_phase4_m45_postgres.py`) | `FIXED` |
| **M45-F06** *(Multi-Partial PO Receipts & Over-Receipt Lock)* | `PurchaseRecord` `SELECT ... FOR UPDATE` row lock + cumulative sum check + `idx_stock_tx_purchase_record` (`0004`) | `test_m45_f08_maker_checker_f06_partial_receipts_f10_idempotency_and_f09_filters` (`test_phase4_m45_postgres.py`) | `FIXED` |
| **M45-F07** *(Low-Stock Alerts Across Multi-Dept Admins & Depletion Cycle)* | Per-cycle dedup key `inv_low:{cid}:{cycle}` + campus/dept + `TENANT` admin recipients (`services/inventory.py`) | `test_m45_low_stock_recipients_and_cycle_dedup` (`test_phase4_m45_unit.py`) | `FIXED` |
| **M45-F08** *(GOV-038 Mandatory Stock Adjustment Maker-Checker)* | Service `403` + `ACTIVE` user/membership check + DB `CHECK chk_stock_adj_distinct_approver` (`0004`) + UI peer guard | Service, PG16 concurrent `CHECK` & FE Vitest tests (`test_phase4_m45_postgres.py`, `phase4-m45-labops.test.tsx`) | `FIXED` |
| **M45-F09** *(Filter Allowlist & Pagination)* | Query param allowlist (`400` on unsupported params) + paginated selectors | `test_m45_f09_*` (`test_phase4_m45_unit.py`, `test_phase4_m45_postgres.py`) | `FIXED` |
| **M45-F13 / F14 / F15** *(UI Guards, E2E Workflow, Secret Masking & Gitleaks)* | Inactive tab query gating (`inventory/page.tsx`, `suppliers/page.tsx`), `>2`-decimal INR rejection, `role="status"` (`DataTable.tsx`), real inventory/procurement E2E (`phase4-m45-labops.spec.ts`), dynamic `provision_e2e_user.py`, `::add-mask::`, zero high-entropy test keys | `phase4-m45-labops.test.tsx` (`7` tests), `phase4-m45-labops.spec.ts`, CI `secret-scan` (`0` leaks), `--repeat-each=3 --retries=0` | `FIXED` |

---

## 5. M4.6 Verification Summary (Bookings & Bulk Asset Imports)

1. **Bookings & Conflict Prevention (`services/bookings.py`):**
   - Enforces mutually exclusive target (`LABORATORY` or `ASSET`), `ends_at > starts_at`, optional tenant-scoped `research_project_id` (`GOV-036`), and deterministic parent-first (`laboratory_id` -> `asset_id`) locking under `GOV-009` (`FOLLOW_LAB_LOCK` default vs `EXCLUSIVE_INDEPENDENT` override), backed by PostgreSQL `btree_gist` `EXCLUDE` constraints mapping concurrent collisions deterministically to `409 BOOKING_CONFLICT` (`statuses == [200, 409]` in `ThreadPoolExecutor` PG16 race test).
   - **Governance Compliance:** `GOV-015` `labops.bookings.view` remains **disabled** (`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`); canonical `research_coordinator` role remains unchanged (`test_seeded_research_coordinator_decision_and_selectors_scope`); authorized `labops.bookings.approve` non-`OWNED_ONLY` managers may self-approve own booking requests cleanly with immutable `booking_approvals` & `audit_logs` attribution.
2. **Bulk Asset Imports & Security Hardening (`services/imports.py`, `core/csv_safety.py`, `tasks.py`):**
   - Enforces file limit (`20 MB`), row cap (`5,000`), `.xlsx` zip-bomb caps (`50 MiB` uncompressed via streaming `64 KiB` decompression verification, `256` members, `<= 100:1` compression ratio, `compress_size <= len(raw_bytes)` spoof check, `read_only=True` streaming), `415` magic-byte checks, `OWNED_ONLY` write block, Celery `imports_exports` execution under `tenant_context` + active user/membership + live `evaluate_membership_rbac` + confirming-actor binding + security audit logging (`labops.import.authorization_denied`), `GOV-003` non-retired `max_assets` lock (`403 QUOTA_EXCEEDED` atomic rollback leaving 0 partial assets), `Idempotency-Key` support, and `CWE-1236` neutralization on error-report CSVs.
3. **UI, OpenAPI & E2E Integration:**
   - Regenerated unified `backend/schema/openapi-v1.yaml` and `frontend/lib/api/generated/v1.ts` covering both M4.5 and M4.6; verified `/labops/inventory`, `/labops/suppliers`, `/labops/bookings`, `/labops/bookings/[id]`, and `/labops/assets/import` cleanly in production `next build`, `Vitest` (`10` files / `66` tests), and Playwright + `@axe-core` (`42` initial + `126` `--repeat-each=3 --retries=0`).

---

## 6. Verified CI Runs & Quality Metrics

### A. Finalized M4.5 (`feat/labops-m4.5-inventory-ledger` @ `9981f73cbc3879fb871e963e58a2963215b18937`)
- **CI Run:** [`47673516163`](https://github.com/muskan-kumar-ece/labops/actions/runs/47673516163) (`4/4` jobs `success`; supersedes `1dd6dfd6` Run `47656059125`)
- **Backend Pytest (Real PG 16 `labops_app` + `labops_platform_admin` + Redis 7):**
  - Full suite (`-m "not cloud_live"`): `245 passed, 6 deselected` @ **`88.13%`** branch+statement coverage (`>= 85%` gate passed)
  - Phase-3 suite (`test_phase3_*.py`): `52 passed` @ **`89.61%`**
  - Phase-4 suite (`test_phase4_*.py`): `74 passed` @ **`87.79%`** branch+statement coverage
  - Stage 7a: Clean Phase-1 -> Phase-4 migrations + populated rollback/re-apply + isolated `labops_mig0004_test` forward/clean-reverse/fail-closed-reverse verification under `labops_migrator`.
- **Frontend:** Vitest `9` files / `56 passed`; Prettier, ESLint, `tsc --noEmit`, `npm audit`, `next build` green.
- **Playwright E2E + Axe:** `38 passed` initial + `114 passed` (`--repeat-each=3 --retries=0`, `0` retries/flakes).
- **Security Scans:** `mypy` (`0` issues / `202` files), `import-linter` (`5` contracts kept), `bandit` (`0` issues), `pip-audit` (`0` vulnerabilities), `gitleaks` (`0` leaks).

### B. Remediated M4.6 Code Baseline (`feat/labops-m4.6-bookings-bulk-imports` @ `47c53d950770ab30d2f82426d8f4ecd66fcec4e9`)
- **CI Run:** [`47677176858`](https://github.com/muskan-kumar-ece/labops/actions/runs/47677176858) (`4/4` jobs `success`; supersedes pre-integration `1f9e8ba` / `7ea72bfa` Run `47661240623`)
- **Backend Pytest (Real PG 16 `labops_app` + `labops_platform_admin` + Redis 7):**
  - Full suite (`-m "not cloud_live"`): `265 passed, 6 deselected` @ **`87.15%`** branch+statement coverage (`>= 85%` gate passed)
  - Phase-3 suite: `52 passed` @ **`87.95%`**
  - Phase-4 suite: `94 passed` @ **`85.93%`** branch+statement coverage
  - Stage 7a: Clean migrations + populated rollback/re-apply + isolated `labops_mig0004_test` forward/clean-reverse/fail-closed-reverse verification under `labops_migrator`.
- **Frontend:** Vitest `10` files / `67 passed`; Prettier, ESLint, `tsc --noEmit`, `npm audit`, `next build` green.
- **Playwright E2E + Axe:** `44 passed` initial + `132 passed` (`--repeat-each=3 --retries=0`, `0` retries/flakes).
- **Security Scans:** `mypy` (`0` issues / `205` files), `import-linter` (`5` contracts kept, `0` broken), `bandit` (`0` issues across `52,347` LOC), `pip-audit` (`No known vulnerabilities found`), `gitleaks` (`no leaks found`).

---

## 7. Independent Review Packages

### Package 1 — PR #3 (`M4.5 Inventory Ledger & Procurement APIs`)
- **Target PR:** [`PR #3`](https://github.com/muskan-kumar-ece/labops/pull/3) (`feat/labops-m4.5-inventory-ledger -> main`, `9981f73cbc3879fb871e963e58a2963215b18937`)
- **Green CI Verification:** [`47673516163`](https://github.com/muskan-kumar-ece/labops/actions/runs/47673516163)
- **Key Review Focus Areas:**
  1. `backend/apps/labops/migrations/0004_labops_m45_partial_receipts_and_maker_checker.py` & `docs/10-deployment/BACKUP_DISASTER_RECOVERY.md §7.1` (forward/fail-closed reverse guards & `FORCE RLS` temp policy cleanup)
  2. `backend/apps/billing/services.py` (`execute_idempotent_operation` whitespace/control-char key rejection + `test_phase4_m45_postgres.py` 9-scenario x 5-operation matrix)
  3. `backend/apps/labops/services/{inventory,procurement,documents}.py`, `apps/documents/services.py`, & `selectors.py` (`M45-F01` scope/ownership guards, `GOV-038` maker-checker + `M45-REV-01` docstring parity, `M45-SEC-01` mixed `FileRecord` guards, `M45-SEC-02` fail-closed `DocumentAuthorizationContext` w/ `trusted_internal`, and `LABOPS_SPECIFICATION.md §3.5` design note)
- **Independent Review Verdict:** **`READY FOR INDEPENDENT REVIEW`** — **Zero independent PR review approvals recorded yet (`reviewDecision: ""`).** *(See [M4_5_M4_6_FINAL_OWNER_SIGNOFF.md](./M4_5_M4_6_FINAL_OWNER_SIGNOFF.md).)*

### Package 2 — `M4.6 Bookings & Bulk Asset Imports` (Integrated onto Final M4.5)
- **Target Branch:** `feat/labops-m4.6-bookings-bulk-imports` (stacked atop `feat/labops-m4.5-inventory-ledger` @ `9981f73c`, code integrated at `47c53d950770ab30d2f82426d8f4ecd66fcec4e9` + companion handover docs sync commit; create PR targeting `feat/labops-m4.5-inventory-ledger` if reviewed before PR #3 merges)
- **Green CI Verification:** [`47677176858`](https://github.com/muskan-kumar-ece/labops/actions/runs/47677176858) *(plus final docs-tip CI run)*
- **Key Review Focus Areas:**
  1. `backend/apps/labops/services/bookings.py` (`FOLLOW_LAB_LOCK` / `EXCLUSIVE_INDEPENDENT` locking hierarchy, `btree_gist` conflict mapping, booking self-approval permission semantics vs `GOV-038` stock adjustments, `GOV-015` disabled, `research_coordinator` unchanged)
  2. `backend/apps/labops/tasks.py`, `backend/apps/labops/services/imports.py`, `backend/apps/labops/services/documents.py`, `backend/apps/core/csv_safety.py` (`M46-REV-01` + `M46-REL-01` Celery active user/membership + RBAC + duplicate-delivery protection, `M46-REV-02` + `M45-SEC-01/02` on `ImportJob`, `M46-REV-03` + `M46-SEC-01` streaming `64 KiB` XLSX inflation & XML `<!DOCTYPE`/`<!ENTITY` rejection, `GOV-003` atomic quota rollback, `CWE-1236`)
  3. `M46-REV-04` Frontend retry `Idempotency-Key` persistence (`BookingRequestDialog.tsx`, `BookingActionDialog.tsx`, `assets/import/page.tsx`), `.csv`/`.xlsx` validation, RBAC/lazy query gating, and expanded Playwright specs (`phase4-m46-labops.spec.ts`)
- **Independent Review Verdict:** **`READY FOR INDEPENDENT REVIEW`** — **No PR opened yet and zero independent approvals recorded.**

---

## 8. Final Milestone & Release Verdicts

| Gate / Scope | Verdict | Rationale & Open Prerequisites |
|---|---|---|
| **M4.5 (`feat/labops-m4.5-inventory-ledger` @ `9981f73c`)** | **`READY FOR INDEPENDENT REVIEW`** *(HOLD on Merge)* | All remediation, `M45-REV-01`, and `M45-SEC-01/02` checks pass `4/4` in CI Run `47673516163`; blocked from merge solely by missing fresh independent PR #3 review approval and manual owner sign-off. |
| **M4.6 (`feat/labops-m4.6-bookings-bulk-imports` integrated on M4.5)** | **`READY FOR INDEPENDENT REVIEW`** *(HOLD on Merge)* | Stacked cleanly atop `9981f73c` with zero history rewrite, `M46-REV-01`–`04` + `M46-REL-01` + `M46-SEC-01` fixed, and `4/4` CI jobs green in Run `47677176858`; awaits PR opening/targeting `feat/labops-m4.5-inventory-ledger`, manual owner sign-off, and independent review approval. |
| **Phase 4 (`LabOps MVP`) Formal Closure** | **`HOLD` (`IN PROGRESS`)** | `M4.7` (`GET /api/v1/labops/dashboard/` planned in [M4_7_IMPLEMENTATION_PLAN.md](./M4_7_IMPLEMENTATION_PLAN.md), final Phase-4 closure report & independent Phase-4 audit) has not started. |
| **Production Deployment / Commercial Launch** | **`HOLD — NOT READY`** | Phases `5`–`10`, external specialist sign-offs (`GOV-006`–`008` CA/Legal, `GOV-012` trademark, `GOV-015`–`019` Security Owner incl. ClamAV, `GOV-020`–`025` Legal/DPDP), commercial numeric/SLA/infra locks (`GOV-003`, `GOV-013`, `GOV-026`–`031`), `k6` load testing, and staging PITR DR drills remain incomplete/un-waived. |

---

## 9. Targeted Security & Release Hardening Addendum (`2026-12-06`)

Following initial audit remediation (`M45-REV-01`, `M46-REV-01`–`M46-REV-04`) and final release verification, both branches received forward-only hardening updates documented in [M4_5_M4_6_SECURITY_REMEDIATION_REPORT.md](./M4_5_M4_6_SECURITY_REMEDIATION_REPORT.md) and [M4_5_M4_6_FINAL_OWNER_SIGNOFF.md](./M4_5_M4_6_FINAL_OWNER_SIGNOFF.md):

1. **`M45-REV-01` + `M45-SEC-01/02` (M4.5 Final Tip `9981f73cbc3879fb871e963e58a2963215b18937`):** Updated `decide_stock_adjustment` docstring (`GOV-038`), documented `resolve_unreceived_purchase_recorder_ids` in `LABOPS_SPECIFICATION.md §3.5`, enforced fail-closed `DocumentAuthorizationContext` (`caller_scope` + `caller_permissions` unless explicit `trusted_internal=True`), and removed early returns in `authorize_labops_document_access` + enforced cross-table checks in `attach_asset_document`; verified `4/4` passing jobs in CI Run [`47673516163`](https://github.com/muskan-kumar-ece/labops/actions/runs/47673516163) (`245 passed, 6 deselected` @ `88.13%`, Phase-4 `74 passed` @ `87.79%`, Playwright `38` + `114` passed `--repeat-each=3 --retries=0`) and forward-merged cleanly into M4.6 (`9981f73`).
2. **`M46-REV-01`–`04` + `M46-REL-01` + `M46-SEC-01` (M4.6 Code Tip `47c53d950770ab30d2f82426d8f4ecd66fcec4e9`):** Extended mixed-link + fail-closed document context protection to `ImportJob`, protected Celery validation retries against overwriting `IMPORTING`/`COMPLETED` and duplicate execution retries on `COMPLETED`, added streaming UTF-8/UTF-16 `<!DOCTYPE`/`<!ENTITY` rejection in `_inspect_xlsx_zip_safety`, enforced client-side `.csv`/`.xlsx` checks, expanded Playwright coverage (overlap, rejection remarks, `.xlsx` template `PK`, `.txt` rejection & live upload error UI, provisioned `lab_technician` gating), and authored [M4_7_IMPLEMENTATION_PLAN.md](./M4_7_IMPLEMENTATION_PLAN.md); verified `4/4` passing jobs in CI Run [`47677176858`](https://github.com/muskan-kumar-ece/labops/actions/runs/47677176858) (`265 passed, 6 deselected` @ `87.15%`, Phase-4 `94 passed` @ `85.93%`, Vitest `10` files / `67 passed`, Playwright `44` + `132` passed `--repeat-each=3 --retries=0`). Both branches remain `READY FOR INDEPENDENT REVIEW` (HOLD on merge & M4.7).
