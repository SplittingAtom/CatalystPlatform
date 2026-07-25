"""Security-critical tests for auth resolution caching (T3 / CAT-106).

The auth middleware caches POSITIVE auth resolutions (resolved JWT users and
verified API keys) behind a short TTL to stop re-running per-request user-
resolution DB queries (+ bcrypt) that saturate the DB pool (C0-F4).

Authz correctness is NON-NEGOTIABLE, so these tests pin the safety invariants:
- the JWT signature/expiry is re-verified on EVERY request (an expired token is
  never served from cache),
- negative results are never cached,
- distinct tokens/keys never collide,
- a revoked key stops working within the TTL, and invalidation is immediate.
"""

import asyncio
from unittest.mock import MagicMock, patch
from uuid import uuid4

from api.middleware.auth import AuthMiddleware
from models.auth import PermissionMatrix


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def _user(email="a@b.c"):
    """A User-like object whose attributes are valid inputs to CurrentUser."""
    u = MagicMock()
    u.id = uuid4()
    u.supabase_id = uuid4()
    u.email = email
    u.display_name = "A"
    u.role = None  # Optional[Role]
    u.groups = []
    u.is_super_admin = False
    u.effective_permissions = PermissionMatrix()
    u.is_active = True
    return u


def _middleware():
    mw = AuthMiddleware(app=MagicMock())
    return mw


class TestJwtUserCache:
    def test_valid_token_user_resolution_is_cached(self):
        """Two requests with the same valid token hit the user DB lookup once."""
        mw = _middleware()
        sub = "11111111-1111-1111-1111-111111111111"
        repo = MagicMock()
        repo.get_user_by_supabase_id.return_value = _user()

        with patch("api.middleware.auth.get_supabase_client") as gsc, \
             patch.object(mw, "_get_auth_repository", return_value=repo):
            gsc.return_value.validate_token_sync.return_value = {"sub": sub, "email": "a@b.c"}
            req = MagicMock()
            first = _run(mw._validate_jwt("tok-abc", req))
            second = _run(mw._validate_jwt("tok-abc", req))

        assert first is not None and second is not None
        assert first.email == "a@b.c"
        assert repo.get_user_by_supabase_id.call_count == 1  # cached second time

    def test_expired_token_never_served_from_cache(self):
        """After caching a user for a token, if the token later fails signature/
        expiry validation the request MUST be rejected (not served from cache)."""
        mw = _middleware()
        sub = "11111111-1111-1111-1111-111111111111"
        repo = MagicMock()
        repo.get_user_by_supabase_id.return_value = _user()

        with patch("api.middleware.auth.get_supabase_client") as gsc, \
             patch.object(mw, "_get_auth_repository", return_value=repo):
            gsc.return_value.validate_token_sync.return_value = {"sub": sub}
            req = MagicMock()
            assert _run(mw._validate_jwt("tok-abc", req)) is not None  # cached

            # Token now invalid/expired -> validation returns None.
            gsc.return_value.validate_token_sync.return_value = None
            assert _run(mw._validate_jwt("tok-abc", req)) is None  # NOT served from cache

    def test_distinct_tokens_do_not_collide(self):
        mw = _middleware()
        repo = MagicMock()

        def by_sub(sub):
            return _user(email=f"{sub}@x")

        repo.get_user_by_supabase_id.side_effect = lambda s: by_sub(s)

        with patch("api.middleware.auth.get_supabase_client") as gsc, \
             patch.object(mw, "_get_auth_repository", return_value=repo):
            def validate(tok):
                return {
                    "tokA": {"sub": "aaaaaaaa-1111-1111-1111-111111111111"},
                    "tokB": {"sub": "bbbbbbbb-2222-2222-2222-222222222222"},
                }[tok]

            gsc.return_value.validate_token_sync.side_effect = validate
            req = MagicMock()
            ua = _run(mw._validate_jwt("tokA", req))
            ub = _run(mw._validate_jwt("tokB", req))

        assert ua.email.endswith("@x") and ub.email.endswith("@x")
        assert ua.email != ub.email

    def test_failed_resolution_is_not_cached(self):
        """A token that resolves to no user must not be cached as positive."""
        mw = _middleware()
        sub = "11111111-1111-1111-1111-111111111111"
        repo = MagicMock()
        repo.get_user_by_supabase_id.return_value = None
        repo.sync_from_supabase.return_value = None

        with patch("api.middleware.auth.get_supabase_client") as gsc, \
             patch.object(mw, "_get_auth_repository", return_value=repo):
            gsc.return_value.validate_token_sync.return_value = {"sub": sub, "email": "x@y"}
            req = MagicMock()
            # sync returns None -> AttributeError path guarded -> None; must not cache
            r1 = _run(mw._validate_jwt("tok-x", req))
            r2 = _run(mw._validate_jwt("tok-x", req))

        assert r1 is None and r2 is None
        assert repo.get_user_by_supabase_id.call_count == 2  # not cached


