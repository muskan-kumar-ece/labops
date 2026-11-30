"""Billing FKs, invoice immutability trigger, Tier-2 FORCE RLS & grants."""

from __future__ import annotations

from django.db import migrations

from apps.core.sql_migrations import (
    composite_fk_runsql,
    tenant_fk_runsql,
    tier3_rls_runsql,
)

_INVOICES_EXTRA_SQL = """
REVOKE INSERT, UPDATE, DELETE ON billing_invoices FROM labops_app;
GRANT SELECT ON billing_invoices TO labops_app;
GRANT SELECT, INSERT, UPDATE ON billing_invoices TO labops_platform_admin;
CREATE POLICY platform_admin_invoices_access ON billing_invoices
    AS PERMISSIVE FOR ALL TO labops_platform_admin
    USING (true) WITH CHECK (true);

CREATE SEQUENCE IF NOT EXISTS seq_billing_invoice_number
    AS BIGINT START WITH 1 INCREMENT BY 1;
ALTER SEQUENCE seq_billing_invoice_number OWNER TO labops_migrator;
GRANT USAGE, SELECT ON SEQUENCE seq_billing_invoice_number TO labops_platform_admin;

CREATE OR REPLACE FUNCTION guard_billing_invoice_immutability()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'billing_invoices records are immutable; DELETE prohibited'
            USING ERRCODE = 'restrict_violation';
    END IF;

    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.subscription_id IS DISTINCT FROM OLD.subscription_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'billing_invoices identity fields and created_at are immutable'
            USING ERRCODE = 'restrict_violation';
    END IF;

    IF OLD.pdf_file_id IS NOT NULL
       AND NEW.pdf_file_id IS DISTINCT FROM OLD.pdf_file_id THEN
        RAISE EXCEPTION 'billing_invoices existing pdf_file_id cannot be overwritten'
            USING ERRCODE = 'restrict_violation';
    END IF;

    IF OLD.status = 'DRAFT' THEN
        IF NEW.status NOT IN ('DRAFT', 'ISSUED', 'VOID') THEN
            RAISE EXCEPTION
                'Invalid invoice status transition from DRAFT to %', NEW.status
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN NEW;
    END IF;

    IF OLD.status = 'ISSUED' THEN
        IF NEW.status NOT IN ('ISSUED', 'PAID', 'VOID') THEN
            RAISE EXCEPTION
                'Issued invoice cannot transition from ISSUED to %', NEW.status
                USING ERRCODE = 'restrict_violation';
        END IF;
    ELSIF OLD.status IN ('PAID', 'VOID') THEN
        IF NEW.status IS DISTINCT FROM OLD.status THEN
            RAISE EXCEPTION
                'Terminal invoice status % cannot transition to %',
                OLD.status, NEW.status
                USING ERRCODE = 'restrict_violation';
        END IF;
        IF NEW.pdf_file_id IS DISTINCT FROM OLD.pdf_file_id THEN
            RAISE EXCEPTION 'Terminal invoice % cannot alter pdf_file_id', OLD.status
                USING ERRCODE = 'restrict_violation';
        END IF;
    END IF;

    IF OLD.status IN ('ISSUED', 'PAID', 'VOID') THEN
        IF NEW.invoice_number IS DISTINCT FROM OLD.invoice_number
           OR NEW.sac_code IS DISTINCT FROM OLD.sac_code
           OR NEW.institution_gstin IS DISTINCT FROM OLD.institution_gstin
           OR NEW.tax_inclusive IS DISTINCT FROM OLD.tax_inclusive
           OR NEW.gst_rate_bps IS DISTINCT FROM OLD.gst_rate_bps
           OR NEW.subtotal_paise IS DISTINCT FROM OLD.subtotal_paise
           OR NEW.cgst_paise IS DISTINCT FROM OLD.cgst_paise
           OR NEW.sgst_paise IS DISTINCT FROM OLD.sgst_paise
           OR NEW.igst_paise IS DISTINCT FROM OLD.igst_paise
           OR NEW.total_paise IS DISTINCT FROM OLD.total_paise
           OR NEW.issued_at IS DISTINCT FROM OLD.issued_at
           OR NEW.due_date IS DISTINCT FROM OLD.due_date THEN
            RAISE EXCEPTION 'Issued/Paid/Void invoice financial terms are immutable'
                USING ERRCODE = 'restrict_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

ALTER FUNCTION guard_billing_invoice_immutability() OWNER TO labops_migrator;

CREATE TRIGGER trg_billing_invoice_immutable
    BEFORE UPDATE OR DELETE ON billing_invoices
    FOR EACH ROW EXECUTE FUNCTION guard_billing_invoice_immutability();
""".strip()

