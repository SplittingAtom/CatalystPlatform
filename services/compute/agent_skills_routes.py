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

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from api.middleware.auth import get_current_user
from api.routes.workspaces import require_workspaces_enabled
from core.compute import agent_skills as sk
from core.compute.agent_blobs import BlobConfig, BlobStore, BlobStoreError
from core.compute.agents_repository import VersionConflict
from models.agents import Scope, Skill, SkillScope
from models.auth import CurrentUser
from services.compute.agent_definitions_routes import _require_member, _scope
from services.compute.agent_settings_routes import _is_workspace_admin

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
        try:
            files = {f.relative_to(skill_dir).as_posix(): f.read_text(encoding="utf-8") for f in sorted(skill_dir.rglob("*")) if f.is_file()}
        except (OSError, UnicodeDecodeError) as e:
            logger.warning("catalog skill dir %s unreadable; skipped: %s", skill_dir, e)
            continue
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
        existing = repo.latest_skill(SkillScope.CATALOG, None, slug)
        if existing is not None and existing.bundle_ref:
            counts["skipped"] += 1
            continue
        try:
            meta, clean = sk.validate_bundle(files)
        except sk.SkillError as e:
            logger.warning("catalog skill %s invalid; skipped: %s", slug, e)
            counts["invalid"] += 1
            continue
        if existing is None:
            from models.agents import Principal
            scope = Scope(workspace_ref="catalog", principal=Principal(user_id=UUID(int=0)))
            try:
                existing = repo.create_skill(scope, skill_scope=SkillScope.CATALOG, slug=slug,
                                             frontmatter={"name": meta.name, "description": meta.description, "files": sorted(clean),
                                                          "default_enabled": meta.default_enabled, "digest": sk.bundle_digest(clean)},
                                             bundle_ref=None, version=1, source="seed")
            except VersionConflict:  # another replica won the race; it will upload
                counts["skipped"] += 1
                continue
        try:  # a row without a bundle (upload failed earlier) is completed here, not skipped forever
            ref = store.put(f"{existing.id}/v{existing.version}.tar.gz", sk.pack_bundle(clean), content_type="application/gzip")
        except BlobStoreError as e:
            logger.warning("catalog skill %s bundle upload failed (will retry next start): %s", slug, e)
            continue
        repo.set_skill_bundle(existing.id, ref)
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


def _view(row: Skill, family_ids: Optional[list[str]] = None) -> dict[str, Any]:
    fm = row.frontmatter or {}
    return {**row.model_dump(mode="json"), "name": fm.get("name") or row.slug, "description": fm.get("description") or "",
            "family_ids": family_ids or [str(row.id)]}


async def _can_modify(row: Skill, user: CurrentUser) -> bool:
    """Skills carry runnable code: only the author (personal: owner; workspace: creator), a
    workspace admin, or a super-admin may publish a new version or deprecate a family."""
    if row.scope == SkillScope.CATALOG or row.source == "repo":
        return False
    if getattr(user, "is_super_admin", False):
        return True
    if row.scope == SkillScope.PERSONAL:
        return row.owner_ref == str(user.id)
    if row.created_by is not None and row.created_by == user.id:
        return True
    return await _is_workspace_admin(row.workspace_ref or "", user)


def _owner_ref(scope: Scope, skill_scope: SkillScope) -> Optional[str]:
    return None if skill_scope == SkillScope.CATALOG else (str(scope.principal.id) if skill_scope == SkillScope.PERSONAL else scope.workspace_ref)


async def _store_bundle(repo, row: Skill, files: dict[str, str]) -> Skill:
    """Upload the bundle for a freshly inserted row; on failure the row is removed so a retry is clean."""
    try:
        ref = await asyncio.to_thread(_store_or_503().put, f"{row.id}/v{row.version}.tar.gz", sk.pack_bundle(files), content_type="application/gzip")
    except BlobStoreError as e:
        await asyncio.to_thread(repo.delete_skill_row, row.id)
        raise HTTPException(status_code=502, detail=str(e))
    return await asyncio.to_thread(repo.set_skill_bundle, row.id, ref)


