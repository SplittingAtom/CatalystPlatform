"""Reactions — Phase 2 (spec 0caa3c5e): matcher, renderer, guardrails.

Deterministic coverage of the event→agent decision path. The live end-to-end
(armed Reaction on events:catalog/table.created → spawned agent) is verified on
the cluster; these lock the pure logic.
"""

from uuid import uuid4

import pytest

from core.reactions import guardrails
from core.reactions.matcher import matches
from core.reactions.renderer import MAX_PROMPT_CHARS, render, render_key
from models.events import Actor, ActorType, EventEnvelope, Subject
from models.reactions import (
    Reaction,
    ReactionDispatch,
    ReactionGuardrails,
    ReactionMatch,
    ReactionRuntime,
    ReactionStatus,
)


def _env(event_type="table.created", identifier="baseball.mlb.batting",
         actor_type=ActorType.USER, actor_name="alice", data=None, correlation_id="corr-1"):
    return EventEnvelope(
        event_type=event_type, source="catalog-service", correlation_id=correlation_id,
        actor=Actor(type=actor_type, id="u1", name=actor_name),
        subject=Subject(type="table", identifier=identifier, catalog="baseball", namespace="mlb"),
        data=data or {})


# ── matcher ─────────────────────────────────────────────────────────────────

def test_match_event_type_and_glob():
    m = ReactionMatch(streams=["events:catalog"], event_types=["table.created"], subject_glob="baseball.*")
    assert matches(_env(), m) is True
    assert matches(_env(identifier="sales.raw.orders"), m) is False
    assert matches(_env(event_type="table.dropped"), m) is False


def test_match_empty_event_types_is_any():
    m = ReactionMatch(streams=["events:catalog"], event_types=[])
    assert matches(_env(event_type="anything.at.all"), m) is True


def test_match_actor_filter_type_and_id():
    assert matches(_env(actor_type=ActorType.AGENT), ReactionMatch(streams=["s"], actor_filter="agent")) is True
    assert matches(_env(actor_type=ActorType.USER), ReactionMatch(streams=["s"], actor_filter="agent")) is False


# ── renderer ────────────────────────────────────────────────────────────────

def test_render_interpolates_envelope():
    out, missing = render(
        "table {{subject.identifier}} ({{data.rows}} rows) by {{actor.name}} corr={{correlation_id}}",
        _env(data={"rows": 42}))
    assert out == "table baseball.mlb.batting (42 rows) by alice corr=corr-1"
    assert missing == []


def test_render_missing_fields_fail_safe():
    out, missing = render("x={{data.nope}} y={{subject.identifier}}", _env())
    assert out == "x= y=baseball.mlb.batting"          # missing → empty, never crashes
    assert missing == ["data.nope"]


def test_render_size_capped():
    out, _ = render("{{data.big}}", _env(data={"big": "z" * (MAX_PROMPT_CHARS + 500)}))
    assert len(out) <= MAX_PROMPT_CHARS + len("\n…[truncated]")
    assert out.endswith("[truncated]")


def test_render_key_default_correlation():
    assert render_key("{{correlation_id}}", _env(correlation_id="abc")) == "abc"
    assert render_key("{{subject.identifier}}", _env()) == "baseball.mlb.batting"


# ── guardrails ──────────────────────────────────────────────────────────────

class _Hub:
    """Fake EventHub KV: real SET-NX / INCR semantics in a dict."""
    def __init__(self):
        self.kv = {}
        self.counts = {}

    def dedupe_reserve(self, key, ttl):
        if key in self.kv:
            return False
        self.kv[key] = 1
        return True

    def dedupe_release(self, key):
        self.kv.pop(key, None)

    def rate_incr(self, key, window):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]


class _Repo:
    def __init__(self, running=0, usage=None):
        self._running = running
        self._usage = usage or []

    def count_running_agents_for_reaction(self, rid):
        return self._running

    def usage_by_reaction(self, rid):
        return self._usage


def _reaction(**gk):
    g = ReactionGuardrails(**gk)
    return Reaction(
        id=uuid4(), name="R", match=ReactionMatch(streams=["events:catalog"]),
        dispatch=ReactionDispatch(prompt_template="go", runtime=ReactionRuntime()),
        guardrails=g, status=ReactionStatus.ARMED, owner_id=uuid4(),
        created_at="2026-07-22T00:00:00Z", updated_at="2026-07-22T00:00:00Z")


def test_dedupe_storm_one_spawn():
    """An event storm sharing one correlation_id → exactly one allow."""
    hub, repo = _Hub(), _Repo(running=0)
    r = _reaction(dedupe_key="{{correlation_id}}", max_concurrency=0)
    env = _env(correlation_id="storm-1")
    first = guardrails.evaluate(r, env, hub, repo)
    assert first.allow is True and first.dedupe_key is not None
    # 99 more identical events all dedupe-skip.
    for _ in range(99):
        d = guardrails.evaluate(r, env, hub, repo)
        assert d.allow is False and d.reason == "dedupe"


def test_dedupe_release_allows_retry():
    hub, repo = _Hub(), _Repo()
    r = _reaction(dedupe_key="{{correlation_id}}", max_concurrency=0)
    env = _env(correlation_id="retry-1")
    d1 = guardrails.evaluate(r, env, hub, repo)
    assert d1.allow
    hub.dedupe_release(d1.dedupe_key)        # spawn failed → release
    assert guardrails.evaluate(r, env, hub, repo).allow is True


def test_concurrency_cap_blocks():
    r = _reaction(dedupe_key=None, max_concurrency=1)
    assert guardrails.evaluate(r, _env(), _Hub(), _Repo(running=1)).reason == "concurrency"
    assert guardrails.evaluate(r, _env(), _Hub(), _Repo(running=0)).allow is True


def test_rate_limit_blocks_after_n():
    hub = _Hub()
    r = _reaction(dedupe_key=None, max_concurrency=0, rate_limit_per_min=2)
    assert guardrails.evaluate(r, _env(), hub, _Repo()).allow is True   # 1
    assert guardrails.evaluate(r, _env(), hub, _Repo()).allow is True   # 2
    assert guardrails.evaluate(r, _env(), hub, _Repo()).reason == "rate"  # 3


def test_budget_dead_man_trips(monkeypatch):
    # Fake usage over the token budget → trip.
    import services.compute.agent_usage as au
    monkeypatch.setattr(au, "reaction_usage", lambda rid, rts: {
        "total_tokens": {"total_tokens": 5000}, "total_runtime_minutes": 1.0})
    r = _reaction(dedupe_key=None, max_concurrency=0, budget_tokens=1000, dead_man=True)
    d = guardrails.evaluate(r, _env(), _Hub(), _Repo(usage=[object()]))
    assert d.allow is False and d.trip is True and d.reason == "budget"
