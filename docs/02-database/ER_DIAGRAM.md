# LabOps — Entity-Relationship Diagrams (ERD)

**Document Status:** Active (Wave 3 — Database Architecture)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)  
**Companion Specs:** [DATABASE_DESIGN.md](./DATABASE_DESIGN.md) | [DATA_DICTIONARY.md](./DATA_DICTIONARY.md) | [DATABASE_CONSTRAINTS.md](./DATABASE_CONSTRAINTS.md)

---

## Purpose

This document presents **12 domain-focused Mermaid Entity-Relationship Diagrams** matching the exact 81 tables specified in [DATA_DICTIONARY.md](./DATA_DICTIONARY.md). Splitting diagrams by functional domain keeps every relationship, foreign key, and cardinality readable for database engineers.

---

## 1. Platform Identity and Tenant Management

```mermaid
erDiagram
    tenants ||--o{ memberships : "has members"
    users ||--o{ memberships : "belongs via"
    users ||--o{ user_sessions : "authenticates"
    tenants ||--o{ user_sessions : "active tenant"
    tenants ||--o{ invitations : "issues"
    memberships ||--o{ invitations : "invited by"
    tenants ||--o{ roles : "defines"
    tenants ||--o{ role_permissions : "scopes"
    roles ||--o{ role_permissions : "grants"
    permissions ||--o{ role_permissions : "mapped to"
    tenants ||--o{ membership_roles : "scopes"
    memberships ||--o{ membership_roles : "assigned"
    roles ||--o{ membership_roles : "bound via"
    tenants ||--o{ membership_permissions : "scopes"
    memberships ||--o{ membership_permissions : "overrides"
    permissions ||--o{ membership_permissions : "grant or deny"
    tenants ||--o{ institution_relationships : "owning tenant"
    tenants o|--o{ institution_relationships : "optional related tenant"
```

---

## 2. Campus, Department and Laboratory Hierarchy

```mermaid
erDiagram
    tenants ||--|{ campuses : "contains"
    tenants ||--o{ departments : "scopes"
    campuses ||--o{ departments : "houses"
    memberships o|--o{ departments : "department head"
    tenants ||--o{ laboratory_types : "defines"
    tenants ||--o{ laboratories : "scopes"
    campuses ||--o{ laboratories : "contains"
    departments ||--o{ laboratories : "owns"
    laboratory_types ||--o{ laboratories : "classifies"
    memberships o|--o{ laboratories : "lab in-charge"
```

---

## 3. LabOps Assets and Equipment

```mermaid
erDiagram
    tenants ||--o{ asset_categories : "defines"
    asset_categories o|--o{ asset_categories : "parent category"
    tenants ||--o{ assets : "owns"
    campuses ||--o{ assets : "located at"
    departments ||--o{ assets : "belongs to"
    laboratories ||--o{ assets : "housed in"
    asset_categories ||--o{ assets : "categorizes"
    suppliers o|--o{ assets : "supplied by"

    assets ||--o{ asset_documents : "attaches"
    file_records ||--o{ asset_documents : "stored via"

    assets ||--o{ asset_assignments : "assigned history"
    memberships ||--o{ asset_assignments : "custodian"

    assets ||--o{ asset_transfers : "moved via"
    laboratories ||--o{ asset_transfers : "from/to lab"

    assets ||--o{ asset_status_history : "lifecycle transitions"
    memberships ||--o{ asset_status_history : "changed by"

    tenants ||--o{ import_jobs : "bulk imports"
    file_records o|--o{ import_jobs : "source & error CSV"
```

---

## 4. Maintenance and Calibration

```mermaid
erDiagram
    assets ||--o{ maintenance_tickets : "faults reported on"
    laboratories ||--o{ maintenance_tickets : "lab context"
    memberships ||--o{ maintenance_tickets : "reported by"

    maintenance_tickets ||--o{ maintenance_assignments : "assigned via"
    memberships ||--o{ maintenance_assignments : "technician"

    maintenance_tickets ||--o{ maintenance_records : "work & repair cost"
    memberships ||--o{ maintenance_records : "performed by"

    maintenance_tickets ||--o{ maintenance_attachments : "evidence"
    maintenance_records o|--o{ maintenance_attachments : "repair proof"
    file_records ||--o{ maintenance_attachments : "stored via"

    tenants ||--o{ calibration_providers : "registers"
    assets ||--o{ calibration_records : "calibrated via"
    calibration_providers o|--o{ calibration_records : "certified by"
    file_records o|--o{ calibration_records : "certificate file"
```

---

## 5. Inventory and Stock Transactions

