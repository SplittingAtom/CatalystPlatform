"""Wave-2 L3: staging resource errors are RESOURCE_LIMIT / TIMEOUT, not POLICY_ERROR."""

from types import SimpleNamespace
from unittest.mock import patch

import duckdb
import pyarrow as pa
import pytest

from api.query_errors import classify
from core.data_policies.enforcement import TablePolicy, apply_policy

RAW = pa.table({"id": [1, 2], "dept": ["a", "b"]})
POLICY = TablePolicy(row_filters=("id > 0",), policy_ids=("pol-1",))


@pytest.fixture(autouse=True)
def cfg(tmp_path):
    cfg = SimpleNamespace(memory_limit="96MB", threads=1, temp_directory=str(tmp_path),
                          max_result_rows=0, streaming_enabled=True)
    with patch("config.settings.get_duckdb_config", return_value=cfg):
        yield cfg


def _failing_execute(exc):
    class Con:
        def register(self, *a, **k): ...
        def sql(self, *a, **k):  # staging runs through con.sql() (CAT-289)
            raise exc
        def close(self): ...
    return patch("core.data_policies.enforcement.open_connection", return_value=Con()), \
           patch("core.data_policies.enforcement.lock_down")


@pytest.mark.parametrize("exc,status,code", [
    (duckdb.OutOfMemoryException("Out of Memory Error: failed to pin block"), 503, "RESOURCE_LIMIT"),
    (duckdb.InterruptException("INTERRUPT Error: Interrupted!"), 504, "TIMEOUT"),
])
def test_resource_errors_are_not_policy_errors(exc, status, code):
    p1, p2 = _failing_execute(exc)
    with p1, p2:
        with pytest.raises(Exception) as raised:
            apply_policy("c.n.t", RAW, POLICY)
    assert classify(raised.value)[:2] == (status, code)
    assert "administrator" not in classify(raised.value)[2].lower()


def test_streaming_oserror_out_of_memory_is_resource_limit():
    def boom():
        raise OSError("Out of Memory Error: failed to pin block of size 256.0 KiB")
        yield  # pragma: no cover

    reader = pa.RecordBatchReader.from_batches(RAW.schema, boom())
    with patch("core.data_policies.enforcement.open_connection") as oc, \
         patch("core.data_policies.enforcement.lock_down"):
        con = oc.return_value
        con.sql.return_value.to_arrow_reader.return_value = reader
        wrapped = apply_policy("c.n.t", RAW, POLICY, streaming=True)
        with pytest.raises(Exception) as raised:
            wrapped.read_all()
    assert classify(raised.value)[:2] == (503, "RESOURCE_LIMIT")
