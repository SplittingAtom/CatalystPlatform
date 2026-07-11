-- ============================================================================
-- Event Hub Evolution Migration
-- ============================================================================
-- Registers the 'agents' module (GBAC authority for the agents:* streams)
-- and seeds the feature flags introduced by the Event Hub Evolution plan:
--
--   event_hub_age_trim_enabled  Age-based (XTRIM MINID) stream trimming.
--                               Ships OFF; even when on, trimming waits
--                               for the event-log drain's backfill marker.
--   event_log_enabled           Drain events:all into the durable Iceberg
--                               log at catalyst.system.events.
--   mcp_enabled                 Mount the MCP server at /mcp on the API.
--
-- All statements are idempotent; safe to re-run.
--
-- Run against the Supabase App DB:
--   sudo kubectl exec -i supabase-db-0 -n catalyst -- \
--     psql -U supabase -d supabase < add_event_hub_evolution.sql
-- ============================================================================

SET search_path TO public;

INSERT INTO public.modules (key, display_name, description, is_protected) VALUES
    ('agents', 'Agents', 'Agent coordination streams and event access', TRUE)
ON CONFLICT (key) DO NOTHING;

INSERT INTO feature_flags (flag_key, enabled, description) VALUES
    ('event_hub_age_trim_enabled', FALSE, 'Enable age-based (MINID) Event Hub stream trimming; waits for the event-log backfill marker'),
    ('event_log_enabled', FALSE, 'Drain Event Hub events into the durable Iceberg log (catalyst.system.events)'),
    ('mcp_enabled', FALSE, 'Mount the MCP server at /mcp for agent-native access')
ON CONFLICT (flag_key) DO NOTHING;
