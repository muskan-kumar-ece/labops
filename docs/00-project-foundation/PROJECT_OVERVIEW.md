# LabOps — Project Overview

**Document Status:** Active (Wave 1 — Foundation)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)  
**Architecture Decisions:** [ARCHITECTURE_DECISIONS.md](./ARCHITECTURE_DECISIONS.md)  
**Documentation Registry:** [DOCUMENTATION_INDEX.md](./DOCUMENTATION_INDEX.md)

---

## 1. Product Identity

- **Product Name:** LabOps *(working brand, pending trademark and domain clearance)*
- **Category:** Institutional Operations & Innovation Platform
- **Delivery Model:** Multi-tenant B2B SaaS
- **Positioning:** **LabOps — Institutional Operations & Innovation Platform**
- **Tagline:** *Every Lab. Every Project. Every Partnership.*

LabOps is **one unified institutional SaaS platform**, not three separate tools. Colleges and universities operate laboratories, research initiatives, and industry partnerships within one connected tenant workspace, identity model, database, notification system, and annual subscription.

---

## 2. Product Vision

Become a trusted digital operations platform for Indian higher-education institutions, enabling them to replace fragmented spreadsheets, paper registers, and disconnected departmental silos with unified operational visibility, equipment accountability, research tracking, and industry collaboration management.

---

## 3. Target Market

**Geography:** India-wide (initial founder-led pilot focus with nationwide digital presence).

**Target Institutions:**
1. Engineering colleges
2. Polytechnic institutions
3. Science colleges
4. Private universities
5. Deemed universities
6. Multi-campus universities
7. Research-oriented institutions

---

## 4. Customer Personas & Institutional Roles

| Stakeholder | Institutional Role | Primary Goals in LabOps |
|---|---|---|
| **Principal / Director / Vice Chancellor** | Executive Leadership | Cross-module institutional visibility, utilization, research output, industry partnerships, accountability |
| **Registrar / University Admin** | Governance & Operations | Multi-campus oversight, departments, user/role governance, audit logs, compliance exports |
| **Department Head (HOD)** | Departmental Owner | Department laboratories, asset upkeep, student/faculty project approvals, department analytics |
| **Lab In-charge & Lab Technician** | Lab Operations | Asset registry, QR tagging, maintenance triage & resolution, calibration compliance, consumable stock |
| **Faculty / Research Coordinator / Research Director** | Research & Innovation | Faculty profiles, research & student project guides, milestones, funding utilization, publications & patents |
| **Industry Relations / Placement Officer** | Industry Partnerships | Company directory, MoUs & renewals, internship pipelines, industrial visits, expert sessions, sponsored projects |
| **Finance / Procurement** | Commercial & Purchasing | Annual subscription invoices, bank-transfer onboarding, repair/purchase expense visibility |
| **Auditor / Read-Only Reviewer** | Oversight | Read-only inspection of asset history, calibration logs, funding transactions, and audit trails |

