-- Model Serving: private models (CAT-391).
--
-- Adds who can call a deployment. Every existing deployment gets 'workspace',
-- which is what it did before: a deployment key of its own, or the serving
-- token of any Runtime in its Workspace. 'private' answers only the owner.
-- The owner is the person who created the deployment.
--
-- Additive and idempotent. The serving control plane runs the same statements
-- at startup (services/serving/repository.py), so applying this by hand is
-- only needed when the database must be ready before that pod rolls:
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < serving_private_models.sql
-- The serving schema is created by the serving service, not by
-- docker/supabase/init/, so there is no init file to change.

ALTER TABLE serving.deployments
    ADD COLUMN IF NOT EXISTS access TEXT NOT NULL DEFAULT 'workspace';
ALTER TABLE serving.deployments ADD COLUMN IF NOT EXISTS owner_id TEXT;
UPDATE serving.deployments SET owner_id = created_by WHERE owner_id IS NULL;
