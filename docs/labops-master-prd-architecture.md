# LabOps — Master Product Requirements & Technical Architecture

**Product:** LabOps  
**Product category:** Institutional Operations & Innovation Platform  
**Product model:** Multi-tenant B2B SaaS  
**Target market:** Colleges, universities and higher-education institutions across India  
**Commercial model:** Mandatory all-in-one annual subscription  
**Modules:** LabOps + ResearchOps + IndustryOps  
**Launch strategy:** Simultaneous MVP launch across all three modules, followed by progressive expansion  
**Initial development target:** 12 weeks  
**Document status:** Integrated Master PRD, Architecture & Implementation Specification  
**Working brand:** LabOps (subject to trademark and domain clearance)

---

# 1. Executive Summary

LabOps is a unified institutional operations and innovation management platform designed for colleges and universities.

Higher-education institutions manage laboratories, equipment, maintenance, research projects, faculty activities, student innovation, industry relationships, internships and institutional reporting through disconnected tools, spreadsheets, paper records and manual processes.

LabOps brings these workflows together in one secure platform.

The product consists of three integrated modules:

1. **LabOps:** Laboratory, equipment, maintenance, inventory, calibration and booking management.
2. **ResearchOps:** Research projects, faculty research, student projects, funding, publications, patents and innovation management.
3. **IndustryOps:** Company relationships, MoUs, internships, industry-sponsored projects, industrial visits and institutional collaboration.

All three modules share a common institutional workspace, identity system, permissions, database foundation, notification engine, reporting system and subscription.

## Product positioning

**LabOps — Institutional Operations & Innovation Platform**

**Tagline:** Every Lab. Every Project. Every Partnership.

## Core value proposition

LabOps helps institutions manage their operational resources, research activities and industry partnerships through one connected system.

Rather than selling three disconnected products, LabOps sells one institutional platform with three integrated capabilities.

---

# 2. Product Vision and Objectives

## 2.1 Vision

Become a trusted digital operations platform for Indian higher-education institutions, helping them improve resource utilization, research visibility, institutional collaboration and operational accountability.

## 2.2 Business objectives

- Build a recurring annual subscription SaaS business.
- Acquire individual colleges and universities.
- Target ₹20,000–₹50,000 monthly-equivalent recurring revenue initially.
- Establish a repeatable institutional onboarding and sales process.
- Create a product that can expand from individual colleges to multi-campus universities.
- Build a defensible product through integrated institutional workflows and accumulated operational data.

## 2.3 Product objectives

| Area | Objective |
|---|---|
| Laboratory operations | Centralize equipment, maintenance and inventory records |
| Research management | Track research projects and institutional research outcomes |
| Industry collaboration | Centralize company relationships and collaboration activities |
| Institutional visibility | Provide management with unified dashboards |
| Accountability | Maintain ownership, approvals, activity history and audit trails |
| Efficiency | Reduce manual records, spreadsheet duplication and reporting effort |
| Scalability | Support multiple institutions and university campuses |

## 2.4 Non-goals for the initial release

The first release will not attempt to become:

- A complete ERP or student information system.
- A full learning management system.
- A payroll or accounting platform.
- A complete placement management system.
- A laboratory instrument-control system.
- A scientific simulation platform.
- A statutory accreditation or calibration certification authority.
- A full research publication repository or journal platform.

These may be considered through future integrations or product expansion.

---

# 3. Target Customers and Users

## 3.1 Primary customers

1. Engineering colleges.
2. Polytechnic institutions.
3. Science colleges.
4. Private universities.
5. Deemed universities.
6. Multi-campus universities.
7. Research-oriented institutions.

## 3.2 Buying stakeholders

| Stakeholder | Primary interest |
|---|---|
| Principal / Director | Institutional visibility and accountability |
| Registrar | Institutional administration |
| HOD | Department-level management |
| Lab In-charge | Equipment, maintenance and inventory |
| Lab Technician | Operational records and maintenance |
| Faculty | Research projects and student supervision |
| Research Director | Research performance and funding |
| Placement / Industry Officer | Industry partnerships and internships |
| University Administrator | Multi-campus reporting and governance |
| Finance / Procurement | Subscription and purchasing approval |

## 3.3 User roles

The system should support configurable permissions rather than relying only on fixed roles.

Initial predefined roles:

- Platform Super Admin
- Institution Owner
- Institution Administrator
- University Administrator
- Campus Administrator
- Department Head
- Laboratory In-charge
- Lab Technician
- Faculty Member
- Research Coordinator
- Research Director
- Industry Relations Officer
- Placement Officer
- Student
- Auditor / Read-only User

Institutions must be able to create custom roles and assign granular permissions.

---

# 4. Unified Product Structure

## 4.1 One platform, three modules

The modules are functionally distinct but share common infrastructure.

### Module A — LabOps

**Purpose:** Manage laboratory operations and institutional physical resources.

MVP capabilities:

1. Laboratory registry.
2. Campus and department association.
3. Equipment and asset registry.
4. Equipment categorization.
5. QR-based asset identification.
6. Asset assignment and location tracking.
7. Asset documents and attachments.
8. Maintenance requests.
9. Maintenance assignment and status tracking.
10. Repair history and expenses.
11. Calibration records and due dates.
12. Consumable inventory.
13. Stock movement records.
14. Supplier management.
15. Equipment and laboratory booking.
16. Basic reports and dashboards.

Core workflows:

**Equipment registration**

Register equipment → assign department and laboratory → generate QR code → attach documents → activate asset record.

**Maintenance**

User reports fault → lab in-charge reviews → technician assigned → repair recorded → issue closed → asset history updated.

**Calibration**

Register calibration event → set next due date → receive due-date notification → record completed calibration and certificate.

**Inventory**

Create consumable → record opening stock → record receipts and usage → calculate available stock → notify when below minimum threshold.

