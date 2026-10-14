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
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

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


def render_mcp_json(settings: AdapterSettings, extra: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """``mcp.json``: the platform MCP server, always attached (D7), plus the user's
    connected third-party servers the control plane materialized (secret-free:
    their headers are ``${CATALYST_MCP_TOKEN_*}`` references resolved from env)."""
    settings.require_mcp()
    template = _load_template(settings, MCP_TEMPLATE)
    servers = template.get("mcpServers", {})
    platform = {
        **servers.get(PLATFORM_MCP_SERVER, {}),
        "url": settings.mcp_url,
        "headers": {"X-API-Key": LAKE_KEY_HEADER_REF},
        "exposure": "direct",
    }
    others = {name: dict(spec) for name, spec in (extra or {}).items() if name != PLATFORM_MCP_SERVER}
    return {**template, "mcpServers": {**servers, **others, PLATFORM_MCP_SERVER: platform}}


def write_mcp_json(settings: AdapterSettings, extra: Mapping[str, Mapping[str, Any]] | None = None) -> Path:
    """Rewrite ``mcp.json`` with the materialized third-party servers (atomic; raises ConfigError/OSError)."""
    settings.agent_dir.mkdir(parents=True, exist_ok=True)
    return _write_atomic(settings.agent_dir / "mcp.json", json.dumps(render_mcp_json(settings, extra), indent=2) + "\n")


SESSION_OVERLAY_SUBDIR = "session-agent-dirs"
TOKEN_ENV_PREFIX = "CATALYST_MCP_TOKEN_"
_TOKEN_REF_RE = re.compile(r"\$\{(CATALYST_MCP_TOKEN_[A-Z0-9_]+)\}")


def referenced_token_envs(agent_dir: Path) -> set[str]:
    """The ``CATALYST_MCP_TOKEN_*`` variables the given agent dir's mcp.json references (D7: a session's Pi
    process receives only those — tokens of servers filtered out of its overlay never reach its shell)."""
    try:
        return set(_TOKEN_REF_RE.findall((agent_dir / "mcp.json").read_text(encoding="utf-8")))
    except OSError:
        return set()
_OVERLAY_SKIP = {"mcp.json", "policy", "prompts", SESSION_OVERLAY_SUBDIR}


def session_agent_dir(settings: AdapterSettings, session_id: str, keep: Iterable[str]) -> Path:
    """A per-session Pi agent dir exposing only the named third-party servers (plus the
    platform one): every other entry of the shared agent dir is symlinked, ``mcp.json`` is
    filtered. Lets an agent definition's ``mcp_servers[]`` pin a subset per session."""
    shared = settings.agent_dir
    overlay = shared / SESSION_OVERLAY_SUBDIR / session_id
    overlay.mkdir(parents=True, exist_ok=True)
    for entry in shared.iterdir():
        if entry.name in _OVERLAY_SKIP:
            continue
        link = overlay / entry.name
        if link.is_symlink() or link.exists():
            continue
        os.symlink(entry, link)
    try:
        current = json.loads((shared / "mcp.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        current = {"mcpServers": {}}
    wanted = set(keep) | {PLATFORM_MCP_SERVER}
    servers = {n: spec for n, spec in (current.get("mcpServers") or {}).items() if n in wanted}
    _write_atomic(overlay / "mcp.json", json.dumps({**current, "mcpServers": servers}, indent=2) + "\n")
    return overlay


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
