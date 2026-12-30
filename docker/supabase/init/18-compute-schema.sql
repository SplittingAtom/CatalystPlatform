-- Compute Module Schema (Workspaces)
-- Ported from CribPOC: provision Kubernetes-backed developer workspaces
-- (JupyterLab, code-server, Marimo, etc.) with packages, git repos, templates.
--
-- State that CribPOC stored in ConfigMaps is normalized into relational tables
-- so Catalyst's GBAC, audit, and ownership models apply uniformly.

CREATE SCHEMA IF NOT EXISTS compute;
SET search_path TO compute, public;

-- ============================================================================
-- ENUMS
-- ============================================================================

DO $$ BEGIN
    CREATE TYPE workspace_status AS ENUM (
        'pending',       -- DB row exists; no k8s resources yet
        'provisioning',  -- k8s create in flight
        'ready',         -- pod ready and reachable
        'stopped',       -- deployment removed, PVC retained
        'starting',      -- transitioning from stopped → ready
        'stopping',      -- transitioning from ready → stopped
        'terminating',   -- namespace delete in flight
        'terminated',    -- namespace gone; row kept for audit/history
        'error'
    );
EXCEPTION WHEN duplicate_object THEN null; END $$;

DO $$ BEGIN
    CREATE TYPE workspace_access_level AS ENUM ('reader', 'editor', 'admin');
EXCEPTION WHEN duplicate_object THEN null; END $$;

DO $$ BEGIN
    CREATE TYPE compute_runtime_source_type AS ENUM ('builtin', 'imported', 'dockerfile');
EXCEPTION WHEN duplicate_object THEN null; END $$;

DO $$ BEGIN
    CREATE TYPE compute_runtime_status AS ENUM ('ready', 'building', 'failed', 'disabled');
EXCEPTION WHEN duplicate_object THEN null; END $$;

DO $$ BEGIN
    CREATE TYPE compute_build_status AS ENUM ('pending', 'building', 'complete', 'failed');
EXCEPTION WHEN duplicate_object THEN null; END $$;

-- Foundry Runtime type system (spec 1f94d8b3 D1/D2). Containers declare
-- supported_types; each Runtime (instance) carries an immutable type. Only
-- 'development' is provisionable in v1; 'application'/'agent' are reserved.
DO $$ BEGIN
    CREATE TYPE runtime_type AS ENUM ('development', 'application', 'agent', 'model');
EXCEPTION WHEN duplicate_object THEN null; END $$;

-- ============================================================================
-- RUNTIMES
-- ============================================================================

CREATE TABLE IF NOT EXISTS compute_runtimes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug VARCHAR(64) NOT NULL UNIQUE,                -- stable id used in k8s object names
    name VARCHAR(200) NOT NULL,
    description TEXT,
    image VARCHAR(500) NOT NULL,                     -- pullable image ref, e.g. registry.local:5000/workspace-jupyterlab:latest
    app_port INTEGER NOT NULL,                       -- primary application port (8888 for Jupyter, 8080 for code-server, ...)
    -- Runtime types this Container can be provisioned as (D1). Existing
    -- definitions are all development-only in v1.
    supported_types runtime_type[] NOT NULL DEFAULT ARRAY['development']::runtime_type[],
    source_type compute_runtime_source_type NOT NULL DEFAULT 'imported',
    source_image VARCHAR(500),                       -- for imported runtimes: the original image
    dockerfile TEXT,                                 -- for built runtimes: the Dockerfile content
    status compute_runtime_status NOT NULL DEFAULT 'ready',
    -- Whether the image's supervisor survives SIGSTOP (mirror of
    -- migrations/workload_pause.sql for fresh installs; the seed INSERTs below use it).
    supports_pause BOOLEAN NOT NULL DEFAULT TRUE,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT valid_runtime_slug CHECK (slug ~ '^[a-z][a-z0-9-]*$'),
    CONSTRAINT valid_app_port CHECK (app_port BETWEEN 1 AND 65535)
);

DROP TRIGGER IF EXISTS trigger_compute_runtimes_updated_at ON compute_runtimes;
CREATE TRIGGER trigger_compute_runtimes_updated_at
    BEFORE UPDATE ON compute_runtimes
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

