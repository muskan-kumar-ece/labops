# LabOps — Database Constraints & Integrity Specification

**Document Status:** Active (Wave 3 — Database Architecture)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)  
**Companion Specs:** [DATABASE_DESIGN.md](./DATABASE_DESIGN.md) | [ER_DIAGRAM.md](./ER_DIAGRAM.md) | [DATA_DICTIONARY.md](./DATA_DICTIONARY.md)  
**Architecture Decisions:** [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-005`, `ADR-006`, `ADR-010`, `ADR-011`, `ADR-012`)

---

## Purpose & Classification of Decisions

This document defines the exact PostgreSQL-level constraints enforcing multi-tenant isolation, referential integrity, booking exclusivity, immutable operational ledgers, and commercial invariants.

| Category | Status | Items |
|---|---|---|
| **Confirmed (Accepted) Design Decisions** | **Accepted** | Shared PostgreSQL w/ `tenant_id`, non-`BYPASSRLS` role (`labops_app`), `FORCE ROW LEVEL SECURITY` w/ transaction-local context, strict `Tenant → Campus → Department → Laboratory → Asset` hierarchy, DB-level booking overlap protection, immutable stock/audit/status history, no hard deletion of assets with operational history, explicit tenant-scoped cross-module FKs, all-in-one subscriptions; **plus approved defaults (`2026-11-27`, `GOV-005`/`GOV-009`/`GOV-035`):** `UUIDv7` key generation, `prevent_immutable_mutation()`, `FOLLOW_LAB_LOCK` default, `PgBouncer` transaction pooling, and `15-day` restricted-access grace default |
| **Remaining Provisional / Specialist Items** | **Pending (`GOV-006`/`007`)** | Exact commercial GST rate, tax exclusivity CA confirmation (`GOV-006`/`007`), and post-grace access/suspension policy (`GOV-005`) |

---

## 1. Primary-Key Constraints

All **81 tables** declare single-column `UUID PRIMARY KEY` constraints (`CONSTRAINT pk_<table_name> PRIMARY KEY (id)`). Sequential integer/BIGSERIAL primary keys are prohibited across API-exposed tables to prevent ID enumeration (`IDOR`).

---

## 2. Foreign-Key Constraints (Referential Actions)

| Relationship Category | Referential Action | Rationale |
|---|---|---|
| **Operational Parent References** (`laboratories → departments`, `assets → laboratories`, `maintenance_tickets → assets`, `mou_agreements → companies`, `mou_agreements.predecessor_mou_id → mou_agreements` *[Additive M6.3 Migration]*, `research_projects → departments`) | `ON DELETE RESTRICT` | Blocks accidental cascading loss of historical records and preserves MoU renewal lineage |
| **Pure Structural Sub-Records** (`role_permissions → roles`, `membership_roles → memberships`, `user_sessions → users`, `research_project_members → research_projects`, `outbox_processed_consumers → outbox_events`) | `ON DELETE CASCADE` | Safe cleanup when removing ephemeral auth sessions or un-historied draft mappings |
| **Optional Cross-References** (`student_profiles.membership_id`, `departments.head_membership_id`, `bookings.research_project_id`, `companies.owner_membership_id`, `mou_agreements.signed_document_id`, `student_internships.faculty_mentor_membership_id`, `student_internships.certificate_file_id`) | `ON DELETE SET NULL (<column>)` on composite tenant FKs (or `RESTRICT` when project has completed usage) | Preserves child row and `NOT NULL tenant_id` while clearing optional reference (PG 15+ column-level `SET NULL`) |

---

## 3. Tenant-Aware Composite Foreign Keys

To make cross-tenant and cross-campus foreign-key links **physically impossible** inside PostgreSQL (`ADR-006`, `ADR-010`):

```sql
-- 1. Supporting composite unique keys on parent anchors
ALTER TABLE campuses
    ADD CONSTRAINT uq_campuses_tenant_id_id UNIQUE (tenant_id, id);

ALTER TABLE departments
    ADD CONSTRAINT uq_departments_tenant_campus_id UNIQUE (tenant_id, campus_id, id),
    ADD CONSTRAINT uq_departments_tenant_id_id UNIQUE (tenant_id, id),
    ADD CONSTRAINT fk_departments_campus
        FOREIGN KEY (tenant_id, campus_id)
        REFERENCES campuses (tenant_id, id)
        ON DELETE RESTRICT;

ALTER TABLE laboratories
    ADD CONSTRAINT uq_laboratories_tenant_campus_dept_id UNIQUE (tenant_id, campus_id, department_id, id),
    ADD CONSTRAINT uq_laboratories_tenant_id_id UNIQUE (tenant_id, id),
    ADD CONSTRAINT fk_laboratories_department
        FOREIGN KEY (tenant_id, campus_id, department_id)
        REFERENCES departments (tenant_id, campus_id, id)
        ON DELETE RESTRICT;

-- 2. Asset bound simultaneously to same tenant, campus, department, and laboratory
ALTER TABLE assets
    ADD CONSTRAINT uq_assets_tenant_id_id UNIQUE (tenant_id, id),
    ADD CONSTRAINT fk_assets_laboratory_hierarchy
        FOREIGN KEY (tenant_id, campus_id, department_id, laboratory_id)
        REFERENCES laboratories (tenant_id, campus_id, department_id, id)
        ON DELETE RESTRICT;
```

Every Tier 3 foreign key referencing another Tier 2/3 table follows this exact `(tenant_id, target_id) REFERENCES parent(tenant_id, id)` pattern.

---

## 4. Unique Constraints

| Table | Constraint Name | Columns / Predicate | Purpose |
|---|---|---|---|
| `users` | `uq_users_email_lower` | `(LOWER(email))` | Case-insensitive global login uniqueness |
| `tenants` | `uq_tenants_slug` | `(slug)` | Unique institutional identifier slug |
| `campuses` | `uq_campuses_tenant_code` | `(tenant_id, code)` | Unique campus code within tenant |
| `departments` | `uq_departments_code` | `(tenant_id, campus_id, code)` | Unique department code per campus |
| `memberships` | `uq_memberships_tenant_user` | `(tenant_id, user_id)` | One membership per user per institution |
| `assets` | `uq_assets_tenant_code`, `uq_assets_qr` | `(tenant_id, asset_code)`, `(qr_identifier)` | Tenant-unique asset tag; globally unique opaque QR token |
| `consumables` | `uq_consumables_tenant_sku` | `(tenant_id, sku)` | Tenant-unique item SKU |
| `inventory_balances` | `uq_inv_balance_item_loc` | `(tenant_id, consumable_id, location_id)` | Single atomic balance row per item + store |
| `research_projects` | `uq_projects_tenant_code` | `(tenant_id, project_code)` | Unique project code within tenant |
| `publications` | `uq_publications_tenant_doi_lower` | `(tenant_id, LOWER(BTRIM(doi))) WHERE BTRIM(doi) <> ''` | Case-insensitive tenant-unique non-empty DOI (`PO-M56-04`) |
| `patents` | `uq_patents_tenant_jur_app_num` | `(tenant_id, UPPER(BTRIM(jurisdiction)), UPPER(BTRIM(application_number)))` | Normalized tenant-unique patent `(jurisdiction, application_number)` (`PO-M56-04`) |
| `student_profiles` | `uq_students_tenant_roll`, `uq_students_tenant_roll_lower` | `(tenant_id, roll_number)`, `(tenant_id, LOWER(BTRIM(roll_number)))` | Unique student enrollment number within tenant |
| `companies` | `uq_companies_tenant_name_lower` | `(tenant_id, LOWER(BTRIM(name)))` | Case/whitespace-normalized partner uniqueness (`M6-PO-04` Option A) |
| `mou_agreements` | `uq_mou_tenant_ref_lower` | `(tenant_id, LOWER(BTRIM(reference_number)))` | Normalized case/whitespace-insensitive non-blank MoU reference unique per tenant (`chk_mou_ref_nonblank`) |
| `internship_applications` | `uq_intern_app_opp_student` | `(tenant_id, opportunity_id, student_profile_id)` | Prevents duplicate student nominations per opening |
| `outbox_events` | `uq_outbox_idempotency` | `(event_type, idempotency_key)` | Producer event deduplication |
| `outbox_processed_consumers` | `uq_outbox_consumer_event` | `(consumer_name, outbox_event_id)` | Consumer idempotency lock |

---

## 5. Check Constraints

```sql
-- Mutual exclusivity on bookings target (LABORATORY vs ASSET)
ALTER TABLE bookings
    ADD CONSTRAINT chk_bookings_exclusive_target CHECK (
        (resource_type = 'LABORATORY' AND laboratory_id IS NOT NULL AND asset_id IS NULL)
        OR
        (resource_type = 'ASSET' AND asset_id IS NOT NULL AND laboratory_id IS NULL)
    ),
    ADD CONSTRAINT chk_bookings_time_valid CHECK (ends_at > starts_at);

-- Mutual exclusivity on research_project_members participant (staff vs student)
ALTER TABLE research_project_members
    ADD CONSTRAINT chk_project_member_participant CHECK (
        num_nonnulls(membership_id, student_profile_id) = 1
    );

-- Financial & quantity non-negativity
ALTER TABLE assets
    ADD CONSTRAINT chk_assets_cost_non_negative CHECK (purchase_cost_paise IS NULL OR purchase_cost_paise >= 0);

ALTER TABLE inventory_balances
    ADD CONSTRAINT chk_inv_balance_non_negative CHECK (current_quantity >= 0);

ALTER TABLE stock_transactions
    ADD CONSTRAINT chk_stock_tx_nonzero_delta CHECK (delta_quantity <> 0),
    ADD CONSTRAINT chk_stock_tx_balance_non_negative CHECK (balance_after >= 0);

-- Invoice math invariant
ALTER TABLE billing_invoices
    ADD CONSTRAINT chk_invoice_total_sum CHECK (
        total_paise = subtotal_paise + cgst_paise + sgst_paise + igst_paise
    );

-- Mandatory all-in-one subscription invariant
ALTER TABLE subscription_plans
    ADD CONSTRAINT chk_plans_all_modules CHECK (includes_all_modules = true);

-- IndustryOps schedule, positive commitment, non-blank, organizational & non-negativity checks (`D-06`, `D-07`, `M6-PO-07` & DD §6)
ALTER TABLE mou_agreements
    ADD CONSTRAINT chk_mou_ref_nonblank CHECK (BTRIM(reference_number) <> ''),
    ADD CONSTRAINT chk_mou_dates CHECK (end_date IS NULL OR end_date >= start_date);

-- Additive M6.3 Migration on `mou_agreements` (`0003_mou_predecessor_and_org_scope` authored &
-- model/dry-run checked locally; backfills `campus_id` from `departments` before applying
-- `chk_mou_dept_requires_campus`; preserves M6.1 rows, `uq_mou_tenant_ref_lower`, composite FKs,
-- FORCE RLS, and immutable `mou_status_history`; PG16 runtime apply pending CI):
--   ALTER TABLE mou_agreements
--       ADD COLUMN predecessor_mou_id UUID NULL DEFAULT NULL,
--       ADD CONSTRAINT fk_mous_predecessor
--           FOREIGN KEY (tenant_id, predecessor_mou_id)
--           REFERENCES mou_agreements (tenant_id, id)
--           ON DELETE RESTRICT,
--       ADD CONSTRAINT chk_mou_dept_requires_campus
--           CHECK (department_id IS NULL OR campus_id IS NOT NULL),
--       ADD CONSTRAINT chk_mou_no_self_predecessor
--           CHECK (predecessor_mou_id IS NULL OR predecessor_mou_id <> id);
--   CREATE UNIQUE INDEX uq_mou_predecessor
--       ON mou_agreements (tenant_id, predecessor_mou_id)
--       WHERE predecessor_mou_id IS NOT NULL;

ALTER TABLE internship_opportunities
    ADD CONSTRAINT chk_intern_opp_openings_pos CHECK (openings_count >= 1),
    ADD CONSTRAINT chk_intern_opp_stipend_nonneg CHECK (stipend_paise IS NULL OR stipend_paise >= 0);

ALTER TABLE student_internships
    ADD CONSTRAINT chk_student_internships_dates CHECK (end_date IS NULL OR end_date >= start_date);
-- M6.4 Pending Migration Note (M6-PO-08-D): M6.1 sets DB default `student_internships.status = 'IN_PROGRESS'`,
-- while existing `chk_student_internships_status` already accepts both `'IN_PROGRESS'` and `'OFFERED'`.
-- Separately authorized M6.4 implementation must alter the model/DB default prospectively to `'OFFERED'`
-- without rewriting or backfilling existing historical `'IN_PROGRESS'` records, preserving all existing rows,
-- composite FKs, FORCE RLS, and existing M6.1 CHECK constraints across both forward and reverse migrations
-- without data loss (verified by PostgreSQL 16 forward and reverse migration tests).

ALTER TABLE sponsored_projects
    ADD CONSTRAINT chk_sponsored_projects_amount_pos CHECK (sponsorship_amount_paise > 0),
    ADD CONSTRAINT chk_sponsored_projects_dates CHECK (end_date IS NULL OR start_date IS NULL OR end_date >= start_date);

-- M6.6 Stage 1 (`0005_sponsored_project_org_scope` — Merged PR #23, `M6-PO-10-B1` Option B1-D) &
-- M6.6 Stage 2B (`0006_collaboration_outcome_org_scope` — Merged PR #26, `M6-PO-10-B2` / `B2-C1` Option B2-C):
--   * Stage 1 (`0005_sponsored_project_org_scope`) added nullable `campus_id UUID NULL` & `department_id UUID NULL`
--     on `sponsored_projects` with deterministic backfill from linked ResearchProject then MouAgreement
--     inside `_temporary_owner_policies`, preserving M6.1–M6.5 rows, FORCE RLS, and composite FKs:
--       ALTER TABLE sponsored_projects
--           ADD CONSTRAINT fk_spon_proj_campus FOREIGN KEY (tenant_id, campus_id) REFERENCES campuses (tenant_id, id) ON DELETE RESTRICT,
--           ADD CONSTRAINT fk_spon_proj_department FOREIGN KEY (tenant_id, department_id) REFERENCES departments (tenant_id, id) ON DELETE RESTRICT,
--           ADD CONSTRAINT fk_spon_proj_campus_department FOREIGN KEY (tenant_id, campus_id, department_id) REFERENCES departments (tenant_id, campus_id, id) ON DELETE RESTRICT,
--           ADD CONSTRAINT chk_spon_proj_dept_requires_campus CHECK (department_id IS NULL OR campus_id IS NOT NULL);
--   * Stage 2B (`0006_collaboration_outcome_org_scope`) added nullable `campus_id UUID NULL` & `department_id UUID NULL`
--     on `collaboration_outcomes`, backfilling strictly when linked ResearchProject/Publication/Patent/
--     SponsoredProject/MoU organizational scopes agree inside `_temporary_owner_policies` (conflicts and
--     unresolvable historical rows remain `(NULL, NULL)` `TENANT`-only; zero inference from `Company`
--     owner/city), preserving M6.1–M6.6 Stage 1 rows, FORCE RLS, and composite FKs, and enforcing:
--       ALTER TABLE collaboration_outcomes
--           ADD CONSTRAINT fk_outcomes_campus FOREIGN KEY (tenant_id, campus_id) REFERENCES campuses (tenant_id, id) ON DELETE RESTRICT,
--           ADD CONSTRAINT fk_outcomes_department FOREIGN KEY (tenant_id, department_id) REFERENCES departments (tenant_id, id) ON DELETE RESTRICT,
--           ADD CONSTRAINT fk_outcomes_campus_department FOREIGN KEY (tenant_id, campus_id, department_id) REFERENCES departments (tenant_id, campus_id, id) ON DELETE RESTRICT,
--           ADD CONSTRAINT chk_outcomes_dept_requires_campus CHECK (department_id IS NULL OR campus_id IS NOT NULL);

ALTER TABLE faculty_industry_visits
    ADD CONSTRAINT chk_visits_participants_nonneg CHECK (participant_count >= 0);

ALTER TABLE expert_sessions
    ADD CONSTRAINT chk_sessions_attendees_nonneg CHECK (attendee_count >= 0);

ALTER TABLE industry_documents
    ADD CONSTRAINT chk_industry_documents_target CHECK (num_nonnulls(company_id, mou_id, sponsored_project_id) >= 1);
-- M6.5 & M6.6 Document Boundaries (`GOV-010`, `M6-PO-09-C/E`, & `M6-PO-10-E4-A`): Existing M6.1 constraints already
-- permit `participant_count = 0` and `attendee_count = 0` (including on `COMPLETED` records) and restrict
-- `industry_documents` strictly to `(company_id, mou_id, sponsored_project_id)`. Zero DB migration was required
-- for M6.5 (`PR #21`), `PSC-07`/`PSC-08` remain deferred `P1`, and `M6-PO-10-E4-A` keeps `collaboration_outcome_id`
-- attachments deferred out of M6.6 (`industry_documents` schema remains unchanged in M6.6).
```

---

## 6. Partial Indexes

| Table | Index Definition | Optimization Target |
|---|---|---|
| `subscriptions` | `UNIQUE INDEX uq_sub_active_per_tenant ON subscriptions (tenant_id) WHERE status IN ('PENDING_ACTIVATION', 'PILOT', 'ACTIVE', 'GRACE_PERIOD')` | Enforces at most 1 active/in-flight subscription per tenant |
| `asset_assignments` | `UNIQUE INDEX uq_asset_active_custodian ON asset_assignments (tenant_id, asset_id) WHERE unassigned_at IS NULL` | At most 1 current custodian per asset |
| `calibration_records` | `UNIQUE INDEX uq_calib_latest ON calibration_records (tenant_id, asset_id) WHERE is_latest = true` | Fast due-date alerts via `(tenant_id, next_due_date) WHERE is_latest = true` |
| `maintenance_assignments` | `UNIQUE INDEX uq_maint_current_tech ON maintenance_assignments (tenant_id, ticket_id) WHERE is_current = true` | Fast technician queue queries |
| `outbox_events` | `INDEX idx_outbox_claimable ON outbox_events (next_retry_at, created_at) WHERE processing_status IN ('PENDING', 'FAILED')` | Keeps worker `SKIP LOCKED` polls sub-millisecond |
| `notifications` | `INDEX idx_notif_unread ON notifications (tenant_id, recipient_membership_id, created_at DESC) WHERE is_read = false` | Fast unread badge & inbox rendering |
| `student_profiles` | `UNIQUE INDEX uq_student_portal_member ON student_profiles (tenant_id, membership_id) WHERE membership_id IS NOT NULL` | Future Student Portal 1:1 link readiness |
| `publication_authors` | `UNIQUE INDEX uq_pub_authors_member ON publication_authors (tenant_id, publication_id, membership_id) WHERE membership_id IS NOT NULL` | Prevents duplicate internal staff author per publication |
| `publication_authors` | `UNIQUE INDEX uq_pub_authors_student ON publication_authors (tenant_id, publication_id, student_profile_id) WHERE student_profile_id IS NOT NULL` | Prevents duplicate student co-author per publication |
| `publication_authors` | `UNIQUE INDEX uq_pub_authors_corresponding ON publication_authors (tenant_id, publication_id) WHERE is_corresponding = true` | At most one corresponding author per publication (`PO-M56-04`) |
| `company_contacts` | `UNIQUE INDEX uq_company_contacts_primary ON company_contacts (tenant_id, company_id) WHERE is_primary = true AND is_active = true` | At most one active primary business contact per partner company (`INDUSTRYOPS_SPEC §5.1`, `D-06`; service clears `is_primary=false` on deactivation) |
| `mou_agreements` *(`0003_mou_predecessor_and_org_scope` — Merged PR #19)* | `UNIQUE INDEX uq_mou_predecessor ON mou_agreements (tenant_id, predecessor_mou_id) WHERE predecessor_mou_id IS NOT NULL` | Guarantees strict 1:1 successor renewal chain (blocks concurrent double-renewal) and indexes predecessor → successor lookup inside tenant (`M6-PO-07C`) |

---

## 7. Composite Indexes

Core composite B-tree indexes always begin with `tenant_id`:
- `idx_assets_tenant_scope ON assets (tenant_id, campus_id, department_id, operational_status)`
- `idx_assets_lab ON assets (tenant_id, laboratory_id, operational_status)`
- `idx_tickets_tenant_status ON maintenance_tickets (tenant_id, status, priority, reported_at DESC)`
- `idx_stock_tx_history ON stock_transactions (tenant_id, consumable_id, location_id, created_at DESC)`
- `idx_bookings_schedule ON bookings (tenant_id, status, starts_at, ends_at)`
- `idx_projects_scope ON research_projects (tenant_id, campus_id, department_id, project_type, status)`
- `idx_spon_proj_org_scope ON sponsored_projects (tenant_id, campus_id, department_id, status)` *(M6.6 Stage 1 `0005` merged `PR #23`, `M6-PO-10-B1`)* & `idx_outcomes_org_scope ON collaboration_outcomes (tenant_id, campus_id, department_id, achieved_date DESC)` *(M6.6 Stage 2B `0006` merged `PR #26`, `M6-PO-10-B2`)*
- `idx_companies_tenant_status ON companies (tenant_id, status, name)`
- `idx_mous_expiry ON mou_agreements (tenant_id, status, end_date)` alongside partial `idx_mous_active_end_date ON mou_agreements (tenant_id, end_date) WHERE status IN ('ACTIVE', 'EXPIRING_SOON')` and `idx_mous_company ON mou_agreements (tenant_id, company_id)` *(plus M6.3 partial unique `uq_mou_predecessor` indexing `(tenant_id, predecessor_mou_id)` for O(1) renewal lineage lookups)*
- `idx_audit_timeline ON audit_logs (tenant_id, created_at DESC)` and `(tenant_id, resource_type, resource_id, created_at DESC)`

---

## 8. Booking Conflict Prevention (`btree_gist` & `TSTZRANGE`)

Per `ADR-011`, concurrent overlapping reservations for exclusive resources are prevented **directly in PostgreSQL**:

```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;

-- Generated half-open [starts_at, ends_at) range column
ALTER TABLE bookings
    ADD COLUMN time_slot TSTZRANGE GENERATED ALWAYS AS (tstzrange(starts_at, ends_at, '[)')) STORED;

-- Prevent overlapping approved/active ASSET bookings within a tenant
ALTER TABLE bookings
    ADD CONSTRAINT excl_bookings_asset_overlap
    EXCLUDE USING gist (
        tenant_id WITH =,
        asset_id WITH =,
        time_slot WITH &&
    )
    WHERE (asset_id IS NOT NULL AND status IN ('APPROVED', 'CHECKED_IN'));

-- Prevent overlapping approved/active LABORATORY bookings within a tenant
ALTER TABLE bookings
    ADD CONSTRAINT excl_bookings_lab_overlap
    EXCLUDE USING gist (
        tenant_id WITH =,
        laboratory_id WITH =,
        time_slot WITH &&
    )
    WHERE (laboratory_id IS NOT NULL AND status IN ('APPROVED', 'CHECKED_IN'));
```

### Cross-Level Laboratory vs. Asset Behavior (`FOLLOW_LAB_LOCK` — `GOV-009` `APPROVED` `2026-11-27` Default)
- **Accepted Requirement:** Database-level overlap exclusion for `LABORATORY` bookings and `ASSET` bookings, with `FOLLOW_LAB_LOCK` approved as default (`GOV-009`) alongside `EXCLUSIVE_INDEPENDENT` override support.
- **Proposed Default (`FOLLOW_LAB_LOCK`):**
  1. When approving a `LABORATORY` booking where `laboratories.lock_contained_assets = true`: inside `@transaction.atomic()`, acquire `SELECT ... FOR UPDATE` on the laboratory row, query contained assets where `booking_mode = 'FOLLOW_LAB_LOCK'`, and verify zero conflicting `APPROVED`/`CHECKED_IN` bookings exist for those assets in `[starts_at, ends_at)` before updating `bookings.status = 'APPROVED'`.
  2. When approving an `ASSET` booking where `asset.booking_mode = 'FOLLOW_LAB_LOCK'`: lock the parent laboratory row `FOR UPDATE` and verify zero overlapping `APPROVED`/`CHECKED_IN` bookings exist for `asset.laboratory_id` (where `lock_contained_assets = true`) before committing.
  3. Assets explicitly marked `booking_mode = 'EXCLUSIVE_INDEPENDENT'` (e.g., portable equipment or shared cluster workstations) remain bookable independently of room-level locks.
  4. **Decision Authorization Note:** Unlike inventory `stock_adjustments` (`GOV-038` dual-actor maker-checker), `bookings` permit an authorized non-`OWNED_ONLY` manager holding `labops.bookings.approve` to approve their own `PENDING` reservation (recorded with full requester/approver attribution in `booking_approvals` and `audit_logs`).

---

## 9. Inventory Integrity

1. **Authoritative Balance Calculation:** Every movement (receipt, issue, return, approved adjustment, transfer) executes inside `@transaction.atomic()`:
   ```sql
   -- Lock row for this (tenant_id, consumable_id, location_id); insert zero row first if missing
   SELECT id, current_quantity
   FROM inventory_balances
   WHERE tenant_id = $1 AND consumable_id = $2 AND location_id = $3
   FOR UPDATE;

   -- Check resulting balance >= 0, update inventory_balances, and append stock_transactions
   ```
2. **Stock Adjustments (`stock_adjustments`) — Mandatory Maker-Checker (`GOV-038`):** Only a distinct active peer member (`approved_by_membership_id <> requested_by_membership_id`, `labops.inventory.adjust`, in-scope location) can approve or reject a `PENDING` variance request; self-approval is blocked at both service (`403`) and PostgreSQL `CHECK` constraint `chk_stock_adj_distinct_approver` (`approved_by_membership_id IS NULL OR approved_by_membership_id <> requested_by_membership_id`). Approval runs the locked balance update and inserts an `ADJUSTMENT_IN` / `ADJUSTMENT_OUT` row into `stock_transactions`, storing its `stock_transaction_id`; rejection updates status to `REJECTED` without writing a ledger entry.
3. **Purchase Records, Partial Receipts & Supplier Uniqueness:**
   - `purchase_records` enforces exclusive target via `chk_purchase_records_exclusive_target` (`consumable_id IS NOT NULL` XOR `asset_id IS NOT NULL`).
   - `stock_transactions` indexes partial receipts via `(tenant_id, purchase_record_id) WHERE purchase_record_id IS NOT NULL` (`idx_stock_tx_purchase_record`), while service-layer row locking on `purchase_records` (`SELECT ... FOR UPDATE`) ensures cumulative `RECEIPT` quantities never exceed `purchase_records.quantity`. Backward migration `labops/0004 -> 0003` fails closed whenever any purchase order has `> 1` stock receipt row, preserving immutable financial ledger history ([BACKUP_DISASTER_RECOVERY.md §7.1](../10-deployment/BACKUP_DISASTER_RECOVERY.md#71-labops-0004-partial-receipt--maker-checker-recovery-procedure)).
   - `suppliers` enforces per-tenant case- and whitespace-normalized uniqueness via `uq_suppliers_tenant_name_lower` on `(tenant_id, LOWER(BTRIM(name)))`.
4. **Low-Stock Threshold:** Whenever `SUM(inventory_balances.current_quantity)` across active locations for a consumable drops at or below `consumables.minimum_threshold`, the service publishes `labops.inventory.low_stock` into `outbox_events`.

---

## 10. Immutable Transaction & Operational History

To enforce non-repudiation (`stock_transactions`, `booking_approvals`, `asset_transfers`, `maintenance_records`, `audit_logs`, `platform_audit_logs`, `asset_status_history`, `project_status_history`, `mou_status_history`, `funding_transactions`):

1. **Privilege Revocation:** `REVOKE UPDATE, DELETE ON stock_transactions, booking_approvals, asset_transfers, maintenance_records, audit_logs, asset_status_history, project_status_history, funding_transactions FROM labops_app;` (and `REVOKE UPDATE, DELETE, TRUNCATE ON mou_status_history FROM labops_app;` enforced in `industryops/0002`)
2. **Defense-in-Depth Trigger (`Proposed Implementation Detail`):**
   ```sql
   CREATE OR REPLACE FUNCTION prevent_immutable_mutation()
   RETURNS TRIGGER AS $$
   BEGIN
       RAISE EXCEPTION 'Table % is append-only; UPDATE and DELETE are prohibited', TG_TABLE_NAME
           USING ERRCODE = 'restrict_violation';
   END;
   $$ LANGUAGE plpgsql;

   CREATE TRIGGER trg_stock_transactions_immutable
       BEFORE UPDATE OR DELETE ON stock_transactions
       FOR EACH ROW EXECUTE FUNCTION prevent_immutable_mutation();
   ```
   *(Applied equally via `trg_<table_name>_immutable` -> `prevent_immutable_mutation()` alongside Tier-3 `SELECT`/`INSERT` `FORCE RLS` & `REVOKE UPDATE, DELETE` [`+ TRUNCATE` on `mou_status_history`] on `audit_logs`, `platform_audit_logs`, `asset_status_history`, `project_status_history`, `mou_status_history`, and `funding_transactions`; `mou_status_history` inherits `TenantBaseModel` with `changed_at`-only matching `ProjectStatusHistory` without redundant `created_at`/`updated_at` and enforces tenant composite FKs `ON DELETE RESTRICT` including `fk_mou_hist_mou` & `fk_mou_hist_changed_by`; `mou_agreements` enforces `fk_mous_campus_department (tenant_id, campus_id, department_id) REFERENCES departments (tenant_id, campus_id, id) ON DELETE RESTRICT` using PostgreSQL `MATCH SIMPLE` paired in M6.3 additive migration with `chk_mou_dept_requires_campus CHECK (department_id IS NULL OR campus_id IS NOT NULL)` per `D-07`, and `fk_mous_predecessor (tenant_id, predecessor_mou_id) REFERENCES mou_agreements (tenant_id, id) ON DELETE RESTRICT` + `chk_mou_no_self_predecessor` + `uq_mou_predecessor` preserving independent predecessor/successor histories across renewals.)*

---

## 11. Asset Lifecycle Protection (`ADR-011`)

- Allowed `operational_status` values: `ACTIVE`, `UNDER_MAINTENANCE`, `INACTIVE`, `DECOMMISSIONED`, `DISPOSED`.
- **No Hard Deletion With Operational History:**
  - `assets` rows are linked via `ON DELETE RESTRICT` from `maintenance_tickets`, `calibration_records`, `bookings`, `asset_transfers`, `asset_assignments`, and `purchase_records`.
  - Additionally, the service layer (and optional `BEFORE DELETE` trigger) checks whether any non-creation `asset_status_history` or operational row exists; if yes, deletion raises `409 Conflict`, instructing the operator to transition to `DECOMMISSIONED` or `DISPOSED`.
  - Moving an asset to `UNDER_MAINTENANCE`, `INACTIVE`, `DECOMMISSIONED`, or `DISPOSED` blocks new booking approvals and flags impacted upcoming bookings.

---

## 12. Research Project Integrity

- Unified `research_projects` checked by `project_type IN ('FACULTY_RESEARCH', 'STUDENT_PROJECT', 'INNOVATION')`.
- `innovation_projects` shares `1:1` unique `(tenant_id, research_project_id)`; `prototype_records` are permitted only under `project_type = 'INNOVATION'` (`PO-M56-01`).
- `research_project_members` prevents orphan or dual-assigned participants via `CHECK (num_nonnulls(membership_id, student_profile_id) = 1)`.
- `publication_authors` enforces strict 3-way XOR author identity (`chk_pub_authors_exact_one_identity`), unique positive `author_order`, non-duplicate internal staff/student references, and at most one `is_corresponding = true` (`uq_pub_authors_corresponding`); `publications` bounds `publication_year BETWEEN 1900 AND 2100` and enforces `uq_publications_tenant_doi_lower`.
- `patents` carries creator/verifier composite FKs (`fk_patents_created_by` `RESTRICT`, `fk_patents_verified_by` `SET NULL`), `grant_date >= filing_date`, and `uq_patents_tenant_jur_app_num`.
- `research_funding` and `funding_transactions` use `BIGINT` paise (`>= 0` / `> 0`) and `RESTRICT` FKs to protect financial audit records.

---

## 13. Subscription Integrity

- **Mandatory All-in-One Rule:** `subscription_plans` enforces `CHECK (includes_all_modules = true)`—impossible to persist a single-module commercial plan.
- **Single Active Contract:** Partial unique index `uq_sub_active_per_tenant` ensures one tenant cannot simultaneously have two conflicting `ACTIVE`/`GRACE_PERIOD`/`PILOT`/`PENDING_ACTIVATION` subscriptions.
- **Configurable Parameters & Entitlement Provenance (`G4-Q7` `P7.2 Stage 1`):** Plan prices (`base_price_paise`), GST fields (`tax_inclusive`, `gst_rate_bps`), `grace_period_days`, and `subscription_entitlements.limit_value` remain database-configurable—keeping commercial values unhardcoded (`ADR-012`). `subscription_entitlements.source` enforces `CHECK (source IN ('PLAN_DEFAULT', 'TENANT_OVERRIDE', 'LEGACY_UNKNOWN'))` (`chk_entitlement_source`, added via reversible `subscriptions/0003_subscription_entitlement_provenance`). Migration `0003` assigns `'LEGACY_UNKNOWN'` to all pre-existing rows via DDL `AddField` + `AlterField` without touching `limit_value`/`is_unlimited` or weakening `FORCE RLS`, removes the silent fallback `25` for explicit non-bootstrap plans missing `max_innovation_projects`, preserves `TENANT_OVERRIDE` and `LEGACY_UNKNOWN` rows across plan sync (`update_tenant_subscription`), and blocks payment settlement (`verify_payment_transaction`) or active subscription transitions whenever a valid `max_innovation_projects` row is absent.
- **Issued Invoice Immutability (`Proposed Implementation Detail`):** Once `billing_invoices.status` transitions from `DRAFT` to `ISSUED` or `PAID`, tax/amount/invoice_number columns become immutable (corrections occur via void/credit records).
- **Non-Destructive Expiry:** `EXPIRED_RESTRICTED` blocks writes at the API/service layer while preserving 100% of database rows for reads and exports.

---

## 14. PostgreSQL Row-Level Security (RLS) Policies

### Standard Tenant Isolation Template (All Tier 3 Tables + Tier 2 Reads)

```sql
ALTER TABLE <table_name> ENABLE ROW LEVEL SECURITY;
ALTER TABLE <table_name> FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation_policy ON <table_name>
    AS RESTRICTIVE
    FOR ALL
    TO labops_app
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    )
    WITH CHECK (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );
```
*(For `tenants` itself, policy matches `id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid` for `SELECT` only by `labops_app`.)*

### Narrow Auth & Outbox `SECURITY DEFINER` Helpers (Zero `BYPASSRLS` on `labops_app`)
Owned by `labops_migrator`, pinned with `SET search_path = public, pg_temp`:
1. **`auth_get_user_memberships(p_user_id UUID)`:** Returns *only* `(membership_id, tenant_id, tenant_name, tenant_slug, tenant_status, membership_status)` for login/workspace switching before `app.current_tenant_id` is chosen.
2. **`auth_lookup_invitation(p_token_hash VARCHAR)`:** Returns invitation metadata strictly matching the SHA-256 hash of the presented invite secret.
3. **`claim_outbox_batch(p_limit INT)`:** Atomically claims `PENDING` / due `FAILED` rows from `outbox_events` (`FOR UPDATE SKIP LOCKED`), marks them `PROCESSING`, and returns them to the Celery dispatcher, which immediately opens `tenant_context(event.tenant_id)` under `labops_app` (`FORCE RLS` active) for every consumer.

---

## 15. Cross-Module Relationship Constraints (`ADR-010`)

```sql
-- IndustryOps -> ResearchOps (`M6-PO-05` Option A: ON DELETE RESTRICT ensures cancelling a sponsorship preserves ResearchProject)
ALTER TABLE sponsored_projects
    ADD CONSTRAINT fk_sponsored_research_project
        FOREIGN KEY (tenant_id, research_project_id)
        REFERENCES research_projects (tenant_id, id)
        ON DELETE RESTRICT;

CREATE UNIQUE INDEX uq_sponsored_research_project
    ON sponsored_projects (tenant_id, research_project_id)
    WHERE research_project_id IS NOT NULL;

-- LabOps -> ResearchOps
ALTER TABLE bookings
    ADD CONSTRAINT fk_bookings_research_project
        FOREIGN KEY (tenant_id, research_project_id)
        REFERENCES research_projects (tenant_id, id)
        ON DELETE SET NULL;

ALTER TABLE stock_transactions
    ADD CONSTRAINT fk_stock_tx_research_project
        FOREIGN KEY (tenant_id, research_project_id)
        REFERENCES research_projects (tenant_id, id)
        ON DELETE RESTRICT;

-- ResearchOps -> IndustryOps Outcomes
ALTER TABLE collaboration_outcomes
    ADD CONSTRAINT fk_outcome_research_project
        FOREIGN KEY (tenant_id, research_project_id)
        REFERENCES research_projects (tenant_id, id)
        ON DELETE RESTRICT,
    ADD CONSTRAINT fk_outcome_publication
        FOREIGN KEY (tenant_id, publication_id)
        REFERENCES publications (tenant_id, id)
        ON DELETE RESTRICT,
    ADD CONSTRAINT fk_outcome_patent
        FOREIGN KEY (tenant_id, patent_id)
        REFERENCES patents (tenant_id, id)
        ON DELETE RESTRICT;
```

Every cross-module link includes `tenant_id` in its composite key, making cross-tenant linkage impossible at both Django and PostgreSQL layers.
