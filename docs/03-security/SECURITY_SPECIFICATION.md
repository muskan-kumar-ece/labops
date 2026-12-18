# LabOps — Application & Infrastructure Security Specification

**Document Status:** Active (Wave 3 — Security Architecture)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)  
**Architecture Decisions:** [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-004`, `ADR-005`, `ADR-011`, `ADR-012`)  
**Companion Specs:** [AUTHENTICATION_AUTHORIZATION.md](./AUTHENTICATION_AUTHORIZATION.md) | [DATA_PRIVACY.md](./DATA_PRIVACY.md) | [MULTI_TENANCY_SPECIFICATION.md](../01-architecture/MULTI_TENANCY_SPECIFICATION.md)

> **Security Posture Disclaimer:** Documenting these controls defines the target engineering requirements for LabOps. No system is claimed secure or compliant solely from written specifications; security assurance requires verified implementation, automated CI testing, independent security review, and operational monitoring.

---

## 1. Threat Model

LabOps operates a multi-tenant higher-education SaaS handling institutional physical assets, proprietary research/IP records, student/faculty PII, corporate MoUs, and financial invoices.

| Actor / Adversary | Primary Motivation | Primary Attack Surfaces |
|---|---|---|
| **Unauthenticated Internet Attacker** | Credential theft, RCE via file upload, data scraping | Login/reset forms, QR URLs, public Next.js routes, API rate abuse |
| **Compromised Tenant User (Insider / Phished Account)** | Horizontal cross-tenant access, privilege escalation to Owner/Admin, sensitive research/PII exfiltration | IDOR on UUID endpoints, `X-Tenant-ID` spoofing, bulk exports, malicious CSV/XLSX formulas |
| **Compromised Background Job / Redis / Cache** | Cross-tenant bleed between asynchronous tasks or cached KPIs | Unprefixed cache keys, missing `tenant_context`, unauthenticated Redis |
| **Misconfigured or Compromised Control Plane** | Cross-tenant administrative abuse | Platform Admin routes, support impersonation, database migrations |

---

## 2. Security Boundaries

1. **Network & Edge Boundary:** TLS termination at managed Load Balancer / Reverse Proxy; strict firewall blocking direct public ingress to PostgreSQL, Redis, and Celery workers.
2. **Application Trust Boundary:** Next.js Server/Browser → Django REST API (`/api/v1/`). Browser input, cookies, headers, and filenames are strictly untrusted until verified server-side.
3. **Tenant Trust Boundary:** Authenticated server-verified JWT `tid` → `SET LOCAL app.current_tenant_id` → non-`BYPASSRLS` `labops_app` role → PostgreSQL `FORCE ROW LEVEL SECURITY` + composite `(tenant_id, ...)` FKs.
4. **Platform Control-Plane Boundary:** Isolated `/api/v1/platform/` endpoints requiring `is_platform_admin = true`, TOTP MFA verification, `labops_platform_admin` DB alias, and mandatory `platform_audit_logs`.

---

## 3. Authentication Security

- Argon2id password hashing; minimum length/complexity policy aligned with NIST 800-63B (min 10 chars, breached-password check recommended).
- Invite-only onboarding (`ADR-004`) using single-use 256-bit tokens stored strictly as SHA-256 hashes.
- Short-lived Access JWT (15m default) + rotating Refresh token (7d default) — both configurable and subject to security review — inside `HttpOnly; Secure; SameSite=Lax` cookies.
- Automatic token-family revocation upon refresh reuse detection; mandatory TOTP MFA for `Platform Super Admin`, `Institution Owner`, and `Institution Administrator`.

---

## 4. Authorization Security

- Default-deny DRF permission posture (`IsAuthenticated` + explicit endpoint permission class + `SubscriptionActiveOrReadOnlyGuard`). ResearchOps endpoints enforce composite module + analytics checks where required (`GET /api/v1/researchops/dashboard/` mandates **both** `analytics.dashboard.view` **AND** `researchops.projects.view` while keeping `GOV-015` disabled), restrict `GET /api/v1/researchops/members/` to active workspace ResearchOps callers returning minimum fields without admin organization permissions, and block unauthorized peer PI reassignment or structural mutation of `COMPLETED` projects.
- Every write and read endpoint filters through `TenantScopedManager` + `ScopeResolver` (`TENANT`, `CAMPUS`, `DEPARTMENT`, `OWNED_ONLY`) before returning records; `OWNED_ONLY` profile creation and movement also validate `scope.campus_ids` / `scope.department_ids` (`evaluator.py`).
- Privilege mutations (`roles`, `role_permissions`, `membership_roles`, `membership_permissions`) bump `memberships.permission_version` immediately and write `audit_logs`.

---

## 5. Tenant Isolation

Enforced symmetrically across **6 layers**: signed server token claim → Django middleware → ORM `for_tenant()` + `ScopeResolver` → composite FKs → S3 `tenants/{tenant_id}/` prefixes → Redis `labops:v1:t:{tenant_id}:` keys. Client-supplied `X-Tenant-ID` or `?tenant_id=` overrides are ignored completely.

---

## 6. PostgreSQL RLS

- Ordinary web and worker connections use `labops_app` (non-owner, non-superuser, **no `BYPASSRLS`**).
- All Tier 2/3 tables enable `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` checking `tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid`.
- Narrow `SECURITY DEFINER` login/outbox helpers (`labops_migrator` owned, pinned `search_path = public, pg_temp`) replace broad RLS bypasses.

---

## 7. SQL Injection

- Exclusive use of Django ORM parameterized queries; raw SQL prohibited unless parameterized via `%s` bind placeholders (`cursor.execute(sql, [params])`).
- Never interpolate user strings into `extra()`, `RawSQL()`, dynamic `ORDER BY` (use explicit allow-listed field map), or `set_config` strings (pass UUID validated via `uuid.UUID(...)` as a bind parameter).

---

## 8. XSS (Cross-Site Scripting)

- React / Next.js auto-escaping enforced; `dangerouslySetInnerHTML` and raw HTML markdown rendering strictly avoided or sanitized via strict allowlist.
- **Content-Security-Policy (CSP):** Strict `default-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`, `base-uri 'self'` headers emitted by Next.js / proxy.
- Auth tokens reside exclusively in `HttpOnly` cookies so even a hypothetical XSS vector cannot exfiltrate session tokens from `localStorage`.
- User-uploaded documents served from S3 domain with `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`.

---

## 9. CSRF (Cross-Site Request Forgery)

- `SameSite=Lax` auth cookies paired with Django `CsrfViewMiddleware` enforcing `X-CSRFToken` matching `csrftoken` cookie on all `POST`/`PUT`/`PATCH`/`DELETE` requests.
- `CSRF_TRUSTED_ORIGINS` strictly pinned to explicit frontend origins; wildcard domains forbidden.

---

## 10. SSRF (Server-Side Request Forgery)

- MVP backend **never** fetches arbitrary user-supplied URLs (e.g., `companies.website`, `google_scholar_url`, or uploaded SVG/HTML previews are never fetched server-side).
- Any future external webhook or DOI/URL fetcher must use egress allowlisting, block RFC1918/link-local/cloud metadata (`169.254.169.254`) CIDR ranges after DNS resolution, and disable HTTP redirects.

---

## 11. CORS

- Prefer **same-origin reverse proxy** (`app.<domain>/api/v1/*`) eliminating cross-origin browser requests entirely.
- If a separate subdomain (`api.<domain>`) is used, configure `django-cors-headers` with an explicit origin allowlist (`CORS_ALLOWED_ORIGINS`), `CORS_ALLOW_CREDENTIALS = True`, and never `CORS_ALLOW_ALL_ORIGINS = True`.

---

## 12. Rate Limiting

| Endpoint Class | Proposed Limit | Key |
|---|---|---|
| `POST /auth/login/`, `/auth/mfa/verify/` | 5–10 attempts / 5 min | `(IP, LOWER(email))` |
| `POST /auth/password-reset/request/` | 3 requests / 15 min | `(IP, email)` |
| `GET /labops/assets/qr/{token}/` | 60 requests / min | `(IP, user_id)` |
| Document presign & bulk CSV import | 20 requests / min | `(tenant_id, user_id)` |
| General authenticated API reads/writes | 300 requests / min | `(tenant_id, user_id)` |

---

## 13. Brute-Force Protection

- Exponential account/IP throttling on failed logins and TOTP verifications (`429 Too Many Requests` + `Retry-After`).
- Optional progressive temporary lock (`users.status = 'LOCKED'` or Redis cooldown) after repeated consecutive MFA/password failures, emitting an `audit_logs` alert.

---

## 14. Session Security

- Server-tracked `user_sessions` supporting device listing, single-session revoke, logout-all, and immediate revocation on password reset or suspension.
- Refresh cookies scoped strictly to `Path=/api/v1/auth/` so operational API endpoints never even receive the refresh secret.

---

## 15. QR Code Security

- `assets.qr_identifier` is a server-generated 128-bit+ unguessable URL-safe random token (`secrets.token_urlsafe(24)`), never sequential `asset_code` or predictable integers.
- QR endpoints (`GET /api/v1/labops/assets/qr/{qr_identifier}/`) **require** active authenticated session + verified tenant membership + `labops.assets.view`.
- Unauthenticated phone camera scans route to `/login?next=/q/{qr_identifier}` without disclosing asset existence, manufacturer, location, or attached documents.
- Cross-tenant QR scans return `404 Not Found`.

---

## 16. File Upload Validation

- Strict extension + MIME + **server-side magic-byte inspection** allowlist:
  - Documents: `.pdf`, `.docx`, `.xlsx`, `.csv`
  - Images: `.png`, `.jpg`, `.jpeg`, `.webp` (SVG uploads prohibited due to embedded script XSS risk)
- **OOXML / `.xlsx` Structural & XML Safety:** Pre-flight ZIP inspection enforces entry-count (`<= 256`), path-traversal rejection, `<= 100:1` compression ratio, `compress_size <= archive_size` integrity, streaming `64 KiB` decompression capped at `50 MiB`, explicit XML/rels `<!DOCTYPE` & `<!ENTITY` declaration rejection (UTF-8 and UTF-16), and `defusedxml`-protected `openpyxl` streaming parse.
- Configurable per-file size limits (e.g., 10 MB images, 25 MB PDFs, 20 MB CSV/XLSX imports) checked both in S3 presigned POST/PUT policy (`content-length-range`) and confirmation endpoint.
- Filenames sanitized (`UUID + safe ASCII slug`), never trusting user paths.

---

## 17. Malware Scanning

- Uploaded objects start with `upload_status = 'PENDING_UPLOAD'` and `scan_status = 'PENDING'`.
- Upon upload confirmation, an async Celery scan task runs ClamAV (or cloud AV integration) where deployed: `CLEAN` transitions file to `AVAILABLE`; `INFECTED` marks `QUARANTINED`, blocks download URL issuance, alerts security logs, and schedules object deletion. *(Where AV daemon is deferred in early staging/pilot, `scan_status = 'SKIPPED'` is tracked explicitly without claiming malware immunity.)*

---

## 18. Signed URLs

- Private S3 bucket with `BlockAllPublicAccess = True`.
- Upload/download URL services (`create_presigned_upload`, `create_download_url`, and module wrappers) **fail closed** when `caller_scope` or `caller_permissions` is absent unless explicitly invoked as `trusted_internal=True`. Both `authorize_labops_document_access` (evaluating `AssetDocument`, `MaintenanceAttachment`, `CalibrationRecord`, `PurchaseRecord`, `ImportJob`) and **`authorize_industryops_document_access`** (`D-04` in M6.2 + `D-02`/`D-07` for M6.3 MoUs: validating `IndustryDocument`, `MouAgreement.signed_document_id`, and `StudentInternship.certificate_file_id` tenant + parent object `ScopeResolver` ownership without public object URLs; note company documents flow via `.companies.manage`/`.view` while SOWs must be excluded from `/companies/{id}/documents/`) enforce symmetric fail-closed checks. **M6.5 Document Boundary (`M6-PO-09-C` & `GOV-010`):** Although `MODULE_UPLOAD_PERMISSIONS[DocumentModule.INDUSTRYOPS]` seeds `industryops.visits.manage` alongside other canonical IndustryOps keys, `authorize_industryops_document_access` MUST keep visit/expert-session document types (`visit`, `expert_session`) fail-closed (`400 VALIDATION_ERROR`) and MUST NOT grant `industryops.visits.manage` upload or read access on `company_id` / `industry_documents` (`/companies/{id}/documents/`) while `PSC-07`/`PSC-08` remain deferred `P1` under `GOV-010`. **M6.3 MoU Signed PDF Rule (`D-02` & `D-07`):** Signed MoU agreements (`MouAgreement.signed_document_id`, `/mous/{id}/signed-document/*`, `mou` `industry_documents`, and shared `/documents/{file_id}/download-url/` resolution) MUST restrict uploads to **PDF-only** (`.pdf` extension + `application/pdf` MIME type + magic bytes) and restrict download access exclusively to **`industryops.mous.manage`** (NOT `industryops.companies.view`) + tenant & `D-07` MoU `(campus_id, department_id)` organizational scope. **`M6-PO-08-B` Internship Certificate Security Rule (`StudentInternship.certificate_file_id` — Delivered in `M6.4` PR #19):** Certificate upload & download (`/student-internships/{id}/certificate/*` and shared `/documents/{file_id}/download-url/`) MUST enforce **`industryops.internships.manage` ONLY** + tenant & organizational scope (`companies.view`-only roles, faculty mentors including `faculty_mentor_membership_id`, and `OWNED_ONLY` callers denied `403`), store files exclusively in private S3 storage (short-lived 60–300s presigned URLs), validate resource ownership, target-resource existence, and parent organizational scope before upload/link, allow **PDF files only** (`.pdf` + `application/pdf`), validate **actual file content** (not solely filename or declared MIME type), and enforce complete PDF structural validation (`require_complete_pdf=True` / `verify_pdf_structure`) during **`confirm_uploaded_document`** — rejecting malformed PDFs (invalid `obj`/`endobj` structure, missing `%%EOF` markers, trailing data after `%%EOF`), truncated uploads (`stream_size != actual_head_size`), mismatched S3 `ContentType`, and renamed non-PDF files through the existing quarantine/security pipeline (`upload_status = 'QUARANTINED'`, `scan_status = 'INFECTED'`). **`M6-PO-10-A5` & `M6-PO-10-D4-A` Statement of Work (SOW) Security Rule (Approved M6.6 Spec — Open First Security Gate, Not Yet Fixed in Code):** SOW uploads and confirmations MUST use dedicated `/api/v1/industryops/sponsored-projects/{id}/sow/upload-url/` and `/sow/confirm/` routes ONLY (generic `POST /api/v1/documents/upload-url/` and `POST /api/v1/documents/{file_id}/confirm/` MUST reject `sow`/`sponsored_project` fail-closed, with only shared `GET /api/v1/documents/{file_id}/download-url/` retained alongside `/sow/download-url/`) enforcing **`industryops.sponsored_projects.manage` ONLY** + sponsorship `(campus_id, department_id)` `ScopeResolver` checks (`companies.view`, `outcomes.manage`, `visits.manage`, `OWNED_ONLY`, and cross-scope callers denied `403`), remediating the existing `industryops/services/documents.py` / `documents/services.py` confirm/read fall-through and `/companies/{id}/documents/` `sponsored_project_id` path as the first gate before M6.6 delivery so unknown/unlinked/outcome/unrecognized resources fail closed, SOW files never enter `/api/v1/industryops/companies/{id}/documents/`, uploads accept **PDF-only** files (`.pdf` + `application/pdf`, `<= 25 MB`) with full `require_complete_pdf=True` / `verify_pdf_structure` content/header/`%%EOF`/truncation validation + ClamAV quarantine (`QUARANTINED`/`INFECTED`), 60–300s private S3 URLs are issued, and `sponsorship_amount_paise` is never exposed (`A4`/`A5`). `M6-PO-10-E4-A` keeps `collaboration_outcome_id` attachments deferred out of M6.6.
- Download URLs generated only after RLS + RBAC verification (`documents.services.create_download_url`), valid for **60–300 seconds**, forcing `ResponseContentDisposition: attachment; filename="..."` and `ResponseContentType`.

---

## 19. Storage Security

- Prefix isolation `tenants/{tenant_id}/...`.
- Server-side encryption enabled at rest (SSE-S3 / SSE-KMS).
- Bucket versioning + lifecycle cleanup for expired `data_exports` and aborted multipart uploads.

---

## 20. API Security

- Strict DRF serializer explicit `fields` allowlists (never `__all__` on writable endpoints); M5.7 `student_profiles` serializers strictly reject `email` and `phone` inputs (`400 VALIDATION_ERROR`) until `GOV-024` legal review completes.
- Read-only `tenant_id`, `id`, `created_at` fields ignored/rejected if supplied in input payloads.
- Global exception handler scrubs stack traces, SQL errors, and secrets in staging/production.
- **CSV / Excel Formula Injection Protection:** Exported CSV/Excel cells beginning with `=`, `+`, `-`, `@`, `\t`, or `\r` are prefixed with `'` on export (`CWE-1236`).

---

## 21. Background Worker Security

- Celery tasks never run as `labops_migrator` or `labops_platform_admin` for tenant work; workers execute as `labops_app` inside explicit `with tenant_context(tenant_id):`.
- Task arguments pass primitive UUID strings only (`pickle` serialization disabled; strict `json` serializer enforced in Celery config!).
- Deferred async workflow tasks (`labops.validate_import_job`, `labops.execute_import_job`) re-authorize the initiating/confirming actor at execution time (`MembershipStatus.ACTIVE`, `UserStatus.ACTIVE`, live `evaluate_membership_rbac` `labops.assets.import` check, institutional `ScopeResolver`, non-`OWNED_ONLY` check, and confirming-actor consistency) before processing, failing closed with `AuditService.log_tenant_event(..., action="labops.import.authorization_denied")` without cross-tenant disclosures.

---

## 22. Redis Security

- Dedicated private VPC/subnet access only; TLS (`rediss://`) + `requirepass` / ACL authentication required in staging and production.
- Key prefixes strictly tenant-namespaced (`labops:v1:t:{tenant_id}:...`); never store raw passwords, MFA secrets, or JWT signing keys in Redis.

---

## 23. Secrets Management

- Zero secrets in Git history, Docker images, or Next.js `NEXT_PUBLIC_*` client bundles.
- Environment secrets injected via managed cloud secret manager (`DJANGO_SECRET_KEY`, `JWT_SIGNING_KEY`, `MFA_ENCRYPTION_KEY`, DB credentials, S3 keys, SMTP API keys, Sentry DSN) with scheduled rotation procedure.

---

## 24. Encryption in Transit

- HTTPS/TLS 1.2+ (prefer TLS 1.3) enforced at edge (`Strict-Transport-Security` HSTS header with `includeSubDomains`).
- TLS encrypted connections (`sslmode=require` / `verify-full`) between Django/Celery and managed PostgreSQL, `rediss://` to Redis, and HTTPS to S3.

---

## 25. Encryption at Rest

- Managed PostgreSQL storage & automated snapshots encrypted at rest (AES-256 / cloud KMS).
- S3 bucket encryption at rest.
- Application-level envelope encryption (`MFA_ENCRYPTION_KEY` / Fernet or KMS) on `users.mfa_secret_encrypted`.

---

## 26. Audit Logging

- Immutable append-only `audit_logs` (tenant-scoped) and `platform_audit_logs` (global control plane).
- **Redaction Rule:** Password fields, tokens, CSRF secrets, MFA secrets, raw file contents, and disallowed student contact values (`email`, `phone` under `PO-M57-03` & `M6-PO-06`) are **never** written to `audit_logs.changes`, notifications, analytics, exports, or stdout logs. Because `sanitize_audit_payload` defaults to preserving corporate/staff email patterns for security telemetry, `IndustryOps` services MUST explicitly omit or mask corporate `company_contacts` `email`/`phone` strings before writing `audit_logs.changes`.

---

## 27. Security Monitoring

- Sentry captures unhandled exceptions & performance traces with `send_default_pii = False` and explicit header/cookie scrubbing (`Cookie`, `Authorization`, `X-CSRFToken`).
- Structured security alerts monitored for: refresh-token reuse detections, repeated brute-force lockouts, RLS policy exceptions (`insufficient_privilege` / `42501`), dead-letter outbox spikes, and all Platform Super Admin actions.

---

## 28. Dependency Vulnerability Management

- Lockfiles (`poetry.lock`/`uv.lock` + `package-lock.json`/`pnpm-lock.yaml`) pinned deterministically.
- GitHub Actions CI runs `pip-audit` / `npm audit` / Dependabot + static SAST (`bandit` / `ruff` security rules) on every pull request.

---

## 29. Backup Security

- Automated encrypted PostgreSQL snapshots & WAL archives isolated in restricted cloud backup vault with separate IAM permissions (production web/worker IAM roles cannot delete backups).
- Staging restores never copy unmasked production PII/credentials without explicit privacy-safe anonymization (`Master PRD Sec 19.1`).

---

## 30. Incident Response

1. **Detection & Containment:** Alert triage → revoke compromised `user_sessions`, suspend affected credentials/tenants, or rotate signing keys.
2. **Evidence Preservation:** Snapshot `audit_logs`, `platform_audit_logs`, and proxy access logs (immutable).
3. **Notification & Remediation:** Notify affected Institutional Owners and statutory authorities as required under DPDP timelines once verified (`DATA_PRIVACY.md`), deploy fix, and document post-mortem.

---

## 31. Concrete Attack Scenarios & Mitigations

| # | Attack Scenario | Attack Vector | Multi-Layer Mitigation |
|---:|---|---|---|
| 1 | **Cross-Tenant IDOR** | Tenant A user substitutes Tenant B's asset/project UUID into `GET/PATCH /api/v1/labops/assets/{uuid}/` | Signed JWT `tid` locks `TenantContextMiddleware` → `SET LOCAL app.current_tenant_id = TenantA` → `FORCE RLS` returns 0 rows (`404 Not Found`); composite FK rejects cross-tenant parent links. |
| 2 | **Unauthorized QR Asset Lookup** | Unauthenticated visitor or competitor scans QR sticker `/q/{qr_identifier}` | Endpoint enforces authentication, active membership, and `labops.assets.view`; unauthenticated scans redirect to `/login`; cross-tenant scans return uniform `404`; `qr_identifier` is 128-bit+ unguessable. |
| 3 | **Malicious File Upload** | Attacker uploads `.html`/`.svg`/executable renamed `.pdf` or oversized payload | Presigner validates extension/MIME + S3 `content-length-range`; confirm step validates magic bytes (`%PDF-`) and file size; async malware scan gates `AVAILABLE`; S3 serves `Content-Disposition: attachment` + `nosniff`. |
| 4 | **Privilege Escalation** | Lab Technician calls `PATCH /api/v1/organization/roles/{id}/` or injects `"role": "institution_owner"` on profile update | Serializer allowlists forbid role fields on profile updates; RBAC enforces `organization.roles.manage`; membership permission changes immediately bump `permission_version`; `is_platform_admin` is immutable via tenant APIs. |
| 5 | **Tenant Switching Abuse** | Malicious script sends `X-Tenant-ID: <victim_uuid>` or calls `/auth/switch-tenant/` for unaffiliated college | `X-Tenant-ID` headers are ignored; `/auth/switch-tenant/` checks `ACTIVE` `memberships` row for `request.user.id` and CSRF token, returning `403` if unauthorized. |
| 6 | **Refresh Token Replay** | Attacker steals rotating `refresh_jwt` cookie and replays it after legitimate user already rotated | Presented `refresh_token_hash` misses active row or matches revoked family history → server revokes entire `token_family_id` immediately, clears sessions, and raises security audit alert. |
| 7 | **Cross-Tenant Cache Leakage** | Dashboard KPIs cached under generic `analytics:dashboard` key served across institutions | All Redis cache keys strictly require `labops:v1:t:{tenant_id}:analytics:{scope_hash}`; cache tests assert Tenant B never reads Tenant A keys. |
| 8 | **Background Worker Context Leakage** | Celery worker reusing pooled DB connection retains Tenant A's `app.current_tenant_id` into Tenant B's task | `set_config('app.current_tenant_id', ..., true)` (`SET LOCAL`) auto-clears at transaction commit/rollback; every task wraps execution in `with tenant_context(tenant_id):` under `labops_app` (`FORCE RLS`). |
| 9 | **Unauthorized Platform Admin Access** | Tenant user attempts `/api/v1/platform/tenants/` or tries `SET app.is_platform_admin = 'true'` via SQL/header | No `app.is_platform_admin` GUC exists anywhere in RLS; `labops_app` lacks `BYPASSRLS`; Control Plane checks `user.is_platform_admin`, verified TOTP MFA, separate DB alias, and logs `platform_audit_logs`. |
