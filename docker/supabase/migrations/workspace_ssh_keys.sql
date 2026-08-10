-- User SSH public keys for Foundry workspace access. Injected into a
-- development Runtime's ~/.ssh/authorized_keys (owner's keys only in v1).
-- Distinct from Forgejo git keys (BFF /me/ssh-keys) — these never reach the
-- forge. Idempotent; qualified names (post schema-split).

BEGIN;

CREATE TABLE IF NOT EXISTS compute.compute_workspace_ssh_keys (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    name VARCHAR(100) NOT NULL,
    public_key TEXT NOT NULL,
    -- "SHA256:<base64-no-padding>", matches `ssh-keygen -lf` output
    fingerprint VARCHAR(64) NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT uq_ws_ssh_keys_user_fingerprint UNIQUE (user_id, fingerprint)
);

CREATE INDEX IF NOT EXISTS idx_ws_ssh_keys_user
    ON compute.compute_workspace_ssh_keys (user_id);

GRANT ALL ON compute.compute_workspace_ssh_keys TO supabase;

COMMIT;
