"""M2: entity context and dataset download read through the caller's Shield.

* get_entity_context(policy_resolver=...) applies deny / masks / row filters
  (row-filter columns are scanned even when they are not features).
* GET /features/training-datasets/{id}/download reads the output table with
  query_sql as the caller (policy_resolver), never raw query_table.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pyarrow as pa
import pytest
from fastapi import HTTPException

import core.lake_read_gate as core_gate
from core.data_policies.enforcement import TablePolicy
from core.data_policies.models import MaskingDirective
from core.feature_context import get_entity_context
from models.auth import AccessLevel, CurrentUser, PermissionMatrix
from tests.unit.test_feature_context import _add_view, env  # noqa: F401

TABLE = "cat.ns.behavior"
DAY = 86_400


def _seed(sql_catalog):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    table = sql_catalog.create_table(TABLE, schema=pa.schema([
        ("customer_id", pa.int32()), ("event_ts", pa.timestamp("us")),
        ("spend", pa.int64()), ("region", pa.string()),
    ]))
    table.append(pa.table({
        "customer_id": pa.array([1, 2], pa.int32()),
        "event_ts": pa.array([now - timedelta(days=1)] * 2, pa.timestamp("us")),
        "spend": pa.array([99, 55], pa.int64()),
        "region": ["EU", "US"],
    }))


def _mask(column):
    return MaskingDirective(table=TABLE, column=column, function="redact", config={}, matched_policy="p")


class TestEntityContext:
    def _ctx(self, env, resolver, key):
        catalog, sql_catalog, repo = env
        _seed(sql_catalog)
        _add_view(repo, "behavior", TABLE, "event_ts", ["spend"], ttl_seconds=90 * DAY)
        return get_entity_context(catalog, repo, "customer", {"customer_id": key},
                                  policy_resolver=resolver)

    def test_mask_applies(self, env):
        out = self._ctx(env, lambda t: {TABLE: TablePolicy((), (_mask("spend"),))}, 1)
        assert out["views"][0]["values"]["spend"] != 99

    def test_row_filter_on_a_non_feature_column_hides_the_entity(self, env):
        out = self._ctx(env, lambda t: {TABLE: TablePolicy(("region = 'EU'",), ())}, 2)
        assert out["views"][0]["values"] == {"spend": None}
        assert out["views"][0]["event_time"] is None

    def test_row_filter_keeps_visible_rows(self, env):
        out = self._ctx(env, lambda t: {TABLE: TablePolicy(("region = 'EU'",), ())}, 1)
        assert out["views"][0]["values"] == {"spend": 99}

    def test_deny_raises(self, env):
        def deny(tables):
            raise PermissionError("Access denied to table(s): cat.ns.behavior.")

        with pytest.raises(PermissionError):
            self._ctx(env, deny, 1)

    def test_resolver_sees_the_view_table(self, env):
        seen = []
        self._ctx(env, lambda t: seen.append(t) or {}, 1)
        assert seen == [frozenset({TABLE})]


def _user():
    return CurrentUser(id=uuid4(), email="u@x.io", is_super_admin=False,
                       effective_permissions=PermissionMatrix({
                           "query": AccessLevel.READER, "features": AccessLevel.READER}))


def _req(user):
    return SimpleNamespace(state=SimpleNamespace(user=user), headers={}, client=None)


@pytest.fixture
def audit(monkeypatch):
    monkeypatch.setattr(core_gate, "gate_mode", lambda: "audit")


class TestEntityContextRoute:
    def test_route_passes_the_callers_resolver(self, audit):
        from api.routes import features

        user = _user()
        repo = MagicMock()
        repo.list_views.return_value = []
        with patch.object(features, "get_repository", return_value=repo), \
             patch.object(features, "get_catalog"), \
             patch("core.feature_context.get_entity_context", return_value={"ok": 1}) as ctx:
            features.entity_context("customer", {"keys": {"id": 1}}, _req(user), user=user)
        assert ctx.call_args.kwargs["policy_resolver"].viewer.user_id == str(user.id)

    def test_route_maps_deny_to_403(self, audit):
        from api.routes import features

        user = _user()
        repo = MagicMock()
        repo.list_views.return_value = []
        with patch.object(features, "get_repository", return_value=repo), \
             patch.object(features, "get_catalog"), \
             patch("core.feature_context.get_entity_context", side_effect=PermissionError("denied")), \
             pytest.raises(HTTPException) as exc:
            features.entity_context("customer", {"keys": {"id": 1}}, _req(user), user=user)
        assert exc.value.status_code == 403


class TestDownload:
    def _call(self, output=None, limit=10, offset=0):
        from api.routes import feature_datasets as fd

        user = _user()
        repo = MagicMock()
        repo.get_dataset.return_value = {
            "status": "ready", "output": output or {"namespace": "cat.ns", "table": "out"}}
        with patch.object(fd, "get_repository", return_value=repo), \
             patch.object(fd, "get_catalog"), \
             patch("core.query.query_sql", return_value=pa.table({"a": [1]})) as q, \
             patch("core.query.query_table") as raw:
            out = fd.download_training_dataset(uuid4(), _req(user), limit=limit, offset=offset, user=user)
        return out, q, raw, user

    def test_reads_through_shield_as_the_caller(self, audit):
        out, q, raw, user = self._call(limit=5, offset=10)
        raw.assert_not_called()
        sql = q.call_args.args[1]
        assert sql == "SELECT * FROM cat.ns.out LIMIT 5 OFFSET 10"
        assert q.call_args.kwargs["policy_resolver"].viewer.user_id == str(user.id)
        assert out["row_count"] == 1

    def test_rejects_a_malformed_output_identifier(self, audit):
        with pytest.raises(HTTPException) as exc:
            self._call(output={"namespace": "cat.ns", "table": "out; DROP"})
        assert exc.value.status_code == 409

    def test_deny_maps_to_403(self, audit):
        from api.routes import feature_datasets as fd

        user = _user()
        repo = MagicMock()
        repo.get_dataset.return_value = {"status": "ready", "output": {"namespace": "cat.ns", "table": "out"}}
        with patch.object(fd, "get_repository", return_value=repo), patch.object(fd, "get_catalog"), \
             patch("core.query.query_sql", side_effect=PermissionError("Access denied")), \
             pytest.raises(HTTPException) as exc:
            fd.download_training_dataset(uuid4(), _req(user), limit=1, offset=0, user=user)
        assert exc.value.status_code == 403
