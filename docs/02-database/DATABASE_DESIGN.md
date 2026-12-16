# LabOps — Database Design

**Document Status:** Active (Wave 3 — Database Architecture)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)  
**Architecture Decisions:** [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-002`, `ADR-003`, `ADR-005`, `ADR-006`, `ADR-007`, `ADR-008`, `ADR-010`, `ADR-011`, `ADR-012`)  
**Sibling Specifications:** [ER_DIAGRAM.md](./ER_DIAGRAM.md) | [DATA_DICTIONARY.md](./DATA_DICTIONARY.md) | [DATABASE_CONSTRAINTS.md](./DATABASE_CONSTRAINTS.md)

---

## 1. Database Architecture

LabOps uses a **single shared PostgreSQL database** supporting a modular monolith across all three operational modules (`LabOps`, `ResearchOps`, `IndustryOps`) and shared platform services. Every tenant workspace shares physical tables while enforcing strict logical and cryptographic row-level isolation.

### Architectural Pillars
- **ACID Transactional Authority:** PostgreSQL is the sole system of record for operational workflows, financial invoices, stock balances, resource bookings, and domain event emission (`outbox_events`).
- **Domain-Driven Relational Integrity:** Cross-module relationships (`sponsored_projects ↔ research_projects`, `bookings ↔ research_projects`, `collaboration_outcomes ↔ research_projects`) are modeled as explicit tenant-scoped foreign keys rather than untyped JSON blobs or text identifiers.
- **Defense-in-Depth Isolation:** Tenant scoping is enforced simultaneously by server-signed auth context, Django `TenantScopedManager` filters, composite `(tenant_id, ...)` foreign keys, and PostgreSQL `FORCE ROW LEVEL SECURITY`.

---

## 2. PostgreSQL Version Assumptions & Compatibility

| Setting / Capability | Target Baseline | Purpose |
|---|---|---|
| **PostgreSQL Version** | **PostgreSQL 16.x** (minimum 15.x) | Native `NULLS NOT DISTINCT`, improved JSONB indexing, `SECURITY INVOKER` views, mature RLS planner behavior |
| **Extensions Required** | `pgcrypto` (optional helper), **`btree_gist`** | `btree_gist` is mandatory for `EXCLUDE USING gist` overlap prevention combining scalar `UUID` (`tenant_id`, `asset_id`, `laboratory_id`) with `TSTZRANGE` |
| **Encoding & Collation** | `UTF8`, `en_US.UTF-8` / `C.UTF-8` | Full Unicode support for Indian institutional names, regional scripts, and INR (`₹`) metadata |
| **Timezone** | Database server & session `UTC`; all timestamp columns `TIMESTAMPTZ` | Eliminates DST/offset ambiguity; display conversion handled per `tenants.timezone` (default `Asia/Kolkata`) |

---

## 3. Schema Organization & Domain Ownership

### Physical PostgreSQL Schema Layout
All application tables reside in the default `public` schema (with extensions installed in `extensions` or `public` depending on managed cloud permissions). Separating modules into different PostgreSQL schemas (`labops.*`, `researchops.*`) adds unnecessary Django `db_table` complexity without security gain because PostgreSQL RLS + composite foreign keys govern table boundaries uniformly. Logical boundaries are maintained strictly at the Django app and table-ownership level across **10 domains (81 tables total)**:

| # | Database Domain | Authoritative Owner Module(s) | Table Count | Key Owned Entities & Cross-Domain Links |
|---|---|---|---:|---|
| 1 | **Platform & Identity** | `accounts`, `permissions` | 7 | `users`, `user_sessions`, `permissions`, `roles`, `role_permissions`, `membership_roles`, `membership_permissions` *(roles/overrides are tenant-owned)* |
| 2 | **Institution Management** | `organizations`, `accounts` | 6 | `tenants`, `campuses`, `departments`, `memberships`, `invitations`, `institution_relationships` *(anchors `Tenant → Campus → Department`)* |
| 3 | **LabOps** | `labops` | 25 | `laboratory_types`, `laboratories`, `asset_categories`, `assets`, `asset_documents`, `asset_assignments`, `asset_transfers`, `asset_status_history`, `maintenance_*`, `calibration_*`, `inventory_*`, `stock_*`, `suppliers`, `purchase_records`, `bookings`, `booking_approvals`, `import_jobs` |
| 4 | **ResearchOps** | `researchops` | 15 | `faculty_profiles`, `student_profiles`, `research_projects`, `research_project_members`, `project_guides`, `research_milestones`, `project_status_history`, `research_funding`, `funding_transactions`, `publications`, `publication_authors`, `patents`, `innovation_projects`, `prototype_records`, `project_documents` |
| 5 | **IndustryOps** | `industryops` | 13 | `companies`, `company_contacts`, `company_interactions`, `mou_agreements`, `mou_status_history`, `internship_*`, `student_internships`, `faculty_industry_visits`, `sponsored_projects`, `expert_sessions`, `collaboration_outcomes`, `industry_documents` |
| 6 | **Billing & Subscriptions** | `subscriptions`, `billing` | 6 | `subscription_plans`, `subscription_entitlements`, `subscriptions`, `billing_invoices`, `payment_transactions`, `webhook_events` |
| 7 | **Notifications** | `notifications` | 2 | `notifications`, `notification_preferences` |
| 8 | **Analytics** | `analytics`, `reports` | 1 | `data_exports` (live scoped SQL aggregations + Redis caching over Domains 2–5; no separate warehouse tables in MVP) |
| 9 | **Audit** | `audit` | 2 | `audit_logs` (tenant operational & security audit), `platform_audit_logs` (global Super Admin audit) |
| 10 | **Background Processing & Integrations** | `outbox`, `documents`, `billing` | 4 | `outbox_events`, `outbox_processed_consumers`, `file_records`, `support_tickets` |

*(Count breakdown: Domain 1 has 7 tables if counting `roles`, `role_permissions`, `membership_roles`, `membership_permissions`; Domain 2 has 6 tables (`tenants`, `campuses`, `departments`, `memberships`, `invitations`, `institution_relationships`); Domain 3 has 25; Domain 4 has 15; Domain 5 has 13; Domain 6 has 6; Domain 7 has 2; Domain 8 has 1; Domain 9 has 2; Domain 10 has 4 — total **81 tables**; see [DATA_DICTIONARY.md](./DATA_DICTIONARY.md) for the exact table-by-table mapping.)*

---

## 4. Tenant Isolation Strategy

Every table belongs to one of three isolation tiers defined in [MULTI_TENANCY_SPECIFICATION.md](../01-architecture/MULTI_TENANCY_SPECIFICATION.md):

| Tier | RLS Mode | Tables | Access Pattern |
|---|---|---|---|
| **Tier 1 (Platform-Global)** | RLS disabled; strictly restricted by view/service privileges | `users`, `user_sessions`, `permissions`, `subscription_plans`, `webhook_events`, `platform_audit_logs`, `outbox_processed_consumers` | Auth/login services, read-only plan/permission catalogs, or `labops_platform_admin` control plane |
| **Tier 2 (Tenant-Owned Governance)** | `FORCE ROW LEVEL SECURITY` for `labops_app` reads; control-plane writes via `labops_platform_admin` | `tenants`, `subscriptions`, `subscription_entitlements`, `billing_invoices`, `payment_transactions`, `data_exports`, `support_tickets` | Tenants inspect own subscription/invoices/exports; Platform Control Plane provisions tenants & verifies payments |
| **Tier 3 (Strictly Tenant-Scoped)** | `tenant_id UUID NOT NULL` (except `outbox_events` nullable for rare global events) + `FORCE ROW LEVEL SECURITY` | All operational org hierarchy, RBAC assignments, `LabOps`, `ResearchOps`, `IndustryOps`, `notifications`, `file_records`, `audit_logs`, `outbox_events` | Accessed solely inside `SET LOCAL app.current_tenant_id = '<uuid>'` via non-`BYPASSRLS` role `labops_app` |

### Auth Lookup & Outbox Polling Exception Handling (No Global RLS Bypass)
Two narrow system operations execute before/across single-tenant request context without granting `BYPASSRLS` to `labops_app`:
1. **Login / Membership Discovery / Invite Token Verification:** Handled via narrowly scoped `SECURITY DEFINER` PostgreSQL functions (owned by `labops_migrator` with fixed `search_path = public, pg_temp`) returning *only* `(membership_id, tenant_id, tenant_name, status)` for an authenticated `user_id` or matching hashed `invitation.token_hash`.
2. **Outbox Dispatcher Claiming:** `outbox_events` batch claiming executes via a dedicated `SECURITY DEFINER` claim function (`claim_outbox_batch(limit_n)`) or restricted `labops_outbox_claimer` role that can **only** read/update `outbox_events`; immediately upon claiming an event, the Celery worker executes every downstream consumer inside `with tenant_context(event.tenant_id):` as `labops_app`.

---

## 5. UUID Primary Keys

- **All 81 tables** use `UUID` primary keys (`id UUID PRIMARY KEY`), eliminating sequential integer enumeration (`IDOR` predictability) across URLs, QR payloads, and API exports.
- **UUIDv7 Adoption (`GOV-035` `APPROVED` `2026-11-27`):** Application models default to time-ordered **UUIDv7** (via Python generator in Django `default=uuid7`) rather than random UUIDv4. Time-ordered UUIDs preserve sequential B-tree index locality on high-write tables (`stock_transactions`, `audit_logs`, `outbox_events`, `notifications`) while remaining globally unique and unguessable. Standard UUIDv4 `gen_random_uuid()` remains compatible if DB-generated defaults are needed.

---

## 6. Foreign-Key Strategy

- **Default Referential Action (`ON DELETE RESTRICT` / Django `PROTECT`):** Prevents accidental cascading deletion of historical operational records (e.g., deleting a `laboratory` with assets, a `company` with MoUs, or a `department` with projects).
- **Controlled `ON DELETE CASCADE`:** Permitted **only** on pure structural sub-records when deleting an un-historied parent draft or ephemeral auth tokens (`role_permissions`, `membership_roles`, `membership_permissions`, `user_sessions`, `notification_preferences`, `outbox_processed_consumers`).
- **Optional Link `ON DELETE SET NULL` / `SET NULL (<column>)`:** Used where child entities remain valid independently if an optional parent link is removed (e.g., `student_profiles.membership_id`, `bookings.research_project_id` only if draft project deleted; composite tenant FKs on `companies.owner_membership_id`, `mou_agreements.signed_document_id`, `student_internships.faculty_mentor_membership_id`, and `student_internships.certificate_file_id` use PostgreSQL 15+ column-scoped `ON DELETE SET NULL (<column>)` so `tenant_id` (`NOT NULL`) stays preserved).
- **Cross-Module FKs:** Always target `(tenant_id, id)` and use `RESTRICT` in production to preserve audit trails.

---

## 7. Composite Foreign Keys

To guarantee at the PostgreSQL layer that child rows can **never** point to a parent row in a different tenant, campus, or department (`ADR-006`, `ADR-010`):

1. Every Tier 2/3 target table declares `UNIQUE (tenant_id, id)`.
2. Hierarchy anchors additionally declare:
   - `campuses`: `UNIQUE (tenant_id, id)`
   - `departments`: `UNIQUE (tenant_id, campus_id, id)` + composite FK to `campuses(tenant_id, id)`
   - `laboratories`: `UNIQUE (tenant_id, campus_id, department_id, id)` + composite FK to `departments(tenant_id, campus_id, id)`
   - `assets`: composite FK `(tenant_id, campus_id, department_id, laboratory_id)` → `laboratories(tenant_id, campus_id, department_id, id)`
   - `research_projects`: `UNIQUE (tenant_id, id)` + composite FK `(tenant_id, campus_id, department_id)` → `departments(tenant_id, campus_id, id)`
3. All cross-module and self-referential MoU lineage FKs (`sponsored_projects.research_project_id`, `bookings.research_project_id`, `stock_transactions.research_project_id`, `collaboration_outcomes.*`, and planned M6.3 `mou_agreements.predecessor_mou_id`) include `tenant_id` in the composite FK.

---

## 8. Unique Constraints

- **Tenant-Scoped Natural Keys:** Codes/emails/numbers unique *within* a tenant rather than globally (e.g., `UNIQUE (tenant_id, asset_code)`, `UNIQUE (tenant_id, project_code)`, `UNIQUE (tenant_id, campus_id, code)` on `departments`, `UNIQUE (tenant_id, roll_number)` on `student_profiles`, `uq_mou_tenant_ref_lower` on `(tenant_id, LOWER(BTRIM(reference_number)))` with `BTRIM(reference_number) <> ''` on `mou_agreements`).
- **Global Uniqueness:** Reserved strictly for Tier 1 entities (`users.email` case-insensitive unique index on `LOWER(email)`, `permissions.code`, `subscription_plans.code`, `billing_invoices.invoice_number`, `assets.qr_identifier` globally unique opaque token).
- **Partial Uniqueness:** Used for active-only invariants (e.g., at most one `ACTIVE`/`GRACE_PERIOD`/`PILOT`/`PENDING_ACTIVATION` subscription per tenant; active role/campus defaults).

---

## 9. Indexing Strategy

1. **Tenant-First Composite B-Tree Indexes:** Almost all operational indexes lead with `tenant_id` (e.g., `(tenant_id, operational_status)`, `(tenant_id, department_id, status)`, `(tenant_id, created_at DESC)`) so tenant-scoped filters narrow the B-tree immediately before campus/department/status predicates.
2. **Partial Indexes for Hot Queues & Active Records:**
   - `outbox_events`: `WHERE processing_status IN ('PENDING', 'FAILED')` on `(next_retry_at, created_at)`.
   - `notifications`: `WHERE is_read = false` on `(tenant_id, recipient_membership_id, created_at DESC)`.
   - `calibration_records`: `(tenant_id, next_due_date)` on current/latest active records (`WHERE is_latest = true`).
   - `mou_agreements`: `(tenant_id, end_date)` where `status IN ('ACTIVE', 'EXPIRING_SOON')` (`idx_mous_active_end_date`), plus planned M6.3 partial unique `uq_mou_predecessor` on `(tenant_id, predecessor_mou_id) WHERE predecessor_mou_id IS NOT NULL` enforcing 1:1 successor renewal lineage.
3. **GiST Index (`btree_gist`):** Backing `bookings` exclusion constraints on `(tenant_id, asset_id, time_slot)` and `(tenant_id, laboratory_id, time_slot)`.
4. **JSONB Avoidance & Selective GIN:** Relational columns are used for all structured data; `JSONB` is reserved strictly for flexible/extensible metadata (`outbox_events.payload`, `audit_logs.changes`, `faculty_profiles.research_areas`, `import_jobs.error_summary`), with GIN indexes added only if queried.

---

## 10. Soft Deletion and Archival

| Entity Class | Deletion / Archival Strategy | Rationale |
|---|---|---|
| **Operational History & Ledgers** (`stock_transactions`, `audit_logs`, `platform_audit_logs`, `asset_status_history`, `project_status_history`, `mou_status_history`, `funding_transactions`, `billing_invoices`, `payment_transactions`, `calibration_records`, `maintenance_records`) | **Append-only / Immutable.** Neither hard delete nor soft delete permitted. | Preserves institutional accountability, GST tax records, and equipment audit trails |
| **Assets (`assets`)** | Hard delete blocked once operational history exists (`ADR-011`). Retired via `operational_status` (`INACTIVE`, `DECOMMISSIONED`, `DISPOSED`). | Prevents orphaned maintenance/calibration/booking expenses |
| **Core Reference Entities** (`laboratories`, `departments`, `companies`, `suppliers`, `consumables`, `asset_categories`, `research_projects`) | Status transition (`ARCHIVED` / `INACTIVE`) + optional `deleted_at TIMESTAMPTZ` only on history-free draft records | Keeps historical foreign keys intact while decluttering active dropdowns |
| **Ephemeral / Draft Join Records** (`invitations`, `notification_preferences`, unreferenced draft records) | Hard delete or expiry cleanup permitted | Low audit sensitivity |

---

## 11. Historical Records

Explicit immutable history tables preserve state transitions without overwriting current state:
- `asset_status_history`: Every operational condition/status change on an asset.
- `asset_transfers`: Physical movement between laboratories/campuses.
- `asset_assignments`: Custodian/person-in-charge history (`assigned_from`, `assigned_to`).
- `maintenance_records`: Completed repair actions, parts/labor expenses in integer paise, downtime notes.
- `calibration_records`: Immutable calibration events and certificate files (`is_latest` marker or latest-by-date query).
- `stock_transactions`: Immutable `+`/`-` quantity movements with `balance_after`.
- `project_status_history` & `funding_transactions`: Research project status lifecycle and grant disbursements/expenditures.
- `mou_status_history` & `company_interactions`: Industry partner timeline.
- `booking_approvals`: Decision history (approve/reject/cancel with actor and reason).

---

## 12. Transaction Management

- **`ATOMIC_REQUESTS = False` with Explicit Service Transactions:** Middleware establishes `transaction.atomic()` per HTTP request (or DRF service calls wrap mutations in `@transaction.atomic`) so `SET LOCAL app.current_tenant_id` executes cleanly at transaction start and commits/rolls back deterministically.
- **Short Transactions:** External S3 uploads, HTTP calls, and heavy CSV/PDF generation **never** occur inside an open PostgreSQL transaction; only metadata DB rows + `outbox_events` commit inside `@transaction.atomic`.
- **`transaction.on_commit()`:** Used exclusively to trigger low-latency Celery outbox notifications after PostgreSQL durability is guaranteed.

---

## 13. Concurrency Control

| Contention Hotspot | Concurrency Mechanism | Guarantee |
|---|---|---|
| **Resource Booking Approvals (`bookings`)** | `SELECT ... FOR UPDATE` on target lab/assets (enforcing `FOLLOW_LAB_LOCK`) + PostgreSQL `EXCLUDE USING gist` | Mathematically prevents double-booking under simultaneous approvals (`409 Conflict`) |
| **Consumable Stock Deductions / Receipts (`inventory_balances` + `stock_transactions`)** | Acquire row-level lock `SELECT ... FROM inventory_balances WHERE tenant_id = %s AND consumable_id = %s AND location_id = %s FOR UPDATE` → verify `(current_quantity + delta) >= 0` (when negative stock disallowed) → update `inventory_balances.current_quantity` → insert immutable `stock_transactions` with `balance_after` | Prevents lost updates and negative-stock race conditions |
| **Subscription Quota Enforcement (`subscriptions` / `tenants`)** | Lock tenant/subscription row (`SELECT ... FOR UPDATE`) or transactional advisory lock `pg_advisory_xact_lock` on quota-sensitive creation (`campuses`, `laboratories`, `assets`, staff `memberships`, `research_projects`, `companies`) when near plan cap | Prevents concurrent bulk imports or requests from bypassing `max_assets` / `max_staff_users` |
| **Outbox Event Claiming (`outbox_events`)** | `SELECT ... FOR UPDATE SKIP LOCKED` | Allows multiple Celery workers to poll concurrently with zero duplicate claims |
| **Optimistic Concurrency (Proposed Detail)** | `version INTEGER` or `updated_at` check on critical editable records (`maintenance_tickets`, `research_projects`) | Prevents silent overwrites in multi-user edits |

---

## 14. Database Migrations

- **Execution Role:** Always executed by `labops_migrator` (schema owner), never `labops_app`.
- **RLS Migration Standard:** Every Django migration creating a new Tier 2/3 table **must** include `migrations.RunSQL(...)` enabling `ENABLE ROW LEVEL SECURITY`, `FORCE ROW LEVEL SECURITY`, creating the restrictive tenant isolation policy for `labops_app`, and declaring reverse SQL (`DROP POLICY`, `DISABLE ROW LEVEL SECURITY`).
- **Zero-Downtime Discipline:** Additive columns start nullable (or with PostgreSQL fast constant `DEFAULT`); destructive column drops/renames occur across two releases; large indexes use `CREATE INDEX CONCURRENTLY` (`atomic = False` migration) once tables grow.

---

## 15. Data Integrity & Precision Rules

- **Money:** All monetary columns end in `_paise` and use `BIGINT` (`purchase_cost_paise`, `repair_cost_paise`, `allocated_amount_paise`, `amount_paise`, `base_price_paise`, `subtotal_paise`, `cgst_paise`, `sgst_paise`, `igst_paise`, `total_paise`). Never `FLOAT` or `REAL`.
- **Quantities:** Consumable quantities (`quantity`, `current_quantity`, `minimum_threshold`, `balance_after`, `delta_quantity`) use `NUMERIC(14, 3)` (`Decimal`) to support fractional reagents/liquids accurately.
- **Enums:** Represented cleanly as constrained `VARCHAR(32..48)` with PostgreSQL `CHECK (col IN (...))` constraints (easier zero-downtime migration evolution than native `CREATE TYPE ... ENUM`).

---

## 16. Database Performance

- **N+1 Prevention:** Service selectors mandate `select_related` / `prefetch_related`; Django CI/test assertions track max query counts on list/dashboard endpoints.
- **Pagination:** Keyset or capped page-number pagination (`max_page_size = 100`) on all collections.
- **Analytics Queries:** Scoped `COUNT(*)` / `SUM(...)` queries over indexed `(tenant_id, campus_id, department_id, status)` columns, backed by short-TTL tenant-prefixed Redis caching (`labops:v1:t:{tenant_id}:analytics:...`).

---

## 17. Connection Pooling

- **PgBouncer Compatibility:** Designed for **PgBouncer in `transaction` pooling mode**.
- **Rules:**
  - `CONN_MAX_AGE = 0` in Django when behind PgBouncer transaction pooling (or managed pooler settings).
  - Never use session-level `SET` or `PREPARE` statements incompatible with transaction pooling; always use `SELECT set_config('app.current_tenant_id', %s, true)` (`SET LOCAL`).

---

## 18. Backup and Recovery

- Automated daily encrypted PostgreSQL snapshots + continuous WAL Point-in-Time Recovery (PITR) retention aligned with managed cloud India-region hosting.
- Periodic automated restore verification drills into an isolated staging environment before production launch (`Phase 6–7` exit gate).
- *(Detailed RPO/RTO targets and runbooks documented in Wave 6 `10-deployment/BACKUP_DISASTER_RECOVERY.md`.)*

---

## 19. Data Retention

- Active institutional records retained across active, grace, and `EXPIRED_RESTRICTED` states (never purged automatically on expiry per `ADR-012`).
- Terminated tenants enter a contractual post-export retention grace period followed by audited deletion of operational data & S3 objects, while retaining statutory GST invoice/payment records as required by Indian tax law (`DATA_PRIVACY.md`).

---

## 20. Future Scalability

1. **Time-Based Partitioning:** High-append tables (`audit_logs`, `stock_transactions`, `outbox_events`, `notifications`) can transition cleanly to declarative monthly/yearly PostgreSQL range partitioning keyed on `(created_at, tenant_id)` without changing application SQL.
2. **Read Replicas:** `analytics` and heavy `reports` queries can route to a PostgreSQL read replica (still honoring `SET LOCAL app.current_tenant_id` and `FORCE RLS`!).
3. **Sharding / Dedicated Enterprise Instances:** Tenant UUID isolation (`tenant_id` on every table) allows moving a massive university tenant to a dedicated logical DB or shard cleanly if ever needed post-MVP.
