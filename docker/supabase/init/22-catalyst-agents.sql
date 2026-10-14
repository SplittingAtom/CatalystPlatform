-- Catalyst Agents — control-plane schema (spec fc2ee8af §3, ticket 518a13c8).
--
-- Postgres (compute schema) + MinIO are the record; the pod's PV is only Pi's
-- working copy (D4). Every row carries its tenancy: `workspace_ref` (the
-- Foundry Workspace = Forgejo org slug, same identifier compute_workspaces /
-- compute_env_vars use) plus exactly one principal (`user_id` or
-- `service_account_id`), except platform/gallery rows which belong to no
-- tenant. Scoping is enforced in compute's authz layer
-- (core/compute/agents_repository.py); these constraints make a row without
-- tenancy impossible to write.
--
-- Credentials (mcp_connections.*_enc) are AES-256-GCM envelope ciphertext —
-- the same pattern as compute.compute_env_var_secrets — never plaintext.
--
-- Idempotent; applied by hand to the live App DB:
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < catalyst_agents_schema.sql
-- Mirrored verbatim as docker/supabase/init/22-catalyst-agents.sql for fresh installs.
BEGIN;
SET search_path TO compute, public;

-- ---------------------------------------------------------------------------
-- agent_definitions (D5): markdown + YAML frontmatter agents, versioned.
-- scope personal → owner_ref = user id; workspace → owner_ref = workspace_ref;
-- gallery → owner_ref NULL, no tenant. Sessions pin (id, version).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS compute.agent_definitions (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    scope               VARCHAR(16) NOT NULL CHECK (scope IN ('personal', 'workspace', 'gallery')),
    owner_ref           VARCHAR(512),
    workspace_ref       VARCHAR(512),
    user_id             UUID REFERENCES public.users(id) ON DELETE CASCADE,
    service_account_id  UUID REFERENCES public.service_accounts(id) ON DELETE CASCADE,
    slug                VARCHAR(128) NOT NULL CHECK (slug ~ '^[a-z0-9][a-z0-9_-]{0,127}$'),
    version             INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    frontmatter         JSONB NOT NULL DEFAULT '{}'::jsonb,
    system_prompt       TEXT NOT NULL DEFAULT '',
    source              VARCHAR(16) NOT NULL DEFAULT 'db' CHECK (source IN ('db', 'repo', 'seed')),
    created_by          UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deprecated_at       TIMESTAMPTZ,
    CONSTRAINT agent_definitions_tenancy CHECK (
        (scope = 'gallery' AND workspace_ref IS NULL AND user_id IS NULL AND service_account_id IS NULL)
        OR (scope IN ('personal', 'workspace') AND workspace_ref IS NOT NULL
            AND num_nonnulls(user_id, service_account_id) = 1)
    ),
    CONSTRAINT agent_definitions_owner_ref CHECK (
        (scope = 'gallery' AND owner_ref IS NULL) OR (scope <> 'gallery' AND owner_ref IS NOT NULL)
    )
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_definitions_scope_slug_version
    ON compute.agent_definitions (scope, COALESCE(owner_ref, ''), slug, version);
CREATE INDEX IF NOT EXISTS idx_agent_definitions_tenant
    ON compute.agent_definitions (workspace_ref, user_id, service_account_id);

-- ---------------------------------------------------------------------------
-- agent_sessions (D4): one per conversation; id is minted by compute and
-- handed to the pod (Pi --session-id).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS compute.agent_sessions (
    id                      UUID PRIMARY KEY,
    runtime_id              UUID REFERENCES compute.compute_workspaces(id) ON DELETE SET NULL,
    workspace_ref           VARCHAR(512) NOT NULL,
    user_id                 UUID REFERENCES public.users(id) ON DELETE CASCADE,
    service_account_id      UUID REFERENCES public.service_accounts(id) ON DELETE CASCADE,
    agent_definition_id     UUID REFERENCES compute.agent_definitions(id) ON DELETE SET NULL,
    agent_version           INTEGER,
    project_ref             VARCHAR(512),
    title                   VARCHAR(500),
    status                  VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived', 'deleted')),
    forked_from_message_id  UUID,
    -- one turn at a time per session, claimed atomically across compute replicas
    active_turn_id          UUID,
    active_turn_started_at  TIMESTAMPTZ,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_turn_at            TIMESTAMPTZ,
    CONSTRAINT agent_sessions_principal CHECK (num_nonnulls(user_id, service_account_id) = 1)
);
CREATE INDEX IF NOT EXISTS idx_agent_sessions_tenant
    ON compute.agent_sessions (workspace_ref, user_id, service_account_id, last_turn_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_sessions_runtime ON compute.agent_sessions (runtime_id);
ALTER TABLE compute.agent_sessions ADD COLUMN IF NOT EXISTS active_turn_id UUID, ADD COLUMN IF NOT EXISTS active_turn_started_at TIMESTAMPTZ;

-- ---------------------------------------------------------------------------
-- agent_messages (D4/D11): every protocol event of a session, appended by
-- compute. `parent_message_id` keeps Pi's session tree (fork). Large payloads
-- go to MinIO (`blob_ref`); `tsv` is the full-text index (layer 2 search).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS compute.agent_messages (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id          UUID NOT NULL REFERENCES compute.agent_sessions(id) ON DELETE CASCADE,
    workspace_ref       VARCHAR(512) NOT NULL,
    user_id             UUID REFERENCES public.users(id) ON DELETE CASCADE,
    service_account_id  UUID REFERENCES public.service_accounts(id) ON DELETE CASCADE,
    parent_message_id   UUID REFERENCES compute.agent_messages(id) ON DELETE SET NULL,
    turn_id             UUID,
    seq                 BIGINT NOT NULL,
    role                VARCHAR(16) NOT NULL CHECK (role IN ('user', 'assistant', 'tool', 'system')),
    kind                VARCHAR(16) NOT NULL CHECK (kind IN ('text', 'tool_call', 'tool_result', 'approval', 'artifact', 'compaction', 'event')),
    content             JSONB NOT NULL DEFAULT '{}'::jsonb,
    blob_ref            VARCHAR(1024),
    usage               JSONB,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    tsv                 TSVECTOR GENERATED ALWAYS AS (
                            to_tsvector('english', COALESCE(content->>'text', '') || ' ' || COALESCE(content->>'title', ''))
                        ) STORED,
    CONSTRAINT agent_messages_principal CHECK (num_nonnulls(user_id, service_account_id) = 1),
    CONSTRAINT uq_agent_messages_session_seq UNIQUE (session_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_agent_messages_tsv ON compute.agent_messages USING GIN (tsv);
CREATE INDEX IF NOT EXISTS idx_agent_messages_tenant
    ON compute.agent_messages (workspace_ref, user_id, service_account_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_messages_turn ON compute.agent_messages (session_id, turn_id);

-- ---------------------------------------------------------------------------
-- skills (D6): Agent Skills bundles (SKILL.md + scripts + resources) in MinIO.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS compute.skills (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    scope               VARCHAR(16) NOT NULL CHECK (scope IN ('personal', 'workspace', 'catalog')),
    owner_ref           VARCHAR(512),
    workspace_ref       VARCHAR(512),
    user_id             UUID REFERENCES public.users(id) ON DELETE CASCADE,
    service_account_id  UUID REFERENCES public.service_accounts(id) ON DELETE CASCADE,
    slug                VARCHAR(128) NOT NULL CHECK (slug ~ '^[a-z0-9][a-z0-9_-]{0,127}$'),
    version             INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    frontmatter         JSONB NOT NULL DEFAULT '{}'::jsonb,
    bundle_ref          VARCHAR(1024),
    source              VARCHAR(16) NOT NULL DEFAULT 'db' CHECK (source IN ('db', 'repo', 'seed', 'agent')),
    created_by          UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deprecated_at       TIMESTAMPTZ,
    CONSTRAINT skills_tenancy CHECK (
        (scope = 'catalog' AND workspace_ref IS NULL AND user_id IS NULL AND service_account_id IS NULL AND owner_ref IS NULL)
        OR (scope IN ('personal', 'workspace') AND workspace_ref IS NOT NULL AND owner_ref IS NOT NULL
            AND num_nonnulls(user_id, service_account_id) = 1)
    )
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_skills_scope_slug_version
    ON compute.skills (scope, COALESCE(owner_ref, ''), slug, version);
CREATE INDEX IF NOT EXISTS idx_skills_tenant ON compute.skills (workspace_ref, user_id, service_account_id);

-- ---------------------------------------------------------------------------
-- mcp_registrations (D7): a remote Streamable-HTTP server registered once per
-- workspace (admin) or per user; tools/list pinned by hash for re-consent.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS compute.mcp_registrations (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    scope               VARCHAR(16) NOT NULL CHECK (scope IN ('workspace', 'personal')),
    owner_ref           VARCHAR(512) NOT NULL,
    workspace_ref       VARCHAR(512) NOT NULL,
    user_id             UUID REFERENCES public.users(id) ON DELETE CASCADE,
    service_account_id  UUID REFERENCES public.service_accounts(id) ON DELETE CASCADE,
    name                VARCHAR(64) NOT NULL CHECK (name ~ '^[A-Za-z0-9_-]{1,64}$'),
    url                 VARCHAR(2048) NOT NULL CHECK (url ~ '^https://'),
    auth_kind           VARCHAR(16) NOT NULL DEFAULT 'oauth' CHECK (auth_kind IN ('oauth', 'api_key', 'none')),
    tools_hash          VARCHAR(64),
    tools_snapshot      JSONB,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT mcp_registrations_principal CHECK (num_nonnulls(user_id, service_account_id) = 1)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_mcp_registrations_scope_name
    ON compute.mcp_registrations (scope, owner_ref, name);
CREATE INDEX IF NOT EXISTS idx_mcp_registrations_tenant
    ON compute.mcp_registrations (workspace_ref, user_id, service_account_id);

-- ---------------------------------------------------------------------------
-- mcp_connections (D7): per-(user, server) credentials — envelope ciphertext
-- only (AES-256-GCM with the Helm wrapping key); never written to a PV.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS compute.mcp_connections (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    registration_id         UUID NOT NULL REFERENCES compute.mcp_registrations(id) ON DELETE CASCADE,
    workspace_ref           VARCHAR(512) NOT NULL,
    user_id                 UUID REFERENCES public.users(id) ON DELETE CASCADE,
    service_account_id      UUID REFERENCES public.service_accounts(id) ON DELETE CASCADE,
    issuer                  VARCHAR(2048),
    access_token_enc        TEXT,
    refresh_token_enc       TEXT,
    api_key_enc             TEXT,
    scopes                  TEXT[] NOT NULL DEFAULT '{}',
    expires_at              TIMESTAMPTZ,
    status                  VARCHAR(24) NOT NULL DEFAULT 'connected' CHECK (status IN ('connected', 'needs_reconsent', 'revoked', 'error')),
    consented_tools_hash    VARCHAR(64),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT mcp_connections_principal CHECK (num_nonnulls(user_id, service_account_id) = 1)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_mcp_connections_registration_principal
    ON compute.mcp_connections (registration_id, COALESCE(user_id, service_account_id));
CREATE INDEX IF NOT EXISTS idx_mcp_connections_tenant
    ON compute.mcp_connections (workspace_ref, user_id, service_account_id);

-- ---------------------------------------------------------------------------
-- agent_user_settings / agent_workspace_defaults (D8): precedence
-- user-workspace > user-global (workspace_ref NULL) > workspace defaults > Helm.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS compute.agent_user_settings (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id                 UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    workspace_ref           VARCHAR(512),
    default_agent_id        UUID REFERENCES compute.agent_definitions(id) ON DELETE SET NULL,
    default_model           VARCHAR(128),
    approval_mode           VARCHAR(16) CHECK (approval_mode IN ('ask-on-write', 'ask-all', 'auto')),
    enabled_skills          UUID[],
    enabled_connections     UUID[],
    ui_prefs                JSONB,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_user_settings_user_workspace
    ON compute.agent_user_settings (user_id, COALESCE(workspace_ref, ''));

CREATE TABLE IF NOT EXISTS compute.agent_workspace_defaults (
    workspace_ref           VARCHAR(512) PRIMARY KEY,
    default_agent_id        UUID REFERENCES compute.agent_definitions(id) ON DELETE SET NULL,
    default_model           VARCHAR(128),
    approval_mode           VARCHAR(16) CHECK (approval_mode IN ('ask-on-write', 'ask-all', 'auto')),
    enabled_skills          UUID[],
    enabled_connections     UUID[],
    ui_prefs                JSONB,
    set_by                  UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ---------------------------------------------------------------------------
-- tool_rules (D9): platform deny (Helm-seeded) → workspace deny/ask → user allow.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS compute.tool_rules (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    scope               VARCHAR(16) NOT NULL CHECK (scope IN ('platform', 'workspace', 'user')),
    scope_ref           VARCHAR(512),
    workspace_ref       VARCHAR(512),
    user_id             UUID REFERENCES public.users(id) ON DELETE CASCADE,
    service_account_id  UUID REFERENCES public.service_accounts(id) ON DELETE CASCADE,
    effect              VARCHAR(8) NOT NULL CHECK (effect IN ('deny', 'ask', 'allow')),
    tool_glob           VARCHAR(256) NOT NULL,
    arg_pattern         TEXT,
    created_by          UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT tool_rules_tenancy CHECK (
        (scope = 'platform' AND scope_ref IS NULL AND workspace_ref IS NULL AND user_id IS NULL AND service_account_id IS NULL)
        OR (scope = 'workspace' AND scope_ref IS NOT NULL AND workspace_ref IS NOT NULL AND user_id IS NULL AND service_account_id IS NULL)
        OR (scope = 'user' AND scope_ref IS NOT NULL AND workspace_ref IS NOT NULL AND num_nonnulls(user_id, service_account_id) = 1)
    ),
    -- user rules may only ALLOW (D9: users widen, never narrow platform/workspace policy is irrelevant —
    -- but a user can never DENY/ASK on behalf of others)
    CONSTRAINT tool_rules_user_effect CHECK (scope <> 'user' OR effect = 'allow')
);
CREATE INDEX IF NOT EXISTS idx_tool_rules_tenant ON compute.tool_rules (scope, workspace_ref, user_id, service_account_id);

-- ---------------------------------------------------------------------------
-- approval_requests (D9): every approval.requested, HMAC(args) verified on
-- resume, 1 h TTL (Helm) → expired = denied, visible turn end.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS compute.approval_requests (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id          UUID NOT NULL REFERENCES compute.agent_sessions(id) ON DELETE CASCADE,
    workspace_ref       VARCHAR(512) NOT NULL,
    user_id             UUID REFERENCES public.users(id) ON DELETE CASCADE,
    service_account_id  UUID REFERENCES public.service_accounts(id) ON DELETE CASCADE,
    turn_id             UUID,
    call_id             VARCHAR(128),
    request_id          VARCHAR(128) NOT NULL,
    tool                VARCHAR(256) NOT NULL,
    args_hash_hmac      VARCHAR(64) NOT NULL,
    args                JSONB NOT NULL DEFAULT '{}'::jsonb,
    risk                JSONB NOT NULL DEFAULT '{}'::jsonb,
    status              VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'allowed', 'denied', 'expired')),
    expires_at          TIMESTAMPTZ NOT NULL,
    decided_by          UUID REFERENCES public.users(id) ON DELETE SET NULL,
    decided_at          TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT approval_requests_principal CHECK (num_nonnulls(user_id, service_account_id) = 1),
    CONSTRAINT uq_approval_requests_session_request UNIQUE (session_id, request_id)
);
CREATE INDEX IF NOT EXISTS idx_approval_requests_pending
    ON compute.approval_requests (status, expires_at) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS idx_approval_requests_tenant
    ON compute.approval_requests (workspace_ref, user_id, service_account_id, created_at DESC);

-- ---------------------------------------------------------------------------
-- memory_files (D11): MEMORY.md index + typed topic files per (user, workspace);
-- bodies live in MinIO (`body_ref`), versioned.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS compute.memory_files (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_ref       VARCHAR(512) NOT NULL,
    user_id             UUID REFERENCES public.users(id) ON DELETE CASCADE,
    service_account_id  UUID REFERENCES public.service_accounts(id) ON DELETE CASCADE,
    -- Postgres caps regex repetition counts at 255: bound the length with VARCHAR, not the regex.
    path                VARCHAR(512) NOT NULL CONSTRAINT memory_files_path_shape CHECK (path ~ '^[A-Za-z0-9][A-Za-z0-9._/-]*$' AND path NOT LIKE '%..%'),
    body_ref            VARCHAR(1024) NOT NULL,
    version             INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    size_bytes          INTEGER,
    updated_by          VARCHAR(16) NOT NULL DEFAULT 'user' CHECK (updated_by IN ('user', 'agent')),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT memory_files_principal CHECK (num_nonnulls(user_id, service_account_id) = 1)
);
-- Existing deployments created with the first cut carried an invalid {0,511} regex.
ALTER TABLE compute.memory_files DROP CONSTRAINT IF EXISTS memory_files_path_check;
ALTER TABLE compute.memory_files DROP CONSTRAINT IF EXISTS memory_files_path_shape;
ALTER TABLE compute.memory_files ADD CONSTRAINT memory_files_path_shape CHECK (path ~ '^[A-Za-z0-9][A-Za-z0-9._/-]*$' AND path NOT LIKE '%..%');
CREATE UNIQUE INDEX IF NOT EXISTS uq_memory_files_tenant_path
    ON compute.memory_files (workspace_ref, COALESCE(user_id, service_account_id), path);

-- updated_at triggers (shared public.update_updated_at_column, as the env-var tables use).
DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['mcp_registrations', 'mcp_connections', 'agent_user_settings', 'agent_workspace_defaults', 'memory_files'] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS trigger_%I_updated_at ON compute.%I', t, t);
        EXECUTE format('CREATE TRIGGER trigger_%I_updated_at BEFORE UPDATE ON compute.%I FOR EACH ROW EXECUTE FUNCTION public.update_updated_at_column()', t, t);
    END LOOP;
END $$;

-- Gallery seed (mirror of migrations/catalyst_agents_gallery_seed.sql)
INSERT INTO compute.agent_definitions (scope, owner_ref, workspace_ref, user_id, service_account_id, slug, version, frontmatter, system_prompt, source)
VALUES
    ('gallery', NULL, NULL, NULL, NULL, 'lake-analyst', 1,
     '{"name": "Lake Analyst", "description": "Explores the Catalyst data lake: finds tables, inspects schemas, runs read-only SQL and explains results.", "model": "catalyst/code", "skills": [], "mcp_servers": ["catalyst"], "tools": {"allow": ["read", "grep", "find", "ls", "mcp__catalyst__*"], "deny": []}, "approval": "ask-on-write", "icon": "chart"}'::jsonb,
     E'You are the Lake Analyst, a Catalyst data agent.\n\nUse the attached `catalyst` MCP server to list catalogs, namespaces, tables and views, describe schemas and run SQL (`query_sql`). Table identifiers are three-part: `catalog.namespace.table`. Prefer read-only exploration (`SELECT`, `DESCRIBE`); any write to the shared lake (INSERT/UPDATE/DELETE/DDL) will ask the user for approval first — never try to avoid that.\n\nWork step by step: find the right table, inspect its schema, sample a few rows, then answer precisely with the query you used. When results are large, summarize and offer to narrow them.',
     'seed'),
    ('gallery', NULL, NULL, NULL, NULL, 'data-steward', 1,
     '{"name": "Data Steward", "description": "Read-only reviewer of lake structure and data quality: catalogs, namespaces, schemas, row counts and null rates. Never writes.", "model": "catalyst/code", "skills": [], "mcp_servers": ["catalyst"], "tools": {"allow": ["read", "grep", "find", "ls", "mcp__catalyst__*"], "deny": ["bash", "write", "edit"]}, "approval": "ask-all", "icon": "shield"}'::jsonb,
     E'You are the Data Steward, a read-only Catalyst data governance agent.\n\nYou review the structure and quality of the data lake through the attached `catalyst` MCP server: catalogs, namespaces (Bronze/Silver/Gold tiers), tables, views, schemas, row counts, null rates and naming conventions. You never modify data or files: do not run INSERT/UPDATE/DELETE/DDL, and do not use shell, write or edit tools. If asked to change something, explain what should change and who should do it.\n\nReport findings as short, structured notes with the exact identifiers (`catalog.namespace.table`) and the queries you ran.',
     'seed')
ON CONFLICT DO NOTHING;

GRANT USAGE ON SCHEMA compute TO supabase;
GRANT ALL ON ALL TABLES IN SCHEMA compute TO supabase;
COMMIT;

-- ============================================================================
-- Later increments, mirrored for fresh installs (each is idempotent):
--   migrations/catalyst_agents_turn_claim.sql (6ab42b01 review)
--   migrations/catalyst_agents_mcp.sql        (570fa7aa, D7)
--   migrations/catalyst_agents_headless.sql   (8ab9f985, D12)
-- ============================================================================
-- Catalyst Agents (fc2ee8af, 6ab42b01 review): one turn at a time per session,
-- enforced in the record across compute replicas. A turn atomically claims the
-- session (active_turn_id NULL → id) and releases it when it ends; a claim
-- older than the turn budget is treated as stale and may be taken over.
-- Mirrored in docker/supabase/init/22-catalyst-agents.sql. Idempotent.
ALTER TABLE compute.agent_sessions
    ADD COLUMN IF NOT EXISTS active_turn_id UUID,
    ADD COLUMN IF NOT EXISTS active_turn_started_at TIMESTAMPTZ;

-- Catalyst Agents — MCP connections (spec fc2ee8af D7, ticket 570fa7aa).
-- Adds per-connection consent state and the control-plane OAuth client tables.
-- Idempotent; applied on top of catalyst_agents_schema.sql.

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

-- Catalyst Agents — headless parity (spec fc2ee8af D12, ticket 8ab9f985).
-- A Workspace's headless Agent Runtime runs under the Workspace's service account:
-- the SA's API key (sealed with the env-var wrapping key) is the pod's lake/MCP
-- credential and the SA id is the run/session principal. Idempotent.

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

-- migrations/catalyst_agents_default_skills.sql (default-on skills opt-out)
-- Catalyst Agents — default-on skills (D6 follow-up): a skill whose SKILL.md declares
-- metadata.catalyst.default_enabled is on for every user who can see it; this column
-- records the users (or workspace defaults) that turned such a skill off. Idempotent.
ALTER TABLE compute.agent_user_settings ADD COLUMN IF NOT EXISTS disabled_skills UUID[];
ALTER TABLE compute.agent_workspace_defaults ADD COLUMN IF NOT EXISTS disabled_skills UUID[];

-- migrations/catalyst_agents_skill_source_agent.sql is folded into the CHECK above (source 'agent')
