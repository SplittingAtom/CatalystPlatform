-- Model Serving (spec fb278c86 · Phase 1).
--
-- Lights up `type: model`: one MLServer pod per Model Deployment, provisioned
-- by compute, headless, sealed by NetworkPolicy to serving-router-only
-- ingress. The catalyst-mlserver Container pulls its pinned model version
-- from the serving control plane at startup (no S3 credentials in pods).
--
-- Idempotent; applied by hand against the live App DB (compute schema):
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < model_runtime_type.sql
SET search_path TO compute, public;

-- 'model' joins the runtime_type enum (kept in lockstep with
-- docker/supabase/init/18-compute-schema.sql for fresh installs).
ALTER TYPE runtime_type ADD VALUE IF NOT EXISTS 'model';

-- Register the MLServer engine Container. supports_pause = false: MLServer
-- runs as pid 1, so SIGSTOP-from-inside cannot freeze it (spec e9523fa8 D12);
-- Model Deployments hibernate via stop/start instead.
INSERT INTO compute_runtimes (slug, name, description, image, app_port, source_type, status, supported_types, supports_pause)
VALUES
    ('catalyst-mlserver', 'MLServer (Model Serving)',
        'Embedded inference engine for Model Deployments — pulls the pinned model version at startup and serves the V2 inference protocol (xgboost / sklearn / lightgbm / fenced pyfunc)',
        'git.atom.splittingatom.io/catalyst-containers/catalyst-mlserver:latest',
        8080, 'builtin', 'ready', ARRAY['model']::runtime_type[], FALSE)
ON CONFLICT (slug) DO UPDATE
    SET supported_types = EXCLUDED.supported_types,
        name            = EXCLUDED.name,
        description     = EXCLUDED.description,
        image           = EXCLUDED.image,
        app_port        = EXCLUDED.app_port,
        supports_pause  = EXCLUDED.supports_pause,
        status          = EXCLUDED.status;
