"""Unit tests for dev_super_admin_bypass strict mode."""

from unittest.mock import MagicMock, patch

import pytest


class TestDevSuperAdminBypass:
    """Test that dev_super_admin_bypass uses strict mode (fail-closed)."""

    @patch("config.settings.is_feature_enabled_strict")
    def test_returns_true_when_enabled(self, mock_strict):
        mock_strict.return_value = True
        from config.settings import is_dev_super_admin_bypass
        assert is_dev_super_admin_bypass() is True
        mock_strict.assert_called_once_with("dev_super_admin_bypass")

    @patch("config.settings.is_feature_enabled_strict")
    def test_returns_false_when_disabled(self, mock_strict):
        mock_strict.return_value = False
        from config.settings import is_dev_super_admin_bypass
        assert is_dev_super_admin_bypass() is False

    @patch("config.settings.is_feature_enabled_strict")
    def test_returns_false_when_db_unavailable(self, mock_strict):
        """When DB is unavailable, strict mode raises RuntimeError -> bypass returns False."""
        mock_strict.side_effect = RuntimeError("Database unavailable")
        from config.settings import is_dev_super_admin_bypass
        assert is_dev_super_admin_bypass() is False

    @patch("config.settings.is_feature_enabled_strict")
    def test_only_catches_runtime_error(self, mock_strict):
        """Non-RuntimeError exceptions propagate (not silently swallowed)."""
        mock_strict.side_effect = ValueError("Unexpected error")
        from config.settings import is_dev_super_admin_bypass
        with pytest.raises(ValueError):
            is_dev_super_admin_bypass()