### Module B — ResearchOps

**Purpose:** Manage institutional research, student projects and innovation activities.

MVP capabilities:

1. Faculty research profiles.
2. Research project registry.
3. Student project registration.
4. Project team management.
5. Faculty guide allocation.
6. Project status tracking.
7. Milestone and deadline management.
8. Project documents.
9. Funding and budget records.
10. Publication records.
11. Patent and intellectual property records.
12. Innovation and prototype records.
13. Research activity dashboard.
14. Basic research reports.

Core workflows:

**Student project**

Student or faculty creates project → department reviews → guide assigned → milestones created → progress updated → project completed → outcome recorded.

**Research funding**

Research project registered → funding source recorded → budget allocated → expenditure recorded → funding status reported.

**Publication and patent**

Faculty or authorized coordinator adds publication or patent → institution verifies record → research dashboard updates.

MVP note: Publication and patent tracking is an institutional recordkeeping feature, not a replacement for external indexing or patent filing systems.

### Module C — IndustryOps

**Purpose:** Manage institutional relationships with companies and industry partners.

MVP capabilities:

1. Company database.
2. Company contacts.
3. Company interaction history.
4. MoU registry.
5. MoU expiry tracking.
6. Internship opportunity records.
7. Internship applications.
8. Student internship tracking.
9. Faculty industrial visit records.
10. Industry-sponsored projects.
11. Industry expert sessions.
12. Collaboration outcome records.
13. Industry engagement dashboard.
14. Basic reports.

Core workflows:

**Industry partnership**

Company registered → contacts recorded → interactions logged → MoU created → validity tracked → collaboration activities recorded.

**Internship**

Company creates opportunity → institution records opportunity → student applies → officer tracks application → internship status and outcome recorded.

**Sponsored project**

Company collaboration initiated → project registered → faculty and student team assigned → ResearchOps tracks project → LabOps tracks laboratory resources used.

---

# 5. Cross-Module Integration

Integration is the central product differentiator.

The three modules must not operate as isolated applications.

## 5.1 Example integrated workflow

A manufacturing company sponsors an IoT development project at an engineering college.

1. IndustryOps records the company and its MoU.
2. IndustryOps creates the sponsored collaboration.
3. ResearchOps registers the research project.
4. ResearchOps assigns faculty and students.
5. ResearchOps creates project milestones.
6. LabOps provides laboratory access and equipment booking.
7. LabOps records equipment usage and maintenance.
8. ResearchOps records project completion and outcomes.
9. IndustryOps records the collaboration result.
10. The institutional dashboard displays the completed project and its connected outcomes.

## 5.2 Integration requirements

| Source | Destination | Integration |
|---|---|---|
| IndustryOps | ResearchOps | Sponsored projects can create research projects |
| ResearchOps | LabOps | Projects can request laboratory resources |
| LabOps | ResearchOps | Equipment usage can be associated with projects |
| ResearchOps | IndustryOps | Project outcomes can be linked to industry collaborations |
| All modules | Dashboard | Shared analytics and institutional reporting |
| All modules | Notifications | Shared reminders and activity notifications |
| All modules | Audit | Shared activity history |

## 5.3 Integration principles

- Use shared entity identifiers.
- Do not duplicate company, project, department or user records unnecessarily.
- Use explicit foreign-key relationships.
- Maintain module-level permissions.
- Ensure every relationship is tenant-scoped.
- Avoid synchronous cross-module coupling where asynchronous events are more appropriate.
- Keep each module independently extensible.

---

# 6. Product Navigation and User Experience

## 6.1 Main navigation

**Dashboard**

- Institutional overview
- Recent activities
- Pending approvals
- Upcoming deadlines
- Alerts
- Module summaries

**Organization**

- Institution profile
- Campuses
- Departments
- Users
- Roles and permissions

**LabOps**

- Laboratories
- Equipment
- Maintenance
- Calibration
- Inventory
- Suppliers
- Bookings
- Reports

**ResearchOps**

- Research projects
- Student projects
- Faculty research
- Milestones
- Funding
- Publications
- Patents
- Innovation

**IndustryOps**

- Companies
- Contacts
- MoUs
- Internships
- Sponsored projects
- Industrial visits
- Expert sessions
- Collaboration outcomes

**Reports & Analytics**

- Institutional overview
- Laboratory utilization
- Equipment status
- Maintenance statistics
- Research performance
- Project progress
- Industry engagement
- Internship outcomes

**Administration**

- Subscription
- Billing and invoices
- Notifications
- Audit logs
- Institution settings
- Data exports
- Security settings

## 6.2 UX principles

- Responsive desktop-first administration interface.
- Mobile-friendly operational workflows.
- PWA support for convenient mobile access.
- Consistent navigation and reusable components.
- Search, filters, pagination and export on data-heavy pages.
- Clear status indicators.
- Accessible forms and validation.
- Contextual actions instead of overwhelming screens.
- Role-based dashboard layouts.

## 6.3 QR workflow

Each equipment record receives a unique QR identifier.

Scanning the QR code should:

1. Open the authenticated asset page.
2. Verify the user's tenant membership.
3. Check permission to view the asset.
4. Display permitted equipment information.
5. Allow authorized users to submit maintenance requests.

QR codes must not expose private equipment documents or unrestricted asset data through a public URL.

---

# 7. Commercial Model and Pricing

## 7.1 Subscription principle

**Every paid LabOps subscription includes all three modules.**

Customers cannot purchase LabOps, ResearchOps or IndustryOps separately.

The price varies according to institutional scale, resource limits and administrative requirements—not module selection.

## 7.2 Proposed annual pricing

These are initial commercial hypotheses to validate through institutional interviews and pilot sales.

| Plan | Annual price | Intended customer |
|---|---:|---|
| Campus | ₹19,999 | Small college or single-campus institution |
| Professional | ₹39,999 | Growing college with multiple departments |
| Institution Plus | ₹69,999 | Larger college or institution |
| University | Custom | Multi-campus universities |

