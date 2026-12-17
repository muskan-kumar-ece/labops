import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  isDynamicProvisioningAvailable,
  provisionIsolatedUser,
  readCsrfCookie,
  signOutAndAssertRedirect,
} from "./helpers/auth";

test.describe("M6.4 IndustryOps Internship Management & GOV-024 E2E", () => {
  test("SSR gate protects /industryops/internships deep link cleanly with zero Axe violations", async ({
    page,
  }) => {
    await page.goto("/industryops/internships");
    await page.waitForURL(/\/login\?next=%2Findustryops%2Finternships/);
    await expect(page.getByRole("heading", { level: 1, name: /Sign In/i })).toBeVisible();
    await assertAccessible(page);
  });

  test("Placement officer manages opportunities & 9-field selector while GOV-024 fails closed and faculty lacks access", async ({
    page,
  }, testInfo) => {
    test.skip(
      !isDynamicProvisioningAvailable(),
      "Requires live PostgreSQL + Redis backend via DATABASE_HOST/DATABASE_NAME."
    );

    const tag = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();
    const projectTag = testInfo.project.name.toLowerCase().includes("mobile")
      ? "mob"
      : "desk";

    const officerCreds = provisionIsolatedUser({
      role: "placement_officer",
      mfaEnrolled: true,
      prefix: `po-m64-${projectTag}`,
    });
    const facultyCreds = provisionIsolatedUser({
      role: "faculty_member",
      mfaEnrolled: true,
      prefix: `fac-m64-${projectTag}`,
    });

    await completePasswordAndMfaSignIn(page, officerCreds, {
      startPath: "/industryops/internships",
      expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Finternships/,
      expectedUrl: /\/industryops\/internships$/,
    });

    await expect(
      page.getByRole("heading", { level: 1, name: /Internship Management/i })
    ).toBeVisible();
    await assertAccessible(page);

    const csrf = await readCsrfCookie(page);
    const compRes = await page.request.post("/api/v1/industryops/companies/", {
      headers: { "X-CSRFToken": csrf },
      data: {
        name: `E2E Internship Labs ${tag}`,
        status: "ACTIVE",
        industry_sector: "Semiconductors",
      },
    });
    expect(compRes.status()).toBe(201);
    const compJson = await compRes.json();

    // 1. Create OPEN opportunity via UI dialog (capacity & stipend intact)
    await page.getByRole("button", { name: /New Opportunity/i }).click();
    const createDlg = page.getByRole("dialog");
    await createDlg.locator("#opp-create-company").selectOption(compJson.id);
    const oppTitle = `Firmware Intern ${tag}`;
    await createDlg.locator("#opp-create-title").fill(oppTitle);
    await createDlg.locator("#opp-create-openings").fill("2");
    await createDlg.locator("#opp-create-stipend").fill("18000");
    await createDlg.locator("#opp-create-deadline").fill("2026-12-31");
    await createDlg.getByRole("button", { name: /^Create Opportunity$/i }).click();
    await expect(createDlg).toBeHidden();
    await expect(
      page.getByRole("table").getByText(oppTitle, { exact: true })
    ).toBeVisible();

    // 2. Inspect 9-field Student Selector tab & confirm prohibited PII never appears
    await page.getByRole("tab", { name: /Student Selector/i }).click();
    await expect(page.getByLabel("Student Privacy Policy Notice")).toBeVisible();
    const selectorRes = await page.request.get("/api/v1/industryops/students/");
    expect(selectorRes.status()).toBe(200);
    const selectorJson = await selectorRes.json();
    for (const row of selectorJson.results ?? []) {
      expect(Object.keys(row).sort()).toEqual([
        "campus_id",
        "current_semester",
        "department_id",
        "full_name",
        "graduation_year",
        "id",
        "program",
        "roll_number",
        "status",
      ]);
      expect(row.status).not.toBe("WITHDRAWN");
    }

    // 3. Verify Applications & Placements tabs show GOV-024 fail-closed gate and API rejects nomination/onboarding
    await page.getByRole("tab", { name: /Applications/i }).click();
    await expect(page.getByLabel("GOV-024 Fail-Closed Legal Gate")).toBeVisible();
    await assertAccessible(page);

    const oppListRes = await page.request.get("/api/v1/industryops/internships/");
    const oppListJson = await oppListRes.json();
    const createdOppId = oppListJson.results?.[0]?.id;

    const nomRes = await page.request.post(
      "/api/v1/industryops/internship-applications/",
      {
        headers: { "X-CSRFToken": csrf },
        data: {
          opportunity_id: createdOppId,
          student_profile_id: "00000000-0000-4000-8000-000000000001",
        },
      }
    );
    expect(nomRes.status()).toBe(403);
    const nomErr = await nomRes.json();
    expect(nomErr.code ?? nomErr.error?.code).toBe("GOVERNANCE_POLICY_PENDING");

    const placeRes = await page.request.post("/api/v1/industryops/student-internships/", {
      headers: { "X-CSRFToken": csrf },
      data: {
        student_profile_id: "00000000-0000-4000-8000-000000000001",
        company_id: compJson.id,
        role_title: "Firmware Intern",
        start_date: "2026-06-01",
      },
    });
    expect(placeRes.status()).toBe(403);

    await signOutAndAssertRedirect(page);

    // 4. Verify faculty without industryops.internships.manage is denied access cleanly
    await completePasswordAndMfaSignIn(page, facultyCreds, {
      startPath: "/industryops/internships",
      expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Finternships/,
      expectedUrl: /\/industryops\/internships$/,
    });
    await expect(
      page.getByRole("heading", {
        level: 1,
        name: /Internship Management Access Restricted/i,
      })
    ).toBeVisible();
    await assertAccessible(page);
  });
});
