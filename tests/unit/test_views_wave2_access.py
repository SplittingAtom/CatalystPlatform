"""Wave-2 L8: real group membership for view visibility; PIVOT without an IN list is refused."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from core.sql_guard import ForbiddenStatement, reject_pivot_without_in
from core.views_repository import ViewsRepository, infer_view_schema

OWNER, OTHER, VIEW = uuid4(), uuid4(), uuid4()
G1, G2 = str(uuid4()), str(uuid4())


def _repo():
    return object.__new__(ViewsRepository)


def _cursor(view_groups):
    cur = MagicMock()
    cur.fetchall.return_value = [{"group_id": g} for g in view_groups]
    return cur


def _user(*groups):
    return SimpleNamespace(id=OTHER, groups=[SimpleNamespace(id=g) for g in groups], is_active=True)


def _row(visibility="group"):
    return {"id": VIEW, "owner_id": OWNER, "visibility": visibility}


@pytest.mark.parametrize("member_of,expected", [([G1], True), ([G2], False), ([], False)])
def test_group_view_requires_membership(member_of, expected):
    with patch("core.data_policies.principal._load_user", return_value=_user(*member_of)):
        assert _repo()._can_view(_cursor([G1]), OTHER, _row()) is expected


def test_group_view_denied_when_user_cannot_be_loaded():
    with patch("core.data_policies.principal._load_user", side_effect=RuntimeError("db down")):
        assert _repo()._can_view(_cursor([G1]), OTHER, _row()) is False


def test_owner_and_public_unaffected():
    assert _repo()._can_view(_cursor([]), OWNER, _row("private")) is True
    assert _repo()._can_view(_cursor([]), OTHER, _row("public")) is True
    assert _repo()._can_view(_cursor([]), OTHER, _row("private")) is False


@pytest.mark.parametrize("sql", [
    "PIVOT t ON a USING sum(b)",
    "SELECT * FROM (PIVOT t ON a USING sum(b))",
])
def test_pivot_without_in_list_refused(sql):
    with pytest.raises(ForbiddenStatement):
        reject_pivot_without_in(sql)
    with pytest.raises(ForbiddenStatement):
        infer_view_schema(sql, policy_resolver=None)


@pytest.mark.parametrize("sql", [
    "PIVOT t ON a IN ('x', 'y') USING sum(b)",
    "SELECT * FROM t PIVOT (sum(b) FOR a IN ('x', 'y'))",
    "SELECT 1 AS a",
])
def test_pivot_with_explicit_in_list_allowed(sql):
    reject_pivot_without_in(sql)


@pytest.mark.parametrize("scope", ["all", "my", "starred", "public"])
def test_list_views_placeholders_match_params(scope):
    """REVIEW-wave3 R1: every list_views query passes exactly one param per %s."""
    from contextlib import contextmanager

    from models.views import ViewListFilters

    executed = []
    cur = MagicMock()
    cur.execute.side_effect = lambda sql, params=None: executed.append((sql, list(params or [])))
    cur.fetchone.return_value = {"count": 0, "total": 0}
    cur.fetchall.return_value = []
    repo = _repo()

    @contextmanager
    def fake_cursor():
        yield cur

    repo._get_cursor = fake_cursor
    with patch.object(ViewsRepository, "_viewer_for", return_value=SimpleNamespace(group_ids=frozenset({G1}))):
        try:
            repo.list_views(ViewListFilters(scope=scope), OWNER)
        except (KeyError, TypeError, IndexError, AttributeError):
            pass  # result mapping on the fake rows is not under test
    assert executed, "list_views ran no query"
    for sql, params in executed:
        assert sql.count("%s") == len(params), (scope, sql.count("%s"), len(params))
