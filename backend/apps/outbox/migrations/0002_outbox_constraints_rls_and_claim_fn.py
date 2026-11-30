"""Outbox tenant FK, FORCE RLS, immutability triggers & claim_outbox_batch()."""

from __future__ import annotations

from django.db import migrations

from apps.core.sql_migrations import (
    composite_fk_runsql,
    immutable_audit_trigger_runsql,
    tenant_fk_runsql,
)

_OUTBOX_EVENTS_RLS_SQL = """
REVOKE DELETE ON outbox_events FROM labops_app;
GRANT SELECT, INSERT, UPDATE ON outbox_events TO labops_platform_admin;
ALTER TABLE outbox_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE outbox_events FORCE ROW LEVEL SECURITY;
CREATE POLICY app_role_base_select_outbox ON outbox_events
    AS PERMISSIVE FOR SELECT TO labops_app USING (true);
CREATE POLICY app_role_base_insert_outbox ON outbox_events
    AS PERMISSIVE FOR INSERT TO labops_app WITH CHECK (true);
CREATE POLICY app_role_base_update_outbox ON outbox_events
    AS PERMISSIVE FOR UPDATE TO labops_app USING (true) WITH CHECK (true);
CREATE POLICY tenant_isolation_policy ON outbox_events
    AS RESTRICTIVE FOR ALL TO labops_app
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    )
    WITH CHECK (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );
CREATE POLICY platform_admin_outbox_access ON outbox_events
    AS PERMISSIVE FOR ALL TO labops_platform_admin
    USING (true) WITH CHECK (true);
CREATE POLICY migrator_outbox_claim_access ON outbox_events
    AS PERMISSIVE FOR ALL TO labops_migrator
    USING (true) WITH CHECK (true);
""".strip()

_OUTBOX_EVENTS_RLS_REVERSE_SQL = """
DROP POLICY IF EXISTS migrator_outbox_claim_access ON outbox_events;
DROP POLICY IF EXISTS platform_admin_outbox_access ON outbox_events;
DROP POLICY IF EXISTS tenant_isolation_policy ON outbox_events;
DROP POLICY IF EXISTS app_role_base_update_outbox ON outbox_events;
DROP POLICY IF EXISTS app_role_base_insert_outbox ON outbox_events;
DROP POLICY IF EXISTS app_role_base_select_outbox ON outbox_events;
ALTER TABLE outbox_events NO FORCE ROW LEVEL SECURITY;
ALTER TABLE outbox_events DISABLE ROW LEVEL SECURITY;
REVOKE SELECT, INSERT, UPDATE ON outbox_events FROM labops_platform_admin;
GRANT DELETE ON outbox_events TO labops_app;
""".strip()

_OUTBOX_CONSUMERS_EXTRA_FK_SQL = """
ALTER TABLE outbox_processed_consumers
    ADD CONSTRAINT fk_outbox_consumers_tenant
    FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE CASCADE;

CREATE OR REPLACE FUNCTION guard_outbox_consumer_tenant_match()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
DECLARE
    v_event_tenant UUID;
BEGIN
    SELECT tenant_id INTO v_event_tenant
    FROM outbox_events
    WHERE id = NEW.outbox_event_id;

    IF v_event_tenant IS DISTINCT FROM NEW.tenant_id THEN
        RAISE EXCEPTION
            'outbox_processed_consumers.tenant_id mismatch with outbox_events'
            USING ERRCODE = 'foreign_key_violation';
    END IF;
    RETURN NEW;
END;
$$;

ALTER FUNCTION guard_outbox_consumer_tenant_match() OWNER TO labops_migrator;

CREATE TRIGGER trg_outbox_consumers_tenant_match
    BEFORE INSERT ON outbox_processed_consumers
    FOR EACH ROW EXECUTE FUNCTION guard_outbox_consumer_tenant_match();
""".strip()

_OUTBOX_CONSUMERS_EXTRA_FK_REVERSE_SQL = """
DROP TRIGGER IF EXISTS trg_outbox_consumers_tenant_match
    ON outbox_processed_consumers;
DROP FUNCTION IF EXISTS guard_outbox_consumer_tenant_match();
ALTER TABLE outbox_processed_consumers
    DROP CONSTRAINT IF EXISTS fk_outbox_consumers_tenant;
""".strip()

