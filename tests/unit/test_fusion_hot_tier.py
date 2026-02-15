"""Unit tests for Fusion Tables hot tier (DuckDB) manager."""

import os
import tempfile

import pyarrow as pa
import pytest

from core.fusion_hot_tier import FusionHotTier, _iceberg_type_to_duckdb


class TestIcebergTypeToDuckdb:
    """Test Iceberg→DuckDB type conversion."""

    def test_string(self):
        assert _iceberg_type_to_duckdb("string") == "VARCHAR"

    def test_long(self):
        assert _iceberg_type_to_duckdb("long") == "BIGINT"

    def test_int(self):
        assert _iceberg_type_to_duckdb("int") == "INTEGER"

    def test_integer(self):
        assert _iceberg_type_to_duckdb("integer") == "INTEGER"

    def test_float(self):
        assert _iceberg_type_to_duckdb("float") == "FLOAT"

    def test_double(self):
        assert _iceberg_type_to_duckdb("double") == "DOUBLE"

    def test_boolean(self):
        assert _iceberg_type_to_duckdb("boolean") == "BOOLEAN"

    def test_timestamp(self):
        assert _iceberg_type_to_duckdb("timestamp") == "TIMESTAMP"

    def test_timestamptz(self):
        assert _iceberg_type_to_duckdb("timestamptz") == "TIMESTAMP"

    def test_date(self):
        assert _iceberg_type_to_duckdb("date") == "DATE"

    def test_binary(self):
        assert _iceberg_type_to_duckdb("binary") == "BLOB"

    def test_uuid(self):
        assert _iceberg_type_to_duckdb("uuid") == "VARCHAR"

    def test_decimal(self):
        assert _iceberg_type_to_duckdb("decimal(10,2)") == "DECIMAL(10,2)"

    def test_decimal_with_spaces(self):
        assert _iceberg_type_to_duckdb("decimal(18, 6)") == "DECIMAL(18,6)"

    def test_case_insensitive(self):
        assert _iceberg_type_to_duckdb("STRING") == "VARCHAR"
        assert _iceberg_type_to_duckdb("Long") == "BIGINT"
        assert _iceberg_type_to_duckdb("DECIMAL(5,2)") == "DECIMAL(5,2)"

    def test_unknown_type_fallback(self):
        assert _iceberg_type_to_duckdb("map<string, int>") == "VARCHAR"
        assert _iceberg_type_to_duckdb("list<string>") == "VARCHAR"

    def test_whitespace_stripped(self):
        assert _iceberg_type_to_duckdb("  string  ") == "VARCHAR"


