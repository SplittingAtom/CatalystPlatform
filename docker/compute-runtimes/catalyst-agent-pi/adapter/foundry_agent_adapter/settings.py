"""Adapter settings, read once from the process environment.

Secrets (gateway key, lake key) are deliberately NOT copied onto the settings
object: Pi interpolates ``$OPENAI_API_KEY`` / ``${CATALYST_API_KEY}`` itself at
request time, so the adapter only needs to know whether they are present.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

DEFAULT_MODEL = "catalyst/code"
MIN_PI_VERSION = "0.99.1"
DEFAULT_PI_BIN = "pi"
DEFAULT_AGENT_DIR = "/opt/pi/agent"
DEFAULT_TEMPLATE_DIR = "/opt/pi/template"
DEFAULT_WORKSPACE_DIR = "/home/workspace"
DEFAULT_SESSION_SUBDIR = ".pi/sessions"
DEFAULT_EXTENSION_SUBPATH = "extensions/catalyst-approval.ts"
DEFAULT_EXTENSION_SUBPATHS = ("extensions/catalyst-approval.ts", "extensions/catalyst-artifacts.ts", "extensions/catalyst-memory.ts")
DEFAULT_MAX_PROCESSES = 8
DEFAULT_SESSION_IDLE_SECONDS = 600
DEFAULT_APPROVAL_TIMEOUT_MS = 3_600_000
DEFAULT_TURN_TIMEOUT_SECONDS = 1800
DEFAULT_SPAWN_TIMEOUT_SECONDS = 30


def _extension_paths(env: Mapping[str, str], template_dir: Path) -> tuple[Path, ...]:
    """FOUNDRY_PI_EXTENSIONS (comma-separated) wins; FOUNDRY_PI_EXTENSION keeps the
    single-file form; otherwise every shipped extension loads."""
    listed = [p.strip() for p in _clean(env.get("FOUNDRY_PI_EXTENSIONS")).split(",") if p.strip()]
    if listed:
        return tuple(Path(p) for p in listed)
    single = _clean(env.get("FOUNDRY_PI_EXTENSION"))
    if single:
        return (Path(single),)
    return tuple(template_dir / sub for sub in DEFAULT_EXTENSION_SUBPATHS)


class ConfigError(ValueError):
    """A required configuration value is missing or blank."""


def _clean(value: str | None) -> str:
    return (value or "").strip()


def _int(value: str | None, default: int) -> int:
    raw = _clean(value)
    if not raw:
        return default
    try:
        parsed = int(raw)
    except ValueError as e:
        raise ConfigError(f"expected an integer, got {raw!r}") from e
    if parsed <= 0:
        raise ConfigError(f"expected a positive integer, got {parsed}")
    return parsed


@dataclass(frozen=True)
class AdapterSettings:
    openai_base_url: str
    anthropic_base_url: str
    mcp_url: str
    lake_url: str
    has_model_key: bool
    has_anthropic_key: bool
    has_lake_key: bool
    default_model: str
    min_pi_version: str
    pi_bin: str
    agent_dir: Path
    template_dir: Path
    workspace_dir: Path
    session_dir: Path
    extension_path: Path
    extension_paths: tuple[Path, ...]
    max_processes: int
    session_idle_seconds: int
    approval_timeout_ms: int
    turn_timeout_seconds: int
    spawn_timeout_seconds: int

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "AdapterSettings":
        workspace_dir = Path(_clean(env.get("FOUNDRY_WORKSPACE_DIR")) or DEFAULT_WORKSPACE_DIR)
        session_dir = Path(
            _clean(env.get("PI_CODING_AGENT_SESSION_DIR"))
            or str(workspace_dir / DEFAULT_SESSION_SUBDIR)
        )
        template_dir = Path(_clean(env.get("FOUNDRY_PI_TEMPLATE_DIR")) or DEFAULT_TEMPLATE_DIR)
        extension_paths = _extension_paths(env, template_dir)
        return cls(
            openai_base_url=_clean(env.get("OPENAI_BASE_URL")).rstrip("/"),
            anthropic_base_url=_clean(env.get("ANTHROPIC_BASE_URL")).rstrip("/"),
            mcp_url=_clean(env.get("CATALYST_MCP_URL")),
            lake_url=_clean(env.get("CATALYST_API_URL")).rstrip("/"),
            has_model_key=bool(_clean(env.get("OPENAI_API_KEY"))),
            has_anthropic_key=bool(_clean(env.get("ANTHROPIC_AUTH_TOKEN"))),
            has_lake_key=bool(_clean(env.get("CATALYST_API_KEY"))),
            default_model=_clean(env.get("FOUNDRY_AGENT_MODEL")) or DEFAULT_MODEL,
            min_pi_version=_clean(env.get("FOUNDRY_PI_MIN_VERSION")) or MIN_PI_VERSION,
            pi_bin=_clean(env.get("FOUNDRY_PI_BIN")) or DEFAULT_PI_BIN,
            agent_dir=Path(_clean(env.get("PI_CODING_AGENT_DIR")) or DEFAULT_AGENT_DIR),
            template_dir=template_dir,
            workspace_dir=workspace_dir,
            session_dir=session_dir,
            extension_path=extension_paths[0],
            extension_paths=extension_paths,
            max_processes=_int(env.get("FOUNDRY_PI_MAX_PROCESSES"), DEFAULT_MAX_PROCESSES),
            session_idle_seconds=_int(env.get("FOUNDRY_PI_SESSION_IDLE_SECONDS"), DEFAULT_SESSION_IDLE_SECONDS),
            approval_timeout_ms=_int(env.get("FOUNDRY_APPROVAL_TIMEOUT_MS"), DEFAULT_APPROVAL_TIMEOUT_MS),
            turn_timeout_seconds=_int(env.get("FOUNDRY_TURN_TIMEOUT_SECONDS"), DEFAULT_TURN_TIMEOUT_SECONDS),
            spawn_timeout_seconds=_int(env.get("FOUNDRY_PI_SPAWN_TIMEOUT_SECONDS"), DEFAULT_SPAWN_TIMEOUT_SECONDS),
        )

    def require_model_endpoints(self) -> None:
        missing = [
            name
            for name, value in (
                ("OPENAI_BASE_URL", self.openai_base_url),
                ("ANTHROPIC_BASE_URL", self.anthropic_base_url),
            )
            if not value
        ]
        if missing:
            raise ConfigError(f"missing model gateway endpoint(s): {', '.join(missing)}")

    def require_mcp(self) -> None:
        if not self.mcp_url:
            raise ConfigError("missing platform MCP endpoint: CATALYST_MCP_URL")
