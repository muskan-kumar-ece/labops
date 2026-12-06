# LabOps Module — Functional Specification

**Document Status:** Active (Wave 4 — Core Operational Modules)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 4.1A`, `Sec 6`, `Sec 10.3`)  
**Architecture & DB Contracts:** [SYSTEM_ARCHITECTURE.md](../01-architecture/SYSTEM_ARCHITECTURE.md) | [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) | [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md)  
**Security & Business Rules:** [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md) | [BUSINESS_LOGIC_SPECIFICATION.md](../06-business/BUSINESS_LOGIC_SPECIFICATION.md)

---

## 1. Purpose, Scope & Priority Legend

This document defines the functional behavior, workflows, state transitions, role mappings, dashboard formulas, and scope priorities for **Module A — LabOps (Laboratory Operations Management)** inside the unified LabOps SaaS platform.

### Priority Classification Legend
- **`P0` (Launch Essential):** Required for simultaneous 3-module MVP launch (Weeks 1–12).
- **`P1` (Post-Launch Wave 1 Stabilization):** High-value refinement immediately following initial pilots.
- **`P2` (Post-Launch Wave 2 Advanced LabOps):** Deeper automation/analytics deferred beyond initial MVP.
- **`OUT OF SCOPE`:** Explicitly excluded (`Master PRD Sec 2.4` — e.g., hardware instrument control, full ERP/accounting, statutory calibration certification authority).

### Role Mapping Convention (`AUTHENTICATION_AUTHORIZATION.md`)
Actors map strictly to canonical roles: `institution_owner`, `institution_admin`, `university_admin`, `campus_admin`, `department_head`, `lab_manager` *(maps to PRD "Laboratory In-charge")*, `lab_technician`, `faculty_member`, `research_coordinator`, `inventory_manager`, `auditor`, `read_only_user`.

---

## 2. Functional Capabilities & MVP Scope Matrix

| Area | Feature | Priority | Authoritative Tables (`DATA_DICTIONARY.md`) | Schema Status |
|---|---|---|---|---|
| **3.1 Inst & Labs** | Institution profile, campuses, departments | `P0` | `tenants`, `campuses`, `departments` | Existing |
| **3.1 Inst & Labs** | Lab types, laboratories, in-charge, capacity, operational status | `P0` | `laboratory_types`, `laboratories` | Existing |
| **3.1 Inst & Labs** | Laboratory-level general document attachments | `P1` | `file_records` + proposed `laboratory_documents` | **Proposed Schema Change (`PSC-01`)** |
| **3.2 Assets** | Categories, registration, `qr_identifier` generation, authenticated QR lookup | `P0` | `asset_categories`, `assets` | Existing |
| **3.2 Assets** | Custodian assignments, lab transfers, status history, archival/decommissioning | `P0` | `asset_assignments`, `asset_transfers`, `asset_status_history` | Existing |
| **3.2 Assets** | Purchase/warranty/supplier details, asset documents | `P0` | `assets`, `suppliers`, `asset_documents`, `file_records` | Existing |
| **3.3 Maintenance** | Fault reporting, triage, priority, technician assignment, repair logs, expenses, attachments, closure | `P0` | `maintenance_tickets`, `maintenance_assignments`, `maintenance_records`, `maintenance_attachments` | Existing |
| **3.3 Maintenance** | Manual preventive ticket tagging (`ticket_type`) | `P1` | `maintenance_tickets` extension | **Proposed Schema Change (`PSC-02`)** |
| **3.3 Maintenance** | Automated recurring preventive maintenance schedules | `P2` | Future `preventive_maintenance_schedules` (`Master PRD Sec 18 Wave 2`) | **Proposed Schema Change (`PSC-02`)** |
| **3.4 Calibration** | Calibration providers, records, certificates, due dates, overdue alerts, history | `P0` | `calibration_providers`, `calibration_records`, `file_records` | Existing |
| **3.5 Inventory** | Categories, consumables, locations, receipts, issues, returns, min thresholds, alerts | `P0` | `inventory_categories`, `consumables`, `inventory_locations`, `inventory_balances`, `stock_transactions` | Existing |
| **3.5 Inventory** | Approval-gated stock adjustments & supplier purchase records | `P0` | `stock_adjustments`, `suppliers`, `purchase_records` | Existing |
| **3.5 Inventory** | Inter-location stock transfers (`TRANSFER_OUT`/`TRANSFER_IN` pair) | `P1` | `stock_transactions` (`TRANSFER_IN`/`TRANSFER_OUT` exist) | Existing |
| **3.6 Bookings** | Lab & asset booking requests, approvals, rejections, cancellations, conflict locks, project links | `P0` | `bookings`, `booking_approvals` | Existing (`FOLLOW_LAB_LOCK` **Default `APPROVED` (`GOV-009`)** w/ `EXCLUSIVE_INDEPENDENT` override) |
| **3.7 Docs & Import** | CSV/Excel asset bulk import (`import_jobs`), CSV/PDF reports | `P0` | `import_jobs`, `data_exports`, `file_records` | Existing |
| **3.8 Dashboard** | Phase-4 basic operational dashboard summary (`§3.8` / `AC-LAB-10`); Phase-8 advanced analytics, trends, Recharts & Redis cache (`GOV-037`) | `P0` | Aggregations over `assets`, `maintenance_*`, `calibration_*`, `inventory_*`, `bookings` | Existing |

---

## 3. Detailed Functional Specifications

### 3.1 Institution and Laboratory Management
- **Institution Profile & Campuses (`P0`):** `tenants` holds legal name, registration identifier, timezone (`Asia/Kolkata`), and status. Every tenant receives an auto-created default `"Main Campus"` (`is_default = true`, `ADR-006`). Single-campus plans hide redundant campus creation screens while preserving `campus_id` integrity. Multi-campus universities manage multiple `campuses` up to `max_campuses`.
- **Departments (`P0`):** `departments` belong to exactly one `campus_id`, carry unique `(tenant_id, campus_id, code)`, and optionally link `head_membership_id` (`department_head`).
- **Laboratory Registry (`P0`):**
  - Managed via `labops.laboratories.manage` (creates/updates `laboratories` within `max_laboratories` plan quota).
  - Required links: `campus_id`, `department_id` (enforced via composite FK), `laboratory_type_id`, unique `(tenant_id, campus_id, code)`, `name`, `room_number`, `capacity >= 0`, `incharge_membership_id` (`lab_manager`), `is_bookable`, `lock_contained_assets` (default `true`), and `status` (`ACTIVE`, `UNDER_MAINTENANCE`, `INACTIVE`).
- **Laboratory Documents (`P1` — `PSC-01`):** Attaching lab-level safety SOPs or layout drawings requires a future `laboratory_documents` link table (`laboratories ↔ file_records`) or `file_records` association (`DATA_DICTIONARY.md` currently covers `asset_documents`, `maintenance_attachments`, `project_documents`, and `industry_documents`).
- **Role Matrix:** Create/Edit: `institution_owner`, `institution_admin`, `university_admin`, `campus_admin`, `department_head` (dept), `lab_manager` (dept). View: All institutional staff within scope (`ScopeResolver`).

### 3.2 Equipment and Asset Management
- **Asset Registration (`P0`):**
  - Requires `labops.assets.create` and checks `max_assets` subscription quota. Under `GOV-003` (`2026-12-01`), `max_assets` counts eligible assets and **excludes** `operational_status IN ('DECOMMISSIONED', 'DISPOSED')`, while preserving decommissioned/disposed records permanently (numeric tier caps remain `PENDING`).
  - Captures `laboratory_id` (auto-deriving `campus_id` and `department_id`), `category_id`, unique `asset_code`, `name`, `manufacturer`, `model_number`, `serial_number`, `purchase_date`, `purchase_cost_paise` (`BIGINT` paise), `warranty_expiry`, `supplier_id`, `condition` (`EXCELLENT`..`DAMAGED`), `operational_status` (`ACTIVE` default), `is_bookable`, `booking_mode` (`FOLLOW_LAB_LOCK` **Default `APPROVED` (`GOV-009`)** or permitted `EXCLUSIVE_INDEPENDENT` override), and `specifications`.
  - Server generates an unguessable 128-bit+ `qr_identifier` automatically on creation (`SECURITY_SPECIFICATION.md`).
  - Inserts initial creation entry in `asset_status_history`.
- **QR Code Generation & Authenticated Lookup (`P0`):**
  - Server renders downloadable/printable QR labels encoding `https://<app-domain>/q/{qr_identifier}`.
  - Scanning opens authenticated `/q/{qr_identifier}` → verifies active session, active `tenant_id`, and `labops.assets.view` + scope. Unauthenticated users redirect via `/login?next=/q/{qr_identifier}`; mismatched tenants receive uniform `404`. Permitted users see asset summary, docs, calibration due status, and a contextual **"Report Maintenance"** button (`labops.maintenance.create`).
