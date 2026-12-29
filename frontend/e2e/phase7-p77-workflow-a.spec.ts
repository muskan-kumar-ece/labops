import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  isDynamicProvisioningAvailable,
  provisionIsolatedUser,
  readCsrfCookie,
} from "./helpers/auth";

function futureIsoOffset(hoursFromNow: number): string {
  const target = new Date(Date.now() + hoursFromNow * 60 * 60 * 1000);
  target.setSeconds(0, 0);
  return target.toISOString();
}

test.describe("Phase 7 P7.7 — Workflow A Limited Integrated Acceptance", () => {
  test("SSR gate protects /researchops/projects/[id] cleanly with zero Axe violations", async ({
    page,
  }) => {
    await page.goto("/researchops/projects/demo-wfa-project-gate");
    await page.waitForURL(
      /\/login\?next=%2Fresearchops%2Fprojects%2Fdemo-wfa-project-gate/
    );
    await expect(page.getByRole("heading", { level: 1, name: /Sign In/i })).toBeVisible();
    await assertAccessible(page);
  });

  test("executes connected Company -> SponsoredProject (FACULTY_RESEARCH) -> ResearchOps Sponsored By -> LabOps Booking/Stock -> VERIFIED Patent -> CollaborationOutcome & preserves GOV-004/024", async ({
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
      prefix: `adm-p77-${projectTag}`,
    });
    const iroCreds = provisionIsolatedUser({
      role: "industry_relations_officer",
      mfaEnrolled: true,
      prefix: `iro-p77-${projectTag}`,
    });
    const hodCreds = provisionIsolatedUser({
      role: "department_head",
      mfaEnrolled: true,
      prefix: `hod-p77-${projectTag}`,
    });
    const facCreds = provisionIsolatedUser({
      role: "faculty_member",
      mfaEnrolled: true,
      prefix: `fac-p77-${projectTag}`,
    });

    // 1. Authenticate Faculty once & ensure FacultyProfile exists for PI selector
    const facCtx = await browser.newContext();
    let facProfileName = "";
    let campusId = "";
    let deptId = "";
    try {
      const fp = await facCtx.newPage();
      await completePasswordAndMfaSignIn(fp, facCreds, {
        startPath: "/researchops/projects",
        expectedMfaUrl: /\/mfa\?next=%2Fresearchops%2Fprojects/,
        expectedUrl: /\/researchops\/projects$/,
      });
      const facCsrf = await readCsrfCookie(fp);
      const meRes = await fp.request.get("/api/v1/auth/me/");
      expect(meRes.status()).toBe(200);
      const meJson = (await meRes.json()) as {
        membership: { primary_campus_id: string; primary_department_id: string };
      };
      campusId = meJson.membership.primary_campus_id;
      deptId = meJson.membership.primary_department_id;
      expect(campusId).toBeTruthy();
      expect(deptId).toBeTruthy();

      const facProfRes = await fp.request.post("/api/v1/researchops/faculty-profiles/", {
        headers: { "X-CSRFToken": facCsrf },
        data: {
          membership_id: facCreds.membershipId,
          campus_id: campusId,
          department_id: deptId,
          designation: "Associate Professor",
          highest_qualification: "Ph.D.",
          research_areas: ["Industrial IoT & Telemetry"],
          orcid_id: "",
          scopus_id: "",
          google_scholar_url: "",
          bio: "",
        },
      });
      expect([200, 201]).toContain(facProfRes.status());
      const facProfJson = (await facProfRes.json()) as { full_name?: string };
      facProfileName = facProfJson.full_name ?? "";

      // 2. IRO signs in and provisions Company + SponsoredProject (FACULTY_RESEARCH PROPOSED)
      await completePasswordAndMfaSignIn(page, iroCreds, {
        startPath: "/industryops/sponsored-projects",
        expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Fsponsored-projects/,
        expectedUrl: /\/industryops\/sponsored-projects$/,
      });
      const iroCsrf = await readCsrfCookie(page);

      const compName = `WFA Tech Corp ${tag}`;
      const compRes = await page.request.post("/api/v1/industryops/companies/", {
        headers: { "X-CSRFToken": iroCsrf },
        data: {
          name: compName,
          status: "ACTIVE",
          industry_sector: "Industrial IoT",
          city: "Bengaluru",
        },
      });
      expect(compRes.status()).toBe(201);
      const compJson = await compRes.json();

      const spTitle = `WFA Edge Sensor Grant ${tag}`;
      await page.getByRole("button", { name: /Create Sponsored Project/i }).click();
      const dlg = page.getByRole("dialog");
      await dlg.locator("#sp-create-title").fill(spTitle);
      await dlg.locator("#sp-create-company-search").fill(compName);
      await expect(
        dlg.locator(`#sp-create-company option[value="${compJson.id}"]`)
      ).toBeAttached({ timeout: 15_000 });
      await dlg.locator("#sp-create-company").selectOption(compJson.id);
      await dlg.locator("#sp-create-amount-inr").fill("185000");
      await dlg.locator("#sp-create-campus").selectOption(campusId);
      await dlg.locator("#sp-create-department").selectOption(deptId);
      await dlg.getByRole("button", { name: /^Create Inline Project$/i }).click();
      await dlg.locator("#sp-create-rp-code").fill(`WFA-${tag}`);
      await dlg.locator("#sp-create-rp-department").selectOption(deptId);
      await dlg.locator("#sp-create-rp-title").fill(`Edge Telemetry Study ${tag}`);
      await dlg.locator("#sp-create-rp-type").selectOption("FACULTY_RESEARCH");
      await dlg.locator("#sp-create-rp-status").selectOption("PROPOSED");
      if (facProfileName) {
        await dlg.locator("#sp-create-rp-pi-search").fill(facProfileName);
      }
      await expect(
        dlg.locator(`#sp-create-rp-pi option[value="${facCreds.membershipId}"]`)
      ).toBeAttached({ timeout: 15_000 });
      await dlg.locator("#sp-create-rp-pi").selectOption(facCreds.membershipId!);
      await dlg.getByRole("button", { name: /^Create Sponsored Project$/i }).click();
      await expect(dlg).toBeHidden();

      // Navigate to Sponsored Project Detail -> capture spId and open Linked Research Project
      await page.getByRole("link", { name: spTitle }).click();
      await page.waitForURL(/\/industryops\/sponsored-projects\/([0-9a-f-]+)$/);
      const spId =
        page.url().match(/\/industryops\/sponsored-projects\/([0-9a-f-]+)$/)?.[1] ?? "";
      expect(spId).not.toBe("");

      await page.getByRole("link", { name: /Open Linked Research Project/i }).click();
      await page.waitForURL(/\/researchops\/projects\/([0-9a-f-]+)$/);
      const rpId = page.url().match(/\/researchops\/projects\/([0-9a-f-]+)$/)?.[1] ?? "";
      expect(rpId).not.toBe("");

      await expect(page.getByTestId("researchops-sponsored-by-badge")).toHaveText(
        new RegExp(`Sponsored By:\\s*${compName}`)
      );
      await expect(
        page.getByText(new RegExp(`Sponsored By:\\s*${compName}`))
      ).toHaveCount(1);
      await expect(
        page.getByRole("link", { name: /Open Sponsored Project/i })
      ).toHaveAttribute("href", `/industryops/sponsored-projects/${spId}`);
      await expect(page.getByText(/1,85,000|paise/i)).toHaveCount(0);
      await page.waitForLoadState("networkidle");
      await assertAccessible(page);

      // 3. HOD approves ResearchProject, sets up Lab/Asset, creates Booking, verifies Patent
      const hodCtx = await browser.newContext();
      let patId = "";
      try {
        const hodPage = await hodCtx.newPage();
        await completePasswordAndMfaSignIn(hodPage, hodCreds, {
          startPath: `/researchops/projects/${rpId}`,
          expectedMfaUrl: new RegExp(`/mfa\\?next=%2Fresearchops%2Fprojects%2F${rpId}`),
          expectedUrl: new RegExp(`/researchops/projects/${rpId}$`),
        });
        const hodCsrf = await readCsrfCookie(hodPage);

        const rpGet = await hodPage.request.get(`/api/v1/researchops/projects/${rpId}/`);
        expect(rpGet.status()).toBe(200);
        const rpApp = await hodPage.request.patch(
          `/api/v1/researchops/projects/${rpId}/`,
          {
            headers: { "X-CSRFToken": hodCsrf },
            data: {
              status: "APPROVED",
              expected_updated_at: (await rpGet.json()).updated_at,
            },
          }
        );
        expect(rpApp.status()).toBe(200);
        const rpProg = await hodPage.request.patch(
          `/api/v1/researchops/projects/${rpId}/`,
          {
            headers: { "X-CSRFToken": hodCsrf },
            data: {
              status: "IN_PROGRESS",
              expected_updated_at: (await rpApp.json()).updated_at,
            },
          }
        );
        expect(rpProg.status()).toBe(200);

        // Tenant-scoped taxonomy prerequisites require TENANT scope (institution_admin)
        let laboratoryTypeId = "";
        let assetCategoryId = "";
        const adminCtx = await browser.newContext();
        try {
          const adminPage = await adminCtx.newPage();
          await completePasswordAndMfaSignIn(adminPage, adminCreds, {
            startPath: "/labops/assets",
            expectedMfaUrl: /\/mfa\?next=%2Flabops%2Fassets/,
            expectedUrl: /\/labops\/assets$/,
          });
          const adminCsrf = await readCsrfCookie(adminPage);
          const ltRes = await adminPage.request.post("/api/v1/labops/laboratory-types/", {
            headers: { "X-CSRFToken": adminCsrf },
            data: { code: `WLT-${tag}`, name: `WFA Lab Type ${tag}` },
          });
          expect(ltRes.status()).toBe(201);
          laboratoryTypeId = ((await ltRes.json()) as { id: string }).id;

          const catRes = await adminPage.request.post(
            "/api/v1/labops/asset-categories/",
            {
              headers: { "X-CSRFToken": adminCsrf },
              data: { code: `WCAT-${tag}`, name: `WFA Meters ${tag}` },
            }
          );
          expect(catRes.status()).toBe(201);
          assetCategoryId = ((await catRes.json()) as { id: string }).id;
        } finally {
          await adminCtx.close();
        }

        const labRes = await hodPage.request.post("/api/v1/labops/laboratories/", {
          headers: { "X-CSRFToken": hodCsrf },
          data: {
            campus_id: campusId,
            department_id: deptId,
            laboratory_type_id: laboratoryTypeId,
            code: `WLAB-${tag}`,
            name: `WFA Bench Lab ${tag}`,
            is_bookable: true,
          },
        });
        expect(labRes.status()).toBe(201);
        const labJson = await labRes.json();

        const assetRes = await hodPage.request.post("/api/v1/labops/assets/", {
          headers: { "X-CSRFToken": hodCsrf },
          data: {
            laboratory_id: labJson.id,
            category_id: assetCategoryId,
            asset_code: `WAST-${tag}`,
            name: `WFA Logic Analyzer ${tag}`,
            booking_mode: "FOLLOW_LAB_LOCK",
          },
        });
        expect(assetRes.status()).toBe(201);
        const assetJson = await assetRes.json();

        const bkRes = await hodPage.request.post("/api/v1/labops/bookings/", {
          headers: { "X-CSRFToken": hodCsrf },
          data: {
            resource_type: "ASSET",
            asset_id: assetJson.id,
            research_project_id: rpId,
            starts_at: futureIsoOffset(2),
            ends_at: futureIsoOffset(4),
            purpose: "Workflow A hardware bring-up validation",
          },
        });
        expect(bkRes.status()).toBe(201);
        const bkId = (await bkRes.json()).id;
        expect(
          (
            await hodPage.request.post(`/api/v1/labops/bookings/${bkId}/approve/`, {
              headers: { "X-CSRFToken": hodCsrf },
              data: {},
            })
          ).status()
        ).toBe(200);

        // Reuse authenticated Faculty page -> create patent, assert redacted banner & GOV-024 403
        const patRes = await fp.request.post("/api/v1/researchops/patents/", {
          headers: { "X-CSRFToken": facCsrf },
          data: {
            campus_id: campusId,
            department_id: deptId,
            research_project_id: rpId,
            title: `WFA Relay Patent ${tag}`,
            application_number: `IN2026P77${tag}`,
            jurisdiction: "IN",
            filing_date: "2026-04-01",
            status: "GRANTED",
            lead_inventor_membership_id: facCreds.membershipId,
          },
        });
        expect(patRes.status()).toBe(201);
        patId = (await patRes.json()).id;

        await fp.goto(`/researchops/projects/${rpId}`);
        await expect(fp.getByTestId("researchops-sponsored-by-badge")).toHaveText(
          new RegExp(`Sponsored By:\\s*${compName}`)
        );
        await expect(
          fp.getByText(new RegExp(`Sponsored By:\\s*${compName}`))
        ).toHaveCount(1);
        await expect(
          fp.getByRole("link", { name: /Open Sponsored Project/i })
        ).toHaveCount(0);
        await expect(fp.getByTestId("researchops-sponsorship-banner")).toContainText(
          /Lab bookings:\s*1/i
        );
        await expect(fp.getByText(/1,85,000|paise/i)).toHaveCount(0);
        await assertAccessible(fp);

        const gov024Res = await fp.request.post(
          "/api/v1/industryops/internship-applications/",
          {
            headers: { "X-CSRFToken": facCsrf },
            data: { opportunity_id: randomUUID(), student_profile_id: randomUUID() },
          }
        );
        expect(gov024Res.status()).toBe(403);

        const verPatRes = await hodPage.request.post(
          `/api/v1/researchops/patents/${patId}/verify/`,
          {
            headers: { "X-CSRFToken": hodCsrf },
            data: { decision: "VERIFIED", remarks: "Verified in P7.7 Workflow A E2E" },
          }
        );
        expect(verPatRes.status()).toBe(200);
      } finally {
        await hodCtx.close();
      }

      // 4. IRO records linked CollaborationOutcome (JOINT_PATENT) and reloads ResearchOps view
      const outcomeRes = await page.request.post("/api/v1/industryops/outcomes/", {
        headers: { "X-CSRFToken": iroCsrf },
        data: {
          company_id: compJson.id,
          sponsored_project_id: spId,
          research_project_id: rpId,
          patent_id: patId,
          outcome_type: "JOINT_PATENT",
          title: `WFA Connected Joint Patent Outcome ${tag}`,
          achieved_date: "2026-05-10",
        },
      });
      expect(outcomeRes.status()).toBe(201);
      await page.reload();
      await expect(page.getByTestId("researchops-sponsorship-banner")).toContainText(
        /Recorded outcomes:\s*1/i
      );
      await expect(page.getByText(/1,85,000|paise/i)).toHaveCount(0);
      await assertAccessible(page);
    } finally {
      await facCtx.close();
    }
  });
});
