-- ============================================================================
-- Infrastructure Module Mode Migration
-- ============================================================================
-- Replaces the boolean `infrastructure_enabled` feature flag with a tri-state
-- `infrastructure_mode` config value: 'disabled' | 'docker' | 'k8s'.
--
-- Existing installs that had the flag enabled keep working by mapping
-- enabled=TRUE -> 'docker' (matches the legacy behavior), enabled=FALSE
-- -> 'disabled'.
--
-- Run against the Supabase PostgreSQL database (port 5433).
-- Idempotent: safe to re-run.
-- ============================================================================

SET search_path TO public;

DO $$
DECLARE
    legacy_enabled BOOLEAN;
    target_mode TEXT;
BEGIN
    SELECT enabled INTO legacy_enabled FROM feature_flags WHERE flag_key = 'infrastructure_enabled';

    IF legacy_enabled IS TRUE THEN
        target_mode := 'docker';
    ELSE
        target_mode := 'disabled';
    END IF;

    INSERT INTO app_config (config_key, config_value, description)
    VALUES ('infrastructure_mode', to_jsonb(target_mode), 'Infrastructure module backend: disabled | docker | k8s')
    ON CONFLICT (config_key, environment) DO NOTHING;
END $$;

DELETE FROM feature_flags WHERE flag_key = 'infrastructure_enabled';
