"""Agent Runtime type for Catalyst Agents (spec fc2ee8af, ticket 751b402f).

Covers: run-aware idle (never hibernate mid-run), the wake helper and its
``agent.runtime.woke`` event, the ``agent.runtime.*`` publisher, deterministic
per-(principal, workspace) pod naming + lookup, the Project-scope rule for
persistent agents, and ``workspace_ref`` threading through ``resolve_config``.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from core.compute import agent_idle, agent_pods, agent_wake
from core.compute.provisioner import WorkspaceProvisioner
from models.compute import (
    ComputeRuntimeSourceType, ComputeRuntimeStatus, Runtime, RuntimeType,
    WorkspaceCreate, WorkspaceStatus,
)

NOW = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# agent_idle
# --------------------------------------------------------------------------- #

@dataclass
class _IdleRepo:
    active: int = 0
    last_finished: datetime | None = None
    calls: list = field(default_factory=list)

    def count_active_agent_runs(self, ws_id):
        self.calls.append(("active", ws_id)); return self.active

    def last_agent_run_finished_at(self, ws_id):
        self.calls.append(("finished", ws_id)); return self.last_finished


def _ws(**kw):
    base = dict(id=uuid4(), slug="agent1", type=RuntimeType.AGENT, always_on=False,
                idle_timeout_minutes=30, ready_at=NOW - timedelta(hours=2),
                last_started_at=NOW - timedelta(hours=2), status=WorkspaceStatus.READY)
    return SimpleNamespace(**{**base, **kw})


def test_idle_window_defaults_to_30_minutes_and_honours_override():
    assert agent_idle.agent_idle_seconds(_ws()) == 30 * 60
    assert agent_idle.agent_idle_seconds(_ws(idle_timeout_minutes=5)) == 300


def test_always_on_never_idles():
    assert agent_idle.agent_idle_seconds(_ws(always_on=True)) == 0
    assert agent_idle.agent_is_idle(_IdleRepo(), _ws(always_on=True), 0, now=NOW) is False


def test_active_run_blocks_hibernate_even_when_cpu_would_be_idle():
    repo = _IdleRepo(active=1)
    assert agent_idle.agent_is_idle(repo, _ws(), 1800, now=NOW) is False


def test_recent_run_resets_the_idle_clock():
    repo = _IdleRepo(last_finished=NOW - timedelta(minutes=10))
    assert agent_idle.agent_is_idle(repo, _ws(), 1800, now=NOW) is False


def test_idle_when_no_runs_and_window_elapsed():
    repo = _IdleRepo(last_finished=NOW - timedelta(minutes=45))
    assert agent_idle.agent_is_idle(repo, _ws(), 1800, now=NOW) is True


def test_not_idle_before_window_since_ready():
    assert agent_idle.agent_is_idle(_IdleRepo(), _ws(ready_at=NOW - timedelta(minutes=5)), 1800, now=NOW) is False


def test_naive_timestamps_are_treated_as_utc():
    ws = _ws(ready_at=(NOW - timedelta(hours=1)).replace(tzinfo=None), last_started_at=None)
    assert agent_idle.agent_is_idle(_IdleRepo(), ws, 1800, now=NOW) is True


def test_no_baseline_is_never_idle():
    assert agent_idle.agent_is_idle(_IdleRepo(), _ws(ready_at=None, last_started_at=None), 1800, now=NOW) is False


def test_repo_failure_fails_safe_not_idle():
    class Boom(_IdleRepo):
        def count_active_agent_runs(self, ws_id):
            raise RuntimeError("db down")
    assert agent_idle.agent_is_idle(Boom(), _ws(), 1800, now=NOW) is False


# --------------------------------------------------------------------------- #
# publisher
# --------------------------------------------------------------------------- #

def test_publish_agent_runtime_event_shape(monkeypatch):
    from core import event_publishers as ep
    sent = []
    monkeypatch.setattr(ep, "_safe_publish", lambda stream, env: sent.append((stream, env)))
    ws_id = uuid4()
    ep.publish_agent_runtime_event("woke", "agent1", ws_id, data={"wake_ms": 1200, "reason": "turn"})
    assert len(sent) == 1
    stream, env = sent[0]
    assert stream == "events:compute"
    assert env.event_type == "agent.runtime.woke"
    assert env.subject.identifier == "agent1"
    assert env.data["workspace_id"] == str(ws_id)
    assert env.data["runtime_type"] == "agent"
    assert env.data["wake_ms"] == 1200


def test_publish_agent_runtime_event_rejects_unknown_verb():
    from core import event_publishers as ep
    with pytest.raises(ValueError):
        ep.publish_agent_runtime_event("exploded", "agent1", uuid4())


# --------------------------------------------------------------------------- #
# agent_wake
# --------------------------------------------------------------------------- #

class _WakeRepo:
    def __init__(self, statuses):
        self._statuses = list(statuses)
        self.ws = _ws(status=self._statuses[0])

    def get_workspace(self, _id):
        status = self._statuses.pop(0) if len(self._statuses) > 1 else self._statuses[0]
        self.ws = _ws(id=self.ws.id, status=status)
        return self.ws


class _Prov:
    def __init__(self, fail=False):
        self.started = []; self.fail = fail

    async def start_workspace(self, ws_id, owner_id):
        self.started.append((ws_id, owner_id))
        if self.fail:
            raise RuntimeError("k8s unavailable")


async def test_wake_returns_immediately_when_ready():
    repo = _WakeRepo([WorkspaceStatus.READY]); prov = _Prov(); events = []
    res = await agent_wake.wake_agent(repo, prov, repo.ws, uuid4(), timeout_s=1, poll_s=0.01,
                                      publish=lambda *a, **k: events.append((a, k)))
    assert res.woke is False and res.workspace.status == WorkspaceStatus.READY
    assert prov.started == [] and events == []


async def test_wake_starts_stopped_pod_polls_and_emits_woke():
    repo = _WakeRepo([WorkspaceStatus.STOPPED, WorkspaceStatus.STARTING, WorkspaceStatus.READY])
    prov = _Prov(); events = []; waking = []
    owner = uuid4()
    res = await agent_wake.wake_agent(
        repo, prov, repo.ws, owner, timeout_s=2, poll_s=0.01, reason="turn",
        on_waking=lambda: waking.append(1),
        publish=lambda verb, slug, ws_id, **kw: events.append((verb, slug, kw)))
    assert prov.started == [(repo.ws.id, owner)]
    assert waking == [1]
    assert res.woke is True and res.workspace.status == WorkspaceStatus.READY
    assert res.wake_ms >= 0
    assert events and events[0][0] == "woke" and events[0][2]["data"]["reason"] == "turn"


async def test_wake_timeout_raises_wake_error_no_event():
    repo = _WakeRepo([WorkspaceStatus.STOPPED, WorkspaceStatus.STARTING]); prov = _Prov(); events = []
    with pytest.raises(agent_wake.AgentWakeError):
        await agent_wake.wake_agent(repo, prov, repo.ws, uuid4(), timeout_s=0.05, poll_s=0.01,
                                    publish=lambda *a, **k: events.append(1))
    assert events == []


async def test_wake_start_failure_is_surfaced():
    repo = _WakeRepo([WorkspaceStatus.ERROR]); prov = _Prov(fail=True)
    with pytest.raises(agent_wake.AgentWakeError) as ei:
        await agent_wake.wake_agent(repo, prov, repo.ws, uuid4(), timeout_s=0.05, poll_s=0.01,
                                    publish=lambda *a, **k: None)
    assert "k8s unavailable" in str(ei.value)


# --------------------------------------------------------------------------- #
# agent_pods: deterministic per-(principal, workspace) naming + lookup
# --------------------------------------------------------------------------- #

def test_agent_pod_name_is_deterministic_and_slug_safe():
    a = agent_pods.agent_pod_name("Data-Team", "chris@example.com")
    b = agent_pods.agent_pod_name("data-team", "chris@example.com")
    assert a == b
    assert re.fullmatch(r"agent--data-team--chris-example-com--[0-9a-f]{8}", a)
    assert len(agent_pods.agent_pod_name("x" * 300, "y" * 300)) <= 200


def test_agent_pod_name_does_not_collide_on_slug_collapse_or_truncation():
    assert agent_pods.agent_pod_name("acme", "a.b@x") != agent_pods.agent_pod_name("acme", "a-b-x")
    long_a, long_b = "w" * 150 + "a", "w" * 150 + "b"
    assert agent_pods.agent_pod_name(long_a, "u") != agent_pods.agent_pod_name(long_b, "u")


class _EnsureRepo(_PodRepo if False else object):
    def __init__(self): self.rows = []
    def list_workspaces_for_user(self, owner_id, include_terminated=False):
        return [r for r in self.rows if r.owner_id == owner_id]


async def test_ensure_creates_when_absent_then_finds():
    owner = uuid4(); repo = _EnsureRepo(); made = []

    async def create(name):
        ws = _ws(name=name, owner_id=owner, workspace_ref="acme"); repo.rows.append(ws); made.append(name); return ws

    first = await agent_pods.ensure_agent_runtime(repo, owner, "acme", "u1", create)
    second = await agent_pods.ensure_agent_runtime(repo, owner, "acme", "u1", create)
    assert first.created is True and second.created is False
    assert second.runtime is first.runtime and len(made) == 1


async def test_ensure_returns_winner_when_create_loses_race():
    owner = uuid4(); repo = _EnsureRepo()
    winner = _ws(name=agent_pods.agent_pod_name("acme", "u1"), owner_id=owner, workspace_ref="acme")

    async def create(name):
        repo.rows.append(winner)  # the concurrent call landed first
        raise RuntimeError("duplicate key value violates unique constraint")

    res = await agent_pods.ensure_agent_runtime(repo, owner, "acme", "u1", create)
    assert res.created is False and res.runtime is winner


async def test_ensure_reraises_genuine_create_failure():
    async def create(name):
        raise RuntimeError("provisioning failed")
    with pytest.raises(RuntimeError, match="provisioning failed"):
        await agent_pods.ensure_agent_runtime(_EnsureRepo(), uuid4(), "acme", "u1", create)


def test_create_workspace_route_is_still_registered():
    """Regression guard: the scope helper must not sit between the decorator and the handler."""
    from api.routes.workspaces import router
    posts = [r for r in router.routes if getattr(r, "path", "") == "/workspaces" and "POST" in getattr(r, "methods", set())]
    assert posts and posts[0].endpoint.__name__ == "create_workspace"


def test_agent_pod_name_rejects_blank():
    with pytest.raises(ValueError):
        agent_pods.agent_pod_name("", "u")
    with pytest.raises(ValueError):
        agent_pods.agent_pod_name("ws", " ")


class _PodRepo:
    def __init__(self, rows):
        self.rows = rows

    def list_workspaces_for_user(self, owner_id, include_terminated=False):
        return [r for r in self.rows if r.owner_id == owner_id]


def test_find_agent_runtime_matches_owner_workspace_and_live_status():
    owner = uuid4(); other = uuid4()
    name = agent_pods.agent_pod_name("acme", "u1")
    live = _ws(name=name, owner_id=owner, workspace_ref="acme", status=WorkspaceStatus.STOPPED)
    dead = _ws(name=name, owner_id=owner, workspace_ref="acme", status=WorkspaceStatus.TERMINATED)
    foreign = _ws(name=name, owner_id=other, workspace_ref="acme")
    otherws = _ws(name=agent_pods.agent_pod_name("beta", "u1"), owner_id=owner, workspace_ref="beta")
    found = agent_pods.find_agent_runtime(_PodRepo([dead, otherws, foreign, live]), owner, "acme", "u1")
    assert found is live


def test_find_agent_runtime_none_when_absent():
    assert agent_pods.find_agent_runtime(_PodRepo([]), uuid4(), "acme", "u1") is None


# --------------------------------------------------------------------------- #
# Project-scope rule (api create)
# --------------------------------------------------------------------------- #

def test_project_scope_rule():
    from api.routes.workspaces import _missing_scope_detail
    assert _missing_scope_detail("application", False, None, None)
    assert _missing_scope_detail("model", False, None, None)
    assert _missing_scope_detail("application", False, "https://git/x/y.git", None) is None
    # persistent agent: a Project OR a workspace_ref satisfies D2
    assert _missing_scope_detail("agent", False, None, None)
    assert _missing_scope_detail("agent", False, None, "acme") is None
    assert _missing_scope_detail("agent", False, "https://git/x/y.git", None) is None
    # headless batch agents never need a scope; development never does
    assert _missing_scope_detail("agent", True, None, None) is None
    assert _missing_scope_detail("development", False, None, None) is None


# --------------------------------------------------------------------------- #
# workspace_ref threading
# --------------------------------------------------------------------------- #

def _runtime(slug="catalyst-agent-pi"):
    now = datetime.now(timezone.utc)
    return Runtime(id=uuid4(), slug=slug, name="pi", description=None,
                   image="r/workspace-catalyst-agent-pi:latest", app_port=8099,
                   supported_types=[RuntimeType.AGENT], source_type=ComputeRuntimeSourceType.BUILTIN,
                   source_image=None, status=ComputeRuntimeStatus.READY, owner_id=None,
                   created_at=now, updated_at=now)


class _CfgRepo:
    def __init__(self, rt): self.rt = rt
    def get_runtime(self, _id): return self.rt
    def get_workspace_by_slug(self, _s): return None


def test_resolve_config_carries_workspace_ref_for_agents():
    rt = _runtime()
    prov = WorkspaceProvisioner(_CfgRepo(rt), k8s=None)
    cfg = prov.resolve_config(name="agent--acme--u1", description=None, template_id=None,
                              runtime_id=rt.id, package_id=None, cpus=None, memory_mb=None,
                              storage_gb=None, requested_slug=None, runtime_type="agent",
                              workspace_ref="Acme")
    assert cfg.workspace_ref == "acme"
    assert cfg.runtime_type == "agent" and cfg.protocol_port == 8099
    assert cfg.is_batch_agent is False


def test_workspace_create_accepts_workspace_ref():
    wc = WorkspaceCreate(name="n", type=RuntimeType.AGENT, workspace_ref="acme")
    assert wc.workspace_ref == "acme"
    with pytest.raises(ValueError):
        WorkspaceCreate(name="n", type=RuntimeType.AGENT, workspace_ref="Not Valid!")


async def test_resume_recreates_a_missing_pvc_only_when_absent():
    """D4: a PV lost while hibernated must not wedge the resume (PVC not found)."""
    from core.compute.provisioner import WorkspaceProvisioner

    class K8s:
        def __init__(self, exists): self.exists = exists; self.created = []
        async def pvc_exists(self, ns, name): return self.exists
        async def create_pvc(self, *, namespace, name, storage_gb, labels): self.created.append((namespace, name, storage_gb))

    ws = SimpleNamespace(namespace="catalyst-ws-abc", slug="abc", storage_gb=2)
    present = K8s(True); prov = WorkspaceProvisioner(SimpleNamespace(), k8s=present)
    assert await prov._ensure_runtime_pvc(ws, {}) is False and present.created == []
    missing = K8s(False); prov = WorkspaceProvisioner(SimpleNamespace(), k8s=missing)
    assert await prov._ensure_runtime_pvc(ws, {}) is True and missing.created == [("catalyst-ws-abc", "ws-abc", 2)]