*(Configurable RBAC supports 15 initial predefined roles plus tenant-defined custom roles with granular permission overrides; see [ADR-003](./ARCHITECTURE_DECISIONS.md#adr-003--student-accounts-and-subscription-limits) regarding staff vs. student participant records in MVP.)*

---

## 5. Three-Module Unified Architecture

| Module | Core Purpose | MVP Capabilities |
|---|---|---|
| **LabOps** | Laboratory & Physical Asset Operations | Laboratory registry, campus/department hierarchy, equipment/asset registry & categories, server-generated QR identification, asset assignments & transfers, maintenance requests & repair expenses, calibration tracking & due reminders, consumable inventory & immutable stock ledger, suppliers & purchase records, lab/asset bookings, CSV/Excel bulk asset import *(proposed in ADR-012)*, dashboards |
| **ResearchOps** | Research, Student Projects & Innovation | Faculty research profiles, unified research/student/innovation project tracking, team & guide allocation, milestones & deadlines, project documents, funding & budget expenditure records, publication metadata, patent/IP recordkeeping, prototype records, research dashboards |
| **IndustryOps** | Industry Relationships & Collaborations | Company directory, contacts, interaction history, MoU registry & expiry alerts, internship opportunities/applications/student tracking, faculty industrial visits, industry-sponsored projects, expert sessions, collaboration outcomes, industry dashboards |

All three modules run atop **Shared Core Services**: Tenant & Organization Hierarchy, Authentication & RBAC, Subscriptions & Invoicing, Private Document Storage, Transactional Outbox & Notifications, Audit Logs, and Cross-Module Analytics.

---

## 6. Commercial Model & Subscription Principles

### Core Rule
**Every paid LabOps subscription includes all three modules (`LabOps` + `ResearchOps` + `IndustryOps`).**  
Customers cannot buy individual modules separately; pricing scales strictly by institutional size and resource limits.

### Initial Commercial Tiers *(Proposed Commercial Hypotheses — [PRD Sec 7.2–7.3](../labops-master-prd-architecture.md#L422-L457))*

| Plan | Proposed Annual Price | Campuses | Labs | Equipment Assets | Licensed Staff Users | Research Projects | Company Records | Storage |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Campus** | ₹19,999 | 1 | 5 | 250 | 25 | 50 | 50 | 5 GB |
| **Professional** | ₹39,999 | 1 | 20 | 1,000 | 75 | 200 | 200 | 20 GB |
| **Institution Plus** | ₹69,999 | 3 | 50 | 5,000 | 200 | 1,000 | 1,000 | 100 GB |
| **University** | Custom | Custom | Custom | Custom | Custom | Custom | Custom | Custom |

### Billing & Lifecycle Mechanics
- **Annual billing** via **institutional invoices and manual bank transfers** verified by Platform Administrators initially (online gateway such as Razorpay deferred until commercially justified).
- **All-in-one enforcement:** Server-side entitlement checks enforce scale limits (`max_campuses`, `max_labs`, `max_assets`, `max_staff_users`, etc.) while keeping all three modules enabled.
- **Commercial safeguards ([ADR-012](./ARCHITECTURE_DECISIONS.md#adr-012--commercial-rules-and-mvp-import-scope)):** Configurable GST invoicing, proposed 15-day renewal grace period, read-only + export-enabled mode after grace expiry (never automatic data deletion on expiry).

---

## 7. Technology Stack

| Layer | Locked Choice |
|---|---|
| **Frontend** | Next.js (App Router), React, TypeScript, Tailwind CSS, shadcn/ui, Recharts; responsive web & PWA first |
| **Backend** | Python, Django, Django REST Framework (modular monolith) |
| **Database** | PostgreSQL (shared database with `tenant_id` + transaction-local Row-Level Security) |
| **Async & Cache** | Celery workers/beat + Redis |
| **Object Storage** | S3-compatible private storage with signed URLs |
| **API Docs** | `drf-spectacular` (OpenAPI 3) under `/api/v1/` |
| **QR Codes** | Server-generated opaque QR identifiers resolving via authenticated routes |
| **Observability & CI/CD** | Sentry, structured logs, GitHub Actions, managed cloud (India region preferred) |

---

## 8. High-Level Architecture & Multi-Tenancy

### Multi-Tenant Model
- **Tenant Boundary:** Each independently governed college or centrally governed university is one `Tenant`.
- **University vs. Affiliated Colleges ([ADR-007](./ARCHITECTURE_DECISIONS.md#adr-007--institution-relationships)):** Centrally governed multi-campus universities run as one tenant with multiple `Campuses`; independently governed affiliated colleges operate as separate isolated tenants (optional `institution_relationships` stores metadata only in MVP).
- **Hierarchy ([ADR-006](./ARCHITECTURE_DECISIONS.md#adr-006--campus-and-department-hierarchy)):** `Tenant → Campus → Department → Laboratory → Asset`, enforced by composite foreign keys and single-campus auto-provisioning.
- **Defense-in-Depth Isolation ([ADR-005](./ARCHITECTURE_DECISIONS.md#adr-005--platform-super-admin-and-postgresql-rls)):**
  1. Server-signed tenant context (never trusting client headers).
  2. Django middleware + tenant-scoped queryset/service layer.
  3. PostgreSQL Row-Level Security (`FORCE ROW LEVEL SECURITY`) with transaction-local `app.current_tenant_id` under a non-`BYPASSRLS` database role.

### System Architecture Diagram

```mermaid
flowchart TB
    User["Institution Users (Desktop & Mobile PWA)"] --> Web["Next.js Web App / BFF\n(TypeScript, Tailwind, shadcn/ui, Recharts)"]
    Admin["Platform Super Admin\n(MFA + Audited Control Plane)"] --> API

    Web -->|"HttpOnly Cookie + CSRF\nHTTPS /api/v1/*"| API["Django REST Framework\nModular Monolith"]

    subgraph Core["Shared Core & Tenancy Layer"]
        Auth["Auth, JWT Rotation & RBAC"]
        Tenant["Tenants, Campuses & Departments"]
        Billing["Subscriptions, Invoices & Entitlements"]
        Docs["Documents, Audit Logs & Outbox"]
    end

    subgraph Modules["Integrated Operational Modules"]
        Lab["LabOps\nLabs, Assets, QR, Maintenance,\nCalibration, Inventory, Bookings"]
        Res["ResearchOps\nProfiles, Projects, Milestones,\nFunding, Publications, Patents"]
        Ind["IndustryOps\nCompanies, MoUs, Internships,\nVisits, Sponsored Projects, Outcomes"]
    end

    subgraph SharedOut["Cross-Cutting Services"]
        Analytics["Analytics & Reports"]
        Integrations["Cross-Module Service Contracts"]
    end

    API --> Core
    Core --> Lab
    Core --> Res
    Core --> Ind
    Lab <--> Integrations
    Res <--> Integrations
    Ind <--> Integrations
    Lab --> Analytics
    Res --> Analytics
    Ind --> Analytics

    Core --> PG[("PostgreSQL\nShared DB + Composite FKs +\nForce RLS + Outbox")]
    API --> S3[("Private S3 Storage\nSigned URLs")]
    PG -->|"Transactional Outbox"| Celery["Celery Workers & Beat\n+ Redis"]
    Celery --> Email["In-App & Email Notifications"]
```

---

## 9. Cross-Module Integration Workflow

LabOps' core differentiator is connecting industry partnerships, research execution, and physical laboratory operations without duplicating records:

```mermaid
sequenceDiagram
    actor IRO as Industry Officer
    actor PI as Faculty / Guide
    actor LabMgr as Lab In-charge
    participant Ind as IndustryOps
    participant Res as ResearchOps
    participant Lab as LabOps
    participant Out as Outbox & Analytics

    IRO->>Ind: 1. Record Company, MoU & Sponsored Collaboration
    Ind->>Res: 2. Create/Link Research Project (explicit FK)
    Ind-->>Out: Emit industryops.sponsored_project.created
    PI->>Res: 3. Assign Faculty Guide, Students & Milestones
    PI->>Lab: 4. Request Lab / Equipment Booking (linked to Research Project)
    Lab-->>Lab: Verify no booking overlap (PostgreSQL EXCLUDE)
    LabMgr->>Lab: 5. Approve Booking & Track Usage / Maintenance
    PI->>Res: 6. Record Completion, Publications & Patents
    IRO->>Ind: 7. Link Collaboration Outcome to Project & MoU
    Ind-->>Out: Update Unified Institutional Dashboard & Audit Trail
```

---

## 10. Security & Privacy Principles

- **Authentication ([ADR-004](./ARCHITECTURE_DECISIONS.md#adr-004--authentication-onboarding-and-tenant-switching)):** Invite-only institutional onboarding, email/password + mandatory TOTP MFA for Platform Super Admins and Institution Owners/Admins in MVP (expandable to all staff post-MVP), short-lived access (15m default, subject to security review) + rotating refresh JWTs (7d default) stored exclusively in `HttpOnly; Secure; SameSite=Lax` cookies with CSRF enforcement.
- **Authorization:** Server-side RBAC (`<module>.<resource>.<action>`) with per-membership permission overrides and campus/department scoping.
- **QR Asset Security:** Physical asset QR codes carry opaque `qr_identifier` tokens resolving only behind authenticated tenant + permission verification—never exposing private docs or public asset details.
- **File Security:** Private object storage accessed solely via short-lived signed URLs after authorization checks; file size, MIME validation, and upload scanning where feasible.
- **Audit & Compliance:** Immutable operational logs (`stock_transactions`, `audit_logs`, `asset_status_history`), encrypted backups with restore drills, and India DPDP-aligned retention/export policies. LabOps stores operational records and does not claim statutory accreditation or certification authority.

---

## 11. MVP Scope vs. Non-Goals

### In Scope (Simultaneous 3-Module Launch)
- Shared multi-tenant SaaS foundation (auth, memberships, campuses, departments, RBAC, audit, file storage, notifications, annual invoice billing).
- **LabOps MVP:** Laboratories, assets + QR codes + CSV/Excel bulk import, maintenance tickets & repair history, calibration tracking, consumable inventory ledger, suppliers/purchases, non-conflicting bookings, dashboard.
- **ResearchOps MVP:** Faculty & student profiles, unified research/student/innovation projects, guide allocation, milestones, funding ledger, publications, patents, prototypes, dashboard.
- **IndustryOps MVP:** Companies, contacts, interactions, MoUs & expiry tracking, internships (officer-managed in MVP), visits, sponsored projects, expert sessions, outcomes, dashboard.
- **Unified Layer:** Cross-module linkages, unified institutional KPIs, CSV/PDF reports.

### Explicit Non-Goals (Initial Release — [PRD Sec 2.4](../labops-master-prd-architecture.md#L73-L86))
1. Complete ERP or Student Information System (SIS)
2. Full Learning Management System (LMS)
3. Payroll or general accounting platform
4. Complete placement management portal / external company portal
5. Laboratory hardware instrument-control software
6. Scientific simulation software
7. Statutory accreditation or calibration certification authority
8. Full research publication repository or journal hosting platform

---

## 12. Implementation Phases & Expansion Roadmap

| Phase | Target Window | Focus | Key Exit Criteria |
|---|---|---|---|
| **Phase 0** | Pre-dev / Wk 1 | Discovery, ADRs, schema/API lock, pilot commitments | 15+ stakeholder interviews, >=3 pilot EOIs, >=2 committed pilots |
| **Phase 1** | Weeks 1–2 | Shared SaaS foundation (Auth, Tenancy, RLS, RBAC, Files, Audit) | Multi-tenant isolation tests pass; campus/dept permissions active |
| **Phase 2** | Weeks 3–5 | **LabOps MVP** (Labs, Assets, QR, Import, Maintenance, Calibration, Inventory, Bookings) | End-to-end lab/asset/maintenance/inventory/booking workflows |
| **Phase 3** | Weeks 6–7 | **ResearchOps MVP** (Profiles, Projects, Guides, Milestones, Funding, Pubs/Patents) | Project lifecycle tracked creation-to-outcome |
| **Phase 4** | Weeks 8–9 | **IndustryOps MVP** (Companies, MoUs, Internships, Visits, Sponsored Projects, Outcomes) | Full industry relationship & collaboration tracking |
| **Phase 5** | Week 10 | Unified integration, outbox notifications, cross-module analytics & exports | Connected Industry → Research → Lab workflows & dashboard |
| **Phase 6** | Week 11 | Billing/invoicing, entitlements, security audit, backups/monitoring | Onboarding, manual billing verification, and security gates pass |
| **Phase 7** | Week 12+ | Production deployment, pilot onboarding, feedback fixes, commercial sales | >=2 active/completed pilots, >=1 paid annual customer |

**Post-Launch Progressive Waves ([PRD Sec 18](../labops-master-prd-architecture.md#L1631-L1687)):** Wave 1 Stabilization → Wave 2 Advanced LabOps (preventive maintenance, procurement, utilization forecasting) → Wave 3 Advanced ResearchOps → Wave 4 Advanced IndustryOps → Wave 5 Institutional Intelligence & benchmarking.

---

## 13. Product Success Metrics

- **Commercial Target:** ₹20,000–₹50,000 monthly-equivalent recurring revenue (~6–13 paying institutions averaging ₹39,999/year) and a clear path to 10+ paying institutions.
- **Pilot Readiness Indicators ([PRD Sec 20](../labops-master-prd-architecture.md#L1780-L1786)):**
  - >=80% of agreed pilot assets successfully imported.
  - >=70% of designated pilot staff users activate accounts.
  - At least one real workflow completed in each of the 3 modules per pilot institution.
  - Zero unresolved critical tenant-isolation or security issues.

---

## 14. Key Documentation Links

| Area | Document | Status |
|---|---|---|
| Primary PRD | [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) | Active |
| Master Index | [DOCUMENTATION_INDEX.md](./DOCUMENTATION_INDEX.md) | Active |
| Architectural Decisions | [ARCHITECTURE_DECISIONS.md](./ARCHITECTURE_DECISIONS.md) | Active (Wave 1/2) |
| Architecture & Tenancy | [SYSTEM_ARCHITECTURE.md](../01-architecture/SYSTEM_ARCHITECTURE.md), [MULTI_TENANCY_SPECIFICATION.md](../01-architecture/MULTI_TENANCY_SPECIFICATION.md), [MODULE_DEPENDENCIES.md](../01-architecture/MODULE_DEPENDENCIES.md), [INTEGRATION_ARCHITECTURE.md](../01-architecture/INTEGRATION_ARCHITECTURE.md) | Active (Wave 2) |
| Database & Security | [DATABASE_DESIGN.md](../02-database/DATABASE_DESIGN.md), [ER_DIAGRAM.md](../02-database/ER_DIAGRAM.md), [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md), [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md), [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md), [SECURITY_SPECIFICATION.md](../03-security/SECURITY_SPECIFICATION.md), [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md) | Active (Wave 3) |
| Modules, APIs, Frontend & Analytics | [LABOPS_SPECIFICATION.md](../04-modules/LABOPS_SPECIFICATION.md), [RESEARCHOPS_SPECIFICATION.md](../04-modules/RESEARCHOPS_SPECIFICATION.md), [INDUSTRYOPS_SPECIFICATION.md](../04-modules/INDUSTRYOPS_SPECIFICATION.md), [BUSINESS_LOGIC_SPECIFICATION.md](../06-business/BUSINESS_LOGIC_SPECIFICATION.md), [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md), [NOTIFICATION_SPECIFICATION.md](../06-business/NOTIFICATION_SPECIFICATION.md), [API_SPECIFICATION.md](../05-api/API_SPECIFICATION.md), [UI_UX_SPECIFICATION.md](../07-frontend/UI_UX_SPECIFICATION.md), [DESIGN_SYSTEM.md](../07-frontend/DESIGN_SYSTEM.md), [FRONTEND_ARCHITECTURE.md](../07-frontend/FRONTEND_ARCHITECTURE.md), [ANALYTICS_REPORTING_SPECIFICATION.md](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md) | Active (Waves 4–5) |
| QA, Testing & Performance | [TESTING_STRATEGY.md](../09-quality/TESTING_STRATEGY.md), [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md), [PERFORMANCE_REQUIREMENTS.md](../09-quality/PERFORMANCE_REQUIREMENTS.md) | Active (Wave 6) |
| Deployment, Env & Backup/DR | [DEPLOYMENT_ARCHITECTURE.md](../10-deployment/DEPLOYMENT_ARCHITECTURE.md), [ENVIRONMENT_CONFIGURATION.md](../10-deployment/ENVIRONMENT_CONFIGURATION.md), [BACKUP_DISASTER_RECOVERY.md](../10-deployment/BACKUP_DISASTER_RECOVERY.md) | Active (Wave 6) |
| Project Management & Governance | [IMPLEMENTATION_ROADMAP.md](../11-project-management/IMPLEMENTATION_ROADMAP.md), [EPICS_USER_STORIES.md](../11-project-management/EPICS_USER_STORIES.md), [SPRINT_PLAN.md](../11-project-management/SPRINT_PLAN.md), [DEVELOPMENT_GUIDELINES.md](../11-project-management/DEVELOPMENT_GUIDELINES.md), [CODING_STANDARDS.md](../11-project-management/CODING_STANDARDS.md), [RELEASE_MANAGEMENT.md](../11-project-management/RELEASE_MANAGEMENT.md), [PILOT_ROLLOUT_PLAN.md](../11-project-management/PILOT_ROLLOUT_PLAN.md), [PRODUCTION_READINESS_CHECKLIST.md](../11-project-management/PRODUCTION_READINESS_CHECKLIST.md), [DOCUMENTATION_FINAL_AUDIT.md](../11-project-management/DOCUMENTATION_FINAL_AUDIT.md) | Active (Wave 7) |
