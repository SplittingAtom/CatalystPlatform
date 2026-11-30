"""M1 (CAT-253): every lake-read entrypoint beyond /query passes the lake gate.

Request routes call require_lake_read first (a query:none caller is refused in
enforce before anything is read). Schema-only metadata (/data/.../schema) stays
catalog-gated. Owner-run jobs (scheduler query/sql_script, feature builds) are
checked at create time (the creator) and at run time (the owner, through the
owner resolver). Fusion hot-data also applies the caller's Shield policies.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pyarrow as pa
import pytest
from fastapi import HTTPException

import core.lake_read_gate as core_gate
from api.query_errors import QueryHTTPException
from core.data_policies.enforcement import TablePolicy
from core.data_policies.models import MaskingDirective
from models.auth import AccessLevel, CurrentUser, PermissionMatrix


def _user(query=None, super_admin=False):
    perms = {"features": AccessLevel.CONTRIBUTOR}
    if query:
        perms["query"] = query
    return CurrentUser(id=uuid4(), email="u@x.io", is_super_admin=super_admin,
                       effective_permissions=PermissionMatrix(perms))


NO_QUERY = _user()
READER = _user(AccessLevel.READER)


def _owner(user):
    """A loaded platform user row (as AuthRepository.get_user returns)."""
    return SimpleNamespace(id=user.id, is_active=True, is_super_admin=user.is_super_admin,
                           groups=[], effective_permissions=user.effective_permissions)


def _req(user):
    return SimpleNamespace(state=SimpleNamespace(user=user), headers={}, client=None)


@pytest.fixture
def enforce(monkeypatch):
    monkeypatch.setattr(core_gate, "gate_mode", lambda: "enforce")


def _assert_gate_denied(call):
    with pytest.raises(QueryHTTPException) as exc:
        call()
    assert exc.value.status_code == 403
    assert exc.value.error_code == "POLICY_DENIED"


class TestRequestRoutes:
    def test_data_get(self, enforce):
        from api.routes import data

        _assert_gate_denied(lambda: data.explore_data_get(
            _req(NO_QUERY), "a", "b", "c", columns=None, filter=None, sort=None,
            limit=10, offset=0, snapshot_id=None, as_of=None))

    def test_data_post(self, enforce):
        from api.routes import data

        _assert_gate_denied(lambda: data.explore_data_post(
            "a", "b", "c", data.DataExploreRequest(), _req(NO_QUERY)))

    def test_data_stats(self, enforce):
        from api.routes import data

        _assert_gate_denied(lambda: data.get_data_stats(_req(NO_QUERY), "a", "b", "c", columns=None))

    def test_data_schema_stays_catalog_gated(self, enforce):
        """Schema-only metadata is not lake data: no lake gate."""
        from api.routes import data

        catalog = MagicMock()
        catalog.get_table.return_value.scan.return_value.to_arrow_batch_reader.return_value.schema = \
            pa.schema([("a", pa.int64())])
        with patch.object(data, "get_catalog", return_value=catalog), \
             patch.object(data, "_check_table_policies_with_masking", return_value=([], [])):
            out = data.get_data_schema(_req(NO_QUERY), "a", "b", "c")
        assert out["column_count"] == 1

    def test_arrow_export(self, enforce):
        import asyncio

        from api.routes import arrow_export

        with patch.object(arrow_export, "is_feature_enabled", return_value=True):
            _assert_gate_denied(lambda: asyncio.run(arrow_export.export_arrow(
                _req(NO_QUERY), type="table", identifier="a.b.c", limit=10)))

    def test_feature_preview(self, enforce):
        from api.routes import feature_datasets as fd

        _assert_gate_denied(lambda: fd.preview(MagicMock(), _req(NO_QUERY), user=NO_QUERY))

    def test_feature_create(self, enforce):
        from api.routes import feature_datasets as fd

        _assert_gate_denied(lambda: fd.create_training_dataset(MagicMock(), _req(NO_QUERY), user=NO_QUERY))

    def test_feature_regenerate(self, enforce):
        from api.routes import feature_datasets as fd

        _assert_gate_denied(lambda: fd.regenerate_training_dataset(uuid4(), _req(NO_QUERY), user=NO_QUERY))

    def test_feature_download(self, enforce):
        from api.routes import feature_datasets as fd

        _assert_gate_denied(lambda: fd.download_training_dataset(
            uuid4(), _req(NO_QUERY), limit=10, offset=0, user=NO_QUERY))

    def test_entity_context(self, enforce):
        from api.routes import features

        _assert_gate_denied(lambda: features.entity_context(
            "customer", {"keys": {"id": 1}}, _req(NO_QUERY), user=NO_QUERY))

    def test_fusion_hot_data(self, enforce):
        from api.routes import fusion

        _assert_gate_denied(lambda: fusion.get_hot_data("a", "b", "c", _req(NO_QUERY), user=NO_QUERY))


class TestFusionHotDataShield:
    def _call(self, policies, user=READER):
        from api.routes import fusion

        repo = MagicMock()
        repo.get_by_identifier.return_value = SimpleNamespace(hot_tier_path="/x")
        hot = MagicMock()
        hot.read_all_as_arrow.return_value = pa.table({"id": [1, 2], "ssn": ["111", "222"]})
        resolver = MagicMock(side_effect=policies)
        with patch.object(fusion, "get_repository", return_value=repo), \
             patch.object(fusion, "FusionHotTier", return_value=hot), \
             patch("core.data_policies.principal.resolver_for_user", return_value=resolver):
            resp = fusion.get_hot_data("a", "b", "c", _req(user), user=user)
        return resp, resolver

    def test_masks_and_row_filters_apply(self, monkeypatch):
        monkeypatch.setattr(core_gate, "gate_mode", lambda: "enforce")
        mask = MaskingDirective(table="a.b.c", column="ssn", function="redact", config={}, matched_policy="p")
        resp, resolver = self._call(lambda t: {"a.b.c": TablePolicy(("id = 1",), (mask,))})
        assert resolver.call_args.args[0] == frozenset({"a.b.c"})
        table = pa.ipc.open_stream(resp.body).read_all()
        assert table.column("id").to_pylist() == [1]
        assert table.column("ssn").to_pylist() != ["111"]

    def test_denied_by_shield(self, monkeypatch):
        monkeypatch.setattr(core_gate, "gate_mode", lambda: "enforce")

        def deny(tables):
            raise PermissionError("Access denied to table(s): a.b.c.")

        with pytest.raises(HTTPException) as exc:
            self._call(deny)
        assert exc.value.status_code == 403


class TestSchedulerCreateTime:
    @pytest.fixture(autouse=True)
    def _auth_on(self):
        with patch("api.routes.scheduler.is_auth_enabled", return_value=True):
            yield

    @pytest.mark.parametrize("job_type,config", [
        ("query", {"sql": "SELECT 1"}),
        ("script", {"language": "sql", "code": "SELECT 1"}),
        ("script", {"code": "SELECT 1"}),
    ])
    def test_lake_reading_jobs_need_the_gate(self, enforce, job_type, config):
        from api.routes.scheduler import require_owner_lake_read
        from models.scheduler import JobType

        _assert_gate_denied(lambda: require_owner_lake_read(JobType(job_type), config, NO_QUERY))
        require_owner_lake_read(JobType(job_type), config, READER)

    def test_ingestion_is_not_a_lake_read(self, enforce):
        from api.routes.scheduler import require_owner_lake_read
        from models.scheduler import JobType

        require_owner_lake_read(JobType.INGESTION, {"source_type": "api"}, NO_QUERY)

    def test_create_route_calls_it(self, enforce):
        from api.routes import scheduler
        from models.scheduler import JobCreate, JobType

        repo = MagicMock()
        repo.validate_cron.return_value = (True, None)
        job = JobCreate(name="j", job_type=JobType.QUERY, cron_expression="0 * * * *",
                        config={"sql": "SELECT 1"})
        with patch.object(scheduler, "get_repository", return_value=repo):
            _assert_gate_denied(lambda: scheduler.create_job(job, user=NO_QUERY))
        repo.create_job.assert_not_called()


class TestOwnerRunTime:
    """The owner resolver applies the gate as the OWNER at run time."""

    def test_enforce_refuses_owner_without_query_access(self, enforce):
        from core.data_policies.principal import resolver_for_owner

        resolver = resolver_for_owner(NO_QUERY.id, load_user=lambda _id: _owner(NO_QUERY), lake_gate=True)
        with patch("config.settings.is_feature_enabled", return_value=False), \
             pytest.raises(PermissionError, match="(?i)query access"):
            resolver(frozenset({"c.n.t"}))

    def test_enforce_allows_reader_owner(self, enforce):
        from core.data_policies.principal import resolver_for_owner

        resolver = resolver_for_owner(READER.id, load_user=lambda _id: _owner(READER), lake_gate=True)
        with patch("config.settings.is_feature_enabled", return_value=False):
            assert resolver(frozenset({"c.n.t"})) == {}

    def test_enforce_refuses_missing_owner(self, enforce):
        from core.data_policies.principal import resolver_for_owner

        with patch("config.settings.is_feature_enabled", return_value=False), \
             pytest.raises(PermissionError):
            resolver_for_owner(None, lake_gate=True)(frozenset({"c.n.t"}))

    def test_audit_allows_and_off_skips_owner_load(self, monkeypatch):
        from core.data_policies.principal import resolver_for_owner

        monkeypatch.setattr(core_gate, "gate_mode", lambda: "audit")
        monkeypatch.setattr(core_gate, "_record_would_deny", lambda engine: None)
        with patch("config.settings.is_feature_enabled", return_value=False):
            assert resolver_for_owner(NO_QUERY.id, load_user=lambda _id: _owner(NO_QUERY), lake_gate=True)(
                frozenset({"c.n.t"})) == {}
            monkeypatch.setattr(core_gate, "gate_mode", lambda: "off")
            loader = MagicMock()
            assert resolver_for_owner(NO_QUERY.id, load_user=loader, lake_gate=True)(
                frozenset({"c.n.t"})) == {}
            loader.assert_not_called()

    def test_table_less_sql_is_not_a_lake_read(self, enforce):
        from core.data_policies.principal import resolver_for_owner

        assert resolver_for_owner(None, lake_gate=True)(frozenset()) == {}

    @pytest.mark.parametrize("executor", ["query", "sql_script", "feature_build"])
    def test_job_executors_use_the_gated_owner_resolver(self, executor):
        from core.scheduler import executors

        seen = {}

        def fake_owner_resolver(owner_id, **kwargs):
            seen.update(kwargs)
            return MagicMock(return_value={})

        job = SimpleNamespace(id=uuid4(), name="j", owner_id=uuid4(), config={
            "sql": "SELECT 1", "dataset_id": str(uuid4())})
        with patch("core.data_policies.principal.resolver_for_owner", side_effect=fake_owner_resolver), \
             patch("core.catalog.Catalog"), \
             patch("core.query.query_sql", return_value=pa.table({"a": [1]})), \
             patch("core.feature_dataset_builder.execute_build", return_value={"success": True}), \
             patch("core.features_repository.FeaturesRepository"), \
             patch("config.settings.get_app_db_uri", return_value="pg://x"):
            if executor == "query":
                executors.execute_query_job(job)
            elif executor == "sql_script":
                executors._execute_sql_script("SELECT 1", {}, owner_id=job.owner_id)
            else:
                executors.execute_feature_dataset_build_job(job)
        assert seen.get("lake_gate") is True

    def test_inline_feature_build_uses_the_gated_owner_resolver(self):
        from api.routes import feature_datasets as fd

        seen = {}

        def fake_owner_resolver(owner_id, **kwargs):
            seen.update(kwargs)
            return MagicMock()

        with patch("core.data_policies.principal.resolver_for_owner", side_effect=fake_owner_resolver), \
             patch.object(fd, "execute_build"), patch.object(fd, "get_catalog"), \
             patch.object(fd, "get_repository"), \
             patch("api.middleware.auth.is_auth_enabled", return_value=True):
            fd._run_inline(str(uuid4()), 60, False, uuid4())
        assert seen.get("lake_gate") is True
