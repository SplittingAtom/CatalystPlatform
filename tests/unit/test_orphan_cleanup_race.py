"""Round 4: orphan-namespace cleanup TOCTOU + terminating-namespace creates.

Observed live (round-3 harness, 1/350 creates): the reconciler's orphan
cleanup snapshots DB rows, then lists namespaces — a namespace created in
that window (row inserted after the snapshot) is reaped as an "orphan"
mid-create; the create then fails on NamespaceTerminating 403s with an
opaque 500.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from core.compute.reconciler import _cleanup_orphan_namespaces


def _ns(name, slug, age_seconds):
    return SimpleNamespace(
        metadata=SimpleNamespace(
            name=name,
            labels={"catalyst.io/workspace-slug": slug,
                    "app.kubernetes.io/managed-by": "catalyst-compute"},
            creation_timestamp=datetime.now(timezone.utc)
            - timedelta(seconds=age_seconds),
        ),
    )


class _Cursor:
    def __init__(self, rows_by_query_order):
        # list of lists: consecutive execute() calls return these row sets
        self._results = list(rows_by_query_order)
        self._current = []

    def execute(self, sql, params=None):
        self._current = self._results.pop(0) if self._results else []

    def fetchall(self):
        return self._current

    def fetchone(self):
        return self._current[0] if self._current else None


def _repo(cursor):
    repo = SimpleNamespace()

    @contextmanager
    def _get_cursor():
        yield cursor

    repo._get_cursor = _get_cursor
    return repo


class _K8s:
    def __init__(self, namespaces):
        self._namespaces = namespaces
        self.deleted = []

    async def load(self):
        pass

    def _core(self):
        outer = self

        class _Core:
            async def list_namespace(self, label_selector=None):
                return SimpleNamespace(items=outer._namespaces)

        return _Core()

    async def delete_namespace(self, name):
        self.deleted.append(name)


async def test_young_orphan_namespace_is_not_reaped():
    # A namespace created seconds ago with no DB row yet = a create in
    # flight, NOT an orphan. Reaping it kills the provisioning run.
    cursor = _Cursor([[]])  # bulk row query: no rows known
    k8s = _K8s([_ns("catalyst-ws-fresh", "fresh", age_seconds=5)])
    deleted = await _cleanup_orphan_namespaces(_repo(cursor), k8s)
    assert deleted == 0
    assert k8s.deleted == []


async def test_old_orphan_namespace_is_reaped():
    cursor = _Cursor([[], []])  # bulk query empty; per-candidate recheck empty
    k8s = _K8s([_ns("catalyst-ws-stale", "stale", age_seconds=7200)])
    deleted = await _cleanup_orphan_namespaces(_repo(cursor), k8s)
    assert deleted == 1
    assert k8s.deleted == ["catalyst-ws-stale"]


async def test_recheck_rescues_row_inserted_after_snapshot():
    # Bulk query missed the row (inserted after the snapshot); the
    # per-candidate re-check finds it — namespace must survive.
    cursor = _Cursor([[], [{"slug": "late-row"}]])
    k8s = _K8s([_ns("catalyst-ws-late-row", "late-row", age_seconds=7200)])
    deleted = await _cleanup_orphan_namespaces(_repo(cursor), k8s)
    assert deleted == 0
    assert k8s.deleted == []


async def test_ensure_namespace_terminating_gives_clear_error(monkeypatch):
    import dataclasses

    from core.compute.config import get_compute_settings
    from core.compute.k8s_client import ApiException, K8sClient

    settings = dataclasses.replace(get_compute_settings(), dry_run=False)
    client = K8sClient(settings=settings)

    async def _noop_load():
        return None

    class _Core:
        async def create_namespace(self, body):
            raise ApiException(status=409)

        async def read_namespace(self, name):
            return SimpleNamespace(
                status=SimpleNamespace(phase="Terminating"),
            )

    monkeypatch.setattr(client, "load", _noop_load)
    monkeypatch.setattr(client, "_core", lambda: _Core())
    monkeypatch.setattr(
        "core.compute.k8s_client._TERMINATING_WAIT_SECONDS", 0.1,
        raising=False,
    )

    with pytest.raises(RuntimeError) as exc:
        await client.ensure_namespace("catalyst-ws-x")
    assert "terminating" in str(exc.value).lower()
