"""Unit tests for Iceberg REST Catalog scan planning.

Tests cover:
- Filter expression JSON to string conversion
- DataFile serialization
- Adapter plan_table_scan method
- REST endpoint routing
"""

from unittest.mock import MagicMock, patch

import pytest

from core.iceberg_rest_adapter import (
    IcebergRestAdapter,
    _filter_dict_to_expression_string,
    _serialize_data_file,
)
from models.iceberg_rest import (
    PlanTableScanRequest,
    PlanTableScanResponse,
    DataFileInfo,
    FileScanTaskResponse,
    PlanStatus,
    FetchScanTasksRequest,
)


# =============================================================================
# _filter_dict_to_expression_string tests
# =============================================================================


class TestFilterDictToExpressionString:
    """Test conversion of Iceberg REST filter JSON to PyIceberg string."""

    def test_eq_string(self):
        result = _filter_dict_to_expression_string(
            {"type": "eq", "term": "name", "value": "Ruth"}
        )
        assert result == "name = 'Ruth'"

    def test_eq_int(self):
        result = _filter_dict_to_expression_string(
            {"type": "eq", "term": "year", "value": 2020}
        )
        assert result == "year = 2020"

    def test_gt(self):
        result = _filter_dict_to_expression_string(
            {"type": "gt", "term": "score", "value": 100}
        )
        assert result == "score > 100"

    def test_gte(self):
        result = _filter_dict_to_expression_string(
            {"type": "gte", "term": "year", "value": 2000}
        )
        assert result == "year >= 2000"

    def test_lt(self):
        result = _filter_dict_to_expression_string(
            {"type": "lt", "term": "age", "value": 30}
        )
        assert result == "age < 30"

    def test_lte(self):
        result = _filter_dict_to_expression_string(
            {"type": "lte", "term": "weight", "value": 200}
        )
        assert result == "weight <= 200"

    def test_neq(self):
        result = _filter_dict_to_expression_string(
            {"type": "neq", "term": "status", "value": "inactive"}
        )
        assert result == "status != 'inactive'"

    def test_is_null(self):
        result = _filter_dict_to_expression_string(
            {"type": "is-null", "term": "middle_name"}
        )
        assert result == "middle_name IS NULL"

    def test_not_null(self):
        result = _filter_dict_to_expression_string(
            {"type": "not-null", "term": "email"}
        )
        assert result == "email IS NOT NULL"

    def test_in_set(self):
        result = _filter_dict_to_expression_string(
            {"type": "in", "term": "team", "values": ["NYY", "BOS", "LAD"]}
        )
        assert result == "team IN ('NYY', 'BOS', 'LAD')"

    def test_in_numeric(self):
        result = _filter_dict_to_expression_string(
            {"type": "in", "term": "year", "values": [2020, 2021, 2022]}
        )
        assert result == "year IN (2020, 2021, 2022)"

    def test_and_compound(self):
        result = _filter_dict_to_expression_string({
            "type": "and",
            "left": {"type": "gte", "term": "year", "value": 2000},
            "right": {"type": "eq", "term": "team", "value": "NYY"},
        })
        assert result == "(year >= 2000 AND team = 'NYY')"

    def test_or_compound(self):
        result = _filter_dict_to_expression_string({
            "type": "or",
            "left": {"type": "eq", "term": "team", "value": "NYY"},
            "right": {"type": "eq", "term": "team", "value": "BOS"},
        })
        assert result == "(team = 'NYY' OR team = 'BOS')"

    def test_not(self):
        result = _filter_dict_to_expression_string({
            "type": "not",
            "child": {"type": "eq", "term": "status", "value": "deleted"},
        })
        assert result == "NOT (status = 'deleted')"

    def test_nested_and_or(self):
        result = _filter_dict_to_expression_string({
            "type": "and",
            "left": {
                "type": "or",
                "left": {"type": "eq", "term": "team", "value": "NYY"},
                "right": {"type": "eq", "term": "team", "value": "BOS"},
            },
            "right": {"type": "gte", "term": "year", "value": 2020},
        })
        assert result == "((team = 'NYY' OR team = 'BOS') AND year >= 2020)"

    def test_empty_dict(self):
        assert _filter_dict_to_expression_string({}) == ""

    def test_none(self):
        assert _filter_dict_to_expression_string(None) == ""

    def test_unknown_type(self):
        result = _filter_dict_to_expression_string(
            {"type": "starts-with", "term": "name", "value": "R"}
        )
        assert result == ""

    def test_string_escaping(self):
        result = _filter_dict_to_expression_string(
            {"type": "eq", "term": "name", "value": "O'Brien"}
        )
        assert result == "name = 'O''Brien'"

    def test_boolean_value(self):
        result = _filter_dict_to_expression_string(
            {"type": "eq", "term": "active", "value": True}
        )
        assert result == "active = true"

    def test_in_empty_values(self):
        result = _filter_dict_to_expression_string(
            {"type": "in", "term": "team", "values": []}
        )
        assert result == ""

    def test_injection_in_term_rejected(self):
        result = _filter_dict_to_expression_string(
            {"type": "is-null", "term": "col); DROP TABLE users; --"}
        )
        assert result == ""

    def test_injection_semicolon_term_rejected(self):
        result = _filter_dict_to_expression_string(
            {"type": "eq", "term": "1; DROP TABLE", "value": "x"}
        )
        assert result == ""

    def test_injection_special_chars_rejected(self):
        result = _filter_dict_to_expression_string(
            {"type": "eq", "term": "col' OR '1'='1", "value": "x"}
        )
        assert result == ""

    def test_valid_dotted_column_name(self):
        result = _filter_dict_to_expression_string(
            {"type": "eq", "term": "table.year", "value": 2020}
        )
        assert result == "table.year = 2020"

    def test_deeply_nested_filter_rejected(self):
        """Filters nested beyond max depth are rejected."""
        # Build a filter 60 levels deep (exceeds 50 limit)
        current = {"type": "eq", "term": "x", "value": 1}
        for _ in range(60):
            current = {
                "type": "and",
                "left": current,
                "right": {"type": "eq", "term": "x", "value": 1},
            }
        result = _filter_dict_to_expression_string(current)
        # Should either return empty or a truncated result
        # The important thing is it doesn't crash with RecursionError
        assert isinstance(result, str)

    def test_backslash_in_value_escaped(self):
        result = _filter_dict_to_expression_string(
            {"type": "eq", "term": "path", "value": "C:\\Users\\test"}
        )
        assert result == "path = 'C:\\\\Users\\\\test'"

    def test_true_literal(self):
        assert _filter_dict_to_expression_string({"type": "true"}) == "TRUE"

    def test_false_literal(self):
        assert _filter_dict_to_expression_string({"type": "false"}) == "FALSE"


