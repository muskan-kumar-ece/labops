# LabOps — Documentation Index & Source-of-Truth Registry

**Status:** Active — Phase 5 ResearchOps engineering complete; M5.8 formal closure audit PASS (2026-12-14)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)  
**Next Recommended Action:** M5.1–M5.7 ResearchOps engineering is implemented and merged on `main`. M5.8 audited `AC-RES-01`–`07` as PASS using PostgreSQL 16/RLS, frontend, Playwright/Axe and Gitleaks CI evidence; see [M5_8_PHASE_5_FORMAL_CLOSURE_REPORT.md](../11-project-management/M5_8_PHASE_5_FORMAL_CLOSURE_REPORT.md). Phase 6 IndustryOps is the next engineering phase but remains not started until its own plan and explicit authorization. No production deployment has been performed.
**Scope:** Complete technical and product documentation index for the unified LabOps SaaS platform (`LabOps` + `ResearchOps` + `IndustryOps`)

---

## 1. Purpose and Scope

This document is the master registry, navigation index, dependency map, and lifecycle tracker for all LabOps technical, product, architectural, operational, and project-management documentation.

It establishes:

1. A single authoritative hierarchy so product, backend, frontend, database, security, QA, and DevOps specs stay aligned with the locked decisions in the Master PRD.
2. Clear boundaries reflecting **one unified multi-tenant SaaS platform** with three integrated modules (`LabOps`, `ResearchOps`, `IndustryOps`) under one mandatory all-in-one annual subscription.
3. Dependency-ordered generation waves so downstream specifications (APIs, modules, frontend, tests) inherit consistent schemas, permissions, and tenancy rules.

---

## 2. Source-of-Truth Hierarchy

When specifications conflict, precedence flows strictly from top to bottom unless an explicit Architecture Decision Record (ADR) updates a lower or higher artifact:

| Priority | Artifact | Role |
|---:|---|---|
| 1 | [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) | Primary product, commercial, scope, and baseline architecture reference (Sections 1–25) |
| 2 | [ARCHITECTURE_DECISIONS.md](./ARCHITECTURE_DECISIONS.md) | ADR register (`ADR-001`–`ADR-011` Accepted/Overrides; `ADR-012` Architectural Rules Accepted, Commercial Numbers Proposed) |
| 3 | [01-architecture/](../01-architecture/SYSTEM_ARCHITECTURE.md), [02-database/](../02-database/DATABASE_DESIGN.md), [03-security/](../03-security/SECURITY_SPECIFICATION.md) *(Active)* | Authoritative system boundaries, multi-tenancy/RLS model, schema constraints (81 tables), and security/privacy controls |
| 4 | [04-modules/](../04-modules/LABOPS_SPECIFICATION.md), [05-api/](../05-api/API_SPECIFICATION.md), [06-business/](../06-business/BUSINESS_LOGIC_SPECIFICATION.md), [07-frontend/](../07-frontend/UI_UX_SPECIFICATION.md), [08-analytics/](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md) *(Active)* | Implementation-level module, workflow, billing, notifications, REST API, UI/UX, design system, frontend, and analytics specifications |
| 5 | [09-quality/](../09-quality/TESTING_STRATEGY.md), [10-deployment/](../10-deployment/DEPLOYMENT_ARCHITECTURE.md) *(Active)* | Verification, acceptance criteria, performance targets, deployment topology, environment config, and backup/DR standards |
| 6 | [11-project-management/](../11-project-management/IMPLEMENTATION_ROADMAP.md) *(Active)* | Implementation roadmap, epics/stories, sprint assumptions, engineering guidelines, coding standards, release management, pilot plan, readiness checklist, and final audit |

> **Note on `MASTER_PRD.md` (`ADR-001` — Accepted):** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) remains at `docs/labops-master-prd-architecture.md` as the sole canonical Master PRD. No duplicate `MASTER_PRD.md` will be created.

---

## 3. Documentation Dependency Graph

```mermaid
flowchart TD
    PRD["labops-master-prd-architecture.md\n(Existing Source of Truth)"] --> IDX["00 / DOCUMENTATION_INDEX.md"]
    PRD --> OVR["00 / PROJECT_OVERVIEW.md"]
    PRD --> ADR["00 / ARCHITECTURE_DECISIONS.md"]

    ADR --> SYS["01 / SYSTEM_ARCHITECTURE.md"]
    ADR --> TEN["01 / MULTI_TENANCY_SPECIFICATION.md"]
    ADR --> MODDEP["01 / MODULE_DEPENDENCIES.md"]
    ADR --> INT["01 / INTEGRATION_ARCHITECTURE.md"]

    TEN --> DB["02 / DATABASE_DESIGN.md"]
    MODDEP --> DB
    INT --> DB
    DB --> ERD["02 / ER_DIAGRAM.md"]
    DB --> DD["02 / DATA_DICTIONARY.md"]
    DB --> DBC["02 / DATABASE_CONSTRAINTS.md"]

    TEN --> AUTH["03 / AUTHENTICATION_AUTHORIZATION.md"]
    AUTH --> SEC["03 / SECURITY_SPECIFICATION.md"]
    DB --> SEC
    SEC --> PRIV["03 / DATA_PRIVACY.md"]

    DD --> MODS["04 / LABOPS, RESEARCHOPS, INDUSTRYOPS Specs"]
    AUTH --> MODS
    INT --> MODS

    MODS --> BIZ["06 / BUSINESS_LOGIC, BILLING, NOTIFICATIONS"]
    MODS --> API["05 / API_SPECIFICATION, ERRORS, VERSIONING"]
    BIZ --> API
    AUTH --> API

    API --> FE["07 / UI_UX, DESIGN_SYSTEM, FRONTEND_ARCHITECTURE"]
    MODS --> FE
    API --> ANA["08 / ANALYTICS_REPORTING_SPECIFICATION.md"]
    DD --> ANA

    API --> QA["09 / TESTING, ACCEPTANCE, PERFORMANCE"]
    SEC --> QA
    SYS --> DEP["10 / DEPLOYMENT, ENV, BACKUP_DR"]
    QA --> PM["11 / ROADMAP, GUIDELINES, STANDARDS, RELEASE"]
    DEP --> PM
```

---

## 4. Existing Documents Inventory