All plans include:

- LabOps
- ResearchOps
- IndustryOps
- Shared dashboard
- Role-based access
- Standard reports
- Institutional data export
- Support and product updates

## 7.3 Proposed plan limits

| Capability | Campus | Professional | Institution Plus |
|---|---:|---:|---:|
| Campuses | 1 | 1 | 3 |
| Laboratories | 5 | 20 | 50 |
| Equipment assets | 250 | 1,000 | 5,000 |
| Users | 25 | 75 | 200 |
| Research projects | 50 | 200 | 1,000 |
| Company records | 50 | 200 | 1,000 |
| Document storage | 5 GB | 20 GB | 100 GB |
| All three modules | Included | Included | Included |

These limits are proposed defaults, not permanent technical constraints. Final limits should reflect infrastructure costs and customer research.

University pricing should be based on:

- Number of campuses.
- Total users.
- Number of laboratories and equipment assets.
- Storage and reporting requirements.
- Centralized governance.
- Support and onboarding requirements.
- Integration requirements.

## 7.4 Subscription rules

- Annual billing.
- One subscription per purchasing institution or university tenant.
- All modules enabled for the subscription period.
- No separate module entitlements for standard commercial plans.
- Higher plans provide increased limits and administration capabilities.
- Manual institutional bank transfer and invoice-based collection initially.
- Payment status updated by authorized platform administrators.
- Subscription expiry and renewal reminders.
- Grace-period policy before service restrictions.
- Institution data export and retention policy on termination.

## 7.5 Revenue target

| Paying institutions | Average annual subscription | Annual revenue | Monthly equivalent |
|---:|---:|---:|---:|
| 5 | ₹39,999 | ₹1,99,995 | ₹16,666 |
| 10 | ₹39,999 | ₹3,99,990 | ₹33,333 |
| 10 | ₹69,999 | ₹6,99,990 | ₹58,333 |
| 20 | ₹39,999 | ₹7,99,980 | ₹66,665 |

Monthly equivalent is annual revenue divided by 12; it is not monthly cash collection.

The initial target of ₹20,000–₹50,000 monthly equivalent therefore requires approximately 6–13 institutions at an average annual subscription of ₹39,999.

---

# 8. Technical Architecture

## 8.1 Architecture decision

Use a **modular monolith with a shared multi-tenant database**.

Do not begin with microservices.

The product has three modules, but all share authentication, organization management, permissions, subscriptions, notifications, files and reporting. A modular monolith reduces operational complexity and speeds up the initial release.

## 8.2 Technology stack

| Layer | Technology |
|---|---|
| Frontend | Next.js, React, TypeScript |
| UI | Tailwind CSS, shadcn/ui |
| Backend | Django, Django REST Framework |
| Database | PostgreSQL |
| Background processing | Celery |
| Task broker / cache | Redis |
| File storage | S3-compatible object storage |
| API documentation | drf-spectacular / OpenAPI |
| Authentication | Django-based authentication with secure JWT lifecycle |
| Charts | Recharts |
| QR generation | Server-generated QR codes |
| Deployment | Managed cloud infrastructure |
| Monitoring | Sentry and structured application logs |
| CI/CD | GitHub Actions |
| Mobile strategy | Responsive web and PWA first |

## 8.3 High-level architecture

```text
                  LABOPS SAAS PLATFORM
                           |
             Next.js Web Application / PWA
                           |
                     API Gateway
                           |
                 Django REST Framework
                           |
              Authentication & Tenant Scope
                           |
        +------------------+------------------+
        |                  |                  |
      LabOps            ResearchOps        IndustryOps
        |                  |                  |
        +------------------+------------------+
                           |
                    Shared Services
                           |
       +-------------------+-------------------+
       |                   |                   |
  Organization          Permissions         Billing
       |                   |                   |
  Notifications          Audit             Analytics
       |                   |                   |
       +-------------------+-------------------+
                           |
                     PostgreSQL
                           |
              Redis / Celery Workers
                           |
                 Object File Storage
```

## 8.4 Backend modular structure

Suggested Django application layout:

```text
backend/
  config/
    settings/
    urls.py
    celery.py

  apps/
    accounts/
    organizations/
    campuses/
    departments/
    permissions/
    subscriptions/
    billing/
    notifications/
    documents/
    audit/

    labops/
      laboratories/
      assets/
      maintenance/
      calibration/
      inventory/
      suppliers/
      bookings/

    researchops/
      projects/
      funding/
      publications/
      patents/
      innovation/

    industryops/
      companies/
      contacts/
      mous/
      internships/
      sponsored_projects/
      visits/
      engagements/

    analytics/
    reports/
    integrations/
```

Use explicit domain boundaries and shared service contracts. Avoid circular imports between modules.

## 8.5 Frontend structure

```text
frontend/
  app/
    (auth)/
      login/
      forgot-password/

    (platform)/
      dashboard/

      organization/
        profile/
        campuses/
        departments/
        users/
        roles/

      labops/
        laboratories/
        equipment/
        maintenance/
        calibration/
        inventory/
        suppliers/
        bookings/

      researchops/
        projects/
        faculty/
        milestones/
        funding/
        publications/
        patents/
        innovation/

      industryops/
        companies/
        mous/
        internships/
        sponsored-projects/
        visits/
        engagements/

      reports/
      billing/
      settings/

  components/
    ui/
    layout/
    forms/
    tables/
    charts/
    shared/

  features/
    auth/
    organization/
    labops/
    researchops/
    industryops/
    analytics/
    billing/

  lib/
    api/
    auth/
    permissions/
    validation/
```

---

# 9. Multi-Tenant Architecture

## 9.1 Tenant model

Each independently governed institution is a tenant.

