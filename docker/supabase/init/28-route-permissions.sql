-- ============================================================================
-- Route permission enforcement switch — CAT-371
-- ============================================================================
-- Guards were added to catalog, ingestion, maintenance and storage read routes
-- that had none. A fresh install refuses what they deny from the start.
--
-- Idempotent: never changes a flag that is already there.
-- ============================================================================

INSERT INTO public.feature_flags (flag_key, enabled, description) VALUES
    ('route_permissions_enforced', TRUE, 'Refuse, instead of only logging, requests that the newer route permission guards deny')
ON CONFLICT (flag_key) DO NOTHING;
