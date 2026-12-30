"""Portal Commit on a Runtime must push with a per-commit, write-scoped token
and keep runtime artifacts out of the commit (WS c234101b).

Runtimes provisioned through the Foundry MCP carry a read-only clone token in
.git/config, so `git push origin` answered 403; and `git add -A` swept the
python-app venv (.foundry-venv, 1,183 files) into the checkpoint.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID

import pytest
from fastapi import HTTPException

from models.auth import CurrentUser, PermissionMatrix
from services.compute.push_token import PushCredential
from services.compute.runtimes import _commit_runtime

OWNER_ID = UUID("11111111-1111-1111-1111-111111111111")
RUNTIME_ID = "22222222-2222-2222-2222-222222222222"
CRED = PushCredential(username="chris", token="deadbeefcafe", token_id=42)
COMMITTED = "LOCAL:abc1234\nCOMMITTED:abc1234"


def _user() -> CurrentUser:
    return CurrentUser(
        id=OWNER_ID, supabase_id=None, email="chris@example.com", display_name="Chris",
        role=None, groups=[], is_super_admin=False,
        effective_permissions=PermissionMatrix(), is_service_account=False,
    )


class FakeRepo:
    def get_workspace(self, _id):
        return SimpleNamespace(id=UUID(RUNTIME_ID), slug="ws-abc", namespace="catalyst-ws-abc",
                               owner_id=OWNER_ID, type="development", status="ready")


class _Ctx:
    def __init__(self, exec_out: str = COMMITTED, cred: PushCredential | None = CRED):
        self.exec_mock = AsyncMock(return_value=exec_out)
        self.mint = AsyncMock(return_value=cred)
        self.revoke = AsyncMock(return_value=True)

    def __enter__(self):
        self._patches = [
            patch("services.compute.runtimes.get_repository", return_value=FakeRepo()),
            patch("core.compute.k8s_client.get_k8s_client",
                  return_value=SimpleNamespace(exec_in_workspace=self.exec_mock)),
            patch("services.compute.push_token.mint_push_token", self.mint),
            patch("services.compute.push_token.revoke_push_token", self.revoke),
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


@pytest.mark.asyncio
async def test_commit_pushes_with_a_fresh_write_token_not_the_stored_remote_credential():
    with _Ctx() as ctx:
        result = await _commit_runtime(RUNTIME_ID, {"message": "hello"}, _user())
    assert result == {"committed": True, "commit_sha": "abc1234"}
    script = ctx.script()
    assert "oauth2:$PUSH_TOKEN@" in script, "push URL carries the minted token"
    assert "PUSH_TOKEN='deadbeefcafe'" in script or 'PUSH_TOKEN=deadbeefcafe' in script
    assert "git push -q origin" not in script, "must not push with the stored (read-only) credential"
    assert "set-url" not in script, "the token must not be persisted into .git/config"
    ctx.revoke.assert_awaited_once_with(CRED)


@pytest.mark.asyncio
async def test_runtime_artifacts_are_excluded_before_staging():
    with _Ctx() as ctx:
        await _commit_runtime(RUNTIME_ID, {}, _user())
    script = ctx.script()
    for entry in (".foundry-venv/", ".packages/", ".gitconfig", "node_modules/"):
        assert entry in script
    assert script.index(".git/info/exclude") < script.index("git add -A")


@pytest.mark.asyncio
async def test_without_a_mintable_token_the_old_origin_push_is_used():
    with _Ctx(cred=None) as ctx:
        result = await _commit_runtime(RUNTIME_ID, {}, _user())
    assert result["committed"] is True
    assert "git push -q origin" in ctx.script()
    assert "PUSH_TOKEN" not in ctx.script()
    ctx.revoke.assert_not_awaited()


@pytest.mark.asyncio
async def test_push_refused_by_the_git_host_is_a_readable_403_and_the_token_is_still_revoked():
    out = "LOCAL:abc1234\nPUSH_FAIL:remote: Forbidden\nfatal: unable to access 'https://***@git/x.git/': The requested URL returned error: 403"
    with _Ctx(exec_out=out) as ctx:
        with pytest.raises(HTTPException) as exc:
            await _commit_runtime(RUNTIME_ID, {}, _user())
    assert exc.value.status_code == 403
    assert "abc1234" in exc.value.detail and "write" in exc.value.detail.lower()
    assert "deadbeef" not in exc.value.detail
    ctx.revoke.assert_awaited_once()


@pytest.mark.asyncio
async def test_other_push_failures_are_502_with_the_git_message():
    with _Ctx(exec_out="LOCAL:abc1234\nPUSH_FAIL:fatal: could not resolve host"):
        with pytest.raises(HTTPException) as exc:
            await _commit_runtime(RUNTIME_ID, {}, _user())
    assert exc.value.status_code == 502
    assert "could not resolve host" in exc.value.detail


@pytest.mark.asyncio
async def test_detached_working_copy_is_refused_with_guidance():
    with _Ctx(exec_out="DETACHED"):
        with pytest.raises(HTTPException) as exc:
            await _commit_runtime(RUNTIME_ID, {}, _user())
    assert exc.value.status_code == 409
    assert "branch" in exc.value.detail


@pytest.mark.asyncio
async def test_nothing_to_commit_is_reported_and_the_token_revoked():
    with _Ctx(exec_out="NOTHING_TO_COMMIT") as ctx:
        result = await _commit_runtime(RUNTIME_ID, {}, _user())
    assert result == {"committed": False, "detail": "nothing to commit"}
    ctx.revoke.assert_awaited_once()


@pytest.mark.asyncio
async def test_not_the_owner_is_403_before_anything_runs():
    other = CurrentUser(id=UUID("33333333-3333-3333-3333-333333333333"), supabase_id=None,
                        email="eve@example.com", display_name="Eve", role=None, groups=[],
                        is_super_admin=False, effective_permissions=PermissionMatrix(),
                        is_service_account=False)
    with _Ctx() as ctx:
        with pytest.raises(HTTPException) as exc:
            await _commit_runtime(RUNTIME_ID, {}, other)
    assert exc.value.status_code == 403
    ctx.exec_mock.assert_not_awaited()
    ctx.mint.assert_not_awaited()


@pytest.mark.asyncio
async def test_successful_push_moves_the_remote_tracking_ref():
    with _Ctx() as ctx:
        await _commit_runtime(RUNTIME_ID, {}, _user())
    script = ctx.script()
    assert 'git update-ref "refs/remotes/origin/$BRANCH" HEAD' in script
    assert script.index("git push") < script.index("git update-ref") < script.index("COMMITTED:")
