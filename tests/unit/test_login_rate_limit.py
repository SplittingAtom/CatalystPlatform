"""Unit tests for login rate limiting and account lockout (CR-006).

Tests cover:
- InMemoryLockoutTracker: progressive lockout, reset, case-insensitivity
- ValkeyLockoutTracker: fallback to in-memory when Valkey unavailable
- Login endpoint integration: rate limit 429, lockout 429 with Retry-After,
  successful login resets counter, audit methods called
"""

import time
from unittest.mock import AsyncMock, MagicMock, patch, PropertyMock
from uuid import UUID

import pytest

from api.routes.auth import (
    InMemoryLockoutTracker,
    ValkeyLockoutTracker,
    _lockout_duration,
    _LOCKOUT_THRESHOLDS,
)


# ===========================================================================
# _lockout_duration helper
# ===========================================================================


class TestLockoutDuration:
    def test_no_lockout_below_threshold(self):
        assert _lockout_duration(0) == 0
        assert _lockout_duration(4) == 0

    def test_lockout_at_5_failures(self):
        assert _lockout_duration(5) == 60

    def test_lockout_at_10_failures(self):
        assert _lockout_duration(10) == 300

    def test_lockout_at_20_failures(self):
        assert _lockout_duration(20) == 3600

    def test_lockout_above_max_threshold(self):
        assert _lockout_duration(100) == 3600


# ===========================================================================
# InMemoryLockoutTracker
# ===========================================================================


class TestInMemoryLockoutTracker:
    def test_no_lockout_initially(self):
        tracker = InMemoryLockoutTracker()
        assert tracker.check_lockout("user@example.com") is None

    def test_no_lockout_under_threshold(self):
        tracker = InMemoryLockoutTracker()
        for _ in range(4):
            tracker.record_failure("user@example.com")
        assert tracker.check_lockout("user@example.com") is None

    def test_lockout_at_5_failures(self):
        tracker = InMemoryLockoutTracker()
        for _ in range(5):
            tracker.record_failure("user@example.com")
        retry_after = tracker.check_lockout("user@example.com")
        assert retry_after is not None
        assert 0 < retry_after <= 60

    def test_lockout_at_10_failures(self):
        tracker = InMemoryLockoutTracker()
        for _ in range(10):
            tracker.record_failure("user@example.com")
        retry_after = tracker.check_lockout("user@example.com")
        assert retry_after is not None
        assert retry_after > 60  # Should be ~300

    def test_lockout_at_20_failures(self):
        tracker = InMemoryLockoutTracker()
        for _ in range(20):
            tracker.record_failure("user@example.com")
        retry_after = tracker.check_lockout("user@example.com")
        assert retry_after is not None
        assert retry_after > 300  # Should be ~3600

    def test_reset_clears_lockout(self):
        tracker = InMemoryLockoutTracker()
        for _ in range(5):
            tracker.record_failure("user@example.com")
        assert tracker.check_lockout("user@example.com") is not None
        tracker.reset("user@example.com")
        assert tracker.check_lockout("user@example.com") is None

    def test_case_insensitive_emails(self):
        tracker = InMemoryLockoutTracker()
        for _ in range(5):
            tracker.record_failure("User@Example.COM")
        assert tracker.check_lockout("user@example.com") is not None

    def test_independent_per_email(self):
        tracker = InMemoryLockoutTracker()
        for _ in range(5):
            tracker.record_failure("alice@example.com")
        assert tracker.check_lockout("alice@example.com") is not None
        assert tracker.check_lockout("bob@example.com") is None

    def test_lockout_expires(self):
        tracker = InMemoryLockoutTracker()
        for _ in range(5):
            tracker.record_failure("user@example.com")
        # Manually set lock to the past
        key = "user@example.com"
        failures, _ = tracker._state[key]
        tracker._state[key] = (failures, time.time() - 1)
        assert tracker.check_lockout("user@example.com") is None

    def test_reset_nonexistent_email_is_noop(self):
        tracker = InMemoryLockoutTracker()
        tracker.reset("nobody@example.com")  # Should not raise


# ===========================================================================
# ValkeyLockoutTracker
# ===========================================================================


