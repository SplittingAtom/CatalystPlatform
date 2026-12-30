"""Reaction dispatcher (spec 0caa3c5e P2) — the core wire, closes roadmap #9.

Consumer-group workers join a group **per armed Reaction per matched stream**
(group name ``reaction:{id}``), reusing the shipped CAT-59 machinery
(XREADGROUP / XACK / XAUTOCLAIM — exactly-once within a group, auto-retry on
failure). On a matching event: evaluate guardrails, render the event into the
prompt, and spawn a headless Agent Runtime (Phase 1). Ack after a successful
spawn; leave the entry pending (→ autoclaim retry) on failure.

Because each Reaction has its OWN group, every Reaction independently sees every
event on its streams; because all compute replicas share a Reaction's group
(distinct consumer names), N replicas spawn ONE agent per event, not N.

Runs as an asyncio background task inside the compute service (all replicas),
mirroring the reconciler. Also runnable standalone via ``python -m
core.reactions.dispatcher`` for promotion to its own Deployment later.
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
from typing import Optional
from uuid import UUID, uuid4

from core.compute.agent_freeze import agents_frozen
from core.reactions import guardrails
from core.reactions.matcher import matches
from core.reactions.renderer import render
from models.events import EventEnvelope
from models.reactions import Reaction, ReactionStatus

logger = logging.getLogger(__name__)

POLL_INTERVAL_S = float(os.getenv("REACTION_DISPATCH_INTERVAL_SECONDS", "1.0"))
BATCH = int(os.getenv("REACTION_DISPATCH_BATCH", "32"))
AUTOCLAIM_MIN_IDLE_MS = int(os.getenv("REACTION_AUTOCLAIM_IDLE_MS", "30000"))
AUTOCLAIM_EVERY_CYCLES = 15

# Leader election: only ONE compute replica runs the poll loop per tick, so the
# 1s dispatcher cadence doesn't contend (× replicas) for the shared app_db pool
# + threadpool with the request handlers (list_runtimes/list_workspaces) on the
# same pods. Mirrors the reconciler's advisory-lock pattern; a DISTINCT key keeps
# the two leaders independent. Consumer groups already make dispatch exactly-once
# regardless of which replica polls — this only removes the redundant ×N polling.
_DISPATCH_LOCK_KEY = int(os.getenv("REACTION_DISPATCH_ADVISORY_LOCK_KEY", "728042"))


def _try_become_leader(conn_str: str):
    """Try the dispatcher advisory lock on a dedicated connection. Returns the
    open connection (holding the lock) if acquired, else None. The caller closes
    it after the tick, which releases the lock (leadership may rotate per tick —
    harmless: at most one replica polls at any instant)."""
    import psycopg2
    conn = None
    try:
        conn = psycopg2.connect(conn_str)
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (_DISPATCH_LOCK_KEY,))
            got = bool(cur.fetchone()[0])
        if got:
            return conn
        conn.close()
        return None
    except Exception:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        return None


def _group_name(reaction_id) -> str:
    return f"reaction:{reaction_id}"


class ReactionDispatcher:
    def __init__(self, *, reaction_repo, compute_repo, provisioner, hub,
                 consumer_name: Optional[str] = None):
        self._reactions = reaction_repo
        self._compute = compute_repo
        self._provisioner = provisioner
        self._hub = hub
        self._consumer = consumer_name or f"{socket.gethostname()}-{os.getpid()}"
        self._stop = asyncio.Event()
        self._cycles = 0
        # owner id -> (monotonic time, ReaderScope or None); see _owner_may_see.
        self._owner_scopes: dict = {}

    async def _owner_may_see(self, reaction: Reaction, stream: str, fields: dict) -> bool:
        """Whether the Reaction's owner may receive this entry (CAT-396).

        Entries of the Foundry streams belong to one Workspace. A Reaction
        puts event content into its owner's agent, so it gets only what the
        owner could read: checked against the owner's current account and
        Workspaces, reused for 30 seconds. Any failure means no.
        """
        from core.event_scope import (
            SCOPE_CACHE_SECONDS, ReaderScope, entry_visible, is_workspace_scoped,
        )
        if not is_workspace_scoped(stream):
            return True
        owner_id = str(reaction.owner_id)
        now = asyncio.get_running_loop().time()
        cached = self._owner_scopes.get(owner_id)
        if cached is None or now - cached[0] >= SCOPE_CACHE_SECONDS:
            scope = None
            try:
                from config.settings import get_app_db_uri
                from core.auth_repository import AuthRepository
                from services.compute.workspace_membership import member_workspace_refs
                owner = await asyncio.to_thread(
                    AuthRepository(get_app_db_uri()).get_user, reaction.owner_id)
                if owner is not None and owner.is_active:
                    if owner.is_super_admin:
                        scope = ReaderScope(user_id=owner_id, all_workspaces=True)
                    else:
                        scope = ReaderScope(user_id=owner_id,
                                            workspaces=await member_workspace_refs(owner))
            except Exception as e:
                logger.warning("reaction owner scope lookup failed: %s", type(e).__name__)
            cached = (now, scope)
            self._owner_scopes[owner_id] = cached
        return entry_visible(stream, fields, cached[1])

    def stop(self) -> None:
        self._stop.set()

    async def run_forever(self) -> None:
        logger.info("Reaction dispatcher started (consumer=%s)", self._consumer)
        while not self._stop.is_set():
            lock_conn = None
            try:
                # Leader election: only the lock-holding replica polls this tick.
                lock_conn = await asyncio.to_thread(
                    _try_become_leader, self._reactions._connection_string)  # noqa: SLF001
                if lock_conn is not None:
                    await self._cycle()
                else:
                    logger.debug("reaction dispatch: not leader this tick, skipping")
            except Exception as e:  # never die
                logger.warning("reaction dispatch cycle error: %s", e)
            finally:
                if lock_conn is not None:
                    try:
                        await asyncio.to_thread(lock_conn.close)
                    except Exception:
                        pass
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=POLL_INTERVAL_S)
            except asyncio.TimeoutError:
                pass
        logger.info("Reaction dispatcher stopped")

    async def _cycle(self) -> None:
        if agents_frozen():
            return
        self._cycles += 1
        reactions = await asyncio.to_thread(self._reactions.list_armed)
        for r in reactions:
            for stream in r.match.streams:
                await self._drain_stream(r, stream)

    async def _drain_stream(self, reaction: Reaction, stream: str) -> None:
        group = _group_name(reaction.id)
        # Idempotent; start at "$" so arming consumes only NEW events.
        await asyncio.to_thread(self._hub.create_consumer_group, stream, group, "$")

        # Recover entries stranded by a crashed replica (at-least-once).
        if self._cycles % AUTOCLAIM_EVERY_CYCLES == 0:
            try:
                claimed = await asyncio.to_thread(
                    self._hub.autoclaim, stream, group, self._consumer,
                    AUTOCLAIM_MIN_IDLE_MS, BATCH)
                for entry_id, fields in (claimed or []):
                    await self._process(reaction, stream, group, entry_id, fields)
            except Exception as e:
                logger.debug("autoclaim %s/%s: %s", stream, group, e)

        entries = await asyncio.to_thread(
            self._hub.subscribe, stream, group, self._consumer, BATCH, None)
        for entry_id, fields in entries:
            await self._process(reaction, stream, group, entry_id, fields)

    async def _process(self, reaction: Reaction, stream: str, group: str,
                       entry_id: str, fields: dict) -> None:
        if not await self._owner_may_see(reaction, stream, fields):
            await asyncio.to_thread(self._hub.ack, stream, group, entry_id)
            return

        # Poison-message safety: an unparseable entry is acked, never retried.
        try:
            env = EventEnvelope.from_stream_dict(fields)
        except Exception:
            await asyncio.to_thread(self._hub.ack, stream, group, entry_id)
            return

        # Ignore deprecated dual-emit shadows and our own reaction/agent noise
        # so a Reaction never accidentally reacts to its own bookkeeping.
        if getattr(env.metadata, "deprecated", False):
            await asyncio.to_thread(self._hub.ack, stream, group, entry_id)
            return

        if not matches(env, reaction.match):
            await asyncio.to_thread(self._hub.ack, stream, group, entry_id)
            return

        decision = await asyncio.to_thread(
            guardrails.evaluate, reaction, env, self._hub, self._compute)

        if decision.trip:
            await asyncio.to_thread(
                self._reactions.set_status, reaction.id, ReactionStatus.TRIPPED,
                disarmed_reason=decision.detail)
            self._emit_reaction("tripped", reaction, env, {"reason": "budget", "detail": decision.detail})
            await asyncio.to_thread(self._hub.ack, stream, group, entry_id)
            logger.info("reaction %s TRIPPED (dead-man): %s", reaction.id, decision.detail)
            return

        if not decision.allow:
            self._emit_reaction("skipped", reaction, env,
                                {"reason": decision.reason, "detail": decision.detail})
            await asyncio.to_thread(self._hub.ack, stream, group, entry_id)
            return

        try:
            ws = await self._spawn(reaction, env)
            await asyncio.to_thread(self._reactions.record_spawn, reaction.id)
            self._emit_reaction("spawned", reaction, env, {
                "runtime_id": str(ws.id), "runtime_slug": ws.slug,
                "event_type": env.event_type, "subject": env.subject.identifier})
            await asyncio.to_thread(self._hub.ack, stream, group, entry_id)
            logger.info("reaction %s spawned agent %s for %s (%s)",
                        reaction.id, ws.slug, env.event_type, env.subject.identifier)
        except Exception as e:
            # Release the dedupe reservation so a retry can re-attempt; leave the
            # entry PENDING (no ack) → autoclaim retries it.
            if decision.dedupe_key:
                await asyncio.to_thread(self._hub.dedupe_release, decision.dedupe_key)
            logger.warning("reaction %s spawn FAILED for %s: %s",
                           reaction.id, env.event_type, e)

    async def _spawn(self, reaction: Reaction, env: EventEnvelope):
        prompt, _missing = render(reaction.dispatch.prompt_template, env)
        rt = reaction.dispatch.runtime
        if getattr(rt, "agent_definition_id", None) is not None:
            return await self._invoke_definition(reaction, env, prompt)
        container = await asyncio.to_thread(self._compute.get_runtime_by_slug, rt.container_slug)
        if container is None:
            raise RuntimeError(f"Container '{rt.container_slug}' not found")
        name = f"rx-{reaction.name[:24]}-{uuid4().hex[:6]}"
        cfg = self._provisioner.resolve_config(
            name=name, description=f"Spawned by Reaction {reaction.name}",
            template_id=None, runtime_id=container.id, runtime_type="agent",
            package_id=None, cpus=None, memory_mb=None, storage_gb=None,
            requested_slug=None,
            agent_prompt=prompt,
            agent_timeout_seconds=rt.timeout_seconds,
            reaction_id=str(reaction.id),
            correlation_id=env.correlation_id,
        )
        ws = await self._provisioner.create_workspace(cfg=cfg, owner_id=reaction.owner_id)
        # Lifecycle spawned event (mirrors the API create path).
        try:
            from core.event_publishers import publish_runtime_event
            publish_runtime_event(
                "spawned", ws.slug, str(ws.id), runtime=ws, runtime_type="agent",
                user_id=str(reaction.owner_id),
                data={"runtime_id": str(ws.runtime_id),
                      "reaction_id": str(reaction.id),
                      "correlation_id": env.correlation_id,
                      "timeout_seconds": rt.timeout_seconds})
        except Exception:
            pass
        return ws

    async def _invoke_definition(self, reaction: Reaction, env: EventEnvelope, prompt: str):
        """Catalyst Agents D12: the Reaction's template is a published agent definition. The rendered
        prompt is the headless /invoke input; the run executes under the Workspace service account on
        the Workspace's shared headless Pi pod (auto mode). Returns the pod row (for record_spawn/events)."""
        from services.compute.agent_headless import invoke_definition_headless
        rt = reaction.dispatch.runtime
        # the run is attributed to the Reaction's owner, whose Workspace membership the helper
        # re-checks on every dispatch (a removed member's Reaction stops working)
        actor = await asyncio.to_thread(_owner_principal, reaction.owner_id)
        result = await invoke_definition_headless(definition_id=rt.agent_definition_id, workspace_ref=rt.workspace_ref,
                                                  input_text=prompt, user=actor, correlation_id=env.correlation_id, source="reaction")
        ws = await asyncio.to_thread(self._compute.get_workspace, UUID(result["runtime_id"]))
        if ws is None:
            raise RuntimeError("headless pod vanished after the run")
        logger.info("reaction %s ran definition %s headlessly: run %s %s (denials=%d)", reaction.id, rt.agent_definition_id,
                    result["run_id"], result["status"], len(result.get("denials") or []))
        return ws

    def _emit_reaction(self, verb: str, reaction: Reaction, env: EventEnvelope,
                       data: dict) -> None:
        try:
            from core.event_publishers import publish_reaction_event
            publish_reaction_event(
                verb, str(reaction.id), reaction.name,
                correlation_id=env.correlation_id,
                user_id=str(reaction.owner_id), data=data)
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# Wiring: in-process daemon (compute startup) + standalone entrypoint
# --------------------------------------------------------------------------- #

