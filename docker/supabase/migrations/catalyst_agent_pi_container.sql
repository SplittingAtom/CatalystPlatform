-- Catalyst Agents (spec fc2ee8af, ticket e6cf22fd): register the
-- catalyst-agent-pi Container — the per-(user, workspace) conversational Agent
-- Runtime running Pi in RPC mode behind the foundry-agent-adapter.
--
-- supported_types = {agent} only: no editor surface, no ingress. app_port is
-- the Foundry Agent Protocol port the adapter listens on. The image is built
-- in-cluster by Kaniko from the seeded Dockerfile
-- (docker/compute-runtimes/catalyst-agent-pi/Dockerfile) into the Forgejo
-- registry; `dockerfile` stays NULL here so the compute startup seed (or an
-- explicit PUT /compute/runtimes/{id}/dockerfile) fills it.
--
-- Mirrored in docker/supabase/init/18-compute-schema.sql for fresh installs.
-- Idempotent — safe to re-run.
SET search_path TO compute, public;

INSERT INTO compute_runtimes (slug, name, description, image, app_port, source_type, status, supported_types, supports_pause)
VALUES
    ('catalyst-agent-pi', 'Catalyst Agent (Pi)',
        'Conversational Catalyst Agent — one Pi RPC pod per user and workspace, lake access via the platform MCP server, driver-enforced approvals',
        'git.atom.splittingatom.io/catalyst-containers/workspace-catalyst-agent-pi:latest',
        8099, 'builtin', 'ready', ARRAY['agent']::runtime_type[], FALSE)
ON CONFLICT (slug) DO UPDATE
    SET supported_types = EXCLUDED.supported_types,
        name            = EXCLUDED.name,
        description     = EXCLUDED.description,
        image           = EXCLUDED.image,
        app_port        = EXCLUDED.app_port,
        supports_pause  = EXCLUDED.supports_pause,
        status          = EXCLUDED.status;
