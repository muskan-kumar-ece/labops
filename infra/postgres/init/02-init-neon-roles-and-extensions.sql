-- LabOps Managed Neon PostgreSQL 16 Initialization Script
-- Reference: MULTI_TENANCY_SPECIFICATION.md §9-10, DATABASE_CONSTRAINTS.md §8/§10/§14, GOV-035
--
-- IMPORTANT (Neon Role Architecture):
--   * Execute this script using the **direct** (unpooled) Neon connection as the database
--     owner role created by Neon (e.g. `neondb_owner`).
--   * Do NOT create `labops_app`, `labops_migrator`, or `labops_platform_admin` via the
--     Neon Console UI or `neon roles create`, because UI-created roles inherit
--     `neon_superuser` (which grants BYPASSRLS). Creating them via SQL below keeps
--     `rolbypassrls = false` and `rolsuper = false`.
--   * Replace placeholder passwords below before executing; NEVER commit real passwords.

CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'labops_migrator') THEN
        CREATE ROLE labops_migrator
            WITH LOGIN PASSWORD 'CHANGE_ME_NEON_MIGRATOR_PASSWORD'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'labops_app') THEN
        CREATE ROLE labops_app
            WITH LOGIN PASSWORD 'CHANGE_ME_NEON_APP_PASSWORD'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'labops_platform_admin') THEN
        CREATE ROLE labops_platform_admin
            WITH LOGIN PASSWORD 'CHANGE_ME_NEON_ADMIN_PASSWORD'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
    END IF;
END
$$;

-- PostgreSQL 16 (without cluster superuser) requires membership with SET option so
-- `neondb_owner` can run `ALTER DEFAULT PRIVILEGES FOR ROLE labops_migrator` and
-- `ALTER FUNCTION ... OWNER TO labops_migrator`. Ensure neither runtime role receives
-- `neon_superuser` or `BYPASSRLS`.
DO $$
BEGIN
    EXECUTE format('GRANT labops_migrator TO %I WITH SET TRUE', current_user);
EXCEPTION
    WHEN duplicate_object THEN NULL;
END
$$;

-- Hard safety assertions verifying runtime role separation (PRC-04-01)
DO $$
DECLARE
    rec RECORD;
BEGIN
    FOR rec IN
        SELECT rolname, rolsuper, rolbypassrls
        FROM pg_roles
        WHERE rolname IN ('labops_app', 'labops_platform_admin', 'labops_migrator')
    LOOP
        IF rec.rolsuper IS DISTINCT FROM FALSE OR rec.rolbypassrls IS DISTINCT FROM FALSE THEN
            RAISE EXCEPTION 'SECURITY_VIOLATION: role % has rolsuper=% rolbypassrls=%',
                rec.rolname, rec.rolsuper, rec.rolbypassrls;
        END IF;
    END LOOP;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'neon_superuser') THEN
        IF pg_has_role('labops_app', 'neon_superuser', 'MEMBER')
           OR pg_has_role('labops_platform_admin', 'neon_superuser', 'MEMBER') THEN
            RAISE EXCEPTION 'SECURITY_VIOLATION: runtime roles must never inherit neon_superuser';
        END IF;
    END IF;
END
$$;

-- Database connectivity and least-privilege schema grants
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

-- Tables/sequences created later by `labops_migrator` grant least-privilege DML to `labops_app`
ALTER DEFAULT PRIVILEGES FOR ROLE labops_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO labops_app;
ALTER DEFAULT PRIVILEGES FOR ROLE labops_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO labops_app;

-- Shared append-only audit trigger function owned by `labops_migrator`
CREATE OR REPLACE FUNCTION prevent_immutable_mutation()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'Table % is append-only; UPDATE and DELETE are prohibited', TG_TABLE_NAME
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

ALTER FUNCTION prevent_immutable_mutation() OWNER TO labops_migrator;