A university may operate multiple campuses under one tenant if it purchases and governs the platform centrally.

An affiliated college should not automatically become part of a university tenant. Its legal and administrative relationship must be represented separately unless it is explicitly onboarded under the university's subscription and governance.

## 9.2 Tenant hierarchy

```text
Platform
   |
   +-- Institution Tenant A
   |      |
   |      +-- Campus 1
   |      |      +-- Department
   |      |      +-- Laboratories
   |      |
   |      +-- Campus 2
   |             +-- Department
   |             +-- Laboratories
   |
   +-- Institution Tenant B
          |
          +-- Campus 1
                 +-- Departments
```

## 9.3 Isolation design

- Shared PostgreSQL database.
- Tenant ID on every tenant-owned business record.
- Tenant-scoped querysets in Django.
- Membership validation for every tenant operation.
- PostgreSQL Row-Level Security as defense in depth.
- Transaction-local tenant context for RLS.
- No trust in tenant IDs supplied by the frontend.
- Tenant-aware foreign-key validation.
- Automated cross-tenant isolation tests.

## 9.4 University support

University administrators may have access to multiple campuses under their tenant.

Campus administrators are restricted to their assigned campuses unless explicitly granted broader access.

Department-level users must be restricted to their assigned departments and permitted records.

---

# 10. Database Architecture and Schema

## 10.1 Database design principles

- PostgreSQL as the authoritative transactional database.
- UUID primary keys for public-facing identifiers.
- Tenant-scoped records.
- Explicit foreign keys.
- Tenant-aware unique constraints.
- Indexed tenant and commonly filtered fields.
- Timezone-aware timestamps.
- Monetary values stored as integer paise.
- Decimal fields for quantities where fractional values are needed.
- Immutable inventory transaction history.
- Audit records for important changes.
- Object storage for files.
- Controlled schema migrations.
- Soft deletion only where appropriate; preserve important operational history.

## 10.2 Shared core tables

| Table | Purpose |
|---|---|
| tenants | Institution or university account |
| users | Authentication identities |
| memberships | User-to-tenant relationships |
| roles | Configurable roles |
| permissions | Granular platform permissions |
| role_permissions | Role permission mapping |
| membership_roles | Assigned roles |
| membership_permissions | Direct permission overrides |
| campuses | Institution campuses |
| departments | Departments and organizational units |
| institution_relationships | Explicit relationships between institutions |
| subscriptions | Active institutional subscriptions |
| subscription_plans | Commercial plan definitions |
| subscription_entitlements | Limits and enabled capabilities |
| billing_invoices | Annual subscription invoices |
| payment_transactions | Recorded payments |
| webhook_events | Idempotent payment or integration events |
| notifications | System notifications |
| notification_preferences | User notification preferences |
| audit_logs | Important activity history |
| file_records | Metadata for stored documents |
| data_exports | Export job history |
| support_tickets | Support requests |

## 10.3 LabOps tables

| Table | Purpose |
|---|---|
| laboratories | Laboratory registry |
| laboratory_types | Laboratory categories |
| asset_categories | Equipment categories |
| assets | Equipment and asset records |
| asset_documents | Asset-related documents |
| asset_transfers | Asset movement history |
| asset_status_history | Asset status changes |
| maintenance_tickets | Maintenance requests |
| maintenance_assignments | Technician assignments |
| maintenance_records | Repair and service history |
| maintenance_attachments | Maintenance evidence |
| calibration_records | Calibration history |
| calibration_providers | Calibration provider details |
| inventory_categories | Consumable categories |
| consumables | Consumable master records |
| inventory_locations | Stock locations |
| stock_transactions | Immutable stock movement records |
| stock_adjustments | Approved stock corrections |
| suppliers | Vendor information |
| purchase_records | Purchase history |
| bookings | Equipment and lab reservations |
| booking_approvals | Booking approval history |

## 10.4 ResearchOps tables

| Table | Purpose |
|---|---|
| research_projects | Research project master |
| research_project_members | Faculty and student participation |
| project_guides | Guide assignments |
| project_milestones | Milestones and deadlines |
| project_status_history | Project status history |
| research_funding | Funding sources and allocations |
| funding_transactions | Budget and expenditure records |
| publications | Publication metadata |
| publication_authors | Publication authors |
| patents | Patent and IP records |
| innovation_projects | Innovation and incubation records |
| prototype_records | Prototype development records |
| research_documents | Research attachments |

## 10.5 IndustryOps tables

| Table | Purpose |
|---|---|
| companies | Company master |
| company_contacts | Company contact records |
| company_interactions | Communication and interaction history |
| mou_agreements | MoU records |
| mou_status_history | MoU status history |
| internship_opportunities | Internship opportunities |
| internship_applications | Student applications |
| student_internships | Internship participation |
| faculty_industry_visits | Industrial visit records |
| sponsored_projects | Industry-sponsored collaborations |
| expert_sessions | Expert lectures and sessions |
| collaboration_outcomes | Collaboration results and outcomes |
| industry_documents | MoUs and related attachments |

## 10.6 Important relationship model

```text
TENANT
  |
  +-- CAMPUSES
  |     |
  |     +-- DEPARTMENTS
  |            |
  |            +-- LABORATORIES
  |            |      |
  |            |      +-- ASSETS
  |            |
  |            +-- RESEARCH PROJECTS
  |            |      |
  |            |      +-- MEMBERS
  |            |      +-- MILESTONES
  |            |      +-- FUNDING
  |            |      +-- PUBLICATIONS
  |            |      +-- PATENTS
  |            |
  |            +-- INDUSTRY ACTIVITIES
  |
  +-- COMPANIES
  |     |
  |     +-- CONTACTS
  |     +-- MoUs
  |     +-- INTERACTIONS
  |     +-- INTERNSHIPS
  |     +-- SPONSORED PROJECTS
  |
  +-- SUBSCRIPTION
  +-- USERS / MEMBERSHIPS
  +-- AUDIT LOGS
```