def _insert(repo, scope: Scope, *, skill_scope: SkillScope, slug: str, meta: sk.SkillMeta, files: dict[str, str], version: int, created_by,
            source: str = "db") -> Skill:
    try:
        return repo.create_skill(scope, skill_scope=skill_scope, slug=slug,
                                 frontmatter={"name": meta.name, "description": meta.description, "files": sorted(files),
                                              "default_enabled": meta.default_enabled, "digest": sk.bundle_digest(files)},
                                 bundle_ref=None, version=version, source=source, created_by=created_by)
    except VersionConflict as e:
        raise HTTPException(status_code=409, detail=str(e))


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
    families: dict[tuple[str, str, str], list[str]] = {}
    for r in rows:
        families.setdefault((r.scope.value, r.owner_ref or "", r.slug), []).append(str(r.id))
    return {"skills": [_view(r, families[(r.scope.value, r.owner_ref or "", r.slug)]) for r in rows], "workspace_ref": scope.workspace_ref}


@router.post("", status_code=201)
async def create_skill(body: SkillIn, user: CurrentUser = Depends(get_current_user),
                       _: None = Depends(require_workspaces_enabled)):
    scope = _scope(body.workspace_ref, user)
    if body.scope == SkillScope.CATALOG:
        raise HTTPException(status_code=403, detail="the catalog is seeded by the platform")
    await _require_member(scope.workspace_ref, user)
    meta, files = _validated(body.files)
    _store_or_503()
    repo = _record()
    # a user/workspace slug must not shadow a catalog skill (the finest scope wins at wake time)
    if await asyncio.to_thread(repo.latest_skill, SkillScope.CATALOG, None, body.slug) is not None:
        raise HTTPException(status_code=409, detail=f"'{body.slug}' is a catalog skill; pick another slug")
    latest = await asyncio.to_thread(repo.latest_skill, body.scope, _owner_ref(scope, body.scope), body.slug)
    if latest is not None and latest.deprecated_at is None and latest.bundle_ref:
        raise HTTPException(status_code=409, detail=f"{body.scope.value} skill '{body.slug}' exists (v{latest.version}); PUT a new version")
    if latest is not None and not latest.bundle_ref:  # a previous upload failed: clear the orphan and retry cleanly
        await asyncio.to_thread(repo.delete_skill_row, latest.id)
        latest = await asyncio.to_thread(repo.latest_skill, body.scope, _owner_ref(scope, body.scope), body.slug)
    version = (latest.version + 1) if latest else 1
    row = await asyncio.to_thread(_insert, repo, scope, skill_scope=body.scope, slug=body.slug, meta=meta, files=files, version=version, created_by=user.id)
    return _view(await _store_bundle(repo, row, files))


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
    if not await _can_modify(base, user):
        raise HTTPException(status_code=403, detail="only the skill's author or a workspace admin can publish a new version")
    meta, files = _validated(body.files)
    _store_or_503()
    latest = await asyncio.to_thread(repo.latest_skill, base.scope, base.owner_ref, base.slug)
    version = (latest.version if latest else base.version) + 1
    row = await asyncio.to_thread(_insert, repo, scope, skill_scope=base.scope, slug=base.slug, meta=meta, files=files, version=version, created_by=user.id)
    return _view(await _store_bundle(repo, row, files))


@router.post("/{skill_id}/deprecate")
async def deprecate(skill_id: UUID, body: DeprecateIn = Body(...), user: CurrentUser = Depends(get_current_user),
                    _: None = Depends(require_workspaces_enabled)):
    scope = _scope(body.workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    base = await asyncio.to_thread(repo.get_skill, scope, skill_id)
    if base is None or base.scope == SkillScope.CATALOG:
        raise HTTPException(status_code=404, detail="skill not found or read-only")
    if not await _can_modify(base, user):
        raise HTTPException(status_code=403, detail="only the skill's author or a workspace admin can deprecate it")
    row = await asyncio.to_thread(repo.deprecate_skill, scope, skill_id)
    return _view(row or base)
