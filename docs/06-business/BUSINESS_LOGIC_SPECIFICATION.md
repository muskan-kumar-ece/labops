# LabOps — Unified Business Logic Specification

**Document Status:** Active (Wave 4 — Unified Business Rules & Lifecycle Contracts; Phases 0–6 plus Phase 7 `P7.1`, `P7.3`, `P7.6`, `P7.7`, `GOV-004` docs [`PR #35`], `P7.2` [`PR #36`], & `P7.4 Stage A+B` [`PR #38`/`#37` `main` `a2ff0a96`, CI `53331054872`] merged on `main`; `P7.5`/Workflow D formally deferred under `GOV-024`; `G4-Q4`/`G4-Q5` commercial limits/pricing stay `PENDING` & pre-rollout staging `G4-Q7` `--verify-only` check required before live activation)
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)  
**Module Specs:** [LABOPS_SPECIFICATION.md](../04-modules/LABOPS_SPECIFICATION.md) | [RESEARCHOPS_SPECIFICATION.md](../04-modules/RESEARCHOPS_SPECIFICATION.md) | [INDUSTRYOPS_SPECIFICATION.md](../04-modules/INDUSTRYOPS_SPECIFICATION.md) | [SUBSCRIPTION_BILLING_SPECIFICATION.md](./SUBSCRIPTION_BILLING_SPECIFICATION.md)  
**DB & Security:** [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) | [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md) | [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md)

---

## 1. Purpose, Scope & Priority Legend

This specification defines the authoritative, cross-platform business rules, actor permissions, validation invariants, transactional boundaries, status transitions, notification triggers, audit emissions, and failure modes for all **25 core lifecycles** and **5 integrated cross-module workflows** across LabOps.

- **Priority Classification:** Every lifecycle carries its MVP classification (`P0` Launch Essential, `P1` Post-Launch Stabilization, `P2` Advanced/Future, `OUT OF SCOPE`).
- **Role Discipline:** All actors map strictly to canonical roles defined in [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md) (`platform_super_admin`, `institution_owner`, `institution_admin`, `university_admin`, `campus_admin`, `department_head`, `lab_manager`, `lab_technician`, `faculty_member`, `research_coordinator`, `research_director`, `industry_relations_officer`, `placement_officer`, `inventory_manager`, `auditor`, `read_only_user`).

---

## 2. Core Platform & Module Lifecycles (1–25)

### 2.1 Tenant Lifecycle (`P0`)
- **Actor:** `platform_super_admin` (Create, Suspend, Terminate); System Beat Job (Grace/Expiry transitions).
- **Preconditions:** Authenticated `platform_super_admin` session with verified TOTP MFA.
- **Input:** `name`, `slug`, `institution_type`, `legal_name`, `billing_email`, `timezone` (`Asia/Kolkata`), `plan_id`.
- **Business Rules:** One Tenant = one independently governed institution or centrally governed multi-campus university; affiliated colleges are separate tenants (`ADR-007`). All three modules (`LabOps`, `ResearchOps`, `IndustryOps`) activate unconditionally on `ACTIVE`/`PILOT` (and remain visible read-only during `GRACE_PERIOD` / `EXPIRED_RESTRICTED` per `GOV-005`).
- **Validation:** Unique `slug`; valid `institution_type`; valid active `subscription_plans` ID.
- **Database Transaction Requirements:** Executes via `labops_platform_admin` inside `@transaction.atomic()`, creating `tenants`, default `"Main Campus"`, seeded `roles` + `role_permissions`, initial `subscriptions`, and `platform_audit_logs`.
- **Result:** Provisioned isolated tenant workspace ready for owner onboarding.
- **Notifications:** Owner invitation email queued via Celery (`on_commit`).
- **Audit Events:** `platform.tenant.created`, `platform.tenant.status_changed` in `platform_audit_logs`.
- **Failure Conditions:** `409` duplicate slug; `403` missing MFA or Super Admin privilege.
- **Status Transitions:** `PENDING_ACTIVATION → ACTIVE | PILOT | SUSPENDED`; `PILOT → ACTIVE | EXPIRED_RESTRICTED`; `ACTIVE → GRACE_PERIOD | SUSPENDED | TERMINATED`; `GRACE_PERIOD → ACTIVE | EXPIRED_RESTRICTED`; `EXPIRED_RESTRICTED → ACTIVE | TERMINATED`.

### 2.2 Institution Onboarding (`P0`)
- **Actor:** `platform_super_admin` (initiates); `institution_owner` (accepts invite, configures MFA & campus/departments).
- **Preconditions:** Tenant provisioned (`PENDING_ACTIVATION` or `PILOT`).
- **Input:** Owner email, full name, plan selection, GSTIN/billing details.
- **Business Rules:** Auto-create default `"Main Campus"` (`is_default = true`); single-campus plans simplify campus UX; `institution_owner` must enroll TOTP MFA on first sign-in (`ADR-004`).
- **Validation:** Valid email; unused owner invitation; MFA TOTP verification code.
- **Database Transaction Requirements:** `labops_platform_admin` writes `tenants`, `campuses`, `roles`, `invitations`, `subscriptions`, `billing_invoices`; owner acceptance runs inside atomic invite-acceptance helper creating `users` + `memberships` + `membership_roles`.
- **Result:** Active `institution_owner` logged in with `HttpOnly` cookies bound to new `tenant_id`.
- **Notifications:** Invite email (`invitations`); welcome/activation confirmation on billing settlement.
- **Audit Events:** `platform.tenant.onboarded` (`platform_audit_logs`), `organization.owner.joined` (`audit_logs`).
- **Failure Conditions:** Expired/revoked invite token (`400`/`410`); invalid TOTP (`401`).
- **Status Transitions:** Invitation `PENDING → ACCEPTED`; Tenant `PENDING_ACTIVATION → ACTIVE` (upon verified payment) or `PILOT`.

### 2.3 User Invitations (`P0`)
- **Actor:** `institution_owner`, `institution_admin`, `university_admin`, `campus_admin` (`organization.users.invite`).
- **Preconditions:** Tenant status in `PILOT` or `ACTIVE` *(new staff invitations/writes are blocked during `GRACE_PERIOD` and `EXPIRED_RESTRICTED` per `GOV-005` `APPROVED` `2026-11-27`)*; active staff seats `< max_staff_users` (`ADR-003`).
- **Input:** `email`, `full_name`, `intended_role_ids`, `primary_campus_id`, `primary_department_id`, `scope_level`.
- **Business Rules:** No open public signup. Cannot invite `Student` portal role in MVP. `campus_admin` can invite only within assigned `campus_ids`. Token expires in 72h; stored strictly as SHA-256 hash.
- **Validation:** No duplicate active `memberships` or `PENDING` invitation for `LOWER(email)` in tenant; `intended_role_ids` belong to tenant; quota check passes.
- **Database Transaction Requirements:** `@transaction.atomic()` with tenant subscription row lock (`SELECT ... FOR UPDATE`) preventing concurrent invite races past `max_staff_users`.
- **Result:** `invitations` row (`PENDING`) created; accepting creates/links `users` + `memberships` (`ACTIVE`) + `membership_roles` and sets `invitations.status = 'ACCEPTED'`.
- **Notifications:** Email with one-time `/accept-invite?token=...` link.
- **Audit Events:** `organization.invitation.sent`, `organization.invitation.accepted`, `organization.invitation.revoked`.
- **Failure Conditions:** `403 QUOTA_EXCEEDED` when `max_staff_users` reached; `409` already a member; `410` expired token.
- **Status Transitions:** `PENDING → ACCEPTED | EXPIRED | REVOKED`.

### 2.4 Membership Management (`P0`)
- **Actor:** `institution_owner`, `institution_admin`, `university_admin`, `campus_admin` (`organization.users.invite` / `.manage`).
- **Preconditions:** Active tenant; caller's scope encompasses target member's campus.
- **Input:** `status` (`ACTIVE`, `SUSPENDED`, `REVOKED`), `scope_level`, `scoped_campus_ids`, `scoped_department_ids`, `role_ids`, `designation`.
- **Business Rules:** Cannot suspend/revoke the sole remaining active `institution_owner` (`409 Conflict`). Reactivating a `SUSPENDED` member checks `max_staff_users` seat headroom. Any permission/status downgrade bumps `permission_version` and revokes active `user_sessions` for that tenant.
- **Validation:** Valid tenant-scoped campus/department IDs; at least one active owner remains.
- **Database Transaction Requirements:** `@transaction.atomic()` updating `memberships`, `membership_roles`, `user_sessions` (if suspended/revoked), and `audit_logs`.
- **Result:** Updated member scope/status reflected immediately on next request.
- **Notifications:** Optional email notice on suspension/reactivation.
- **Audit Events:** `organization.membership.updated`, `organization.membership.suspended`, `organization.membership.revoked`.
- **Failure Conditions:** `409` removing last owner; `403 QUOTA_EXCEEDED` on reactivation; `404` cross-tenant member ID.
- **Status Transitions:** `INVITED → ACTIVE | REVOKED`; `ACTIVE → SUSPENDED | REVOKED`; `SUSPENDED → ACTIVE | REVOKED`.

### 2.5 Role and Permission Evaluation (`P0`)
- **Actor:** `institution_owner`, `institution_admin` (`organization.roles.manage`); evaluated automatically on every API request by DRF permission classes.
- **Preconditions:** Authenticated `request.user` + active `membership` + `tenant_context(tenant_id)`.
- **Input:** Role definitions, `role_permissions`, `membership_permissions` (`GRANT` / `DENY`), target object attributes (`campus_id`, `department_id`, owner IDs).
- **Business Rules:** System roles (`is_system_role = true`) cannot be deleted; custom roles inherit `<module>.<resource>.<action>` permissions. Effective permission = `(Role Grants ∪ Direct GRANT) \ Direct DENY`. Action permission is intersected with `ScopeResolver` (`TENANT`, `CAMPUS`, `DEPARTMENT`, `OWNED_ONLY`).
- **Validation:** Reject `platform.*` permissions on tenant roles (`is_platform_only = false`); prevent self-escalation above caller's own privileges.
- **Database Transaction Requirements:** Role/override writes run inside `@transaction.atomic()`, incrementing `permission_version` on affected memberships so Redis key `labops:v1:t:{tid}:perm:m:{mid}:v{ver}` invalidates cleanly.
- **Result:** Deterministic allow (`2xx`) or deny (`403 Forbidden`).
- **Notifications:** None (high-privilege changes alert Institution Owner if configured).
- **Audit Events:** `organization.role.created`, `organization.role.permissions_updated`, `organization.membership.permission_overridden`.
- **Failure Conditions:** `403` attempting to assign `platform.*` or modify unowned role; `409` deleting role assigned to active members.
- **Status Transitions:** `roles.is_active`: `true ↔ false`.

### 2.6 Campus and Department Rules (`P0`)
- **Actor:** `institution_owner`, `institution_admin`, `university_admin`, `campus_admin`, `department_head`.
- **Preconditions:** Active/pilot tenant *(new campus/department writes are blocked during `GRACE_PERIOD` and `EXPIRED_RESTRICTED` per `GOV-005`)*; creating campus checks `max_campuses` entitlement.
- **Input:** Campus (`name`, `code`, `address`); Department (`campus_id`, `name`, `code`, `head_membership_id`).
- **Business Rules:** Strict hierarchy `Tenant → Campus → Department → Laboratory → Asset` (`ADR-006`). One department belongs to one campus (`campus_id NOT NULL`). Default campus cannot be deleted or deactivated if it is the sole active campus. `head_membership_id` must be an active membership in the tenant.
- **Validation:** Unique `(tenant_id, code)` on campuses; unique `(tenant_id, campus_id, code)` on departments; composite FK guarantees campus belongs to tenant.
- **Database Transaction Requirements:** `@transaction.atomic()` locking subscription when creating new campus (`max_campuses` quota).
- **Result:** Validated org hierarchy ready for labs and research projects.
- **Notifications:** Optional notice to newly assigned HOD (`head_membership_id`).
- **Audit Events:** `organization.campus.created`, `organization.department.created`, `organization.department.hod_assigned`.
- **Failure Conditions:** `403 QUOTA_EXCEEDED` on `max_campuses`; `409` deactivating campus/department with active labs or projects (`RESTRICT`).
- **Status Transitions:** `ACTIVE ↔ INACTIVE`.

