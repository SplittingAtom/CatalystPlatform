"""Unit tests for Iceberg REST identifier validation (CAT-72).

Spec behavior by default (arbitrary UTF-8 allowed), with the legacy
lowercase-only gate available as opt-in strict mode via
ICEBERG_STRICT_IDENTIFIERS.
"""

from unittest.mock import patch

import pytest

from core.iceberg_identifiers import (
    MAX_IDENTIFIER_LENGTH,
    identifier_error,
    strict_identifiers_enabled,
)


def _strict(enabled: bool):
    value = "true" if enabled else "false"
    return patch.dict("os.environ", {"ICEBERG_STRICT_IDENTIFIERS": value})


class TestDefaultMode:
    @pytest.mark.parametrize(
        "name",
        [
            "sales2024",
            "Sales2024",
            "SALES",
            "vendas_região",  # UTF-8
            "売上",  # UTF-8 CJK
            "my table",  # spaces are spec-legal
            "table-with-dash",
            "1starts_with_digit",
        ],
    )
    def test_spec_legal_identifiers_pass(self, name):
        with _strict(False):
            assert identifier_error(name, "Table name") is None

    def test_empty_rejected(self):
        with _strict(False):
            assert "empty" in identifier_error("", "Namespace component")

    def test_length_cap(self):
        with _strict(False):
            assert identifier_error("a" * MAX_IDENTIFIER_LENGTH, "Table name") is None
            assert "exceeds" in identifier_error(
                "a" * (MAX_IDENTIFIER_LENGTH + 1), "Table name"
            )

    @pytest.mark.parametrize("bad", ["nul\x00byte", "unit\x1fsep"])
    def test_control_characters_rejected(self, bad):
        with _strict(False):
            assert "control" in identifier_error(bad, "Table name")

    def test_dots_rejected(self):
        """Catalyst joins identifier parts with dots — a dot inside a part
        would corrupt the catalog.namespace.table identifier."""
        with _strict(False):
            assert "'.'" in identifier_error("a.b", "Namespace component")


class TestStrictMode:
    def test_flag_parsing(self):
        for raw, expected in [
            ("true", True),
            ("1", True),
            ("YES", True),
            ("false", False),
            ("", False),
            ("0", False),
        ]:
            with patch.dict(
                "os.environ", {"ICEBERG_STRICT_IDENTIFIERS": raw}
            ):
                assert strict_identifiers_enabled() is expected, raw

    @pytest.mark.parametrize("bad", ["Sales2024", "my table", "1abc", "a-b"])
    def test_strict_rejects_legacy_invalid(self, bad):
        with _strict(True):
            error = identifier_error(bad, "Table name")
        assert error is not None
        assert "strict" in error

    def test_strict_accepts_lowercase(self):
        with _strict(True):
            assert identifier_error("valid_table_1", "Table name") is None

    def test_baseline_applies_in_strict_mode_too(self):
        with _strict(True):
            assert "empty" in identifier_error("", "Table name")
            assert "control" in identifier_error("a\x00b", "Table name")
