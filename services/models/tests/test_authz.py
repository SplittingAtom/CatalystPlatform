"""AC-2 (f1e1df9d): JWT and service-account auth paths enforced."""

from .conftest import VALID_JWT, VALID_SK


class TestUnauthenticated:
    def test_models_requires_auth(self, client):
        assert client.get("/models").status_code == 401

    def test_usage_requires_auth(self, client):
        assert client.get("/usage").status_code == 401

    def test_healthz_is_public(self, client):
        resp = client.get("/healthz")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"


class TestJwtPath:
    def test_valid_jwt_reads_catalog(self, client):
        resp = client.get("/models", headers={"Authorization": f"Bearer {VALID_JWT}"})
        assert resp.status_code == 200
        body = resp.json()
        aliases = {a["alias"]: a for a in body["aliases"]}
        assert set(aliases) == {
            "catalyst/fast", "catalyst/reasoning", "catalyst/code", "catalyst/embed",
        }
        assert aliases["catalyst/fast"]["backing_model"] == "gpt-oss:20b-cloud"
        assert aliases["catalyst/fast"]["available"] is True
        assert aliases["catalyst/embed"]["available"] is False
        assert aliases["catalyst/embed"]["backing_model"] is None
        assert body["passthrough"] is True
        assert body["gateway"]["healthy"] is True

    def test_valid_jwt_reads_usage_stub(self, client):
        resp = client.get("/usage", headers={"Authorization": f"Bearer {VALID_JWT}"})
        assert resp.status_code == 200
        assert resp.json()["available"] is False

    def test_invalid_jwt_rejected(self, client):
        resp = client.get("/models", headers={"Authorization": "Bearer forged-token"})
        assert resp.status_code == 401


class TestServiceAccountPath:
    def test_valid_service_key_reads_catalog(self, client):
        resp = client.get("/models", headers={"X-API-Key": VALID_SK})
        assert resp.status_code == 200
        assert len(resp.json()["aliases"]) == 4

    def test_invalid_service_key_rejected(self, client):
        resp = client.get("/models", headers={"X-API-Key": "sk_live_wrong"})
        assert resp.status_code == 401
