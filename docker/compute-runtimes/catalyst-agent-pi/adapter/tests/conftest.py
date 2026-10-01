"""Test fixtures for the foundry-agent-adapter package.

The adapter is shipped inside the catalyst-agent-pi image (not on the
platform's import path), so tests add the package directory themselves.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ADAPTER_DIR = Path(__file__).resolve().parents[1]
IMAGE_DIR = ADAPTER_DIR.parent
if str(ADAPTER_DIR) not in sys.path:
    sys.path.insert(0, str(ADAPTER_DIR))


@pytest.fixture
def template_dir() -> Path:
    """The real pi-config templates baked into the image."""
    return IMAGE_DIR / "pi-config"


@pytest.fixture
def base_env(tmp_path: Path, template_dir: Path) -> dict[str, str]:
    """A complete, valid environment as compute injects it at spin-up."""
    return {
        "OPENAI_BASE_URL": "http://catalyst-models.catalyst.svc.cluster.local/v1",
        "OPENAI_API_KEY": "sk-instance-key",
        "ANTHROPIC_BASE_URL": "http://catalyst-models.catalyst.svc.cluster.local",
        "ANTHROPIC_AUTH_TOKEN": "sk-instance-key",
        "CATALYST_MCP_URL": "http://api.catalyst.svc.cluster.local:8000/mcp",
        "CATALYST_API_KEY": "pk_live_lake_key",
        "CATALYST_API_URL": "http://api.catalyst.svc.cluster.local:8000",
        "PI_CODING_AGENT_DIR": str(tmp_path / "agent"),
        "PI_CODING_AGENT_SESSION_DIR": str(tmp_path / "sessions"),
        "FOUNDRY_PI_TEMPLATE_DIR": str(template_dir),
        "FOUNDRY_WORKSPACE_DIR": str(tmp_path / "workspace"),
        "FOUNDRY_PI_BIN": "pi",
    }
