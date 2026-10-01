"""FastAPI entrypoint for the catalyst-agent-pi Runtime — the Foundry Agent
Protocol server (spec fc2ee8af, D3).

Routes: ``/healthz``; ``POST /sessions``, ``GET /sessions/{id}``,
``POST /sessions/{id}/turns`` (SSE), ``POST /sessions/{id}/responses``,
``POST /sessions/{id}/fork``; and the unchanged ``/invoke``, ``/chat``, ``/runs``
served by the same Pi driver (``/invoke`` is headless: approvals auto-deny).

Boot (lifespan): render Pi config → probe ``pi --version`` → start the idle
reaper. Problems surface through ``/healthz`` as ``status: degraded``. No
credential value ever appears in a response or a log line.
"""

from __future__ import annotations

import asyncio
import dataclasses
import contextlib
import logging
import os
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Any, AsyncIterator, Mapping, Optional

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import __version__
from .history import HistoryError, find_session_file, write_session_file
from .materialize import MaterializeError, materialize, materialize_memory, parse_memory, parse_request, scan_skill_dirs, read_skill_dir, skill_digest
from .pi_config import write_mcp_json
from .settings import ConfigError
from .pi_config import PiConfigReport, write_pi_config
from .pi_rpc import PiProcessError, PiRpcError
from .pi_version import PiVersion, probe_pi_version
from .protocol import ProtocolEvent, to_sse
from .runs import RunLog
from .sessions import SessionBusy, SessionLimit, SessionManager, SessionNotFound
from .settings import AdapterSettings
from .turns import ApprovalNotFound, TurnRunner

logger = logging.getLogger("foundry_agent_adapter")

AGENT_NAME = "catalyst-agent-pi"
REAP_INTERVAL_S = 30.0
SSE_KEEPALIVE_S = float(os.getenv("FOUNDRY_SSE_KEEPALIVE_SECONDS", "15"))
MAX_CHAT_CHARS = 200_000


def _health_payload(settings: AdapterSettings, config: PiConfigReport, pi: PiVersion, sessions: SessionManager,
                    *, materialized: bool = False) -> dict[str, Any]:
    healthy = config.ok and pi.ok
    live = [s for s in sessions.list() if s.process is not None and s.process.alive]
    return {
        "status": "ok" if healthy else "degraded",
        "agent": AGENT_NAME,
        "adapter_version": __version__,
        "pi": asdict(pi),
        "config": {"ok": config.ok, "error": config.error, "files": [p.name for p in config.files], "agent_dir": str(settings.agent_dir)},
        "default_model": settings.default_model,
        "sessions": {"known": len(sessions.list()), "live_processes": len(live), "max_processes": settings.max_processes},
        "lake": settings.has_lake_key,
        "model": settings.has_model_key,
        "materialized": materialized,
    }


class SessionCreate(BaseModel):
    id: Optional[str] = Field(default=None, max_length=64, pattern=r"^[a-z0-9](?:[a-z0-9._-]{0,62}[a-z0-9])?$")
    agent: dict[str, Any] = Field(default_factory=dict)
    headless: bool = False
    # Control-plane record in Pi AgentMessage shape; written as the session
    # file when the PV has none (D4 rebuild). Ignored when a file exists.
    history: Optional[list[dict[str, Any]]] = Field(default=None, max_length=20_000)


class TurnIn(BaseModel):
    message: str = Field(..., min_length=1, max_length=200_000)


class ChatIn(BaseModel):
    messages: list[dict[str, Any]] = Field(..., min_length=1)


class InvokeIn(BaseModel):
    input: str = Field(..., min_length=1, max_length=200_000)
    # D12: the definition to realize for this one-shot run (prompt, model, tools, skills, mcp, policy)
    agent: dict[str, Any] = Field(default_factory=dict)


def _session_view(sessions: SessionManager, session_id: str, *, session_file: Optional[str] = None,
                  materialized: bool = False) -> dict[str, Any]:
    s = sessions.get(session_id)
    present = find_session_file(sessions.settings.session_dir, session_id) is not None
    return {
        "id": s.id, "created_at": s.created_at, "headless": s.headless, "parent_id": s.parent_id,
        "agent": s.agent, "turns": s.turns, "busy": s.busy,
        "process": "live" if (s.process is not None and s.process.alive) else "cold",
        "session_file": session_file or ("present" if present else "absent"),
        # D4/45224610: False until the control plane materialized agents + settings since this boot.
        "materialized": materialized,
    }


