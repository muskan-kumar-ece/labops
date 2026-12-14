import { randomUUID } from "node:crypto";
import { expect, Page, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  isDynamicProvisioningAvailable,
  provisionIsolatedUser,
  signOutAndAssertRedirect,
} from "./helpers/auth";

function trackApiFailures(page: Page): string[] {
  const failures: string[] = [];
  page.on("pageerror", (err) => {
    failures.push(`pageerror: ${err.message}`);
  });
  page.on("response", (res) => {
    const url = res.url();
    if (
      (url.includes("/api/v1/researchops/") || url.includes("/api/v1/labops/")) &&
      (res.status() >= 500 || res.status() === 403)
    ) {
      failures.push(`${res.status()} ${res.request().method()} ${url}`);
    }
  });
  return failures;
}

async function navigateViaAppShell(page: Page, linkName: RegExp) {
  const menuBtn = page.getByRole("button", { name: /Open navigation menu/i });
  if (await menuBtn.isVisible()) {
    await menuBtn.click();
    const drawer = page.getByRole("dialog");
    await expect(drawer).toBeVisible();
    await drawer.getByRole("link", { name: linkName }).click();
  } else {
    await page.getByRole("link", { name: linkName }).first().click();
  }
}

test.describe("M5.7 ResearchOps Full-Stack Workspace, Governance & Accessibility", () => {
  for (const route of [
    "/researchops",
    "/researchops/projects",
    "/researchops/faculty",
    "/researchops/students",
    "/researchops/publications",
    "/researchops/patents",
  ]) {
    test(`SSR auth gate redirects ${route} cleanly to /login with zero Axe violations`, async ({
      page,
    }) => {
      await page.goto(route);
      await page.waitForURL(/\/login\?next=/);
      expect(page.url()).toContain(`next=${encodeURIComponent(route)}`);
      await expect(
        page.getByRole("heading", { level: 1, name: /Sign In/i })
      ).toBeVisible();
      await assertAccessible(page);
    });
  }

  test("executes ResearchOps Faculty, Student (0 PII), Project Workspace, Funding, and Innovation E2E with Axe", async ({
    page,
  }) => {
    test.setTimeout(150_000);
    test.skip(
      !isDynamicProvisioningAvailable(),
      "Dynamic provisioning requires DATABASE_HOST and DATABASE_NAME"
    );

    const failures = trackApiFailures(page);
    const tag = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();

    const adminCreds = provisionIsolatedUser({
      role: "institution_admin",
      prefix: `ro-adm-${tag.toLowerCase()}`,
    });
    const facultyCreds = provisionIsolatedUser({
      role: "faculty_member",
      prefix: `ro-fac-${tag.toLowerCase()}`,
    });

    await completePasswordAndMfaSignIn(page, adminCreds, {
      startPath: "/researchops",
      expectedMfaUrl: /\/mfa\?next=%2Fresearchops/,
      expectedUrl: /\/researchops$/,
    });
    await expect(
      page.getByRole("heading", {
        level: 1,
        name: /ResearchOps Portfolio & Grant KPIs/i,
      })
    ).toBeVisible();
    await page.waitForLoadState("networkidle");
    await assertAccessible(page);

    // 1. Faculty Profile creation & update via scoped /researchops/members/ picker
    await navigateViaAppShell(page, /Faculty Profiles/i);
    await page.waitForURL(/\/researchops\/faculty$/);
    await page.getByRole("button", { name: /Add Faculty Profile/i }).click();
    const facDialog = page.getByRole("dialog");
    const facOption = facDialog.locator(
      `#fac-create-member option[value="${facultyCreds.membershipId}"]`
    );
    await expect(facOption).toBeAttached({ timeout: 15_000 });
    const facultyDisplayName =
      (await facOption.textContent())?.trim().replace(/\s+\([^)]*\)$/, "") ?? "";
    await facDialog
      .locator("#fac-create-member")
      .selectOption(facultyCreds.membershipId!);
    await facDialog.locator("#fac-create-designation").fill("Associate Professor");
    await facDialog.locator("#fac-create-qual").fill("Ph.D.");
    await facDialog.locator("#fac-create-areas").fill("Photonics, VLSI");
    await facDialog.getByRole("button", { name: /Create Faculty Profile/i }).click();
    await expect(facDialog).toBeHidden();

    // Filter Faculty Directory to exact member and open detail
    await page.locator("#fac-filter-search").fill(facultyDisplayName);
    const facLink = page
      .locator("a[href^='/researchops/faculty/']")
      .filter({ hasText: facultyDisplayName })
      .first();
    await expect(facLink).toBeVisible();
    await facLink.click();
    await page.waitForURL(/\/researchops\/faculty\/[0-9a-f-]+$/);
    await expect(page.getByText(/Photonics/i)).toBeVisible();
    await page.getByRole("button", { name: /Edit Profile/i }).click();
    await page.locator("#fac-edit-bio").fill(`E2E Bio ${tag}`);
    await page.getByRole("button", { name: /Save Profile/i }).click();
    await expect(page.getByText(`E2E Bio ${tag}`)).toBeVisible();
    await assertAccessible(page);

    // 2. Institution-managed Student Profile (zero email/phone, zero DELETE)
    await navigateViaAppShell(page, /Student Profiles/i);
    await page.waitForURL(/\/researchops\/students$/);
    await expect(page.getByRole("button", { name: /delete/i })).toHaveCount(0);
    await page.getByRole("button", { name: /Register Student/i }).click();
    const stuDialog = page.getByRole("dialog");
    await expect(stuDialog.getByLabel(/email/i)).toHaveCount(0);
    await expect(stuDialog.getByLabel(/phone/i)).toHaveCount(0);
    await stuDialog.locator("#stu-create-roll").fill(`2026ECE${tag}`);
    await stuDialog.locator("#stu-create-name").fill(`E2E Student ${tag}`);
    await stuDialog.locator("#stu-create-program").fill("B.Tech ECE");
    await stuDialog.getByRole("button", { name: /Register Student/i }).click();
    await expect(stuDialog).toBeHidden();

    await page.locator("#stu-filter-search").fill(`2026ECE${tag}`);
    await page
      .getByRole("link", { name: `E2E Student ${tag}` })
      .first()
      .click();
    await page.waitForURL(/\/researchops\/students\/[0-9a-f-]+$/);
    await page.locator("#stu-edit-program").fill("M.Tech Robotics");
    await page.getByRole("button", { name: /Save changes/i }).click();
    await expect(page.getByText(/Student academic record saved/i)).toBeVisible();
    await assertAccessible(page);

    // 3. Create INNOVATION (DRAFT) project & verify Innovation TRL + Prototype workflow
    await navigateViaAppShell(page, /Research Projects/i);
    await page.waitForURL(/\/researchops\/projects$/);
    await page.getByRole("button", { name: /New Research Project/i }).click();
    let projDialog = page.getByRole("dialog");
    await projDialog.locator("#proj-create-type").selectOption("INNOVATION");
    await projDialog.locator("#proj-create-code").fill(`INV-${tag}`);
    await projDialog.locator("#proj-create-title").fill(`E2E Sensor Venture ${tag}`);
    await projDialog.locator("#proj-create-sector").fill("MedTech");
    await projDialog.getByRole("button", { name: /^Create Project$/i }).click();
    await expect(projDialog).toBeHidden();

    await page.locator("#proj-filter-search").fill(`INV-${tag}`);
    await page.getByRole("link", { name: `E2E Sensor Venture ${tag}` }).click();
    await page.waitForURL(/\/researchops\/projects\/[0-9a-f-]+$/);
    await page.getByRole("tab", { name: /Innovation & Prototypes/i }).click();
    await page.getByRole("button", { name: /Edit TRL/i }).click();
    await page.locator("#inn-edit-trl").selectOption("4");
    await page.getByRole("button", { name: /Save Innovation Profile/i }).click();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(page.getByText("TRL 4", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: /Add Prototype/i }).click();
    await page.locator("#proto-form-name").fill(`Proto Alpha ${tag}`);
    await page.locator("#proto-form-status").selectOption("TESTED");
    await page.getByRole("button", { name: /Create Prototype/i }).click();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(page.getByText(`Proto Alpha ${tag}`)).toBeVisible();
    await assertAccessible(page);

    // 4. Create FACULTY_RESEARCH project -> Team/Guide -> Milestone -> Funding Ledger -> COMPLETE
    await navigateViaAppShell(page, /Research Projects/i);
    await page.waitForURL(/\/researchops\/projects$/);
    await page.getByRole("button", { name: /New Research Project/i }).click();
    projDialog = page.getByRole("dialog");
    await projDialog.locator("#proj-create-type").selectOption("FACULTY_RESEARCH");
    await expect(
      projDialog.locator(`#proj-create-pi option[value="${facultyCreds.membershipId}"]`)
    ).toBeAttached({ timeout: 15_000 });
    await projDialog.locator("#proj-create-pi").selectOption(facultyCreds.membershipId!);
    await projDialog.locator("#proj-create-code").fill(`RES-${tag}`);
    await projDialog.locator("#proj-create-title").fill(`E2E Quantum Core ${tag}`);
    await projDialog.getByRole("button", { name: /^Create Project$/i }).click();
    await expect(projDialog).toBeHidden();

    await page.locator("#proj-filter-search").fill(`RES-${tag}`);
    await page.getByRole("link", { name: `E2E Quantum Core ${tag}` }).click();
    await page.waitForURL(/\/researchops\/projects\/[0-9a-f-]+$/);

    // Team & Guides
    await page.getByRole("tab", { name: /Team & Guides/i }).click();
    await page.getByRole("button", { name: /Add Member/i }).click();
    const memberDialog = page.getByRole("dialog");
    await memberDialog.locator("#member-add-kind").selectOption("STUDENT");
    const stuOpt = memberDialog
      .locator("#member-add-student option")
      .filter({ hasText: `E2E Student ${tag}` });
    await expect(stuOpt).toBeAttached({ timeout: 15_000 });
    const stuVal = await stuOpt.getAttribute("value");
    expect(stuVal).toBeTruthy();
    await memberDialog.locator("#member-add-student").selectOption(stuVal!);
    await memberDialog.locator("#member-add-role").selectOption("STUDENT_LEAD");
    await memberDialog.getByRole("button", { name: /Add to Team/i }).click();
    await expect(memberDialog).toBeHidden();
    await expect(page.getByText(`E2E Student ${tag}`)).toBeVisible();

    await page.getByRole("button", { name: /Assign Guide/i }).click();
    const guideDialog = page.getByRole("dialog");
    await expect(
      guideDialog.locator(
        `#guide-assign-member option[value="${facultyCreds.membershipId}"]`
      )
    ).toBeAttached({ timeout: 15_000 });
    await guideDialog
      .locator("#guide-assign-member")
      .selectOption(facultyCreds.membershipId!);
    await guideDialog
      .locator("button[type='submit']")
      .filter({ hasText: /Assign Guide/i })
      .click();
    await expect(guideDialog).toBeHidden();

    // Milestones
    await page.getByRole("tab", { name: /Milestones/i }).click();
    await page.getByRole("button", { name: /Add Milestone/i }).click();
    await page.locator("#ms-form-title").fill(`Deliverable One ${tag}`);
    await page.locator("#ms-form-due").fill("2026-12-30");
    await page.getByRole("button", { name: /Create Milestone/i }).click();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(page.getByText(`Deliverable One ${tag}`)).toBeVisible();

    // Funding Grant + Append-Only Ledger
    await page.getByRole("tab", { name: /Funding/i }).click();
    await page.getByRole("button", { name: /Allocate Grant/i }).click();
    await page.locator("#grant-agency").fill(`SERB E2E ${tag}`);
    await page.locator("#grant-amount").fill("250000");
    await page
      .locator("form button[type='submit']")
      .filter({ hasText: /Allocate Grant/i })
      .click();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(page.getByText(`SERB E2E ${tag}`, { exact: true })).toBeVisible();
    await page.getByRole("button", { name: /Record Ledger Entry/i }).click();
    await page.locator("#tx-form-type").selectOption("DISBURSEMENT");
    await page.locator("#tx-form-head").fill("Equipment");
    await page.locator("#tx-form-amount").fill("100000");
    await page
      .locator("form button[type='submit']")
      .filter({ hasText: /Record Ledger Entry/i })
      .click();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(page.getByText("Equipment", { exact: true })).toBeVisible();

    // Transition DRAFT -> IN_PROGRESS -> COMPLETED, verify Gate #4 metadata lock
    await page.getByRole("tab", { name: /Overview & Lifecycle/i }).click();
    await page.getByRole("button", { name: /Transition Status/i }).click();
    await page.locator("#proj-trans-target").selectOption("IN_PROGRESS");
    await page.getByRole("button", { name: /Apply Status Change/i }).click();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(
      page.locator("main header").getByText("IN PROGRESS", { exact: true })
    ).toBeVisible();

    await page.getByRole("button", { name: /Transition Status/i }).click();
    await page.locator("#proj-trans-target").selectOption("COMPLETED");
    await page.locator("#proj-trans-outcome").fill(`Completed outcome ${tag}`);
    await page.getByRole("button", { name: /Apply Status Change/i }).click();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(
      page.locator("main header").getByText("COMPLETED", { exact: true })
    ).toBeVisible();
    await expect(page.getByRole("button", { name: /Edit Metadata/i })).toHaveCount(0);
    // Regression check (Finding 2): outcome input must sync cleanly after COMPLETED transition
    await expect(page.locator("#proj-outcome-input")).toHaveValue(
      `Completed outcome ${tag}`
    );
    await page.locator("#proj-outcome-input").fill(`Completed outcome ${tag} — Audited`);
    await page.getByRole("button", { name: /Save Outcome Summary/i }).click();
    await expect(page.getByText(/Outcome summary saved/i)).toBeVisible();
    await page.reload({ waitUntil: "networkidle" });
    await expect(page.locator("#proj-outcome-input")).toHaveValue(
      `Completed outcome ${tag} — Audited`
    );
    await assertAccessible(page);

    expect(failures).toEqual([]);
  });

  test("enforces Publications/Patents separation of duties, VERIFIED prosecution-only edit, and read-only zero-403 containment", async ({
    browser,
    page,
  }) => {
    test.setTimeout(150_000);
    test.skip(
      !isDynamicProvisioningAvailable(),
      "Dynamic provisioning requires DATABASE_HOST and DATABASE_NAME"
    );

    const failures = trackApiFailures(page);
    const tag = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();

    const facultyCreds = provisionIsolatedUser({
      role: "faculty_member",
      prefix: `ro-pub-${tag.toLowerCase()}`,
    });
    const coordinatorCreds = provisionIsolatedUser({
      role: "research_coordinator",
      prefix: `ro-crd-${tag.toLowerCase()}`,
    });

    // 1. Author submits publication (+ second paper for REJECTED -> SUBMITTED proof) & patent -> cannot self-verify
    await completePasswordAndMfaSignIn(page, facultyCreds, {
      startPath: "/researchops/publications",
      expectedMfaUrl: /\/mfa\?next=%2Fresearchops%2Fpublications/,
      expectedUrl: /\/researchops\/publications$/,
    });

    // Regression check (Finding 1): non-approver faculty only sees self candidate in Add Faculty Profile
    await navigateViaAppShell(page, /Faculty Profiles/i);
    await page.waitForURL(/\/researchops\/faculty$/);
    await page.getByRole("button", { name: /Add Faculty Profile/i }).click();
    const facSelfDlg = page.getByRole("dialog");
    await expect(
      facSelfDlg.locator(
        `#fac-create-member option[value="${facultyCreds.membershipId}"]`
      )
    ).toBeAttached({ timeout: 15_000 });
    await expect(
      facSelfDlg.locator(
        `#fac-create-member option[value="${coordinatorCreds.membershipId}"]`
      )
    ).toHaveCount(0);
    await facSelfDlg.getByRole("button", { name: /Cancel/i }).click();
    await expect(facSelfDlg).toBeHidden();

    await navigateViaAppShell(page, /Publications Queue/i);
    await page.waitForURL(/\/researchops\/publications$/);
    await page.getByRole("button", { name: /Submit Publication/i }).click();
    const pubDialog = page.getByRole("dialog");
    await expect(
      pubDialog.locator(`#pub-author-val-0 option[value="${facultyCreds.membershipId}"]`)
    ).toBeAttached({ timeout: 15_000 });
    await pubDialog.locator("#pub-form-title").fill(`E2E Paper ${tag}`);
    await pubDialog.locator("#pub-form-venue").fill("IEEE Photonics");
    await pubDialog.locator("#pub-form-doi").fill(`10.9999/e2e-${tag.toLowerCase()}`);
    await pubDialog.locator("#pub-author-val-0").selectOption(facultyCreds.membershipId!);
    await pubDialog
      .locator("button[type='submit']")
      .filter({ hasText: /Submit Publication/i })
      .click();
    await expect(pubDialog).toBeHidden();

    await page.getByRole("button", { name: /Submit Publication/i }).click();
    const pubRejDialog = page.getByRole("dialog");
    await expect(
      pubRejDialog.locator(
        `#pub-author-val-0 option[value="${facultyCreds.membershipId}"]`
      )
    ).toBeAttached({ timeout: 15_000 });
    await pubRejDialog.locator("#pub-form-title").fill(`E2E Resub ${tag}`);
    await pubRejDialog.locator("#pub-form-venue").fill("IEEE Sensors");
    await pubRejDialog
      .locator("#pub-author-val-0")
      .selectOption(facultyCreds.membershipId!);
    await pubRejDialog
      .locator("button[type='submit']")
      .filter({ hasText: /Submit Publication/i })
      .click();
    await expect(pubRejDialog).toBeHidden();

    await page.locator("#pub-filter-search").fill(tag);
    const pubRow = page.locator("tr", { hasText: `E2E Paper ${tag}` });
    await expect(pubRow).toBeVisible();
    await expect(pubRow.getByRole("button", { name: /^Verify$/i })).toHaveCount(0);
    await assertAccessible(page);

    await navigateViaAppShell(page, /Patents Queue/i);
    await page.waitForURL(/\/researchops\/patents$/);
    await page.getByRole("button", { name: /Submit Patent Filing/i }).click();
    const patDialog = page.getByRole("dialog");
    await expect(
      patDialog.locator(`#pat-form-lead option[value="${facultyCreds.membershipId}"]`)
    ).toBeAttached({ timeout: 15_000 });
    await patDialog.locator("#pat-form-title").fill(`E2E Patent ${tag}`);
    await patDialog.locator("#pat-form-app").fill(`2026IN${tag}`);
    await patDialog.locator("#pat-form-filing").fill("2026-04-15");
    await patDialog.locator("#pat-form-lead").selectOption(facultyCreds.membershipId!);
    await patDialog
      .locator("button[type='submit']")
      .filter({ hasText: /Submit Patent Filing/i })
      .click();
    await expect(patDialog).toBeHidden();

    await page.locator("#pat-filter-search").fill(tag);
    const patRow = page.locator("tr", { hasText: `E2E Patent ${tag}` });
    await expect(patRow).toBeVisible();
    await expect(patRow.getByRole("button", { name: /^Verify$/i })).toHaveCount(0);

    // 2. Independent Research Coordinator verifies faculty outputs in an isolated context (prevents same-window TOTP replay)
    const coordCtx = await browser.newContext();
    try {
      const coordPage = await coordCtx.newPage();
      const coordFailures = trackApiFailures(coordPage);
      await completePasswordAndMfaSignIn(coordPage, coordinatorCreds, {
        expectedUrl: /\/dashboard/,
      });
      await navigateViaAppShell(coordPage, /Publications Queue/i);
      await coordPage.waitForURL(/\/researchops\/publications$/);
      await coordPage.getByRole("button", { name: /Submit Publication/i }).click();
      const coordPubDialog = coordPage.getByRole("dialog");
      await expect(
        coordPubDialog.locator(
          `#pub-author-val-0 option[value="${coordinatorCreds.membershipId}"]`
        )
      ).toBeAttached({ timeout: 15_000 });
      await coordPubDialog.locator("#pub-form-title").fill(`E2E Coord Paper ${tag}`);
      await coordPubDialog.locator("#pub-form-venue").fill("IEEE Nano");
      await coordPubDialog
        .locator("#pub-form-doi")
        .fill(`10.9999/coord-${tag.toLowerCase()}`);
      await coordPubDialog
        .locator("#pub-author-val-0")
        .selectOption(coordinatorCreds.membershipId!);
      await coordPubDialog
        .locator("button[type='submit']")
        .filter({ hasText: /Submit Publication/i })
        .click();
      await expect(coordPubDialog).toBeHidden();

      await coordPage.locator("#pub-filter-search").fill(tag);
      const coordPubRow = coordPage.locator("tr", { hasText: `E2E Coord Paper ${tag}` });
      await expect(coordPubRow.getByText(/Self-verify blocked/i)).toBeVisible();
      await expect(coordPubRow.getByRole("button", { name: /^Verify$/i })).toHaveCount(0);

      await coordPage
        .locator("tr", { hasText: `E2E Paper ${tag}` })
        .getByRole("button", { name: /^Verify$/i })
        .click();
      await coordPage.getByRole("button", { name: /Submit Decision/i }).click();
      await expect(coordPage.getByRole("dialog")).toBeHidden();
      await expect(
        coordPage
          .locator("tr", { hasText: `E2E Paper ${tag}` })
          .getByText("VERIFIED", { exact: true })
      ).toBeVisible();

      await coordPage
        .locator("tr", { hasText: `E2E Resub ${tag}` })
        .getByRole("button", { name: /^Reject$/i })
        .click();
      await coordPage.locator("#pub-verify-remarks").fill("Missing DOI proof");
      await coordPage.getByRole("button", { name: /Submit Decision/i }).click();
      await expect(coordPage.getByRole("dialog")).toBeHidden();
      await expect(
        coordPage
          .locator("tr", { hasText: `E2E Resub ${tag}` })
          .getByText("REJECTED", { exact: true })
      ).toBeVisible();

      await navigateViaAppShell(coordPage, /Patents Queue/i);
      await coordPage.waitForURL(/\/researchops\/patents$/);
      await coordPage.locator("#pat-filter-search").fill(tag);
      await coordPage
        .locator("tr", { hasText: `E2E Patent ${tag}` })
        .getByRole("button", { name: /^Verify$/i })
        .click();
      await coordPage.getByRole("button", { name: /Submit Decision/i }).click();
      await expect(coordPage.getByRole("dialog")).toBeHidden();
      await expect(
        coordPage
          .locator("tr", { hasText: `E2E Patent ${tag}` })
          .getByText("VERIFIED", { exact: true })
      ).toBeVisible();
      expect(coordFailures).toEqual([]);
    } finally {
      await coordCtx.close();
    }

    // 3. Author performs REJECTED -> SUBMITTED publication resubmission & PO-M56-03 prosecution update (still signed in as facultyCreds)
    await navigateViaAppShell(page, /Publications Queue/i);
    await page.waitForURL(/\/researchops\/publications$/);
    // Clear the 30s staleTime SPA query cache to observe cross-session reviewer updates immediately.
    await page.reload({ waitUntil: "networkidle" });
    await page.locator("#pub-filter-search").fill(tag);
    const rejPubRow = page.locator("tr", { hasText: `E2E Resub ${tag}` });
    await expect(rejPubRow.getByText("REJECTED", { exact: true })).toBeVisible();
    await rejPubRow.getByRole("button", { name: /^Resubmit$/i }).click();
    await page.locator("#pub-resubmit-remarks").fill("Added publisher verification note");
    await page.getByRole("button", { name: /Resubmit for Verification/i }).click();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(rejPubRow.getByText("SUBMITTED", { exact: true })).toBeVisible();

    await navigateViaAppShell(page, /Patents Queue/i);
    await page.waitForURL(/\/researchops\/patents$/);
    await page.locator("#pat-filter-search").fill(tag);
    const verifiedPatRow = page.locator("tr", { hasText: `E2E Patent ${tag}` });
    await expect(verifiedPatRow.getByRole("button", { name: /^Edit$/i })).toHaveCount(0);
    await verifiedPatRow.getByRole("button", { name: /Prosecution/i }).click();
    await page.locator("#pat-pros-stage").selectOption("GRANTED");
    await page.locator("#pat-pros-num").fill(`IN-GR-${tag}`);
    await page.getByRole("button", { name: /Update Prosecution/i }).click();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(verifiedPatRow.getByText("GRANTED", { exact: true })).toBeVisible();
    await expect(verifiedPatRow.getByText("VERIFIED", { exact: true })).toBeVisible();
    await signOutAndAssertRedirect(page);

    // 4. Read-only user accesses /researchops and /researchops/projects without triggering 403s on /members/ or write endpoints
    const readOnlyCreds = provisionIsolatedUser({
      role: "read_only_user",
      prefix: `ro-ro-${tag.toLowerCase()}`,
    });
    await completePasswordAndMfaSignIn(page, readOnlyCreds, {
      startPath: "/researchops/projects",
      expectedMfaUrl: /\/mfa\?next=%2Fresearchops%2Fprojects/,
      expectedUrl: /\/researchops\/projects$/,
    });
    await expect(page.getByRole("button", { name: /New Research Project/i })).toHaveCount(
      0
    );
    await assertAccessible(page);
    await signOutAndAssertRedirect(page);

    // 5. Student portal user lacks composite ResearchOps dashboard permission & makes 0 API calls
    const studentPortalCreds = provisionIsolatedUser({
      role: "student_portal_user",
      prefix: `ro-stu-${tag.toLowerCase()}`,
    });
    let dashRequests = 0;
    page.on("request", (req) => {
      if (req.url().includes("/api/v1/researchops/dashboard")) {
        dashRequests += 1;
      }
    });
    await completePasswordAndMfaSignIn(page, studentPortalCreds, {
      expectedUrl: /\/dashboard/,
    });
    await page.goto("/researchops");
    await expect(
      page.getByText(/ResearchOps dashboard access restricted/i)
    ).toBeVisible();
    expect(dashRequests).toBe(0);
    await assertAccessible(page);

    expect(failures).toEqual([]);
  });
});
