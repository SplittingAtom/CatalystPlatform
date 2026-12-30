"""CAT-403: Langflow, n8n, opencode and the Claude Code workspace are gone.
CAT-388 added the foundry-agent reference image to the same rule.

ac-1 — none of the four is seeded on a fresh install, and a request to create
or start a Runtime on one is refused with a clear message, even where an older
database still holds the catalog row marked ``ready``.
ac-2 (static part) — every Container that stays is still seeded and still has
its image directory.
"""

import re
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from core.compute.config import get_compute_settings
from core.compute.dockerfile_seed import DEFAULT_RUNTIMES_DIR, SLUG_TO_DIR
from core.compute.provisioner import WorkspaceProvisioner
from core.compute.retired import RETIRED_CONTAINERS, is_retired_container
from models.compute import (
    ComputeRuntimeSourceType,
    ComputeRuntimeStatus,
    Runtime,
    RuntimeType,
    WorkspaceStatus,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
INIT_DIR = REPO_ROOT / "docker" / "supabase" / "init"
MIGRATIONS_DIR = REPO_ROOT / "docker" / "supabase" / "migrations"
RETIRE_MIGRATIONS = [MIGRATIONS_DIR / "retire_agent_containers.sql",
                     MIGRATIONS_DIR / "retire_foundry_agent_container.sql"]  # CAT-388

RETIRED_SLUGS = sorted(RETIRED_CONTAINERS)
RETIRED_IMAGE_DIRS = ["langflow", "n8n", "opencode", "claude-code", "foundry-agent"]
KEPT_SLUGS = [
    "jupyterlab", "code-server", "marimo",
    "python-app", "node-app", "automl-studio", "catalyst-mlserver",
]

_INSERT_RE = re.compile(
    r"INSERT\s+INTO\s+(?:compute\.)?compute_runtimes\b.*?;", re.IGNORECASE | re.DOTALL)
_COMMENT_RE = re.compile(r"--[^\n]*")


def _seeded_slugs(sql: str) -> set[str]:
    """Slugs inserted into compute_runtimes: the first literal of each tuple."""
    slugs: set[str] = set()
    for stmt in _INSERT_RE.findall(_COMMENT_RE.sub("", sql)):
        slugs.update(re.findall(r"\(\s*'([a-z][a-z0-9-]*)'\s*,", stmt))
    return slugs


def _all_seeded(directory: Path, skip: tuple[str, ...] = ()) -> set[str]:
    slugs: set[str] = set()
    for f in sorted(directory.glob("*.sql")):
        if f.name not in skip:
            slugs |= _seeded_slugs(f.read_text(encoding="utf-8"))
    return slugs


# --------------------------------------------------------------------------- #
# Fresh install: seeds and images
# --------------------------------------------------------------------------- #

def test_fresh_install_seeds_none_of_the_retired_containers():
    seeded = _all_seeded(INIT_DIR)
    assert seeded, "seed parser found no compute_runtimes rows"
    assert not seeded & set(RETIRED_SLUGS)


def test_no_migration_registers_a_retired_container():
    assert not _all_seeded(MIGRATIONS_DIR) & set(RETIRED_SLUGS)


def test_fresh_install_still_seeds_the_containers_that_stay():
    seeded = _all_seeded(INIT_DIR) | _all_seeded(MIGRATIONS_DIR)
    assert set(KEPT_SLUGS) <= seeded


def test_no_seed_names_a_retired_image():
    for f in sorted(INIT_DIR.glob("*.sql")):
        sql = _COMMENT_RE.sub("", f.read_text(encoding="utf-8"))
        for name in RETIRED_IMAGE_DIRS:
            assert f"workspace-{name}" not in sql, f"{f.name} still names workspace-{name}"


@pytest.mark.parametrize("name", RETIRED_IMAGE_DIRS)
def test_retired_image_directory_is_gone(name):
    assert not (DEFAULT_RUNTIMES_DIR / name).exists()


def test_slug_map_points_at_no_retired_image():
    assert not set(SLUG_TO_DIR) & set(RETIRED_SLUGS)
    assert not set(SLUG_TO_DIR.values()) & set(RETIRED_IMAGE_DIRS)


@pytest.mark.parametrize("slug", [s for s in KEPT_SLUGS if s != "automl-studio"])
def test_kept_container_still_ships_its_dockerfile(slug):
    # automl-studio is built from apps/automl-studio, not this directory.
    d = SLUG_TO_DIR.get(slug, slug)
    assert (DEFAULT_RUNTIMES_DIR / d / "Dockerfile").is_file()
    assert not is_retired_container(slug)


def test_shared_base_image_is_kept():
    """python-app builds FROM python3.12-ds; it must outlive opencode."""
    assert (DEFAULT_RUNTIMES_DIR / "python3.12-ds" / "Dockerfile").is_file()
    python_app = (DEFAULT_RUNTIMES_DIR / "python-app" / "Dockerfile").read_text()
    assert re.search(r"^FROM \S*python3\.12-ds", python_app, re.MULTILINE)


# --------------------------------------------------------------------------- #
# Existing installs: the retirement migration
# --------------------------------------------------------------------------- #

def test_every_retired_slug_is_disabled_by_a_migration():
    sql = "".join(_COMMENT_RE.sub("", m.read_text(encoding="utf-8")) for m in RETIRE_MIGRATIONS)
    for slug in RETIRED_SLUGS:
        assert f"'{slug}'" in sql


@pytest.mark.parametrize("migration", RETIRE_MIGRATIONS, ids=lambda m: m.stem)
def test_retire_migration_disables_and_deletes_nothing(migration):
    sql = _COMMENT_RE.sub("", migration.read_text(encoding="utf-8"))
    assert re.search(r"SET\s+status\s*=\s*'disabled'", sql, re.IGNORECASE)
    for verb in ("DELETE", "DROP", "TRUNCATE", "INSERT", "ALTER"):
        assert not re.search(rf"\b{verb}\b", sql, re.IGNORECASE), verb
    # The only write is to the catalog table; Runtimes are read, never changed.
    updated = re.findall(r"\bUPDATE\s+(\S+)", sql, re.IGNORECASE)
    assert updated == ["compute_runtimes"]


# --------------------------------------------------------------------------- #
# Starting one is refused
# --------------------------------------------------------------------------- #

def _runtime(slug, status=ComputeRuntimeStatus.READY):
    now = datetime.now(timezone.utc)
    return Runtime(
        id=uuid4(), slug=slug, name=slug, description=None,
        image=f"registry/workspace-{slug}:latest", app_port=8080,
        supported_types=[RuntimeType.DEVELOPMENT, RuntimeType.APPLICATION,
                         RuntimeType.AGENT],
        source_type=ComputeRuntimeSourceType.BUILTIN, source_image=None,
        status=status, owner_id=None, created_at=now, updated_at=now,
    )


class _FakeRepo:
    def __init__(self, runtime, workspace=None):
        self._runtime = runtime
        self._workspace = workspace
        self.status_updates = []

    def get_runtime(self, _id):
        return self._runtime

    def get_workspace(self, _id):
        return self._workspace

    def get_workspace_by_slug(self, _slug):
        return None

    def update_workspace_status(self, *a, **kw):
        self.status_updates.append((a, kw))


class _NoK8s:
    """Any call means a retired Container got past the check."""

    def __getattr__(self, name):
        raise AssertionError(f"k8s.{name} must not be reached for a retired Container")


def _provisioner(repo):
    return WorkspaceProvisioner(repository=repo, k8s=_NoK8s(), settings=get_compute_settings())


def _resolve(p, runtime_type="development"):
    return p.resolve_config(
        name="test", description=None, template_id=None, runtime_id=uuid4(),
        runtime_type=runtime_type, package_id=None, cpus=None, memory_mb=None,
        storage_gb=None, requested_slug="ws-test",
    )


@pytest.mark.parametrize("slug", RETIRED_SLUGS)
@pytest.mark.parametrize("status", [ComputeRuntimeStatus.READY, ComputeRuntimeStatus.DISABLED])
def test_creating_a_runtime_on_a_retired_container_is_refused(slug, status):
    """Refused by slug: setting the row back to ``ready`` does not revive it."""
    p = _provisioner(_FakeRepo(_runtime(slug, status)))
    rtype = "agent" if slug in ("opencode-agent", "foundry-agent") else "development"
    with pytest.raises(ValueError) as exc:
        _resolve(p, rtype)
    msg = str(exc.value)
    assert RETIRED_CONTAINERS[slug] in msg
    assert "removed from Foundry" in msg and "can no longer be started" in msg


@pytest.mark.asyncio
@pytest.mark.parametrize("slug", RETIRED_SLUGS)
async def test_starting_an_existing_stopped_runtime_is_refused_and_left_alone(slug):
    """The live n8n Runtime: stopped, kept, and not startable."""
    ws = SimpleNamespace(id=uuid4(), runtime_id=uuid4(), status=WorkspaceStatus.STOPPED,
                         package_id=None, slug="abc123", namespace="catalyst-ws-abc123")
    repo = _FakeRepo(_runtime(slug), ws)
    with pytest.raises(ValueError) as exc:
        await _provisioner(repo).start_workspace(ws.id, uuid4())
    assert "removed from Foundry" in str(exc.value)
    assert repo.status_updates == []  # row untouched: still 'stopped', volume kept


@pytest.mark.parametrize("slug", ["jupyterlab", "code-server", "marimo"])
def test_kept_development_containers_still_resolve(slug):
    cfg = _resolve(_provisioner(_FakeRepo(_runtime(slug))))
    assert cfg.runtime_slug == slug


@pytest.mark.asyncio
async def test_catalog_picker_hides_retired_containers_even_if_still_ready():
    """Before the migration is applied the old row is still ``ready``."""
    from unittest.mock import MagicMock, patch

    from services.compute import native

    repo = MagicMock()
    repo.list_runtimes.return_value = [_runtime("jupyterlab"), _runtime("n8n"),
                                       _runtime("opencode-web"), _runtime("marimo")]
    with patch.object(native, "get_repository", return_value=repo):
        listed = await native.list_containers(user=MagicMock(), _=None)
    assert [c["slug"] for c in listed] == ["jupyterlab", "marimo"]