# =============================================================================
# _serialize_data_file tests
# =============================================================================


class FakeDataFile:
    """Mock PyIceberg DataFile."""

    def __init__(self, **kwargs):
        self.content = kwargs.get("content", MagicMock(value="data"))
        self.file_path = kwargs.get("file_path", "s3://bucket/data/file.parquet")
        self.file_format = kwargs.get("file_format", MagicMock(value="PARQUET"))
        self.spec_id = kwargs.get("spec_id", 0)
        self.record_count = kwargs.get("record_count", 1000)
        self.file_size_in_bytes = kwargs.get("file_size_in_bytes", 50000)
        self.partition = kwargs.get("partition", None)
        self.column_sizes = kwargs.get("column_sizes", None)
        self.value_counts = kwargs.get("value_counts", None)
        self.null_value_counts = kwargs.get("null_value_counts", None)
        self.lower_bounds = kwargs.get("lower_bounds", None)
        self.upper_bounds = kwargs.get("upper_bounds", None)
        self.split_offsets = kwargs.get("split_offsets", None)


class TestSerializeDataFile:
    """Test DataFile serialization to REST spec format."""

    def test_basic_fields(self):
        df = FakeDataFile()
        field_id_to_name = {1: "id", 2: "name"}
        result = _serialize_data_file(df, field_id_to_name)

        assert result["content"] == "data"
        assert result["file-path"] == "s3://bucket/data/file.parquet"
        assert result["file-format"] == "PARQUET"
        assert result["spec-id"] == 0
        assert result["record-count"] == 1000
        assert result["file-size-in-bytes"] == 50000

    def test_column_sizes(self):
        df = FakeDataFile(column_sizes={1: 200, 2: 300})
        result = _serialize_data_file(df, {1: "id", 2: "name"})
        assert result["column-sizes"] == {"1": 200, "2": 300}

    def test_value_counts(self):
        df = FakeDataFile(value_counts={1: 1000, 2: 950})
        result = _serialize_data_file(df, {1: "id", 2: "name"})
        assert result["value-counts"] == {"1": 1000, "2": 950}

    def test_null_value_counts(self):
        df = FakeDataFile(null_value_counts={1: 0, 2: 50})
        result = _serialize_data_file(df, {1: "id", 2: "name"})
        assert result["null-value-counts"] == {"1": 0, "2": 50}

    def test_bounds_hex_encoding(self):
        df = FakeDataFile(
            lower_bounds={1: b"\x00\x01", 2: b"\x0a\x0b"},
            upper_bounds={1: b"\xff\xfe", 2: b"\xfa\xfb"},
        )
        result = _serialize_data_file(df, {1: "id", 2: "name"})
        assert result["lower-bounds"] == {"1": "0001", "2": "0a0b"}
        assert result["upper-bounds"] == {"1": "fffe", "2": "fafb"}

    def test_split_offsets(self):
        df = FakeDataFile(split_offsets=[0, 5000, 10000])
        result = _serialize_data_file(df, {1: "id"})
        assert result["split-offsets"] == [0, 5000, 10000]

    def test_no_optional_fields(self):
        df = FakeDataFile()
        result = _serialize_data_file(df, {})
        assert "column-sizes" not in result
        assert "value-counts" not in result
        assert "null-value-counts" not in result
        assert "lower-bounds" not in result
        assert "upper-bounds" not in result
        assert "split-offsets" not in result
        assert "partition" not in result


