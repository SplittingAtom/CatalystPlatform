"""Route guards + response shape for the SSH surface.

``GET /runtimes/{id}/ssh`` (connection info) and the ``/me/ssh-keys`` CRUD.
Handlers are called directly with patched repositories — same approach as
the other route-guard tests; no cluster, no DB.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from core.compute.repository import DuplicateSshKeyError
from models.auth import CurrentUser, PermissionMatrix
from models.compute import WorkspaceStatus
from services.compute.runtimes import runtime_ssh_info
from services.compute.ssh_keys import SshKeyIn, add_key, delete_key, list_keys

ED25519 = ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAINYt4F0YjdXx74tch4gp9wTmQC1bYo"
           "rsTT63Wtz7gPYg fixture@ed25519")
ED25519_FP = "SHA256:I3W8+b216SjUbEa+CSGnAoiUOL8wF7qkoW3pPkoa/zA"

USER_ID = UUID("11111111-1111-1111-1111-111111111111")


def _user(*, user_id=USER_ID, is_super_admin=False) -> CurrentUser:
    return CurrentUser(
        id=user_id, supabase_id=None, email="test@example.com",
        display_name="Test", role=None, groups=[],
        is_super_admin=is_super_admin,
        effective_permissions=PermissionMatrix(), is_service_account=False,
    )


def _workspace(**overrides):
    base = dict(
        id=uuid4(), slug="abc123def0", namespace="catalyst-ws-abc123def0",
        type="development", owner_id=USER_ID, status=WorkspaceStatus.READY,
        ssh_nodeport=31234, runtime_slug="jupyterlab",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _patched_repo(ws, keys=None):
    repo = MagicMock()
    repo.get_workspace.return_value = ws
    repo.list_ssh_keys.return_value = keys if keys is not None else []
    return patch("services.compute.runtimes.get_repository", return_value=repo)


# --------------------------------------------------------------------------- #
# GET /runtimes/{id}/ssh
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_ssh_info_happy_path():
    ws = _workspace()
    with _patched_repo(ws, keys=[{"id": uuid4()}]):
        out = await runtime_ssh_info(ws.id, _user(), None)
    assert out["port"] == 31234
    assert out["user"] == "workspace"
    assert out["host"]  # from settings, never empty
    assert out["ssh_command"] == f"ssh -p 31234 workspace@{out['host']}"
    assert f"Host foundry-{ws.slug}" in out["ssh_config"]
    assert "StrictHostKeyChecking accept-new" in out["ssh_config"]
    assert out["has_keys"] is True
    assert out["keys_injected_for_owner"] is True


@pytest.mark.asyncio
async def test_ssh_info_n8n_uses_node_user():
    ws = _workspace(runtime_slug="n8n")
    with _patched_repo(ws):
        out = await runtime_ssh_info(ws.id, _user(), None)
    assert out["user"] == "node"


@pytest.mark.asyncio
async def test_ssh_info_404_unknown_runtime():
    repo = MagicMock()
    repo.get_workspace.return_value = None
    with patch("services.compute.runtimes.get_repository", return_value=repo):
        with pytest.raises(HTTPException) as exc:
            await runtime_ssh_info(uuid4(), _user(), None)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("wtype", ["application", "agent", "model"])
async def test_ssh_info_409_non_development(wtype):
    ws = _workspace(type=wtype)
    with _patched_repo(ws):
        with pytest.raises(HTTPException) as exc:
            await runtime_ssh_info(ws.id, _user(), None)
    assert exc.value.status_code == 409
    assert "development" in exc.value.detail


@pytest.mark.asyncio
async def test_ssh_info_409_when_not_ready_or_portless():
    for ws in (_workspace(status=WorkspaceStatus.STOPPED),
               _workspace(ssh_nodeport=None)):
        with _patched_repo(ws):
            with pytest.raises(HTTPException) as exc:
                await runtime_ssh_info(ws.id, _user(), None)
        assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_ssh_info_reader_is_refused():
    """EDITOR is the gate — a READER grant must not see the endpoint."""
    from models.compute import WorkspaceAccessLevel

    ws = _workspace(owner_id=uuid4())  # not the caller's
    repo = MagicMock()
    repo.get_workspace.return_value = ws
    repo.resolve_effective_access.return_value = WorkspaceAccessLevel.READER
    with patch("services.compute.runtimes.get_repository", return_value=repo), \
         patch("api.routes.workspaces.get_repository", return_value=repo):
        with pytest.raises(HTTPException) as exc:
            await runtime_ssh_info(ws.id, _user(), None)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_ssh_info_shared_editor_sees_owner_flag_false():
    from models.compute import WorkspaceAccessLevel

    ws = _workspace(owner_id=uuid4())
    repo = MagicMock()
    repo.get_workspace.return_value = ws
    repo.resolve_effective_access.return_value = WorkspaceAccessLevel.EDITOR
    repo.list_ssh_keys.return_value = []
    with patch("services.compute.runtimes.get_repository", return_value=repo), \
         patch("api.routes.workspaces.get_repository", return_value=repo):
        out = await runtime_ssh_info(ws.id, _user(), None)
    assert out["keys_injected_for_owner"] is False
    assert out["has_keys"] is False


# --------------------------------------------------------------------------- #
# /me/ssh-keys CRUD
# --------------------------------------------------------------------------- #

def _row(**overrides):
    from datetime import datetime, timezone
    base = dict(id=uuid4(), name="laptop", public_key=ED25519,
                fingerprint=ED25519_FP,
                created_at=datetime.now(timezone.utc))
    base.update(overrides)
    return base


@pytest.mark.asyncio
async def test_add_key_validates_and_fingerprints_server_side():
    repo = MagicMock()
    repo.create_ssh_key.return_value = _row()
    with patch("services.compute.ssh_keys.get_repository", return_value=repo), \
         patch("services.compute.ssh_keys._fire_user_resync") as resync:
        out = await add_key(SshKeyIn(name=" laptop ", public_key=ED25519),
                            _user(), None)
    kwargs = repo.create_ssh_key.call_args.kwargs
    assert kwargs["name"] == "laptop"
    assert kwargs["fingerprint"] == ED25519_FP
    assert kwargs["public_key"] == ED25519
    assert out["fingerprint"] == ED25519_FP
    resync.assert_called_once_with(USER_ID)


@pytest.mark.asyncio
async def test_add_key_422_on_invalid_key():
    repo = MagicMock()
    with patch("services.compute.ssh_keys.get_repository", return_value=repo):
        with pytest.raises(HTTPException) as exc:
            await add_key(SshKeyIn(name="x", public_key="garbage"), _user(), None)
    assert exc.value.status_code == 422
    repo.create_ssh_key.assert_not_called()


@pytest.mark.asyncio
async def test_add_key_409_on_duplicate():
    repo = MagicMock()
    repo.create_ssh_key.side_effect = DuplicateSshKeyError("dup")
    with patch("services.compute.ssh_keys.get_repository", return_value=repo), \
         patch("services.compute.ssh_keys._fire_user_resync") as resync:
        with pytest.raises(HTTPException) as exc:
            await add_key(SshKeyIn(name="x", public_key=ED25519), _user(), None)
    assert exc.value.status_code == 409
    resync.assert_not_called()


@pytest.mark.asyncio
async def test_delete_key_404_when_not_owned():
    repo = MagicMock()
    repo.delete_ssh_key.return_value = False  # repo scopes WHERE user_id
    with patch("services.compute.ssh_keys.get_repository", return_value=repo), \
         patch("services.compute.ssh_keys._fire_user_resync") as resync:
        with pytest.raises(HTTPException) as exc:
            await delete_key(uuid4(), _user(), None)
    assert exc.value.status_code == 404
    resync.assert_not_called()


@pytest.mark.asyncio
async def test_delete_key_fires_resync():
    repo = MagicMock()
    repo.delete_ssh_key.return_value = True
    key_id = uuid4()
    with patch("services.compute.ssh_keys.get_repository", return_value=repo), \
         patch("services.compute.ssh_keys._fire_user_resync") as resync:
        await delete_key(key_id, _user(), None)
    repo.delete_ssh_key.assert_called_once_with(key_id, USER_ID)
    resync.assert_called_once_with(USER_ID)


@pytest.mark.asyncio
async def test_list_keys_scoped_to_caller():
    repo = MagicMock()
    repo.list_ssh_keys.return_value = [_row()]
    with patch("services.compute.ssh_keys.get_repository", return_value=repo):
        out = await list_keys(_user(), None)
    repo.list_ssh_keys.assert_called_once_with(USER_ID)
    assert out[0]["name"] == "laptop"
    assert isinstance(out[0]["id"], str)
