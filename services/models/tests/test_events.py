"""WS 3a9ef509: events bridge aggregation + quota-warning-once semantics.

The publish path is patched to capture emitted (event_type, data) without a
live Valkey/EventHub.
"""

import pytest

from services.models.events import ModelsEventBridge


class Repo:
    def get_by_alias(self, alias):
        return {"workspace": "sales", "instance_id": "i1",
                "owner_id": "u1", "owner_name": "Al"} if alias else None


@pytest.fixture
def bridge(monkeypatch):
    clock = {"m": 100}
    b = ModelsEventBridge(Repo(), now_minute=lambda: clock["m"])
    b._clock = clock
    emitted = []
    monkeypatch.setattr(b, "_publish",
                        lambda et, sid, data: emitted.append((et, data)))
    b.emitted = emitted
    return b


def test_success_emits_completed_with_attribution_and_tokens(bridge):
    bridge.record_success(alias="k1", model="catalyst/fast",
                          prompt_tokens=10, completion_tokens=5)
    et, data = bridge.emitted[-1]
    assert et == "models.request.completed"
    assert data["total_tokens"] == 15
    assert data["workspace"] == "sales" and data["owner_name"] == "Al"
    assert data["alias"] == "catalyst/fast"


def test_rate_limit_burst_aggregates_to_one_event(bridge):
    # A retry-loop burst of 429s in the same minute...
    for _ in range(7):
        bridge.record_failure(alias="k1", model="catalyst/fast",
                              status_code=429, error_class="RateLimitError")
    assert bridge.emitted == []            # nothing per-request
    bridge._clock["m"] = 101               # minute closes
    assert bridge.flush_rate_limits() == 1
    et, data = bridge.emitted[-1]
    assert et == "models.rate_limited"
    assert data["count"] == 7              # aggregated, not 7 events


def test_non_rate_limit_failure_emits_per_request(bridge):
    bridge.record_failure(alias="k1", model="catalyst/fast",
                          status_code=500, error_class="InternalServerError")
    assert bridge.emitted[-1][0] == "models.request.failed"


def test_quota_warning_fires_once_per_crossing(monkeypatch):
    monkeypatch.setenv("MODELS_WORKSPACE_TOKEN_QUOTAS", '{"sales": 100}')
    b = ModelsEventBridge(Repo())
    emitted = []
    monkeypatch.setattr(b, "_publish", lambda et, sid, data: emitted.append((et, data)))
    # cross 80 tokens (80% of 100) then keep going — warning only once
    b.record_success(alias="k1", model="m", prompt_tokens=50, completion_tokens=0)  # 50
    warns = [e for e in emitted if e[0] == "models.quota.warning"]
    assert warns == []
    b.record_success(alias="k1", model="m", prompt_tokens=40, completion_tokens=0)  # 90 -> cross
    b.record_success(alias="k1", model="m", prompt_tokens=40, completion_tokens=0)  # 130
    warns = [e for e in emitted if e[0] == "models.quota.warning"]
    assert len(warns) == 1                 # once per crossing, not continuously
    assert warns[0][1]["threshold_pct"] == 80


def test_no_quota_configured_never_warns(monkeypatch):
    monkeypatch.delenv("MODELS_WORKSPACE_TOKEN_QUOTAS", raising=False)
    b = ModelsEventBridge(Repo())
    emitted = []
    monkeypatch.setattr(b, "_publish", lambda et, sid, data: emitted.append((et, data)))
    for _ in range(50):
        b.record_success(alias="k1", model="m", prompt_tokens=1000, completion_tokens=0)
    assert [e for e in emitted if e[0] == "models.quota.warning"] == []


def test_key_event_carries_binding(bridge):
    bridge.key_event("models.key.minted", {
        "id": "kid", "workspace": "sales", "owner_id": "u1", "key_type": "instance"})
    et, data = bridge.emitted[-1]
    assert et == "models.key.minted" and data["key_type"] == "instance"
