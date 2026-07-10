-- ============================================================================
-- MIGRATION: Runtime versioning
-- ============================================================================
-- Adds first-class "versions" to compute runtimes. Each successful build
-- becomes an immutable, re-launchable version with a unique image tag.
-- A runtime has one "active" version which is the default for new workspaces;
-- workspaces may optionally pin to a specific version.
-- ============================================================================

SET search_path TO public;

-- ---------------------------------------------------------------------------
-- compute_builds: make each build a version
-- ---------------------------------------------------------------------------

ALTER TABLE compute_builds
    ADD COLUMN IF NOT EXISTS version_number INTEGER;

ALTER TABLE compute_builds
    ADD COLUMN IF NOT EXISTS image_tag VARCHAR(255);

ALTER TABLE compute_builds
    ADD COLUMN IF NOT EXISTS dockerfile TEXT;

ALTER TABLE compute_builds
    ADD COLUMN IF NOT EXISTS note TEXT;

-- Backfill version_number: number builds per runtime by started_at.
WITH ordered AS (
    SELECT id, ROW_NUMBER() OVER (
        PARTITION BY runtime_id ORDER BY started_at, id
    ) AS seq
    FROM compute_builds
)
UPDATE compute_builds b
SET version_number = ordered.seq
FROM ordered
WHERE b.id = ordered.id
  AND b.version_number IS NULL;

-- Backfill image_tag: legacy builds all used :latest — retain that so existing
-- workspaces keep working.
UPDATE compute_builds
SET image_tag = 'latest'
WHERE image_tag IS NULL;

CREATE INDEX IF NOT EXISTS idx_compute_builds_version
    ON compute_builds(runtime_id, version_number DESC);

-- ---------------------------------------------------------------------------
-- compute_runtimes: track the active version
-- ---------------------------------------------------------------------------

ALTER TABLE compute_runtimes
    ADD COLUMN IF NOT EXISTS active_version_id UUID
        REFERENCES compute_builds(id) ON DELETE SET NULL;

-- Backfill active_version_id to the most recent COMPLETE build per runtime.
WITH latest AS (
    SELECT DISTINCT ON (runtime_id) runtime_id, id
    FROM compute_builds
    WHERE status = 'complete'
    ORDER BY runtime_id, started_at DESC, id DESC
)
UPDATE compute_runtimes r
SET active_version_id = latest.id
FROM latest
WHERE r.id = latest.runtime_id
  AND r.active_version_id IS NULL;

-- ---------------------------------------------------------------------------
-- compute_workspaces: optional version pin
-- ---------------------------------------------------------------------------

ALTER TABLE compute_workspaces
    ADD COLUMN IF NOT EXISTS runtime_version_id UUID
        REFERENCES compute_builds(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_compute_workspaces_runtime_version
    ON compute_workspaces(runtime_version_id);

-- ---------------------------------------------------------------------------
-- Seed builtin Dockerfiles
-- ---------------------------------------------------------------------------
-- Builtin runtimes ship with Dockerfiles under docker/compute-runtimes/<slug>/.
-- Storing a copy in the DB so admins can edit and rebuild them.
-- Only seeds when dockerfile is NULL — won't overwrite custom edits on re-run.

UPDATE compute_runtimes
SET dockerfile = $BUILTIN_JUPYTERLAB$
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
        curl git build-essential openssh-server gosu && \
    rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir jupyterlab

# Configure SSH: password auth disabled by default, enabled at runtime when
# WORKSPACE_SSH_PASSWORD is provided by the per-workspace k8s Secret.
RUN mkdir -p /var/run/sshd && \
    sed -i 's/#PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config && \
    sed -i 's/#PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config && \
    ssh-keygen -A

RUN useradd -m -s /bin/bash -u 1000 workspace && passwd -l workspace

WORKDIR /home/workspace

EXPOSE 8888 22
$BUILTIN_JUPYTERLAB$
WHERE slug = 'jupyterlab' AND dockerfile IS NULL;

-- Note: other builtin Dockerfiles (code-server, marimo, langflow, claude-code)
-- are seeded by the bootstrap import script rather than inline here, because
-- the docker/compute-runtimes/*/Dockerfile sources may exceed what's
-- convenient to embed in SQL. If the dockerfile column is NULL for a
-- builtin, the UI renders a hint to paste the file content.
