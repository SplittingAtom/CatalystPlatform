"""An application that does not stay up can be fixed by pushing and deploying
again, without deleting it (CAT-415).

ac-1  the fix is fetched, installed and checked out, and the application starts
ac-2  only the pod is replaced: same Deployment, nothing minted, volume kept
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from kubernetes_asyncio import client as k8s
from kubernetes_asyncio.client.exceptions import ApiException

from core.compute.config import get_compute_settings
from core.compute.k8s_client import K8sClient
from core.compute.provisioner import WorkspaceProvisioner
from models.compute import WorkspaceStatus
from services.compute import app_deploys
from services.compute.runtimes import deploy_runtime, rollback_runtime
from tests.unit.app_deploy_fakes import (CRASH_LOOP, RUNTIME_ID, Ctx, FakePod, FakeRepo, container,
                                         settle, user)

IN_DEPLOY_POD = ["scale 0", "create deploy pod", "fetch", "install", "checkout",
                 "delete deploy pod", "restart"]
PUT_BACK = ["scale 1", "delete deploy pod"]


async def deploy(pod: FakePod, repo: FakeRepo | None = None) -> dict:
    with Ctx(repo or FakeRepo(), pod) as ctx:
        response = await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        assert response.status_code == 202
        await settle()
    return ctx.repo.only_row()


async def reached_fetch(pod: FakePod) -> None:
    for _ in range(1000):
        if "fetch" in pod.calls:
            return
        await asyncio.sleep(0)
    raise AssertionError("the deploy never reached the fetch")


# ── ac-1 ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("status", [
    CRASH_LOOP,
    container("terminated", started=False, reason="Error"),              # just crashed
    container("running", started=False, restarts=2, ended_before=True),  # about to crash again
    container("running", started=False),                                 # never listens on its port
], ids=["crash-loop", "exited", "restarted", "never-listens"])
async def test_a_deploy_fixes_an_application_whose_container_does_not_stay_up(status):
    pod = FakePod(status=status)
    row = await deploy(pod)
    assert (row["status"], row["step"], row["commit_sha"]) == ("succeeded", "done", "def5678")
    assert pod.calls == IN_DEPLOY_POD
    assert pod.replicas == 1 and pod.deploy_pod is None


async def test_a_rollback_works_after_a_deploy_that_does_not_start():
    history = [{"sha": "def5678", "ref": "main", "at": "t1", "note": ""},
               {"sha": "abc1234", "ref": "main", "at": "t0", "note": ""}]
    pod = FakePod(status=CRASH_LOOP, checkout="SHA:abc1234")
    with Ctx(FakeRepo(history), pod) as ctx:
        await rollback_runtime(RUNTIME_ID, {}, user())
        await settle()
    assert ctx.repo.only_row()["status"] == "succeeded" and pod.calls == IN_DEPLOY_POD


async def test_a_deploy_cut_off_while_the_application_was_down_can_be_repeated():
    pod = FakePod(replicas=0)
    pod.deploy_pod = SimpleNamespace(status=None)                        # its leftover
    row = await deploy(pod)
    assert row["status"] == "succeeded"
    assert pod.calls == ["scale 0", "delete deploy pod", *IN_DEPLOY_POD[1:]]


async def test_an_evicted_pod_that_stays_listed_does_not_hold_the_deploy_up():
    pod = FakePod(status=CRASH_LOOP)
    listed = pod.read_workspace_pod

    async def read(namespace, slug):
        return await listed(namespace, slug) or SimpleNamespace(
            status=SimpleNamespace(phase="Failed", container_statuses=None))

    pod.read_workspace_pod = read
    pod.exec_in_workspace = AsyncMock(side_effect=AssertionError)
    with patch.object(app_deploys, "TAKE_DOWN_TIMEOUT_SECONDS", 0):
        assert (await deploy(pod))["status"] == "succeeded"


# ── What is running is not taken down ───────────────────────────────────────

async def test_an_application_that_is_up_is_deployed_in_its_own_container():
    # Restarts long ago and a missed readiness check do not make it "not up".
    status = container(restarts=5, ended_before=True)
    status.ready = False
    pod = FakePod(status=status, install="INSTALL_FAIL\nno such package")
    row = await deploy(pod)
    assert "the previous version is still running" in row["reason"]
    assert pod.calls == ["fetch", "install"] and pod.replicas == 1


@pytest.mark.parametrize("status, why", [
    (None, "has not started yet."),
    (container("waiting", started=False, reason="PodInitializing"), "(PodInitializing)"),
    (container("waiting", started=False, reason="ImagePullBackOff"), "(ImagePullBackOff)"),
])
async def test_the_first_clone_is_not_interrupted(status, why):
    pod = FakePod(status=status)
    row = await deploy(pod)
    assert row["status"] == "failed" and why in row["reason"]
    assert pod.calls == []


async def test_a_stopped_application_is_not_started_by_a_deploy():
    pod = FakePod(running=False)
    row = await deploy(pod)
    assert row["reason"] == app_deploys.NOT_RUNNING and pod.calls == []


# ── A failure puts the application back ─────────────────────────────────────

@pytest.mark.parametrize("answers, step", [
    ({"fetch": "PREV:abc1234\nPREVREF:main\nNOREF"}, "fetch"),
    ({"install": "INSTALL_FAIL\nno such package"}, "install"),
    ({"checkout": "CHECKOUT_FAIL"}, "checkout"),
])
async def test_a_failed_step_puts_the_application_back(answers, step):
    pod = FakePod(status=CRASH_LOOP, **answers)
    row = await deploy(pod)
    assert (row["status"], row["step"], row["commit_sha"]) == ("failed", step, None)
    assert "previous version is still running" not in row["reason"]
    assert pod.calls[-2:] == PUT_BACK
    assert pod.replicas == 1 and pod.deploy_pod is None and "restart" not in pod.calls


async def test_a_deploy_pod_that_does_not_start_puts_the_application_back():
    pod = FakePod(status=CRASH_LOOP)
    pod.read_deploy_pod = AsyncMock(return_value=None)
    with patch.object(app_deploys, "DEPLOY_POD_TIMEOUT_SECONDS", 0):
        row = await deploy(pod)
    assert "could not be opened" in row["reason"] and pod.replicas == 1


async def test_a_restart_that_fails_does_not_leave_the_application_down():
    pod = FakePod(status=CRASH_LOOP)
    pod.restart_mock.side_effect = ConnectionError("api server away")
    row = await deploy(pod)
    assert (row["status"], row["step"]) == ("failed", "restart")
    assert "still running" not in row["reason"] and pod.replicas == 1


async def test_compute_stopping_mid_deploy_puts_the_application_back():
    pod = FakePod(status=CRASH_LOOP)
    pod.gate = asyncio.Event()
    with Ctx(FakeRepo(), pod) as ctx:
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await reached_fetch(pod)
        assert pod.replicas == 0
        for task in list(app_deploys._TASKS):
            task.cancel()
        await settle()
    assert pod.replicas == 1 and pod.deploy_pod is None
    assert "compute service restarted" in ctx.repo.only_row()["reason"]


@pytest.mark.parametrize("newer", [True, False])
async def test_a_superseded_deploy_leaves_a_newer_ones_pod_alone(newer):
    pod, repo = FakePod(status=CRASH_LOOP), FakeRepo()
    pod.gate = asyncio.Event()
    with Ctx(repo, pod):
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await reached_fetch(pod)
        repo.only_row()["status"] = "failed"
        if newer:
            repo.create_app_deploy(RUNTIME_ID, "deploy", "main", None)
        pod.gate.set()
        await settle()
    assert (pod.replicas, pod.deploy_pod is None) == ((0, False) if newer else (1, True))


# ── What is sent to Kubernetes ──────────────────────────────────────────────

def client() -> K8sClient:
    c = K8sClient(SimpleNamespace(dry_run=False))
    c.load = AsyncMock()
    c.core, c.apps, c.net = AsyncMock(), AsyncMock(), AsyncMock()
    c._core, c._apps, c._net = (lambda: c.core), (lambda: c.apps), (lambda: c.net)
    return c


async def test_the_deploy_pod_has_the_applications_volume_but_not_its_credentials_or_traffic():
    app = k8s.V1Container(
        name="workspace", image="registry/python-app:1", image_pull_policy="Always",
        command=["sh", "-c", "foundry-app-run -- gunicorn app:app"],
        env=[k8s.V1EnvVar(name="CATALYST_API_KEY", value="pk_live_owner")],
        env_from=[k8s.V1EnvFromSource(config_map_ref=k8s.V1ConfigMapEnvSource(name="envvars-abc"))],
        resources=k8s.V1ResourceRequirements(limits={"cpu": "1"}))
    volume = k8s.V1Volume(name="workspace-data", persistent_volume_claim=(
        k8s.V1PersistentVolumeClaimVolumeSource(claim_name="ws-abc")))
    template = k8s.V1PodSpec(
        containers=[app], volumes=[volume, k8s.V1Volume(name="pkg-reqs")],
        image_pull_secrets=[k8s.V1LocalObjectReference(name="pull")],
        security_context=k8s.V1PodSecurityContext(fs_group=1000))
    deployment = SimpleNamespace(spec=SimpleNamespace(template=SimpleNamespace(spec=template)))

    c = client()
    await c.create_deploy_pod("ns", "abc", deployment, ttl_seconds=60, node="node-1")
    pod = c.core.create_namespaced_pod.await_args.kwargs["body"]
    sent = str(pod.to_dict())
    assert "pk_live_owner" not in sent and "gunicorn" not in sent
    made = pod.spec.containers[0]
    assert made.image == app.image and made.env is None and made.env_from == app.env_from
    assert made.resources == app.resources and pod.spec.volumes == [volume]
    assert pod.spec.security_context.fs_group == 1000 and pod.spec.active_deadline_seconds == 60
    assert pod.spec.automount_service_account_token is False
    # The application's Service, Deployment and pod reads select on this label.
    assert "catalyst.io/workspace-slug" not in pod.metadata.labels


async def test_restart_brings_the_application_back_and_scaling_touches_nothing_else():
    c = client()
    await c.scale_workspace_deployment("ns", "abc", 0)
    assert c.apps.patch_namespaced_deployment.await_args.kwargs["body"] == {"spec": {"replicas": 0}}
    await c.restart_workspace_deployment("ns", "abc", "t1")
    spec = c.apps.patch_namespaced_deployment.await_args.kwargs["body"]["spec"]
    assert spec["replicas"] == 1
    assert spec["template"] == {"metadata": {"annotations": {app_deploys.RESTART_ANNOTATION: "t1"}}}


async def test_stopping_an_application_also_removes_its_deploy_pod():
    c = client()
    await c.delete_workspace_workload("ns", "abc")
    c.core.delete_namespaced_pod.assert_awaited_once_with("deploy-abc", "ns")
    c.core.delete_namespaced_persistent_volume_claim.assert_not_awaited()


# ── Starting an application that crash-loops ────────────────────────────────

@dataclass
class Cluster:
    """Refuses a second Deployment of the same name, as Kubernetes does."""
    exists: bool = True

    async def create(self, **_):
        if self.exists:
            raise ApiException(status=409, reason="Conflict")
        self.exists = True

    async def delete(self, *_):
        self.exists = False


@pytest.mark.parametrize("status, exists", [(WorkspaceStatus.ERROR, True),
                                            (WorkspaceStatus.STOPPED, False)])
async def test_start_replaces_the_workload_of_an_application_in_error(status, exists):
    ws = MagicMock(
        id=uuid4(), slug="abc", status=status, type="application", owner_id=uuid4(),
        package_id=None, app_port=8080, cpus=1, memory_mb=512, storage_gb=1, subdomain="web",
        access_tier="workspace", namespace="ns", project_ref="acme/site", workspace_ref=None,
        app_command="run", app_health_path=None, idle_timeout_minutes=30, protocol_port=None,
        headless_service_account_id=None, token_quota_monthly=None, always_on=False,
        ingress_host="web.example")
    ws.name = "site--web"
    repo = MagicMock()
    repo.get_workspace.return_value = ws
    repo.get_runtime.return_value = SimpleNamespace(
        id=uuid4(), slug="python-app", image="img", app_port=8080,
        status=SimpleNamespace(value="ready"))
    repo.get_workspace_project_ref.return_value = "acme/site"
    cluster, kube = Cluster(exists), AsyncMock()
    kube.create_workspace_workload.side_effect = cluster.create
    kube.delete_workspace_workload.side_effect = cluster.delete
    p = WorkspaceProvisioner(repository=repo, k8s=kube, settings=get_compute_settings())
    p._lake_tables_on_start = AsyncMock(return_value=())
    p._mint_lake_credential = MagicMock(return_value=("", None))
    p._revoke_lake_credential = MagicMock(return_value=True)
    p._mint_model_key = AsyncMock(return_value=("", None))
    p._revoke_model_key = AsyncMock(return_value=True)
    p._mint_serving_token = AsyncMock(return_value=("", None))
    p._revoke_serving_token = AsyncMock(return_value=True)
    p._git_rekey_container = AsyncMock(return_value=None)
    p._apply_env_injection = AsyncMock(return_value=([], [], []))
    p._apply_mcp_tokens = AsyncMock(return_value=[])
    p._emit_injected = MagicMock()

    await p.start_workspace(ws.id, ws.owner_id)
    assert cluster.exists
    assert kube.delete_workspace_workload.await_count == (1 if exists else 0)
    kube.delete_pvc.assert_not_awaited()
