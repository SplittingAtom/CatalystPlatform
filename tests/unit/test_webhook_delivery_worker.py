"""Unit tests for core/webhook_delivery_worker.py — daemon thread + delivery logic."""

import hashlib
import hmac
import json
import threading
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from core.webhook_delivery_worker import (
    MAX_RETRIES,
    RETRY_BACKOFF,
    _compute_signature,
    _deliver_single,
    _handle_failure,
    start_webhook_delivery_worker,
    stop_webhook_delivery_worker,
)


# ===========================================================================
# Lifecycle
# ===========================================================================


class TestLifecycle:
    def setup_method(self):
        """Ensure clean state before each test."""
        import core.webhook_delivery_worker as mod
        mod._stop_event = None
        mod._thread = None

    def teardown_method(self):
        stop_webhook_delivery_worker()

    def test_start_creates_thread(self):
        barrier = threading.Event()

        original_loop = None

        def blocking_loop(interval_seconds, stop_event):
            barrier.set()
            stop_event.wait()

        with patch("core.webhook_delivery_worker._delivery_loop", side_effect=blocking_loop):
            start_webhook_delivery_worker(interval_seconds=1)
            barrier.wait(timeout=2)
            import core.webhook_delivery_worker as mod
            assert mod._thread is not None
            assert mod._thread.is_alive()
            assert mod._stop_event is not None

    def test_stop_when_not_running(self):
        # Should not raise
        stop_webhook_delivery_worker()

    def test_stop_clears_state(self):
        barrier = threading.Event()

        def blocking_loop(interval_seconds, stop_event):
            barrier.set()
            stop_event.wait()

        with patch("core.webhook_delivery_worker._delivery_loop", side_effect=blocking_loop):
            start_webhook_delivery_worker(interval_seconds=1)
            barrier.wait(timeout=2)
            stop_webhook_delivery_worker()
            import core.webhook_delivery_worker as mod
            assert mod._thread is None
            assert mod._stop_event is None


# ===========================================================================
# _compute_signature
# ===========================================================================


class TestComputeSignature:
    def test_correct_hmac_sha256(self):
        payload = b'{"event": "test"}'
        secret = "my-secret"
        expected = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
        assert _compute_signature(payload, secret) == expected

    def test_different_secret_different_signature(self):
        payload = b'{"event": "test"}'
        sig1 = _compute_signature(payload, "secret-a")
        sig2 = _compute_signature(payload, "secret-b")
        assert sig1 != sig2


# ===========================================================================
# _deliver_single
# ===========================================================================


class TestDeliverSingle:
    def _make_delivery(self, **overrides):
        defaults = {
            "id": uuid4(),
            "webhook_url": "https://example.com/hook",
            "webhook_secret": "test-secret",
            "payload": {"event_type": "table.created"},
            "event_type": "table.created",
            "event_id": "1-0",
            "attempts": 0,
        }
        defaults.update(overrides)
        return defaults

    @patch("core.event_subscription_repository.EventSubscriptionRepository")
    @patch("config.settings.get_app_db_uri", return_value="postgresql://test")
    def test_success_2xx(self, mock_uri, mock_repo_cls):
        repo = MagicMock()
        mock_repo_cls.return_value = repo

        mock_response = MagicMock()
        mock_response.status_code = 200

        mock_client = MagicMock()
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_client.post.return_value = mock_response

        with patch("httpx.Client", return_value=mock_client):
            _deliver_single(self._make_delivery())

        repo.update_delivery_status.assert_called_once()
        call_args = repo.update_delivery_status.call_args
        assert call_args[0][1] == "delivered"

    @patch("core.event_subscription_repository.EventSubscriptionRepository")
    @patch("config.settings.get_app_db_uri", return_value="postgresql://test")
    def test_failure_4xx(self, mock_uri, mock_repo_cls):
        repo = MagicMock()
        mock_repo_cls.return_value = repo

        mock_response = MagicMock()
        mock_response.status_code = 400

        mock_client = MagicMock()
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_client.post.return_value = mock_response

        with patch("httpx.Client", return_value=mock_client):
            _deliver_single(self._make_delivery())

        # Should call _handle_failure which calls mark_delivery_retry (attempts=0 < MAX_RETRIES-1)
        repo.mark_delivery_retry.assert_called_once()

    @patch("core.event_subscription_repository.EventSubscriptionRepository")
    @patch("config.settings.get_app_db_uri", return_value="postgresql://test")
    def test_exception_handled(self, mock_uri, mock_repo_cls):
        repo = MagicMock()
        mock_repo_cls.return_value = repo

        mock_client = MagicMock()
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_client.post.side_effect = ConnectionError("network error")

        with patch("httpx.Client", return_value=mock_client):
            _deliver_single(self._make_delivery())

        repo.mark_delivery_retry.assert_called_once()

    @patch("core.event_subscription_repository.EventSubscriptionRepository")
    @patch("config.settings.get_app_db_uri", return_value="postgresql://test")
    def test_hmac_signature_in_headers(self, mock_uri, mock_repo_cls):
        mock_repo_cls.return_value = MagicMock()

        mock_response = MagicMock()
        mock_response.status_code = 200

        mock_client = MagicMock()
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_client.post.return_value = mock_response

        with patch("httpx.Client", return_value=mock_client):
            _deliver_single(self._make_delivery(webhook_secret="my-secret"))

        call_kwargs = mock_client.post.call_args
        headers = call_kwargs[1]["headers"]
        assert "X-Webhook-Signature" in headers

    @patch("core.event_subscription_repository.EventSubscriptionRepository")
    @patch("config.settings.get_app_db_uri", return_value="postgresql://test")
    def test_no_signature_when_secret_empty(self, mock_uri, mock_repo_cls):
        mock_repo_cls.return_value = MagicMock()

        mock_response = MagicMock()
        mock_response.status_code = 200

        mock_client = MagicMock()
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_client.post.return_value = mock_response

        with patch("httpx.Client", return_value=mock_client):
            _deliver_single(self._make_delivery(webhook_secret=""))

        call_kwargs = mock_client.post.call_args
        headers = call_kwargs[1]["headers"]
        assert "X-Webhook-Signature" not in headers


# ===========================================================================
# _handle_failure
# ===========================================================================


class TestHandleFailure:
    def test_retry_with_backoff(self):
        repo = MagicMock()
        delivery_id = uuid4()
        _handle_failure(repo, delivery_id, attempts=0, error_message="HTTP 500")
        repo.mark_delivery_retry.assert_called_once()

    def test_exhaustion_after_max_retries(self):
        repo = MagicMock()
        delivery_id = uuid4()
        _handle_failure(repo, delivery_id, attempts=MAX_RETRIES - 1, error_message="HTTP 500")
        repo.mark_delivery_exhausted.assert_called_once()
        repo.mark_delivery_retry.assert_not_called()

    def test_retry_not_called_at_max(self):
        repo = MagicMock()
        delivery_id = uuid4()
        _handle_failure(repo, delivery_id, attempts=MAX_RETRIES, error_message="HTTP 500")
        repo.mark_delivery_exhausted.assert_called_once()
