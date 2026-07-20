"""Env-var input validation (WS spec 2e20b90c)."""

import pytest

from core.compute import env_validation
from core.compute.env_errors import EnvValidationError, ReservedKeyError
from models.env_vars import EnvScopeLevel


@pytest.mark.parametrize("key", ["FOO", "_BAR", "A1_b", "x", "MY_TOKEN_2"])
def test_valid_keys_pass(key):
    env_validation.validate_key(key, max_len=128)


@pytest.mark.parametrize("key", ["1FOO", "FOO-BAR", "FOO BAR", "FOO.BAR", ""])
def test_invalid_grammar_rejected(key):
    with pytest.raises(EnvValidationError):
        env_validation.validate_key(key, max_len=128)


def test_key_too_long_rejected():
    with pytest.raises(EnvValidationError):
        env_validation.validate_key("A" * 10, max_len=5)


@pytest.mark.parametrize("key", ["CATALYST_X", "OPENAI_API_KEY", "ANTHROPIC_BASE_URL"])
def test_reserved_keys_rejected_422(key):
    with pytest.raises(ReservedKeyError):
        env_validation.validate_key(key, max_len=128)


def test_empty_string_value_is_valid():
    env_validation.validate_value("", max_bytes=100)  # no raise


def test_newlines_allowed_for_pem():
    pem = "-----BEGIN-----\nabc\n-----END-----\n"
    env_validation.validate_value(pem, max_bytes=100)


def test_nul_byte_rejected():
    with pytest.raises(EnvValidationError):
        env_validation.validate_value("a\x00b", max_bytes=100)


def test_value_too_large_rejected():
    with pytest.raises(EnvValidationError):
        env_validation.validate_value("x" * 50, max_bytes=10)


def test_multibyte_counted_in_bytes_not_chars():
    # 'é' is 2 UTF-8 bytes; 6 of them = 12 bytes > 10
    with pytest.raises(EnvValidationError):
        env_validation.validate_value("é" * 6, max_bytes=10)


def test_scope_ref_platform_must_be_empty():
    assert env_validation.normalize_scope_ref(EnvScopeLevel.PLATFORM, None) is None
    assert env_validation.normalize_scope_ref(EnvScopeLevel.PLATFORM, "") is None
    with pytest.raises(EnvValidationError):
        env_validation.normalize_scope_ref(EnvScopeLevel.PLATFORM, "acme")


def test_scope_ref_workspace_is_a_slug():
    assert env_validation.normalize_scope_ref(EnvScopeLevel.WORKSPACE, "acme") == "acme"
    with pytest.raises(EnvValidationError):
        env_validation.normalize_scope_ref(EnvScopeLevel.WORKSPACE, "acme/web")
    with pytest.raises(EnvValidationError):
        env_validation.normalize_scope_ref(EnvScopeLevel.WORKSPACE, "")


def test_scope_ref_project_is_ws_slash_proj():
    assert env_validation.normalize_scope_ref(EnvScopeLevel.PROJECT, "acme/web") == "acme/web"
    for bad in ["acme", "acme/", "/web", "a/b/c", ""]:
        with pytest.raises(EnvValidationError):
            env_validation.normalize_scope_ref(EnvScopeLevel.PROJECT, bad)
