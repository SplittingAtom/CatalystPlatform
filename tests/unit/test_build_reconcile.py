"""Vanished-Job build reconciliation (live specimen: fork stuck `building`).

A Kaniko Job that finishes unobserved is TTL-cleaned; the old refresh path
then (a) recorded the build failed even when the image was pushed, and
(b) never flipped the runtime out of `building`. The registry is the ground
truth — and a background sweep resolves builds without any client polling.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from core.compute.kaniko_builder import KanikoBuilder, reconcile_unfinished_builds
from models.compute import (
    ComputeBuild,
    ComputeBuildStatus,
    ComputeRuntimeSourceType,
    ComputeRuntimeStatus,
    Runtime,
    RuntimeType,
)

NOW = datetime.now(timezone.utc)


def _runtime(**overrides) -> Runtime:
    base = dict(
        id=uuid4(), slug="fork-x", name="Fork X", description=None,
        image="git.example.com/org/workspace-fork-x:v1", app_port=8888,
        supported_types=[RuntimeType.DEVELOPMENT],
        source_type=ComputeRuntimeSourceType.DOCKERFILE, source_image=None,
        status=ComputeRuntimeStatus.BUILDING, owner_id=None,
        created_at=NOW, updated_at=NOW,
    )
    base.update(overrides)
    return Runtime(**base)


def _build(runtime_id, **overrides) -> ComputeBuild:
    base = dict(
        id=uuid4(), runtime_id=runtime_id, kaniko_job_name="build-fork-x",
        status=ComputeBuildStatus.BUILDING, logs=None, started_by=None,
        started_at=NOW, finished_at=None, version_number=1, image_tag="v1",
    )
    base.update(overrides)
    return ComputeBuild(**base)


def _builder(runtime, build, *, job_state="unknown"):
    repo = MagicMock()
    repo.get_build.return_value = build
    repo.get_runtime.return_value = runtime
    repo.update_build.side_effect = lambda bid, **kw: SimpleNamespace(id=bid, **kw)
    k8s = MagicMock()
    k8s.read_kaniko_build_status = AsyncMock(return_value=job_state)
    b = KanikoBuilder(
        repo, k8s,
        settings=SimpleNamespace(
            image_registry="git.example.com/org",
            build_registry="git.example.com/org",
            build_namespace="builds",
        ),
    )
    return b, repo


@pytest.mark.asyncio
async def test_vanished_job_with_pushed_image_recovers_to_complete():
    rt = _runtime()
    bd = _build(rt.id)
    b, repo = _builder(rt, bd)
    b._image_tag_pushed = AsyncMock(return_value=True)

    await b.refresh_build(bd.id)

    assert repo.update_build.call_args.kwargs["status"] == ComputeBuildStatus.COMPLETE
    repo.update_runtime.assert_called_once_with(
        rt.id, status=ComputeRuntimeStatus.READY)
    repo.set_active_version.assert_called_once_with(rt.id, bd.id)


@pytest.mark.asyncio
async def test_vanished_job_without_image_fails_build_AND_runtime():
    """The old path left the runtime `building` forever — both must flip."""
    rt = _runtime()
    bd = _build(rt.id)
    b, repo = _builder(rt, bd)
    b._image_tag_pushed = AsyncMock(return_value=False)

    await b.refresh_build(bd.id)

    assert repo.update_build.call_args.kwargs["status"] == ComputeBuildStatus.FAILED
    repo.update_runtime.assert_called_once_with(
        rt.id, status=ComputeRuntimeStatus.FAILED)
    repo.set_active_version.assert_not_called()


@pytest.mark.asyncio
async def test_registry_check_error_degrades_to_failed_not_crash():
    rt = _runtime()
    bd = _build(rt.id)
    b, repo = _builder(rt, bd)
    b._image_tag_pushed = AsyncMock(side_effect=RuntimeError("registry down"))

    await b.refresh_build(bd.id)

    assert repo.update_build.call_args.kwargs["status"] == ComputeBuildStatus.FAILED
    repo.update_runtime.assert_called_once_with(
        rt.id, status=ComputeRuntimeStatus.FAILED)


@pytest.mark.asyncio
async def test_terminal_builds_short_circuit():
    rt = _runtime()
    bd = _build(rt.id, status=ComputeBuildStatus.COMPLETE)
    b, repo = _builder(rt, bd)

    out = await b.refresh_build(bd.id)

    assert out is bd
    repo.update_build.assert_not_called()


@pytest.mark.asyncio
async def test_sweep_refreshes_every_inflight_build():
    rt = _runtime()
    builds = [_build(rt.id), _build(rt.id), _build(rt.id)]
    repo = MagicMock()
    repo.list_unfinished_builds.return_value = builds
    b = KanikoBuilder(repo, MagicMock(), settings=SimpleNamespace())
    b.refresh_build = AsyncMock()

    n = await reconcile_unfinished_builds(b)

    assert n == 3
    assert b.refresh_build.await_count == 3


@pytest.mark.asyncio
async def test_sweep_survives_individual_refresh_failure():
    rt = _runtime()
    builds = [_build(rt.id), _build(rt.id)]
    repo = MagicMock()
    repo.list_unfinished_builds.return_value = builds
    b = KanikoBuilder(repo, MagicMock(), settings=SimpleNamespace())
    b.refresh_build = AsyncMock(side_effect=[RuntimeError("boom"), None])

    n = await reconcile_unfinished_builds(b)

    assert n == 2
    assert b.refresh_build.await_count == 2


@pytest.mark.asyncio
async def test_image_tag_pushed_hits_manifest_url_with_secret_auth(monkeypatch):
    rt = _runtime()
    bd = _build(rt.id)
    k8s = MagicMock()
    k8s.read_secret_data = AsyncMock(return_value={
        "config.json": '{"auths": {"git.example.com": {"auth": "dXNlcjpwdw=="}}}'
    })
    b = KanikoBuilder(
        MagicMock(), k8s,
        settings=SimpleNamespace(
            build_registry="git.example.com/org", build_namespace="builds"),
    )

    seen = {}

    class _FakeClient:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def head(self, url, headers=None):
            seen["url"] = url
            seen["headers"] = headers
            return SimpleNamespace(status_code=200)

    import core.compute.kaniko_builder as kb
    monkeypatch.setattr(kb.httpx, "AsyncClient", _FakeClient)

    assert await b._image_tag_pushed(rt, bd) is True
    assert seen["url"] == "https://git.example.com/v2/org/workspace-fork-x/manifests/v1"
    assert seen["headers"]["Authorization"] == "Basic dXNlcjpwdw=="
    assert "manifest" in seen["headers"]["Accept"]


@pytest.mark.asyncio
async def test_image_tag_pushed_404_means_not_pushed(monkeypatch):
    rt = _runtime()
    bd = _build(rt.id)
    k8s = MagicMock()
    k8s.read_secret_data = AsyncMock(return_value={})
    b = KanikoBuilder(
        MagicMock(), k8s,
        settings=SimpleNamespace(
            build_registry="git.example.com/org", build_namespace="builds"),
    )

    class _FakeClient:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def head(self, url, headers=None):
            return SimpleNamespace(status_code=404)

    import core.compute.kaniko_builder as kb
    monkeypatch.setattr(kb.httpx, "AsyncClient", _FakeClient)

    assert await b._image_tag_pushed(rt, bd) is False
