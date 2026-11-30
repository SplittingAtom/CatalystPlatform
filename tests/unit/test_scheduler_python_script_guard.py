"""CAT-279: Python script jobs execute arbitrary code on the worker (or the api
for synchronous triggers), so only super admins may create, change, trigger or
run them. The executor re-checks the owner at run time (defence in depth for
rows written before this guard)."""

from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from models.scheduler import JobType

SUPER = SimpleNamespace(id=uuid4(), is_super_admin=True)
USER = SimpleNamespace(id=uuid4(), is_super_admin=False)


@pytest.fixture(autouse=True)
def auth_on():
    with patch("api.routes.scheduler.is_auth_enabled", return_value=True):
        yield


class TestRouteGuard:
    @pytest.mark.parametrize("job_type,config,blocked", [
        (JobType.SCRIPT, {"language": "python", "code": "x=1"}, True),
        (JobType.SCRIPT, {"language": "PYTHON ", "code": "x=1"}, True),
        (JobType.SCRIPT, {"language": "sql", "code": "SELECT 1"}, False),
        (JobType.SCRIPT, {"code": "SELECT 1"}, False),
        (JobType.QUERY, {"sql": "SELECT 1", "language": "python"}, False),
    ])
    def test_non_admin(self, job_type, config, blocked):
        from api.routes.scheduler import require_python_script_admin

        if blocked:
            with pytest.raises(HTTPException) as exc:
                require_python_script_admin(job_type, config, USER)
            assert exc.value.status_code == 403
        else:
            require_python_script_admin(job_type, config, USER)

    def test_super_admin_allowed(self):
        from api.routes.scheduler import require_python_script_admin

        require_python_script_admin(JobType.SCRIPT, {"language": "python", "code": "x"}, SUPER)

    def test_auth_disabled_is_not_an_exemption(self):
        from api.routes.scheduler import require_python_script_admin

        with patch("api.routes.scheduler.is_auth_enabled", return_value=False):
            with pytest.raises(HTTPException):
                require_python_script_admin(JobType.SCRIPT, {"language": "python"}, USER)


def _python_job(owner_id):
    return SimpleNamespace(id=uuid4(), name="p", job_type=JobType.SCRIPT, owner_id=owner_id,
                           config={"language": "python", "code": "set_output('x', 1)"})


class TestExecutorGuard:
    def test_refuses_non_admin_owner(self):
        from core.scheduler.executors import JobExecutionError, execute_script_job

        with patch("core.scheduler.executors._owner_is_super_admin", return_value=False), \
             patch("core.scheduler.executors._execute_python_script") as run:
            with pytest.raises(JobExecutionError, match="super admin"):
                execute_script_job(_python_job(uuid4()))
            run.assert_not_called()

    def test_refuses_ownerless(self):
        from core.scheduler.executors import JobExecutionError, execute_script_job

        with patch("core.scheduler.executors._execute_python_script") as run:
            with pytest.raises(JobExecutionError):
                execute_script_job(_python_job(None))
            run.assert_not_called()

    def test_runs_for_super_admin_owner(self):
        from core.scheduler.executors import execute_script_job

        with patch("core.scheduler.executors._owner_is_super_admin", return_value=True), \
             patch("core.scheduler.executors._execute_python_script", return_value="ok") as run:
            assert execute_script_job(_python_job(uuid4())) == "ok"
            run.assert_called_once()

    def test_owner_lookup_failure_refuses(self):
        from core.scheduler.executors import _owner_is_super_admin

        with patch("core.data_policies.principal._load_user", side_effect=RuntimeError("db down")):
            assert _owner_is_super_admin(uuid4()) is False
