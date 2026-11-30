"""CAT-284: every /scheduler route carries a scheduler module GBAC guard.

Table-driven over the router's real routes so a new route cannot ship without
an entry here (and therefore without a guard).
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute

from api.routes import scheduler as sched
from models.auth import AccessLevel

R, C, A = AccessLevel.READER, AccessLevel.CONTRIBUTOR, AccessLevel.ADMIN

EXPECTED = {
    ("GET", "/scheduler/health"): R,
    ("GET", "/scheduler/state"): R,
    ("POST", "/scheduler/pause"): A,
    ("POST", "/scheduler/resume"): A,
    ("GET", "/scheduler/workers"): R,
    ("GET", "/scheduler/cron/validate"): R,
    ("GET", "/scheduler/cron/describe"): R,
    ("GET", "/scheduler/cron/next"): R,
    ("POST", "/scheduler/jobs/ingestion/validate"): R,
    ("POST", "/scheduler/jobs/ingestion/test"): C,
    ("GET", "/scheduler/jobs"): R,
    ("POST", "/scheduler/jobs"): C,
    ("GET", "/scheduler/jobs/{job_id}"): R,
    ("PUT", "/scheduler/jobs/{job_id}"): C,
    ("DELETE", "/scheduler/jobs/{job_id}"): C,
    ("POST", "/scheduler/jobs/{job_id}/enable"): C,
    ("POST", "/scheduler/jobs/{job_id}/pause"): C,
    ("POST", "/scheduler/jobs/{job_id}/disable"): C,
    ("POST", "/scheduler/jobs/{job_id}/trigger"): C,
    ("GET", "/scheduler/jobs/{job_id}/executions"): R,
    ("GET", "/scheduler/executions"): R,
    ("GET", "/scheduler/executions/{execution_id}"): R,
    ("POST", "/scheduler/executions/{execution_id}/cancel"): C,
    ("GET", "/scheduler/pools"): R,
    ("POST", "/scheduler/pools"): A,
    ("GET", "/scheduler/pools/{pool_id}"): R,
    ("PUT", "/scheduler/pools/{pool_id}"): A,
    ("DELETE", "/scheduler/pools/{pool_id}"): A,
    ("GET", "/scheduler/pools/{pool_id}/workers"): R,
    ("GET", "/scheduler/workers/all"): R,
    ("GET", "/scheduler/workers/{worker_id}"): R,
    ("POST", "/scheduler/workers/cleanup"): A,
}


def _guards(dependant):
    found = []
    for sub in dependant.dependencies:
        call = sub.call
        if getattr(call, "guard_module", None):
            found.append((call.guard_module, call.guard_level))
        found.extend(_guards(sub))
    return found


def _routes():
    return {
        (m, r.path): r
        for r in sched.router.routes
        if isinstance(r, APIRoute)
        for m in r.methods
    }


def test_table_covers_every_route():
    assert set(_routes()) == set(EXPECTED)


@pytest.mark.parametrize("key,level", sorted(EXPECTED.items()))
def test_route_has_scheduler_guard(key, level):
    guards = _guards(_routes()[key].dependant)
    assert ("scheduler", level) in guards, f"{key} lacks scheduler:{level.value} guard"


# --- ownership -------------------------------------------------------------


def _user(*, sa=False, level=None, uid=None):
    from models.auth import PermissionMatrix

    perms = PermissionMatrix({"scheduler": level} if level else {})
    return SimpleNamespace(
        id=uid or uuid4(), is_super_admin=sa, effective_permissions=perms
    )


@pytest.fixture(autouse=True)
def _env():
    from core.module_registry import SEED_MODULES

    keys = frozenset(m.key for m in SEED_MODULES)
    with patch("api.routes.scheduler.is_auth_enabled", return_value=True), patch(
        "core.permissions._registry_module_keys", return_value=keys
    ):
        yield


def _job(owner):
    return SimpleNamespace(owner_id=owner)


def test_owner_may_manage_own_job():
    me = _user(level=C)
    sched.require_job_owner_or_admin(_job(me.id), me)


def test_contributor_may_not_manage_others_job():
    with pytest.raises(HTTPException) as e:
        sched.require_job_owner_or_admin(_job(uuid4()), _user(level=C))
    assert e.value.status_code == 403


def test_scheduler_admin_and_super_admin_may_manage_others_job():
    sched.require_job_owner_or_admin(_job(uuid4()), _user(level=A))
    sched.require_job_owner_or_admin(_job(uuid4()), _user(sa=True))


def test_ownerless_job_manageable_by_contributor():
    sched.require_job_owner_or_admin(_job(None), _user(level=C))


def _call(fn, repo, user, **kw):
    with patch.object(sched, "get_repository", return_value=repo):
        return fn(user=user, _=None, **kw)


@pytest.mark.parametrize("fn", ["delete_job", "enable_job", "pause_job", "disable_job", "trigger_job"])
def test_job_mutations_reject_non_owner_contributor(fn):
    repo = MagicMock()
    repo.get_job.return_value = SimpleNamespace(
        owner_id=uuid4(), job_type=sched.JobType.QUERY, config={}
    )
    with pytest.raises(HTTPException) as e:
        _call(getattr(sched, fn), repo, _user(level=C), job_id=uuid4())
    assert e.value.status_code == 403
    for name in ("delete_job", "enable_job", "pause_job", "disable_job", "create_execution"):
        getattr(repo, name).assert_not_called()


def test_update_without_config_rejects_non_owner_contributor():
    repo = MagicMock()
    repo.get_job.return_value = SimpleNamespace(
        owner_id=uuid4(), job_type=sched.JobType.QUERY, config={}
    )
    repo.validate_cron.return_value = (True, None)
    upd = sched.JobUpdate(name="x")
    with pytest.raises(HTTPException) as e:
        _call(sched.update_job, repo, _user(level=C), job_id=uuid4(), update=upd)
    assert e.value.status_code == 403
    repo.update_job.assert_not_called()


def test_cancel_execution_rejects_non_owner_contributor():
    repo = MagicMock()
    repo.get_execution.return_value = SimpleNamespace(job_id=uuid4())
    repo.get_job.return_value = SimpleNamespace(owner_id=uuid4())
    with pytest.raises(HTTPException) as e:
        _call(sched.cancel_execution, repo, _user(level=C), execution_id=uuid4())
    assert e.value.status_code == 403
    repo.cancel_execution.assert_not_called()