CREATE INDEX IF NOT EXISTS idx_compute_runtimes_status ON compute_runtimes(status);
CREATE INDEX IF NOT EXISTS idx_compute_runtimes_owner ON compute_runtimes(owner_id);

-- ============================================================================
-- PACKAGE BUNDLES
-- ============================================================================

CREATE TABLE IF NOT EXISTS compute_packages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(200) NOT NULL,
    description TEXT,
    -- requirements JSONB: list of {name, version, extras?}
    -- e.g. [{"name": "pandas", "version": "2.1.0"}, {"name": "numpy", "version": "1.26.0"}]
    requirements JSONB NOT NULL DEFAULT '[]'::jsonb,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

DROP TRIGGER IF EXISTS trigger_compute_packages_updated_at ON compute_packages;
CREATE TRIGGER trigger_compute_packages_updated_at
    BEFORE UPDATE ON compute_packages
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

CREATE INDEX IF NOT EXISTS idx_compute_packages_owner ON compute_packages(owner_id);
CREATE INDEX IF NOT EXISTS idx_compute_packages_name ON compute_packages(name);

-- ============================================================================
-- GIT REPOS
-- ============================================================================

-- ============================================================================
-- TEMPLATES
-- ============================================================================

CREATE TABLE IF NOT EXISTS compute_templates (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(200) NOT NULL,
    description TEXT,
    runtime_id UUID NOT NULL REFERENCES compute_runtimes(id) ON DELETE RESTRICT,
    package_id UUID REFERENCES compute_packages(id) ON DELETE SET NULL,
    cpus NUMERIC(5,2) NOT NULL DEFAULT 1.0,
    memory_mb INTEGER NOT NULL DEFAULT 1024,
    storage_gb INTEGER NOT NULL DEFAULT 5,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT valid_cpus CHECK (cpus > 0 AND cpus <= 64),
    CONSTRAINT valid_memory CHECK (memory_mb >= 128 AND memory_mb <= 262144),
    CONSTRAINT valid_storage CHECK (storage_gb >= 1 AND storage_gb <= 1024)
);

DROP TRIGGER IF EXISTS trigger_compute_templates_updated_at ON compute_templates;
CREATE TRIGGER trigger_compute_templates_updated_at
    BEFORE UPDATE ON compute_templates
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

CREATE INDEX IF NOT EXISTS idx_compute_templates_owner ON compute_templates(owner_id);
CREATE INDEX IF NOT EXISTS idx_compute_templates_runtime ON compute_templates(runtime_id);

-- ============================================================================
-- WORKSPACES
-- ============================================================================

