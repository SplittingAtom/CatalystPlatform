"""Repository for Compute module database operations.

Covers all reads and writes against the ``compute_*`` tables in the
Supabase App DB. Kept separate from the k8s client so business logic
(provisioner, routes) can mock the DB layer without standing up a cluster.

Phase 2 surface: workspaces CRUD + access grants + audit + read-only
accessors for runtimes/packages/templates (needed when composing
workspace configs). Full admin CRUD for runtimes/packages/etc lives in
:mod:`core.compute.admin_repository`.
"""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from typing import Any, Optional, Sequence
from uuid import UUID

import psycopg2

from core.base_repository import BaseRepository
from core.user_api_keys_repository import (
    INSTANCE_KEY_DESCRIPTION,
    LAKE_KEY_RENEW_EVERY_HOURS,
    LAKE_KEY_TTL_HOURS,
)
from core.compute.deploy_origin import bounded
from core.compute.deployment_audit import find_active_person, insert_audit
from core.compute.deployments_repository import DeploymentsMixin
from models.compute import (
    ComputeBuild,
    ComputeBuildStatus,
    ComputeRuntimeSourceType,
    ComputeRuntimeStatus,
    InitProgress,
    PackageBundle,
    AccessTier,
    PackageRequirement,
    Runtime,
    RuntimeType,
    Template,
    Workspace,
    WorkspaceAccessLevel,
    WorkspaceGroupAccess,
    WorkspaceStatus,
)

logger = logging.getLogger(__name__)


class DuplicateSshKeyError(Exception):
    """Raised when a user registers an SSH key they already have."""


# Columns selected for full workspace rows. Keep in one place so list/get
# stay in sync.
_WORKSPACE_COLUMNS = """
    w.id, w.slug, w.name, w.description, w.status, w.status_message, w.type,
    w.subdomain, w.app_command, w.app_port, w.app_health_path,
    w.access_tier, w.config_source,
    w.protocol_port, w.always_on, w.idle_timeout_minutes, w.token_quota_monthly,
    w.agent_state, w.agent_exit_code, w.agent_output, w.agent_timeout_seconds,
    w.agent_reaction_id, w.agent_correlation_id, w.agent_started_at,
    w.agent_finished_at, w.agent_hibernate_on_completion, w.headless_service_account_id,
    w.runtime_id, w.package_id, w.template_id,
    w.cpus, w.memory_mb, w.storage_gb,
    w.namespace, w.ingress_host, w.ssh_nodeport, w.access_token_enc, w.lake_key_id, w.lake_tables,
    w.model_key_id, w.serving_token_id, w.project_ref, w.workspace_ref,
    w.annotations, w.locked,
    w.owner_id,
    w.created_at, w.updated_at, w.ready_at,
    w.last_started_at, w.last_stopped_at, w.terminated_at, w.paused_at,
    r.slug AS runtime_slug, r.name AS runtime_name, r.app_port AS runtime_app_port,
    p.name AS package_name,
    u.display_name AS owner_name
"""

_WORKSPACE_JOINS = """
    FROM compute_workspaces w
    JOIN compute_runtimes r ON r.id = w.runtime_id
    LEFT JOIN compute_packages p ON p.id = w.package_id
    LEFT JOIN public.users u ON u.id = w.owner_id
"""


# A deployment only its owner and super-admins may know about (CAT-399): a
# group grant does not reach it. An application is private unless its tier says
# otherwise; a model's container never is anyone else's to see here, because
# who may see a model deployment is the serving service's decision.
_OWNER_ONLY = """(w.type::text = 'model' OR (w.type::text = 'application'
    AND w.access_tier NOT IN ('workspace', 'authenticated', 'public')))"""


# ``status_message`` of an application whose owner is being changed.
TRANSFER_MESSAGE = "Changing owner"
# The row of a change of owner that is under way, and nothing else's: a stop also
# passes through ``stopping``. Takes the transfer's id.
_TRANSFERRING = (f"status = 'stopping' AND status_message = '{TRANSFER_MESSAGE}' "
                 "AND annotations->'transfer'->>'status' = 'running' "
                 "AND annotations->'transfer'->>'id' = %s")

_SUBDOMAIN_INDEX = "uq_compute_workspaces_subdomain"


class SubdomainTaken(Exception):
    """The address belongs to another application that is not deleted."""

    def __init__(self, subdomain: Optional[str] = None):
        which = f"The address '{subdomain}'" if subdomain else "The address of this application"
        super().__init__(f"{which} is in use by another application. "
                         "Choose another subdomain, or delete that application first.")


@contextmanager
def _address(subdomain: Optional[str] = None):
    try:
        yield
    except psycopg2.errors.UniqueViolation as e:
        if getattr(e.diag, "constraint_name", None) == _SUBDOMAIN_INDEX:
            raise SubdomainTaken(subdomain) from e
        raise


