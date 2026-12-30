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
        "mlserver": "FROM python:3.11-slim\nRUN pip install mlserver\n",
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


def test_slug_maps_to_differently_named_dir(runtimes_dir):
    repo = _FakeRepo([_runtime("catalyst-mlserver", ComputeRuntimeSourceType.BUILTIN)])
    counts = seed_builtin_dockerfiles(repo, runtimes_dir)
    assert counts["seeded"] == 1
    assert repo.updates["catalyst-mlserver"].startswith("FROM python:3.11-slim")


def test_retired_builtin_rows_are_skipped_quietly(runtimes_dir):
    """A database from before CAT-403 may still hold these rows; they ship no
    Dockerfile and must not be reported as missing."""
    repo = _FakeRepo([
        _runtime("n8n", ComputeRuntimeSourceType.BUILTIN),
        _runtime("opencode-web", ComputeRuntimeSourceType.BUILTIN),
    ])
    counts = seed_builtin_dockerfiles(repo, runtimes_dir)
    assert counts == {"seeded": 0, "skipped": 2, "missing": 0, "imported_backfilled": 0}
    assert repo.updates == {}


def test_existing_dockerfile_never_overwritten(runtimes_dir):
    repo = _FakeRepo([
        _runtime("jupyterlab", ComputeRuntimeSourceType.BUILTIN, has_dockerfile=True),
    ])
    counts = seed_builtin_dockerfiles(repo, runtimes_dir)
    assert counts["seeded"] == 0
    assert counts["skipped"] == 1
    assert repo.updates == {}


def test_missing_source_file_is_nonfatal(runtimes_dir):
    repo = _FakeRepo([_runtime("no-such-image", ComputeRuntimeSourceType.BUILTIN)])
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
    docker/compute-runtimes/ (via SLUG_TO_DIR where the names differ)."""
    live_slugs = [
        "code-server", "foundry-agent", "jupyterlab", "marimo",
        "python-app", "node-app", "catalyst-mlserver",
        "catalyst-agent-pi",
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


# --------------------------------------------------------------------------- #
# inline_copy_instructions — kaniko has no build context, so seeded
# Dockerfiles must not contain context COPY lines.
# --------------------------------------------------------------------------- #

import base64

from core.compute.dockerfile_seed import inline_copy_instructions


def test_inline_rewrites_context_copy(tmp_path: Path):
    (tmp_path / "entrypoint.sh").write_text("#!/bin/sh\nexec my-app\n")
    df = "FROM python:3.12-slim\nCOPY entrypoint.sh /entrypoint.sh\nRUN chmod +x /entrypoint.sh\n"
    out = inline_copy_instructions(df, tmp_path)
    assert "COPY entrypoint.sh" not in [
        line for line in out.splitlines() if not line.startswith("#")
    ]
    assert "base64 -d > /entrypoint.sh" in out
    # The inlined payload round-trips to the original file content.
    b64 = out.split("RUN printf '%s' '")[1].split("'")[0]
    assert base64.b64decode(b64).decode() == "#!/bin/sh\nexec my-app\n"
    # Surrounding lines untouched.
    assert out.startswith("FROM python:3.12-slim\n")
    assert "RUN chmod +x /entrypoint.sh" in out


def test_inline_leaves_stage_copies_alone(tmp_path: Path):
    df = ("FROM alpine AS tools\nRUN apk add su-exec\n"
          "FROM node:20\nCOPY --from=tools /sbin/su-exec /usr/local/bin/su-exec\n")
    assert inline_copy_instructions(df, tmp_path) == df


def test_inline_leaves_missing_source_alone(tmp_path: Path):
    df = "FROM x\nCOPY nope.txt /nope.txt\n"
    assert inline_copy_instructions(df, tmp_path) == df


def test_seed_inlines_copies(tmp_path: Path):
    d = tmp_path / "code-server"
    d.mkdir()
    (d / "entrypoint.sh").write_text("#!/bin/bash\n/usr/sbin/sshd\n")
    (d / "Dockerfile").write_text(
        "FROM python:3.12-slim\nCOPY entrypoint.sh /entrypoint.sh\nCMD [\"/entrypoint.sh\"]\n")
    repo = _FakeRepo([_runtime("code-server", ComputeRuntimeSourceType.BUILTIN)])
    seed_builtin_dockerfiles(repo, runtimes_dir=tmp_path)
    seeded = repo.updates["code-server"]
    assert "base64 -d > /entrypoint.sh" in seeded
    assert not any(line.startswith("COPY ") for line in seeded.splitlines())


def test_inline_run_gzips_large_compressible_files_and_round_trips(tmp_path):
    """Large text payloads are gzip+base64 inlined; the RUN line reproduces the bytes."""
    import gzip as _gz
    import re as _re
    import subprocess as _sp
    from core.compute.dockerfile_seed import _inline_run
    payload = ("# comment line\n" * 400).encode()
    run = _inline_run(payload, "/opt/x.py")
    assert "| gzip -dc > /opt/x.py" in run
    b64 = _re.search(r"printf '%s' '([A-Za-z0-9+/=]+)'", run).group(1)
    assert _gz.decompress(base64.b64decode(b64)) == payload
    small = _inline_run(b"#!/bin/sh\necho hi\n", "/e.sh")
    assert small == "RUN printf '%s' 'IyEvYmluL3NoCmVjaG8gaGkK' | base64 -d > /e.sh"
