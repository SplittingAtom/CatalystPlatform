"""Foundry Containers T2 (WS fdfa6cec): Dockerfile persist + backfill.

Covers spec bff58c60 ac-6/ac-7: imported runtimes persist their FROM-line
Dockerfile, builtins are seeded from docker/compute-runtimes/<slug>/Dockerfile,
and the seed is idempotent (never overwrites a non-NULL dockerfile).
"""

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from core.compute.dockerfile_seed import (
    DEFAULT_RUNTIMES_DIR,
    SLUG_TO_DIR,
    seed_builtin_dockerfiles,
)
from core.compute.kaniko_builder import KanikoBuilder
from models.compute import (
    ComputeRuntimeSourceType,
    ComputeRuntimeStatus,
    Runtime,
    RuntimeType,
)

NOW = datetime.now(timezone.utc)


def _runtime(slug, source_type, *, has_dockerfile=False, source_image=None):
    return Runtime(
        id=uuid4(),
        slug=slug,
        name=slug,
        description=None,
        image=f"registry/workspace-{slug}:latest",
        app_port=8888,
        supported_types=[RuntimeType.DEVELOPMENT],
        source_type=source_type,
        source_image=source_image,
        has_dockerfile=has_dockerfile,
        status=ComputeRuntimeStatus.READY,
        owner_id=None,
        created_at=NOW,
        updated_at=NOW,
    )


class _FakeRepo:
    def __init__(self, runtimes):
        self.runtimes = runtimes
        self.updates: dict[str, str] = {}  # slug -> dockerfile

    def list_runtimes(self):
        return self.runtimes

    def update_runtime_dockerfile(self, runtime_id, dockerfile):
        slug = next(r.slug for r in self.runtimes if r.id == runtime_id)
        self.updates[slug] = dockerfile
        return None


@pytest.fixture
def runtimes_dir(tmp_path: Path) -> Path:
    for name, content in {
        "jupyterlab": "FROM python:3.12-slim\nRUN pip install jupyterlab\n",
        "opencode": "FROM node:22\nRUN npm i -g opencode\n",
    }.items():
        d = tmp_path / name
        d.mkdir()
        (d / "Dockerfile").write_text(content)
    return tmp_path


def test_seeds_builtin_from_matching_dir(runtimes_dir):
    repo = _FakeRepo([_runtime("jupyterlab", ComputeRuntimeSourceType.BUILTIN)])
    counts = seed_builtin_dockerfiles(repo, runtimes_dir)
    assert counts["seeded"] == 1
    assert "jupyterlab" in repo.updates["jupyterlab"]


def test_opencode_slugs_map_to_shared_dir(runtimes_dir):
    repo = _FakeRepo([
        _runtime("opencode-agent", ComputeRuntimeSourceType.BUILTIN),
        _runtime("opencode-web", ComputeRuntimeSourceType.BUILTIN),
    ])
    counts = seed_builtin_dockerfiles(repo, runtimes_dir)
    assert counts["seeded"] == 2
    assert repo.updates["opencode-agent"].startswith("FROM node:22")
    assert repo.updates["opencode-web"].startswith("FROM node:22")


def test_existing_dockerfile_never_overwritten(runtimes_dir):
    repo = _FakeRepo([
        _runtime("jupyterlab", ComputeRuntimeSourceType.BUILTIN, has_dockerfile=True),
    ])
    counts = seed_builtin_dockerfiles(repo, runtimes_dir)
    assert counts["seeded"] == 0
    assert counts["skipped"] == 1
    assert repo.updates == {}


def test_missing_source_file_is_nonfatal(runtimes_dir):
    repo = _FakeRepo([_runtime("langflow", ComputeRuntimeSourceType.BUILTIN)])
    counts = seed_builtin_dockerfiles(repo, runtimes_dir)
    assert counts["seeded"] == 0
    assert counts["missing"] == 1
    assert repo.updates == {}


def test_imported_backfilled_from_source_image(runtimes_dir):
    repo = _FakeRepo([
        _runtime("myimport", ComputeRuntimeSourceType.IMPORTED,
                 source_image="ghcr.io/acme/tool:1.2"),
        _runtime("done-import", ComputeRuntimeSourceType.IMPORTED,
                 has_dockerfile=True, source_image="ghcr.io/acme/tool:0.9"),
    ])
    counts = seed_builtin_dockerfiles(repo, runtimes_dir)
    assert counts["imported_backfilled"] == 1
    assert repo.updates["myimport"] == "FROM ghcr.io/acme/tool:1.2\n"
    assert "done-import" not in repo.updates


def test_all_live_builtin_slugs_have_shipped_dockerfiles():
    """Every builtin slug seeded in the DB must resolve to a real file in
    docker/compute-runtimes/ (via SLUG_TO_DIR for the opencode family)."""
    live_slugs = [
        "claude-code", "code-server", "foundry-agent", "jupyterlab",
        "langflow", "marimo", "n8n",
        "opencode-agent", "opencode-tui", "opencode-web",
    ]
    for slug in live_slugs:
        d = SLUG_TO_DIR.get(slug, slug)
        assert (DEFAULT_RUNTIMES_DIR / d / "Dockerfile").is_file(), (
            f"builtin '{slug}' has no shipped Dockerfile at "
            f"docker/compute-runtimes/{d}/Dockerfile"
        )


# ===========================================================================
# Imported runtimes persist their Dockerfile at creation
# ===========================================================================


class _RecordingRepo:
    def __init__(self):
        self.create_kwargs = None

    def create_runtime(self, **kwargs):
        self.create_kwargs = kwargs
        return _runtime(kwargs["slug"], kwargs["source_type"],
                        source_image=kwargs.get("source_image"))


async def test_build_imported_runtime_persists_from_line(monkeypatch):
    repo = _RecordingRepo()
    builder = KanikoBuilder.__new__(KanikoBuilder)  # skip __init__ deps
    builder._repo = repo
    builder._settings = type("S", (), {"image_registry": "reg.example/cat"})()

    async def _fake_build(runtime, dockerfile, **kwargs):
        return None

    monkeypatch.setattr(builder, "build_runtime", _fake_build)
    await builder.build_imported_runtime(
        slug="mytool",
        name="My Tool",
        description=None,
        source_image="ghcr.io/acme/tool:1.2",
        app_port=8080,
        started_by=None,
    )
    assert repo.create_kwargs["dockerfile"] == "FROM ghcr.io/acme/tool:1.2\n"
