-- Run-from-repo Application runtimes: generic Python + Node.js app runners.
--
-- Backs the New Workload dialog's "Run from repo" source for type:application.
-- The panel-synthesized app_command (foundry-app-run --ensure ... -- <cmd>)
-- rides the existing WorkspaceCreate app_command/app_port/app_health_path
-- fields (config_source='panel'); these Containers just supply an image with
-- an interpreter + the foundry-app-run dependency bootstrap. Images built by
-- scripts/build-app-runtimes.sh.
--
-- Idempotent; applied by hand against the live App DB (compute schema):
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 < run_from_repo_apps.sql
SET search_path TO compute, public;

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
ON CONFLICT (slug) DO UPDATE
    SET supported_types = EXCLUDED.supported_types,
        name            = EXCLUDED.name,
        description     = EXCLUDED.description,
        image           = EXCLUDED.image,
        app_port        = EXCLUDED.app_port,
        status          = EXCLUDED.status;
