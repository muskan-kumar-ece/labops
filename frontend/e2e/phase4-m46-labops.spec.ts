import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import crypto from "crypto";

function base32Decode(encoded: string): Buffer {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  const cleaned = encoded.toUpperCase().replace(/=+$/, "").replace(/\s+/g, "");
  let bits = "";
  for (const ch of cleaned) {
    const idx = alphabet.indexOf(ch);
    if (idx === -1) {
      throw new Error(`Invalid base32 character: ${ch}`);
    }
    bits += idx.toString(2).padStart(5, "0");
  }
  const bytes: number[] = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) {
    bytes.push(Number.parseInt(bits.slice(i, i + 8), 2));
  }
  return Buffer.from(bytes);
}

function computeTotp(secret: string, atMs = Date.now()): string {
  const key = base32Decode(secret);
  const counter = BigInt(Math.floor(atMs / 1000 / 30));
  const msg = Buffer.alloc(8);
  msg.writeBigUInt64BE(counter, 0);
  const hmac = crypto.createHmac("sha1", key).update(msg).digest();
  const offset = (hmac[hmac.length - 1] ?? 0) & 0x0f;
  const codeInt =
    ((((hmac[offset] ?? 0) & 0x7f) << 24) |
      (((hmac[offset + 1] ?? 0) & 0xff) << 16) |
      (((hmac[offset + 2] ?? 0) & 0xff) << 8) |
      ((hmac[offset + 3] ?? 0) & 0xff)) %
    1000000;
  return String(codeInt).padStart(6, "0");
}

function getAdminCredentials(projectName: string) {
  const isMobile = projectName.toLowerCase().includes("mobile");
  return {
    email: isMobile
      ? process.env.PLAYWRIGHT_E2E_ADMIN_MOBILE_EMAIL
      : process.env.PLAYWRIGHT_E2E_ADMIN_DESKTOP_EMAIL,
    password: process.env.PLAYWRIGHT_E2E_ADMIN_PASSWORD,
    secret: isMobile
      ? process.env.PLAYWRIGHT_E2E_ADMIN_MOBILE_SECRET
      : process.env.PLAYWRIGHT_E2E_ADMIN_DESKTOP_SECRET,
  };
}

async function assertAccessible(page: import("@playwright/test").Page) {
  const axe = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag22aa"])
    .analyze();
  const blocking = axe.violations.filter(
    (v) => v.impact === "serious" || v.impact === "critical"
  );
  expect(blocking).toEqual([]);
}

test.describe("M4.6 Bookings & Bulk Asset Imports E2E & Accessibility", () => {
  test("SSR gate preserves /labops/bookings & /labops/assets/import deep links with zero Axe violations", async ({
    page,
  }) => {
    await page.goto("/labops/bookings");
    await page.waitForURL(/\/login\?next=%2Flabops%2Fbookings/);
    await assertAccessible(page);

    await page.goto("/labops/assets/import");
    await page.waitForURL(/\/login\?next=%2Flabops%2Fassets%2Fimport/);
    await assertAccessible(page);
  });

  test("authenticated admin checks Bookings & Bulk Asset Import UI without Axe violations", async ({
    page,
  }, testInfo) => {
    const { email, password, secret } = getAdminCredentials(testInfo.project.name);
    test.skip(
      !email || !password || !secret,
      "Requires CI/seeded PLAYWRIGHT_E2E_ADMIN_* credentials with live PostgreSQL + Redis backend."
    );

    await page.goto("/labops/bookings");
    await page.waitForURL(/\/login\?next=%2Flabops%2Fbookings/);

    await page.locator("#login-email").fill(email!);
    await page.locator("#login-password").fill(password!);
    await page.getByRole("button", { name: /^Sign In$/i }).click();

    await page.waitForURL(/\/mfa\?next=%2Flabops%2Fbookings/);
    await page.locator("#mfa-code").fill(computeTotp(secret!));
    await page.getByRole("button", { name: /Verify & Continue/i }).click();

    await page.waitForURL(/\/labops\/bookings$/);
    await expect(
      page.getByRole("heading", { level: 1, name: /Bookings & Reservations/i })
    ).toBeVisible();
    await assertAccessible(page);

    await page.goto("/labops/assets/import");
    await expect(
      page.getByRole("heading", { level: 1, name: /Bulk Asset Import Wizard/i })
    ).toBeVisible();
    await assertAccessible(page);
  });
});
