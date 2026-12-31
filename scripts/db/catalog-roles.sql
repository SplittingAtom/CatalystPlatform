-- Logins of the catalog database server (CAT-373). Run as the superuser by
-- scripts/db/catalog-roles.sh; safe to run again.
--   catalog_app      the services: owns the iceberg_catalog database and what is in it
--   catalog_monitor  postgres-exporter-catalog: statistics, no table contents
--   catalyst         the superuser: only for the nightly backup and administrators
-- Forgejo's database accepts its own login and the superuser only.
\set ON_ERROR_STOP on
SET log_min_error_statement = panic;  -- a failed statement must not log a password
BEGIN;
SELECT format('CREATE ROLE %I', r) FROM unnest(ARRAY['catalog_app', 'catalog_monitor']) r
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = r) \gexec
ALTER ROLE catalog_app     LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'app_password';
ALTER ROLE catalog_monitor LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'monitor_password';
GRANT pg_monitor TO catalog_monitor;

-- Every database is open to every login by default.
SELECT format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', datname) FROM pg_database WHERE datname <> 'template0' \gexec
ALTER DATABASE iceberg_catalog OWNER TO catalog_app;
GRANT CONNECT ON DATABASE iceberg_catalog TO catalog_monitor;

-- The database's owner owns `public` through pg_database_owner, also after a restore.
SELECT format('ALTER %s %s OWNER TO catalog_app',
              CASE c.relkind WHEN 'S' THEN 'SEQUENCE' WHEN 'v' THEN 'VIEW' WHEN 'm' THEN 'MATERIALIZED VIEW' ELSE 'TABLE' END,
              c.oid::regclass)
  FROM pg_class c
 WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p', 'S', 'v', 'm')
   AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.objid = c.oid AND d.deptype IN ('a', 'i') AND c.relkind = 'S') \gexec
SELECT format('ALTER ROUTINE %s OWNER TO catalog_app', p.oid::regprocedure)
  FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace
   AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e') \gexec
COMMIT;
