"""Perf Cycle 2 T7 regression: reconciler leader-election via a Postgres advisory
lock. Only the replica that acquires pg_try_advisory_lock sweeps; others skip.
Prevents duplicate stop/delete/hibernate when compute runs >1 replica."""

import types

import core.compute.reconciler as rec


class _FakeCursor:
    def __init__(self, got):
        self._got = got
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
    def execute(self, *a):
        pass
    def fetchone(self):
        return (self._got,)


class _FakeConn:
    def __init__(self, got):
        self._got = got
        self.autocommit = False
        self.closed = False
    def cursor(self):
        return _FakeCursor(self._got)
    def close(self):
        self.closed = True


def test_leader_acquires_lock(monkeypatch):
    conn = _FakeConn(got=True)
    import psycopg2
    monkeypatch.setattr(psycopg2, "connect", lambda cs: conn)
    result = rec._try_become_leader("postgresql://x")
    assert result is conn and conn.closed is False  # lock held; caller closes later


def test_non_leader_gets_none_and_closes(monkeypatch):
    conn = _FakeConn(got=False)
    import psycopg2
    monkeypatch.setattr(psycopg2, "connect", lambda cs: conn)
    result = rec._try_become_leader("postgresql://x")
    assert result is None and conn.closed is True  # not leader → connection released


def test_connect_failure_returns_none(monkeypatch):
    import psycopg2
    def boom(cs):
        raise RuntimeError("db down")
    monkeypatch.setattr(psycopg2, "connect", boom)
    assert rec._try_become_leader("postgresql://x") is None