_task: Optional[asyncio.Task] = None
_dispatcher: Optional[ReactionDispatcher] = None


def _build_dispatcher():
    from api.routes.workspaces import get_provisioner, get_repository
    from config.settings import get_app_db_uri
    from core.event_hub import get_event_hub
    from core.reactions.repository import ReactionRepository

    hub = get_event_hub()
    if hub is None:
        logger.info("Reaction dispatcher: Event Hub disabled — not starting")
        return None
    uri = get_app_db_uri()
    if not uri:
        logger.warning("Reaction dispatcher: app DB not configured — not starting")
        return None
    return ReactionDispatcher(
        reaction_repo=ReactionRepository(uri),
        compute_repo=get_repository(),
        provisioner=get_provisioner(),
        hub=hub,
    )


def start_reaction_dispatcher() -> None:
    """Spawn the dispatcher as an asyncio background task (compute startup).
    No-op if disabled by env or already running."""
    global _task, _dispatcher
    if os.getenv("REACTION_DISPATCH_ENABLED", "true").lower() != "true":
        logger.info("Reaction dispatcher disabled (REACTION_DISPATCH_ENABLED=false)")
        return
    if _task is not None and not _task.done():
        return
    _dispatcher = _build_dispatcher()
    if _dispatcher is None:
        return
    _task = asyncio.get_event_loop().create_task(_dispatcher.run_forever())


async def _main() -> None:  # standalone mode
    d = _build_dispatcher()
    if d is None:
        return
    await d.run_forever()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(_main())


def _owner_principal(owner_id: UUID):
    """The Reaction owner's real identity (email drives the Forgejo membership check)."""
    from types import SimpleNamespace
    from config.settings import get_app_db_uri
    from core.auth_repository import AuthRepository
    user = AuthRepository(get_app_db_uri()).get_user(owner_id)
    if user is None:
        raise RuntimeError(f"reaction owner {owner_id} no longer exists")
    return SimpleNamespace(id=user.id, email=user.email, is_super_admin=bool(getattr(user, "is_super_admin", False)))
