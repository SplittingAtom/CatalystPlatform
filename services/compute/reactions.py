"""Reaction CRUD + arm/disarm + dry-run API (spec 0caa3c5e P2/P3).

Mounted in the compute service (same process as the dispatcher). Definitions
are schema-validated by Pydantic at the boundary (invalid match/dispatch/
guardrails → 422). Arming flips status to ``armed`` and the background
dispatcher picks it up within a cycle; disarming stops it. Reactions are
durable so an armed Reaction survives a dispatcher restart (AC).
"""

from __future__ import annotations

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool

from api.middleware.auth import get_current_user
from api.routes.workspaces import get_repository, require_workspaces_enabled
from config.settings import get_app_db_uri
from core.compute.agent_freeze import refuse_new_agent_work
from core.reactions.matcher import matches
from core.reactions.renderer import render
from models.auth import CurrentUser
from models.events import EventEnvelope
from models.reactions import Reaction, ReactionCreate, ReactionStatus, ReactionUpdate

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/reactions", tags=["reactions"])

_repo = None


def get_reaction_repo():
    global _repo
    if _repo is None:
        from core.reactions.repository import ReactionRepository
        uri = get_app_db_uri()
        if not uri:
            raise HTTPException(status_code=500, detail="Application database not configured")
        _repo = ReactionRepository(uri)
    return _repo


def _owns_or_super(user: CurrentUser, reaction: Reaction) -> bool:
    return getattr(user, "is_super_admin", False) or reaction.owner_id == user.id


async def _destroy_reaction_groups(reaction: Reaction) -> None:
    """Destroy the dispatcher consumer groups for a reaction's streams so
    disarm/delete don't leak orphan `reaction:{id}` groups (WS 417b46c6)."""
    try:
        from core.event_hub import get_event_hub
        hub = get_event_hub()
        if hub is None:
            return
        group = f"reaction:{reaction.id}"
        for stream in reaction.match.streams:
            await run_in_threadpool(hub.destroy_consumer_group, stream, group)
    except Exception as e:
        logger.warning("destroy groups for reaction %s failed: %s", reaction.id, e)


async def _load_owned(reaction_id: UUID, user: CurrentUser) -> Reaction:
    r = await run_in_threadpool(get_reaction_repo().get, reaction_id)
    if r is None:
        raise HTTPException(status_code=404, detail="reaction not found")
    if not _owns_or_super(user, r):
        raise HTTPException(status_code=403, detail="not your reaction")
    return r


async def _require_definition_target_membership(dispatch, user: CurrentUser) -> None:
    """Catalyst Agents D12: a Reaction that targets a published agent definition runs under that
    Workspace's service account, so its owner must be a member of that Workspace (checked here at
    create/update and again by the dispatcher on every run)."""
    rt = getattr(dispatch, "runtime", None)
    if rt is None or getattr(rt, "agent_definition_id", None) is None:
        return
    from services.compute.agent_definitions_routes import _require_member
    await _require_member(rt.workspace_ref, user)


