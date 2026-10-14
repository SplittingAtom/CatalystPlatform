"""Agent settings API (spec fc2ee8af D8).

``/agents/settings/user`` (user-global, or user-workspace with ``workspace_ref``),
``/agents/settings/workspace/{workspace_ref}`` (Workspace admins = Forgejo org
owners), ``/agents/settings/effective?workspace_ref=`` with provenance per field.
Writes validate the model alias against the live catalog and the approval mode;
``auto`` is allowed only as a stored preference — the driver still applies the
D9 ask floor. There is no bypass mode anywhere.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from api.middleware.auth import get_current_user
from api.routes.workspaces import require_workspaces_enabled
from core.compute.agent_definitions import DefinitionError, validate_model_alias
from core.compute.agent_settings import PlatformDefaults, effective_view, resolve_effective
from models.agents import AgentSettings, ApprovalMode, Principal, Scope
from models.auth import CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agents/settings", tags=["agents"])

_platform: Optional[PlatformDefaults] = None


def get_platform_defaults() -> PlatformDefaults:
    global _platform
    if _platform is None:
        _platform = PlatformDefaults.from_env()
    return _platform


def _record():
    from services.compute.agents import get_agents_repository
    return get_agents_repository()


def _catalog():
    from services.compute.agent_definitions_routes import get_catalog
    return get_catalog()


async def _is_workspace_admin(workspace_ref: str, user: CurrentUser) -> bool:
    if getattr(user, "is_super_admin", False):
        return True
    from core.compute.forgejo_authz import forgejo_username_for
    from services.compute.agent_definitions_routes import get_forgejo
    forgejo = get_forgejo()
    if not forgejo.enabled:
        return False
    try:
        return await forgejo.is_org_owner(workspace_ref, forgejo_username_for(getattr(user, "email", "") or ""))
    except Exception as e:  # fail closed
        logger.warning("workspace admin check failed for %s: %s", workspace_ref, e)
        return False


async def _require_member(workspace_ref: str, user: CurrentUser) -> None:
    """Workspace-scoped settings (defaults, effective, user-workspace) need membership (D2)."""
    from services.compute.agent_definitions_routes import _is_workspace_member
    if not await _is_workspace_member(workspace_ref, user):
        raise HTTPException(status_code=403, detail="not a member of this Workspace")


MAX_UI_PREFS_BYTES = 16 * 1024


def _ws(workspace_ref: Optional[str]) -> Optional[str]:
    if workspace_ref is None or not workspace_ref.strip():
        return None
    try:
        return Scope(workspace_ref=workspace_ref.strip().lower(), principal=Principal(user_id=UUID(int=0))).workspace_ref
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


class SettingsIn(BaseModel):
    """Partial update: a field present with null clears it at this level; absent = untouched."""
    model_config = {"extra": "forbid"}
    default_agent_id: Optional[UUID] = None
    default_model: Optional[str] = Field(default=None, max_length=128)
    approval_mode: Optional[ApprovalMode] = None
    enabled_skills: Optional[list[UUID]] = Field(default=None, max_length=200)
    disabled_skills: Optional[list[UUID]] = Field(default=None, max_length=200)
    enabled_connections: Optional[list[UUID]] = Field(default=None, max_length=200)
    ui_prefs: Optional[dict[str, Any]] = None


def _check_sizes(patch: SettingsIn, provided: set[str]) -> None:
    import json as _json
    if "ui_prefs" in provided and patch.ui_prefs is not None and len(_json.dumps(patch.ui_prefs)) > MAX_UI_PREFS_BYTES:
        raise HTTPException(status_code=422, detail=f"ui_prefs exceeds {MAX_UI_PREFS_BYTES} bytes")


def _merge(current: Optional[AgentSettings], patch: SettingsIn, provided: set[str]) -> AgentSettings:
    base = (current or AgentSettings()).model_dump()
    for field in provided:
        base[field] = getattr(patch, field)
    return AgentSettings(**base)


async def _validate(patch: SettingsIn, provided: set[str], request: Request, scope: Optional[Scope]) -> None:
    if "default_model" in provided and patch.default_model is not None:
        try:
            aliases = await _catalog().aliases(request.headers.get("Authorization", ""))
            validate_model_alias(patch.default_model, aliases)
        except DefinitionError as e:
            raise HTTPException(status_code=422, detail=str(e))
    if "default_agent_id" in provided and patch.default_agent_id is not None and scope is not None:
        definition = await asyncio.to_thread(_record().get_definition, scope, patch.default_agent_id)
        if definition is None or definition.deprecated_at is not None:
            raise HTTPException(status_code=422, detail="default_agent_id is not a visible, active agent definition")
    if "enabled_connections" in provided and patch.enabled_connections:
        # D7/D8: connections are Workspace-scoped resources owned by the caller
        if scope is None:
            raise HTTPException(status_code=422, detail="enabled_connections needs workspace_ref (connections are Workspace-scoped)")
        mine = {c.id for c in await asyncio.to_thread(_record().list_connections, scope)}
        unknown = [str(i) for i in patch.enabled_connections if i not in mine]
        if unknown:
            raise HTTPException(status_code=422, detail=f"enabled_connections contains connection(s) that are not yours: {', '.join(unknown)}")


def _view(level: str, workspace_ref: Optional[str], settings: Optional[AgentSettings]) -> dict[str, Any]:
    return {"level": level, "workspace_ref": workspace_ref,
            "settings": (settings or AgentSettings()).model_dump(mode="json")}


@router.get("/user")
async def get_user_settings(workspace_ref: Optional[str] = None, user: CurrentUser = Depends(get_current_user),
                            _: None = Depends(require_workspaces_enabled)):
    ws = _ws(workspace_ref)
    row = await asyncio.to_thread(_record().get_user_settings, user.id, ws)
    return _view("user_workspace" if ws else "user_global", ws, row)


@router.put("/user")
async def put_user_settings(patch: SettingsIn, request: Request, workspace_ref: Optional[str] = None,
                            user: CurrentUser = Depends(get_current_user), _: None = Depends(require_workspaces_enabled)):
    ws = _ws(workspace_ref)
    if ws:
        await _require_member(ws, user)
    provided = set(patch.model_fields_set)
    _check_sizes(patch, provided)
    scope = Scope(workspace_ref=ws, principal=Principal(user_id=user.id)) if ws else None
    if "default_agent_id" in provided and patch.default_agent_id is not None and scope is None:
        raise HTTPException(status_code=422, detail="default_agent_id needs workspace_ref (agents are Workspace-scoped)")
    await _validate(patch, provided, request, scope)
    repo = _record()
    current = await asyncio.to_thread(repo.get_user_settings, user.id, ws)
    row = await asyncio.to_thread(repo.upsert_user_settings, user.id, ws, _merge(current, patch, provided))
    return _view("user_workspace" if ws else "user_global", ws, row)


@router.get("/workspace/{workspace_ref}")
async def get_workspace_defaults(workspace_ref: str, user: CurrentUser = Depends(get_current_user),
                                 _: None = Depends(require_workspaces_enabled)):
    ws = _ws(workspace_ref)
    await _require_member(ws, user)
    row = await asyncio.to_thread(_record().get_workspace_defaults, ws)
    return _view("workspace", ws, row)


@router.put("/workspace/{workspace_ref}")
async def put_workspace_defaults(workspace_ref: str, patch: SettingsIn, request: Request,
                                 user: CurrentUser = Depends(get_current_user), _: None = Depends(require_workspaces_enabled)):
    ws = _ws(workspace_ref)
    if not await _is_workspace_admin(ws, user):
        raise HTTPException(status_code=403, detail="workspace defaults need Workspace admin (org owner)")
    provided = set(patch.model_fields_set)
    _check_sizes(patch, provided)
    await _validate(patch, provided, request, Scope(workspace_ref=ws, principal=Principal(user_id=user.id)))
    repo = _record()
    current = await asyncio.to_thread(repo.get_workspace_defaults, ws)
    row = await asyncio.to_thread(repo.upsert_workspace_defaults, ws, _merge(current, patch, provided), set_by=user.id)
    return _view("workspace", ws, row)


@router.get("/effective")
async def get_effective(workspace_ref: str, user: CurrentUser = Depends(get_current_user),
                        _: None = Depends(require_workspaces_enabled)):
    """Every field with its value and the level that supplied it."""
    ws = _ws(workspace_ref)
    await _require_member(ws, user)
    repo = _record()
    workspace, user_global, user_workspace = await asyncio.gather(
        asyncio.to_thread(repo.get_workspace_defaults, ws),
        asyncio.to_thread(repo.get_user_settings, user.id, None),
        asyncio.to_thread(repo.get_user_settings, user.id, ws),
    )
    effective = resolve_effective(get_platform_defaults().as_settings(), workspace, user_global, user_workspace)
    return {"workspace_ref": ws, "fields": effective_view(effective), "precedence": ["user_workspace", "user_global", "workspace", "platform"]}


async def effective_settings_for(repo, user_id: UUID, workspace_ref: str) -> AgentSettings:
    """Shared with the turn path: the resolved settings as one object."""
    from core.compute.agent_settings import effective_as_settings
    workspace, user_global, user_workspace = await asyncio.gather(
        asyncio.to_thread(repo.get_workspace_defaults, workspace_ref),
        asyncio.to_thread(repo.get_user_settings, user_id, None),
        asyncio.to_thread(repo.get_user_settings, user_id, workspace_ref),
    )
    return effective_as_settings(resolve_effective(get_platform_defaults().as_settings(), workspace, user_global, user_workspace))
