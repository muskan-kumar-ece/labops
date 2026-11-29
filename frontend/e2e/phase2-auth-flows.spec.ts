import { createHmac } from "node:crypto";
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const BASE32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

function computeTotp(secretBase32: string, forTimeMs = Date.now()): string {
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

function getCredentials(projectName: string) {
  const isMobile = projectName.includes("mobile");
  return {
    ownerEmail: isMobile
      ? process.env.PLAYWRIGHT_E2E_OWNER_MOBILE_EMAIL
      : process.env.PLAYWRIGHT_E2E_OWNER_DESKTOP_EMAIL,
    ownerPassword: process.env.PLAYWRIGHT_E2E_OWNER_PASSWORD,
    adminEmail: isMobile
      ? process.env.PLAYWRIGHT_E2E_ADMIN_MOBILE_EMAIL
      : process.env.PLAYWRIGHT_E2E_ADMIN_DESKTOP_EMAIL,
    adminPassword: process.env.PLAYWRIGHT_E2E_ADMIN_PASSWORD,
    adminSecret: isMobile
      ? process.env.PLAYWRIGHT_E2E_ADMIN_MOBILE_SECRET
      : process.env.PLAYWRIGHT_E2E_ADMIN_DESKTOP_SECRET,
  };
}

test.describe("Phase 2 Authenticated Flows, SSR MFA Gate & Accessibility", () => {
  test("mandatory-MFA pre-enrollment blocks SSR /dashboard, completes TOTP enrollment, renders workspace, and signs out", async ({
    page,
  }, testInfo) => {
    const { ownerEmail, ownerPassword } = getCredentials(testInfo.project.name);
    test.skip(
      !ownerEmail || !ownerPassword,
      "Requires CI/seeded PLAYWRIGHT_E2E_OWNER_* credentials with live PostgreSQL + Redis backend."
    );

    await page.goto("/login");
    await expect(
      page.getByRole("heading", { level: 1, name: /Sign in to LabOps/i })
    ).toBeVisible();

    await page.locator("#login-email").fill(ownerEmail!);
    await page.locator("#login-password").fill(ownerPassword!);
    await page.getByRole("button", { name: /^Sign In$/i }).click();

    await page.waitForURL(/\/mfa\?enroll=1/);
    await expect(
      page.getByRole("heading", {
        level: 1,
        name: /Enroll Authenticator App \(TOTP\)/i,
      })
    ).toBeVisible();

    // AUDIT-MED-04: Direct navigation to /dashboard before completing mandatory MFA must redirect SSR back to /mfa?enroll=1
    await page.goto("/dashboard");
    await page.waitForURL(/\/mfa\?enroll=1/);

    const secretLocator = page.locator("code").first();
    await expect(secretLocator).toBeVisible();
    const secretText = (await secretLocator.textContent())?.trim() ?? "";
    expect(secretText.length).toBeGreaterThanOrEqual(16);

    await page.locator("#mfa-code").fill(computeTotp(secretText));
    await page.getByRole("button", { name: /Activate MFA & Continue/i }).click();

    await expect(
      page.getByRole("heading", { level: 1, name: /Save Your Backup Codes/i })
    ).toBeVisible();
    await page.getByRole("button", { name: /I Have Stored My Codes Safely/i }).click();

    await page.waitForURL(/\/dashboard/);
    await expect(
      page.getByRole("heading", { level: 1, name: /E2E Institutional Workspace/i })
    ).toBeVisible();

    const axeResults = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag22aa"])
      .analyze();
    const blocking = axeResults.violations.filter(
      (v) => v.impact === "serious" || v.impact === "critical"
    );
    expect(blocking).toEqual([]);

    await page.getByRole("button", { name: "Sign Out", exact: true }).click();
    await page.waitForURL(/\/login/);

    // Verify revoked session no longer accesses SSR protected /dashboard
    await page.goto("/dashboard");
    await page.waitForURL(/\/login/);
  });

  test("enrolled admin MFA challenge blocks unverified /dashboard, completes TOTP sign-in, inspects settings, and signs out", async ({
    page,
  }, testInfo) => {
    const { adminEmail, adminPassword, adminSecret } = getCredentials(
      testInfo.project.name
    );
    test.skip(
      !adminEmail || !adminPassword || !adminSecret,
      "Requires CI/seeded PLAYWRIGHT_E2E_ADMIN_* credentials with live PostgreSQL + Redis backend."
    );

    await page.goto("/login");
    await page.locator("#login-email").fill(adminEmail!);
    await page.locator("#login-password").fill(adminPassword!);
    await page.getByRole("button", { name: /^Sign In$/i }).click();

    await page.waitForURL(/\/mfa$/);
    await expect(
      page.getByRole("heading", { level: 1, name: /Two-Factor Verification/i })
    ).toBeVisible();

    // Unverified pre-challenge session has no cookies; direct navigation to /dashboard must bounce SSR to /login
    await page.goto("/dashboard");
    await page.waitForURL(/\/login/);

    await page.locator("#login-email").fill(adminEmail!);
    await page.locator("#login-password").fill(adminPassword!);
    await page.getByRole("button", { name: /^Sign In$/i }).click();
    await page.waitForURL(/\/mfa$/);

    await page.locator("#mfa-code").fill(computeTotp(adminSecret!));
    await page.getByRole("button", { name: /Verify & Continue/i }).click();

    await page.waitForURL(/\/dashboard/);
    const schemaRes = await page.request.get("/api/v1/schema/");
    expect(schemaRes.status()).toBe(200);
    const schemaText = await schemaRes.text();
    expect(schemaText).toContain("openapi:");
    expect(schemaText).toContain("/health/live/");

    await page.goto("/settings");
    await expect(
      page.getByRole("heading", { level: 1, name: /Security & Active Sessions/i })
    ).toBeVisible();
    await expect(page.getByText(/Current/i).first()).toBeVisible();

    const axeResults = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag22aa"])
      .analyze();
    const blocking = axeResults.violations.filter(
      (v) => v.impact === "serious" || v.impact === "critical"
    );
    expect(blocking).toEqual([]);

    await page.getByRole("button", { name: "Sign Out", exact: true }).click();
    await page.waitForURL(/\/login/);
  });
});
