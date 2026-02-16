"""Tests for row-level filter SQL rewriting."""

from core.data_policies.models import RowFilterDirective
from core.data_policies.row_filter import apply_row_filters


def test_empty_directives():
    sql = "SELECT * FROM catalog.ns.tbl"
    assert apply_row_filters(sql, []) == sql


def test_single_table():
    directives = [
        RowFilterDirective(
            table="catalog.ns.tbl",
            expression="active = true",
            matched_policy="p-1",
        )
    ]
    result = apply_row_filters("SELECT * FROM catalog.ns.tbl", directives)
    assert "(SELECT * FROM catalog.ns.tbl WHERE active = true)" in result
    assert "AS __rf_0" in result


def test_multiple_tables():
    directives = [
        RowFilterDirective(
            table="c.n.t1",
            expression="active = true",
            matched_policy="p-1",
        ),
        RowFilterDirective(
            table="c.n.t2",
            expression="region = 'us'",
            matched_policy="p-2",
        ),
    ]
    sql = "SELECT * FROM c.n.t1 JOIN c.n.t2 ON c.n.t1.id = c.n.t2.id"
    result = apply_row_filters(sql, directives)
    assert "(SELECT * FROM c.n.t1 WHERE active = true)" in result
    assert "(SELECT * FROM c.n.t2 WHERE region = 'us')" in result


def test_join_query():
    directives = [
        RowFilterDirective(
            table="c.n.orders",
            expression="status = 'shipped'",
            matched_policy="p-1",
        )
    ]
    sql = "SELECT * FROM c.n.users JOIN c.n.orders ON c.n.users.id = c.n.orders.user_id"
    result = apply_row_filters(sql, directives)
    assert "(SELECT * FROM c.n.orders WHERE status = 'shipped')" in result
    # c.n.users should NOT be wrapped
    assert "FROM c.n.users " in result


def test_case_insensitive():
    directives = [
        RowFilterDirective(
            table="c.n.tbl",
            expression="active = true",
            matched_policy="p-1",
        )
    ]
    result = apply_row_filters("SELECT * from c.n.tbl", directives)
    assert "(SELECT * FROM c.n.tbl WHERE active = true)" in result


def test_no_false_partial_matches():
    """Table name should not be replaced inside identifiers or strings."""
    directives = [
        RowFilterDirective(
            table="c.n.t",
            expression="active = true",
            matched_policy="p-1",
        )
    ]
    # c.n.tbl should NOT be affected even though it starts with c.n.t
    sql = "SELECT * FROM c.n.tbl WHERE x = 1"
    result = apply_row_filters(sql, directives)
    assert result == sql  # No match, so no change


def test_no_directives_returns_original():
    sql = "SELECT 1"
    assert apply_row_filters(sql, []) == sql
