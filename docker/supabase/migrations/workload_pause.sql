-- Pause: freeze a Development Workload without giving up its memory
-- (spec e9523fa8 D12).
--
-- The ONLY status enum change in Phase 1. Everything else about the Workload
-- rename is a display-time mapping.
--
-- Idempotent; applied by hand:
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < workload_pause.sql
SET search_path TO compute, public;

-- 'paused': the container's process tree is SIGSTOPped. The pod, its memory
-- and its volume are all still allocated — pause trades RAM for instant
-- resume, and the UI says so.
ALTER TYPE workspace_status ADD VALUE IF NOT EXISTS 'paused';

-- Container definitions declare whether their supervisor survives SIGSTOP.
-- Default true for the catalog dev images; an image whose supervisor
-- misbehaves opts out and the UI hides the control.
ALTER TABLE compute.compute_runtimes
    ADD COLUMN IF NOT EXISTS supports_pause BOOLEAN NOT NULL DEFAULT TRUE;

-- When a pause started, so the auto-hibernate timer has something to measure
-- from and the tile can show a countdown.
ALTER TABLE compute.compute_workspaces
    ADD COLUMN IF NOT EXISTS paused_at TIMESTAMPTZ;

-- Ships OFF until pause is validated against every catalog dev image. Seeded
-- (rather than left unregistered) so it is visible and toggleable in the admin
-- flags UI; an unregistered flag reads as false either way.
INSERT INTO public.feature_flags (flag_key, enabled, description)
VALUES ('workloads.pause_enabled', false,
        'Allow pausing a Development Workload (SIGSTOP; holds RAM, resumes instantly)')
ON CONFLICT (flag_key) DO NOTHING;
