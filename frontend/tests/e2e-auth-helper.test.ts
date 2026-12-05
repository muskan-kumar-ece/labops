import { describe, expect, it, vi } from "vitest";

import {
  computeTotp,
  E2EAdminScope,
  resolveE2EAdminCredentials,
  resolveE2EOwnerCredentials,
} from "@/e2e/helpers/auth";

describe("E2E Auth & TOTP Isolation Helper", () => {
  it("computes standard RFC 6238 SHA-1 6-digit TOTP codes tolerating whitespace and padding", () => {
    // RFC 6238 test secret ("12345678901234567890" -> GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ)
    // At t = 59s (step 1), RFC 6238 SHA-1 yields 287082 -> last 6 digits = 287082
    expect(computeTotp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 59_000)).toBe("287082");
    expect(computeTotp(" gezd gnbv gy3t qojq gezd gnbv gy3t qojq === ", 59_000)).toBe(
      "287082"
    );
  });

  it("isolates enrolled admin credentials across all 4 specs and both browser projects", () => {
    const scopes: E2EAdminScope[] = ["phase2", "phase3", "m43", "m46"];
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

    // 4 specs x 2 projects = 8 distinct enrolled admins (zero shared TOTP replay buckets)
    expect(seenEmails.size).toBe(8);
    expect(seenSecrets.size).toBe(8);
  });

  it("allocates fresh DB-backed credentials on retries and repeat runs instead of reusing consumed TOTP users", () => {
    const provisioner = vi.fn((input) => ({
      email: input.email,
      password: input.password,
      secret: "FRESHSECRET234567",
    }));
    const env: Record<string, string | undefined> = {
      DATABASE_HOST: "localhost",
      MFA_ENCRYPTION_KEY: "test-fernet-key",
      PLAYWRIGHT_E2E_TENANT_SLUG: "e2e-ci-workspace",
      PLAYWRIGHT_E2E_ADMIN_PASSWORD: "E2EAdminPass!2026",
      PLAYWRIGHT_E2E_ADMIN_M46_DESKTOP_EMAIL: "e2e-admin-m46-desktop@labops.internal",
      PLAYWRIGHT_E2E_ADMIN_M46_DESKTOP_SECRET: "STATICSECRET23456",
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
    expect(repeatCreds.secret).toBe("FRESHSECRET234567");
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
      PLAYWRIGHT_E2E_ADMIN_M46_DESKTOP_SECRET: "STATICSECRET23456",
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
          PLAYWRIGHT_E2E_ADMIN_DESKTOP_SECRET: "LEGACYSECRET23456",
        },
      }
    );
    expect(legacyRepeatAttempt.source).toBe("missing");
  });
});
