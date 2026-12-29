"""Opaque code and token values: shape, hashing, prefix recognition."""

import hashlib

import pytest

from core.oauth import tokens


@pytest.mark.parametrize("kind", [tokens.ACCESS, tokens.REFRESH, tokens.INTERNAL, tokens.CODE])
def test_generated_value_has_its_prefix_and_256_random_bits(kind):
    value = tokens.generate(kind)
    assert value.startswith(tokens.PREFIXES[kind])
    assert len(value) == len(tokens.PREFIXES[kind]) + 43 <= tokens.MAX_LENGTH
    assert tokens.kind_of(value) == kind
    assert tokens.generate(kind) != value


def test_prefixes_are_distinct_and_unlike_keys_and_jwts():
    prefixes = list(tokens.PREFIXES.values())
    assert len(set(prefixes)) == len(prefixes)
    for prefix in prefixes:
        assert not prefix.startswith(("sk_", "pk_", "eyJ"))
        assert not any(other != prefix and other.startswith(prefix) for other in prefixes)


def test_hash_is_sha256_hex_and_does_not_contain_the_value():
    value = tokens.generate(tokens.ACCESS)
    digest = tokens.hash_value(value)
    assert digest == hashlib.sha256(value.encode()).hexdigest()
    assert len(digest) == 64 and value not in digest and value[len("cmcp_at_"):] not in digest


@pytest.mark.parametrize("value", [
    None, 42, b"cmcp_at_x", "", "cmcp_at_", "cmcp_at_short", "sk_live_" + "a" * 43, "eyJhbGciOi.x.y",
    "cmcp_at_" + "a" * 44, "cmcp_at_" + "a" * 42, "CMCP_AT_" + "a" * 43, "x" * 5000,
])
def test_kind_of_rejects_anything_malformed(value):
    assert tokens.kind_of(value) is None


def test_is_kind_does_not_confuse_kinds():
    refresh = tokens.generate(tokens.REFRESH)
    assert tokens.is_kind(refresh, tokens.REFRESH)
    assert not tokens.is_kind(refresh, tokens.ACCESS)
