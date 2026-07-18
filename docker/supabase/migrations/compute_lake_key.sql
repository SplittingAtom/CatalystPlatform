-- Per-instance user-bound lake credential tracking (WS ticket 69a85b02).
-- The compute service mints a scoped pk_live_ key bound to the provisioning
-- user, injects it into the container, and stores its id here so it can be
-- rotated on resume and revoked on delete.
ALTER TABLE compute.compute_workspaces
    ADD COLUMN IF NOT EXISTS lake_key_id UUID;
