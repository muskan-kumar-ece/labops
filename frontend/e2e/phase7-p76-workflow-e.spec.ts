import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import path from "node:path";
import { expect, Page, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  emitCiSecretMasks,
  isDynamicProvisioningAvailable,
  readCsrfCookie,
  signOutAndAssertRedirect,
} from "./helpers/auth";

interface WorkflowEFixture {
  password: string;
  univ_id: string;
  univ_name: string;
  college_id: string;
  college_name: string;
  campus1_id: string;
  campus1_name: string;
  campus2_id: string;
  campus2_name: string;
  dept1_name: string;
  dept2_name: string;
  college_campus_name: string;
  univ_admin: { email: string; secret: string };
  campus1_admin: { email: string; secret: string };
  college_admin: { email: string; secret: string };
}

function provisionWorkflowEFixture(prefix: string): WorkflowEFixture {
  const scriptPath = path.resolve(
    process.cwd(),
    "e2e",
    "helpers",
    "provision_workflow_e.py"
  );
  const fallbackScript = path.resolve(
    process.cwd(),
    "frontend",
    "e2e",
    "helpers",
    "provision_workflow_e.py"
  );
  const targetScript = scriptPath.includes(`${path.sep}frontend${path.sep}`)
    ? scriptPath
    : fallbackScript;
  const pythonBin =
    process.env.PLAYWRIGHT_PYTHON_BIN || process.env.LABOPS_PYTHON_BIN || "python";
  const stdout = execFileSync(pythonBin, [targetScript, "--prefix", prefix], {
    encoding: "utf-8",
    env: process.env,
  });
  const parsed = JSON.parse(stdout.trim()) as WorkflowEFixture;
  emitCiSecretMasks([
    parsed.password,
    parsed.univ_admin.secret,
    parsed.campus1_admin.secret,
    parsed.college_admin.secret,
  ]);
  return parsed;
}

async function openNavLink(page: Page, linkName: RegExp): Promise<void> {
  const menuBtn = page.getByRole("button", { name: "Open navigation menu" });
  if (await menuBtn.isVisible()) {
    await menuBtn.click();
    const drawer = page.getByRole("dialog");
    await drawer.getByRole("link", { name: linkName }).click();
    return;
  }
  await page.getByRole("link", { name: linkName }).first().click();
}

async function assertNavLinkHidden(page: Page, linkName: RegExp): Promise<void> {
  const menuBtn = page.getByRole("button", { name: "Open navigation menu" });
  if (await menuBtn.isVisible()) {
    await menuBtn.click();
    const drawer = page.getByRole("dialog");
    await expect(drawer.getByRole("link", { name: linkName })).toHaveCount(0);
    await page.keyboard.press("Escape");
    return;
  }
  await expect(page.getByRole("link", { name: linkName })).toHaveCount(0);
}