- **Asset Assignments (`P0`):** Assigning or changing custodian writes `asset_assignments` (`unassigned_at = NULL` partial unique enforces at most 1 active custodian per asset).
- **Asset Transfers (`P0`):** Moving an asset to another laboratory executes atomically (`@transaction.atomic`): updates `assets.laboratory_id` (plus `department_id`, `campus_id` per composite FK), verifies caller has permission across source/target labs, and appends an immutable `asset_transfers` row. Cancelling/flagging upcoming bookings tied to the old lab is handled cleanly.
- **Asset Lifecycle, Archival & Decommissioning (`P0`):**
  - Allowed states: `ACTIVE`, `UNDER_MAINTENANCE`, `INACTIVE`, `DECOMMISSIONED`, `DISPOSED`.
  - Transitioning to `UNDER_MAINTENANCE`, `INACTIVE`, `DECOMMISSIONED`, or `DISPOSED` writes immutable `asset_status_history` and blocks new booking approvals.
  - **Deletion Guard (`ADR-011`):** Hard delete (`labops.assets.delete`) is rejected (`409 Conflict`) once *any* maintenance ticket, calibration record, booking, transfer, or assignment exists; permanent retirement must use `DECOMMISSIONED` or `DISPOSED`.

```mermaid
stateDiagram-v2
    [*] --> ACTIVE: Asset Registered (or Imported)
    ACTIVE --> UNDER_MAINTENANCE: Fault / Calibration Outage
    UNDER_MAINTENANCE --> ACTIVE: Maintenance Closed / Repaired
    ACTIVE --> INACTIVE: Temporary Storage / Idle
    INACTIVE --> ACTIVE: Reactivated
    ACTIVE --> DECOMMISSIONED: Retired (History Preserved)
    INACTIVE --> DECOMMISSIONED: Retired (History Preserved)
    UNDER_MAINTENANCE --> DECOMMISSIONED: Beyond Economical Repair
    DECOMMISSIONED --> DISPOSED: Scrapped / Sold / Written Off
```

