"""SQL behind the Deployments page (CAT-400): where each deploy came from, and
when a private application was last opened. Mixed into ``ComputeRepository``.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Iterable, Optional
from uuid import UUID

from core.compute.deploy_origin import bounded
from core.compute.deployment_use import MAX_GAP_SECONDS

_PERSON = "COALESCE(NULLIF(u.display_name, ''), u.email)"


class DeploymentsMixin:

    def list_app_deploys(self, workspace_id: UUID, limit: int = 20) -> list[dict[str, Any]]:
        """Deploy and rollback attempts, newest first, with who asked for each."""
        with self._get_cursor() as cursor:
            cursor.execute(
                f"""SELECT d.*, {_PERSON} AS requested_by_name
                    FROM compute_app_deploys d
                    LEFT JOIN public.users u ON u.id = d.requested_by
                    WHERE d.workspace_id = %s
                    ORDER BY d.created_at DESC LIMIT %s""",
                (str(workspace_id), limit))
            return [dict(r) for r in cursor.fetchall()]

    # -- the first deploy: the creation of the application ------------------

    def note_creation(self, workspace_id: UUID, user_id: Any,
                      origin: Optional[dict[str, Any]]) -> None:
        created = {"by": str(user_id), **bounded(origin)}
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE compute_workspaces SET annotations = jsonb_set(
                       COALESCE(annotations, '{}'::jsonb), '{created}', %s::jsonb)
                   WHERE id = %s""", (json.dumps(created), str(workspace_id)))

    def creation_of(self, workspace_id: UUID) -> Optional[dict[str, Any]]:
        """Who and what created the application; None when that was before it
        was recorded."""
        with self._get_cursor() as cursor:
            cursor.execute(
                f"""SELECT w.created_at, w.annotations->'created' AS origin,
                           {_PERSON} AS by_name
                    FROM compute_workspaces w
                    LEFT JOIN public.users u ON u.id::text = w.annotations->'created'->>'by'
                    WHERE w.id = %s""", (str(workspace_id),))
            row = cursor.fetchone()
        if not row or not row["origin"]:
            return None
        origin = row["origin"]
        return {**bounded(origin), "requested_by": origin.get("by"),
                "requested_by_name": row["by_name"], "created_at": row["created_at"]}

    def record_first_commit(self, workspace_id: UUID, sha: str, ref: str, at: str) -> bool:
        """The commit a new application runs, as the first entry of its deploy
        history. Only while there is no entry and no deploy in progress, so it
        can never land on top of a newer one."""
        entry = [{"sha": sha, "ref": ref, "at": at, "note": "provision"}]
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE compute_workspaces w SET annotations = jsonb_set(
                       COALESCE(annotations, '{}'::jsonb), '{deploys}', %s::jsonb)
                   WHERE w.id = %s
                     AND jsonb_array_length(COALESCE(annotations->'deploys', '[]'::jsonb)) = 0
                     AND NOT EXISTS (SELECT 1 FROM compute_app_deploys d
                                     WHERE d.workspace_id = w.id
                                       AND d.status IN ('queued', 'running'))""",
                (json.dumps(entry), str(workspace_id)))
            return cursor.rowcount == 1

    # -- use ----------------------------------------------------------------

    def note_opened(self, workspace_id: UUID) -> None:
        """The owner opened their private application. Only private ones are
        recorded: compute sees every request to them and knows it is allowed;
        for a shared one the sign-in check decides elsewhere, and a public one
        has none."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """INSERT INTO compute_app_use (workspace_id, last_opened_at)
                   VALUES (%s, NOW())
                   ON CONFLICT (workspace_id) DO UPDATE SET last_opened_at = NOW()""",
                (str(workspace_id),))

    def note_use_tracking(self) -> None:
        """This service is recording uses now. After a gap the record starts anew."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """INSERT INTO compute_use_tracking (source) VALUES ('applications')
                   ON CONFLICT (source) DO UPDATE SET seen_at = NOW(),
                       since = CASE WHEN compute_use_tracking.seen_at
                                         < NOW() - make_interval(secs => %s)
                                    THEN NOW() ELSE compute_use_tracking.since END""",
                (MAX_GAP_SECONDS,))

    def use_tracked_since(self) -> Optional[datetime]:
        """None when uses are not being recorded now."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT since FROM compute_use_tracking WHERE source = 'applications'
                     AND seen_at >= NOW() - make_interval(secs => %s)""", (MAX_GAP_SECONDS,))
            row = cursor.fetchone()
            return row["since"] if row else None

    # -- the list -----------------------------------------------------------

    def deployment_facts(self, workspace_ids: Iterable[Any]) -> dict[str, dict[str, Any]]:
        """What the page shows of each application besides its own row."""
        ids = [str(i) for i in workspace_ids]
        if not ids:
            return {}
        with self._get_cursor() as cursor:
            cursor.execute(
                f"""SELECT w.id, w.annotations->'deploys'->0->>'sha' AS commit,
                           use.last_opened_at, use.private_since,
                           d.kind, d.status, d.created_at AS deployed_at,
                           {_PERSON} AS deployed_by, d.client, d.agent, d.conversation,
                           d.connection,
                           w.annotations->'created' AS created,
                           (SELECT {_PERSON} FROM public.users u
                             WHERE u.id::text = w.annotations->'created'->>'by') AS created_by
                    FROM compute_workspaces w
                    LEFT JOIN compute_app_use use ON use.workspace_id = w.id
                    LEFT JOIN LATERAL (
                        SELECT * FROM compute_app_deploys WHERE workspace_id = w.id
                        ORDER BY created_at DESC LIMIT 1) d ON TRUE
                    LEFT JOIN public.users u ON u.id = d.requested_by
                    WHERE w.id = ANY(%s::uuid[])""", (ids,))
            return {str(r["id"]): dict(r) for r in cursor.fetchall()}
