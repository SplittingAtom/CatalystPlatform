-- AutoML Studio (Foundry AutoML).
--
-- Registers the builtin 'automl-studio' Container: a per-project AutoML
-- studio Application workload. Upload a CSV or import a Feature Store view,
-- train an XGBoost model in the container, commit artifacts to the project
-- repo /models, and deploy the model to Catalyst Model Serving.
--
-- Idempotent; applied by hand against the live App DB (compute schema):
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < automl_studio_container.sql
SET search_path TO compute, public;

-- supports_pause = false: uvicorn runs as pid 1, so SIGSTOP-from-inside
-- cannot freeze it (same constraint as catalyst-mlserver, spec e9523fa8 D12).
INSERT INTO compute_runtimes (slug, name, description, image, app_port, source_type, status, supported_types, supports_pause)
VALUES
    ('automl-studio', 'AutoML Studio',
        'No-code model building for this project — drop in a CSV or pick a Feature Store dataset, train an XGBoost model in the workload, save artifacts to the repo /models folder, and deploy to Model Serving',
        'git.atom.splittingatom.io/catalyst-containers/workspace-automl-studio:latest',
        8000, 'builtin', 'ready', ARRAY['application']::runtime_type[], FALSE)
ON CONFLICT (slug) DO UPDATE
    SET supported_types = EXCLUDED.supported_types,
        name            = EXCLUDED.name,
        description     = EXCLUDED.description,
        image           = EXCLUDED.image,
        app_port        = EXCLUDED.app_port,
        supports_pause  = EXCLUDED.supports_pause,
        status          = EXCLUDED.status;