### 3.3 Maintenance Management
- **Corrective Maintenance (`P0`):**
  1. Any permitted staff member (`labops.maintenance.create`) reports a fault on an asset (`OPEN`) with `priority` (`LOW`, `MEDIUM`, `HIGH`, `CRITICAL`) and optional `maintenance_attachments` (`file_records`). System generates `ticket_number` (e.g., `MNT-YYYY-NNNN`) and optionally alerts Lab In-charge (`outbox_events`: `labops.maintenance.reported`).
  2. `lab_manager` / `department_head` reviews (`IN_REVIEW`) and assigns a `lab_technician` (`maintenance_assignments`, `is_current = true` → ticket status `ASSIGNED`; emits `labops.maintenance.assigned`). If asset is inoperable, manager transitions asset `operational_status → UNDER_MAINTENANCE` (automatically flagging impacted upcoming bookings).
  3. Technician transitions ticket `ASSIGNED → IN_PROGRESS` (or `WAITING_PARTS` when vendor spares are ordered) and appends `maintenance_records` (`work_summary`, `parts_replaced`, `repair_cost_paise`, `external_vendor_name`, `downtime_minutes`, proof attachments).
  4. Technician marks `RESOLVED`; `lab_manager` verifies and transitions `RESOLVED → CLOSED`, restoring asset `operational_status → ACTIVE` if repaired (`labops.maintenance.closed`).
