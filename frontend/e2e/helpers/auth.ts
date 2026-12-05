import { execFileSync } from "node:child_process";
import { createHmac, randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";

const BASE32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

export type E2EAdminScope = "phase2" | "phase3" | "m43" | "m46";

export interface E2ETestAttemptContext {
  project: { name: string };
  repeatEachIndex?: number;
  retry?: number;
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

function findRepoRoot(): string {
  const candidates = [process.cwd(), path.resolve(process.cwd(), "..")];
  for (const candidate of candidates) {
    if (fs.existsSync(path.join(candidate, "backend", "manage.py"))) {
      return candidate;
    }
  }
  return path.resolve(process.cwd(), "..");
}

function defaultDynamicProvisioner(input: ProvisionedUserInput): {
  email: string;
  password: string;
  secret?: string;
} {
  const repoRoot = findRepoRoot();
  const scriptPath = path.join(
    repoRoot,
    "frontend",
    "e2e",
    "helpers",
    "provision_e2e_user.py"
  );
  const pythonBin = process.env.LABOPS_PYTHON_BIN || "python";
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
    cwd: path.join(repoRoot, "backend"),
    env: process.env,
    encoding: "utf-8",
  });
  return JSON.parse(stdout.trim()) as {
    email: string;
    password: string;
    secret?: string;
  };
}

function canProvisionDynamicUser(env: Record<string, string | undefined>): boolean {
  return Boolean(env.DATABASE_HOST && env.MFA_ENCRYPTION_KEY);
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
