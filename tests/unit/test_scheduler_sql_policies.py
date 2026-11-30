"""M5: scheduler query / sql_script jobs read the lake as the job OWNER.

Who can create these jobs: any authenticated user (api/routes/scheduler.py
guards job create/update/trigger only with get_current_user + the
scheduler_enabled flag; no module permission). So the owner's Shield
policies are resolved at run time, and only the owner (or a super admin) may
change a job's config — otherwise a user could rewrite another user's SQL and
have it run with that user's access.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pyarrow as pa
import pytest

from models.auth import AccessLevel, PermissionMatrix
from fastapi import HTTPException


def _job(job_type="query", **config):
    return SimpleNamespace(id=uuid4(), name="j", job_type=job_type, owner_id=uuid4(), config=config)


@pytest.fixture
def run_sql():
    with patch("core.catalog.Catalog"), \
         patch("core.data_policies.principal.resolver_for_owner",
               side_effect=lambda owner, **kw: ("resolver-for", owner)) as owner, \
         patch("core.query.query_sql", return_value=pa.table({"a": [1]})) as query:
        yield SimpleNamespace(owner=owner, query=query)


class TestJobsRunAsOwner:
    def test_query_job(self, run_sql):
        from core.scheduler.executors import execute_query_job

        job = _job(sql="SELECT * FROM c.n.t")
        execute_query_job(job)
        assert run_sql.query.call_args.kwargs["policy_resolver"] == ("resolver-for", job.owner_id)

    def test_sql_script_job_every_statement(self, run_sql):
        from core.scheduler.executors import execute_script_job

        job = _job("script", language="sql", code="SELECT 1 FROM c.n.t; SELECT 2 FROM c.n.u")
        execute_script_job(job)
        resolvers = [c.kwargs["policy_resolver"] for c in run_sql.query.call_args_list]
        assert resolvers == [("resolver-for", job.owner_id)] * 2

    def test_owner_comes_from_the_job_row_not_config(self, run_sql):
        from core.scheduler.executors import execute_query_job

        job = _job(sql="SELECT 1", owner_id=str(uuid4()))
        execute_query_job(job)
        run_sql.owner.assert_called_once_with(job.owner_id, lake_gate=True)

    def test_denied_owner_fails_the_query_job(self):
        from core.scheduler.executors import execute_job_by_type

        job = _job(sql="SELECT * FROM c.n.t")
        job.job_type = __import__("models.scheduler", fromlist=["JobType"]).JobType.QUERY
        with patch("core.catalog.Catalog"), \
             patch("core.query.query_sql", side_effect=PermissionError("Access denied")):
            result = execute_job_by_type(job)
        assert result.success is False and "Access denied" in result.error


class TestOnlyOwnerEditsConfig:
    def _call(self, user, existing_owner, config={"sql": "SELECT 2"}):
        from api.routes import scheduler as routes

        repo = MagicMock()
        repo.get_job.return_value = SimpleNamespace(
            job_type=__import__("models.scheduler", fromlist=["JobType"]).JobType.QUERY,
            owner_id=existing_owner,
            config={"sql": "SELECT 1"},
        )
        update = SimpleNamespace(cron_expression=None, config=config)
        with patch.object(routes, "get_repository", return_value=repo), \
             patch.object(routes, "is_auth_enabled", return_value=True), \
             patch("core.ingestion_secrets.encrypt_config_tokens", side_effect=lambda c: c):
            routes.update_job(uuid4(), update, user)
        return repo

    def _user(self, admin=False):
        return SimpleNamespace(id=uuid4(), is_super_admin=admin,
                               effective_permissions=PermissionMatrix({"query": AccessLevel.READER}))

    def test_non_owner_cannot_change_config(self):
        with pytest.raises(HTTPException) as exc:
            self._call(self._user(), existing_owner=uuid4())
        assert exc.value.status_code == 403

    def test_owner_can_change_config(self):
        user = self._user()
        repo = self._call(user, existing_owner=user.id)
        repo.update_job.assert_called_once()

    def test_super_admin_can_change_config(self):
        repo = self._call(self._user(admin=True), existing_owner=uuid4())
        repo.update_job.assert_called_once()
