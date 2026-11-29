"""Wave-6 N (H2): every route that creates scheduler jobs is GBAC-guarded and
uses the same owner checks as POST /scheduler/jobs."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute

from api.routes import fusion, ingestion, scheduler as sched
from models.auth import AccessLevel, PermissionMatrix

R, C = AccessLevel.READER, AccessLevel.CONTRIBUTOR

EXPECTED = {
    ("ingestion", "POST", "/ingest/schedule"): {("scheduler", C), ("ingestion", C)},
    ("ingestion", "POST", "/ingest/schedule/from-config"): {("scheduler", C), ("ingestion", C)},
    ("ingestion", "GET", "/ingest/schedules"): {("scheduler", R), ("ingestion", R)},
    ("fusion", "POST", "/api/fusion/compaction/setup"): {("scheduler", C)},
}


def _guards(dep):
    found = set()
    for sub in dep.dependencies:
        if getattr(sub.call, "guard_module", None):
            found.add((sub.call.guard_module, sub.call.guard_level))
        found |= _guards(sub)
    return found


def _route(router, method, path):
    for r in router.routes:
        if isinstance(r, APIRoute) and r.path == path and method in r.methods:
            return r
    raise AssertionError(f"{method} {path} missing")


@pytest.mark.parametrize("key,needed", list(EXPECTED.items()))
def test_route_guarded(key, needed):
    name, method, path = key
    router = {"ingestion": ingestion.router, "fusion": fusion.router}[name]
    assert needed <= _guards(_route(router, method, path).dependant)


def test_every_create_job_caller_is_a_known_guarded_site():
    """New code calling SchedulerRepository.create_job must be added here."""
    import pathlib, re

    root = pathlib.Path(sched.__file__).parent
    callers = sorted(
        p.name for p in root.glob("*.py") if re.search(r"\.create_job\(", p.read_text())
    )
    assert callers == ["feature_datasets.py", "fusion.py", "scheduler.py"]


@pytest.fixture
def _env():
    from core.module_registry import SEED_MODULES

    keys = frozenset(m.key for m in SEED_MODULES)
    with patch("api.routes.scheduler.is_auth_enabled", return_value=True), patch(
        "core.permissions._registry_module_keys", return_value=keys
    ):
        yield


def _payload():
    return ingestion.ScheduledIngestionCreate(
        name="j", cron_expression="0 * * * *", source_type="api",
        source_url="https://example.com/x", headers={"Authorization": "Bearer t"},
        target_table="a.b.c", write_mode="append",
    )


@pytest.mark.asyncio
async def test_schedule_uses_shared_create_helper_and_encrypts_headers(_env, monkeypatch):
    monkeypatch.setenv("STORAGE_ENCRYPTION_KEY", "0123456789abcdef" * 4)
    repo = MagicMock()
    repo.validate_cron.return_value = (True, None)
    repo.create_job.side_effect = lambda jc, owner_id=None: SimpleNamespace(config=jc.config)
    user = SimpleNamespace(id=uuid4(), is_super_admin=False,
                           effective_permissions=PermissionMatrix({}))
    with patch.object(ingestion, "get_scheduler_repository", return_value=repo), patch.object(
        ingestion, "validate_source_url", return_value="https://example.com/x"
    ), patch("api.routes.scheduler.require_owner_lake_read") as lake:
        out = await ingestion.create_scheduled_ingestion(_payload(), user=user)
    stored = repo.create_job.call_args[0][0].config
    assert set(stored["headers"]["Authorization"]) == {"__enc__"}
    assert repo.create_job.call_args[1]["owner_id"] == user.id
    lake.assert_called_once()