CREATE TABLE IF NOT EXISTS compute_workspaces (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug VARCHAR(64) NOT NULL UNIQUE,                -- used in k8s namespace / hostname
    name VARCHAR(200) NOT NULL,
    description TEXT,
    status workspace_status NOT NULL DEFAULT 'pending',
    status_message TEXT,                             -- provisioning phase or error detail

    -- Immutable Foundry Runtime type (D2). Never updated after creation.
    type runtime_type NOT NULL DEFAULT 'development',

    -- Application-type fields (v1.3, spec D5/D7/D9). NULL for development
    -- Runtimes; populated by the app process-model / subdomain / access tickets.
    subdomain VARCHAR(63),                           -- <sub>.app.foundry.<domain>
    app_command TEXT,                                -- resolved run command
    app_port INTEGER,                                -- app serving port
    app_health_path VARCHAR(512),                    -- HTTP liveness path
    access_tier VARCHAR(20) NOT NULL DEFAULT 'workspace',  -- private|workspace|authenticated|public
    config_source VARCHAR(20),                       -- foundry_yaml|panel|container

    -- Agent-type fields (v1.4, spec D12/D14/D15). NULL/default for other types.
    protocol_port INTEGER,                           -- Foundry Agent Protocol port
    always_on BOOLEAN NOT NULL DEFAULT FALSE,        -- opt-out of idle hibernation
    idle_timeout_minutes INTEGER NOT NULL DEFAULT 30,
    token_quota_monthly BIGINT,                      -- optional; NULL = no quota

    -- Headless Agent Runtime run state (spec 0caa3c5e P1). NULL agent_state ⇒
    -- not a batch agent. Set only when spawned with a prompt (run-to-completion).
    agent_state VARCHAR(16),                         -- pending|running|completed|failed|timeout
    agent_exit_code INTEGER,
    agent_output TEXT,                               -- captured final message (P2 result loop)
    agent_timeout_seconds INTEGER,
    agent_reaction_id VARCHAR(128),                  -- passthrough (null for manual spawns)
    agent_correlation_id VARCHAR(128),
    agent_started_at TIMESTAMPTZ,
    agent_finished_at TIMESTAMPTZ,
    agent_hibernate_on_completion BOOLEAN NOT NULL DEFAULT FALSE,

    runtime_id UUID NOT NULL REFERENCES compute_runtimes(id) ON DELETE RESTRICT,
    package_id UUID REFERENCES compute_packages(id) ON DELETE SET NULL,
    template_id UUID REFERENCES compute_templates(id) ON DELETE SET NULL,

    cpus NUMERIC(5,2) NOT NULL DEFAULT 1.0,
    memory_mb INTEGER NOT NULL DEFAULT 1024,
    storage_gb INTEGER NOT NULL DEFAULT 5,

    namespace VARCHAR(253) NOT NULL UNIQUE,          -- e.g. catalyst-ws-abc123
    ingress_host VARCHAR(253),                       -- ws-abc123.compute.atom.splittingatom.io
    ssh_nodeport INTEGER,                            -- nodeport exposing sshd
    -- Encrypted bootstrap token injected into notebook (Jupyter token / code-server password).
    -- Opaque blob: either base64(fernet) or plaintext if encryption unavailable.
    access_token_enc TEXT,
    lake_key_id UUID,  -- per-instance user-bound lake credential (WS 69a85b02)
    lake_tables TEXT[],  -- tables an application declared; NULL: owner's key (CAT-384)
    model_key_id UUID,  -- per-instance Model Gateway virtual key (WS 29c90b93)
    serving_token_id UUID,  -- instance-bound serving token (spec fb278c86 phase 3)
    project_ref VARCHAR(512),  -- '{workspace}/{project}' scope for env-var injection (WS 2e20b90c)
    workspace_ref VARCHAR(63),  -- explicit Workspace scope for Project-less Agent pods (fc2ee8af D2)
    -- Arbitrary annotations (e.g. provisioning phase, ttyd flags, metrics hints)
    annotations JSONB NOT NULL DEFAULT '{}'::jsonb,
    locked BOOLEAN NOT NULL DEFAULT FALSE,

    owner_id UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    ready_at TIMESTAMPTZ,
    last_started_at TIMESTAMPTZ,
    last_stopped_at TIMESTAMPTZ,
    terminated_at TIMESTAMPTZ,

    CONSTRAINT valid_workspace_slug CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
    CONSTRAINT valid_workspace_cpus CHECK (cpus > 0 AND cpus <= 64),
    CONSTRAINT valid_workspace_memory CHECK (memory_mb >= 128 AND memory_mb <= 262144),
    CONSTRAINT valid_workspace_storage CHECK (storage_gb >= 1 AND storage_gb <= 1024),
    CONSTRAINT valid_ssh_port CHECK (ssh_nodeport IS NULL OR ssh_nodeport BETWEEN 1 AND 65535),
    CONSTRAINT valid_access_tier CHECK (access_tier IN ('private','workspace','authenticated','public')),
    CONSTRAINT valid_subdomain CHECK (subdomain IS NULL OR subdomain ~ '^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$'),
    CONSTRAINT valid_config_source CHECK (config_source IS NULL OR config_source IN ('foundry_yaml','panel','container'))
);

DROP TRIGGER IF EXISTS trigger_compute_workspaces_updated_at ON compute_workspaces;
CREATE TRIGGER trigger_compute_workspaces_updated_at
    BEFORE UPDATE ON compute_workspaces
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

