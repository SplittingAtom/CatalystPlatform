"""Persistence for the Model Serving registry (the ``serving`` schema).

The serving control plane owns this schema (models-adapter precedent:
in-code idempotent DDL applied at startup). All SQL is schema-qualified so
resolution never depends on the connection's search_path.

Nouns (spec fb278c86): a *Model* is the registry entry; *Model Versions* are
immutable artifacts; a *Model Deployment* (one per model) is the live Runtime
of type ``model``. Deploy history is append-only and retained forever.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Optional
from uuid import uuid4

from core.base_repository import BaseRepository

logger = logging.getLogger(__name__)

_DDL = """
CREATE SCHEMA IF NOT EXISTS serving;

CREATE TABLE IF NOT EXISTS serving.models (
    id               UUID PRIMARY KEY,
    workspace        TEXT NOT NULL,
    project          TEXT NOT NULL,
    name             TEXT NOT NULL,
    slug             TEXT NOT NULL,
    description      TEXT NOT NULL DEFAULT '',
    created_by       TEXT NOT NULL,
    created_by_email TEXT NOT NULL DEFAULT '',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace, project, slug)
);
CREATE INDEX IF NOT EXISTS idx_serving_models_project
    ON serving.models (workspace, project);

CREATE TABLE IF NOT EXISTS serving.model_versions (
    id                 UUID PRIMARY KEY,
    model_id           UUID NOT NULL REFERENCES serving.models(id) ON DELETE CASCADE,
    version            INT  NOT NULL,
    flavor             TEXT NOT NULL DEFAULT '',
    artifact_key       TEXT NOT NULL,
    artifact_size      BIGINT NOT NULL DEFAULT 0,
    content_sha256     TEXT NOT NULL DEFAULT '',
    signature          JSONB,
    source             TEXT NOT NULL,
    source_detail      JSONB NOT NULL DEFAULT '{}'::jsonb,
    validation_status  TEXT NOT NULL DEFAULT 'pending',
    validation_message TEXT NOT NULL DEFAULT '',
    created_by         TEXT NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (model_id, version)
);

