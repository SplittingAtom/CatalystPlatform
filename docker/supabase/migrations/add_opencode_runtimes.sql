-- Register the two opencode agent Container definitions (WS opencode-p12-t2).
--
-- ONE shared image (workspace-opencode) backs both; they differ only by
-- entrypoint, selected at runtime from the injected CATALYST_RUNTIME slug:
--   opencode-tui → opencode TUI over the compute terminal (ttyd, port 7681)
--   opencode-web → opencode serve (HTTP web client, port 4096)
--
-- Idempotent: safe to re-run (ON CONFLICT on the unique slug).
SET search_path TO compute, public;

INSERT INTO compute_runtimes (slug, name, description, image, app_port, source_type, status)
VALUES
    ('opencode-tui', 'opencode (Agent · TUI)',
        'Lake-aware opencode coding agent in a terminal (TUI over the web terminal)',
        'git.atom.splittingatom.io/catalyst-containers/workspace-opencode:latest',
        7681, 'builtin', 'ready'),
    ('opencode-web', 'opencode (Agent · Web)',
        'Lake-aware opencode coding agent, web client (opencode serve)',
        'git.atom.splittingatom.io/catalyst-containers/workspace-opencode:latest',
        4096, 'builtin', 'ready')
ON CONFLICT (slug) DO NOTHING;
