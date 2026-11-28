"""CAT-214: SELECT-only classification and the DuckDB read-only sandbox."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import duckdb
import pytest
import yaml

from core.sql_guard import ReadOnlyViolation, lock_down, require_single_select
from core.view_access import ViewRecord  # public by default


CORPUS_PATH = Path(__file__).resolve().parents[1] / "sql_guard_corpus.yaml"


def _load_corpus() -> list[dict]:
    """The corpus shared with the Go classifier (mcp/internal/sqlguard, CAT-221)."""
    with CORPUS_PATH.open(encoding="utf-8") as fh:
        cases = yaml.safe_load(fh)["cases"]
    assert cases, "empty SQL guard corpus"
    return cases


CORPUS = _load_corpus()


def _case_id(case: dict) -> str:
    return repr(case["sql"])[:60]


class TestRequireSingleSelect:
    @pytest.mark.parametrize(
        "case", [c for c in CORPUS if c["python"] == "accept"], ids=_case_id
    )
    def test_corpus_accepts(self, case):
        require_single_select(case["sql"])

    @pytest.mark.parametrize(
        "case", [c for c in CORPUS if c["python"] == "reject"], ids=_case_id
    )
    def test_corpus_rejects(self, case):
        with pytest.raises(ReadOnlyViolation) as exc:
            require_single_select(case["sql"])
        if "error" in case:
            assert case["error"] in str(exc.value)

    def test_corpus_is_well_formed(self):
        for case in CORPUS:
            assert case["python"] in ("accept", "reject"), case
            if "go" in case:
                assert case["go"] in ("accept", "reject"), case
                assert case.get("why"), f"go override without why: {case}"

    def test_parser_crash_fails_closed(self):
        broken = MagicMock()
        broken.extract_statements.side_effect = RuntimeError("boom")
        with patch("core.sql_guard.duckdb.connect", return_value=broken):
            with pytest.raises(ReadOnlyViolation):
                require_single_select("SELECT 1")


class TestLockDown:
    def test_blocks_file_and_network_access_and_cannot_be_undone(self, tmp_path):
        con = duckdb.connect()
        con.execute("CREATE TABLE lake AS SELECT 42 AS answer")
        lock_down(con)

        assert con.execute("SELECT answer FROM lake").fetchone() == (42,)
        for sql in (
            f"SELECT * FROM read_text('{__file__}')",
            f"SELECT * FROM read_csv('{__file__}')",
            f"COPY (SELECT 1) TO '{tmp_path / 'x.csv'}'",
            f"ATTACH '{tmp_path / 'x.db'}' AS x",
        ):
            with pytest.raises(duckdb.PermissionException):
                con.execute(sql)
        with pytest.raises(duckdb.InvalidInputException):
            con.execute("SET enable_external_access = true")
        assert not (tmp_path / "x.csv").exists()


class TestQuerySqlReadOnly:
    """core.query.query_sql(read_only=True) executes on a locked-down connection."""

    @pytest.fixture
    def empty_catalog(self):
        catalog = MagicMock()
        catalog.list_namespaces.return_value = []
        with patch("core.query._get_available_views", return_value={}), \
             patch("core.query._get_fusion_identifiers", return_value={}):
            yield catalog

    def test_read_only_query_cannot_read_files(self, empty_catalog):
        from core.query import query_sql

        with pytest.raises(duckdb.PermissionException):
            query_sql(empty_catalog, f"SELECT * FROM read_text('{__file__}')", read_only=True)

    def test_read_only_query_still_answers(self, empty_catalog):
        from core.query import query_sql

        assert query_sql(empty_catalog, "SELECT 6 * 7 AS x", read_only=True).to_pydict() == {"x": [42]}

    def test_default_path_is_sandboxed_too(self, empty_catalog):
        """CAT-215: the lockdown is no longer opt-in."""
        from core.query import query_sql

        with pytest.raises(duckdb.PermissionException):
            query_sql(empty_catalog, f"SELECT count(*) AS n FROM read_text('{__file__}')")


class TestReadOnlyReviewFixes:
    """Security review of CAT-214: re-check after view expansion; no retry when blocked."""

    @pytest.fixture
    def catalog(self):
        catalog = MagicMock()
        catalog.list_namespaces.return_value = []
        return catalog

    def test_view_text_cannot_smuggle_statements(self, catalog):
        from core.query import query_sql

        evil = ("SELECT 1 AS a) SELECT 1; CREATE TABLE pwn AS SELECT 99 AS a; "
                "WITH c_n_v AS (SELECT * FROM pwn")
        with patch("core.query._get_available_views", return_value={"c.n.v": ViewRecord(evil)}), \
             patch("core.query._get_fusion_identifiers", return_value={}):
            with pytest.raises(ReadOnlyViolation):
                query_sql(catalog, "SELECT * FROM c.n.v", read_only=True)

    def test_blocked_read_only_query_is_not_retried(self, catalog):
        import core.query as q

        with patch("core.query._get_available_views", return_value={}), \
             patch("core.query._get_fusion_identifiers", return_value={}), \
             patch.object(q, "_setup_duckdb_with_tables", wraps=q._setup_duckdb_with_tables) as setup:
            with pytest.raises(duckdb.PermissionException):
                q.query_sql(catalog, f"SELECT * FROM read_text('{__file__}')", read_only=True)
        assert setup.call_count == 1
