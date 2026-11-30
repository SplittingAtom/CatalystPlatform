"""CAT-216: Shield row filters and column masks are enforced at table registration.

Runs the real DuckDB path (core.query) over a mocked Iceberg catalog. Every
bypass of the old SQL-text rewrite / result-column masking is exercised.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import duckdb
import pyarrow as pa
import pytest

from core.data_policies.enforcement import (
    PolicyApplicationError,
    TablePolicy,
    apply_policy,
    build_policy_select,
    filter_columns,
    policies_from_directives,
)
from core.data_policies.masking import _mask_hash, _mask_partial
from core.data_policies.models import MaskingDirective, RowFilterDirective
from core.view_access import ViewRecord  # public by default

TABLE = "c.n.t"
RAW = pa.table({
    "id": [1, 2, 3, 4],
    "region": ["east", "west", "east", "west"],
    "ssn": ["111-11-1111", "222-22-2222", "333-33-3333", "444-44-4444"],
})
EAST_IDS = [1, 3]
RAW_SSNS = set(RAW.column("ssn").to_pylist())


def _mask(column="ssn", function="redact", **config):
    return MaskingDirective(table=TABLE, column=column, function=function, config=config, matched_policy="p")


def _policy(row_filters=("region = 'east'",), masks=(None,)):
    masks = tuple(_mask() if m is None else m for m in masks)
    return TablePolicy(tuple(row_filters), masks)


def _iceberg_table(arrow: pa.Table) -> MagicMock:
    table = MagicMock()
    schema = MagicMock()
    schema.fields = [SimpleNamespace(name=n) for n in arrow.column_names]
    table.schema.return_value = schema

    def scan(selected_fields=("*",), row_filter=None):
        s = MagicMock()
        s.row_filter = row_filter
        cols = arrow.column_names if tuple(selected_fields) == ("*",) else list(selected_fields)
        s.to_arrow.return_value = arrow.select(cols)
        s.count.return_value = arrow.num_rows
        s.selected_fields = tuple(selected_fields)
        table.last_scan = s
        return s

    table.scan.side_effect = scan
    return table


@pytest.fixture
def lake():
    iceberg = _iceberg_table(RAW)
    catalog = MagicMock()
    catalog.list_namespaces.return_value = ["c.n"]
    catalog.list_tables.return_value = ["t"]
    catalog.get_table.return_value = iceberg
    cfg = SimpleNamespace(memory_limit="256MB", threads=1, temp_directory="/tmp",
                          max_result_rows=0, streaming_enabled=False)
    with patch("core.query._get_available_views", return_value={}), \
         patch("core.query._get_fusion_identifiers", return_value={}), \
         patch("core.query.count_only_projection", return_value=None), \
         patch("config.settings.get_duckdb_config", return_value=cfg):
        yield SimpleNamespace(catalog=catalog, iceberg=iceberg, cfg=cfg)


def _resolver(policy=None, calls=None):
    policy = policy or _policy()

    def resolve(tables):
        if calls is not None:
            calls.append(tables)
        return {TABLE: policy} if TABLE in tables else {}
    return resolve


def _run(lake, sql, policy=None):
    from core.query import query_sql

    return query_sql(lake.catalog, sql, policy_resolver=_resolver(policy)).to_pydict()


# ------------------------------------------------------------- bypasses ----

class TestBypassesAreClosed:
    def test_select_star_is_filtered_and_masked(self, lake):
        out = _run(lake, "SELECT * FROM c.n.t ORDER BY id")
        assert out["id"] == EAST_IDS
        assert out["ssn"] == ["***", "***"]

    def test_comma_join(self, lake):
        out = _run(lake, "SELECT t.id, t.ssn FROM (SELECT 1 AS one) x, c.n.t t ORDER BY t.id")
        assert out == {"id": EAST_IDS, "ssn": ["***", "***"]}

    def test_alias_is_masked(self, lake):
        out = _run(lake, "SELECT ssn AS x FROM c.n.t")
        assert out["x"] == ["***", "***"]

    def test_expression_is_masked(self, lake):
        out = _run(lake, "SELECT upper(ssn) AS u, substr(ssn, 1, 3) AS p FROM c.n.t")
        assert set(out["u"]) == {"***"} and set(out["p"]) == {"***"}

    def test_subquery_and_cte(self, lake):
        sub = _run(lake, "SELECT * FROM (SELECT * FROM c.n.t) s ORDER BY id")
        cte = _run(lake, "WITH s AS (SELECT * FROM c.n.t) SELECT * FROM s ORDER BY id")
        for out in (sub, cte):
            assert out["id"] == EAST_IDS and out["ssn"] == ["***", "***"]

    def test_in_subquery_against_old_raw_name_fails(self, lake):
        with pytest.raises(duckdb.CatalogException):
            _run(lake, "SELECT * FROM _temp_c_n_t WHERE 0 IN (SELECT 0 FROM c.n.t)")

    def test_predicate_on_masked_column_cannot_probe_raw_values(self, lake):
        out = _run(lake, "SELECT count(*) AS n FROM c.n.t WHERE ssn = '111-11-1111'")
        assert out == {"n": [0]}
        assert lake.iceberg.last_scan.row_filter is None, "no pushdown of masked-column predicates"

    def test_count_star_fast_path_does_not_skip_row_filter(self, lake):
        out = _run(lake, "SELECT COUNT(*) FROM c.n.t")
        assert list(out.values()) == [[len(EAST_IDS)]]

    def test_count_star_fast_path_still_used_without_row_filter(self, lake):
        from core.query import query_sql

        query_sql(lake.catalog, "SELECT COUNT(*) FROM c.n.t",
                  policy_resolver=_resolver(TablePolicy(masks=(_mask(),))))
        assert lake.iceberg.last_scan.count.called

    def test_no_registered_relation_holds_raw_rows(self, lake):
        from core.query import _setup_duckdb_with_tables

        con, _ = _setup_duckdb_with_tables(lake.catalog, "SELECT * FROM c.n.t", policy_resolver=_resolver())
        try:
            names = con.execute(
                "SELECT database_name, schema_name, view_name FROM duckdb_views() WHERE NOT internal "
                "UNION ALL SELECT database_name, schema_name, table_name FROM duckdb_tables()"
            ).fetchall()
            assert names
            for db, schema, name in names:
                rows = con.execute(f'SELECT * FROM "{db}"."{schema}"."{name}"').fetch_arrow_table()
                if "ssn" in rows.column_names:
                    assert not RAW_SSNS & set(rows.column("ssn").to_pylist()), name
                if "region" in rows.column_names:
                    assert set(rows.column("region").to_pylist()) <= {"east"}, name
        finally:
            con.close()

    def test_catalyst_view_over_policy_table_is_filtered(self, lake):
        from core.query import query_sql

        calls = []
        with patch("core.query._get_available_views", return_value={"c.n.v": ViewRecord("SELECT * FROM c.n.t")}):
            out = query_sql(lake.catalog, "SELECT * FROM c.n.v ORDER BY id",
                            policy_resolver=_resolver(calls=calls)).to_pydict()
        assert out["id"] == EAST_IDS and out["ssn"] == ["***", "***"]
        assert any(TABLE in c for c in calls)

    def test_paginated_and_column_stats_are_enforced(self, lake):
        from core.query import query_column_stats, query_sql_paginated

        page, total = query_sql_paginated(lake.catalog, "SELECT * FROM c.n.t", 10, 0,
                                          policy_resolver=_resolver())
        assert total == len(EAST_IDS) and set(page.column("ssn").to_pylist()) == {"***"}
        stats = query_column_stats(lake.catalog, "SELECT ssn AS s FROM c.n.t", "s",
                                   policy_resolver=_resolver())
        assert stats["count"] == 2 and stats["top_values"] == [["***", 2]]


# ------------------------------------------------- resolver + pruning ----

class TestResolverAndScan:
    def test_denial_propagates(self, lake):
        from core.query import query_sql

        def deny(tables):
            raise PermissionError("Access denied to table(s): c.n.t")
        with pytest.raises(PermissionError):
            query_sql(lake.catalog, "SELECT * FROM c.n.t", policy_resolver=deny)

    def test_denial_propagates_on_count_fast_path(self, lake):
        from core.query import query_sql

        def deny(tables):
            raise PermissionError("denied")
        with pytest.raises(PermissionError):
            query_sql(lake.catalog, "SELECT COUNT(*) FROM c.n.t", policy_resolver=deny)

    def test_pruned_scan_keeps_filter_columns(self, lake):
        out = _run(lake, "SELECT id FROM c.n.t ORDER BY id", TablePolicy(("region = 'east'",)))
        assert out == {"id": EAST_IDS}
        assert "region" in lake.iceberg.last_scan.selected_fields

    def test_broken_policy_is_a_policy_error(self, lake):
        with pytest.raises(PolicyApplicationError) as exc:
            _run(lake, "SELECT * FROM c.n.t", TablePolicy(("missing_col = 1",)))
        assert "c.n.t" in str(exc.value)

    def test_streamed_table_is_filtered(self, lake):
        from core.query import query_sql

        lake.cfg.streaming_enabled = True
        reader = pa.RecordBatchReader.from_batches(RAW.schema, RAW.to_batches())
        with patch("core.query.sequential_batch_reader", return_value=reader):
            out = query_sql(lake.catalog, "SELECT id, ssn FROM c.n.t",
                            policy_resolver=_resolver()).to_pydict()
        assert sorted(out["id"]) == EAST_IDS and set(out["ssn"]) == {"***"}

    def test_fusion_hot_rows_are_filtered_too(self, lake):
        from core.query import query_sql

        hot = pa.table({"id": [5, 6], "region": ["east", "west"], "ssn": ["555", "666"]})
        with patch("core.query._get_fusion_identifiers", return_value={TABLE: "/x"}), \
             patch("core.query._fusion_hot_rows", return_value=hot):
            out = query_sql(lake.catalog, "SELECT * FROM c.n.t ORDER BY id",
                            policy_resolver=_resolver()).to_pydict()
        assert out["id"] == [1, 3, 5] and set(out["ssn"]) == {"***"}


# --------------------------------------------------------- masking SQL ----

class TestMaskingSql:
    def _apply(self, directive, values):
        table = pa.table({"v": pa.array(values, type=pa.string())})
        d = directive.model_copy(update={"column": "v"})
        return apply_policy("c.n.t", table, TablePolicy(masks=(d,))).column("v").to_pylist()

    def test_hash_matches_python(self):
        values = ["alice", None, "bob"]
        d = _mask(function="hash", hash_salt="s1", hash_length=12)
        assert self._apply(d, values) == _mask_hash(values, {"hash_salt": "s1", "hash_length": 12})

    def test_partial_matches_python(self):
        values = ["123456789", "12", None]
        d = _mask(function="partial", show_last=4, mask_char="#")
        assert self._apply(d, values) == _mask_partial(values, 4, "#")

    def test_nullify_and_unknown(self):
        assert self._apply(_mask(function="nullify"), ["a", None]) == [None, None]
        assert self._apply(_mask(function="bogus"), ["a", None]) == ["***", None]

    def test_salt_is_a_parameter_not_sql_text(self):
        sql, params = build_policy_select(["v"], TablePolicy(masks=(_mask("v", "hash", hash_salt="s3cr3t"),)))
        assert "s3cr3t" not in sql and params == ["s3cr3t"]

    def test_filter_columns_ignores_literals(self):
        policy = TablePolicy(("region = 'ssn' AND \"ID\" > 0",))
        assert filter_columns(policy, ["id", "region", "ssn"]) == {"id", "region"}

    def test_policies_grouped_by_lowercase_table(self):
        out = policies_from_directives(
            [MaskingDirective(table="C.N.T", column="ssn", function="redact", matched_policy="p")],
            [RowFilterDirective(table="c.n.t", expression="a = 1", matched_policy="p")],
        )
        assert out["c.n.t"].row_filters == ("a = 1",) and len(out["c.n.t"].masks) == 1


# ----------------------------------------------------------------- route ----

class TestRouteResolver:
    def test_resolver_evaluates_exact_registered_tables(self, monkeypatch):
        import api.routes.query as q

        seen = []

        def evaluate(tables, request):
            seen.append(tables)
            return [_mask()], [RowFilterDirective(table=TABLE, expression="x", matched_policy="p")]
        monkeypatch.setattr(q, "_evaluate_table_policies", evaluate)
        policies = q._policy_resolver(object())(frozenset({TABLE, "a.b.c"}))
        assert seen == [["a.b.c", TABLE]]
        assert policies[TABLE].row_filters == ("x",)
