"""WS 1f047daf: workspace Deployments must use the Recreate strategy.

The workload mounts a Longhorn RWO PVC. The default RollingUpdate strategy
surges a second pod during any rollout (image change, resume race, spec
update) that can never mount the volume the old pod still holds — the rollout
wedges forever (live specimens: docs/reliability/results/round-0/).
"""

import dataclasses

import pytest

from core.compute.config import get_compute_settings
from core.compute.k8s_client import (
    ContainerResources,
    K8sClient,
    WorkspacePodSpec,
)


class _Captured:
    deployment = None


class _FakeApps:
    def __init__(self, captured):
        self._captured = captured

    async def create_namespaced_deployment(self, namespace, body):
        self._captured.deployment = body


class _FakeCore:
    async def create_namespaced_service(self, namespace, body):
        pass


class _FakeNet:
    async def create_namespaced_ingress(self, namespace, body):
        pass


@pytest.mark.asyncio
async def test_workspace_deployment_uses_recreate_strategy(monkeypatch):
    settings = dataclasses.replace(get_compute_settings(), dry_run=False)
    client = K8sClient(settings=settings)
    captured = _Captured()

    async def _noop_load():
        return None

    monkeypatch.setattr(client, "load", _noop_load)
    monkeypatch.setattr(client, "_apps", lambda: _FakeApps(captured))
    monkeypatch.setattr(client, "_core", lambda: _FakeCore())
    monkeypatch.setattr(client, "_net", lambda: _FakeNet())

    spec = WorkspacePodSpec(
        slug="strat-test",
        runtime_image="registry/workspace-jupyterlab:latest",
        runtime_app_port=8888,
        resources=ContainerResources(cpus=1.0, memory_mb=1024),
        env_vars={},
        init_containers=[],
        extra_volumes=[],
    )
    await client.create_workspace_workload(
        namespace="catalyst-ws-strat-test",
        spec=spec,
        pvc_name="ws-strat-test",
    )

    dep = captured.deployment
    assert dep is not None, "Deployment was not created"
    strategy = dep.spec.strategy
    assert strategy is not None, (
        "Deployment has no explicit strategy — defaults to RollingUpdate, "
        "which wedges rollouts over the RWO PVC"
    )
    assert strategy.type == "Recreate"
