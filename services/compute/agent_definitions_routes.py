"""Agent definitions API (spec fc2ee8af D5) — compute owns the record.

``/agents/definitions``: list (gallery ∪ Workspace ∪ personal, plus the read-only
``.catalyst/agents/*.md`` of a Project when ``project_ref`` is given), get,
create (personal or workspace), new version (PUT), publish (personal →
workspace, Workspace member+), deprecate. Versions are immutable; sessions pin
``(definition_id, version)``. The model alias is validated against the live
gateway catalog with the caller's credentials.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from api.middleware.auth import get_current_user
from api.routes.workspaces import require_workspaces_enabled
from core.compute.agent_definitions import (CatalogUnavailable, DefinitionError, ModelCatalog, load_repo_definitions,
                                            parse_markdown, public_frontmatter, render_markdown, validate_frontmatter,
                                            validate_model_alias)
from core.compute.agents_repository import VersionConflict, personal_owner_ref
from core.compute.config import get_compute_settings
from core.compute.forgejo_authz import ForgejoAuthz, forgejo_username_for
from models.agents import DefinitionScope, Principal, Scope
from models.auth import CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agents/definitions", tags=["agents"])

_catalog: Optional[ModelCatalog] = None
_forgejo: Optional[ForgejoAuthz] = None


def get_catalog() -> ModelCatalog:
    global _catalog
    if _catalog is None:
        _catalog = ModelCatalog(get_compute_settings().models_adapter_url)
    return _catalog


def get_forgejo() -> ForgejoAuthz:
    global _forgejo
    if _forgejo is None:
        s = get_compute_settings()
        _forgejo = ForgejoAuthz(s.forgejo_url, s.forgejo_admin_token)
    return _forgejo


def _record():
    from services.compute.agents import get_agents_repository
    return get_agents_repository()


def _scope(workspace_ref: Optional[str], user: CurrentUser) -> Scope:
    if not workspace_ref:
        raise HTTPException(status_code=422, detail="workspace_ref is required")
    try:
        return Scope(workspace_ref=workspace_ref.strip().lower(), principal=Principal(user_id=user.id))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


async def _validated(frontmatter: dict[str, Any], request: Request) -> dict[str, Any]:
    """Frontmatter shape + model alias ∈ live catalog → normalized dict, else 422."""
    try:
        fm = validate_frontmatter(frontmatter)
        aliases = await get_catalog().aliases(request.headers.get("Authorization", ""))
        validate_model_alias(fm.model, aliases)
    except CatalogUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    except DefinitionError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return fm.model_dump(mode="json")


async def _require_member(workspace_ref: str, user: CurrentUser) -> None:
    """Every read or write of a Workspace's agents needs membership (D2 tenancy)."""
    if not await _is_workspace_member(workspace_ref, user):
        raise HTTPException(status_code=403, detail="not a member of this Workspace")


async def _is_workspace_member(workspace_ref: str, user: CurrentUser) -> bool:
    """Workspace member+ (Forgejo org membership; owners included). Super-admins always."""
    if getattr(user, "is_super_admin", False):
        return True
    forgejo = get_forgejo()
    if not forgejo.enabled:
        return False
    username = forgejo_username_for(getattr(user, "email", "") or "")
    try:
        if await forgejo.is_org_owner(workspace_ref, username):
            return True
        status, _ = await forgejo._get_json(f"/orgs/{workspace_ref}/members/{username}")
    except Exception as e:  # fail closed
        logger.warning("org membership check failed for %s/%s: %s", workspace_ref, username, e)
        return False
    return status == 204


class DefinitionIn(BaseModel):
    workspace_ref: str = Field(..., max_length=512)
    scope: DefinitionScope = DefinitionScope.PERSONAL
    slug: str = Field(..., pattern=r"^[a-z0-9][a-z0-9_-]{0,127}$")
    markdown: Optional[str] = Field(default=None, max_length=120_000)
    frontmatter: Optional[dict[str, Any]] = None
    system_prompt: Optional[str] = Field(default=None, max_length=100_000)


class VersionIn(BaseModel):
    markdown: Optional[str] = Field(default=None, max_length=120_000)
    frontmatter: Optional[dict[str, Any]] = None
    system_prompt: Optional[str] = Field(default=None, max_length=100_000)


class PublishIn(BaseModel):
    workspace_ref: str = Field(..., max_length=512)


