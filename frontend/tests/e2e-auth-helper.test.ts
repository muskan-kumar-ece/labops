import { describe, expect, it } from "vitest";

import {
  computeTotp,
  getEnrolledAdminCredentials,
  getTotpStepRemainingMs,
  getUnenrolledOwnerCredentials,
  resolveSeededAdminCredentials,
} from "../e2e/helpers/auth";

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

describe("Playwright Isolated MFA & Credential Helpers", () => {
  it("computes deterministic RFC 6238 SHA1 TOTP codes and remaining slot window", () => {
    const rfcTestKey = asciiToBase32("12345678901234567890");
    expect(computeTotp(rfcTestKey, 59 * 1000)).toBe("287082");
    expect(computeTotp(rfcTestKey, 1111111109 * 1000)).toBe("081804");
    expect(getTotpStepRemainingMs(29_000)).toBe(1000);
    expect(getTotpStepRemainingMs(30_000)).toBe(30_000);
  });

  it("isolates enrolled admin credentials per spec scope and desktop/mobile project", () => {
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
    // Repeat index > 0 must NOT reuse seeded account; returns null when DB env unavailable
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
