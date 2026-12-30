"""The work behind a registration (CAT-392): fetch the file at its commit,
run it through the validation funnel, then deploy it.

``run`` is started by the request and outlives it. Nothing it knows is kept
only in memory except the caller's credential, which is why an interrupted
registration is ended as failed and not resumed: see ``refresh``.
"""

from __future__ import annotations

import asyncio
import io
import logging
from typing import Any, Optional

from fastapi import HTTPException

from core.compute.forgejo_authz import forgejo_username_for
from services.serving import registry_api
from services.serving.artifacts import ArtifactTooLargeError, stage_upload
from services.serving.authz import ForgePathError
from services.serving.deployment_access import manages_all, owner_of, require_may_deploy
from services.serving.events import publish_serving_event
from services.serving.orchestrator import QuotaExceededError
from services.serving.repository import ACCESS_PRIVATE, ACCESS_WORKSPACE

logger = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 20
# A validating row silent for this long has no task behind it. Far above the
# heartbeat, because storing a large artifact holds the event loop.
SILENT_SECONDS = 300

INTERRUPTED = ("Validation was interrupted by a restart of the serving service "
               "and did not finish. Register the model again.")
_REGISTERED = "validated and registered; not deployed"


class _Failed(Exception):
    """Ends the registration as failed with this message."""


async def _heartbeat(registrations, registration_id: str) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            if not await asyncio.to_thread(registrations.heartbeat, registration_id):
                return
        except Exception as e:
            logger.warning("registration %s: heartbeat failed: %s",
                           registration_id, type(e).__name__)


async def _validate(state, registration: dict, model: dict, user,
                    signature: Optional[str]) -> dict:
    """Fetch at the recorded commit and register through the one funnel."""
    workspace, project = model["workspace"], model["project"]
    path, commit = registration["path"], registration["commit_sha"]
    registration_id = str(registration["id"])
    limit = state.config.artifact_max_bytes
    try:
        # By sha, not by branch: the bytes are those of the recorded commit
        # even if the branch has moved since the request.
        payload = await state.authz.fetch_repo_file(
            workspace, project, path, ref=commit,
            username=forgejo_username_for(user.email or ""), max_bytes=limit)
    except (ForgePathError, FileNotFoundError):
        raise _Failed(f"'{path}' was not found at commit {commit[:12]} of "
                      f"{workspace}/{project}")
    except ValueError as e:  # over the size limit
        raise _Failed(str(e))
    except Exception as e:
        logger.error("registration %s: forge fetch failed: %s",
                     registration_id, type(e).__name__)
        raise _Failed("could not fetch the file from Forgejo")

    try:
        staged = stage_upload(io.BytesIO(payload), max_bytes=limit)
    except ArtifactTooLargeError as e:
        raise _Failed(str(e))
    del payload

    def stored(version: dict) -> None:
        state.registrations.set_version(
            registration_id, version_id=str(version["id"]), version=version["version"])

    try:
        return await registry_api._register_staged_version(
            state, model, workspace=workspace, project=project, slug=model["slug"],
            staged=staged, filename=path.rsplit("/", 1)[-1],
            sidecar_signature=signature, source="repo",
            source_detail={"path": path, "ref": registration["ref"], "commit": commit},
            user=user, source_commit=commit, on_stored=stored)
    except HTTPException as e:  # the funnel's own rejections carry the reason
        raise _Failed(str(e.detail))


def access_mismatch(deployment: Optional[dict], access: Optional[str]) -> str:
    """Why a registration that asked for ``access`` may not deploy to
    ``deployment``, or "" when it may (CAT-393).

    A caller that asks for ``private`` must never update a deployment its
    Workspace can call, and the other way round. A deployment made public
    counts as open whatever its access says."""
    if not access or deployment is None:
        return ""
    current = deployment.get("access") or "private"
    if deployment.get("auth_mode") == "public":
        current = "public"
    if current == access:
        return ""
    return (f"This model's deployment is {current}, and the registration asked "
            f"for a {access} one.")


