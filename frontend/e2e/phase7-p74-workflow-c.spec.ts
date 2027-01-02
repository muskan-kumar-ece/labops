import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  isDynamicProvisioningAvailable,
  provisionIsolatedUser,
  readCsrfCookie,
} from "./helpers/auth";

function drainOutboxForProject(projectId: string): void {
  const fromCwd = path.resolve(process.cwd(), "e2e", "helpers", "drain_outbox.py");
  const fromRepo = path.resolve(
    process.cwd(),
    "frontend",
    "e2e",
    "helpers",
    "drain_outbox.py"
  );
  const scriptPath = fs.existsSync(fromCwd) ? fromCwd : fromRepo;
  const pythonBin =
    process.env.PLAYWRIGHT_PYTHON_BIN || process.env.LABOPS_PYTHON_BIN || "python";
  execFileSync(
    pythonBin,
    [
      scriptPath,
      "--aggregate-id",
      projectId,
      "--event-type",
      "researchops.project.status_changed",
    ],
    { encoding: "utf-8", env: process.env }
  );
}

function futureIsoOffset(hoursFromNow: number): { localInput: string } {
  const target = new Date(Date.now() + hoursFromNow * 60 * 60 * 1000);
  target.setSeconds(0, 0);
  const pad = (n: number) => String(n).padStart(2, "0");
  return {
    localInput: `${target.getFullYear()}-${pad(target.getMonth() + 1)}-${pad(target.getDate())}T${pad(target.getHours())}:${pad(target.getMinutes())}`,
  };
}