| Document | Path | Status | Coverage |
|---|---|---|---|
| Master PRD & Technical Architecture | [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) | **Active (Primary Source of Truth)** | Sections 1–25: Executive summary, vision, stakeholders, 3-module MVP scope, cross-module integration, navigation, pricing/limits, stack/monolith layout, multi-tenancy, tables/constraints, APIs, auth/security, billing, analytics, notifications, 12-week roadmap, expansion waves, deployment, QA/pilot criteria, GTM, risks, locked decisions. |
| Documentation Index | [DOCUMENTATION_INDEX.md](./DOCUMENTATION_INDEX.md) | **Active (Wave 0/1)** | Documentation hierarchy, inventory, ADR register, dependency graph, generation waves, status tracking, and documentation QA gates. |
| Architecture Decision Records | [ARCHITECTURE_DECISIONS.md](./ARCHITECTURE_DECISIONS.md) | **Active (Wave 1/2 — Approved with Overrides)** | Formal ADRs (`ADR-001`–`ADR-012`) updated with Wave 2 project-owner approvals & commercial/security overrides. |
| Project Overview | [PROJECT_OVERVIEW.md](./PROJECT_OVERVIEW.md) | **Active (Wave 1/2)** | Stakeholder-friendly executive & technical overview covering positioning, personas, 3-module platform, commercial tiers, stack, multi-tenancy diagram, integrated workflow diagram, security, MVP vs. non-goals, roadmap, and KPIs. |
| System Architecture | [SYSTEM_ARCHITECTURE.md](../01-architecture/SYSTEM_ARCHITECTURE.md) | **Active (Wave 2)** | Modular monolith runtime topology, Next.js + DRF + PostgreSQL + Celery/Redis + S3 layers, auth/RBAC/outbox/billing/observability/deployment architecture & 5 Mermaid diagrams. |
| Module Dependencies | [MODULE_DEPENDENCIES.md](../01-architecture/MODULE_DEPENDENCIES.md) | **Active (Wave 2)** | Authoritative entity ownership, cross-module access matrix, acyclic dependency graph, import boundary enforcement, and IoT sponsored project walkthrough. |
| Multi-Tenancy Specification | [MULTI_TENANCY_SPECIFICATION.md](../01-architecture/MULTI_TENANCY_SPECIFICATION.md) | **Active (Wave 2)** | Tenant model, onboarding/switching, campus hierarchy, university vs. affiliated college isolation, PostgreSQL `FORCE RLS`, 3-role DB privilege separation, worker/S3/cache/analytics isolation, Platform Control Plane, and isolation testing. |
| Integration Architecture | [INTEGRATION_ARCHITECTURE.md](../01-architecture/INTEGRATION_ARCHITECTURE.md) | **Active (Wave 2)** | Synchronous vs. outbox contracts, cross-module FKs, `outbox_events` schema, retries, idempotency, DLQ, recovery, and 5 sync/async event flows. |
| Database Design | [DATABASE_DESIGN.md](../02-database/DATABASE_DESIGN.md) | **Active (Wave 3)** | Logical/physical PostgreSQL 16 design across 10 domains (81 tables), UUIDv7 PKs, composite FKs, RLS tiers, PgBouncer transaction pooling, concurrency, and partitioning path. |
| ER Diagrams | [ER_DIAGRAM.md](../02-database/ER_DIAGRAM.md) | **Active (Wave 3)** | 12 domain-scoped Mermaid ER diagrams covering all 81 tables and cross-module relationships. |
| Data Dictionary | [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) | **Active (Wave 3)** | Complete column-level specifications (types, nullability, PK/FK, defaults, unique/check constraints, indexes, RLS tier, PII classification) for all 81 tables. |
| Database Constraints | [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md) | **Active (Wave 3)** | Exact PostgreSQL DDL constraints (`btree_gist` `EXCLUDE` booking locks, `FORCE RLS`, composite FKs, immutable ledgers, asset lifecycle guards, subscription invariants). |
| Authentication & Authorization | [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md) | **Active (Wave 3)** | Invite-only onboarding, `HttpOnly` JWT cookies, rotating refresh families, CSRF, tenant switching, MFA policy, object scoping, and full 15-role × 7-namespace RBAC matrix. |
| Security Specification | [SECURITY_SPECIFICATION.md](../03-security/SECURITY_SPECIFICATION.md) | **Active (Wave 3)** | 30-domain threat model & security controls plus 9 detailed attack scenarios (IDOR, QR, upload/AV, escalation, replay, cache, Celery RLS, Super Admin isolation). |
| Data Privacy | [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md) | **Active (Wave 3)** | India DPDP Act 2023 & DPDP Rules 2025 alignment matrix, PII classification, minimization, retention, export/correction/erasure, breach response, and legal review boundaries. |
| LabOps Functional Specification | [LABOPS_SPECIFICATION.md](../04-modules/LABOPS_SPECIFICATION.md) | **Active (Wave 4)** | Complete Module A behavior: labs, assets/QR/transfers, maintenance, calibration, atomic inventory, `btree_gist` bookings, CSV/Excel import, 11 dashboard KPI cards, `P0`/`P1`/`P2` tags, `PSC-01`–`PSC-02`. |
| ResearchOps Functional Specification | [RESEARCHOPS_SPECIFICATION.md](../04-modules/RESEARCHOPS_SPECIFICATION.md) | **Active (Wave 4)** | Complete Module B behavior: faculty/student profiles, unified projects (`FACULTY_RESEARCH`, `STUDENT_PROJECT`, `INNOVATION`), guides, milestones, funding ledger, pubs/patents, prototypes, 13 dashboard KPI cards, `PSC-03`–`PSC-05`. |
| IndustryOps Functional Specification | [INDUSTRYOPS_SPECIFICATION.md](../04-modules/INDUSTRYOPS_SPECIFICATION.md) | **Active (Wave 4)** | Complete Module C behavior: companies/contacts/interactions, MoUs, officer-managed internships, visits, sponsored projects, expert sessions, cross-module outcomes, 11 dashboard KPI cards, `PSC-06`–`PSC-08`. |
| Unified Business Logic Specification | [BUSINESS_LOGIC_SPECIFICATION.md](../06-business/BUSINESS_LOGIC_SPECIFICATION.md) | **Active (Wave 4)** | End-to-end 25 lifecycles (11-attribute contract each), Role-to-Workflow Governance Matrix, 5 verified cross-module workflows (`A`–`E`), and consolidated `PSC-01`–`PSC-09` registry. |
| Subscription & Billing Specification | [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md) | **Active (Wave 4)** | All-in-one annual subscriptions, configurable scale quotas & student seat rules, manual bank transfer & GST invoicing, grace/non-destructive expiry, restoration, and `PSC-09`. |
| REST API Specification | [API_SPECIFICATION.md](../05-api/API_SPECIFICATION.md) | **Active (Wave 5)** | Canonical `/api/v1/` endpoint contracts across Auth, Platform, Org, Billing, Documents, Notifications, LabOps, ResearchOps, IndustryOps, Cross-Module Workflows A–E, JSON examples, `PSC-01`–`PSC-09` & Proposed Permission registers. |
| API Error Handling | [API_ERROR_HANDLING.md](../05-api/API_ERROR_HANDLING.md) | **Active (Wave 5)** | Uniform JSON error envelope, stable `error.code` catalog, HTTP status mapping, safe-disclosure rules, and retryability guidance. |
| API Versioning | [API_VERSIONING.md](../05-api/API_VERSIONING.md) | **Active (Wave 5)** | Unified `/api/v1/` versioning, compatibility rules, deprecation/sunset headers, `drf-spectacular` OpenAPI CI drift & TypeScript codegen contract. |
| Notification Specification | [NOTIFICATION_SPECIFICATION.md](../06-business/NOTIFICATION_SPECIFICATION.md) | **Active (Wave 5)** | In-app + email channels, 44-event outbox catalog across Platform/Billing/LabOps/ResearchOps/IndustryOps, dedup keys, retries, and user preferences. |
| UI/UX Specification | [UI_UX_SPECIFICATION.md](../07-frontend/UI_UX_SPECIFICATION.md) | **Active (Wave 5)** | Role experiences across canonical RBAC roles, unified shell, module pages & states (`LabOps`, `ResearchOps`, `IndustryOps`), shared table/form/confirmation patterns. |
| Design System | [DESIGN_SYSTEM.md](../07-frontend/DESIGN_SYSTEM.md) | **Active (Wave 5)** | Provisional (`PROPOSED`) color/typography/spacing/elevation tokens, 28 documented component entries (27 primitives + grouped `Chart Containers` covering 3 Recharts chart types), subtle module accents, WCAG 2.2 AA targets. |
| Frontend Architecture | [FRONTEND_ARCHITECTURE.md](../07-frontend/FRONTEND_ARCHITECTURE.md) | **Active (Wave 5)** | Next.js App Router & canonical routes, SSR cookie forwarding, CSRF, TanStack Query caching, state boundaries, dynamic imports, and PWA rules. |
| Analytics & Reporting Specification | [ANALYTICS_REPORTING_SPECIFICATION.md](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md) | **Active (Wave 5)** | Unified + module KPIs, 38-metric dictionary (formulas, tables, permissions), CSV/PDF reporting, formula-injection sanitization, Redis caching. |
| Testing Strategy | [TESTING_STRATEGY.md](../09-quality/TESTING_STRATEGY.md) | **Active (Wave 6)** | Risk-based pyramid, pytest/Vitest/Playwright strategy, real PostgreSQL 16 `FORCE RLS` & concurrency suites, OWASP ASVS/Top 10 security matrix, Workflows A–E integration, 20 E2E paths, and 13 CI stages. |
| Acceptance Criteria | [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md) | **Active (Wave 6)** | 38 Given/When/Then criteria (`AC-PLT-01`–`07`, `AC-LAB-01`–`10`, `AC-RES-01`–`07`, `AC-IND-01`–`06`, `AC-XMOD-A`–`E`, `AC-SUB-01`–`03`) plus 6-point Minimum Pilot Readiness Go/No-Go checklist. |
| Performance Requirements | [PERFORMANCE_REQUIREMENTS.md](../09-quality/PERFORMANCE_REQUIREMENTS.md) | **Active (Wave 6)** | Proposed latency/SLA budgets (`P50`/`P95`/`P99`), 4 illustrative planning capacity tiers (not commercial quotas), PgBouncer/index optimization, Redis/Celery isolation, k6/Locust load scenarios, and pre-pilot gates. |
| Deployment Architecture | [DEPLOYMENT_ARCHITECTURE.md](../10-deployment/DEPLOYMENT_ARCHITECTURE.md) | **Active (Wave 6)** | Local/Dev/Staging/Prod topology, India-region hosting options (`UNRESOLVED`), same-origin proxy (`HttpOnly`/CSRF/TLS), PostgreSQL 3-role RLS + PgBouncer, Celery worker pools, S3 presigned flows, CI/CD, and 7 Mermaid diagrams. |
| Environment Configuration | [ENVIRONMENT_CONFIGURATION.md](../10-deployment/ENVIRONMENT_CONFIGURATION.md) | **Active (Wave 6)** | Complete placeholder env var registry (frontend, backend, DB/PgBouncer, Redis/Celery, S3, email/monitoring), secret rotation, local dev expectations, security hardening, and fail-fast startup guards. |
| Backup & Disaster Recovery | [BACKUP_DISASTER_RECOVERY.md](../10-deployment/BACKUP_DISASTER_RECOVERY.md) | **Active (Wave 6)** | Proposed RPO/RTO & retention targets, encrypted PostgreSQL WAL PITR & S3 versioning, DB/S3 skew reconciliation, 12 disaster scenarios, 10-step recovery procedure, tenant-specific staging extraction, expand/contract rollback, DR drills, and SEV-1–4 matrix. |
| Implementation Roadmap | [IMPLEMENTATION_ROADMAP.md](../11-project-management/IMPLEMENTATION_ROADMAP.md) | **Active (Wave 7)** | 11 dependency-ordered engineering phases (`Phase 0`–`Phase 10`), critical path, parallel streams, high-risk tasks, P0 vs P1/P2 scope, and formal approval blockers (non-binding schedule). |
| Epics & User Stories | [EPICS_USER_STORIES.md](../11-project-management/EPICS_USER_STORIES.md) | **Active (Wave 7)** | 12 domain epics (`EP-*`) and 50 traceable `Given/When/Then` user stories (`US-*`) across P0/P1/P2 with API/DB/FE/test dependencies and authorization failure scenarios. |
| Sprint Plan | [SPRINT_PLAN.md](../11-project-management/SPRINT_PLAN.md) | **Active (Wave 7)** | Illustrative 7-sprint breakdown under explicit non-binding hypothetical 4-engineer velocity assumptions, minimum viable path, approval-blocked register, and change-control protocol. |
| Development Guidelines | [DEVELOPMENT_GUIDELINES.md](../11-project-management/DEVELOPMENT_GUIDELINES.md) | **Active (Wave 7)** | Proposed monorepo layout blueprint (`backend/`, `frontend/`), modular monolith & Next.js App Router rules, PG 16 RLS/PgBouncer discipline, DAG guardrails, and PR DoR/DoD. |
| Coding Standards | [CODING_STANDARDS.md](../11-project-management/CODING_STANDARDS.md) | **Active (Wave 7)** | Proposed Python/Django, strict TypeScript/Next.js, PostgreSQL naming/constraint/RLS templates, `/api/v1/` standards, security coding rules, and Git workflow conventions. |
| Release Management | [RELEASE_MANAGEMENT.md](../11-project-management/RELEASE_MANAGEMENT.md) | **Active (Wave 7)** | Provider-neutral environments, CI/staging/prod workflow, SemVer policy, expand-and-contract migrations prohibiting destructive `DOWN` rollbacks, smoke gates, and incident recovery authority. |
| Pilot Rollout Plan | [PILOT_ROLLOUT_PLAN.md](../11-project-management/PILOT_ROLLOUT_PLAN.md) | **Active (Wave 7)** | Indian college/university pilot selection, provisioning, MVP asset `.csv`/`.xlsx` migration workflow, role training, UAT, canonical KPIs, and Go / Conditional Go / No-Go gates. |
| Production Readiness Checklist | [PRODUCTION_READINESS_CHECKLIST.md](../11-project-management/PRODUCTION_READINESS_CHECKLIST.md) | **Active (Wave 7)** | 24-domain (`43`-item) launch verification checklist (`NOT STARTED` / `BLOCKED`, zero unverified passes) plus executive Product Owner, Engineering, Security/Legal & SRE sign-off gate. |
| Final Documentation Audit | [DOCUMENTATION_FINAL_AUDIT.md](../11-project-management/DOCUMENTATION_FINAL_AUDIT.md) | **Active (Wave 7)** | Complete Waves 1–7 consistency audit covering product, architecture, 81-table schema, security, APIs, commercial neutrality, deployment, minor wording variances, and unresolved decisions. |
| Governance Decision Register | [GOVERNANCE_DECISION_REGISTER.md](../11-project-management/GOVERNANCE_DECISION_REGISTER.md) | **Active (`2026-12-07` Synced; `2026-11-27` Snapshot Preserved)** | Wave-7 `2026-11-27` historical snapshot (`GOV-001`–`GOV-035`: `12 APPROVED`, `8 PENDING` [Partial PO/Eng Approval], `15 PENDING SPECIALIST REVIEW` authorizing `PHASE-0`); current governance status: `GOV-001`–`GOV-038` (**`15 APPROVED`**, **`8 PENDING` [Partial PO/Eng Approval]**, **`15 PENDING SPECIALIST REVIEW`** — incl. `GOV-038` `2026-12-05`; `GOV-003` overall `PENDING` w/ `2026-11-27` independent add-ons & `2026-12-01` non-retired `max_assets` counting rule approved; `GOV-006` overall `PENDING SPECIALIST REVIEW` w/ `2026-11-27` PO `tax_exclusive` / `tax_inclusive = false` & itemized GST approved while CA review stays outstanding). |

