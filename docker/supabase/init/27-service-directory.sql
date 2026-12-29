-- ============================================================================
-- Service directory: the `directory:read` permission — CAT-367
-- ============================================================================
-- Lets a service account read people's status and groups through
-- GET /auth/directory/* (docs/external-integration/service-directory.md).
--
-- Idempotent. Fresh-install copy of migrations/add_service_directory.sql (keep identical below this header).
-- Apply before rolling out the API image that serves the routes:
--   psql -U supabase -d supabase < docker/supabase/migrations/add_service_directory.sql
-- ============================================================================

-- Audit event types (details JSONB carries ids and counts only: never the
-- text that was searched for).
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'directory_person_read';
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'directory_search';

-- The permission: module `directory`, one action. It is granted to a service
-- account by an operator and to no role or group here. Must match SEED_MODULES
-- in core/module_registry.py.
INSERT INTO public.modules (key, display_name, description, actions, is_protected) VALUES
    ('directory', 'Service Directory', 'For services: look up people, their status and groups (read-only)', '["read"]'::jsonb, TRUE)
ON CONFLICT (key) DO NOTHING;
