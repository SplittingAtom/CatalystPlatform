"""WS 622b1ff5: usage rollup matches stream contents; owner grouping present."""

import json

import pytest

import services.models.usage as usage_mod


def _entry(workspace, alias, owner_id, owner_name, ptok, ctok,
           event_type="models.request.completed"):
    data = {"workspace": workspace, "alias": alias, "owner_id": owner_id,
            "owner_name": owner_name, "prompt_tokens": ptok,
            "completion_tokens": ctok, "total_tokens": ptok + ctok}
    return ("1-0", {"event_type": event_type, "data": json.dumps(data)})


class FakeHub:
    def __init__(self, entries):
        self._entries = entries

    def read_recent(self, stream, count=1000):
        return self._entries


@pytest.fixture
def with_hub(monkeypatch):
    def install(entries):
        monkeypatch.setattr(usage_mod, "get_event_hub", lambda: FakeHub(entries),
                            raising=False)
        # get_event_hub is imported inside compute_usage from core.event_hub
        import core.event_hub
        monkeypatch.setattr(core.event_hub, "get_event_hub", lambda: FakeHub(entries))
    return install


def test_totals_match_stream(with_hub):
    with_hub([
        _entry("sales", "catalyst/fast", "u1", "Al", 10, 5),
        _entry("sales", "catalyst/code", "u2", "Bo", 20, 10),
        _entry("mlb", "catalyst/fast", "u1", "Al", 100, 0),
        # a non-completed event must be ignored
        _entry("sales", "catalyst/fast", "u1", "Al", 999, 999,
               event_type="models.rate_limited"),
    ])
    u = usage_mod.compute_usage()
    assert u["available"] is True
    assert u["total_requests"] == 3               # rate_limited ignored
    assert u["total_tokens"] == 15 + 30 + 100     # 145

    ws = {r["workspace"]: r for r in u["by_workspace"]}
    assert ws["sales"]["total_tokens"] == 45 and ws["sales"]["requests"] == 2
    assert ws["mlb"]["total_tokens"] == 100
    # default grouping (by_workspace) sorted by tokens desc
    assert u["by_workspace"][0]["workspace"] == "mlb"  # 100 > 45


def test_owner_grouping_has_names(with_hub):
    with_hub([_entry("sales", "catalyst/fast", "u1", "Al", 10, 5)])
    u = usage_mod.compute_usage()
    owner = u["by_owner"][0]
    assert owner["owner_id"] == "u1" and owner["owner_name"] == "Al"


def test_alias_grouping(with_hub):
    with_hub([
        _entry("sales", "catalyst/fast", "u1", "Al", 10, 5),
        _entry("sales", "catalyst/fast", "u1", "Al", 10, 5),
        _entry("sales", "catalyst/code", "u1", "Al", 40, 0),
    ])
    u = usage_mod.compute_usage()
    al = {r["alias"]: r for r in u["by_alias"]}
    assert al["catalyst/fast"]["requests"] == 2
    assert al["catalyst/code"]["total_tokens"] == 40


def test_unavailable_when_no_hub(monkeypatch):
    import core.event_hub
    monkeypatch.setattr(core.event_hub, "get_event_hub", lambda: None)
    u = usage_mod.compute_usage()
    assert u["available"] is False
    assert u["by_workspace"] == []