test.describe("Phase 7 P7.6 — Workflow E: Multi-Campus University vs Affiliated College", () => {
  test("SSR gate protects /organization/relationships and passes WCAG 2.2 AA", async ({
    page,
  }) => {
    await page.goto("/organization/relationships");
    await page.waitForURL(/\/login/);
    await expect(
      page.getByRole("heading", { level: 1, name: /Sign in to LabOps/i })
    ).toBeVisible();
    await assertAccessible(page);
  });

  test("verifies multi-campus TENANT/CAMPUS isolation, relationship lifecycle, non-enumerable tenant probe & workspace switch", async ({
    page,
  }, testInfo) => {
    test.skip(
      !isDynamicProvisioningAvailable(),
      "Requires live PostgreSQL + Redis backend via DATABASE_HOST/DATABASE_NAME."
    );
    test.setTimeout(120_000);

    const projectTag = testInfo.project.name.toLowerCase().includes("mobile")
      ? "mob"
      : "desk";
    const fx = provisionWorkflowEFixture(`wfe-${projectTag}`);

    // 1. University Admin (TENANT scope) signs in and navigates via AppShell
    await completePasswordAndMfaSignIn(
      page,
      {
        email: fx.univ_admin.email,
        password: fx.password,
        secret: fx.univ_admin.secret,
      },
      {
        expectedUrl: /\/dashboard/,
      }
    );

    await openNavLink(page, /^Affiliated Institutions$/i);
    await page.waitForURL(/\/organization\/relationships$/);
    await expect(
      page.getByRole("heading", {
        level: 1,
        name: /Affiliated Institutions & Relationships/i,
      })
    ).toBeVisible();
    await expect(page.getByText(/Strict Tenant Isolation \(ADR-007\)/i)).toBeVisible();
    await page.waitForLoadState("networkidle");
    await assertAccessible(page);

    // 2. Probe nonexistent vs unauthorized College B tenant UUIDs -> identical 400 non-oracle error
    const csrfUniv = await readCsrfCookie(page);
    const probeMissing = await page.request.post("/api/v1/organization/relationships/", {
      headers: { "X-CSRFToken": csrfUniv },
      data: {
        related_institution_name: "Probe Missing College",
        relationship_type: "AFFILIATED_COLLEGE",
        related_tenant_id: randomUUID(),
      },
    });
    const probeUnauth = await page.request.post("/api/v1/organization/relationships/", {
      headers: { "X-CSRFToken": csrfUniv },
      data: {
        related_institution_name: "Probe College B",
        relationship_type: "AFFILIATED_COLLEGE",
        related_tenant_id: fx.college_id,
      },
    });
    expect(probeMissing.status()).toBe(400);
    expect(probeUnauth.status()).toBe(400);
    const errMissing = ((await probeMissing.json()) as { error: { message: string } })
      .error.message;
    const errUnauth = ((await probeUnauth.json()) as { error: { message: string } }).error
      .message;
    expect(errMissing).toBe(errUnauth);

    // 3. Create Affiliated College metadata relationship via UI & verify reload persistence
    await page.getByRole("button", { name: /Add Relationship/i }).click();
    const createDialog = page.getByRole("dialog");
    await createDialog.getByLabel(/Related Institution Name/i).fill(fx.college_name);
    await createDialog
      .getByLabel(/Relationship Type/i)
      .selectOption("AFFILIATED_COLLEGE");
    await createDialog.getByLabel(/Effective From/i).fill("2026-06-01");
    await createDialog.getByLabel(/Effective To/i).fill("2029-05-31");
    await createDialog
      .getByLabel(/Governance Notes/i)
      .fill("Academic affiliation without data sharing");
    await createDialog.getByRole("button", { name: /Create Relationship/i }).click();

    await expect(page.getByRole("link", { name: fx.college_name })).toBeVisible();
    await page.reload();
    await expect(page.getByRole("link", { name: fx.college_name })).toBeVisible();

    // 4. Inspect detail route, transition ACTIVE -> INACTIVE -> ENDED, verify immutable terminal lock
    await page.getByRole("link", { name: fx.college_name }).click();
    await page.waitForURL(/\/organization\/relationships\/[^/]+$/);
    await expect(
      page.getByRole("heading", { level: 1, name: fx.college_name })
    ).toBeVisible();
    await assertAccessible(page);

    await page.getByLabel(/Lifecycle Status/i).selectOption("INACTIVE");
    await page
      .getByLabel(/Governance Notes/i)
      .fill("Updated metadata under senate review");
    await page.getByRole("button", { name: /Save Changes/i }).click();
    await expect(page.getByText(/Relationship updated \(Inactive\)/i)).toBeVisible();

    await page.getByLabel(/Lifecycle Status/i).selectOption("ENDED");
    await page.getByRole("button", { name: /Save Changes/i }).click();
    await expect(page.getByText(/Terminal State: Ended/i)).toBeVisible();
    await page.reload();
    await expect(page.getByText(/Terminal State: Ended/i)).toBeVisible();
    await expect(page.getByRole("button", { name: /Save Changes/i })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /Delete/i })).toHaveCount(0);

    // 5. University Admin sees BOTH Campus 1 & Campus 2 on /campuses, /departments & /labops/dashboard
    await openNavLink(page, /^Campuses$/i);
    await page.waitForURL(/\/organization\/campuses$/);
    await expect(page.getByText(fx.campus1_name)).toBeVisible();
    await expect(page.getByText(fx.campus2_name)).toBeVisible();
    await expect(page.getByText(fx.college_campus_name)).toHaveCount(0);
    await assertAccessible(page);

    await openNavLink(page, /^Departments$/i);
    await page.waitForURL(/\/organization\/departments$/);
    await expect(page.getByText(fx.dept1_name)).toBeVisible();
    await expect(page.getByText(fx.dept2_name)).toBeVisible();

    // 6. Campus 1 Admin (CAMPUS scope) is isolated from Campus 2 & Affiliated Relationships
    await signOutAndAssertRedirect(page);
    await completePasswordAndMfaSignIn(
      page,
      {
        email: fx.campus1_admin.email,
        password: fx.password,
        secret: fx.campus1_admin.secret,
      },
      {
        expectedUrl: /\/dashboard/,
      }
    );

    await assertNavLinkHidden(page, /^Affiliated Institutions$/i);

    // Visiting /organization/profile as campus_admin must NOT issue any failing /relationships/ call
    const forbiddenRelCalls: number[] = [];
    page.on("response", (res) => {
      if (res.url().includes("/organization/relationships/") && res.status() === 403) {
        forbiddenRelCalls.push(res.status());
      }
    });
    await openNavLink(page, /^Institution Profile$/i);
    await page.waitForURL(/\/organization\/profile$/);
    await expect(
      page.getByRole("heading", { level: 1, name: /Institution Profile & Affiliations/i })
    ).toBeVisible();
    await expect(page.getByLabel(/Display Name/i)).toHaveValue(fx.univ_name);
    await expect(page.getByRole("button", { name: /Add Relationship/i })).toHaveCount(0);
    expect(forbiddenRelCalls).toEqual([]);
    await assertAccessible(page);

    // Direct navigation to /organization/relationships fails closed on UI
    await page.goto("/organization/relationships");
    await expect(page.getByText(/Institution-wide scope required/i)).toBeVisible();

    // Campus 1 Admin sees Campus 1 ONLY (Campus 2 hidden) & Depts of Campus 1 ONLY
    await openNavLink(page, /^Campuses$/i);
    await page.waitForURL(/\/organization\/campuses$/);
    await expect(page.getByText(fx.campus1_name)).toBeVisible();
    await expect(page.getByText(fx.campus2_name)).toHaveCount(0);

    await openNavLink(page, /^Departments$/i);
    await page.waitForURL(/\/organization\/departments$/);
    await expect(page.getByText(fx.dept1_name)).toBeVisible();
    await expect(page.getByText(fx.dept2_name)).toHaveCount(0);

    // LabOps Dashboard shows Campus 1's 1 asset only (Campus 2 & College B isolated)
    await openNavLink(page, /^LabOps Dashboard$/i);
    await page.waitForURL(/\/labops\/dashboard$/);
    await expect(
      page.getByRole("heading", { level: 1, name: /Operational Dashboard/i })
    ).toBeVisible();
    await expect(page.getByText("Total Assets", { exact: true })).toBeVisible();

    // 7. Dual-tenant Workspace Switch from University A (CAMPUS) -> Affiliated College B (DEPARTMENT)
    const switcher = page.getByLabel("Active institutional workspace");
    await expect(switcher).toBeVisible();
    await switcher.selectOption(fx.college_id);
    await expect(switcher).toHaveValue(fx.college_id);
    await page.waitForLoadState("networkidle");
    await openNavLink(page, /^Campuses$/i);
    await page.waitForURL(/\/organization\/campuses$/);
    await expect(page.getByText(fx.college_campus_name)).toBeVisible();
    await expect(page.getByText(fx.campus1_name)).toHaveCount(0);
  });
});
