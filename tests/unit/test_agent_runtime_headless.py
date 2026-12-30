"""Headless Agent Runtime — Phase 1 (spec 0caa3c5e).

Covers the additive batch-agent path: resolve_config discriminates a batch
agent by the presence of a prompt, the spawn env carries the reserved contract,
the agent-tier key has tighter limits, the reserved-env registry lists the new
names, the k8s termination-message parser maps outcomes, and per-runtime /
per-reaction usage rolls up correctly.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from core.compute.config import get_compute_settings
from core.compute.k8s_client import K8sClient
from core.compute.provisioner import (
    _AGENT_PROMPT_PATH,
    ResolvedWorkspaceConfig,
    WorkspaceProvisioner,
)
from core.compute.reserved_env import is_reserved, system_tier_names
from models.compute import (
    ComputeRuntimeSourceType,
    ComputeRuntimeStatus,
    Runtime,
    RuntimeType,
    WorkspaceCreate,
)
from services.compute import agent_usage
from services.models.keys import KEY_TYPES, limits_for


# --------------------------------------------------------------------------- #
# resolve_config: batch discriminator + spawn env
# --------------------------------------------------------------------------- #

def _runtime(supported, slug="headless-agent"):
    now = datetime.now(timezone.utc)
    return Runtime(
        id=uuid4(), slug=slug, name="headless agent", description=None,
        image="registry/workspace-headless-agent:latest", app_port=4096,
        supported_types=supported, source_type=ComputeRuntimeSourceType.BUILTIN,
        source_image=None, status=ComputeRuntimeStatus.READY, owner_id=None,
        created_at=now, updated_at=now,
    )


class _FakeRepo:
    def __init__(self, runtime):
        self._runtime = runtime

    def get_runtime(self, _id):
        return self._runtime

    def get_workspace_by_slug(self, _slug):
        return None


def _provisioner(supported=(RuntimeType.DEVELOPMENT, RuntimeType.AGENT)):
    return WorkspaceProvisioner(
        repository=_FakeRepo(_runtime(list(supported))),
        k8s=object(), settings=get_compute_settings(),
    )


def _resolve(p, **kw):
    base = dict(
        name="test", description=None, template_id=None, runtime_id=uuid4(),
        runtime_type="agent", package_id=None, cpus=None, memory_mb=None,
        storage_gb=None, requested_slug="ws-test",
    )
    base.update(kw)
    return p.resolve_config(**base)


def test_prompt_makes_it_a_batch_agent():
    cfg = _resolve(_provisioner(), agent_prompt="count the home runs")
    assert cfg.is_batch_agent is True
    assert cfg.agent_prompt == "count the home runs"
    # No prompt → the v1.4 persistent-protocol agent, not a batch run.
    assert _resolve(_provisioner()).is_batch_agent is False


def test_timeout_defaults_and_clamps():
    settings = get_compute_settings()
    # Default when unset.
    cfg = _resolve(_provisioner(), agent_prompt="x")
    assert cfg.agent_timeout_seconds == settings.agent_default_timeout_seconds
    # Honored when set.
    cfg2 = _resolve(_provisioner(), agent_prompt="x", agent_timeout_seconds=120)
    assert cfg2.agent_timeout_seconds == 120
    # Clamped to the ceiling.
    cfg3 = _resolve(_provisioner(), agent_prompt="x",
                    agent_timeout_seconds=settings.agent_max_timeout_seconds + 10_000)
    assert cfg3.agent_timeout_seconds == settings.agent_max_timeout_seconds


def test_passthrough_ids_and_hibernate_flag():
    cfg = _resolve(_provisioner(), agent_prompt="x", reaction_id="rx-1",
                   correlation_id="cx-9", hibernate_on_completion=True)
    assert cfg.reaction_id == "rx-1"
    assert cfg.correlation_id == "cx-9"
    assert cfg.hibernate_on_completion is True
    # protocol_port is only for the persistent-protocol agent, not a batch run.
    assert cfg.protocol_port is None


def test_spawn_env_carries_the_contract():
    p = _provisioner()
    cfg = _resolve(p, agent_prompt="do it", agent_timeout_seconds=300,
                   reaction_id="rx", correlation_id="cx")
    env = p._agent_spawn_env(cfg)
    assert env["CATALYST_AGENT_PROMPT_FILE"] == _AGENT_PROMPT_PATH
    assert env["CATALYST_AGENT_TIMEOUT"] == "300s"
    assert env["CATALYST_REACTION_ID"] == "rx"
    assert env["CATALYST_CORRELATION_ID"] == "cx"


def test_spawn_env_only_for_batch_agents():
    # A build_pod_spec for a non-batch agent must NOT inject the spawn contract.
    p = _provisioner()
    cfg = _resolve(p)  # agent, no prompt
    spec = p._build_pod_spec(cfg, slug="ws-test", token="t")
    assert "CATALYST_AGENT_PROMPT_FILE" not in spec.env_vars
    # A batch agent does.
    cfg2 = _resolve(p, agent_prompt="go")
    spec2 = p._build_pod_spec(cfg2, slug="ws-test", token="t")
    assert spec2.env_vars["CATALYST_AGENT_PROMPT_FILE"] == _AGENT_PROMPT_PATH


# --------------------------------------------------------------------------- #
# Reserved env + agent-tier key
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("name", [
    "CATALYST_AGENT_PROMPT", "CATALYST_AGENT_PROMPT_FILE", "CATALYST_AGENT_TIMEOUT",
    "CATALYST_REACTION_ID", "CATALYST_CORRELATION_ID",
])
def test_spawn_vars_are_reserved_and_surfaced(name):
    assert is_reserved(name) is True          # admin cannot shadow (prefix rule)
    assert name in system_tier_names()        # visible in the effective view


def test_agent_key_tier_is_tighter_than_instance():
    assert "agent" in KEY_TYPES
    agent_tpm, agent_rpm = limits_for("agent")
    inst_tpm, inst_rpm = limits_for("instance")
    assert agent_tpm < inst_tpm and agent_rpm < inst_rpm


# --------------------------------------------------------------------------- #
# k8s termination-message parsing → terminal outcome
# --------------------------------------------------------------------------- #

def test_parse_termination_completed():
    st, code, body = K8sClient._parse_agent_termination(
        "state=completed\nexit_code=0\n---\nBarry Bonds hit 762")
    assert (st, code, body) == ("completed", 0, "Barry Bonds hit 762")


def test_parse_termination_timeout():
    st, code, body = K8sClient._parse_agent_termination(
        "state=timeout\nexit_code=124\n---\n(partial)")
    assert st == "timeout" and code == 124 and body == "(partial)"


def test_parse_termination_empty():
    assert K8sClient._parse_agent_termination(None) == (None, None, "")


# --------------------------------------------------------------------------- #
# WorkspaceCreate contract
# --------------------------------------------------------------------------- #

def test_workspace_create_accepts_agent_spawn_fields():
    wc = WorkspaceCreate(
        name="agent-run", type=RuntimeType.AGENT, agent_prompt="go",
        agent_timeout_seconds=600, reaction_id="rx", correlation_id="cx")
    assert wc.agent_prompt == "go"
    assert wc.agent_timeout_seconds == 600


# --------------------------------------------------------------------------- #
# Usage attribution (per-runtime minutes + per-reaction rollup)
# --------------------------------------------------------------------------- #

class _WS:
    def __init__(self, slug, reaction_id, started, finished):
        self.id = uuid4()
        self.slug = slug
        self.agent_reaction_id = reaction_id
        self.agent_correlation_id = "cx"
        self.agent_state = "completed"
        self.agent_exit_code = 0
        self.agent_started_at = started
        self.agent_finished_at = finished


def test_runtime_minutes_from_lifecycle():
    start = datetime(2026, 7, 22, 12, 0, 0, tzinfo=timezone.utc)
    ws = _WS("agent-a", "rx-1", start, start + timedelta(minutes=3))
    u = agent_usage.runtime_usage(ws, tokens_by_slug={"agent-a": {
        "requests": 2, "prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}})
    assert u["runtime_minutes"] == 3.0
    assert u["tokens"]["total_tokens"] == 150
    assert u["reaction_id"] == "rx-1"


def test_reaction_rollup_aggregates(monkeypatch):
    start = datetime(2026, 7, 22, 12, 0, 0, tzinfo=timezone.utc)
    wss = [
        _WS("agent-a", "rx-1", start, start + timedelta(minutes=2)),
        _WS("agent-b", "rx-1", start, start + timedelta(minutes=5)),
    ]
    monkeypatch.setattr(agent_usage, "token_usage_by_workspace", lambda: {
        "agent-a": {"requests": 1, "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        "agent-b": {"requests": 3, "prompt_tokens": 40, "completion_tokens": 20, "total_tokens": 60},
    })
    roll = agent_usage.reaction_usage("rx-1", wss)
    assert roll["runtime_count"] == 2
    assert roll["total_runtime_minutes"] == 7.0
    assert roll["total_tokens"]["total_tokens"] == 75
    assert roll["total_tokens"]["requests"] == 4
