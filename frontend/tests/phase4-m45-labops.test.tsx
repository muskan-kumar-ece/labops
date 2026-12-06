import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { mockNavState } = vi.hoisted(() => ({
  mockNavState: {
    pathname: "/labops/inventory",
    params: {} as Record<string, string>,
    searchParams: new URLSearchParams(),
    routerPush: vi.fn(),
    routerReplace: vi.fn(),
    routerRefresh: vi.fn(),
  },
}));

vi.mock("next/navigation", () => ({
  usePathname: () => mockNavState.pathname,
  useParams: () => mockNavState.params,
  useSearchParams: () => mockNavState.searchParams,
  useRouter: () => ({
    push: mockNavState.routerPush,
    replace: mockNavState.routerReplace,
    refresh: mockNavState.routerRefresh,
  }),
}));

import InventoryPage from "@/app/(platform)/labops/inventory/page";
import SuppliersPage from "@/app/(platform)/labops/suppliers/page";
import { AppShell } from "@/components/layout/AppShell";
import { LabOpsClientError } from "@/lib/api/errors";
import * as labopsApi from "@/lib/api/labops";
import { AuthProvider } from "@/lib/auth/context";
import { AuthContextPayload } from "@/lib/auth/types";
import {
  AssetRecord,
  ConsumableRecord,
  InventoryBalanceRecord,
  InventoryCategoryRecord,
  InventoryLocationRecord,
  LinkableResearchProjectRecord,
  PurchaseRecordItem,
  StockAdjustmentRecord,
  StockTransactionRecord,
  SupplierRecord,
} from "@/lib/types/labops";
import { FileRecordItem } from "@/lib/types/phase3";

function buildAuth(overrides: Partial<AuthContextPayload> = {}): AuthContextPayload {
  return {
    user: {
      id: "user-1",
      email: "invmgr@iit.edu",
      full_name: "Priya Inventory Mgr",
      phone: "",
      is_platform_admin: false,
      mfa_enabled: true,
      status: "ACTIVE",
    },
    active_tenant: {
      id: "tenant-1",
      name: "IIT Chemistry",
      slug: "iit-chemistry",
      institution_type: "UNIVERSITY",
      status: "ACTIVE",
      timezone: "Asia/Kolkata",
    },
    membership: {
      id: "mem-invmgr",
      scope_level: "TENANT",
      primary_campus_id: "camp-1",
      primary_department_id: "dept-1",
      scoped_campus_ids: [],
      scoped_department_ids: [],
      permission_version: 1,
    },
    subscription: {
      status: "ACTIVE",
      is_write_restricted: false,
      grace_period_days: 7,
      expires_at: null,
      grace_ends_at: null,
    },
    roles: ["inventory_manager"],
    permissions: [
      "labops.assets.view",
      "labops.inventory.view",
      "labops.inventory.transact",
      "labops.inventory.adjust",
      "labops.suppliers.manage",
    ],
    requires_mfa: false,
    mfa_verified: true,
    session_id: "sess-1",
    workspaces: [],
    ...overrides,
  };
}

function renderWithAuth(ui: ReactNode, auth: AuthContextPayload = buildAuth()) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider initialAuth={auth}>{ui}</AuthProvider>
    </QueryClientProvider>
  );
}

const SAMPLE_CATEGORY: InventoryCategoryRecord = {
  id: "cat-1",
  tenant_id: "tenant-1",
  code: "REAG",
  name: "Analytical Reagents",
  is_active: true,
};

const SAMPLE_LOCATION: InventoryLocationRecord = {
  id: "loc-1",
  tenant_id: "tenant-1",
  campus_id: "camp-1",
  department_id: "dept-1",
  laboratory_id: "lab-1",
  code: "CHEM-S1",
  name: "Chemistry Solvent Cabinet",
  is_active: true,
  campus_name: "Main Campus",
  department_name: "Chemistry",
  laboratory_code: "CHM-L1",
  laboratory_name: "Chromatography Lab 1",
};

const SAMPLE_CONSUMABLE: ConsumableRecord = {
  id: "cons-1",
  tenant_id: "tenant-1",
  category_id: "cat-1",
  sku: "RG-ACET-99",
  name: "Acetone HPLC Grade",
  unit_of_measure: "LITRE",
  minimum_threshold: "5.000",
  description: "Anhydrous HPLC solvent",
  is_active: true,
  created_at: "2026-12-01T09:00:00Z",
  updated_at: "2026-12-01T09:00:00Z",
  category_code: "REAG",
  category_name: "Analytical Reagents",
  current_quantity: "20.000",
  scoped_quantity: "20.000",
  is_low_stock: false,
  location_balances: [
    {
      id: "bal-1",
      location_id: "loc-1",
      location_code: "CHEM-S1",
      location_name: "Chemistry Solvent Cabinet",
      is_active_location: true,
      current_quantity: "20.000",
      updated_at: "2026-12-01T09:00:00Z",
    },
  ],
};

