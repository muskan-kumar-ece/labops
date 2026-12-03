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

test.describe("M4.3 LabOps Navigation, Deep-Link Preservation & Accessibility", () => {
  test("SSR auth gate preserves /labops/* deep link into /login?next=... with zero Axe violations", async ({
    page,
  }) => {
    await page.goto("/labops/assets/scan?code=QR-E2E-TEST");
    await page.waitForURL(/\/login\?next=/);
    expect(page.url()).toContain("next=%2Flabops%2Fassets%2Fscan%3Fcode%3DQR-E2E-TEST");
    await expect(page.getByRole("heading", { level: 1, name: /Sign In/i })).toBeVisible();
    await assertAccessible(page);
  });

  test("seeded admin authenticates via ?next=, navigates LabOps routes & verifies accessibility", async ({
    page,
  }, testInfo) => {
    const { email, password, secret } = getAdminCredentials(testInfo.project.name);
    test.skip(
      !email || !password || !secret,
      "Requires CI/seeded PLAYWRIGHT_E2E_ADMIN_* credentials with live PostgreSQL + Redis backend."
    );

    const runTag = `${testInfo.project.name.toUpperCase()}-${Date.now().toString(36)}`;

    // Deep-link redirect preservation across login -> MFA -> LabOps route
    await page.goto("/labops/assets/scan");
    await page.waitForURL(/\/login\?next=%2Flabops%2Fassets%2Fscan/);

    await page.locator("#login-email").fill(email!);
    await page.locator("#login-password").fill(password!);
    await page.getByRole("button", { name: /^Sign In$/i }).click();

    await page.waitForURL(/\/mfa\?next=%2Flabops%2Fassets%2Fscan/);
    await page.locator("#mfa-code").fill(computeTotp(secret!));
    await page.getByRole("button", { name: /Verify & Continue/i }).click();

    await page.waitForURL(/\/labops\/assets\/scan$/);
    await expect(
      page.getByRole("heading", { level: 1, name: /QR Sticker Verification/i })
    ).toBeVisible();
    await assertAccessible(page);

    // Taxonomy Workbench & A11y
    await page.goto("/labops/taxonomy");
    await expect(
      page.getByRole("heading", {
        level: 1,
        name: /Laboratory Types & Equipment Categories/i,
      })
    ).toBeVisible();
    await assertAccessible(page);

    // Create a Laboratory Type & Asset Category cleanly
    await page.getByRole("button", { name: /New Laboratory Type/i }).click();
    await page.locator("#lt-code").fill(`E2EL-${runTag.slice(-6)}`);
    await page.locator("#lt-name").fill(`E2E Optics ${runTag}`);
    await page.getByRole("button", { name: /Save Laboratory Type/i }).click();
    await expect(page.getByText(`E2E Optics ${runTag}`)).toBeVisible();

    // Laboratories Registry & A11y
    await page.goto("/labops/laboratories");
    await expect(
      page.getByRole("heading", { level: 1, name: /Laboratories Registry/i })
    ).toBeVisible();
    await assertAccessible(page);

    // Equipment Assets Registry & A11y
    await page.goto("/labops/assets");
    await expect(
      page.getByRole("heading", { level: 1, name: /Equipment & Capital Assets/i })
    ).toBeVisible();
    await assertAccessible(page);
  });
});
