"""What a stop, a deletion or a transfer leaves behind when the request or the
compute process ends before the work does (CAT-399), and a name that is taken
(CAT-419)."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import psycopg2
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from kubernetes_asyncio.client import ApiException

from api.middleware.timeout import TimeoutConfig, TimeoutMiddleware
from api.routes import workspaces as ws_routes
from core.compute.repository import ComputeRepository, SubdomainTaken
from models.compute import WorkspaceStatus
from services.compute import app_deploys
from tests.unit.test_failed_first_start import client
from tests.unit.test_failing_runtime_not_purged import UP, Repo, cluster, provisioner, runtime
from tests.unit.test_shared_applications import OWNER, TRANSFER, _app, world  # noqa: F401

NOW = datetime.now(timezone.utc)


def _held(status, *, ago=0, deleted=False, **over):
    then = NOW - timedelta(seconds=ago)
    row = runtime(status, deleted_at=then if deleted else None)
    return Repo().hold(row.model_copy(update={"updated_at": then, **over}))


def _refresh(repo, k8s):
    p = provisioner(repo, k8s)
    p._revoke_model_key = AsyncMock(return_value=True)
    try:
        return asyncio.run(p.refresh_workspace_runtime_status(repo.row.id)), p
    except ApiException:
        return repo.row, p


# ── the request ends first ─────────────────────────────────────────────────

def test_a_transfer_answers_at_once_and_outlives_the_request(world):  # noqa: F811
    """Live, the pod took longer than the 30 s a request may last: 504."""
    w = world()
    done = w.prov.transfer_workspace.side_effect

    async def slow(*a):
        await asyncio.sleep(0.6)
        return await done(*a)
    w.prov.transfer_workspace.side_effect = slow
    config = TimeoutConfig()
    config.default_timeout = 0.3
    outer = FastAPI()
    outer.add_middleware(TimeoutMiddleware, config=config)
    from api.middleware.auth import get_current_user
    from services.compute import runtime_transfer
    outer.include_router(runtime_transfer.router)
    outer.dependency_overrides[get_current_user] = lambda: OWNER
    outer.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None
    method, path, body = TRANSFER[0]
    with TestClient(outer) as c:
        r = c.request(method, path.format(id=w.ws.id), json=body)
        assert r.status_code == 202 and r.json()["status"] == "running"
        assert c.get(r.json()["status_url"]).json()["status"] == "running"
        deadline = time.monotonic() + 5
        while not c.get(r.json()["status_url"]).json()["done"] and time.monotonic() < deadline:
            time.sleep(0.05)
        assert c.get(r.json()["status_url"]).json()["transferred"] is True
    assert not app_deploys._TASKS


# ── the cluster refuses ────────────────────────────────────────────────────

@pytest.mark.parametrize("part", ["apps.delete_namespaced_deployment",
                                  "net.delete_namespaced_ingress"])
async def test_a_refused_teardown_is_not_reported_as_done(part):
    c = client()
    api, call = part.split(".")
    getattr(getattr(c, api), call).side_effect = ApiException(status=500)
    with pytest.raises(ApiException):
        await c.delete_workspace_workload("ns", "abc")
    c.net.delete_namespaced_ingress.assert_awaited_once()     # the rest is still attempted
    for call in ("delete_namespaced_deployment",):
        getattr(c.apps, call).side_effect = ApiException(status=404)
    c.net.delete_namespaced_ingress.side_effect = ApiException(status=404)
    await c.delete_workspace_workload("ns", "abc")            # gone already is fine


# ── compute restarts half-way ──────────────────────────────────────────────

def test_a_stop_cut_off_after_the_workload_went_revokes_the_credentials():
    key = uuid4()
    repo = _held("stopping", ago=120, lake_key_id=key)
    row, p = _refresh(repo, cluster(None))
    assert row.status == "stopped"
    p._lake_repo.deactivate_key_by_id.assert_called_once_with(key)
    p._revoke_model_key.assert_awaited_once()


def test_a_stop_that_is_under_way_is_left_alone():
    row, p = _refresh(_held("stopping", lake_key_id=uuid4()), cluster(None))
    assert row.status == "stopping"
    p._lake_repo.deactivate_key_by_id.assert_not_called()


def test_a_deletion_cut_off_before_the_workload_went_is_finished_not_undone():
    k8s = cluster(UP)
    fresh = _held("terminating", deleted=True)
    assert _refresh(fresh, k8s)[0].status == "terminating"    # under way
    k8s.delete_workspace_workload.assert_not_awaited()
    repo = _held("terminating", ago=120, deleted=True)
    row, _ = _refresh(repo, k8s)
    assert row.status == "terminated" and row.terminated_at is not None
    k8s.delete_workspace_workload.assert_awaited_once()


def test_a_deletion_is_not_recorded_while_a_part_of_the_workload_is_left():
    """The address is free once the row is terminated; an Ingress left behind
    would then answer for the next application of that name."""
    k8s = cluster(None)
    k8s.delete_workspace_workload.side_effect = ApiException(status=500)
    repo = _held("error", ago=120, deleted=True)
    assert _refresh(repo, k8s)[0].status == "error"
    k8s.delete_workspace_workload.side_effect = None
    assert _refresh(repo, k8s)[0].status == "terminated"


# ── a name that is taken ───────────────────────────────────────────────────

def _violation(constraint):
    class Violation(psycopg2.errors.UniqueViolation):
        diag = SimpleNamespace(constraint_name=constraint)
    return Violation("duplicate key value violates unique constraint")


def test_only_the_address_constraint_reads_as_a_taken_address():
    for constraint, expected in (("uq_compute_workspaces_subdomain", SubdomainTaken),
                                 ("compute_workspaces_slug_key", psycopg2.errors.UniqueViolation)):
        repo = ComputeRepository.__new__(ComputeRepository)
        cursor = MagicMock()
        cursor.__enter__.return_value.execute.side_effect = _violation(constraint)
        cursor.__exit__.return_value = False
        repo._get_cursor = lambda: cursor
        with pytest.raises(expected):
            repo.update_workspace_status(uuid4(), WorkspaceStatus.STOPPING)


def test_stopping_a_deleted_application_whose_address_is_taken_answers_409(world):  # noqa: F811
    w = world(_app(status=WorkspaceStatus.TERMINATED))
    w.prov.stop_workspace.side_effect = SubdomainTaken()
    r = w.call(OWNER, "POST", "/runtimes/{id}/stop")
    assert r.status_code == 409 and "in use by another application" in r.json()["detail"]


async def test_creating_an_application_with_a_taken_name_answers_409(monkeypatch):
    prov = MagicMock()
    prov.create_workspace = AsyncMock(side_effect=SubdomainTaken("shop"))
    repo = MagicMock()
    repo.get_runtime.return_value = None
    monkeypatch.setattr(ws_routes, "get_provisioner", lambda: prov)
    monkeypatch.setattr(ws_routes, "get_repository", lambda: repo)
    monkeypatch.setattr(ws_routes, "_require_module_edit", lambda _u: None)
    monkeypatch.setattr(ws_routes, "_require_scope_membership", AsyncMock())
    monkeypatch.setattr("services.compute.clone_token.with_clone_token",
                        AsyncMock(side_effect=lambda payload, *a, **k: payload))
    from models.compute import WorkspaceCreate
    payload = WorkspaceCreate(name="shop", type="application", runtime_id=uuid4(),
                              subdomain="shop", access_tier="private",
                              project_clone_url="https://git.example/acme/web.git")
    root = SimpleNamespace(id=uuid4(), email="r@example.com", is_super_admin=True,
                           is_service_account=False)
    with pytest.raises(HTTPException) as e:
        await ws_routes.create_workspace(payload, root, None)
    assert e.value.status_code == 409
    assert "'shop' is in use" in e.value.detail and "constraint" not in e.value.detail