- **Ticket Statuses & Transitions:**
  - `OPEN → IN_REVIEW | ASSIGNED | CANCELLED`
  - `IN_REVIEW → ASSIGNED | CANCELLED`
  - `ASSIGNED → IN_PROGRESS | WAITING_PARTS | CANCELLED`
  - `IN_PROGRESS ↔ WAITING_PARTS → RESOLVED`
  - `RESOLVED → CLOSED | IN_PROGRESS` *(reopen if verification fails)*
- **Preventive Maintenance (`P1` Manual / `P2` Automated):** Manual preventive work orders (`PSC-02` optional `ticket_type` column) are `P1`; automated recurring calendar/usage-based PM scheduling (`preventive_maintenance_schedules`) is **`P2`** per `Master PRD Sec 18 Wave 2`.

### 3.4 Calibration Management (`P0`)
- **Non-Certification Boundary:** LabOps records calibration events, vendor references (`calibration_providers`), due dates, and uploaded certificates (`file_records`) solely for institutional operational tracking. LabOps is **not** a statutory calibration laboratory or accreditation body (`Master PRD Sec 2.4`).
- **Workflow:**
  1. Authorized staff (`labops.calibration.manage`) registers `calibration_providers` and records `calibration_records` (`calibrated_at`, `next_due_date`, `result`: `PASS` | `FAIL` | `CONDITIONAL` | `SCHEDULED`, `certificate_number`, `certificate_file_id`, `cost_paise`).
  2. Saving a completed event clears `is_latest = false` on the previous record and sets `is_latest = true` on the new record inside `@transaction.atomic()`, preserving 100% immutable calibration history.
  3. Daily Celery Beat job checks `is_latest = true` records and fires deduplicated outbox alerts (`labops.calibration.due_soon` at configurable 30d/7d thresholds and `labops.calibration.overdue` when `next_due_date < today`).
  4. `FAIL` outcome recommends/triggers transitioning the asset to `UNDER_MAINTENANCE` or `INACTIVE` and creating a maintenance ticket.

### 3.5 Inventory Management (`P0` / `P1`)
- **Master & Locations (`P0`):** Manage `inventory_categories`, `consumables` (`sku`, `unit_of_measure`, `minimum_threshold`), `inventory_locations`, `suppliers`, and `purchase_records`.
- **Atomic Stock Ledger (`P0`):**
  - `stock_transactions` is strictly append-only (`OPENING`, `RECEIPT`, `ISSUE`, `RETURN`, `ADJUSTMENT_IN`, `ADJUSTMENT_OUT`, `TRANSFER_IN`, `TRANSFER_OUT`).
  - Every movement locks the matching `(tenant_id, consumable_id, location_id)` row in `inventory_balances` via `SELECT ... FOR UPDATE`, ensures `(current_quantity + delta_quantity) >= 0`, updates `inventory_balances.current_quantity`, and inserts `stock_transactions` with exact `balance_after`.
  - Issuing consumables (`ISSUE`) may optionally link `research_project_id` (`ADR-010`, referencing the minimal foundational `researchops.ResearchProject` model in Phase 4 per `GOV-036`; ResearchOps workflows remain Phase 5).
  - Whenever total consumable balance across active locations drops to `<= minimum_threshold`, the service emits `labops.inventory.low_stock`.
