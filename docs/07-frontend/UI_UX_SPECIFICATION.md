# LabOps — UI/UX Specification

**Document Status:** Active (Wave 5 — Frontend & Product Experience)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 6`)  
**Companion Frontend Specs:** [DESIGN_SYSTEM.md](./DESIGN_SYSTEM.md) | [FRONTEND_ARCHITECTURE.md](./FRONTEND_ARCHITECTURE.md)  
**RBAC & Module Contracts:** [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md) | [LABOPS_SPECIFICATION.md](../04-modules/LABOPS_SPECIFICATION.md) | [RESEARCHOPS_SPECIFICATION.md](../04-modules/RESEARCHOPS_SPECIFICATION.md) | [INDUSTRYOPS_SPECIFICATION.md](../04-modules/INDUSTRYOPS_SPECIFICATION.md)

---

## 1. Product Experience Principles

LabOps serves diverse institutional users—from university principals and research directors to lab technicians scanning equipment QR tags on mobile phones. The UX optimizes for:

1. **Unified Institutional Workspace:** `LabOps`, `ResearchOps`, and `IndustryOps` live under one shell, one workspace switcher, one global notification inbox, and one consistent table/drawer/form language.
2. **Role-Focused Clarity Over Clutter:** Users land on role-appropriate summaries and contextual actions rather than wading through dozens of unrelated admin modules.
3. **Desktop-First Administration, Mobile-Ready Operations:** Dense management tables, import wizards, and multi-axis analytics target desktop viewports (`>= 1024px`), while QR scanning, fault reporting, ticket updates, and booking approvals work smoothly on mobile browsers and installable PWAs (`>= 360px`).
4. **Accessible & Non-Technical Friendly:** Clear plain-English + Indian academic terminology (`₹` INR formatting, Indian numbering/dates where localized, explicit status pills, inline validation, helpful empty states).
5. **Graceful Degradation on Restricted Grace & Expiry (`GOV-005`):** When a tenant enters the `15-day` restricted `GRACE_PERIOD` (`GOV-005` `APPROVED`) or `EXPIRED_RESTRICTED` (post-grace policy `PENDING`), persistent renewal banners appear for admins and operational mutation CTAs disable cleanly with clear explanations while historical reads, billing settlement, and `data_exports` remain usable (`ADR-012`).

---

## 2. User Role Experiences (Canonical Roles)

Every role maps strictly to [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md) (no unapproved roles added):

| Canonical Role | Landing Page | Visible Navigation | Primary Actions & Data Visibility | Restricted Functionality |
|---|---|---|---|---|
| **Platform Super Admin** (`platform_super_admin`) | `/platform/tenants` | Platform Tenants, Plans, Invoices & Payments, Support Tickets, Platform Audit | Onboard/suspend tenants, configure plans & GST invoices, verify bank transfers, view `platform_audit_logs` | Cannot access tenant operational workflows without bounded audited support grant |
| **Institution Owner** (`institution_owner`) | `/dashboard` (Unified Institutional) | All Modules (`LabOps`, `ResearchOps`, `IndustryOps`), Organization, Reports, Billing, Audit | Full tenant visibility, billing/payment proofs, data exports, security & role setup, MFA mandatory | None within own tenant |
| **Institution Admin / University Admin** (`institution_admin`, `university_admin`) | `/dashboard` | All Modules, Organization, Reports, Billing, Audit | Manage campuses/departments, staff invites, custom roles, cross-campus oversight | None within own tenant (MFA mandatory) |
| **Campus Admin** (`campus_admin`) | `/dashboard` (Campus-scoped) | All Modules (filtered to assigned campuses), Campus Org/Users, Reports | Manage labs/assets/staff/projects within `scoped_campus_ids` | Cannot view or edit other campuses or tenant-wide billing |
| **Department Head (HOD)** (`department_head`) | `/dashboard` (Dept-scoped) | LabOps, ResearchOps, IndustryOps (dept-relevant views), Reports | Approve dept projects & guides, oversee dept labs/assets/bookings, review dept KPIs | Cannot manage org billing, global roles, or other departments |
| **Lab Manager** (`lab_manager`) | `/labops/dashboard` (LabOps Dashboard) | LabOps (all), ResearchOps (read-only projects & output views), Reports | Manage assigned labs, assets, QR labels, bulk import, assign/close tickets, calibration, inventory adjustments, approve bookings | Cannot edit ResearchOps funding/pubs, IndustryOps, or billing |
| **Lab Technician** (`lab_technician`) | `/labops/maintenance` | LabOps (Labs, Assets/QR, Maintenance, Calibration, Inventory, Bookings request) | Scan QR, log `maintenance_records`, request parts/stock issues/receipts, request bookings | Cannot approve `stock_adjustments`, delete/decommission assets, or approve bookings |
| **Faculty Member** (`faculty_member`) | `/researchops` | ResearchOps (Profiles, Projects, Pubs, Patents), LabOps (QR/faults, Bookings request), IndustryOps (read/visits) | Maintain `faculty_profiles`, create/lead projects, track milestones/grants/pubs, book labs/assets | Cannot approve bookings/projects or edit other faculty profiles |
| **Research Coordinator / Director** (`research_coordinator`, `research_director`) | `/researchops` | ResearchOps (all), IndustryOps (read-only), LabOps (assets/labs read), Reports | Approve/review projects, assign guides, verify publications & patents, export research KPIs | Cannot manage LabOps inventory/maintenance or billing |
| **Industry Relations Officer** (`industry_relations_officer`) | `/industryops` | IndustryOps (all), ResearchOps (read-only projects/output views & sponsorship link), Reports | Manage companies, contacts, interactions, MoUs, sponsored projects, visits, sessions, outcomes | Cannot manage LabOps assets/bookings or edit ResearchOps milestones |
| **Placement Officer** (`placement_officer`) | `/industryops/internships` | IndustryOps (Companies, MoU metadata read, Internships, Visits, Outcomes), ResearchOps (`student_profiles`), Reports | Manage internship opportunities, student applications, active internships, PPO outcomes | Cannot edit LabOps, ResearchOps projects/grants, create/edit/renew MoUs, or download signed MoU PDFs (`D-02`) |
| **Inventory Manager** (`inventory_manager`) | `/labops/inventory` | LabOps (Inventory, Suppliers, Purchases, Assets read, Maintenance create), Reports | Manage consumables, locations, receipts/issues, approve `stock_adjustments`, suppliers & POs | Cannot approve bookings or edit ResearchOps/IndustryOps |
| **Auditor / Read-Only User** (`auditor`, `read_only_user`) | `/dashboard` | Authorized read views (`auditor` includes Audit Logs & Billing view; `read_only_user` excludes Audit & Billing) | Inspect ledgers, history, calibration certs, reports (`auditor` can view exports) | **Zero** create/edit/approve/delete actions across entire UI |

*(Finance/Procurement stakeholders from the Master PRD map to `institution_owner` / `institution_admin` / `auditor` or custom roles holding `billing.subscription.view`/`manage` and `labops.suppliers.manage` without inventing a separate unapproved system role.)*

---

## 3. Application Structure & Navigation

### 3.1 Page & Shell Hierarchy
- **Public & Auth Shell (`(auth)/`):** `/login`, `/mfa`, `/accept-invite`, `/forgot-password`, `/reset-password` (and unauthenticated `/q/[qrIdentifier]` redirector). Clean centered card, institution-agnostic LabOps header, zero leaked tenant metadata.
- **Platform Control Plane (`(platform-admin)/platform/...`):** Dedicated isolated navigation rail for `Platform Super Admin` (`Tenants`, `Plans`, `Billing & Verification`, `Support Tickets`, `Platform Audit`).
- **Institutional Workspace (`(platform)/...`):**
  - **Top Utility Bar:** Tenant Name + Workspace Switcher (when multi-tenant), Global Search shortcut, Subscription Status Pill (`PILOT` / `GRACE` / `EXPIRED`), Notification Bell (unread badge + drawer), User Profile & Session Menu.
  - **Left Collapsible Sidebar:** `Dashboard`, `Organization`, `LabOps`, `ResearchOps`, `IndustryOps`, `Reports & Analytics`, `Billing & Settings` (sections hidden automatically if user holds zero permissions in that group).
  - **Mobile Bottom/Drawer Nav:** Compact drawer + quick-action FAB (`Scan QR`, `Report Issue`, `Request Booking`).

---

## 4. Module Pages & Interaction Specifications

### 4.1 LabOps Pages (`/labops/...`)

| Page | Primary Users | Displayed Data & Main Actions | Permissions & States |
|---|---|---|---|
| **LabOps Dashboard** (`/labops/dashboard`) | `lab_manager`, `department_head`, `institution_admin` | **Phase 4 (`GOV-037` / `AC-LAB-10`):** `11` basic operational summary KPI cards (`LABOPS_SPECIFICATION.md §3.8`), maintenance priority queue, upcoming/overdue calibration list, low-stock alerts, today's bookings *(Phase 8 upgrades to `12` `§4.2` KPIs, historical trends, Recharts & cache)* | `analytics.dashboard.view`; skeleton cards while loading; zero-state onboarding CTA ("Add your first Laboratory") |
| **Laboratories List & Detail** (`/labops/laboratories`, `/[id]`) | Lab Staff, HODs, Faculty | Filterable table (`campus`, `dept`, `type`, `status`), room/capacity/in-charge; detail tabs (`Overview`, `Assets`, `Bookings`, `Maintenance`) | `labops.laboratories.view` / `.manage`; empty state; responsive stacked cards on mobile |
| **Equipment & Asset Register** (`/labops/assets`) | `lab_manager`, `department_head`, `lab_technician`, `faculty_member` | Searchable table (`asset_code`, `name`, `category`, `lab`, `operational_status`, `qr_identifier`), filters, **Register Asset**, **Bulk Import CSV/XLSX**, **Export CSV** | `labops.assets.view` / `.create` / `.import`; quota banner if near `max_assets` |
| **Asset Detail** (`/labops/assets/[id]`) | Scoped Staff | Header w/ status badge & QR preview/download; Tabs: `Overview & Specs`, `Custodian & Transfers`, `Maintenance`, `Calibration`, `Bookings`, `Documents`; Actions: `Assign`, `Transfer`, `Change Status / Decommission`, `Report Fault`, `Book Asset` | `labops.assets.view` / `.update` / `.decommission`; **Delete** hidden/disabled once operational history exists (`409` guard) |
| **QR Scanner / Lookup** (`/q/[qrIdentifier]` & `/labops/scan`) | `lab_technician`, `faculty_member`, `lab_manager` | Mobile camera QR scanner + asset quick card showing operational status, lab location, last calibration, and big primary **"Report Maintenance"** & **"Request Booking"** buttons | Auth required (`labops.assets.view`); `404` non-disclosure screen if invalid or cross-tenant |
| **Maintenance Board / List** (`/labops/maintenance`, `/[id]`) | `lab_manager`, `lab_technician`, `faculty_member`, `auditor`, `read_only_user` | Filterable queue (`status`, `priority`, `assigned_to`), SLA age; detail view w/ `Assign Technician`, `Add Repair Record + Cost (₹)`, `Upload Photos`, `Verify & Close` | Read: `labops.assets.view` / `labops.maintenance.*` (`GOV-015` `.view` staged); Write: `.create` / `.assign` / `.close`; status wizard blocks closing without worklog |
| **Calibration Management** (`/labops/calibration`) | `lab_manager`, `lab_technician`, `auditor`, `read_only_user` | Tabs: `Alerts (Overdue / Due Soon)` and `Calibration History`; register calibration modal w/ provider, next due date, result (`PASS`/`FAIL`), certificate PDF upload | Read: `labops.assets.view` / `labops.calibration.manage` (`GOV-015` `.view` staged); Write: `.manage`; disclaimer note (*Operational recordkeeping only*) |
| **Inventory & Stock Ledger** (`/labops/inventory`, `/[id]`) | `inventory_manager`, `lab_manager`, `lab_technician` | Tabs: `Consumables & Balances`, `Locations`, `Immutable Stock Ledger`, `Pending Adjustments`; quick drawer for `Issue` (optional Research Project link) / `Receipt` / `Request Adjustment` | `labops.inventory.view` / `.transact` / `.adjust`; low-stock warning badges |
| **Suppliers & Purchases** (`/labops/suppliers`) | `inventory_manager`, `lab_manager` | Vendor directory + `purchase_records` log w/ `₹` cost and invoice attachment | `labops.inventory.view` / `labops.suppliers.manage` |
| **Booking Calendar & Detail** (`/labops/bookings`, `/[id]`) | All Staff (`request`), `lab_manager` (`approve`), `auditor`/`read_only_user` (`view`) | Week/Day calendar + List toggle filtered by lab/asset; Request modal w/ optional `research_project_id` link; Approve/Reject drawer surfacing conflict warnings & `FOLLOW_LAB_LOCK` (`GOV-009` default / `EXCLUSIVE_INDEPENDENT` override) conflicts cleanly | Read: `labops.laboratories.view` / `labops.assets.view` / `.bookings.*` (`GOV-015` `.view` staged); Write: `.request` / `.approve`; `409 BOOKING_CONFLICT` inline guidance |
| **Asset Bulk Import Wizard** (`/labops/assets/import`) | `lab_manager`, `institution_admin` | 3-step stepper: `1. Download Template & Upload` → `2. Dry-Run Validation Preview (Valid vs Error rows + Error CSV)` → `3. Confirm Async Import` | `labops.assets.import`; polling/progress bar for `import_jobs` |

### 4.2 ResearchOps Pages (`/researchops/...`)

| Page | Primary Users | Displayed Data & Main Actions | Permissions & States |
|---|---|---|---|
| **ResearchOps Dashboard** (`/researchops`) | `research_director`, `research_coordinator`, `department_head`, `faculty_member` | `13` module dashboard KPI cards mapped to all `11` canonical `ANALYTICS_REPORTING_SPECIFICATION.md §4.3` metrics (`PO-M57-01`), ResearchOps-only outcomes (`PO-M57-02`), overdue milestone alerts, and accessible grant spend utilization bar *(Recharts interactive trend charts deferred to Phase 8 per `GOV-037`)* | **Both `analytics.dashboard.view` AND `researchops.projects.view`** (`Gate #3`, `GOV-015` disabled); hidden from `lab_technician`/`inventory_manager`/`placement_officer` & single-perm custom roles; campus/dept/project-type/date filter bar |
| **Faculty Directory & Profile** (`/researchops/faculty`, `/[id]`) | Faculty, Coordinators, HODs | Searchable faculty cards/table (`research_areas`, ORCID/Scopus, linked projects & verified publications count); self-edit for `faculty_member` (`researchops.projects.approve` required to manage peers); member picker uses `GET /api/v1/researchops/members/` (`Gate #2`) | `researchops.projects.view` / `researchops.profiles.manage` |
| **Student Records Directory & Detail** (`/researchops/students`, `/[id]`) | `faculty_member`, `research_coordinator`, `placement_officer`, `department_head` | Institution-managed `student_profiles` (`roll_number`, `program`, `semester`, `graduation_year`, scoped ResearchOps participation history) — explicit badge *"No student login required in MVP"*, **zero `email`/`phone` UI inputs or exposure (`PO-M57-03` + `Gate #1`, API rejects until `GOV-024`)**, **zero Delete actions (`PO-M57-04`)** | `researchops.students.manage`; hidden from unauthorized staff *(IndustryOps `student_internships` belong to Phase 6 `M6.4` `/industryops/internships` under `M6-PO-08`)* |
| **Projects List & Unified Workspace** (`/researchops/projects`, `/[id]`) | Faculty, Coordinators, HODs, Industry Officers | Filter tabs: `All`, `Faculty Research`, `Student Projects`, `Innovation`; `?tab=` workspace tabs: `Overview & Status`, `Team & Guides`, `Milestones`, `Funding Ledger`, `Documents`, `Outputs (Publications/Patents)`, `Innovation & Prototypes` (`INNOVATION` projects only), `Lab Resources` (permission-gated read-only LabOps booking/stock views per `PO-M57-05`) | `researchops.projects.view` / `.create` / `.update` / `.approve` *(sub-queries gated per perm -> zero `403`s)* |
| **Publications & Patents Verification Queues** | Faculty, Coordinators, Directors | Dedicated `/researchops/publications` and `/researchops/patents` directories & verification queues (`Verify / Reject`, `VERIFIED` prosecution updates, `REJECTED -> SUBMITTED` resubmit); project milestones/funding/prototypes compose inside `/researchops/projects/[id]` tabs in Phase 5 M5.7 | `researchops.projects.view`, `.publications.*`, `.patents.*` |

