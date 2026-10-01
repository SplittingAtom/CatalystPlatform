-- Catalyst Agents — headless parity (spec fc2ee8af D12, ticket 8ab9f985).
-- A Workspace's headless Agent Runtime runs under the Workspace's service account:
-- the SA's API key (sealed with the env-var wrapping key) is the pod's lake/MCP
-- credential and the SA id is the run/session principal. Idempotent.
SET search_path TO compute, public;

CREATE TABLE IF NOT EXISTS compute.agent_service_accounts (
    workspace_ref        VARCHAR(512) PRIMARY KEY,
    service_account_id   UUID NOT NULL REFERENCES public.service_accounts(id) ON DELETE CASCADE,
    api_key_enc          TEXT NOT NULL,
    created_by           UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- The pod row remembers which service account it runs as (NULL for every other Runtime),
-- so a resume re-injects the SA's credential instead of minting the owner's.
ALTER TABLE compute_workspaces
    ADD COLUMN IF NOT EXISTS headless_service_account_id UUID;