### 2.7 Cross-Module Relationships (`P0`)
- **Actor:** `industry_relations_officer`, `faculty_member`, `research_coordinator`, `lab_manager`, `department_head`.
- **Preconditions:** Modules share active tenant context; all linked entities belong to the exact same `tenant_id`.
- **Input:** `sponsored_projects.research_project_id`, `bookings.research_project_id`, `stock_transactions.research_project_id`, `collaboration_outcomes.{research_project_id, publication_id, patent_id}`.
- **Business Rules:** Modules remain usable independently; cross-module FKs are nullable and optional. Cross-module mutations occur strictly through public module service boundaries (e.g., `IndustryOps → ResearchOps.services`), never raw model writes (`MODULE_DEPENDENCIES.md`).
- **Validation:** Serializer + PostgreSQL composite FKs `(tenant_id, id)` guarantee zero cross-tenant links.
- **Database Transaction Requirements:** Synchronous linkage commits inside `@transaction.atomic()`, emitting `outbox_events` for async notifications and analytics invalidation.
- **Result:** Connected traceability across partnerships, research execution, lab usage, and institutional outcomes.
- **Notifications:** Triggered asynchronously via `outbox_events` for user-facing alerts (e.g., `labops.booking.approved` to requestor/Lab Manager, `M6-PO-01` MoU expiry, `M6-PO-02` internship deadlines), while `M6.6` outbox events (`industryops.sponsored_project.*`, `industryops.outcome.recorded`) are **telemetry-only (`recipient_membership_ids: []` — zero M6.6 P0 user notifications per `M6-PO-10-F3-B`)**.
- **Audit Events:** Captured on originating entities (`sponsored_project.linked`, `booking.created`).
- **Failure Conditions:** `404`/`400` if linked project belongs to another tenant or is `CANCELLED`/`REJECTED`.
- **Status Transitions:** Governed independently by each entity's authoritative lifecycle.

### 2.8 Asset Lifecycle (`P0`)
- **Actor:** `lab_manager`, `department_head`, `institution_admin`, `institution_owner` (Create, Edit, Transfer, Assign, Decommission/Dispose); all scoped staff (View via QR/List).
- **Preconditions:** Active `laboratories` & `asset_categories`; non-retired `max_assets` quota headroom on registration, bulk import, or reactivation from retired states (`operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')` per `GOV-003` sub-decision `APPROVED` `2026-12-01`; retired asset records remain preserved permanently, while numeric tier caps stay `PENDING`).
- **Input:** `laboratory_id`, `category_id`, `asset_code`, `name`, purchase/warranty fields, `operational_status`, `booking_mode`.
- **Business Rules:** Server auto-derives `campus_id` & `department_id` from `laboratory_id` and generates 128-bit+ `qr_identifier`. Operational history preserved forever; hard delete (`labops.assets.delete`) blocked (`409 Conflict`) once any ticket, calibration, booking, transfer, or assignment exists (`ADR-011`). Moving to `UNDER_MAINTENANCE` / `INACTIVE` / `DECOMMISSIONED` / `DISPOSED` blocks new booking approvals and flags impacted upcoming bookings.
- **Validation:** Unique `(tenant_id, asset_code)`; `purchase_cost_paise >= 0`; valid status transition.
- **Database Transaction Requirements:** `@transaction.atomic()` writing `assets` + `asset_status_history` (+ `asset_transfers` / `asset_assignments` when applicable) + `outbox_events` (`labops.asset.status_changed`) + `audit_logs`.
- **Result:** Trackable QR-tagged asset with immutable custody & status history.
- **Notifications:** `labops.asset.status_changed` notifies affected upcoming booking owners if asset becomes unavailable.
- **Audit Events:** `labops.asset.created`, `labops.asset.transferred`, `labops.asset.status_changed`, `labops.asset.decommissioned`.
- **Failure Conditions:** `403 QUOTA_EXCEEDED`; `409` duplicate `asset_code`, invalid transition, or delete attempted with history.
- **Status Transitions:** `ACTIVE ↔ UNDER_MAINTENANCE`; `ACTIVE ↔ INACTIVE`; `{ACTIVE, INACTIVE, UNDER_MAINTENANCE} → DECOMMISSIONED → DISPOSED`.

### 2.9 Maintenance Lifecycle (`P0`)
- **Actor:** Any permitted staff (`labops.maintenance.create` creates); `lab_manager` / `department_head` (Reviews, Assigns, Closes); `lab_technician` (Executes & Logs Repairs); `auditor` (Audits).
- **Preconditions:** Target `assets` row exists and is not `DISPOSED`.
- **Input:** `asset_id`, `title`, `description`, `priority`, optional `maintenance_attachments`; later `technician_membership_id` and `maintenance_records` (`work_summary`, `repair_cost_paise`, `downtime_minutes`).
- **Business Rules:** Ticket numbers auto-generate (`MNT-YYYY-NNNN`). Only one active `maintenance_assignments` (`is_current = true`) per ticket. Closing (`RESOLVED → CLOSED`) optionally restores asset `operational_status` from `UNDER_MAINTENANCE` to `ACTIVE`. Expenses stored in `BIGINT` paise.
- **Validation:** Assignee must be an active member in tenant with technician/maintenance permission; `repair_cost_paise >= 0`; closure requires at least one `maintenance_records` worklog (unless `CANCELLED`).
- **Database Transaction Requirements:** `@transaction.atomic()` updating `maintenance_tickets`, `maintenance_assignments` / `maintenance_records`, optional `assets` status + `asset_status_history`, and `outbox_events`.
- **Result:** Trackable repair workflow with asset outage & cost history.
- **Notifications:** `labops.maintenance.reported` (to Lab In-charge), `labops.maintenance.assigned` (to Technician), `labops.maintenance.closed` (to Reporter).
- **Audit Events:** `labops.maintenance.created`, `labops.maintenance.assigned`, `labops.maintenance.resolved`, `labops.maintenance.closed`.
- **Failure Conditions:** `400` invalid transition (e.g., closing without repair log); `404` out-of-scope asset.
- **Status Transitions:** `OPEN → IN_REVIEW | ASSIGNED | CANCELLED`; `IN_REVIEW → ASSIGNED | CANCELLED`; `ASSIGNED → IN_PROGRESS | WAITING_PARTS | CANCELLED`; `IN_PROGRESS ↔ WAITING_PARTS → RESOLVED`; `RESOLVED → CLOSED | IN_PROGRESS`.

### 2.10 Calibration Lifecycle (`P0`)
- **Actor:** `lab_manager`, `lab_technician`, `department_head` (`labops.calibration.manage`).
- **Preconditions:** Asset exists and is active/under maintenance.
- **Input:** `asset_id`, `provider_id`, `calibrated_at`, `next_due_date`, `result`, `certificate_number`, `certificate_file_id`, `cost_paise`.
- **Business Rules:** Calibration history is strictly append-only; new completed calibration flips previous `is_latest = false` and inserts new row `is_latest = true`. LabOps acts solely as operational recordkeeping, not statutory certification (`Master PRD Sec 2.4`). `FAIL` result alerts manager to mark asset `UNDER_MAINTENANCE`/`INACTIVE`.
- **Validation:** `next_due_date >= calibrated_at`; `cost_paise >= 0`; `certificate_file_id` belongs to tenant and `upload_status = 'AVAILABLE'`.
- **Database Transaction Requirements:** `@transaction.atomic()` locking asset calibration rows (`SELECT ... FOR UPDATE`), clearing old `is_latest`, inserting new `calibration_records`, emitting `outbox_events` if `FAIL`.
- **Result:** Complete certificate trail + automated upcoming/overdue reminders.
- **Notifications:** Celery Beat emits `labops.calibration.due_soon` (30d/7d) and `labops.calibration.overdue` (`dedup_key` prevents repeat spam).
- **Audit Events:** `labops.calibration.recorded`.
- **Failure Conditions:** `400` invalid dates; `409` concurrent `is_latest` violation.
- **Status Transitions (`result`):** `SCHEDULED` (planned) or recorded `PASS | CONDITIONAL | FAIL` (immutable once recorded).

### 2.11 Inventory Transaction Lifecycle (`P0`)
- **Actor:** `lab_manager`, `lab_technician`, `inventory_manager` (`labops.inventory.transact` for receipts/issues/returns); `lab_manager` / `inventory_manager` / `department_head` (`labops.inventory.adjust` for approving `stock_adjustments`).
- **Preconditions:** Active `consumables` and `inventory_locations`; active balance row in `inventory_balances`.
- **Input:** `consumable_id`, `location_id`, `transaction_type`, `delta_quantity` (`NUMERIC(14,3)`), optional `research_project_id`, `purchase_record_id`, `reference_note`.
- **Business Rules:** `stock_transactions` is strictly immutable (`UPDATE`/`DELETE` prohibited). Current balance is maintained atomically in `inventory_balances`. Negative stock is blocked (`current_quantity >= 0`). Variance corrections require an approval-gated `stock_adjustments` (`PENDING → APPROVED | REJECTED`) enforcing mandatory **dual-actor maker-checker (`GOV-038`)**: a distinct active peer member (`approved_by_membership_id <> requested_by_membership_id`) holding `labops.inventory.adjust` and store `ScopeResolver` access must decide the request (`APPROVED` posts `ADJUSTMENT_IN`/`ADJUSTMENT_OUT`; `REJECTED` closes without ledger mutation; self-decision is forbidden in both the service layer (`403`) and PostgreSQL `CHECK` constraint `chk_stock_adj_distinct_approver`). Consumable `purchase_records` support multiple partial `RECEIPT` ledger entries up to `purchase.quantity` (locking `PurchaseRecord` `FOR UPDATE`), requiring explicit `labops.suppliers.manage` and store scope across all linked locations. All mutating ledger, adjustment, decision, and purchase `POST` endpoints strictly require `Idempotency-Key` (`400` when missing, `422` on payload mismatch).
- **Validation:** `delta_quantity <> 0`; `ISSUE`/`ADJUSTMENT_OUT`/`TRANSFER_OUT` requires negative delta and sufficient stock; `RECEIPT`/`OPENING`/`RETURN` requires positive delta; cumulative linked `RECEIPT` quantities cannot exceed `purchase_records.quantity` (`400` over-receipt / `409` once fully received).
- **Database Transaction Requirements:** `@transaction.atomic()` acquiring `SELECT ... FOR UPDATE` on `consumables`, optional `purchase_records`, `inventory_balances(tenant_id, consumable_id, location_id)` → verifying `new_balance >= 0` & remaining PO balance → updating `inventory_balances` → inserting `stock_transactions` with exact `balance_after` → emitting `labops.inventory.low_stock` if aggregate stock `<= minimum_threshold`.
- **Result:** Auditable stock ledger with race-free balance calculation and two-person variance control.
- **Notifications:** `labops.inventory.low_stock` emailed & shown in-app to `lab_manager` and `inventory_manager`.
- **Audit Events:** `labops.stock_transaction.recorded`, `labops.stock_adjustment.approved`, `labops.stock_adjustment.rejected` (preserving distinct `requested_by_membership_id` and `approved_by_membership_id`).
- **Failure Conditions:** `400` missing `Idempotency-Key` or partial over-receipt; `403` technician/self-decision attempting adjustment decision or missing `.suppliers.manage`/scope on PO receipt linking; `409 INSUFFICIENT_STOCK` on concurrent issue exceeding on-hand quantity or receipt against already-fulfilled PO; `422` idempotency payload mismatch.
- **Status Transitions:** `stock_transactions` is immutable (`[*] → COMMITTED`); `stock_adjustments`: `PENDING → APPROVED | REJECTED`.

