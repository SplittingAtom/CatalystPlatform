"""Unit tests for native-API type parsing (CAT-79).

parse_iceberg_type replaces the primitive-only TYPE_MAP lookup on
native create/add-column paths with PyIceberg's own parser.
"""

from unittest.mock import patch

import pytest
from pyiceberg.types import (
    DecimalType,
    FixedType,
    ListType,
    MapType,
    StructType,
    TimestamptzType,
    TimeType,
    UUIDType,
)

from core.iceberg_types import parse_iceberg_type


class TestPrimitiveParsing:
    @pytest.mark.parametrize(
        "raw,type_cls",
        [
            ("decimal(10, 2)", DecimalType),
            ("DECIMAL(38, 18)", DecimalType),
            ("fixed[16]", FixedType),
            ("uuid", UUIDType),
            ("time", TimeType),
            ("timestamptz", TimestamptzType),
        ],
    )
    def test_expanded_primitives(self, raw, type_cls):
        assert isinstance(parse_iceberg_type(raw), type_cls)

    def test_decimal_parameters_preserved(self):
        parsed = parse_iceberg_type("decimal(10, 2)")
        assert str(parsed) == "decimal(10, 2)"

    def test_legacy_aliases_still_work(self):
        assert str(parse_iceberg_type("integer")) == "int"
        assert str(parse_iceberg_type("bool")) == "boolean"
        assert str(parse_iceberg_type("String")) == "string"

    def test_unknown_type_clear_error(self):
        with pytest.raises(ValueError, match="Unknown data type: banana"):
            parse_iceberg_type("banana")


class TestNestedParsing:
    def test_list_map_struct_objects(self):
        assert isinstance(
            parse_iceberg_type(
                {
                    "type": "list",
                    "element-id": 2,
                    "element": "string",
                    "element-required": False,
                }
            ),
            ListType,
        )
        assert isinstance(
            parse_iceberg_type(
                {
                    "type": "map",
                    "key-id": 3,
                    "key": "string",
                    "value-id": 4,
                    "value": "double",
                    "value-required": False,
                }
            ),
            MapType,
        )
        assert isinstance(
            parse_iceberg_type(
                {
                    "type": "struct",
                    "fields": [
                        {"id": 5, "name": "x", "required": True, "type": "double"}
                    ],
                }
            ),
            StructType,
        )


class TestV3TypeGating:
    @pytest.mark.parametrize("raw", ["unknown", "timestamp_ns", "timestamptz_ns"])
    def test_v3_only_types_gated_by_flag(self, raw):
        with patch("config.settings.is_feature_enabled", return_value=False):
            with pytest.raises(ValueError, match="iceberg_v3_writes"):
                parse_iceberg_type(raw)

    @pytest.mark.parametrize("raw", ["timestamp_ns", "timestamptz_ns"])
    def test_v3_only_types_allowed_with_flag(self, raw):
        with patch("config.settings.is_feature_enabled", return_value=True):
            assert str(parse_iceberg_type(raw)) == raw

    @pytest.mark.parametrize("raw", ["variant", "geometry", "geography"])
    def test_unmodeled_v3_types_clear_message(self, raw):
        with pytest.raises(ValueError, match="not yet supported by PyIceberg"):
            parse_iceberg_type(raw)
