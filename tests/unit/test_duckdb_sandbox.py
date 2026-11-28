"""H1 (security review wave 1): every query connection spills into its own
private directory, so no query can read another query's spill files.

Before the fix all connections in a pod shared ``DUCKDB_TEMP_DIR``. DuckDB
adds the temp directory to ``allowed_directories`` when external access is
disabled, so ``read_blob('<temp dir>/**')`` returned other users' spilled
column blocks in plaintext.
"""

import gc
import os
import stat
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import duckdb
import pytest

from core.duckdb_sandbox import open_connection
from core.sql_guard import lock_down


def _cfg(root, **overrides):
    values = dict(memory_limit="64MB", threads=1, temp_directory=str(root),
                  max_result_rows=0, streaming_enabled=False)
    values.update(overrides)
    return SimpleNamespace(**values)


def _children(root):
    return sorted(os.listdir(root))


def _temp_dir_of(con):
    return con.execute("SELECT current_setting('temp_directory')").fetchone()[0]


class TestPrivateSpillDirectory:
    def test_each_connection_gets_a_fresh_0700_subdirectory(self, tmp_path):
        a, b = open_connection(_cfg(tmp_path)), open_connection(_cfg(tmp_path))
        try:
            dir_a, dir_b = _temp_dir_of(a), _temp_dir_of(b)
            assert dir_a != dir_b
            for d in (dir_a, dir_b):
                assert os.path.dirname(d) == str(tmp_path)
                assert stat.S_IMODE(os.stat(d).st_mode) == 0o700
        finally:
            a.close()
            b.close()

    def test_close_removes_the_directory_and_is_idempotent(self, tmp_path):
        con = open_connection(_cfg(tmp_path))
        con.close()
        con.close()
        assert _children(tmp_path) == []

    def test_abandoned_connection_is_cleaned_up(self, tmp_path):
        con = open_connection(_cfg(tmp_path))
        assert len(_children(tmp_path)) == 1
        del con
        gc.collect()
        assert _children(tmp_path) == []

    def test_context_manager_closes(self, tmp_path):
        with open_connection(_cfg(tmp_path)) as con:
            assert con.execute("SELECT 42").fetchone() == (42,)
        assert _children(tmp_path) == []

    def test_memory_limit_and_threads_are_applied(self, tmp_path):
        with open_connection(_cfg(tmp_path, memory_limit="96MB", threads=2)) as con:
            assert con.execute("SELECT current_setting('threads')").fetchone()[0] == 2
            limit = con.execute("SELECT current_setting('memory_limit')").fetchone()[0]
            assert limit.startswith("91") or "MiB" in limit or "MB" in limit

    def test_missing_root_is_created(self, tmp_path):
        root = tmp_path / "spill" / "root"
        with open_connection(_cfg(root)) as con:
            assert os.path.dirname(_temp_dir_of(con)) == str(root)


class TestCrossConnectionIsolation:
    @pytest.fixture
    def pair(self, tmp_path):
        attacker = open_connection(_cfg(tmp_path))
        victim = open_connection(_cfg(tmp_path))
        victim_dir = _temp_dir_of(victim)
        with open(os.path.join(victim_dir, "duckdb_temp_storage_1.tmp"), "w") as fh:
            fh.write("SSN-SECRET-0001")
        with open(os.path.join(str(tmp_path), "rootfile"), "w") as fh:
            fh.write("ROOT")
        lock_down(attacker)
        yield SimpleNamespace(attacker=attacker, victim_dir=victim_dir, root=str(tmp_path))
        attacker.close()
        victim.close()

    def test_root_glob_is_refused(self, pair):
        with pytest.raises(duckdb.PermissionException):
            pair.attacker.execute(f"SELECT filename FROM read_blob('{pair.root}/**')").fetchall()

    def test_other_connection_dir_is_refused(self, pair):
        with pytest.raises(duckdb.PermissionException):
            pair.attacker.execute(f"SELECT content FROM read_blob('{pair.victim_dir}/**')").fetchall()

    def test_dotdot_escape_from_own_dir_is_refused(self, pair):
        own = _temp_dir_of(pair.attacker)
        victim = os.path.basename(pair.victim_dir)
        for path in (f"{own}/../{victim}/duckdb_temp_storage_1.tmp", f"{own}/../rootfile", f"{own}*/**"):
            with pytest.raises(duckdb.PermissionException):
                pair.attacker.execute(f"SELECT content FROM read_blob('{path}')").fetchall()

    def test_own_dir_never_contains_other_connections_files(self, pair):
        own = _temp_dir_of(pair.attacker)
        rows = pair.attacker.execute(f"SELECT content FROM read_blob('{own}/**')").fetchall()
        assert all("SSN-SECRET" not in str(r) for r in rows)


# ------------------------------------------------------- core.query wiring --

@pytest.fixture
def catalog():
    cat = MagicMock()
    cat.list_namespaces.return_value = []
    with patch("core.query._get_available_views", return_value={}), \
         patch("core.query._get_fusion_identifiers", return_value={}):
        yield cat


class TestQueryPathsUsePrivateDirs:
    def test_setup_uses_a_private_subdir_and_close_removes_it(self, catalog, tmp_path):
        from core.query import _setup_duckdb_with_tables

        with patch("config.settings.get_duckdb_config", return_value=_cfg(tmp_path)):
            con, _ = _setup_duckdb_with_tables(catalog, "SELECT 1")
            temp_dir = _temp_dir_of(con)
            assert os.path.dirname(temp_dir) == str(tmp_path)
            with pytest.raises(duckdb.PermissionException):
                con.execute(f"SELECT * FROM read_blob('{tmp_path}/**')").fetchall()
            con.close()
        assert _children(tmp_path) == []

    def test_setup_failure_removes_the_directory(self, catalog, tmp_path):
        from core.query import _setup_duckdb_with_tables

        catalog.list_namespaces.return_value = ["c.n"]
        catalog.list_tables.return_value = ["t"]

        def deny(_tables):
            raise PermissionError("denied")

        with patch("config.settings.get_duckdb_config", return_value=_cfg(tmp_path)):
            with pytest.raises(PermissionError):
                _setup_duckdb_with_tables(catalog, "SELECT * FROM c.n.t", policy_resolver=deny)
        assert _children(tmp_path) == []

    def test_query_sql_success_and_error_leave_nothing_behind(self, catalog, tmp_path):
        from core.query import query_sql

        with patch("config.settings.get_duckdb_config", return_value=_cfg(tmp_path)):
            assert query_sql(catalog, "SELECT 6 * 7 AS x").to_pydict() == {"x": [42]}
            with pytest.raises(duckdb.Error):
                query_sql(catalog, "SELECT 1 / 'x'::INTEGER")
        assert _children(tmp_path) == []

    def test_spilling_query_still_works(self, catalog, tmp_path):
        from core.query import query_sql

        with patch("config.settings.get_duckdb_config", return_value=_cfg(tmp_path)):
            result = query_sql(
                catalog,
                "SELECT count(*) AS n FROM (SELECT range AS r, md5(range::VARCHAR) AS h "
                "FROM range(3000000) ORDER BY h)",
            )
        assert result.to_pydict() == {"n": [3000000]}
        assert _children(tmp_path) == []
