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

function getAdminCredentials(projectName: string) {
  const isMobile = projectName.includes("mobile");
  return {
    adminEmail: isMobile
      ? process.env.PLAYWRIGHT_E2E_ADMIN_MOBILE_EMAIL
      : process.env.PLAYWRIGHT_E2E_ADMIN_DESKTOP_EMAIL,
    adminPassword: process.env.PLAYWRIGHT_E2E_ADMIN_PASSWORD,
    adminSecret: isMobile
      ? process.env.PLAYWRIGHT_E2E_ADMIN_MOBILE_SECRET
      : process.env.PLAYWRIGHT_E2E_ADMIN_DESKTOP_SECRET,
  };
}

test.describe("Phase 3 Shared Services, Commercial Routes & Accessibility", () => {
  const protectedRoutes = [
    "/billing",
    "/notifications",
    "/organization/exports",
    "/platform/plans",
    "/platform/support-tickets",
  ];

  for (const route of protectedRoutes) {
    test(`redirects unauthenticated SSR visitor on ${route} cleanly to /login`, async ({
      page,
    }) => {
      await page.goto(route);
      await page.waitForURL(/\/login/);
      const results = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag22aa"])
        .analyze();
      const blocking = results.violations.filter(
        (v) => v.impact === "serious" || v.impact === "critical"
      );
      expect(blocking).toEqual([]);
    });
  }

  test("authenticated admin navigates billing, notifications & exports routes with zero serious WCAG violations", async ({
    page,
  }, testInfo) => {
    const { adminEmail, adminPassword, adminSecret } = getAdminCredentials(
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
    await page.locator("#mfa-code").fill(computeTotp(adminSecret!));
    await page
      .getByRole("button", { name: /(Verify & Continue|Activate MFA & Continue)/i })
      .click();
    await page.waitForURL(/\/dashboard/);

    for (const target of ["/billing", "/notifications", "/organization/exports"]) {
      await page.goto(target);
      await page.waitForLoadState("networkidle");
      const axeResults = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag22aa"])
        .analyze();
      const blocking = axeResults.violations.filter(
        (v) => v.impact === "serious" || v.impact === "critical"
      );
      expect(blocking).toEqual([]);
    }

    await page.getByRole("button", { name: "Sign Out", exact: true }).click();
    await page.waitForURL(/\/login/);
  });
});
