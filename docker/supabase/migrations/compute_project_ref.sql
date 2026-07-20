-- Persist an instance's project scope so env-var injection can re-resolve on
-- resume (WS spec 2e20b90c). '{workspace}/{project}' (Forgejo org/repo);
-- NULL for instances not tied to a project. Idempotent.
ALTER TABLE compute.compute_workspaces
    ADD COLUMN IF NOT EXISTS project_ref VARCHAR(512);
