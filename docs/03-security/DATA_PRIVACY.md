# LabOps — Data Privacy & Institutional Governance Specification

**Document Status:** Active (Wave 3 — Security & Privacy Architecture)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 2.4`, `Sec 13.4`)  
**Companion Specs:** [SECURITY_SPECIFICATION.md](./SECURITY_SPECIFICATION.md) | [AUTHENTICATION_AUTHORIZATION.md](./AUTHENTICATION_AUTHORIZATION.md) | [DATABASE_DESIGN.md](../02-database/DATABASE_DESIGN.md)

> **Legal & Compliance Disclaimer:** This specification translates India's **Digital Personal Data Protection Act, 2023 (DPDP Act)** and **DPDP Rules, 2025** concepts into engineering readiness controls. It **does not constitute legal advice**, and LabOps **must not claim statutory compliance, accreditation, or regulatory certification** until qualified Indian legal counsel reviews contractual documents, commencement dates, and operational procedures prior to commercial launch.

---

## Framework Distinction Matrix

| Aspect | Statutory / Legal Requirement Context (DPDP Act 2023 / Rules 2025) | Engineering & Product Implementation Control | Requires Qualified Legal Review |
|---|---|---|---|
| **Role Allocation** | Institutions generally determine purpose/means (**Data Fiduciary**); LabOps acts on their instructions (**Data Processor**), except direct B2B buyer/account contact data where LabOps may act as Fiduciary | Strict tenant workspace separation; LabOps processes institutional records solely inside tenant workspace boundaries | Final DPA & Terms classification of Fiduciary vs. Processor boundaries |
| **Notice & Consent / Legitimate Uses** | Clear notice of data processed & grievance contact; parental/verifiable consent rules apply when processing personal data of children (<18 years) | Notice links at invite acceptance; optional `date_of_birth`/minor flag avoidance (data minimization on `student_profiles`) | Verifying whether polytechnic/first-year college students (<18) trigger verifiable parental consent obligations under Institutional Fiduciary duties |
| **Security Safeguards** | Reasonable security safeguards to prevent personal data breach | Encryption in transit/rest, `FORCE RLS`, Argon2id, MFA, audit logs, signed S3 URLs, backups | Contractual security schedules & breach notification SLAs |
| **Data Principal Rights** | Access summary, correction, erasure (subject to statutory retention), grievance redressal | Self-service profile correction, `data_exports` (`ZIP_JSON`/`CSV`), admin erasure/anonymization workflow | Defining institutional SLA & request routing between Institution Admin and LabOps |

---

## 1. Personal Data Classification

| Classification Tier | Examples in LabOps | Storage & Handling Controls |
|---|---|---|
| **Sensitive Auth / Credentials** | `password_hash`, `mfa_secret_encrypted`, `mfa_recovery_hashes`, `refresh_token_hash`, `invitations.token_hash` | Never exported, never logged, envelope-encrypted or hashed |
| **Personal Data (PII) — Staff/Faculty** | `users.email`, `full_name`, `phone`, `memberships.employee_code`, `faculty_profiles` (ORCID/bio), `audit_logs.ip_address` | RLS-protected, TLS/AES-256 encrypted, scoped RBAC visibility |
| **Personal Data (PII) — Students** | `student_profiles` (`roll_number`, `full_name`, `program`, `current_semester`, `graduation_year`; legacy DB `email`/`phone` rejected on APIs until `GOV-024`), `internship_applications`, `student_internships`, `research_project_members` | Minimized academic personal data (`roll_number` & `full_name` are personal data); zero `DOB`/age/`is_minor`/Aadhaar/address/health fields stored on `student_profiles`; `email`/`phone` rejected `400` & uncollected until `GOV-024`; **`M6-PO-08-A` Fail-Closed Legal Gate:** do NOT collect `DOB` or treat an institutional checkbox as age verification — student nomination and internship onboarding remain strictly blocked until a legally approved adult-eligibility verification mechanism establishes under `GOV-024` (no minor-consent workflow in M6.4); minimal academic fields exposed ONLY via narrow read-only `GET /api/v1/industryops/students/` selector (`industryops.internships.manage`, tenant+campus/dept scoped, zero company sharing); **zero** student-identifying values in all other IndustryOps APIs (`student_profile_id` UUID only), notifications, dashboard metrics, exports, `audit_logs` diffs, or server logs |
| **B2B Contact PII** | `company_contacts` (`full_name`, `email`, `phone`), `suppliers.contact_*`, `calibration_providers.contact_*` | Tenant-scoped confidential business records |
| **Confidential Institutional & Financial** | `tenants.gstin`, `research_funding`, `funding_transactions`, `billing_invoices`, `mou_agreements`, `patents`, `file_records` | Private S3 signed URLs, integer paise storage, RBAC restricted |

---

## 2. Student Data

- Stored in `student_profiles` without requiring direct MVP login accounts (`ADR-003`).
- **Minimization & API Contact Ban (`PO-M57-03` + Gate #1):** Collect only academic/operational fields needed for projects and participation (`roll_number`, `full_name`, campus/department, `program`, `current_semester`, `graduation_year`, `status`). Do **not** collect Aadhaar numbers, government IDs, financial bank details, home addresses, or health data in MVP. Per **`PO-M57-03` and Gate #1 (`2026-12-12`)**, ResearchOps `POST`/`PATCH /api/v1/researchops/student-profiles/` **strictly reject `email` and `phone` inputs (`400 VALIDATION_ERROR`)** and do **not** collect or store student contact details until `GOV-024` legal review completes *(preserving existing nullable DB columns empty without migration)*. Student `email`/`phone` **MUST NEVER** appear in API responses, `?search=` filters, project-member summaries, publication author payloads, dashboards, server logs, notifications, `audit_logs` diffs (`update_student_profile` MUST implement `[REDACTED]` scrubbing as defense-in-depth), or frontend interfaces; candidate picker `GET /api/v1/researchops/members/` also exposes minimum staff fields only (`id`, `full_name`, `employee_code`, `primary_campus_id`, `primary_department_id`, `has_faculty_profile`). Per **`PO-M57-04`**, `/api/v1/researchops/student-profiles/` permits zero `DELETE` actions (`405`).
- **Minimization, Selector Exception & API Contact Ban (`PO-M57-03` + Gate #1 + `M6-PO-06` Option A):** Collect only academic/operational fields needed for projects and officer-managed internships (`roll_number`, `full_name`, campus/department, `program`, `current_semester`, `graduation_year`, `status`), explicitly recognizing **`full_name` and `roll_number` as minimized student personal data**. Do **not** collect Aadhaar numbers, government IDs, DOB, financial bank details, home addresses, or health data in MVP. Per **`PO-M57-03`**, **Gate #1 (`2026-12-12`)**, and **`M6-PO-06` Option A (`2026-12-14`)**, `student_profiles` and IndustryOps internship serializers **strictly reject `email` and `phone` inputs (`400 VALIDATION_ERROR`)** and zero student contact details are collected or stored until `GOV-024` Legal review completes *(preserving existing nullable DB columns empty without migration; **`GOV-024` has NOT been resolved**)*:
  - **(A) Permitted Narrowly Scoped Student Selector (`GET /api/v1/industryops/students/`):** Strictly read-only, gated on `industryops.internships.manage` (`researchops.selectors`), purpose-limited solely to internal officer internship nomination and tracking, zero external/company access (`ADR-009`), strict tenant + `ScopeResolver` (`campus_id`, `department_id`; `OWNED_ONLY` fail-closed denied), excludes `WITHDRAWN` from active selection, and returns **only** the `9` minimum necessary academic fields: `id` (immutable UUID key), `roll_number` (disambiguates duplicate names), `full_name` (human officer verification), `campus_id` & `department_id` (institutional placement & scope verification), `program`, `current_semester` & `graduation_year` (cohort/internship eligibility screening), and `status` (prevents selecting inactive/withdrawn students). This allowlist MUST NOT be expanded without documented necessity for each additional field.
  - **(B) Prohibited Exposure Elsewhere:** Student `email`, `phone`, DOB, Aadhaar, and home address are prohibited unconditionally. All **other** IndustryOps APIs (`/companies/*`, `/mous/*`, `/internships/*`, `/internship-applications/*`, `/student-internships/*`, `/visits/*`, `/expert-sessions/*`, `/sponsored-projects/*`, `/outcomes/*`, `/dashboard/`) MUST return strictly `student_profile_id` (UUID) only without embedding `full_name`, `roll_number`, or contact fields; and student-identifying values (`student_name`, `full_name`, `roll_number`, `email`, `phone`, DOB, Aadhaar) **MUST NEVER** appear in external company-facing payloads (`ADR-009`), notifications (`industryops.internship.completed` omits `student_name`), dashboard metrics (`/industryops/dashboard/`), exports, `audit_logs.changes` diffs (`student_profile_id` UUID only; `update_student_profile` retains `[REDACTED]` defense-in-depth), or server/error logs (`M6-PO-10-E3`: standalone `PLACEMENT_CONVERSION` outcomes remain manual/aggregate without student PII and decoupled from `student_internships.converted_to_full_time`, and `M6-PO-10-F2` outbox events omit student/contact PII, amounts, and SOW metadata). Candidate picker `GET /api/v1/researchops/members/` exposes minimum staff fields only (`id`, `full_name`, `employee_code`, `primary_campus_id`, `primary_department_id`, `has_faculty_profile`). Per **`PO-M57-04`**, `/api/v1/researchops/student-profiles/` permits zero `DELETE` actions (`405`).
- **Minors Protection (`GOV-024` `PENDING SPECIALIST REVIEW` + `M6-PO-08-A` Fail-Closed Legal Gate):** Polytechnic and early undergraduate students may be under 18. Under **`M6-PO-08-A`**, LabOps does **not** collect `DOB` solely for internship eligibility, does **not** treat an institutional checkbox as independent age verification, introduces **no** minor-consent workflow in M6.4, and never claims independent student age verification; **student nomination (`internship_applications`) and internship onboarding (`student_internships`) remain strictly blocked** until Indian Legal Counsel resolves `GOV-024` and a legally approved adult-eligibility verification mechanism is established (`PILOT_ROLLOUT_PLAN.md`, `PRODUCTION_READINESS_CHECKLIST.md`).

---

## 3. Faculty Data

- Covers `users` / `memberships` identity plus `faculty_profiles` (designation, qualification, research areas, ORCID/Scopus/Scholar links).
- Visible within the tenant per department/campus scope; never indexed publicly or shared across tenants.

---

## 4. Staff Data

- Covers Lab Managers, Technicians, HODs, Placement/Industry Officers, and Administrators (`users`, `memberships`, `user_sessions`, `audit_logs`).
- Access sessions track `ip_address` and `user_agent` solely for security, session revocation, and audit forensics.

---

## 5. Company Contact Information

- `company_contacts`, `suppliers`, and `calibration_providers` store corporate business contact info managed by internal officers (`ADR-009`). Business `email` and `phone` values in `company_contacts` MUST NOT be written unmasked into `audit_logs.changes` or exposed alongside student workflows/dashboards.
- Contacts do not receive unsolicited marketing from LabOps; communications (if any) occur only at the institution's operational initiation.

---

## 6. Sensitive Institutional Documents

- Calibration certificates, signed MoUs, unpublished patent filings, grant sanctions, internship completion certificates, and sponsored-project Statements of Work (SOW PDFs) reside in private S3 under `tenants/{tenant_id}/...`.
- Accessed solely via authenticated RBAC checks (`industryops.sponsored_projects.manage` ONLY + `(campus_id, department_id)` org scope for SOWs per `M6-PO-10-A5`/`D4-A`; `sponsorship_amount_paise` confidential to `.sponsored_projects.manage` per `A4`) and short-lived pre-signed S3 URLs (`SECURITY_SPECIFICATION.md`).

---

## 7. Data Collection Purposes

All personal data collected in LabOps serves explicit, bounded institutional operations:
1. User authentication, access control, MFA, and security auditing.
2. Laboratory asset accountability, maintenance tracking, and booking coordination.
3. Research project tracking, faculty guide assignment, funding/IP recordkeeping.
4. Industry partnership, MoU tracking, and student internship coordination.
5. Institutional annual subscription billing, GST invoicing, and technical support.

LabOps **never** sells institutional or personal data, uses customer records for third-party advertising, or trains cross-tenant models on private institutional data.

---

## 8. Data Minimization

- Prohibit collecting sensitive national IDs (Aadhaar/PAN of students/staff — only corporate/institutional `gstin` on `tenants` and `suppliers` for tax invoicing).
- Limit IP/User-Agent retention in logs (`audit_logs` / application logs) to security necessity; scrub email/phone PII from Sentry telemetry.
- Require explicit schema justification before adding new PII columns.

---

## 9. Data Retention

| Data Category | Retention Rule *(Implementation Default — Subject to Legal & Customer Contract Review)* |
|---|---|
| **Active & Grace Subscriptions** | Retained continuously for active institutional use |
| **Expired Subscriptions (`EXPIRED_RESTRICTED`)** | **Never deleted automatically on expiry** (`ADR-012`); preserved read-only & exportable |
| **Terminated Tenants (`TERMINATED`)** | Export grace window (e.g., **30–60 days configurable** post-termination notice) followed by controlled operational data + S3 purge |
| **Statutory Billing & GST Invoices (`billing_invoices`, `payment_transactions`)** | Retained per applicable Indian tax/accounting statutory retention periods (e.g., 8 years, subject to CA/legal confirmation) even after operational workspace deletion |
| **Ephemeral Auth & Outbox Records** | Expired `invitations` & `user_sessions` pruned after 90 days; processed `outbox_events` archived/pruned on retention schedule (e.g., 90–180 days) |
| **Generated `data_exports` Files** | S3 export archives auto-expire after configurable window (e.g., 7–14 days) |

---

## 10. Data Export

- Institutions retain ownership of their data and can trigger structured self-service exports (`data_exports` in `CSV` / `PDF` / full `ZIP_JSON` archive) via `organization.exports.manage`.
- Remains enabled even when a tenant enters `EXPIRED_RESTRICTED` state so customers are never held hostage to their own operational data.

---

## 11. Data Correction

- Authenticated staff can update permitted own profile fields (`full_name`, `faculty_profiles` bio/areas) via `/api/v1/auth/me/` or `/researchops/faculty-profiles/`.
- Institution Admins and authorized coordinators correct `student_profiles`, `company_contacts`, and `memberships` records via audited `PATCH` endpoints (writing non-contact diffs to `audit_logs`; student `email`/`phone` inputs are rejected prior to DB/audit writes until `GOV-024` and corporate contact email/phone fields are masked in audit diffs per `PO-M57-03` & `M6-PO-06`).

---

## 12. Data Deletion

- **Individual Erasure Requests:** Because operational ledgers (`audit_logs`, `maintenance_records`, `funding_transactions`) preserve institutional accountability, deleting/erasing an individual's personal data upon valid request executes **irreversible PII anonymization** (replacing `email`, `full_name`, `phone` with anonymized placeholders like `redacted_<uuid>` and revoking sessions/MFA) while preserving non-PII financial/equipment statistical integrity unless full row deletion is legally mandated and operationally safe.
- **No Unchecked Cascading Deletion:** Avoids breaking historical asset/project audit integrity.

---

## 13. Tenant Termination

1. Institution submits formal written/admin termination request (or confirmed permanent churn post contractual notice).
2. Platform Super Admin generates final `FULL_TENANT_ARCHIVE` export link if requested and marks tenant `TERMINATED` (logged in `platform_audit_logs`).
3. After the configurable post-termination holding window expires, an audited purge job deletes S3 objects under `tenants/{tenant_id}/`, purges Tier 3 tenant operational tables & orphaned `users` (only users having zero remaining active memberships elsewhere), and retains minimal tax-mandated `billing_invoices` / `payment_transactions` records.

---

## 14. Backup Retention

- Encrypted automated PostgreSQL snapshots and WAL logs retained on a rolling schedule (e.g., 30–35 days, detailed in Wave 6 `BACKUP_DISASTER_RECOVERY.md`).
- When a tenant/person is erased from live DB, existing immutable backups age out naturally on the snapshot retention cycle; backups must never be restored into production without re-applying verified post-snapshot erasure logs where required.

---

## 15. Audit Retention

- `audit_logs` (tenant-scoped) remain immutable during the tenant's lifecycle and purge on tenant termination.
- `platform_audit_logs` (tracking Super Admin provisioning, billing verification, and termination actions) are retained long-term without exposing tenant operational PII.

---

## 16. Data Breach Response

Under the DPDP Act 2023 / Rules 2025 framework (subject to legal confirmation of timelines and notice formats):
1. **Containment:** Immediately isolate compromised credentials/endpoints and preserve forensic logs.
2. **Assessment:** Determine affected `tenant_id`(s), data categories, and approximate record counts.
3. **Notification Workflow:** Promptly notify affected Institutional Data Fiduciaries (`Institution Owner` + primary contact) with factual breach details so Fiduciaries and/or LabOps can fulfill statutory Data Protection Board of India and Data Principal intimation obligations within applicable statutory windows.

---

## 17. Subprocessor Management

- Maintain a public/contractual **Subprocessor Register** listing infrastructure vendors processing encrypted or operational workloads (managed cloud compute/DB host in India region, S3-compatible object storage provider, transactional email delivery provider, Sentry error monitoring).
- Evaluate data residency (India region preference per `Master PRD Sec 19.2`), encryption guarantees, and DPAs with every subprocessor prior to production launch.

---

## 18. Privacy Policy Requirements *(Legal Draft Required)*

Must clearly disclose: identity & contact of LabOps + Grievance Officer, personal data categories collected, processing purposes, storage/retention duration, subprocessor usage, Data Principal rights & request mechanism, and cookie usage (strictly necessary auth/CSRF cookies only in MVP—avoiding third-party ad trackers).

---

## 19. Terms of Service Requirements *(Legal Draft Required)*

Must define: annual subscription terms, mandatory all-in-one module access, institutional customer ownership of uploaded data, acceptable use, non-certification disclaimer (LabOps is a management tool, not a statutory calibration/accreditation authority), limitation of liability, renewal/grace/termination mechanics, and governing law (India).

---

## 20. Data Processing Agreement (DPA) Requirements *(Legal Draft Required)*

B2B institutional DPA covering: Data Fiduciary (Institution) vs. Data Processor (LabOps) obligations, processing only on documented instructions (tenant isolation), confidentiality of personnel, technical & organizational security measures (`SECURITY_SPECIFICATION.md`), subprocessor authorization, breach notification cooperation, and end-of-contract data export & deletion terms.
