"""Review follow-up (WS c580a1ab): stall/error messages must not stick to a
runtime that recovered — the READY transition clears status_message."""

from contextlib import contextmanager
from uuid import uuid4

from core.compute.repository import ComputeRepository
from models.compute import WorkspaceStatus


class _Cursor:
    def __init__(self):
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))


def _repo_with_cursor(cursor):
    repo = ComputeRepository.__new__(ComputeRepository)

    @contextmanager
    def _get_cursor():
        yield cursor

    repo._get_cursor = _get_cursor
    return repo


def test_clear_status_message_nulls_the_column():
    cursor = _Cursor()
    repo = _repo_with_cursor(cursor)
    repo.update_workspace_status(
        uuid4(), WorkspaceStatus.READY, clear_status_message=True,
    )
    sql, _ = cursor.executed[0]
    assert "status_message = NULL" in sql


def test_none_status_message_leaves_column_unchanged():
    cursor = _Cursor()
    repo = _repo_with_cursor(cursor)
    repo.update_workspace_status(uuid4(), WorkspaceStatus.READY)
    sql, _ = cursor.executed[0]
    assert "status_message" not in sql
