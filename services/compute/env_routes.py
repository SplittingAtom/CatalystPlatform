"""Hierarchical env-var API (WS spec 2e20b90c) — owned by the compute service.

    GET    /api/v1/env?scope_level=&scope_ref=   rows owned by one level
    POST   /api/v1/env                           create
    PATCH  /api/v1/env/{id}                       update value/enabled/description
    DELETE /api/v1/env/{id}                       delete
    GET    /api/v1/env/effective?project={ws}/{p} merged effective set + provenance

The compute service owns ALL authorization: platform tier => super-admin;
workspace tier => Forgejo org 'Owners'; project tier => repo admin (with
downward reach). Secrets are write-only — never returned as plaintext.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query
from pydantic import BaseModel

from api.middleware.auth import get_current_user
from config.settings import get_app_db_uri
from core.compute.config import get_compute_settings
from core.compute.env_errors import EnvForbiddenError, EnvValidationError
from core.compute.env_repository import EnvVarRepository
from core.compute.env_service import EnvVarService
from core.compute.forgejo_authz import ForgejoAuthz, authorize_scope
from models.auth import CurrentUser
from models.env_vars import (
    EffectiveEnvSet,
    EnvScopeLevel,
    EnvVar,
    EnvVarCreate,
    EnvVarUpdate,
)

router = APIRouter(prefix="/api/v1/env", tags=["env-vars"])

_service: EnvVarService | None = None
_forgejo: ForgejoAuthz | None = None


def get_env_service() -> EnvVarService:
    global _service
    if _service is None:
        _service = EnvVarService(EnvVarRepository(get_app_db_uri()), get_compute_settings())
    return _service


def get_forgejo_authz() -> ForgejoAuthz:
    global _forgejo
    if _forgejo is None:
        s = get_compute_settings()
        _forgejo = ForgejoAuthz(s.forgejo_url, s.forgejo_admin_token)
    return _forgejo


async def _require_scope_admin(
    user: CurrentUser,
    scope_level: EnvScopeLevel,
    scope_ref: "str | None",
    forgejo: ForgejoAuthz,
) -> None:
    if not await authorize_scope(user, scope_level, scope_ref, forgejo):
        raise EnvForbiddenError(
            f"you are not an admin of the {scope_level.value} scope"
        )


# ---------------------------------------------------------------------------
# This-level CRUD
# ---------------------------------------------------------------------------


@router.get("", response_model=list[EnvVar])
async def list_env_vars(
    scope_level: EnvScopeLevel = Query(...),
    scope_ref: "str | None" = Query(None),
    user: CurrentUser = Depends(get_current_user),
    service: EnvVarService = Depends(get_env_service),
    forgejo: ForgejoAuthz = Depends(get_forgejo_authz),
) -> list[EnvVar]:
    await _require_scope_admin(user, scope_level, scope_ref, forgejo)
    return service.list_owned(scope_level, scope_ref)


@router.post("", response_model=EnvVar, status_code=201)
async def create_env_var(
    payload: EnvVarCreate = Body(...),
    user: CurrentUser = Depends(get_current_user),
    service: EnvVarService = Depends(get_env_service),
    forgejo: ForgejoAuthz = Depends(get_forgejo_authz),
) -> EnvVar:
    await _require_scope_admin(user, payload.scope_level, payload.scope_ref, forgejo)
    return service.create(payload, actor_id=user.id, actor_email=user.email)


@router.patch("/{env_id}", response_model=EnvVar)
async def update_env_var(
    env_id: UUID,
    payload: EnvVarUpdate = Body(...),
    user: CurrentUser = Depends(get_current_user),
    service: EnvVarService = Depends(get_env_service),
    forgejo: ForgejoAuthz = Depends(get_forgejo_authz),
) -> EnvVar:
    existing = service.get(env_id)  # 404 if missing
    await _require_scope_admin(user, existing.scope_level, existing.scope_ref, forgejo)
    return service.update(env_id, payload, actor_id=user.id, actor_email=user.email)


@router.delete("/{env_id}", status_code=204)
async def delete_env_var(
    env_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    service: EnvVarService = Depends(get_env_service),
    forgejo: ForgejoAuthz = Depends(get_forgejo_authz),
) -> None:
    existing = service.get(env_id)  # 404 if missing
    await _require_scope_admin(user, existing.scope_level, existing.scope_ref, forgejo)
    service.delete(env_id, actor_id=user.id, actor_email=user.email)


# ---------------------------------------------------------------------------
# Effective set
# ---------------------------------------------------------------------------


@router.get("/effective", response_model=EffectiveEnvSet)
async def effective_env(
    project: str = Query(..., description="'{workspace}/{project}'"),
    user: CurrentUser = Depends(get_current_user),
    service: EnvVarService = Depends(get_env_service),
    forgejo: ForgejoAuthz = Depends(get_forgejo_authz),
) -> EffectiveEnvSet:
    parts = project.split("/")
    if len(parts) != 2 or not all(parts):
        raise EnvValidationError("project must be '{workspace}/{project}'")
    workspace = parts[0]
    await _require_scope_admin(user, EnvScopeLevel.PROJECT, project, forgejo)
    return service.build_effective(workspace, project)
