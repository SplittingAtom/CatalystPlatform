"""CAT-319: queries whose result is WRITTEN to a table are never truncated.

``query_sql`` trims interactive results to ``max_result_rows``. CTAS and
scheduled query jobs used the trimmed result as the write source, so a 4M-row
SELECT stored 1M rows and reported success. A write now stores every row or
fails before any table is touched.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

import core.query as query_module
from core.query import WriteRowLimitExceeded, query_sql

READ_CAP = 10
SOURCE_ROWS = 25
SOURCE_SQL = f"SELECT range AS n FROM range({SOURCE_ROWS})"
TARGET = "c.n.t"


@pytest.fixture
def catalog():
    cat = MagicMock()
    cat.list_databases.return_value = []
    cat.list_namespaces.return_value = []
    cat.list_tables.return_value = []
    return cat


@pytest.fixture
def config(tmp_path):
    cfg = SimpleNamespace(
        memory_limit="256MB", threads=1, temp_directory=str(tmp_path),
        max_result_rows=READ_CAP, ctas_max_rows=100, streaming_enabled=True,
    )
    with patch("config.settings.get_duckdb_config", return_value=cfg):
        yield cfg


class TestQuerySql:
    def test_interactive_reads_keep_the_result_cap(self, catalog, config):
        assert query_sql(catalog, SOURCE_SQL).num_rows == READ_CAP

    @pytest.mark.parametrize("limit", [SOURCE_ROWS, SOURCE_ROWS + 1, 0])
    def test_write_source_ignores_the_read_cap(self, catalog, config, limit):
        result = query_sql(catalog, f"{SOURCE_SQL} ORDER BY n DESC", write_row_limit=limit)
        assert result.column("n").to_pylist() == list(range(SOURCE_ROWS))[::-1]

    def test_write_source_over_the_limit_raises_without_a_retry(self, catalog, config):
        with patch.object(query_module, "_setup_duckdb_with_tables",
                          wraps=query_module._setup_duckdb_with_tables) as setup:
            with pytest.raises(WriteRowLimitExceeded, match="more than 24 rows"):
                query_sql(catalog, SOURCE_SQL, write_row_limit=SOURCE_ROWS - 1)
        assert setup.call_count == 1

    def test_an_oversized_result_is_not_materialized_in_full(self, catalog, config):
        with patch.object(query_module, "fetch_arrow_table",
                          wraps=query_module.fetch_arrow_table) as fetch:
            with pytest.raises(WriteRowLimitExceeded):
                query_sql(catalog, SOURCE_SQL, write_row_limit=5)
        assert fetch.call_args.kwargs["max_rows"] == 6

    def test_fetch_stops_at_max_rows_and_keeps_column_names(self):
        import duckdb

        from core.duckdb_sandbox import fetch_arrow_table

        sql = "SELECT range AS n, range AS n FROM range(25)"
        table = fetch_arrow_table(duckdb.connect(), sql, max_rows=6)
        assert (table.num_rows, table.column_names) == (6, ["n", "n"])

    def test_the_limit_still_applies_after_a_streaming_retry(self, catalog, config):
        real, calls = query_module.fetch_arrow_table, []

        def flaky(*args, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                raise RuntimeError("single-pass reader scanned twice")
            return real(*args, **kwargs)

        with patch.object(query_module, "fetch_arrow_table", side_effect=flaky):
            with pytest.raises(WriteRowLimitExceeded):
                query_sql(catalog, SOURCE_SQL, write_row_limit=5)
        assert len(calls) == 2


class TestCtas:
    def _run(self, catalog, mode):
        from api.routes.query import _execute_ctas_sync

        with patch("api.routes.query.ingest_dataframe",
                   side_effect=lambda _c, _t, table, _m: table.num_rows) as ingest:
            try:
                return _execute_ctas_sync(catalog, SOURCE_SQL, TARGET, mode, None), ingest
            except ValueError as exc:
                return exc, ingest

    @pytest.mark.parametrize("mode", ["create", "replace", "append"])
    def test_writes_every_row_past_the_read_cap(self, catalog, config, mode):
        catalog.list_tables.return_value = ["t"] if mode == "append" else []
        result, ingest = self._run(catalog, mode)
        assert result["rows_written"] == SOURCE_ROWS
        if mode == "replace":
            assert catalog.replace_table_from_arrow.call_args.args[2].num_rows == SOURCE_ROWS
        else:
            ingest.assert_called_once()

    @pytest.mark.parametrize("mode", ["create", "replace", "append"])
    def test_over_the_limit_errors_and_touches_nothing(self, catalog, config, mode):
        config.ctas_max_rows = 20
        catalog.list_tables.return_value = ["t"] if mode != "create" else []
        error, ingest = self._run(catalog, mode)
        assert isinstance(error, WriteRowLimitExceeded)
        assert "Nothing was written" in str(error)
        ingest.assert_not_called()
        catalog.drop_table.assert_not_called()
        catalog.create_table_from_arrow.assert_not_called()
        catalog.replace_table_from_arrow.assert_not_called()

    def test_over_the_limit_is_a_400_with_the_reason(self, catalog, config, api_client):
        config.ctas_max_rows = 20
        with patch("api.routes.query.get_catalog", return_value=catalog), \
             patch("api.routes.query.require_lake_read"), \
             patch("api.routes.query._check_data_policies_with_masking", return_value=([], [])), \
             patch("api.routes.query._policy_resolver", return_value=None), \
             patch("api.middleware.auth.is_auth_enabled", return_value=False):
            response = api_client.post(
                "/query/ctas", json={"sql": SOURCE_SQL, "target_table": TARGET, "mode": "create"},
            )
        assert response.status_code == 400, response.text
        assert "more than 20 rows" in response.text


class TestScheduledQueryJob:
    def _run(self, catalog, target):
        from core.scheduler import executors

        config = {"sql": SOURCE_SQL, **({"target_table": target} if target else {})}
        job = SimpleNamespace(id=uuid4(), name="j", owner_id=uuid4(), config=config)
        with patch("core.catalog.Catalog", return_value=catalog), \
             patch("core.data_policies.principal.resolver_for_owner", return_value=None), \
             patch.object(executors, "_write_results_to_table",
                          return_value=SimpleNamespace(warnings=[])) as write:
            try:
                return executors.execute_query_job(job), write
            except ValueError as exc:
                return exc, write

    def test_target_table_receives_every_row(self, catalog, config):
        result, write = self._run(catalog, TARGET)
        assert result.output["rows_affected"] == SOURCE_ROWS
        assert write.call_args.args[1].num_rows == SOURCE_ROWS

    def test_over_the_limit_fails_and_writes_nothing(self, catalog, config):
        config.ctas_max_rows = 20
        error, write = self._run(catalog, TARGET)
        assert isinstance(error, WriteRowLimitExceeded)
        write.assert_not_called()

    def test_without_a_target_the_read_cap_still_applies(self, catalog, config):
        result, _ = self._run(catalog, None)
        assert result.output["rows_affected"] == READ_CAP
