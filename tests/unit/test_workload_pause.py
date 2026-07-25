"""Pause / unpause guards and honesty (spec e9523fa8 D12, WS 19bc35e4).

The interesting behaviour here is not that pause works — it is everything that
must refuse, and the fact that a PARTIAL freeze has to report itself as one. A
PID namespace ignores SIGSTOP sent to its own init, so an image whose server is
pid 1 keeps serving through a pause; claiming a full freeze in that case would
be a lie the UI repeats.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from models.auth import CurrentUser, PermissionMatrix
from models.compute import WorkspaceStatus
from services.compute.runtimes import (
    _pid1_frozen,
    _signalled,
    pause_runtime,
    router,
    unpause_runtime,
)

OWNER_ID = UUID("11111111-1111-1111-1111-111111111111")
RUNTIME_ID = UUID("22222222-2222-2222-2222-222222222222")
CONTAINER_ID = UUID("33333333-3333-3333-3333-333333333333")


def _user(user_id: UUID = OWNER_ID, is_super_admin: bool = False) -> CurrentUser:
    return CurrentUser(
        id=user_id, supabase_id=None, email="dev@example.com", display_name="Dev",
        role=None, groups=[], is_super_admin=is_super_admin,
        effective_permissions=PermissionMatrix(), is_service_account=False,
    )


def _workspace(*, status="ready", wtype="development"):
    return SimpleNamespace(
        id=RUNTIME_ID, slug="ws-abc", name="proj--dev", status=status, type=wtype,
        namespace="catalyst-ws-abc", runtime_id=CONTAINER_ID, memory_mb=2048,
        owner_id=OWNER_ID, paused_at=None,
    )


class FakeRepo:
    def __init__(self, workspace, *, supports_pause=True):
        self.workspace = workspace
        self.container = SimpleNamespace(
            id=CONTAINER_ID, name="JupyterLab", supports_pause=supports_pause)
        self.status_updates = []
        self.pause_marks = []

    def get_workspace(self, _id):
        return self.workspace

    def get_runtime(self, _id):
        return self.container

    def update_workspace_status(self, _id, status, status_message=None, **_kw):
        self.status_updates.append((status, status_message))

    def mark_workspace_paused(self, _id, paused=True):
        self.pause_marks.append(paused)


class _Ctx:
    """Patches the three module-level seams the pause routes reach through."""

    def __init__(self, repo, *, flag=True, exec_out="SIGNALLED:4\nPID1:T"):
        self.repo = repo
        self.flag = flag
        self.exec_out = exec_out
        self.exec_mock = AsyncMock(return_value=exec_out)

    def __enter__(self):
        self._patches = [
            patch("services.compute.runtimes.get_repository", return_value=self.repo),
            patch("config.settings.is_feature_enabled", return_value=self.flag),
            patch("core.compute.k8s_client.get_k8s_client",
                  return_value=SimpleNamespace(exec_in_workspace=self.exec_mock)),
            patch("services.compute.runtimes._publish_pause_event"),
        ]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()
        return False


# ── output parsing ──────────────────────────────────────────────────────────

class TestSignalParsing:
    def test_signalled_reads_the_count(self):
        assert _signalled("SIGNALLED:4\nPID1:T") == 4

    def test_signalled_defaults_to_zero_when_absent_or_garbage(self):
        assert _signalled("") == 0
        assert _signalled("SIGNALLED:not-a-number") == 0

    def test_pid1_frozen_only_when_state_is_T(self):
        assert _pid1_frozen("SIGNALLED:4\nPID1:T") is True
        assert _pid1_frozen("SIGNALLED:4\nPID1:S") is False

    def test_pid1_frozen_is_false_when_the_probe_is_missing(self):
        # An older container image, or a truncated exec: assume the weaker
        # claim rather than reporting a freeze we cannot evidence.
        assert _pid1_frozen("SIGNALLED:4") is False


# ── refusals ────────────────────────────────────────────────────────────────

class TestPauseRefusals:
    async def test_flag_off_makes_pause_inert(self):
        repo = FakeRepo(_workspace())
        with _Ctx(repo, flag=False):
            with pytest.raises(HTTPException) as e:
                await pause_runtime(RUNTIME_ID, _user())
        assert e.value.status_code == 409
        assert "workloads.pause_enabled" in e.value.detail
        assert repo.status_updates == []

    @pytest.mark.parametrize("wtype", ["application", "agent"])
    async def test_only_development_may_pause(self, wtype):
        repo = FakeRepo(_workspace(wtype=wtype))
        with _Ctx(repo):
            with pytest.raises(HTTPException) as e:
                await pause_runtime(RUNTIME_ID, _user())
        assert e.value.status_code == 409
        # The reason names the type — the BFF relays this to the tooltip.
        assert wtype in e.value.detail

    async def test_only_a_running_workload_may_pause(self):
        repo = FakeRepo(_workspace(status="stopped"))
        with _Ctx(repo):
            with pytest.raises(HTTPException) as e:
                await pause_runtime(RUNTIME_ID, _user())
        assert e.value.status_code == 409
        assert "stopped" in e.value.detail

    async def test_container_opting_out_refuses(self):
        repo = FakeRepo(_workspace(), supports_pause=False)
        with _Ctx(repo):
            with pytest.raises(HTTPException) as e:
                await pause_runtime(RUNTIME_ID, _user())
        assert e.value.status_code == 409
        assert "does not support pause" in e.value.detail

    async def test_nothing_to_freeze_refuses_rather_than_lying(self):
        # Only pid 1 exists: SIGSTOP from inside the namespace is ignored, so
        # reporting success would claim a pause that did not happen.
        repo = FakeRepo(_workspace())
        with _Ctx(repo, exec_out="SIGNALLED:0\nPID1:S"):
            with pytest.raises(HTTPException) as e:
                await pause_runtime(RUNTIME_ID, _user())
        assert e.value.status_code == 409
        assert "PID 1" in e.value.detail
        assert repo.status_updates == []

    async def test_not_your_workload(self):
        repo = FakeRepo(_workspace())
        with _Ctx(repo):
            with pytest.raises(HTTPException) as e:
                await pause_runtime(RUNTIME_ID, _user(user_id=uuid4()))
        assert e.value.status_code == 403


# ── the happy paths, full and partial ───────────────────────────────────────

class TestPauseOutcomes:
    async def test_full_freeze_reports_full(self):
        repo = FakeRepo(_workspace())
        with _Ctx(repo, exec_out="SIGNALLED:4\nPID1:T"):
            result = await pause_runtime(RUNTIME_ID, _user())
        assert result == {"paused": True, "processes": 4, "memory_held_mb": 2048, "full": True}
        status, message = repo.status_updates[0]
        assert status is WorkspaceStatus.PAUSED
        assert message.startswith("Paused by user")
        assert repo.pause_marks == [True]

    async def test_partial_freeze_says_so(self):
        # pid 1 survived: children frozen, server still serving.
        repo = FakeRepo(_workspace())
        with _Ctx(repo, exec_out="SIGNALLED:4\nPID1:S"):
            result = await pause_runtime(RUNTIME_ID, _user())
        assert result["full"] is False
        assert result["paused"] is True
        _status, message = repo.status_updates[0]
        assert message.startswith("Partially paused")
        assert "PID 1" in message

    async def test_pause_holds_memory_and_says_how_much(self):
        repo = FakeRepo(_workspace())
        with _Ctx(repo):
            result = await pause_runtime(RUNTIME_ID, _user())
        # Pause trades RAM for instant resume; the number is the honest cost.
        assert result["memory_held_mb"] == 2048

    async def test_super_admin_may_pause_another_users_workload(self):
        repo = FakeRepo(_workspace())
        with _Ctx(repo):
            result = await pause_runtime(RUNTIME_ID, _user(user_id=uuid4(), is_super_admin=True))
        assert result["paused"] is True


class TestUnpause:
    async def test_unpause_restores_ready_and_clears_the_pause_stamp(self):
        repo = FakeRepo(_workspace(status="paused"))
        with _Ctx(repo):
            result = await unpause_runtime(RUNTIME_ID, _user())
        assert result == {"paused": False, "processes": 4}
        status, message = repo.status_updates[0]
        assert status is WorkspaceStatus.READY
        assert message == "Resumed from pause"
        # Clearing paused_at is what resets the auto-hibernate deadline.
        assert repo.pause_marks == [False]

    async def test_unpause_refuses_a_workload_that_is_not_paused(self):
        repo = FakeRepo(_workspace(status="ready"))
        with _Ctx(repo):
            with pytest.raises(HTTPException) as e:
                await unpause_runtime(RUNTIME_ID, _user())
        assert e.value.status_code == 409
        assert "not paused" in e.value.detail

    async def test_unpause_sends_SIGCONT_not_SIGSTOP(self):
        repo = FakeRepo(_workspace(status="paused"))
        with _Ctx(repo) as ctx:
            await unpause_runtime(RUNTIME_ID, _user())
        script = ctx.exec_mock.await_args.args[2][-1]
        assert "kill -CONT" in script
        assert "kill -STOP" not in script


class TestExecScript:
    async def test_script_never_signals_pid_1_or_its_own_shell(self):
        # Stopping our own exec session would strand the request; pid 1 is
        # skipped because the kernel ignores the signal there anyway.
        repo = FakeRepo(_workspace())
        with _Ctx(repo) as ctx:
            await pause_runtime(RUNTIME_ID, _user())
        script = ctx.exec_mock.await_args.args[2][-1]
        assert 'skip=" 1 "' in script
        assert "self=$$" in script
        # ...and it walks the ancestor chain, not just the immediate shell.
        assert "/proc/$p/stat" in script


class TestRouteOrdering:
    def test_quota_is_declared_before_the_runtime_id_parameter(self):
        """`/runtimes/quota` must win over `/runtimes/{runtime_id}`.

        FastAPI matches in declaration order and runtime_id is typed UUID, so
        the wrong order turns the quota preflight into a 422 rather than
        falling through.
        """
        paths = [r.path for r in router.routes]
        assert paths.index("/runtimes/quota") < paths.index("/runtimes/{runtime_id}")