- **Stock Adjustments (`P0` — Mandatory Maker-Checker per `GOV-038`):** Staff request variances in `stock_adjustments` (`PENDING`); only a **distinct** active peer member holding `labops.inventory.adjust` within store scope can approve (`APPROVED`) or reject (`REJECTED`). Self-approval/self-decision is prohibited at both the service layer (`403`) and PostgreSQL `CHECK` constraint (`chk_stock_adj_distinct_approver`), and service-layer RBAC + membership/user active checks execute even on internal callers. Approval atomically posts `ADJUSTMENT_IN`/`ADJUSTMENT_OUT` to `stock_transactions`, while rejection leaves balances untouched.
- **Partial PO Receipts & Procurement Linking (`P0`):** Consumable `purchase_records` support zero, one, or multiple partial `RECEIPT` ledger entries up to `purchase_records.quantity` (row-locked via `PurchaseRecord` `SELECT ... FOR UPDATE`), exposing `received_quantity`, `remaining_quantity`, `receipt_status` (`UNRECEIVED`, `PARTIALLY_RECEIVED`, `RECEIVED`, `ASSET`), `linked_receipt_count`, and `linked_receipts`. Linking requires explicit `labops.suppliers.manage` plus store scope across all linked locations, and M4.5 mutating endpoints (`POST /stock-transactions/`, `POST /stock-adjustments/`, `POST /stock-adjustments/{id}/decide/`, `POST /purchase-records/`) strictly require `Idempotency-Key` (`400` missing / `422` payload mismatch). *(Design observation: unreceived consumable POs with no store `StockTransaction` yet resolve scope conservatively via `resolve_unreceived_purchase_recorder_ids`, so `TENANT`- or `OWNED_ONLY`-recorded unreceived consumable POs remain hidden from `CAMPUS`/`DEPARTMENT`-scoped users until received into an in-scope store.)*
- **Inter-Location Stock Transfers (`P1`):** Moving stock between two `inventory_locations` executes paired `TRANSFER_OUT` and `TRANSFER_IN` transactions inside one atomic transaction.

### 3.6 Laboratory and Asset Booking (`P0`)
- **Target Model (`ADR-011`):** Bookings target **either** a `LABORATORY` (`laboratory_id`) **or** an individual `ASSET` (`asset_id`), enforced by PostgreSQL `CHECK` constraint, with optional `research_project_id` (`ADR-010`, referencing minimal foundational `researchops.ResearchProject` in Phase 4 per `GOV-036`; ResearchOps workflows remain Phase 5).
- **Availability Preview & Overlap Prevention:** `GET`/`POST /api/v1/labops/bookings/availability/` previews conflicts cleanly before submission; PostgreSQL `btree_gist` `EXCLUDE` constraints guarantee two `APPROVED` / `CHECKED_IN` reservations for the same lab or asset can never overlap in `[starts_at, ends_at)`.
- **Cross-Level `FOLLOW_LAB_LOCK` Behavior *(`GOV-009` `APPROVED` `2026-11-27` — Default Policy w/ Overrides)*:**
  - By default (`laboratories.lock_contained_assets = true` and `assets.booking_mode = 'FOLLOW_LAB_LOCK'`), approving an exclusive laboratory booking acquires parent-first advisory/row locks and blocks conflicting bookings on contained `FOLLOW_LAB_LOCK` assets, and approving an asset booking verifies its parent lab is not exclusively reserved during that window. Assets flagged `EXCLUSIVE_INDEPENDENT` bypass parent lab locks.
- **Authorization, Read Visibility & Decision Governance:**
  - `GOV-015` proposed `labops.bookings.view` remains **disabled** (`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`); booking reads require canonical fallback permissions (`labops.laboratories.view`, `labops.assets.view`, `labops.bookings.request`, or `labops.bookings.approve`) with `OWNED_ONLY` limited to the caller's own requests.
  - Unlike inventory stock adjustments (`GOV-038` dual-actor maker-checker), authorized non-`OWNED_ONLY` approvers holding `labops.bookings.approve` within lab scope may approve their own `PENDING` booking requests (subject to overlap/`FOLLOW_LAB_LOCK` checks and full actor attribution in `booking_approvals` + `audit_logs`). Rejection (`POST /.../reject/`) requires non-empty `remarks`.