class ComputeRepository(DeploymentsMixin, BaseRepository):
    """DB layer for the Compute module."""

    # =====================================================================
    # Workspace CRUD
    # =====================================================================

    def create_workspace(
        self,
        *,
        slug: str,
        name: str,
        description: Optional[str],
        runtime_id: UUID,
        package_id: Optional[UUID],
        template_id: Optional[UUID],
        cpus: float,
        memory_mb: int,
        storage_gb: int,
        namespace: str,
        ingress_host: Optional[str],
        access_token_enc: Optional[str],
        owner_id: UUID,
        runtime_version_id: Optional[UUID] = None,
        runtime_type: str = "development",
        subdomain: Optional[str] = None,
        app_command: Optional[str] = None,
        app_port: Optional[int] = None,
        app_health_path: Optional[str] = None,
        access_tier: str = "workspace",
        config_source: Optional[str] = None,
        protocol_port: Optional[int] = None,
        always_on: bool = False,
        idle_timeout_minutes: int = 30,
        token_quota_monthly: Optional[int] = None,
        lake_tables: Optional[Sequence[str]] = None,
    ) -> Workspace:
        """Insert a new workspace row in ``pending`` status.

        The provisioner then updates status as k8s objects come up.
        ``runtime_type`` is the immutable Foundry Runtime type (D2); the
        ``subdomain``/``app_*``/``access_tier``/``config_source`` fields are the
        Application-type fields (v1.3, NULL for development Runtimes).
        Raises :class:`SubdomainTaken`.
        """
        with _address(subdomain), self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO compute_workspaces
                    (slug, name, description, status, type,
                     subdomain, app_command, app_port, app_health_path,
                     access_tier, config_source, lake_tables,
                     protocol_port, always_on, idle_timeout_minutes, token_quota_monthly,
                     runtime_id, runtime_version_id,
                     package_id, template_id,
                     cpus, memory_mb, storage_gb,
                     namespace, ingress_host, access_token_enc, owner_id)
                VALUES (%s, %s, %s, 'pending', %s,
                        %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s,
                        %s, %s,
                        %s, %s, %s,
                        %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    slug, name, description,
                    str(getattr(runtime_type, "value", runtime_type)),
                    subdomain, app_command, app_port, app_health_path,
                    str(getattr(access_tier, "value", access_tier) or "workspace"),
                    config_source, list(lake_tables) if lake_tables is not None else None,
                    protocol_port, always_on, idle_timeout_minutes, token_quota_monthly,
                    str(runtime_id),
                    str(runtime_version_id) if runtime_version_id else None,
                    str(package_id) if package_id else None,
                    str(template_id) if template_id else None,
                    cpus, memory_mb, storage_gb,
                    namespace, ingress_host, access_token_enc, str(owner_id),
                ),
            )
            workspace_id = cursor.fetchone()["id"]
            ws = self._fetch_workspace(cursor, workspace_id)
            assert ws is not None, "Just-inserted workspace must be retrievable"
            return ws

    def get_workspace(
        self,
        workspace_id: UUID,
    ) -> Optional[Workspace]:
        with self._get_cursor() as cursor:
            return self._fetch_workspace(cursor, workspace_id)

    def get_workspace_by_slug(self, slug: str) -> Optional[Workspace]:
        with self._get_cursor() as cursor:
            cursor.execute(
                f"SELECT {_WORKSPACE_COLUMNS} {_WORKSPACE_JOINS} WHERE w.slug = %s",
                (slug,),
            )
            row = cursor.fetchone()
            return _row_to_workspace(row) if row else None

    def get_workspace_by_subdomain(self, subdomain: str) -> Optional[Workspace]:
        """Look up an Application Runtime by its (globally unique) subdomain."""
        with self._get_cursor() as cursor:
            cursor.execute(
                f"SELECT {_WORKSPACE_COLUMNS} {_WORKSPACE_JOINS} "
                "WHERE w.subdomain = %s AND w.status <> 'terminated' LIMIT 1",
                (subdomain,),
            )
            row = cursor.fetchone()
            return _row_to_workspace(row) if row else None

    def list_workspaces_for_user(
        self,
        user_id: UUID,
        *,
        is_super_admin: bool = False,
        include_terminated: bool = False,
    ) -> list[Workspace]:
        """List all workspaces the user can see.

        A user can see a workspace if any of:
          * they own it
          * they are a super admin
          * the workspace has a per-workspace group grant for one of their
            groups, unless it is a private application or a model's container
        """
        with self._get_cursor() as cursor:
            where = []
            params: list[Any] = []

            if is_super_admin:
                # No ownership filter; just filter terminated.
                pass
            else:
                where.append(
                    f"""
                    (w.owner_id = %s
                     OR (NOT {_OWNER_ONLY} AND EXISTS (
                         SELECT 1 FROM compute_workspace_access cwa
                         JOIN user_groups ug ON ug.group_id = cwa.group_id
                         WHERE cwa.workspace_id = w.id AND ug.user_id = %s
                     )))
                    """
                )
                params.extend([str(user_id), str(user_id)])

            if not include_terminated:
                where.append("w.status <> 'terminated'")

            where_sql = ("WHERE " + " AND ".join(where)) if where else ""
            cursor.execute(
                f"""
                SELECT {_WORKSPACE_COLUMNS}
                {_WORKSPACE_JOINS}
                {where_sql}
                ORDER BY w.created_at DESC
                """,
                params,
            )
            return [_row_to_workspace(r) for r in cursor.fetchall()]

    def update_workspace_runtime_version(
        self, workspace_id: UUID, version_id: Optional[UUID],
    ) -> None:
        """Pin a Runtime to a Container build version (v1.3 upgrade, D11). The
        PV is retained across the version bump; only the image changes."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE compute_workspaces SET runtime_version_id = %s WHERE id = %s",
                (str(version_id) if version_id else None, str(workspace_id)),
            )

    def mark_workspace_paused(self, workspace_id: UUID, paused: bool = True) -> None:
        """Stamp (or clear) ``paused_at`` — the auto-hibernate timer and the
        tile countdown both measure from it (spec e9523fa8 D12)."""
        with self._get_cursor() as cursor:
            if paused:
                cursor.execute(
                    "UPDATE compute_workspaces SET paused_at = NOW() WHERE id = %s",
                    (str(workspace_id),),
                )
            else:
                cursor.execute(
                    "UPDATE compute_workspaces SET paused_at = NULL WHERE id = %s",
                    (str(workspace_id),),
                )

    def list_paused_workspaces(self) -> list[Workspace]:
        """Paused Workloads, for the auto-hibernate sweep (spec e9523fa8 D12)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                f"SELECT {_WORKSPACE_COLUMNS} {_WORKSPACE_JOINS} "
                "WHERE w.status = 'paused' ORDER BY w.paused_at ASC"
            )
            return [_row_to_workspace(row) for row in cursor.fetchall()]

    def update_workspace_status(
        self,
        workspace_id: UUID,
        status: WorkspaceStatus,
        *,
        status_message: Optional[str] = None,
        clear_status_message: bool = False,
        ingress_host: Optional[str] = None,
        ssh_nodeport: Optional[int] = None,
        ready_at_now: bool = False,
        stopped_at_now: bool = False,
        started_at_now: bool = False,
        terminated_at_now: bool = False,
        clear_terminated_at: bool = False,
    ) -> None:
        """Transition status and optionally update derived fields.

        A ``terminated`` row holds no address (partial unique index), so taking
        one out of that status raises :class:`SubdomainTaken`, and changes
        nothing, when another application has the address by now (CAT-419)."""
        sets = ["status = %s"]
        params: list[Any] = [status.value]

        # Mutate status_message only when caller provided one; ``None`` means
        # "leave unchanged". ``clear_status_message`` wipes it (used on the
        # READY transition so a stale stall/error message doesn't stick to a
        # healthy runtime).
        if clear_status_message:
            sets.append("status_message = NULL")
        elif status_message is not None:
            sets.append("status_message = %s")
            params.append(status_message)

        if ingress_host is not None:
            sets.append("ingress_host = %s")
            params.append(ingress_host)

        # ``None`` deliberately leaves ssh_nodeport untouched: the persisted
        # value is the port reservation the next resume re-requests, so the
        # SSH endpoint stays stable across hibernate cycles.
        if ssh_nodeport is not None:
            sets.append("ssh_nodeport = %s")
            params.append(ssh_nodeport)

        if ready_at_now:
            sets.append("ready_at = NOW()")
        if stopped_at_now:
            sets.append("last_stopped_at = NOW()")
        if started_at_now:
            sets.append("last_started_at = NOW()")
        if terminated_at_now:
            sets.append("terminated_at = NOW()")
        elif clear_terminated_at:
            sets.append("terminated_at = NULL")

        params.append(str(workspace_id))
        with _address(), self._get_cursor() as cursor:
            cursor.execute(
                f"UPDATE compute_workspaces SET {', '.join(sets)} WHERE id = %s",
                params,
            )

    def set_provision_phase(
        self, workspace_id: UUID, phase: Optional[str],
    ) -> None:
        """Merge ``provision_phase`` into the workspace's annotations JSONB.

        Used by the reconciler to surface sub-status detail (pulling,
        installing libraries, cloning repo, starting) to the UI without
        burning a dedicated column. Pass ``phase=None`` to clear.
        """
        with self._get_cursor() as cursor:
            if phase is None:
                cursor.execute(
                    """
                    UPDATE compute_workspaces
                    SET annotations = COALESCE(annotations, '{}'::jsonb) - 'provision_phase'
                    WHERE id = %s
                    """,
                    (str(workspace_id),),
                )
            else:
                cursor.execute(
                    """
                    UPDATE compute_workspaces
                    SET annotations =
                        COALESCE(annotations, '{}'::jsonb)
                        || jsonb_build_object('provision_phase', %s::text)
                    WHERE id = %s
                    """,
                    (phase, str(workspace_id)),
                )

    def update_workspace_metadata(
        self,
        workspace_id: UUID,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
        locked: Optional[bool] = None,
    ) -> None:
        sets: list[str] = []
        params: list[Any] = []
        if name is not None:
            sets.append("name = %s")
            params.append(name)
        if description is not None:
            sets.append("description = %s")
            params.append(description)
        if locked is not None:
            sets.append("locked = %s")
            params.append(locked)
        if not sets:
            return
        params.append(str(workspace_id))
        with self._get_cursor() as cursor:
            cursor.execute(
                f"UPDATE compute_workspaces SET {', '.join(sets)} WHERE id = %s",
                params,
            )

    def update_workspace_settings(
        self,
        workspace_id: UUID,
        *,
        app_command: Optional[str] = None,
        app_port: Optional[int] = None,
        app_health_path: Optional[str] = None,
        cpus: Optional[float] = None,
        memory_mb: Optional[int] = None,
    ) -> None:
        """Update only the given run-setting / sizing columns (WS ba749f67).

        Changing any ``app_*`` run setting also stamps ``config_source='panel'``
        so the row records that the panel/API, not foundry.yaml or the
        Container default, now owns the run config. Bumps ``updated_at``.
        """
        fields = {"app_command": app_command, "app_port": app_port,
                  "app_health_path": app_health_path, "cpus": cpus,
                  "memory_mb": memory_mb}
        given = {k: v for k, v in fields.items() if v is not None}
        if not given:
            return
        if given.keys() & {"app_command", "app_port", "app_health_path"}:
            given = {**given, "config_source": "panel"}
        sets = ", ".join(f"{col} = %s" for col in given)
        params = [*given.values(), str(workspace_id)]
        with self._get_cursor() as cursor:
            cursor.execute(
                f"UPDATE compute_workspaces SET {sets}, updated_at = now() WHERE id = %s",
                params,
            )

    def update_workspace_access_tier(self, workspace_id: UUID, access_tier: str) -> None:
        """Change an application's access tier after creation (CAT-391). The
        app forward-auth reads it from the row on every request."""
        tier = AccessTier(getattr(access_tier, "value", access_tier)).value
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE compute_workspaces SET access_tier = %s, updated_at = now() "
                "WHERE id = %s",
                (tier, str(workspace_id)),
            )
            if tier == AccessTier.PRIVATE.value:
                # Its uses are recorded from here on (CAT-400).
                cursor.execute(
                    "INSERT INTO compute_app_use (workspace_id, private_since) "
                    "VALUES (%s, NOW()) ON CONFLICT (workspace_id) "
                    "DO UPDATE SET private_since = NOW()", (str(workspace_id),))

    def count_active_workspaces_for_owner(self, owner_id: UUID) -> int:
        """Count non-terminated workspaces owned by a user (for quota enforcement)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT COUNT(*) AS c
                FROM compute_workspaces
                WHERE owner_id = %s AND status <> 'terminated'
                """,
                (str(owner_id),),
            )
            row = cursor.fetchone()
            return int(row["c"]) if row else 0

    def update_workspace_lake_key(self, workspace_id: UUID, key_id: Optional[UUID]) -> None:
        """Record the active instance-bound lake credential id (None: the pod runs on a sealed
        service-account key and holds no instance-bound credential)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE compute_workspaces SET lake_key_id = %s WHERE id = %s",
                (str(key_id) if key_id is not None else None, str(workspace_id)),
            )

    def update_workspace_lake_tables(self, workspace_id: UUID, tables: Sequence[str]) -> None:
        """Record the lake tables an application declares (CAT-384)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE compute_workspaces SET lake_tables = %s WHERE id = %s",
                (list(tables), str(workspace_id)),
            )

    def list_owner_key_applications(self) -> list[dict[str, Any]]:
        """Applications that still run with their owner's lake key (CAT-384)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT w.id, w.subdomain, w.project_ref, w.status::text AS status,
                       r.slug AS container, u.display_name AS owner_name
                FROM compute_workspaces w
                JOIN compute_runtimes r ON r.id = w.runtime_id
                LEFT JOIN public.users u ON u.id = w.owner_id
                WHERE w.type::text = 'application' AND w.status::text <> 'terminated'
                  AND w.lake_tables IS NULL
                ORDER BY w.subdomain
                """
            )
            return [dict(row) for row in cursor.fetchall()]

    def renew_lake_keys(self) -> int:
        """Push out the expiry of every running Runtime's lake key; returns how
        many were renewed (CAT-381).

        One statement, so it cannot bring back a revoked key: ``is_active`` is
        checked on the locked row, and a key revoked by a person, a password
        change, a stop or a delete stays revoked. A key that merely lapsed (the
        reconciler was down) is renewed. Each key is written about once a day."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE public.user_api_keys k
                SET expires_at = NOW() + make_interval(hours => %s), updated_at = NOW()
                FROM compute_workspaces w
                WHERE w.lake_key_id = k.id
                  AND w.status::text IN ('ready', 'paused')
                  AND k.is_active
                  AND k.description = %s
                  AND k.expires_at < NOW() + make_interval(hours => %s)
                """,
                (LAKE_KEY_TTL_HOURS, INSTANCE_KEY_DESCRIPTION,
                 LAKE_KEY_TTL_HOURS - LAKE_KEY_RENEW_EVERY_HOURS),
            )
            return cursor.rowcount

    def count_unusable_lake_keys(self) -> dict[str, int]:
        """Running Runtimes that cannot sign in to the lake, by reason:
        ``expired``, ``revoked`` or ``missing`` (the mint failed). Model servers,
        headless agents and applications that declare no tables hold no lake key
        by design and are left out."""
        counts = {"expired": 0, "revoked": 0, "missing": 0}
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT CASE WHEN k.id IS NULL THEN 'missing'
                            WHEN NOT k.is_active THEN 'revoked'
                            ELSE 'expired' END AS reason, COUNT(*) AS c
                FROM compute_workspaces w
                LEFT JOIN public.user_api_keys k ON k.id = w.lake_key_id
                WHERE w.status::text IN ('ready', 'paused')
                  AND w.type::text <> 'model'
                  AND w.headless_service_account_id IS NULL
                  AND (w.lake_key_id IS NOT NULL OR cardinality(w.lake_tables) IS DISTINCT FROM 0)
                  AND (k.id IS NULL OR NOT k.is_active OR k.expires_at < NOW())
                GROUP BY 1
                """
            )
            for row in cursor.fetchall():
                counts[row["reason"]] = int(row["c"])
        return counts

    def update_workspace_model_key(
        self, workspace_id: UUID, key_id: "str | UUID | None"
    ) -> None:
        """Record (or clear) the active instance-bound Model Gateway key id."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE compute_workspaces SET model_key_id = %s WHERE id = %s",
                (str(key_id) if key_id is not None else None, str(workspace_id)),
            )

    def update_workspace_serving_token(
        self, workspace_id: UUID, token_id: "str | UUID | None"
    ) -> None:
        """Record (or clear) the active instance-bound serving token id
        (spec fb278c86 phase 3)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE compute_workspaces SET serving_token_id = %s WHERE id = %s",
                (str(token_id) if token_id is not None else None, str(workspace_id)),
            )

    def update_agent_run_state(
        self,
        workspace_id: UUID,
        state: str,
        *,
        exit_code: "int | None" = None,
        output: "str | None" = None,
        timeout_seconds: "int | None" = None,
        reaction_id: "str | None" = None,
        correlation_id: "str | None" = None,
        hibernate_on_completion: "bool | None" = None,
        started: bool = False,
        finished: bool = False,
    ) -> None:
        """Update the headless batch-agent state on a Runtime row (spec 0caa3c5e).

        ``started`` stamps ``agent_started_at`` (spawn); ``finished`` stamps
        ``agent_finished_at`` (terminal). Passthrough ids + config are only set
        when provided (spawn), so terminal updates don't clobber them.
        """
        sets = ["agent_state = %s"]
        params: list[Any] = [state]
        if exit_code is not None:
            sets.append("agent_exit_code = %s"); params.append(int(exit_code))
        if output is not None:
            sets.append("agent_output = %s"); params.append(output)
        if timeout_seconds is not None:
            sets.append("agent_timeout_seconds = %s"); params.append(int(timeout_seconds))
        if reaction_id is not None:
            sets.append("agent_reaction_id = %s"); params.append(reaction_id)
        if correlation_id is not None:
            sets.append("agent_correlation_id = %s"); params.append(correlation_id)
        if hibernate_on_completion is not None:
            sets.append("agent_hibernate_on_completion = %s")
            params.append(bool(hibernate_on_completion))
        if started:
            sets.append("agent_started_at = NOW()")
        if finished:
            sets.append("agent_finished_at = NOW()")
        params.append(str(workspace_id))
        with self._get_cursor() as cursor:
            cursor.execute(
                f"UPDATE compute_workspaces SET {', '.join(sets)} WHERE id = %s",
                tuple(params),
            )

    def list_running_agent_runs(self) -> list[Workspace]:
        """Batch Agent Runtimes still in flight (pending|running) — the
        reconciler's work list."""
        with self._get_cursor() as cursor:
            cursor.execute(
                f"SELECT {_WORKSPACE_COLUMNS} {_WORKSPACE_JOINS} "
                "WHERE w.agent_state IN ('pending', 'running')"
            )
            return [_row_to_workspace(r) for r in cursor.fetchall()]

    def count_running_agents_for_reaction(self, reaction_id: str) -> int:
        """In-flight (pending|running) agents a Reaction has spawned — the
        concurrency-guardrail counter (spec 0caa3c5e P2)."""
        with self._get_cursor() as cur:
            cur.execute(
                "SELECT count(*) AS c FROM compute_workspaces "
                "WHERE agent_reaction_id = %s AND agent_state IN ('pending','running')",
                (reaction_id,))
            row = cur.fetchone()
            return int(row["c"]) if row else 0

    def usage_by_reaction(self, reaction_id: str) -> list[Workspace]:
        """All Agent Runtimes spawned by one Reaction — for the per-Reaction
        usage rollup (runtime-minutes from timestamps; tokens joined from the
        gateway by slug)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                f"SELECT {_WORKSPACE_COLUMNS} {_WORKSPACE_JOINS} "
                "WHERE w.agent_reaction_id = %s ORDER BY w.created_at",
                (reaction_id,),
            )
            return [_row_to_workspace(r) for r in cursor.fetchall()]

    def update_workspace_project_ref(
        self, workspace_id: UUID, project_ref: "str | None"
    ) -> None:
        """Persist the instance's '{workspace}/{project}' scope so env-var
        injection can re-resolve on resume (WS 2e20b90c)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE compute_workspaces SET project_ref = %s WHERE id = %s",
                (project_ref, str(workspace_id)),
            )

    def update_workspace_headless_sa(self, workspace_id: UUID, service_account_id: "UUID | None") -> None:
        """Persist the service account a headless agent pod runs as (fc2ee8af D12)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE compute_workspaces SET headless_service_account_id = %s WHERE id = %s",
                (str(service_account_id) if service_account_id else None, str(workspace_id)),
            )

    def update_workspace_workspace_ref(
        self, workspace_id: UUID, workspace_ref: "str | None"
    ) -> None:
        """Persist the explicit Workspace scope of a per-(principal, workspace)
        Agent pod (spec fc2ee8af D2) — set when there is no Project."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE compute_workspaces SET workspace_ref = %s WHERE id = %s",
                (workspace_ref, str(workspace_id)),
            )

    def get_workspace_project_ref(self, workspace_id: UUID) -> "str | None":
        """Read the persisted project scope (or None)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT project_ref FROM compute_workspaces WHERE id = %s",
                (str(workspace_id),),
            )
            row = cursor.fetchone()
            return row["project_ref"] if row else None

    def count_running_workspaces_for_owner(
        self, owner_id: UUID, runtime_type: Optional[str] = None,
    ) -> int:
        """Count concurrently RUNNING instances for a user. Hibernated
        (stopped) and terminated instances are excluded — this is the cap
        that limits live cluster load (decision 5). Optionally scope to a
        single Runtime ``type`` (development cap vs application cap)."""
        with self._get_cursor() as cursor:
            sql = (
                "SELECT COUNT(*) AS c FROM compute_workspaces "
                "WHERE owner_id = %s "
                # 'paused' counts: it releases CPU but still holds its RAM, so it
                # occupies a slot exactly as a running Workload does (D12).
                "AND status IN ('pending', 'provisioning', 'starting', 'ready', 'paused')"
            )
            params: list[Any] = [str(owner_id)]
            if runtime_type is not None:
                sql += " AND type = %s"
                params.append(runtime_type)
            cursor.execute(sql, params)
            row = cursor.fetchone()
            return int(row["c"]) if row else 0

    # =====================================================================
    # Agent runs (v1.4 D16) — retained indefinitely, survive Runtime deletion.
    # =====================================================================

    def create_agent_run(self, workspace_id: UUID, agent_slug: str,
                         caller_id: Optional[UUID], kind: str = "invoke",
                         status: str = "running") -> UUID:
        with self._get_cursor() as cursor:
            cursor.execute(
                "INSERT INTO agent_runs (workspace_id, agent_slug, caller_id, kind, status) "
                "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (str(workspace_id), agent_slug,
                 str(caller_id) if caller_id else None, kind, status),
            )
            return cursor.fetchone()["id"]

    def finish_agent_run(self, run_id: UUID, status: str, *,
                        tokens_in: int = 0, tokens_out: int = 0,
                        transcript_key: Optional[str] = None,
                        error: Optional[str] = None,
                        duration_ms: Optional[int] = None) -> None:
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE agent_runs SET status=%s, tokens_in=%s, tokens_out=%s, "
                "transcript_key=%s, error=%s, duration_ms=%s, finished_at=NOW() "
                "WHERE id=%s",
                (status, tokens_in, tokens_out, transcript_key, error,
                 duration_ms, str(run_id)),
            )

    def list_agent_runs(self, workspace_id: UUID, limit: int = 50) -> list[dict]:
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT id, kind, status, tokens_in, tokens_out, transcript_key, "
                "error, started_at, finished_at, duration_ms, caller_id "
                "FROM agent_runs WHERE workspace_id=%s ORDER BY started_at DESC LIMIT %s",
                (str(workspace_id), limit),
            )
            return [dict(r) for r in cursor.fetchall()]

    def count_active_agent_runs(self, workspace_id: UUID) -> int:
        """Currently running/queued runs — for the concurrency guard (D15)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS c FROM agent_runs "
                "WHERE workspace_id=%s AND status IN ('running','queued')",
                (str(workspace_id),),
            )
            row = cursor.fetchone()
            return int(row["c"]) if row else 0

    def last_agent_run_finished_at(self, workspace_id: UUID) -> "Optional[datetime]":
        """When the most recent run finished — the agent idle clock (fc2ee8af)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT MAX(finished_at) AS t FROM agent_runs WHERE workspace_id=%s",
                (str(workspace_id),),
            )
            row = cursor.fetchone()
            return row["t"] if row else None

    def agent_month_tokens(self, workspace_id: UUID) -> int:
        """Total tokens (in+out) this calendar month — for the quota (D15)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT COALESCE(SUM(tokens_in + tokens_out),0) AS t FROM agent_runs "
                "WHERE workspace_id=%s AND started_at >= date_trunc('month', NOW())",
                (str(workspace_id),),
            )
            row = cursor.fetchone()
            return int(row["t"]) if row else 0

    def get_deploys(self, workspace_id: UUID) -> list:
        """Deploy history (newest first) for an Application Runtime (D6)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT COALESCE(annotations->'deploys','[]'::jsonb) AS d "
                "FROM compute_workspaces WHERE id = %s",
                (str(workspace_id),),
            )
            row = cursor.fetchone()
            if not row:
                return []
            d = row["d"]
            return json.loads(d) if isinstance(d, str) else (d or [])

    def append_deploy(self, workspace_id: UUID, sha: str, ref: str,
                      at: str, note: str = "") -> list:
        """Prepend a deploy record and cap history at the last 5 SHAs (D6)."""
        history = [{"sha": sha, "ref": ref, "at": at, "note": note}]
        history += [h for h in self.get_deploys(workspace_id)][:4]
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE compute_workspaces "
                "SET annotations = jsonb_set(COALESCE(annotations,'{}'::jsonb), "
                "'{deploys}', %s::jsonb) WHERE id = %s",
                (json.dumps(history), str(workspace_id)),
            )
        return history

    # -- Application deploy attempts (CAT-390) ------------------------------
    # One row per deploy or rollback attempt, so any replica can report the
    # step a background deploy is on. The last-5 history above records only
    # what was actually deployed.

    _APP_DEPLOY_COLUMNS = (
        "id, workspace_id, kind, ref, status, step, commit_sha, previous_sha, "
        "reason, log_tail, requested_by, created_at, updated_at, finished_at, "
        "client, agent, conversation, connection"
    )
    _APP_DEPLOY_FIELDS = frozenset(
        {"status", "step", "commit_sha", "previous_sha", "reason", "log_tail"})

    def create_app_deploy(self, workspace_id: UUID, kind: str, ref: str,
                          requested_by: Optional[UUID],
                          origin: Optional[dict] = None) -> Optional[dict]:
        """Open a deploy attempt. ``None`` when the application already has one
        queued or running (the partial unique index allows one at a time).
        ``origin`` is where it came from (core/compute/deploy_origin.py)."""
        said = bounded(origin)
        try:
            with self._get_cursor() as cursor:
                cursor.execute(
                    "INSERT INTO compute_app_deploys (workspace_id, kind, ref, requested_by, "
                    "client, agent, conversation, connection) "
                    f"VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING {self._APP_DEPLOY_COLUMNS}",
                    (str(workspace_id), kind, ref,
                     str(requested_by) if requested_by else None,
                     said["client"], said["agent"], said["conversation"], said["connection"]),
                )
                return dict(cursor.fetchone())
        except psycopg2.errors.UniqueViolation:
            return None

    def get_app_deploy(self, deploy_id: UUID) -> Optional[dict]:
        with self._get_cursor() as cursor:
            cursor.execute(
                f"SELECT {self._APP_DEPLOY_COLUMNS} FROM compute_app_deploys WHERE id = %s",
                (str(deploy_id),),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def latest_app_deploy(self, workspace_id: UUID, active_only: bool = False) -> Optional[dict]:
        """The newest attempt for an application (or its queued/running one)."""
        active = "AND status IN ('queued', 'running') " if active_only else ""
        with self._get_cursor() as cursor:
            cursor.execute(
                f"SELECT {self._APP_DEPLOY_COLUMNS} FROM compute_app_deploys "
                f"WHERE workspace_id = %s {active}ORDER BY created_at DESC LIMIT 1",
                (str(workspace_id),),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def update_app_deploy(self, deploy_id: UUID, **fields) -> bool:
        """Advance a queued/running attempt and refresh its heartbeat. With no
        fields this is the heartbeat alone. A terminal status stamps
        ``finished_at``. False when the attempt is no longer queued or running
        (it was failed as stale, so the caller must stop)."""
        unknown = set(fields) - self._APP_DEPLOY_FIELDS
        if unknown:
            raise ValueError(f"unknown deploy fields: {sorted(unknown)}")
        sets = ["updated_at = NOW()"]
        params: list = []
        for name, value in fields.items():
            sets.append(f"{name} = %s")
            params.append(value)
        if fields.get("status") in ("succeeded", "failed"):
            sets.append("finished_at = NOW()")
        params.append(str(deploy_id))
        with self._get_cursor() as cursor:
            cursor.execute(
                f"UPDATE compute_app_deploys SET {', '.join(sets)} "
                "WHERE id = %s AND status IN ('queued', 'running')",
                params,
            )
            return cursor.rowcount > 0

    def fail_stale_app_deploys(self, workspace_id: UUID, stale_seconds: int,
                               reason: str) -> int:
        """Fail attempts whose worker stopped sending a heartbeat (the compute
        pod that ran them restarted), so they neither report "running" for
        ever nor block the next deploy."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE compute_app_deploys "
                "SET status = 'failed', reason = %s, finished_at = NOW(), updated_at = NOW() "
                "WHERE workspace_id = %s AND status IN ('queued', 'running') "
                "AND updated_at < NOW() - make_interval(secs => %s)",
                (reason, str(workspace_id), int(stale_seconds)),
            )
            return cursor.rowcount

    def delete_workspace_row(self, workspace_id: UUID) -> None:
        """Hard-delete the workspace row (only for orphan cleanup)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM compute_workspaces WHERE id = %s",
                (str(workspace_id),),
            )

    def set_workspace_locked(self, workspace_id: UUID, locked: bool) -> None:
        """Set the ``locked`` flag. On an orphaned (terminated) volume this is
        the Storage-page pin/keep toggle: a locked volume is exempt from the
        orphaned-volume reaper (see the reconciler) so it is retained until
        explicitly cleared."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE compute_workspaces SET locked = %s, updated_at = now() "
                "WHERE id = %s",
                (bool(locked), str(workspace_id)),
            )

    # =====================================================================
    # Access control
    # =====================================================================

    def resolve_effective_access(
        self, workspace_id: UUID, user_id: UUID
    ) -> Optional[WorkspaceAccessLevel]:
        """Return the caller's effective access level using the DB helper.

        None for a private application or a model's container unless the
        caller owns it or is a super-admin: no group grant opens those."""
        with self._get_cursor() as cursor:
            cursor.execute(
                f"""
                SELECT CASE
                    WHEN {_OWNER_ONLY} AND w.owner_id <> %s AND NOT EXISTS (
                        SELECT 1 FROM public.users u JOIN public.roles r ON r.id = u.role_id
                        WHERE u.id = %s AND r.name = 'super_admin')
                    THEN NULL
                    ELSE resolve_workspace_access(%s, w.id) END AS access
                FROM compute_workspaces w WHERE w.id = %s
                """,
                (str(user_id), str(user_id), str(user_id), str(workspace_id)),
            )
            row = cursor.fetchone()
            if not row or row["access"] is None:
                return None
            return WorkspaceAccessLevel(row["access"])

    def list_workspace_access_grants(
        self, workspace_id: UUID
    ) -> list[WorkspaceGroupAccess]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT cwa.group_id, g.name AS group_name, cwa.access_level,
                       cwa.granted_at, cwa.granted_by
                FROM compute_workspace_access cwa
                JOIN groups g ON g.id = cwa.group_id
                WHERE cwa.workspace_id = %s
                ORDER BY g.name
                """,
                (str(workspace_id),),
            )
            return [
                WorkspaceGroupAccess(
                    group_id=r["group_id"],
                    group_name=r["group_name"],
                    access_level=WorkspaceAccessLevel(r["access_level"]),
                    granted_at=r["granted_at"],
                    granted_by=r["granted_by"],
                )
                for r in cursor.fetchall()
            ]

    def replace_workspace_access(
        self,
        workspace_id: UUID,
        grants: list[WorkspaceGroupAccess],
        *,
        granted_by: UUID,
    ) -> None:
        """Replace the full set of per-workspace group grants atomically."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM compute_workspace_access WHERE workspace_id = %s",
                (str(workspace_id),),
            )
            for grant in grants:
                cursor.execute(
                    """
                    INSERT INTO compute_workspace_access
                        (workspace_id, group_id, access_level, granted_by)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (
                        str(workspace_id),
                        str(grant.group_id),
                        grant.access_level.value,
                        str(granted_by),
                    ),
                )

    # =====================================================================
    # Workspace SSH keys
    # =====================================================================

    def create_ssh_key(
        self,
        *,
        user_id: UUID,
        name: str,
        public_key: str,
        fingerprint: str,
    ) -> dict[str, Any]:
        try:
            with self._get_cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO compute_workspace_ssh_keys
                        (user_id, name, public_key, fingerprint)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id, name, public_key, fingerprint, created_at
                    """,
                    (str(user_id), name, public_key, fingerprint),
                )
                return dict(cursor.fetchone())
        except psycopg2.errors.UniqueViolation as e:
            raise DuplicateSshKeyError(
                f"a key with fingerprint {fingerprint} is already registered"
            ) from e

    def list_ssh_keys(self, user_id: UUID) -> list[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, name, public_key, fingerprint, created_at
                FROM compute_workspace_ssh_keys
                WHERE user_id = %s
                ORDER BY created_at
                """,
                (str(user_id),),
            )
            return [dict(row) for row in cursor.fetchall()]

    def delete_ssh_key(self, key_id: UUID, user_id: UUID) -> bool:
        """Delete the key; scoped to the owner so callers can't cross users."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                DELETE FROM compute_workspace_ssh_keys
                WHERE id = %s AND user_id = %s
                """,
                (str(key_id), str(user_id)),
            )
            return cursor.rowcount > 0

    def list_ssh_public_keys(self, user_id: UUID) -> list[str]:
        """Just the key material, in registration order (authorized_keys)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT public_key
                FROM compute_workspace_ssh_keys
                WHERE user_id = %s
                ORDER BY created_at
                """,
                (str(user_id),),
            )
            return [row["public_key"] for row in cursor.fetchall()]

    # =====================================================================
    # Audit
    # =====================================================================

    def log_audit(
        self,
        *,
        action: str,
        actor_id: Optional[UUID],
        workspace_id: Optional[UUID] = None,
        runtime_id: Optional[UUID] = None,
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO compute_audit_log
                    (workspace_id, runtime_id, action, actor_id, details)
                -- A service account has no users row; its action still counts.
                VALUES (%s, %s, %s, (SELECT id FROM public.users WHERE id = %s), %s)
                """,
                (
                    str(workspace_id) if workspace_id else None,
                    str(runtime_id) if runtime_id else None,
                    action,
                    str(actor_id) if actor_id else None,
                    json.dumps(details or {}),
                ),
            )

    def log_deployment_audit(self, *, action: str, actor_id: Optional[UUID],
                             details: dict[str, Any], workspace_id: Any = None) -> None:
        """One ``deployment.<action>`` record (core/compute/deployment_audit.py)."""
        with self._get_cursor() as cursor:
            insert_audit(cursor, action=action, actor_id=actor_id, details=details,
                         workspace_id=workspace_id)

    def find_active_person(self, *, user_id: Any = None,
                           email: Optional[str] = None) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            return find_active_person(cursor, user_id=user_id, email=email)

    # =====================================================================
    # Ownership (CAT-399). Every step is a compare-and-set on the row, so a
    # start, a deploy or an access change that arrives meanwhile either loses
    # or makes the transfer lose; the two never both happen.
    # =====================================================================

    def claim_workspace_start(self, workspace_id: UUID, owner_id: UUID) -> bool:
        """stopped/error -> starting, only while ``owner_id`` still owns it:
        the credentials a start mints are that person's."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE compute_workspaces
                   SET status = 'starting', status_message = 'Recreating workload',
                       last_started_at = NOW(), terminated_at = NULL
                   WHERE id = %s AND owner_id = %s
                     AND status::text IN ('stopped', 'error')""",
                (str(workspace_id), str(owner_id)))
            return cursor.rowcount == 1

    def claim_transfer(self, workspace_id: UUID, owner_id: UUID, access_tier: str,
                       transfer: dict[str, Any]) -> bool:
        """Take an application out of service for a change of owner. False when
        it changed since the caller was authorized (owner, tier, lock, status)
        or a deploy is running. It stays ``stopping`` until the transfer ends,
        which no start accepts.

        ``transfer`` (``id``, ``to``, ``by`` ...) is kept on the row, written
        with the status, so every replica can report it and another one can
        finish it. ``beat`` is when its worker was last seen."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE compute_workspaces w
                   SET status = 'stopping', status_message = %s,
                       annotations = COALESCE(annotations, '{}'::jsonb) || jsonb_build_object(
                           'transfer', %s::jsonb || jsonb_build_object(
                               'status', 'running', 'started_at', NOW(),
                               'beat', EXTRACT(EPOCH FROM NOW())))
                   WHERE w.id = %s AND w.owner_id = %s AND w.access_tier = %s
                     AND w.type::text = 'application' AND NOT w.locked
                     AND w.status::text IN ('ready', 'stopped', 'error')
                     AND NOT EXISTS (
                         SELECT 1 FROM compute_app_deploys d
                         WHERE d.workspace_id = w.id
                           AND d.status IN ('queued', 'running'))""",
                (TRANSFER_MESSAGE, json.dumps(transfer, default=str), str(workspace_id),
                 str(owner_id), access_tier))
            return cursor.rowcount == 1

    def get_transfer(self, workspace_id: UUID) -> Optional[dict[str, Any]]:
        """The latest change of owner of an application, however it ended."""
        with self._get_cursor() as cursor:
            cursor.execute("SELECT annotations->'transfer' AS t FROM compute_workspaces "
                           "WHERE id = %s", (str(workspace_id),))
            row = cursor.fetchone()
            return row["t"] if row else None

    def touch_transfer(self, workspace_id: UUID, transfer_id: str) -> bool:
        """The worker is alive. False when the transfer is no longer its to do."""
        with self._get_cursor() as cursor:
            cursor.execute(
                f"""UPDATE compute_workspaces SET annotations = jsonb_set(
                        annotations, '{{transfer,beat}}', to_jsonb(EXTRACT(EPOCH FROM NOW())))
                    WHERE id = %s AND {_TRANSFERRING}""", (str(workspace_id), transfer_id))
            return cursor.rowcount == 1

    def release_transfer(self, workspace_id: UUID, transfer_id: str) -> None:
        """The worker is going away: let the next sweep take the transfer over."""
        with self._get_cursor() as cursor:
            cursor.execute(
                f"""UPDATE compute_workspaces
                    SET annotations = jsonb_set(annotations, '{{transfer,beat}}', '0')
                    WHERE id = %s AND {_TRANSFERRING}""", (str(workspace_id), transfer_id))

    def take_over_transfers(self, stale_seconds: int) -> list[tuple[UUID, dict[str, Any]]]:
        """Claim the transfers whose worker is gone."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE compute_workspaces SET annotations = jsonb_set(
                       annotations, '{transfer,beat}', to_jsonb(EXTRACT(EPOCH FROM NOW())))
                   WHERE annotations->'transfer'->>'status' = 'running'
                     AND (annotations->'transfer'->>'beat')::numeric
                         < EXTRACT(EPOCH FROM NOW()) - %s
                   RETURNING id, annotations->'transfer' AS t""", (int(stale_seconds),))
            return [(r["id"], r["t"]) for r in cursor.fetchall()]

    def complete_transfer(self, workspace_id: UUID, transfer_id: str, old_owner_id: UUID,
                          new_owner_id: UUID, access_token_enc: str) -> bool:
        """Hand a claimed application over, in one transaction: new owner,
        stopped, no credential of the former owner recorded, a new URL token,
        and none of the group grants the former owner gave (an editor grant
        could start it, and so spend the new owner's permissions)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                f"""UPDATE compute_workspaces
                   SET owner_id = %s, status = 'stopped', last_stopped_at = NOW(),
                       status_message = 'Transferred to a new owner, who has to start it',
                       lake_key_id = NULL, model_key_id = NULL, serving_token_id = NULL,
                       access_token_enc = %s,
                       annotations = annotations || jsonb_build_object(
                           'transferred', true, 'transfer', annotations->'transfer'
                               || jsonb_build_object('status', 'succeeded', 'finished_at', NOW()))
                   WHERE id = %s AND owner_id = %s AND {_TRANSFERRING}""",
                (str(new_owner_id), access_token_enc, str(workspace_id), str(old_owner_id),
                 transfer_id))
            if cursor.rowcount != 1:
                return False
            cursor.execute("DELETE FROM compute_workspace_access WHERE workspace_id = %s",
                           (str(workspace_id),))
            return True

    def abandon_transfer(self, workspace_id: UUID, transfer_id: str, status: str,
                         reason: str) -> bool:
        """End a transfer that did not happen; the owner is unchanged. The
        application gets ``status`` unless something else has moved it on.
        False when the transfer had already ended."""
        with self._get_cursor() as cursor:
            cursor.execute(
                f"""UPDATE compute_workspaces
                    SET status = CASE WHEN {_TRANSFERRING} THEN %s::workspace_status
                                      ELSE status END,
                        status_message = CASE WHEN {_TRANSFERRING} THEN %s
                                              ELSE status_message END,
                        annotations = jsonb_set(annotations, '{{transfer}}',
                            annotations->'transfer' || jsonb_build_object(
                                'status', 'failed', 'reason', %s::text, 'finished_at', NOW()))
                    WHERE id = %s AND annotations->'transfer'->>'status' = 'running'
                      AND annotations->'transfer'->>'id' = %s""",
                (transfer_id, WorkspaceStatus(status).value, transfer_id,
                 f"Not transferred: {reason}", reason, str(workspace_id), transfer_id))
            return cursor.rowcount == 1

    def transferred_to(self, workspace_id: UUID) -> Optional[str]:
        """The owner's email when the application has ever changed owner (the
        clone on its volume was then made with someone else's Git credential),
        else None."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT u.email FROM compute_workspaces w
                   JOIN public.users u ON u.id = w.owner_id
                   WHERE w.id = %s AND (w.annotations->>'transferred')::boolean""",
                (str(workspace_id),))
            row = cursor.fetchone()
            return row["email"] if row else None

    def set_model_runtime_owner(self, runtime_id: Any, owner_id: Any) -> bool:
        """The container of a model deployment follows the deployment's owner.
        Model containers only: they hold no credential of anyone's."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE compute_workspaces SET owner_id = %s
                   WHERE id = %s AND type::text = 'model'""",
                (str(owner_id), str(runtime_id)))
            return cursor.rowcount == 1

    def model_deployment_access(self, workspace: str, project: str,
                                model: str) -> Optional[dict[str, Any]]:
        """Owner and access of a live model deployment, from serving's tables
        (same database), or None when there is none."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT d.access, COALESCE(d.owner_id, d.created_by) AS owner_id
                   FROM serving.deployments d JOIN serving.models m ON m.id = d.model_id
                   WHERE m.workspace = %s AND m.project = %s AND m.slug = %s
                     AND d.deleted_at IS NULL""", (workspace, project, model))
            row = cursor.fetchone()
            return dict(row) if row else None

    # =====================================================================
    # Read-only accessors for provisioner composition
    # =====================================================================

    def get_runtime(self, runtime_id: UUID) -> Optional[Runtime]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT r.*, u.display_name AS owner_name,
                       (r.dockerfile IS NOT NULL) AS has_dockerfile,
                       av.version_number AS active_version_number,
                       av.image_tag       AS active_image_tag,
                       (SELECT COUNT(*) FROM compute_builds b WHERE b.runtime_id = r.id) AS version_count
                FROM compute_runtimes r
                LEFT JOIN public.users u ON u.id = r.owner_id
                LEFT JOIN compute_builds av ON av.id = r.active_version_id
                WHERE r.id = %s
                """,
                (str(runtime_id),),
            )
            row = cursor.fetchone()
            return _row_to_runtime(row) if row else None

    def get_runtime_by_slug(self, slug: str) -> Optional[Runtime]:
        """Resolve a Container definition by its slug (used by the Reaction
        dispatcher to turn a reaction's container_slug into a runtime_id)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT r.*, u.display_name AS owner_name,
                       (r.dockerfile IS NOT NULL) AS has_dockerfile,
                       av.version_number AS active_version_number,
                       av.image_tag       AS active_image_tag,
                       (SELECT COUNT(*) FROM compute_builds b WHERE b.runtime_id = r.id) AS version_count
                FROM compute_runtimes r
                LEFT JOIN public.users u ON u.id = r.owner_id
                LEFT JOIN compute_builds av ON av.id = r.active_version_id
                WHERE r.slug = %s
                """,
                (slug,),
            )
            row = cursor.fetchone()
            return _row_to_runtime(row) if row else None

    def list_runtimes(self) -> list[Runtime]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT r.*, u.display_name AS owner_name,
                       (r.dockerfile IS NOT NULL) AS has_dockerfile,
                       av.version_number AS active_version_number,
                       av.image_tag       AS active_image_tag,
                       (SELECT COUNT(*) FROM compute_builds b WHERE b.runtime_id = r.id) AS version_count
                FROM compute_runtimes r
                LEFT JOIN public.users u ON u.id = r.owner_id
                LEFT JOIN compute_builds av ON av.id = r.active_version_id
                ORDER BY r.name
                """
            )
            return [_row_to_runtime(r) for r in cursor.fetchall()]

    def get_build(self, build_id: UUID) -> Optional[ComputeBuild]:
        """Fetch a single build row. Shared between admin and user-facing
        code paths — the provisioner resolves pinned runtime versions via
        this method when launching a workspace."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM compute_builds WHERE id = %s",
                (str(build_id),),
            )
            row = cursor.fetchone()
            return _row_to_build(row) if row else None

    def get_package(self, package_id: UUID) -> Optional[PackageBundle]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT p.*, u.display_name AS owner_name
                FROM compute_packages p
                LEFT JOIN public.users u ON u.id = p.owner_id
                WHERE p.id = %s
                """,
                (str(package_id),),
            )
            row = cursor.fetchone()
            return _row_to_package(row) if row else None

    def get_template(self, template_id: UUID) -> Optional[Template]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT t.*,
                       r.name AS runtime_name,
                       p.name AS package_name,
                                          u.display_name AS owner_name
                FROM compute_templates t
                LEFT JOIN compute_runtimes r   ON r.id = t.runtime_id
                LEFT JOIN compute_packages p   ON p.id = t.package_id
                LEFT JOIN public.users u       ON u.id = t.owner_id
                WHERE t.id = %s
                """,
                (str(template_id),),
            )
            row = cursor.fetchone()
            return _row_to_template(row) if row else None

    # =====================================================================
    # Reaper (admin reclamation) config — single JSON row, lazily created
    # =====================================================================

    REAPER_DEFAULTS = {
        "hibernate_enabled": True,
        "idle_hibernate_hours": 4,
        "delete_enabled": False,
        "delete_after_hibernated_days": 14,
        # Orphaned-volume reaper: a destroyed runtime retains its volume as an
        # orphaned volume (recoverable via the Storage page) for this many hours,
        # then the reconciler hard-deletes the PVC/Longhorn volume + the DB row.
        # 0 disables the reaper (volumes are retained indefinitely).
        "orphan_retention_hours": 48,
    }

    def _ensure_reaper_table(self, cursor) -> None:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS compute_reaper_config (
                id int PRIMARY KEY DEFAULT 1 CHECK (id = 1),
                config jsonb NOT NULL,
                updated_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )

    def get_reaper_config(self) -> dict[str, Any]:
        with self._get_cursor() as cursor:
            self._ensure_reaper_table(cursor)
            cursor.execute("SELECT config FROM compute_reaper_config WHERE id = 1")
            row = cursor.fetchone()
            cfg = dict(self.REAPER_DEFAULTS)
            if row:
                cfg.update(row["config"] or {})
            return cfg

    def set_reaper_config(self, config: dict[str, Any]) -> dict[str, Any]:
        merged = dict(self.REAPER_DEFAULTS)
        merged.update({k: config[k] for k in self.REAPER_DEFAULTS if k in config})
        with self._get_cursor() as cursor:
            self._ensure_reaper_table(cursor)
            cursor.execute(
                """
                INSERT INTO compute_reaper_config (id, config, updated_at)
                VALUES (1, %s, now())
                ON CONFLICT (id) DO UPDATE SET config = EXCLUDED.config,
                                               updated_at = now()
                """,
                (json.dumps(merged),),
            )
        return merged

    # =====================================================================
    # Helpers
    # =====================================================================

    def _fetch_workspace(self, cursor, workspace_id) -> Optional[Workspace]:
        """Fetch a workspace row with the standard JOINs."""
        cursor.execute(
            f"SELECT {_WORKSPACE_COLUMNS} {_WORKSPACE_JOINS} WHERE w.id = %s",
            (str(workspace_id),),
        )
        row = cursor.fetchone()
        return _row_to_workspace(row) if row else None


