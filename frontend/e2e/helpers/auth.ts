import { execFileSync } from "node:child_process";
import { createHmac } from "node:crypto";
import path from "node:path";
import { expect, Page, TestInfo } from "@playwright/test";

const BASE32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

export type E2EAdminScope = "phase2" | "phase3" | "m43" | "m45";
export type E2ERoleSlug =
  | "institution_owner"
  | "institution_admin"
  | "inventory_manager"
  | "lab_technician"
  | "read_only_user";

export interface E2ECredentials {
  email: string;
  password: string;
  secret: string;
  membershipId?: string;
  role?: E2ERoleSlug;
  tenantId?: string;
}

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

export function computeTotp(secretBase32: string, forTimeMs = Date.now()): string {
  const clean = secretBase32
    .replace(/=+$/g, "")
    .toUpperCase()
    .replace(/[^A-Z2-7]/g, "");
  let bits = 0;
  let value = 0;
  const bytes: number[] = [];
  for (const ch of clean) {
    const idx = BASE32_ALPHABET.indexOf(ch);
    if (idx === -1) {
      continue;
    }
    value = (value << 5) | idx;
    bits += 5;
    if (bits >= 8) {
      bytes.push((value >>> (bits - 8)) & 0xff);
      bits -= 8;
    }
  }
  const counter = Math.floor(forTimeMs / 1000 / 30);
  const counterBuf = Buffer.alloc(8);
  counterBuf.writeBigUInt64BE(BigInt(counter));
  const hmac = createHmac("sha1", Buffer.from(bytes)).update(counterBuf).digest();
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

export function isDynamicProvisioningAvailable(
  env: NodeJS.ProcessEnv = process.env
): boolean {
  return Boolean(env.DATABASE_HOST && env.DATABASE_NAME);
}

export function provisionIsolatedUser(options: {
  role?: E2ERoleSlug;
  mfaEnrolled?: boolean;
  prefix?: string;
}): E2ECredentials {
  const scriptPath = path.resolve(
    process.cwd(),
    "e2e",
    "helpers",
    "provision_e2e_user.py"
  );
  const pythonBin = process.env.PLAYWRIGHT_PYTHON_BIN || "python";
  const stdout = execFileSync(
    pythonBin,
    [
      scriptPath,
      "--role",
      options.role ?? "institution_admin",
      "--mode",
      options.mfaEnrolled === false ? "unenrolled" : "enrolled",
      "--prefix",
      options.prefix ?? "e2e-iso",
    ],
    {
      encoding: "utf-8",
      env: process.env,
    }
  );
  const parsed = JSON.parse(stdout) as {
    email: string;
    password: string;
    secret: string;
    membership_id: string;
    role: E2ERoleSlug;
    tenant_id: string;
  };
  emitCiSecretMasks([parsed.password, parsed.secret]);
  return {
    email: parsed.email,
    password: parsed.password,
    secret: parsed.secret,
    membershipId: parsed.membership_id,
    role: parsed.role,
    tenantId: parsed.tenant_id,
  };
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