### 2.12 Booking Lifecycle (`P0`)
- **Actor:** `faculty_member`, `lab_technician`, `lab_manager`, `research_coordinator`, `department_head` (`labops.bookings.request` creates/cancels own); `lab_manager` / `department_head` (`labops.bookings.approve` approves/rejects).
- **Preconditions:** Target `laboratory` (`is_bookable = true`, `status = 'ACTIVE'`) OR `asset` (`is_bookable = true`, `operational_status = 'ACTIVE'`).
- **Input:** `resource_type` (`LABORATORY` | `ASSET`), `laboratory_id` or `asset_id`, optional `research_project_id`, `starts_at`, `ends_at`, `purpose`.
- **Business Rules:** Mutually exclusive resource target (`CHECK` constraint). `PENDING` requests may overlap; approving transitions to `APPROVED` under PostgreSQL `btree_gist` `EXCLUDE` overlap protection (`ADR-011`) + approved `FOLLOW_LAB_LOCK` cross-level default (`GOV-009` `APPROVED` `2026-11-27`, with permitted per-lab/per-asset `EXCLUSIVE_INDEPENDENT` override support).
- **Validation:** `ends_at > starts_at`; `starts_at` not in past; optional `research_project_id` active in tenant.
- **Database Transaction Requirements:** Approval locks parent lab row (`FOR UPDATE`) + checks `FOLLOW_LAB_LOCK` + updates `bookings.status = 'APPROVED'` (catching PostgreSQL `ExclusionViolation`) + inserts `booking_approvals` + writes `outbox_events`.
- **Result:** Guaranteed conflict-free slot reservation.
- **Notifications:** `labops.booking.requested` (to Lab In-charge), `labops.booking.approved` / `.rejected` / `.cancelled` (to Requester).
- **Audit Events:** `labops.booking.requested`, `labops.booking.approved`, `labops.booking.rejected`, `labops.booking.cancelled`, `labops.booking.completed`.
- **Failure Conditions:** `409 BOOKING_CONFLICT` on overlap; `400` requesting booking on `UNDER_MAINTENANCE` asset.
- **Status Transitions:** `PENDING → APPROVED | REJECTED | CANCELLED`; `APPROVED → CHECKED_IN | CANCELLED`; `CHECKED_IN → COMPLETED`.

```mermaid
stateDiagram-v2
    [*] --> PENDING: Booking Requested
    PENDING --> APPROVED: Approved (EXCLUDE Lock + FOLLOW_LAB_LOCK Check)
    PENDING --> REJECTED: Rejected by Lab Manager
    PENDING --> CANCELLED: Withdrawn by Requester
    APPROVED --> CHECKED_IN: Session Started
    APPROVED --> CANCELLED: Cancelled (or Rescheduled due to Maintenance)
    CHECKED_IN --> COMPLETED: Session Ended (Usage Recorded)
```

### 2.13 Research Project Lifecycle (`P0`)
- **Actor:** `faculty_member`, `research_coordinator`, `research_director`, `department_head`, `institution_admin`, `institution_owner`.
- **Preconditions:** Valid `department_id` & `campus_id` in tenant; quota checked on quota-consuming creation/transition (`NON_QUOTA_CONSUMING_PROJECT_STATUSES = {DRAFT, CANCELLED, REJECTED}`, so `COMPLETED` continues consuming quota across all 3 types per `GOV-004` `G4-Q2`) using strictly separated keys (`FACULTY_RESEARCH` → `max_research_projects`, `STUDENT_PROJECT` → `max_student_projects`, **`INNOVATION` → dedicated `max_innovation_projects`** per `G4-Q1` `APPROVED` `2026-12-29`; existing active subscriptions require `max_innovation_projects` provisioning/backfill prior to fail-closed enforcement in live environments per `G4-Q7`, never unlimited on missing row; `G4-Q4` numeric tier limits & `G4-Q5` add-on pricing remain `PENDING`; `P7.2` `PR #36` merged on `main` `a2ff0a96` activates `max_innovation_projects` enforcement and removes `GOVERNANCE_POLICY_PENDING`, with staging `G4-Q7` `--verify-only` check preserved before live rollout).
- **Input:** `project_type` (`FACULTY_RESEARCH`, `STUDENT_PROJECT`, `INNOVATION`), `title`, `description`, `project_code`, `department_id`, `principal_investigator_id`, optional `innovation_projects` fields, `research_project_members`, `project_guides`.
- **Business Rules:** Unified table serves all 3 project types (`ADR-008`). Student teams require no student login (`student_profiles`). `INNOVATION` projects pair 1:1 with `innovation_projects` (TRL 1–9). Every status transition appends `project_status_history`. Unauthorized peer PI reassignment and peer edits are blocked (`403`); structural fields (`title`, `description`, `principal_investigator_id`, `start_date`, `expected_end_date`) are immutable once `COMPLETED` (`409`), while authorized audited `outcome_summary` updates remain permitted (`Gate #4`).
- **Validation:** Unique `(tenant_id, project_code)`; `expected_end_date >= start_date`; valid `memberships` / `student_profiles` in tenant.
- **Database Transaction Requirements:** `@transaction.atomic()` inserting/updating `research_projects`, `project_status_history`, `project_guides`, `research_project_members`, and `outbox_events`.
- **Result:** Tracked project record connectable to `LabOps` bookings and `IndustryOps` sponsorships/outcomes.
- **Notifications:** `researchops.project.created` / `.approved` / `.completed` notify assigned PI, guides, and department coordinator.
- **Audit Events:** `researchops.project.created`, `researchops.project.status_changed`, `researchops.project.guide_assigned`.
- **Failure Conditions:** `403 QUOTA_EXCEEDED`; `409` duplicate `project_code` or invalid status jump.
- **Status Transitions:** `DRAFT → PROPOSED | IN_PROGRESS`; `PROPOSED → UNDER_REVIEW | APPROVED | REJECTED`; `UNDER_REVIEW → DRAFT | APPROVED | REJECTED`; `APPROVED → IN_PROGRESS`; `IN_PROGRESS ↔ ON_HOLD → COMPLETED | CANCELLED`.

### 2.14 Milestone Lifecycle (`P0`)
- **Actor:** `faculty_member`, `research_coordinator`, `department_head`, `research_director` (`researchops.projects.create` / `.update`).
- **Preconditions:** Parent `research_projects` row is active (`PROPOSED`..`IN_PROGRESS`).
- **Input:** `research_project_id`, `title`, `description`, `due_date`, `sort_order`.
- **Business Rules:** Milestones break research execution into dated deliverables. Daily Celery Beat job checks `PENDING`/`IN_PROGRESS` milestones and automatically transitions overdue ones (`due_date < CURRENT_DATE → OVERDUE`). *(Formal student submission/reviewer sign-off is `P1` via `PSC-03`.)*
- **Validation:** Valid tenant project; non-empty `title`; `due_date` required.
- **Database Transaction Requirements:** `@transaction.atomic()` updating `research_milestones` (`completed_at = now()` on completion) and emitting `outbox_events`.
- **Result:** Tracked milestone progress & delayed-project indicators.
- **Notifications:** `researchops.milestone.approaching` and `researchops.milestone.overdue`.
- **Audit Events:** `researchops.milestone.created`, `researchops.milestone.completed`, `researchops.milestone.marked_overdue`.
- **Failure Conditions:** `400` invalid transition; `404` out-of-scope project.
- **Status Transitions:** `PENDING → IN_PROGRESS | COMPLETED | OVERDUE | CANCELLED`; `IN_PROGRESS → COMPLETED | OVERDUE | CANCELLED`; `OVERDUE → COMPLETED | CANCELLED`.

