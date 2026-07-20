-- Metadata-only audit trail for env-var mutations (WS spec 2e20b90c, ticket
-- d6e93d6f). NO previous values, ever — a uniform rule so a mislabeled secret
-- can't leak into history. Retention is a Helm value applied by a purge.
-- Idempotent; qualified names (post schema-split).

BEGIN;

CREATE TABLE IF NOT EXISTS compute.compute_env_var_audit (
    id BIGSERIAL PRIMARY KEY,
    actor_id UUID REFERENCES public.users(id) ON DELETE SET NULL,
    action VARCHAR(16) NOT NULL,
    scope_level compute.env_scope_level NOT NULL,
    scope_ref VARCHAR(512),
    key VARCHAR(128) NOT NULL,
    type compute.env_var_type NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_compute_env_var_audit_scope
    ON compute.compute_env_var_audit (scope_level, scope_ref, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_compute_env_var_audit_created
    ON compute.compute_env_var_audit USING BRIN(created_at);

GRANT ALL ON compute.compute_env_var_audit TO supabase;
GRANT USAGE, SELECT ON SEQUENCE compute.compute_env_var_audit_id_seq TO supabase;

COMMIT;