_INVOICES_EXTRA_REVERSE_SQL = """
DROP TRIGGER IF EXISTS trg_billing_invoice_immutable ON billing_invoices;
DROP FUNCTION IF EXISTS guard_billing_invoice_immutability();
DROP SEQUENCE IF EXISTS seq_billing_invoice_number;
DROP POLICY IF EXISTS platform_admin_invoices_access ON billing_invoices;
REVOKE SELECT, INSERT, UPDATE ON billing_invoices FROM labops_platform_admin;
GRANT INSERT, UPDATE, DELETE ON billing_invoices TO labops_app;
""".strip()

_PAYMENTS_RLS_SQL = """
ALTER TABLE payment_transactions
    ADD CONSTRAINT fk_payments_verified_by
    FOREIGN KEY (verified_by_user_id) REFERENCES users (id) ON DELETE SET NULL;
REVOKE UPDATE, DELETE ON payment_transactions FROM labops_app;
GRANT SELECT, INSERT ON payment_transactions TO labops_app;
GRANT SELECT, INSERT, UPDATE ON payment_transactions TO labops_platform_admin;
ALTER TABLE payment_transactions ENABLE ROW LEVEL SECURITY;
ALTER TABLE payment_transactions FORCE ROW LEVEL SECURITY;
CREATE POLICY app_role_base_select_payments ON payment_transactions
    AS PERMISSIVE FOR SELECT TO labops_app USING (true);
CREATE POLICY app_role_base_insert_payments ON payment_transactions
    AS PERMISSIVE FOR INSERT TO labops_app
    WITH CHECK (
        verification_status = 'PENDING_VERIFICATION'
        AND verified_by_user_id IS NULL
    );
CREATE POLICY tenant_isolation_policy ON payment_transactions
    AS RESTRICTIVE FOR ALL TO labops_app
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    )
    WITH CHECK (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );
CREATE POLICY platform_admin_payments_access ON payment_transactions
    AS PERMISSIVE FOR ALL TO labops_platform_admin
    USING (true) WITH CHECK (true);
""".strip()

_PAYMENTS_RLS_REVERSE_SQL = """
DROP POLICY IF EXISTS platform_admin_payments_access ON payment_transactions;
DROP POLICY IF EXISTS tenant_isolation_policy ON payment_transactions;
DROP POLICY IF EXISTS app_role_base_insert_payments ON payment_transactions;
DROP POLICY IF EXISTS app_role_base_select_payments ON payment_transactions;
ALTER TABLE payment_transactions NO FORCE ROW LEVEL SECURITY;
ALTER TABLE payment_transactions DISABLE ROW LEVEL SECURITY;
REVOKE SELECT, INSERT, UPDATE ON payment_transactions FROM labops_platform_admin;
GRANT UPDATE, DELETE ON payment_transactions TO labops_app;
ALTER TABLE payment_transactions DROP CONSTRAINT IF EXISTS fk_payments_verified_by;
""".strip()

_WEBHOOK_GRANTS_SQL = """
ALTER TABLE webhook_events
    ADD CONSTRAINT fk_webhook_events_tenant
    FOREIGN KEY (tenant_id) REFERENCES tenants (id) ON DELETE SET NULL;
REVOKE ALL ON webhook_events FROM labops_app;
GRANT SELECT, INSERT, UPDATE ON webhook_events TO labops_platform_admin;
""".strip()

_WEBHOOK_GRANTS_REVERSE_SQL = """
REVOKE SELECT, INSERT, UPDATE ON webhook_events FROM labops_platform_admin;
GRANT ALL ON webhook_events TO labops_app;
ALTER TABLE webhook_events DROP CONSTRAINT IF EXISTS fk_webhook_events_tenant;
""".strip()

_SUPPORT_TICKETS_EXTRA_SQL = """
ALTER TABLE support_tickets
    ADD CONSTRAINT fk_support_tickets_assignee
    FOREIGN KEY (assigned_platform_user_id) REFERENCES users (id) ON DELETE SET NULL;
REVOKE DELETE ON support_tickets FROM labops_app;
GRANT SELECT, INSERT, UPDATE ON support_tickets TO labops_platform_admin;
CREATE POLICY platform_admin_support_access ON support_tickets
    AS PERMISSIVE FOR ALL TO labops_platform_admin
    USING (true) WITH CHECK (true);
""".strip()

_SUPPORT_TICKETS_EXTRA_REVERSE_SQL = """
DROP POLICY IF EXISTS platform_admin_support_access ON support_tickets;
REVOKE SELECT, INSERT, UPDATE ON support_tickets FROM labops_platform_admin;
GRANT DELETE ON support_tickets TO labops_app;
ALTER TABLE support_tickets DROP CONSTRAINT IF EXISTS fk_support_tickets_assignee;
""".strip()