### 2.15 Internship Lifecycle (`P0`)
- **Actor:** `placement_officer`, `industry_relations_officer`, and `TENANT`/`CAMPUS` admins holding **`industryops.internships.manage` ONLY** (`M6-PO-08-B`: `department_head`, `faculty_member`, `research_coordinator`, `auditor`, `read_only_user`, and `companies.view`-only roles have zero access to internship records or certificates, faculty mentor access is excluded in M6.4 MVP, and `OWNED_ONLY` callers are denied fail closed `403` per `M6-PO-08-C`).
- **Preconditions:** Registered **non-`INACTIVE`** (`PROSPECT` / `ACTIVE`) `companies` (`M6-PO-08-D`) & minimized non-contact `student_profiles` in tenant (`ADR-003`, `ADR-009`, `M6-PO-06` Option A). Per **`M6-PO-08-A` (Fail-Closed Legal Gate)**: do **not** collect `DOB` solely for eligibility and do **not** treat an institutional checkbox as independent age verification; **student nomination and internship onboarding MUST remain blocked** until a legally approved adult-eligibility verification mechanism is established under **`GOV-024`** (`PENDING SPECIALIST REVIEW`; no minor-consent workflow in M6.4; officer-created opportunities may still be managed).
- **Input:** Opportunity (`company_id`, `title`, hard-cap `openings_count`, `stipend_paise`, `application_deadline`), Application (`opportunity_id`, `student_profile_id` selected via narrow read-only `GET /api/v1/industryops/students/` selector returning strictly the `9` minimal fields `{id, roll_number, full_name, campus_id, department_id, program, current_semester, graduation_year, status}`), Explicit Post-Selection Internship (`student_profile_id`, `company_id`, `start_date`, initial status `OFFERED`, `converted_to_full_time`, PDF-only `certificate_file_id`).
- **Business Rules:** Officers record company openings (`source_channel = 'INTERNAL_OFFICER'`; `M6-PO-08-C` strict fail-closed `ScopeResolver` where `TENANT` sees all incl. `NULL` `department_id`, `CAMPUS` sees non-`NULL` depts in campus, `DEPARTMENT` sees assigned depts, `OWNED_ONLY` denied `403`) and manage applications—no external company or student login in MVP. Student `email`/`phone` inputs fail `400`, `WITHDRAWN` students & `INACTIVE` companies are excluded from nominations, all non-selector APIs reference `student_profile_id` UUID only, and zero student-identifying personal data appears in company payloads, notifications (`student_name`/`roll_number` omitted), dashboard metrics, exports, `audit_logs` diffs, or server logs. **`M6-PO-08-D`:** Selection (`→ SELECTED`) does **not** automatically create a `student_internships` row and strictly enforces `openings_count` (`SELECT FOR UPDATE` concurrency lock; filling all slots marks `status = 'FILLED'`; reopening requires explicit officer action); internship creation requires an explicit post-selection action starting strictly in **`OFFERED`** (rejecting non-`OFFERED` creation statuses `400`; `faculty_mentor_membership_id` confers zero M6.4 access; reconciling existing M6.1 DB default `'IN_PROGRESS'` prospectively via deferred migration preserving existing `'IN_PROGRESS'` rows forward/reverse), advancing to `IN_PROGRESS` when started, requiring explicit completion workflow for `COMPLETED`, keeping `DROPPED` distinct, and blocking overwrites of terminal states; `converted_to_full_time` stays the authoritative M6.4 PPO indicator without auto-creating M6.6 `collaboration_outcomes`. **`M6-PO-08-B`:** Private S3 completion certificates require `.internships.manage` ONLY across dedicated & shared `/documents/{file_id}/download-url/` routes, validate ownership/target existence/scope before upload, allow **PDF files only** (`.pdf` + `application/pdf`), and validate actual file content via `confirm_uploaded_document` (`require_complete_pdf=True`, rejecting/quarantining malformed `obj`/`endobj`/missing-`%%EOF`/trailing data, truncated streams, spoofed `ContentType`, and renamed non-PDFs into `QUARANTINED`/`INFECTED`, alongside shared download-bypass & cert-linking fixes). Under **`M6-PO-02` & `M6-PO-08-C`**, daily Celery Beat inside `tenant_context()` calculates `tenant_local_today` in `tenants.timezone` and emits `industryops.internship.deadline_approaching` once per opportunity & deadline value (`OPEN`, non-null `application_deadline`, `application_deadline - 3 days <= tenant_local_today <= application_deadline` inclusive) with key `int_dl:{opportunity_id}:{application_deadline}:3d` (re-alerting on changed deadline; zero alerts/no auto-close on `CLOSED`/`FILLED`/`CANCELLED`/null/past-due).
- **Validation:** Unique `(tenant_id, opportunity_id, student_profile_id)`; `openings_count >= 1` hard maximum; `end_date >= start_date`; `stipend_paise >= 0`; non-`INACTIVE` company (`M6-PO-08-D`).
- **Database Transaction Requirements:** `@transaction.atomic()` locking `internship_opportunities` (`SELECT FOR UPDATE`) to enforce hard `openings_count`, updating `internship_applications`, explicitly creating `student_internships` (`OFFERED`), and emitting `outbox_events`.
- **Result:** Complete placement/internship pipeline from opportunity to completion & PPO conversion (`converted_to_full_time`).
- **Notifications:** `industryops.internship.deadline_approaching` via daily Celery Beat (`application_deadline - 3 days <= tenant_local_today <= application_deadline` inclusive using tenant's configured IANA `tenants.timezone`, never UTC or server local; exact key `int_dl:{opportunity_id}:{application_deadline}:3d`; `In-App` and `Email` at `Normal` priority to active `placement_officer` and `industry_relations_officer` memberships per **`M6-PO-08-C`** [null `department_id` -> `TENANT` officers only; non-null `department_id` -> `TENANT` + covering `CAMPUS`/`DEPARTMENT` officers; excluding inactive & explicit `DENY` overrides on `industryops.internships.manage` without widening null scope], honoring `NotificationCategory.INDUSTRY_MOUS` preferences and existing retry/dead-letter pipeline; zero new permissions/categories and zero student PII).
- **Audit Events:** `industryops.opportunity.created`, `industryops.application.updated`, `industryops.internship.completed`.
- **Failure Conditions:** `403` fail-closed `GOV-024` nomination/onboarding legal gate (`M6-PO-08-A`), missing `.internships.manage`, `companies.view`-only, or `OWNED_ONLY`; `409` duplicate student application, capacity `FILLED`, or terminal transition; `400` `INACTIVE` company, `WITHDRAWN` student, `CLOSED`/`CANCELLED` opening, non-PDF cert, or contact fields.
- **Status Transitions:** Opportunity `OPEN → CLOSED | FILLED | CANCELLED` *(explicit reopen `FILLED | CLOSED → OPEN`)*; Application `APPLIED → SHORTLISTED → SELECTED | REJECTED | WITHDRAWN`; Internship `OFFERED → IN_PROGRESS → COMPLETED | DROPPED`.

### 2.16 MoU Lifecycle (`P0` — Reconciled via `M6-PO-01` & `M6-PO-07` [`D-02`, `D-07`]; `M6.3` Merged on `main` [PR #19])
- **Actor & Authorization (`D-02`):** Metadata read requires `industryops.mous.manage` **OR** `industryops.companies.view`; signed agreement PDF download (`signed_document_id`, `mou` `industry_documents`, `/documents/{id}/download-url/`) and **all write/activation/renewal/termination operations** require **`industryops.mous.manage` ONLY** (`industryops.companies.view` grants zero PDF download or write access; `GOV-015` remains disabled) plus strict **`D-07` fail-closed organizational scope** (`TENANT` -> institution-wide `(NULL, NULL)` + campus/dept; `CAMPUS` -> matching `campus_id` only; `DEPARTMENT` -> matching `department_id` only; `OWNED_ONLY` -> fail-closed owned records matching org bounds with zero widening to `NULL`-scoped rows).
- **Preconditions:** Registered non-`INACTIVE` (`PROSPECT` or `ACTIVE`) `companies` row in the active tenant (**reject creation and renewal against `INACTIVE` companies**); `department_id` auto-resolves `campus_id` from `Department` when omitted; inconsistent `(campus_id, department_id)` pairs are rejected (`400 VALIDATION_ERROR`, enforced by DB `chk_mou_dept_requires_campus`: `department_id IS NULL OR campus_id IS NOT NULL`).
- **Input:** `company_id`, `campus_id`, `department_id`, `reference_number`, `title`, `scope_summary`, `start_date`, `end_date`, `signed_document_id` (PDF-only: `.pdf` + `application/pdf`), and for renewals `predecessor_mou_id` + new successor metadata.
- **Business Rules:**
  - Every new MoU (including a renewal successor) starts in **`DRAFT`** (explicit non-`DRAFT` create status rejected `400`). **`DRAFT → ACTIVE` strictly requires a valid attached signed PDF** (`signed_document_id` `.pdf` + `application/pdf` + `AVAILABLE`, non-`QUARANTINED`).
  - Every status change appends an immutable `mou_status_history` entry (`MouStatusHistory(TenantBaseModel)` matching `ProjectStatusHistory`: `changed_at`-only without redundant `created_at`/`updated_at`, `changed_by_membership_id = NULL` for Beat automation, protected by `AppendOnlyTenantManager`, `SELECT`/`INSERT` `FORCE RLS`, `REVOKE UPDATE, DELETE, TRUNCATE`, `trg_mou_status_history_immutable` calling `prevent_immutable_mutation()`, and composite tenant FKs `ON DELETE RESTRICT`).
  - **Renewal Behavior (`M6-PO-07C`):** Renewing an `ACTIVE`, `EXPIRING_SOON`, or `EXPIRED` MoU transitions the predecessor to **`RENEWED`** (`renewal_status = 'RENEWED'`) and atomically creates a **new successor MoU** (`status = 'DRAFT'`, `predecessor_mou_id = predecessor.id`) with its own unique normalized `reference_number`, independent validity dates, independent signed PDF (`signed_document_id`), and independent `mou_status_history` (backed by additive M6.3 DB migration `0003_mou_predecessor_and_org_scope` enforcing `fk_mous_predecessor` `ON DELETE RESTRICT`, `chk_mou_no_self_predecessor`, and partial unique `uq_mou_predecessor` blocking concurrent double-renewal races).
  - **Daily Expiry Sweep & `M6-PO-01` Boundaries (`M6-PO-07D`/`F`/`G`/`H`):** Evaluates `days_left = (end_date - tenant_local_today).days` strictly in the institution's configured IANA **`tenants.timezone`** (never server timezone), isolating failures per tenant and locking candidate MoUs with `SELECT FOR UPDATE`:
    - `61+` days remaining: no transition or alert.
    - `60` days remaining (or catch-up `0 <= days_left <= 60` from `ACTIVE`): `ACTIVE → EXPIRING_SOON` + **`60d`** alert.
    - `30` days remaining: **`30d`** alert.
    - `7` days remaining: **`7d`** alert.
    - End date equals `tenant_local_today` (`days_left == 0`): remains `EXPIRING_SOON` with no expired alert.
    - After end date (`days_left < 0`): `EXPIRING_SOON → EXPIRED` (or `ACTIVE → EXPIRED` recovery) + **`expired`** alert.
    - Extension moving `end_date > tenant_local_today + 60 days` permits authorized `EXPIRING_SOON → ACTIVE`.
    - `GET /api/v1/industryops/mous/expiring/?days=` filters `ACTIVE`/`EXPIRING_SOON` agreements with `end_date <= tenant_local_today + days` in `tenants.timezone` (including overdue not-yet-processed MoUs).
- **Validation:** Mandatory non-blank `reference_number` trimmed on input (`chk_mou_ref_nonblank`: `BTRIM(reference_number) <> ''`, blank/whitespace rejected `400`); tenant-scoped normalized uniqueness `(tenant_id, LOWER(BTRIM(reference_number)))` (`uq_mou_tenant_ref_lower`); `end_date >= start_date`; `signed_document_id` PDF-only (`.pdf` + `application/pdf` MIME + magic bytes) belonging to active tenant; partner company not `INACTIVE`; consistent `campus_id`/`department_id` matching `D-07`.
- **Database Transaction Requirements:** `@transaction.atomic()` acquiring `SELECT ... FOR UPDATE` on MoU row(s), writing `mou_agreements` (predecessor + successor on renewal), appending immutable `mou_status_history`, and inserting `outbox_events` with zero duplicate history rows or duplicate notification events under concurrency.
- **Result:** Auditable agreement lifecycle with strict scope isolation, signed PDF confidentiality, and linear successor lineage.
- **Notifications:** `industryops.mou.expiring` (dedicated formatter; `NotificationCategory.INDUSTRY_MOUS`; `Normal`/`High` priority via `In-App` and `Email`) deduplicated with **`mou_exp:{mou_id}:{end_date.isoformat()}:{threshold}`** (`60d`, `30d`, `7d`, `expired` — allowing new cycle alerts when `end_date` is extended, blocking repeat-sweep dupes); sent to active **`industry_relations_officer`**, **`institution_admin`**, and **matching `campus_admin` (for campus-specific MoUs)** verifying active `User`, active `Membership`, effective `industryops.mous.manage`, and matching org scope (excluding inactive/out-of-scope/`DENY`-override recipients), with per-tenant isolation, safe retries, and empty-recipient recovery (transition still commits while zero-recipient sweep does not permanently suppress future delivery once an eligible recipient exists).
- **Audit Events:** `industryops.mou.created`, `industryops.mou.updated`, `industryops.mou.activated`, `industryops.mou.renewed`, `industryops.mou.terminated`, `industryops.mou.expired`.
- **Failure Conditions:** `409 DUPLICATE_RESOURCE` (`uq_mou_tenant_ref_lower` or concurrent `uq_mou_predecessor`); `409 INVALID_STATE_TRANSITION` (e.g., `DRAFT -> ACTIVE` without signed PDF, manual `EXPIRING_SOON`/`EXPIRED`/`RENEWED`, transitions out of `RENEWED`/`TERMINATED`, `EXPIRED -> ACTIVE`); `403 PERMISSION_DENIED` (`companies.view` attempting PDF download or writes, `D-07` out-of-scope access); `400 VALIDATION_ERROR` (`INACTIVE` company, invalid dates/reference/campus-dept pair, non-PDF MIME/ext); `415 UNSUPPORTED_FILE_TYPE`.
- **Status Transitions:** `Creation → DRAFT`; `DRAFT → ACTIVE` (signed PDF required) | `TERMINATED`; `ACTIVE → EXPIRING_SOON` (Beat) | `RENEWED` (successor creation) | `TERMINATED` | `EXPIRED` (scheduler recovery only); `EXPIRING_SOON → ACTIVE` (`end_date > today + 60d`) | `RENEWED` (successor creation) | `TERMINATED` | `EXPIRED` (Beat); `EXPIRED → RENEWED` (successor creation); all other transitions rejected (`409`).

### 2.17 Sponsored Project Lifecycle (`P0` — Governance Approved; Implemented in `M6.6 Stage 1` [`PR #23`] & `Stage 2A` [`PR #25`])
- **Actor & Authorization (`M6-PO-10-A1`/`A2`/`A4`/`A5`):** `industry_relations_officer`, `institution_admin`, `institution_owner` holding **`industryops.sponsored_projects.manage` ONLY** (`companies.view`, `outcomes.manage`, `visits.manage`, `researchops.*`, & `OWNED_ONLY` denied `403`; `catalog.py` unchanged & `GOV-015` disabled). `researchops.services.create_project_for_sponsorship(...)` executes as a bounded internal ResearchOps adapter (`A1`) without granting `researchops.projects.create`; `sponsorship_amount_paise` remains strictly restricted to `.sponsored_projects.manage` callers (`A4`); SOW endpoints & shared `/documents/{file_id}/download-url/` isolate strictly to `.sponsored_projects.manage` + `(campus_id, department_id)` scope (`A5`). Downstream ResearchOps approval/funding/execution continues under ResearchOps RBAC.
- **Preconditions:** Active non-`INACTIVE` `companies` (`M6-PO-10-D3`), optional enclosing `mou_agreements` (`ACTIVE`/`EXPIRING_SOON`, or `EXPIRED`/`RENEWED` solely during direct historical `COMPLETED` backfill), valid `(campus_id, department_id)` hybrid org scope (`B1`/`B2-C1` matching linked `ResearchProject` scope exactly), and mandatory `Idempotency-Key` header (`F1-A`).
- **Input:** `company_id`, `mou_id`?, `campus_id`?, `department_id`?, `title`, `sponsorship_amount_paise` (`BIGINT > 0` integer paise per `GOV-006`; zero/negatives invalid; in-kind deferred), `start_date`?, `end_date`? (`>= start_date`; required `<= tenant_local_today` on direct `COMPLETED` backfill), initial `status` (`D1-B`: `PROPOSED` default, `ACTIVE`, or direct historical `COMPLETED` backfill; `CANCELLED` create `400`), XOR of either existing exact-scope `research_project_id` (`C2-B`: `{DRAFT..ON_HOLD}` or `COMPLETED` strictly for direct historical `COMPLETED` backfill; `CANCELLED`/`REJECTED` excluded) OR `create_research_project` (`C1-B`: `FACULTY_RESEARCH`, `STUDENT_PROJECT` [optional PI, `max_student_projects` when `PROPOSED`], or `INNOVATION` [`P7.2` `PR #36` merged on `main` `a2ff0a96` unlocks `DRAFT` and `PROPOSED` consuming `max_innovation_projects` on `PROPOSED`, preserving initial `{DRAFT, PROPOSED}` ONLY]).
- **Business Rules:** Uses composite FK `sponsored_projects.research_project_id` (`uq_sponsored_research_project` 1:1 guard) and nullable `(campus_id, department_id)` (`B1`, merged in Stage 1 `0005_sponsored_project_org_scope`: `TENANT` sees all incl. `NULL, NULL`; `CAMPUS`/`DEPARTMENT` fail-closed; non-`TENANT` cannot create `(NULL, NULL)`). `IndustryOps` owns monetary sponsorship terms; `ResearchOps` owns project execution, `researchops.projects.approve`, and `research_funding`, banning auto-activation (`IN_PROGRESS`). Lock ordering: `Idempotency Advisory Lock -> existing ResearchProject [FOR UPDATE] -> Quota [if inline PROPOSED] -> Company/MoU -> SponsoredProject`. Cancelling or completing a sponsorship never deletes/cancels or blocks independent transitions on its `ResearchProject`. Under `D2-A`, `sponsorship_amount_paise` is editable in `PROPOSED`, editable in **`ACTIVE` ONLY with matching `expected_updated_at` (`409`) AND non-blank audited `amendment_reason`**, and immutable in `COMPLETED`/`CANCELLED` (`409`). Under `D4-A`/`A5` (implemented in Stage 1, `PR #23`), SOWs are PDF-only (`<= 25 MB`, `require_complete_pdf=True`, AV quarantine, private S3 URLs, excluded from `/companies/{id}/documents/`).
- **Validation:** Mandatory `Idempotency-Key` (`400` if missing, `422 IDEMPOTENCY_KEY_MISMATCH`); strict integer `sponsorship_amount_paise > 0`; `end_date >= start_date`; single-scope consistency (`B2-C1`: never inferred from company owner/city); `DELETE -> 405`.
- **Database Transaction Requirements:** Single `@transaction.atomic()` block acquires advisory lock & row locks, creates/links `research_projects`, persists `sponsored_projects`, writes `AuditService` log (including amendment reasons), and enqueues telemetry-only `outbox_events` (`created`/`completed`/`cancelled`). Failure rolls back atomically.
- **Result:** Audited Industry → Research → Lab project traceability without duplicate records, financial leakage, or governance bypass.
- **Notifications (`M6-PO-10-F2`/`F3-B`):** **`industryops.sponsored_project.created` (`spon_cr:{id}`), `.completed` (`spon_cmp:{id}`), and `.cancelled` (`spon_can:{id}`) are strictly telemetry-only outbox events (`recipient_membership_ids = []` — ZERO M6.6 `P0` user In-App or Email notifications; zero amounts/SOW/PII in payloads; future user alerts deferred `P1`)**.
- **Audit Events:** `industryops.sponsored_project.created`, `industryops.sponsored_project.updated`, `industryops.sponsored_project.amount_amended`, `industryops.sponsored_project.status_changed` *(Stage 2A, `PR #25`)*, plus `industryops.sponsored_project.sow_confirmed` & `documents.file.*` *(Stage 1, `PR #23`)* (`A4`: mask sensitive financial details safely / restricted `.sponsored_projects.manage` scope).
- **Failure Conditions:** `400` missing `Idempotency-Key` / invalid paise / dates / scope / `INACTIVE` company / malformed PDF; `403` missing perm / `OWNED_ONLY` / `QUOTA_EXCEEDED` / *(legacy pre-`P7.2` `GOVERNANCE_POLICY_PENDING` removed once `PR #36` merged on `main`)*; `404` cross-tenant; `405` `DELETE`; `409` duplicate `research_project_id` / stale `expected_updated_at` / `INVALID_STATE_TRANSITION`; `415` non-PDF; `422 IDEMPOTENCY_KEY_MISMATCH`.
- **Status Transitions:** Creation `PROPOSED`, `ACTIVE`, or direct historical `COMPLETED`; `PROPOSED → ACTIVE | CANCELLED`; `ACTIVE → COMPLETED | CANCELLED`; **`COMPLETED` and `CANCELLED` are terminal** (`CANCELLED` immutable).

### 2.17A Faculty Industry Visit Lifecycle (`P0` — Reconciled via `M6-PO-09`; Implemented in `M6.5`)
- **Actor & Authorization (`M6-PO-09-A`/`B`):** Read (`GET`) permitted with `industryops.visits.manage` **OR** `industryops.companies.view`; writes (`POST`/`PATCH`) require **`industryops.visits.manage` ONLY** (`catalog.py` unchanged; `GOV-015` disabled). `TENANT` sees all; `CAMPUS` scopes via `Department.campus_id`; `DEPARTMENT` scopes via `department_id`; `OWNED_ONLY` and non-HOD/officer/admin `faculty_member` callers operate strictly self-led (`lead_faculty_membership_id == caller.membership.id`) within assigned campus/department bounds.
- **Preconditions:** Active-tenant **non-`INACTIVE`** (`PROSPECT`/`ACTIVE`) `companies` row (accessible across `Company.owner_membership_id` boundaries per `M6-PO-09-B` via minimal `/companies/options/` selector; `INACTIVE` companies rejected `400`), valid `department_id` in caller scope, and active `lead_faculty_membership_id` (`Membership.status = ACTIVE` & `User.status = ACTIVE` in tenant scope — zero `FacultyProfile` required per `M6-PO-09-D`).
- **Input:** `company_id`, `department_id`, `lead_faculty_membership_id`, `visit_date` (`DATE`), `purpose` (`<= 220`), `participant_count` (integer `>= 0`, `0` valid across all states including `COMPLETED`), `summary` (mandatory non-blank when creating directly as `COMPLETED` or transitioning to `COMPLETED`), `status` (`PLANNED` default or direct `COMPLETED` historical backfill; `CANCELLED` creation rejected `400`).
- **Business Rules & Date Guards (`M6-PO-09-C`/`E`/`F`):**
  - **Past-Date & Backfill Rule:** `PLANNED` visits forbid `visit_date < tenant_local_today` (`tenants.timezone`, `400`); historical past-dated visits MUST be created directly as **`COMPLETED`** with required non-blank `summary` and audited via `AuditService`; `COMPLETED` visits forbid future `visit_date > tenant_local_today` (`400`).
  - **Terminal States & Controlled Corrections:** Both `COMPLETED` and `CANCELLED` are terminal states: the only allowed lifecycle transitions are `PLANNED -> COMPLETED | CANCELLED`; no transitions out of either terminal state are permitted (`409 INVALID_STATE_TRANSITION`), `CANCELLED` rows are immutable, and `DELETE` returns `405`. Authorized writers may perform controlled corrections to `COMPLETED` records (`participant_count`, `summary`, `purpose`, `visit_date <= tenant_local_today`) strictly when matching `expected_updated_at` is provided (`400` if omitted on `COMPLETED` correction; `409 CONFLICT` on mismatch), without changing lifecycle `status` or structural institutional FKs (`company_id`, `department_id`, `lead_faculty_membership_id`), while `company_id` reassignment on `PLANNED` rows rejects `INACTIVE` companies (`400`) and historical records stay preserved if a partner becomes `INACTIVE`.
  - **Documents, Notifications & Privacy (`M6-PO-09-C`/`G`):** Preserves `GOV-010`: zero visit-specific `industry_documents` attachments or misuse of `company_id` documents; `industryops.visit.scheduled` remains `P1`; zero student personal data (`GOV-024`, aggregate counts only).
- **Database Transaction Requirements:** `@transaction.atomic()` with `SELECT ... FOR UPDATE` on updates/corrections, optional `Idempotency-Key` on `POST`, PostgreSQL `chk_visits_participants_nonneg` (`>= 0`) & `FORCE RLS`, and `AuditService.log_tenant_event(...)`.
- **Audit Events:** `industryops.visit.created`, `industryops.visit.updated`, `industryops.visit.status_changed`, `industryops.visit.corrected`.
- **Failure Conditions:** `400` (`INACTIVE` company, past `PLANNED` date, future `COMPLETED` date, blank `COMPLETED` summary, negative count, missing `expected_updated_at` on `COMPLETED` correction); `403` (missing perm, `companies.view` write, peer faculty mutation, `GRACE_PERIOD`/`EXPIRED_RESTRICTED`); `404` (cross-tenant ID); `405` (`DELETE`); `409` (`CONFLICT` stale `expected_updated_at`, `INVALID_STATE_TRANSITION`, immutable `CANCELLED`); `422` (`IDEMPOTENCY_KEY_MISMATCH`).
- **Status Transitions:** Creation `PLANNED` or `COMPLETED` *(backfill)*; `PLANNED → COMPLETED | CANCELLED` (`COMPLETED` and `CANCELLED` terminal).

### 2.17B Expert Session Lifecycle (`P0` — Reconciled via `M6-PO-09`; Implemented in `M6.5`)
- **Actor & Authorization (`M6-PO-09-A`/`B`):** Read (`GET`) permitted with **`industryops.visits.manage` OR `industryops.companies.manage` OR `industryops.companies.view`**; writes (`POST`/`PATCH`) require **`industryops.visits.manage` OR `industryops.companies.manage`** (retaining documented compatibility while keeping `companies.view`-only roles read-only `403` and `catalog.py`/`GOV-015` unchanged). Enforces identical tenant, campus (`Department.campus_id`), department, and `OWNED_ONLY` / self-coordinated (`coordinator_membership_id == caller`) `faculty_member` bounds.
- **Preconditions:** Active-tenant **non-`INACTIVE`** `companies` row (`INACTIVE` rejected on create/reassign `400`, historical records retained if partner deactivates), valid `department_id`, and active tenant `coordinator_membership_id` (`Membership`/`User` active; zero `FacultyProfile` required). No external corporate speaker login or contact PII (`ADR-009`).
- **Input:** `company_id`, `department_id`, `speaker_name` (`<= 150`), `speaker_designation` (`<= 120`, optional), `topic` (`<= 220`), `session_date` (**timezone-aware** `TIMESTAMPTZ` ISO-8601 UTC/offset required; naive rejected `400`), `attendee_count` (integer `>= 0`, `0` valid across all states including `COMPLETED`, explicit integer required for `COMPLETED` backfill/transition), `coordinator_membership_id`, `status` (`SCHEDULED` default or direct `COMPLETED` backfill; `CANCELLED` create rejected `400`).
- **Business Rules & Date/TZ Guards (`M6-PO-09-C`/`E`/`F`/`G`):**
  - Rejects naive `session_date` (`400`); interprets `?date_from`/`?date_to` day bounds in `tenants.timezone`; forbids past `session_date < now` on `SCHEDULED` (`400`); requires historical past-dated sessions to be created directly as `COMPLETED`; forbids future `session_date > now` on `COMPLETED` (`400`).
  - `COMPLETED` and `CANCELLED` are terminal states; `DELETE` returns `405`; controlled audited corrections on `COMPLETED` records (`attendee_count`, `speaker_name`, `speaker_designation`, `topic`, `session_date <= now`) require matching `expected_updated_at` (`409 CONFLICT` on stale write), forbid status/org-FK/company-FK mutations, and append `AuditService` before/after diffs (`M6-PO-09-E`).
  - Preserves `GOV-010` (no `report_file_id`/`feedback_summary` `PSC-08` fields or `company_id` report misuse), keeps `industryops.expert_session.scheduled` at **`P1`** (`M6-PO-09-G`), and exposes zero student PII (`GOV-024`).
- **Audit Events:** `industryops.expert_session.created`, `industryops.expert_session.updated`, `industryops.expert_session.status_changed`, `industryops.expert_session.corrected`.
- **Failure Conditions:** Symmetric to `§2.17A` (`400` naive `session_date` / `INACTIVE` company / past `SCHEDULED` / future `COMPLETED` / `< 0` count / missing `expected_updated_at` on `COMPLETED` correction; `403`/`404`/`405`/`409`/`422`).
- **Status Transitions:** Creation `SCHEDULED` or `COMPLETED` *(backfill)*; `SCHEDULED → COMPLETED | CANCELLED` (`COMPLETED` and `CANCELLED` terminal).

### 2.17C Collaboration Outcome Lifecycle (`P0` — Governance Approved; Implemented in `M6.6 Stage 2B` [`PR #26`])
- **Actor & Authorization (`M6-PO-10-A3`/`A4`):** Read (`GET`) permitted with **`industryops.outcomes.manage` OR (`analytics.dashboard.view` AND (`researchops.publications.verify` OR `researchops.patents.verify` OR `organization.audit.view`))** inside `(campus_id, department_id)` org scope (`department_head`, `research_coordinator`, `research_director`, `auditor` non-financial reads; `read_only_user`, `faculty_member`, `lab_*`, `inventory_manager`, & `companies.view`-only excluded `403`); writes (`POST`/`PATCH`) require **`industryops.outcomes.manage` ONLY**; `OWNED_ONLY` denied `403`; `DELETE` returns `405`; `sponsorship_amount_paise` MUST remain hidden (`A4`).
- **Preconditions & Verification (`B2`/`B2-C1`/`E2-A`):** Active-tenant **non-`INACTIVE`** `company_id` on creation (`400` if `INACTIVE`), single-scope consistency across any linked records (`B2-C1`: conflicting campus/department links rejected `400`, enclosing `mou_id`, zero inference from `Company` owner/city), **`verification_status == 'VERIFIED'` required on linked `publication_id` and `patent_id` (`400` if `SUBMITTED`/`REJECTED`)**, non-`CANCELLED`/`REJECTED` `research_project_id`, and non-`CANCELLED` same-company `sponsored_project_id`.
- **Input & Business Rules (`E1-A`/`E3`/`E4-A`):** Log-only audited record (`company_id`, `campus_id`?, `department_id`?, optional FKs, `outcome_type`, `title`, `description`, `achieved_date <= tenant_local_today`). Metadata updates (`PATCH`) require `expected_updated_at` (`409 CONFLICT`) + `AuditService` logs. Standalone company-only outcomes require non-`TENANT` placement in caller scope, carry zero student PII (`GOV-024`), and keep `PLACEMENT_CONVERSION` manually aggregated and decoupled from `student_internships.converted_to_full_time` (`M6-PO-08-D`). File attachments remain deferred out of M6.6 (`E4-A`).
- **Notifications (`M6-PO-10-F2`/`F3-B`):** **`industryops.outcome.recorded` (`out_rec:{outcome_id}`) is strictly telemetry-only (`recipient_membership_ids = []`; ZERO M6.6 `P0` user alerts; zero amounts/SOW/PII)**.
- **Audit Events:** `industryops.outcome.recorded`, `industryops.outcome.updated`.
- **Status Transitions:** Log-only audited entity (no workflow state column; `DELETE` prohibited `405`).

### 2.18 Document Lifecycle (`P0`)
- **Actor:** Any authenticated member holding parent module create/update permission (`labops.*`, `researchops.*`, `industryops.*` incl. `industryops.sponsored_projects.manage` per `D-04`); viewers require parent read permission (`authorize_labops_document_access` / `authorize_researchops_document_access` / `authorize_industryops_document_access`).
- **Preconditions:** Active/pilot tenant for operational document uploads *(`GRACE_PERIOD` and `EXPIRED_RESTRICTED` restrict operational writes per `GOV-005` while permitting billing payment-proof uploads)*; `SUM(file_records.size_bytes) + new_size <= max_storage_bytes`.
- **Input:** `original_filename`, `mime_type`, `size_bytes`, `module`, parent entity ID.
- **Business Rules:** Private S3 key `tenants/{tid}/{module}/{resource}/{id}_{name}`. Allowed extensions/MIME/magic bytes validated; SVG blocked. `file_records` stays `PENDING_UPLOAD` until uploaded and confirmed, then `AVAILABLE` (or `QUARANTINED` if AV flags malware). Download always issues short-lived signed URL (60–300s) with `Content-Disposition: attachment`.
- **Validation:** Size caps; MIME allowlist; storage quota headroom; parent entity ownership in tenant.
- **Database Transaction Requirements:** `@transaction.atomic()` checking storage quota (`FOR UPDATE` on tenant/subscription when near limit), creating `file_records` & module attachment row, auditing download/upload.
- **Result:** Tenant-isolated private document storage.
- **Notifications:** Security alert if malware scan marks `INFECTED`/`QUARANTINED`.
- **Audit Events:** `documents.file.uploaded`, `documents.file.downloaded` (sensitive docs), `documents.file.quarantined`, `documents.file.deleted`.
- **Failure Conditions:** `403 QUOTA_EXCEEDED` (`max_storage_bytes`); `415` forbidden MIME/magic bytes; `404` cross-tenant `file_record_id`.
- **Status Transitions:** `upload_status`: `PENDING_UPLOAD → AVAILABLE | QUARANTINED | DELETED`.

### 2.19 Notifications Lifecycle (`P0`)
- **Actor:** System Outbox Consumers & Celery Beat (`produces`); All authenticated members (`read`/`configure preferences`).
- **Preconditions:** Domain event persisted in `outbox_events` or scheduled Beat condition matched.
- **Input:** `event_type`, `tenant_id`, `payload`, `idempotency_key` / `dedup_key`.
- **Business Rules:** Consumer enters `tenant_context(tenant_id)`, verifies `(consumer_name, outbox_event_id)` in `outbox_processed_consumers`, resolves recipients by role + campus/department scope, checks `notification_preferences`, inserts `notifications` (`IN_APP`), and queues transactional emails on `notifications` Celery queue. Critical security/billing alerts ignore mute preferences.
- **Validation:** `dedup_key` unique per tenant prevents duplicate scheduled alerts.
- **Database Transaction Requirements:** Atomic insert into `outbox_processed_consumers` + `notifications`; external SMTP send executes *outside* DB transaction after commit.
- **Result:** Reliable at-least-once in-app & email alerts with zero duplicate spam.
- **Notifications:** Self-delivering channel.
- **Audit Events:** Email delivery failures logged to structured logs / `outbox_events.last_error`.
- **Failure Conditions:** Transient SMTP outage retries via Celery backoff up to `max_retries = 5` → `DEAD_LETTER`.
- **Status Transitions:** `delivery_status`: `PENDING → SENT | FAILED`; `is_read`: `false → true`.

### 2.20 Audit Logging Lifecycle (`P0`)
- **Actor:** System middleware & domain services (writes automatically); `institution_owner`, `institution_admin`, `auditor` (`organization.audit.view`) reads tenant `audit_logs`; `platform_super_admin` (`platform.audit.view`) reads `platform_audit_logs`.
- **Preconditions:** Security or operational state mutation executed.
- **Input:** `actor_user_id`, `actor_membership_id`, `action`, `resource_type`, `resource_id`, sanitized `changes` diff, `ip_address`, `user_agent`, `request_id`.
- **Business Rules:** Strictly append-only (`UPDATE`/`DELETE` blocked by DB privilege & trigger). Passwords, MFA secrets, JWTs, and CSRF tokens are **never** logged. Every cross-tenant `platform_admin` action writes `platform_audit_logs` with mandatory `reason`.
- **Validation:** Required `action` and `resource_type`; payload redaction filter.
- **Database Transaction Requirements:** Written inside the **same** `@transaction.atomic()` block as the audited domain mutation (or dedicated transaction for failed auth attempts).
- **Result:** Tamper-resistant forensic trail across security and operational operations.
- **Notifications:** High-severity alerts (refresh reuse, brute-force lock) notify admins.
- **Audit Events:** Self-recording.
- **Failure Conditions:** Attempting to `UPDATE`/`DELETE` raises PostgreSQL `restrict_violation`.
- **Status Transitions:** Immutable (`[*] → COMMITTED`).

### 2.21 Analytics Lifecycle (`P0`)
- **Actor:** Authorized dashboard viewers (`analytics.dashboard.view`; **`GET /api/v1/researchops/dashboard/` additionally requires `researchops.projects.view` per Gate #3**; **Phase-6 `M6.7` `GET /api/v1/industryops/dashboard/` requires composite RBAC `analytics.dashboard.view AND ANY(industryops.*)` per `M6-PO-03` blocking LabOps-only roles while preserving `GOV-015` disabled**) and report exporters (`analytics.reports.export`).
- **Preconditions:** Authenticated tenant membership + active/grace/expired-read-only tenant.
- **Input:** Optional filters (`campus_id`, `department_id`, `date_from`, `date_to`, `project_type`).
- **Business Rules:** Queries execute inside `tenant_context(tenant_id)` AND apply `ScopeResolver` ceiling (`campus_ids` / `department_ids` / `OWNED_ONLY`) so a Department Head requesting `campus_id` analytics only sees their authorized departments. Operational module dashboards (`Phase 4` LabOps `11` cards per `GOV-037`, `Phase 5` ResearchOps `AC-RES-07`, and `Phase 6` `M6.7` IndustryOps `AC-IND-06` per `M6-PO-03`: `9` metrics / `11` cards, `<= 15` live PG queries, zero student/contact PII) execute directly against PostgreSQL without Phase-8 trends, Recharts, Redis analytics caching, or cross-module Unified metrics; Phase 8 caches Unified and multi-module dashboard payloads briefly in Redis under `labops:v1:t:{tid}:analytics:{scope_hash}`, invalidated by `outbox_events` consumers.
- **Validation:** Filter `campus_id`/`department_id` must belong to tenant and caller's permitted scope (`403` or silently intersected).
- **Database Transaction Requirements:** Read-only transaction (`SET LOCAL app.current_tenant_id`).
- **Result:** Accurate module & cross-module institutional KPIs.
- **Notifications:** None.
- **Audit Events:** Export requests logged (`data_exports` + `audit_logs`).
- **Failure Conditions:** `403` missing `analytics.dashboard.view`, missing composite `researchops.projects.view` on `/api/v1/researchops/dashboard/` (`Gate #3`), missing composite IndustryOps prerequisite on `/api/v1/industryops/dashboard/` (`M6-PO-03`), or cross-scope request.
- **Status Transitions:** Stateless live read projections.

### 2.22 Subscription Enforcement (`P0`)
- **Actor:** System Guard (`SubscriptionGuard` middleware/permission) on every request; `platform_super_admin` configures entitlements and add-on overrides.
- **Preconditions:** Verified server-signed `tenant_id`.
- **Input:** Request HTTP method, path namespace, resource creation count.
- **Business Rules:**
  1. All 3 modules (`labops`, `researchops`, `industryops`) are enabled unconditionally on every tier (`Starter`, `Growth`, `Professional`, `Enterprise`, `PILOT` per `GOV-002`).
  2. Writes (`POST`, `PUT`, `PATCH`, `DELETE`) require tenant status `IN ('PILOT', 'ACTIVE')` (`GRACE_PERIOD` now enforces restricted read-only operational mode per `GOV-005`; exceptions: `/auth/*`, `/billing/*` admin renewal, `/data-exports/*`).
  3. Resource creation/reactivation endpoints check `subscription_entitlements` quotas (`max_campuses`, `max_staff_users`, `max_laboratories`, `max_assets`, `max_research_projects` for `FACULTY_RESEARCH`, `max_student_projects` for `STUDENT_PROJECT`, **`max_innovation_projects` for `INNOVATION` per `GOV-004` `G4-Q1` `2026-12-29` [uniform `{DRAFT, CANCELLED, REJECTED}` exclusion / `COMPLETED` retention per `G4-Q2`; required backfill prior to fail-closed enforcement, never unlimited per `G4-Q7`; merged in `P7.2` `PR #36` on `main` `a2ff0a96` with pre-rollout staging `--verify-only` check retained; `G4-Q4`/`G4-Q5` commercial limits/pricing stay `PENDING`]**, **`max_companies` counting `PROSPECT` + `ACTIVE` excluding `INACTIVE` per `M6-PO-04` Option A with normalized company-name uniqueness & reactivation enforcement**, `max_storage_bytes` — including configurable per-tenant / independent resource add-on capacity overrides per `GOV-003`) using transactional advisory locks. `student_profiles` never consume `max_staff_users` (`ADR-003` / `G4-Q6`) and `company_contacts` never consume `max_companies`.
- **Validation:** Server-side evaluation only; never trust UI limits.
- **Database Transaction Requirements:** `SELECT ... FOR UPDATE` on `subscriptions` during quota-sensitive batch/create operations.
- **Result:** Reliable multi-tenant resource containment without module unbundling.
- **Notifications:** Quota threshold alerts (e.g., 90% storage/asset usage) optionally sent to Institution Admin (`P1`).
- **Audit Events:** `billing.quota.exceeded` (rate-limited log) / `subscription.status_changed`.
- **Failure Conditions:** `403 SUBSCRIPTION_EXPIRED` (grace/post-grace operational writes), `403 QUOTA_EXCEEDED` (plan cap reached), `403 TENANT_SUSPENDED`.
- **Status Transitions:** Driven by Billing Lifecycle (`SUBSCRIPTION_BILLING_SPECIFICATION.md`).

### 2.23 Data Export Lifecycle (`P0`)
- **Actor:** `institution_owner`, `institution_admin` (`organization.exports.manage` at `TENANT` scope for archival `data_exports`; `analytics.reports.export` for scoped analytical CSV/PDFs when delivered in Phase 8). *(`auditor` holds view-only dashboard/audit permissions in `catalog.py` and holds zero export permissions.)*
- **Preconditions:** Tenant status NOT `SUSPENDED`/`TERMINATED` (explicitly **allowed** during `EXPIRED_RESTRICTED` / `GRACE_PERIOD`!).
- **Input:** `export_type`, `export_format` (`CSV`, `PDF`, `ZIP_JSON`), `filters_applied`.
- **Business Rules:** Large reports and full institutional archives run asynchronously via Celery `imports_exports` queue inside `tenant_context(tenant_id)`, writing output to S3 (`tenants/{tid}/reports/...`), creating `file_records` & updating `data_exports`. CSV cells neutralize formula injection (`=`, `+`, `-`, `@`). Archive download URLs expire cleanly (`expires_at`, e.g., 7–14 days).
- **Validation:** Caller scope validates filter params; format allowed.
- **Database Transaction Requirements:** Request creates `data_exports` (`QUEUED`) inside `@transaction.atomic()` and dispatches Celery task `on_commit()`.
- **Result:** Portable, downloadable institutional backup or report.
- **Notifications:** In-app + email notification when `READY` (`data_exports` download link).
- **Audit Events:** `organization.export.requested`, `organization.export.downloaded`.
- **Failure Conditions:** `403` missing permission; `410` expired export file.
- **Status Transitions:** `QUEUED → PROCESSING → READY | FAILED`; `READY → EXPIRED`.

### 2.24 Subscription Expiration & Grace (`P0`)
- **Actor:** Automated Celery Beat daily scheduler (`produces`); `platform_super_admin` (restores on renewal payment).
- **Preconditions:** `subscriptions.status = 'ACTIVE'` and `now() > expires_at`.
- **Input:** Current UTC timestamp vs. `expires_at` + approved `15-day` `grace_period_days` (`GOV-005`).
- **Business Rules:**
  1. Expiry transitions `ACTIVE → GRACE_PERIOD` (`tenants.status = 'GRACE_PERIOD'`) for `15 days` with **restricted access** (`GOV-005` `APPROVED` `2026-11-27`): users may log in, existing records stay read-only, new bookings/projects/operational transactions are disabled, institution admins can renew, and zero automatic data deletion occurs.
  2. Post-grace access & suspension policy after `expires_at + 15 days` (`EXPIRED_RESTRICTED` vs `SUSPENDED`) remains **`PENDING`** (`GOV-005`); while open, non-destructive `EXPIRED_RESTRICTED` (read + billing renewal + `data_exports`, zero operational writes) remains the default fallback.
  3. Institutional data is **never** automatically deleted upon grace entry or expiration (`ADR-012`, `GOV-005`).
- **Validation:** Verified against `subscriptions` dates inside atomic transaction.
- **Database Transaction Requirements:** Beat job processes one tenant per isolated transaction, updating `subscriptions`, `tenants`, `outbox_events`, and clearing Redis `sub:state` cache.
- **Result:** Graceful, non-destructive commercial enforcement.
- **Notifications:** `billing.subscription.renewal_due` (45d/15d/7d pre-expiry), `billing.subscription.grace_entered`, `billing.subscription.expired`.
- **Audit Events:** `billing.subscription.grace_entered`, `billing.subscription.expired`, `billing.subscription.restored`.
- **Failure Conditions:** Idempotent daily sweep catches any missed run safely.
- **Status Transitions:** `ACTIVE → GRACE_PERIOD (15d Restricted) → [Post-Grace Pending: EXPIRED_RESTRICTED] → ACTIVE` (upon verified renewal).

### 2.25 Institution Termination (`P0` / `P1`)
- **Actor:** `institution_owner` (submits formal termination request); `platform_super_admin` (executes termination & post-retention purge with verified MFA).
- **Preconditions:** Contract ended/cancelled; final export window communicated (`DATA_PRIVACY.md`).
- **Input:** `tenant_id`, termination reason/ticket reference, confirmation flag.
- **Business Rules:**
  1. Transition `tenants` and `subscriptions` to `TERMINATED` (blocks all operational logins & API access immediately).
  2. Offer configurable post-termination archival export (`FULL_TENANT_ARCHIVE`) for 30–60 days before irreversible purge.
  3. Purge deletes S3 prefix `tenants/{tenant_id}/`, purges Tier 3 tenant tables, anonymizes/deletes orphaned `users` without other memberships, and **retains** statutory `billing_invoices`, `payment_transactions`, and `platform_audit_logs` per Indian tax law.
- **Validation:** Dual confirmation + mandatory `reason` logged in `platform_audit_logs`.
- **Database Transaction Requirements:** Runs via `labops_platform_admin` in controlled batches; S3 deletions verified alongside DB purge.
- **Result:** Compliant offboarding with zero residual cross-tenant data.
- **Notifications:** Termination confirmation & archive download notice sent to `institution_owner` & `billing_email`.
- **Audit Events:** `platform.tenant.terminated`, `platform.tenant.purged` (`platform_audit_logs`).
- **Failure Conditions:** `403` missing MFA or `platform_super_admin`; `409` active uncancelled subscription without admin override.
- **Status Transitions:** `{ACTIVE, EXPIRED_RESTRICTED, SUSPENDED} → TERMINATED`.

---

## 3. Role-to-Workflow Governance Matrix

Maps **Create (C) / View (V) / Edit (E) / Approve (A) / Close (X) / Audit (Au)** strictly to canonical roles in `AUTHENTICATION_AUTHORIZATION.md`:

| Workflow | Plat Admin | Owner / Inst Admin | HOD | Lab Mgr | Lab Tech | Faculty | Res Coord / Dir | Ind / Place Officer | Inv Mgr | Auditor |
|---|---|---|---|---|---|---|---|---|---|---|
| **Tenant & Billing Admin** | **C,V,E,A,X,Au** | V (own), C (pay ref) | — | — | — | — | — | — | — | V,Au |
| **Campuses, Depts, Users & Roles** | — | **C,V,E,A,X** | E (dept), V | V | V | V | V | V | V | V,Au |
| **Assets, QR & Transfers** | — | **C,V,E,A,X** | **C,V,E,A,X** | **C,V,E,A,X** | V | V | V | — | V | V,Au |
| **Maintenance Tickets** | — | **C,V,E,A,X** | **C,V,E,A,X** | **C,V,E,A,X** | C,V,E (worklog) | C,V | C,V | — | C,V | V,Au |
| **Calibration Records** | — | **C,V,E,X** | **C,V,E,X** | **C,V,E,X** | C,V | V | — | — | — | V,Au |
| **Inventory & Adjustments** | — | **C,V,E,A** | **C,V,E,A** | **C,V,E,A** | C (issue/rcpt), V | V | — | — | **C,V,E,A** | V,Au |
| **Lab & Asset Bookings** | — | **C,V,E,A,X** | **C,V,E,A,X** | **C,V,E,A,X** | C,V | C,V | C,V | — | — | V,Au |
| **Research / Student Projects & Milestones** | — | **C,V,E,A,X** | **C,V,E,A,X** | V | — | **C,V,E,X** (own) | **C,V,E,A,X** | V (sponsored) | — | V,Au |
| **Funding, Publications & Patents** | — | **C,V,E,A** | **C,V,E,A** | — | — | C,V,E (own) | **C,V,E,A** (verify) | — | — | V,Au |
| **Companies** | — | **C,V,E,A,X** | V (`companies.view`) | — | — | V (`companies.view`) | V (`companies.view`) | **C,V,E,A,X** | — | V,Au (`companies.view`) |
| **MoUs (`D-02`: Metadata vs. Signed PDF & Writes)** | — | **C,V,E,A,X** | V (metadata only) | — | — | V (metadata only) | V (metadata only) | **C,V,E,A,X** *(Ind Off: full; Place Off: metadata V only)* | — | V,Au (metadata only) |
| **Sponsored Projects (`M6.6` — `M6-PO-10` Approved)** | — | **C,V,E,A,X** | — | — | — | — | — | **C,V,E,A,X** *(Ind Off `.sponsored_projects.manage` ONLY; Place Off: —)* | — | — |
| **Internships (`M6.4` — `M6-PO-08-B` Exclusive `.internships.manage`)** | — | **C,V,E,A,X** | — *(excluded)* | — | — | — *(mentor excluded in MVP)* | — *(excluded)* | **C,V,E,A,X** *(incl. PDF cert)* | — | — *(excluded)* |
| **Visits & Expert Sessions (`M6.5` — `M6-PO-09` Approved)** | — | **C,V,E,A,X** | **C,V,E,A,X** | — | — | **C,V,E (`O` — own led/coord in dept)** | **V** *(`companies.view`)* | **C,V,E,A,X** *(Ind & Place Off: `.visits.manage`; `.companies.manage` compat on sessions)* | — | **V,Au** *(`companies.view`)* |
| **Collaboration Outcomes (`M6.6` — `M6-PO-10` Approved)** | — | **C,V,E,A,X** | **V** *(Non-fin scoped via `A3`)* | — | — | — *(excluded)* | **V** *(Non-fin scoped via `A3`)* | **C,V,E,A,X** | — | **V,Au** *(Non-fin via `A3`)* |
| **Audit Logs & Data Exports** | Au (platform) | **C,V,Au** | — | — | — | — | — | — | — | **V,Au** |

*(Note: `university_admin` holds `Inst Admin` across all campuses; `campus_admin` holds `Inst Admin` within assigned `campus_ids`; `read_only_user` holds `V` within assigned department/campus scope without audit/billing access — including M6.5 Visits & Expert Sessions metadata via `industryops.companies.view` per `M6-PO-09-A`, with zero access to M6.6 Sponsored Projects or Collaboration Outcomes per `M6-PO-10-A2`/`A3`. Faculty on M6.5 holds `C,V,E (O)` restricted to self-led visits / self-coordinated sessions inside assigned `DEPARTMENT`/`OWNED_ONLY` scope per `M6-PO-09-B`.)*

---

## 4. Cross-Module Workflow Validations (Workflows A–E)

### Workflow A — Industry-Sponsored IoT Project (`P0` — `P7.7` Limited Acceptance Merged [`PR #34`]; `P7.2` Stage 1+2 `INNOVATION` Expansion Implemented on Feature Branch Pending PG16/CI)
**Path:** `Company → IndustryOps sponsorship → ResearchOps project (w/ M6-PO-10-A6 Sponsored By banner) → Faculty guide → Student team → LabOps booking → Asset usage → Project completion → Collaboration outcome`

```mermaid
sequenceDiagram
    actor IRO as industry_relations_officer
    actor PI as faculty_member
    actor LabMgr as lab_manager
    participant Ind as IndustryOps
    participant Res as ResearchOps
    participant Lab as LabOps
    participant Int as Integrations Summary
    participant Dash as Unified Analytics (Phase 8)

    IRO->>Ind: 1. Register Company & active MoU
    IRO->>Ind: 2. Create sponsored_project (sponsorship_amount_paise)
    Ind->>Res: 3. Create unapproved linked research_project (DRAFT|PROPOSED; P7.7 covers FACULTY_RESEARCH/STUDENT_PROJECT; P7.2 adds INNOVATION PROPOSED per GOV-004 G4-Q1/Q3)
    Res->>Int: 3a. ResearchOps detail fetches non-financial Sponsored By banner (M6-PO-10-A6; no sponsorship_amount_paise)
    PI->>Res: 4. HOD/Coordinator approves project; PI assigns project_guides, student_profiles team & research_milestones
    PI->>Lab: 5. Book Lab / Oscilloscope (bookings.research_project_id)
    LabMgr->>Lab: 6. Approve booking (EXCLUDE lock) & issue stock (stock_transactions.research_project_id)
    PI->>Res: 7. Complete milestones, register & HOD-verify IP/patent, mark project COMPLETED
    IRO->>Ind: 8. Complete sponsorship & record collaboration_outcomes (single-scope FKs + VERIFIED patent)
    Int-->>PI: 9. Public integration summary reports scoped non-financial sponsorship, lab & outcome totals (Unified Dashboard deferred to Phase 8)
```
- **Boundary Verification:** Zero duplicated project titles; `research_projects` owns team/milestones; `sponsored_projects` owns commercial sponsorship; `bookings`/`stock_transactions` carry composite `(tenant_id, research_project_id)` FKs; ResearchOps UI reads non-financial sponsorship metadata strictly via Layer-3 `GET /api/v1/integrations/research-projects/{project_id}/summary/` (`M6-PO-10-A6`); `P7.7` (`PR #34`), `P7.2` (`PR #36`, inline `INNOVATION` `PROPOSED` + non-`DRAFT` lifecycle under `max_innovation_projects`), and `P7.4` (`PR #38`/`#37`) are merged on `main` (`a2ff0a96`), keeping controlled `G4-Q7` `--verify-only` backfill gate before live rollout and keeping Unified `/analytics/dashboard/` ON HOLD in Phase 8.

### Workflow B — Equipment Maintenance & Booking Conflict Handling (`P0` — Merged `P7.3` [`PR #32`])
**Path:** `QR Scan (/q/{qr_identifier}) → Maintenance ticket → Technician assignment → Outage & Booking impact → Repair → Safe Restoration Reconciliation`
1. Faculty/Technician scans asset QR (`/q/{qr_identifier}`, encoded using controlled `LABOPS_PUBLIC_APP_URL` / `FRONTEND_ORIGIN`), authenticates fail-closed via `/login?next=/q/...` + MFA if needed, verifies `labops.assets.view`, and opens/creates `maintenance_tickets` (`OPEN`, `HIGH`).
2. `lab_manager` assigns `lab_technician` (`ASSIGNED`) and transitions asset `operational_status → UNDER_MAINTENANCE` inside `@transaction.atomic()` acquiring locks strictly in canonical `Laboratory → Asset → MaintenanceTicket → Booking` order.
3. System queries upcoming `bookings` (`status IN ('PENDING', 'APPROVED')` and `ends_at > now()`) on that asset (leaving `CHECKED_IN` untouched, never auto-cancelling reservations), sets `impact_flagged = true`, blocks any new booking approvals (`400`), resolves active deduplicated stakeholders (booking requester + ResearchOps `principal_investigator_id` & active `project_guides` via public selectors with zero student/financial PII), and emits unique per-outage-cycle `outbox_events` (`labops.booking.impact_flagged`, `labops.asset.status_changed`).
4. Technician records `maintenance_records` (`repair_cost_paise`, `downtime_minutes`) → `RESOLVED`.
5. `lab_manager` closes ticket (`CLOSED`, or cancels with restore) and restores `assets.operational_status → ACTIVE` (when no other active maintenance ticket remains open, writing `asset_status_history`), immediately re-enabling bookings and clearing `Booking.impact_flagged = false` (`labops.booking.impact_cleared`) only when `asset` and parent `laboratory` (`FOLLOW_LAB_LOCK`) have zero remaining active outage restrictions.

### Workflow C — Student Innovation Project (`P0` — `P7.4` Eligible for Implementation Post `GOV-004` Approval; Not Yet Implemented)
**Path:** `Student profiles → Innovation project (DRAFT → PROPOSED → UNDER_REVIEW → APPROVED → IN_PROGRESS → ON_HOLD → COMPLETED) → Guide assignment → Milestones → Prototype records → Laboratory booking → Final outcome`
1. `faculty_member` or `research_coordinator` ensures `student_profiles` exist (institution-managed, zero login, `0` `max_staff_users` seats consumed per `ADR-003` & `GOV-004` `G4-Q6`; contact fields stay rejected per `PO-M57-03` until `GOV-024`).
2. Registers `research_projects` (`project_type = 'INNOVATION'`) + `1:1` `innovation_projects` (`trl_level`, `incubation_stage`). **Governance & Implementation Boundary (`GOV-004` `2026-12-29` `G4-Q1`–`Q3`, `G4-Q6`–`Q7` `APPROVED`):** Target workflow consumes dedicated `max_innovation_projects` (excluding `{DRAFT, CANCELLED, REJECTED}`; `COMPLETED` retains quota), preserves existing RBAC/approvals (`researchops.projects.approve` required for approval transitions and non-PI direct start), and requires active subscriptions to hold `max_innovation_projects` via provisioning/controlled backfill before fail-closed enforcement (missing entitlements never unlimited); **pending `P7.4` implementation** (merged code on `main` `209760f8` still enforces `403 GOVERNANCE_POLICY_PENDING` beyond `DRAFT` until `P7.4` lands).
3. Once `P7.4` implements `GOV-004`, `department_head` / `research_coordinator` advances `INNOVATION` projects (`PROPOSED → UNDER_REVIEW → APPROVED → IN_PROGRESS`), assigns `project_guides` (`PRIMARY_GUIDE`) and links students via `research_project_members`, tracks `research_milestones` + `prototype_records`, books labs via `bookings.research_project_id` (`APPROVED`/`IN_PROGRESS`/`ON_HOLD`), and records final `outcome_summary` upon `COMPLETED`.

### Workflow D — Internship (`P0` — `P7.5` Remains Fail-Closed Blocked Under `GOV-024` / `M6-PO-08-A`–`D`)
**Path:** `Company → Internship opportunity → Student application (GOV-024 gated) → Selection (capacity lock) → Explicit OFFERED internship → IN_PROGRESS → COMPLETED + PDF cert → PPO indicator`
1. `placement_officer` / `industry_relations_officer` / `TENANT` or `CAMPUS` admin (`.internships.manage` ONLY) creates `internship_opportunities` under non-`INACTIVE` `companies` (`source_channel = 'INTERNAL_OFFICER'`; hard `openings_count`).
2. Per `M6-PO-08-A`, student nomination (`POST /internship-applications/`) and internship onboarding (`POST /student-internships/`) remain fail-closed blocked until a legally approved adult-eligibility verification mechanism establishes under `GOV-024`; once cleared in the future, officers record eligible `student_profiles` into `internship_applications` (`APPLIED → SHORTLISTED → SELECTED`, locking hard `openings_count` -> `FILLED`).
3. Selection does NOT auto-create `student_internships`; an explicit post-selection action creates `student_internships` starting in `OFFERED`, advancing `→ IN_PROGRESS → COMPLETED | DROPPED`.
4. Upon completion, officer updates `status = 'COMPLETED'`, attaches PDF-only completion `certificate_file_id` (`.internships.manage` ONLY), and sets `converted_to_full_time` (without auto-creating M6.6 `collaboration_outcomes`).

### Workflow E — Multi-Campus University Operations (`P0`)
**Path:** `Multiple campuses → Departments → Laboratories → Assets → Research projects → Industry collaborations → Unified university dashboard`
1. Central university operates as **1 Tenant** (`max_campuses > 1`); `university_admin` creates Campus A (`Engineering`) and Campus B (`Sciences`) plus campus-bound `departments` (`ADR-006`).
2. Campus A Admin (`campus_admin`, `scope_level = 'CAMPUS'`, `scoped_campus_ids = [CampusA]`) manages Campus A labs, assets, and staff without seeing or mutating Campus B operational records.
3. Independent affiliated colleges operate as **separate Tenants** (`ADR-007`), maintaining metadata-only `institution_relationships` (`GET / POST / PATCH` gated to `TENANT` scope + `organization.profile.manage`, non-enumerable `related_tenant_id` without `platform_admin` shortcut per `FND-P7-09`, `ACTIVE <-> INACTIVE -> ENDED` terminal `409`, `DELETE` `405` per `FND-P7-10`) with zero cross-tenant leakage.
4. `institution_owner` / `university_admin` (`scope_level = 'TENANT'`) views unified multi-campus module KPIs across all campuses, departments, laboratories, assets, research outputs, and industry partnerships (via LabOps, ResearchOps, and IndustryOps operational dashboards with `?campus_id=` filtering; Phase 8 adds unified `/analytics/dashboard/`), with tenant-isolated Redis cache keys (`labops:v1:t:{tid}:*`) and verified scope recalculation on `/auth/switch-tenant/`.

---

## 5. Consolidated Registry of Proposed Schema Changes (`PSC-01` – `PSC-09` — Deferred to `P1`/`P2` via `GOV-010`)

All 9 schema additions surfaced during Wave 4 validation are formally deferred to post-MVP (`P1`/`P2`) under `GOV-010` (`APPROVED` `2026-11-27`) without altering the `81`-table `P0` build:

| PSC ID | Source Spec | Priority | Summary of Proposed Addition |
|---|---|---|---|
| `PSC-01` | LabOps §3.1 | `P1` | `laboratory_documents` join table (`laboratories ↔ file_records`) |
| `PSC-02` | LabOps §3.3 | `P1` / `P2` | `maintenance_tickets.ticket_type` (`P1`) and `preventive_maintenance_schedules` table (`P2`) |
| `PSC-03` | ResearchOps §4.5 | `P1` | `SUBMITTED_FOR_REVIEW` status + `reviewed_by_membership_id`/`reviewed_at` on `research_milestones` |
| `PSC-04` | ResearchOps §4.7 | `P1` | `patent_inventors` relational join table |
| `PSC-05` | ResearchOps §4.8 | `P1` | `prototype_test_logs` table + nullable `project_documents.prototype_id` FK |
| `PSC-06` | IndustryOps §5.3 | `P1` | Structured `eligibility_criteria` / `required_skills` on `internship_opportunities` & `feedback_summary` on `student_internships` |
| `PSC-07` | IndustryOps §5.4 | `P1` | `visit_participants` table, approval fields on `faculty_industry_visits`, and `visit_id` on `industry_documents` |
| `PSC-08` | IndustryOps §5.5–5.6 | `P1` | `sponsored_projects.terms_summary` and `expert_sessions.{feedback_summary, report_file_id}` |
| `PSC-09` | Billing §5 | `P1` | Optional explicit `TRIAL` and `PAST_DUE` enum values in `subscriptions.status` if separated from `PILOT` and `GRACE_PERIOD` |
