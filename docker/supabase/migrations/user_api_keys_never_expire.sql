-- ============================================================================
-- Personal API keys: allow long-lived and non-expiring keys
-- ============================================================================
-- Raises the personal key lifetime from 30 to 365 days and lets a key be
-- created with no expiry at all (expires_at IS NULL = never expires).
-- All readers already treat NULL as "no expiry"
-- (core/user_api_keys_repository.py: get_active_key_count, validate_personal_key).
--
-- Apply (k3s):
--   sudo kubectl exec -i supabase-db-0 -n catalyst -- psql -U supabase -d supabase \
--     < docker/supabase/migrations/user_api_keys_never_expire.sql
-- Idempotent: safe to re-run.
-- ============================================================================

ALTER TABLE public.user_api_keys ALTER COLUMN expires_at DROP NOT NULL;

COMMENT ON COLUMN public.user_api_keys.expires_at IS
    'When the key stops validating. NULL = never expires.';

COMMENT ON TABLE public.user_api_keys IS
    'Personal API keys for programmatic access. Keys are user-scoped, expire within 365 days (or never, expires_at NULL), and have restricted permissions.';
