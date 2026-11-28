"""Unit tests for the Iceberg OAuth2 client_credentials shim (CAT-76)."""

import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import jwt as pyjwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import iceberg_oauth, iceberg_rest

SECRET = "unit-test-jwt-secret"


def _decode(token: str) -> dict:
    return pyjwt.decode(
        token, SECRET, algorithms=["HS256"], audience="authenticated"
    )


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(iceberg_oauth.router)
    return TestClient(app)


@pytest.fixture
def signing_secret():
    with patch.object(iceberg_oauth, "_jwt_secret", return_value=SECRET):
        yield


class TestTokenIssuance:
    def test_valid_service_account_key_gets_token(self, client, signing_secret):
        with patch.object(
            iceberg_oauth,
            "validate_client_credentials",
            return_value="svc-account-1",
        ):
            resp = client.post(
                "/v1/oauth/tokens",
                data={
                    "grant_type": "client_credentials",
                    "client_id": "svc",
                    "client_secret": "sk_live_valid",
                },
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["token_type"] == "bearer"
        assert body["expires_in"] == 3600
        payload = _decode(body["access_token"])
        assert payload["sub"] == "svc-account-1"
        assert payload["iss"] == iceberg_oauth.TOKEN_ISSUER
        assert payload["exp"] - payload["iat"] == 3600

    def test_invalid_client_gets_oauth_error_shape(self, client, signing_secret):
        with patch.object(
            iceberg_oauth, "validate_client_credentials", return_value=None
        ):
            resp = client.post(
                "/v1/oauth/tokens",
                data={
                    "grant_type": "client_credentials",
                    "client_secret": "sk_live_wrong",
                },
            )

        assert resp.status_code == 401
        body = resp.json()
        assert body["error"] == "invalid_client"
        assert "error_description" in body
        assert "detail" not in body

    def test_unsupported_grant_type(self, client):
        resp = client.post(
            "/v1/oauth/tokens", data={"grant_type": "password"}
        )
        assert resp.status_code == 400
        assert resp.json()["error"] == "unsupported_grant_type"

    def test_missing_secret_is_invalid_request(self, client):
        resp = client.post(
            "/v1/oauth/tokens", data={"grant_type": "client_credentials"}
        )
        assert resp.status_code == 400
        assert resp.json()["error"] == "invalid_request"

    def test_non_service_account_secret_rejected(self, client):
        # validate_client_credentials itself refuses non-sk_live_ secrets
        assert (
            iceberg_oauth.validate_client_credentials("id", "pk_live_nope")
            is None
        )


class TestMintedTokenAcceptance:
    """The minted token must pass verify_iceberg_auth on /v1/* routes."""

    @staticmethod
    def _supabase_stub():
        def validate_token_sync(token):
            try:
                return pyjwt.decode(
                    token, SECRET, algorithms=["HS256"], audience="authenticated"
                )
            except pyjwt.PyJWTError:
                return None

        return SimpleNamespace(validate_token_sync=validate_token_sync)

    def _app(self):
        app = FastAPI()
        from api.error_handlers import register_error_handlers

        register_error_handlers(app)
        app.include_router(iceberg_rest.router)
        return app

    def test_minted_token_accepted(self):
        from models.iceberg_rest import ListNamespacesResponse

        token = iceberg_oauth.mint_token("svc-1", SECRET, key_prefix="sk_live_abcd1234")
        mock_adapter = MagicMock()
        mock_adapter.list_namespaces.return_value = ListNamespacesResponse(
            namespaces=[["conf", "ns"]]
        )
        iceberg_rest.set_adapter(mock_adapter)
        try:
            with patch(
                "api.routes.iceberg_rest.is_auth_enabled", return_value=True
            ), patch(
                "api.middleware.auth.get_supabase_client",
                return_value=self._supabase_stub(),
            ):
                client = TestClient(self._app())
                resp = client.get(
                    "/v1/catalyst/namespaces",
                    headers={"Authorization": f"Bearer {token}"},
                )
            assert resp.status_code != 401
        finally:
            iceberg_rest.set_adapter(None)

    def test_expired_token_gets_spec_shaped_401(self):
        now = int(time.time())
        expired = pyjwt.encode(
            {
                "sub": "svc-1",
                "aud": "authenticated",
                "iat": now - 7200,
                "exp": now - 3600,
            },
            SECRET,
            algorithm="HS256",
        )
        with patch(
            "api.routes.iceberg_rest.is_auth_enabled", return_value=True
        ), patch(
            "api.middleware.auth.get_supabase_client",
            return_value=self._supabase_stub(),
        ):
            client = TestClient(self._app())
            resp = client.get(
                "/v1/catalyst/namespaces",
                headers={"Authorization": f"Bearer {expired}"},
            )

        assert resp.status_code == 401
        body = resp.json()
        assert set(body.keys()) == {"error"}
        assert body["error"]["type"] == "UnauthorizedException"
        assert body["error"]["code"] == 401


class TestConfigDiscoveryPublic:
    """Decision Q5: /v1/config and the token endpoint bypass AuthMiddleware."""

    def test_public_endpoints_include_iceberg_discovery(self):
        from api.middleware.auth import is_public_endpoint

        assert is_public_endpoint("/v1/config")
        assert is_public_endpoint("/v1/oauth/tokens")
        # but the rest of /v1 stays protected
        assert not is_public_endpoint("/v1/catalyst/namespaces")

    def test_config_advertises_oauth_deprecation(self):
        from core.iceberg_rest_adapter import IcebergRestAdapter

        adapter = IcebergRestAdapter(catalog=MagicMock())
        config = adapter.get_config()
        assert config.overrides["oauth2-token-endpoint-deprecated"] == "true"
        assert "POST /v1/oauth/tokens" in config.endpoints
