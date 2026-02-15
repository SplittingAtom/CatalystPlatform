"""Unit tests for webhook signature verification security."""

import hashlib
import hmac
from unittest.mock import MagicMock, patch

import pytest
from starlette.requests import Request


def _make_request(signature: str = None) -> Request:
    """Create a mock request with optional webhook signature header."""
    headers = []
    if signature:
        headers.append((b"x-webhook-signature", signature.encode()))
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/auth/webhook/password-changed",
        "headers": headers,
    }
    return Request(scope)


class TestWebhookSecurity:
    """Test _verify_webhook_signature behavior."""

    @patch("api.routes.auth.is_auth_enabled", return_value=True)
    @patch("api.routes.auth.get_settings")
    def test_auth_on_no_secret_rejects(self, mock_settings, mock_auth):
        """When auth is enabled and no webhook secret configured, reject."""
        settings = MagicMock()
        settings.auth.webhook_secret = None
        mock_settings.return_value = settings

        from api.routes.auth import _verify_webhook_signature
        request = _make_request()
        assert _verify_webhook_signature(request, b"{}") is False

    @patch("api.routes.auth.is_auth_enabled", return_value=False)
    @patch("api.routes.auth.get_settings")
    def test_auth_off_no_secret_allows(self, mock_settings, mock_auth):
        """When auth is disabled and no secret, allow unsigned (dev mode)."""
        settings = MagicMock()
        settings.auth.webhook_secret = None
        mock_settings.return_value = settings

        from api.routes.auth import _verify_webhook_signature
        request = _make_request()
        assert _verify_webhook_signature(request, b"{}") is True

    @patch("api.routes.auth.get_settings")
    def test_valid_hmac_accepted(self, mock_settings):
        """Valid HMAC signature is accepted."""
        secret = "test-webhook-secret"
        settings = MagicMock()
        settings.auth.webhook_secret = secret
        mock_settings.return_value = settings

        body = b'{"user_id": "abc123"}'
        expected_sig = hmac.new(
            secret.encode(), body, hashlib.sha256
        ).hexdigest()

        from api.routes.auth import _verify_webhook_signature
        request = _make_request(signature=expected_sig)
        assert _verify_webhook_signature(request, body) is True

    @patch("api.routes.auth.get_settings")
    def test_invalid_hmac_rejected(self, mock_settings):
        """Invalid HMAC signature is rejected."""
        settings = MagicMock()
        settings.auth.webhook_secret = "test-webhook-secret"
        mock_settings.return_value = settings

        from api.routes.auth import _verify_webhook_signature
        request = _make_request(signature="invalid-signature")
        assert _verify_webhook_signature(request, b"{}") is False

    @patch("api.routes.auth.get_settings")
    def test_missing_signature_header_rejected(self, mock_settings):
        """Missing X-Webhook-Signature header is rejected when secret configured."""
        settings = MagicMock()
        settings.auth.webhook_secret = "test-webhook-secret"
        mock_settings.return_value = settings

        from api.routes.auth import _verify_webhook_signature
        request = _make_request(signature=None)
        assert _verify_webhook_signature(request, b"{}") is False