def _start_deploy(state, registration: dict, model: dict, version: dict, user,
                  access: Optional[str] = None, origin: Optional[dict] = None):
    """Record the deploy: a first deployment, or a promote of the existing
    one. Returns what ``run_deploy`` needs.

    ``access`` is what the request asked for: a first deployment is created
    with it, in the same statement that creates the row."""
    deployments, model_id = state.deployments, str(model["id"])
    label = f"v{version['version']}"
    existing = deployments.get_by_model(model_id)
    if existing is None:
        try:
            state.orchestrator.check_quota(model["workspace"])
        except QuotaExceededError as e:
            raise _Failed(f"{label} is registered and valid, but was not deployed: {e}")
        deployment = deployments.create_deployment(
            model_id=model_id, auth_mode="api_key",
            resource_profile=registration["resource_profile"], created_by=str(user.id),
            access=access or ACCESS_WORKSPACE)
        action, previous = "deploy", None
        publish_serving_event(
            "serving.deployment.created", str(deployment["id"]),
            {"workspace": model["workspace"], "project": model["project"],
             "model": model["slug"], "version": version["version"],
             "auth_mode": "api_key", "access": access or ACCESS_WORKSPACE},
            actor_id=str(user.id), actor_name=user.email, deployment=deployment)
    else:
        # Checked again here: the validation took a while, and the deployment
        # may have been created or opened since the request was accepted.
        try:
            require_may_deploy(state, model, existing, user)
        except HTTPException as e:
            raise _Failed(f"{label} is registered and valid, but was not deployed: "
                          f"{e.detail}")
        mismatch = access_mismatch(existing, access)
        if mismatch:
            raise _Failed(f"{label} is registered and valid, but was not deployed: "
                          f"{mismatch}")
        if existing["status"] in ("deploying", "promoting"):
            raise _Failed(
                f"{label} is registered and valid, but was not deployed: a "
                f"{existing['status']} operation is already in flight for this "
                "model. Promote the version when that has finished.")
        deployment, action, previous = existing, "promote", existing.get("runtime_id")
        deployments.set_status(
            str(existing["id"]), status="promoting",
            status_message=f"promote to {label} in progress")
    history = deployments.history_start(
        deployment_id=str(deployment["id"]), version_id=str(version["id"]),
        version=version["version"], action=action, actor=str(user.id),
        origin=origin)
    return deployment, history, action, previous


def _publish_not_deployed(state, registration: dict, model: Optional[dict], error: str, *,
                          access: Optional[str], user=None) -> None:
    """Publish ``serving.deployment.failed`` for a registration that was to
    deploy and ended before a deploy started (CAT-396). From there on
    ``run_deploy`` and the deployment status check publish the outcome.

    Visible like the deployment it was for. Without one yet, like the one it
    would have made: ``access``, where None means not known and so private.
    When the model's deployment is not the requester's, only the requester is
    told, and not which deployment it is. Never raises."""
    requester = str(registration.get("created_by") or "")
    try:
        if not registration["deploy"] or model is None:
            return
        try:
            deployment = state.deployments.get_by_model(str(model["id"]))
        except Exception as e:
            logger.warning("registration %s: deployment not looked up: %s",
                           registration["id"], type(e).__name__)
            deployment, access = None, None
        if deployment is None:
            theirs, seen_as = False, {"access": access or ACCESS_PRIVATE, "owner_id": requester}
        else:
            theirs = (manages_all(deployment, user) if user is not None
                      else owner_of(deployment) == requester)
            seen_as = deployment if theirs else {"access": ACCESS_PRIVATE, "owner_id": requester}
        data = {"workspace": model["workspace"], "project": model["project"],
                "model": model["slug"], "registration_id": str(registration["id"]),
                "action": "promote" if theirs else "deploy", "error": error}
        if theirs:
            data["deployment_id"] = str(deployment["id"])
        if registration.get("version"):
            data["version"] = registration["version"]
        publish_serving_event(
            "serving.deployment.failed", data.get("deployment_id") or str(model["id"]), data,
            actor_id=requester or "system",
            actor_name=registration.get("created_by_email") or "", deployment=seen_as)
    except Exception as e:
        logger.warning("registration %s: failure not published: %s",
                       registration.get("id"), type(e).__name__)


