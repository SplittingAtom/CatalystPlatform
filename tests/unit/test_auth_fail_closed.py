"""Unit tests for is_auth_enabled() fail-closed behavior."""

import os
from unittest.mock import MagicMock, patch

import pytest


class TestAuthEnabled:
    """Test fail-closed behavior of is_auth_enabled()."""

    def _make_mock_loader(self, db_available: bool, flag_value: bool = True, raises: Exception = None):
        loader = MagicMock()
        loader.is_db_available.return_value = db_available
        if db_available:
            repo = MagicMock()
            if raises:
                repo.is_flag_enabled.side_effect = raises
            else:
                repo.is_flag_enabled.return_value = flag_value
            loader._repository = repo
        else:
            loader._repository = None
        return loader

    @patch("config.settings.get_hybrid_loader")
    def test_db_available_flag_enabled(self, mock_get_loader):
        """DB available and flag is True -> auth enabled."""
        mock_get_loader.return_value = self._make_mock_loader(
            db_available=True, flag_value=True
        )
        from config.settings import is_auth_enabled
        assert is_auth_enabled() is True

    @patch("config.settings.get_hybrid_loader")
    def test_db_available_flag_disabled(self, mock_get_loader):
        """DB available and flag is False -> auth disabled."""
        mock_get_loader.return_value = self._make_mock_loader(
            db_available=True, flag_value=False
        )
        from config.settings import is_auth_enabled
        assert is_auth_enabled() is False

    @patch("config.settings.get_hybrid_loader")
    def test_db_error_fails_closed(self, mock_get_loader):
        """DB available but query throws -> fail-closed (auth enabled)."""
        mock_get_loader.return_value = self._make_mock_loader(
            db_available=True, raises=Exception("connection lost")
        )
        from config.settings import is_auth_enabled
        assert is_auth_enabled() is True

    @patch.dict(os.environ, {"FEATURE_AUTH_ENABLED": "true"})
    @patch("config.settings.get_hybrid_loader")
    def test_no_db_env_var_true(self, mock_get_loader):
        """DB unavailable, env var set to true -> auth enabled."""
        mock_get_loader.return_value = self._make_mock_loader(db_available=False)
        from config.settings import is_auth_enabled
        assert is_auth_enabled() is True

    @patch.dict(os.environ, {"FEATURE_AUTH_ENABLED": "false"})
    @patch("config.settings.get_hybrid_loader")
    def test_no_db_env_var_false(self, mock_get_loader):
        """DB unavailable, env var set to false -> auth disabled."""
        mock_get_loader.return_value = self._make_mock_loader(db_available=False)
        from config.settings import is_auth_enabled
        assert is_auth_enabled() is False

    @patch.dict(os.environ, {}, clear=True)
    @patch("config.settings.get_hybrid_loader")
    def test_no_db_no_env_fails_closed(self, mock_get_loader):
        """DB unavailable, no env var -> fail-closed (auth enabled)."""
        mock_get_loader.return_value = self._make_mock_loader(db_available=False)
        # Need to remove FEATURE_AUTH_ENABLED if it exists
        os.environ.pop("FEATURE_AUTH_ENABLED", None)
        from config.settings import is_auth_enabled
        assert is_auth_enabled() is True
