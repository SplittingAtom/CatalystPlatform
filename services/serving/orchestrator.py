"""Deploy orchestration (spec fb278c86, D14-D16).

Create / promote / rollback Model Deployments by provisioning ``type: model``
Runtimes through the compute service with the CALLER's identity (compute
enforces per-user pod caps; the deployment quota — max_model_deployments per
Workspace, counting deployments not pods — is enforced here).

Promote is a SURGE: the new-version pod starts alongside the old one; the
traffic pointer flips only once compute reports the new pod ready (pod Ready
== /v2/health/ready, so 'ready' means 'model loaded'). A never-ready promote
auto-aborts: the new pod is torn down, the deploy record goes Failed, and the
old version never stops serving.

The HTTP layer returns immediately (Deploying/Promoting); the watch loop runs
as an asyncio task and lands the outcome in the deployment row + an event
(which also invalidates the router's config cache).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

import httpx

from core.compute import names
from services.serving.events import publish_serving_event
from services.serving.pull_tokens import pull_token_for

logger = logging.getLogger(__name__)

RESOURCE_PROFILES = {
    "small": {"cpus": 0.5, "memory_mb": 1024},
    "medium": {"cpus": 1.0, "memory_mb": 2048},
    "large": {"cpus": 2.0, "memory_mb": 4096},
}

_POLL_SECONDS = 3
_MLSERVER_CONTAINER_SLUG = "catalyst-mlserver"
# compute's answer for a container that is not there; any other 404 is a compute
# without the route, which must not read as "removed".
NO_SUCH_CONTAINER = "no such model container"


class QuotaExceededError(Exception):
    pass


class OrchestrationError(Exception):
    pass


class DeployOrchestrator:
    def __init__(self, *, config, registry, deployments, dsn: str):
        self._config = config
        self._registry = registry
        self._deployments = deployments
        self._dsn = dsn
        self._container_id: Optional[str] = None

    # -- helpers -----------------------------------------------------------

    def _mlserver_container_id(self) -> str:
        """The catalyst-mlserver Container UUID (compute schema, same DB)."""
        if self._container_id is None:
            with self._registry._get_cursor() as cursor:
                cursor.execute(
                    "SELECT id FROM compute.compute_runtimes WHERE slug = %s",
                    (_MLSERVER_CONTAINER_SLUG,),
                )
                row = cursor.fetchone()
            if row is None:
                raise OrchestrationError(
                    "the catalyst-mlserver Container is not registered — "
                    "apply the model_runtime_type migration")
            self._container_id = str(row["id"])
        return self._container_id

    def check_quota(self, workspace: str) -> None:
        """max_model_deployments per Workspace, counting LIVE deployments
        (surge pods never trip it — D16)."""
        limit = self._config.max_model_deployments
        if not limit:
            return
        count = self._deployments.count_for_workspace(workspace)
        if count >= limit:
            raise QuotaExceededError(
                f"Model deployment limit reached ({count} of {limit} for this "
                "workspace). Delete a Model Deployment first, or ask an "
                "operator to raise max_model_deployments.")

    def artifact_env(self, version: dict) -> dict[str, str]:
        """What compute needs to run a container for ``version``."""
        version_id = str(version["id"])
        return {
            "model_artifact_url": (
                f"{self._config.own_url}/internal/serving/artifacts/{version_id}"),
            "model_pull_token": pull_token_for(self._config.internal_token, version_id),
            "model_version_label": f"v{version['version']}",
        }

    @staticmethod
    def _compute_auth_headers(credential: str) -> dict[str, str]:
        """Compute-call headers for the caller's credential. JWTs travel as
        an Authorization value; API keys (pk_live_/sk_live_) must go in
        X-API-Key — compute's AuthMiddleware only reads keys from there."""
        if credential.startswith(("pk_live_", "sk_live_")):
            return {"X-API-Key": credential}
        return {"Authorization": credential}

    async def _provision_runtime(
        self, *, model: dict, version: dict, resource_profile: str, jwt: str,
    ) -> dict[str, Any]:
        """POST /runtimes on compute as the caller. Returns the runtime dict."""
        profile = RESOURCE_PROFILES.get(resource_profile, RESOURCE_PROFILES["small"])
        payload = {
            "type": "model",
            "name": f"{model['slug']} v{version['version']}",
            "runtime_id": self._mlserver_container_id(),
            "project_clone_url": (
                f"{self._config.forgejo_url}/{model['workspace']}/{model['project']}.git"),
            "cpus": profile["cpus"],
            "memory_mb": profile["memory_mb"],
            "storage_gb": 1,
            **self.artifact_env(version),
        }
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                f"{self._config.compute_url}/runtimes",
                json=payload, headers=self._compute_auth_headers(jwt))
        if resp.status_code not in (200, 201):
            raise OrchestrationError(
                f"compute refused the model pod ({resp.status_code}): "
                f"{_detail(resp)}")
        return resp.json()

    async def _await_ready(self, runtime_id: str, jwt: str) -> dict[str, Any]:
        """Poll compute until the runtime is ready. Raises on error status or
        the promote deadline (compute's own fault surfacing lands in the
        raised message)."""
        deadline = asyncio.get_event_loop().time() + self._config.promote_deadline_seconds
        async with httpx.AsyncClient(timeout=30) as client:
            while True:
                resp = await client.get(
                    f"{self._config.compute_url}/runtimes/{runtime_id}",
                    headers=self._compute_auth_headers(jwt))
                runtime = resp.json() if resp.status_code == 200 else {}
                status = runtime.get("status", "")
                if status == "ready":
                    return runtime
                if status == "error":
                    raise OrchestrationError(
                        runtime.get("status_message")
                        or "model pod entered error state")
                if asyncio.get_event_loop().time() > deadline:
                    raise OrchestrationError(
                        f"model pod not healthy within "
                        f"{self._config.promote_deadline_seconds}s "
                        f"(last status: {status or 'unknown'}; "
                        f"{runtime.get('status_message') or 'no detail'})")
                await asyncio.sleep(_POLL_SECONDS)

    # Containers are removed and handed over with the service token, not with the
    # caller's credential: compute lets only a container's owner remove it, and
    # the decision about the deployment was already made here (CAT-399).

    async def _compute_internal(self, method: str, path: str, **kwargs) -> httpx.Response:
        async with httpx.AsyncClient(timeout=60) as client:
            return await client.request(
                method, f"{self._config.compute_url}/internal/serving/model-runtimes/{path}",
                headers={"X-Internal-Token": self._config.internal_token}, **kwargs)

    async def _delete_runtime(self, runtime_id: str, actor: str) -> bool:
        """Remove a model's container with its namespace. True when it is gone,
        or was already."""
        try:
            resp = await self._compute_internal(
                "DELETE", runtime_id, params={"actor_id": actor})
        except Exception as e:
            logger.error("model pod teardown failed (%s): %s", runtime_id, type(e).__name__)
            return False
        if resp.status_code == 204 or (
                resp.status_code == 404 and _detail(resp) == NO_SUCH_CONTAINER):
            return True
        logger.error("model pod teardown of %s answered %s: %s", runtime_id,
                     resp.status_code, _detail(resp))
        return False

    async def _assign_runtime(self, runtime_id: str, owner_id: str) -> bool:
        """Make ``owner_id`` the owner of the container, so it counts for, and
        is seen by, the owner of the deployment."""
        try:
            resp = await self._compute_internal(
                "PUT", f"{runtime_id}/owner", json={"owner_id": owner_id})
        except Exception as e:
            logger.error("model pod %s not assigned: %s", runtime_id, type(e).__name__)
            return False
        if resp.status_code != 204:
            logger.error("model pod %s not assigned (%s): %s", runtime_id,
                         resp.status_code, _detail(resp))
        return resp.status_code == 204

    @staticmethod
    def _runtime_url(runtime: dict) -> str:
        svc = names.workspace_app_name(runtime["slug"])
        return f"http://{svc}.{runtime['namespace']}.svc.cluster.local:80"

    # -- lifecycle ---------------------------------------------------------

    async def run_deploy(
        self, *, model: dict, version: dict, deployment: dict, history: dict,
        jwt: str, actor: str, action: str = "deploy",
        previous_runtime_id: Optional[str] = None,
    ) -> None:
        """The watch loop behind create/promote/rollback. Runs as a task."""
        deployment_id = str(deployment["id"])
        event_base = {
            "workspace": model["workspace"], "project": model["project"],
            "model": model["slug"], "deployment_id": deployment_id,
            "version": version["version"], "action": action,
        }
        runtime_id = None
        try:
            runtime = await self._provision_runtime(
                model=model, version=version,
                resource_profile=deployment.get("resource_profile") or "small",
                jwt=jwt)
            runtime_id = str(runtime["id"])
            # Stamp the pod on the history row immediately — a deployment
            # deleted mid-flight must be able to find this pod.
            self._deployments.history_set_runtime(str(history["id"]), runtime_id)
            runtime = await self._await_ready(runtime_id, jwt)

            # Traffic flip: atomic pointer update; the deployed event
            # invalidates the router cache immediately.
            pointed = self._deployments.point_at(
                deployment_id, version_id=str(version["id"]),
                runtime_id=runtime_id, runtime_url=self._runtime_url(runtime),
                status="healthy")
            if pointed is None:
                raise OrchestrationError("the deployment was deleted during the deploy")
            self._deployments.history_finish(
                str(history["id"]), status="succeeded", runtime_id=runtime_id)
            publish_serving_event(
                ("serving.deployment.rolled_back" if action == "rollback"
                 else "serving.deployment.deployed"),
                deployment_id, event_base, actor_id=actor, deployment=pointed)
        except Exception as e:
            logger.error("deploy %s of %s/%s/%s failed: %s", action,
                         model["workspace"], model["project"], model["slug"], e)
            # Auto-abort: tear down the NEW pod; the old one (if any) never
            # stopped serving. A first deploy has nothing to fall back to.
            if runtime_id:
                await self._delete_runtime(runtime_id, actor)
            if previous_runtime_id:
                # Back to what it was: the old pod may already have been down.
                before = deployment.get("status")
                current = self._deployments.set_status(
                    deployment_id,
                    status=before if before in ("stopped", "failed") else "healthy",
                    status_message=f"{action} of v{version['version']} failed "
                                   f"and was aborted: {e}")
            else:
                current = self._deployments.set_status(
                    deployment_id, status="failed", status_message=str(e))
            self._deployments.history_finish(
                str(history["id"]), status=("aborted" if previous_runtime_id else "failed"),
                message=str(e), runtime_id=runtime_id)
            # The access it has now: it may have been made private meanwhile.
            publish_serving_event(
                "serving.deployment.failed", deployment_id,
                {**event_base, "error": str(e)}, actor_id=actor,
                deployment=current or deployment)
            return

        # Surge complete: the OLD pod stops only after the flip, and so does
        # any pod an interrupted deploy left behind (CAT-383). Outside the try:
        # a failure here must not tear down the pod that now serves.
        owner = str(pointed.get("owner_id") or pointed.get("created_by") or "")
        if owner and owner != actor:  # a Workspace admin's rollback
            await self._assign_runtime(runtime_id, owner)
        old = {previous_runtime_id}
        try:
            old.update(self._deployments.leftover_runtime_ids(deployment_id))
        except Exception as e:
            logger.warning("leftover pods of %s not listed: %s", deployment_id, e)
        for old_id in filter(None, old - {runtime_id}):
            await self._delete_runtime(old_id, actor)


def _detail(resp: httpx.Response) -> str:
    try:
        return str(resp.json().get("detail", resp.text[:300]))
    except Exception:
        return resp.text[:300]