CREATE INDEX IF NOT EXISTS idx_compute_workspaces_owner ON compute_workspaces(owner_id);
CREATE INDEX IF NOT EXISTS idx_compute_workspaces_status ON compute_workspaces(status);
CREATE INDEX IF NOT EXISTS idx_compute_workspaces_runtime ON compute_workspaces(runtime_id);
CREATE INDEX IF NOT EXISTS idx_compute_workspaces_updated ON compute_workspaces(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_compute_workspaces_active
    ON compute_workspaces(owner_id, status)
    WHERE status NOT IN ('terminated');
-- App subdomains are globally unique when set (D7), among applications that are
-- not deleted: a deleted one keeps its row while its volume can be recovered,
-- but not its address (CAT-419; mirrors migrations/subdomain_reuse.sql).
CREATE UNIQUE INDEX IF NOT EXISTS uq_compute_workspaces_subdomain
    ON compute_workspaces(subdomain) WHERE subdomain IS NOT NULL AND status <> 'terminated';

-- Agent run history (v1.4, D16). No FK — rows OUTLIVE the Runtime.
CREATE TABLE IF NOT EXISTS agent_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL,
    agent_slug VARCHAR(64) NOT NULL,
    caller_id UUID,
    kind VARCHAR(16) NOT NULL DEFAULT 'invoke',
    status VARCHAR(16) NOT NULL DEFAULT 'running',
    tokens_in BIGINT NOT NULL DEFAULT 0,
    tokens_out BIGINT NOT NULL DEFAULT 0,
    transcript_key VARCHAR(512),
    error TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    duration_ms INTEGER
);
CREATE INDEX IF NOT EXISTS idx_agent_runs_workspace ON agent_runs(workspace_id);
CREATE INDEX IF NOT EXISTS idx_agent_runs_started ON agent_runs(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_runs_caller ON agent_runs(caller_id);

-- ============================================================================
-- PER-WORKSPACE GROUP ACCESS (GBAC overlay)
-- ============================================================================

CREATE TABLE IF NOT EXISTS compute_workspace_access (
    workspace_id UUID NOT NULL REFERENCES compute_workspaces(id) ON DELETE CASCADE,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    access_level workspace_access_level NOT NULL DEFAULT 'reader',
    granted_at TIMESTAMPTZ DEFAULT NOW(),
    granted_by UUID REFERENCES users(id) ON DELETE SET NULL,
    PRIMARY KEY (workspace_id, group_id)
);

CREATE INDEX IF NOT EXISTS idx_compute_workspace_access_workspace
    ON compute_workspace_access(workspace_id);
CREATE INDEX IF NOT EXISTS idx_compute_workspace_access_group
    ON compute_workspace_access(group_id);

-- ============================================================================
-- BUILDS (Kaniko job tracking)
-- ============================================================================

CREATE TABLE IF NOT EXISTS compute_builds (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    runtime_id UUID NOT NULL REFERENCES compute_runtimes(id) ON DELETE CASCADE,
    kaniko_job_name VARCHAR(253) NOT NULL,
    status compute_build_status NOT NULL DEFAULT 'pending',
    logs TEXT,                                       -- tail of Kaniko logs captured at completion
    started_by UUID REFERENCES users(id) ON DELETE SET NULL,
    started_at TIMESTAMPTZ DEFAULT NOW(),
    finished_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_compute_builds_runtime
    ON compute_builds(runtime_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_compute_builds_status ON compute_builds(status);

-- ============================================================================
-- AUDIT LOG
-- ============================================================================

CREATE TABLE IF NOT EXISTS compute_audit_log (
    id BIGSERIAL PRIMARY KEY,
    workspace_id UUID REFERENCES compute_workspaces(id) ON DELETE SET NULL,
    runtime_id UUID REFERENCES compute_runtimes(id) ON DELETE SET NULL,
    action VARCHAR(64) NOT NULL,                     -- create/start/stop/delete/lock/runtime.build/...
    actor_id UUID REFERENCES users(id) ON DELETE SET NULL,
    details JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_compute_audit_workspace
    ON compute_audit_log(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_compute_audit_actor
    ON compute_audit_log(actor_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_compute_audit_created
    ON compute_audit_log USING BRIN(created_at);

-- ============================================================================
-- ENVIRONMENT VARIABLES — Hierarchical Injection (WS spec 2e20b90c)
-- ============================================================================
-- Admin-managed env vars/secrets at three levels (platform -> workspace ->
-- project) that resolve by inheritance and inject into every
-- compute-provisioned container at spin-up. Secret material is
-- envelope-encrypted (AES-256-GCM) in compute_env_var_secrets and NEVER
-- stored in compute_env_vars.value.

DO $$ BEGIN
    CREATE TYPE env_scope_level AS ENUM ('platform', 'workspace', 'project');
EXCEPTION WHEN duplicate_object THEN null; END $$;

DO $$ BEGIN
    CREATE TYPE env_var_type AS ENUM ('plain', 'secret');
EXCEPTION WHEN duplicate_object THEN null; END $$;

-- Ciphertext store for secret values (envelope-encrypted). Referenced by
-- compute_env_vars.secret_ref. Kept separate so the value column stays
-- plaintext-only and a mislabeled write can never leak secret material.
CREATE TABLE IF NOT EXISTS compute_env_var_secrets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ciphertext TEXT NOT NULL,               -- gcm1:<base64url(nonce||ct+tag)>
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

DROP TRIGGER IF EXISTS trigger_compute_env_var_secrets_updated_at ON compute_env_var_secrets;
CREATE TRIGGER trigger_compute_env_var_secrets_updated_at
    BEFORE UPDATE ON compute_env_var_secrets
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- One discriminated table for plain + secret vars across all three levels.
CREATE TABLE IF NOT EXISTS compute_env_vars (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    scope_level env_scope_level NOT NULL,
    -- NULL for platform; workspace slug for workspace;
    -- '{workspace}/{project}' for project.
    scope_ref VARCHAR(512),
    key VARCHAR(128) NOT NULL,
    type env_var_type NOT NULL DEFAULT 'plain',
    value TEXT,                             -- plaintext for plain; NULL for secret
    secret_ref UUID REFERENCES compute_env_var_secrets(id) ON DELETE RESTRICT,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    description TEXT,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT valid_env_key CHECK (key ~ '^[A-Za-z_][A-Za-z0-9_]*$'),
    -- platform rows carry no scope_ref; workspace/project rows require one.
    CONSTRAINT env_scope_ref_shape CHECK (
        (scope_level = 'platform' AND scope_ref IS NULL)
        OR (scope_level IN ('workspace', 'project') AND scope_ref IS NOT NULL)
    ),
    -- plain: value optional, no secret_ref. secret: secret_ref set, value NULL.
    CONSTRAINT env_type_shape CHECK (
        (type = 'plain' AND secret_ref IS NULL)
        OR (type = 'secret' AND value IS NULL AND secret_ref IS NOT NULL)
    )
);

DROP TRIGGER IF EXISTS trigger_compute_env_vars_updated_at ON compute_env_vars;
CREATE TRIGGER trigger_compute_env_vars_updated_at
    BEFORE UPDATE ON compute_env_vars
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Duplicate-within-a-level is a DB-level violation (surfaced as 409). NULL
-- scope_ref (platform) is coalesced to '' so two platform rows with the same
-- key still collide.
CREATE UNIQUE INDEX IF NOT EXISTS uq_compute_env_vars_scope_key
    ON compute_env_vars (scope_level, COALESCE(scope_ref, ''), key);

CREATE INDEX IF NOT EXISTS idx_compute_env_vars_scope
    ON compute_env_vars (scope_level, scope_ref);

-- Metadata-only audit trail for env-var mutations. NO previous values (uniform
-- rule so a mislabeled secret can never leak into history). Retention is a
-- Helm value applied by a periodic purge.
CREATE TABLE IF NOT EXISTS compute_env_var_audit (
    id BIGSERIAL PRIMARY KEY,
    actor_id UUID REFERENCES users(id) ON DELETE SET NULL,
    action VARCHAR(16) NOT NULL,             -- created | updated | deleted
    scope_level env_scope_level NOT NULL,
    scope_ref VARCHAR(512),
    key VARCHAR(128) NOT NULL,
    type env_var_type NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_compute_env_var_audit_scope
    ON compute_env_var_audit (scope_level, scope_ref, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_compute_env_var_audit_created
    ON compute_env_var_audit USING BRIN(created_at);

-- User SSH public keys for workspace access. Injected into a development
-- Runtime's ~/.ssh/authorized_keys (owner's keys only in v1). Distinct from
-- Forgejo git keys — these never reach the forge.
CREATE TABLE IF NOT EXISTS compute_workspace_ssh_keys (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name VARCHAR(100) NOT NULL,
    public_key TEXT NOT NULL,
    -- "SHA256:<base64-no-padding>", matches `ssh-keygen -lf` output
    fingerprint VARCHAR(64) NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT uq_ws_ssh_keys_user_fingerprint UNIQUE (user_id, fingerprint)
);

CREATE INDEX IF NOT EXISTS idx_ws_ssh_keys_user
    ON compute_workspace_ssh_keys (user_id);

-- ============================================================================
-- HELPER FUNCTIONS
-- ============================================================================

-- Resolve a user's effective access to a workspace.
-- Returns the highest access level the user has across:
--   1. ownership (implicit admin)
--   2. super_admin role (implicit admin)
--   3. per-workspace group grants
-- Returns NULL if the user has no access.
CREATE OR REPLACE FUNCTION resolve_workspace_access(
    p_user_id UUID,
    p_workspace_id UUID
)
RETURNS workspace_access_level AS $$
DECLARE
    v_owner_id UUID;
    v_super BOOLEAN;
    v_group_level workspace_access_level;
BEGIN
    SELECT owner_id INTO v_owner_id
    FROM compute_workspaces
    WHERE id = p_workspace_id;

    IF NOT FOUND THEN
        RETURN NULL;
    END IF;

    IF v_owner_id = p_user_id THEN
        RETURN 'admin'::workspace_access_level;
    END IF;

    SELECT COALESCE(bool_or(r.name = 'super_admin'), FALSE)
    INTO v_super
    FROM users u
    LEFT JOIN roles r ON r.id = u.role_id
    WHERE u.id = p_user_id;

    IF v_super THEN
        RETURN 'admin'::workspace_access_level;
    END IF;

    SELECT MAX(cwa.access_level::text)::workspace_access_level
    INTO v_group_level
    FROM compute_workspace_access cwa
    JOIN user_groups ug ON ug.group_id = cwa.group_id
    WHERE cwa.workspace_id = p_workspace_id
      AND ug.user_id = p_user_id;

    RETURN v_group_level;
END;
$$ LANGUAGE plpgsql STABLE;

-- ============================================================================
-- Extend api_endpoint_policies.module CHECK constraint
-- ============================================================================

-- Keep valid_module aligned with models.auth.Module. Idempotent: each
-- migration rewrites the constraint, so later modules appending to this
-- list must run in order.
ALTER TABLE api_endpoint_policies DROP CONSTRAINT IF EXISTS valid_module;
ALTER TABLE api_endpoint_policies ADD CONSTRAINT valid_module CHECK (module IN (
    'catalog', 'ingestion', 'wrangling', 'query', 'bi',
    'logs', 'scheduler', 'configurations', 'user_management',
    'functions', 'gists', 'shield',
    'workspaces', 'compute'
));

-- ============================================================================
-- FEATURE FLAGS
-- ============================================================================

INSERT INTO feature_flags (flag_key, enabled, description)
VALUES ('workspaces_enabled', FALSE, 'Enable Workspaces (Compute) module for provisioning developer notebooks')
ON CONFLICT (flag_key) DO NOTHING;

INSERT INTO feature_flags (flag_key, enabled, description)
VALUES ('compute_admin_enabled', FALSE, 'Enable Compute admin console (runtime/package/template management)')
ON CONFLICT (flag_key) DO NOTHING;

-- ============================================================================
-- SEED BUILTIN RUNTIMES
-- ============================================================================

-- Slugs here match the Dockerfile directory names under docker/compute-runtimes/.
-- Images point at the Forgejo OCI registry (git.atom.splittingatom.io); the
-- legacy localhost:30500 in-cluster registry is retired. The registry host is
-- still overridable per-deployment via COMPUTE_IMAGE_REGISTRY.
--
-- Langflow, n8n, opencode and the Claude Code workspace are no longer seeded
-- (CAT-403): agents run in Kaiju. Existing installs retire their rows with
-- migrations/retire_agent_containers.sql.
INSERT INTO compute_runtimes (slug, name, description, image, app_port, source_type, status)
VALUES
    ('jupyterlab',  'JupyterLab (Python 3.12)', 'JupyterLab with Python 3.12 and sshd',
        'git.atom.splittingatom.io/catalyst-containers/workspace-jupyterlab:latest',
        8888, 'builtin', 'ready'),
    ('code-server', 'VS Code (code-server)',     'Browser-based VS Code with sshd',
        'git.atom.splittingatom.io/catalyst-containers/workspace-code-server:latest',
        8080, 'builtin', 'ready'),
    ('marimo',      'Marimo Notebook',           'Marimo reactive notebook (Python 3.12)',
        'git.atom.splittingatom.io/catalyst-containers/workspace-marimo:latest',
        2718, 'builtin', 'ready')
ON CONFLICT (slug) DO NOTHING;

-- Run-from-repo Application runners (supported_types: application only) —
-- mirror of docker/supabase/migrations/run_from_repo_apps.sql for fresh installs.
INSERT INTO compute_runtimes (slug, name, description, image, app_port, source_type, status, supported_types)
VALUES
    ('python-app', 'Python App',
        'Generic Python application runner — runs a repo script (Streamlit / Flask / Django / plain Python) with automatic dependency install',
        'git.atom.splittingatom.io/catalyst-containers/workspace-python-app:latest',
        8501, 'builtin', 'ready', ARRAY['application']::runtime_type[]),
    ('node-app', 'Node.js App',
        'Generic Node.js application runner — npm install, then run a repo script',
        'git.atom.splittingatom.io/catalyst-containers/workspace-node-app:latest',
        3000, 'builtin', 'ready', ARRAY['application']::runtime_type[])
ON CONFLICT (slug) DO NOTHING;

-- AutoML Studio (mirror of docker/supabase/migrations/automl_studio_container.sql
-- for fresh installs). supports_pause = false: uvicorn runs as pid 1.
INSERT INTO compute_runtimes (slug, name, description, image, app_port, source_type, status, supported_types, supports_pause)
VALUES
    ('automl-studio', 'AutoML Studio',
        'No-code model building for this project — drop in a CSV or pick a Feature Store dataset, train an XGBoost model in the workload, save artifacts to the repo /models folder, and deploy to Model Serving',
        'git.atom.splittingatom.io/catalyst-containers/workspace-automl-studio:latest',
        8000, 'builtin', 'ready', ARRAY['application']::runtime_type[], FALSE)
ON CONFLICT (slug) DO NOTHING;

-- Catalyst Agent (Pi) — mirror of docker/supabase/migrations/catalyst_agent_pi_container.sql
-- for fresh installs (spec fc2ee8af). supported_types = {agent}: no editor, no ingress.
INSERT INTO compute_runtimes (slug, name, description, image, app_port, source_type, status, supported_types, supports_pause)
VALUES
    ('catalyst-agent-pi', 'Catalyst Agent (Pi)',
        'Conversational Catalyst Agent — one Pi RPC pod per user and workspace, lake access via the platform MCP server, driver-enforced approvals',
        'git.atom.splittingatom.io/catalyst-containers/workspace-catalyst-agent-pi:latest',
        8099, 'builtin', 'ready', ARRAY['agent']::runtime_type[], FALSE)
ON CONFLICT (slug) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE compute_workspaces IS
    'Developer workspaces provisioned on Kubernetes. One namespace per workspace.';
COMMENT ON TABLE compute_runtimes IS
    'Container images used as workspace runtimes (JupyterLab, code-server, etc.).';
COMMENT ON TABLE compute_packages IS
    'Named Python package bundles installed into workspaces via init containers.';
COMMENT ON TABLE compute_templates IS
    'Preset workspace configurations (runtime + resources + optional package/repo).';
COMMENT ON TABLE compute_workspace_access IS
    'Per-workspace group-based access grants (GBAC overlay on top of ownership).';
COMMENT ON TABLE compute_builds IS
    'History of Kaniko runtime image builds.';
COMMENT ON TABLE compute_audit_log IS
    'Audit trail for compute module actions (create/start/stop/delete/build).';

-- ===========================================================================
-- REACTIONS (spec 0caa3c5e P2) — the event→agent wire. Distinct from the
-- legacy `reactors`/`workloads` remote-execution tables.
-- ===========================================================================
CREATE TABLE IF NOT EXISTS reactions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            VARCHAR(200) NOT NULL,
    description     TEXT,
    status          VARCHAR(16) NOT NULL DEFAULT 'draft',   -- draft|armed|disarmed|tripped
    disarmed_reason TEXT,
    match           JSONB NOT NULL,
    dispatch        JSONB NOT NULL,
    guardrails      JSONB NOT NULL DEFAULT '{}'::jsonb,
    spawn_count     BIGINT NOT NULL DEFAULT 0,
    last_triggered_at TIMESTAMPTZ,
    owner_id        UUID NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_reactions_status ON reactions(status);
CREATE INDEX IF NOT EXISTS idx_reactions_owner  ON reactions(owner_id);
COMMENT ON TABLE reactions IS
    'Event-triggered agent Reactions (when event → wake agent with prompt, under guardrails).';

-- ===========================================================================
-- APPLICATION DEPLOY ATTEMPTS (CAT-390) — mirrors migrations/app_deploys.sql.
-- ===========================================================================
CREATE TABLE IF NOT EXISTS compute_app_deploys (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id  UUID NOT NULL REFERENCES compute_workspaces(id) ON DELETE CASCADE,
    kind          VARCHAR(16) NOT NULL DEFAULT 'deploy',   -- deploy|rollback
    ref           TEXT NOT NULL,
    status        VARCHAR(16) NOT NULL DEFAULT 'queued',   -- queued|running|succeeded|failed
    step          VARCHAR(16) NOT NULL DEFAULT 'queued',   -- queued|fetch|install|checkout|restart|start|done
    commit_sha    TEXT,                                    -- set once the checkout succeeded
    previous_sha  TEXT,                                    -- what was running when the deploy began
    reason        TEXT,                                    -- why it failed, in plain words
    log_tail      TEXT,                                    -- last lines of the failed step's output
    requested_by  UUID,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),      -- heartbeat while queued|running
    finished_at   TIMESTAMPTZ
);

-- One deploy at a time per application.
CREATE UNIQUE INDEX IF NOT EXISTS uq_compute_app_deploys_active
    ON compute_app_deploys(workspace_id) WHERE status IN ('queued', 'running');
CREATE INDEX IF NOT EXISTS idx_compute_app_deploys_workspace
    ON compute_app_deploys(workspace_id, created_at DESC);

COMMENT ON TABLE compute_app_deploys IS
    'One row per Application Runtime deploy or rollback attempt: status, current step, failure reason and log tail (CAT-390).';

-- ===========================================================================
-- DEPLOYMENTS PAGE (CAT-400) — mirrors migrations/deployments_page.sql.
-- ===========================================================================
-- client, agent and conversation are what the caller said about itself
-- (core/compute/deploy_origin.py): shown as reported, never used to decide.
ALTER TABLE compute_app_deploys ADD COLUMN IF NOT EXISTS client       VARCHAR(100);
ALTER TABLE compute_app_deploys ADD COLUMN IF NOT EXISTS agent        VARCHAR(200);
ALTER TABLE compute_app_deploys ADD COLUMN IF NOT EXISTS conversation VARCHAR(200);
-- How the caller signed in, established by the platform:
-- session | api_key | app_key | mcp:<client id>
ALTER TABLE compute_app_deploys ADD COLUMN IF NOT EXISTS connection   VARCHAR(300);

CREATE TABLE IF NOT EXISTS compute_app_use (
    workspace_id   UUID PRIMARY KEY REFERENCES compute_workspaces(id) ON DELETE CASCADE,
    last_opened_at TIMESTAMPTZ,   -- by its owner, while private
    private_since  TIMESTAMPTZ    -- when it was last made private; NULL = not changed
);

-- From when on uses are recorded without a gap. Without it "never opened"
-- could not be told from "not recorded".
CREATE TABLE IF NOT EXISTS compute_use_tracking (
    source  VARCHAR(32) PRIMARY KEY,
    since   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
