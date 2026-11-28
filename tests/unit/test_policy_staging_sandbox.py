"""M4 (security review wave 1): the CAT-216 policy staging connection is
resource-bounded like the query connection and never leaks.

Before the fix ``apply_policy`` opened ``duckdb.connect()`` with DuckDB's
defaults (about 80% of RAM, all cores, no private spill directory) and, on
the streamed path, never closed it.
"""

import gc
import os
from types import SimpleNamespace
from unittest.mock import patch

import pyarrow as pa
import pytest

from core.data_policies.enforcement import PolicyApplicationError, TablePolicy, apply_policy

RAW = pa.table({"id": list(range(10)), "region": ["east", "west"] * 5})


@pytest.fixture
def root(tmp_path):
    cfg = SimpleNamespace(memory_limit="96MB", threads=1, temp_directory=str(tmp_path),
                          max_result_rows=0, streaming_enabled=True)
    with patch("config.settings.get_duckdb_config", return_value=cfg):
        yield tmp_path


def _children(root):
    return sorted(os.listdir(root))


def _reader():
    return pa.RecordBatchReader.from_batches(RAW.schema, RAW.to_batches(max_chunksize=3))


class TestStagingSandbox:
    def test_staging_uses_the_query_limits_and_a_private_spill_dir(self, root):
        sandboxed = (
            f"current_setting('temp_directory') LIKE '{root}/q-%' "
            "AND current_setting('threads') = 1 "
            "AND current_setting('memory_limit') LIKE '9%'"
        )
        out = apply_policy("c.n.t", RAW, TablePolicy(row_filters=(sandboxed,)))
        assert out.num_rows == RAW.num_rows, "staging connection is not sandboxed"
        assert _children(root) == [], "non-streamed staging connection must be closed"

    def test_streamed_staging_is_closed_when_the_reader_is_exhausted(self, root):
        reader = apply_policy("c.n.t", _reader(), TablePolicy(row_filters=("region = 'east'",)),
                              streaming=True)
        assert len(_children(root)) == 1, "staging connection is open while streaming"
        assert reader.read_all().column("id").to_pylist() == [0, 2, 4, 6, 8]
        assert _children(root) == []

    def test_abandoned_streamed_reader_closes_staging(self, root):
        reader = apply_policy("c.n.t", _reader(), TablePolicy(row_filters=("region = 'east'",)),
                              streaming=True)
        reader.read_next_batch()
        del reader
        gc.collect()
        assert _children(root) == []

    def test_unread_streamed_reader_closes_staging(self, root):
        reader = apply_policy("c.n.t", _reader(), TablePolicy(row_filters=("region = 'east'",)),
                              streaming=True)
        del reader
        gc.collect()
        assert _children(root) == []

    @pytest.mark.parametrize("streaming", [False, True])
    def test_staging_is_closed_on_error(self, root, streaming):
        source = _reader() if streaming else RAW
        with pytest.raises(PolicyApplicationError):
            apply_policy("c.n.t", source, TablePolicy(row_filters=("no_such_column = 1",)),
                         streaming=streaming)
        gc.collect()
        assert _children(root) == []

    def test_streamed_policy_through_query_sql(self, root):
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
        policy = TablePolicy(row_filters=("region = 'east'",))
        with patch("core.query._get_available_views", return_value={}), \
             patch("core.query._get_fusion_identifiers", return_value={}), \
             patch("core.query.sequential_batch_reader", side_effect=lambda _scan: _reader()), \
             patch("core.query.count_only_projection", return_value=None):
            out = query_sql(catalog, "SELECT count(*) AS n FROM c.n.t WHERE id >= 0",
                            policy_resolver=lambda tables: {"c.n.t": policy})
        assert out.to_pydict() == {"n": [5]}
        gc.collect()
        assert _children(root) == []