class TestValkeyLockoutTracker:
    def test_fallback_to_memory_when_valkey_unavailable(self):
        """When Valkey is not available, should fall back to InMemoryLockoutTracker."""
        tracker = ValkeyLockoutTracker()

        mock_client = MagicMock()
        mock_client.is_available.return_value = False

        with patch("core.valkey_client.get_valkey_client", return_value=mock_client):
            # record_failure should use fallback
            for _ in range(5):
                tracker.record_failure("user@example.com")
            retry_after = tracker.check_lockout("user@example.com")
            # Fallback tracker should have recorded the failures
            assert tracker._fallback.check_lockout("user@example.com") is not None

    def test_check_lockout_returns_ttl_from_valkey(self):
        tracker = ValkeyLockoutTracker()

        mock_valkey = MagicMock()
        mock_valkey.is_available.return_value = True
        mock_inner = MagicMock()
        mock_inner.ttl.return_value = 42
        mock_valkey.client = mock_inner

        with patch("core.valkey_client.get_valkey_client", return_value=mock_valkey):
            assert tracker.check_lockout("user@test.com") == 42

    def test_check_lockout_returns_none_when_no_lock(self):
        tracker = ValkeyLockoutTracker()

        mock_valkey = MagicMock()
        mock_valkey.is_available.return_value = True
        mock_inner = MagicMock()
        mock_inner.ttl.return_value = -2  # Key doesn't exist
        mock_valkey.client = mock_inner

        with patch("core.valkey_client.get_valkey_client", return_value=mock_valkey):
            assert tracker.check_lockout("user@test.com") is None

    def test_record_failure_calls_eval_script(self):
        tracker = ValkeyLockoutTracker()

        mock_valkey = MagicMock()
        mock_valkey.is_available.return_value = True
        mock_inner = MagicMock()
        mock_inner.eval.return_value = [5, 60]
        mock_valkey.client = mock_inner

        with patch("core.valkey_client.get_valkey_client", return_value=mock_valkey):
            tracker.record_failure("user@test.com")
            mock_inner.eval.assert_called_once()
            call_args = mock_inner.eval.call_args
            # Should pass 2 keys (failures + lock) and failures_ttl
            assert call_args[0][1] == 2  # numkeys
            assert "login_lockout:failures:user@test.com" in call_args[0][2]
            assert "login_lockout:lock:user@test.com" in call_args[0][3]

    def test_reset_deletes_valkey_keys(self):
        tracker = ValkeyLockoutTracker()

        mock_valkey = MagicMock()
        mock_valkey.is_available.return_value = True
        mock_valkey.delete.return_value = 2

        with patch("core.valkey_client.get_valkey_client", return_value=mock_valkey):
            tracker.reset("user@test.com")
            mock_valkey.delete.assert_called_once_with(
                "login_lockout:failures:user@test.com",
                "login_lockout:lock:user@test.com",
            )

    def test_record_failure_exception_falls_back(self):
        tracker = ValkeyLockoutTracker()

        mock_valkey = MagicMock()
        mock_valkey.is_available.return_value = True
        mock_inner = MagicMock()
        mock_inner.eval.side_effect = Exception("connection lost")
        mock_valkey.client = mock_inner

        with patch("core.valkey_client.get_valkey_client", return_value=mock_valkey):
            # Should not raise, uses fallback
            tracker.record_failure("user@test.com")
            # Fallback should have the failure recorded
            assert tracker._fallback._state.get("user@test.com") is not None


# ===========================================================================
# Login endpoint integration
# ===========================================================================


def _make_mock_request(ip: str = "1.2.3.4", user_agent: str = "test") -> MagicMock:
    """Create a mock FastAPI Request object."""
    mock = MagicMock()
    mock.client.host = ip
    headers = MagicMock()
    headers.get = MagicMock(side_effect=lambda key, default=None: {
        "User-Agent": user_agent,
    }.get(key, default))
    mock.headers = headers
    return mock