_IDEMPOTENCY_RLS_SQL = """
ALTER TABLE api_idempotency_records
    ADD CONSTRAINT fk_idempotency_tenant
    FOREIGN KEY (tenant_id) REFERENCES tenants (id) ON DELETE CASCADE;
REVOKE UPDATE, DELETE ON api_idempotency_records FROM labops_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON api_idempotency_records
    TO labops_platform_admin;
ALTER TABLE api_idempotency_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE api_idempotency_records FORCE ROW LEVEL SECURITY;
CREATE POLICY app_role_base_select_idem ON api_idempotency_records
    AS PERMISSIVE FOR SELECT TO labops_app USING (true);
CREATE POLICY app_role_base_insert_idem ON api_idempotency_records
    AS PERMISSIVE FOR INSERT TO labops_app WITH CHECK (true);
CREATE POLICY tenant_isolation_policy ON api_idempotency_records
    AS RESTRICTIVE FOR ALL TO labops_app
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    )
    WITH CHECK (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );
CREATE POLICY platform_admin_idem_access ON api_idempotency_records
    AS PERMISSIVE FOR ALL TO labops_platform_admin
    USING (true) WITH CHECK (true);
""".strip()

_IDEMPOTENCY_RLS_REVERSE_SQL = """
DROP POLICY IF EXISTS platform_admin_idem_access ON api_idempotency_records;
DROP POLICY IF EXISTS tenant_isolation_policy ON api_idempotency_records;
DROP POLICY IF EXISTS app_role_base_insert_idem ON api_idempotency_records;
DROP POLICY IF EXISTS app_role_base_select_idem ON api_idempotency_records;
ALTER TABLE api_idempotency_records NO FORCE ROW LEVEL SECURITY;
ALTER TABLE api_idempotency_records DISABLE ROW LEVEL SECURITY;
REVOKE SELECT, INSERT, UPDATE, DELETE ON api_idempotency_records
    FROM labops_platform_admin;
GRANT UPDATE, DELETE ON api_idempotency_records TO labops_app;
ALTER TABLE api_idempotency_records DROP CONSTRAINT IF EXISTS fk_idempotency_tenant;
""".strip()


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0001_initial"),
        ("subscriptions", "0002_subscriptions_constraints_and_rls"),
        ("documents", "0002_file_records_constraints_and_rls"),
    ]

    operations = [
        tenant_fk_runsql("billing_invoices", "fk_billing_invoices_tenant"),
        composite_fk_runsql(
            table_name="billing_invoices",
            constraint_name="fk_billing_invoices_subscription",
            columns=("tenant_id", "subscription_id"),
            ref_table="subscriptions",
            ref_columns=("tenant_id", "id"),
            on_delete="RESTRICT",
        ),
        composite_fk_runsql(
            table_name="billing_invoices",
            constraint_name="fk_billing_invoices_pdf",
            columns=("tenant_id", "pdf_file_id"),
            ref_table="file_records",
            ref_columns=("tenant_id", "id"),
            on_delete="SET NULL (pdf_file_id)",
        ),
        tier3_rls_runsql("billing_invoices", for_actions="SELECT"),
        migrations.RunSQL(
            sql=_INVOICES_EXTRA_SQL,
            reverse_sql=_INVOICES_EXTRA_REVERSE_SQL,
        ),
        tenant_fk_runsql("payment_transactions", "fk_payments_tenant"),
        composite_fk_runsql(
            table_name="payment_transactions",
            constraint_name="fk_payments_invoice",
            columns=("tenant_id", "invoice_id"),
            ref_table="billing_invoices",
            ref_columns=("tenant_id", "id"),
            on_delete="RESTRICT",
        ),
        composite_fk_runsql(
            table_name="payment_transactions",
            constraint_name="fk_payments_proof_file",
            columns=("tenant_id", "proof_file_id"),
            ref_table="file_records",
            ref_columns=("tenant_id", "id"),
            on_delete="SET NULL (proof_file_id)",
        ),
        migrations.RunSQL(
            sql=_PAYMENTS_RLS_SQL,
            reverse_sql=_PAYMENTS_RLS_REVERSE_SQL,
        ),
        migrations.RunSQL(
            sql=_WEBHOOK_GRANTS_SQL,
            reverse_sql=_WEBHOOK_GRANTS_REVERSE_SQL,
        ),
        tenant_fk_runsql("support_tickets", "fk_support_tickets_tenant"),
        composite_fk_runsql(
            table_name="support_tickets",
            constraint_name="fk_support_tickets_membership",
            columns=("tenant_id", "submitted_by_membership_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="RESTRICT",
        ),
        tier3_rls_runsql("support_tickets", for_actions=("SELECT", "INSERT", "UPDATE")),
        migrations.RunSQL(
            sql=_SUPPORT_TICKETS_EXTRA_SQL,
            reverse_sql=_SUPPORT_TICKETS_EXTRA_REVERSE_SQL,
        ),
        migrations.RunSQL(
            sql=_IDEMPOTENCY_RLS_SQL,
            reverse_sql=_IDEMPOTENCY_RLS_REVERSE_SQL,
        ),
    ]