async def run(state, *, registration: dict, model: dict, user,
              signature: Optional[str], credential: str,
              access: Optional[str] = None, origin: Optional[dict] = None) -> None:
    """validating -> (deploying ->) final. Never raises."""
    registrations = state.registrations
    registration_id = str(registration["id"])

    def fail(step: str, message: str) -> None:
        try:
            if not registrations.finish(registration_id, expect=step, status="failed",
                                        message=message):
                return  # refresh() ended it, and published that
        except Exception as e:  # refresh() ends it once the heartbeat is silent
            logger.error("registration %s: could not record failure: %s",
                         registration_id, type(e).__name__)
            return
        ended = registration
        try:  # with the version it got meanwhile
            ended = registrations.get(registration_id) or registration
        except Exception as e:
            logger.warning("registration %s: not read again: %s",
                           registration_id, type(e).__name__)
        _publish_not_deployed(state, ended, model, message,
                              access=access or ACCESS_WORKSPACE, user=user)

    beat = asyncio.create_task(_heartbeat(registrations, registration_id))
    try:
        version = await _validate(state, registration, model, user, signature)
    except _Failed as e:
        return fail("validating", str(e))
    except Exception as e:
        logger.exception("registration %s: validation step crashed", registration_id)
        return fail("validating", f"registration failed unexpectedly ({type(e).__name__})")
    finally:
        beat.cancel()

    try:
        if not registration["deploy"]:
            registrations.finish(registration_id, expect="validating",
                                 status="registered", message=_REGISTERED)
            return
        # Ended meanwhile (its heartbeat was judged silent): leave it ended.
        if not registrations.heartbeat(registration_id):
            return
        deployment, history, action, previous = _start_deploy(
            state, registration, model, version, user, access, origin)
        if not registrations.start_deploying(
                registration_id, deployment_id=str(deployment["id"]),
                history_id=str(history["id"])):
            logger.warning("registration %s was ended before its deploy started; "
                           "the deploy goes ahead", registration_id)
    except _Failed as e:
        return fail("validating", str(e))
    except Exception as e:
        logger.exception("registration %s: could not start the deploy", registration_id)
        return fail("validating",
                    f"v{version['version']} is registered and valid, but the deploy "
                    f"could not be started ({type(e).__name__})")

    try:
        await state.orchestrator.run_deploy(
            model=model, version=version, deployment=deployment, history=history,
            jwt=credential, actor=str(user.id), action=action,
            previous_runtime_id=previous)
    except Exception as e:  # run_deploy records its own failures; this is a crash
        logger.error("registration %s: deploy watcher crashed: %s",
                     registration_id, type(e).__name__)
    try:
        refresh(state, registrations.get(registration_id))
    except Exception as e:  # the status loop tries again
        logger.warning("registration %s: outcome not recorded yet: %s",
                       registration_id, type(e).__name__)


def refresh(state, registration: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Make an in-flight row say what really happened, and return it.

    * ``validating`` with a silent heartbeat: the process that ran it is gone
      (restart, crash). It cannot be resumed, because the caller's credential
      lived only in that process, so it is ended as failed.
    * ``deploying``: the outcome is whatever the deploy-history row says. That
      row is finished by the deploy's watcher or, when the watcher died too,
      by the deployment status check (reconciler.py, CAT-383).
    """
    if registration is None:
        return None
    registrations, registration_id = state.registrations, str(registration["id"])
    if registration["status"] == "validating":
        if not registrations.fail_if_silent(
                registration_id, seconds=SILENT_SECONDS, message=INTERRUPTED):
            return registration
        _reject_interrupted_version(state, registration.get("version_id"))
        logger.warning("registration %s: ended, validation was interrupted",
                       registration_id)
        # The access asked for was known to the lost process only.
        _publish_not_deployed(
            state, registration, _model_of(state, registration), INTERRUPTED, access=None)
    elif registration["status"] == "deploying":
        history_id = registration.get("history_id")
        outcome = registrations.deploy_outcome(str(history_id)) if history_id else None
        if outcome is None:
            status, message = "failed", "The deployment no longer exists."
        elif outcome["status"] == "succeeded":
            status, message = "healthy", ""
        elif outcome["status"] in ("failed", "aborted"):
            status, message = "failed", outcome["message"] or "The deploy failed."
        elif outcome["deleted"]:
            status, message = "failed", "The deployment was deleted during the deploy."
        else:
            return registration
        registrations.finish(registration_id, expect="deploying",
                             status=status, message=message)
    else:
        return registration
    return registrations.get(registration_id)


def _model_of(state, registration: dict) -> Optional[dict]:
    try:
        return state.registry.get_model_by_id(str(registration["model_id"]))
    except Exception as e:
        logger.warning("registration %s: model not looked up: %s",
                       registration["id"], type(e).__name__)
        return None


def _reject_interrupted_version(state, version_id) -> None:
    """The version of an interrupted validation would say 'validating' for
    ever; it was never proven loadable, so it ends as not deployable."""
    if not version_id:
        return
    version = state.registry.get_version_by_id(str(version_id))
    if version and version["validation_status"] == "validating":
        state.registry.set_validation(
            str(version_id), status="rejected", message=INTERRUPTED)


def sweep(state) -> int:
    """Refresh every in-flight registration. Returns how many ended."""
    ended = 0
    for registration in state.registrations.list_in_flight():
        try:
            after = refresh(state, registration)
            ended += bool(after and after["status"] != registration["status"])
        except Exception as e:
            logger.warning("check of registration %s failed: %s",
                           registration["id"], type(e).__name__)
    return ended


async def run_loop(state, *, interval_seconds: int) -> None:
    while True:
        try:
            await asyncio.to_thread(sweep, state)
        except Exception as e:
            logger.warning("registration check failed: %s", type(e).__name__)
        await asyncio.sleep(interval_seconds)
