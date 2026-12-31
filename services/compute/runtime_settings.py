"""``PATCH /runtimes/{runtime_id}/settings`` — edit run settings + sizing (WS ba749f67).

Owners (or super-admins) of an application Runtime can change its start
command, port and health path, and any Runtime owner can resize CPU/memory,
after creation. The row is the source of truth: settings are persisted first,
then a live Runtime is re-rolled through the provisioner's resume path
(``reapply_workspace_deployment``) so the pod restarts with the new values.
A stopped/errored Runtime is only persisted; its next start rebuilds from the
row. Foundry.yaml is consulted only at create time (``resolve_config``), so
it can never override values set here; ``config_source`` flips to ``panel``.
"""

from __future__ import annotations

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, field_validator, model_validator

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from api.routes.workspaces import require_workspaces_enabled
from core.compute.secret_refs import check_secret_names
from models.auth import CurrentUser
from models.compute import WorkspaceStatus
from services.compute.deployment_access import Action
from services.compute.runtimes import owned_runtime

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/runtimes", tags=["runtimes"])

RUN_FIELDS = ("app_command", "app_port", "app_health_path", "secret_names")
EDITABLE_TYPES = {"application", "development"}
# Only a READY Runtime is re-rolled: PROVISIONING is a half-built workload and
# PAUSED carries state a stop+start would silently discard (review 2026-11-07).
LIVE_STATUSES = {WorkspaceStatus.READY}
IDLE_STATUSES = {WorkspaceStatus.STOPPED, WorkspaceStatus.ERROR}
REROLL_FAILED = "settings were saved but the Runtime could not be re-rolled; start it again"


class RuntimeSettingsUpdate(BaseModel):
    """All optional; at least one required. Unknown keys are rejected."""

    model_config = {"extra": "forbid"}

    app_command: Optional[str] = Field(default=None, max_length=4000)
    app_port: Optional[int] = Field(default=None, ge=1, le=65535)
    app_health_path: Optional[str] = Field(default=None, max_length=512)
    cpus: Optional[float] = Field(default=None, gt=0, le=64)
    memory_mb: Optional[int] = Field(default=None, ge=128, le=262144)
    # The whole list; [] removes every reference (CAT-327).
    secret_names: Optional[list[str]] = None

    @field_validator("secret_names")
    @classmethod
    def _secret_names(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        return None if v is None else check_secret_names(v)

    @field_validator("app_command")
    @classmethod
    def _strip_command(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("app_command must not be blank")
        return v

    @field_validator("app_health_path")
    @classmethod
    def _health_path(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.startswith("/"):
            raise ValueError("app_health_path must start with '/'")
        return v

    @model_validator(mode="after")
    def _at_least_one(self) -> "RuntimeSettingsUpdate":
        if not self.changes():
            raise ValueError("at least one setting is required")
        return self

    def changes(self) -> dict:
        return self.model_dump(exclude_none=True)


def _type_of(ws) -> str:
    return str(getattr(ws.type, "value", ws.type) or "development")


def _guard(ws, body: RuntimeSettingsUpdate) -> None:
    """Refuse states/types the settings cannot apply to (404/409)."""
    if ws.status == WorkspaceStatus.TERMINATED:
        raise HTTPException(status_code=404, detail="runtime not found")
    rtype = _type_of(ws)
    if rtype not in EDITABLE_TYPES:
        raise HTTPException(status_code=409,
                            detail="settings cannot be changed for this Runtime type")
    if rtype != "application" and any(f in body.changes() for f in RUN_FIELDS):
        raise HTTPException(status_code=409,
                            detail="run settings apply to Application Runtimes only")
    if getattr(ws, "locked", False):
        raise HTTPException(status_code=409, detail="runtime is locked")
    if ws.status not in LIVE_STATUSES | IDLE_STATUSES:
        raise HTTPException(status_code=409,
                            detail=f"runtime is busy (status={ws.status.value})")


def _precheck(ws, body: RuntimeSettingsUpdate, repo, live: bool) -> None:
    """Refuse BEFORE persisting or stopping anything the Runtime could not
    come back from: an over-quota size (the pod would never schedule) or, when a re-roll is due, a
    Container that is not ready (start_workspace would refuse it)."""
    from core.compute.provisioner import _parse_cpu, _parse_memory_mib

    settings = ws_routes.get_compute_settings()
    quota_cpu = _parse_cpu(settings.ns_quota_cpu)
    quota_mem = _parse_memory_mib(settings.ns_quota_memory)
    if body.cpus is not None and quota_cpu and body.cpus > quota_cpu:
        raise HTTPException(status_code=422,
                            detail=f"cpus exceeds the workspace quota of {quota_cpu} vCPU")
    if body.memory_mb is not None and quota_mem and body.memory_mb > quota_mem:
        raise HTTPException(status_code=422,
                            detail=f"memory_mb exceeds the workspace quota of {quota_mem} MiB")
    if live:
        container = repo.get_runtime(ws.runtime_id)
        status = str(getattr(getattr(container, "status", None), "value", getattr(container, "status", "")))
        if container is None or status != "ready":
            raise HTTPException(status_code=409,
                                detail="the Runtime's Container is not ready; the Runtime cannot be re-rolled now")


async def _reroll(ws, user: CurrentUser) -> None:
    try:
        await ws_routes.get_provisioner().reapply_workspace_deployment(ws.id, user.id)
    except Exception:
        # The exception text can carry k8s API detail; log it, never return it.
        logger.exception("settings re-roll failed for runtime %s", ws.id)
        raise HTTPException(status_code=502, detail=REROLL_FAILED)


def _publish_updated(ws, user: CurrentUser, fields: list[str], rolled: bool) -> None:
    try:
        ws_routes.publish_runtime_event(
            "updated", ws.slug, str(ws.id), runtime=ws, runtime_type=_type_of(ws),
            user_id=str(user.id), user_email=getattr(user, "email", "") or "",
            data={"fields": fields, "rolled": rolled},
        )
    except Exception as e:  # fail-safe: never fail the request on an event
        logger.warning("publish compute.runtime.updated failed: %s", e)


@router.patch("/{runtime_id}/settings")
async def update_runtime_settings(runtime_id: UUID, body: RuntimeSettingsUpdate,
                                  user: CurrentUser = Depends(get_current_user),
                                  _: None = Depends(require_workspaces_enabled)):
    """Persist run settings / sizing; re-roll the Deployment when live.

    Returns the Runtime (as ``GET /runtimes/{id}``) plus ``rolled``.
    """
    ws_routes._require_module_edit(user)
    ws = await owned_runtime(runtime_id, user, Action.CHANGE)
    _guard(ws, body)
    changes = body.changes()
    repo = ws_routes.get_repository()
    rolled = ws.status in LIVE_STATUSES
    _precheck(ws, body, repo, rolled)
    repo.update_workspace_settings(runtime_id, **changes)
    if rolled:
        await _reroll(ws, user)
    _publish_updated(ws, user, sorted(changes), rolled)
    refreshed = repo.get_workspace(runtime_id)
    if refreshed is None:
        raise HTTPException(status_code=404, detail="runtime not found")
    hydrated = ws_routes._hydrate_workspace_effective(user, refreshed)
    return {**jsonable_encoder(hydrated), "rolled": rolled}
