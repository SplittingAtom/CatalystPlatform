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
from core.compute.deploy_origin import FIELDS, bounded
from core.compute.deployment_audit import find_active_person, insert_audit
from services.serving.use_repository import DeploymentUseMixin
from services.serving.repository import (ACCESS_LEVELS, ACCESS_WORKSPACE,
                                         AUTH_MODES, DEPLOYMENT_STATUSES)

logger = logging.getLogger(__name__)


class DeploymentsRepository(DeploymentUseMixin, BaseRepository):

    def create_deployment(
        self, *, model_id: str, auth_mode: str, resource_profile: str,
        created_by: str, access: str = ACCESS_WORKSPACE,
    ) -> dict[str, Any]:
        """The creator is the owner: the only caller of a private deployment."""
        if auth_mode not in AUTH_MODES:
            raise ValueError(f"invalid auth mode: {auth_mode}")
        if access not in ACCESS_LEVELS:
            raise ValueError(f"invalid access: {access}")
        with self._get_cursor() as cursor:
            cursor.execute(
                """INSERT INTO serving.deployments
                   (id, model_id, auth_mode, resource_profile, created_by,
                    access, owner_id)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)
                   RETURNING *""",
                (str(uuid4()), model_id, auth_mode, resource_profile, created_by,
                 access, created_by),
            )
            return dict(cursor.fetchone())

    def set_access(self, deployment_id: str, access: str) -> Optional[dict[str, Any]]:
        """Change who can call a live deployment (CAT-391).

        Refuses, by returning None, to make a public deployment private: the
        check is in the statement so that a concurrent switch to public cannot
        slip between a read and this write."""
        if access not in ACCESS_LEVELS:
            raise ValueError(f"invalid access: {access}")
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.deployments
                   SET access = %s, updated_at = now()
                   WHERE id = %s AND deleted_at IS NULL
                     AND (%s = 'workspace' OR auth_mode <> 'public')
                   RETURNING *""",
                (access, deployment_id, access),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def transfer_owner(self, deployment_id: str, *, old_owner_id: str, new_owner_id: str,
                       access: str) -> Optional[dict[str, Any]]:
        """Give a live deployment to someone else (CAT-399). None when it
        changed since the caller was authorized (its owner or its access) or a
        deploy is in flight, so an admin's right over a shared deployment
        cannot be used on one just made private."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.deployments
                   SET owner_id = %s, updated_at = now()
                   WHERE id = %s AND deleted_at IS NULL
                     AND COALESCE(owner_id, created_by) = %s AND access = %s
                     AND status NOT IN ('deploying', 'promoting')
                   RETURNING *""",
                (new_owner_id, deployment_id, old_owner_id, access))
            row = cursor.fetchone()
            return dict(row) if row else None

    def log_deployment_audit(self, *, action: str, actor_id: Any,
                             details: dict[str, Any], workspace_id: Any = None) -> None:
        with self._get_cursor() as cursor:
            insert_audit(cursor, action=action, actor_id=actor_id, details=details,
                         workspace_id=workspace_id)

    def find_active_person(self, *, user_id: Any = None,
                           email: Optional[str] = None) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            return find_active_person(cursor, user_id=user_id, email=email)

    def history_outcome(self, history_id: str) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT status, message FROM serving.deploy_history WHERE id = %s",
                (history_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def was_served(self, deployment_id: str, version_id: str) -> bool:
        """Has this deployment served that version before?"""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT 1 FROM serving.deploy_history
                   WHERE deployment_id = %s AND version_id::text = %s
                     AND status = 'succeeded' LIMIT 1""",
                (deployment_id, version_id))
            return cursor.fetchone() is not None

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

    def version_served_by(self, runtime_id: str) -> Optional[dict[str, Any]]:
        """The version a container serves (id, version), or None when no
        deployment points at it."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT v.id, v.version FROM serving.deployments d
                   JOIN serving.model_versions v ON v.id = d.active_version_id
                   WHERE d.runtime_id = %s AND d.deleted_at IS NULL""", (runtime_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def list_all_for_router(self) -> list[dict[str, Any]]:
        """Router config snapshot: every deployment with its path parts,
        active version metadata, and target URL."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT d.id, d.model_id, d.runtime_id, d.runtime_url,
                          d.status, d.auth_mode, d.logging_enabled,
                          d.sampling_pct, d.access,
                          COALESCE(d.owner_id, d.created_by) AS owner_id,
                          m.workspace, m.project, m.slug,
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
                   WHERE id = %s AND deleted_at IS NULL RETURNING *""",
                (status, status_message, deployment_id),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def point_at(
        self, deployment_id: str, *, version_id: str, runtime_id: str,
        runtime_url: str, status: str = "healthy",
    ) -> Optional[dict[str, Any]]:
        """Atomically flip the served version + runtime (the promote 'traffic
        flip' — the router picks this up via its config cache). None when the
        deployment was deleted meanwhile."""
        if status not in DEPLOYMENT_STATUSES:
            raise ValueError(f"invalid deployment status: {status}")
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.deployments
                   SET active_version_id = %s, runtime_id = %s, runtime_url = %s,
                       status = %s, status_message = '', updated_at = now()
                   WHERE id = %s AND deleted_at IS NULL RETURNING *""",
                (version_id, runtime_id, runtime_url, status, deployment_id),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    # -- status check (services/serving/reconciler.py, CAT-383) ------------

    def settle_deleted(self) -> int:
        """Deleted deployments are stopped. Before CAT-383 a deploy still
        running at the delete could write another status over that."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.deployments SET status = 'stopped', updated_at = now()
                   WHERE deleted_at IS NOT NULL AND status <> 'stopped'""")
            return cursor.rowcount

    def list_settled_with_runtime(self) -> list[dict[str, Any]]:
        """Deployments with no deploy in flight, and their container's state
        (``runtime_status`` is NULL when compute has no such Runtime)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT d.id, d.status, d.runtime_id, d.access, d.owner_id,
                          m.workspace, m.project, m.slug,
                          w.status::text AS runtime_status,
                          w.status_message AS runtime_message
                   FROM serving.deployments d
                   JOIN serving.models m ON m.id = d.model_id
                   LEFT JOIN compute.compute_workspaces w ON w.id::text = d.runtime_id
                   WHERE d.deleted_at IS NULL AND d.runtime_id IS NOT NULL
                     AND d.status IN ('healthy', 'stopped', 'failed')"""
            )
            return [dict(r) for r in cursor.fetchall()]

    def list_interrupted(self, older_than_seconds: int) -> list[dict[str, Any]]:
        """Deploys in flight for longer than any watcher lives, with the state
        of the container being replaced and of the new one."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT d.id, d.status, d.runtime_id, d.access, d.owner_id,
                          m.workspace, m.project, m.slug,
                          w.status::text AS runtime_status,
                          w.status_message AS runtime_message,
                          h.id AS history_id, h.action, h.version, h.version_id,
                          h.runtime_id AS new_runtime_id,
                          n.status::text AS new_runtime_status,
                          n.slug AS new_runtime_slug,
                          n.namespace AS new_runtime_namespace
                   FROM serving.deployments d
                   JOIN serving.models m ON m.id = d.model_id
                   LEFT JOIN LATERAL (
                       SELECT * FROM serving.deploy_history
                       WHERE deployment_id = d.id AND status = 'started'
                       ORDER BY started_at DESC LIMIT 1) h ON TRUE
                   LEFT JOIN compute.compute_workspaces w ON w.id::text = d.runtime_id
                   LEFT JOIN compute.compute_workspaces n ON n.id::text = h.runtime_id
                   WHERE d.deleted_at IS NULL
                     AND d.status IN ('deploying', 'promoting')
                     AND COALESCE(h.started_at, d.updated_at)
                         < now() - make_interval(secs => %s)""",
                (older_than_seconds,),
            )
            return [dict(r) for r in cursor.fetchall()]

    def transition(
        self, row: dict[str, Any], *, status: str, status_message: str,
        version_id: Optional[str] = None, runtime_id: Optional[str] = None,
        runtime_url: Optional[str] = None,
    ) -> bool:
        """Change a deployment only if its status and container are still the
        ones in ``row``. False when something else changed it first."""
        if status not in DEPLOYMENT_STATUSES:
            raise ValueError(f"invalid deployment status: {status}")
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.deployments
                   SET status = %s, status_message = %s,
                       active_version_id = COALESCE(%s, active_version_id),
                       runtime_id = COALESCE(%s, runtime_id),
                       runtime_url = COALESCE(%s, runtime_url),
                       updated_at = now()
                   WHERE id = %s AND deleted_at IS NULL AND status = %s
                     AND runtime_id IS NOT DISTINCT FROM %s""",
                (status, status_message, version_id, runtime_id, runtime_url,
                 str(row["id"]), row["status"], row["runtime_id"]),
            )
            return cursor.rowcount == 1

    def leftover_runtime_ids(self, deployment_id: str) -> list[str]:
        """Containers this deployment's deploys created that still exist and
        do not serve it: what an interrupted deploy leaves behind."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT DISTINCT h.runtime_id
                   FROM serving.deploy_history h
                   JOIN serving.deployments d ON d.id = h.deployment_id
                   JOIN compute.compute_workspaces w ON w.id::text = h.runtime_id
                   WHERE h.deployment_id = %s
                     AND h.runtime_id IS DISTINCT FROM d.runtime_id
                     AND w.status::text NOT IN ('terminating', 'terminated')""",
                (deployment_id,),
            )
            return [r["runtime_id"] for r in cursor.fetchall()]

    def update_settings(
        self, deployment_id: str, *, auth_mode: Optional[str] = None,
        public_confirmed_by: Optional[str] = None,
        logging_enabled: Optional[bool] = None,
        sampling_pct: Optional[int] = None,
        hibernate_enabled: Optional[bool] = None,
        mcp_enabled: Optional[bool] = None,
    ) -> Optional[dict[str, Any]]:
        """None when there is no such deployment, or when ``auth_mode`` is
        ``public`` and the deployment is private (CAT-391): a private
        deployment is never public."""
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
                   WHERE id = %s
                     AND NOT (%s IS NOT DISTINCT FROM 'public'
                              AND access <> 'workspace')
                   RETURNING *""",
                (auth_mode, public_confirmed_by, public_confirmed_by,
                 public_confirmed_by, logging_enabled, sampling_pct,
                 hibernate_enabled, mcp_enabled, deployment_id, auth_mode),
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
        origin: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """``origin``: where it came from (core/compute/deploy_origin.py)."""
        said = bounded(origin)
        with self._get_cursor() as cursor:
            cursor.execute(
                """INSERT INTO serving.deploy_history
                   (id, deployment_id, version_id, version, action, status,
                    actor, runtime_id, client, agent, conversation, connection)
                   VALUES (%s,%s,%s,%s,%s,'started',%s,%s,%s,%s,%s,%s)
                   RETURNING *""",
                (str(uuid4()), deployment_id, version_id, version, action,
                 actor, runtime_id, *(said[f] for f in FIELDS)),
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
                """SELECT h.*, v.version AS version_number,
                          v.source_commit AS commit,
                          COALESCE(NULLIF(u.display_name, ''), u.email) AS actor_name
                   FROM serving.deploy_history h
                   LEFT JOIN serving.model_versions v ON v.id = h.version_id
                   LEFT JOIN public.users u ON u.id::text = h.actor
                   WHERE h.deployment_id = %s
                   ORDER BY h.started_at DESC LIMIT %s""",
                (deployment_id, limit),
            )
            return [dict(r) for r in cursor.fetchall()]
