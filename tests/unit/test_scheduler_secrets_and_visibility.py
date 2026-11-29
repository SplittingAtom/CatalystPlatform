"""Wave-6 N: source-API header secrets, execution visibility, mutation guards."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from api.routes import scheduler as sched
from core import ingestion_secrets as sec
from models.auth import AccessLevel, PermissionMatrix
from models.scheduler import ExecutionListResponse, ExecutionStatus, JobExecution, JobType, TriggerType

C, A = AccessLevel.CONTRIBUTOR, AccessLevel.ADMIN
KEY = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    from core.module_registry import SEED_MODULES

    monkeypatch.setenv("STORAGE_ENCRYPTION_KEY", KEY)
    keys = frozenset(m.key for m in SEED_MODULES)
    with patch("api.routes.scheduler.is_auth_enabled", return_value=True), patch(
        "core.permissions._registry_module_keys", return_value=keys
    ):
        yield


def _user(*, sa=False, level=None, uid=None):
    perms = PermissionMatrix({"scheduler": level} if level else {})
    return SimpleNamespace(id=uid or uuid4(), is_super_admin=sa, effective_permissions=perms)


# --- header secrets --------------------------------------------------------


def test_mask_hides_plaintext_header_values_but_keeps_names():
    out = sec.mask_job_config({"headers": {"Authorization": "Bearer abc"}, "x": 1})
    assert out["headers"] == {"Authorization": "***"}
    assert out["x"] == 1


def test_encrypt_wraps_headers_and_resolve_round_trips():
    cfg = {"source_url": "https://a", "headers": {"Authorization": "Bearer abc"}}
    stored = sec.encrypt_config_tokens(cfg)
    env = stored["headers"]["Authorization"]
    assert set(env) == {"__enc__"} and "abc" not in env["__enc__"]
    assert cfg["headers"]["Authorization"] == "Bearer abc"  # input untouched
    assert sec.resolve_headers(stored) == {"Authorization": "Bearer abc"}
    assert sec.mask_job_config(stored)["headers"] == {"Authorization": "***"}


def test_resolve_headers_tolerates_legacy_plaintext_and_missing():
    assert sec.resolve_headers({"headers": {"X": "plain"}}) == {"X": "plain"}
    assert sec.resolve_headers({}) == {}


def test_merge_keeps_stored_value_when_client_echoes_mask():
    existing = {"headers": {"Authorization": {"__enc__": "v1:zzz"}, "X": "old"}}
    new = {"headers": {"Authorization": "***", "X": "***", "Y": "fresh"}}
    merged = sec.merge_masked_secrets(new, existing)
    assert merged["headers"]["Authorization"] == {"__enc__": "v1:zzz"}
    assert merged["headers"]["X"] == "old"
    assert merged["headers"]["Y"] == "fresh"


def test_api_executor_decrypts_headers():
    from core.scheduler import executors

    stored = sec.encrypt_config_tokens({"source_url": "https://a.example", "headers": {"A": "b"}})
    seen = {}

    class FakeClient:
        def __init__(self, **kw): ...
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def get(self, url, headers=None):
            seen["headers"] = headers
            raise RuntimeError("stop")

    with patch.object(executors, "validate_source_url", return_value="https://a.example"), patch(
        "httpx.Client", FakeClient
    ):
        with pytest.raises(RuntimeError):
            executors._ingest_from_api(stored)
    assert seen["headers"] == {"A": "b"}


# --- execution visibility --------------------------------------------------


def _exec(job_id):
    return JobExecution(
        id=uuid4(), job_id=job_id, status=ExecutionStatus.FAILED,
        trigger_type=TriggerType.MANUAL, triggered_by=None, started_at=None,
        completed_at=None, duration_ms=1, output={"rows": [1]},
        error_message="boom secret", logs="log secret", retry_attempt=0,
        created_at=datetime.now(timezone.utc),
    )


def test_redact_execution_for_non_owner_reader():
    ex = _exec(uuid4())
    job = SimpleNamespace(owner_id=uuid4(), job_type=JobType.QUERY, config={})
    out = sched.redact_execution(ex, job, _user(level=AccessLevel.READER))
    assert out.output == {} and out.logs is None and out.error_message is None
    assert out.status == ExecutionStatus.FAILED
    assert ex.logs == "log secret"  # original not mutated


def test_owner_and_admin_see_full_execution():
    me = _user(level=C)
    job = SimpleNamespace(owner_id=me.id, job_type=JobType.QUERY, config={})
    assert sched.redact_execution(_exec(uuid4()), job, me).logs == "log secret"
    other = SimpleNamespace(owner_id=uuid4(), job_type=JobType.QUERY, config={})
    assert sched.redact_execution(_exec(uuid4()), other, _user(level=A)).logs == "log secret"
    assert sched.redact_execution(_exec(uuid4()), other, _user(sa=True)).logs == "log secret"


def test_python_script_execution_super_admin_only():
    job = SimpleNamespace(
        owner_id=uuid4(), job_type=JobType.SCRIPT, config={"language": "python"}
    )
    assert sched.redact_execution(_exec(uuid4()), job, _user(level=A)).logs is None
    assert sched.redact_execution(_exec(uuid4()), job, _user(sa=True)).logs == "log secret"


def test_get_execution_route_redacts():
    ex = _exec(uuid4())
    repo = MagicMock()
    repo.get_execution.return_value = ex
    repo.get_job.return_value = SimpleNamespace(owner_id=uuid4(), job_type=JobType.QUERY, config={})
    with patch.object(sched, "get_repository", return_value=repo):
        out = sched.get_execution(execution_id=ex.id, user=_user(level=AccessLevel.READER), _=None)
    assert out.logs is None


def test_list_executions_route_redacts():
    ex = _exec(uuid4())
    repo = MagicMock()
    repo.list_executions.return_value = ExecutionListResponse(
        executions=[ex], total=1, page=1, limit=50, has_more=False
    )
    repo.get_job.return_value = None  # deleted job -> admin only
    with patch.object(sched, "get_repository", return_value=repo):
        out = sched.list_executions(
            job_id=None, status=None, trigger_type=None, page=1, limit=50,
            user=_user(level=AccessLevel.READER), _=None,
        )
    assert out.executions[0].output == {}


def test_get_job_hides_python_source_from_non_owner():
    job_id = uuid4()
    job = sched.Job.model_construct(
        id=job_id, owner_id=uuid4(), job_type=JobType.SCRIPT,
        config={"language": "python", "script": "KEY='s3cr3t'"},
    )
    repo = MagicMock()
    repo.get_job.return_value = job
    with patch.object(sched, "get_repository", return_value=repo):
        out = sched.get_job(job_id=job_id, user=_user(level=AccessLevel.READER), _=None)
    assert "script" not in out.config


# --- M5: every mutation guarded -------------------------------------------


def _call(fn, repo, user, **kw):
    with patch.object(sched, "get_repository", return_value=repo):
        return fn(user=user, _=None, **kw)


def _repo_with(job):
    repo = MagicMock()
    repo.get_job.return_value = job
    repo.validate_cron.return_value = (True, None)
    return repo


@pytest.mark.parametrize("fn", ["delete_job", "enable_job", "pause_job", "disable_job"])
def test_admin_cannot_touch_others_python_job(fn):
    job = SimpleNamespace(owner_id=uuid4(), job_type=JobType.SCRIPT, config={"language": "python"})
    repo = _repo_with(job)
    with pytest.raises(HTTPException) as e:
        _call(getattr(sched, fn), repo, _user(level=A), job_id=uuid4())
    assert e.value.status_code == 403
    getattr(repo, fn).assert_not_called()


def test_non_config_update_blocked_for_admin_on_python_job():
    job = SimpleNamespace(owner_id=uuid4(), job_type=JobType.SCRIPT, config={"language": "python"})
    repo = _repo_with(job)
    upd = sched.JobUpdate(cron_expression="* * * * *")
    with pytest.raises(HTTPException) as e:
        _call(sched.update_job, repo, _user(level=A), job_id=uuid4(), update=upd)
    assert e.value.status_code == 403
    repo.update_job.assert_not_called()


def test_ownerless_python_job_super_admin_only():
    job = SimpleNamespace(owner_id=None, job_type=JobType.SCRIPT, config={"language": "python"})
    repo = _repo_with(job)
    with pytest.raises(HTTPException) as e:
        _call(sched.enable_job, repo, _user(level=C), job_id=uuid4())
    assert e.value.status_code == 403


@pytest.mark.parametrize("fn", ["enable_job", "pause_job", "disable_job"])
def test_internal_job_type_cannot_be_rescheduled_or_toggled(fn):
    me = _user(level=C)
    job = SimpleNamespace(owner_id=me.id, job_type=JobType.FEATURE_DATASET_BUILD, config={})
    repo = _repo_with(job)
    with pytest.raises(HTTPException) as e:
        _call(getattr(sched, fn), repo, me, job_id=uuid4())
    assert e.value.status_code == 400
    getattr(repo, fn).assert_not_called()


def test_internal_job_type_cron_update_rejected():
    me = _user(level=C)
    job = SimpleNamespace(owner_id=me.id, job_type=JobType.FEATURE_DATASET_BUILD, config={})
    repo = _repo_with(job)
    with pytest.raises(HTTPException) as e:
        _call(sched.update_job, repo, me, job_id=uuid4(),
              update=sched.JobUpdate(cron_expression="* * * * *"))
    assert e.value.status_code == 400


def test_owner_may_still_toggle_own_query_job():
    me = _user(level=C)
    job = SimpleNamespace(owner_id=me.id, job_type=JobType.QUERY, config={})
    repo = _repo_with(job)
    repo.pause_job.return_value = job
    assert _call(sched.pause_job, repo, me, job_id=uuid4()) is job


def test_update_merges_masked_headers_from_existing():
    me = _user(level=C)
    existing = SimpleNamespace(
        owner_id=me.id, job_type=JobType.INGESTION,
        config={"headers": {"A": {"__enc__": "v1:zzz"}}, "write_mode": "append"},
    )
    repo = _repo_with(existing)
    repo.update_job.return_value = existing
    upd = sched.JobUpdate(config={"headers": {"A": "***"}, "write_mode": "append"})
    _call(sched.update_job, repo, me, job_id=uuid4(), update=upd)
    sent = repo.update_job.call_args[0][1]
    assert sent.config["headers"]["A"] == {"__enc__": "v1:zzz"}