class TestCheckLoginRateLimit:
    """Test the _check_login_rate_limit function."""

    def test_allows_first_requests(self):
        """First few requests should be allowed."""
        from api.routes.auth import _check_login_rate_limit
        import api.routes.auth as auth_module

        # Use a fresh in-memory limiter
        from api.middleware.rate_limit import SlidingWindowRateLimiter
        auth_module._login_rate_limiter = SlidingWindowRateLimiter(
            requests_per_minute=5, requests_per_hour=60,
        )
        try:
            # First 5 should pass (each uses email + IP = 2 checks per call,
            # but email and IP use separate keys)
            for _ in range(5):
                _check_login_rate_limit("fresh@test.com", "10.0.0.1")
        finally:
            auth_module._login_rate_limiter = None

    def test_blocks_after_limit_exceeded(self):
        """Should raise 429 after exceeding per-email limit."""
        from api.routes.auth import _check_login_rate_limit
        import api.routes.auth as auth_module
        from fastapi import HTTPException

        from api.middleware.rate_limit import SlidingWindowRateLimiter
        auth_module._login_rate_limiter = SlidingWindowRateLimiter(
            requests_per_minute=5, requests_per_hour=60,
        )
        try:
            email = "ratelimited@test.com"
            for _ in range(5):
                _check_login_rate_limit(email, "10.0.0.2")
            with pytest.raises(HTTPException) as exc_info:
                _check_login_rate_limit(email, "10.0.0.2")
            assert exc_info.value.status_code == 429
        finally:
            auth_module._login_rate_limiter = None


class TestCheckLockout:
    """Test the _check_lockout function."""

    def test_no_lockout_initially(self):
        from api.routes.auth import _check_lockout
        import api.routes.auth as auth_module

        auth_module._lockout_tracker = InMemoryLockoutTracker()
        try:
            _check_lockout("clean@test.com")  # Should not raise
        finally:
            auth_module._lockout_tracker = None

    def test_raises_429_when_locked(self):
        from api.routes.auth import _check_lockout
        from fastapi import HTTPException
        import api.routes.auth as auth_module

        tracker = InMemoryLockoutTracker()
        for _ in range(5):
            tracker.record_failure("locked@test.com")

        auth_module._lockout_tracker = tracker
        try:
            with pytest.raises(HTTPException) as exc_info:
                _check_lockout("locked@test.com")
            assert exc_info.value.status_code == 429
            assert "Retry-After" in exc_info.value.headers
        finally:
            auth_module._lockout_tracker = None


def _make_async_httpx_client(mock_response):
    """Create a properly mocked async httpx client."""
    mock_async_client = MagicMock()
    mock_async_client.__aenter__ = AsyncMock(return_value=mock_async_client)
    mock_async_client.__aexit__ = AsyncMock(return_value=False)
    mock_async_client.post = AsyncMock(return_value=mock_response)
    return mock_async_client