```mermaid
erDiagram
    tenants ||--o{ inventory_categories : "defines"
    tenants ||--o{ inventory_locations : "defines"
    campuses ||--o{ inventory_locations : "located at"
    laboratories o|--o{ inventory_locations : "optional lab store"

    tenants ||--o{ consumables : "catalogs"
    inventory_categories ||--o{ consumables : "categorizes"

    consumables ||--o{ inventory_balances : "tracks current qty"
    inventory_locations ||--o{ inventory_balances : "holds stock"

    consumables ||--o{ stock_transactions : "immutable ledger"
    inventory_locations ||--o{ stock_transactions : "location movement"
    research_projects o|--o{ stock_transactions : "optional project usage"

    consumables ||--o{ stock_adjustments : "corrections"
    inventory_locations ||--o{ stock_adjustments : "adjusted at"
    stock_adjustments o|--o| stock_transactions : "posts ledger entry"

    tenants ||--o{ suppliers : "registers"
    suppliers ||--o{ purchase_records : "fulfills"
    consumables o|--o{ purchase_records : "restocks"
    assets o|--o{ purchase_records : "procures"
    file_records o|--o{ purchase_records : "invoice attachment"
```

---

## 6. Bookings

```mermaid
erDiagram
    tenants ||--o{ bookings : "scopes"
    laboratories o|--o{ bookings : "room booking"
    assets o|--o{ bookings : "equipment booking"
    memberships ||--o{ bookings : "requested by"
    research_projects o|--o{ bookings : "linked research project"
    bookings ||--o{ booking_approvals : "approval audit"
    memberships ||--o{ booking_approvals : "reviewed by"
```

---

## 7. ResearchOps

```mermaid
erDiagram
    memberships ||--o| faculty_profiles : "academic profile"
    departments ||--o{ faculty_profiles : "affiliated dept"
    departments ||--o{ student_profiles : "enrolled dept"
    memberships o|--o| student_profiles : "future portal link"

    departments ||--o{ research_projects : "owns"
    memberships ||--o{ research_projects : "PI / creator"

    research_projects ||--o{ research_project_members : "team"
    memberships o|--o{ research_project_members : "staff participant"
    student_profiles o|--o{ research_project_members : "student participant"

    research_projects ||--o{ project_guides : "supervised by"
    memberships ||--o{ project_guides : "faculty guide"

    research_projects ||--o{ research_milestones : "tracks"
    research_projects ||--o{ project_status_history : "lifecycle"

    research_projects ||--o{ research_funding : "funded by"
    research_funding ||--o{ funding_transactions : "budget & spend"

    research_projects o|--o{ publications : "produces"
    publications ||--|{ publication_authors : "authored by"
    memberships o|--o{ publication_authors : "faculty author"
    student_profiles o|--o{ publication_authors : "student author"

    research_projects o|--o{ patents : "files IP"
    research_projects ||--o| innovation_projects : "1:1 incubation ext"
    research_projects ||--o{ prototype_records : "builds prototypes"

    research_projects ||--o{ project_documents : "attaches"
    file_records ||--o{ project_documents : "stored via"
```

---

## 8. IndustryOps

```mermaid
erDiagram
    tenants ||--o{ companies : "partners with"
    companies ||--o{ company_contacts : "contacts"
    companies ||--o{ company_interactions : "logs interactions"
    companies ||--o{ mou_agreements : "signs MoUs"
    mou_agreements ||--o{ mou_status_history : "MoU lifecycle"
    mou_agreements o|--o| mou_agreements : "predecessor renewal (M6.3)"

    companies ||--o{ internship_opportunities : "offers"
    mou_agreements o|--o{ internship_opportunities : "under MoU"
    internship_opportunities ||--o{ internship_applications : "receives"
    student_profiles ||--o{ internship_applications : "applies"
    internship_opportunities o|--o{ student_internships : "results in"
    student_profiles ||--o{ student_internships : "completes"
    internship_applications o|--o| student_internships : "converts to"

    companies ||--o{ faculty_industry_visits : "hosts"
    companies ||--o{ expert_sessions : "delivers"
    companies ||--o{ sponsored_projects : "sponsors"
    mou_agreements o|--o{ sponsored_projects : "under MoU"
    research_projects o|--o| sponsored_projects : "executed via"

    companies ||--o{ collaboration_outcomes : "achieves"
    sponsored_projects o|--o{ collaboration_outcomes : "from sponsorship"
    mou_agreements o|--o{ collaboration_outcomes : "under MoU"
    research_projects o|--o{ collaboration_outcomes : "links project"
    publications o|--o{ collaboration_outcomes : "links paper"
    patents o|--o{ collaboration_outcomes : "links patent"

    tenants ||--o{ industry_documents : "scopes"
    companies ||--o{ industry_documents : "attaches to"
    mou_agreements o|--o{ industry_documents : "MoU document"
    sponsored_projects o|--o{ industry_documents : "SOW PDF (M6.6)"
    file_records ||--o{ industry_documents : "stored via"
```