# ---------------------------------------------------------------------------
# Row → model conversions (kept as module-level free functions so tests can
# exercise them without spinning up a repository)
# ---------------------------------------------------------------------------


def _row_to_workspace(row: dict[str, Any]) -> Workspace:
    annotations = row.get("annotations") or {}
    if isinstance(annotations, str):
        try:
            annotations = json.loads(annotations)
        except ValueError:
            annotations = {}

    init = None
    raw_init = annotations.get("init_progress") if isinstance(annotations, dict) else None
    if isinstance(raw_init, dict):
        init = InitProgress(
            total=int(raw_init.get("total") or 0),
            completed=int(raw_init.get("completed") or 0),
            current=raw_init.get("current"),
        )

    return Workspace(
        id=row["id"],
        slug=row["slug"],
        name=row["name"],
        description=row.get("description"),
        status=WorkspaceStatus(row["status"]),
        status_message=row.get("status_message"),
        provision_phase=(annotations.get("provision_phase")
                         if isinstance(annotations, dict) else None),
        type=RuntimeType(row.get("type") or "development"),
        subdomain=row.get("subdomain"),
        app_command=row.get("app_command"),
        app_port=row.get("app_port"),
        app_health_path=row.get("app_health_path"),
        access_tier=AccessTier(row.get("access_tier") or "workspace"),
        config_source=row.get("config_source"),
        protocol_port=row.get("protocol_port"),
        always_on=bool(row.get("always_on")),
        idle_timeout_minutes=int(row.get("idle_timeout_minutes") or 30),
        token_quota_monthly=row.get("token_quota_monthly"),
        agent_state=row.get("agent_state"),
        agent_exit_code=row.get("agent_exit_code"),
        agent_output=row.get("agent_output"),
        agent_timeout_seconds=row.get("agent_timeout_seconds"),
        agent_reaction_id=row.get("agent_reaction_id"),
        agent_correlation_id=row.get("agent_correlation_id"),
        agent_started_at=row.get("agent_started_at"),
        agent_finished_at=row.get("agent_finished_at"),
        agent_hibernate_on_completion=bool(row.get("agent_hibernate_on_completion")),
        runtime_id=row["runtime_id"],
        runtime_name=row.get("runtime_name"),
        runtime_slug=row.get("runtime_slug"),
        runtime_app_port=row.get("runtime_app_port"),
        package_id=row.get("package_id"),
        package_name=row.get("package_name"),
        template_id=row.get("template_id"),
        cpus=float(row["cpus"]),
        memory_mb=int(row["memory_mb"]),
        storage_gb=int(row["storage_gb"]),
        namespace=row["namespace"],
        ingress_host=row.get("ingress_host"),
        workspace_url=(f"https://{row['ingress_host']}"
                       if row.get("ingress_host") else None),
        ssh_nodeport=row.get("ssh_nodeport"),
        project_ref=row.get("project_ref"),
        workspace_ref=row.get("workspace_ref"),
        lake_key_id=row.get("lake_key_id"),
        lake_tables=row.get("lake_tables"),
        headless_service_account_id=row.get("headless_service_account_id"),
        model_key_id=row.get("model_key_id"),
        serving_token_id=row.get("serving_token_id"),
        locked=bool(row["locked"]),
        owner_id=row["owner_id"],
        owner_name=row.get("owner_name"),
        init_progress=init,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        ready_at=row.get("ready_at"),
        last_started_at=row.get("last_started_at"),
        last_stopped_at=row.get("last_stopped_at"),
        terminated_at=row.get("terminated_at"),
        paused_at=row.get("paused_at"),
    )