class TestLoginEndpointIntegration:
    """Integration tests for the login handler with rate limiting and lockout."""

    @patch("api.routes.auth.get_app_db_uri", return_value=None)
    @patch("api.routes.auth.is_auth_enabled", return_value=True)
    @patch("api.routes.auth.get_settings")
    @patch("httpx.AsyncClient")
    @pytest.mark.asyncio
    async def test_successful_login_resets_lockout(
        self, mock_client_cls, mock_settings, mock_auth_enabled, mock_db_uri,
    ):
        """Successful login should reset the lockout tracker."""
        import api.routes.auth as auth_module
        from api.routes.auth import login, LoginRequest

        tracker = InMemoryLockoutTracker()
        for _ in range(4):
            tracker.record_failure("user@test.com")
        auth_module._lockout_tracker = tracker
        from api.middleware.rate_limit import SlidingWindowRateLimiter
        auth_module._login_rate_limiter = SlidingWindowRateLimiter(
            requests_per_minute=5, requests_per_hour=60,
        )

        mock_settings.return_value.auth.supabase_url = "http://gotrue:9999"
        mock_settings.return_value.auth.supabase_anon_key = "anon"

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "user": {"id": "abc-123"},
            "access_token": "tok",
        }
        mock_client_cls.return_value = _make_async_httpx_client(mock_response)
        http_request = _make_mock_request()

        try:
            login_req = LoginRequest(email="user@test.com", password="pass")
            with patch("api.routes.auth.publish_auth_event", create=True):
                resp = await login(login_req, http_request)
            assert resp.status_code == 200
            assert tracker.check_lockout("user@test.com") is None
        finally:
            auth_module._login_rate_limiter = None
            auth_module._lockout_tracker = None

    @patch("api.routes.auth.get_app_db_uri", return_value=None)
    @patch("api.routes.auth.is_auth_enabled", return_value=True)
    @patch("api.routes.auth.get_settings")
    @patch("httpx.AsyncClient")
    @pytest.mark.asyncio
    async def test_failed_login_increments_lockout(
        self, mock_client_cls, mock_settings, mock_auth_enabled, mock_db_uri,
    ):
        """Failed login should increment the lockout counter."""
        import api.routes.auth as auth_module
        from api.routes.auth import login, LoginRequest

        tracker = InMemoryLockoutTracker()
        auth_module._lockout_tracker = tracker
        from api.middleware.rate_limit import SlidingWindowRateLimiter
        auth_module._login_rate_limiter = SlidingWindowRateLimiter(
            requests_per_minute=10, requests_per_hour=60,
        )

        mock_settings.return_value.auth.supabase_url = "http://gotrue:9999"
        mock_settings.return_value.auth.supabase_anon_key = "anon"

        mock_response = MagicMock()
        mock_response.status_code = 400
        mock_response.json.return_value = {
            "error": "invalid_grant",
            "error_description": "Invalid login credentials",
        }
        mock_client_cls.return_value = _make_async_httpx_client(mock_response)
        http_request = _make_mock_request()

        try:
            login_req = LoginRequest(email="user@test.com", password="wrong")
            for _ in range(5):
                await login(login_req, http_request)
            assert tracker.check_lockout("user@test.com") is not None
        finally:
            auth_module._login_rate_limiter = None
            auth_module._lockout_tracker = None

    @patch("api.routes.auth.is_auth_enabled", return_value=True)
    @pytest.mark.asyncio
    async def test_locked_account_returns_429(self, mock_auth_enabled):
        """A locked account should get 429 before even hitting GoTrue."""
        import api.routes.auth as auth_module
        from api.routes.auth import login, LoginRequest
        from fastapi import HTTPException

        tracker = InMemoryLockoutTracker()
        for _ in range(5):
            tracker.record_failure("locked@test.com")
        auth_module._lockout_tracker = tracker
        from api.middleware.rate_limit import SlidingWindowRateLimiter
        auth_module._login_rate_limiter = SlidingWindowRateLimiter(
            requests_per_minute=5, requests_per_hour=60,
        )

        http_request = _make_mock_request()

        try:
            login_req = LoginRequest(email="locked@test.com", password="any")
            with pytest.raises(HTTPException) as exc_info:
                await login(login_req, http_request)
            assert exc_info.value.status_code == 429
            assert "Retry-After" in exc_info.value.headers
        finally:
            auth_module._login_rate_limiter = None
            auth_module._lockout_tracker = None

    @patch("api.routes.auth.get_app_db_uri", return_value="postgresql://test")
    @patch("api.routes.auth.is_auth_enabled", return_value=True)
    @patch("api.routes.auth.get_settings")
    @patch("httpx.AsyncClient")
    @pytest.mark.asyncio
    async def test_audit_methods_called_on_failure(
        self, mock_client_cls, mock_settings, mock_auth_enabled, mock_db_uri,
    ):
        """log_login_failure should be called on failed login."""
        import api.routes.auth as auth_module
        from api.routes.auth import login, LoginRequest

        tracker = InMemoryLockoutTracker()
        auth_module._lockout_tracker = tracker
        from api.middleware.rate_limit import SlidingWindowRateLimiter
        auth_module._login_rate_limiter = SlidingWindowRateLimiter(
            requests_per_minute=10, requests_per_hour=60,
        )

        mock_settings.return_value.auth.supabase_url = "http://gotrue:9999"
        mock_settings.return_value.auth.supabase_anon_key = "anon"

        mock_response = MagicMock()
        mock_response.status_code = 400
        mock_response.json.return_value = {
            "error": "invalid_grant",
            "error_description": "Invalid login credentials",
        }
        mock_client_cls.return_value = _make_async_httpx_client(mock_response)
        http_request = _make_mock_request()

        try:
            with patch("core.auth_repository.AuthRepository") as mock_repo_cls:
                mock_repo = MagicMock()
                mock_repo_cls.return_value = mock_repo
                login_req = LoginRequest(email="user@test.com", password="wrong")
                await login(login_req, http_request)
                mock_repo.log_login_failure.assert_called_once()
                call_kwargs = mock_repo.log_login_failure.call_args
                assert call_kwargs[1]["email"] == "user@test.com"
        finally:
            auth_module._login_rate_limiter = None
            auth_module._lockout_tracker = None

    @patch("api.routes.auth.get_app_db_uri", return_value="postgresql://test")
    @patch("api.routes.auth.is_auth_enabled", return_value=True)
    @patch("api.routes.auth.get_settings")
    @patch("httpx.AsyncClient")
    @pytest.mark.asyncio
    async def test_audit_methods_called_on_success(
        self, mock_client_cls, mock_settings, mock_auth_enabled, mock_db_uri,
    ):
        """log_login_success should be called on successful login."""
        import api.routes.auth as auth_module
        from api.routes.auth import login, LoginRequest

        tracker = InMemoryLockoutTracker()
        auth_module._lockout_tracker = tracker
        from api.middleware.rate_limit import SlidingWindowRateLimiter
        auth_module._login_rate_limiter = SlidingWindowRateLimiter(
            requests_per_minute=10, requests_per_hour=60,
        )

        mock_settings.return_value.auth.supabase_url = "http://gotrue:9999"
        mock_settings.return_value.auth.supabase_anon_key = "anon"

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "user": {"id": "00000000-0000-0000-0000-000000000001"},
            "access_token": "tok",
        }
        mock_client_cls.return_value = _make_async_httpx_client(mock_response)
        http_request = _make_mock_request()

        try:
            with patch("core.auth_repository.AuthRepository") as mock_repo_cls:
                mock_repo = MagicMock()
                mock_repo_cls.return_value = mock_repo
                login_req = LoginRequest(email="user@test.com", password="pass")
                with patch("api.routes.auth.publish_auth_event", create=True):
                    await login(login_req, http_request)
                mock_repo.log_login_success.assert_called_once()
                call_kwargs = mock_repo.log_login_success.call_args
                assert call_kwargs[1]["user_id"] == UUID(
                    "00000000-0000-0000-0000-000000000001"
                )
        finally:
            auth_module._login_rate_limiter = None
            auth_module._lockout_tracker = None


