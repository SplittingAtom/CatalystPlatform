"""Unit tests for api/routes/data_policies.py — Data Policies admin API routes."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api.routes.data_policies import (
    _check_feature_enabled,
    _get_auth_token,
    _require_super_admin,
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


class TestRequireSuperAdmin:
    def test_passes_for_super_admin(self):
        req = _make_request(is_super_admin=True)
        _require_super_admin(req)  # should not raise

    def test_raises_403_for_non_admin(self):
        req = _make_request(is_super_admin=False)
        with pytest.raises(HTTPException) as exc_info:
            _require_super_admin(req)
        assert exc_info.value.status_code == 403

    def test_raises_403_when_no_user(self):
        req = _make_request(user=False)
        with pytest.raises(HTTPException) as exc_info:
            _require_super_admin(req)
        assert exc_info.value.status_code == 403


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
