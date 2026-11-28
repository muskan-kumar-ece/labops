-- LabOps PostgreSQL 16 Initialization Script (Local Dev & CI Reference)
-- Reference: MULTI_TENANCY_SPECIFICATION.md §9-10, DATABASE_CONSTRAINTS.md §8/§10/§14, GOV-035
-- Executed by DB superuser solely during PostgreSQL container/cluster initialization.
-- NEVER use these local development placeholder passwords in staging or production.

CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'labops_migrator') THEN
        CREATE ROLE labops_migrator
            WITH LOGIN PASSWORD 'local_dev_migrator_change_me'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'labops_app') THEN
        CREATE ROLE labops_app
            WITH LOGIN PASSWORD 'local_dev_app_change_me'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'labops_platform_admin') THEN
        CREATE ROLE labops_platform_admin
            WITH LOGIN PASSWORD 'local_dev_admin_change_me'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
    END IF;
END
$$;

-- Hard safety assertions verifying runtime role separation (PRC-04-01)
DO $$
DECLARE
    v_super BOOLEAN;
    v_bypass BOOLEAN;
BEGIN
    SELECT rolsuper, rolbypassrls INTO v_super, v_bypass
    FROM pg_roles
    WHERE rolname = 'labops_app';

    IF v_super IS DISTINCT FROM FALSE OR v_bypass IS DISTINCT FROM FALSE THEN
        RAISE EXCEPTION 'SECURITY_VIOLATION: labops_app must have rolsuper=false and rolbypassrls=false';
    END IF;
END
$$;

-- Grant database connectivity cleanly via dynamic identifier (PostgreSQL rejects function calls directly in GRANT ON DATABASE)
DO $$
BEGIN
    EXECUTE format(
        'GRANT CONNECT ON DATABASE %I TO labops_migrator, labops_app, labops_platform_admin',
        current_database()
    );
END
$$;
GRANT USAGE, CREATE ON SCHEMA public TO labops_migrator;
GRANT USAGE ON SCHEMA public TO labops_app, labops_platform_admin;

-- Ensure tables and sequences created later by labops_migrator grant least-privilege DML to runtime role
ALTER DEFAULT PRIVILEGES FOR ROLE labops_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO labops_app;
ALTER DEFAULT PRIVILEGES FOR ROLE labops_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO labops_app;

-- Immutable append-only table trigger function (DATABASE_CONSTRAINTS.md §10, GOV-035)
CREATE OR REPLACE FUNCTION prevent_immutable_mutation()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'Table % is append-only; UPDATE and DELETE are prohibited', TG_TABLE_NAME
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

ALTER FUNCTION prevent_immutable_mutation() OWNER TO labops_migrator;