const SAMPLE_BALANCE: InventoryBalanceRecord = {
  id: "bal-1",
  tenant_id: "tenant-1",
  consumable_id: "cons-1",
  location_id: "loc-1",
  current_quantity: "20.000",
  updated_at: "2026-12-01T09:00:00Z",
  consumable_sku: "RG-ACET-99",
  consumable_name: "Acetone HPLC Grade",
  unit_of_measure: "LITRE",
  minimum_threshold: "5.000",
  location_code: "CHEM-S1",
  location_name: "Chemistry Solvent Cabinet",
  campus_id: "camp-1",
  department_id: "dept-1",
  is_active_location: true,
};

const SAMPLE_PROJECT: LinkableResearchProjectRecord = {
  id: "proj-1",
  project_code: "RP-2026-CHEM-01",
  title: "Solvent Catalysis Assay",
  project_type: "FACULTY_RESEARCH",
  status: "IN_PROGRESS",
  campus_id: "camp-1",
  department_id: "dept-1",
};

const SAMPLE_TX: StockTransactionRecord = {
  id: "tx-1",
  tenant_id: "tenant-1",
  consumable_id: "cons-1",
  location_id: "loc-1",
  transaction_type: "ISSUE",
  delta_quantity: "-16.000",
  balance_after: "4.000",
  research_project_id: "proj-1",
  purchase_record_id: null,
  performed_by_membership_id: "mem-invmgr",
  reference_note: "HPLC assay prep",
  created_at: "2026-12-03T10:00:00Z",
  consumable_sku: "RG-ACET-99",
  consumable_name: "Acetone HPLC Grade",
  unit_of_measure: "LITRE",
  location_code: "CHEM-S1",
  location_name: "Chemistry Solvent Cabinet",
  performed_by_name: "Priya Inventory Mgr",
  research_project_code: "RP-2026-CHEM-01",
  research_project_title: "Solvent Catalysis Assay",
  purchase_invoice_reference: "",
};

const SAMPLE_ADJUSTMENT: StockAdjustmentRecord = {
  id: "adj-1",
  tenant_id: "tenant-1",
  consumable_id: "cons-1",
  location_id: "loc-1",
  adjustment_quantity: "-2.500",
  reason_code: "SPILLAGE",
  justification: "Amber solvent bottle cracked during bench transfer.",
  status: "PENDING",
  requested_by_membership_id: "mem-tech",
  approved_by_membership_id: null,
  stock_transaction_id: null,
  created_at: "2026-12-03T11:00:00Z",
  decided_at: null,
  consumable_sku: "RG-ACET-99",
  consumable_name: "Acetone HPLC Grade",
  unit_of_measure: "LITRE",
  location_code: "CHEM-S1",
  location_name: "Chemistry Solvent Cabinet",
  requested_by_name: "Rohan Lab Tech",
  approved_by_name: "",
};

const SAMPLE_SUPPLIER: SupplierRecord = {
  id: "sup-1",
  name: "Merck Life Science India",
  gstin: "27AAACM1234F1Z5",
  contact_name: "Anita Rao",
  email: "orders@merck.example",
  phone: "+91-9820012345",
  address: "Mumbai Industrial Estate",
  is_active: true,
  created_at: "2026-12-01T08:00:00Z",
};

const SAMPLE_PURCHASE: PurchaseRecordItem = {
  id: "po-1",
  tenant_id: "tenant-1",
  supplier_id: "sup-1",
  consumable_id: "cons-1",
  asset_id: null,
  invoice_reference: "INV-2026-099",
  purchase_date: "2026-12-03",
  quantity: "10.000",
  total_cost_paise: 125050,
  invoice_file_id: "file-inv-1",
  recorded_by_membership_id: "mem-invmgr",
  created_at: "2026-12-03T12:00:00Z",
  supplier_name: "Merck Life Science India",
  consumable_sku: "RG-ACET-99",
  consumable_name: "Acetone HPLC Grade",
  consumable_uom: "LITRE",
  asset_code: "",
  asset_name: "",
  item_kind: "CONSUMABLE",
  invoice_filename: "merck-inv-099.pdf",
  invoice_mime_type: "application/pdf",
  recorded_by_name: "Priya Inventory Mgr",
  received_quantity: "10.000",
  remaining_quantity: "0.000",
  receipt_status: "RECEIVED",
  linked_receipt_count: 1,
  linked_receipts: [
    {
      id: "tx-po-1",
      location_id: "loc-1",
      location_code: "CHEM-S1",
      location_name: "Chemistry Solvent Cabinet",
      delta_quantity: "10.000",
      created_at: "2026-12-03T12:00:00Z",
    },
  ],
  linked_stock_transaction_id: "tx-po-1",
  linked_location_id: "loc-1",
  linked_location_code: "CHEM-S1",
  linked_location_name: "Chemistry Solvent Cabinet",
  is_stock_received: true,
};