test.describe("P7.4 Workflow C Stage B Booking Experience & Accessibility", () => {
  test("SSR gate preserves prefilled booking deep link with zero Axe violations", async ({
    page,
  }) => {
    const sampleId = randomUUID();
    await page.goto(
      `/labops/bookings?new=1&resource_type=ASSET&research_project_id=${sampleId}`
    );
    await page.waitForURL(
      new RegExp(`/login\\?next=%2Flabops%2Fbookings.*research_project_id`)
    );
    await assertAccessible(page);
  });

  test("executes OWNED_ONLY Innovation project booking via /bookings/bookable-assets/ and surfaces Project Cancelled Review on desktop & mobile", async ({
    browser,
    page,
  }, testInfo) => {
    test.setTimeout(150_000);
    test.skip(
      !isDynamicProvisioningAvailable(),
      "Requires live PostgreSQL + Redis backend via DATABASE_HOST/DATABASE_NAME."
    );

    const tag = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();
    const projectTag = testInfo.project.name.toLowerCase().includes("mobile")
      ? "mob"
      : "desk";

    const adminCreds = provisionIsolatedUser({
      role: "institution_admin",
      mfaEnrolled: true,
      prefix: `adm-p74b-${projectTag}`,
    });
    const facCreds = provisionIsolatedUser({
      role: "faculty_member",
      mfaEnrolled: true,
      prefix: `fac-p74b-${projectTag}`,
    });

    // 1. Admin creates Lab, Bookable Asset, and INNOVATION ResearchProject assigning Faculty as Primary Guide
    let campusId = "";
    let deptId = "";
    let assetId = "";
    let assetCode = "";
    let projectId = "";
    let bookingId = "";
    const projectCode = `WFC-${tag}`;

    const admCtx = await browser.newContext();
    try {
      const admPage = await admCtx.newPage();
      await completePasswordAndMfaSignIn(admPage, adminCreds, {
        startPath: "/labops/bookings",
        expectedMfaUrl: /\/mfa\?next=%2Flabops%2Fbookings/,
        expectedUrl: /\/labops\/bookings$/,
      });
      const admCsrf = await readCsrfCookie(admPage);
      const meRes = await admPage.request.get("/api/v1/auth/me/");
      expect(meRes.status()).toBe(200);
      const meJson = (await meRes.json()) as {
        membership: { primary_campus_id: string; primary_department_id: string };
      };
      campusId = meJson.membership.primary_campus_id;
      deptId = meJson.membership.primary_department_id;

      const ltRes = await admPage.request.post("/api/v1/labops/laboratory-types/", {
        headers: { "X-CSRFToken": admCsrf },
        data: { code: `WFC-${tag}`, name: `Stage B Lab Type ${tag}` },
      });
      expect(ltRes.status()).toBe(201);
      const ltId = ((await ltRes.json()) as { id: string }).id;

      const labRes = await admPage.request.post("/api/v1/labops/laboratories/", {
        headers: { "X-CSRFToken": admCsrf },
        data: {
          campus_id: campusId,
          department_id: deptId,
          laboratory_type_id: ltId,
          code: `RLB-${tag}`,
          name: `Innovation Bay ${tag}`,
          is_bookable: true,
          lock_contained_assets: true,
        },
      });
      expect(labRes.status()).toBe(201);
      const labId = ((await labRes.json()) as { id: string }).id;

      const catRes = await admPage.request.post("/api/v1/labops/asset-categories/", {
        headers: { "X-CSRFToken": admCsrf },
        data: { code: `CAT-${tag}`, name: `Sensor Category ${tag}` },
      });
      expect(catRes.status()).toBe(201);
      const catId = ((await catRes.json()) as { id: string }).id;

      assetCode = `DRN-${tag}`;
      const assetRes = await admPage.request.post("/api/v1/labops/assets/", {
        headers: { "X-CSRFToken": admCsrf },
        data: {
          laboratory_id: labId,
          category_id: catId,
          asset_code: assetCode,
          name: `Stage B Drone Rig ${tag}`,
          is_bookable: true,
          booking_mode: "FOLLOW_LAB_LOCK",
        },
      });
      expect(assetRes.status()).toBe(201);
      assetId = ((await assetRes.json()) as { id: string }).id;

      const projRes = await admPage.request.post("/api/v1/researchops/projects/", {
        headers: { "X-CSRFToken": admCsrf },
        data: {
          project_type: "INNOVATION",
          campus_id: campusId,
          department_id: deptId,
          project_code: projectCode,
          title: `Autonomous Drone Telemetry ${tag}`,
          status: "IN_PROGRESS",
          innovation: {
            problem_statement: "Autonomous bay telemetry verification",
            trl_level: 4,
            incubation_stage: "PROTOTYPING",
            target_sector: "Robotics",
          },
        },
      });
      expect(projRes.status()).toBe(201);
      projectId = ((await projRes.json()) as { id: string }).id;

      const fpRes = await admPage.request.post("/api/v1/researchops/faculty-profiles/", {
        headers: { "X-CSRFToken": admCsrf },
        data: {
          membership_id: facCreds.membershipId,
          campus_id: campusId,
          department_id: deptId,
          designation: "Associate Professor",
        },
      });
      expect([200, 201]).toContain(fpRes.status());

      const guideRes = await admPage.request.post(
        `/api/v1/researchops/projects/${projectId}/guides/`,
        {
          headers: { "X-CSRFToken": admCsrf },
          data: {
            guide_membership_id: facCreds.membershipId,
            guide_role: "PRIMARY_GUIDE",
          },
        }
      );
      expect(guideRes.status()).toBe(201);

      // 2. Faculty opens ResearchProject Lab tab, navigates to BookingRequestDialog via prefill link, submits asset booking
      await completePasswordAndMfaSignIn(page, facCreds, {
        startPath: `/researchops/projects/${projectId}?tab=lab`,
        expectedMfaUrl: new RegExp(
          `/mfa\\?next=%2Fresearchops%2Fprojects%2F${projectId}`
        ),
        expectedUrl: new RegExp(`/researchops/projects/${projectId}\\?tab=lab`),
      });

      await page.getByRole("link", { name: /Request Asset Booking/i }).click();
      await page.waitForURL(/\/labops\/bookings\?new=1&resource_type=ASSET/);
      const dialog = page.getByRole("dialog");
      await expect(dialog).toBeVisible();

      await dialog.getByLabel("Search bookable equipment").fill(assetCode);
      await expect(dialog.locator(`option[value="${assetId}"]`)).toBeAttached({
        timeout: 15_000,
      });
      await dialog.getByLabel("Equipment Asset").selectOption(assetId);

      const startWin = futureIsoOffset(72);
      const endWin = futureIsoOffset(74);
      await dialog.getByLabel(/Start Time/i).fill(startWin.localInput);
      await dialog.getByLabel(/End Time/i).fill(endWin.localInput);
      await dialog.getByLabel(/Purpose/i).fill(`P74 Workflow C Flight ${tag}`);

      await dialog.getByRole("button", { name: /Check Availability/i }).click();
      await expect(dialog.getByText(/Slot available for approval/i)).toBeVisible();
      await assertAccessible(page);

      await dialog.getByRole("button", { name: /Submit Booking Request/i }).click();
      await expect(dialog).toBeHidden();

      // 3. Reuse authenticated Admin session (avoid single-use TOTP replay within 30s) to approve booking & cancel project
      const admCsrf2 = await readCsrfCookie(admPage);
      const listRes = await admPage.request.get(
        `/api/v1/labops/bookings/?research_project_id=${projectId}`
      );
      expect(listRes.status()).toBe(200);
      const rows = ((await listRes.json()) as { results: Array<{ id: string }> }).results;
      const firstRow = rows[0];
      expect(firstRow).toBeDefined();
      bookingId = firstRow!.id;

      const appRes = await admPage.request.post(
        `/api/v1/labops/bookings/${bookingId}/approve/`,
        {
          headers: {
            "X-CSRFToken": admCsrf2,
            "Idempotency-Key": randomUUID(),
          },
          data: { remarks: "Approved for Workflow C test" },
        }
      );
      expect(appRes.status()).toBe(200);

      const rpGet = await admPage.request.get(
        `/api/v1/researchops/projects/${projectId}/`
      );
      expect(rpGet.status()).toBe(200);
      const rpUpdatedAt = ((await rpGet.json()) as { updated_at: string }).updated_at;

      const cancelRes = await admPage.request.patch(
        `/api/v1/researchops/projects/${projectId}/`,
        {
          headers: { "X-CSRFToken": admCsrf2 },
          data: {
            status: "CANCELLED",
            remarks: "E2E cancelled project booking review check",
            expected_updated_at: rpUpdatedAt,
          },
        }
      );
      expect(cancelRes.status()).toBe(200);
      drainOutboxForProject(projectId);
    } finally {
      await admCtx.close();
    }

    // 4. Reload Bookings list & detail to assert Project Cancelled Review badge, link & Axe accessibility
    await page.goto("/labops/bookings");
    await page.getByLabel("Search bookings").fill(`P74 Workflow C Flight ${tag}`);
    const row = page.locator("tr", { hasText: `P74 Workflow C Flight ${tag}` });
    await expect(row).toBeVisible();
    await expect(row.getByText("Project Cancelled Review")).toBeVisible();
    await expect(
      row.getByRole("link", { name: /Inspect project cancellation/i })
    ).toHaveAttribute("href", `/researchops/projects/${projectId}`);
    await page.waitForLoadState("networkidle");
    await assertAccessible(page);

    await page.goto(`/labops/bookings/${bookingId}`);
    await expect(
      page.getByText(/Project Cancelled Review — Reservation Requires Attention/i)
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: /Inspect Linked Research Project/i })
    ).toHaveAttribute("href", `/researchops/projects/${projectId}`);
    await page.waitForLoadState("networkidle");
    await assertAccessible(page);
  });
});