## 10.7 Key database constraints

1. A record must belong to exactly one tenant where it is tenant-owned.
2. Foreign keys must not connect records across tenants.
3. An asset's laboratory must belong to the same tenant and permitted campus.
4. A research project must reference a valid tenant department.
5. A sponsored project must reference a company belonging to the same tenant.
6. Booking conflicts must be prevented for exclusive resources.
7. Inventory transactions must not silently overwrite earlier stock movements.
8. Calibration records must preserve historical records.
9. Subscription entitlements must be enforced by the backend.
10. Important status transitions must be auditable.

For cross-table tenant integrity, use appropriate composite unique constraints and foreign keys where practical, supplemented by service-level validation and tests.

## 10.8 Suggested core fields

**Tenant**

- id
- name
- slug
- institution_type
- legal_name
- registration_identifier
- status
- timezone
- created_at
- updated_at

**Campus**

- id
- tenant_id
- name
- code
- address
- status

**Department**

- id
- tenant_id
- campus_id
- name
- code
- head_membership_id
- status

**Asset**

- id
- tenant_id
- campus_id
- department_id
- laboratory_id
- category_id
- asset_code
- name
- manufacturer
- model_number
- serial_number
- purchase_date
- purchase_cost_paise
- warranty_expiry
- condition
- operational_status
- qr_identifier
- created_at
- updated_at

**Research project**

- id
- tenant_id
- campus_id
- department_id
- project_code
- title
- description
- project_type
- principal_investigator_id
- start_date
- expected_end_date
- status

**Company**

- id
- tenant_id
- name
- industry
- website
- address
- status

**MoU**

- id
- tenant_id
- company_id
- reference_number
- start_date
- end_date
- renewal_status
- status

**Subscription**

- id
- tenant_id
- plan_id
- status
- starts_at
- expires_at
- renewal_status
- billing_contact
- created_at

---

# 11. Module Dependencies and Implementation Boundaries

## 11.1 Shared foundation dependencies

All modules depend on:

1. Authentication.
2. Tenant resolution.
3. Campus and department structure.
4. User memberships.
5. Role-based permissions.
6. File storage.
7. Notifications.
8. Audit logging.
9. Subscription entitlements.

These must be built before the operational modules.

## 11.2 Dependency matrix

| Feature | Depends on |
|---|---|
| Laboratory registry | Tenant, campus, department |
| Equipment registry | Laboratory, department, asset categories |
| QR access | Equipment registry, authentication, permissions |
| Maintenance | Assets, users, notifications |
| Calibration | Assets, documents, notifications |
| Inventory | Tenant, departments, suppliers |
| Bookings | Laboratories, assets, users, permissions |
| Research projects | Tenant, departments, users |
| Student projects | Research projects, memberships |
| Funding | Research projects |
| Publications | Research projects or faculty profiles |
| Patents | Research projects, documents |
| Company management | Tenant, permissions |
| MoUs | Companies, documents |
| Internships | Companies, student records |
| Sponsored projects | Companies, ResearchOps projects |
| Resource allocation | ResearchOps, LabOps |
| Unified dashboard | All modules, analytics |

## 11.3 Dependency rules

- LabOps must not require ResearchOps to function.
- ResearchOps must not require IndustryOps to create an internal research project.
- IndustryOps must not require ResearchOps to manage a company or MoU.
- Cross-module workflows must be optional and explicitly linked.
- Shared core services must remain independent of individual modules.
- No module should directly manipulate another module's internal database state without using its service or documented interface.

## 11.4 Event-driven integration

Use domain events for important cross-module workflows.

Examples:

- `industry.sponsored_project.created`
- `research.project.created`
- `research.project.completed`
- `labops.booking.created`
- `labops.maintenance.reported`
- `labops.calibration.due`
- `industry.mou.expiring`

For reliable processing, use a transactional outbox pattern for events that must not be lost between a database commit and asynchronous task dispatch.

---

# 12. API Architecture

Base URL:

`/api/v1/`

## 12.1 Shared APIs

```text
/auth/
  login/
  refresh/
  logout/
  me/

/tenants/
/memberships/
/campuses/
/departments/
/users/
/roles/
/permissions/

/subscriptions/
/billing/
/invoices/

/notifications/
/documents/
/audit/
/analytics/
/reports/
```

## 12.2 LabOps APIs

```text
/labops/laboratories/
/labops/assets/
/labops/assets/{id}/qr/
/labops/assets/{id}/history/
/labops/maintenance/
/labops/calibration/
/labops/inventory/
/labops/stock-transactions/
/labops/suppliers/
/labops/bookings/
```

## 12.3 ResearchOps APIs

```text
/research/projects/
/research/projects/{id}/members/
/research/projects/{id}/milestones/
/research/projects/{id}/funding/
/research/publications/
/research/patents/
/research/innovation/
/research/profiles/
```

## 12.4 IndustryOps APIs

```text
/industry/companies/
/industry/companies/{id}/contacts/
/industry/companies/{id}/interactions/
/industry/mous/
/industry/internships/
/industry/internship-applications/
/industry/sponsored-projects/
/industry/visits/
/industry/expert-sessions/
/industry/outcomes/
```

## 12.5 API requirements

- RESTful conventions.
- Consistent pagination.
- Search and filtering.
- Stable response schemas.
- Request validation.
- Permission enforcement.
- Tenant enforcement.
- Idempotency for appropriate create/payment operations.
- API versioning.
- OpenAPI documentation.
- Rate limiting.
- Consistent error responses.
- Automated API tests.

---

# 13. Authentication, Authorization and Security

## 13.1 Authentication

Initial implementation:

- Built-in platform authentication.
- Email-based login.
- Secure password hashing.
- Short-lived access tokens.
- Refresh token rotation.
- Refresh token revocation.
- Password reset.
- Session and device management where appropriate.
- MFA for privileged administrators.

