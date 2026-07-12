"""Wire-level tests for the Iceberg REST spec error envelope (CAT-68).

The Iceberg REST spec requires every error body to be a top-level
{"error": {"message", "type", "code"}} object. FastAPI's default handlers
wrap HTTPException detail as {"detail": ...}, so api/error_handlers.py
registers path-scoped handlers that unwrap it for /v1/* routes only.

Covers:
- Spec shape, type string, and code echo for 400 / 401 / 403 / 404 / 409 / 500
- Raw-string 500 paths in iceberg_rest.py come out spec-shaped
- Pydantic validation failures on /v1/* return 400 BadRequestException (not 422)
- Non-/v1 routes keep FastAPI's default {"detail": ...} shape (decision Q1)
"""

from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from api.error_handlers import register_error_handlers
from api.routes import iceberg_rest
from models.iceberg_rest import IcebergErrorResponse


# =============================================================================
# Test app
# =============================================================================


class _EchoBody(BaseModel):
    value: int


def _build_app() -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(iceberg_rest.router)

    @app.get("/v1/_test/forbidden")
    async def _forbidden():
        raise HTTPException(status_code=403, detail="forbidden by policy")

    @app.get("/other/missing")
    async def _other_missing():
        raise HTTPException(status_code=404, detail="nope")

    @app.post("/other/echo")
    async def _other_echo(body: _EchoBody):
        return {"value": body.value}

    return app


@pytest.fixture
def mock_adapter():
    adapter = MagicMock()
    iceberg_rest.set_adapter(adapter)
    yield adapter
    iceberg_rest.set_adapter(None)


@pytest.fixture
def client(mock_adapter):
    with patch("api.routes.iceberg_rest.is_auth_enabled", return_value=False):
        yield TestClient(_build_app())


def assert_spec_error(response, code: int, error_type: str) -> dict:
    """Assert the response body is a spec-shaped Iceberg error envelope."""
    assert response.status_code == code
    body = response.json()
    assert set(body.keys()) == {"error"}, f"expected top-level error only, got {body}"
    error = body["error"]
    assert error["type"] == error_type
    assert error["code"] == code, "error.code must echo the HTTP status"
    assert isinstance(error["message"], str) and error["message"]
    # Must validate against the spec model
    IcebergErrorResponse(**body)
    return body


# =============================================================================
# Spec shape per error class on /v1/* routes
# =============================================================================


class TestSpecShapedErrors:
    def test_409_conflict_create_namespace(self, client, mock_adapter):
        mock_adapter.create_namespace.side_effect = Exception(
            "Namespace already exists"
        )
        resp = client.post(
            "/v1/catalyst/namespaces", json={"namespace": ["sales"]}
        )
        assert_spec_error(resp, 409, "AlreadyExistsException")

    def test_404_drop_missing_namespace(self, client, mock_adapter):
        mock_adapter.drop_namespace.side_effect = ValueError(
            "Namespace not found: sales"
        )
        resp = client.delete("/v1/catalyst/namespaces/sales")
        assert_spec_error(resp, 404, "NoSuchNamespaceException")

    def test_409_drop_non_empty_namespace(self, client, mock_adapter):
        mock_adapter.drop_namespace.side_effect = ValueError(
            "Namespace not empty: sales"
        )
        resp = client.delete("/v1/catalyst/namespaces/sales")
        assert_spec_error(resp, 409, "NamespaceNotEmptyException")

    def test_400_invalid_namespace_component(self, client, mock_adapter):
        # empty component ("bad..name") violates baseline validation in any mode
        resp = client.delete("/v1/catalyst/namespaces/bad..name")
        assert_spec_error(resp, 400, "BadRequestException")

    def test_401_missing_auth_header(self, mock_adapter):
        with patch(
            "api.routes.iceberg_rest.is_auth_enabled", return_value=True
        ):
            client = TestClient(_build_app())
            resp = client.get("/v1/catalyst/namespaces")
        assert_spec_error(resp, 401, "UnauthorizedException")

    def test_403_string_detail_gets_wrapped(self, client):
        """A plain-string HTTPException on /v1/* is wrapped into spec shape."""
        resp = client.get("/v1/_test/forbidden")
        body = assert_spec_error(resp, 403, "ForbiddenException")
        assert "forbidden by policy" in body["error"]["message"]


# =============================================================================
# The four raw-string 500 paths (ac-3)
# =============================================================================


class TestRawString500Paths:
    def test_create_namespace_500(self, client, mock_adapter):
        mock_adapter.create_namespace.side_effect = Exception("boom")
        resp = client.post(
            "/v1/catalyst/namespaces", json={"namespace": ["sales"]}
        )
        assert_spec_error(resp, 500, "InternalServerError")

    def test_drop_namespace_500(self, client, mock_adapter):
        mock_adapter.drop_namespace.side_effect = ValueError("boom")
        resp = client.delete("/v1/catalyst/namespaces/sales")
        assert_spec_error(resp, 500, "InternalServerError")

    def test_rename_table_500(self, client, mock_adapter):
        mock_adapter.rename_table.side_effect = ValueError("boom")
        resp = client.post(
            "/v1/catalyst/tables/rename",
            json={
                "source": {"namespace": ["sales"], "name": "a"},
                "destination": {"namespace": ["sales"], "name": "b"},
            },
        )
        assert_spec_error(resp, 500, "InternalServerError")

    def test_rename_view_500(self, client, mock_adapter):
        mock_adapter.rename_view.side_effect = ValueError("boom")
        resp = client.post(
            "/v1/catalyst/views/rename",
            json={
                "source": {"namespace": ["sales"], "name": "a"},
                "destination": {"namespace": ["sales"], "name": "b"},
            },
        )
        assert_spec_error(resp, 500, "InternalServerError")


# =============================================================================
# Pydantic validation errors on /v1/* → 400 BadRequestException (ac-4)
# =============================================================================


class TestValidationErrors:
    def test_invalid_body_returns_400_not_422(self, client):
        resp = client.post("/v1/catalyst/namespaces", json={})
        body = assert_spec_error(resp, 400, "BadRequestException")
        assert "namespace" in body["error"]["message"]

    def test_wrong_type_body_returns_400(self, client):
        resp = client.post(
            "/v1/catalyst/namespaces", json={"namespace": "not-a-list"}
        )
        assert_spec_error(resp, 400, "BadRequestException")


# =============================================================================
# Non-/v1 routes keep the FastAPI default shape (ac-2)
# =============================================================================


class TestNonIcebergRoutesUnchanged:
    def test_http_exception_keeps_detail_shape(self, client):
        resp = client.get("/other/missing")
        assert resp.status_code == 404
        body = resp.json()
        assert body == {"detail": "nope"}
        assert "error" not in body

    def test_validation_error_keeps_422_shape(self, client):
        resp = client.post("/other/echo", json={})
        assert resp.status_code == 422
        body = resp.json()
        assert "detail" in body
        assert isinstance(body["detail"], list)
