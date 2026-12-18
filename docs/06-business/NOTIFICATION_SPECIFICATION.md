# LabOps — Notification Specification

**Document Status:** Active (Wave 5 — Business & Async Integration)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 16`)  
**Architecture & DB Contracts:** [INTEGRATION_ARCHITECTURE.md](../01-architecture/INTEGRATION_ARCHITECTURE.md) | [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) | [BUSINESS_LOGIC_SPECIFICATION.md](./BUSINESS_LOGIC_SPECIFICATION.md)

---

## 1. Purpose and Channels

This document specifies the unified event-driven notification architecture across `Platform/Billing`, `LabOps`, `ResearchOps`, and `IndustryOps`.

### 1.1 Delivery Channels

| Channel | MVP Scope | Mechanism | Notes |
|---|---|---|---|
| **In-App Notifications** | **P0 (Launch)** | Persisted in `notifications` table (RLS-scoped to `recipient_membership_id`), surfaced in bell inbox + unread badge | Instant visibility with relative deep links (`action_url`) |
| **Email Notifications** | **P0 (Launch)** | Transactional HTML/text emails dispatched asynchronously via Celery `notifications` queue → SMTP/Email provider | Sent per user `notification_preferences` (mandatory security/billing notices bypass opt-outs) |
| **SMS / WhatsApp** | **P2 / Future Scope** | Deferred until post-MVP demand, DLT registration, and messaging cost validation (`Master PRD Sec 16`) | Notification service exposes clean channel-adapter seam |

---

## 2. Delivery Architecture & Outbox Separation

**Business Events vs. User Notifications:** Domain services **never** send emails directly or insert `notifications` ad-hoc inside unrelated business transactions without going through `outbox_events` (except pre-tenant auth flows like password reset or initial invite emails queued cleanly `on_commit()`).

1. **Atomic Event Persistence:** Business service writes domain change + `outbox_events` row inside `@transaction.atomic()`.
2. **Claim & Context Binding:** Celery `outbox` worker claims batches via `claim_outbox_batch()` (`FOR UPDATE SKIP LOCKED`) and enters `with tenant_context(event.tenant_id):` under `labops_app`.
3. **Consumer Deduplication:** Notification consumer inserts `(consumer_name='notifications_v1', outbox_event_id)` into `outbox_processed_consumers` (`UNIQUE`). Retried tasks never produce duplicate in-app rows or duplicate emails.
4. **Recipient & Preference Resolution:** Resolves authorized recipients inside tenant + campus/department scope, checks `notification_preferences` (`in_app_enabled`, `email_enabled`), and checks `notifications.dedup_key` for scheduled Beat alerts.
5. **Channel Dispatch & Retry:** Inserts `notifications` rows (`IN_APP`, `EMAIL`) atomically, then enqueues email dispatch onto Celery `notifications` queue (retries up to 5 times with exponential backoff → `DEAD_LETTER` + Sentry alert on exhaustion).
6. **Audit & Privacy:** Never embed sensitive PII (passwords, tokens, private document contents, student phone numbers) inside email bodies—link safely via authenticated `action_url`.

---

## 3. Complete Notification Event Catalog

### 3.1 Platform, Identity & Billing Events

| Event Name | Owning Module | Trigger Condition | Recipient Resolution | Permission / Context | Channel | Priority | Template Variables | Retry / Dedup Key | MVP |
|---|---|---|---|---|---|---|---|---|---|
| `platform.tenant.onboarded` | `platform_admin` | Tenant provisioned + initial owner invite issued | Invited `Institution Owner` | Email invite (pre-membership) | Email | High | `tenant_name`, `invite_url`, `expires_at` | `invite:{invitation_id}` | `P0` |
| `organization.invitation.sent` | `accounts` | Admin invites new staff user | Invitee email address | Active invite token | Email | High | `tenant_name`, `inviter_name`, `role_names`, `invite_url` | `invite:{invitation_id}` | `P0` |
| `organization.invitation.accepted` | `accounts` | Invitee activates membership | `invited_by_membership_id` | Tenant active | In-App | Normal | `member_name`, `role_names` | `invite_acc:{invitation_id}` | `P1` |
| `organization.membership.role_changed` | `permissions` | Roles or `GRANT`/`DENY` overrides updated | Target `membership_id` | Active membership | In-App, Email (security) | High | `tenant_name`, `updated_roles`, `actor_name` | `role_chg:{membership_id}:{perm_ver}` | `P1` |
| `billing.invoice.issued` | `billing` | Platform Admin issues annual `billing_invoices` | `tenants.billing_email` + `Institution Owner`s | Tenant active/pending | In-App, Email | High | `invoice_number`, `total_formatted`, `due_date`, `invoice_url` | `inv_issued:{invoice_id}` | `P0` |
| `billing.payment.verified` | `billing` | Platform Admin verifies `payment_transactions` | `tenants.billing_email` + `Institution Owner`s | Tenant | In-App, Email | High | `invoice_number`, `amount_formatted`, `paid_on`, `expires_at` | `pay_ver:{payment_id}` | `P0` |
| `billing.subscription.activated` | `subscriptions` | Subscription moves to `ACTIVE` | `Institution Owner` & `Institution Admin`s | Tenant | In-App, Email | High | `plan_name`, `starts_at`, `expires_at` | `sub_act:{subscription_id}:{starts_at}` | `P0` |
| `billing.subscription.renewal_due` | `subscriptions` (Beat) | 45d / 15d / 7d before `expires_at` | `Institution Owner`, `Institution Admin`, `billing_email` | Tenant | In-App, Email | High | `plan_name`, `expires_at`, `days_remaining` | `sub_ren:{subscription_id}:{window}` | `P0` |
| `billing.subscription.grace_entered` | `subscriptions` (Beat) | `now > expires_at` (enters `GRACE_PERIOD`) | `Institution Owner`, `Institution Admin`, `billing_email` | Mandatory (no mute) | In-App, Email | Urgent | `grace_ends_at`, `grace_days` | `sub_grace:{subscription_id}:{expires_at}` | `P0` |
| `billing.subscription.expired` | `subscriptions` (Beat) | Past grace → `EXPIRED_RESTRICTED` | `Institution Owner`, `Institution Admin`, `billing_email` | Mandatory (no mute) | In-App, Email | Urgent | `tenant_name`, `export_url`, `billing_url` | `sub_exp:{subscription_id}:{expires_at}` | `P0` |

### 3.2 LabOps Events

| Event Name | Owning Module | Trigger Condition | Recipient Resolution | Permission / Context | Channel | Priority | Template Variables | Retry / Dedup Key | MVP |
|---|---|---|---|---|---|---|---|---|---|
| `labops.booking.requested` | `labops` | User submits `PENDING` lab/asset booking | `incharge_membership_id` + dept `lab_manager`s | `labops.bookings.approve` | In-App, Email | Normal | `requester_name`, `resource_name`, `starts_at`, `ends_at` | `bk_req:{booking_id}` | `P0` |
| `labops.booking.approved` | `labops` | Booking transitioned to `APPROVED` | `requested_by_membership_id` | Requester active | In-App, Email | High | `resource_name`, `starts_at`, `ends_at`, `approver_name` | `bk_app:{booking_id}` | `P0` |
| `labops.booking.rejected` | `labops` | Booking transitioned to `REJECTED` | `requested_by_membership_id` | Requester active | In-App, Email | High | `resource_name`, `starts_at`, `remarks` | `bk_rej:{booking_id}` | `P0` |
| `labops.booking.cancelled` | `labops` | Approved booking cancelled | Counterparty (`lab_manager` or `requester`) | Scoped | In-App, Email | Normal | `resource_name`, `starts_at`, `actor_name` | `bk_can:{booking_id}:{updated_at}` | `P0` |
| `labops.booking.conflict_flagged` | `labops` | Asset outage (`UNDER_MAINTENANCE`) impacts upcoming booking | `requested_by_membership_id` + `lab_manager` | Active booking | In-App, Email | Urgent | `asset_name`, `booking_starts_at`, `ticket_number` | `bk_conf:{booking_id}:{ticket_id}` | `P0` |
| `labops.maintenance.reported` | `labops` | New `maintenance_tickets` created | Lab `incharge_membership_id` + dept `lab_manager`s | `labops.maintenance.assign` | In-App, Email (if HIGH/CRIT) | High | `ticket_number`, `asset_name`, `priority`, `reporter_name` | `mnt_rep:{ticket_id}` | `P0` |
| `labops.maintenance.assigned` | `labops` | Ticket assigned to `technician_membership_id` | Assigned `lab_technician` | Active assignment | In-App, Email | High | `ticket_number`, `asset_name`, `priority`, `assigner_name` | `mnt_asg:{assignment_id}` | `P0` |
| `labops.maintenance.status_changed` | `labops` | Ticket moves to `WAITING_PARTS` / `RESOLVED` | `reported_by_membership_id` + `lab_manager` | Scoped | In-App | Normal | `ticket_number`, `from_status`, `to_status` | `mnt_st:{ticket_id}:{to_status}:{ts}` | `P1` |
| `labops.maintenance.closed` | `labops` | Ticket verified & `CLOSED` | `reported_by_membership_id` + `technician` | Scoped | In-App, Email | Normal | `ticket_number`, `asset_name`, `resolution_summary` | `mnt_cls:{ticket_id}` | `P0` |
| `labops.calibration.due_soon` | `labops` (Beat) | `is_latest` record within 30d or 7d of `next_due_date` | Lab `incharge_membership_id` + dept `lab_manager` | `labops.calibration.manage` | In-App, Email | High | `asset_name`, `asset_code`, `next_due_date`, `days_left` | `cal_due:{cal_id}:{window}` | `P0` |
| `labops.calibration.overdue` | `labops` (Beat) | `is_latest` record past `next_due_date` | `lab_manager` + `department_head` | `labops.calibration.manage` | In-App, Email | Urgent | `asset_name`, `asset_code`, `next_due_date` | `cal_over:{cal_id}:{next_due_date}` | `P0` |
| `labops.inventory.low_stock` | `labops` | Total balance `<= minimum_threshold` | `inventory_manager` + dept `lab_manager`s | `labops.inventory.view` | In-App, Email | High | `consumable_name`, `sku`, `current_qty`, `min_threshold` | `inv_low:{consumable_id}:{date_bucket}` | `P0` |
| `labops.asset.transferred` | `labops` | Asset moved between labs (`asset_transfers`) | Source & destination `incharge_membership_id`s | `labops.assets.view` | In-App | Normal | `asset_name`, `from_lab`, `to_lab` | `ast_tr:{transfer_id}` | `P1` |
| `labops.asset.status_changed` | `labops` | Asset moved to `DECOMMISSIONED` / `DISPOSED` | `department_head` + `asset_assignments` custodian | Scoped | In-App, Email | Normal | `asset_name`, `asset_code`, `to_status`, `reason` | `ast_st:{history_id}` | `P0` |
| `labops.import.completed` | `labops` (Worker) | Async CSV/XLSX bulk import finished/failed | `initiated_by_membership_id` | Active member | In-App, Email | Normal | `imported_rows`, `failed_rows`, `job_url` | `imp_done:{import_job_id}` | `P0` |

### 3.3 ResearchOps Events

| Event Name | Owning Module | Trigger Condition | Recipient Resolution | Permission / Context | Channel | Priority | Template Variables | Retry / Dedup Key | MVP |
|---|---|---|---|---|---|---|---|---|---|
| `researchops.project.created` | `researchops` | Non-draft project submitted/created | `department_head` + `research_coordinator` | `researchops.projects.approve` | In-App, Email | Normal | `project_code`, `title`, `project_type`, `creator_name` | `prj_cr:{project_id}` | `P0` |
| `researchops.project.assigned` | `researchops` | Staff added via `research_project_members` | Added `membership_id` | Active member | In-App | Normal | `project_code`, `title`, `member_role` | `prj_mem:{member_row_id}` | `P1` |
| `researchops.project.guide_assigned` | `researchops` | Faculty assigned via `project_guides` | Assigned `guide_membership_id` + PI | Active guide | In-App, Email | High | `project_code`, `title`, `guide_role`, `assigner_name` | `prj_gd:{guide_row_id}` | `P0` |
| `researchops.project.status_changed` | `researchops` | Approved / Rejected / Completed | PI + active staff team + guides | Scoped | In-App, Email | Normal | `project_code`, `title`, `from_status`, `to_status` | `prj_st:{history_id}` | `P0` |
| `researchops.milestone.approaching` | `researchops` (Beat) | 7 days prior to `due_date` (`PENDING`/`IN_PROGRESS`) | PI + active `project_guides` | Scoped | In-App, Email | Normal | `project_code`, `milestone_title`, `due_date` | `ms_due:{milestone_id}:7d` | `P0` |
| `researchops.milestone.overdue` | `researchops` (Beat) | Transitioned to `OVERDUE` (`due_date < today`) | PI + guides + `research_coordinator` | Scoped | In-App, Email | High | `project_code`, `milestone_title`, `due_date` | `ms_over:{milestone_id}:{due_date}` | `P0` |
| `researchops.milestone.completed` | `researchops` | Milestone marked `COMPLETED` | `project_guides` + `research_coordinator` | Scoped | In-App | Normal | `project_code`, `milestone_title`, `actor_name` | `ms_cmp:{milestone_id}` | `P1` |
| `researchops.funding.threshold_alert` | `researchops` | Grant spend >= 90% or exceeds `allocated_amount_paise` | PI + `research_director` / `research_coordinator` | `researchops.funding.manage` | In-App, Email | High | `project_code`, `funding_agency`, `percent_used` | `fnd_thr:{funding_id}:{pct_bucket}` | `P1` |
| `researchops.publication.verified` | `researchops` | Publication `SUBMITTED → VERIFIED` / `REJECTED` | `created_by_membership_id` + internal authors | Active member | In-App | Normal | `pub_title`, `verification_status` | `pub_ver:{publication_id}:{status}` | `P1` |
| `researchops.patent.updated` | `researchops` | Patent registered or status transitions (`GRANTED`) | `lead_inventor_membership_id` + `research_director` | Scoped | In-App | Normal | `patent_title`, `application_number`, `status` | `pat_up:{patent_id}:{status}` | `P1` |
| `researchops.prototype.updated` | `researchops` | Prototype reaches `TESTED` / `DEMONSTRATED` | PI + `project_guides` + `research_coordinator` | Scoped | In-App | Normal | `project_code`, `prototype_name`, `status` | `proto_up:{prototype_id}:{status}` | `P1` |

### 3.4 IndustryOps Events

| Event Name | Owning Module | Trigger Condition | Recipient Resolution | Permission / Context | Channel | Priority | Template Variables | Retry / Dedup Key | MVP |
|---|---|---|---|---|---|---|---|---|---|
| `industryops.mou.expiring` | `industryops` (Beat) | `ACTIVE` / `EXPIRING_SOON` MoU (`end_date IS NOT NULL`) hitting `60d`, `30d`, `7d` (`ACTIVE -> EXPIRING_SOON` at `<=60d`), or `expired` (`tenant_local_today > end_date`) in `tenants.timezone` (`M6-PO-01` & `M6-PO-07`) | Active `industry_relations_officer`, `institution_admin`, & matching `campus_admin` (for campus-specific MoUs only); excludes inactive, out-of-scope (`campus_admin` excluded from `(NULL, NULL)` MoUs), & explicit `DENY`-override members | Effective `industryops.mous.manage` + tenant & `D-07` org scope + `NotificationCategory.INDUSTRY_MOUS` | In-App, Email | High | `company_name`, `reference_number`, `end_date`, `days_left`, `threshold`, `mou_status`, `action_url` | `mou_exp:{mou_id}:{end_date.isoformat()}:{threshold}` | `P0` |
| `industryops.visit.scheduled` | `industryops` | *(Deferred `P1` — `M6-PO-09-G`)* `faculty_industry_visits` planned/updated | `lead_faculty_membership_id` + `department_head` (`industryops.visits.manage` / `DENY`-honored) | `industryops.visits.manage` + Scoped | In-App, Email | Normal | `company_name`, `visit_date`, `purpose` | `vis_sch:{visit_id}` | **`P1`** *(Not M6.5 `P0`)* |
| `industryops.internship.opportunity_published` | `industryops` | New `OPEN` internship opportunity logged | `placement_officer` + target dept `faculty_member` / `department_head` | `industryops.internships.manage` | In-App | Normal | `company_name`, `title`, `deadline` | `int_pub:{opportunity_id}` | `P1` |
| `industryops.internship.deadline_approaching` | `industryops` (Beat) | `OPEN` opportunity with non-null `application_deadline` where `application_deadline - 3 days <= tenant_local_today <= application_deadline` inclusive in tenant's configured IANA timezone (`tenants.timezone`, never UTC/server local); skips `CLOSED`/`FILLED`/`CANCELLED`/null/past with no auto-close (`M6-PO-02` Option A) | **`M6-PO-08-C`:** null `department_id` -> eligible `TENANT`-scoped active `placement_officer` + `industry_relations_officer`; non-null `department_id` -> eligible `TENANT`-scoped + matching `CAMPUS`/`DEPARTMENT`-scoped officers covering that `department_id`; excludes inactive & explicit `DENY` overrides; never widens null `department_id` | `industryops.internships.manage` + `NotificationCategory.INDUSTRY_MOUS` preferences (no new perm/category) | In-App, Email | Normal | `company_name`, `title`, `application_deadline`, `days_left` *(zero student PII)* | `int_dl:{opportunity_id}:{application_deadline}:3d` | `P0` |
| `industryops.internship.completed` | `industryops` | `student_internships` marked `COMPLETED` | `placement_officer` *(per `M6-PO-08-B`, faculty mentor access is excluded in M6.4 MVP)* | `.internships.manage` (`M6-PO-06`/`M6-PO-08`: zero student-identifying personal data) | In-App | Normal | `internship_id`, `company_name`, `role_title`, `converted_to_full_time` *(zero `student_name`/`roll_number`/contact PII per `M6-PO-06`)* | `int_cmp:{internship_id}` | `P1` |
| `industryops.sponsored_project.created` | `industryops` | New `sponsored_projects` linked to `ResearchOps` | Assigned PI, `department_head`, `research_director` | Cross-module link | In-App, Email | High | `company_name`, `project_title`, `project_code` | `spon_cr:{sponsored_project_id}` | `P0` |
| `industryops.expert_session.scheduled` | `industryops` | *(Deferred `P1` — `M6-PO-09-G`)* `expert_sessions` created | `coordinator_membership_id` + `department_head` (`industryops.visits.manage` / `.companies.manage` / `DENY`-honored) | Scoped | In-App | Normal | `company_name`, `speaker_name`, `topic`, `session_date` | `exp_sch:{session_id}` | **`P1`** *(Not M6.5 `P0`)* |
| `industryops.outcome.recorded` | `industryops` | `collaboration_outcomes` logged | `industry_relations_officer`, `research_director`, `institution_owner` | Scoped | In-App | Normal | `company_name`, `outcome_type`, `title` | `out_rec:{outcome_id}` | `P0` |

*(Retry rule across all outbox events: exponential backoff `10s → 30s → 120s → 600s → 1800s`, max 5 retries → `DEAD_LETTER` + Sentry alert.)*

> **`M6-PO-07` MoU Expiry Notification & Reliability Policy (`APPROVED` — Reconciled `M6-PO-01` & M6.3 Rules; M6.3 Implemented Locally, PG16 CI Pending):** `industryops.mou.expiring` MUST use a dedicated event formatter in `notifications.services._format_event_copy` rendering agreement context (`company_name`, `reference_number`, `end_date`, `days_left`, `threshold`, and authenticated relative `action_url` `/industryops/mous/{mou_id}`). Daily Beat sweeps evaluate **`tenant_local_today` in each tenant's configured IANA `tenants.timezone`** (never server timezone), acquire row locks (`SELECT ... FOR UPDATE`) to prevent duplicate `mou_status_history` or duplicate outbox rows under concurrent Beat runs, isolate failures **per tenant** so one failing tenant sweep never aborts subsequent tenants, route exclusively through `outbox_events` (`NotificationCategory.INDUSTRY_MOUS` — respecting user `in_app_enabled` / `email_enabled` preferences with zero new categories), and deduplicate strictly on **`mou_exp:{mou_id}:{end_date.isoformat()}:{threshold}`** for `threshold` in `('60d', '30d', '7d', 'expired')` (max `63` chars base / `100` chars with `:{membership_id}` `<= 160` limit across `uq_outbox_tenant_idempotency` and `uq_notifications_dedup_key`), ensuring updated `end_date` extensions start a clean alert cycle without repeat-sweep spam. Recipient resolution targets **`industry_relations_officer`**, **`institution_admin`**, and **matching `campus_admin` for campus-specific MoUs (`campus_id IS NOT NULL`)**, verifying active `User`, active `Membership`, effective `industryops.mous.manage` (`DENY` overrides win and exclude denied members), and matching `D-07` organizational scope (never sending institution-wide `(NULL, NULL)` MoU alerts to `CAMPUS`-scoped `campus_admin`). Supports **safe retries** (`10s → 30s → 120s → 600s → 1800s` -> `DEAD_LETTER`) and **empty-recipient recovery**: if zero eligible recipients exist during a sweep, lifecycle status transition (`ACTIVE → EXPIRING_SOON` / `EXPIRED`) and `mou_status_history` commit normally, while the notification emission does NOT write an empty-recipient tombstone consuming that threshold permanently so subsequent sweeps can deliver once an eligible officer/admin is provisioned/activated.

> **`M6-PO-02`, `M6-PO-06` & `M6-PO-08` Policy Note (`APPROVED`, Product Owner explicit approvals):** `industryops.internship.deadline_approaching` runs on the existing daily Celery Beat schedule inside `tenant_context()`, computes `tenant_local_today` using the **tenant's configured IANA timezone (`tenants.timezone`, never assuming UTC or server-local timezone)**, triggers inclusively when `status = 'OPEN'`, `application_deadline IS NOT NULL`, and `application_deadline - 3 days <= tenant_local_today <= application_deadline` (including deadlines occurring today), and uses exact deduplication key `int_dl:{opportunity_id}:{application_deadline}:3d` (compatible with `uq_outbox_tenant_idempotency` and `notifications.dedup_key` per-recipient suffixing under `uq_notifications_dedup_key` with per-recipient `:{membership_id}` suffixing within `dedup_key <= 160` chars, so repeated Beat executions produce zero duplicates while changing `application_deadline` permits a new alert for the updated date). `CLOSED`, `FILLED`, and `CANCELLED` opportunities, `NULL` deadlines, and past deadlines emit zero alerts with **no automatic opportunity closure**. Per **`M6-PO-08-C`**, alerts route via `In-App` and `Email` at `Normal` priority strictly to active `placement_officer` and `industry_relations_officer` memberships holding effective `industryops.internships.manage` (**no new permissions**): null `department_id` notifies eligible `TENANT`-scoped officers only; non-null `department_id` notifies eligible `TENANT`-scoped officers plus eligible `CAMPUS`/`DEPARTMENT`-scoped officers covering that `department_id`; inactive memberships and explicit `DENY` overrides are excluded and scope is never widened for null `department_id`. Notification preferences use existing `NotificationCategory.INDUSTRY_MOUS` (**no new `INTERNSHIPS` category**) and the existing outbox retry and dead-letter delivery pipeline. **Zero student-identifying personal data (including `student_name`, `full_name`, `roll_number`, `email`, and `phone`)** may appear in any IndustryOps notification or outbox payload (`GOV-024` remains `PENDING SPECIALIST REVIEW`; `PO-M57-03`, `M6-PO-06`, `M6-PO-08-A`). *(Delivered in `M6.4` PR #19.)*

> **`M6-PO-09-G` Visit & Expert Session Notification Boundary (`APPROVED`):** Both `industryops.visit.scheduled` (`vis_sch:{visit_id}`) and `industryops.expert_session.scheduled` (`exp_sch:{session_id}`) remain strictly classified **`P1`** (NOT part of M6.5 `P0` delivery). M6.5 `P0` must not depend on outbox notification dispatch or Beat sweeps, while all M6.5 mutations emit mandatory `AuditService` audit logs (`industryops.visit.*`, `industryops.expert_session.*`) and future `P1` notification recipient resolution remains bound to `NotificationCategory.INDUSTRY_MOUS`, `ScopeResolver`, active `User`/`Membership`, and explicit `DENY` overrides.

---

## 4. User Notification Preferences & Controls (`P0`)

- **Read/Unread Management:**
  - `GET /api/v1/notifications/` lists tenant-scoped notifications (`is_read`, `created_at DESC`) plus `unread_count`.
  - `POST /api/v1/notifications/{id}/read/` sets `is_read = true`, `read_at = now()`.
  - `POST /api/v1/notifications/read-all/` marks all caller's unread notifications in active tenant as read.
- **Category Preferences (`notification_preferences`):**
  - Categories: `SYSTEM_BILLING`, `SECURITY`, `ORGANIZATION`, `MAINTENANCE`, `CALIBRATION`, `INVENTORY`, `BOOKINGS`, `RESEARCH_PROJECTS`, `RESEARCH_MILESTONES`, `INDUSTRY_MOUS` *(the implemented 10-category `NotificationCategory` model maps all `industryops.*` events — including `industryops.internship.deadline_approaching` per `M6-PO-02` Option A — to existing `INDUSTRY_MOUS`; **do not introduce a new `INTERNSHIPS` notification category**)*.
  - Users can toggle `in_app_enabled` and `email_enabled` per category.
- **Mandatory Non-Mutable Categories:** Security alerts (password reset, MFA changes, token reuse) and `SYSTEM_BILLING` alerts (`grace_entered`, `expired`, `invoice.issued`) **cannot** be muted by preferences (`email_enabled` remains enforced for `Institution Owner` / `billing_email`).