def _parse_supported_types(raw: Any) -> list[RuntimeType]:
    """Normalize a Postgres ``runtime_type[]`` value into RuntimeType list.

    psycopg may hand back a Python list or the ``{a,b}`` array literal string
    depending on whether the enum-array OID is registered. Fall back to
    ``[development]`` for anything unrecognized so reads never fail.
    """
    if isinstance(raw, str):
        raw = [t for t in raw.strip("{}").split(",") if t]
    if not isinstance(raw, (list, tuple)) or not raw:
        return [RuntimeType.DEVELOPMENT]
    out: list[RuntimeType] = []
    for t in raw:
        try:
            out.append(RuntimeType(str(t).strip('"')))
        except ValueError:
            continue
    return out or [RuntimeType.DEVELOPMENT]


def _row_to_runtime(row: dict[str, Any]) -> Runtime:
    return Runtime(
        id=row["id"],
        slug=row["slug"],
        name=row["name"],
        description=row.get("description"),
        image=row["image"],
        app_port=int(row["app_port"]),
        supported_types=_parse_supported_types(row.get("supported_types")),
        supports_pause=bool(row.get("supports_pause", True)),
        source_type=ComputeRuntimeSourceType(row["source_type"]),
        source_image=row.get("source_image"),
        has_dockerfile=bool(row.get("has_dockerfile", False)),
        status=ComputeRuntimeStatus(row["status"]),
        owner_id=row.get("owner_id"),
        owner_name=row.get("owner_name"),
        active_version_id=row.get("active_version_id"),
        active_version_number=row.get("active_version_number"),
        active_image_tag=row.get("active_image_tag"),
        version_count=int(row.get("version_count") or 0),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_package(row: dict[str, Any]) -> PackageBundle:
    requirements = row.get("requirements") or []
    if isinstance(requirements, str):
        try:
            requirements = json.loads(requirements)
        except ValueError:
            requirements = []
    parsed = [PackageRequirement(**r) for r in requirements if isinstance(r, dict)]
    return PackageBundle(
        id=row["id"],
        name=row["name"],
        description=row.get("description"),
        requirements=parsed,
        owner_id=row.get("owner_id"),
        owner_name=row.get("owner_name"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )



def _row_to_build(row: dict[str, Any]) -> ComputeBuild:
    return ComputeBuild(
        id=row["id"],
        runtime_id=row["runtime_id"],
        kaniko_job_name=row["kaniko_job_name"],
        status=ComputeBuildStatus(row["status"]),
        logs=row.get("logs"),
        started_by=row.get("started_by"),
        started_at=row["started_at"],
        finished_at=row.get("finished_at"),
        version_number=row.get("version_number"),
        image_tag=row.get("image_tag"),
        dockerfile=row.get("dockerfile"),
        note=row.get("note"),
        is_active=bool(row.get("is_active", False)),
        deprecated_at=row.get("deprecated_at"),
        deprecated_by=row.get("deprecated_by"),
    )


def _row_to_template(row: dict[str, Any]) -> Template:
    return Template(
        id=row["id"],
        name=row["name"],
        description=row.get("description"),
        runtime_id=row["runtime_id"],
        runtime_name=row.get("runtime_name"),
        package_id=row.get("package_id"),
        package_name=row.get("package_name"),
        cpus=float(row["cpus"]),
        memory_mb=int(row["memory_mb"]),
        storage_gb=int(row["storage_gb"]),
        owner_id=row.get("owner_id"),
        owner_name=row.get("owner_name"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


__all__ = [
    "ComputeRepository",
]
