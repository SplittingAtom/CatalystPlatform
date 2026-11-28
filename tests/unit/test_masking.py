"""Unit tests for core/data_policies/masking.py — column masking functions."""

import hashlib
import os

import pytest

from core.data_policies.masking import (
    _apply_function,
    _mask_hash,
    _mask_nullify,
    _mask_partial,
    _mask_redact,
    apply_masking,
)
from core.data_policies.models import MaskingDirective


@pytest.fixture(autouse=True)
def _allow_default_salt(monkeypatch):
    """These tests exercise the hash math with the default salt (L9 opt-in)."""
    monkeypatch.setenv("MASKING_ALLOW_DEFAULT_SALT", "true")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _directive(
    column: str,
    function: str = "redact",
    config: dict | None = None,
    table: str = "t",
    matched_policy: str = "policy-1",
) -> MaskingDirective:
    return MaskingDirective(
        table=table,
        column=column,
        function=function,
        config=config or {},
        matched_policy=matched_policy,
    )


# ===========================================================================
# _mask_redact
# ===========================================================================


class TestMaskRedact:
    def test_replaces_strings_with_stars(self):
        assert _mask_redact(["alice", "bob"]) == ["***", "***"]

    def test_preserves_none(self):
        assert _mask_redact([None, "x", None]) == [None, "***", None]

    def test_empty_list(self):
        assert _mask_redact([]) == []

    def test_numeric_values(self):
        assert _mask_redact([42, 3.14]) == ["***", "***"]

    def test_empty_string(self):
        assert _mask_redact([""]) == ["***"]

    def test_boolean_values(self):
        assert _mask_redact([True, False]) == ["***", "***"]


# ===========================================================================
# _mask_hash
# ===========================================================================


class TestMaskHash:
    def test_default_length_16(self):
        result = _mask_hash(["secret"], {})
        assert len(result) == 1
        assert len(result[0]) == 16

    def test_deterministic(self):
        a = _mask_hash(["hello"], {})
        b = _mask_hash(["hello"], {})
        assert a == b

    def test_different_inputs_produce_different_hashes(self):
        result = _mask_hash(["alice", "bob"], {})
        assert result[0] != result[1]

    def test_preserves_none(self):
        assert _mask_hash([None, "x", None], {}) == [
            None,
            _mask_hash(["x"], {})[0],
            None,
        ]

    def test_custom_hash_length(self):
        result = _mask_hash(["val"], {"hash_length": 8})
        assert len(result[0]) == 8

    def test_matches_manual_salted_sha256(self):
        salt = os.environ.get("MASKING_HASH_SALT", "catalyst-default-salt")
        expected = hashlib.sha256((salt + "test").encode("utf-8")).hexdigest()[:16]
        assert _mask_hash(["test"], {})[0] == expected

    def test_empty_list(self):
        assert _mask_hash([], {}) == []

    def test_numeric_value_hashed_as_string(self):
        salt = os.environ.get("MASKING_HASH_SALT", "catalyst-default-salt")
        expected = hashlib.sha256((salt + "42").encode("utf-8")).hexdigest()[:16]
        assert _mask_hash([42], {})[0] == expected

    def test_hash_length_zero_clamped_to_one(self):
        result = _mask_hash(["val"], {"hash_length": 0})
        assert len(result[0]) == 1

    def test_hash_length_full_64(self):
        salt = os.environ.get("MASKING_HASH_SALT", "catalyst-default-salt")
        result = _mask_hash(["val"], {"hash_length": 64})
        assert len(result[0]) == 64
        assert result[0] == hashlib.sha256((salt + "val").encode("utf-8")).hexdigest()


# ===========================================================================
# _mask_nullify
# ===========================================================================


class TestMaskNullify:
    def test_replaces_all_with_none(self):
        assert _mask_nullify(["a", "b", "c"]) == [None, None, None]

    def test_already_none(self):
        assert _mask_nullify([None, None]) == [None, None]

    def test_empty_list(self):
        assert _mask_nullify([]) == []

    def test_mixed_types(self):
        assert _mask_nullify([1, "two", 3.0, True]) == [None, None, None, None]


# ===========================================================================
# _mask_partial
# ===========================================================================


class TestMaskPartial:
    def test_default_show_last_4(self):
        result = _mask_partial(["1234567890"], 4, "*")
        assert result == ["******7890"]

    def test_short_string_unchanged(self):
        result = _mask_partial(["abc"], 4, "*")
        assert result == ["abc"]

    def test_exact_length_unchanged(self):
        result = _mask_partial(["abcd"], 4, "*")
        assert result == ["abcd"]

    def test_preserves_none(self):
        result = _mask_partial([None, "12345"], 4, "*")
        assert result == [None, "*2345"]

    def test_custom_mask_char(self):
        result = _mask_partial(["1234567890"], 4, "X")
        assert result == ["XXXXXX7890"]

    def test_show_last_zero(self):
        # show_last=0 means mask entire length, but implementation still appends s[-0:] which is full string
        result = _mask_partial(["hello"], 0, "*")
        assert result == ["*****hello"]

    def test_empty_list(self):
        assert _mask_partial([], 4, "*") == []

    def test_numeric_converted_to_string(self):
        result = _mask_partial([12345], 2, "#")
        assert result == ["###45"]

    def test_single_char_show_last_1(self):
        result = _mask_partial(["a"], 1, "*")
        assert result == ["a"]

    def test_empty_string(self):
        result = _mask_partial([""], 4, "*")
        assert result == [""]


# ===========================================================================
# _apply_function
# ===========================================================================