Future integrations:

- Google Workspace login.
- Microsoft Entra ID.
- Institutional SSO using standards such as SAML or OIDC.

## 13.2 Authorization

Use role-based access control with optional membership-level permission overrides.

Example permissions:

```text
labops.assets.view
labops.assets.create
labops.assets.update
labops.assets.delete

labops.maintenance.create
labops.maintenance.assign
labops.maintenance.close

research.projects.view
research.projects.create
research.projects.approve

industry.companies.view
industry.companies.manage
industry.mous.manage

billing.subscription.view
billing.subscription.manage
```

Permissions must be checked server-side for every protected operation.

## 13.3 Security controls

- HTTPS everywhere.
- Secure token lifecycle.
- CSRF protections where applicable.
- Tenant isolation.
- Database RLS.
- Input validation.
- Output serialization controls.
- File upload restrictions.
- Malware scanning for uploaded files where feasible.
- Signed private file URLs.
- Rate limiting.
- Audit logs.
- Secret management.
- Encrypted backups.
- Backup restoration tests.
- Dependency and vulnerability scanning.
- Security monitoring.
- Administrative MFA.
- Incident response procedure.

## 13.4 Privacy and compliance

Design with India's Digital Personal Data Protection framework in mind.

Prepare:

- Privacy policy.
- Terms of service.
- Data processing agreement where applicable.
- Data retention and deletion policy.
- Data export capability.
- Incident response process.
- Subprocessor register.
- User access and correction procedures where applicable.

Obtain legal review of applicable obligations and commencement timelines before commercial launch.

Do not claim accreditation, regulatory certification or statutory compliance merely because the platform stores records.

---

# 14. Subscription and Billing Architecture

The initial commercial workflow will be invoice and bank-transfer based.

## Workflow

1. Institution requests a subscription.
2. Platform administrator creates or approves the tenant.
3. Institution selects a plan.
4. Invoice is generated.
5. Institution completes bank transfer.
6. Platform administrator verifies payment.
7. Subscription becomes active.
8. All three modules are enabled.
9. Entitlements and limits are applied.
10. Renewal reminders are sent before expiry.

## Billing requirements

- Annual plans.
- Invoice generation.
- Payment records.
- Payment verification.
- Subscription status.
- Renewal management.
- Grace period.
- Expiry handling.
- Entitlement checks.
- Payment audit history.
- GST information and invoice fields as applicable.

Razorpay or another payment gateway can be introduced later if online institutional payments become commercially important.

---

# 15. Reporting and Analytics

The unified dashboard should provide institutional management with an overview across all three modules.

## LabOps metrics

- Total laboratories.
- Total equipment assets.
- Operational versus non-operational assets.
- Pending maintenance requests.
- Average maintenance resolution time.
- Calibration due count.
- Low-stock inventory count.
- Equipment utilization.
- Booking activity.

## ResearchOps metrics

- Active research projects.
- Completed projects.
- Overdue milestones.
- Faculty participation.
- Student project participation.
- Funding received.
- Funding utilization.
- Publications.
- Patents.
- Innovation outcomes.

## IndustryOps metrics

- Active company relationships.
- Active MoUs.
- Expiring MoUs.
- Internship opportunities.
- Student internship participation.
- Sponsored projects.
- Industrial visits.
- Expert sessions.
- Collaboration outcomes.

## Unified institutional metrics

- Active departments.
- Total registered users.
- Cross-module project activity.
- Industry-sponsored research projects.
- Research projects using institutional laboratories.
- Laboratory utilization associated with research projects.
- Institutional collaboration outcomes.

Analytics must respect the viewer's tenant, campus and departmental permissions.

---

# 16. Notifications and Background Jobs

Use Celery and Redis for asynchronous operations.

Initial notification events:

- Maintenance request created.
- Maintenance assigned.
- Maintenance completed.
- Calibration due soon.
- Calibration overdue.
- Inventory below minimum stock.
- Booking requested.
- Booking approved or rejected.
- Research milestone approaching.
- Research milestone overdue.
- MoU approaching expiry.
- Internship deadline approaching.
- New sponsored project.
- Subscription renewal approaching.
- Subscription expired.

Initial delivery channels:

- In-app notifications.
- Email notifications.

WhatsApp and SMS integrations can be considered later after validating demand and operational costs.

---

# 17. Implementation Roadmap

The launch target is 12 weeks, with all three modules receiving useful MVP functionality.

This is an aggressive target for a small development team. The schedule assumes focused development, limited custom integrations and a controlled MVP scope.

## Phase 0 — Product Definition and Validation

**Duration:** Before development / Week 1

Deliverables:

- Final product scope.
- User journeys.
- Wireframes.
- Core database model.
- Tenant architecture.
- Permission matrix.
- API conventions.
- Pilot institution requirements.
- Subscription plan definitions.

Validation:

- Interview at least 15 institutional stakeholders.
- Identify the budget owner.
- Understand current workflows.
- Obtain at least three credible pilot expressions of interest.

Exit criteria:

- Confirmed operational problems.
- Clear MVP requirements.
- At least two institutions willing to participate in a pilot.

## Phase 1 — Shared SaaS Foundation

**Duration:** Weeks 1–2

Build:

- Django backend foundation.
- Next.js frontend foundation.
- PostgreSQL.
- Tenant model.
- Authentication.
- User memberships.
- Campuses.
- Departments.
- Roles and permissions.
- Tenant middleware and scoping.
- RLS foundation.
- Audit logging.
- File storage foundation.
- API documentation.

Testing:

- Authentication tests.
- Permission tests.
- Cross-tenant isolation tests.
- Database constraint tests.

Exit criteria:

- A user can log in to an institution.
- Multiple tenants can operate independently.
- Campus and department permissions work.