---

## 9. Billing and Subscriptions

```mermaid
erDiagram
    subscription_plans ||--o{ subscriptions : "governs"
    tenants ||--o{ subscriptions : "subscribes"
    subscriptions ||--o{ subscription_entitlements : "configures limits"
    subscriptions ||--o{ billing_invoices : "bills via"
    tenants ||--o{ billing_invoices : "invoiced"
    billing_invoices ||--o{ payment_transactions : "settled by"
    tenants ||--o{ payment_transactions : "pays"
    webhook_events o|--o| payment_transactions : "future gateway link"
```

---

## 10. Notifications, Files, Audit and Background Processing

```mermaid
erDiagram
    tenants ||--o{ notifications : "scopes"
    memberships ||--o{ notifications : "receives"
    memberships ||--o{ notification_preferences : "configures"

    tenants ||--o{ file_records : "owns quota"
    memberships o|--o{ file_records : "uploaded by"

    tenants ||--o{ data_exports : "requests"
    file_records o|--o{ data_exports : "export archive"

    tenants ||--o{ support_tickets : "raises"
    tenants ||--o{ audit_logs : "records"
    users o|--o{ platform_audit_logs : "Super Admin actor"
    tenants o|--o{ platform_audit_logs : "target tenant"

    tenants o|--o{ outbox_events : "emits"
    outbox_events ||--o{ outbox_processed_consumers : "deduplicated by"
```

---

## 11. Cross-Module Relationships

```mermaid
erDiagram
    companies ||--o{ sponsored_projects : "IndustryOps"
    sponsored_projects o|--o| research_projects : "FK: research_project_id"
    research_projects ||--o{ bookings : "LabOps FK: research_project_id"
    research_projects ||--o{ stock_transactions : "LabOps FK: research_project_id"
    assets o|--o{ bookings : "equipment reserved"
    laboratories o|--o{ bookings : "lab reserved"
    research_projects ||--o{ publications : "ResearchOps output"
    research_projects ||--o{ patents : "ResearchOps IP"
    collaboration_outcomes o|--o| research_projects : "IndustryOps FK: research_project_id"
    collaboration_outcomes o|--o| publications : "IndustryOps FK: publication_id"
    collaboration_outcomes o|--o| patents : "IndustryOps FK: patent_id"
    student_profiles ||--o{ research_project_members : "ResearchOps team"
    student_profiles ||--o{ student_internships : "IndustryOps internship"
```

---

## 12. Complete Unified Database Overview

High-level anchor diagram illustrating how all 10 domains connect cleanly around `tenants`, `campuses`, `departments`, `memberships`, `file_records`, and `outbox_events`:

```mermaid
erDiagram
    users ||--o{ memberships : "authenticates"
    tenants ||--|{ campuses : "hierarchy"
    campuses ||--o{ departments : "hierarchy"
    tenants ||--o{ memberships : "isolates staff"
    tenants ||--o{ roles : "RBAC"

    tenants ||--o{ subscriptions : "all-in-one plan"
    subscriptions ||--o{ billing_invoices : "invoices"

    departments ||--o{ laboratories : "LabOps"
    laboratories ||--o{ assets : "LabOps"
    assets ||--o{ maintenance_tickets : "LabOps"
    assets ||--o{ calibration_records : "LabOps"
    tenants ||--o{ consumables : "LabOps"
    assets ||--o{ bookings : "LabOps"

    departments ||--o{ research_projects : "ResearchOps"
    departments ||--o{ student_profiles : "ResearchOps"
    research_projects ||--o{ research_funding : "ResearchOps"
    research_projects ||--o{ publications : "ResearchOps"

    tenants ||--o{ companies : "IndustryOps"
    companies ||--o{ mou_agreements : "IndustryOps"
    companies ||--o{ sponsored_projects : "IndustryOps"
    sponsored_projects o|--o| research_projects : "cross-module"
    research_projects ||--o{ bookings : "cross-module"

    tenants ||--o{ file_records : "S3 storage"
    tenants ||--o{ notifications : "alerts"
    tenants ||--o{ audit_logs : "audit"
    tenants o|--o{ outbox_events : "reliable events"
```
