"""Fakes for the application deploy tests: the compute repository's deploy
methods and the application's pod as the deploy worker sees them."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

from core.compute.deploy_origin import bounded
from core.compute.repository import BEING_TRANSFERRED, BeingTransferred
from models.auth import CurrentUser, PermissionMatrix
from services.compute import app_deploys

OWNER_ID = UUID("11111111-1111-1111-1111-111111111111")
OTHER_ID = UUID("33333333-3333-3333-3333-333333333333")
RUNTIME_ID = UUID("22222222-2222-2222-2222-222222222222")
TARGET = "def5678" + "0" * 33

FETCH_OUT = f"PREV:abc1234\nPREVREF:main\nTARGET:{TARGET}\nREQS:yes"
INSTALL_OUT = "INSTALL_OK"
CHECKOUT_OUT = "SHA:def5678"


def user(user_id: UUID = OWNER_ID, super_admin: bool = False) -> CurrentUser:
    return CurrentUser(
        id=user_id, supabase_id=None, email="dev@example.com", display_name="Dev",
        role=None, groups=[], is_super_admin=super_admin,
        effective_permissions=PermissionMatrix(), is_service_account=False,
    )


def workspace(type_: str = "application"):
    return SimpleNamespace(
        id=RUNTIME_ID, slug="ws-abc", name="proj--web", status="ready", type=type_,
        namespace="catalyst-ws-abc", owner_id=OWNER_ID, last_started_at=None,
        ready_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        access_tier="private", workspace_ref=None, project_ref="acme/web",
    )


class FakeRepo:
    """Mirrors ComputeRepository: get_deploys / append_deploy (newest first,
    last 5) and the compute_app_deploys methods."""

    def __init__(self, history: list[dict] | None = None, type_: str = "application"):
        self.workspace = workspace(type_)
        self.history = list(history or [])
        self.rows: dict[str, dict] = {}
        self.steps: list[str] = []
        self.audits: list[tuple[str, dict]] = []
        self.transferring = False

    def resolve_effective_access(self, _id, _user_id):
        return None

    def log_deployment_audit(self, *, action, actor_id, details, workspace_id=None):
        self.audits.append((action, details))

    def get_workspace(self, _id):
        return self.workspace

    def owner_email(self, _id):
        return "olga@example.com"

    def get_deploys(self, _id):
        return list(self.history)

    def append_deploy(self, _id, sha, ref, at, note=""):
        self.history = [{"sha": sha, "ref": ref, "at": at, "note": note}] + self.history[:4]
        return list(self.history)

    def commits_that_failed(self, _id):
        ended = {s: {r["commit_sha"] for r in self.rows.values() if r["status"] == s}
                 for s in ("failed", "succeeded")}
        return ended["failed"] - ended["succeeded"] - {None}

    def create_app_deploy(self, workspace_id, kind, ref, requested_by, origin=None):
        if self.transferring:
            raise BeingTransferred(BEING_TRANSFERRED)
        if any(r["status"] in ("queued", "running") for r in self.rows.values()):
            return None
        now = datetime.now(timezone.utc)
        row = {"id": uuid4(), "workspace_id": workspace_id, "kind": kind, "ref": ref,
               "status": "queued", "step": "queued", "commit_sha": None, "previous_sha": None,
               "reason": None, "log_tail": None, "requested_by": requested_by,
               "created_at": now, "updated_at": now, "finished_at": None,
               **bounded(origin)}
        self.rows[str(row["id"])] = row
        return dict(row)

    def get_app_deploy(self, deploy_id):
        row = self.rows.get(str(deploy_id))
        return dict(row) if row else None

    def latest_app_deploy(self, workspace_id, active_only=False):
        rows = [r for r in self.rows.values()
                if not active_only or r["status"] in ("queued", "running")]
        return dict(rows[-1]) if rows else None

    def update_app_deploy(self, deploy_id, **fields):
        row = self.rows.get(str(deploy_id))
        if row is None or row["status"] not in ("queued", "running"):
            return False
        if "step" in fields:
            self.steps.append(fields["step"])
        row.update(fields)
        row["updated_at"] = datetime.now(timezone.utc)
        if fields.get("status") in ("succeeded", "failed"):
            row["finished_at"] = row["updated_at"]
        return True

    def list_app_deploys(self, workspace_id, limit=20):
        return [dict(r, requested_by_name="Dev") for r in reversed(self.rows.values())][:limit]

    def creation_of(self, workspace_id):
        return None

    def fail_stale_app_deploys(self, workspace_id, stale_seconds, reason):
        return 0

    def only_row(self) -> dict:
        assert len(self.rows) == 1
        return next(iter(self.rows.values()))


def container(state: str = "running", *, started: bool = True, restarts: int = 0,
              reason: str = "", ended_before: bool = False):
    """The ``workspace`` container's status as Kubernetes reports it."""
    states = {s: None for s in ("running", "waiting", "terminated")}
    states[state] = SimpleNamespace(reason=reason)
    return SimpleNamespace(
        name="workspace", ready=started and state == "running", started=started,
        restart_count=restarts, state=SimpleNamespace(**states),
        last_state=SimpleNamespace(terminated=SimpleNamespace() if ended_before else None))