CREATE TABLE IF NOT EXISTS serving.deployments (
    id                  UUID PRIMARY KEY,
    model_id            UUID NOT NULL REFERENCES serving.models(id) ON DELETE CASCADE,
    active_version_id   UUID REFERENCES serving.model_versions(id) ON DELETE SET NULL,
    runtime_id          TEXT,
    runtime_url         TEXT,
    status              TEXT NOT NULL DEFAULT 'deploying',
    status_message      TEXT NOT NULL DEFAULT '',
    auth_mode           TEXT NOT NULL DEFAULT 'api_key',
    public_confirmed_by TEXT,
    public_confirmed_at TIMESTAMPTZ,
    resource_profile    TEXT NOT NULL DEFAULT 'small',
    logging_enabled     BOOLEAN NOT NULL DEFAULT TRUE,
    sampling_pct        INT NOT NULL DEFAULT 100,
    hibernate_enabled   BOOLEAN NOT NULL DEFAULT FALSE,
    mcp_enabled         BOOLEAN NOT NULL DEFAULT TRUE,
    created_by          TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS serving.keys (
    id            UUID PRIMARY KEY,
    deployment_id UUID NOT NULL REFERENCES serving.deployments(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    prefix        TEXT NOT NULL,
    key_hash      TEXT NOT NULL,
    rps_limit     INT NOT NULL DEFAULT 50,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_used_at  TIMESTAMPTZ,
    revoked_at    TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_serving_keys_deployment
    ON serving.keys (deployment_id);
CREATE INDEX IF NOT EXISTS idx_serving_keys_hash
    ON serving.keys (key_hash);

CREATE TABLE IF NOT EXISTS serving.deploy_history (
    id            UUID PRIMARY KEY,
    deployment_id UUID NOT NULL REFERENCES serving.deployments(id) ON DELETE CASCADE,
    version_id    UUID REFERENCES serving.model_versions(id) ON DELETE SET NULL,
    version       INT,
    action        TEXT NOT NULL,
    status        TEXT NOT NULL,
    message       TEXT NOT NULL DEFAULT '',
    actor         TEXT NOT NULL DEFAULT '',
    runtime_id    TEXT,
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_serving_history_deployment
    ON serving.deploy_history (deployment_id, started_at DESC);

-- Instance-bound serving tokens (phase 3, D13): minted by compute at
-- instance spin-up (Gateway-D7 lifecycle), workspace-scoped, hashed at rest.
CREATE TABLE IF NOT EXISTS serving.instance_tokens (
    id            UUID PRIMARY KEY,
    token_hash    TEXT NOT NULL,
    prefix        TEXT NOT NULL,
    workspace     TEXT NOT NULL,
    instance_slug TEXT NOT NULL,
    instance_id   TEXT,
    owner_id      TEXT,
    owner_name    TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at    TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_serving_instance_tokens_hash
    ON serving.instance_tokens (token_hash);

-- Deployments soft-delete (deploy history is retained forever — D15): one
-- LIVE deployment per model, tombstones keep their history rows. The ALTERs
-- migrate the pre-soft-delete shape; fresh installs no-op through them.
ALTER TABLE serving.deployments ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ;
ALTER TABLE serving.deployments DROP CONSTRAINT IF EXISTS deployments_model_id_key;
CREATE UNIQUE INDEX IF NOT EXISTS idx_serving_deployments_live_model
    ON serving.deployments (model_id) WHERE deleted_at IS NULL;

-- The project commit a version's file was read at (CAT-392). NULL for a
-- version that did not come from a resolved commit.
ALTER TABLE serving.model_versions ADD COLUMN IF NOT EXISTS source_commit TEXT;

-- Who can call a deployment (CAT-391). 'workspace' is the behaviour every
-- deployment had before the column existed; 'private' answers only its owner.
-- Same statements as docker/supabase/migrations/serving_private_models.sql.
ALTER TABLE serving.deployments
    ADD COLUMN IF NOT EXISTS access TEXT NOT NULL DEFAULT 'workspace';
ALTER TABLE serving.deployments ADD COLUMN IF NOT EXISTS owner_id TEXT;
UPDATE serving.deployments SET owner_id = created_by WHERE owner_id IS NULL;

-- Where a deploy came from (CAT-400). client, agent and conversation are what
-- the caller said about itself (core/compute/deploy_origin.py): shown as
-- reported, never used to decide. connection is how it signed in.
ALTER TABLE serving.deploy_history ADD COLUMN IF NOT EXISTS client TEXT;
ALTER TABLE serving.deploy_history ADD COLUMN IF NOT EXISTS agent TEXT;
ALTER TABLE serving.deploy_history ADD COLUMN IF NOT EXISTS conversation TEXT;
ALTER TABLE serving.deploy_history ADD COLUMN IF NOT EXISTS connection TEXT;

-- When a deployment was last called, and by which Runtimes, as the serving
-- router reports it every minute (CAT-400). use_tracking says from when on
-- that is complete: without it "never called" could not be told from "not
-- recorded".
CREATE TABLE IF NOT EXISTS serving.deployment_use (
    deployment_id  UUID PRIMARY KEY REFERENCES serving.deployments(id) ON DELETE CASCADE,
    last_called_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS serving.deployment_callers (
    deployment_id  UUID NOT NULL REFERENCES serving.deployments(id) ON DELETE CASCADE,
    instance_id    TEXT NOT NULL,
    last_called_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (deployment_id, instance_id)
);
CREATE TABLE IF NOT EXISTS serving.use_tracking (
    source  TEXT PRIMARY KEY,
    since   TIMESTAMPTZ NOT NULL DEFAULT now(),
    seen_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Deleting a model deletes its versions, and the two references to a version
-- below had no ON DELETE action, so the delete failed for any model that was
-- ever deployed: "update or delete on table model_versions violates foreign
-- key constraint deploy_history_version_id_fkey" (CAT-411). Databases created
-- before this get the constraints replaced once; the check makes it a no-op
-- afterwards, and on a fresh install. Deploy history keeps its own ``version``
-- number column, so a NULL version_id loses nothing.
DO $$
DECLARE
    fk RECORD;
BEGIN
    FOR fk IN
        SELECT * FROM (VALUES
            ('deployments', 'active_version_id', 'deployments_active_version_id_fkey'),
            ('deploy_history', 'version_id', 'deploy_history_version_id_fkey')
        ) AS t(tbl, col, con)
    LOOP
        IF EXISTS (
            SELECT 1 FROM pg_constraint
            WHERE conrelid = format('serving.%I', fk.tbl)::regclass
              AND conname = fk.con AND contype = 'f' AND confdeltype <> 'n'
        ) THEN
            EXECUTE format(
                'ALTER TABLE serving.%I DROP CONSTRAINT %I, '
                'ADD CONSTRAINT %I FOREIGN KEY (%I) '
                'REFERENCES serving.model_versions(id) ON DELETE SET NULL',
                fk.tbl, fk.con, fk.con, fk.col);
        END IF;
    END LOOP;
END $$;
"""

VALIDATION_STATUSES = {"pending", "validating", "valid", "rejected"}
DEPLOYMENT_STATUSES = {"deploying", "healthy", "failed", "promoting", "idle", "stopped"}
AUTH_MODES = {"api_key", "public"}
# Who can call a deployment (CAT-391). The router treats every value other
# than "workspace" as private, so a new value is closed until it is taught.
ACCESS_WORKSPACE = "workspace"
ACCESS_PRIVATE = "private"
ACCESS_LEVELS = {ACCESS_WORKSPACE, ACCESS_PRIVATE}
VERSION_SOURCES = {"upload", "repo", "runtime_pv", "forgejo_package"}


class ModelInUseError(Exception):
    """The model cannot be deleted yet; the message says why."""


class ServingRepository(BaseRepository):
    """Models + versions. Deployments/keys/history have their own repos."""

    def ensure_schema(self) -> None:
        with self._get_cursor() as cursor:
            cursor.execute(_DDL)

    # -- models ------------------------------------------------------------

    def create_model(
        self, *, workspace: str, project: str, name: str, slug: str,
        description: str, created_by: str, created_by_email: str,
    ) -> dict[str, Any]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """INSERT INTO serving.models
                   (id, workspace, project, name, slug, description,
                    created_by, created_by_email)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                   RETURNING *""",
                (str(uuid4()), workspace, project, name, slug, description,
                 created_by, created_by_email),
            )
            return dict(cursor.fetchone())

    def list_models(self, workspace: str, project: str) -> list[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT * FROM serving.models
                   WHERE workspace = %s AND project = %s
                   ORDER BY created_at""",
                (workspace, project),
            )
            return [dict(r) for r in cursor.fetchall()]

    def get_model(self, workspace: str, project: str, slug: str) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT * FROM serving.models
                   WHERE workspace = %s AND project = %s AND slug = %s""",
                (workspace, project, slug),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_model_by_id(self, model_id: str) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute("SELECT * FROM serving.models WHERE id = %s", (model_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def delete_model(
        self, model_id: str, *,
        remove_files: Optional[Callable[[], Any]] = None,
    ) -> bool:
        """Delete a model with everything recorded about it: its versions,
        its removed (stopped) deployments, their keys and deploy history.

        One transaction that holds the model row locked, so no version or
        deployment can be added while it runs:

        1. Refused (``ModelInUseError``) while the model has a deployment that
           was not removed, or while a container of a removed deployment still
           exists: the deploy history is the only record of that container.
        2. ``remove_files`` removes the model's files. If it raises, nothing
           is deleted here: the rows stay, so the delete can be repeated.
        3. The rows are deleted.

        False when the model is already gone.
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT id FROM serving.models WHERE id = %s FOR UPDATE",
                (model_id,))
            if cursor.fetchone() is None:
                return False
            cursor.execute(
                """SELECT 1 FROM serving.deployments
                   WHERE model_id = %s AND deleted_at IS NULL""", (model_id,))
            if cursor.fetchone() is not None:
                raise ModelInUseError(
                    "this model has a live deployment; delete the deployment first")
            cursor.execute(
                """SELECT DISTINCT w.id::text AS runtime_id
                   FROM serving.deployments d
                   LEFT JOIN serving.deploy_history h ON h.deployment_id = d.id
                   JOIN compute.compute_workspaces w
                     ON w.id::text IN (d.runtime_id, h.runtime_id)
                   WHERE d.model_id = %s
                     AND w.status::text NOT IN ('terminating', 'terminated')
                   ORDER BY 1""",
                (model_id,))
            leftover = [r["runtime_id"] for r in cursor.fetchall()]
            if leftover:
                raise ModelInUseError(
                    "a container of this model's removed deployment still "
                    f"exists (Runtime {', '.join(leftover)}); remove it, then "
                    "delete the model again")
            if remove_files is not None:
                remove_files()
            cursor.execute("DELETE FROM serving.models WHERE id = %s", (model_id,))
            return True

    # -- versions ----------------------------------------------------------

    def next_version_number(self, model_id: str) -> int:
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 AS next"
                " FROM serving.model_versions WHERE model_id = %s",
                (model_id,),
            )
            return int(cursor.fetchone()["next"])

    def create_version(
        self, *, model_id: str, version: int, flavor: str, artifact_key: str,
        artifact_size: int, content_sha256: str, signature: Optional[str],
        source: str, source_detail: str, validation_status: str,
        validation_message: str, created_by: str,
        source_commit: Optional[str] = None,
    ) -> dict[str, Any]:
        if source not in VERSION_SOURCES:
            raise ValueError(f"invalid version source: {source}")
        if validation_status not in VALIDATION_STATUSES:
            raise ValueError(f"invalid validation status: {validation_status}")
        with self._get_cursor() as cursor:
            cursor.execute(
                """INSERT INTO serving.model_versions
                   (id, model_id, version, flavor, artifact_key, artifact_size,
                    content_sha256, signature, source, source_detail,
                    validation_status, validation_message, created_by,
                    source_commit)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   RETURNING *""",
                (str(uuid4()), model_id, version, flavor, artifact_key,
                 artifact_size, content_sha256, signature, source, source_detail,
                 validation_status, validation_message, created_by,
                 source_commit),
            )
            return dict(cursor.fetchone())

    def list_versions(self, model_id: str) -> list[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT * FROM serving.model_versions
                   WHERE model_id = %s ORDER BY version DESC""",
                (model_id,),
            )
            return [dict(r) for r in cursor.fetchall()]

    def get_version(self, model_id: str, version: int) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT * FROM serving.model_versions
                   WHERE model_id = %s AND version = %s""",
                (model_id, version),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_version_by_id(self, version_id: str) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM serving.model_versions WHERE id = %s", (version_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def set_validation(
        self, version_id: str, *, status: str, message: str = "",
        flavor: Optional[str] = None, signature: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Record a validation outcome (and any metadata the validator
        extracted — flavor/signature stay untouched when None)."""
        if status not in VALIDATION_STATUSES:
            raise ValueError(f"invalid validation status: {status}")
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.model_versions
                   SET validation_status = %s,
                       validation_message = %s,
                       flavor = COALESCE(%s, flavor),
                       signature = COALESCE(%s, signature)
                   WHERE id = %s
                   RETURNING *""",
                (status, message, flavor, signature, version_id),
            )
            row = cursor.fetchone()
            return dict(row) if row else None
