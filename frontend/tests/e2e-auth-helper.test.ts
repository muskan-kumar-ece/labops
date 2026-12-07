import { describe, expect, it, vi } from "vitest";

import {
  computeTotp,
  E2EAdminScope,
  getEnrolledAdminCredentials,
  getTotpStepRemainingMs,
  getUnenrolledOwnerCredentials,
  resolveE2EAdminCredentials,
  resolveE2EOwnerCredentials,
  resolveSeededAdminCredentials,
} from "@/e2e/helpers/auth";

const BASE32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

function asciiToBase32(ascii: string): string {
  let bits = 0;
  let value = 0;
  let out = "";
  for (const byte of Buffer.from(ascii, "ascii")) {
    value = (value << 8) | byte;
    bits += 8;
    while (bits >= 5) {
      out += BASE32_ALPHABET[(value >>> (bits - 5)) & 31] ?? "";
      bits -= 5;
    }
  }
  if (bits > 0) {
    out += BASE32_ALPHABET[(value << (5 - bits)) & 31] ?? "";
  }
  return out;
}

describe("E2E Auth & TOTP Isolation Helper", () => {
  it("computes standard RFC 6238 SHA-1 6-digit TOTP codes and remaining slot window", () => {
    const rfcTestKey = asciiToBase32("12345678901234567890");
    expect(computeTotp(rfcTestKey, 59_000)).toBe("287082");
    expect(computeTotp(rfcTestKey, 1_111_111_109_000)).toBe("081804");
    expect(computeTotp(` ${rfcTestKey.toLowerCase()} === `, 59_000)).toBe("287082");
    expect(getTotpStepRemainingMs(29_000)).toBe(1000);
    expect(getTotpStepRemainingMs(30_000)).toBe(30_000);
  });

  it("isolates enrolled admin credentials across all 6 specs and both browser projects", () => {
    const scopes: E2EAdminScope[] = ["phase2", "phase3", "m43", "m45", "m46", "m47"];
    const env: Record<string, string | undefined> = {
      PLAYWRIGHT_E2E_ADMIN_PASSWORD: "E2EAdminPass!2026",
    };
    for (const scope of scopes) {
      for (const projectTag of ["DESKTOP", "MOBILE"] as const) {
        const s = scope.toUpperCase();
        env[`PLAYWRIGHT_E2E_ADMIN_${s}_${projectTag}_EMAIL`] =
          `e2e-admin-${scope}-${projectTag.toLowerCase()}@labops.internal`;
        env[`PLAYWRIGHT_E2E_ADMIN_${s}_${projectTag}_SECRET`] = `SECRET${s}${projectTag}`;
      }
    }

    const seenEmails = new Set<string>();
    const seenSecrets = new Set<string>();
    for (const scope of scopes) {
      for (const projectName of ["desktop-chromium", "mobile-chromium"]) {
        const creds = resolveE2EAdminCredentials(
          scope,
          { project: { name: projectName }, repeatEachIndex: 0, retry: 0 },
          { env }
        );
        expect(creds.source).toBe("scoped-env");
        expect(creds.email).toBeDefined();
        expect(creds.secret).toBeDefined();
        expect(creds.password).toBe("E2EAdminPass!2026");
        seenEmails.add(creds.email!);
        seenSecrets.add(creds.secret!);
      }
    }

    // 6 specs x 2 projects = 12 distinct enrolled admins (zero shared TOTP replay buckets)
    expect(seenEmails.size).toBe(12);
    expect(seenSecrets.size).toBe(12);
  });

  it("allocates fresh DB-backed credentials on retries and repeat runs instead of reusing consumed TOTP users", () => {
    const provisioner = vi.fn((input) => ({
      email: input.email,
      password: input.password,
      secret: "AAAAAAAAAAAAAAAA",
    }));
    const env: Record<string, string | undefined> = {
      DATABASE_HOST: "localhost",
      MFA_ENCRYPTION_KEY: "test-fernet-key",
      PLAYWRIGHT_E2E_TENANT_SLUG: "e2e-ci-workspace",
      PLAYWRIGHT_E2E_ADMIN_PASSWORD: "E2EAdminPass!2026",
      PLAYWRIGHT_E2E_ADMIN_M46_DESKTOP_EMAIL: "e2e-admin-m46-desktop@labops.internal",
      PLAYWRIGHT_E2E_ADMIN_M46_DESKTOP_SECRET: "BBBBBBBBBBBBBBBB",
      PLAYWRIGHT_E2E_OWNER_DESKTOP_EMAIL: "e2e-owner-desktop@labops.internal",
      PLAYWRIGHT_E2E_OWNER_PASSWORD: "E2EOwnerPass!2026",
    };

    const repeatCreds = resolveE2EAdminCredentials(
      "m46",
      { project: { name: "desktop-chromium" }, repeatEachIndex: 1, retry: 0 },
      { env, provisioner }
    );
    expect(repeatCreds.source).toBe("dynamic-db");
    expect(repeatCreds.email).toMatch(/^e2e-admin-m46-desktop-r1-t0-/);
    expect(repeatCreds.secret).toBe("AAAAAAAAAAAAAAAA");
    expect(provisioner).toHaveBeenCalledWith(
      expect.objectContaining({
        roleSlug: "institution_admin",
        enrolled: true,
        tenantSlug: "e2e-ci-workspace",
      })
    );

    const retryOwner = resolveE2EOwnerCredentials(
      { project: { name: "desktop-chromium" }, repeatEachIndex: 0, retry: 1 },
      { env, provisioner }
    );
    expect(retryOwner.source).toBe("dynamic-db");
    expect(retryOwner.email).toMatch(/^e2e-owner-desktop-r0-t1-/);
    expect(provisioner).toHaveBeenLastCalledWith(
      expect.objectContaining({
        roleSlug: "institution_owner",
        enrolled: false,
      })
    );
  });

  it("never replays static env credentials on repeats when DB provisioning is unavailable", () => {
    const env: Record<string, string | undefined> = {
      PLAYWRIGHT_E2E_ADMIN_PASSWORD: "E2EAdminPass!2026",
      PLAYWRIGHT_E2E_ADMIN_M46_DESKTOP_EMAIL: "e2e-admin-m46-desktop@labops.internal",
      PLAYWRIGHT_E2E_ADMIN_M46_DESKTOP_SECRET: "BBBBBBBBBBBBBBBB",
    };

    const repeatAttempt = resolveE2EAdminCredentials(
      "m46",
      { project: { name: "desktop-chromium" }, repeatEachIndex: 1, retry: 0 },
      { env }
    );
    expect(repeatAttempt.source).toBe("scoped-env");

    const legacyRepeatAttempt = resolveE2EAdminCredentials(
      "m46",
      { project: { name: "desktop-chromium" }, repeatEachIndex: 1, retry: 0 },
      {
        env: {
          PLAYWRIGHT_E2E_ADMIN_PASSWORD: "E2EAdminPass!2026",
          PLAYWRIGHT_E2E_ADMIN_DESKTOP_EMAIL: "legacy@labops.internal",
          PLAYWRIGHT_E2E_ADMIN_DESKTOP_SECRET: "CCCCCCCCCCCCCCCC",
        },
      }
    );
    expect(legacyRepeatAttempt.source).toBe("missing");
  });

  it("isolates M4.5 per-spec enrolled admins and refuses offline repeat reuse", () => {
    const sampleEnv: NodeJS.ProcessEnv = {
      NODE_ENV: "test",
      PLAYWRIGHT_E2E_ADMIN_PASSWORD: "test-pass-value",
      PLAYWRIGHT_E2E_ADMIN_M43_DESKTOP_EMAIL: "m43-d@labops.internal",
      PLAYWRIGHT_E2E_ADMIN_M43_DESKTOP_SECRET: asciiToBase32("M43DesktopSecretKey"),
      PLAYWRIGHT_E2E_ADMIN_M45_MOBILE_EMAIL: "m45-m@labops.internal",
      PLAYWRIGHT_E2E_ADMIN_M45_MOBILE_SECRET: asciiToBase32("M45MobileSecretKey!"),
    };

    const m43Desktop = resolveSeededAdminCredentials(
      "m43",
      "desktop-chromium",
      sampleEnv
    );
    expect(m43Desktop?.email).toBe("m43-d@labops.internal");

    const m45Mobile = resolveSeededAdminCredentials("m45", "mobile-chromium", sampleEnv);
    expect(m45Mobile?.email).toBe("m45-m@labops.internal");

    const repeatCred = getEnrolledAdminCredentials(
      {
        project: { name: "desktop-chromium" } as never,
        retry: 0,
        repeatEachIndex: 1,
      },
      "m43",
      sampleEnv
    );
    expect(repeatCred).toBeNull();
  });

  it("uses seeded unenrolled owner on first attempt and refuses reuse on repeat/retry when offline", () => {
    const sampleEnv: NodeJS.ProcessEnv = {
      NODE_ENV: "test",
      PLAYWRIGHT_E2E_OWNER_DESKTOP_EMAIL: "owner-d@labops.internal",
      PLAYWRIGHT_E2E_OWNER_PASSWORD: "owner-pass-value",
    };

    const initial = getUnenrolledOwnerCredentials(
      {
        project: { name: "desktop-chromium" } as never,
        retry: 0,
        repeatEachIndex: 0,
      },
      sampleEnv
    );
    expect(initial?.email).toBe("owner-d@labops.internal");

    const repeated = getUnenrolledOwnerCredentials(
      {
        project: { name: "desktop-chromium" } as never,
        retry: 0,
        repeatEachIndex: 2,
      },
      sampleEnv
    );
    expect(repeated).toBeNull();
  });
});
