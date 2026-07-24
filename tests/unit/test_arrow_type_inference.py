"""Arrow -> Iceberg type inference for the auto-create-from-parquet path.

Regression coverage for CAT-115: decimal columns must survive inference as
native Iceberg ``decimal(p, s)`` instead of collapsing to ``string`` (silent
data corruption) or being widened to ``double`` (which breaks exact-equality
predicates on float representation drift). Both query engines read Iceberg
decimals back as Decimal128, so preserving the type keeps predicates correct.
"""

import pyarrow as pa
import pytest
from pyiceberg.types import (
    BooleanType,
    DateType,
    DecimalType,
    DoubleType,
    LongType,
    StringType,
    TimestampType,
)

from core.catalog import arrow_type_to_iceberg
from core.iceberg_types import parse_iceberg_type
from core.ingestion import arrow_to_iceberg_type


class TestArrowTypeToIceberg:
    """The string produced by arrow_type_to_iceberg."""

    def test_decimal128_preserves_precision_and_scale(self):
        assert arrow_type_to_iceberg(pa.decimal128(15, 2)) == "decimal(15, 2)"

    def test_decimal128_high_precision(self):
        assert arrow_type_to_iceberg(pa.decimal128(38, 10)) == "decimal(38, 10)"

    def test_decimal256_preserved(self):
        assert arrow_type_to_iceberg(pa.decimal256(40, 6)) == "decimal(40, 6)"

    def test_decimal_scale_zero(self):
        assert arrow_type_to_iceberg(pa.decimal128(9, 0)) == "decimal(9, 0)"

    @pytest.mark.parametrize(
        "arrow_type,expected",
        [
            (pa.string(), "string"),
            (pa.int64(), "long"),
            (pa.int32(), "integer"),
            (pa.float64(), "double"),
            (pa.float32(), "float"),
            (pa.bool_(), "boolean"),
            (pa.date32(), "date"),
            (pa.timestamp("us"), "timestamp"),
        ],
    )
    def test_non_decimal_types_unchanged(self, arrow_type, expected):
        """Existing mappings must not regress from the decimal branch."""
        assert arrow_type_to_iceberg(arrow_type) == expected


class TestComposedInferencePath:
    """The exact composition used in create_table_from_arrow:
    parse_iceberg_type(arrow_type_to_iceberg(arrow_type)).
    """

    def test_decimal_round_trips_to_iceberg_decimal(self):
        parsed = parse_iceberg_type(arrow_type_to_iceberg(pa.decimal128(15, 2)))
        assert isinstance(parsed, DecimalType)
        assert parsed.precision == 15
        assert parsed.scale == 2

    def test_decimal_no_longer_collapses_to_string(self):
        """The bug: decimals used to become StringType via TYPE_MAP."""
        parsed = parse_iceberg_type(arrow_type_to_iceberg(pa.decimal128(20, 4)))
        assert not isinstance(parsed, StringType)
        assert isinstance(parsed, DecimalType)

    @pytest.mark.parametrize(
        "arrow_type,iceberg_cls",
        [
            (pa.string(), StringType),
            (pa.int64(), LongType),
            (pa.float64(), DoubleType),
            (pa.bool_(), BooleanType),
            (pa.date32(), DateType),
            (pa.timestamp("us"), TimestampType),
        ],
    )
    def test_primitives_still_parse(self, arrow_type, iceberg_cls):
        """parse_iceberg_type must accept every primitive arrow_type_to_iceberg
        can emit, so swapping TYPE_MAP.get -> parse_iceberg_type is safe."""
        parsed = parse_iceberg_type(arrow_type_to_iceberg(arrow_type))
        assert isinstance(parsed, iceberg_cls)


class TestArrowStringToIcebergType:
    """core/ingestion.py::arrow_to_iceberg_type — the string-matcher variant
    used by the file-upload ingestion create paths."""

    def test_decimal128_string_preserved(self):
        assert arrow_to_iceberg_type(str(pa.decimal128(15, 2))) == "decimal(15, 2)"

    def test_decimal256_string_preserved(self):
        assert arrow_to_iceberg_type(str(pa.decimal256(40, 6))) == "decimal(40, 6)"

    def test_decimal_output_parses_to_decimal(self):
        parsed = parse_iceberg_type(arrow_to_iceberg_type(str(pa.decimal128(18, 4))))
        assert isinstance(parsed, DecimalType)
        assert (parsed.precision, parsed.scale) == (18, 4)

    @pytest.mark.parametrize(
        "arrow_type,expected",
        [
            (pa.string(), "string"),
            (pa.int64(), "long"),
            (pa.float64(), "double"),
            (pa.bool_(), "boolean"),
            (pa.timestamp("us"), "timestamp"),
        ],
    )
    def test_non_decimal_strings_unchanged(self, arrow_type, expected):
        assert arrow_to_iceberg_type(str(arrow_type)) == expected
