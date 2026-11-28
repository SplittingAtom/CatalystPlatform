"""L5: feature_dataset_build jobs are created internally by the Feature Store
(api.routes.feature_datasets._queue_scheduler_job -> SchedulerRepository.create_job),
never through the public scheduler routes. POST /scheduler/jobs refuses that
job type, and PUT /scheduler/jobs/{id} refuses config changes to such a job
(otherwise anyone could rebuild someone else's dataset with regenerate=true
and overwrite its output)."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from models.auth import AccessLevel, PermissionMatrix
from models.scheduler import JobCreate, JobType

USER = SimpleNamespace(id=uuid4(), is_super_admin=False,
                       effective_permissions=PermissionMatrix({"query": AccessLevel.READER}))
ADMIN = SimpleNamespace(id=uuid4(), is_super_admin=True,
                        effective_permissions=PermissionMatrix({}))


@pytest.fixture(autouse=True)
def auth_on():
    with patch("api.routes.scheduler.is_auth_enabled", return_value=True):
        yield


def _repo(existing=None):
    repo = MagicMock()
    repo.validate_cron.return_value = (True, None)
    repo.get_job.return_value = existing
    return repo


@pytest.mark.parametrize("user", [USER, ADMIN])
def test_create_refuses_feature_dataset_build(user):
    from api.routes import scheduler

    repo = _repo()
    job = JobCreate(name="x", job_type=JobType.FEATURE_DATASET_BUILD, cron_expression="0 * * * *",
                    config={"dataset_id": str(uuid4()), "regenerate": True})
    with patch.object(scheduler, "get_repository", return_value=repo), \
         pytest.raises(HTTPException) as exc:
        scheduler.create_job(job, user=user)
    assert exc.value.status_code == 400
    repo.create_job.assert_not_called()


def test_create_still_accepts_query_jobs():
    from api.routes import scheduler

    repo = _repo()
    job = JobCreate(name="x", job_type=JobType.QUERY, cron_expression="0 * * * *",
                    config={"sql": "SELECT 1"})
    with patch.object(scheduler, "get_repository", return_value=repo), \
         patch("core.ingestion_secrets.encrypt_config_tokens", side_effect=lambda c: c):
        scheduler.create_job(job, user=USER)
    repo.create_job.assert_called_once()


@pytest.mark.parametrize("user", [USER, ADMIN])
def test_update_refuses_config_change_on_feature_dataset_build(user):
    from api.routes import scheduler

    existing = SimpleNamespace(id=uuid4(), owner_id=user.id, job_type=JobType.FEATURE_DATASET_BUILD,
                               config={"dataset_id": "d1"})
    repo = _repo(existing)
    update = SimpleNamespace(cron_expression=None, config={"dataset_id": "d2", "regenerate": True})
    with patch.object(scheduler, "get_repository", return_value=repo), \
         pytest.raises(HTTPException) as exc:
        scheduler.update_job(uuid4(), update, user=user)
    assert exc.value.status_code == 400
    repo.update_job.assert_not_called()


def test_feature_store_creates_build_jobs_through_the_repository_not_the_route():
    """The internal path stays open: it calls SchedulerRepository.create_job."""
    import inspect

    from api.routes import feature_datasets

    source = inspect.getsource(feature_datasets._queue_scheduler_job)
    assert "scheduler_repo.create_job(" in source
    assert "create_job(job" not in source.replace("scheduler_repo.create_job(", "")
