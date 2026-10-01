-- Catalyst Agents (fc2ee8af, 6ab42b01 review): one turn at a time per session,
-- enforced in the record across compute replicas. A turn atomically claims the
-- session (active_turn_id NULL → id) and releases it when it ends; a claim
-- older than the turn budget is treated as stale and may be taken over.
-- Mirrored in docker/supabase/init/22-catalyst-agents.sql. Idempotent.
SET search_path TO compute, public;
ALTER TABLE compute.agent_sessions
    ADD COLUMN IF NOT EXISTS active_turn_id UUID,
    ADD COLUMN IF NOT EXISTS active_turn_started_at TIMESTAMPTZ;