_OUTBOX_CONSUMERS_RLS_SQL = """
REVOKE UPDATE, DELETE ON outbox_processed_consumers FROM labops_app;
GRANT SELECT, INSERT ON outbox_processed_consumers TO labops_platform_admin;
ALTER TABLE outbox_processed_consumers ENABLE ROW LEVEL SECURITY;
ALTER TABLE outbox_processed_consumers FORCE ROW LEVEL SECURITY;
CREATE POLICY app_role_base_select_outbox_consumers ON outbox_processed_consumers
    AS PERMISSIVE FOR SELECT TO labops_app USING (true);
CREATE POLICY app_role_base_insert_outbox_consumers ON outbox_processed_consumers
    AS PERMISSIVE FOR INSERT TO labops_app WITH CHECK (true);
CREATE POLICY tenant_isolation_policy ON outbox_processed_consumers
    AS RESTRICTIVE FOR ALL TO labops_app
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    )
    WITH CHECK (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );
CREATE POLICY platform_admin_outbox_consumers_access ON outbox_processed_consumers
    AS PERMISSIVE FOR ALL TO labops_platform_admin
    USING (true) WITH CHECK (true);
CREATE POLICY migrator_outbox_consumers_select ON outbox_processed_consumers
    AS PERMISSIVE FOR SELECT TO labops_migrator USING (true);
""".strip()

_OUTBOX_CONSUMERS_RLS_REVERSE_SQL = """
DROP POLICY IF EXISTS migrator_outbox_consumers_select ON outbox_processed_consumers;
DROP POLICY IF EXISTS platform_admin_outbox_consumers_access
    ON outbox_processed_consumers;
DROP POLICY IF EXISTS tenant_isolation_policy ON outbox_processed_consumers;
DROP POLICY IF EXISTS app_role_base_insert_outbox_consumers
    ON outbox_processed_consumers;
DROP POLICY IF EXISTS app_role_base_select_outbox_consumers
    ON outbox_processed_consumers;
ALTER TABLE outbox_processed_consumers NO FORCE ROW LEVEL SECURITY;
ALTER TABLE outbox_processed_consumers DISABLE ROW LEVEL SECURITY;
REVOKE SELECT, INSERT ON outbox_processed_consumers FROM labops_platform_admin;
GRANT UPDATE, DELETE ON outbox_processed_consumers TO labops_app;
""".strip()

_OUTBOX_IMMUTABLE_TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION guard_outbox_event_immutability()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'outbox_events history is immutable; DELETE is prohibited'
            USING ERRCODE = 'restrict_violation';
    END IF;
    IF OLD.processing_status = 'PROCESSED' THEN
        RAISE EXCEPTION 'Processed outbox_events rows are immutable'
            USING ERRCODE = 'restrict_violation';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.event_type IS DISTINCT FROM OLD.event_type
       OR NEW.aggregate_type IS DISTINCT FROM OLD.aggregate_type
       OR NEW.aggregate_id IS DISTINCT FROM OLD.aggregate_id
       OR NEW.payload IS DISTINCT FROM OLD.payload
       OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Outbox event core identity/payload fields are immutable'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

ALTER FUNCTION guard_outbox_event_immutability() OWNER TO labops_migrator;

CREATE TRIGGER trg_outbox_events_immutable
    BEFORE UPDATE OR DELETE ON outbox_events
    FOR EACH ROW EXECUTE FUNCTION guard_outbox_event_immutability();
""".strip()

_OUTBOX_IMMUTABLE_TRIGGER_REVERSE_SQL = """
DROP TRIGGER IF EXISTS trg_outbox_events_immutable ON outbox_events;
DROP FUNCTION IF EXISTS guard_outbox_event_immutability();
""".strip()

_CLAIM_OUTBOX_BATCH_SQL = """
CREATE OR REPLACE FUNCTION claim_outbox_batch(p_limit INTEGER DEFAULT 25)
RETURNS TABLE (
    id UUID,
    tenant_id UUID,
    event_type VARCHAR,
    aggregate_type VARCHAR,
    aggregate_id UUID,
    payload JSONB,
    idempotency_key VARCHAR,
    processing_status VARCHAR,
    retry_count INTEGER,
    next_retry_at TIMESTAMPTZ,
    last_error TEXT,
    created_at TIMESTAMPTZ,
    processed_at TIMESTAMPTZ
)
LANGUAGE plpgsql
VOLATILE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
#variable_conflict use_column
DECLARE
    v_limit INTEGER := GREATEST(1, LEAST(COALESCE(p_limit, 25), 100));
