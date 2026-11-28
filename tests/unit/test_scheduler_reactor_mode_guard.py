"""CAT-281: reactor-mode dispatch must not bypass the python-script / policy guards."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from core.scheduler import tasks
from models.scheduler import JobType


def _job(job_type, config, owner=None):
    return SimpleNamespace(
        id=uuid4(), name="j", job_type=job_type, owner_id=owner or uuid4(), config=config,
    )


def _run(job, *, super_admin, policies_on):
    repo = MagicMock()
    execution = SimpleNamespace(id=uuid4())
    dispatch = AsyncMock(return_value={"workload_id": "w", "reactor_id": "r"})
    with patch("core.scheduler.executors._owner_is_super_admin", return_value=super_admin), \
         patch("core.data_policies.principal._policies_enabled", return_value=policies_on), \
         patch("core.scheduler.reactor_integration.dispatch_job_to_reactor", dispatch):
        result = tasks._execute_on_reactor(job, execution, repo, "http://cb")
    return result, dispatch, repo


def test_python_script_refused_for_non_super_admin():
    job = _job(JobType.SCRIPT, {"language": "python", "code": "x"})
    result, dispatch, repo = _run(job, super_admin=False, policies_on=False)
    assert result["success"] is False
    dispatch.assert_not_called()
    repo.complete_execution.assert_called_once()


def test_python_script_allowed_for_super_admin_without_policies():
    job = _job(JobType.SCRIPT, {"language": "python", "code": "x"})
    result, dispatch, _ = _run(job, super_admin=True, policies_on=False)
    assert result["success"] is True
    dispatch.assert_called_once()


@pytest.mark.parametrize("job_type,config", [
    (JobType.QUERY, {"sql": "select 1"}),
    (JobType.SCRIPT, {"language": "sql", "code": "select 1"}),
    (JobType.SCRIPT, {"code": "select 1"}),
])
def test_query_jobs_refused_in_reactor_mode_when_policies_on(job_type, config):
    result, dispatch, _ = _run(_job(job_type, config), super_admin=True, policies_on=True)
    assert result["success"] is False
    assert "data polic" in result["error"].lower()
    dispatch.assert_not_called()


def test_query_job_allowed_when_policies_off():
    result, dispatch, _ = _run(_job(JobType.QUERY, {"sql": "select 1"}), super_admin=False, policies_on=False)
    assert result["success"] is True
    dispatch.assert_called_once()
