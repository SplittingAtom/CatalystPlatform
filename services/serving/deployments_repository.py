"""Persistence for Model Deployments and their append-only deploy history.

One deployment per model (UNIQUE model_id). The deployment row tracks the
pointer to the version being served (``active_version_id``) and the compute
runtime serving it (``runtime_id``); the state machine is
Deploying -> Healthy | Failed, plus Promoting (surge) and Idle/Stopped
(hibernate) — D14-D16.
"""

from __future__ import annotations

import logging
from typing import Any, Optional
from uuid import uuid4

from core.base_repository import BaseRepository
from services.serving.repository import AUTH_MODES, DEPLOYMENT_STATUSES

logger = logging.getLogger(__name__)


class DeploymentsRepository(BaseRepository):

    def create_deployment(
        self, *, model_id: str, auth_mode: str, resource_profile: str,
        created_by: str,
    ) -> dict[str, Any]:
        if auth_mode not in AUTH_MODES:
            raise ValueError(f"invalid auth mode: {auth_mode}")
        with self._get_cursor() as cursor:
            cursor.execute(
                """INSERT INTO serving.deployments
                   (id, model_id, auth_mode, resource_profile, created_by)
                   VALUES (%s,%s,%s,%s,%s)
                   RETURNING *""",
                (str(uuid4()), model_id, auth_mode, resource_profile, created_by),
            )
            return dict(cursor.fetchone())

    def get_by_model(self, model_id: str) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT * FROM serving.deployments
                   WHERE model_id = %s AND deleted_at IS NULL""", (model_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def get(self, deployment_id: str) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM serving.deployments WHERE id = %s", (deployment_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def list_for_project(self, workspace: str, project: str) -> list[dict[str, Any]]:
        """Deployments joined with their model row (tile listing)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT d.*, m.workspace, m.project, m.name, m.slug,
                          v.version AS active_version
                   FROM serving.deployments d
                   JOIN serving.models m ON m.id = d.model_id
                   LEFT JOIN serving.model_versions v ON v.id = d.active_version_id
                   WHERE m.workspace = %s AND m.project = %s
                     AND d.deleted_at IS NULL
                   ORDER BY d.created_at""",
                (workspace, project),
            )
            return [dict(r) for r in cursor.fetchall()]

    def list_all_for_router(self) -> list[dict[str, Any]]:
        """Router config snapshot: every deployment with its path parts,
        active version metadata, and target URL."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT d.id, d.model_id, d.runtime_id, d.runtime_url,
                          d.status, d.auth_mode, d.logging_enabled,
                          d.sampling_pct, m.workspace, m.project, m.slug,
                          v.version AS active_version, v.flavor, v.signature
                   FROM serving.deployments d
                   JOIN serving.models m ON m.id = d.model_id
                   LEFT JOIN serving.model_versions v ON v.id = d.active_version_id
                   WHERE d.deleted_at IS NULL"""
            )
            return [dict(r) for r in cursor.fetchall()]

    def count_for_workspace(self, workspace: str) -> int:
        """Quota input: deployments (not pods — surge never trips it), D16."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT COUNT(*) AS n
                   FROM serving.deployments d
                   JOIN serving.models m ON m.id = d.model_id
                   WHERE m.workspace = %s AND d.deleted_at IS NULL""",
                (workspace,),
            )
            return int(cursor.fetchone()["n"])

    def set_status(
        self, deployment_id: str, *, status: str, status_message: str = "",
    ) -> Optional[dict[str, Any]]:
        if status not in DEPLOYMENT_STATUSES:
            raise ValueError(f"invalid deployment status: {status}")
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.deployments
                   SET status = %s, status_message = %s, updated_at = now()
                   WHERE id = %s RETURNING *""",
                (status, status_message, deployment_id),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def point_at(
        self, deployment_id: str, *, version_id: str, runtime_id: str,
        runtime_url: str, status: str = "healthy",
    ) -> Optional[dict[str, Any]]:
        """Atomically flip the served version + runtime (the promote 'traffic
        flip' — the router picks this up via its config cache)."""
        if status not in DEPLOYMENT_STATUSES:
            raise ValueError(f"invalid deployment status: {status}")
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.deployments
                   SET active_version_id = %s, runtime_id = %s, runtime_url = %s,
                       status = %s, status_message = '', updated_at = now()
                   WHERE id = %s RETURNING *""",
                (version_id, runtime_id, runtime_url, status, deployment_id),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def update_settings(
        self, deployment_id: str, *, auth_mode: Optional[str] = None,
        public_confirmed_by: Optional[str] = None,
        logging_enabled: Optional[bool] = None,
        sampling_pct: Optional[int] = None,
        hibernate_enabled: Optional[bool] = None,
        mcp_enabled: Optional[bool] = None,
    ) -> Optional[dict[str, Any]]:
        if auth_mode is not None and auth_mode not in AUTH_MODES:
            raise ValueError(f"invalid auth mode: {auth_mode}")
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.deployments
                   SET auth_mode = COALESCE(%s, auth_mode),
                       public_confirmed_by = CASE
                           WHEN %s IS NOT NULL THEN %s
                           ELSE public_confirmed_by END,
                       public_confirmed_at = CASE
                           WHEN %s IS NOT NULL THEN now()
                           ELSE public_confirmed_at END,
                       logging_enabled = COALESCE(%s, logging_enabled),
                       sampling_pct = COALESCE(%s, sampling_pct),
                       hibernate_enabled = COALESCE(%s, hibernate_enabled),
                       mcp_enabled = COALESCE(%s, mcp_enabled),
                       updated_at = now()
                   WHERE id = %s RETURNING *""",
                (auth_mode, public_confirmed_by, public_confirmed_by,
                 public_confirmed_by, logging_enabled, sampling_pct,
                 hibernate_enabled, mcp_enabled, deployment_id),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def soft_delete(self, deployment_id: str) -> None:
        """Tombstone (deploy history is retained forever — D15)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.deployments
                   SET deleted_at = now(), status = 'stopped', updated_at = now()
                   WHERE id = %s""", (deployment_id,))

    # -- deploy history (append-only, retained forever — D15) --------------

    def history_start(
        self, *, deployment_id: str, version_id: Optional[str], version: Optional[int],
        action: str, actor: str, runtime_id: Optional[str] = None,
    ) -> dict[str, Any]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """INSERT INTO serving.deploy_history
                   (id, deployment_id, version_id, version, action, status,
                    actor, runtime_id)
                   VALUES (%s,%s,%s,%s,%s,'started',%s,%s)
                   RETURNING *""",
                (str(uuid4()), deployment_id, version_id, version, action,
                 actor, runtime_id),
            )
            return dict(cursor.fetchone())

    def history_set_runtime(self, history_id: str, runtime_id: str) -> None:
        """Stamp the provisioned runtime as soon as it exists, so an
        interrupted deploy (or a deployment deleted mid-flight) can always
        find and tear down its pod."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE serving.deploy_history SET runtime_id = %s WHERE id = %s",
                (runtime_id, history_id),
            )

    def inflight_runtime_ids(self, deployment_id: str) -> list[str]:
        """Runtimes provisioned by history rows still in 'started'."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT runtime_id FROM serving.deploy_history
                   WHERE deployment_id = %s AND status = 'started'
                     AND runtime_id IS NOT NULL""",
                (deployment_id,),
            )
            return [r["runtime_id"] for r in cursor.fetchall()]

    def history_finish(
        self, history_id: str, *, status: str, message: str = "",
        runtime_id: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        if status not in {"succeeded", "failed", "aborted"}:
            raise ValueError(f"invalid history status: {status}")
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.deploy_history
                   SET status = %s, message = %s,
                       runtime_id = COALESCE(%s, runtime_id),
                       finished_at = now()
                   WHERE id = %s RETURNING *""",
                (status, message, runtime_id, history_id),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def list_history(self, deployment_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT h.*, v.version AS version_number
                   FROM serving.deploy_history h
                   LEFT JOIN serving.model_versions v ON v.id = h.version_id
                   WHERE h.deployment_id = %s
                   ORDER BY h.started_at DESC LIMIT %s""",
                (deployment_id, limit),
            )
            return [dict(r) for r in cursor.fetchall()]
