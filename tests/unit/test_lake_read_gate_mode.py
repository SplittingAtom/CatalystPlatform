"""M7: the lake-read gate mode is fail-safe and can be pinned by env.

Mode resolution (core.lake_read_gate.gate_mode):
* env LAKE_READ_GBAC=off|audit|enforce pins the mode (overrides the DB flag);
  an unrecognised pin value fails safe to enforce.
* otherwise the DB flag query_engine_gbac_enforced: true -> enforce, false -> audit.
* the flag never read successfully (unknown) -> enforce when
  LAKE_READ_GBAC_DEFAULT=enforce, else audit.
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest

import core.lake_read_gate as core_gate
from models.auth import AccessLevel, CurrentUser, PermissionMatrix


def _cache(reader):
    return core_gate.GateFlagCache(reader, ttl=0.0)


def _boom(key):
    raise RuntimeError("db down")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("LAKE_READ_GBAC", raising=False)
    monkeypatch.delenv("LAKE_READ_GBAC_DEFAULT", raising=False)


class TestFlagCache:
    def test_unknown_before_first_successful_read(self):
        assert _cache(_boom).state() is None

    def test_known_after_read(self):
        assert _cache(lambda k: True).state() is True
        assert _cache(lambda k: False).state() is False

    def test_keeps_last_known_value_on_later_failure(self):
        calls = {"n": 0}

        def reader(key):
            calls["n"] += 1
            if calls["n"] > 1:
                raise RuntimeError("db down")
            return True

        cache = _cache(reader)
        assert cache.state() is True
        assert cache.state() is True

    def test_reads_flag_strictly_so_db_outage_is_unknown_not_false(self, monkeypatch):
        seen = {}

        def fake(key, strict=False):
            seen["strict"] = strict
            return False

        monkeypatch.setattr("config.settings.is_feature_enabled", fake)
        core_gate._default_flag_reader(core_gate.FLAG_KEY)
        assert seen["strict"] is True


class TestGateMode:
    def _mode(self, monkeypatch, state):
        monkeypatch.setattr(core_gate, "_flag", SimpleNamespace(state=lambda: state))
        return core_gate.gate_mode()

    def test_flag_on_enforces(self, monkeypatch):
        assert self._mode(monkeypatch, True) == "enforce"

    def test_flag_off_audits(self, monkeypatch):
        assert self._mode(monkeypatch, False) == "audit"

    def test_unknown_audits_by_default(self, monkeypatch):
        assert self._mode(monkeypatch, None) == "audit"

    def test_unknown_enforces_when_default_is_enforce(self, monkeypatch):
        monkeypatch.setenv("LAKE_READ_GBAC_DEFAULT", "enforce")
        assert self._mode(monkeypatch, None) == "enforce"

    def test_default_only_applies_while_unknown(self, monkeypatch):
        monkeypatch.setenv("LAKE_READ_GBAC_DEFAULT", "enforce")
        assert self._mode(monkeypatch, False) == "audit"

    @pytest.mark.parametrize("pin", ["off", "audit", "enforce", " ENFORCE "])
    @pytest.mark.parametrize("state", [True, False, None])
    def test_env_pin_overrides_the_flag(self, monkeypatch, pin, state):
        monkeypatch.setenv("LAKE_READ_GBAC", pin)
        assert self._mode(monkeypatch, state) == pin.strip().lower()

    def test_invalid_pin_fails_safe_to_enforce(self, monkeypatch):
        monkeypatch.setenv("LAKE_READ_GBAC", "disabled")
        assert self._mode(monkeypatch, False) == "enforce"


def _user(level=None):
    perms = {"query": level} if level else {}
    return CurrentUser(id=uuid4(), email="u@x.io", is_super_admin=False,
                       effective_permissions=PermissionMatrix(perms))


class TestLakeReadAllowed:
    @pytest.fixture
    def counted(self, monkeypatch):
        state = {"n": 0}
        monkeypatch.setattr(core_gate, "_record_would_deny", lambda engine: state.__setitem__("n", state["n"] + 1))
        return state

    def test_off_allows_without_auditing(self, monkeypatch, counted):
        monkeypatch.setattr(core_gate, "gate_mode", lambda: "off")
        assert core_gate.lake_read_allowed(_user()) is True
        assert counted["n"] == 0

    def test_audit_allows_and_counts(self, monkeypatch, counted):
        monkeypatch.setattr(core_gate, "gate_mode", lambda: "audit")
        assert core_gate.lake_read_allowed(_user()) is True
        assert counted["n"] == 1

    def test_enforce_denies(self, monkeypatch, counted):
        monkeypatch.setattr(core_gate, "gate_mode", lambda: "enforce")
        assert core_gate.lake_read_allowed(_user()) is False
        assert core_gate.lake_read_allowed(None) is False

    def test_reader_passes_in_enforce(self, monkeypatch, counted):
        monkeypatch.setattr(core_gate, "gate_mode", lambda: "enforce")
        assert core_gate.lake_read_allowed(_user(AccessLevel.READER)) is True
        assert counted["n"] == 0


def test_request_gate_uses_the_shared_mode(monkeypatch):
    import api.lake_read_gate as gate
    from api.query_errors import QueryHTTPException

    monkeypatch.setattr(core_gate, "gate_mode", lambda: "enforce")
    with pytest.raises(QueryHTTPException):
        gate.require_lake_read(SimpleNamespace(state=SimpleNamespace(user=_user())))
    monkeypatch.setattr(core_gate, "gate_mode", lambda: "off")
    gate.require_lake_read(SimpleNamespace(state=SimpleNamespace(user=_user())))