async def _session_messages(sessions: SessionManager, session_id: str) -> list[dict[str, Any]]:
    """Messages from the live process; a cold session reports none here (D4:
    browse reads the platform record, never wakes the pod)."""
    s = sessions.get(session_id)
    if s.process is None or not s.process.alive or s.busy:
        return []
    try:
        data = await s.process.command("get_messages")
    except (PiRpcError, PiProcessError) as e:
        logger.warning("get_messages for %s failed: %s", session_id, e)
        return []
    return list(data.get("messages") or [])


async def _collect_turn(runner: TurnRunner, session_id: str, message: str) -> tuple[str, dict[str, Any], str, Optional[str], list[str]]:
    """Drain one turn: (text, usage, status, error, denied tool names). A headless session denies
    every un-allow-listed call itself (D12); those denials are reported, not hidden."""
    text: list[str] = []
    usage = {"tokens_in": 0, "tokens_out": 0}
    status, error = "error", "turn produced no end event"
    denials: list[str] = []
    async for ev in runner.run(session_id, message):
        if ev.event == "text.delta":
            text.append(ev.data["delta"])
        elif ev.event == "approval.resolved" and ev.data.get("decision") == "deny":
            denials.append(str(ev.data.get("tool") or "?"))
        elif ev.event == "turn.end":
            usage = ev.data.get("usage") or usage
            status = ev.data.get("status", "error")
            error = ev.data.get("error")
    return "".join(text), usage, status, error, denials


