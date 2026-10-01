"""Image-level guarantees for the catalyst-agent-pi Runtime (spec fc2ee8af, e6cf22fd).

These tests pin the build contract that the in-cluster Kaniko path depends on:
every context COPY is a single existing file (so the seed inliner can rewrite
it), Pi is pinned at or above the required version, nothing secret or URL-like
is baked into the image config, and the Container row is registered as an
agent-only builtin in both the migration and the fresh-install schema.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from core.compute.dockerfile_seed import DEFAULT_RUNTIMES_DIR, inline_copy_instructions

IMAGE_DIR = DEFAULT_RUNTIMES_DIR / "catalyst-agent-pi"
REPO = Path(__file__).resolve().parents[2]
MIGRATION = REPO / "docker/supabase/migrations/catalyst_agent_pi_container.sql"
SCHEMA = REPO / "docker/supabase/init/18-compute-schema.sql"
MIN_PI = (0, 99, 1)


@pytest.fixture(scope="module")
def dockerfile() -> str:
    return (IMAGE_DIR / "Dockerfile").read_text()


def test_pi_is_pinned_at_or_above_minimum(dockerfile):
    m = re.search(r"ARG PI_VERSION=(\d+)\.(\d+)\.(\d+)", dockerfile)
    assert m, "Dockerfile must pin Pi via ARG PI_VERSION=x.y.z"
    assert tuple(int(x) for x in m.groups()) >= MIN_PI
    assert "--ignore-scripts" in dockerfile
    assert '@earendil-works/pi-coding-agent@${PI_VERSION}' in dockerfile


def test_node_version_gate_present(dockerfile):
    assert "setup_22.x" in dockerfile
    assert "22.19" in dockerfile, "build must fail on node < 22.19"


def test_no_secret_or_url_baked_in_env(dockerfile):
    env_lines = re.findall(r"^ENV\s+(.*(?:\\\n.*)*)", dockerfile, flags=re.M)
    joined = "\n".join(env_lines)
    assert not re.search(r"https?://", joined), "no URL may be baked into ENV"
    for name, value in re.findall(r"([A-Z_]+)=(\S+)", joined):
        assert not re.search(r"key|secret|token|password", value, re.I), (name, value)
    assert "OPENAI_API_KEY" not in dockerfile and "CATALYST_API_KEY" not in dockerfile.split("# ")[0]


def test_every_context_copy_is_a_single_existing_file(dockerfile):
    """Kaniko builds have no context: only single-file COPYs can be inlined."""
    copies = [l for l in dockerfile.splitlines() if l.startswith("COPY ")]
    assert copies, "expected COPY lines for the adapter + templates"
    for line in copies:
        parts = line.split()
        assert len(parts) == 3, f"multi-source / flagged COPY cannot be inlined: {line}"
        assert (IMAGE_DIR / parts[1]).is_file(), f"COPY source missing: {parts[1]}"


def test_seeded_dockerfile_has_no_remaining_copy(dockerfile):
    seeded = inline_copy_instructions(dockerfile, IMAGE_DIR)
    assert not re.search(r"^COPY ", seeded, flags=re.M)
    assert re.search(r"base64 -d( \| gzip -dc)? > /entrypoint.sh", seeded)
    assert "| gzip -dc > /opt/foundry-agent-adapter/foundry_agent_adapter/turns.py" in seeded
    assert len(seeded.encode()) < 128 * 1024, "seeded Dockerfile must fit the admin API cap"


def test_templates_are_strict_json():
    for name in ("models.template.json", "mcp.template.json"):
        doc = json.loads((IMAGE_DIR / "pi-config" / name).read_text())
        assert doc
    models = json.loads((IMAGE_DIR / "pi-config/models.template.json").read_text())
    ids = [m["id"] for m in models["providers"]["catalyst"]["models"]]
    assert ids == ["catalyst/code", "catalyst/fast", "catalyst/reasoning"]
    for provider in models["providers"].values():
        assert "baseUrl" not in provider and "apiKey" not in provider, "endpoints are rendered at boot"


def test_entrypoint_runs_unprivileged_without_ssh_or_ttyd():
    ep = (IMAGE_DIR / "entrypoint.sh").read_text()
    assert "gosu workspace" in ep
    code = "\n".join(l for l in ep.splitlines() if not l.lstrip().startswith("#"))
    assert not re.search(r"sshd|ttyd", code), "agent pods expose no shell/terminal surface"
    assert "CATALYST_EDITOR_PORT" in ep


def test_container_registered_as_agent_only_builtin():
    for path in (MIGRATION, SCHEMA):
        sql = path.read_text()
        m = re.search(r"\('catalyst-agent-pi',.*?ARRAY\['agent'\]::runtime_type\[\]", sql, flags=re.S)
        assert m, f"{path.name}: catalyst-agent-pi row must declare supported_types = {{agent}}"
        assert "workspace-catalyst-agent-pi:latest" in m.group(0)
        assert "8099" in m.group(0)
        assert "'builtin'" in m.group(0)
