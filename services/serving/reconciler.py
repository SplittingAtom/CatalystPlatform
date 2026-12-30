"""Keep each deployment's status true to the container behind it (CAT-383).

A deploy writes the status once, when it finishes. This loop corrects it when
the container later stops, crashes, disappears or comes back, and ends a
deploy whose watcher died with a restart of this service.

Container state is read from compute's table; compute's own reconciler keeps
that true to the cluster. Every write is conditional on the row still being as
it was read, so running next to a deploy, or in two replicas, is safe.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from services.serving.events import publish_serving_event
from services.serving.orchestrator import DeployOrchestrator

logger = logging.getLogger(__name__)

# How long after the promote deadline a deploy's watcher can still be alive
# (its calls to compute time out after 60 s and 30 s).
INTERRUPTED_GRACE_SECONDS = 180

_REDEPLOY = "Promote a version to deploy it again."


def status_for(
    runtime_status: Optional[str], runtime_message: str = "",
) -> Optional[tuple[str, str]]:
    """(deployment status, message) for a container state (None = no such
    container). Returns None while it starts: compute ends that as ready or,
    past its own deadline, as error."""
    if runtime_status == "ready":
        return "healthy", ""
    if runtime_status in ("stopped", "stopping"):
        return "stopped", f"The model's container is stopped. {_REDEPLOY}"
    if runtime_status == "paused":
        return "stopped", "The model's container is paused."
    if runtime_status in ("pending", "provisioning", "starting"):
        return None
    if runtime_status == "error":
        return "failed", runtime_message or "The model's container failed."
    return "failed", f"The model's container no longer exists. {_REDEPLOY}"


def _event(row: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"workspace": row["workspace"], "project": row["project"],
            "model": row["slug"], "deployment_id": str(row["id"]), **extra}


def _follow_container(deployments, row: dict[str, Any]) -> bool:
    target = status_for(row["runtime_status"], row["runtime_message"] or "")
    if target is None or target[0] == row["status"]:
        return False
    status, message = target
    if not deployments.transition(row, status=status, status_message=message):
        return False
    publish_serving_event(
        "serving.deployment.status_changed", str(row["id"]),
        _event(row, previous_status=row["status"], status=status, message=message),
        deployment=row)
    if row["status"] == "healthy":
        # A model that was serving no longer is (CAT-396). ``status_changed``
        # above reports every transition, the recovery included; this one is
        # the event to start an agent from.
        publish_serving_event(
            "serving.deployment.unhealthy", str(row["id"]),
            _event(row, previous_status=row["status"], status=status, message=message),
            deployment=row)
    logger.info("deployment %s: %s -> %s", row["id"], row["status"], status)
    return True


def _end_interrupted(deployments, row: dict[str, Any]) -> bool:
    """The new container came up: finish the deploy. Otherwise abort it, and
    fall back to whatever the previous container is doing.

    The container that loses is not removed here, because that needs a user's
    credential; the next promote or delete of this deployment removes it."""
    action, version = row["action"] or "deploy", row["version"]
    if row["new_runtime_status"] == "ready" and row["version_id"]:
        if not deployments.transition(
                row, status="healthy", status_message="",
                version_id=str(row["version_id"]), runtime_id=row["new_runtime_id"],
                runtime_url=DeployOrchestrator._runtime_url({
                    "slug": row["new_runtime_slug"],
                    "namespace": row["new_runtime_namespace"]})):
            return False
        deployments.history_finish(str(row["history_id"]), status="succeeded")
        publish_serving_event(
            "serving.deployment.rolled_back" if action == "rollback"
            else "serving.deployment.deployed",
            str(row["id"]), _event(row, version=version, action=action), deployment=row)
        logger.info("deployment %s: finished interrupted %s", row["id"], action)
        return True

    error = f"The {action} was interrupted and did not finish."
    if row["runtime_id"]:
        status, detail = status_for(
            row["runtime_status"], row["runtime_message"] or "") or ("stopped", "")
        message = f"{error} {detail}".strip()
    else:
        status, message = "failed", f"{error} {_REDEPLOY}"
    if not deployments.transition(row, status=status, status_message=message):
        return False
    if row["history_id"]:
        deployments.history_finish(
            str(row["history_id"]), message=error,
            status="aborted" if row["runtime_id"] else "failed")
    publish_serving_event(
        "serving.deployment.failed", str(row["id"]),
        _event(row, version=version, action=action, error=error), deployment=row)
    logger.warning("deployment %s: ended interrupted %s as %s", row["id"], action, status)
    return True


def reconcile_once(deployments, *, promote_deadline_seconds: int) -> int:
    """One pass. Returns how many deployments changed."""
    deployments.settle_deleted()
    work = [(_follow_container, r) for r in deployments.list_settled_with_runtime()]
    work += [(_end_interrupted, r) for r in deployments.list_interrupted(
        promote_deadline_seconds + INTERRUPTED_GRACE_SECONDS)]
    changed = 0
    for step, row in work:
        try:
            changed += step(deployments, row)
        except Exception as e:
            logger.warning("status check of deployment %s failed: %s", row["id"], e)
    return changed


async def run_loop(deployments, *, interval_seconds: int, promote_deadline_seconds: int) -> None:
    while True:
        try:
            await asyncio.to_thread(
                reconcile_once, deployments,
                promote_deadline_seconds=promote_deadline_seconds)
        except Exception as e:
            logger.warning("deployment status check failed: %s", e)
        await asyncio.sleep(interval_seconds)
