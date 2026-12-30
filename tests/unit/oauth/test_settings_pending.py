"""Administrator settings (fail closed, clamped) and the pending-request store."""

import pytest

from core.oauth import settings as s
from core.oauth.pending import PendingStore
from core.sso.one_time import MemoryKeyValue


@pytest.mark.parametrize("refresh,maximum,expected", [
    (30, 90, (30, 90)), (None, None, (30, 90)), ("14", "60", (14, 60)), (0, 0, (1, 1)), (-5, 90, (1, 90)),
    (200, 90, (90, 90)), (30, 9999, (30, 365)), ("x", [], (30, 90)), (True, False, (30, 90)), (7.9, 30.2, (7, 30)),
])
def test_lifetimes_are_always_valid(refresh, maximum, expected):
    assert s.clamp_days(refresh, maximum) == expected


def _patch(monkeypatch, *, auth=True, flags=None, values=None, flag_error=None):
    import config.settings as app_settings

    def is_feature_enabled(key, strict=False):
        if flag_error:
            raise flag_error
        return (flags or {}).get(key, False)

    monkeypatch.setattr(app_settings, "is_auth_enabled", lambda: auth)
    monkeypatch.setattr(app_settings, "is_feature_enabled", is_feature_enabled)
    monkeypatch.setattr(s, "_read_config_value", lambda key: (values or {}).get(key))


def test_defaults_when_seeded(monkeypatch):
    _patch(monkeypatch, flags={s.FLAG_ENABLED: True}, values={s.KEY_REFRESH_DAYS: 30, s.KEY_MAX_DAYS: 90})
    got = s.read_settings()
    assert got.enabled and not got.dynamic_registration
    assert (got.access_ttl_seconds, got.refresh_ttl_seconds, got.grant_ttl_seconds) == (3600, 30 * 86400, 90 * 86400)


def test_off_when_authentication_is_off_or_the_flag_is_missing(monkeypatch):
    _patch(monkeypatch, auth=False, flags={s.FLAG_ENABLED: True, s.FLAG_DYNAMIC_REGISTRATION: True})
    assert s.read_settings() == s.OAuthSettings(enabled=False, dynamic_registration=False)
    _patch(monkeypatch, flags={})
    assert not s.read_settings().enabled


def test_dynamic_registration_needs_both_switches(monkeypatch):
    _patch(monkeypatch, flags={s.FLAG_DYNAMIC_REGISTRATION: True})
    assert not s.read_settings().dynamic_registration
    _patch(monkeypatch, flags={s.FLAG_ENABLED: True, s.FLAG_DYNAMIC_REGISTRATION: True})
    assert s.read_settings().dynamic_registration


def test_unreadable_switches_mean_off(monkeypatch):
    _patch(monkeypatch, flag_error=RuntimeError("db down"))
    assert s.read_settings() == s.OAuthSettings(enabled=False, dynamic_registration=False)


def test_unreadable_lifetimes_fall_back_to_defaults(monkeypatch):
    _patch(monkeypatch, flags={s.FLAG_ENABLED: True})

    def boom(key):
        raise RuntimeError("db down")

    monkeypatch.setattr(s, "_read_config_value", boom)
    got = s.read_settings()
    assert got.enabled and (got.refresh_days, got.max_days) == (30, 90)


def test_cache_serves_for_a_few_seconds_then_rereads():
    now, reads = [0.0], []

    def reader():
        reads.append(1)
        return s.OAuthSettings(enabled=len(reads) == 1, dynamic_registration=False)

    cache = s.SettingsCache(reader, ttl_seconds=10, clock=lambda: now[0])
    assert cache.get().enabled and cache.get().enabled and len(reads) == 1
    now[0] = 10.1
    assert not cache.get().enabled and len(reads) == 2  # a flipped switch is seen within the window
    cache.clear()
    cache.get()
    assert len(reads) == 3 and s.SETTINGS_CACHE_SECONDS <= 15


def test_deployment_addresses_come_from_the_sign_in_environment():
    env = {"SSO_PUBLIC_API_URL": "https://api.example.test/", "SSO_UI_BASE_URL": "https://ui.example.test/",
           s.ALLOWED_HOSTS_ENV: " *.Lab.example.test , kaiju.example.test ",
           s.TEST_INSECURE_ORIGINS_ENV: "http://127.0.0.1:8931/"}
    d = s.load_deployment(env)
    assert (d.issuer, d.ui_base_url) == ("https://api.example.test", "https://ui.example.test")
    assert d.allowed_hosts == ("*.lab.example.test", "kaiju.example.test")
    assert d.test_insecure_origins == ("http://127.0.0.1:8931",) and d.secure
    plain = s.load_deployment({})
    assert plain.allowed_hosts == () and plain.test_insecure_origins == ()


def test_test_origin_override_is_announced_loudly(caplog):
    d = s.load_deployment({s.TEST_INSECURE_ORIGINS_ENV: "http://127.0.0.1:8931"})
    with caplog.at_level("WARNING"):
        s.log_deployment_warnings(d)
        s.log_deployment_warnings(s.load_deployment({}))
    assert len(caplog.records) == 1 and "Test stacks only" in caplog.text


# -- pending requests ------------------------------------------------------------

def test_pending_request_is_read_many_times_and_taken_once():
    now = [0.0]
    kv = MemoryKeyValue(clock=lambda: now[0])
    store = PendingStore(kv, ttl_seconds=600)
    request_id = store.put({"client_id": "c", "state": "s" * 700})
    assert len(request_id) == 43
    assert store.peek(request_id) == store.peek(request_id) == {"client_id": "c", "state": "s" * 700}
    assert store.take(request_id)["client_id"] == "c"
    assert store.take(request_id) is None and store.peek(request_id) is None
    # The id is never a key: only its hash is.
    assert all(request_id not in key for key in kv._data)


def test_pending_request_expires_after_ten_minutes():
    now = [0.0]
    store = PendingStore(MemoryKeyValue(clock=lambda: now[0]))
    request_id = store.put({"a": 1})
    now[0] = 599
    assert store.peek(request_id) == {"a": 1}
    now[0] = 600
    assert store.peek(request_id) is None and store.take(request_id) is None


@pytest.mark.parametrize("bad", [None, 5, "", "short", "x" * 44, "../" + "a" * 40, "a" * 42 + "*", "a" * 5000])
def test_malformed_request_ids_never_reach_the_store(bad):
    class Exploding:
        def get(self, key):
            raise AssertionError("looked up")
        take = get

    store = PendingStore(Exploding())
    assert store.peek(bad) is None and store.take(bad) is None


@pytest.mark.parametrize("mcp", [True, False])
@pytest.mark.parametrize("web", [True, False])
def test_each_kind_of_resource_has_its_own_switch(monkeypatch, mcp, web):
    _patch(monkeypatch, flags={s.FLAG_ENABLED: mcp, s.FLAG_WEB_ENABLED: web})
    got = s.read_settings()
    assert (got.allows("mcp"), got.allows("web"), got.any_enabled) == (mcp, web, mcp or web)
    assert not got.allows("something-new")
    _patch(monkeypatch, auth=False, flags={s.FLAG_ENABLED: mcp, s.FLAG_WEB_ENABLED: web})
    assert not s.read_settings().any_enabled


def test_both_switches_take_a_super_admin_to_change():
    from api.routes.config_v2 import SECURITY_FLAGS

    assert {s.FLAG_ENABLED, s.FLAG_WEB_ENABLED} <= SECURITY_FLAGS
