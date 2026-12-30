"""SQL behind the Deployments page (CAT-400): every live deployment with its
latest deploy, when each was last called, and which applications called it.
Mixed into ``DeploymentsRepository``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Optional

from core.compute.deployment_use import MAX_GAP_SECONDS

_PERSON = "COALESCE(NULLIF({0}.display_name, ''), {0}.email)"


class DeploymentUseMixin:

    def record_use(self, deployment_ids: Iterable[str],
                   instance_calls: Iterable[tuple[str, str]]) -> None:
        """The router's report. An id that no longer exists is skipped. An
        empty report still says that uses are being recorded; after a gap in
        the reports the record starts anew."""
        calls = list(instance_calls)
        with self._get_cursor() as cursor:
            cursor.execute(
                """INSERT INTO serving.deployment_use (deployment_id, last_called_at)
                   SELECT id, now() FROM serving.deployments WHERE id::text = ANY(%s)
                   ON CONFLICT (deployment_id) DO UPDATE SET last_called_at = now()""",
                (list(deployment_ids),))
            cursor.execute(
                """INSERT INTO serving.deployment_callers
                       (deployment_id, instance_id, last_called_at)
                   SELECT DISTINCT d.id, t.instance_id, now()
                   FROM unnest(%s::text[], %s::text[]) AS c(deployment_id, token_id)
                   JOIN serving.deployments d ON d.id::text = c.deployment_id
                   JOIN serving.instance_tokens t ON t.id::text = c.token_id
                   WHERE t.instance_id IS NOT NULL
                   ON CONFLICT (deployment_id, instance_id)
                       DO UPDATE SET last_called_at = now()""",
                ([c[0] for c in calls], [c[1] for c in calls]))
            cursor.execute(
                """INSERT INTO serving.use_tracking (source) VALUES ('router')
                   ON CONFLICT (source) DO UPDATE SET seen_at = now(),
                       since = CASE WHEN serving.use_tracking.seen_at
                                         < now() - make_interval(secs => %s)
                                    THEN now() ELSE serving.use_tracking.since END""",
                (MAX_GAP_SECONDS,))

    def use_tracked_since(self) -> Optional[datetime]:
        """None when the router is not reporting."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT since FROM serving.use_tracking WHERE source = 'router'
                     AND seen_at >= now() - make_interval(secs => %s)""", (MAX_GAP_SECONDS,))
            row = cursor.fetchone()
            return row["since"] if row else None

    def list_live(self) -> list[dict[str, Any]]:
        """Every live deployment. The caller filters with ``deployment_access``."""
        with self._get_cursor() as cursor:
            cursor.execute(
                f"""SELECT d.*, m.workspace, m.project, m.name, m.slug,
                           v.version AS active_version, v.source_commit AS commit,
                           {_PERSON.format('o')} AS owner_name,
                           -- keys were stamped before calls were recorded
                           GREATEST(use.last_called_at, k.last_used_at) AS last_used_at,
                           h.action AS deploy_action, h.status AS deploy_status,
                           h.started_at AS deployed_at, {_PERSON.format('a')} AS deployed_by,
                           h.client, h.agent, h.conversation, h.connection
                    FROM serving.deployments d
                    JOIN serving.models m ON m.id = d.model_id
                    LEFT JOIN serving.model_versions v ON v.id = d.active_version_id
                    LEFT JOIN serving.deployment_use use ON use.deployment_id = d.id
                    LEFT JOIN LATERAL (
                        SELECT max(last_used_at) AS last_used_at FROM serving.keys
                        WHERE deployment_id = d.id) k ON TRUE
                    LEFT JOIN LATERAL (
                        SELECT * FROM serving.deploy_history WHERE deployment_id = d.id
                        ORDER BY started_at DESC LIMIT 1) h ON TRUE
                    LEFT JOIN public.users o
                        ON o.id::text = COALESCE(d.owner_id, d.created_by)
                    LEFT JOIN public.users a ON a.id::text = h.actor
                    WHERE d.deleted_at IS NULL
                    ORDER BY m.workspace, m.project, m.slug""")
            return [dict(r) for r in cursor.fetchall()]

    def list_calls(self, deployment_ids: Iterable[str]) -> list[dict[str, Any]]:
        """The applications that called these deployments, with what decides
        who may see each application."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT c.deployment_id::text AS deployment_id, c.last_called_at,
                          w.id::text AS runtime_id, w.owner_id::text AS owner_id,
                          w.type::text AS type, w.access_tier::text AS access_tier,
                          w.workspace_ref, w.project_ref
                   FROM serving.deployment_callers c
                   JOIN compute.compute_workspaces w ON w.id::text = c.instance_id
                   WHERE c.deployment_id::text = ANY(%s)
                     AND w.type::text = 'application' AND w.status::text <> 'terminated'
                   ORDER BY c.last_called_at DESC""", (list(deployment_ids),))
            return [dict(r) for r in cursor.fetchall()]