class TestFusionHotTier:
    """Test FusionHotTier class."""

    @pytest.fixture
    def hot_tier_dir(self):
        """Create a temporary directory for hot tier tests."""
        with tempfile.TemporaryDirectory() as tmpdir:
            yield os.path.join(tmpdir, "hot_tier")

    @pytest.fixture
    def schema_fields(self):
        """Sample schema fields."""
        return [
            {"name": "player_id", "type": "string"},
            {"name": "year_id", "type": "long"},
            {"name": "team_id", "type": "string"},
            {"name": "batting_avg", "type": "double"},
            {"name": "is_active", "type": "boolean"},
        ]

    @pytest.fixture
    def hot_tier(self, hot_tier_dir, schema_fields):
        """Create a hot tier with a table."""
        ht = FusionHotTier(hot_tier_dir)
        ht.create_table(schema_fields)
        return ht

    def test_create_table(self, hot_tier_dir, schema_fields):
        ht = FusionHotTier(hot_tier_dir)
        ht.create_table(schema_fields)

        assert os.path.exists(ht.db_file)
        assert ht.get_row_count() == 0

    def test_create_table_empty_schema_raises(self, hot_tier_dir):
        ht = FusionHotTier(hot_tier_dir)
        with pytest.raises(ValueError, match="no columns"):
            ht.create_table([])

    def test_create_table_idempotent(self, hot_tier_dir, schema_fields):
        ht = FusionHotTier(hot_tier_dir)
        ht.create_table(schema_fields)
        ht.create_table(schema_fields)  # Should not raise
        assert ht.get_row_count() == 0

    def test_db_file_path(self, hot_tier_dir):
        ht = FusionHotTier(hot_tier_dir)
        assert ht.db_file == os.path.join(hot_tier_dir, "hot.duckdb")

    def test_insert_rows(self, hot_tier):
        arrow_table = pa.table({
            "player_id": ["p001", "p002", "p003"],
            "year_id": [2024, 2024, 2025],
            "team_id": ["NYA", "BOS", "LAD"],
            "batting_avg": [0.300, 0.275, 0.310],
            "is_active": [True, True, False],
        })
        count = hot_tier.insert_rows(arrow_table)

        assert count == 3
        assert hot_tier.get_row_count() == 3

    def test_insert_empty_table(self, hot_tier):
        arrow_table = pa.table({
            "player_id": pa.array([], type=pa.string()),
        })
        count = hot_tier.insert_rows(arrow_table)

        assert count == 0
        assert hot_tier.get_row_count() == 0

    def test_insert_partial_columns(self, hot_tier):
        """Inserting a subset of columns fills missing ones with NULL."""
        arrow_table = pa.table({
            "player_id": ["p001"],
            "year_id": [2025],
        })
        count = hot_tier.insert_rows(arrow_table)

        assert count == 1
        assert hot_tier.get_row_count() == 1

        # Read back and verify NULLs
        result = hot_tier.read_all_as_arrow()
        assert result.num_rows == 1
        assert result.column("player_id")[0].as_py() == "p001"
        assert result.column("team_id")[0].as_py() is None
        assert result.column("batting_avg")[0].as_py() is None

    def test_insert_multiple_batches(self, hot_tier):
        for i in range(3):
            arrow_table = pa.table({
                "player_id": [f"p{i:03d}"],
                "year_id": [2025],
                "team_id": ["NYA"],
                "batting_avg": [0.250 + i * 0.01],
                "is_active": [True],
            })
            hot_tier.insert_rows(arrow_table)

        assert hot_tier.get_row_count() == 3

    def test_read_all_as_arrow(self, hot_tier):
        arrow_table = pa.table({
            "player_id": ["p001", "p002"],
            "year_id": [2024, 2025],
            "team_id": ["NYA", "BOS"],
            "batting_avg": [0.300, 0.275],
            "is_active": [True, False],
        })
        hot_tier.insert_rows(arrow_table)

        result = hot_tier.read_all_as_arrow()

        assert isinstance(result, pa.Table)
        assert result.num_rows == 2
        assert "player_id" in result.column_names
        assert "year_id" in result.column_names

    def test_read_empty_table(self, hot_tier):
        result = hot_tier.read_all_as_arrow()

        assert isinstance(result, pa.Table)
        assert result.num_rows == 0

    def test_delete_all_rows(self, hot_tier):
        arrow_table = pa.table({
            "player_id": ["p001", "p002"],
            "year_id": [2024, 2025],
            "team_id": ["NYA", "BOS"],
            "batting_avg": [0.300, 0.275],
            "is_active": [True, False],
        })
        hot_tier.insert_rows(arrow_table)
        assert hot_tier.get_row_count() == 2

        hot_tier.delete_all_rows()

        assert hot_tier.get_row_count() == 0

    def test_get_row_count(self, hot_tier):
        assert hot_tier.get_row_count() == 0

        arrow_table = pa.table({
            "player_id": ["p001"],
            "year_id": [2025],
            "team_id": ["NYA"],
            "batting_avg": [0.300],
            "is_active": [True],
        })
        hot_tier.insert_rows(arrow_table)
        assert hot_tier.get_row_count() == 1

    def test_get_size_bytes(self, hot_tier):
        size = hot_tier.get_size_bytes()
        assert size > 0  # DuckDB file exists after create_table

    def test_get_size_bytes_no_file(self, hot_tier_dir):
        ht = FusionHotTier(hot_tier_dir)
        assert ht.get_size_bytes() == 0

    def test_destroy(self, hot_tier_dir, schema_fields):
        ht = FusionHotTier(hot_tier_dir)
        ht.create_table(schema_fields)
        assert os.path.exists(hot_tier_dir)

        ht.destroy()

        assert not os.path.exists(hot_tier_dir)

    def test_destroy_nonexistent_path(self, hot_tier_dir):
        ht = FusionHotTier(hot_tier_dir)
        ht.destroy()  # Should not raise

    def test_roundtrip_data_integrity(self, hot_tier):
        """Insert and read back, verifying data is preserved."""
        original = pa.table({
            "player_id": ["alpha", "bravo", "charlie"],
            "year_id": [2020, 2021, 2022],
            "team_id": ["NYA", "BOS", "LAD"],
            "batting_avg": [0.301, 0.299, 0.315],
            "is_active": [True, False, True],
        })
        hot_tier.insert_rows(original)
        result = hot_tier.read_all_as_arrow()

        assert result.num_rows == 3
        assert result.column("player_id").to_pylist() == ["alpha", "bravo", "charlie"]
        assert result.column("year_id").to_pylist() == [2020, 2021, 2022]
        assert result.column("batting_avg").to_pylist() == pytest.approx([0.301, 0.299, 0.315])


class TestFusionHotTierSchemaTypes:
    """Test hot tier with various Iceberg data types."""

    @pytest.fixture
    def hot_tier_dir(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            yield os.path.join(tmpdir, "typed_hot")

    def test_decimal_columns(self, hot_tier_dir):
        ht = FusionHotTier(hot_tier_dir)
        ht.create_table([
            {"name": "amount", "type": "decimal(10,2)"},
            {"name": "rate", "type": "decimal(5,4)"},
        ])
        assert ht.get_row_count() == 0

    def test_date_columns(self, hot_tier_dir):
        import datetime

        ht = FusionHotTier(hot_tier_dir)
        ht.create_table([
            {"name": "event_date", "type": "date"},
            {"name": "label", "type": "string"},
        ])

        arrow_table = pa.table({
            "event_date": [datetime.date(2025, 1, 15)],
            "label": ["test"],
        })
        ht.insert_rows(arrow_table)

        result = ht.read_all_as_arrow()
        assert result.num_rows == 1

    def test_boolean_columns(self, hot_tier_dir):
        ht = FusionHotTier(hot_tier_dir)
        ht.create_table([
            {"name": "flag", "type": "boolean"},
        ])
        arrow_table = pa.table({"flag": [True, False, True]})
        ht.insert_rows(arrow_table)

        result = ht.read_all_as_arrow()
        assert result.column("flag").to_pylist() == [True, False, True]