---

## 5. Planned Documentation Registry

### 00 — Project Foundation (`docs/00-project-foundation/`)

| Document | Path | Purpose & Scope | PRD Ref | Dependencies | Wave | Status |
|---|---|---|---|---|---|---|
| Project Overview | [PROJECT_OVERVIEW.md](./PROJECT_OVERVIEW.md) | Concise executive & technical brief: unified platform vision, 3-module synergy, commercial model, target market, non-goals | Sec 1–4, 7, 21 | Master PRD, ADRs | Wave 1 | **Active (Wave 1 Complete)** |
| Master PRD Canonical Ref | [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) | Canonical Master PRD retained at `docs/` root per `ADR-001` (no duplicate `MASTER_PRD.md`) | Sec 1–25 | — | Wave 0 | **Active (Source of Truth)** |
| Documentation Index | [DOCUMENTATION_INDEX.md](./DOCUMENTATION_INDEX.md) | Master registry, source-of-truth precedence, ADR tracker, dependency map, creation order | All | Master PRD | Wave 0 / Wave 1 | **Active (Updated)** |
| Architecture Decisions (ADRs) | [ARCHITECTURE_DECISIONS.md](./ARCHITECTURE_DECISIONS.md) | Formal ADR log (`ADR-001`–`ADR-012`) resolving audit ambiguities and cross-cutting design choices | Sec 3–24 | Master PRD | Wave 1 | **Active (Pending Sign-Off on Proposed ADRs)** |

### 01 — System & Multi-Tenant Architecture (`docs/01-architecture/`)

| Document | Path | Purpose & Scope | PRD Ref | Dependencies | Wave | Status |
|---|---|---|---|---|---|---|
| System Architecture | [SYSTEM_ARCHITECTURE.md](../01-architecture/SYSTEM_ARCHITECTURE.md) | Modular monolith runtime topology, Django app boundaries, Next.js + DRF + Celery + Redis + S3 data flows | Sec 8 | ADRs | Wave 2 | **Active (Wave 2 Complete)** |
| Module Dependencies | [MODULE_DEPENDENCIES.md](../01-architecture/MODULE_DEPENDENCIES.md) | Strict import/service boundaries across shared core, `LabOps`, `ResearchOps`, `IndustryOps`, `analytics`, `integrations` | Sec 5, 11 | System Arch | Wave 2 | **Active (Wave 2 Complete)** |
| Multi-Tenancy Specification | [MULTI_TENANCY_SPECIFICATION.md](../01-architecture/MULTI_TENANCY_SPECIFICATION.md) | Tenant model, university multi-campus & `institution_relationships` governance, Django middleware/queryset scoping, PostgreSQL RLS session variables, Platform Control Plane rules | Sec 9 | ADRs | Wave 2 | **Active (Wave 2 Complete)** |
| Integration Architecture | [INTEGRATION_ARCHITECTURE.md](../01-architecture/INTEGRATION_ARCHITECTURE.md) | Cross-module FK contracts, transactional outbox table & Celery dispatcher, idempotent event handlers, domain event catalog & 5 end-to-end flows | Sec 5, 11.4 | Module Deps, Multi-Tenancy | Wave 2 | **Active (Wave 2 Complete)** |

### 02 — Database Architecture (`docs/02-database/`)

| Document | Path | Purpose & Scope | PRD Ref | Dependencies | Wave | Status |
|---|---|---|---|---|---|---|
| Database Design | [DATABASE_DESIGN.md](../02-database/DATABASE_DESIGN.md) | PostgreSQL 16 conventions (UUIDv7 PKs, paise money, Decimal quantities, RLS policies, indexing, soft-delete vs. archival rules, pooling, migrations) | Sec 10.1 | Multi-Tenancy, ADRs | Wave 3 | **Active (Wave 3 Complete)** |
| ER Diagram | [ER_DIAGRAM.md](../02-database/ER_DIAGRAM.md) | 12 Mermaid ERDs across Shared Core, LabOps, ResearchOps, IndustryOps, cross-module links, and unified overview | Sec 10.2–10.6 | Database Design | Wave 3 | **Active (Wave 3 Complete)** |
| Data Dictionary | [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) | Authoritative table-by-table, column-by-column definitions (types, nullability, defaults, checks, classification) covering all 81 tables | Sec 10.2–10.8 | Database Design | Wave 3 | **Active (Wave 3 Complete)** |
| Database Constraints | [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md) | Composite tenant-safe FKs, unique constraints, `btree_gist` booking `EXCLUDE` DDL, immutable ledger triggers, asset/subscription/RLS policies | Sec 9.3, 10.7 | Data Dictionary | Wave 3 | **Active (Wave 3 Complete)** |

### 03 — Security, Auth & Privacy (`docs/03-security/`)

| Document | Path | Purpose & Scope | PRD Ref | Dependencies | Wave | Status |
|---|---|---|---|---|---|---|
| Authentication & Authorization | [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md) | Invite login, JWT lifecycle, rotation/revocation, `HttpOnly` cookie/CSRF strategy, MFA policy, tenant switching, full 15-role RBAC permission matrix & overrides | Sec 3.3, 13.1–13.2 | Multi-Tenancy, Data Dictionary | Wave 3 | **Active (Wave 3 Complete)** |
| Security Specification | [SECURITY_SPECIFICATION.md](../03-security/SECURITY_SPECIFICATION.md) | 30-section threat model, CSRF/XSS/SSRF, QR URL auth resolution, signed S3 URLs, file validation/AV scanning, rate limits, 9 concrete attack mitigations | Sec 6.3, 13.3 | Auth & Authz, DB Constraints | Wave 3 | **Active (Wave 3 Complete)** |
| Data Privacy | [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md) | India DPDP Act 2023 & Rules 2025 alignment, data retention/export/erasure/termination workflows, subprocessor register, legal review boundaries | Sec 2.4, 13.4 | Security Spec | Wave 3 | **Active (Wave 3 Complete)** |

### 04 — Core Product Modules (`docs/04-modules/`)

| Document | Path | Purpose & Scope | PRD Ref | Dependencies | Wave | Status |
|---|---|---|---|---|---|---|
| LabOps Specification | [LABOPS_SPECIFICATION.md](../04-modules/LABOPS_SPECIFICATION.md) | Lab registry, assets, QR lifecycle, transfers/assignments, maintenance tickets & expenses, calibration, immutable stock ledger, suppliers, bookings, CSV/Excel import, dashboard KPIs (`PSC-01`–`PSC-02`) | Sec 4.1A, 6.3, 10.3 | Data Dict, Auth, Integration Arch | Wave 4 | **Active (Wave 4 Complete)** |
| ResearchOps Specification | [RESEARCHOPS_SPECIFICATION.md](../04-modules/RESEARCHOPS_SPECIFICATION.md) | Faculty & student profiles, unified projects, guide allocation, milestones, funding ledger, publications, patents, innovation & prototypes, dashboard KPIs (`PSC-03`–`PSC-05`) | Sec 4.1B, 10.4 | Data Dict, Auth, Integration Arch | Wave 4 | **Active (Wave 4 Complete)** |
| IndustryOps Specification | [INDUSTRYOPS_SPECIFICATION.md](../04-modules/INDUSTRYOPS_SPECIFICATION.md) | Companies, contacts, interactions, MoUs & expiry tracking, officer-managed internships, visits, sponsored projects, expert sessions, outcomes, dashboard KPIs (`PSC-06`–`PSC-08`) | Sec 4.1C, 10.5 | Data Dict, Auth, Integration Arch | Wave 4 | **Active (Wave 4 Complete)** |

### 05 — API Architecture (`docs/05-api/`)

