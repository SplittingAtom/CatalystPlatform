"""L2 + L7(a) (security review wave 1): a policy that cannot be applied is
reported with a fixed message and the policy id; DuckDB's text, which is
computed over RAW rows and can quote a filtered-out value, stays in the
server logs.
"""

import logging
from types import SimpleNamespace
from unittest.mock import patch

import pyarrow as pa
import pytest

from api.query_errors import classify
from core.data_policies.enforcement import (
    PolicyApplicationError,
    TablePolicy,
    apply_policy,
    policies_from_directives,
)
from core.data_policies.models import MaskingDirective, RowFilterDirective

SECRET = "secret-dept-xyz"
RAW = pa.table({"id": [1, 2], "dept": ["5", SECRET]})
FALLIBLE = TablePolicy(row_filters=("CAST(dept AS INT) = 5",), policy_ids=("pol-123",))


@pytest.fixture(autouse=True)
def cfg(tmp_path):
    cfg = SimpleNamespace(memory_limit="96MB", threads=1, temp_directory=str(tmp_path),
                          max_result_rows=0, streaming_enabled=True)
    with patch("config.settings.get_duckdb_config", return_value=cfg):
        yield cfg


def _reader():
    return pa.RecordBatchReader.from_batches(RAW.schema, RAW.to_batches(max_chunksize=1))


class TestPolicyIds:
    def test_policies_from_directives_carries_policy_ids(self):
        policies = policies_from_directives(
            [MaskingDirective(table="C.n.t", column="ssn", function="redact", matched_policy="mask-1")],
            [RowFilterDirective(table="c.n.t", expression="a = 1", matched_policy="rf-2"),
             RowFilterDirective(table="c.n.u", expression="b = 1", matched_policy="rf-3")],
        )
        assert policies["c.n.t"].policy_ids == ("mask-1", "rf-2")
        assert policies["c.n.u"].policy_ids == ("rf-3",)

    def test_positional_construction_stays_backward_compatible(self):
        policy = TablePolicy(("a = 1",), ())
        assert policy.policy_ids == () and not policy.is_empty


class TestFixedMessage:
    def test_raw_value_is_not_in_the_client_message(self, caplog):
        with caplog.at_level(logging.ERROR, logger="core.data_policies.enforcement"):
            with pytest.raises(PolicyApplicationError) as exc:
                apply_policy("c.n.t", RAW, FALLIBLE)
        message = str(exc.value)
        assert SECRET not in message
        assert "pol-123" in message and "c.n.t" in message
        assert exc.value.policy_ids == ("pol-123",)
        assert SECRET in caplog.text, "DuckDB detail must still reach the server log"
        status, code, detail = classify(exc.value)
        assert (status, code) == (400, "POLICY_ERROR") and SECRET not in detail

    def test_streamed_failure_is_redacted_too(self):
        with pytest.raises(Exception) as exc:
            # DuckDB may fail on the first chunk (eagerly) or while streaming.
            apply_policy("c.n.t", _reader(), FALLIBLE, streaming=True).read_all()
        assert SECRET not in str(exc.value)
        assert "pol-123" in str(exc.value)

    def test_failure_in_a_later_streamed_batch_is_redacted(self):
        big = pa.table({"id": list(range(300_001)), "dept": ["5"] * 300_000 + [SECRET]})
        source = pa.RecordBatchReader.from_batches(big.schema, big.to_batches(max_chunksize=2048))
        with pytest.raises(PolicyApplicationError) as exc:
            # DuckDB 2.0 may already hit the bad row while execute() prefetches
            # (CAT-289); 1.x only failed once the stream reached it.
            apply_policy("c.n.t", source, FALLIBLE, streaming=True).read_all()
        assert SECRET not in str(exc.value) and "pol-123" in str(exc.value)

    def test_query_sql_reports_the_fixed_message(self):
        from unittest.mock import MagicMock

        from core.query import query_sql

        iceberg = MagicMock()
        iceberg.schema.return_value.fields = [SimpleNamespace(name=n) for n in RAW.column_names]
        scan = MagicMock()
        scan.to_arrow.return_value = RAW
        scan.row_filter = None
        iceberg.scan.return_value = scan
        catalog = MagicMock()
        catalog.list_namespaces.return_value = ["c.n"]
        catalog.list_tables.return_value = ["t"]
        catalog.get_table.return_value = iceberg
        with patch("core.query._get_available_views", return_value={}), \
             patch("core.query._get_fusion_identifiers", return_value={}), \
             patch("core.query.sequential_batch_reader", side_effect=lambda _scan: _reader()), \
             patch("core.query.count_only_projection", return_value=None):
            with pytest.raises(Exception) as exc:
                query_sql(catalog, "SELECT * FROM c.n.t", policy_resolver=lambda t: {"c.n.t": FALLIBLE})
        _status, code, detail = classify(exc.value)
        assert code == "POLICY_ERROR"
        assert SECRET not in detail and "pol-123" in detail


class TestCrossTableRowFilter:
    @pytest.mark.parametrize("subquery", [
        "SELECT dept FROM c.n.allowed", "SELECT dept FROM allowed", "SELECT dept FROM n.allowed",
    ])
    def test_filter_reading_another_table_fails_closed_with_a_clear_message(self, subquery):
        policy = TablePolicy(row_filters=(f"dept IN ({subquery})",), policy_ids=("pol-x",))
        with pytest.raises(PolicyApplicationError) as exc:
            apply_policy("c.n.t", RAW, policy)
        message = str(exc.value)
        assert "another table" in message and "pol-x" in message
        assert "allowed" not in message

    def test_unknown_column_is_not_reported_as_cross_table(self):
        policy = TablePolicy(row_filters=("no_such = 1",), policy_ids=("pol-y",))
        with pytest.raises(PolicyApplicationError) as exc:
            apply_policy("c.n.t", RAW, policy)
        assert "another table" not in str(exc.value) and "pol-y" in str(exc.value)
