"""Lake keys: renewed by the reconciler, revoked on stop, never fatal (CAT-381)."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

import core.compute.reconciler as rec
from core.compute.config import get_compute_settings
from core.compute.metrics import LAKE_KEY_UNUSABLE, observe_lake_keys
from core.compute.provisioner import WorkspaceProvisioner


def _stop(k8s):
    ws = SimpleNamespace(id=uuid4(), slug="s", namespace="ws-s", locked=False, lake_key_id=uuid4(),
                         model_key_id=None, status="ready", type="application")
    repo = MagicMock()
    repo.get_workspace.return_value = ws
    p = WorkspaceProvisioner(repository=repo, k8s=k8s, settings=get_compute_settings())
    p._lake_repo = MagicMock()
    return ws, p


def test_stop_revokes_the_lake_key():
    ws, p = _stop(AsyncMock())
    asyncio.run(p.stop_workspace(ws.id, uuid4()))
    p._lake_repo.deactivate_key_by_id.assert_called_once_with(ws.lake_key_id)


def test_failed_stop_leaves_the_key_of_a_workload_that_may_still_run():
    k8s = AsyncMock()
    k8s.delete_workspace_workload.side_effect = RuntimeError("api down")
    ws, p = _stop(k8s)
    with pytest.raises(RuntimeError):
        asyncio.run(p.stop_workspace(ws.id, uuid4()))
    p._lake_repo.deactivate_key_by_id.assert_not_called()


def _sweep(repo):
    repo.list_workspaces_for_user.return_value = []
    repo.get_reaper_config.return_value = {"orphan_retention_hours": 0}
    k8s = AsyncMock()
    k8s.cluster_metrics.return_value = {}
    return asyncio.run(rec.reconcile_once(repo, k8s, orphan_cleanup=False))


def test_sweep_renews():
    repo = MagicMock()
    repo.renew_lake_keys.return_value = 3
    assert _sweep(repo)["lake_keys_renewed"] == 3


def test_failed_renewal_does_not_stop_the_sweep():
    repo = MagicMock()
    repo.renew_lake_keys.side_effect = RuntimeError("db")
    assert _sweep(repo)["errors"] == 1
    repo.list_workspaces_for_user.assert_called()


def test_gauge_shows_each_reason_and_survives_a_database_error():
    repo = MagicMock()
    repo.count_unusable_lake_keys.return_value = {"expired": 2, "revoked": 1, "missing": 0}
    observe_lake_keys(repo)
    repo.count_unusable_lake_keys.side_effect = RuntimeError("db")
    observe_lake_keys(repo)
    assert LAKE_KEY_UNUSABLE.labels(reason="expired")._value.get() == 2
    assert LAKE_KEY_UNUSABLE.labels(reason="revoked")._value.get() == 1
