-- ============================================================================
-- Access level 'admin' (2026-10-13, CAT-195)
--
-- Mirrors docker/supabase/init/23-access-level-admin.sql for databases that
-- were initialized before the 'admin' level existed. Until this runs, writing
-- a role/group/service-account grant with access 'admin' fails at the
-- database ("invalid input value for enum access_level"); nothing else is
-- affected. See docs/adr/0001-permission-vocabulary.md.
--
-- Run against the app DB:
--   sudo kubectl exec -i supabase-db-0 -n catalyst -- \
--     psql -U supabase -d supabase < add_access_level_admin.sql
--
-- Idempotent (IF NOT EXISTS), so the migration is safe to re-run.
-- ============================================================================

ALTER TYPE access_level ADD VALUE IF NOT EXISTS 'admin' AFTER 'contributor';
