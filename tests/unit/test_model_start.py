"""CAT-423: a stopped model Runtime starts again, with what it was created with."""

from __future__ import annotations

from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from api.routes import workspaces as ws_routes
from core.compute import provisioner as provisioner_module
from core.compute.provisioner import WorkspaceProvisioner
from models.compute import RuntimeType, WorkspaceCreate, WorkspaceStatus
from services.serving import internal_api
from services.serving.orchestrator import DeployOrchestrator
from tests.unit.test_agents_removed import EXTRA, USER, _platform

RUNTIME_ID, VERSION = uuid4(), {"id": uuid4(), "version": 3}


async def _stopped_model(monkeypatch):
    repo, k8s, prov = _platform(monkeypatch, "model")
    ws = await ws_routes.create_workspace(
        WorkspaceCreate(name="demo", type=RuntimeType.MODEL, runtime_id=uuid4(), **EXTRA["model"]), USER, None)
    asked = k8s.create_workspace_workload.await_args.kwargs
    await prov.stop_workspace(ws.id, USER.id)
    k8s.reset_mock()
    return repo, k8s, prov, ws, asked


async def test_start_asks_for_the_workload_create_asked_for(monkeypatch):
    _repo, k8s, prov, ws, created = await _stopped_model(monkeypatch)
    minted = [MagicMock(), AsyncMock(), AsyncMock()]
    for name, mint in zip(("_mint_lake_credential", "_mint_model_key", "_mint_serving_token"), minted):
        monkeypatch.setattr(prov, name, mint)
    await prov.start_workspace(ws.id, USER.id)
    started = k8s.create_workspace_workload.await_args.kwargs
    assert started.pop("ssh_nodeport") is None
    assert started == created
    assert started["pvc_name"] is None and started["spec"].create_ingress is False
    assert not any(m.called for m in minted)
    k8s.apply_secret.assert_not_awaited()
    calls = [c[0] for c in k8s.mock_calls]
    assert calls.index("apply_model_network_policy") < calls.index("create_workspace_workload")


async def test_nothing_changes_when_the_model_is_not_known(monkeypatch):
    repo, k8s, prov, ws, _ = await _stopped_model(monkeypatch)
    monkeypatch.setattr(prov, "_model_artifact", AsyncMock(side_effect=ValueError("no")))
    with pytest.raises(ValueError):
        await prov.start_workspace(ws.id, USER.id)
    assert repo.row.status == WorkspaceStatus.STOPPED and k8s.mock_calls == []


def _compute_against_serving(monkeypatch, token="secret"):
    """The provisioner's call, answered by serving's real route."""
    app = FastAPI()
    app.include_router(internal_api.router)
    config = SimpleNamespace(internal_token="secret", own_url="http://serving:8000")
    app.state.config = config
    app.state.orchestrator = DeployOrchestrator(config=config, registry=None, deployments=None, dsn="")
    app.state.deployments = SimpleNamespace(
        version_served_by=lambda rid: VERSION if rid == str(RUNTIME_ID) else None)
    monkeypatch.setattr(provisioner_module.httpx, "AsyncClient",
                        partial(httpx.AsyncClient, transport=httpx.ASGITransport(app=app)))
    settings = SimpleNamespace(serving_url="http://serving:8000", serving_internal_token=token)
    prov = WorkspaceProvisioner(repository=MagicMock(), k8s=AsyncMock(), settings=settings)
    return prov, app.state.orchestrator


async def test_serving_gives_what_it_gave_at_create(monkeypatch):
    prov, orchestrator = _compute_against_serving(monkeypatch)
    assert await prov._model_artifact(RUNTIME_ID) == orchestrator.artifact_env(VERSION)


async def test_a_container_no_deployment_uses_is_not_started(monkeypatch):
    prov, _ = _compute_against_serving(monkeypatch)
    with pytest.raises(ValueError, match="promote a version"):
        await prov._model_artifact(uuid4())


async def test_serving_answers_only_the_service_token(monkeypatch):
    prov, _ = _compute_against_serving(monkeypatch, token="wrong")
    with pytest.raises(ValueError, match="did not answer"):
        await prov._model_artifact(RUNTIME_ID)