@router.post("", response_model=Reaction, status_code=201, dependencies=[Depends(refuse_new_agent_work)])
async def create_reaction(body: ReactionCreate,
                          user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    await _require_definition_target_membership(body.dispatch, user)
    return await run_in_threadpool(get_reaction_repo().create, body, user.id)


@router.get("", response_model=list[Reaction])
async def list_reactions(all: bool = False,
                         status: Optional[ReactionStatus] = None,
                         user: CurrentUser = Depends(get_current_user),
                         _: None = Depends(require_workspaces_enabled)):
    owner = None if (all and getattr(user, "is_super_admin", False)) else user.id
    return await run_in_threadpool(get_reaction_repo().list, owner, status)


@router.get("/{reaction_id}", response_model=Reaction)
async def get_reaction(reaction_id: UUID,
                       user: CurrentUser = Depends(get_current_user),
                       _: None = Depends(require_workspaces_enabled)):
    return await _load_owned(reaction_id, user)


@router.patch("/{reaction_id}", response_model=Reaction)
async def update_reaction(reaction_id: UUID, body: ReactionUpdate,
                          user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    await _load_owned(reaction_id, user)
    if body.dispatch is not None:
        await _require_definition_target_membership(body.dispatch, user)
    return await run_in_threadpool(get_reaction_repo().update, reaction_id, body)


@router.post("/{reaction_id}/arm", response_model=Reaction, dependencies=[Depends(refuse_new_agent_work)])
async def arm_reaction(reaction_id: UUID,
                       user: CurrentUser = Depends(get_current_user),
                       _: None = Depends(require_workspaces_enabled)):
    """Arm a Reaction — the dispatcher begins consuming its streams."""
    await _load_owned(reaction_id, user)
    r = await run_in_threadpool(
        get_reaction_repo().set_status, reaction_id, ReactionStatus.ARMED, disarmed_reason=None)
    try:
        from core.event_publishers import publish_reaction_event
        publish_reaction_event("armed", str(reaction_id), r.name, user_id=str(user.id))
    except Exception:
        pass
    return r


@router.post("/{reaction_id}/disarm", response_model=Reaction)
async def disarm_reaction(reaction_id: UUID,
                          user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    r0 = await _load_owned(reaction_id, user)
    r = await run_in_threadpool(
        get_reaction_repo().set_status, reaction_id, ReactionStatus.DISARMED,
        disarmed_reason="disarmed by user")
    await _destroy_reaction_groups(r0)
    try:
        from core.event_publishers import publish_reaction_event
        publish_reaction_event("disarmed", str(reaction_id), r.name, user_id=str(user.id))
    except Exception:
        pass
    return r


@router.delete("/{reaction_id}", status_code=204)
async def delete_reaction(reaction_id: UUID,
                          user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    r0 = await _load_owned(reaction_id, user)
    await _destroy_reaction_groups(r0)
    await run_in_threadpool(get_reaction_repo().delete, reaction_id)


@router.get("/{reaction_id}/usage")
async def reaction_usage_rollup(reaction_id: UUID,
                                user: CurrentUser = Depends(get_current_user),
                                _: None = Depends(require_workspaces_enabled)):
    """Per-Reaction usage: runtime-minutes + gateway tokens across every agent
    it spawned (feeds the P3 fleet/budget panel)."""
    await _load_owned(reaction_id, user)
    from services.compute.agent_usage import reaction_usage
    runtimes = await run_in_threadpool(get_repository().usage_by_reaction, str(reaction_id))
    return await run_in_threadpool(reaction_usage, str(reaction_id), runtimes)


@router.post("/{reaction_id}/dry-run")
async def dry_run_reaction(reaction_id: UUID,
                           per_stream: int = Query(500, ge=1, le=5000),
                           user: CurrentUser = Depends(get_current_user),
                           _: None = Depends(require_workspaces_enabled)):
    """Replay a Reaction over recent HISTORICAL events (from the retained event
    streams) and report which it WOULD have matched + the rendered prompt — with
    NO agents spawned (spec P3 dry-run drawer). ac: matches + rendered prompt,
    spawns nothing."""
    r = await _load_owned(reaction_id, user)
    return await run_in_threadpool(_dry_run, r, per_stream, await _reader_scope(user))


async def _reader_scope(user: CurrentUser):
    """The caller's Workspaces, for the Foundry streams (CAT-396). A failed
    membership lookup is an empty answer here: a dry run consumes nothing."""
    from core.event_scope import ReaderScope
    from services.compute.workspace_membership import member_workspace_refs
    if getattr(user, "is_super_admin", False):
        return ReaderScope(user_id=str(user.id), all_workspaces=True)
    return ReaderScope(user_id=str(user.id), workspaces=await member_workspace_refs(user))


def _dry_run(r: Reaction, per_stream: int, scope=None) -> dict:
    from core.event_hub import get_event_hub
    from core.event_scope import entry_visible
    hub = get_event_hub()
    matched: list[dict] = []
    scanned = 0
    if hub is not None:
        for stream in r.match.streams:
            for _entry_id, fields in hub.read_recent(stream, count=per_stream):
                if not entry_visible(stream, fields, scope):
                    continue
                scanned += 1
                try:
                    env = EventEnvelope.from_stream_dict(fields)
                except Exception:
                    continue
                if getattr(env.metadata, "deprecated", False):
                    continue
                if not matches(env, r.match):
                    continue
                prompt, missing = render(r.dispatch.prompt_template, env)
                matched.append({
                    "stream": stream,
                    "event_type": env.event_type,
                    "timestamp": env.timestamp,
                    "correlation_id": env.correlation_id,
                    "subject": env.subject.identifier,
                    "actor": {"type": getattr(env.actor.type, "value", env.actor.type),
                              "name": env.actor.name},
                    "rendered_prompt": prompt,
                    "missing_fields": missing,
                })
    return {
        "reaction_id": str(r.id),
        "reaction_name": r.name,
        "scanned": scanned,
        "would_spawn": len(matched),
        "note": "Dry-run over retained stream history — no agents were spawned.",
        "matches": matched,
    }