class TestGetClientIp:
    def test_from_x_forwarded_for(self, monkeypatch):
        monkeypatch.setenv("EDGE_PROXY_SECRET", "edge-secret")
        from api.routes.auth import _get_client_ip
        mock_req = MagicMock()
        headers = MagicMock()
        headers.get = MagicMock(side_effect=lambda key, default=None: {
            "X-Forwarded-For": "198.51.100.9, 203.0.113.1",
            "X-Catalyst-Edge": "edge-secret",
        }.get(key, default))
        mock_req.headers = headers
        mock_req.client.host = "127.0.0.1"
        assert _get_client_ip(mock_req) == "203.0.113.1"

    def test_xff_ignored_without_trusted_proxy(self, monkeypatch):
        monkeypatch.delenv("EDGE_PROXY_SECRET", raising=False)
        from api.routes.auth import _get_client_ip
        mock_req = MagicMock()
        mock_req.headers = {"X-Forwarded-For": "203.0.113.1"}
        mock_req.client.host = "10.42.4.9"
        assert _get_client_ip(mock_req) == "10.42.4.9"

    def test_from_client_host(self):
        from api.routes.auth import _get_client_ip
        mock_req = MagicMock()
        headers = MagicMock()
        headers.get = MagicMock(return_value=None)
        mock_req.headers = headers
        mock_req.client.host = "192.168.1.10"
        assert _get_client_ip(mock_req) == "192.168.1.10"

    def test_no_client(self):
        from api.routes.auth import _get_client_ip
        mock_req = MagicMock()
        headers = MagicMock()
        headers.get = MagicMock(return_value=None)
        mock_req.headers = headers
        mock_req.client = None
        assert _get_client_ip(mock_req) == "unknown"
