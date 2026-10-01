"""Sessions and their Pi processes (spec fc2ee8af, D1/D4).

Pi RPC mode has exactly one active session per process, so the adapter runs
one ``pi --mode rpc`` subprocess per *active* session inside the per-user pod:
spawned lazily on the first turn (``--session-id``), resumed from the PV
session file after an idle reap (``--session``), forked with ``--fork``.
A session runs at most one turn at a time; the pool is bounded.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from dataclasses import dataclass, field, replace
from typing import Any, Optional

from .pi_rpc import PiProcess, PiProcessError
from .settings import AdapterSettings

logger = logging.getLogger(__name__)

PI_SECRET_ENV = ("OPENAI_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CATALYST_API_KEY")


class SessionNotFound(KeyError):
    pass


class SessionBusy(RuntimeError):
    pass


class SessionLimit(RuntimeError):
    pass


@dataclass(frozen=True)
class Session:
    id: str
    created_at: float
    headless: bool = False
    parent_id: Optional[str] = None
    agent: dict[str, Any] = field(default_factory=dict)
    process: Optional[PiProcess] = None
    busy: bool = False
    last_used: float = 0.0
    turns: int = 0
    spawned: bool = False


class SessionManager:
    def __init__(self, settings: AdapterSettings, *, env: Optional[dict[str, str]] = None) -> None:
        self._settings = settings
        self._base_env = dict(os.environ if env is None else env)
        self._sessions: dict[str, Session] = {}
        self._lock = asyncio.Lock()

    # ---- bookkeeping ------------------------------------------------------
    def get(self, session_id: str) -> Session:
        try:
            return self._sessions[session_id]
        except KeyError:
            raise SessionNotFound(session_id) from None

    def list(self) -> list[Session]:
        return sorted(self._sessions.values(), key=lambda s: s.created_at)

    def _put(self, session: Session) -> Session:
        self._sessions[session.id] = session
        return session

    async def create(self, *, headless: bool = False, agent: Optional[dict[str, Any]] = None,
                     parent_id: Optional[str] = None) -> Session:
        async with self._lock:
            session = Session(id=uuid.uuid4().hex, created_at=time.time(), headless=headless,
                              parent_id=parent_id, agent=dict(agent or {}))
            return self._put(session)

    async def fork(self, parent_id: str) -> Session:
        parent = self.get(parent_id)
        return await self.create(headless=parent.headless, agent=parent.agent, parent_id=parent.id)

    # ---- process pool -----------------------------------------------------
    def _spawn_args(self, session: Session) -> list[str]:
        # ``--session-id`` opens the exact id or creates it, so the same args
        # serve a fresh session and a resume from the PV after an idle reap.
        args = ["--mode", "rpc", "--session-dir", str(self._settings.session_dir),
                "--extension", str(self._settings.extension_path), "--session-id", session.id]
        if session.parent_id and not session.spawned:
            args = [*args, "--fork", session.parent_id]
        return args

    def _spawn_env(self, session: Session) -> dict[str, str]:
        return {
            **self._base_env,
            "PI_CODING_AGENT_DIR": str(self._settings.agent_dir),
            "PI_CODING_AGENT_SESSION_DIR": str(self._settings.session_dir),
            "FOUNDRY_APPROVAL_MODE": "deny-all" if session.headless else "ask",
            "FOUNDRY_APPROVAL_TIMEOUT_MS": str(self._settings.approval_timeout_ms),
            "FOUNDRY_SESSION_ID": session.id,
        }

    def _live_count(self) -> int:
        return sum(1 for s in self._sessions.values() if s.process is not None and s.process.alive)

    async def acquire(self, session_id: str) -> PiProcess:
        """Reserve the session for one turn and return a live process."""
        async with self._lock:
            session = self.get(session_id)
            if session.busy:
                raise SessionBusy(session_id)
            process = session.process
            if process is not None and not process.alive:
                await process.close()
                process = None
            if process is None:
                if self._live_count() >= self._settings.max_processes:
                    raise SessionLimit(f"agent pod is at its {self._settings.max_processes}-session limit")
                process = PiProcess(self._settings.pi_bin, self._spawn_args(session),
                                    cwd=self._settings.workspace_dir, env=self._spawn_env(session))
                self._settings.workspace_dir.mkdir(parents=True, exist_ok=True)
                self._settings.session_dir.mkdir(parents=True, exist_ok=True)
                await process.start()
                try:
                    await process.command("get_state", timeout_s=self._settings.spawn_timeout_seconds)
                except PiProcessError:
                    await process.close()
                    raise
                logger.info("pi process started for session %s (%s)", session.id, " ".join(process.args))
            self._put(replace(session, process=process, busy=True, last_used=time.time(), spawned=True))
            return process

    def release(self, session_id: str, *, turn_completed: bool = False) -> None:
        session = self.get(session_id)
        self._put(replace(session, busy=False, last_used=time.time(),
                          turns=session.turns + (1 if turn_completed else 0)))

    async def reap_idle(self, *, idle_seconds: Optional[int] = None) -> list[str]:
        """Close processes idle longer than the window; the PV keeps the session file."""
        window = self._settings.session_idle_seconds if idle_seconds is None else idle_seconds
        now = time.time()
        reaped: list[str] = []
        async with self._lock:
            for session in list(self._sessions.values()):
                if session.process is None or session.busy:
                    continue
                if now - session.last_used < window:
                    continue
                await session.process.close()
                self._put(replace(session, process=None))
                reaped.append(session.id)
                logger.info("reaped idle pi process for session %s", session.id)
        return reaped

    async def close_all(self) -> None:
        for session in list(self._sessions.values()):
            if session.process is not None:
                await session.process.close()
                self._put(replace(session, process=None, busy=False))
