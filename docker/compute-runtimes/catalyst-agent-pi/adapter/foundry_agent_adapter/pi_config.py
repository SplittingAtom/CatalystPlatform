"""Render Pi's agent-directory configuration from the injected environment.

Templates ship in the image (``FOUNDRY_PI_TEMPLATE_DIR``); the rendered files
land in ``PI_CODING_AGENT_DIR`` at boot. Only endpoint URLs are substituted —
credentials are written as ``$VAR`` references that Pi resolves at request time,
so no plaintext secret ever reaches disk. Writes are atomic (tmp + rename) and
idempotent; failures are returned in the report, never swallowed.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .settings import AdapterSettings, ConfigError

logger = logging.getLogger(__name__)

OPENAI_PROVIDER = "catalyst"
ANTHROPIC_PROVIDER = "catalyst-anthropic"
PLATFORM_MCP_SERVER = "catalyst"
MODELS_TEMPLATE = "models.template.json"
MCP_TEMPLATE = "mcp.template.json"
AGENTS_TEMPLATE = "AGENTS.md"
OPENAI_KEY_REF = "$OPENAI_API_KEY"
ANTHROPIC_KEY_REF = "$ANTHROPIC_AUTH_TOKEN"
LAKE_KEY_HEADER_REF = "${CATALYST_API_KEY}"


@dataclass(frozen=True)
class PiConfigReport:
    ok: bool
    files: tuple[Path, ...] = ()
    error: str | None = None


def _load_template(settings: AdapterSettings, name: str) -> dict[str, Any]:
    path = settings.template_dir / name
    if not path.is_file():
        raise ConfigError(f"Pi config template not found: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ConfigError(f"Pi config template {path} unreadable: {e}") from e


def render_models_json(settings: AdapterSettings) -> dict[str, Any]:
    """``models.json``: the catalyst/* aliases over the injected gateway URLs."""
    settings.require_model_endpoints()
    template = _load_template(settings, MODELS_TEMPLATE)
    providers = template.get("providers", {})
    endpoint = {
        OPENAI_PROVIDER: (settings.openai_base_url, OPENAI_KEY_REF),
        ANTHROPIC_PROVIDER: (settings.anthropic_base_url, ANTHROPIC_KEY_REF),
    }
    rendered = {
        name: {**spec, "baseUrl": endpoint[name][0], "apiKey": endpoint[name][1]}
        if name in endpoint
        else dict(spec)
        for name, spec in providers.items()
    }
    return {**template, "providers": rendered}


def render_mcp_json(settings: AdapterSettings) -> dict[str, Any]:
    """``mcp.json``: the platform MCP server, always attached (D7)."""
    settings.require_mcp()
    template = _load_template(settings, MCP_TEMPLATE)
    servers = template.get("mcpServers", {})
    platform = {
        **servers.get(PLATFORM_MCP_SERVER, {}),
        "url": settings.mcp_url,
        "headers": {"X-API-Key": LAKE_KEY_HEADER_REF},
        "exposure": "direct",
    }
    return {**template, "mcpServers": {**servers, PLATFORM_MCP_SERVER: platform}}


def render_settings_json(settings: AdapterSettings) -> dict[str, Any]:
    """``settings.json``: default model + non-interactive project trust.

    RPC mode cannot show Pi's trust prompt. The control plane materializes
    skills and memory under ``<workspace>/.pi`` (D6/D11), which are
    trust-gated project resources, so trust is granted here.
    """
    return {
        "defaultProvider": OPENAI_PROVIDER,
        "defaultModel": settings.default_model,
        "defaultProjectTrust": "always",
        "sessionDir": str(settings.session_dir),
    }


def _write_atomic(path: Path, content: str) -> Path:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)
    return path


def write_pi_config(settings: AdapterSettings) -> PiConfigReport:
    """Render and write every Pi config file. Returns a report; never raises."""
    try:
        documents = {
            "models.json": json.dumps(render_models_json(settings), indent=2) + "\n",
            "mcp.json": json.dumps(render_mcp_json(settings), indent=2) + "\n",
            "settings.json": json.dumps(render_settings_json(settings), indent=2) + "\n",
            AGENTS_TEMPLATE: _read_text_template(settings, AGENTS_TEMPLATE),
        }
        settings.agent_dir.mkdir(parents=True, exist_ok=True)
        settings.session_dir.mkdir(parents=True, exist_ok=True)
        written = tuple(
            _write_atomic(settings.agent_dir / name, body) for name, body in documents.items()
        )
    except ConfigError as e:
        logger.error("Pi config not rendered: %s", e)
        return PiConfigReport(ok=False, error=str(e))
    except OSError as e:
        logger.error("Pi config not written under %s: %s", settings.agent_dir, e)
        return PiConfigReport(ok=False, error=f"cannot write Pi config: {e}")
    logger.info("Pi config written: %s", ", ".join(p.name for p in written))
    return PiConfigReport(ok=True, files=written)


def _read_text_template(settings: AdapterSettings, name: str) -> str:
    path = settings.template_dir / name
    if not path.is_file():
        raise ConfigError(f"Pi config template not found: {path}")
    try:
        return path.read_text(encoding="utf-8")
    except OSError as e:
        raise ConfigError(f"Pi config template {path} unreadable: {e}") from e
