# LabOps — Final Owner Release Verification & Handover Sign-Off (`M4.5` & `M4.6`)

**Repository:** `muskan-kumar-ece/labops`  
**Verification Date:** `2026-12-06`  
**Document Classification:** Owner Release Verification & Handover Record — Not Independent Third-Party Security Approval  
**Mandatory Disclosure:** **Repository owner review and automated verification completed; independent third-party security review not obtained.**  
**Status Classification:** `READY FOR INDEPENDENT REVIEW` *(Both `M4.5` and `M4.6`; **`HOLD`** on merging PR #3 to `main`, opening/merging an `M4.6` PR, starting `M4.7` implementation, and production deployment)*

---

## 1. Exact Verified Repository & CI Baseline

| Reference / Gate | Verified Value | Status / Notes |
|---|---|---|
| `origin/main` | `e4a701065c7e144d56c8763bedabe79284521c3f` | Canonical Phase-4 baseline through `M4.4` (`PR #1` & `PR #2`) |
| `feat/labops-m4.5-inventory-ledger` *(Final M4.5)* | `9981f73cbc3879fb871e963e58a2963215b18937` | Forward-only remediation over `1dd6dfd6` (`M45-SEC-01`, `M45-SEC-02`, doc design note); **CI Run [`47673516163`](https://github.com/muskan-kumar-ece/labops/actions/runs/47673516163)** (`4/4` jobs `success`) |
| `PR #3` (`feat/labops-m4.5-inventory-ledger -> main`) | `OPEN`, `isDraft: false`, `reviewDecision: ""` | Zero force-pushes; awaits independent review approval |
| `merge-base(M4.5, M4.6)` | `9981f73cbc3879fb871e963e58a2963215b18937` | Linear forward-only ancestry preserved (`--no-ff` merges `138cde2`, `9981f73`) |
| `feat/labops-m4.6-bookings-bulk-imports` *(Verified Code Tip)* | `47c53d950770ab30d2f82426d8f4ecd66fcec4e9` | Forward-merged M4.5 `9981f73` + M4.6 task/XLSX/E2E hardening (`M46-REL-01`, `M46-SEC-01`, expanded `5.D` E2E) + `M4_7_IMPLEMENTATION_PLAN.md`; **CI Run [`47677176858`](https://github.com/muskan-kumar-ece/labops/actions/runs/47677176858)** (`4/4` jobs `success`) *(followed only by final handover docs sync commit)* |

---

## 2. Automated Verification Evidence (Executed After Final Code & Test Changes)

- [x] **M4.5 Backend PostgreSQL 16 + RLS + Stage 7a Migration CI (`9981f73` / Run `47673516163`):** `245 passed, 6 deselected` @ **`88.13%`** branch+statement coverage (`>= 85%` gate passed); Phase-3 `52 passed` @ **`89.61%`**; Phase-4 `74 passed` @ **`87.79%`**; `mypy` `0` issues (`202` files); `import-linter` `5` contracts kept; `bandit` `0` issues; `pip-audit` `0` known vulnerabilities.
- [x] **M4.5 Frontend CI (`9981f73` / Run `47673516163`):** Vitest `9` files / `56 passed`, Prettier, ESLint, `tsc --noEmit`, `npm audit`, and Next.js production build passed.
- [x] **M4.5 Playwright E2E + `@axe-core` (`9981f73` / Run `47673516163`):** `38 passed` initial + `114 passed` under `--repeat-each=3 --retries=0` (`0` flakes).
- [x] **M4.5 Gitleaks Secret Scan (`9981f73` / Run `47673516163`):** `0` secrets leaked across full Git history.
- [x] **M4.6 Backend PostgreSQL 16 + RLS + Stage 7a Migration CI (`47c53d9` / Run `47677176858`):** `265 passed, 6 deselected` @ **`87.15%`** branch+statement coverage (`>= 85%` gate passed); Phase-3 `52 passed` @ **`87.95%`**; Phase-4 `94 passed` @ **`85.93%`**; `mypy` `0` issues (`205` files); `import-linter` `5` contracts kept (`0` broken); `bandit` `0` issues (`52,347` LOC); `pip-audit` `0` known vulnerabilities.
- [x] **M4.6 Frontend CI (`47c53d9` / Run `47677176858`):** Vitest `10` files / `67 passed`, Prettier, ESLint, `tsc --noEmit`, `npm audit`, and Next.js production build passed (`36` routes).
- [x] **M4.6 Playwright E2E + `@axe-core` (`47c53d9` / Run `47677176858`):** `44 passed` initial + `132 passed` under `--repeat-each=3 --retries=0` (`0` flakes), including overlap warning, required rejection remarks, `.xlsx` `PK` template check, client-side `.txt` rejection & live upload error surfacing, and provisioned `lab_technician` UI RBAC gating.
- [x] **M4.6 Gitleaks Secret Scan (`47c53d9` / Run `47677176858`):** `0` secrets leaked (`no leaks found`).
- [x] **Governance & Flag Integrity Verification:** Confirmed `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False` across `config/settings/base.py`, `permissions/catalog.py`, `permissions/role_services.py`, `permissions/evaluator.py`, and `labops/views.py` (`labops.bookings.view` unseeded); `research_coordinator` role defaults unchanged.

---

## 3. Security, Concurrency, Data Integrity & Governance Verification Summary

### A. M4.5 — Inventory Ledger, Adjustments & Procurement
1. **Tenant Isolation & Purchase/Invoice Access (`M45-F01`):** `_scoped_purchase_records_queryset`, `purchase_allowed_in_scope`, and `get_purchase_record_for_scope` (`apps/labops/selectors.py`) clamp assets, labs, and location assignments strictly to the caller's `ScopeResolver` and `tenant_context`. Documented design observation (`docs/04-modules/LABOPS_SPECIFICATION.md §3.5`): unreceived consumable purchase records (before initial receipt creates a `StockTransaction` with `location_id`) are resolved via `resolve_unreceived_purchase_recorder_ids` and visible only to `TENANT` admins or the recording `membership_id`.
2. **Stock Ledger Immutability & Concurrency (`M45-F06`):** `stock_transactions` enforces PostgreSQL append-only triggers (`prevent_immutable_mutation()`) + `REVOKE UPDATE/DELETE` for `labops_app`; inventory mutations lock rows via `select_for_update()`, validated by a 10-thread concurrent issue exhaustion test (`4` committed, `6` rejected `409 INSUFFICIENT_STOCK`).
3. **Partial PO Receipts & Over-Receipt Protection (`M45-F06`):** `PurchaseRecord` row locking + cumulative quantity guards prevent over-receipt while allowing multi-batch receipts under partial index `idx_stock_tx_purchase_record` (`labops/0004`).
4. **Idempotency Across Create/Transact/Adjust/Decide (`M45-F02`/`F03`):** `execute_idempotent_operation` rejects invalid whitespace/control characters in `Idempotency-Key`, replays exact `200`/`201` responses, and rejects payload drift with `422` across all 5 M4.5 mutation endpoints (`9`-scenario x `5`-operation PG16 matrix).
5. **Mandatory `GOV-038` Maker-Checker (`M45-F08` / `M45-REV-01`):** `decide_stock_adjustment` (`apps/labops/services/inventory.py`) enforces distinct peer approver (`requested_by_membership_id != approver_membership_id`), `MembershipStatus.ACTIVE`, `UserStatus.ACTIVE`, `labops.inventory.adjust`, location scope, and DB check constraint `chk_stock_adj_distinct_approver` (`labops/0004`).
6. **Migrations `0003` & `0004` Safety (`M45-F05`/`F06`):** `0003` deduplicates per-tenant normalized supplier names inside `set_config` RLS scope before adding `uq_suppliers_tenant_name_lower`; `0004` uses a temporary `FORCE RLS` check policy (`_tmp_migrator_0004_adj_check`, dropped in `finally:`) forward and fails closed cleanly (`_verify_safe_downgrade_from_0004`) on reverse if `>1` receipt per PO exists; verified in CI Stage 7a under `labops_migrator`.
7. **Low-Stock Notification Deduplication (`M45-F07`):** Uses replenishment cycle deduplication key `inv_low:{cid}:{cycle}` and notifies scoped campus/department/`TENANT` admins cleanly across depletion cycles.
8. **Mixed-Resource `FileRecord` Linking (`M45-SEC-01`) & Fail-Closed `DocumentAuthorizationContext` (`M45-SEC-02`):** `attach_asset_document` invokes `validate_labops_file_for_linking(..., exclude_asset_id=asset.id, lock_file_record=True)` across all 5 link tables (`AssetDocument`, `MaintenanceAttachment`, `CalibrationRecord`, `PurchaseRecord`, `ImportJob`); `authorize_labops_document_access` evaluates all 5 tables using `matched_any` with zero early returns; `create_presigned_upload`, `create_download_url`, and LabOps document wrappers fail closed if `caller_scope is None` or `caller_permissions is None` unless explicitly invoked with `trusted_internal=True`, while preserving `TENANT` administrator access.

### B. M4.6 — Bookings, Approvals & Bulk CSV/XLSX Asset Imports
9. **Bookings Conflict Prevention & Approvals (`GOV-009`, `GOV-036`):** Enforces exclusive `LABORATORY`/`ASSET` target, deterministic parent-first (`laboratory_id` -> `asset_id`) lock ordering under `FOLLOW_LAB_LOCK` vs `EXCLUSIVE_INDEPENDENT`, PostgreSQL `btree_gist` `EXCLUDE` constraints (`409 BOOKING_CONFLICT` in parallel race test), optional `research_project_id`, and immutable `booking_approvals` audit logging for authorized `labops.bookings.approve` managers (`scope != OWNED_ONLY`).
10. **Celery Re-Authorization & Duplicate Delivery Safety (`M46-REV-01`, `M46-REL-01`):** `_resolve_active_job_scope` re-verifies `MembershipStatus.ACTIVE`, `UserStatus.ACTIVE`, matching user/membership/actor IDs, live `evaluate_membership_rbac` (`labops.assets.import`), non-`OWNED_ONLY` `ScopeResolver`, and target `import_job_allowed_in_scope`, logging `"labops.import.authorization_denied"` on denial. `mark_import_job_failed` honors `skip_statuses`: `validate_import_job_task` protects `(IMPORTING, COMPLETED)` so stale validation redeliveries cannot overwrite in-progress/completed imports or zero row counts, and `execute_import_job_task` protects `COMPLETED` against duplicate delivery (`12` PG16 scenarios passed).
11. **Bulk Import RBAC, Quotas & XLSX/CSV Security (`M46-REV-02`, `M46-REV-03`, `M46-SEC-01`):** Enforces `labops.assets.import` and non-`OWNED_ONLY` scope across generic `/api/v1/documents/` routes, `/labops/assets/imports/upload-url/`, and error report downloads; locks active non-retired asset quota (`GOV-003`) with atomic rollback on breach; enforces streaming `64 KiB` XLSX decompression checks (`50 MiB` cap, `256` members, `<= 100:1` ratio, `compress_size <= archive_size`, exact size parity), explicit XML/rels `<!DOCTYPE`/`<!ENTITY` detection across UTF-8 & UTF-16 streams + `defusedxml`-protected `openpyxl`, and `CWE-1236` formula neutralization on error CSVs.
12. **Frontend Retry Safety, Gating & E2E Coverage (`M46-REV-04`):** Preserves `Idempotency-Key` (and cached uploaded `sourceFileId`) across retryable `onError` failures, gates queries by permissions/`OWNED_ONLY`, enforces `.csv`/`.xlsx` selection validation client-side, and passes Playwright + Axe across booking overlap/rejection remarks, `.xlsx` template download, `.txt` rejection/live upload error UI, and `lab_technician` gating.
13. **Governance Register Sync (`GOV-001`–`038`):** `15` `APPROVED`, `8` `PENDING`, `15` `PENDING SPECIALIST REVIEW`; `GOV-015` remains disabled (`False`).

---

## 4. Operational & Production Readiness Breakdown (Four Explicit Buckets)

1. **Implemented & CI Verified (`M4.1`–`M4.6`):**
   - Backend models, PostgreSQL 16 `FORCE RLS`, triggers, `btree_gist` booking exclusions, `0001..0004` migrations (Stage 7a `labops_migrator`), Celery import worker re-authorization & duplicate-delivery guards, streaming XLSX zip/XML defenses, S3 document access controls, OpenAPI schema & TS client sync, React UI flows, Vitest (`67 passed`), backend PG16 (`265 passed` @ `87.15%`), Playwright `--repeat-each=3` (`132 passed`), Bandit (`0`), MyPy (`0`), Import-Linter (`5/5`), Gitleaks (`0`).
2. **Pending Repository Owner Manual Review & Release Actions:**
   - Owner manual inspection of checkboxes in Section 5 below.
   - Fresh independent PR review & approval on `PR #3` (`M4.5`) before merging `feat/labops-m4.5-inventory-ledger -> main`.
   - Opening and independently reviewing the `M4.6` PR after `M4.5` stabilizes/merges.
3. **Open Independent Review & External Specialist Sign-Offs:**
   - Independent third-party security review of `M4.5` and `M4.6` (`reviewDecision` empty; author-side remediation & owner verification do **not** substitute for independent review).
   - **Chartered Accountant (`GOV-006`, `GOV-007`, `GOV-008`):** GST/SAC rates, tax retention, invoice compliance rules.
   - **Legal Counsel (`GOV-012`, `GOV-020`–`GOV-025`):** Trademark clearance, DPDP Act Privacy Notice/Terms/DPA, student/minor safeguards, sub-processor disclosures, statutory breach SLAs.
   - **Security Owner (`GOV-015`–`GOV-019`):** Proposed `.view`/support RBAC permission activation (`GOV-015` currently `False`), JWT TTL lock (`GOV-016`, `GOV-017`), login/MFA rate-limit lock (`GOV-018`), and mandatory production **ClamAV / AV malware scanning activation (`GOV-019`, currently `SKIPPED` in dev/CI)**.
4. **Pending Phase-4 Closure & Pre-Production Operational Gates:**
   - **M4.7 (`AC-LAB-10`):** Basic operational dashboard (`GET /api/v1/labops/dashboard/`, `11` §3.8 cards per `GOV-037`) + independent Phase-4 closure audit (`docs/11-project-management/M4_7_IMPLEMENTATION_PLAN.md`).
   - **Phases `5`–`10`:** ResearchOps (`5`), IndustryOps (`6`), Global Search & Workflows (`7`), Advanced Analytics + Recharts + Redis Cache (`8`), Performance `k6`/Locust Load Benchmarks (`9`, `PRC-14-02`), Production Cloud Infrastructure, Staging PITR Disaster-Recovery Drills & Launch (`10`).
   - **Unresolved Commercial/Infra/SLA Targets (`GOV-003`, `GOV-013`, `GOV-026`–`GOV-031`):** Numeric tier pricing/quotas, daily bookable open-hours SLA (`GOV-013`), managed vendor contracts/DPAs (Cloud DB/Redis/S3/SMTP/Sentry), RTO/RPO drills, and log/audit retention policies.

---

## 5. Manual Owner Review Checklist *(Must Remain Unchecked Until Owner Signs Off)*

### A. M4.5 — Inventory Ledger and Procurement (`9981f73`)
- [ ] Review tenant isolation for inventory, suppliers, purchase records, and invoices (`selectors.py`, `services/documents.py`, including documented unreceived consumable PO limitation).
- [ ] Verify department and campus scope restrictions across inventory transfers, stock transactions, and purchase records.
- [ ] Review stock transaction append-only immutability (`stock_transactions` PG triggers) and concurrent stock balance locking.
- [ ] Verify idempotency key validation and payload-conflict handling across purchase creation, stock transactions, and stock adjustments.
- [ ] Verify partial purchase receipts (`idx_stock_tx_purchase_record`) and over-receipt protection.
- [ ] Confirm mandatory `GOV-038` maker-checker enforcement (`decide_stock_adjustment` peer policy & `chk_stock_adj_distinct_approver`) prevents self-approval.
- [ ] Review database migrations `0003` and `0004` forward (`_verify_safe_forward_0004`) and fail-closed reverse (`_verify_safe_downgrade_from_0004`) safety guards.
- [ ] Confirm low-stock notification deduplication across replenishment cycles (`inv_low:{cid}:{cycle}`).
- [ ] Review multi-resource `FileRecord` linking (`attach_asset_document`, `authorize_labops_document_access` `matched_any`) and fail-closed `DocumentAuthorizationContext` (`trusted_internal` guard).
- [ ] Review error handling (`409` delete conflict, `422` validation, `403` permission errors).

### B. M4.6 — Bookings and Bulk Asset Imports (`47c53d9`)
- [ ] Review booking conflict locking (`FOLLOW_LAB_LOCK` vs `EXCLUSIVE_INDEPENDENT`), `btree_gist` exclusion mapping, and approval audit logging.
- [ ] Verify Celery task re-authorization (`_resolve_active_job_scope`) and duplicate/stale retry safety (`IMPORTING` / `COMPLETED` preservation).
- [ ] Verify bulk import RBAC (`labops.assets.import`), `OWNED_ONLY` write block, streaming `64 KiB` XLSX zip-bomb checks, and XML `<!DOCTYPE`/`<!ENTITY` protections.
- [ ] Verify `GOV-003` non-retired `max_assets` quota lock and atomic transaction rollback on failure.
- [ ] Verify frontend retry `Idempotency-Key` persistence, permission/lazy query gating, and Playwright workflow assertions.

### C. Governance & Production Readiness
- [ ] Confirm `GOV-001`–`GOV-038` dispositions (`15` Approved / `8` Pending / `15` Pending Specialist Review) and verify `GOV-015` remains `False`.
- [ ] Confirm all external specialist blockers (`GOV-006`–`008`, `GOV-012`, `GOV-015`–`025`), independent security review, `M4.7`, and Phases `5`–`10` / staging DR drills remain prerequisites before any production deployment.
