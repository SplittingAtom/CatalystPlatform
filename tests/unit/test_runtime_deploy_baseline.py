"""Deploy history must include the commit that was running before the first
explicit deploy, or `rollback_runtime` has nothing to roll back to (WS abde2124).

`_do_deploy` captures the working copy's HEAD before the checkout; when the
history is empty, or its newest entry is not that commit, the captured commit is
recorded first (as the baseline) so the new deploy lands on top of it.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID

import pytest
from fastapi import HTTPException

from models.auth import CurrentUser, PermissionMatrix
from services.compute.runtimes import _do_deploy, rollback_runtime

OWNER_ID = UUID("11111111-1111-1111-1111-111111111111")
RUNTIME_ID = UUID("22222222-2222-2222-2222-222222222222")
EXEC_OUT = "PREV:abc1234\nPREVREF:main\nSHA:def5678"


def _user() -> CurrentUser:
    return CurrentUser(
        id=OWNER_ID, supabase_id=None, email="dev@example.com", display_name="Dev",
        role=None, groups=[], is_super_admin=False,
        effective_permissions=PermissionMatrix(), is_service_account=False,
    )


def _workspace():
    return SimpleNamespace(
        id=RUNTIME_ID, slug="ws-abc", name="proj--web", status="ready", type="application",
        namespace="catalyst-ws-abc", owner_id=OWNER_ID, ready_at=None, last_started_at=None,
    )


class FakeRepo:
    """Mirrors ComputeRepository.get_deploys / append_deploy (newest first, last 5)."""

    def __init__(self, history: list[dict] | None = None):
        self.workspace = _workspace()
        self.history = list(history or [])

    def get_workspace(self, _id):
        return self.workspace

    def get_deploys(self, _id):
        return list(self.history)

    def append_deploy(self, _id, sha, ref, at, note=""):
        self.history = [{"sha": sha, "ref": ref, "at": at, "note": note}] + self.history[:4]
        return list(self.history)


class _Ctx:
    def __init__(self, repo: FakeRepo, exec_out: str = EXEC_OUT):
        self.repo = repo
        self.exec_mock = AsyncMock(return_value=exec_out)
        self.restart_mock = AsyncMock()

    def __enter__(self):
        self._patches = [
            patch("services.compute.runtimes.get_repository", return_value=self.repo),
            patch("core.compute.k8s_client.get_k8s_client",
                  return_value=SimpleNamespace(exec_in_workspace=self.exec_mock,
                                               restart_workspace_deployment=self.restart_mock)),
        ]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()
        return False

    def script(self) -> str:
        return self.exec_mock.call_args.args[2][-1]


def _shas(history: list[dict]) -> list[str]:
    return [h["sha"] for h in history]


@pytest.mark.asyncio
async def test_first_deploy_records_the_provisioned_commit_as_baseline():
    repo = FakeRepo()
    with _Ctx(repo):
        result = await _do_deploy(RUNTIME_ID, "main", _user())
    assert result["commit_sha"] == "def5678"
    assert _shas(result["history"]) == ["def5678", "abc1234"]
    baseline = result["history"][1]
    assert baseline["ref"] == "main" and baseline["note"] == "provision"


@pytest.mark.asyncio
async def test_script_reads_head_before_it_fetches_or_checks_out():
    with _Ctx(FakeRepo()) as ctx:
        await _do_deploy(RUNTIME_ID, "main", _user())
    script = ctx.script()
    assert script.index("PREV:") < script.index("git fetch")
    assert script.index("PREV:") < script.index("git checkout")


@pytest.mark.asyncio
async def test_no_duplicate_baseline_when_history_already_heads_at_the_running_commit():
    repo = FakeRepo([{"sha": "abc1234", "ref": "main", "at": "t0", "note": ""}])
    with _Ctx(repo):
        result = await _do_deploy(RUNTIME_ID, "main", _user())
    assert _shas(result["history"]) == ["def5678", "abc1234"]


@pytest.mark.asyncio
async def test_running_commit_unknown_to_history_is_recorded_before_the_new_deploy():
    repo = FakeRepo([{"sha": "0ld0000", "ref": "main", "at": "t0", "note": ""}])
    with _Ctx(repo):
        result = await _do_deploy(RUNTIME_ID, "main", _user())
    assert _shas(result["history"]) == ["def5678", "abc1234", "0ld0000"]
    assert result["history"][1]["note"] == "baseline"


@pytest.mark.asyncio
async def test_missing_prev_marker_still_deploys_without_a_baseline():
    repo = FakeRepo()
    with _Ctx(repo, exec_out="SHA:def5678"):
        result = await _do_deploy(RUNTIME_ID, "main", _user())
    assert _shas(result["history"]) == ["def5678"]


@pytest.mark.asyncio
async def test_redeploying_the_running_commit_adds_no_baseline():
    repo = FakeRepo()
    with _Ctx(repo, exec_out="PREV:def5678\nPREVREF:main\nSHA:def5678"):
        result = await _do_deploy(RUNTIME_ID, "main", _user())
    assert _shas(result["history"]) == ["def5678"]


@pytest.mark.asyncio
async def test_rollback_works_right_after_the_first_deploy():
    repo = FakeRepo()
    with _Ctx(repo) as ctx:
        await _do_deploy(RUNTIME_ID, "main", _user())
        ctx.exec_mock.return_value = "PREV:def5678\nPREVREF:HEAD\nSHA:abc1234"
        result = await rollback_runtime(RUNTIME_ID, {}, _user())
    assert result["commit_sha"] == "abc1234"
    assert "abc1234" in ctx.script()
    assert result["history"][0]["note"] == "rollback"


@pytest.mark.asyncio
async def test_rollback_with_a_single_entry_and_no_baseline_still_refuses():
    repo = FakeRepo([{"sha": "def5678", "ref": "main", "at": "t0", "note": ""}])
    with _Ctx(repo):
        with pytest.raises(HTTPException) as exc:
            await rollback_runtime(RUNTIME_ID, {}, _user())
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_failed_checkout_message_hides_the_bookkeeping_markers():
    out = "PREV:abc1234\nPREVREF:main\nfatal: invalid reference: nope\nCHECKOUT_FAIL"
    with _Ctx(FakeRepo(), exec_out=out):
        with pytest.raises(HTTPException) as exc:
            await _do_deploy(RUNTIME_ID, "nope", _user())
    assert exc.value.status_code == 400
    assert "PREV" not in exc.value.detail
    assert "invalid reference: nope" in exc.value.detail
