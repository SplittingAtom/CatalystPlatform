-- ============================================================================
-- Route permission enforcement switch — CAT-371
-- ============================================================================
-- Guards were added to catalog, ingestion, maintenance and storage read routes
-- that had none. An existing install starts by logging what they
-- would deny; turn the flag on when the log is clean (docs/authentication.md).
--
-- Apply before rolling out the API image:
--   psql -U supabase -d supabase < docker/supabase/migrations/add_route_permissions_flag.sql
--
-- Idempotent: never changes a flag that is already there.
-- ============================================================================

INSERT INTO public.feature_flags (flag_key, enabled, description) VALUES
    ('route_permissions_enforced', FALSE, 'Refuse, instead of only logging, requests that the newer route permission guards deny')
ON CONFLICT (flag_key) DO NOTHING;