| Document | Path | Purpose & Scope | PRD Ref | Dependencies | Wave | Status |
|---|---|---|---|---|---|---|
| API Specification | [API_SPECIFICATION.md](../05-api/API_SPECIFICATION.md) | Canonical `/api/v1/` endpoint catalog across all modules & Platform Control Plane, cross-module workflows, JSON examples, Schema & Proposed Permission registers | Sec 12 | Module Specs, Auth, Data Dict | Wave 5 | **Active (Wave 5 Complete)** |
| API Error Handling | [API_ERROR_HANDLING.md](../05-api/API_ERROR_HANDLING.md) | Standard error envelope, HTTP status mapping, validation/entitlement/tenancy error codes, safe-disclosure & retry guidance | Sec 12.5 | API Spec | Wave 5 | **Active (Wave 5 Complete)** |
| API Versioning | [API_VERSIONING.md](../05-api/API_VERSIONING.md) | URL versioning (`/api/v1/`), compatibility rules, deprecation/sunset headers, OpenAPI/TypeScript contract sync | Sec 12 | API Spec | Wave 5 | **Active (Wave 5 Complete)** |

### 06 — Business Logic, Billing & Notifications (`docs/06-business/`)

| Document | Path | Purpose & Scope | PRD Ref | Dependencies | Wave | Status |
|---|---|---|---|---|---|---|
| Business Logic Specification | [BUSINESS_LOGIC_SPECIFICATION.md](../06-business/BUSINESS_LOGIC_SPECIFICATION.md) | 25 platform/module lifecycles, role governance matrix, 5 cross-module workflows (`A`–`E`), booking conflict rules, inventory ledger balances, `PSC-01`–`PSC-09` registry | Sec 4, 5, 10.7, 22 | Module Specs, DB Constraints | Wave 4 | **Active (Wave 4 Complete)** |
| Subscription & Billing Specification | [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md) | Mandatory all-in-one annual plans, configurable limits & student seat rules, GST/invoices, manual bank transfer verification, configurable grace period, non-destructive expiry & restoration (`PSC-09`) | Sec 7, 14 | Business Logic, Data Dict | Wave 4 | **Active (Wave 4 Complete)** |
| Notification Specification | [NOTIFICATION_SPECIFICATION.md](../06-business/NOTIFICATION_SPECIFICATION.md) | 44 event triggers across Platform/Billing/LabOps/ResearchOps/IndustryOps, outbox delivery, recipient resolution, in-app & email templates, preferences, deduplication | Sec 16 | Integration Arch, Module Specs | Wave 5 | **Active (Wave 5 Complete)** |

### 07 — Frontend & Design System (`docs/07-frontend/`)

| Document | Path | Purpose & Scope | PRD Ref | Dependencies | Wave | Status |
|---|---|---|---|---|---|---|
| UI/UX Specification | [UI_UX_SPECIFICATION.md](../07-frontend/UI_UX_SPECIFICATION.md) | Information architecture, role-based dashboards & experiences, navigation, module pages & states, mobile QR/maintenance flows, shared UX & destructive patterns | Sec 6 | Module Specs, Auth, API Spec | Wave 5 | **Active (Wave 5 Complete)** |
| Design System | [DESIGN_SYSTEM.md](../07-frontend/DESIGN_SYSTEM.md) | Provisional (`PROPOSED`) Tailwind CSS & `shadcn/ui` tokens, 29 reusable UI primitives + Recharts wrappers, subtle module accents, WCAG 2.2 AA target | Sec 6.2, 8.2 | UI/UX Spec | Wave 5 | **Active (Wave 5 Complete)** |
| Frontend Architecture | [FRONTEND_ARCHITECTURE.md](../07-frontend/FRONTEND_ARCHITECTURE.md) | Next.js App Router layout, canonical routes, SSR cookie forwarding, CSRF, TanStack Query, state management, performance & PWA rules | Sec 8.2, 8.5 | API Spec, Auth | Wave 5 | **Active (Wave 5 Complete)** |

### 08 — Analytics & Reporting (`docs/08-analytics/`)

| Document | Path | Purpose & Scope | PRD Ref | Dependencies | Wave | Status |
|---|---|---|---|---|---|---|
| Analytics & Reporting Specification | [ANALYTICS_REPORTING_SPECIFICATION.md](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md) | Unified + module KPIs, 38-metric dictionary (formulas, tables, permissions), CSV/PDF reporting, formula-injection sanitization, Redis caching | Sec 15, 17.5 | Data Dict, Module Specs, Auth | Wave 5 | **Active (Wave 5 Complete)** |

### 09 — Quality, Testing & Performance (`docs/09-quality/`)

| Document | Path | Purpose & Scope | PRD Ref | Dependencies | Wave | Status |
|---|---|---|---|---|---|---|
| Testing Strategy | [TESTING_STRATEGY.md](../09-quality/TESTING_STRATEGY.md) | Unit, integration, real-PostgreSQL `FORCE RLS` isolation, permission matrix, state-machine, concurrency, security, Playwright E2E, and CI test gates | Sec 9.3, 17, 20 | API Spec, Security Spec | Wave 6 | **Active (Wave 6 Complete)** |
| Acceptance Criteria | [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md) | Traceable MVP acceptance criteria per module (`AC-PLT-*`, `AC-LAB-*`, `AC-RES-*`, `AC-IND-*`), cross-module workflows (`A`–`E`), subscription readiness, and pilot gates | Sec 17, 20, 25 | Module Specs, Billing, Analytics | Wave 6 | **Active (Wave 6 Complete)** |
| Performance Requirements | [PERFORMANCE_REQUIREMENTS.md](../09-quality/PERFORMANCE_REQUIREMENTS.md) | Proposed API latency budgets, pagination/query limits, PgBouncer & index plans, dashboard caching, Celery queue SLAs, and storage/file limits | Sec 6.2, 8.2, 19 | System Arch, Analytics | Wave 6 | **Active (Wave 6 Complete)** |

### 10 — Deployment & Infrastructure (`docs/10-deployment/`)

| Document | Path | Purpose & Scope | PRD Ref | Dependencies | Wave | Status |
|---|---|---|---|---|---|---|
| Deployment Architecture | [DEPLOYMENT_ARCHITECTURE.md](../10-deployment/DEPLOYMENT_ARCHITECTURE.md) | Local/Dev/Staging/Prod topology (India region), Next.js + DRF + PostgreSQL 16 + PgBouncer + Redis + Celery worker/beat + S3 + CI/CD (`UNRESOLVED` vendor choices flagged) | Sec 8.2, 19 | System Arch, Security Spec | Wave 6 | **Active (Wave 6 Complete)** |
| Environment Configuration | [ENVIRONMENT_CONFIGURATION.md](../10-deployment/ENVIRONMENT_CONFIGURATION.md) | Placeholder env var registry, secrets rotation, same-origin cookie/CSRF/TLS settings, PgBouncer/DB role separation, and fail-fast startup guards | Sec 13.3, 19 | Deployment Arch | Wave 6 | **Active (Wave 6 Complete)** |
| Backup & Disaster Recovery | [BACKUP_DISASTER_RECOVERY.md](../10-deployment/BACKUP_DISASTER_RECOVERY.md) | Proposed RPO/RTO targets, encrypted PostgreSQL PITR & S3 backups, DB/S3 skew reconciliation, 12 disaster scenarios, expand/contract rollback, and SEV-1–4 drills | Sec 13.3, 19.3 | Deployment Arch, Privacy | Wave 6 | **Active (Wave 6 Complete)** |

### 11 — Project Management & Engineering Governance (`docs/11-project-management/`)

