"""Skills (spec fc2ee8af D6, ticket 6c6717c5): index + MinIO bundles + per-user toggles.

Mounted under ``/agents/skills``. Scopes: ``personal`` (the caller's, per
Workspace), ``workspace`` (shared; member+), ``catalog`` (platform seed,
read-only). Bundles are text-only path→content maps validated by
``core.compute.agent_skills``, packed to ``tar.gz`` and stored in the
``agents-skills`` bucket; rows reference them. Reads are Workspace-member
gated like agent definitions (D2 tenancy).
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field

from api.middleware.auth import get_current_user
from api.routes.workspaces import require_workspaces_enabled
from core.compute import agent_skills as sk
from core.compute.agent_blobs import BlobConfig, BlobStore, BlobStoreError
from models.agents import Scope, Skill, SkillScope
from models.auth import CurrentUser
from services.compute.agent_definitions_routes import _require_member, _scope

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/agents/skills", tags=["agents-skills"])

SKILLS_BUCKET = os.getenv("AGENTS_SKILLS_BUCKET", "agents-skills")
SKILLS_RETENTION_DAYS = int(os.getenv("AGENTS_SKILLS_RETENTION_DAYS", "3650"))
_skill_store: "BlobStore | None | bool" = None


def get_skill_store() -> "BlobStore | None":
    global _skill_store
    if _skill_store is None:
        cfg = BlobConfig.from_env()
        if cfg is None:
            logger.warning("agents skill store disabled: no S3/MinIO credentials in the environment")
            _skill_store = False
        else:
            from dataclasses import replace
            _skill_store = BlobStore(replace(cfg, bucket=SKILLS_BUCKET, retention_days=SKILLS_RETENTION_DAYS))
    return _skill_store or None


def _record():
    from services.compute.agents import get_agents_repository
    return get_agents_repository()


CATALOG_SKILLS_DIR = Path(os.getenv("AGENTS_CATALOG_SKILLS_DIR", str(Path(__file__).resolve().parents[2] / "docker" / "compute-runtimes" / "catalyst-agent-pi" / "catalog-skills")))


def read_catalog_skill_dirs(root: Path = CATALOG_SKILLS_DIR) -> dict[str, dict[str, str]]:
    """``<root>/<slug>/{SKILL.md, scripts/*, resources/*}`` shipped with the image → slug → files."""
    out: dict[str, dict[str, str]] = {}
    if not root.is_dir():
        return out
    for skill_dir in sorted(p for p in root.iterdir() if p.is_dir() and sk.SLUG_RE.match(p.name)):
        files = {f.relative_to(skill_dir).as_posix(): f.read_text(encoding="utf-8") for f in sorted(skill_dir.rglob("*")) if f.is_file()}
        if files:
            out[skill_dir.name] = files
    return out


def seed_catalog_skills(repo, store: Optional[BlobStore], root: Path = CATALOG_SKILLS_DIR) -> dict[str, int]:
    """Idempotent: index every shipped catalog skill once (slug not yet in the catalog). Needs the bundle store."""
    counts = {"seeded": 0, "skipped": 0, "invalid": 0}
    if store is None:
        logger.warning("catalog skills not seeded: bundle store unavailable")
        return counts
    for slug, files in read_catalog_skill_dirs(root).items():
        if repo.latest_skill(SkillScope.CATALOG, None, slug) is not None:
            counts["skipped"] += 1
            continue
        try:
            meta, clean = sk.validate_bundle(files)
        except sk.SkillError as e:
            logger.warning("catalog skill %s invalid; skipped: %s", slug, e)
            counts["invalid"] += 1
            continue
        from models.agents import Principal
        scope = Scope(workspace_ref="catalog", principal=Principal(user_id=UUID(int=0)))
        row = repo.create_skill(scope, skill_scope=SkillScope.CATALOG, slug=slug,
                                frontmatter={"name": meta.name, "description": meta.description, "files": sorted(clean)},
                                bundle_ref=None, version=1, source="seed")
        ref = store.put(f"{row.id}/v1.tar.gz", sk.pack_bundle(clean), content_type="application/gzip")
        repo.set_skill_bundle(row.id, ref)
        counts["seeded"] += 1
        logger.info("seeded catalog skill %s (%s)", slug, meta.name)
    return counts


def _store_or_503() -> BlobStore:
    store = get_skill_store()
    if store is None:
        raise HTTPException(status_code=503, detail="skill bundle store is not configured")
    return store


class SkillIn(BaseModel):
    workspace_ref: str = Field(..., max_length=512)
    scope: SkillScope = SkillScope.PERSONAL
    slug: str = Field(..., pattern=r"^[a-z0-9][a-z0-9_-]{0,127}$")
    files: dict[str, Any]


class SkillVersionIn(BaseModel):
    files: dict[str, Any]


class DeprecateIn(BaseModel):
    workspace_ref: str = Field(..., max_length=512)


def _view(row: Skill) -> dict[str, Any]:
    fm = row.frontmatter or {}
    return {**row.model_dump(mode="json"), "name": fm.get("name") or row.slug, "description": fm.get("description") or ""}


def _owner_ref(scope: Scope, skill_scope: SkillScope) -> Optional[str]:
    return None if skill_scope == SkillScope.CATALOG else (str(scope.principal.id) if skill_scope == SkillScope.PERSONAL else scope.workspace_ref)


async def _store_bundle(store: BlobStore, skill_id: str, version: int, files: dict[str, str]) -> str:
    try:
        return await asyncio.to_thread(store.put, f"{skill_id}/v{version}.tar.gz", sk.pack_bundle(files), content_type="application/gzip")
    except BlobStoreError as e:
        raise HTTPException(status_code=502, detail=str(e))


async def load_bundle(store: BlobStore, row: Skill) -> dict[str, str]:
    """The stored bundle's files (re-validated on the way out)."""
    if not row.bundle_ref:
        raise HTTPException(status_code=404, detail="skill has no bundle")
    try:
        blob = await asyncio.to_thread(store.get, row.bundle_ref)
        return sk.unpack_bundle(blob)
    except BlobStoreError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except sk.SkillError as e:
        raise HTTPException(status_code=500, detail=f"stored bundle is corrupt: {e}")


def _validated(files: dict[str, Any]) -> tuple[sk.SkillMeta, dict[str, str]]:
    try:
        return sk.validate_bundle(files)
    except sk.SkillError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("")
async def list_skills(workspace_ref: str, user: CurrentUser = Depends(get_current_user),
                      _: None = Depends(require_workspaces_enabled)):
    scope = _scope(workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    rows = await asyncio.to_thread(_record().list_skills, scope)
    return {"skills": [_view(r) for r in rows], "workspace_ref": scope.workspace_ref}


@router.post("", status_code=201)
async def create_skill(body: SkillIn, user: CurrentUser = Depends(get_current_user),
                       _: None = Depends(require_workspaces_enabled)):
    scope = _scope(body.workspace_ref, user)
    if body.scope == SkillScope.CATALOG:
        raise HTTPException(status_code=403, detail="the catalog is seeded by the platform")
    await _require_member(scope.workspace_ref, user)
    meta, files = _validated(body.files)
    store = _store_or_503()
    repo = _record()
    latest = await asyncio.to_thread(repo.latest_skill, body.scope, _owner_ref(scope, body.scope), body.slug)
    if latest is not None and latest.deprecated_at is None:
        raise HTTPException(status_code=409, detail=f"{body.scope.value} skill '{body.slug}' exists (v{latest.version}); PUT a new version")
    version = (latest.version + 1) if latest else 1
    row = await asyncio.to_thread(repo.create_skill, scope, skill_scope=body.scope, slug=body.slug,
                                  frontmatter={"name": meta.name, "description": meta.description, "files": sorted(files)},
                                  bundle_ref=None, version=version, created_by=user.id)
    bundle_ref = await _store_bundle(store, str(row.id), row.version, files)
    row = await asyncio.to_thread(repo.set_skill_bundle, row.id, bundle_ref)
    return _view(row)


@router.get("/{skill_id}")
async def get_skill(skill_id: UUID, workspace_ref: str, user: CurrentUser = Depends(get_current_user),
                    _: None = Depends(require_workspaces_enabled)):
    scope = _scope(workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    row = await asyncio.to_thread(_record().get_skill, scope, skill_id)
    if row is None:
        raise HTTPException(status_code=404, detail="skill not found")
    files = await load_bundle(_store_or_503(), row)
    return {**_view(row), "files": files}


@router.put("/{skill_id}")
async def new_version(skill_id: UUID, body: SkillVersionIn, workspace_ref: str,
                      user: CurrentUser = Depends(get_current_user), _: None = Depends(require_workspaces_enabled)):
    scope = _scope(workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    base = await asyncio.to_thread(repo.get_skill, scope, skill_id)
    if base is None:
        raise HTTPException(status_code=404, detail="skill not found")
    if base.scope == SkillScope.CATALOG or base.source == "repo":
        raise HTTPException(status_code=403, detail="catalog and repo skills are read-only")
    meta, files = _validated(body.files)
    store = _store_or_503()
    latest = await asyncio.to_thread(repo.latest_skill, base.scope, base.owner_ref, base.slug)
    version = (latest.version if latest else base.version) + 1
    row = await asyncio.to_thread(repo.create_skill, scope, skill_scope=base.scope, slug=base.slug,
                                  frontmatter={"name": meta.name, "description": meta.description, "files": sorted(files)},
                                  bundle_ref=None, version=version, created_by=user.id)
    bundle_ref = await _store_bundle(store, str(row.id), row.version, files)
    row = await asyncio.to_thread(repo.set_skill_bundle, row.id, bundle_ref)
    return _view(row)


@router.post("/{skill_id}/deprecate")
async def deprecate(skill_id: UUID, body: DeprecateIn = Body(...), user: CurrentUser = Depends(get_current_user),
                    _: None = Depends(require_workspaces_enabled)):
    scope = _scope(body.workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    row = await asyncio.to_thread(_record().deprecate_skill, scope, skill_id)
    if row is None:
        raise HTTPException(status_code=404, detail="skill not found or read-only")
    return _view(row)