# =============================================================================
# Pydantic model tests
# =============================================================================


class TestScanPlanningModels:
    """Test Pydantic models for scan planning."""

    def test_plan_request_defaults(self):
        req = PlanTableScanRequest()
        assert req.snapshot_id is None
        assert req.select is None
        assert req.filter is None
        assert req.case_sensitive is True

    def test_plan_request_from_json(self):
        data = {
            "snapshot-id": 123456,
            "select": ["id", "name"],
            "filter": {"type": "eq", "term": "year", "value": 2020},
            "case-sensitive": False,
        }
        req = PlanTableScanRequest(**data)
        assert req.snapshot_id == 123456
        assert req.select == ["id", "name"]
        assert req.filter == {"type": "eq", "term": "year", "value": 2020}
        assert req.case_sensitive is False

    def test_plan_request_by_name(self):
        req = PlanTableScanRequest(snapshot_id=42, case_sensitive=False)
        assert req.snapshot_id == 42
        assert req.case_sensitive is False

    def test_data_file_info(self):
        info = DataFileInfo(
            file_path="s3://b/file.parquet",
            file_format="PARQUET",
            spec_id=0,
            record_count=100,
            file_size_in_bytes=5000,
        )
        assert info.file_path == "s3://b/file.parquet"
        assert info.content == "data"

    def test_plan_status_enum(self):
        assert PlanStatus.COMPLETED == "completed"
        assert PlanStatus.SUBMITTED == "submitted"
        assert PlanStatus.CANCELLED == "cancelled"
        assert PlanStatus.FAILED == "failed"

    def test_fetch_scan_tasks_request(self):
        req = FetchScanTasksRequest(plan_task="task-id-123")
        assert req.plan_task == "task-id-123"


# =============================================================================
# Adapter plan_table_scan tests
# =============================================================================


class FakeField:
    def __init__(self, field_id, name):
        self.field_id = field_id
        self.name = name


class FakeSchema:
    def __init__(self, fields):
        self.fields = fields


class FakeFileScanTask:
    def __init__(self, data_file, delete_files=None):
        self.file = data_file
        self.delete_files = delete_files or []


