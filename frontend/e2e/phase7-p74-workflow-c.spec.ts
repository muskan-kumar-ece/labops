import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  emitCiSecretMasks,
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
      scopeLevel: "OWNED_ONLY",
    });
    expect(facCreds.scopeLevel).toBe("OWNED_ONLY");

    // 1. Admin creates Lab, Bookable Asset, Owned INNOVATION Project A (facCreds Guide), and Unowned Peer Project B (same dept)
    let campusId = "";
    let deptId = "";
    let assetId = "";
    let assetCode = "";
    let projectId = "";
    let unownedProjectId = "";
    let bookingId = "";
    const projectCode = `WFC-${tag}`;
    const unownedProjectCode = `WFC-PEER-${tag}`;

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

      // Same-campus, same-department unowned peer project (must be hidden from OWNED_ONLY facCreds)
      const unownedProjRes = await admPage.request.post("/api/v1/researchops/projects/", {
        headers: { "X-CSRFToken": admCsrf },
        data: {
          project_type: "INNOVATION",
          campus_id: campusId,
          department_id: deptId,
          project_code: unownedProjectCode,
          title: `Unowned Peer Telemetry ${tag}`,
          status: "IN_PROGRESS",
          innovation: {
            problem_statement: "Peer department project inaccessible to OWNED_ONLY",
            trl_level: 3,
            incubation_stage: "IDEATION",
            target_sector: "Robotics",
          },
        },
      });
      expect(unownedProjRes.status()).toBe(201);
      unownedProjectId = ((await unownedProjRes.json()) as { id: string }).id;

      // 2. Verify genuine OWNED_ONLY session + unowned denial BEFORE booking Owned Project A
      await completePasswordAndMfaSignIn(page, facCreds, {
        startPath: `/researchops/projects/${projectId}?tab=lab`,
        expectedMfaUrl: new RegExp(
          `/mfa\\?next=%2Fresearchops%2Fprojects%2F${projectId}`
        ),
        expectedUrl: new RegExp(`/researchops/projects/${projectId}\\?tab=lab`),
      });

      const facCsrf = await readCsrfCookie(page);
      const facMeRes = await page.request.get("/api/v1/auth/me/");
      expect(facMeRes.status()).toBe(200);
      const facMe = (await facMeRes.json()) as {
        membership: { scope_level: string; scoped_campus_ids: string[] };
      };
      expect(facMe.membership.scope_level).toBe("OWNED_ONLY");
      expect(facMe.membership.scoped_campus_ids).toContain(campusId);

      // Unowned same-dept project denied on ResearchOps detail, linkable selector & direct LabOps booking POST
      const unownedDetailRes = await page.request.get(
        `/api/v1/researchops/projects/${unownedProjectId}/`
      );
      expect(unownedDetailRes.status()).toBe(403);

      const linkableRes = await page.request.get(
        "/api/v1/labops/bookings/linkable-projects/"
      );
      expect(linkableRes.status()).toBe(200);
      const linkableJson = (await linkableRes.json()) as {
        results: Array<{ id: string }>;
      };
      const linkableIds = new Set(linkableJson.results.map((r) => r.id));
      expect(linkableIds.has(projectId)).toBe(true);
      expect(linkableIds.has(unownedProjectId)).toBe(false);

      const deniedStart = futureIsoOffset(96);
      const deniedEnd = futureIsoOffset(98);
      const unownedBookRes = await page.request.post("/api/v1/labops/bookings/", {
        headers: {
          "X-CSRFToken": facCsrf,
          "Idempotency-Key": randomUUID(),
        },
        data: {
          resource_type: "ASSET",
          asset_id: assetId,
          research_project_id: unownedProjectId,
          starts_at: new Date(deniedStart.localInput).toISOString(),
          ends_at: new Date(deniedEnd.localInput).toISOString(),
          purpose: "Should fail OWNED_ONLY check",
        },
      });
      expect(unownedBookRes.status()).toBe(403);

      // Deep-linking unowned project in UI renders blocked prefill alert & disables Submit (zero silent fallback)
      await page.goto(
        `/labops/bookings?new=1&resource_type=ASSET&research_project_id=${unownedProjectId}`
      );
      const blockedDialog = page.getByRole("dialog");
      await expect(blockedDialog).toBeVisible();
      await expect(
        blockedDialog.getByRole("button", { name: /Continue without linked project/i })
      ).toBeVisible({ timeout: 15_000 });
      await expect(
        blockedDialog.getByRole("button", { name: /Submit Booking Request/i })
      ).toBeDisabled();

      // Return to Owned Project A Lab tab -> Request Asset Booking -> confirm unownedProjectId absent from selector
      await page.goto(`/researchops/projects/${projectId}?tab=lab`);
      await page.getByRole("link", { name: /Request Asset Booking/i }).click();
      await page.waitForURL(/\/labops\/bookings\?new=1&resource_type=ASSET/);
      const dialog = page.getByRole("dialog");
      await expect(dialog).toBeVisible();
      const linkSelect = dialog.getByLabel(/Linked Research Project \(Optional\)/i);
      await expect(linkSelect).toHaveValue(projectId, { timeout: 15_000 });
      await expect(linkSelect.locator(`option[value="${unownedProjectId}"]`)).toHaveCount(
        0
      );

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

  test("enforces OWNED_ONLY campus and cross-tenant boundaries across multi-campus and isolated college tenants", async ({
    browser,
    page,
  }, testInfo) => {
    test.setTimeout(150_000);
    test.skip(
      !isDynamicProvisioningAvailable(),
      "Requires live PostgreSQL + Redis backend via DATABASE_HOST/DATABASE_NAME."
    );

    const projectTag = testInfo.project.name.toLowerCase().includes("mobile")
      ? "mob"
      : "desk";
    const fromCwd = path.resolve(
      process.cwd(),
      "e2e",
      "helpers",
      "provision_workflow_e.py"
    );
    const fromRepo = path.resolve(
      process.cwd(),
      "frontend",
      "e2e",
      "helpers",
      "provision_workflow_e.py"
    );
    const scriptPath = fs.existsSync(fromCwd) ? fromCwd : fromRepo;
    const pythonBin =
      process.env.PLAYWRIGHT_PYTHON_BIN || process.env.LABOPS_PYTHON_BIN || "python";
    const stdout = execFileSync(
      pythonBin,
      [scriptPath, "--prefix", `wfc-bnd-${projectTag}`],
      {
        encoding: "utf-8",
        env: process.env,
      }
    );
    const fx = JSON.parse(stdout.trim()) as {
      password: string;
      univ_slug: string;
      campus1_id: string;
      campus2_id: string;
      dept2_id: string;
      college_campus_id: string;
      college_dept_id: string;
      univ_admin: { email: string; secret: string };
      college_admin: { email: string; secret: string };
    };
    emitCiSecretMasks([fx.password, fx.univ_admin.secret, fx.college_admin.secret]);

    const facCampus1 = provisionIsolatedUser({
      role: "faculty_member",
      mfaEnrolled: true,
      prefix: `wfc-c1-${projectTag}`,
      tenantSlug: fx.univ_slug,
      scopeLevel: "OWNED_ONLY",
    });

    const tag = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();
    let campus2ProjectId = "";
    let collegeProjectId = "";

    const univCtx = await browser.newContext();
    try {
      const uPage = await univCtx.newPage();
      await completePasswordAndMfaSignIn(
        uPage,
        {
          email: fx.univ_admin.email,
          password: fx.password,
          secret: fx.univ_admin.secret,
        },
        { expectedUrl: /\/dashboard/ }
      );
      const uCsrf = await readCsrfCookie(uPage);
      const c2ProjRes = await uPage.request.post("/api/v1/researchops/projects/", {
        headers: { "X-CSRFToken": uCsrf },
        data: {
          project_type: "INNOVATION",
          campus_id: fx.campus2_id,
          department_id: fx.dept2_id,
          project_code: `C2-INN-${tag}`,
          title: `Campus 2 Isolated Project ${tag}`,
          status: "IN_PROGRESS",
          innovation: {
            problem_statement: "Campus 2 boundary check",
            trl_level: 3,
            incubation_stage: "IDEATION",
            target_sector: "Optics",
          },
        },
      });
      expect(c2ProjRes.status()).toBe(201);
      campus2ProjectId = ((await c2ProjRes.json()) as { id: string }).id;
    } finally {
      await univCtx.close();
    }

    const colCtx = await browser.newContext();
    try {
      const colPage = await colCtx.newPage();
      await completePasswordAndMfaSignIn(
        colPage,
        {
          email: fx.college_admin.email,
          password: fx.password,
          secret: fx.college_admin.secret,
        },
        { expectedUrl: /\/dashboard/ }
      );
      const colCsrf = await readCsrfCookie(colPage);
      const colProjRes = await colPage.request.post("/api/v1/researchops/projects/", {
        headers: { "X-CSRFToken": colCsrf },
        data: {
          project_type: "INNOVATION",
          campus_id: fx.college_campus_id,
          department_id: fx.college_dept_id,
          project_code: `COL-INN-${tag}`,
          title: `External Tenant B Project ${tag}`,
          status: "IN_PROGRESS",
          innovation: {
            problem_statement: "Cross-tenant isolation verification",
            trl_level: 3,
            incubation_stage: "IDEATION",
            target_sector: "Electronics",
          },
        },
      });
      expect(colProjRes.status()).toBe(201);
      collegeProjectId = ((await colProjRes.json()) as { id: string }).id;
    } finally {
      await colCtx.close();
    }

    await completePasswordAndMfaSignIn(page, facCampus1, {
      startPath: "/labops/bookings",
      expectedMfaUrl: /\/mfa\?next=%2Flabops%2Fbookings/,
      expectedUrl: /\/labops\/bookings$/,
    });
    const facMeRes = await page.request.get("/api/v1/auth/me/");
    expect(facMeRes.status()).toBe(200);
    const facMe = (await facMeRes.json()) as {
      membership: { scope_level: string; scoped_campus_ids: string[] };
    };
    expect(facMe.membership.scope_level).toBe("OWNED_ONLY");
    expect(facMe.membership.scoped_campus_ids).toEqual([fx.campus1_id]);

    // Campus 2 project within same university denied (403) and Campus 2 assets excluded
    const c2ReadRes = await page.request.get(
      `/api/v1/researchops/projects/${campus2ProjectId}/`
    );
    expect(c2ReadRes.status()).toBe(403);

    const assetsRes = await page.request.get("/api/v1/labops/bookings/bookable-assets/");
    expect(assetsRes.status()).toBe(200);
    const assetsJson = (await assetsRes.json()) as {
      results: Array<{ campus_id: string; name: string }>;
    };
    expect(assetsJson.results.some((a) => a.campus_id === fx.campus2_id)).toBe(false);

    // Cross-tenant College B project isolated (404 / 403)
    const crossTenantRes = await page.request.get(
      `/api/v1/researchops/projects/${collegeProjectId}/`
    );
    expect([403, 404]).toContain(crossTenantRes.status());

    // Deep-linking Campus 2 project fails prefill safely
    await page.goto(
      `/labops/bookings?new=1&resource_type=ASSET&research_project_id=${campus2ProjectId}`
    );
    const bndDialog = page.getByRole("dialog");
    await expect(bndDialog).toBeVisible();
    await expect(
      bndDialog.getByRole("button", { name: /Continue without linked project/i })
    ).toBeVisible({ timeout: 15_000 });
    await expect(
      bndDialog.getByRole("button", { name: /Submit Booking Request/i })
    ).toBeDisabled();
  });
});