class TestApiKeyCache:
    def test_valid_key_verification_is_cached(self):
        mw = _middleware()
        repo = MagicMock()
        repo.validate_api_key.return_value = _user(email="svc@x")

        with patch("core.api_keys.is_personal_key", return_value=False), \
             patch.object(mw, "_get_auth_repository", return_value=repo):
            req = MagicMock()
            first = _run(mw._validate_api_key("sk_live_abc", req))
            second = _run(mw._validate_api_key("sk_live_abc", req))

        assert first is not None and second is not None
        assert repo.validate_api_key.call_count == 1  # bcrypt/DB skipped 2nd time

    def test_revoked_key_stops_working_within_ttl(self):
        """A revoked key must stop working within the TTL window."""
        from config.settings import get_auth_config

        mw = _middleware()
        repo = MagicMock()
        repo.validate_api_key.return_value = _user(email="svc@x")
        ttl = get_auth_config().resolved_cache_ttl

        with patch("core.api_keys.is_personal_key", return_value=False), \
             patch.object(mw, "_get_auth_repository", return_value=repo):
            req = MagicMock()
            assert _run(mw._validate_api_key("sk_live_abc", req)) is not None

            # Key is revoked at the DB; simulate TTL expiry by advancing the cache clock.
            mw._auth_cache_advance_for_test(ttl + 1)
            repo.validate_api_key.return_value = None
            assert _run(mw._validate_api_key("sk_live_abc", req)) is None

    def test_invalidation_is_immediate(self):
        mw = _middleware()
        repo = MagicMock()
        repo.validate_api_key.return_value = _user()

        with patch("core.api_keys.is_personal_key", return_value=False), \
             patch.object(mw, "_get_auth_repository", return_value=repo):
            req = MagicMock()
            assert _run(mw._validate_api_key("sk_live_abc", req)) is not None
            mw.invalidate_auth_caches()
            repo.validate_api_key.return_value = None
            assert _run(mw._validate_api_key("sk_live_abc", req)) is None

    def test_failed_key_is_not_cached(self):
        mw = _middleware()
        repo = MagicMock()
        repo.validate_api_key.return_value = None

        with patch("core.api_keys.is_personal_key", return_value=False), \
             patch.object(mw, "_get_auth_repository", return_value=repo):
            req = MagicMock()
            assert _run(mw._validate_api_key("sk_live_bad", req)) is None
            assert _run(mw._validate_api_key("sk_live_bad", req)) is None
        assert repo.validate_api_key.call_count == 2  # negatives never cached