BEGIN
    -- Escalate poison-pill expired leases that already exhausted retry ceiling.
    UPDATE outbox_events AS u
    SET
        processing_status = 'DEAD_LETTER',
        retry_count = u.retry_count + 1,
        last_error = COALESCE(
            NULLIF(u.last_error, ''),
            'Worker lease expired repeatedly before completion'
        )
    WHERE u.processing_status = 'PROCESSING'
      AND u.next_retry_at <= clock_timestamp()
      AND u.retry_count >= 5;

    RETURN QUERY
    WITH eligible AS (
        SELECT e.id
        FROM outbox_events e
        WHERE (
            e.processing_status IN ('PENDING', 'FAILED')
            OR (
                e.processing_status = 'PROCESSING'
                AND e.next_retry_at <= clock_timestamp()
                AND e.retry_count < 5
            )
        )
        AND e.next_retry_at <= clock_timestamp()
        ORDER BY e.next_retry_at ASC, e.created_at ASC
        LIMIT v_limit
        FOR UPDATE OF e SKIP LOCKED
    )
    UPDATE outbox_events o
    SET
        processing_status = 'PROCESSING',
        retry_count = CASE
            WHEN o.processing_status = 'PROCESSING' THEN o.retry_count + 1
            ELSE o.retry_count
        END,
        last_error = CASE
            WHEN o.processing_status = 'PROCESSING' AND o.last_error = ''
                THEN 'Reclaimed timed-out PROCESSING lease'
            ELSE o.last_error
        END,
        next_retry_at = clock_timestamp() + INTERVAL '5 minutes'
    FROM eligible
    WHERE o.id = eligible.id
    RETURNING
        o.id,
        o.tenant_id,
        o.event_type,
        o.aggregate_type,
        o.aggregate_id,
        o.payload,
        o.idempotency_key,
        o.processing_status,
        o.retry_count,
        o.next_retry_at,
        o.last_error,
        o.created_at,
        o.processed_at;
END;
$$;

ALTER FUNCTION claim_outbox_batch(INTEGER) OWNER TO labops_migrator;
REVOKE ALL ON FUNCTION claim_outbox_batch(INTEGER) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION claim_outbox_batch(INTEGER) FROM labops_app;
GRANT EXECUTE ON FUNCTION claim_outbox_batch(INTEGER) TO labops_platform_admin;
""".strip()

_CLAIM_OUTBOX_BATCH_REVERSE_SQL = """
DROP FUNCTION IF EXISTS claim_outbox_batch(INTEGER);
""".strip()


class Migration(migrations.Migration):
    dependencies = [
        ("outbox", "0001_initial"),
        ("audit", "0002_audit_constraints_rls_and_triggers"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
    ]

    operations = [
        tenant_fk_runsql("outbox_events", "fk_outbox_events_tenant"),
        migrations.RunSQL(
            sql=_OUTBOX_EVENTS_RLS_SQL,
            reverse_sql=_OUTBOX_EVENTS_RLS_REVERSE_SQL,
        ),
        migrations.RunSQL(
            sql=_OUTBOX_IMMUTABLE_TRIGGER_SQL,
            reverse_sql=_OUTBOX_IMMUTABLE_TRIGGER_REVERSE_SQL,
        ),
        migrations.RunSQL(
            sql=_OUTBOX_CONSUMERS_EXTRA_FK_SQL,
            reverse_sql=_OUTBOX_CONSUMERS_EXTRA_FK_REVERSE_SQL,
        ),
        composite_fk_runsql(
            table_name="outbox_processed_consumers",
            constraint_name="fk_outbox_consumers_event_tenant",
            columns=("tenant_id", "outbox_event_id"),
            ref_table="outbox_events",
            ref_columns=("tenant_id", "id"),
            on_delete="CASCADE",
        ),
        migrations.RunSQL(
            sql=_OUTBOX_CONSUMERS_RLS_SQL,
            reverse_sql=_OUTBOX_CONSUMERS_RLS_REVERSE_SQL,
        ),
        immutable_audit_trigger_runsql(
            "outbox_processed_consumers",
            trigger_name="trg_outbox_processed_consumers_immutable",
        ),
        migrations.RunSQL(
            sql=_CLAIM_OUTBOX_BATCH_SQL,
            reverse_sql=_CLAIM_OUTBOX_BATCH_REVERSE_SQL,
        ),
    ]