def _content(body: Any) -> tuple[dict[str, Any], str]:
    if body.markdown:
        try:
            return parse_markdown(body.markdown)
        except DefinitionError as e:
            raise HTTPException(status_code=422, detail=str(e))
    if body.frontmatter is None:
        raise HTTPException(status_code=422, detail="markdown or frontmatter is required")
    return body.frontmatter, body.system_prompt or ""


def _view(d) -> dict[str, Any]:
    """API view: internal ``_*`` keys stay out of both the frontmatter and the markdown."""
    out = d.model_dump(mode="json")
    out["frontmatter"] = public_frontmatter(d.frontmatter)
    out["lineage"] = {k[1:]: v for k, v in d.frontmatter.items() if str(k).startswith("_")}
    out["markdown"] = render_markdown(out["frontmatter"], d.system_prompt)
    return out


def _conflict(e: VersionConflict) -> HTTPException:
    return HTTPException(status_code=409, detail=f"{e}; retry the write")


@router.get("")
async def list_definitions(workspace_ref: str, request: Request, project_ref: Optional[str] = None,
                           include_deprecated: bool = False, user: CurrentUser = Depends(get_current_user),
                           _: None = Depends(require_workspaces_enabled)):
    scope = _scope(workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    if project_ref:
        await _sync_repo_source(repo, scope, project_ref, user, request)
    rows = await asyncio.to_thread(repo.list_definitions, scope, include_deprecated=include_deprecated)
    return {"definitions": [_view(d) for d in rows], "workspace_ref": scope.workspace_ref}


async def _sync_repo_source(repo, scope: Scope, project_ref: str, user: CurrentUser, request: Request) -> None:
    """Materialize ``.catalyst/agents/*.md`` of the Project as read-only
    workspace definitions (source=repo, owner_ref=project_ref); a changed file
    becomes a new version. Access is the user's own (Forgejo sudo)."""
    if "/" not in project_ref:
        raise HTTPException(status_code=422, detail="project_ref must be owner/repo")
    owner, name = project_ref.split("/", 1)
    if owner.lower() != scope.workspace_ref:
        raise HTTPException(status_code=422, detail="project_ref must belong to workspace_ref")
    forgejo = get_forgejo()
    if not forgejo.enabled:
        return
    try:
        found = await load_repo_definitions(forgejo, owner, name, forgejo_username_for(getattr(user, "email", "") or ""))
    except DefinitionError as e:
        raise HTTPException(status_code=502, detail=str(e))
    for rd in found:
        latest = await asyncio.to_thread(repo.latest_definition, DefinitionScope.WORKSPACE, project_ref, rd.slug)
        if latest is not None and latest.frontmatter.get("_sha") == rd.sha:
            continue
        try:
            fm = await _validated(rd.frontmatter, request)
        except HTTPException as e:
            logger.warning("skipping repo agent %s from %s: %s", rd.slug, project_ref, e.detail)
            continue
        version = (latest.version + 1) if latest else 1
        try:
            await asyncio.to_thread(
                repo.create_definition, scope, definition_scope=DefinitionScope.WORKSPACE, slug=rd.slug,
                frontmatter={**fm, "_sha": rd.sha, "_path": rd.path}, system_prompt=rd.system_prompt,
                version=version, source="repo", created_by=user.id, owner_ref=project_ref,
            )
        except VersionConflict:
            continue  # a concurrent sync materialized the same file
        logger.info("materialized repo agent %s v%d from %s", rd.slug, version, project_ref)


@router.post("", status_code=201)
async def create_definition(body: DefinitionIn, request: Request, user: CurrentUser = Depends(get_current_user),
                            _: None = Depends(require_workspaces_enabled)):
    scope = _scope(body.workspace_ref, user)
    if body.scope == DefinitionScope.GALLERY:
        raise HTTPException(status_code=403, detail="gallery agents are seeded by the platform")
    if body.scope == DefinitionScope.WORKSPACE and not await _is_workspace_member(scope.workspace_ref, user):
        raise HTTPException(status_code=403, detail="workspace agents need Workspace membership")
    await _require_member(scope.workspace_ref, user)
    frontmatter, prompt = _content(body)
    fm = await _validated(frontmatter, request)
    repo = _record()
    owner_ref = personal_owner_ref(scope) if body.scope == DefinitionScope.PERSONAL else scope.workspace_ref
    latest = await asyncio.to_thread(repo.latest_definition, body.scope, owner_ref, body.slug)
    if latest is not None:
        raise HTTPException(status_code=409, detail=f"{body.scope.value} agent '{body.slug}' exists (v{latest.version}); PUT a new version")
    try:
        row = await asyncio.to_thread(repo.create_definition, scope, definition_scope=body.scope, slug=body.slug,
                                      frontmatter=fm, system_prompt=prompt, created_by=user.id)
    except VersionConflict as e:
        raise _conflict(e)
    return _view(row)


@router.get("/{definition_id}")
async def get_definition(definition_id: UUID, workspace_ref: str, version: Optional[int] = None,
                         user: CurrentUser = Depends(get_current_user), _: None = Depends(require_workspaces_enabled)):
    scope = _scope(workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    row = await asyncio.to_thread(repo.get_definition_version if version else repo.get_definition, scope, definition_id, *([version] if version else []))
    if row is None:
        raise HTTPException(status_code=404, detail="definition not found")
    return _view(row)


@router.put("/{definition_id}")
async def new_version(definition_id: UUID, body: VersionIn, request: Request, workspace_ref: str,
                      user: CurrentUser = Depends(get_current_user), _: None = Depends(require_workspaces_enabled)):
    """Immutable versions: editing creates version N+1; pinned sessions keep N."""
    scope = _scope(workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    base = await asyncio.to_thread(repo.get_definition, scope, definition_id)
    if base is None:
        raise HTTPException(status_code=404, detail="definition not found")
    if base.scope == DefinitionScope.GALLERY or base.source == "repo":
        raise HTTPException(status_code=409, detail="gallery and repo-sourced agents are read-only")
    if base.scope == DefinitionScope.PERSONAL and base.user_id != user.id and not getattr(user, "is_super_admin", False):
        raise HTTPException(status_code=403, detail="only the owner may edit a personal agent")
    if base.scope == DefinitionScope.WORKSPACE and not await _is_workspace_member(scope.workspace_ref, user):
        raise HTTPException(status_code=403, detail="workspace agents need Workspace membership")
    frontmatter, prompt = _content(body)
    fm = await _validated(frontmatter, request)
    latest = await asyncio.to_thread(repo.latest_definition, base.scope, base.owner_ref, base.slug)
    next_version = (latest.version if latest else base.version) + 1
    try:
        row = await asyncio.to_thread(repo.create_definition, scope, definition_scope=base.scope, slug=base.slug,
                                      frontmatter={**fm, "_edited_from": str(base.id)}, system_prompt=prompt,
                                      version=next_version, created_by=user.id, owner_ref=base.owner_ref)
    except VersionConflict as e:
        raise _conflict(e)
    return _view(row)


@router.post("/{definition_id}/publish", status_code=201)
async def publish(definition_id: UUID, body: PublishIn, user: CurrentUser = Depends(get_current_user),
                  _: None = Depends(require_workspaces_enabled)):
    """Personal → Workspace: copies the latest personal version as a new workspace version (member+)."""
    scope = _scope(body.workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    src = await asyncio.to_thread(repo.get_definition, scope, definition_id)
    if src is None:
        raise HTTPException(status_code=404, detail="definition not found")
    if src.scope != DefinitionScope.PERSONAL:
        raise HTTPException(status_code=409, detail="only personal agents can be published")
    latest = await asyncio.to_thread(repo.latest_definition, DefinitionScope.WORKSPACE, scope.workspace_ref, src.slug)
    version = (latest.version + 1) if latest else 1
    try:
        row = await asyncio.to_thread(repo.create_definition, scope, definition_scope=DefinitionScope.WORKSPACE, slug=src.slug,
                                      frontmatter={**public_frontmatter(src.frontmatter), "_published_from": str(src.id)},
                                      system_prompt=src.system_prompt, version=version, created_by=user.id)
    except VersionConflict as e:
        raise _conflict(e)
    return _view(row)


@router.post("/{definition_id}/deprecate")
async def deprecate(definition_id: UUID, workspace_ref: str = Body(..., embed=True),
                    user: CurrentUser = Depends(get_current_user), _: None = Depends(require_workspaces_enabled)):
    scope = _scope(workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    base = await asyncio.to_thread(repo.get_definition, scope, definition_id)
    if base is None:
        raise HTTPException(status_code=404, detail="definition not found")
    row = await asyncio.to_thread(repo.deprecate_definition, scope, definition_id)
    if row is None:
        raise HTTPException(status_code=409, detail="definition is read-only")
    return _view(row)