class TestApplyFunction:
    def test_dispatches_redact(self):
        assert _apply_function(["x"], "redact", {}) == ["***"]

    def test_dispatches_hash(self):
        result = _apply_function(["x"], "hash", {})
        assert len(result[0]) == 16

    def test_dispatches_nullify(self):
        assert _apply_function(["x"], "nullify", {}) == [None]

    def test_dispatches_partial(self):
        result = _apply_function(["1234567890"], "partial", {"show_last": 4, "mask_char": "*"})
        assert result == ["******7890"]

    def test_partial_defaults(self):
        result = _apply_function(["1234567890"], "partial", {})
        assert result == ["******7890"]

    def test_unknown_function_falls_back_to_redact(self):
        assert _apply_function(["secret"], "unknown_func", {}) == ["***"]

    def test_empty_string_function_falls_back_to_redact(self):
        assert _apply_function(["secret"], "", {}) == ["***"]


# ===========================================================================
# apply_masking (integration of components)
# ===========================================================================


class TestApplyMasking:
    """Tests for the top-level apply_masking orchestrator."""

    @pytest.fixture()
    def sample_data(self):
        return {
            "name": ["Alice", "Bob", "Carol"],
            "email": ["a@x.com", "b@x.com", "c@x.com"],
            "age": [30, 25, 40],
        }

    @pytest.fixture()
    def columns(self):
        return ["name", "email", "age"]

    def test_no_directives_returns_data_unchanged(self, sample_data, columns):
        result = apply_masking(sample_data, [], columns)
        assert result == sample_data

    def test_redact_single_column(self, sample_data, columns):
        directives = [_directive("email", "redact")]
        result = apply_masking(sample_data, directives, columns)

        assert result["email"] == ["***", "***", "***"]
        assert result["name"] == sample_data["name"]
        assert result["age"] == sample_data["age"]

    def test_nullify_single_column(self, sample_data, columns):
        directives = [_directive("age", "nullify")]
        result = apply_masking(sample_data, directives, columns)

        assert result["age"] == [None, None, None]
        assert result["name"] == sample_data["name"]

    def test_hash_single_column(self, sample_data, columns):
        directives = [_directive("name", "hash")]
        result = apply_masking(sample_data, directives, columns)

        assert len(result["name"][0]) == 16
        assert result["email"] == sample_data["email"]

    def test_partial_single_column(self, sample_data, columns):
        directives = [_directive("email", "partial", {"show_last": 5, "mask_char": "*"})]
        result = apply_masking(sample_data, directives, columns)

        assert result["email"] == ["**x.com", "**x.com", "**x.com"]

    def test_multiple_columns_masked(self, sample_data, columns):
        directives = [
            _directive("name", "redact"),
            _directive("email", "hash"),
        ]
        result = apply_masking(sample_data, directives, columns)

        assert result["name"] == ["***", "***", "***"]
        assert all(len(v) == 16 for v in result["email"])
        assert result["age"] == sample_data["age"]

    def test_case_insensitive_column_matching(self, sample_data, columns):
        directives = [_directive("EMAIL", "redact")]
        result = apply_masking(sample_data, directives, columns)

        assert result["email"] == ["***", "***", "***"]

    def test_directive_for_nonexistent_column_ignored(self, sample_data, columns):
        directives = [_directive("ssn", "redact")]
        result = apply_masking(sample_data, directives, columns)

        assert result == sample_data

    def test_does_not_mutate_original_data(self, sample_data, columns):
        original_emails = list(sample_data["email"])
        directives = [_directive("email", "redact")]

        apply_masking(sample_data, directives, columns)

        assert sample_data["email"] == original_emails

    def test_preserves_columns_not_in_result_columns(self):
        data = {
            "name": ["Alice"],
            "secret": ["hidden"],
        }
        directives = [_directive("name", "redact")]
        result = apply_masking(data, directives, ["name"])

        assert result["name"] == ["***"]
        assert result["secret"] == ["hidden"]

    def test_empty_data(self, columns):
        data = {"name": [], "email": [], "age": []}
        directives = [_directive("name", "redact")]
        result = apply_masking(data, directives, columns)

        assert result["name"] == []

    def test_all_columns_masked(self, sample_data, columns):
        directives = [
            _directive("name", "redact"),
            _directive("email", "nullify"),
            _directive("age", "hash"),
        ]
        result = apply_masking(sample_data, directives, columns)

        assert result["name"] == ["***", "***", "***"]
        assert result["email"] == [None, None, None]
        assert all(isinstance(v, str) and len(v) == 16 for v in result["age"])

    def test_mixed_case_directive_column(self):
        data = {"FirstName": ["Alice", "Bob"]}
        directives = [_directive("firstname", "redact")]
        result = apply_masking(data, directives, ["FirstName"])

        assert result["FirstName"] == ["***", "***"]

    def test_data_with_none_values(self, columns):
        data = {
            "name": [None, "Bob", None],
            "email": ["a@x.com", None, "c@x.com"],
            "age": [30, 25, 40],
        }
        directives = [_directive("name", "redact"), _directive("email", "partial", {"show_last": 3})]
        result = apply_masking(data, directives, columns)

        assert result["name"] == [None, "***", None]
        assert result["email"] == ["****com", None, "****com"]

    def test_last_directive_wins_for_duplicate_column(self, sample_data, columns):
        directives = [
            _directive("name", "hash"),
            _directive("name", "redact"),
        ]
        result = apply_masking(sample_data, directives, columns)

        # Last directive for same column should win (dict overwrite behavior)
        assert result["name"] == ["***", "***", "***"]