class TestAuthEnabledFlagCache:
    """The per-request auth_enabled DB check is cached fail-safe: only ENABLED is
    cached, so enabling auth is always immediate; disabling is at most TTL-delayed."""

    def test_enabled_is_memoized(self):
        from api.middleware import auth as auth_mod

        auth_mod.reset_auth_enabled_cache()
        with patch("api.middleware.auth.is_auth_enabled", return_value=True) as m:
            assert auth_mod.cached_is_auth_enabled() is True
            assert auth_mod.cached_is_auth_enabled() is True
        assert m.call_count == 1  # DB flag check skipped on the 2nd request

    def test_disabled_is_never_cached(self):
        """Fail-safe: a disabled result is re-checked every time, so ENABLING auth
        takes effect on the very next request (never served a stale 'disabled')."""
        from api.middleware import auth as auth_mod

        auth_mod.reset_auth_enabled_cache()
        with patch("api.middleware.auth.is_auth_enabled", return_value=False) as m:
            assert auth_mod.cached_is_auth_enabled() is False
            assert auth_mod.cached_is_auth_enabled() is False
        assert m.call_count == 2  # never cached while disabled

    def test_reset_forces_recheck(self):
        from api.middleware import auth as auth_mod

        auth_mod.reset_auth_enabled_cache()
        with patch("api.middleware.auth.is_auth_enabled", return_value=True):
            assert auth_mod.cached_is_auth_enabled() is True
        auth_mod.reset_auth_enabled_cache()
        with patch("api.middleware.auth.is_auth_enabled", return_value=False) as m:
            assert auth_mod.cached_is_auth_enabled() is False  # re-checked after reset
            assert m.call_count == 1


class TestAuthEnabledAsyncOffLoop:
    """CAT-117: the dispatch hot path uses the async variant so a cache MISS runs
    the sync is_auth_enabled() DB read in a thread, never on the event loop."""

    def test_miss_runs_db_read_off_the_event_loop(self):
        import threading
        from api.middleware import auth as auth_mod

        loop_thread = threading.get_ident()
        ran_on = {}

        def _probe():
            ran_on["thread"] = threading.get_ident()
            return True

        async def _call():
            auth_mod.reset_auth_enabled_cache()
            with patch("api.middleware.auth.is_auth_enabled", side_effect=_probe):
                return await auth_mod.cached_is_auth_enabled_async()

        result = asyncio.run(_call())
        assert result is True
        # The DB read ran, but in a DIFFERENT thread than the event loop.
        assert ran_on.get("thread") is not None
        assert ran_on["thread"] != loop_thread

    def test_hit_does_no_io(self):
        from api.middleware import auth as auth_mod

        async def _call():
            auth_mod.reset_auth_enabled_cache()
            with patch("api.middleware.auth.is_auth_enabled", return_value=True) as m:
                assert await auth_mod.cached_is_auth_enabled_async() is True  # miss
                assert await auth_mod.cached_is_auth_enabled_async() is True  # hit
                return m.call_count

        assert asyncio.run(_call()) == 1  # second call served from cache, no DB


class TestAuthEnabledFlagInvalidation:
    """CAT-117: note_auth_enabled_changed clears the cache only when ENABLING,
    preserving the fail-safe (disable is left to TTL)."""

    def test_enable_invalidates_immediately(self):
        from api.middleware import auth as auth_mod

        auth_mod.reset_auth_enabled_cache()
        with patch("api.middleware.auth.is_auth_enabled", return_value=True):
            assert auth_mod.cached_is_auth_enabled() is True  # cache now holds True
        # Admin re-enables -> clear so the next request re-reads immediately.
        auth_mod.note_auth_enabled_changed(True)
        with patch("api.middleware.auth.is_auth_enabled", return_value=True) as m:
            assert auth_mod.cached_is_auth_enabled() is True
            assert m.call_count == 1  # re-read after invalidation (not a stale hit)

    def test_disable_does_not_invalidate(self):
        """Fail-safe: disabling must NOT clear the cached True (auth keeps enforcing
        until the TTL) — consistent with the never-disable-auth policy."""
        from api.middleware import auth as auth_mod

        auth_mod.reset_auth_enabled_cache()
        with patch("api.middleware.auth.is_auth_enabled", return_value=True):
            assert auth_mod.cached_is_auth_enabled() is True  # cache holds True
        # Admin disables the flag; the cache must retain True (no invalidation).
        auth_mod.note_auth_enabled_changed(False)
        with patch("api.middleware.auth.is_auth_enabled", return_value=False) as m:
            assert auth_mod.cached_is_auth_enabled() is True  # still enforcing
            assert m.call_count == 0  # served from the retained cache, DB not hit