### 4.3 IndustryOps Pages (`/industryops/...`)

| Page | Primary Users | Displayed Data & Main Actions | Permissions & States |
|---|---|---|---|
| **IndustryOps Dashboard** (`/industryops`) | `industry_relations_officer`, `placement_officer`, `institution_owner`, scoped admins/HODs/faculty/coordinators/auditors | **Phase-6 `M6.7` (`M6-PO-03` Option A / `AC-IND-06`):** `11` presentation KPI cards backed strictly by the `9` canonical `ANALYTICS_REPORTING_SPECIFICATION.md §4.4` metrics (`INDUSTRYOPS_SPECIFICATION.md §5.8`) via live PostgreSQL queries, MoU expiry timeline (next 60d), active internships & PPO count, sponsored projects & outcomes *(zero student/contact PII; Recharts trend charts, Unified dashboard, Redis analytics caching & CSV/XLSX/PDF exports remain Phase 8)* | Composite RBAC (`analytics.dashboard.view && ANY(industryops.*)`; blocks LabOps-only roles & preserves `GOV-015` disabled); loading skeletons, empty zero-state CTA, populated cards, and recoverable error state (`request_id`) |
| **Company Directory & Detail** (`/industryops/companies`, `/[id]`) | Industry/Placement Officers | Partner list (`sector`, `city`, `status`, active MoUs); `max_companies` quota warning (`M6-PO-04` Option A: `PROSPECT`/`ACTIVE` count, reactivation checks cap); Detail tabs: `Overview`, `Contacts` (single primary, non-login), `Interactions Timeline`, `MoUs`, `Internships`, `Sponsored Projects`, `Visits & Sessions`, `Outcomes & Docs` | `industryops.companies.view` / `.manage` |
| **MoU Registry** (`/industryops/mous`, `/[id]`) | Industry Officers, Admins (Manage/PDF); Scoped Officers/HOD/Faculty/Auditor/Read Only (Metadata `V` via `companies.view` per `D-02`) | Agreement list w/ `EXPIRING_SOON` countdown badges & overdue `/mous/expiring/` filter (`tenants.timezone`), `DRAFT`-start registration (`INACTIVE` company blocked), PDF-only signed document upload & `DRAFT -> ACTIVE` activation, successor MoU renewal wizard (`POST /renew/` linking predecessor/successor lineage), immutable history timeline, & private signed PDF download | Metadata read: `.mous.manage` or `.companies.view`; **Signed PDF download & all writes/activation/renewal/terminate: `.mous.manage` ONLY** + `D-07` strict org scope (`CAMPUS`/`DEPARTMENT` auto-resolve & no `NULL` leak; loading/empty/error states) |
| **Internships Hub** (`/industryops/internships`) | `placement_officer`, `industry_relations_officer`, & `TENANT`/`CAMPUS` admins (`M6-PO-08-B`; `companies.view`, faculty mentors & `OWNED_ONLY` excluded) | **(`M6.4` Not Started)** Tabs: `Opportunities (Officer-Managed)` (non-`INACTIVE` companies, hard `openings_count`, `FILLED`/explicit reopen; always manageable), `Applications Pipeline` (blocked fail-closed under `M6-PO-08-A` until legally approved adult-eligibility verification establishes under `GOV-024`, displaying clear legal-gate notice without `DOB`/checkbox verification; narrow read-only `GET /api/v1/industryops/students/` `9`-field selector), `Internships` (explicit post-selection `OFFERED → IN_PROGRESS → COMPLETED \| DROPPED`, PDF-only cert upload/download & `converted_to_full_time` PPO toggle; non-selector tabs show `student_profile_id` UUID only) | **`industryops.internships.manage` ONLY** (`M6-PO-08-B`; hidden from `.companies.view` & `OWNED_ONLY`) |
| **Sponsored Projects, Visits, Sessions & Outcomes** | Industry Officers, Faculty, Coordinators | Dedicated pages (`/industryops/sponsored-projects`, `/visits`, `/expert-sessions`, `/outcomes`); Sponsored Project drawer supports XOR of linking existing scoped project OR creating unapproved `DRAFT`/`PROPOSED` ResearchOps project (`INNOVATION` `DRAFT`-only per `GOV-004`, integer INR -> paise, `Idempotency-Key`); Outcomes drawer links existing `ResearchProject` / `Publication` / `Patent` | `industryops.sponsored_projects.manage`, `.visits.manage`, `.outcomes.manage` |

