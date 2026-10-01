-- Catalyst Agents — MCP connections (spec fc2ee8af D7, ticket 570fa7aa).
-- Adds per-connection consent state and the control-plane OAuth client tables.
-- Idempotent; applied on top of catalyst_agents_schema.sql.
SET search_path TO compute, public;

-- Consent (D7): which tools the user exposed (readOnlyHint-only by default) and the
-- tools/list snapshot they consented to, so changed/added tools stay hidden until re-consent.
ALTER TABLE compute.mcp_connections ADD COLUMN IF NOT EXISTS exposed_tools TEXT[] NOT NULL DEFAULT '{}';
ALTER TABLE compute.mcp_connections ADD COLUMN IF NOT EXISTS consented_snapshot JSONB;

-- One OAuth client per (registration, authorization server): CIMD needs none, DCR
-- yields a client_id (+ secret, envelope-encrypted like every other credential here).
CREATE TABLE IF NOT EXISTS compute.mcp_oauth_clients (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    registration_id     UUID NOT NULL REFERENCES compute.mcp_registrations(id) ON DELETE CASCADE,
    issuer              VARCHAR(2048) NOT NULL,
    client_id           TEXT NOT NULL,
    client_secret_enc   TEXT,
    auth_method         VARCHAR(32) NOT NULL DEFAULT 'none',
    metadata            JSONB,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_mcp_oauth_clients UNIQUE (registration_id, issuer)
);

-- In-flight authorization requests: single-use, user-bound, short-lived. The PKCE
-- verifier is stored encrypted; the row is deleted when the callback consumes it.
CREATE TABLE IF NOT EXISTS compute.mcp_oauth_states (
    state                   VARCHAR(128) PRIMARY KEY,
    registration_id         UUID NOT NULL REFERENCES compute.mcp_registrations(id) ON DELETE CASCADE,
    workspace_ref           VARCHAR(512) NOT NULL,
    user_id                 UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    code_verifier_enc       TEXT NOT NULL,
    resource                VARCHAR(2048),
    scope_requested         TEXT,
    issuer                  VARCHAR(2048),
    token_endpoint          TEXT,
    redirect_uri            TEXT NOT NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at              TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mcp_oauth_states_expires ON compute.mcp_oauth_states (expires_at);
