"""Every native write to a table must evict it from the read-only get_table cache.

The cache (C0-F4) is what the REST `load_table` path reads through
(`use_cache=True`), so a native mutation that forgets to invalidate leaves
Trino/Spark/PyIceberg clients reading a pre-commit schema for the whole TTL —
a native/REST parity break with no error anywhere to notice it by.

`get_table`'s own docstring states the contract ("Writes call
invalidate_table_cache()"). This checks the code actually honours it, rather
than trusting each future mutator to remember: the guard is structural, so a
newly added write path fails here the moment it lands.
"""

import ast
import pathlib

import pytest

CATALOG_SOURCE = pathlib.Path(__file__).resolve().parents[2] / "core" / "catalog.py"

# Calls that COMMIT to an Iceberg table. `update_schema`/`overwrite`/
# `update_spec` are unambiguous; `delete` and `append` also name ordinary
# list/dict operations, so those only count when the receiver looks like a
# table — otherwise every method that builds a list would trip the guard.
UNAMBIGUOUS_COMMITS = {"update_schema", "overwrite", "update_spec"}
TABLE_ONLY_COMMITS = {"delete", "append"}
TABLE_RECEIVERS = {"table", "tbl", "iceberg_table"}

# Either invalidator is acceptable: _cache_invalidate() clears the listing
# caches AND the table cache, so create/drop paths are covered by it.
INVALIDATORS = {"invalidate_table_cache", "_cache_invalidate"}

# Methods that intentionally commit without invalidating, with the reason.
# Keep this empty unless there is a real one — it is an escape hatch, not a
# place to silence the guard.
EXEMPT: dict[str, str] = {}


def _catalog_methods() -> list[ast.FunctionDef]:
    tree = ast.parse(CATALOG_SOURCE.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "Catalog":
            return [n for n in node.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    raise AssertionError("class Catalog not found in core/catalog.py")


def _called_attributes(fn: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            names.add(node.func.attr)
    return names


def _is_table_receiver(func: ast.Attribute) -> bool:
    receiver = func.value
    if isinstance(receiver, ast.Name):
        return receiver.id in TABLE_RECEIVERS or receiver.id.endswith("_table")
    if isinstance(receiver, ast.Attribute):
        return receiver.attr in TABLE_RECEIVERS or receiver.attr.endswith("_table")
    return False


def _commits(fn: ast.AST) -> bool:
    for node in ast.walk(fn):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        attr = node.func.attr
        if attr in UNAMBIGUOUS_COMMITS:
            return True
        if attr in TABLE_ONLY_COMMITS and _is_table_receiver(node.func):
            return True
    return False


def _committing_methods() -> list[tuple[str, set[str]]]:
    return [(fn.name, _called_attributes(fn)) for fn in _catalog_methods() if _commits(fn)]


def test_the_guard_finds_the_write_paths_it_is_meant_to_guard():
    """If this ever goes empty the rest of the file silently proves nothing."""
    names = {name for name, _ in _committing_methods()}
    assert {"add_column", "drop_column", "rename_column", "update_column"} <= names


@pytest.mark.parametrize("method_name", [name for name, _ in _committing_methods()])
def test_committing_method_invalidates_the_table_cache(method_name):
    called = dict(_committing_methods())[method_name]
    if method_name in EXEMPT:
        pytest.skip(f"{method_name}: {EXEMPT[method_name]}")
    assert called & INVALIDATORS, (
        f"Catalog.{method_name} commits to a table but never calls "
        f"{' or '.join(sorted(INVALIDATORS))}. A REST client reading through "
        f"get_table(use_cache=True) would keep seeing the pre-commit state "
        f"until the TTL expires."
    )


class TestBothCacheLayersAreCleared:
    """A write has to clear the in-process table cache AND the Valkey cache of
    REST loadTable responses. Clearing only the first left an external engine
    reading a cached pre-write response; clearing only the second left the UI's
    own reads stale."""

    def test_single_table_invalidation_hits_both_layers(self):
        from unittest.mock import patch

        from core.catalog import Catalog

        cat = Catalog()
        cat._table_cache.set("c.n.t", "stale")
        with patch("core.iceberg_rest_cache.invalidate_identifier") as rest:
            cat.invalidate_table_cache("c.n.t")
        assert cat._table_cache.get("c.n.t") is None
        rest.assert_called_once_with("c.n.t")

    def test_clear_all_hits_both_layers(self):
        from unittest.mock import patch

        from core.catalog import Catalog

        cat = Catalog()
        cat._table_cache.set("c.n.t", "stale")
        with patch("core.iceberg_rest_cache.invalidate_all") as rest:
            cat.invalidate_table_cache()
        assert cat._table_cache.get("c.n.t") is None
        rest.assert_called_once()

    def test_a_valkey_failure_never_breaks_the_write(self):
        from unittest.mock import patch

        from core.catalog import Catalog

        cat = Catalog()
        with patch("core.iceberg_rest_cache.invalidate_identifier",
                   side_effect=RuntimeError("valkey down")):
            cat.invalidate_table_cache("c.n.t")  # must not raise

    def test_identifier_split_matches_the_rest_cache_key(self):
        """The native side speaks catalog.namespace.table; the REST cache is
        keyed by (namespace, table). Getting this seam wrong invalidates
        nothing, silently."""
        from unittest.mock import patch

        from core import iceberg_rest_cache

        with patch("core.iceberg_rest_cache.invalidate_table") as inv:
            iceberg_rest_cache.invalidate_identifier("baseball.mlb.batting")
        inv.assert_called_once_with("baseball.mlb", "batting")

    def test_a_bare_namespace_is_not_treated_as_a_table(self):
        from unittest.mock import patch

        from core import iceberg_rest_cache

        with patch("core.iceberg_rest_cache.invalidate_table") as inv:
            iceberg_rest_cache.invalidate_identifier("baseball.mlb")
        inv.assert_not_called()
