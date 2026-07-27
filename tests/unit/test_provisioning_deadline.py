"""WS c580a1ab: provisioning deadline + first-boot error surfacing.

Baseline defects (docs/reliability/path-map.md stall points 2,3,4,5,6,22):
- no deadline: a runtime whose pod never starts stays `provisioning` forever;
- ImagePullBackOff / Unschedulable / FailedMount are never surfaced;
- first-boot CrashLoopBackOff is never detected (gate excludes PROVISIONING);
- a transient Deployment-read miss flips `provisioning` → `stopped` (permanent
  wedge, since `stopped` is skipped by every later reconcile).
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from core.compute.config import get_compute_settings
from core.compute.provisioner import WorkspaceProvisioner
from models.compute import Workspace, WorkspaceStatus


def _workspace(status=WorkspaceStatus.PROVISIONING, age_seconds=30):
    now = datetime.now(timezone.utc)
    created = now - timedelta(seconds=age_seconds)
    return Workspace(
        id=uuid4(), slug="dl-test", name="deadline test", description=None,
        status=status, status_message="Workload created; pulling image",
        runtime_id=uuid4(), package_id=None, template_id=None,
        cpus=1.0, memory_mb=1024, storage_gb=5,
        namespace="catalyst-ws-dl-test", ingress_host=None, ssh_nodeport=None,
        locked=False, owner_id=uuid4(),
        created_at=created, updated_at=created, ready_at=None,
        last_started_at=None, last_stopped_at=None, terminated_at=None,
    )


class _Repo:
    """Fake repository: returns fresh Workspace copies, records updates."""

    def __init__(self, workspace):
        self._ws = workspace
        self.status_updates = []
        self.phase_updates = []

    def get_workspace(self, _id):
        return self._ws

    def update_workspace_status(self, _id, status, status_message=None, **kw):
        self.status_updates.append((status, status_message))
        self._ws = self._ws.model_copy(
            update={"status": status, "status_message": status_message}
        )

    def set_provision_phase(self, _id, phase):
        self.phase_updates.append(phase)
        self._ws = self._ws.model_copy(update={"provision_phase": phase})


def _container_status(waiting_reason=None, restarts=0, last_exit=None,
                      last_reason=""):
    waiting = (SimpleNamespace(reason=waiting_reason, message="")
               if waiting_reason else None)
    last_term = (SimpleNamespace(exit_code=last_exit, reason=last_reason)
                 if last_exit is not None or last_reason else None)
    return SimpleNamespace(
        name="workspace",
        ready=False,
        restart_count=restarts,
        state=SimpleNamespace(waiting=waiting, running=None, terminated=None),
        last_state=SimpleNamespace(terminated=last_term),
    )


def _pod(phase="Pending", container_statuses=(), conditions=(),
         init_container_statuses=()):
    return SimpleNamespace(
        status=SimpleNamespace(
            phase=phase,
            container_statuses=list(container_statuses),
            init_container_statuses=list(init_container_statuses),
            conditions=list(conditions),
        ),
    )


class _K8s:
    def __init__(self, deployment="present", ready_replicas=0, pod=None,
                 events=()):
        self._deployment = deployment
        self._ready = ready_replicas
        self._pod = pod
        self._events = list(events)

    async def read_workspace_deployment(self, namespace, slug):
        if self._deployment is None:
            return None
        return SimpleNamespace(status=SimpleNamespace(ready_replicas=self._ready))

    async def read_workspace_pod(self, namespace, slug):
        return self._pod

    async def read_workspace_pod_events(self, namespace, slug):
        return self._events

    async def read_ssh_nodeport(self, namespace, slug):
        return None


def _provisioner(repo, k8s):
    return WorkspaceProvisioner(
        repository=repo, k8s=k8s, settings=get_compute_settings(),
    )


async def test_provisioning_within_deadline_stays_provisioning():
    repo = _Repo(_workspace(age_seconds=30))
    k8s = _K8s(pod=_pod(container_statuses=[
        _container_status(waiting_reason="ContainerCreating")]))
    ws = await _provisioner(repo, k8s).refresh_workspace_runtime_status(repo._ws.id)
    assert ws.status == WorkspaceStatus.PROVISIONING


async def test_provisioning_past_deadline_flips_to_error():
    deadline = get_compute_settings().provisioning_deadline_seconds
    repo = _Repo(_workspace(age_seconds=deadline + 60))
    k8s = _K8s(pod=_pod(container_statuses=[
        _container_status(waiting_reason="ContainerCreating")]))
    ws = await _provisioner(repo, k8s).refresh_workspace_runtime_status(repo._ws.id)
    assert ws.status == WorkspaceStatus.ERROR
    assert "did not become ready" in (ws.status_message or "").lower()


async def test_image_pull_backoff_is_surfaced_in_status_message():
    repo = _Repo(_workspace(age_seconds=60))
    k8s = _K8s(pod=_pod(container_statuses=[
        _container_status(waiting_reason="ImagePullBackOff")]))
    ws = await _provisioner(repo, k8s).refresh_workspace_runtime_status(repo._ws.id)
    assert ws.status == WorkspaceStatus.PROVISIONING  # still retrying
    assert "imagepullbackoff" in (ws.status_message or "").lower().replace(" ", "")


async def test_image_pull_backoff_past_deadline_names_the_cause():
    deadline = get_compute_settings().provisioning_deadline_seconds
    repo = _Repo(_workspace(age_seconds=deadline + 60))
    k8s = _K8s(pod=_pod(container_statuses=[
        _container_status(waiting_reason="ImagePullBackOff")]))
    ws = await _provisioner(repo, k8s).refresh_workspace_runtime_status(repo._ws.id)
    assert ws.status == WorkspaceStatus.ERROR
    assert "pull" in (ws.status_message or "").lower()


async def test_first_boot_crashloop_flips_to_error():
    repo = _Repo(_workspace(age_seconds=90))
    k8s = _K8s(pod=_pod(
        phase="Running",
        container_statuses=[_container_status(
            waiting_reason="CrashLoopBackOff", restarts=3, last_exit=127)],
    ))
    ws = await _provisioner(repo, k8s).refresh_workspace_runtime_status(repo._ws.id)
    assert ws.status == WorkspaceStatus.ERROR
    assert "crash" in (ws.status_message or "").lower()


async def test_unschedulable_is_surfaced():
    repo = _Repo(_workspace(age_seconds=60))
    pod = _pod(conditions=[SimpleNamespace(
        type="PodScheduled", status="False", reason="Unschedulable",
        message="0/4 nodes are available: insufficient memory.")])
    k8s = _K8s(pod=pod)
    ws = await _provisioner(repo, k8s).refresh_workspace_runtime_status(repo._ws.id)
    assert ws.status == WorkspaceStatus.PROVISIONING
    assert "unschedulable" in (ws.status_message or "").lower() or \
        "capacity" in (ws.status_message or "").lower()


async def test_failed_mount_event_is_surfaced():
    repo = _Repo(_workspace(age_seconds=120))
    events = [{"type": "Warning", "reason": "FailedMount",
               "message": "MountVolume.MountDevice failed ... already mounted "
                          "or mount point busy"}]
    k8s = _K8s(pod=_pod(container_statuses=[
        _container_status(waiting_reason="ContainerCreating")]), events=events)
    ws = await _provisioner(repo, k8s).refresh_workspace_runtime_status(repo._ws.id)
    assert "mount" in (ws.status_message or "").lower()


async def test_transient_missing_deployment_does_not_flip_to_stopped():
    repo = _Repo(_workspace(age_seconds=20))
    k8s = _K8s(deployment=None)
    ws = await _provisioner(repo, k8s).refresh_workspace_runtime_status(repo._ws.id)
    assert ws.status == WorkspaceStatus.PROVISIONING, (
        "a transient Deployment-read miss during provisioning must not wedge "
        "the runtime in stopped"
    )


async def test_missing_deployment_past_deadline_errors():
    deadline = get_compute_settings().provisioning_deadline_seconds
    repo = _Repo(_workspace(age_seconds=deadline + 60))
    k8s = _K8s(deployment=None)
    ws = await _provisioner(repo, k8s).refresh_workspace_runtime_status(repo._ws.id)
    assert ws.status == WorkspaceStatus.ERROR


async def test_ready_workspace_missing_deployment_still_flips_to_stopped():
    # Existing hibernate/external-delete behavior must not regress.
    repo = _Repo(_workspace(status=WorkspaceStatus.READY, age_seconds=9999))
    k8s = _K8s(deployment=None)
    ws = await _provisioner(repo, k8s).refresh_workspace_runtime_status(repo._ws.id)
    assert ws.status == WorkspaceStatus.STOPPED
