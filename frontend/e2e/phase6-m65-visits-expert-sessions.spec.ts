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

test.describe("M6.5 IndustryOps Visits & Expert Sessions E2E", () => {
  test("SSR gate protects /industryops/visits and /industryops/expert-sessions cleanly", async ({
    page,
  }) => {
    await page.goto("/industryops/visits");
    await page.waitForURL(/\/login\?next=%2Findustryops%2Fvisits/);
    await expect(page.getByRole("heading", { level: 1, name: /Sign In/i })).toBeVisible();
    await assertAccessible(page);

    await page.goto("/industryops/expert-sessions");
    await page.waitForURL(/\/login\?next=%2Findustryops%2Fexpert-sessions/);
    await expect(page.getByRole("heading", { level: 1, name: /Sign In/i })).toBeVisible();
    await assertAccessible(page);
  });

  test("Faculty logs COMPLETED backfill visits/sessions + audited corrections across CRM owners while read-only sees read-only", async ({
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
    const daysAgoIso = (days: number) =>
      new Date(Date.now() - days * 86_400_000).toISOString().slice(0, 10);
    const pastVisitDate = daysAgoIso(2);
    const pastSessionLocal = `${daysAgoIso(1)}T11:30`;

    const iroCreds = provisionIsolatedUser({
      role: "industry_relations_officer",
      mfaEnrolled: true,
      prefix: `iro-m65-${projectTag}`,
    });
    const facCreds = provisionIsolatedUser({
      role: "faculty_member",
      mfaEnrolled: true,
      prefix: `fac-m65-${projectTag}`,
    });
    const readOnlyCreds = provisionIsolatedUser({
      role: "read_only_user",
      mfaEnrolled: true,
      prefix: `ro-m65-${projectTag}`,
    });

    // 1. IRO creates an ACTIVE partner company owned by IRO (CRM isolated from faculty)
    await completePasswordAndMfaSignIn(page, iroCreds, {
      startPath: "/industryops/companies",
      expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Fcompanies/,
      expectedUrl: /\/industryops\/companies$/,
    });
    const csrfIro = await readCsrfCookie(page);
    const compName = `E2E Visit Robotics ${tag}`;
    const compRes = await page.request.post("/api/v1/industryops/companies/", {
      headers: { "X-CSRFToken": csrfIro },
      data: {
        name: compName,
        status: "ACTIVE",
        industry_sector: "Robotics",
        city: "Pune",
      },
    });
    expect(compRes.status()).toBe(201);
    const compJson = await compRes.json();

    await signOutAndAssertRedirect(page);

    // 2. Faculty logs into /industryops/visits, links IRO company via /companies/options/,
    // records COMPLETED backfill (participant_count = 0), and applies audited correction.
    await completePasswordAndMfaSignIn(page, facCreds, {
      startPath: "/industryops/visits",
      expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Fvisits/,
      expectedUrl: /\/industryops\/visits$/,
    });
    await expect(
      page.getByRole("heading", { level: 1, name: /^Industry Visits$/i })
    ).toBeVisible();
    await assertAccessible(page);

    // CRM non-escalation check for faculty_member
    expect(
      (
        await page.request.post("/api/v1/industryops/companies/", {
          headers: { "X-CSRFToken": await readCsrfCookie(page) },
          data: { name: `Blocked ${tag}`, status: "PROSPECT" },
        })
      ).status()
    ).toBe(403);

    await page.getByRole("button", { name: /Log \/ Schedule Visit/i }).click();
    const visitDlg = page.getByRole("dialog");
    await visitDlg
      .getByRole("button", { name: /Record Historical Visit \(COMPLETED\)/i })
      .click();
    await visitDlg.locator("#visit-company").selectOption(compJson.id);
    await visitDlg.locator("#visit-date").fill(pastVisitDate);
    await visitDlg.locator("#visit-participant-count").fill("0");
    const visitPurpose = `E2E VLSI Facility Review ${tag}`;
    await visitDlg.locator("#visit-purpose").fill(visitPurpose);
    await visitDlg
      .locator("#visit-summary")
      .fill("Completed preliminary lab equipment walkthrough.");
    await visitDlg.getByRole("button", { name: /^Record Completed Visit$/i }).click();
    await expect(visitDlg).toBeHidden();
    await expect(
      page.getByRole("table").getByText(visitPurpose, { exact: true })
    ).toBeVisible();

    // Audited correction on COMPLETED visit
    await page
      .getByRole("row")
      .filter({ hasText: visitPurpose })
      .getByRole("button", { name: /^Correct$/i })
      .click();
    const corrDlg = page.getByRole("dialog");
    await corrDlg.locator("#visit-participant-count").fill("4");
    await corrDlg.getByRole("button", { name: /^Save Audited Correction$/i }).click();
    await expect(corrDlg).toBeHidden();

    // 3. Navigate via sidebar/link to /industryops/expert-sessions & log historical session
    await page.goto("/industryops/expert-sessions");
    await expect(
      page.getByRole("heading", { level: 1, name: /^Industry Expert Sessions$/i })
    ).toBeVisible();
    await assertAccessible(page);

    await page.getByRole("button", { name: /Log \/ Schedule Session/i }).click();
    const sessDlg = page.getByRole("dialog");
    await sessDlg
      .getByRole("button", { name: /Record Historical Session \(COMPLETED\)/i })
      .click();
    await sessDlg.locator("#session-company").selectOption(compJson.id);
    await sessDlg.locator("#session-speaker-name").fill(`Dr. Meera ${tag}`);
    await sessDlg.locator("#session-speaker-designation").fill("Chief Silicon Architect");
    const sessTopic = `E2E Chiplet Fabrics ${tag}`;
    await sessDlg.locator("#session-topic").fill(sessTopic);
    await sessDlg.locator("#session-date").fill(pastSessionLocal);
    await sessDlg.locator("#session-attendee-count").fill("0");
    await sessDlg.getByRole("button", { name: /^Record Completed Session$/i }).click();
    await expect(sessDlg).toBeHidden();
    await expect(
      page.getByRole("table").getByText(sessTopic, { exact: true })
    ).toBeVisible();

    await signOutAndAssertRedirect(page);

    // 4. Read-only user (.companies.view only) sees scoped records read-only with 0 write CTAs
    await completePasswordAndMfaSignIn(page, readOnlyCreds, {
      startPath: "/industryops/visits",
      expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Fvisits/,
      expectedUrl: /\/industryops\/visits$/,
    });
    await expect(
      page.getByRole("table").getByText(visitPurpose, { exact: true })
    ).toBeVisible();
    expect(
      await page.getByRole("button", { name: /Log \/ Schedule Visit/i }).count()
    ).toBe(0);
    expect(await page.getByRole("button", { name: /^Correct$/i }).count()).toBe(0);
    await assertAccessible(page);

    await page.goto("/industryops/expert-sessions");
    await expect(
      page.getByRole("table").getByText(sessTopic, { exact: true })
    ).toBeVisible();
    expect(
      await page.getByRole("button", { name: /Log \/ Schedule Session/i }).count()
    ).toBe(0);
    await assertAccessible(page);
  });

  test("finds and selects partner companies and staff members beyond 100 results via search and pagination in Visit and Expert Session forms", async ({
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
    const tomorrowIso = new Date(Date.now() + 2 * 86_400_000).toISOString().slice(0, 10);
    const futureSessionLocal = `${tomorrowIso}T14:00`;

    const iroCreds = provisionIsolatedUser({
      role: "industry_relations_officer",
      mfaEnrolled: true,
      prefix: `iro-p100-${projectTag}`,
    });
    const deptHeadCreds = provisionIsolatedUser({
      role: "department_head",
      mfaEnrolled: true,
      prefix: `head-p100-${projectTag}`,
    });
    const targetFacCreds = provisionIsolatedUser({
      role: "faculty_member",
      mfaEnrolled: true,
      prefix: `fac-p100-${projectTag}`,
    });

    // 1. Seed ONE real ACTIVE partner company in PostgreSQL so final visit/session submits cleanly end-to-end
    await completePasswordAndMfaSignIn(page, iroCreds, {
      startPath: "/industryops/companies",
      expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Fcompanies/,
      expectedUrl: /\/industryops\/companies$/,
    });
    const csrfIro = await readCsrfCookie(page);
    const realCompanyName = `Zeta Horizon Robotics ${tag}`;
    const compRes = await page.request.post("/api/v1/industryops/companies/", {
      headers: { "X-CSRFToken": csrfIro },
      data: {
        name: realCompanyName,
        status: "ACTIVE",
        industry_sector: "Semiconductors",
        city: "Hyderabad",
      },
    });
    expect(compRes.status()).toBe(201);
    const compJson = await compRes.json();
    await signOutAndAssertRedirect(page);

    // Log in as oversight department_head so BOTH company and candidate-member selectors are active
    await completePasswordAndMfaSignIn(page, deptHeadCreds, {
      startPath: "/industryops/visits",
      expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Fvisits/,
      expectedUrl: /\/industryops\/visits$/,
    });

    // Fetch real serialized label of targetFacCreds from backend members endpoint
    const memberToken =
      targetFacCreds.email.split("@")[0]?.split("-").at(-1)?.slice(0, 6) ?? "";
    const realMemberQuery = await page.request.get(
      `/api/v1/industryops/members/?search=${encodeURIComponent(memberToken)}`
    );
    expect(realMemberQuery.status()).toBe(200);
    const realMemberList = (await realMemberQuery.json()).results as Array<{
      id: string;
      full_name: string;
      employee_code: string | null;
      primary_campus_id: string | null;
      primary_department_id: string | null;
    }>;
    const realTargetMember = realMemberList.find(
      (m) => m.id === targetFacCreds.membershipId
    ) ?? {
      id: targetFacCreds.membershipId!,
      full_name: `Dr. Target Faculty ${tag}`,
      employee_code: null,
      primary_campus_id: null,
      primary_department_id: null,
    };

    // Build deterministic 110-company & 110-member fixtures where real PG records sit at index #105 (> 100!)
    const largeCompanyFixture = Array.from({ length: 110 }, (_, idx) => {
      const rank = idx + 1;
      if (rank === 105) {
        return {
          id: compJson.id as string,
          name: realCompanyName,
          status: "ACTIVE",
          industry_sector: "Semiconductors",
          city: "Hyderabad",
        };
      }
      return {
        id: `00000000-0000-7000-8000-${String(rank).padStart(12, "0")}`,
        name: `A-${String(rank).padStart(3, "0")} Partner Org`,
        status: rank % 2 === 0 ? "PROSPECT" : "ACTIVE",
        industry_sector: "Engineering",
        city: "Bengaluru",
      };
    });

    const largeMemberFixture = Array.from({ length: 110 }, (_, idx) => {
      const rank = idx + 1;
      if (rank === 105) {
        return {
          ...realTargetMember,
          id: targetFacCreds.membershipId!,
          full_name: `Z-${tag} Beyond100 Target (${realTargetMember.full_name})`,
        };
      }
      return {
        id: `00000000-0000-7000-9000-${String(rank).padStart(12, "0")}`,
        full_name: `A-${String(rank).padStart(3, "0")} Faculty Roster`,
        employee_code: `FAC-${String(rank).padStart(4, "0")}`,
        primary_campus_id: realTargetMember.primary_campus_id,
        primary_department_id: realTargetMember.primary_department_id,
      };
    });

    await page.route("**/api/v1/industryops/companies/options/*", async (route) => {
      const url = new URL(route.request().url());
      const search = (url.searchParams.get("search") ?? "").trim().toLowerCase();
      const pageNum = Math.max(1, Number(url.searchParams.get("page") ?? "1"));
      const pageSize = Math.min(
        100,
        Math.max(1, Number(url.searchParams.get("page_size") ?? "25"))
      );
      const filtered = search
        ? largeCompanyFixture.filter(
            (c) =>
              c.name.toLowerCase().includes(search) ||
              c.industry_sector.toLowerCase().includes(search) ||
              c.city.toLowerCase().includes(search)
          )
        : largeCompanyFixture;
      const start = (pageNum - 1) * pageSize;
      const results = filtered.slice(start, start + pageSize);
      const next =
        start + pageSize < filtered.length
          ? `${url.origin}${url.pathname}?page=${pageNum + 1}&page_size=${pageSize}`
          : null;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          count: filtered.length,
          next,
          previous:
            pageNum > 1 ? `${url.origin}${url.pathname}?page=${pageNum - 1}` : null,
          results,
        }),
      });
    });

    await page.route("**/api/v1/industryops/members/*", async (route) => {
      const url = new URL(route.request().url());
      const search = (url.searchParams.get("search") ?? "").trim().toLowerCase();
      const pageNum = Math.max(1, Number(url.searchParams.get("page") ?? "1"));
      const pageSize = Math.min(
        100,
        Math.max(1, Number(url.searchParams.get("page_size") ?? "25"))
      );
      const filtered = search
        ? largeMemberFixture.filter(
            (m) =>
              m.full_name.toLowerCase().includes(search) ||
              (m.employee_code ?? "").toLowerCase().includes(search)
          )
        : largeMemberFixture;
      const start = (pageNum - 1) * pageSize;
      const results = filtered.slice(start, start + pageSize);
      const next =
        start + pageSize < filtered.length
          ? `${url.origin}${url.pathname}?page=${pageNum + 1}&page_size=${pageSize}`
          : null;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          count: filtered.length,
          next,
          previous:
            pageNum > 1 ? `${url.origin}${url.pathname}?page=${pageNum - 1}` : null,
          results,
        }),
      });
    });

    // 2. Visit dialog: reach company #105 via pagination ("Load more" beyond 100) + member #105 via server-side search
    await page.getByRole("button", { name: /Log \/ Schedule Visit/i }).click();
    const visitDlg = page.getByRole("dialog");
    await expect(visitDlg.getByText(/Showing 50 of 110/).first()).toBeVisible();
    await expect(
      visitDlg.locator(`#visit-company option[value="${compJson.id}"]`)
    ).toHaveCount(0);

    const companyStatus = visitDlg.locator("#visit-company-status");
    await companyStatus.getByRole("button", { name: /^Load more$/i }).click();
    await expect(companyStatus.getByText(/Showing 100 of 110/)).toBeVisible();
    await companyStatus.getByRole("button", { name: /^Load more$/i }).click();
    await expect(companyStatus.getByText(/Showing 110 of 110/)).toBeVisible();
    await expect(
      visitDlg.locator(`#visit-company option[value="${compJson.id}"]`)
    ).toHaveCount(1);
    await visitDlg.locator("#visit-company").selectOption(compJson.id);

    await visitDlg.getByLabel("Search lead faculty or staff").fill(`Beyond100`);
    await expect(
      visitDlg.locator("#visit-lead-faculty-status").getByText(/Showing 1 of 1/)
    ).toBeVisible();
    await visitDlg
      .locator("#visit-lead-faculty")
      .selectOption(targetFacCreds.membershipId!);

    const visitPurpose = `E2E Beyond100 Visit ${tag}`;
    await visitDlg.locator("#visit-date").fill(tomorrowIso);
    await visitDlg.locator("#visit-purpose").fill(visitPurpose);
    await assertAccessible(page);
    await visitDlg.getByRole("button", { name: /^Schedule Visit$/i }).click();
    await expect(visitDlg).toBeHidden();
    await expect(
      page.getByRole("table").getByText(visitPurpose, { exact: true })
    ).toBeVisible();

    // Open Manage on PLANNED visit and verify selected #105 values remain preserved during editing
    await page
      .getByRole("row")
      .filter({ hasText: visitPurpose })
      .getByRole("button", { name: /^Manage$/i })
      .click();
    const editVisitDlg = page.getByRole("dialog");
    await expect(editVisitDlg.locator("#visit-company")).toHaveValue(compJson.id);
    await expect(editVisitDlg.locator("#visit-lead-faculty")).toHaveValue(
      targetFacCreds.membershipId!
    );
    await editVisitDlg.getByRole("button", { name: /^Cancel$/i }).click();
    await expect(editVisitDlg).toBeHidden();

    // 3. Expert Session dialog: find company #105 via search + paginate coordinator past 100
    await page.goto("/industryops/expert-sessions");
    await page.getByRole("button", { name: /Log \/ Schedule Session/i }).click();
    const sessDlg = page.getByRole("dialog");
    await sessDlg.getByLabel("Search partner companies").fill(realCompanyName);
    await expect(
      sessDlg.locator("#session-company-status").getByText(/Showing 1 of 1/)
    ).toBeVisible();
    await sessDlg.locator("#session-company").selectOption(compJson.id);

    const coordStatus = sessDlg.locator("#session-coordinator-status");
    await coordStatus.getByRole("button", { name: /^Load more$/i }).click();
    await expect(coordStatus.getByText(/Showing 100 of 110/)).toBeVisible();
    await coordStatus.getByRole("button", { name: /^Load more$/i }).click();
    await expect(coordStatus.getByText(/Showing 110 of 110/)).toBeVisible();
    await sessDlg
      .locator("#session-coordinator")
      .selectOption(targetFacCreds.membershipId!);

    const sessTopic = `E2E Beyond100 Session ${tag}`;
    await sessDlg.locator("#session-speaker-name").fill(`Dr. Beyond Speaker ${tag}`);
    await sessDlg.locator("#session-topic").fill(sessTopic);
    await sessDlg.locator("#session-date").fill(futureSessionLocal);
    await assertAccessible(page);
    await sessDlg.getByRole("button", { name: /^Schedule Session$/i }).click();
    await expect(sessDlg).toBeHidden();
    await expect(
      page.getByRole("table").getByText(sessTopic, { exact: true })
    ).toBeVisible();

    // Open Manage on SCHEDULED session and verify preserved company & coordinator values
    await page
      .getByRole("row")
      .filter({ hasText: sessTopic })
      .getByRole("button", { name: /^Manage$/i })
      .click();
    const editSessDlg = page.getByRole("dialog");
    await expect(editSessDlg.locator("#session-company")).toHaveValue(compJson.id);
    await expect(editSessDlg.locator("#session-coordinator")).toHaveValue(
      targetFacCreds.membershipId!
    );
    await editSessDlg.getByRole("button", { name: /^Cancel$/i }).click();
    await expect(editSessDlg).toBeHidden();
  });
});