- **Status Transitions & Concurrency:**
  - `PENDING → APPROVED | REJECTED | CANCELLED` (requester may cancel `PENDING` or `APPROVED` prior to `starts_at`; optimistic `expected_updated_at` check prevents stale approval/cancellation races with `409 CONCURRENT_MODIFICATION`; all transitions record immutable `booking_approvals` rows and emit `labops.booking.*` outbox events).
  - `APPROVED → CHECKED_IN | CANCELLED` (or maintenance outage sets `impact_flagged = true` and notifies requester).
  - `CHECKED_IN → COMPLETED`.

### 3.7 Documents, Reporting & Bulk Import (`P0`)
- All attachments store in private S3 via `file_records` (`documents` service) and short-lived signed URLs.
- **CSV / Excel Asset Bulk Import (`P0`, `ADR-012`):** `GET /assets/imports/template/` provides formula-safe `.csv`/`.xlsx` templates; `POST /assets/imports/upload-url/` + `/assets/imports/` stages `.csv`/`.xlsx` uploads (`MAX_IMPORT_FILE_BYTES = 20 MB`, `MAX_IMPORT_ROWS = 5000`, `.xlsx` zip-bomb & metadata-spoof guards streaming every archive entry in `64 KiB` chunks while bounding uncompressed size to `50 MB` (`50 MiB`), member count to `256`, compression ratio `<= 100:1`, and exact per-entry inflated byte parity, followed by `read_only=True` workbook parsing) → synchronous or Celery `imports_exports` async validation & execution (re-authorizing both active `MembershipStatus.ACTIVE` and `UserStatus.ACTIVE`, verifying live `evaluate_membership_rbac()` `labops.assets.import` permission, non-`OWNED_ONLY` `ScopeResolver`, confirming-actor consistency, and logging `"labops.import.authorization_denied"` audit entries on denial without leaking cross-tenant details; populating `PREVIEW_READY` with customizable column mapping, `asset_code` uniqueness, and `max_assets` headroom under `GOV-003`) → strictly `labops.assets.import`-gated error CSV download and `/api/v1/documents/` import-file access (`CWE-1236`-neutralized) → idempotent confirm (`Idempotency-Key` + row lock) atomically creates `assets` + initial `asset_status_history` + unique `qr_identifier`s, rolling back completely if concurrent assets breach `max_assets` (`403 QUOTA_EXCEEDED`) or duplicate codes.
- **Reports (`P0`):** CSV/PDF exports via `data_exports` for Asset Register, Maintenance Expenses & Resolution Times, Calibration Due/History, Stock Ledger & Low Stock, and Booking Utilization (CSV cells formula-sanitized against `=`, `+`, `-`, `@`).

### 3.8 LabOps Dashboard Metrics (`P0` — Basic Operational Dashboard in Phase 4 vs. Advanced Analytics in Phase 8 per `GOV-037`)

All metrics filter automatically by `tenant_id` AND the caller's `ScopeResolver` (`campus_ids` / `department_ids` / `laboratory_ids`) plus optional UI date/campus/department filters.

