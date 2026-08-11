"""Fork capability for Runtime Images (Containers).

Route guards + payload mapping for ``POST /compute/runtimes/{id}/fork`` and
the ``KanikoBuilder.fork_runtime`` copy semantics. Handlers/builders are
exercised directly with mocks — no cluster, no DB.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import psycopg2
import pytest
from fastapi import HTTPException

from api.routes.compute_admin import fork_runtime as fork_route
from core.compute.kaniko_builder import KanikoBuilder
from models.auth import CurrentUser, PermissionMatrix
from models.compute import (
    ComputeRuntimeSourceType,
    ComputeRuntimeStatus,
    Runtime,
    RuntimeForkRequest,
    RuntimeType,
)

USER_ID = uuid4()


def _admin() -> CurrentUser:
    return CurrentUser(
        id=USER_ID, supabase_id=None, email="admin@example.com",
        display_name="Admin", role=None, groups=[], is_super_admin=True,
        effective_permissions=PermissionMatrix(), is_service_account=False,
    )


def _runtime(**overrides) -> Runtime:
    base = dict(
        id=uuid4(), slug="jupyterlab-ai", name="JupyterLab AI",
        description="AI notebook", image="reg:5000/workspace-jupyterlab-ai:v9",
        app_port=8888,
        supported_types=[RuntimeType.DEVELOPMENT, RuntimeType.APPLICATION],
        source_type=ComputeRuntimeSourceType.DOCKERFILE, source_image=None,
        status=ComputeRuntimeStatus.READY, owner_id=None,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    base.update(overrides)
    return Runtime(**base)


# --------------------------------------------------------------------------- #
# Route: POST /compute/runtimes/{id}/fork
# --------------------------------------------------------------------------- #

def _patched_route(source, builder=None):
    repo = MagicMock()
    repo.get_workspace = MagicMock()
    repo.get_runtime.return_value = source
    builder = builder or MagicMock()
    if not isinstance(builder.fork_runtime, AsyncMock):
        builder.fork_runtime = AsyncMock(
            return_value=(_runtime(slug="my-fork", name="My fork"), MagicMock()))
    return (
        patch("api.routes.compute_admin.get_repository", return_value=repo),
        patch("api.routes.compute_admin.get_kaniko_builder", return_value=builder),
        repo, builder,
    )


@pytest.mark.asyncio
async def test_fork_happy_path_copies_source_description():
    source = _runtime()
    p1, p2, _repo, builder = _patched_route(source)
    with p1, p2:
        out = await fork_route(
            source.id, RuntimeForkRequest(name="My fork", slug="my-fork"),
            _admin(), None)
    kwargs = builder.fork_runtime.call_args.kwargs
    assert builder.fork_runtime.call_args.args == (source,)
    assert kwargs["slug"] == "my-fork"
    assert kwargs["name"] == "My fork"
    assert kwargs["description"] == "AI notebook"  # inherited from source
    assert kwargs["started_by"] == USER_ID
    assert out.slug == "my-fork"


@pytest.mark.asyncio
async def test_fork_explicit_description_wins():
    source = _runtime()
    p1, p2, _repo, builder = _patched_route(source)
    with p1, p2:
        await fork_route(
            source.id,
            RuntimeForkRequest(name="F", slug="f", description="mine"),
            _admin(), None)
    assert builder.fork_runtime.call_args.kwargs["description"] == "mine"


@pytest.mark.asyncio
async def test_fork_autogenerates_slug_when_omitted():
    source = _runtime()
    p1, p2, _repo, builder = _patched_route(source)
    with p1, p2:
        await fork_route(source.id, RuntimeForkRequest(name="F"), _admin(), None)
    slug = builder.fork_runtime.call_args.kwargs["slug"]
    assert slug and slug != source.slug


@pytest.mark.asyncio
async def test_fork_404_unknown_source():
    p1, p2, _repo, _builder = _patched_route(None)
    with p1, p2:
        with pytest.raises(HTTPException) as exc:
            await fork_route(uuid4(), RuntimeForkRequest(name="F"), _admin(), None)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_fork_409_on_duplicate_slug():
    source = _runtime()
    builder = MagicMock()
    builder.fork_runtime = AsyncMock(side_effect=psycopg2.errors.UniqueViolation())
    p1, p2, _repo, _b = _patched_route(source, builder)
    with p1, p2:
        with pytest.raises(HTTPException) as exc:
            await fork_route(
                source.id, RuntimeForkRequest(name="F", slug="jupyterlab-ai"),
                _admin(), None)
    assert exc.value.status_code == 409
    assert "jupyterlab-ai" in exc.value.detail


@pytest.mark.asyncio
async def test_fork_400_when_source_unforkable():
    source = _runtime()
    builder = MagicMock()
    builder.fork_runtime = AsyncMock(
        side_effect=ValueError("Source runtime has no Dockerfile or image to fork from"))
    p1, p2, _repo, _b = _patched_route(source, builder)
    with p1, p2:
        with pytest.raises(HTTPException) as exc:
            await fork_route(source.id, RuntimeForkRequest(name="F"), _admin(), None)
    assert exc.value.status_code == 400


def test_fork_request_rejects_bad_slug():
    with pytest.raises(Exception):
        RuntimeForkRequest(name="F", slug="Not A Slug!")


# --------------------------------------------------------------------------- #
# Builder: fork_runtime copy semantics
# --------------------------------------------------------------------------- #

def _builder(repo):
    b = KanikoBuilder(
        repo, MagicMock(),
        settings=SimpleNamespace(image_registry="reg:5000",
                                 build_registry="reg:5000"),
    )
    b.build_runtime = AsyncMock(return_value=MagicMock())
    return b


@pytest.mark.asyncio
async def test_builder_fork_copies_dockerfile_port_and_types():
    source = _runtime()
    repo = MagicMock()
    repo.get_runtime_dockerfile.return_value = "FROM python:3.12-slim\nRUN true\n"
    fork = _runtime(slug="my-fork", name="My fork")
    repo.create_runtime.return_value = fork
    b = _builder(repo)

    runtime, _build = await b.fork_runtime(
        source, slug="my-fork", name="My fork", description="d",
        started_by=USER_ID)

    kwargs = repo.create_runtime.call_args.kwargs
    assert kwargs["dockerfile"] == "FROM python:3.12-slim\nRUN true\n"
    assert kwargs["app_port"] == source.app_port
    assert kwargs["supported_types"] == source.supported_types
    assert kwargs["source_type"] == ComputeRuntimeSourceType.DOCKERFILE
    assert kwargs["source_image"] is None
    assert kwargs["image"] == "reg:5000/workspace-my-fork:latest"
    assert kwargs["status"] == ComputeRuntimeStatus.BUILDING
    assert kwargs["owner_id"] == USER_ID
    # Build runs on the new runtime with a provenance note.
    b.build_runtime.assert_awaited_once()
    b_args, b_kwargs = b.build_runtime.call_args
    assert b_args[0] is fork
    assert "Forked from JupyterLab AI" in b_kwargs["note"]
    assert runtime is fork


@pytest.mark.asyncio
async def test_builder_fork_app_port_override():
    source = _runtime()
    repo = MagicMock()
    repo.get_runtime_dockerfile.return_value = "FROM x\n"
    repo.create_runtime.return_value = _runtime(slug="f")
    b = _builder(repo)
    await b.fork_runtime(source, slug="f", name="F", description=None,
                         app_port=9999, started_by=None)
    assert repo.create_runtime.call_args.kwargs["app_port"] == 9999


@pytest.mark.asyncio
async def test_builder_fork_falls_back_to_source_image_wrapper():
    source = _runtime(source_type=ComputeRuntimeSourceType.IMPORTED,
                      source_image="docker.io/library/python:3.12")
    repo = MagicMock()
    repo.get_runtime_dockerfile.return_value = None
    repo.create_runtime.return_value = _runtime(slug="f")
    b = _builder(repo)
    await b.fork_runtime(source, slug="f", name="F", description=None,
                         started_by=None)
    assert (repo.create_runtime.call_args.kwargs["dockerfile"]
            == "FROM docker.io/library/python:3.12\n")


@pytest.mark.asyncio
async def test_builder_fork_falls_back_to_built_image():
    source = _runtime(source_image=None)
    repo = MagicMock()
    repo.get_runtime_dockerfile.return_value = None
    repo.create_runtime.return_value = _runtime(slug="f")
    b = _builder(repo)
    await b.fork_runtime(source, slug="f", name="F", description=None,
                         started_by=None)
    assert (repo.create_runtime.call_args.kwargs["dockerfile"]
            == f"FROM {source.image}\n")


@pytest.mark.asyncio
async def test_builder_fork_raises_when_nothing_to_fork():
    source = _runtime(source_image=None, image="")
    repo = MagicMock()
    repo.get_runtime_dockerfile.return_value = None
    b = _builder(repo)
    with pytest.raises(ValueError):
        await b.fork_runtime(source, slug="f", name="F", description=None,
                             started_by=None)
    repo.create_runtime.assert_not_called()
