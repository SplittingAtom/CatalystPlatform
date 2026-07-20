"""Reserved env-var registry (WS spec 2e20b90c) — the single source of
truth for system-injected names, read by BOTH the write-validator and the
resolver/effective view."""

import pytest

from core.compute import reserved_env


@pytest.mark.parametrize(
    "key",
    [
        "CATALYST_API_KEY",
        "CATALYST_API_URL",
        "CATALYST_ICEBERG_URI",
        "CATALYST_MODELS_URL",
        "CATALYST_ANYTHING_ELSE",  # whole prefix is reserved
        "OPENAI_BASE_URL",
        "OPENAI_API_KEY",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_AUTH_TOKEN",
    ],
)
def test_reserved_keys_are_reserved(key):
    assert reserved_env.is_reserved(key) is True
    assert reserved_env.reserved_reason(key)  # a non-empty reason string


@pytest.mark.parametrize(
    "key",
    ["MY_TOKEN", "DATABASE_URL", "OPENAI", "CATALYS_T", "openai_api_key"],
)
def test_non_reserved_keys_pass(key):
    # case-sensitive: a lowercased reserved name is NOT reserved
    assert reserved_env.is_reserved(key) is False
    assert reserved_env.reserved_reason(key) is None


def test_reason_names_the_registry():
    reason = reserved_env.reserved_reason("CATALYST_API_KEY")
    assert "reserved" in reason.lower()
    assert "CATALYST_" in reason


def test_system_tier_names_cover_all_injected_vars():
    names = set(reserved_env.system_tier_names())
    # every var the provisioner injects must be listed by name so the
    # effective view's system tier is complete
    assert {
        "WORKSPACE_SLUG",
        "WORKSPACE_ACCESS_TOKEN",
        "CATALYST_API_URL",
        "CATALYST_API_KEY",
        "CATALYST_ICEBERG_URI",
        "CATALYST_MODELS_URL",
        "OPENAI_BASE_URL",
        "OPENAI_API_KEY",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_AUTH_TOKEN",
        "PYTHONPATH",
    } <= names


def test_gateway_and_lake_names_are_reserved_for_writes():
    # the spec's registry contents: CATALYST_* + the four gateway keys
    for k in reserved_env.system_tier_names():
        if k.startswith("CATALYST_") or k.startswith("OPENAI_") or k.startswith(
            "ANTHROPIC_"
        ):
            assert reserved_env.is_reserved(k)