> **Dashboard Delivery Split (`GOV-037` `APPROVED` `2026-12-01`):**
> - **Phase 4 (`AC-LAB-10` Basic Operational Dashboard):** Delivers `GET /api/v1/labops/dashboard/` and the `11` scoped operational summary card metrics defined verbatim in this section (`§3.8`) using live indexed PostgreSQL queries inside `tenant_context` + `ScopeResolver` (with daily bookable open-hours parameterized pending `GOV-013`).
> - **Phase 8 (Advanced Analytics):** Retains historical trends (`/api/v1/analytics/trends/`), unified cross-module executive dashboard (`/api/v1/analytics/dashboard/`), advanced multi-period utilization analysis and rate KPIs across the **`38`-metric platform analytics dictionary** ([ANALYTICS_REPORTING_SPECIFICATION.md §4](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md): `6` Unified + **`12` LabOps KPIs** in `§4.2` + `11` ResearchOps KPIs + `9` IndustryOps KPIs — where the `12` LabOps KPIs add `Avg Maintenance Resolution Time (Hrs)` and `Booking Cancellation Rate (%)` while omitting `§3.8`'s operational queue counter `Pending Booking Approvals`), advanced Recharts visualizations, Redis dashboard caching with outbox invalidation, and asynchronous scheduled/digest reporting. Do **not** pull Phase-8 analytics features into Phase 4.

| Dashboard Metric | Exact Calculation Definition | Source Table(s) |
|---|---|---|
| **Total Assets** | `COUNT(*)` where `operational_status IN ('ACTIVE', 'UNDER_MAINTENANCE', 'INACTIVE')` *(excludes `DECOMMISSIONED` & `DISPOSED` unless "Include Retired" toggle is selected)* | `assets` |
| **Active Assets** | `COUNT(*)` where `operational_status = 'ACTIVE'` | `assets` |
| **Assets Under Maintenance** | `COUNT(*)` where `operational_status = 'UNDER_MAINTENANCE'` | `assets` |
| **Maintenance Requests (Open / Pending)** | `COUNT(*)` where `status IN ('OPEN', 'IN_REVIEW', 'ASSIGNED', 'IN_PROGRESS', 'WAITING_PARTS')` | `maintenance_tickets` |
| **Overdue Calibration** | `COUNT(*)` where `is_latest = true AND next_due_date < CURRENT_DATE` on non-retired assets | `calibration_records` join `assets` |
| **Upcoming Calibration (Next 30 Days)** | `COUNT(*)` where `is_latest = true AND next_due_date BETWEEN CURRENT_DATE AND (CURRENT_DATE + INTERVAL '30 days')` | `calibration_records` join `assets` |
| **Low-Stock Inventory** | `COUNT(DISTINCT c.id)` of active consumables where `COALESCE(SUM(ib.current_quantity), 0) <= c.minimum_threshold` *(within scoped campus/lab locations)* | `consumables`, `inventory_balances` |
| **Current / Active Bookings** | `COUNT(*)` where `status IN ('APPROVED', 'CHECKED_IN') AND starts_at <= now() AND ends_at >= now()` (plus upcoming today count) | `bookings` |
| **Pending Booking Approvals** | `COUNT(*)` where `status = 'PENDING' AND ends_at > now()` | `bookings` |
| **Asset Utilization (%)** | `SUM(EXTRACT(EPOCH FROM (LEAST(ends_at, period_end) - GREATEST(starts_at, period_start)))) / (bookable_hours_in_period * COUNT(bookable non-retired assets) * 3600) * 100` for `resource_type = 'ASSET'` and `status IN ('APPROVED', 'CHECKED_IN', 'COMPLETED')` *(daily open-hours parameter kept configurable pending `GOV-013`)* | `bookings`, `assets` |
| **Maintenance Expenditure (Period)** | `COALESCE(SUM(repair_cost_paise), 0)` across `maintenance_records` within selected `performed_at` date range *(displayed in ₹ formatted from paise)* | `maintenance_records` |

---

## 4. Proposed Schema Changes Identified During LabOps Audit

Per Wave 4 Section 11, features without an existing `DATA_DICTIONARY.md` table/column are listed explicitly rather than silently added:

| ID | Feature | Priority | Proposed Schema Change |
|---|---|---|---|
| `PSC-01` | Laboratory-level general documents | `P1` | Add `laboratory_documents` join table (`tenant_id`, `laboratory_id`, `file_record_id`, `document_type`, `title`, `created_at`). |
| `PSC-02` | Preventive maintenance tickets & schedules | `P1` / `P2` | `P1`: Add `ticket_type` (`CORRECTIVE`, `PREVENTIVE`) to `maintenance_tickets`. `P2`: Add `preventive_maintenance_schedules` table (`asset_id`, `frequency_days`, `next_run_date`, `checklist`). |
