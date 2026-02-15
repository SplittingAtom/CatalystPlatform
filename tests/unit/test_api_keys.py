"""Unit tests for core/api_keys.py — API key generation & verification."""

from unittest.mock import MagicMock, patch

import pytest

from core.api_keys import (
    PERSONAL_KEY_PREFIX,
    SERVICE_KEY_PREFIX,
    extract_key_prefix,
    generate_api_key,
    generate_personal_api_key,
    is_personal_key,
    is_service_key,
    is_valid_key_format,
    mask_api_key,
    verify_api_key,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _mock_auth_config():
    """Mock get_auth_config for all tests in this module."""
    cfg = MagicMock()
    cfg.api_key_prefix = "sk_live_"
    with patch("core.api_keys.get_auth_config", return_value=cfg):
        yield cfg


# ===========================================================================
# TestGenerateApiKey
# ===========================================================================


class TestGenerateApiKey:
    def test_returns_three_tuple(self):
        full_key, prefix, key_hash = generate_api_key()
        assert isinstance(full_key, str)
        assert isinstance(prefix, str)
        assert isinstance(key_hash, str)

    def test_full_key_starts_with_prefix(self):
        full_key, _prefix, _hash = generate_api_key()
        assert full_key.startswith(SERVICE_KEY_PREFIX)

    def test_display_prefix_is_first_12_chars_of_random(self):
        full_key, prefix, _hash = generate_api_key()
        random_part = full_key[len(SERVICE_KEY_PREFIX):]
        expected_prefix = f"{SERVICE_KEY_PREFIX}{random_part[:12]}"
        assert prefix == expected_prefix

    def test_hash_is_valid_bcrypt(self):
        _full, _prefix, key_hash = generate_api_key()
        assert key_hash.startswith("$2b$") or key_hash.startswith("$2a$")

    def test_two_calls_produce_different_keys(self):
        key_a, _, _ = generate_api_key()
        key_b, _, _ = generate_api_key()
        assert key_a != key_b

    def test_custom_prefix(self):
        full_key, prefix, _hash = generate_api_key(prefix="custom_")
        assert full_key.startswith("custom_")
        assert prefix.startswith("custom_")


# ===========================================================================
# TestGeneratePersonalApiKey
# ===========================================================================


class TestGeneratePersonalApiKey:
    def test_uses_personal_prefix(self):
        full_key, prefix, _hash = generate_personal_api_key()
        assert full_key.startswith(PERSONAL_KEY_PREFIX)
        assert prefix.startswith(PERSONAL_KEY_PREFIX)

    def test_returns_valid_format(self):
        full_key, _prefix, _hash = generate_personal_api_key()
        assert is_valid_key_format(full_key) is True


# ===========================================================================
# TestVerifyApiKey
# ===========================================================================


class TestVerifyApiKey:
    def test_correct_key_verifies(self):
        full_key, _prefix, key_hash = generate_api_key()
        assert verify_api_key(full_key, key_hash) is True

    def test_wrong_key_fails(self):
        _full, _prefix, key_hash = generate_api_key()
        assert verify_api_key("sk_live_wrongkey", key_hash) is False

    def test_invalid_hash_returns_false(self):
        assert verify_api_key("sk_live_somekey", "not-a-bcrypt-hash") is False


# ===========================================================================
# TestExtractKeyPrefix
# ===========================================================================


class TestExtractKeyPrefix:
    def test_personal_key_prefix(self):
        key = f"{PERSONAL_KEY_PREFIX}abcdefghijklmnopqrstuvwxyz123456"
        result = extract_key_prefix(key)
        assert result == f"{PERSONAL_KEY_PREFIX}abcdefghijkl"

    def test_service_key_prefix(self):
        key = f"{SERVICE_KEY_PREFIX}abcdefghijklmnopqrstuvwxyz123456"
        result = extract_key_prefix(key)
        assert result == f"{SERVICE_KEY_PREFIX}abcdefghijkl"

    def test_unknown_format_fallback(self):
        key = "unknown_prefix_1234567890abcdefgh"
        result = extract_key_prefix(key)
        assert result == key[:20]


# ===========================================================================
# TestIsValidKeyFormat
# ===========================================================================


class TestIsValidKeyFormat:
    def test_valid_service_key(self):
        full_key, _, _ = generate_api_key()
        assert is_valid_key_format(full_key) is True

    def test_valid_personal_key(self):
        full_key, _, _ = generate_personal_api_key()
        assert is_valid_key_format(full_key) is True

    def test_too_short_key(self):
        assert is_valid_key_format("sk_live_short") is False

    def test_wrong_prefix(self):
        assert is_valid_key_format("xx_live_" + "a" * 40) is False


# ===========================================================================
# TestIsPersonalKey / TestIsServiceKey
# ===========================================================================


class TestIsPersonalKey:
    def test_personal_key_detected(self):
        assert is_personal_key("pk_live_abc123") is True

    def test_service_key_not_personal(self):
        assert is_personal_key("sk_live_abc123") is False


class TestIsServiceKey:
    def test_service_key_detected(self):
        assert is_service_key("sk_live_abc123") is True

    def test_personal_key_not_service(self):
        assert is_service_key("pk_live_abc123") is False


# ===========================================================================
# TestMaskApiKey
# ===========================================================================


class TestMaskApiKey:
    def test_service_key_masking(self):
        key = "sk_live_abcdefghijklmnopqrstuvwxyz"
        masked = mask_api_key(key)
        assert masked.startswith("sk_live_abcd")
        assert masked.endswith("wxyz")
        assert "..." in masked

    def test_personal_key_masking(self):
        key = "pk_live_abcdefghijklmnopqrstuvwxyz"
        masked = mask_api_key(key)
        assert masked.startswith("pk_live_abcd")
        assert masked.endswith("wxyz")
        assert "..." in masked

    def test_short_key_handled(self):
        key = "shortkey12345678"
        masked = mask_api_key(key)
        assert masked == "shor...5678"