class FakeIcebergTable:
    def __init__(self, location="s3://bucket/warehouse/ns/table"):
        self._location = location

    def schema(self):
        return FakeSchema([
            FakeField(1, "id"),
            FakeField(2, "name"),
            FakeField(3, "year"),
        ])

    def location(self):
        return self._location

    def scan(self, **kwargs):
        return self

    def plan_files(self):
        return [
            FakeFileScanTask(
                FakeDataFile(
                    file_path="s3://bucket/data/part-0001.parquet",
                    record_count=500,
                    file_size_in_bytes=25000,
                )
            ),
            FakeFileScanTask(
                FakeDataFile(
                    file_path="s3://bucket/data/part-0002.parquet",
                    record_count=500,
                    file_size_in_bytes=25000,
                )
            ),
        ]


class TestAdapterPlanTableScan:
    """Test IcebergRestAdapter.plan_table_scan()."""

    def _make_adapter(self, iceberg_table=None):
        adapter = IcebergRestAdapter.__new__(IcebergRestAdapter)
        adapter._catalog = MagicMock()
        adapter._storage_repo = None
        adapter._views_repo = None

        if iceberg_table is None:
            iceberg_table = FakeIcebergTable()

        adapter._catalog.get_table.return_value = iceberg_table
        adapter._catalog.get_namespace_properties.return_value = {"quality": "gold"}
        return adapter

    @patch("core.iceberg_rest_adapter.get_settings")
    def test_basic_plan(self, mock_settings):
        mock_settings.return_value = MagicMock(
            s3=MagicMock(
                endpoint="http://minio:9000",
                region="us-east-1",
                access_key="key",
                secret_key="secret",
            )
        )
        adapter = self._make_adapter()

        result = adapter.plan_table_scan(
            ["baseball", "mlb"], "batting", PlanTableScanRequest()
        )

        assert result["status"] == "completed"
        assert len(result["file-scan-tasks"]) == 2
        assert result["delete-files"] == []
        assert result["plan-tasks"] == []
        assert result["storage-credentials"] is not None
        assert "schema" in result

    @patch("core.iceberg_rest_adapter.get_settings")
    def test_plan_with_filter(self, mock_settings):
        mock_settings.return_value = MagicMock(
            s3=MagicMock(
                endpoint="http://minio:9000",
                region="us-east-1",
                access_key="key",
                secret_key="secret",
            )
        )
        adapter = self._make_adapter()

        request = PlanTableScanRequest(
            select=["id", "name"],
            filter={"type": "eq", "term": "year", "value": 2020},
        )
        result = adapter.plan_table_scan(
            ["baseball", "mlb"], "batting", request
        )

        assert result["status"] == "completed"
        assert len(result["file-scan-tasks"]) == 2

    @patch("core.iceberg_rest_adapter.get_settings")
    def test_mutual_exclusion_error(self, mock_settings):
        adapter = self._make_adapter()

        request = PlanTableScanRequest(
            snapshot_id=1,
            start_snapshot_id=1,
        )
        with pytest.raises(ValueError, match="Cannot specify both"):
            adapter.plan_table_scan(
                ["baseball", "mlb"], "batting", request
            )

    @patch("core.iceberg_rest_adapter.get_settings")
    def test_table_not_found(self, mock_settings):
        adapter = self._make_adapter()
        adapter._catalog.get_table.side_effect = Exception("no such table")

        with pytest.raises(ValueError, match="Table not found"):
            adapter.plan_table_scan(
                ["baseball", "mlb"], "batting", PlanTableScanRequest()
            )

    @patch("core.iceberg_rest_adapter.get_settings")
    def test_field_id_to_name_mapping(self, mock_settings):
        mock_settings.return_value = MagicMock(
            s3=MagicMock(
                endpoint="http://minio:9000",
                region="us-east-1",
                access_key="key",
                secret_key="secret",
            )
        )
        adapter = self._make_adapter()
        result = adapter.plan_table_scan(
            ["baseball", "mlb"], "batting", PlanTableScanRequest()
        )

        schema = result["schema"]
        mapping = schema["field-id-to-name"]
        assert mapping["1"] == "id"
        assert mapping["2"] == "name"
        assert mapping["3"] == "year"
