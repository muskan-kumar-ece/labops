/** Typed frontend models for Phase-2 Authentication, RBAC & Organization Admin. */

export type ScopeLevel = "TENANT" | "CAMPUS" | "DEPARTMENT" | "OWNED_ONLY";

export type MembershipStatus = "INVITED" | "ACTIVE" | "SUSPENDED" | "REVOKED";

export type TenantStatus =
  | "PENDING_ACTIVATION"
  | "PILOT"
  | "ACTIVE"
  | "GRACE_PERIOD"
  | "EXPIRED_RESTRICTED"
  | "SUSPENDED"
  | "TERMINATED";

export type InvitationStatus = "PENDING" | "ACCEPTED" | "EXPIRED" | "REVOKED";

export type OverrideEffect = "GRANT" | "DENY";

export interface AuthUser {
  id: string;
  email: string;
  full_name: string;
  phone: string;
  is_platform_admin: boolean;
  mfa_enabled: boolean;
  status: string;
}

export interface ActiveTenant {
  id: string;
  name: string;
  slug: string;
  institution_type: string;
  status: TenantStatus;
  timezone: string;
}

export interface ActiveMembership {
  id: string;
  scope_level: ScopeLevel;
  primary_campus_id: string | null;
  primary_department_id: string | null;
  scoped_campus_ids: string[];
  scoped_department_ids: string[];
  permission_version: number;
}

export interface WorkspaceOption {
  membership_id: string;
  tenant_id: string;
  tenant_name: string;
  tenant_slug: string;
  tenant_status: TenantStatus;
  membership_status: MembershipStatus;
}

export interface SubscriptionSummary {
  status: string;
  is_write_restricted: boolean;
  grace_period_days: number;
  expires_at: string | null;
  grace_ends_at: string | null;
}

export interface AuthContextPayload {
  user: AuthUser;
  active_tenant: ActiveTenant | null;
  membership: ActiveMembership | null;
  subscription?: SubscriptionSummary | null;
  roles: string[];
  permissions: string[];
  platform_permissions?: string[];
  requires_mfa: boolean;
  mfa_verified: boolean;
  session_id: string | null;
  workspaces: WorkspaceOption[];
}

export interface LoginResponse extends Partial<AuthContextPayload> {
  authenticated: boolean;
  mfa_required: boolean;
  mfa_enrollment_required: boolean;
  challenge_token?: string | null;
}

export interface MfaVerifyResponse extends AuthContextPayload {
  authenticated: boolean;
  mfa_verified: boolean;
  recovery_codes?: string[];
}

export interface CampusRecord {
  id: string;
  tenant_id: string;
  name: string;
  code: string;
  address: string;
  is_default: boolean;
  status: "ACTIVE" | "INACTIVE";
  created_at: string;
  updated_at: string;
}

export interface DepartmentRecord {
  id: string;
  tenant_id: string;
  campus_id: string;
  name: string;
  code: string;
  head_membership_id: string | null;
  status: "ACTIVE" | "INACTIVE";
  created_at: string;
  updated_at: string;
}

export interface InvitationRecord {
  id: string;
  tenant_id: string;
  email: string;
  full_name: string;
  intended_role_ids: string[];
  primary_campus_id: string | null;
  primary_department_id: string | null;
  status: InvitationStatus;
  expires_at: string;
  accepted_at: string | null;
  created_at: string;
  accept_path?: string;
}

export interface PermissionCatalogItem {
  id: string;
  code: string;
  module_namespace: string;
  resource: string;
  action: string;
  description: string;
}

export interface RoleRecord {
  id: string;
  tenant_id: string;
  name: string;
  slug: string;
  description: string;
  default_scope: ScopeLevel;
  is_system_role: boolean;
  is_portal_role: boolean;
  is_active: boolean;
  permission_codes: string[];
  member_count: number;
}

export interface MemberRoleBrief {
  id: string;
  slug: string;
  name: string;
}

export interface MemberOverrideRecord {
  id: string;
  permission_code: string;
  effect: OverrideEffect;
  reason: string;
}

export interface MemberRecord {
  id: string;
  user_id: string;
  email: string;
  full_name: string;
  mfa_enabled: boolean;
  status: MembershipStatus;
  scope_level: ScopeLevel;
  primary_campus_id: string | null;
  primary_department_id: string | null;
  scoped_campus_ids: string[];
  scoped_department_ids: string[];
  permission_version: number;
  joined_at: string | null;
  roles: MemberRoleBrief[];
  overrides: MemberOverrideRecord[];
}

export interface SessionRecord {
  id: string;
  active_tenant_id: string | null;
  ip_address: string | null;
  user_agent: string;
  mfa_verified: boolean;
  last_used_at: string;
  expires_at: string;
  created_at: string;
  is_current: boolean;
}

export interface TenantProfileRecord {
  id: string;
  name: string;
  slug: string;
  institution_type: string;
  legal_name: string;
  registration_identifier: string;
  gstin: string | null;
  billing_email: string;
  address: string;
  state_code: string;
  timezone: string;
  status: TenantStatus;
}

export interface PlatformTenantRecord {
  id: string;
  name: string;
  slug: string;
  institution_type: string;
  legal_name: string;
  registration_identifier: string;
  gstin: string | null;
  billing_email: string;
  address: string;
  state_code: string;
  timezone: string;
  status: TenantStatus;
  created_at: string;
  updated_at: string;
}

export interface TenantAuditRecord {
  id: string;
  tenant_id: string;
  actor_user_id: string | null;
  actor_membership_id: string | null;
  action: string;
  resource_type: string;
  resource_id: string | null;
  changes: Record<string, unknown>;
  ip_address: string | null;
  request_id: string;
  created_at: string;
}

export interface PlatformAuditRecord {
  id: string;
  actor_user_id: string;
  target_tenant_id: string | null;
  action: string;
  reason: string;
  metadata: Record<string, unknown>;
  ip_address: string | null;
  request_id: string;
  created_at: string;
}

export interface PaginatedResponse<T> {
  count?: number;
  next?: string | null;
  previous?: string | null;
  results: T[];
}