## Phase 2 — LabOps MVP

**Duration:** Weeks 3–5

Build:

- Laboratory registry.
- Equipment registry.
- Asset categories.
- QR generation and scanning.
- Asset document management.
- Maintenance requests.
- Technician assignment.
- Maintenance history.
- Calibration records.
- Basic inventory.
- Stock transactions.
- Basic laboratory booking.
- LabOps dashboard.

Testing:

- Asset lifecycle.
- QR authorization.
- Maintenance workflow.
- Stock calculations.
- Booking conflict prevention.

Exit criteria:

- An institution can register laboratories and equipment.
- Users can report and resolve maintenance issues.
- Inventory and calibration records are usable.

## Phase 3 — ResearchOps MVP

**Duration:** Weeks 6–7

Build:

- Faculty profiles.
- Research project registration.
- Student project registration.
- Team management.
- Guide assignment.
- Milestones.
- Project status history.
- Basic funding records.
- Publications.
- Patents.
- Innovation records.
- Research dashboard.

Testing:

- Project permissions.
- Guide assignments.
- Milestone workflows.
- Research document access.
- Tenant isolation.

Exit criteria:

- An institution can register and track research projects from creation through completion.

## Phase 4 — IndustryOps MVP

**Duration:** Weeks 8–9

Build:

- Company database.
- Company contacts.
- Interaction history.
- MoUs.
- MoU expiry tracking.
- Internship opportunities.
- Student internship tracking.
- Industrial visits.
- Sponsored projects.
- Expert sessions.
- Collaboration outcomes.
- Industry dashboard.

Testing:

- Company and MoU workflows.
- Internship status transitions.
- Sponsored project linking.
- Document authorization.

Exit criteria:

- An institution can manage its industry relationships and collaboration activities.

## Phase 5 — Unified Integration and Analytics

**Duration:** Week 10

Build:

- Sponsored project to research project workflow.
- Research project to laboratory booking association.
- Shared notifications.
- Cross-module dashboard.
- Unified reporting.
- CSV/PDF export where required.
- Activity history.

Testing:

- Cross-module permissions.
- Shared entity relationships.
- Event processing.
- Dashboard data accuracy.

Exit criteria:

- All three modules work independently and in connected workflows.

## Phase 6 — Commercial and Security Readiness

**Duration:** Week 11

Build:

- Annual subscription management.
- Plan and entitlement checks.
- Invoice generation.
- Manual payment verification.
- Renewal reminders.
- Subscription expiry handling.
- Platform administration.
- Security review.
- Backup and restore testing.
- Monitoring.

Exit criteria:

- Institutions can be onboarded, billed and managed.
- Subscription restrictions work correctly.
- Critical security issues are resolved.

## Phase 7 — Pilot and Launch

**Duration:** Week 12 and ongoing

Activities:

- Deploy production infrastructure.
- Onboard pilot institutions.
- Import initial institutional data.
- Train administrators.
- Test actual workflows.
- Collect feedback.
- Fix critical issues.
- Prepare onboarding guides.
- Publish website and demo.
- Begin paid institutional sales.

Exit criteria:

- Two active or completed pilots.
- At least one paid annual customer.
- No unresolved critical tenant-isolation issues.
- Tested backup restoration.
- Working support and onboarding process.

---

# 18. Progressive Product Expansion

The simultaneous MVP launch does not mean every possible feature must be completed before launch.

After launch, deepen all three modules progressively.

## Wave 1 — Stabilization

- Improve reliability.
- Improve data imports.
- Improve user onboarding.
- Improve reports.
- Add customer-requested workflow refinements.
- Resolve performance and usability issues.

## Wave 2 — Advanced LabOps

- Preventive maintenance schedules.
- Advanced asset lifecycle management.
- Procurement requests.
- Vendor performance.
- Equipment utilization analysis.
- Advanced inventory forecasting.
- Equipment service contracts.
- Advanced approval workflows.

## Wave 3 — Advanced ResearchOps

- Research grant application tracking.
- Advanced funding utilization.
- Research collaboration management.
- Advanced publication analytics.
- Patent lifecycle tracking.
- Research outcome evaluation.
- Institutional research performance reporting.

## Wave 4 — Advanced IndustryOps

- Company relationship scoring.
- Advanced internship workflows.
- Placement outcome analytics.
- Industry partnership performance.
- Agreement renewal workflows.
- Collaboration pipeline management.
- Industry engagement reports.

## Wave 5 — Institutional Intelligence

- Advanced cross-module analytics.
- University-wide benchmarking.
- Configurable dashboards.
- Workflow automation.
- Advanced integrations.
- AI-assisted institutional reporting.

AI features should be added only when data quality, customer demand and privacy requirements justify them.

---

# 19. Deployment and Infrastructure

## 19.1 Environment strategy

Maintain three environments:

- Development.
- Staging.
- Production.

Never use production customer data for development without an approved, privacy-safe process.

## 19.2 Deployment components

- Next.js frontend.
- Django API backend.
- PostgreSQL database.
- Redis.
- Celery worker.
- Celery scheduler.
- Private object storage.
- Monitoring and logging.
- Automated database backups.

Choose managed infrastructure with a suitable India region where available, after comparing reliability, price, backup features, support and data-location requirements.

## 19.3 Production requirements

- HTTPS.
- Environment-based secrets.
- Database backups.
- Restore testing.
- Database migrations.
- Health checks.
- Structured logs.
- Error monitoring.
- Rate limits.
- File storage controls.
- Deployment rollback strategy.
- Uptime and incident monitoring.

Do not rely on free-tier services for a paid production SaaS without verifying their current resource limits, persistence guarantees, backup options and service terms.

---

# 20. Quality Assurance and Acceptance Criteria

## Core platform