def create_app(env: Mapping[str, str] | None = None) -> FastAPI:
    source = dict(os.environ if env is None else env)
    settings = AdapterSettings.from_env(source)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings
        app.state.pi_config = write_pi_config(settings)
        app.state.pi_version = await probe_pi_version(settings.pi_bin, minimum=settings.min_pi_version)
        if not app.state.pi_version.ok:
            logger.error("Pi version check failed: %s", app.state.pi_version.error)
        app.state.sessions = SessionManager(settings, env=source)
        app.state.runner = TurnRunner(app.state.sessions)
        app.state.runs = RunLog()
        app.state.materialized_at = None  # boot-scoped: the PV may be stale or empty until compute materializes
        reaper = asyncio.create_task(_reap_loop(app.state.sessions), name="pi-reaper")
        try:
            yield
        finally:
            reaper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reaper
            await app.state.sessions.close_all()

    app = FastAPI(title="Catalyst Agent (Pi) — Foundry Agent Adapter", version=__version__, lifespan=lifespan)

    @app.get("/healthz")
    async def healthz(request: Request) -> dict[str, Any]:
        st = request.app.state
        return _health_payload(st.settings, st.pi_config, st.pi_version, st.sessions,
                               materialized=st.materialized_at is not None)

    # ---- sessions ---------------------------------------------------------
    @app.post("/sessions", status_code=201)
    async def create_session(body: SessionCreate, request: Request, response: Response) -> dict[str, Any]:
        sessions = request.app.state.sessions
        existed = body.id is not None and body.id in {s.id for s in sessions.list()}
        try:
            s = await sessions.create(headless=body.headless, agent=body.agent, session_id=body.id)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        if existed:
            response.status_code = 200
        state: Optional[str] = None
        if body.history and find_session_file(sessions.settings.session_dir, s.id) is None:
            if s.process is not None and s.process.alive:
                raise HTTPException(status_code=409, detail="session process is live; cannot rebuild its file")
            try:
                path = write_session_file(sessions.settings.session_dir, s.id, sessions.settings.workspace_dir, body.history)
            except HistoryError as e:
                raise HTTPException(status_code=422, detail=str(e))
            except OSError as e:
                raise HTTPException(status_code=503, detail=f"cannot write session file: {e}")
            logger.info("rebuilt Pi session file for %s from control-plane history (%d messages) at %s", s.id, len(body.history), path.name)
            state = "rebuilt"
        return _session_view(sessions, s.id, session_file=state, materialized=request.app.state.materialized_at is not None)

    @app.get("/sessions/{session_id}")
    async def get_session(session_id: str, request: Request) -> dict[str, Any]:
        sessions = request.app.state.sessions
        try:
            view = _session_view(sessions, session_id, materialized=request.app.state.materialized_at is not None)
        except SessionNotFound:
            raise HTTPException(status_code=404, detail="session not found")
        return {**view, "messages": await _session_messages(sessions, session_id),
                "pending_approvals": [a.request_id for a in request.app.state.runner.pending_for(session_id)]}

    @app.post("/sessions/{session_id}/fork", status_code=201)
    async def fork_session(session_id: str, request: Request) -> dict[str, Any]:
        sessions = request.app.state.sessions
        try:
            child = await sessions.fork(session_id)
        except SessionNotFound:
            raise HTTPException(status_code=404, detail="session not found")
        return _session_view(sessions, child.id)

    @app.post("/sessions/{session_id}/turns")
    async def run_turn(session_id: str, body: TurnIn, request: Request) -> StreamingResponse:
        sessions, runner = request.app.state.sessions, request.app.state.runner
        try:
            sessions.get(session_id)
        except SessionNotFound:
            raise HTTPException(status_code=404, detail="session not found")
        gen = runner.run(session_id, body.message)
        # Pull the first event eagerly so acquire() errors map to status codes.
        try:
            first = await gen.__anext__()
        except SessionBusy:
            raise HTTPException(status_code=409, detail="a turn is already running on this session")
        except SessionLimit as e:
            raise HTTPException(status_code=429, detail=str(e))
        except (PiProcessError, PiRpcError) as e:
            raise HTTPException(status_code=503, detail=f"agent process unavailable: {e}")
        except SessionNotFound:
            raise HTTPException(status_code=404, detail="session not found")

        async def stream() -> AsyncIterator[str]:
            # Closing the generator on any exit (client gone, error) runs the
            # turn's finally: abort Pi, cancel dialogs, release the session.
            # An SSE comment keeps the connection alive while a turn is parked
            # on an approval (up to the TTL).
            try:
                yield to_sse(first)
                pending = asyncio.ensure_future(gen.__anext__())
                while True:
                    done, _ = await asyncio.wait({pending}, timeout=SSE_KEEPALIVE_S)
                    if not done:
                        yield ": keepalive\n\n"
                        continue
                    try:
                        ev = pending.result()
                    except StopAsyncIteration:
                        break
                    yield to_sse(ev)
                    pending = asyncio.ensure_future(gen.__anext__())
            finally:
                await gen.aclose()

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.post("/sessions/{session_id}/responses")
    async def respond(session_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        runner = request.app.state.runner
        try:
            return await runner.respond(session_id, body)
        except SessionNotFound:
            raise HTTPException(status_code=404, detail="session not found")
        except ApprovalNotFound:
            raise HTTPException(status_code=404, detail="approval not found or already resolved")
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        except (PiProcessError, PiRpcError) as e:
            raise HTTPException(status_code=409, detail=str(e))

    # ---- wake-time materializer (45224610) --------------------------------
    @app.post("/materialize")
    async def materialize_pv(body: dict[str, Any], request: Request) -> dict[str, Any]:
        """Write the effective agent set + settings to the PV (idempotent); names only in the reply."""
        st = request.app.state
        try:
            req = parse_request(body)
        except MaterializeError as e:
            raise HTTPException(status_code=422, detail=str(e))
        try:
            report = await asyncio.to_thread(materialize, st.settings.workspace_dir, req, source)
        except OSError as e:
            logger.error("materialize failed on the PV: %s", e)
            raise HTTPException(status_code=503, detail=f"cannot write the workspace volume: {e.strerror or e}")
        if req.mcp is not None:  # D7: third-party servers → agent-dir mcp.json (never the PV; header values are env refs)
            try:
                await asyncio.to_thread(write_mcp_json, st.settings, req.mcp)
            except (ConfigError, OSError) as e:
                logger.error("mcp.json not written: %s", e)
                raise HTTPException(status_code=503, detail=f"cannot write mcp.json: {e}")
            report = dataclasses.replace(report, mcp=tuple(sorted(req.mcp)))
            st.sessions.invalidate_overlays()
        st.materialized_at = report.materialized_at
        logger.info("materialized %d agent(s) (%d written, %d removed), settings %s, mcp %s",
                    len(req.agents), len(report.agents_written), len(report.agents_removed), report.settings,
                    "untouched" if req.mcp is None else len(req.mcp))
        return report.as_dict()

    @app.get("/skills/authored")
    async def skills_authored(request: Request) -> dict[str, Any]:
        """Every skill dir on the PV with its digest + managed flag (the control plane imports the rest)."""
        st = request.app.state
        return {"skills": await asyncio.to_thread(scan_skill_dirs, st.settings.workspace_dir)}

    @app.get("/skills/authored/{slug}")
    async def skill_authored(slug: str, request: Request) -> dict[str, Any]:
        st = request.app.state
        try:
            files = await asyncio.to_thread(read_skill_dir, st.settings.workspace_dir, slug)
        except MaterializeError as e:
            raise HTTPException(status_code=404, detail=str(e))
        return {"slug": slug, "digest": skill_digest(files), "files": files}

    @app.post("/memory")
    async def push_memory(body: dict[str, Any], request: Request) -> dict[str, Any]:
        """D11: rewrite /home/workspace/.pi/memory from the record (after a remember or a UI edit)."""
        st = request.app.state
        try:
            entries = parse_memory(body.get("memory") if isinstance(body, dict) else None)
        except MaterializeError as e:
            raise HTTPException(status_code=422, detail=str(e))
        if entries is None:
            raise HTTPException(status_code=422, detail="memory list is required")
        try:
            written, unchanged, removed = await asyncio.to_thread(materialize_memory, st.settings.workspace_dir, entries)
        except OSError as e:
            raise HTTPException(status_code=503, detail=f"cannot write the workspace volume: {e.strerror or e}")
        logger.info("memory materialized: %d written, %d unchanged, %d removed", len(written), len(unchanged), len(removed))
        return {"memory": {"written": written, "unchanged": unchanged, "removed": removed}}

    # ---- legacy protocol: /invoke, /chat, /runs -------------------------------
    async def _one_shot(request: Request, kind: str, message: str, agent: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """/invoke and /chat: a throwaway session, torn down afterwards. One-shot
        calls have no responder for approvals, so they run headless (D12:
        un-allow-listed tools are denied and logged, never approved)."""
        st = request.app.state
        run = st.runs.start(kind)
        session = None
        denials: list[str] = []
        try:
            session = await st.sessions.create(headless=True, agent=agent or None)
            text, usage, status, error, denials = await _collect_turn(st.runner, session.id, message)
        except SessionLimit as e:
            st.runs.finish(run.id, "failed", error=str(e))
            raise HTTPException(status_code=429, detail=str(e))
        except (PiProcessError, PiRpcError) as e:
            st.runs.finish(run.id, "failed", error=str(e))
            raise HTTPException(status_code=503, detail=f"agent process unavailable: {e}")
        except BaseException as e:
            st.runs.finish(run.id, "failed", error=f"{type(e).__name__}: {e}"[:500])
            raise
        finally:
            if session is not None:
                await st.sessions.destroy(session.id)
        if status != "completed":
            st.runs.finish(run.id, "failed", error=error, session_id=session.id, **usage)
            raise HTTPException(status_code=502, detail=f"agent turn {status}: {error}")
        st.runs.finish(run.id, "completed", session_id=session.id, **usage)
        if denials:
            logger.warning("headless %s run %s denied tool call(s): %s", kind, run.id, ", ".join(denials))
        return {"text": text, "run_id": run.id, "session_id": session.id, "denials": denials, **usage}

    @app.post("/invoke")
    async def invoke(body: InvokeIn, request: Request) -> dict[str, Any]:
        r = await _one_shot(request, "invoke", body.input, body.agent)
        return {"output": r["text"], "tokens_in": r["tokens_in"], "tokens_out": r["tokens_out"],
                "run_id": r["run_id"], "session_id": r["session_id"], "denials": r["denials"],
                "status": "completed_denied" if r["denials"] else "completed"}

    @app.post("/chat")
    async def chat(body: ChatIn, request: Request) -> dict[str, Any]:
        users = [i for i, m in enumerate(body.messages) if m.get("role") == "user" and str(m.get("content") or "").strip()]
        if not users:
            raise HTTPException(status_code=422, detail="chat requires at least one user message")
        last = users[-1]
        prior = body.messages[:last]
        transcript = "\n".join(f"{m.get('role')}: {m.get('content')}" for m in prior)
        if len(transcript) + len(str(body.messages[last]["content"])) > MAX_CHAT_CHARS:
            raise HTTPException(status_code=413, detail=f"chat transcript exceeds {MAX_CHAT_CHARS} characters")
        prompt = (f"Conversation so far:\n{transcript}\n\nuser: {body.messages[last]['content']}"
                  if transcript else str(body.messages[last]["content"]))
        r = await _one_shot(request, "chat", prompt)
        return {"message": {"role": "assistant", "content": r["text"]}, "tokens_in": r["tokens_in"],
                "tokens_out": r["tokens_out"], "run_id": r["run_id"], "session_id": r["session_id"]}

    @app.get("/runs")
    async def runs(request: Request, limit: int = 50) -> list[dict[str, Any]]:
        return [r.as_dict() for r in request.app.state.runs.list(limit)]

    @app.get("/runs/{run_id}")
    async def run_one(run_id: str, request: Request) -> dict[str, Any]:
        run = request.app.state.runs.get(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="run not found")
        return run.as_dict()

    return app


async def _reap_loop(sessions: SessionManager) -> None:
    while True:
        await asyncio.sleep(REAP_INTERVAL_S)
        try:
            await sessions.reap_idle()
        except Exception as e:  # never let the reaper die
            logger.exception("idle reap failed: %s", e)


app = create_app()