### 4.4 Shared Organization, Reports, Billing & Platform Pages
- **Organization (`/organization/...`):** `profile`, `campuses` (simplified/hidden when `max_campuses == 1`), `departments`, `members` (staff seat meter vs `max_staff_users`), `roles` (custom role builder & override modal), `audit-logs`, `exports`.
- **Reports & Analytics (`/reports`):** Unified cross-module executive dashboard + parameterized CSV/PDF report generator (`data_exports`).
- **Billing (`/billing`):** All-in-one subscription summary (showing all 3 modules active), quota meters, annual invoices list, bank-transfer UTR submission modal.
- **Notifications (`/notifications`):** Full paginated inbox + category preference settings.

---

## 5. Shared UX Patterns & Destructive Action Safeguards

- **Data Tables:** Sticky header, column sort, debounced search (`300ms`), multi-facet filter chips, server pagination (`25`/`50`/`100`), CSV export button, responsive card fallback on `<768px`, and skeleton rows during fetch.
- **Forms & Validation:** Inline field validation on blur/submit; server `field_errors` mapped automatically onto form inputs; disabled submit button during flight to avoid double-POST; `Idempotency-Key` attached per form session.
- **Drawers vs. Modals:** Use side **Drawers** (`Sheet`) for quick creation/inspection without losing table context (assign technician, log stock issue, add interaction); use centered **Modals** (`Dialog`) for focused alerts and confirmations.
- **Destructive & Irreversible Action Confirmation:**
  - Actions like `Decommission / Dispose Asset`, `Suspend/Revoke Membership`, `Approve Stock Adjustment`, `Terminate MoU`, or `Delete History-Free Draft` require an explicit confirmation modal summarizing the downstream impact (e.g., *"Asset will become unbookable; repair/calibration history remains preserved"*), optionally requiring a typed reason recorded permanently in `audit_logs` / `*_status_history`.
- **Standard Empty / Loading / Error States:** Every page defines explicit skeleton loading state, permission-aware empty state with a single clear CTA, and recoverable error state showing `request_id` for support.