CRASH_LOOP = container("waiting", started=False, restarts=4, reason="CrashLoopBackOff",
                       ended_before=True)


class FakePod:
    """The k8s client as the worker uses it. Each exec is answered by the step
    its script belongs to; ``gate`` holds the fetch until the test releases it.

    ``status`` is the application's container (up by default; None: the pod has
    no container yet). An exec in a container that is not running is refused, as
    the kubelet does. ``running=False`` is a stopped application: no Deployment."""

    def __init__(self, fetch: str = FETCH_OUT, install: str = INSTALL_OUT,
                 checkout: str = CHECKOUT_OUT, health: dict | None = None,
                 logs: str = "", running: bool = True, status=container(), replicas: int = 1):
        self.outputs = {"fetch": fetch, "install": install, "checkout": checkout}
        self.health_result = health or {"ready": True, "restart_count": 0, "crash_reason": None}
        self.logs = logs
        self.running = running
        self.status = status
        self.replicas = replicas
        self.deploy_pod = None
        self.calls: list[str] = []
        self.scripts: list[tuple[str, str]] = []
        self.stdin: dict[str, str | None] = {}
        self.restart_stamp: str | None = None
        self.restart_mock = AsyncMock()
        self.gate: asyncio.Event | None = None
        self._settings = SimpleNamespace(dry_run=False)

    @staticmethod
    def _step(script: str) -> str:
        if "echo TARGET:" in script:
            return "fetch"
        if "pip install" in script:
            return "install"
        return "checkout"

    async def exec_in_workspace(self, namespace, slug, command, container="workspace", stdin=None):
        if not self.running:
            raise RuntimeError("Workspace pod is not running")
        if self.replicas == 0 or not (self.status and self.status.state.running):
            raise ConnectionError("container not found")
        return await self._run(command, stdin)

    async def exec_in_deploy_pod(self, namespace, slug, command, stdin=None):
        assert self.deploy_pod and self.replicas == 0, "the volume is not the deploy pod's"
        return await self._run(command, stdin)

    async def _run(self, command, stdin=None):
        step = self._step(command[-1])
        self.stdin[step] = stdin
        self.calls.append(step)
        self.scripts.append((step, command[-1]))
        if step == "fetch" and self.gate is not None:
            await self.gate.wait()
        return self.outputs[step]

    async def restart_workspace_deployment(self, namespace, slug, stamp):
        await self.restart_mock(namespace, slug, stamp)
        assert self.deploy_pod is None, "the deploy pod still holds the volume"
        self.calls.append("restart")
        self.restart_stamp = stamp
        self.replicas = 1

    async def read_workspace_deployment(self, namespace, slug):
        return SimpleNamespace(spec=SimpleNamespace(replicas=self.replicas)) if self.running else None

    async def scale_workspace_deployment(self, namespace, slug, replicas):
        self.calls.append(f"scale {replicas}")
        self.replicas = replicas

    async def create_deploy_pod(self, namespace, slug, deployment, *, ttl_seconds, node=None):
        assert self.replicas == 0, "the application still holds the volume"
        self.calls.append("create deploy pod")
        self.deploy_pod = SimpleNamespace(status=SimpleNamespace(
            phase="Running", container_statuses=[container()]))

    async def read_deploy_pod(self, namespace, slug):
        return self.deploy_pod

    async def delete_deploy_pod(self, namespace, slug):
        if self.deploy_pod is not None:
            self.calls.append("delete deploy pod")
        self.deploy_pod = None

    async def read_workspace_pod(self, namespace, slug):
        if self.replicas == 0 or not self.running:
            return None
        return SimpleNamespace(
            metadata=SimpleNamespace(
                annotations={app_deploys.RESTART_ANNOTATION: self.restart_stamp},
                deletion_timestamp=None),
            spec=SimpleNamespace(node_name="node-1"),
            status=SimpleNamespace(phase="Running",
                                   container_statuses=[self.status] if self.status else None))

    async def read_workspace_logs(self, namespace, slug, tail_lines=200, previous=False):
        return self.logs

    async def health(self, namespace, slug):
        return dict(self.health_result)

    def steps(self) -> list[str]:
        return [s for s, _ in self.scripts]

    def script(self, step: str) -> str:
        return next(text for s, text in self.scripts if s == step)


class Ctx:
    """Patch the routes' repository, k8s client and health read with fakes, and
    make the start check instant."""

    def __init__(self, repo: FakeRepo, pod: FakePod | None = None):
        self.repo = repo
        self.pod = pod or FakePod()

    def __enter__(self):
        self._patches = [
            patch("services.compute.runtimes.get_repository", return_value=self.repo),
            patch("core.compute.k8s_client.get_k8s_client", return_value=self.pod),
            patch("services.compute.runtimes._runtime_health", self.pod.health),
            patch.object(app_deploys, "START_SETTLE_SECONDS", 0),
            patch.object(app_deploys, "START_POLL_SECONDS", 0),
        ]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()
        return False


def body(response) -> dict:
    return json.loads(response.body)


async def settle() -> None:
    """Let every running deploy task finish."""
    while app_deploys._TASKS:
        await asyncio.gather(*list(app_deploys._TASKS), return_exceptions=True)
