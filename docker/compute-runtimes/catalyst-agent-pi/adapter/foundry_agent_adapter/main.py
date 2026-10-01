"""FastAPI entrypoint for the catalyst-agent-pi Runtime.

Boot order (lifespan): read settings → render Pi config → probe ``pi --version``.
Problems are surfaced through ``GET /healthz`` as ``status: degraded`` with the
reason, so the platform can see *why* a pod is unhealthy instead of a crash
loop hiding it. No credential value ever appears in a response or a log line.
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Any, AsyncIterator, Mapping

from fastapi import FastAPI, Request

from . import __version__
from .pi_config import PiConfigReport, write_pi_config
from .pi_version import PiVersion, probe_pi_version
from .settings import AdapterSettings

logger = logging.getLogger("foundry_agent_adapter")

AGENT_NAME = "catalyst-agent-pi"


def _health_payload(settings: AdapterSettings, config: PiConfigReport, pi: PiVersion) -> dict[str, Any]:
    healthy = config.ok and pi.ok
    return {
        "status": "ok" if healthy else "degraded",
        "agent": AGENT_NAME,
        "adapter_version": __version__,
        "pi": asdict(pi),
        "config": {
            "ok": config.ok,
            "error": config.error,
            "files": [p.name for p in config.files],
            "agent_dir": str(settings.agent_dir),
        },
        "default_model": settings.default_model,
        "lake": settings.has_lake_key,
        "model": settings.has_model_key,
    }


def create_app(env: Mapping[str, str] | None = None) -> FastAPI:
    """Build the app. ``env`` defaults to the process environment (tests inject one)."""
    source = dict(os.environ if env is None else env)
    settings = AdapterSettings.from_env(source)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings
        app.state.pi_config = write_pi_config(settings)
        app.state.pi_version = await probe_pi_version(settings.pi_bin, minimum=settings.min_pi_version)
        if not app.state.pi_version.ok:
            logger.error("Pi version check failed: %s", app.state.pi_version.error)
        yield

    app = FastAPI(title="Catalyst Agent (Pi) — Foundry Agent Adapter", version=__version__, lifespan=lifespan)

    @app.get("/healthz")
    async def healthz(request: Request) -> dict[str, Any]:
        state = request.app.state
        return _health_payload(state.settings, state.pi_config, state.pi_version)

    return app


app = create_app()
