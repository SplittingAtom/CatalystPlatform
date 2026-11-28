"""Unit tests for api/routes/data_policies.py — Data Policies admin API routes."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api.routes.data_policies import (
    _check_feature_enabled,
    _get_auth_token,
    router,
)
from core.data_policies.models import (
    AuditEntry,
    AuditLogResponse,
    DataPolicy,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_request(*, is_super_admin=True, auth_header=None, user=True):
    """Build a mock Request with optional user and auth header."""
    req = MagicMock()
    if user:
        req.state.user = SimpleNamespace(is_super_admin=is_super_admin)
    else:
        req.state = SimpleNamespace()  # no .user attribute
    req.headers = {}
    if auth_header:
        req.headers["Authorization"] = auth_header
    return req


POLICY_DICT = {
    "id": "p-1",
    "name": "test policy",
    "policy_type": "access",
    "catalog_pattern": "*",
    "namespace_pattern": "*",
    "table_pattern": "*",
    "effect": "deny",
    "priority": 0,
    "is_enabled": True,
}

AUDIT_RESPONSE = AuditLogResponse(
    entries=[
        AuditEntry(
            id=1,
            user_id="u-1",
            effect="allow",
            evaluated_at="2025-01-01T00:00:00",
        )
    ],
    total=1,
    limit=100,
    offset=0,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def app():
    """FastAPI app with the data_policies router mounted."""
    application = FastAPI()
    application.include_router(router)
    return application


@pytest.fixture()
def admin_client(app):
    """TestClient with super_admin user and feature flag enabled."""

    @app.middleware("http")
    async def inject_super_admin(request, call_next):
        request.state.user = SimpleNamespace(is_super_admin=True)
        return await call_next(request)

    with patch("api.routes.data_policies.is_feature_enabled", return_value=True):
        yield TestClient(app)


# ===========================================================================
# Helper functions
# ===========================================================================


class TestGetAuthToken:
    def test_extracts_bearer_token(self):
        req = _make_request(auth_header="Bearer my-jwt-token")
        assert _get_auth_token(req) == "my-jwt-token"

    def test_returns_none_without_header(self):
        req = _make_request()
        assert _get_auth_token(req) is None

    def test_returns_none_for_non_bearer(self):
        req = _make_request(auth_header="Basic abc123")
        assert _get_auth_token(req) is None

    def test_returns_none_for_empty_header(self):
        req = _make_request(auth_header="")
        assert _get_auth_token(req) is None


class TestCheckFeatureEnabled:
    def test_passes_when_enabled(self):
        with patch("api.routes.data_policies.is_feature_enabled", return_value=True):
            _check_feature_enabled()  # should not raise

    def test_raises_404_when_disabled(self):
        with patch("api.routes.data_policies.is_feature_enabled", return_value=False):
            with pytest.raises(HTTPException) as exc_info:
                _check_feature_enabled()
            assert exc_info.value.status_code == 404
            assert "not enabled" in exc_info.value.detail


# ===========================================================================
# Route: GET /data-policies (list_policies)
# ===========================================================================


class TestListPolicies:
    def test_returns_policies(self, admin_client):
        policy = DataPolicy(**POLICY_DICT)
        mock_client = MagicMock()
        mock_client.list_policies.return_value = [policy]

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            resp = admin_client.get("/data-policies")

        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["policies"][0]["id"] == "p-1"

    def test_returns_empty_list(self, admin_client):
        mock_client = MagicMock()
        mock_client.list_policies.return_value = []

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            resp = admin_client.get("/data-policies")

        assert resp.status_code == 200
        assert resp.json()["total"] == 0

    def test_returns_502_on_shield_error(self, admin_client):
        mock_client = MagicMock()
        mock_client.list_policies.side_effect = RuntimeError("connection refused")

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            resp = admin_client.get("/data-policies")

        assert resp.status_code == 502

    def test_feature_flag_disabled_returns_404(self, app):
        @app.middleware("http")
        async def inject_user(request, call_next):
            request.state.user = SimpleNamespace(is_super_admin=True)
            return await call_next(request)

        with patch("api.routes.data_policies.is_feature_enabled", return_value=False):
            client = TestClient(app)
            resp = client.get("/data-policies")

        assert resp.status_code == 404


# ===========================================================================
# Route: POST /data-policies (create_policy)
# ===========================================================================


class TestCreatePolicy:
    def test_creates_policy(self, admin_client):
        policy = DataPolicy(**POLICY_DICT)
        mock_client = MagicMock()
        mock_client.create_policy.return_value = policy

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            resp = admin_client.post(
                "/data-policies",
                json={"name": "test policy"},
            )

        assert resp.status_code == 201
        assert resp.json()["id"] == "p-1"

    def test_returns_502_on_shield_error(self, admin_client):
        mock_client = MagicMock()
        mock_client.create_policy.side_effect = RuntimeError("timeout")

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            resp = admin_client.post(
                "/data-policies",
                json={"name": "test"},
            )

        assert resp.status_code == 502

    def test_validates_request_body(self, admin_client):
        with patch("api.routes.data_policies.get_shield_client"):
            resp = admin_client.post("/data-policies", json={"name": ""})

        assert resp.status_code == 422


# ===========================================================================
# Route: GET /data-policies/audit
# ===========================================================================


class TestGetAuditLog:
    def test_returns_audit_log(self, admin_client):
        mock_client = MagicMock()
        mock_client.get_audit_log.return_value = AUDIT_RESPONSE

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            resp = admin_client.get("/data-policies/audit")

        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert len(body["entries"]) == 1

    def test_passes_query_params(self, admin_client):
        mock_client = MagicMock()
        mock_client.get_audit_log.return_value = AUDIT_RESPONSE

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            admin_client.get(
                "/data-policies/audit",
                params={"user_id": "u-1", "table": "c.n.t", "limit": 10, "offset": 5},
            )

        call_kwargs = mock_client.get_audit_log.call_args[1]
        assert call_kwargs["user_id"] == "u-1"
        assert call_kwargs["table_identifier"] == "c.n.t"
        assert call_kwargs["limit"] == 10
        assert call_kwargs["offset"] == 5

    def test_returns_502_on_shield_error(self, admin_client):
        mock_client = MagicMock()
        mock_client.get_audit_log.side_effect = RuntimeError("boom")

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            resp = admin_client.get("/data-policies/audit")

        assert resp.status_code == 502


# ===========================================================================
# Route: POST /data-policies/cache/invalidate
# ===========================================================================


class TestInvalidateCache:
    def test_returns_204(self, admin_client):
        mock_client = MagicMock()

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            resp = admin_client.post("/data-policies/cache/invalidate")

        assert resp.status_code == 204
        mock_client.invalidate_cache.assert_called_once()

    def test_returns_502_on_shield_error(self, admin_client):
        mock_client = MagicMock()
        mock_client.invalidate_cache.side_effect = RuntimeError("failed")

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            resp = admin_client.post("/data-policies/cache/invalidate")

        assert resp.status_code == 502


# ===========================================================================
# Route: GET /data-policies/{policy_id}
# ===========================================================================


class TestGetPolicy:
    def test_returns_policy(self, admin_client):
        policy = DataPolicy(**POLICY_DICT)
        mock_client = MagicMock()
        mock_client.get_policy.return_value = policy

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            resp = admin_client.get("/data-policies/p-1")

        assert resp.status_code == 200
        assert resp.json()["id"] == "p-1"

    def test_passes_policy_id(self, admin_client):
        policy = DataPolicy(**POLICY_DICT)
        mock_client = MagicMock()
        mock_client.get_policy.return_value = policy

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            admin_client.get("/data-policies/p-42")

        mock_client.get_policy.assert_called_once_with("p-42", auth_token=None)

    def test_returns_502_on_shield_error(self, admin_client):
        mock_client = MagicMock()
        mock_client.get_policy.side_effect = RuntimeError("not found")

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            resp = admin_client.get("/data-policies/p-1")

        assert resp.status_code == 502


# ===========================================================================
# Route: PUT /data-policies/{policy_id}
# ===========================================================================


class TestUpdatePolicy:
    def test_returns_updated_policy(self, admin_client):
        policy = DataPolicy(**POLICY_DICT)
        mock_client = MagicMock()
        mock_client.update_policy.return_value = policy

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            resp = admin_client.put(
                "/data-policies/p-1",
                json={"name": "updated"},
            )

        assert resp.status_code == 200
        assert resp.json()["id"] == "p-1"

    def test_returns_502_on_shield_error(self, admin_client):
        mock_client = MagicMock()
        mock_client.update_policy.side_effect = RuntimeError("error")

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            resp = admin_client.put(
                "/data-policies/p-1",
                json={"name": "updated"},
            )

        assert resp.status_code == 502


# ===========================================================================
# Route: DELETE /data-policies/{policy_id}
# ===========================================================================


class TestDeletePolicy:
    def test_returns_204(self, admin_client):
        mock_client = MagicMock()

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            resp = admin_client.delete("/data-policies/p-1")

        assert resp.status_code == 204
        mock_client.delete_policy.assert_called_once()

    def test_passes_policy_id(self, admin_client):
        mock_client = MagicMock()

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            admin_client.delete("/data-policies/p-99")

        mock_client.delete_policy.assert_called_once_with("p-99", auth_token=None)

    def test_returns_502_on_shield_error(self, admin_client):
        mock_client = MagicMock()
        mock_client.delete_policy.side_effect = RuntimeError("error")

        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client):
            resp = admin_client.delete("/data-policies/p-1")

        assert resp.status_code == 502


# ===========================================================================
# Auth token forwarding
# ===========================================================================


class TestAuthTokenForwarding:
    def test_forwards_bearer_token_to_shield(self, app):
        @app.middleware("http")
        async def inject_user(request, call_next):
            request.state.user = SimpleNamespace(is_super_admin=True)
            return await call_next(request)

        policy = DataPolicy(**POLICY_DICT)
        mock_client = MagicMock()
        mock_client.list_policies.return_value = [policy]

        with (
            patch("api.routes.data_policies.is_feature_enabled", return_value=True),
            patch("api.routes.data_policies.get_shield_client", return_value=mock_client),
        ):
            client = TestClient(app)
            client.get(
                "/data-policies",
                headers={"Authorization": "Bearer my-jwt"},
            )

        mock_client.list_policies.assert_called_once_with(auth_token="my-jwt")


# ===========================================================================
# CAT-95: column validation against the table schema
# ===========================================================================

_SCHEMA_TABLES = ["sales.raw.orders"]
_SCHEMA = {"sales.raw.orders": ["order_id", "product"]}


def _schema_access():
    return _SCHEMA_TABLES, lambda ident: _SCHEMA[ident]


_ROW_FILTER_BODY = {
    "name": "rf", "policy_type": "row_filter",
    "catalog_pattern": "sales", "namespace_pattern": "raw", "table_pattern": "orders",
    "filter_expression": "region = 'EMEA'", "user_ids": [],
}


class TestPolicyColumnValidation:
    def test_create_rejects_missing_column_with_400(self, admin_client):
        mock_client = MagicMock()
        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client), \
             patch("api.routes.data_policies._schema_access", _schema_access):
            resp = admin_client.post("/data-policies", json=_ROW_FILTER_BODY)
        assert resp.status_code == 400
        assert "region" in resp.json()["detail"]
        assert "sales.raw.orders" in resp.json()["detail"]
        mock_client.create_policy.assert_not_called()

    def test_create_accepts_valid_column(self, admin_client):
        mock_client = MagicMock()
        mock_client.create_policy.return_value = DataPolicy(**POLICY_DICT)
        body = {**_ROW_FILTER_BODY, "filter_expression": "product = 'x'"}
        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client), \
             patch("api.routes.data_policies._schema_access", _schema_access):
            resp = admin_client.post("/data-policies", json=body)
        assert resp.status_code == 201

    def test_create_masking_missing_column_400(self, admin_client):
        body = {"name": "m", "policy_type": "masking", "catalog_pattern": "sales",
                "namespace_pattern": "raw", "table_pattern": "orders",
                "masking_columns": ["ssn"], "masking_function": "redact"}
        with patch("api.routes.data_policies.get_shield_client", return_value=MagicMock()), \
             patch("api.routes.data_policies._schema_access", _schema_access):
            resp = admin_client.post("/data-policies", json=body)
        assert resp.status_code == 400
        assert "ssn" in resp.json()["detail"]

    def test_create_disabled_policy_not_validated(self, admin_client):
        mock_client = MagicMock()
        mock_client.create_policy.return_value = DataPolicy(**POLICY_DICT)
        body = {**_ROW_FILTER_BODY, "is_enabled": False}
        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client), \
             patch("api.routes.data_policies._schema_access", _schema_access):
            resp = admin_client.post("/data-policies", json=body)
        assert resp.status_code == 201

    def test_catalog_unavailable_is_503_not_silent(self, admin_client):
        def boom():
            raise RuntimeError("catalog down")
        with patch("api.routes.data_policies.get_shield_client", return_value=MagicMock()), \
             patch("api.routes.data_policies._schema_access", boom):
            resp = admin_client.post("/data-policies", json=_ROW_FILTER_BODY)
        assert resp.status_code == 503

    def test_update_filter_to_missing_column_rejected(self, admin_client):
        existing = DataPolicy(**{**POLICY_DICT, "policy_type": "row_filter", "effect": "allow",
                                 "catalog_pattern": "sales", "namespace_pattern": "raw",
                                 "table_pattern": "orders", "filter_expression": "product = 'x'"})
        mock_client = MagicMock()
        mock_client.get_policy.return_value = existing
        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client), \
             patch("api.routes.data_policies._schema_access", _schema_access):
            resp = admin_client.put("/data-policies/p-1", json={"filter_expression": "region = 'x'"})
        assert resp.status_code == 400
        mock_client.update_policy.assert_not_called()

    def test_disabling_broken_policy_is_allowed(self, admin_client):
        existing = DataPolicy(**{**POLICY_DICT, "policy_type": "row_filter", "effect": "allow",
                                 "catalog_pattern": "sales", "namespace_pattern": "raw",
                                 "table_pattern": "orders", "filter_expression": "region = 'x'"})
        mock_client = MagicMock()
        mock_client.get_policy.return_value = existing
        mock_client.update_policy.return_value = existing
        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client), \
             patch("api.routes.data_policies._schema_access", _schema_access):
            resp = admin_client.put("/data-policies/p-1", json={"is_enabled": False})
        assert resp.status_code == 200
        mock_client.update_policy.assert_called_once()

    def test_unrelated_update_does_not_validate(self, admin_client):
        mock_client = MagicMock()
        mock_client.update_policy.return_value = DataPolicy(**POLICY_DICT)
        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client), \
             patch("api.routes.data_policies._schema_access", side_effect=AssertionError):
            resp = admin_client.put("/data-policies/p-1", json={"name": "renamed"})
        assert resp.status_code == 200
        mock_client.get_policy.assert_not_called()


class TestPolicySchemaHealth:
    def test_lists_stale_policies(self, admin_client):
        broken = DataPolicy(**{**POLICY_DICT, "id": "p-bad", "policy_type": "row_filter",
                               "effect": "allow", "catalog_pattern": "sales",
                               "namespace_pattern": "raw", "table_pattern": "orders",
                               "filter_expression": "region = 'x'"})
        fine = DataPolicy(**POLICY_DICT)
        mock_client = MagicMock()
        mock_client.list_policies.return_value = [broken, fine]
        with patch("api.routes.data_policies.get_shield_client", return_value=mock_client), \
             patch("api.routes.data_policies._schema_access", _schema_access):
            resp = admin_client.get("/data-policies/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["healthy"] is False
        assert body["policies_checked"] == 2
        assert [s["policy_id"] for s in body["stale_policies"]] == ["p-bad"]
        assert body["stale_policies"][0]["problems"] == {"sales.raw.orders": ["region"]}