const SAMPLE_ASSET: AssetRecord = {
  id: "ast-1",
  campus_id: "camp-1",
  department_id: "dept-1",
  laboratory_id: "lab-1",
  laboratory_name: "Chromatography Lab 1",
  laboratory_code: "CHM-L1",
  category_id: "cat-eq-1",
  category_name: "Chromatographs",
  supplier_id: "sup-1",
  supplier_name: "Merck Life Science India",
  asset_code: "CHM-HPLC-01",
  name: "HPLC Chromatograph",
  model_number: "1260 Infinity",
  manufacturer: "Agilent",
  serial_number: "SN-440",
  purchase_date: "2026-01-10",
  purchase_cost_paise: 12000000,
  warranty_expiry: "2029-01-10",
  condition: "GOOD",
  operational_status: "ACTIVE",
  booking_mode: "FOLLOW_LAB_LOCK",
  is_bookable: true,
  effective_is_bookable: true,
  qr_identifier: "LABOPS-QR-HPLC",
  qr_svg: "<svg></svg>",
  specifications: "",
  created_by_membership_id: "mem-invmgr",
  active_assignment: null,
  created_at: "2026-12-01T08:00:00Z",
  updated_at: "2026-12-01T08:00:00Z",
};

describe("LabOps M4.5 Inventory, Adjustments, Suppliers & Purchases UI", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    mockNavState.pathname = "/labops/inventory";
    mockNavState.params = {};
    mockNavState.searchParams = new URLSearchParams();
  });

  afterEach(() => {
    cleanup();
  });

  it("renders AppShell M4.5 nav links conditionally based on inventory & procurement permissions", () => {
    const m1 = renderWithAuth(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      buildAuth()
    );
    expect(screen.getByRole("link", { name: /Inventory & Stock/i })).toHaveAttribute(
      "href",
      "/labops/inventory"
    );
    expect(screen.getByRole("link", { name: /Suppliers & Purchases/i })).toHaveAttribute(
      "href",
      "/labops/suppliers"
    );
    m1.unmount();

    const m2 = renderWithAuth(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      buildAuth({ permissions: ["labops.assets.view"] })
    );
    expect(screen.queryByRole("link", { name: /Inventory & Stock/i })).toBeNull();
    expect(screen.queryByRole("link", { name: /Suppliers & Purchases/i })).toBeNull();
    m2.unmount();

    const m3 = renderWithAuth(
      <AppShell>
        <div>Body</div>
      </AppShell>,
      buildAuth({ permissions: ["labops.inventory.view"] })
    );
    expect(screen.getByRole("link", { name: /Inventory & Stock/i })).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Suppliers & Purchases/i })
    ).toBeInTheDocument();
    m3.unmount();
  });

  it("submits signed ISSUE movement with Research Project & Idempotency-Key and surfaces 409 insufficient stock", async () => {
    vi.spyOn(labopsApi, "listInventoryCategories").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_CATEGORY],
    });
    vi.spyOn(labopsApi, "listInventoryLocations").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_LOCATION],
    });
    const listConsSpy = vi.spyOn(labopsApi, "listConsumables").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_CONSUMABLE],
    });
    vi.spyOn(labopsApi, "listInventoryBalances").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_BALANCE],
    });
    vi.spyOn(labopsApi, "listStockTransactions").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_TX],
    });
    vi.spyOn(labopsApi, "listStockAdjustments").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_ADJUSTMENT],
    });
    vi.spyOn(labopsApi, "listLinkableResearchProjects").mockResolvedValue({
      results: [SAMPLE_PROJECT],
    });
    vi.spyOn(labopsApi, "listPurchaseRecords").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });

    const createTxSpy = vi
      .spyOn(labopsApi, "createStockTransaction")
      .mockResolvedValueOnce({
        ...SAMPLE_TX,
        balance_after: "4.000",
      })
      .mockRejectedValueOnce(
        new LabOpsClientError({
          code: "INSUFFICIENT_STOCK",
          message: "Insufficient stock at CHEM-S1",
          status: 409,
          request_id: "req-stock-409",
          timestamp: "2026-12-03T12:00:00Z",
          details: {},
          field_errors: {},
        })
      );

    renderWithAuth(<InventoryPage />);

    expect(await screen.findByText("RG-ACET-99")).toBeInTheDocument();
    expect(document.querySelector(".recharts-wrapper")).toBeNull();

    // Filter Low Stock toggle
    fireEvent.click(screen.getByLabelText(/^Low Stock$/i));
    await waitFor(() => {
      expect(listConsSpy).toHaveBeenCalledWith(
        expect.objectContaining({ low_stock: true })
      );
    });

    // Open Issue dialog from quick button and submit ISSUE 16.000 attributed to proj-1
    fireEvent.click(await screen.findByRole("button", { name: /^Issue$/i }));
    fireEvent.change(await screen.findByLabelText(/Quantity/i), {
      target: { value: "16.000" },
    });
    fireEvent.change(await screen.findByLabelText(/Research Project Attribution/i), {
      target: { value: "proj-1" },
    });
    fireEvent.change(screen.getByLabelText(/Reference Note/i), {
      target: { value: "HPLC gradient wash" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Commit Transaction/i }));

    await waitFor(() => {
      expect(createTxSpy).toHaveBeenCalledWith(
        {
          consumable_id: "cons-1",
          location_id: "loc-1",
          transaction_type: "ISSUE",
          delta_quantity: "-16.000",
          research_project_id: "proj-1",
          purchase_record_id: null,
          reference_note: "HPLC gradient wash",
        },
        { idempotencyKey: expect.any(String) }
      );
    });
    expect(
      await screen.findByText(/Posted ISSUE of -16.000 LITRE for RG-ACET-99/i)
    ).toBeInTheDocument();

    // Second attempt encounters 409 INSUFFICIENT_STOCK and renders requestId
    fireEvent.click(screen.getByRole("button", { name: /Record Stock Movement/i }));
    fireEvent.change(await screen.findByLabelText(/Quantity/i), {
      target: { value: "50.000" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Commit Transaction/i }));

    expect(await screen.findByText(/Insufficient stock at CHEM-S1/i)).toBeInTheDocument();
    expect(screen.getByText(/req-stock-409/i)).toBeInTheDocument();
  });

  it("enforces RBAC on stock adjustments: hides Approve/Reject for lab_technician and allows manager sign-off", async () => {
    vi.spyOn(labopsApi, "listInventoryCategories").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_CATEGORY],
    });
    vi.spyOn(labopsApi, "listInventoryLocations").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_LOCATION],
    });
    vi.spyOn(labopsApi, "listConsumables").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_CONSUMABLE],
    });
    vi.spyOn(labopsApi, "listInventoryBalances").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_BALANCE],
    });
    vi.spyOn(labopsApi, "listStockTransactions").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(labopsApi, "listStockAdjustments").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_ADJUSTMENT],
    });

    mockNavState.searchParams = new URLSearchParams("tab=adjustments");

    // 1. Lab technician has labops.inventory.transact only -> sees NO Approve/Reject buttons
    const techAuth = buildAuth({
      roles: ["lab_technician"],
      permissions: ["labops.inventory.view", "labops.inventory.transact"],
    });
    const mTech = renderWithAuth(<InventoryPage />, techAuth);
    expect(await screen.findByText(/SPILLAGE/i)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Request Adjustment/i })
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Approve$/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Reject$/i })).toBeNull();
    mTech.unmount();

    // 1b. Maker-checker UI guard disables self-decision even if requester holds labops.inventory.adjust
    const makerMgrAuth = buildAuth({
      membership: {
        id: "mem-tech",
        scope_level: "TENANT",
        primary_campus_id: "camp-1",
        primary_department_id: "dept-1",
        scoped_campus_ids: [],
        scoped_department_ids: [],
        permission_version: 1,
      },
    });
    const mMaker = renderWithAuth(<InventoryPage />, makerMgrAuth);
    expect(await screen.findByText(/Awaiting Peer Review/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Approve$/i })).toBeDisabled();
    mMaker.unmount();

    // 2. Peer inventory manager with labops.inventory.adjust approves cleanly with Idempotency-Key
    const decideSpy = vi.spyOn(labopsApi, "decideStockAdjustment").mockResolvedValue({
      ...SAMPLE_ADJUSTMENT,
      status: "APPROVED",
      stock_transaction_id: "tx-adj-1",
    });

    renderWithAuth(<InventoryPage />, buildAuth());
    fireEvent.click(await screen.findByRole("button", { name: /^Approve$/i }));
    fireEvent.change(await screen.findByLabelText(/Manager Review Remarks/i), {
      target: { value: "Verified broken bottle log" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Confirm Approval & Post Ledger/i })
    );

    await waitFor(() => {
      expect(decideSpy).toHaveBeenCalledWith(
        "adj-1",
        {
          decision: "APPROVED",
          review_note: "Verified broken bottle log",
        },
        { idempotencyKey: expect.any(String) }
      );
    });
  });

  it("manages suppliers & purchase records with paise integer conversion, invoice validation, and signed bill download", async () => {
    mockNavState.pathname = "/labops/suppliers";
    vi.spyOn(labopsApi, "listSuppliers").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_SUPPLIER],
    });
    vi.spyOn(labopsApi, "listConsumables").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_CONSUMABLE],
    });
    vi.spyOn(labopsApi, "listAssets").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_ASSET],
    });
    vi.spyOn(labopsApi, "listInventoryLocations").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_LOCATION],
    });
    vi.spyOn(labopsApi, "listPurchaseRecords").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_PURCHASE],
    });

    const dlSpy = vi.spyOn(labopsApi, "getPurchaseInvoiceDownloadUrl").mockResolvedValue({
      purchase_id: "po-1",
      file_record_id: "file-inv-1",
      original_filename: "merck-inv-099.pdf",
      mime_type: "application/pdf",
      size_bytes: 1200,
      download_url: "https://s3.test.local/merck-inv-099.pdf",
      expires_in: 120,
    });
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);

    const upFile: FileRecordItem = {
      id: "file-new-pdf",
      tenant_id: "tenant-1",
      module: "labops",
      original_filename: "po-new.pdf",
      s3_key: "labops/po-new.pdf",
      mime_type: "application/pdf",
      size_bytes: 1024,
      sha256_checksum: "a".repeat(64),
      upload_status: "AVAILABLE",
      scan_status: "CLEAN",
      uploaded_by_membership_id: "mem-invmgr",
      created_at: "2026-12-03T12:00:00Z",
    };
    const uploadSpy = vi
      .spyOn(labopsApi, "uploadPurchaseInvoice")
      .mockResolvedValue(upFile);
    const createPoSpy = vi.spyOn(labopsApi, "createPurchaseRecord").mockResolvedValue({
      ...SAMPLE_PURCHASE,
      id: "po-2",
      invoice_file_id: "file-new-pdf",
    });
    const delSupSpy = vi.spyOn(labopsApi, "deleteSupplier").mockResolvedValue(undefined);

    const mSup = renderWithAuth(<SuppliersPage />);
    expect(await screen.findByText("INV-2026-099")).toBeInTheDocument();
    expect(screen.getByText(/Received @ CHEM-S1/i)).toBeInTheDocument();

    // Download existing private bill
    fireEvent.click(screen.getByRole("button", { name: /merck-inv-099\.pdf/i }));
    await waitFor(() => {
      expect(dlSpy).toHaveBeenCalledWith("po-1");
      expect(openSpy).toHaveBeenCalledWith(
        "https://s3.test.local/merck-inv-099.pdf",
        "_blank",
        "noopener,noreferrer"
      );
    });

    // Open Record Purchase modal -> test extension guard then valid PDF + INR->paise
    fireEvent.click(screen.getByRole("button", { name: /Record Purchase/i }));
    const billInput = await screen.findByLabelText(/Attach Supplier Bill PDF/i);

    const badFile = new File(["echo bad"], "script.exe", {
      type: "application/octet-stream",
    });
    fireEvent.change(billInput, { target: { files: [badFile] } });
    expect(
      await screen.findByText(/Unsupported or dangerous file type '\.exe'/i)
    ).toBeInTheDocument();

    const goodPdf = new File(["%PDF-1.7"], "po-new.pdf", {
      type: "application/pdf",
    });
    fireEvent.change(billInput, { target: { files: [goodPdf] } });
    await waitFor(() => {
      expect(uploadSpy).toHaveBeenCalledWith({ file: goodPdf });
      expect(screen.getByText(/Verified & ready: po-new\.pdf/i)).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText(/Quantity/i), {
      target: { value: "8.000" },
    });
    fireEvent.change(screen.getByLabelText(/Total Cost \(INR\)/i), {
      target: { value: "1250.50" },
    });
    fireEvent.change(screen.getByLabelText(/Atomic Stock Receipt Store/i), {
      target: { value: "loc-1" },
    });
    fireEvent.change(screen.getByLabelText(/Invoice \/ PO Reference/i), {
      target: { value: "PO-2026-888" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save Purchase Record/i }));

    await waitFor(() => {
      expect(createPoSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          supplier_id: "sup-1",
          consumable_id: "cons-1",
          location_id: "loc-1",
          quantity: "8.000",
          total_cost_paise: 125050,
          invoice_file_id: "file-new-pdf",
          invoice_reference: "PO-2026-888",
        }),
        { idempotencyKey: expect.any(String) }
      );
    });

    // Switch to Suppliers Directory & verify GSTIN + Delete ConfirmDialog
    fireEvent.click(screen.getByRole("tab", { name: /Suppliers Directory/i }));
    expect(await screen.findByText("27AAACM1234F1Z5")).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: /Delete supplier Merck Life Science India/i })
    );
    fireEvent.click(await screen.findByRole("button", { name: /^Delete Supplier$/i }));
    await waitFor(() => {
      expect(delSupSpy).toHaveBeenCalledWith("sup-1");
    });
    mSup.unmount();

    // Subscription write restriction hides Record Purchase & Add Supplier buttons
    renderWithAuth(
      <SuppliersPage />,
      buildAuth({
        subscription: {
          status: "EXPIRED",
          is_write_restricted: true,
          grace_period_days: 0,
          expires_at: "2026-11-01T00:00:00Z",
          grace_ends_at: "2026-11-01T00:00:00Z",
        },
      })
    );
    expect(
      await screen.findByText(/Subscription write restriction is active/i)
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Record Purchase/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Add Supplier/i })).toBeNull();
  });

  it("gates catalog management to TENANT scope while allowing scoped adjusters & technicians", async () => {
    vi.spyOn(labopsApi, "listInventoryCategories").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_CATEGORY],
    });
    vi.spyOn(labopsApi, "listInventoryLocations").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_LOCATION],
    });
    vi.spyOn(labopsApi, "listConsumables").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_CONSUMABLE],
    });
    vi.spyOn(labopsApi, "listInventoryBalances").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_BALANCE],
    });
    vi.spyOn(labopsApi, "listStockTransactions").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    vi.spyOn(labopsApi, "listStockAdjustments").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_ADJUSTMENT],
    });

    // DEPARTMENT-scoped lab_manager with labops.inventory.adjust:
    // hides Register Consumable / Edit Consumable / Add Category, keeps Add Location & Approve
    const deptMgrAuth = buildAuth({
      roles: ["lab_manager"],
      membership: {
        id: "mem-mgr-d1",
        scope_level: "DEPARTMENT",
        primary_campus_id: "camp-1",
        primary_department_id: "dept-1",
        scoped_campus_ids: [],
        scoped_department_ids: ["dept-1"],
        permission_version: 1,
      },
      permissions: [
        "labops.inventory.view",
        "labops.inventory.transact",
        "labops.inventory.adjust",
      ],
    });
    mockNavState.searchParams = new URLSearchParams("tab=consumables");
    const mDept = renderWithAuth(<InventoryPage />, deptMgrAuth);
    expect(await screen.findByText("RG-ACET-99")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Register Consumable/i })).toBeNull();
    expect(
      screen.queryByRole("button", { name: /Edit consumable RG-ACET-99/i })
    ).toBeNull();
    expect(
      screen.getByRole("button", { name: /Request Adjustment/i })
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Categories/i }));
    expect(await screen.findByText("Analytical Reagents")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Add Category/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Edit category REAG/i })).toBeNull();

    fireEvent.click(screen.getByRole("tab", { name: /Storage Locations/i }));
    expect(await screen.findByText("CHEM-S1")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Add Location/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Adjustments/i }));
    expect(await screen.findByRole("button", { name: /^Approve$/i })).toBeInTheDocument();
    mDept.unmount();

    // Inventory adjust-only user without .transact can still submit adjustment requests
    const adjustOnlyAuth = buildAuth({
      permissions: ["labops.inventory.view", "labops.inventory.adjust"],
    });
    mockNavState.searchParams = new URLSearchParams("tab=consumables");
    const adjOnlyRender = renderWithAuth(<InventoryPage />, adjustOnlyAuth);
    expect(
      await screen.findByRole("button", { name: /Request Adjustment/i })
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Record Stock Movement/i })).toBeNull();
    adjOnlyRender.unmount();

    // Verify Idempotency-Key forwarding, retry reuse, and field-change rotation on M45-F02 / M45-F03 forms
    const adjSpy = vi
      .spyOn(labopsApi, "requestStockAdjustment")
      .mockRejectedValueOnce(new Error("Temporary network timeout"))
      .mockResolvedValue({
        ...SAMPLE_ADJUSTMENT,
        id: "adj-new",
      });

    mockNavState.searchParams = new URLSearchParams("tab=adjustments");
    const mAdjIdem = renderWithAuth(<InventoryPage />, buildAuth());
    fireEvent.click(await screen.findByRole("button", { name: /Request Adjustment/i }));
    await screen.findByRole("option", { name: /RG-ACET-99/i });
    fireEvent.change(await screen.findByLabelText(/Signed Variance Quantity/i), {
      target: { value: "-2.000" },
    });
    fireEvent.change(screen.getByLabelText(/Mandatory Justification/i), {
      target: { value: "Cracked flask verified" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Submit Adjustment Request/i }));
    expect(await screen.findByText(/Temporary network timeout/i)).toBeInTheDocument();

    // Retry without changing inputs preserves the same Idempotency-Key
    fireEvent.click(screen.getByRole("button", { name: /Submit Adjustment Request/i }));
    await waitFor(() => expect(adjSpy).toHaveBeenCalledTimes(2));
    const firstAdjKey = adjSpy.mock.calls[0]?.[1]?.idempotencyKey;
    const secondAdjKey = adjSpy.mock.calls[1]?.[1]?.idempotencyKey;
    expect(firstAdjKey).toEqual(expect.any(String));
    expect(secondAdjKey).toBe(firstAdjKey);
    mAdjIdem.unmount();
  });

  it("gates inactive tab/dialog queries on inventory & suppliers pages and rejects >2 decimal INR", async () => {
    vi.spyOn(labopsApi, "listInventoryCategories").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_CATEGORY],
    });
    const locSpy = vi.spyOn(labopsApi, "listInventoryLocations").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_LOCATION],
    });
    const consSpy = vi.spyOn(labopsApi, "listConsumables").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_CONSUMABLE],
    });
    const balSpy = vi.spyOn(labopsApi, "listInventoryBalances").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_BALANCE],
    });
    const txSpy = vi.spyOn(labopsApi, "listStockTransactions").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_TX],
    });
    vi.spyOn(labopsApi, "listStockAdjustments").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_ADJUSTMENT],
    });

    const invView = renderWithAuth(<InventoryPage />);
    expect(await screen.findByText("RG-ACET-99")).toBeInTheDocument();
    expect(consSpy).toHaveBeenCalled();
    expect(balSpy).not.toHaveBeenCalled();
    expect(txSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("tab", { name: /Store Balances/i }));
    await waitFor(() => expect(balSpy).toHaveBeenCalled());
    expect(txSpy).not.toHaveBeenCalled();
    invView.unmount();

    mockNavState.pathname = "/labops/suppliers";
    mockNavState.searchParams = new URLSearchParams();
    consSpy.mockClear();
    locSpy.mockClear();
    const supSpy = vi.spyOn(labopsApi, "listSuppliers").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_SUPPLIER],
    });
    const poListSpy = vi.spyOn(labopsApi, "listPurchaseRecords").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_PURCHASE],
    });
    const assetSpy = vi.spyOn(labopsApi, "listAssets").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_ASSET],
    });
    const createPoSpy = vi.spyOn(labopsApi, "createPurchaseRecord");

    const supView = renderWithAuth(<SuppliersPage />);
    expect(await screen.findByText("INV-2026-099")).toBeInTheDocument();
    expect(poListSpy).toHaveBeenCalled();
    expect(consSpy).not.toHaveBeenCalled();
    expect(assetSpy).not.toHaveBeenCalled();
    expect(locSpy).not.toHaveBeenCalled();
    // Only the paginated allSuppliers dropdown fetch (page_size 100) runs initially; directory page waits for Suppliers tab
    expect(supSpy).toHaveBeenCalledTimes(1);

    // Strictly validate INR currency input to <= 2 decimal places
    expect(labopsApi.rupeesInputToPaise("19.99")).toBe(1999);
    expect(labopsApi.rupeesInputToPaise("12.5")).toBe(1250);
    expect(labopsApi.rupeesInputToPaise(".50")).toBe(50);
    expect(labopsApi.rupeesInputToPaise("")).toBe(0);
    expect(() => labopsApi.rupeesInputToPaise("12.345")).toThrow(
      /cannot exceed 2 decimal places/i
    );
    expect(() => labopsApi.rupeesInputToPaise("-5")).toThrow(/non-negative/i);
    expect(() => labopsApi.rupeesInputToPaise("1e5")).toThrow(/valid decimal/i);

    fireEvent.click(screen.getByRole("button", { name: /Record Purchase/i }));
    await waitFor(() => expect(consSpy).toHaveBeenCalled());
    await waitFor(() => expect(locSpy).toHaveBeenCalled());
    expect(
      await screen.findByRole("option", { name: /RG-ACET-99/i })
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/^Supplier$/i), {
      target: { value: "sup-1" },
    });
    fireEvent.change(screen.getByLabelText(/Consumable Item/i), {
      target: { value: "cons-1" },
    });
    fireEvent.change(screen.getByLabelText(/^Quantity$/i), {
      target: { value: "2.000" },
    });
    fireEvent.change(screen.getByLabelText(/Total Cost \(INR\)/i), {
      target: { value: "12.345" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save Purchase Record/i }));
    expect(
      await screen.findByText(/cannot exceed 2 decimal places/i)
    ).toBeInTheDocument();
    expect(createPoSpy).not.toHaveBeenCalled();
    supView.unmount();
  });

  it("supports sequential partial PO receipts on SuppliersPage without stale remaining quantity and auto-injects Idempotency-Key", async () => {
    mockNavState.pathname = "/labops/suppliers";
    mockNavState.searchParams = new URLSearchParams();
    const unreceivedPo: PurchaseRecordItem = {
      ...SAMPLE_PURCHASE,
      id: "po-partial",
      invoice_reference: "INV-PARTIAL-01",
      quantity: "10.000",
      received_quantity: "0.000",
      remaining_quantity: "10.000",
      receipt_status: "UNRECEIVED",
      linked_receipt_count: 0,
      is_stock_received: false,
    };
    const partialPo: PurchaseRecordItem = {
      ...unreceivedPo,
      received_quantity: "4.000",
      remaining_quantity: "6.000",
      receipt_status: "PARTIALLY_RECEIVED",
      linked_receipt_count: 1,
    };
    let currentPo: PurchaseRecordItem = unreceivedPo;

    vi.spyOn(labopsApi, "listSuppliers").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_SUPPLIER],
    });
    vi.spyOn(labopsApi, "listPurchaseRecords").mockImplementation(async () => ({
      count: 1,
      next: null,
      previous: null,
      results: [currentPo],
    }));
    vi.spyOn(labopsApi, "listConsumables").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_CONSUMABLE],
    });
    vi.spyOn(labopsApi, "listInventoryLocations").mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [SAMPLE_LOCATION],
    });
    vi.spyOn(labopsApi, "listAssets").mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
    const fetchMock = vi.fn<typeof fetch>(async () => {
      currentPo = partialPo;
      return new Response(JSON.stringify(SAMPLE_TX), {
        status: 201,
        headers: { "Content-Type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    document.cookie = "csrftoken=csrf_tok_m45; path=/";

    const view = renderWithAuth(<SuppliersPage />);
    expect(await screen.findByText("INV-PARTIAL-01")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Receive Stock$/i }));
    await waitFor(() =>
      expect(screen.getByLabelText(/Link to Open Purchase Record/i)).toBeInTheDocument()
    );
    const qtyInput1 = screen.getByLabelText(/^Quantity \(/i) as HTMLInputElement;
    expect(qtyInput1.value).toBe("10.000");

    fireEvent.change(qtyInput1, { target: { value: "4.000" } });
    fireEvent.click(screen.getByRole("button", { name: /Commit Transaction/i }));

    expect(await screen.findByText(/Partial \(4\.000\/10\.000\)/i)).toBeInTheDocument();
    const recvBtn = screen.getByRole("button", { name: /Receive Remaining/i });
    fireEvent.click(recvBtn);
    await waitFor(() =>
      expect(screen.getByLabelText(/Link to Open Purchase Record/i)).toBeInTheDocument()
    );
    const qtyInput2 = screen.getByLabelText(/^Quantity \(/i) as HTMLInputElement;
    expect(qtyInput2.value).toBe("6.000");
    view.unmount();

    // Direct API helper calls without options still inject non-empty Idempotency-Key
    fetchMock.mockClear();
    await labopsApi.createStockTransaction({
      consumable_id: "cons-1",
      location_id: "loc-1",
      transaction_type: "RECEIPT",
      delta_quantity: "6.000",
      purchase_record_id: "po-partial",
    });
    const headers = (fetchMock.mock.calls[0]?.[1] as RequestInit).headers as Headers;
    expect(headers.get("Idempotency-Key")).toBeTruthy();
  });
});
