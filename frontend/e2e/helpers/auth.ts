import { execFileSync } from "node:child_process";
import { createHmac, randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { expect, Page, TestInfo } from "@playwright/test";

const BASE32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

export type E2EAdminScope = "phase2" | "phase3" | "m43" | "m45" | "m46" | "m47";
export type E2ERoleSlug =
  | "institution_owner"
  | "institution_admin"
  | "campus_admin"
  | "department_head"
  | "research_director"
  | "research_coordinator"
  | "faculty_member"
  | "inventory_manager"
  | "lab_technician"
  | "read_only_user"
  | "student_portal_user"
  | "industry_relations_officer"
  | "placement_officer"
  | "auditor";

export interface E2ETestAttemptContext {
  project: { name: string };
  repeatEachIndex?: number;
  retry?: number;
}

export interface E2ECredentials {
  email: string;
  password: string;
  secret: string;
  membershipId?: string;
  role?: E2ERoleSlug;
  tenantId?: string;
  scopeLevel?: string;
}

export interface E2EAdminCredentials {
  email: string | undefined;
  password: string | undefined;
  secret: string | undefined;
  source: "scoped-env" | "legacy-env" | "dynamic-db" | "missing";
}

export interface E2EOwnerCredentials {
  email: string | undefined;
  password: string | undefined;
  source: "env" | "dynamic-db" | "missing";
}

export interface ProvisionedUserInput {
  roleSlug: "institution_admin" | "institution_owner";
  enrolled: boolean;
  email: string;
  password: string;
  fullName: string;
  tenantSlug: string;
}

export type DynamicUserProvisioner = (input: ProvisionedUserInput) => {
  email: string;
  password: string;
  secret?: string;
};

export function emitCiSecretMasks(values: Array<string | undefined | null>): void {
  if (!process.env.CI) {
    return;
  }
  for (const val of values) {
    if (typeof val === "string" && val.length >= 6) {
      process.stdout.write(`::add-mask::${val}\n`);
    }
  }
}

export function base32Decode(encoded: string): Buffer {
  const clean = encoded.replace(/\s+/g, "").toUpperCase().replace(/=+$/g, "");
  let bits = 0;
  let value = 0;
  const bytes: number[] = [];
  for (const ch of clean) {
    const idx = BASE32_ALPHABET.indexOf(ch);
    if (idx === -1) {
      throw new Error(`Invalid base32 character: ${ch}`);
    }
    value = (value << 5) | idx;
    bits += 5;
    if (bits >= 8) {
      bytes.push((value >>> (bits - 8)) & 0xff);
      bits -= 8;
    }
  }
  return Buffer.from(bytes);
}

export function computeTotp(secretBase32: string, forTimeMs = Date.now()): string {
  const key = base32Decode(secretBase32);
  const counter = Math.floor(forTimeMs / 1000 / 30);
  const counterBuf = Buffer.alloc(8);
  counterBuf.writeBigUInt64BE(BigInt(counter), 0);
  const hmac = createHmac("sha1", key).update(counterBuf).digest();
  const offset = (hmac.at(-1) ?? 0) & 0x0f;
  const binary =
    (((hmac.at(offset) ?? 0) & 0x7f) << 24) |
    (((hmac.at(offset + 1) ?? 0) & 0xff) << 16) |
    (((hmac.at(offset + 2) ?? 0) & 0xff) << 8) |
    ((hmac.at(offset + 3) ?? 0) & 0xff);
  return String(binary % 1_000_000).padStart(6, "0");
}

export function getTotpStepRemainingMs(forTimeMs = Date.now()): number {
  return 30_000 - (forTimeMs % 30_000);
}

export async function waitForStableTotpWindow(minRemainingMs = 2000): Promise<void> {
  const remaining = getTotpStepRemainingMs();
  if (remaining < minRemainingMs) {
    await new Promise((resolve) => setTimeout(resolve, remaining + 150));
  }
}

function findFrontendRoot(): string {
  const candidates = [process.cwd(), path.resolve(process.cwd(), "frontend")];
  for (const candidate of candidates) {
    if (fs.existsSync(path.join(candidate, "e2e", "helpers", "provision_e2e_user.py"))) {
      return candidate;
    }
  }
  return process.cwd();
}

export function isDynamicProvisioningAvailable(
  env: NodeJS.ProcessEnv = process.env
): boolean {
  return Boolean(env.DATABASE_HOST && env.DATABASE_NAME);
}

function canProvisionDynamicUser(env: Record<string, string | undefined>): boolean {
  return Boolean(env.DATABASE_HOST && env.MFA_ENCRYPTION_KEY);
}

export function provisionIsolatedUser(options: {
  role?: E2ERoleSlug;
  mfaEnrolled?: boolean;
  prefix?: string;
  tenantSlug?: string;
  scopeLevel?: "TENANT" | "CAMPUS" | "DEPARTMENT" | "OWNED_ONLY";
}): E2ECredentials {
  const scriptPath = path.resolve(
    findFrontendRoot(),
    "e2e",
    "helpers",
    "provision_e2e_user.py"
  );
  const pythonBin =
    process.env.PLAYWRIGHT_PYTHON_BIN || process.env.LABOPS_PYTHON_BIN || "python";
  const args = [
    scriptPath,
    "--role",
    options.role ?? "institution_admin",
    "--mode",
    options.mfaEnrolled === false ? "unenrolled" : "enrolled",
    "--prefix",
    options.prefix ?? "e2e-iso",
  ];
  if (options.tenantSlug) {
    args.push("--tenant-slug", options.tenantSlug);
  }
  if (options.scopeLevel) {
    args.push("--scope-level", options.scopeLevel);
  }
  const stdout = execFileSync(pythonBin, args, {
    encoding: "utf-8",
    env: process.env,
  });
  const parsed = JSON.parse(stdout) as {
    email: string;
    password: string;
    secret: string;
    membership_id: string;
    role: E2ERoleSlug;
    tenant_id: string;
    scope_level?: string;
  };
  emitCiSecretMasks([parsed.password, parsed.secret]);
  return {
    email: parsed.email,
    password: parsed.password,
    secret: parsed.secret,
    membershipId: parsed.membership_id,
    role: parsed.role,
    tenantId: parsed.tenant_id,
    scopeLevel: parsed.scope_level,
  };
}

function defaultDynamicProvisioner(input: ProvisionedUserInput): {
  email: string;
  password: string;
  secret?: string;
} {
  const scriptPath = path.resolve(
    findFrontendRoot(),
    "e2e",
    "helpers",
    "provision_e2e_user.py"
  );
  const pythonBin =
    process.env.PLAYWRIGHT_PYTHON_BIN || process.env.LABOPS_PYTHON_BIN || "python";
  const args = [
    scriptPath,
    "--tenant-slug",
    input.tenantSlug,
    "--role-slug",
    input.roleSlug,
    "--email",
    input.email,
    "--password",
    input.password,
    "--full-name",
    input.fullName,
  ];
  if (input.enrolled) {
    args.push("--enrolled");
  }
  const stdout = execFileSync(pythonBin, args, {
    encoding: "utf-8",
    env: process.env,
  });
  const parsed = JSON.parse(stdout.trim()) as {
    email: string;
    password: string;
    secret?: string;
  };
  emitCiSecretMasks([parsed.password, parsed.secret]);
  return parsed;
}

export function resolveSeededAdminCredentials(
  scope: E2EAdminScope,
  projectName: string,
  env: NodeJS.ProcessEnv = process.env
): E2ECredentials | null {
  const isMobile = projectName.toLowerCase().includes("mobile");
  const projKey = isMobile ? "MOBILE" : "DESKTOP";
  const scopeKey = scope.toUpperCase();
  const scopedEmail = env[`PLAYWRIGHT_E2E_ADMIN_${scopeKey}_${projKey}_EMAIL`];
  const scopedSecret = env[`PLAYWRIGHT_E2E_ADMIN_${scopeKey}_${projKey}_SECRET`];
  const fallbackEmail = env[`PLAYWRIGHT_E2E_ADMIN_${projKey}_EMAIL`];
  const fallbackSecret = env[`PLAYWRIGHT_E2E_ADMIN_${projKey}_SECRET`];
  const password = env.PLAYWRIGHT_E2E_ADMIN_PASSWORD;

  const email = scopedEmail || fallbackEmail;
  const secret = scopedSecret || fallbackSecret;
  if (!email || !password || !secret) {
    return null;
  }
  return { email, password, secret, role: "institution_admin" };
}

export function getUnenrolledOwnerCredentials(
  testInfo: Pick<TestInfo, "project" | "retry" | "repeatEachIndex">,
  env: NodeJS.ProcessEnv = process.env
): E2ECredentials | null {
  const isMobile = testInfo.project.name.toLowerCase().includes("mobile");
  const tag = isMobile ? "mobile" : "desktop";
  if (isDynamicProvisioningAvailable(env)) {
    return provisionIsolatedUser({
      role: "institution_owner",
      mfaEnrolled: false,
      prefix: `owner-${tag}-i${testInfo.repeatEachIndex}-r${testInfo.retry}`,
    });
  }
  if (testInfo.retry === 0 && testInfo.repeatEachIndex === 0) {
    const email = isMobile
      ? env.PLAYWRIGHT_E2E_OWNER_MOBILE_EMAIL
      : env.PLAYWRIGHT_E2E_OWNER_DESKTOP_EMAIL;
    const password = env.PLAYWRIGHT_E2E_OWNER_PASSWORD;
    if (email && password) {
      return { email, password, secret: "", role: "institution_owner" };
    }
  }
  return null;
}

export function getEnrolledAdminCredentials(
  testInfo: Pick<TestInfo, "project" | "retry" | "repeatEachIndex">,
  scope: E2EAdminScope,
  env: NodeJS.ProcessEnv = process.env
): E2ECredentials | null {
  const tag = testInfo.project.name.toLowerCase().includes("mobile")
    ? "mobile"
    : "desktop";
  if (isDynamicProvisioningAvailable(env)) {
    return provisionIsolatedUser({
      role: "institution_admin",
      mfaEnrolled: true,
      prefix: `adm-${scope}-${tag}-i${testInfo.repeatEachIndex}-r${testInfo.retry}`,
    });
  }
  if (testInfo.retry === 0 && testInfo.repeatEachIndex === 0) {
    const seeded = resolveSeededAdminCredentials(scope, testInfo.project.name, env);
    if (seeded) {
      return seeded;
    }
  }
  return null;
}

/**
 * Resolve isolated TOTP admin credentials per Playwright spec & project so parallel
 * workers never collide on backend single-use RFC 6238 replay protection keys, and
 * repeats/retries allocate ephemeral DB-backed users when DB env is present.
 */
export function resolveE2EAdminCredentials(
  scope: E2EAdminScope,
  testInfo: E2ETestAttemptContext,
  options?: {
    env?: Record<string, string | undefined>;
    provisioner?: DynamicUserProvisioner;
  }
): E2EAdminCredentials {
  const env = options?.env ?? process.env;
  const projectTag = testInfo.project.name.toLowerCase().includes("mobile")
    ? "MOBILE"
    : "DESKTOP";
  const scopeTag = scope.toUpperCase();
  const repeatEachIndex = testInfo.repeatEachIndex ?? 0;
  const retry = testInfo.retry ?? 0;
  const password = env.PLAYWRIGHT_E2E_ADMIN_PASSWORD;

  const shouldProvisionFresh =
    repeatEachIndex > 0 || retry > 0 || env.PLAYWRIGHT_E2E_DYNAMIC_USERS === "1";

  if (shouldProvisionFresh && password && canProvisionDynamicUser(env)) {
    const provisioner = options?.provisioner ?? defaultDynamicProvisioner;
    const uniqueSuffix = randomUUID().slice(0, 8);
    const created = provisioner({
      roleSlug: "institution_admin",
      enrolled: true,
      email: `e2e-admin-${scope}-${projectTag.toLowerCase()}-r${repeatEachIndex}-t${retry}-${uniqueSuffix}@labops.internal`,
      password,
      fullName: `E2E Enrolled Admin ${scopeTag} ${projectTag} ${uniqueSuffix}`,
      tenantSlug: env.PLAYWRIGHT_E2E_TENANT_SLUG ?? "e2e-ci-workspace",
    });
    return {
      email: created.email,
      password: created.password,
      secret: created.secret,
      source: "dynamic-db",
    };
  }

  const scopedEmail = env[`PLAYWRIGHT_E2E_ADMIN_${scopeTag}_${projectTag}_EMAIL`];
  const scopedSecret = env[`PLAYWRIGHT_E2E_ADMIN_${scopeTag}_${projectTag}_SECRET`];
  if (scopedEmail && scopedSecret && password) {
    return {
      email: scopedEmail,
      password,
      secret: scopedSecret,
      source: "scoped-env",
    };
  }

  const legacyEmail = env[`PLAYWRIGHT_E2E_ADMIN_${projectTag}_EMAIL`];
  const legacySecret = env[`PLAYWRIGHT_E2E_ADMIN_${projectTag}_SECRET`];
  if (legacyEmail && legacySecret && password && repeatEachIndex === 0 && retry === 0) {
    return {
      email: legacyEmail,
      password,
      secret: legacySecret,
      source: "legacy-env",
    };
  }

  return {
    email: undefined,
    password: undefined,
    secret: undefined,
    source: "missing",
  };
}

/**
 * Resolve pre-enrollment owner credentials for Phase 2 enrollment E2E flow.
 * Repeats/retries provision a fresh pre-enrollment owner when DB env is available.
 */
export function resolveE2EOwnerCredentials(
  testInfo: E2ETestAttemptContext,
  options?: {
    env?: Record<string, string | undefined>;
    provisioner?: DynamicUserProvisioner;
  }
): E2EOwnerCredentials {
  const env = options?.env ?? process.env;
  const projectTag = testInfo.project.name.toLowerCase().includes("mobile")
    ? "MOBILE"
    : "DESKTOP";
  const repeatEachIndex = testInfo.repeatEachIndex ?? 0;
  const retry = testInfo.retry ?? 0;
  const password = env.PLAYWRIGHT_E2E_OWNER_PASSWORD;

  const shouldProvisionFresh =
    repeatEachIndex > 0 || retry > 0 || env.PLAYWRIGHT_E2E_DYNAMIC_USERS === "1";

  if (shouldProvisionFresh && password && canProvisionDynamicUser(env)) {
    const provisioner = options?.provisioner ?? defaultDynamicProvisioner;
    const uniqueSuffix = randomUUID().slice(0, 8);
    const created = provisioner({
      roleSlug: "institution_owner",
      enrolled: false,
      email: `e2e-owner-${projectTag.toLowerCase()}-r${repeatEachIndex}-t${retry}-${uniqueSuffix}@labops.internal`,
      password,
      fullName: `E2E Owner ${projectTag} ${uniqueSuffix}`,
      tenantSlug: env.PLAYWRIGHT_E2E_TENANT_SLUG ?? "e2e-ci-workspace",
    });
    return {
      email: created.email,
      password: created.password,
      source: "dynamic-db",
    };
  }

  const email = env[`PLAYWRIGHT_E2E_OWNER_${projectTag}_EMAIL`];
  if (email && password && repeatEachIndex === 0 && retry === 0) {
    return {
      email,
      password,
      source: "env",
    };
  }

  return {
    email: undefined,
    password: undefined,
    source: "missing",
  };
}

export async function completePasswordAndMfaSignIn(
  page: Page,
  creds: Pick<E2ECredentials, "email" | "password" | "secret">,
  options?: {
    startPath?: string;
    expectedMfaUrl?: RegExp;
    expectedUrl?: RegExp;
  }
): Promise<void> {
  if (options?.startPath) {
    await page.goto(options.startPath);
    await expect(page).toHaveURL(/\/login/);
  } else {
    await page.goto("/login");
  }

  await page.locator("#login-email").fill(creds.email);
  await page.locator("#login-password").fill(creds.password);
  await page.getByRole("button", { name: /^Sign In$/i }).click();

  await page.waitForURL(options?.expectedMfaUrl ?? /\/mfa(\?|$)/, { timeout: 30_000 });
  await waitForStableTotpWindow();
  await page.locator("#mfa-code").fill(computeTotp(creds.secret));
  await page
    .getByRole("button", { name: /(Verify & Continue|Activate MFA & Continue)/i })
    .click();

  await page.waitForURL(options?.expectedUrl ?? /\/dashboard/, { timeout: 30_000 });
}

export async function signOutAndAssertRedirect(page: Page): Promise<void> {
  await page.getByRole("button", { name: "Sign Out", exact: true }).click();
  await page.waitForURL(/\/login/, { timeout: 30_000 });
}

export async function readCsrfCookie(page: Page): Promise<string> {
  const cookies = await page.context().cookies();
  const csrf = cookies.find((c) => c.name === "csrftoken");
  if (!csrf?.value) {
    const res = await page.request.get("/api/v1/auth/csrf/");
    expect(res.ok()).toBe(true);
    const updated = await page.context().cookies();
    return updated.find((c) => c.name === "csrftoken")?.value ?? "";
  }
  return csrf.value;
}
