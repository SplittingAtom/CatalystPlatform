"""Workspace SSH access — provisioner + k8s client behavior.

Covers the exec-based authorized_keys sync (payload shape, type gating,
empty-list revocation), the stable-NodePort pass-through on resume, and the
dev-only SSH Service gate.
"""

import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from core.compute.config import get_compute_settings
from core.compute.provisioner import _SSH_KEY_SYNC_SCRIPT, WorkspaceProvisioner
from models.compute import WorkspaceStatus

ED25519 = ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAINYt4F0YjdXx74tch4gp9wTmQC1bYo"
           "rsTT63Wtz7gPYg fixture@ed25519")


def _workspace(**overrides):
    base = dict(
        id=uuid4(), slug="abc123def0", namespace="catalyst-ws-abc123def0",
        type="development", owner_id=uuid4(), status=WorkspaceStatus.READY,
        ssh_nodeport=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _provisioner(keys=(ED25519,)):
    repo = MagicMock()
    repo.list_ssh_public_keys.return_value = list(keys)
    k8s = MagicMock()
    k8s.exec_in_workspace = AsyncMock(return_value="ok\n")
    p = WorkspaceProvisioner(repository=repo, k8s=k8s,
                             settings=get_compute_settings())
    return p, repo, k8s


# --------------------------------------------------------------------------- #
# sync_ssh_authorized_keys
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_sync_execs_script_with_base64_payload():
    p, repo, k8s = _provisioner()
    ws = _workspace()
    await p.sync_ssh_authorized_keys(ws)

    repo.list_ssh_public_keys.assert_called_once_with(ws.owner_id)
    (namespace, slug, command), _ = k8s.exec_in_workspace.call_args
    assert namespace == ws.namespace and slug == ws.slug
    # sh -c '<script>' <argv0> <payload>: payload rides in $1, never quoted
    # into the script text.
    assert command[:2] == ["sh", "-c"]
    assert command[2] == _SSH_KEY_SYNC_SCRIPT
    decoded = base64.b64decode(command[4]).decode()
    assert decoded == ED25519 + "\n"


@pytest.mark.asyncio
async def test_sync_skips_non_development_types():
    for wtype in ("application", "agent", "model"):
        p, repo, k8s = _provisioner()
        await p.sync_ssh_authorized_keys(_workspace(type=wtype))
        k8s.exec_in_workspace.assert_not_awaited()


@pytest.mark.asyncio
async def test_sync_empty_keys_writes_empty_file():
    """No keys -> empty authorized_keys, i.e. revocation, not a no-op."""
    p, _, k8s = _provisioner(keys=())
    await p.sync_ssh_authorized_keys(_workspace())
    (_, _, command), _ = k8s.exec_in_workspace.call_args
    assert base64.b64decode(command[4]) == b""


@pytest.mark.asyncio
async def test_sync_raises_when_script_fails():
    p, _, k8s = _provisioner()
    k8s.exec_in_workspace = AsyncMock(return_value="no uid-1000 user")
    with pytest.raises(RuntimeError, match="ssh key sync script failed"):
        await p.sync_ssh_authorized_keys(_workspace())


# --------------------------------------------------------------------------- #
# sync_ssh_keys_for_user
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_user_resync_targets_owned_ready_dev_runtimes_only():
    p, repo, k8s = _provisioner()
    user_id = uuid4()
    mine = _workspace(owner_id=user_id)
    repo.list_workspaces_for_user.return_value = [
        mine,
        _workspace(owner_id=user_id, status=WorkspaceStatus.STOPPED),
        _workspace(owner_id=user_id, type="application"),
        _workspace(),  # someone else's (visible via group grant)
    ]
    synced = await p.sync_ssh_keys_for_user(user_id)
    assert synced == 1
    (namespace, slug, _), _ = k8s.exec_in_workspace.call_args
    assert (namespace, slug) == (mine.namespace, mine.slug)


@pytest.mark.asyncio
async def test_user_resync_survives_per_workspace_failures():
    p, repo, k8s = _provisioner()
    user_id = uuid4()
    repo.list_workspaces_for_user.return_value = [
        _workspace(owner_id=user_id), _workspace(owner_id=user_id),
    ]
    k8s.exec_in_workspace = AsyncMock(side_effect=[RuntimeError("pod gone"), "ok"])
    assert await p.sync_ssh_keys_for_user(user_id) == 1


# --------------------------------------------------------------------------- #
# The sync script itself
# --------------------------------------------------------------------------- #

def test_sync_script_is_posix_and_fixes_strictmodes_hazards():
    # Must run on busybox ash (Alpine-based images): no bashisms.
    assert "[[" not in _SSH_KEY_SYNC_SCRIPT
    assert "$(" in _SSH_KEY_SYNC_SCRIPT  # command substitution is POSIX
    # StrictModes fix: home must lose group-write (fsGroup side effect).
    assert "chmod g-w,o-w" in _SSH_KEY_SYNC_SCRIPT
    # PAM-less images: '!'-locked account must be normalized to '*'.
    assert "/etc/shadow" in _SSH_KEY_SYNC_SCRIPT
    assert "chmod 600" in _SSH_KEY_SYNC_SCRIPT
    assert "chmod 700" in _SSH_KEY_SYNC_SCRIPT


# --------------------------------------------------------------------------- #
# Stable NodePort + dev-only Service (k8s client contract)
# --------------------------------------------------------------------------- #

def test_create_workspace_workload_accepts_ssh_kwargs():
    """The provisioner call sites rely on these kwargs existing."""
    import inspect

    from core.compute.k8s_client import K8sClient

    params = inspect.signature(K8sClient.create_workspace_workload).parameters
    assert params["create_ssh_service"].default is True
    assert params["ssh_nodeport"].default is None