- Users can register and authenticate.
- Institutions can be created and managed.
- Users can belong to the correct tenant.
- Permissions are enforced on the server.
- Cross-tenant data access is blocked.
- Subscription limits are enforced.

## LabOps

- Laboratory and equipment records can be created.
- QR codes identify authorized asset records.
- Maintenance requests can be assigned and completed.
- Calibration history is preserved.
- Inventory movements are traceable.
- Booking conflicts are prevented.

## ResearchOps

- Research projects can be registered.
- Faculty and students can be assigned.
- Milestones can be tracked.
- Funding can be recorded.
- Publications and patents can be associated with research records.

## IndustryOps

- Companies and contacts can be registered.
- MoUs can be tracked.
- Internships can be managed.
- Sponsored projects can be linked to ResearchOps.
- Industry collaboration outcomes can be recorded.

## Unified platform

- One account accesses authorized modules.
- One tenant has one institutional workspace.
- All three modules are included in every commercial plan.
- Cross-module relationships are functional.
- Shared reports respect permissions.
- Audit records capture important changes.

## Pilot success indicators

- At least 80% of agreed pilot assets successfully imported.
- At least 70% of designated pilot users activate their accounts.
- Each institution completes at least one real workflow in each module.
- Management confirms that the platform provides meaningful operational value.
- No critical data-isolation or security issue remains open.

---

# 21. Go-to-Market and Sales Strategy

## 21.1 Launch positioning

Sell LabOps as one complete institutional platform, not as three unrelated tools.

The core sales message:

**Manage laboratories, research and industry partnerships from one institutional workspace.**

## 21.2 Initial target segment

Start with engineering colleges and private colleges where:

- Laboratory equipment management is significant.
- Faculty and student projects are common.
- Industry engagement is expected.
- Administrative workflows are fragmented.
- Management can approve institutional software purchases.

Expand to universities and other institutions after validating the onboarding model.

## 21.3 Sales channels

- Direct outreach to principals and directors.
- HOD and faculty networks.
- Research and innovation coordinators.
- Placement and industry relations officers.
- LinkedIn.
- Institutional demonstrations.
- College visits.
- Education conferences.
- Partnerships with laboratory equipment vendors.

## 21.4 Demo strategy

A 10-minute demonstration should tell one integrated story:

1. Register an equipment asset.
2. Generate and scan its QR code.
3. Create a maintenance request.
4. Register a research project.
5. Associate the equipment with that project.
6. Register an industry partner.
7. Link a sponsored project.
8. Show the unified institutional dashboard.

Demonstrate workflows rather than simply displaying a long feature list.

## 21.5 Customer acquisition gates

Before nationwide paid expansion:

- Conduct 15 or more stakeholder interviews.
- Obtain three credible pilot expressions of interest.
- Run at least two real institutional pilots.
- Identify the purchasing authority.
- Obtain at least one paid annual subscription.
- Document onboarding and support.

The website and sales material can target India nationwide from day one, while founder-led sales initially focus on a manageable group of institutions.

---

# 22. Key Business and Product Risks

| Risk | Mitigation |
|---|---|
| Three modules create excessive development scope | Launch a thin but useful MVP in each |
| Institutions like the product but lack budget | Identify budget owners before development expands |
| Long institutional sales cycles | Use pilots, demos and annual procurement planning |
| Poor initial data quality | Provide Excel import templates and validation |
| Tenant data leakage | Enforce backend tenant scoping, RLS and isolation tests |
| Users resist changing existing workflows | Provide training and simple onboarding |
| Complex university structures | Support campuses and explicit institutional relationships |
| Low adoption | Track activation and workflow completion |
| Hosting costs increase | Enforce storage limits and monitor usage |
| Product becomes an ERP replacement | Maintain strict product boundaries |

---

# 23. Initial Team and Execution Requirements

A lean team can build the initial release, but the workload must be controlled.

Suggested responsibilities:

- Product owner: scope, customer interviews, prioritization.
- Full-stack/backend developer: shared foundation, database, APIs.
- Frontend developer: interface, workflows and dashboards.
- QA responsibility: functional, security and regression tests.
- Institutional pilot coordinator: onboarding, training and feedback.

One person may hold multiple responsibilities, but production security and testing must not be skipped.

---

# 24. Final Product Decisions

The following decisions are considered locked for the initial product direction.

| Decision | Final choice |
|---|---|
| Product | LabOps |
| Product type | Institutional Operations & Innovation Platform |
| Modules | LabOps + ResearchOps + IndustryOps |
| Product architecture | One unified platform |
| Sales model | Mandatory all-in-one annual subscription |
| Module pricing | No individual module purchases |
| Launch strategy | All three MVP modules launch together |
| Expansion | Deepen modules progressively |
| Customer market | India-wide |
| Customers | Colleges and universities |
| Tenancy | Shared PostgreSQL database with tenant_id and RLS |
| Backend | Django + Django REST Framework |
| Frontend | Next.js + React + TypeScript |
| Authentication | Built-in authentication initially |
| Hosting | Managed cloud infrastructure, India region where available |
| Mobile | Responsive web + PWA first |
| Initial payment | Manual bank transfer and institutional invoice |
| Initial target | ₹20,000–₹50,000 monthly-equivalent revenue |
| Initial build target | 12 weeks |
| Brand | Independent LabOps brand, pending clearance |

---

# 25. Definition of Success

LabOps will be considered commercially validated when:

1. At least two institutions have completed real pilots.
2. At least one institution has purchased an annual subscription.
3. All three modules are used in actual institutional workflows.
4. Customers can independently manage their institutional data.
5. Tenant isolation and permissions pass security testing.
6. The onboarding process is repeatable.
7. Customers understand the value of the unified platform.
8. The product has a credible path to 10 paying institutions.

**The long-term objective is to make LabOps the connected operational workspace for an institution—from its laboratories and research projects to its industry relationships.**

**Every Lab. Every Project. Every Partnership.**
