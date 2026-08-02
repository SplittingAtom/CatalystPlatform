-- Model Serving phase 3 (spec fb278c86 D13): instance-bound serving tokens.
-- The compute provisioner mints a workspace-scoped token per instance via
-- the serving control plane and records its id here so resume can rotate it
-- and delete can revoke it (Gateway-D7 lifecycle).
--
-- Idempotent; applied by hand against the live App DB (compute schema):
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < serving_instance_tokens.sql
SET search_path TO compute, public;

ALTER TABLE compute_workspaces
    ADD COLUMN IF NOT EXISTS serving_token_id UUID;
