"""H3: Feature Store preview and builds apply Shield masks and row filters.

Preview runs as the requesting user; builds (scheduler worker or inline) run
as the dataset owner, resolved at run time. Pinned relations get random
names, and the spine SQL must be a single statement.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import duckdb
import pytest

from core.data_policies.enforcement import TablePolicy
from core.data_policies.models import MaskingDirective
from core.feature_dataset_builder import DatasetBuildError, execute_build, preview_dataset
from core.feature_snapshot_pins import register_pinned_tables, resolve_pins
from tests.unit.test_feature_dataset_builder import OUTPUT, REFS, _seed, env  # noqa: F401

LABELS = "cat.ns.labels"
BEHAVIOR = "cat.ns.behavior"
SQL_SPINE = {
    "type": "sql",
    "sql": "SELECT customer_id, label_ts FROM cat.ns.labels",
    "timestamp_column": "label_ts",
}


def _masked_spend(tables):
    """customer 1 only (row filter on labels), spend redacted (mask on behavior)."""
    policies = {
        LABELS: TablePolicy(("customer_id = 1",), ()),
        BEHAVIOR: TablePolicy((), (MaskingDirective(
            table=BEHAVIOR, column="spend", function="redact", config={}, matched_policy="p"),)),
    }
    return {t: p for t, p in policies.items() if t in tables}


def _deny(tables):
    raise PermissionError("Access denied to table(s): cat.ns.behavior.")


class TestPreviewAppliesPolicies:
    def test_masks_and_row_filters(self, env):
        catalog, sql_catalog, repo, _ = env
        _seed(sql_catalog, repo)
        result = preview_dataset(catalog, repo, SQL_SPINE, REFS, limit=10,
                                 policy_resolver=_masked_spend)
        assert result["row_count"] == 1
        assert result["data"]["customer_id"] == [1]
        assert set(result["data"]["spend"]) <= {"***", None}

    def test_denied(self, env):
        catalog, sql_catalog, repo, _ = env
        _seed(sql_catalog, repo)
        with pytest.raises(PermissionError):
            preview_dataset(catalog, repo, SQL_SPINE, REFS, limit=10, policy_resolver=_deny)

    def test_multi_statement_spine_rejected(self, env):
        catalog, sql_catalog, repo, _ = env
        _seed(sql_catalog, repo)
        spine = {**SQL_SPINE, "sql": SQL_SPINE["sql"] + "; SELECT 1"}
        with pytest.raises(Exception) as exc:
            preview_dataset(catalog, repo, spine, REFS, limit=10, policy_resolver=lambda t: {})
        assert "statement" in str(exc.value).lower()


class TestBuildAppliesPolicies:
    def test_output_table_holds_only_policy_applied_rows(self, env):
        catalog, sql_catalog, repo, _ = env
        _seed(sql_catalog, repo)
        dataset_id = repo.add_dataset(SQL_SPINE, REFS, OUTPUT)
        summary = execute_build(dataset_id, catalog, repo, policy_resolver=_masked_spend)
        assert summary["success"] is True, repo.get_dataset(dataset_id)["error_message"]
        landed = sql_catalog.load_table("cat.out.ds1").scan().to_arrow().to_pydict()
        assert landed["customer_id"] == [1]
        assert set(landed["spend"]) <= {"***", None}

    def test_denied_build_fails_honestly(self, env):
        catalog, sql_catalog, repo, _ = env
        _seed(sql_catalog, repo)
        dataset_id = repo.add_dataset(SQL_SPINE, REFS, OUTPUT)
        summary = execute_build(dataset_id, catalog, repo, policy_resolver=_deny)
        assert summary["success"] is False
        assert repo.get_dataset(dataset_id)["status"] == "failed"
        assert "Access denied" in repo.get_dataset(dataset_id)["error_message"]


class TestPinnedRegistration:
    def test_relation_names_are_not_predictable(self, env):
        catalog, sql_catalog, repo, _ = env
        _seed(sql_catalog, repo)
        con = duckdb.connect()
        register_pinned_tables(con, catalog, resolve_pins(catalog, [LABELS]))
        with pytest.raises(duckdb.CatalogException):
            con.execute("SELECT * FROM _pin_cat_ns_labels")
        assert con.execute(f"SELECT count(*) FROM {LABELS}").fetchone()[0] == 2

    def test_pruned_scan_keeps_row_filter_columns(self, env):
        catalog, sql_catalog, repo, _ = env
        _seed(sql_catalog, repo)
        con = duckdb.connect()
        policy = TablePolicy(("customer_id = 2",), ())
        register_pinned_tables(
            con, catalog, resolve_pins(catalog, [BEHAVIOR]),
            selected_columns={BEHAVIOR: ["event_ts", "spend"]},
            policies={BEHAVIOR: policy},
        )
        assert con.execute(f"SELECT spend FROM {BEHAVIOR}").fetchall() == [(50,)]


# ------------------------------------------------- routes and executor ----

def _user():
    from models.auth import AccessLevel, PermissionMatrix

    return SimpleNamespace(id=uuid4(), email="u@x", groups=[], is_super_admin=False,
                           effective_permissions=PermissionMatrix({"query": AccessLevel.READER}))


class TestOwnerPropagation:
    def test_preview_route_passes_the_callers_resolver(self):
        from api.routes import feature_datasets as routes

        user = _user()
        request = SimpleNamespace(state=SimpleNamespace(user=user))
        body = MagicMock()
        body.limit = 5
        result = {"schema": [], "data": {}, "row_count": 0, "warnings": [], "generated_sql": "x"}
        with patch.object(routes, "_prepare_definition"), \
             patch.object(routes, "get_catalog"), patch.object(routes, "get_repository"), \
             patch.object(routes, "preview_dataset", return_value=result) as preview:
            routes.preview(body, request, user)
        resolver = preview.call_args.kwargs["policy_resolver"]
        assert resolver.viewer.user_id == str(user.id)

    def test_executor_builds_as_the_job_owner(self):
        from core.scheduler import executors

        owner_id = uuid4()
        job = SimpleNamespace(id=uuid4(), owner_id=owner_id,
                              config={"dataset_id": "d1", "owner_id": str(uuid4())})
        with patch("core.catalog.Catalog"), \
             patch("core.features_repository.FeaturesRepository"), \
             patch("config.settings.get_app_db_uri", return_value="x"), \
             patch("core.data_policies.principal.resolver_for_owner",
                   return_value="owner-resolver") as owner, \
             patch("core.feature_dataset_builder.execute_build",
                   return_value={"success": True}) as build:
            executors.execute_feature_dataset_build_job(job)
        owner.assert_called_once_with(owner_id, lake_gate=True)  # the job row, never config
        assert build.call_args.kwargs["policy_resolver"] == "owner-resolver"

    def test_regenerate_keeps_the_original_owner(self):
        from api.routes import feature_datasets as routes

        original_owner = uuid4()
        row = {"id": "d1", "name": "ds", "build_job_id": str(uuid4())}
        scheduler_repo = MagicMock()
        scheduler_repo.get_job.return_value = SimpleNamespace(owner_id=original_owner)
        with patch("api.routes.scheduler.get_repository", return_value=scheduler_repo):
            assert routes._dataset_owner_id(row, _user()) == original_owner

    def test_new_dataset_is_owned_by_the_creator(self):
        from api.routes import feature_datasets as routes

        user = _user()
        assert routes._dataset_owner_id({"id": "d1", "build_job_id": None}, user) == user.id