| Document | Path | Purpose & Scope | PRD Ref | Dependencies | Wave | Status |
|---|---|---|---|---|---|---|
| Implementation Roadmap | [IMPLEMENTATION_ROADMAP.md](../11-project-management/IMPLEMENTATION_ROADMAP.md) | 11 dependency-ordered phases (`Phase 0`–`Phase 10`), critical path, parallel streams, P0 vs P1/P2 scope, and approval blockers (no fixed calendar commitments) | Sec 17, 18, 22 | Acceptance Criteria, ADRs | Wave 7 | **Active (Wave 7 Complete)** |
| Epics & User Stories | [EPICS_USER_STORIES.md](../11-project-management/EPICS_USER_STORIES.md) | `12` domain epics and `50` traceable `Given/When/Then` user stories (`US-*`) across P0/P1/P2 with security/failure scenarios | Sec 4–20 | Module, API, QA Specs | Wave 7 | **Active (Wave 7 Complete)** |
| Sprint Plan | [SPRINT_PLAN.md](../11-project-management/SPRINT_PLAN.md) | Illustrative non-binding `7`-sprint sequence under hypothetical 4-person staffing assumptions, MVP path, blockers, and change control | Sec 17, 23 | Roadmap, Epics | Wave 7 | **Active (Wave 7 Complete)** |
| Development Guidelines | [DEVELOPMENT_GUIDELINES.md](../11-project-management/DEVELOPMENT_GUIDELINES.md) | Proposed repo blueprint (`backend/`, `frontend/`), Django/Next.js/PG 16 rules, RLS & DAG guardrails, PR DoR/DoD | Sec 8, 11.3, 23 | System Arch, Deployment | Wave 7 | **Active (Wave 7 Complete)** |
| Coding Standards | [CODING_STANDARDS.md](../11-project-management/CODING_STANDARDS.md) | Proposed Python/Django, strict TypeScript/Next.js, PostgreSQL naming/RLS, API `/api/v1/`, security, and Git standards | Sec 8, 12, 13 | Dev Guidelines, API Spec | Wave 7 | **Active (Wave 7 Complete)** |
| Release Management | [RELEASE_MANAGEMENT.md](../11-project-management/RELEASE_MANAGEMENT.md) | Provider-neutral environments, CI/staging/prod promotion, SemVer, expand-and-contract migrations, smoke safety & rollback | Sec 19, 25 | Deployment, Backup/DR | Wave 7 | **Active (Wave 7 Complete)** |
| Pilot Rollout Plan | [PILOT_ROLLOUT_PLAN.md](../11-project-management/PILOT_ROLLOUT_PLAN.md) | Indian institutional pilot selection, onboarding, MVP asset CSV/XLSX migration, role training, UAT, Go/Conditional Go/No-Go gates | Sec 17, 20, 21 | Analytics, Billing, Privacy | Wave 7 | **Active (Wave 7 Complete)** |
| Production Readiness Checklist | [PRODUCTION_READINESS_CHECKLIST.md](../11-project-management/PRODUCTION_READINESS_CHECKLIST.md) | 24-domain (`43`-item) verification matrix (`NOT STARTED` / `BLOCKED`, zero unverified passes) + executive Go-Live approval gate | Sec 19, 20, 25 | Waves 1–6, Roadmap | Wave 7 | **Active (Wave 7 Complete)** |
| Final Documentation Audit | [DOCUMENTATION_FINAL_AUDIT.md](../11-project-management/DOCUMENTATION_FINAL_AUDIT.md) | Cross-wave consistency audit across Waves 1–7 covering product, tenancy, DB, security, API, commercial, and doc integrity | All Sections | Complete Docs Suite | Wave 7 | **Active (Wave 7 Complete)** |
| Governance Decision Register | [GOVERNANCE_DECISION_REGISTER.md](../11-project-management/GOVERNANCE_DECISION_REGISTER.md) | Canonical governance resolution tracker for `GOV-001`–`GOV-038` (`15 APPROVED`, `8 PENDING [Partial PO/Eng Approval]`, `15 PENDING SPECIALIST REVIEW`, incl. `GOV-036`, `GOV-037`, `GOV-038` [`2026-12-05`], `GOV-003` add-ons [`2026-11-27`] & non-retired `max_assets` counting rule [`2026-12-01`] w/ overall `PENDING`, and `GOV-006` PO `tax_exclusive` [`tax_inclusive=false`, itemized GST, `2026-11-27`] w/ CA review `PENDING SPECIALIST REVIEW`) | Sec 7, 13, 19, 24 | Final Audit, ADRs | Wave 7 | **Active (`2026-12-07` Synced)** |
| Phase 0 Runtime Verification Report | [PHASE_0_RUNTIME_VERIFICATION_REPORT.md](../11-project-management/PHASE_0_RUNTIME_VERIFICATION_REPORT.md) | Empirical Phase-0 verification ledger covering host environment, PostgreSQL/Redis/PgBouncer runtime status, Playwright desktop/mobile E2E, CI audit, and `PHASE-1` hold recommendation | Sec 8, 9, 17 | Roadmap, Checklist, CI | Phase 0 | **Closed (`2026-11-28` Historical Baseline; Resolved via CI)** |
| Phase 1 Progress Report | [PHASE_1_PROGRESS_REPORT.md](../11-project-management/PHASE_1_PROGRESS_REPORT.md) | Dockerless database/Redis strategy comparison, `15`-table Tier 1–3 schema & `FORCE RLS` implementation ledger, offline check metrics, and live PG 16 CI exit gates | Sec 9, 10, 17 | Roadmap, Checklist, Data Dict | Phase 1 | **Closed (`2026-11-29`)** |
| Phase 1 Architecture & Security Audit | [PHASE_1_ARCHITECTURE_SECURITY_AUDIT.md](../11-project-management/PHASE_1_ARCHITECTURE_SECURITY_AUDIT.md) | Pre-Phase-2 adversarial architecture, schema, PostgreSQL security, auth, and audit logging review identifying `C-01`, `H-01`–`H-05`, and `M-01`–`M-07` | Sec 9, 10, 13, 17 | Progress Report, DB Specs | Phase 1 | **Closed (`2026-11-29` Remediated)** |
| Phase 1 Remediation Report | [PHASE_1_REMEDIATION_REPORT.md](../11-project-management/PHASE_1_REMEDIATION_REPORT.md) | Full trace of confirmed audit findings (`C-01`, `H-01`–`H-05`, `M-01`–`M-07`), code/migration fixes, offline regression results, and CI updates | Sec 9, 10, 13, 17 | Audit Report, CI Workflow | Phase 1 | **Closed (`2026-11-29`)** |
| Phase 1 GitHub CI Execution Report | [PHASE_1_GITHUB_CI_EXECUTION_REPORT.md](../11-project-management/PHASE_1_GITHUB_CI_EXECUTION_REPORT.md) | Authoritative GitHub Actions Run `46237235233` execution ledger (`PG 16.16`, `RLS`, `rollback`, `Redis 7.4.12`, `Playwright 8/8`, `Gitleaks`), syncing checklist status | Sec 9, 10, 17 | Roadmap, Checklist, CI | Phase 1 | **Closed (`2026-11-29` `PASS`)** |
| Phase 2 Progress Report | [PHASE_2_PROGRESS_REPORT.md](../11-project-management/PHASE_2_PROGRESS_REPORT.md) | Phase-2 Auth, TOTP MFA, 15-Role RBAC (`ScopeResolver`, `DENY`-wins overrides), Organization Admin & Platform Control Plane implementation ledger, remediation sync, `92%` offline coverage & verification status | Sec 4, 5, 11, 12 | Roadmap, Checklist, Audit Report | Phase 2 | **Closed (`2026-11-29` Verified in CI Run `46287152110`)** |
| Phase 2 Security & Architecture Audit | [PHASE_2_SECURITY_ARCHITECTURE_AUDIT.md](../11-project-management/PHASE_2_SECURITY_ARCHITECTURE_AUDIT.md) | Independent pre-push security audit across Auth/MFA/CSRF, RBAC/`ScopeResolver` escalation boundaries, DB/PG16 migrations (`accounts/0003`, `permissions/0005`), SSR session refresh & frontend error gates | Sec 4, 5, 9, 10, 13 | Progress Report, Checklist, Auth Spec | Phase 2 | **Closed (`2026-11-29` Remediated & CI Verified)** |
| Phase 2 Security Remediation Report | [PHASE_2_SECURITY_REMEDIATION_REPORT.md](../11-project-management/PHASE_2_SECURITY_REMEDIATION_REPORT.md) | Cycle-1 finding-by-finding remediation ledger closing `P2-PUSH-C01`–`C05`, `P2-PUSH-H01`–`H10`, and security Medium/Low defects with regression suites | Sec 4, 5, 9, 10, 13 | Audit Report, Roadmap, Checklist | Phase 2 | **Superseded by Targeted Remediation & Closure (`PASS`)** |
| Phase 2 Final Independent Security Audit | [PHASE_2_FINAL_INDEPENDENT_SECURITY_AUDIT.md](../11-project-management/PHASE_2_FINAL_INDEPENDENT_SECURITY_AUDIT.md) | Completely independent 6-domain adversarial post-remediation audit identifying `AUDIT-CRITICAL-01`–`02`, `AUDIT-MED-01`–`04`, and `AUDIT-LOW-01`–`04` (`HOLD` baseline -> addendum synced post-remediation) | Sec 4, 5, 9, 10, 13 | Cycle-1 Remediation Report, Code & CI | Phase 2 | **`HOLD` Historical Baseline (Resolved & CI Verified)** |
| Phase 2 Targeted Security Remediation Report | [PHASE_2_TARGETED_REMEDIATION_REPORT.md](../11-project-management/PHASE_2_TARGETED_REMEDIATION_REPORT.md) | Post-audit remediation ledger closing `AUDIT-CRITICAL-01`–`02`, `AUDIT-MED-01`–`04`, `AUDIT-LOW-01`–`02`, and `AUDIT-LOW-04` primary items (`110/110` offline pre-push baseline; verified in PG 16 CI Run `46287152110`) | Sec 4, 5, 9, 10, 13 | Independent Audit, Roadmap, Checklist | Phase 2 | **Closed (`2026-11-29` Verified in CI Run `46287152110`)** |
| Phase 2 Formal Closure Report | [PHASE_2_FORMAL_CLOSURE_REPORT.md](../11-project-management/PHASE_2_FORMAL_CLOSURE_REPORT.md) | Authoritative Phase-2 technical closure (`fae7321`, CI Run `46287152110` `4/4` jobs green), 12-domain assessment, doc-sync discrepancy log, deferrals, and specialist/launch boundary | Sec 4, 5, 9–13, 17 | Phase-2 Reports, Roadmap, Checklist | Phase 2 | **Closed (`2026-11-29` PO Approved `PASS`)** |
| Phase 3 Readiness Assessment | [PHASE_3_READINESS_ASSESSMENT.md](../11-project-management/PHASE_3_READINESS_ASSESSMENT.md) | Detailed `PHASE-3` scope (`Shared Platform Services & Commercial Governance`), `.importlinter` boundary analysis, `13` canonical DD tables (`+1` `api_idempotency_records`), API/FE/Celery specs, `M3.1`–`M3.6` milestones & open `GOV-*` dependencies | Sec 7, 8, 10–14, 16, 17 | Master PRD, Roadmap, Data Dict, API Spec | Phase 3 | **Closed Baseline (`2026-11-29` Implemented Locally)** |
| Phase 3 Progress Report | [PHASE_3_PROGRESS_REPORT.md](../11-project-management/PHASE_3_PROGRESS_REPORT.md) | Milestone-by-milestone `M3.1`–`M3.6` local delivery ledger & post-audit sync across outbox, documents, subscriptions, billing, notifications, exports, UI, OpenAPI & CI Stage 7a | Sec 7, 8, 10–14, 16 | Readiness Assessment, Roadmap, Checklist | Phase 3 | **Remediated Locally (`2026-11-30` Awaiting CI)** |
| Phase 3 Implementation Report | [PHASE_3_IMPLEMENTATION_REPORT.md](../11-project-management/PHASE_3_IMPLEMENTATION_REPORT.md) | Architectural and deliverable record covering `6` new backend apps + `PlatformUserPermission` (`30` total tables / `23` `FORCE RLS`), OpenAPI/TS sync, `23` compiled Next.js routes & CI Stage 7a | Sec 7, 8, 10–16 | API Spec, Data Dict, Frontend Arch | Phase 3 | **Remediated Locally (`2026-11-30` Awaiting CI)** |
| Phase 3 Security Review | [PHASE_3_SECURITY_REVIEW.md](../11-project-management/PHASE_3_SECURITY_REVIEW.md) | Phase-3 threat & control verification (`platform.*` RBAC, Tier-2 `REVOKE` + advisory locks, immutable GST invoices, `claim_outbox_batch` lockdown, `415` magic bytes, `CWE-1236` exports, `Idempotency-Key`, open `GOV-*` boundaries) | Sec 9, 10, 13, 14 | Security Spec, Privacy, Checklist | Phase 3 | **Post-Remediation Offline Verified (`2026-11-30`)** |
| Phase 3 Test Report | [PHASE_3_TEST_REPORT.md](../11-project-management/PHASE_3_TEST_REPORT.md) | Empirical post-remediation test execution ledger (`145` offline backend tests, `85.86%` Phase-3 coverage across `32` tests, Vitest `27/27`, `next build`, Playwright `26` listed specs, `11` staged PG 16 RLS suites) | Sec 9, 17 | Testing Strategy, Checklist, CI | Phase 3 | **Offline Verified Post-Remediation (`2026-11-30` Awaiting CI)** |
| Phase 3 Independent Adversarial Audit Report | [PHASE_3_INDEPENDENT_AUDIT_REPORT.md](../11-project-management/PHASE_3_INDEPENDENT_AUDIT_REPORT.md) | Read-only pre-push adversarial audit across DB/PG16, security, business logic, frontend & CI identifying `9` Critical (`C01`–`C09`), `11` High (`H01`–`H11`), `8` Medium (`M01`–`M08`) & `5` Low (`L01`–`L05`) findings | Sec 7–17 | Phase-3 Code, CI, Docs | Phase 3 | **`HOLD` Historical Baseline (Remediated)** |
| Phase 3 Remediation Report | [PHASE_3_REMEDIATION_REPORT.md](../11-project-management/PHASE_3_REMEDIATION_REPORT.md) | Finding-by-finding Cycle-1 remediation ledger across `C01`–`C09`, `H01`–`H11`, `M01`–`M08`, `L01`–`L05`, OpenAPI/TS resync, regression suites & doc synchronization | Sec 7–17 | Independent Audit Report, CI, Docs | Phase 3 | **Superseded by Final Targeted Remediation** |
| Phase 3 Post-Remediation Audit Report | [PHASE_3_POST_REMEDIATION_AUDIT_REPORT.md](../11-project-management/PHASE_3_POST_REMEDIATION_AUDIT_REPORT.md) | Cycle-1 post-remediation report superseded by independent verification finding residual PG16/CI regressions | Sec 7–17 | Remediation Report, Code & CI | Phase 3 | **Superseded (`HOLD` in Final Independent Verification)** |
| Phase 3 Final Independent Verification Report | [PHASE_3_FINAL_INDEPENDENT_VERIFICATION.md](../11-project-management/PHASE_3_FINAL_INDEPENDENT_VERIFICATION.md) | Independent adversarial verification ledger across all `33` findings exposing `14` remaining PG16/CI/security/UI gaps (`C02`, `C05`–`C09`, `H06`, `H09`, `M05`, `M07`–`M08`, `L01`–`L02`, `L05`) | Sec 7–17 | Remediation Report, Code & CI | Phase 3 | **`HOLD` Historical Baseline (Resolved & Re-Audited)** |
| Phase 3 Final Targeted Remediation Report | [PHASE_3_FINAL_TARGETED_REMEDIATION_REPORT.md](../11-project-management/PHASE_3_FINAL_TARGETED_REMEDIATION_REPORT.md) | Final targeted remediation ledger closing all `14` verification items (`C02`, `C05`–`C09`, `H06`, `H09`, `M05`, `M07`–`M08`, `L01`–`L02`, `L05`), OpenAPI/`v1.ts` sync & doc alignment (`155` pytest, `28` Vitest, `23` Next routes) | Sec 7–17 | Final Independent Verification, CI, Docs | Phase 3 | **Closed (`2026-11-30` Offline Verified)** |
| Phase 3 Final Post-Remediation Audit Report | [PHASE_3_FINAL_POST_REMEDIATION_AUDIT_REPORT.md](../11-project-management/PHASE_3_FINAL_POST_REMEDIATION_AUDIT_REPORT.md) | Two-pass independent audit by separate Backend (`5c0a81c5`) & Frontend/Docs (`e2fa3dba`) `research` subagents confirming resolution of all `14` items (`CONDITIONAL PASS` awaiting remote PG16/Redis/Playwright CI) | Sec 7–17 | Final Targeted Remediation, Code & CI | Phase 3 | **Closed (`2026-11-30` Verified via CI Run `46480466827`)** |
| Phase 3 Release Execution Report | [PHASE_3_RELEASE_EXECUTION_REPORT.md](../11-project-management/PHASE_3_RELEASE_EXECUTION_REPORT.md) | Authorized `origin/main` release ledger (`7100b589` -> `471a8d87`, CI Run `46480466827` `4/4` jobs green on PG 16.16, Redis 7, Playwright `26` specs & Gitleaks, `0` prod deploy) | Sec 7–25 | CI Run `46480466827`, Checklist | Phase 3 | **Completed (`2026-11-30` `PASS`)** |
| Phase 3 Formal Closure Report | [PHASE_3_FORMAL_CLOSURE_REPORT.md](../11-project-management/PHASE_3_FORMAL_CLOSURE_REPORT.md) | Authoritative Phase-3 technical closure (`471a8d87`, CI Run `46480466827` `4/4` jobs green), technical verification, `33`-finding audit closure, preserved `GOV-*` boundaries & `PHASE-4` handoff gate | Sec 7–25 | Release Report, Roadmap, Governance | Phase 3 | **Closed (`2026-12-01` `PASS`)** |
| Phase 4 Readiness Assessment & Execution Plan | [PHASE_4_READINESS_ASSESSMENT.md](../11-project-management/PHASE_4_READINESS_ASSESSMENT.md) | `PHASE-4` (`LabOps MVP`) readiness assessment, `GOV-036`/`037`/`003` approvals, `M4.1`–`M4.7` execution plan, `15` mandatory controls & specialist gates (`M4.1`–`M4.6` merged to `main`; `M4.7` implemented locally pending CI) | Sec 4.1A, 6, 10.3, 17 | Phase-3 Closure, Roadmap, Governance, LabOps Spec | Phase 4 | **Active (`M4.7` CI Pending)** |
| M4.5 & M4.6 Final Integration & Release Report | [M4_5_M4_6_FINAL_RELEASE_REPORT.md](../11-project-management/M4_5_M4_6_FINAL_RELEASE_REPORT.md) | Integrated M4.5 (`9981f73`) + M4.6 (`47c53d9`) engineering & CI verification ledger (`READY FOR INDEPENDENT REVIEW`, HOLD on merge & M4.7) | Sec 4.1A, 8, 9, 10, 17 | Roadmap, Checklist, LabOps & API Specs | Phase 4 (`M4.5`–`M4.6`) | **Active (`2026-12-06` Updated)** |
| M4.5 & M4.6 Targeted Security Remediation Report | [M4_5_M4_6_SECURITY_REMEDIATION_REPORT.md](../11-project-management/M4_5_M4_6_SECURITY_REMEDIATION_REPORT.md) | Author-side security remediation ledger closing `M45-REV-01`, `M45-SEC-01`–`02`, `M46-REV-01`–`04`, `M46-REL-01`, and `M46-SEC-01` (document auth fail-closed + mixed link checks, Celery duplicate-delivery safety, XML DTD/ENTITY & zip-bomb checks, FE idempotency & E2E) | Sec 9, 10, 13, 17 | Release Report, Security & API Specs | Phase 4 (`M4.5`–`M4.6`) | **Active (`2026-12-06` Updated)** |
| M4.5 & M4.6 Final Owner Sign-Off Record | [M4_5_M4_6_FINAL_OWNER_SIGNOFF.md](../11-project-management/M4_5_M4_6_FINAL_OWNER_SIGNOFF.md) | Owner release verification, CI audit matrix, `GOV-001`–`038` compliance record, 4-bucket readiness breakdown & unchecked manual sign-off checklist (`Not Independent Third-Party Security Approval`) | Sec 4.1A, 9, 10, 17 | Release Report, Security Remediation, Checklist | Phase 4 (`M4.5`–`M4.6`) | **Active (`2026-12-06` Handover)** |
| M4.7 Implementation Plan (`AC-LAB-10` & Closure) | [M4_7_IMPLEMENTATION_PLAN.md](../11-project-management/M4_7_IMPLEMENTATION_PLAN.md) | Dependency-ordered M4.7 execution plan for basic scoped dashboard (`GET /api/v1/labops/dashboard/`, `11` §3.8 cards per `GOV-037`, central `GOV-013` setting w/ `400` override rejection), OpenAPI/TS sync, E2E & Phase-4 closure report (`IMPLEMENTED LOCALLY — CI PENDING`) | Sec 4.1A, 6, 8, 9, 17 | LabOps Spec §3.8, Acceptance Criteria, Readiness | Phase 4 (`M4.7`) | **Implemented Locally (`2026-12-07`)** |
| M4.7 Code Review Remediation Report | [M4_7_CODE_REVIEW_REMEDIATION_REPORT.md](../11-project-management/M4_7_CODE_REVIEW_REMEDIATION_REPORT.md) | Remediation ledger closing `M47-CR-01`–`06` (service-scoped `assertNumQueries(8)`, canonical `GOV-015`-compliant FE gates, PG16/E2E boundary expansion, single date alert + paginated filters, utilization/UTC clarity, branch coverage & CRLF findings) | Sec 4.1A, 8, 9, 10, 17 | M4.7 Plan, API Spec, Phase-4 Closure Report | Phase 4 (`M4.7`) | **Remediated Locally (`2026-12-07` — CI Pending)** |
| Phase 4 Closure & Verification Report | [PHASE_4_FORMAL_CLOSURE_REPORT.md](../11-project-management/PHASE_4_FORMAL_CLOSURE_REPORT.md) | Authoritative `M4.1`–`M4.7` Phase-4 verification & honest solo-founder release status (`HOLD — M4.7 REMEDIATED LOCALLY; OWNER REVIEW & REMOTE CI PENDING`), preserved `GOV-*` blockers & production gate | Sec 4.1A, 7–25 | Roadmap, Governance, CI, Checklist | Phase 4 | **Active (`2026-12-07` — CI Pending)** |
| M4.7 Final Owner Review Report | [M4_7_FINAL_OWNER_REVIEW.md](../11-project-management/M4_7_FINAL_OWNER_REVIEW.md) | Final pre-push owner review ledger covering HEAD commits, governance reconciliation (`GOV-003`/`GOV-006` partial approvals preserved), `M47-CR-01`–`06` status, local vs pending CI checks, and push authorization readiness (`READY FOR OWNER PUSH AUTHORIZATION — REMOTE CI NOT YET VERIFIED`) | Sec 4.1A, 7–25 | M4.7 Remediation Report, Phase-4 Closure, Governance | Phase 4 (`M4.7`) | **Active (`2026-12-07` — Push Pending)** |
| M4.7 CI Failure Remediation Report | [M4_7_CI_FAILURE_REMEDIATION_REPORT.md](../11-project-management/M4_7_CI_FAILURE_REMEDIATION_REPORT.md) | Investigation & local remediation ledger for CI Run `#96` (`47738043268`) `test_phase4_m47_postgres.py` failures (`TypeError` on `_create_session_for_user` + `AttributeError` on `_cleanup_tenants`), offline unit regression locks, static/FE verification & PG16/E2E local infra blockers (`REMEDIATION PARTIALLY COMPLETE — BLOCKERS REMAIN`) | Sec 4.1A, 8, 9, 10, 17 | M4.7 Owner Review, CI Run `#96`, M4.7 PG & Unit Tests | Phase 4 (`M4.7`) | **Active (`2026-12-07` — PG16 Passed in Run `#97`)** |
| M4.7 Playwright Failure Remediation Report | [M4_7_PLAYWRIGHT_FAILURE_REMEDIATION_REPORT.md](../11-project-management/M4_7_PLAYWRIGHT_FAILURE_REMEDIATION_REPORT.md) | Root-cause investigation & local E2E remediation for CI Run `#97` (`47810435972`) `phase4-m47-labops.spec.ts` failures (excluding `#__next-route-announcer__` from app alert assertion + reusing `primary_campus_id` with isolated Dept to respect `MAX_CAMPUSES=3` under `--repeat-each=3`), offline BE/FE verification & remote E2E pending (`REMEDIATION COMPLETE — LOCAL VERIFICATION PASSED — REMOTE CI PENDING`) | Sec 4.1A, 8, 9, 10, 17 | CI Run `#97`, `phase4-m47-labops.spec.ts`, `auth.ts` | Phase 4 (`M4.7`) | **Active (`2026-12-07` — Remote CI Pending)** |
| M5.1 Technical Design & Implementation Plan | [M5_1_IMPLEMENTATION_PLAN.md](../11-project-management/M5_1_IMPLEMENTATION_PLAN.md) | Verified Phase-5 `origin/main` (`d6eb1d68`) baseline, reconciled `GOV-004` quota wording, 15-table ResearchOps schema & ER map, Tier-3 `FORCE RLS`, composite FKs, append-only history/funding ledger hardening, core contracts, and open `GOV-*` boundaries | Sec 4.1B, 6, 8, 10.4, 17 | M5.0 Audit, Data Dict §5, Database Constraints, API Spec §5 | Phase 5 (`M5.1`) | **Merged (`PR #7`)** |
| M5.3 Teams, Guides & Documents Implementation Report | [M5_3_IMPLEMENTATION_REPORT.md](../11-project-management/M5_3_IMPLEMENTATION_REPORT.md) | M5.3 (`AC-RES-03`) audit gap matrix, ResearchOps team/guide/document service & DRF API contracts, shared document authorization adherence, OpenAPI/TS sync, M5.7 frontend workspace dependency note, local verification results & PG16 CI readiness | Sec 4.1B, 6, 8, 11 | Phase-5 Plan, API Spec §5.1, Acceptance Criteria | Phase 5 (`M5.3`) | **Merged (`PR #9` — CI `#128` `4/4`)** |
| M5.4 Milestones & Deadline Notifications Plan | [M5_4_IMPLEMENTATION_PLAN.md](../11-project-management/M5_4_IMPLEMENTATION_PLAN.md) | Stage 1 ResearchOps milestone/notification/Beat baseline audit (`0` DB schema gaps), lifecycle transition state graph, `7`-day approaching window, keyset cursor sweep & dedup key design (`{due_date}` cycle), scoped recipients, privacy & PG16 test plan | Sec 4.1B, 6, 8, 10.4, 17 | Phase-5 Plan, ResearchOps §4.5, Notification §3.3, API Spec §5.1 | Phase 5 (`M5.4`) | **Approved Design Baseline (`2026-12-10`)** |
| M5.4 Milestones & Deadline Notifications Implementation Report | [M5_4_IMPLEMENTATION_REPORT.md](../11-project-management/M5_4_IMPLEMENTATION_REPORT.md) | M5.4 (`AC-RES-04`) implementation & verification ledger covering milestone CRUD/transitions, Celery Beat sweep (`ms_due:{id}:7d:{due_date}` / `ms_over:{id}:{due_date}`), notification formatting & preference routing, Stage 5 review fixes & CI evidence | Sec 4.1B, 6, 8, 11 | M5.4 Plan, API Spec §5.1, Acceptance Criteria | Phase 5 (`M5.4`) | **Merged (`PR #10` — CI `#138` `4/4`)** |
| M5.5 Funding Ledger Technical Plan | [M5_5_IMPLEMENTATION_PLAN.md](../11-project-management/M5_5_IMPLEMENTATION_PLAN.md) | Stage 1 ResearchOps funding schema & service gap matrix (`0` schema defects; batch balance aggregation, subscription guards, integer paise & mandatory `Idempotency-Key` ledger API contracts, spec reconciliation) | Sec 4.1B, 6, 8, 10.4, 17 | Phase-5 Plan, ResearchOps §4.6, API Spec §5.2 | Phase 5 (`M5.5`) | **Approved Design Baseline (`2026-12-11`)** |
| M5.5 Funding Ledger Implementation Report | [M5_5_IMPLEMENTATION_REPORT.md](../11-project-management/M5_5_IMPLEMENTATION_REPORT.md) | M5.5 (`AC-RES-05`) implementation & verification ledger covering grant allocation/ledger endpoints, integer-paise balance arithmetic, strict budget/cash-in-hand config, PG16 immutability/idempotency/concurrency evidence & PR #11 CI `#146` `4/4` green status | Sec 4.1B, 6, 8, 11 | M5.5 Plan, API Spec §5.2, Acceptance Criteria | Phase 5 (`M5.5`) | **Merged (`PR #11`)** |
| M5.6 Publications, Patents & Innovation Plan | [M5_6_IMPLEMENTATION_PLAN.md](../11-project-management/M5_6_IMPLEMENTATION_PLAN.md) | Finalized M5.6 (`AC-RES-06`) technical design incorporating `PO-M56-01`–`PO-M56-06`: `0006` schema/constraint migration (`Patent` creator/verifier/`verified_at`, `updated_at`, normalized DOI/patent uniqueness, max-1 corresponding author), student co-author eligibility, verified patent prosecution vs `REJECTED -> SUBMITTED` resubmission, scoped faculty aggregation & document security fixes, dot-delimited audit actions | Sec 4.1B, 10.4, 12.3, 18 | ResearchOps §4.7–4.8, API Spec §5.2, Data Dict §5.10–5.14, Database Constraints | Phase 5 (`M5.6`) | **Approved Final Baseline (`PR #12` — `2026-12-11`)** |
| M5.6 Publications, Patents & Innovation Implementation Report | [M5_6_IMPLEMENTATION_REPORT.md](../11-project-management/M5_6_IMPLEMENTATION_REPORT.md) | M5.6 (`AC-RES-06`) implementation and verification ledger: migration `0006`, publications/authors/patents/innovation/prototypes, parent-first locking, approved PO decisions, OpenAPI/TS sync, exact-head PR CI Run `#169` (`48853128969`) `4/4` green, PR #13 squash merge `49d3fd50910c8d14cb19a12917d9f6055067a938`, and post-merge CI Run `#171` (`48933191715`) | Sec 4.1B, 6, 8, 11 | M5.6 Plan, API Spec §5.2, Acceptance Criteria | Phase 5 (`M5.6`) | **Merged (`PR #13`)** |
| M5.7 ResearchOps Core Management & Workspace Plan | [M5_7_IMPLEMENTATION_PLAN.md](../11-project-management/M5_7_IMPLEMENTATION_PLAN.md) | Approved M5.7 technical architecture & specification covering faculty/student profile APIs (serializer rejection of `email`/`phone` until `GOV-024` + full exclusion per `PO-M57-03` / Gate #1, `PO-M57-04` no `DELETE`, `faculty_member` self-only & `OWNED_ONLY` campus/dept hardening), scoped `GET /api/v1/researchops/members/` picker (Gate #2), parent project APIs (atomic metadata+transition, `?guide_id=`, peer PI block & `COMPLETED` structural lock preserving authorized audited `outcome_summary` updates per Gate #4), scoped dashboard (composite `analytics.dashboard.view` + `researchops.projects.view` per Gate #3, `11`-to-`13` KPI mapping per `PO-M57-01`, ResearchOps-only outcomes per `PO-M57-02`, `<= 15` query budget), workspace UI + read-only LabOps permission gating (`PO-M57-05`), OpenAPI/TS sync, risks, and PG16/Playwright verification matrix. | API Spec §5.1–5.2, ResearchOps §4.1–4.9, Analytics §4.3, UI/UX §4.2, AC-RES-01/02/07 | M5.1–M5.6 implementation baseline, ADR-003/008, GOV-004/015/024/036, PO-M57-01–05, Gates #1–#4 | Phase 5 (`M5.7`) | **PO Gates #1–#4 Approved (`2026-12-12`) — Ready for Implementation Authorization** |
| M5.7 Final Documentation & Readiness Report | [M5_7_FINAL_DOCUMENTATION_READINESS_REPORT.md](../11-project-management/M5_7_FINAL_DOCUMENTATION_READINESS_REPORT.md) | Comprehensive M5.7 architecture, security, privacy, API/DB, KPI, and frontend readiness report certifying PO Gates `#1–#4` synchronization, cross-document reconciliation, independent adversarial verification, and explicit `GO` verdict for M5.7 documentation readiness. | M5.7 Plan, API Spec §5.1–5.2, Security & Privacy Specs, Acceptance Criteria, Governance Register | PR #14 baseline, M5.1–M5.6 code/schema audit, independent review | Phase 5 (`M5.7`) | **Ready (`GO` for M5.7 Implementation Planning / Authorization)** |
| M5.8 Phase-5 Formal Closure Report | [M5_8_PHASE_5_FORMAL_CLOSURE_REPORT.md](../11-project-management/M5_8_PHASE_5_FORMAL_CLOSURE_REPORT.md) | Criterion-by-criterion `AC-RES-01`–`07` engineering closure audit; merged M5.7 PR/commit ledger; exact-head and post-merge CI evidence; governance residuals and Phase-6 boundary | M5.1–M5.7 reports, Acceptance Criteria, M5.7 Plan, Governance Register | PR #15, PR #16, PG16/RLS, Vitest, Playwright/Axe, Gitleaks | Phase 5 (`M5.8`) | **Engineering Acceptance PASS — closure on PR merge** |

---

## 6. Documentation Quality & Validation Criteria

Every generated specification document must satisfy the following gates before transitioning from `Draft` to `Approved`:

1. **Unified Platform Alignment:** Confirms all three modules belong to one unified tenant workspace under one all-in-one annual subscription.
2. **Traceability:** Maps explicitly back to relevant sections of [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) and locked ADRs.
3. **No Silent Contradictions:** Any ambiguity or conflict discovered during authoring is escalated to `ARCHITECTURE_DECISIONS.md` rather than resolved silently.
4. **Implementation Precision:** Contains concrete schemas, state transitions, permission keys, error codes, or architectural diagrams (Mermaid + tables), not generic prose.
5. **Multi-Tenancy & Security Completeness:** Every data model, endpoint, background task, analytics query, and file flow specifies `tenant_id` scoping, RLS impact, and RBAC permission checks.
6. **Testability:** Includes concrete validation and acceptance criteria verifiable by automated tests or operational checks.

---

## 7. Architecture Decision Record (ADR) Register

All 12 foundational ADRs are documented in [ARCHITECTURE_DECISIONS.md](./ARCHITECTURE_DECISIONS.md) and updated with Wave 2 project-owner approvals and `2026-11-27` governance resolutions.

| ID | Decision Title | Status | Summary of Decision / Override |
|---|---|---|---|
| `ADR-001` | [Master PRD Location](./ARCHITECTURE_DECISIONS.md#adr-001--master-prd-location) | **Accepted** | Keep `docs/labops-master-prd-architecture.md` canonical; no duplicate `MASTER_PRD.md`. |
| `ADR-002` | [Canonical Naming Convention](./ARCHITECTURE_DECISIONS.md#adr-002--canonical-naming-convention) | **Accepted** | Standardize `labops`, `researchops`, `industryops`, `assets` noun (UI may show "Equipment & Assets"), and align permissions/routes/APIs. |
| `ADR-003` | [Student Accounts and Subscription Limits](./ARCHITECTURE_DECISIONS.md#adr-003--student-accounts-and-subscription-limits) | **Accepted** | Staff/operators count toward licensed seats; institution-managed `student_profiles` need no MVP login or seats; future student portal compatibility preserved. |
| `ADR-004` | [Authentication, Onboarding and Tenant Switching](./ARCHITECTURE_DECISIONS.md#adr-004--authentication-onboarding-and-tenant-switching) | **Accepted** | Invite-only onboarding; `HttpOnly` cookies; CSRF; server-verified tenant switching; mandatory MVP MFA for Super Admins & Institution Owners/Admins; 15m/7d token TTL defaults subject to security review (`GOV-016`/`017`). |
| `ADR-005` | [Platform Super Admin and PostgreSQL RLS](./ARCHITECTURE_DECISIONS.md#adr-005--platform-super-admin-and-postgresql-rls) | **Accepted** | `labops_app` role has no `BYPASSRLS`; transaction-local `SET LOCAL app.current_tenant_id`; isolated audited control-plane path for Platform Super Admin; no client-controlled GUC flags. |
| `ADR-006` | [Campus and Department Hierarchy](./ARCHITECTURE_DECISIONS.md#adr-006--campus-and-department-hierarchy) | **Accepted** | Strict `Tenant → Campus → Department → Laboratory → Asset`; auto-created default campus; simplified single-campus UI; multi-campus university support. |
| `ADR-007` | [Institution Relationships](./ARCHITECTURE_DECISIONS.md#adr-007--institution-relationships) | **Accepted** | Metadata-only `institution_relationships` in MVP; zero automatic cross-tenant sharing; affiliated colleges remain independent tenants. |
| `ADR-008` | [Student Projects and Research Profiles](./ARCHITECTURE_DECISIONS.md#adr-008--student-projects-and-research-profiles) | **Accepted** | Unified `research_projects` (`FACULTY_RESEARCH`, `STUDENT_PROJECT`, `INNOVATION`) + `faculty_profiles` and `student_profiles` without student login; separated project quotas (`max_research_projects`, `max_student_projects`, configurable innovation quota per `GOV-004`). |
| `ADR-009` | [IndustryOps External Company Access](./ARCHITECTURE_DECISIONS.md#adr-009--industryops-external-company-access) | **Accepted** | Internal institutional officers manage companies & collaborations in MVP; external company login excluded while keeping schema portal-ready. |
| `ADR-010` | [Cross-Module Relationships and Transactional Outbox](./ARCHITECTURE_DECISIONS.md#adr-010--cross-module-relationships-and-transactional-outbox) | **Accepted** | Explicit tenant-scoped cross-module FKs (with minimal foundational `researchops.ResearchProject` in Phase 4 per `GOV-036`, `2026-12-01`) + PostgreSQL `outbox_events` and consumer idempotency with retries. |
| `ADR-011` | [Booking Conflicts and Asset Lifecycle](./ARCHITECTURE_DECISIONS.md#adr-011--booking-conflicts-and-asset-lifecycle) | **Accepted** | DB-level `btree_gist` `EXCLUDE` booking conflict constraints; preserve operational history & block hard deletion; `FOLLOW_LAB_LOCK` approved default w/ `EXCLUSIVE_INDEPENDENT` overrides (`GOV-009`, `2026-11-27`); non-retired `max_assets` counting (`GOV-003`, `2026-12-01`). |
| `ADR-012` | [Commercial Rules and MVP Import Scope](./ARCHITECTURE_DECISIONS.md#adr-012--commercial-rules-and-mvp-import-scope) | **Partially Approved** | Hybrid annual tiers (`Starter`/`Growth`/`Professional`/`Enterprise`), independent add-ons (`GOV-003`, `2026-11-27`), non-retired `max_assets` counting excluding `DECOMMISSIONED`/`DISPOSED` (`GOV-003`, `2026-12-01`), separated research/student quotas, `15-day` restricted-access grace (`GOV-005`), and PO `tax_exclusive` direction (`tax_inclusive = false`, GST itemized separately, `GOV-006` `2026-11-27`) approved; numeric quotas, `max_companies`, optional `max_student_profiles` guardrail, add-on pricing, post-grace policy & CA verification (`GOV-006`) remain unresolved. |

---

## 8. Current Execution Gate — `M5.1`–`M5.6` Merged (`2026-12-12`); `M5.7` Docs & PO Gates `#1–#4` Approved (Implementation Authorization Next)

**`PHASE-0`–`PHASE-4` (`LabOps MVP`) are formally closed for engineering scope (`8b90c056`), and Phase 5 ResearchOps `M5.1`–`M5.6` are merged to `main` (`49d3fd50910c8d14cb19a12917d9f6055067a938`, PR #13 CI Run `#169` `4/4` green). M5.7 (`Core Management & Workspace`) architecture review, PO Confirmation Gates `#1–#4` (`2026-12-12`), and cross-document reconciliation are finalized in [M5_7_IMPLEMENTATION_PLAN.md](../11-project-management/M5_7_IMPLEMENTATION_PLAN.md) and certified in [M5_7_FINAL_DOCUMENTATION_READINESS_REPORT.md](../11-project-management/M5_7_FINAL_DOCUMENTATION_READINESS_REPORT.md), awaiting explicit M5.7 Backend PR implementation authorization.**

Current status:
1. **Completed Engineering Baseline (`main` `49d3fd50`):** `PHASE-0`–`PHASE-4` and `PHASE-5` `M5.1`–`M5.6` are implemented and merged (`Master PRD` baseline note synced in PR #14, production database untouched, zero production deployment performed).
2. **M5.7 Planning & Review Scope Only:** Zero M5.7 application code, migrations, or new RBAC permission codes have been introduced; M5.7 coding, PR merge, Phase 6 IndustryOps, and production launch remain gated cleanly on explicit approvals and [PRODUCTION_READINESS_CHECKLIST.md](../11-project-management/PRODUCTION_READINESS_CHECKLIST.md) (`GOV-001`–`038`: `15` Approved / `8` Pending / `15` Pending Specialist Review).
