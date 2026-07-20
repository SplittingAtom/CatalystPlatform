-- Per-instance Model Gateway key tracking (WS ticket 29c90b93).
-- The compute service mints a virtual key via the models adapter, injects it
-- into the container (OPENAI_*/ANTHROPIC_* env), and stores its id here so it
-- can be rotated on resume and revoked on hibernate/delete.
ALTER TABLE compute.compute_workspaces
    ADD COLUMN IF NOT EXISTS model_key_id UUID;
