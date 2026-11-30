"""Query rate-limit configuration + per-principal overrides (CAT-263)."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api.middleware.query_rate_limit import (
    DEFAULT_PER_HOUR,
    DEFAULT_PER_MINUTE,
    QueryRateLimiterRegistry,
    QueryRateLimits,
    load_query_rate_config,
    parse_overrides,
)
from api.middleware.rate_limit import SlidingWindowRateLimiter

BENCH = "7b216730-b3ba-4bbd-80bc-0b9161e1473c"


def _local(limits: QueryRateLimits) -> SlidingWindowRateLimiter:
    return SlidingWindowRateLimiter(
        requests_per_minute=limits.per_minute, requests_per_hour=limits.per_hour
    )


class TestConfig:
    def test_defaults_unchanged_when_env_empty(self):
        cfg = load_query_rate_config({})
        assert cfg.default == QueryRateLimits(DEFAULT_PER_MINUTE, DEFAULT_PER_HOUR)
        assert cfg.default == QueryRateLimits(20, 200)
        assert cfg.overrides == {}

    def test_defaults_configurable(self):
        cfg = load_query_rate_config(
            {"QUERY_RATE_LIMIT_PER_MINUTE": "30", "QUERY_RATE_LIMIT_PER_HOUR": "300"}
        )
        assert cfg.default == QueryRateLimits(30, 300)

    @pytest.mark.parametrize("bad", ["abc", "0", "-5", "99999999999", " "])
    def test_invalid_default_falls_back_to_strict_default(self, bad):
        cfg = load_query_rate_config({"QUERY_RATE_LIMIT_PER_MINUTE": bad})
        assert cfg.default.per_minute == DEFAULT_PER_MINUTE

    def test_parse_overrides_valid(self):
        got = parse_overrides(f"{BENCH}=600/20000, other=5/50")
        assert got == {
            BENCH: QueryRateLimits(600, 20000),
            "other": QueryRateLimits(5, 50),
        }

    @pytest.mark.parametrize(
        "raw",
        ["nouser", "=1/2", "u=1", "u=a/b", "u=0/10", "u=10/0", "u=1/9999999999", ","],
    )
    def test_malformed_overrides_ignored(self, raw):
        assert parse_overrides(raw) == {}

    def test_mixed_valid_and_malformed(self):
        assert parse_overrides("bad,u=3/4") == {"u": QueryRateLimits(3, 4)}

    def test_limits_for_falls_back_to_default(self):
        cfg = load_query_rate_config({"QUERY_RATE_LIMIT_OVERRIDES": f"{BENCH}=600/20000"})
        assert cfg.limits_for(BENCH) == QueryRateLimits(600, 20000)
        assert cfg.limits_for("someone-else") == cfg.default
        assert cfg.limits_for(None) == cfg.default


class TestRegistry:
    def test_override_principal_gets_its_own_limits(self):
        cfg = load_query_rate_config({"QUERY_RATE_LIMIT_OVERRIDES": f"{BENCH}=50/500"})
        reg = QueryRateLimiterRegistry(cfg, factory=_local)
        bench, normal = reg.limiter_for(BENCH), reg.limiter_for("u1")
        assert bench is not normal
        assert reg.limiter_for("u2") is normal  # shared per limit pair
        for _ in range(20):
            assert normal.is_allowed("query:user:u1")[0]
        assert normal.is_allowed("query:user:u1")[0] is False  # 21st refused
        for _ in range(50):
            assert bench.is_allowed(f"query:user:{BENCH}")[0]
        assert bench.is_allowed(f"query:user:{BENCH}")[0] is False


class TestRouteIntegration:
    @pytest.fixture(autouse=True)
    def _registry(self, monkeypatch):
        import api.routes.query as q

        cfg = load_query_rate_config({"QUERY_RATE_LIMIT_OVERRIDES": f"{BENCH}=40/400"})
        monkeypatch.setattr(q, "_query_rate_registry", QueryRateLimiterRegistry(cfg, factory=_local))
        return q

    @staticmethod
    def _req(user_id=None, ip="10.0.0.1"):
        user = SimpleNamespace(id=user_id) if user_id else None
        return SimpleNamespace(state=SimpleNamespace(user=user), client=SimpleNamespace(host=ip))

    def test_default_user_429_on_21st(self, _registry):
        for _ in range(20):
            _registry._check_query_rate_limit(self._req("plain-user"))
        with pytest.raises(HTTPException) as exc:
            _registry._check_query_rate_limit(self._req("plain-user"))
        assert exc.value.status_code == 429
        assert "Retry-After" in exc.value.headers

    def test_override_user_allowed_past_default(self, _registry):
        for _ in range(40):
            _registry._check_query_rate_limit(self._req(BENCH))
        with pytest.raises(HTTPException):
            _registry._check_query_rate_limit(self._req(BENCH))

    def test_anonymous_keyed_by_ip_with_default_limits(self, _registry):
        for _ in range(20):
            _registry._check_query_rate_limit(self._req(None, ip="1.2.3.4"))
        with pytest.raises(HTTPException):
            _registry._check_query_rate_limit(self._req(None, ip="1.2.3.4"))
