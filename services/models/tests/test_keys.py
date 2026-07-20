"""WS f8843029: Keys API mint / rotate / revoke + tier limits + internal auth."""

from .conftest import INTERNAL_TOKEN

H = {"X-Internal-Token": INTERNAL_TOKEN}


class TestInternalAuth:
    def test_mint_requires_internal_token(self, client):
        assert client.post("/keys", json={"key_type": "instance"}).status_code == 401

    def test_wrong_internal_token_rejected(self, client):
        r = client.post("/keys", json={"key_type": "instance"},
                        headers={"X-Internal-Token": "nope"})
        assert r.status_code == 401

    def test_user_jwt_does_not_grant_keys_access(self, client):
        from .conftest import VALID_JWT
        r = client.post("/keys", json={"key_type": "instance"},
                        headers={"Authorization": f"Bearer {VALID_JWT}"})
        assert r.status_code == 401


class TestMint:
    def test_instance_key_binding_and_tier(self, client, gateway):
        r = client.post("/keys", headers=H, json={
            "key_type": "instance", "workspace": "sales", "instance_id": "inst-1",
            "owner_id": "u-1", "owner_name": "Alice"})
        assert r.status_code == 201
        body = r.json()
        assert body["key"].startswith("sk-fake-")
        assert (body["tpm_limit"], body["rpm_limit"]) == (200000, 600)  # instance tier
        # binding metadata reached the gateway
        meta = gateway.generated[-1]["metadata"]
        assert meta["workspace"] == "sales" and meta["owner_name"] == "Alice"
        assert meta["key_id"] == body["key_id"]

    def test_service_account_tighter_tier(self, client):
        r = client.post("/keys", headers=H, json={"key_type": "service_account",
                                                   "workspace": "sales"})
        assert r.status_code == 201
        b = r.json()
        assert (b["tpm_limit"], b["rpm_limit"]) == (20000, 60)  # service tier < instance

    def test_unknown_key_type_422(self, client):
        assert client.post("/keys", headers=H, json={"key_type": "bogus"}).status_code == 422


class TestRotate:
    def test_rotate_returns_new_key_and_invalidates_old(self, client, gateway):
        minted = client.post("/keys", headers=H, json={"key_type": "instance"}).json()
        old_key = minted["key"]
        kid = minted["key_id"]
        r = client.post(f"/keys/{kid}/rotate", headers=H)
        assert r.status_code == 200
        assert r.json()["key"] != old_key
        assert r.json()["key_id"] == kid  # stable id
        # the pre-rotation alias was deleted at the gateway
        assert gateway.generated[0]["alias"] in gateway.deleted

    def test_rotate_unknown_key_404(self, client):
        import uuid
        assert client.post(f"/keys/{uuid.uuid4()}/rotate", headers=H).status_code == 404


class TestRevoke:
    def test_revoke_deletes_at_gateway_and_is_idempotent(self, client, gateway):
        kid = client.post("/keys", headers=H, json={"key_type": "instance"}).json()["key_id"]
        assert client.delete(f"/keys/{kid}", headers=H).status_code == 204
        assert len(gateway.deleted) == 1
        # second delete is a no-op (already revoked), still 204
        assert client.delete(f"/keys/{kid}", headers=H).status_code == 204
        assert len(gateway.deleted) == 1

    def test_revoke_unknown_key_404(self, client):
        import uuid
        assert client.delete(f"/keys/{uuid.uuid4()}", headers=H).status_code == 404
