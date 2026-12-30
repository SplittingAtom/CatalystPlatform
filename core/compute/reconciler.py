"""Background reconciliation for the Compute module.

Runs inside the compute process as an ``asyncio`` task. Responsibilities:

1. **Status reconciliation** — for every non-terminated workspace, refresh
   the DB status against the actual k8s deployment. Catches cases where a
   pod became ready while no one was watching, or a deployment was
   externally deleted.

2. **Orphan cleanup** — find k8s namespaces matching the workspace prefix
   that no longer have a (non-terminated) DB row and delete them.
   Defensive: catches namespaces that survived a failed create path or
   were created out-of-band.

3. **Lake key renewal** — a running Runtime's lake key is kept from
   expiring; stop and delete revoke it (CAT-381).

4. **Certificate copies** — each Runtime namespace holds a copy of the
   wildcard certificates; a renewed original is copied again (CAT-407).

The loop is cheap: ``list namespaces`` + ``count(*)`` on a tiny table +
one GET per live workspace. Default interval is 60s; set
``COMPUTE_RECONCILE_INTERVAL_SECONDS=0`` to disable entirely.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from core.compute.config import get_compute_settings
from core.compute.first_commit import record_first_commit
from core.compute.k8s_client import K8sClient, get_k8s_client
from core.compute.metrics import (
    observe_cluster_snapshot,
    observe_lake_keys,
    observe_tls_copies,
    observe_workspace_counts,
)
from core.compute.provisioner import WorkspaceProvisioner
from core.compute.tls_copies import refresh_tls_copies
from core.compute.repository import ComputeRepository
from core.compute.retained import is_deleted
from models.compute import WorkspaceStatus

# Placeholder UUID used when we call user-scoped list helpers with
# ``is_super_admin=True`` (the user id is ignored in that branch).
_SYSTEM_USER = UUID("00000000-0000-0000-0000-000000000000")

# Instances the reaper hibernated whose "Auto-hibernated (idle)" stamp is
# still pending — the stop flow's own status update would overwrite an
# immediate stamp, so we apply it on the next sweep once they are STOPPED.
_pending_idle_stamp: set[UUID] = set()
# Instability tracking (D10): per-Runtime (window_start, restart_count_at_start)
# and the set of ids currently in a signalled unstable episode.
_restart_window: dict[UUID, tuple] = {}
_unstable_episodes: set[UUID] = set()

logger = logging.getLogger(__name__)


DEFAULT_INTERVAL_SECONDS = 60

# A workspace namespace younger than this with no DB row is a create in
# flight (TOCTOU vs. the orphan-cleanup DB snapshot), never an orphan.
_ORPHAN_NS_GRACE_SECONDS = int(
    os.environ.get("COMPUTE_ORPHAN_NS_GRACE_SECONDS", "900")
)


def _interval_from_env() -> int:
    raw = os.environ.get("COMPUTE_RECONCILE_INTERVAL_SECONDS", "")
    if not raw.strip():
        return DEFAULT_INTERVAL_SECONDS
    try:
        return max(0, int(raw))
    except ValueError:
        return DEFAULT_INTERVAL_SECONDS


_DEPLOYED_TYPES = ("application", "model")


def _type(ws) -> str:
    rtype = getattr(ws, "type", "")
    return str(getattr(rtype, "value", rtype))


async def reconcile_once(
    repository: ComputeRepository,
    k8s: K8sClient,
    *,
    orphan_cleanup: bool = True,
) -> dict[str, int]:
    """Run a single reconciliation pass.

    Returns counters (useful for tests). Logs any errors but never raises.
    """
    settings = get_compute_settings()
    stats = {
        "refreshed": 0,
        "marked_terminated": 0,
        "orphans_deleted": 0,
        "errors": 0,
    }

    provisioner = WorkspaceProvisioner(
        repository=repository, k8s=k8s, settings=settings,
    )

    # Admin-tunable reclamation rules (compute_reaper_config). Falls back
    # to defaults (hibernate on, delete off) if the read fails.
    try:
        reaper = repository.get_reaper_config()
    except Exception as e:
        logger.debug("reconcile: reaper config read failed: %s", e)
        reaper = dict(ComputeRepository.REAPER_DEFAULTS)

    # --- 0. Lake keys of running Runtimes (needs only the database) -----
    try:
        renewed = await asyncio.to_thread(repository.renew_lake_keys)
        stats["lake_keys_renewed"] = renewed
        if renewed:
            logger.info("reconcile: renewed %d lake key(s)", renewed)
    except Exception as e:
        logger.warning("reconcile: lake key renewal failed: %s", e)
        stats["errors"] += 1

    # --- 0b. Certificate copies in the Runtime namespaces ---------------
    try:
        updated, failed = await refresh_tls_copies(k8s, settings)
        stats["tls_copies_updated"] = updated
        stats["errors"] += failed
        if updated:
            logger.info("reconcile: updated %d certificate copies", updated)
    except Exception as e:
        # Not the message: an API error can repeat the Secret.
        logger.warning("reconcile: certificate copies: refresh failed: %s", type(e).__name__)
        stats["errors"] += 1

    # --- 1. Refresh per-workspace status --------------------------------
    try:
        workspaces = repository.list_workspaces_for_user(
            _SYSTEM_USER,
            is_super_admin=True,
            include_terminated=False,
        )
    except Exception as e:
        logger.warning("reconcile: list_workspaces_for_user failed: %s", e)
        stats["errors"] += 1
        workspaces = []

    for ws in workspaces:
        try:
            ns_exists = await k8s.namespace_exists(ws.namespace)
        except Exception as e:
            logger.debug("reconcile namespace_exists(%s): %s", ws.namespace, e)
            stats["errors"] += 1
            continue

        if not ns_exists:
            if ws.status != WorkspaceStatus.TERMINATED:
                try:
                    repository.update_workspace_status(
                        ws.id, WorkspaceStatus.TERMINATED,
                        status_message="Namespace not found in cluster",
                        terminated_at_now=True,
                    )
                    stats["marked_terminated"] += 1
                    from core.event_publishers import publish_runtime_event
                    publish_runtime_event(
                        "deleted", ws.slug, ws.id, runtime=ws,
                        runtime_type=getattr(ws, "type", "development"),
                        legacy_event="workspace.terminated",
                        data={"reason": "namespace missing"},
                    )
                except Exception as e:
                    logger.debug("mark_terminated failed for %s: %s", ws.slug, e)
                    stats["errors"] += 1
            continue

        # Headless batch Agent Runtimes (spec 0caa3c5e P1) run as a Job, not a
        # Deployment — drive them from Job state (started → completed/failed/
        # timeout, capture output, terminate) instead of the Deployment refresh.
        if ws.agent_state in ("pending", "running"):
            try:
                await provisioner.reconcile_agent_run(ws)
                stats["refreshed"] += 1
            except Exception as e:
                logger.debug("reconcile_agent_run(%s): %s", ws.slug, e)
                stats["errors"] += 1
            continue

        try:
            refreshed = await provisioner.refresh_workspace_runtime_status(ws.id)
            stats["refreshed"] += 1
        except Exception as e:
            logger.debug("refresh_workspace_runtime_status(%s): %s", ws.slug, e)
            stats["errors"] += 1
            continue

        # The commit a new application runs (CAT-400).
        if refreshed.status == WorkspaceStatus.READY and _type(refreshed) == "application":
            await record_first_commit(repository, k8s, refreshed)

        # --- Instability (D10): >=3 restarts / 15 min -> Degraded +
        #     compute.runtime.unstable ONCE per episode; cleared when healthy.
        if refreshed.status == WorkspaceStatus.READY:
            try:
                h = await provisioner.runtime_health(refreshed.namespace, refreshed.slug)
                rc = int(h.get("restart_count", 0))
                now = datetime.now(timezone.utc)
                base = _restart_window.get(refreshed.id)
                if base is None or (now - base[0]).total_seconds() > 900 or rc < base[1]:
                    _restart_window[refreshed.id] = (now, rc)
                    _unstable_episodes.discard(refreshed.id)
                elif rc - base[1] >= 3 and refreshed.id not in _unstable_episodes:
                    _unstable_episodes.add(refreshed.id)
                    repository.update_workspace_status(
                        refreshed.id, refreshed.status,
                        status_message=f"Degraded: {h.get('crash_reason') or 'repeated restarts'}")
                    from core.event_publishers import publish_runtime_event
                    publish_runtime_event(
                        "unstable", refreshed.slug, refreshed.id, runtime=refreshed,
                        runtime_type=getattr(refreshed, "type", "development"),
                        data={"restart_count": rc, "reason": h.get("crash_reason"),
                              "window_minutes": 15})
                    if str(getattr(getattr(refreshed, "type", None), "value",
                                   getattr(refreshed, "type", ""))) == "application":
                        from core.event_publishers import publish_application_event
                        publish_application_event(
                            "unhealthy", refreshed,
                            data={"reason": (h.get("crash_reason")
                                             or "the application keeps restarting"),
                                  "restart_count": rc, "window_minutes": 15})
                    logger.info("runtime %s degraded: %s restarts", refreshed.slug, rc)
                if h.get("health") == "ok":
                    _unstable_episodes.discard(refreshed.id)
            except Exception as e:
                logger.debug("instability check(%s): %s", refreshed.slug, e)

        # Deferred reaper stamp (see _pending_idle_stamp above). The stop
        # flow's async teardown writes its own final message, so re-apply
        # each sweep until the stamp is observed to stick; drop the pending
        # mark if the instance leaves STOPPED (e.g. resumed).
        if refreshed.id in _pending_idle_stamp:
            if refreshed.status != WorkspaceStatus.STOPPED:
                if refreshed.status not in (WorkspaceStatus.STOPPING,):
                    _pending_idle_stamp.discard(refreshed.id)
            elif refreshed.status_message == "Auto-hibernated (idle)":
                _pending_idle_stamp.discard(refreshed.id)
            else:
                try:
                    repository.update_workspace_status(
                        refreshed.id, WorkspaceStatus.STOPPED,
                        status_message="Auto-hibernated (idle)",
                    )
                except Exception:
                    pass

        # --- Auto-hibernate idle READY instances -------------------------
        # Idle = low CPU AND ready longer than the idle window. Hibernate
        # (= stop) removes the deployment but keeps the PV; wake-on-invoke /
        # resume brings it back. Development uses Decision-5 (D3); Agents use
        # their own idle_timeout with wake-on-invoke (D14); always_on skips it.
        # Applications never idle-hibernate.
        _rt = str(getattr(getattr(refreshed, "type", None), "value",
                          getattr(refreshed, "type", "development")) or "development")
        if _rt == "development":
            if reaper.get("hibernate_enabled"):
                idle_seconds = (int(float(reaper.get("idle_hibernate_hours") or 0) * 3600)
                                or settings.idle_hibernate_seconds)
            else:
                idle_seconds = 0
        elif _rt == "agent":
            # Catalyst Agents (fc2ee8af): run-aware idle, always_on opts out.
            from core.compute.agent_idle import agent_idle_seconds
            idle_seconds = agent_idle_seconds(refreshed)
        else:
            idle_seconds = 0
        # A PAUSED Workload is not READY, so the idle timer above cannot fire
        # while paused — the pause timer below governs instead (D12).
        if idle_seconds and refreshed.status == WorkspaceStatus.READY:
            try:
                if _rt == "agent":
                    # Blocking DB reads stay off the event loop (C0-F4 lesson).
                    from core.compute.agent_idle import agent_is_idle
                    _idle = await asyncio.get_running_loop().run_in_executor(
                        None, agent_is_idle, repository, refreshed, idle_seconds)
                else:
                    _idle = await _is_idle(k8s, refreshed, idle_seconds)
                if _idle:
                    # Owner as audit actor: the system UUID has no users row
                    # and violates the audit-log FK, aborting mid-flow.
                    _pending_idle_stamp.add(refreshed.id)
                    await provisioner.stop_workspace(refreshed.id, refreshed.owner_id)
                    stats["hibernated"] = stats.get("hibernated", 0) + 1
                    logger.info("auto-hibernated idle instance %s", refreshed.slug)
                    from core.event_publishers import publish_runtime_event
                    publish_runtime_event(
                        "hibernated", refreshed.slug, refreshed.id, runtime=refreshed,
                        runtime_type=getattr(refreshed, "type", "development"),
                        legacy_event="workspace.hibernated",
                        data={"reason": "idle", "idle_seconds": idle_seconds},
                    )
                    if _rt == "agent":
                        try:
                            from core.event_publishers import publish_agent_runtime_event
                            publish_agent_runtime_event(
                                "hibernated", refreshed.slug, refreshed.id,
                                data={"reason": "idle", "idle_seconds": idle_seconds})
                        except Exception as e:  # already hibernated; event is best-effort
                            logger.warning("agent.runtime.hibernated publish failed for %s: %s",
                                           refreshed.slug, e)
            except Exception as e:
                logger.debug("idle check/hibernate(%s): %s", refreshed.slug, e)
                stats["errors"] += 1

        # --- Auto-hibernate Workloads left PAUSED too long ---------------
        # Pause trades RAM for instant resume. Someone who pauses and walks
        # away would park that memory indefinitely, so the pause has its own
        # deadline; unpausing resets it by clearing paused_at (D12).
        if refreshed.status == WorkspaceStatus.PAUSED and settings.pause_max_minutes:
            paused_at = getattr(refreshed, "paused_at", None)
            try:
                if paused_at is not None:
                    held = (datetime.now(timezone.utc) - paused_at).total_seconds()
                    if held >= settings.pause_max_minutes * 60:
                        _pending_idle_stamp.add(refreshed.id)
                        await provisioner.stop_workspace(refreshed.id, refreshed.owner_id)
                        stats["hibernated"] = stats.get("hibernated", 0) + 1
                        logger.info("auto-hibernated paused instance %s after %.0fs",
                                    refreshed.slug, held)
                        from core.event_publishers import publish_runtime_event
                        publish_runtime_event(
                            "hibernated", refreshed.slug, refreshed.id, runtime=refreshed,
                            runtime_type=getattr(refreshed, "type", "development"),
                            legacy_event="workspace.hibernated",
                            data={"reason": "pause_expired",
                                  "pause_max_minutes": settings.pause_max_minutes},
                        )
            except Exception as e:
                logger.debug("pause expiry(%s): %s", refreshed.slug, e)
                stats["errors"] += 1

        # --- Auto-delete long-hibernated instances (admin rule) ---------
        # Off by default; when enabled, delete instances that have been
        # STOPPED longer than the configured window. Volume goes with the
        # namespace — the Storage page commit-and-push is the rescue path.
        # Never a deployment: only a person removes those (CAT-400, MGT-5).
        if (reaper.get("delete_enabled")
                and _type(refreshed) not in _DEPLOYED_TYPES
                and refreshed.status == WorkspaceStatus.STOPPED):
            try:
                cutoff = datetime.now(timezone.utc) - timedelta(
                    days=float(reaper.get("delete_after_hibernated_days", 14)))
                stopped_at = refreshed.last_stopped_at or refreshed.updated_at
                if stopped_at and stopped_at < cutoff:
                    await provisioner.delete_workspace(refreshed.id, refreshed.owner_id)
                    stats["reaped"] = stats.get("reaped", 0) + 1
                    logger.info("auto-deleted long-hibernated instance %s "
                                "(stopped since %s)", refreshed.slug, stopped_at)
                    from core.event_publishers import publish_runtime_event
                    publish_runtime_event(
                        "deleted", refreshed.slug, refreshed.id, runtime=refreshed,
                        runtime_type=getattr(refreshed, "type", "development"),
                        legacy_event="workspace.terminated",
                        data={"reason": "reaper", "stopped_at": str(stopped_at)},
                    )
            except Exception as e:
                logger.debug("reaper delete(%s): %s", refreshed.slug, e)
                stats["errors"] += 1

    # --- 1a. Changes of owner whose compute pod went away (CAT-399) ------
    try:
        from services.compute.runtime_transfer import resume_interrupted
        stats["transfers_resumed"] = await resume_interrupted(repository, provisioner)
    except Exception as e:
        logger.warning("reconcile: interrupted transfers: %s", e)
        stats["errors"] += 1

    # --- 1b. Orphaned-volume reaper -------------------------------------
    # Deleted Runtimes RETAIN their volume for a grace window so it can be
    # inspected/recovered. One that is only failing is never purged (CAT-416).
    # Hard-delete the whole
    # namespace (PVC + Longhorn volume) and the DB row once terminated_at is older
    # than orphan_retention_hours. Locked rows are exempt (pin/keep). 0 disables.
    try:
        retention_h = float(reaper.get("orphan_retention_hours", 48) or 0)
    except (TypeError, ValueError):
        retention_h = 48.0
    if retention_h > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=retention_h)
        try:
            orphans = repository.list_workspaces_for_user(
                _SYSTEM_USER, is_super_admin=True, include_terminated=True)
        except Exception as e:
            logger.debug("reaper: orphan list failed: %s", e)
            orphans = []
        for w in orphans:
            if not is_deleted(w) or getattr(w, "locked", False):
                continue
            ta = w.terminated_at or w.updated_at
            if ta is not None and ta.tzinfo is None:
                ta = ta.replace(tzinfo=timezone.utc)
            if ta is None or ta >= cutoff:
                continue
            try:
                await provisioner.purge_workspace(w.id)
                stats["orphans_reaped"] = stats.get("orphans_reaped", 0) + 1
                from core.event_publishers import publish_runtime_event
                publish_runtime_event(
                    "deleted", w.slug, w.id, runtime=w,
                    runtime_type=getattr(w, "type", "development"),
                    legacy_event="workspace.terminated",
                    data={"reason": "orphan reaper", "terminated_at": str(ta),
                          "retention_hours": retention_h},
                )
                logger.info("reaped orphaned volume %s (terminated %s)", w.slug, ta)
            except Exception as e:
                logger.debug("reaper purge(%s): %s", w.slug, e)
                stats["errors"] += 1

    # --- 2. Orphan namespace cleanup ------------------------------------
    if orphan_cleanup:
        try:
            stats["orphans_deleted"] += await _cleanup_orphan_namespaces(
                repository, k8s,
            )
        except Exception as e:
            logger.warning("reconcile: orphan cleanup failed: %s", e)
            stats["errors"] += 1

    # --- 3. Refresh Prometheus gauges -----------------------------------
    try:
        observe_workspace_counts(repository)
    except Exception:
        pass

    try:
        metrics = await k8s.cluster_metrics()
        observe_cluster_snapshot(int(metrics.get("workspace_pods", 0)))
    except Exception:
        pass

    return stats


_IDLE_CPU_MILLICORES = float(os.environ.get("COMPUTE_IDLE_CPU_MILLICORES", "50"))


async def _is_idle(k8s: K8sClient, ws, idle_seconds: int) -> bool:
    """An instance is idle when it has been READY longer than the idle
    window and its current CPU usage is below the idle threshold.

    CPU-based (kernel + HTTP activity both show as CPU) via metrics-server;
    if metrics are unavailable we do NOT hibernate (fail safe — never
    hibernate active work on missing data)."""
    import datetime as _dt

    baseline = ws.ready_at or ws.last_started_at
    if baseline is None:
        return False
    now = _dt.datetime.now(_dt.timezone.utc)
    if baseline.tzinfo is None:
        baseline = baseline.replace(tzinfo=_dt.timezone.utc)
    if (now - baseline).total_seconds() < idle_seconds:
        return False
    metrics = await k8s.workspace_pod_metrics(ws.namespace)
    usage = metrics.get(ws.slug)
    if not usage:
        return False
    return usage.get("cpu_millicores", 0.0) < _IDLE_CPU_MILLICORES


async def _cleanup_orphan_namespaces(
    repository: ComputeRepository, k8s: K8sClient,
) -> int:
    """Delete workspace namespaces whose DB row is terminated or missing.

    We identify candidates by label (``app.kubernetes.io/managed-by =
    catalyst-compute``) rather than name prefix, so the query is resilient
    to the prefix being changed via env var.
    """
    # Pull every Catalyst workspace DB row (including terminated), as a slug
    # lookup. The only rows that *should* have a namespace in-cluster are
    # the ones whose status is not terminated — anything else is orphaned.
    known: dict[str, str] = {}  # slug -> status
    try:
        with repository._get_cursor() as cursor:  # noqa: SLF001
            cursor.execute(
                "SELECT slug, status::text AS status FROM compute_workspaces"
            )
            for row in cursor.fetchall():
                known[row["slug"]] = row["status"]
    except Exception as e:
        logger.debug("orphan lookup: DB read failed: %s", e)
        return 0

    # List workspace-labelled namespaces. We list directly rather than via a
    # helper to keep this file self-contained.
    try:
        await k8s.load()
        ns_list = await k8s._core().list_namespace(  # noqa: SLF001
            label_selector="app.kubernetes.io/managed-by=catalyst-compute",
        )
    except Exception as e:
        logger.debug("orphan lookup: list_namespace failed: %s", e)
        return 0

    deleted = 0
    now = datetime.now(timezone.utc)
    for ns in ns_list.items:
        labels = ns.metadata.labels or {}
        slug = labels.get("catalyst.io/workspace-slug")
        if not slug:
            continue
        status = known.get(slug)
        # Only reap namespaces with NO backing DB row (genuine k8s leftovers).
        # 'terminated' rows now RETAIN their volume for the retention window and
        # are hard-deleted by the orphaned-volume reaper above — deleting their
        # namespace here would destroy the retained volume prematurely.
        if status is not None:
            continue
        # TOCTOU guard: the DB snapshot above races in-flight creates (row
        # INSERT → namespace create happens between our query and the
        # namespace LIST). A namespace younger than the grace window is a
        # create in progress, not an orphan — reaping it kills provisioning
        # mid-flight (observed live: NamespaceTerminating 403s inside
        # create_workspace).
        created = getattr(ns.metadata, "creation_timestamp", None)
        if created is not None:
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if (now - created).total_seconds() < _ORPHAN_NS_GRACE_SECONDS:
                continue
        # Second guard: re-check the row right before deleting, so a row
        # committed after the bulk snapshot rescues its namespace.
        try:
            with repository._get_cursor() as cursor:  # noqa: SLF001
                cursor.execute(
                    "SELECT slug FROM compute_workspaces WHERE slug = %s",
                    (slug,),
                )
                if cursor.fetchone() is not None:
                    continue
        except Exception as e:
            logger.debug("orphan recheck(%s) failed, skipping delete: %s",
                         slug, e)
            continue
        logger.info(
            "reconcile: deleting orphan namespace %s (slug=%s, db_status=%s)",
            ns.metadata.name, slug, status,
        )
        try:
            await k8s.delete_namespace(ns.metadata.name)
            deleted += 1
        except Exception as e:
            logger.warning("delete orphan %s failed: %s", ns.metadata.name, e)
    return deleted


# ---------------------------------------------------------------------------
# Background loop
# ---------------------------------------------------------------------------


_task: Optional[asyncio.Task] = None


# Advisory-lock key for reconciler leader election. When compute runs >1 replica
# (scaled for GIL parallelism), only the replica that holds this Postgres session
# advisory lock sweeps — preventing duplicate stop/delete/hibernate actions.
_RECONCILER_LOCK_KEY = int(os.getenv("RECONCILER_ADVISORY_LOCK_KEY", "728041"))


def _try_become_leader(conn_str: str):
    """Open a dedicated connection and try the advisory lock. Returns the open
    connection (holding the lock) if acquired, else None. The caller closes the
    connection after the tick, which releases the lock."""
    import psycopg2
    conn = None
    try:
        conn = psycopg2.connect(conn_str)
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (_RECONCILER_LOCK_KEY,))
            got = bool(cur.fetchone()[0])
        if got:
            return conn
        conn.close()
        return None
    except Exception:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        return None


async def _loop(repository: ComputeRepository, interval_seconds: int) -> None:
    k8s = get_k8s_client()
    while True:
        lock_conn = None
        try:
            # Leader election: only the lock-holding replica performs the sweep.
            lock_conn = await asyncio.to_thread(
                _try_become_leader, repository._connection_string)  # noqa: SLF001
            if lock_conn is None:
                logger.debug("compute reconcile: not leader this tick, skipping")
            else:
                stats = await reconcile_once(repository, k8s)
                if any(stats.get(k) for k in
                       ("marked_terminated", "orphans_deleted", "orphans_reaped",
                        "hibernated", "reaped", "errors")):
                    logger.info("compute reconcile: %s", stats)
                else:
                    logger.debug("compute reconcile: %s", stats)
            # On every replica, so one that stops being leader does not keep
            # reporting an old value.
            await asyncio.to_thread(observe_lake_keys, repository)
            await observe_tls_copies(k8s)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning("compute reconcile tick failed: %s", e)
        finally:
            if lock_conn is not None:
                try:
                    await asyncio.to_thread(lock_conn.close)  # releases the lock
                except Exception:
                    pass
        await asyncio.sleep(interval_seconds)


def start_background_reconciler(repository: ComputeRepository) -> None:
    """Spawn the reconciler task on app startup.

    No-op if the interval is set to 0 or the task is already running.
    Safe to call multiple times.
    """
    global _task
    if _task is not None and not _task.done():
        return
    interval = _interval_from_env()
    if interval <= 0:
        logger.info("compute reconciler disabled (COMPUTE_RECONCILE_INTERVAL_SECONDS=0)")
        return
    logger.info("compute reconciler started (interval=%ds)", interval)
    _task = asyncio.create_task(_loop(repository, interval))


async def stop_background_reconciler() -> None:
    """Shut down the reconciler task cleanly at app shutdown."""
    global _task
    if _task is None:
        return
    _task.cancel()
    try:
        await _task
    except (asyncio.CancelledError, Exception):
        pass
    _task = None


__all__ = [
    "reconcile_once",
    "start_background_reconciler",
    "stop_background_reconciler",
]
