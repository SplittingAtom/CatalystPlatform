"""H1 interim (CAT-81): JWT/user callers get S3 keys from the Iceberg REST
table routes only when they pass the lake-read gate (current mode) AND Shield
reports no deny, mask or row filter for that table for them. Otherwise the
response carries metadata without credentials (S3 then 403s, correctly).

Service accounts keep receiving keys: sk_live_ keys (rust-flight's
flight-rust-catalog) and Iceberg OAuth tokens minted for a service account
(CAT-254, a JWT resolving to is_service_account=True). Personal keys stay
metadata-only.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

import core.lake_read_gate as core_gate
from api.routes import iceberg_rest
from api.routes.iceberg_rest import may_receive_storage_credentials
from core.data_policies.models import MaskingDirective, RowFilterDirective
from models.auth import AccessLevel, CurrentUser, PermissionMatrix

T = "cat.ns.t"


def _user(query=AccessLevel.READER, *, service=False, super_admin=False):
    perms = {"catalog": AccessLevel.READER}
    if query:
        perms["query"] = query
    return CurrentUser(id=uuid4(), email="u@x.io", is_super_admin=super_admin,
                       effective_permissions=PermissionMatrix(perms), is_service_account=service)


def _request(user, via=None):
    return SimpleNamespace(method="GET", url=SimpleNamespace(path="/v1/catalyst/x"),
                           state=SimpleNamespace(user=user, authenticated_via=via))


@pytest.fixture(autouse=True)
def auth_on():
    with patch("api.routes.iceberg_rest.is_auth_enabled", return_value=True):
        yield


@pytest.fixture
def mode(monkeypatch):
    state = {"mode": "enforce", "would_deny": 0}
    monkeypatch.setattr(core_gate, "gate_mode", lambda: state["mode"])
    monkeypatch.setattr(core_gate, "_record_would_deny",
                        lambda engine: state.__setitem__("would_deny", state["would_deny"] + 1))
    return state


def _shield(results=None, masking=(), row_filters=(), error=None):
    client = MagicMock()
    if error:
        client.evaluate_with_masking.side_effect = error
    else:
        client.evaluate_with_masking.return_value = (
            results if results is not None else [SimpleNamespace(table=T, allowed=True, denial_reason=None)],
            list(masking), list(row_filters))
    return patch("core.data_policies.client.get_shield_client", return_value=client)


@pytest.fixture
def policies_on():
    with patch("config.settings.is_feature_enabled", return_value=True):
        yield


class TestJwtUsers:
    def test_reader_with_no_policies_gets_keys(self, mode, policies_on):
        with _shield():
            assert may_receive_storage_credentials(_request(_user()), T)

    def test_policies_off_reader_gets_keys(self, mode):
        with patch("config.settings.is_feature_enabled", return_value=False):
            assert may_receive_storage_credentials(_request(_user()), T)

    def test_masked_user_gets_metadata_only(self, mode, policies_on):
        mask = MaskingDirective(table=T, column="ssn", function="redact", config={}, matched_policy="p")
        with _shield(masking=[mask]):
            assert not may_receive_storage_credentials(_request(_user()), T)

    def test_row_filtered_user_gets_metadata_only(self, mode, policies_on):
        rf = RowFilterDirective(table=T, expression="region = 'EU'", matched_policy="p")
        with _shield(row_filters=[rf]):
            assert not may_receive_storage_credentials(_request(_user()), T)

    def test_denied_user_gets_metadata_only(self, mode, policies_on):
        with _shield(results=[SimpleNamespace(table=T, allowed=False, denial_reason="no")]):
            assert not may_receive_storage_credentials(_request(_user()), T)

    def test_table_missing_from_shield_answer_is_denied(self, mode, policies_on):
        with _shield(results=[]):
            assert not may_receive_storage_credentials(_request(_user()), T)

    def test_shield_outage_fails_closed(self, mode, policies_on):
        with _shield(error=ConnectionError("down")):
            assert not may_receive_storage_credentials(_request(_user()), T)

    def test_query_none_denied_in_enforce(self, mode, policies_on):
        with _shield():
            assert not may_receive_storage_credentials(_request(_user(None)), T)

    def test_query_none_audit_logs_would_deny_and_follows_shield(self, mode, policies_on):
        mode["mode"] = "audit"
        with _shield():
            assert may_receive_storage_credentials(_request(_user(None)), T)
        assert mode["would_deny"] == 1

    def test_super_admin_with_no_policies_gets_keys(self, mode, policies_on):
        with _shield():
            assert may_receive_storage_credentials(_request(_user(None, super_admin=True)), T)


class TestServiceAccountsAndKeys:
    def test_service_account_key_unchanged(self, mode, policies_on):
        with _shield(error=AssertionError("Shield must not be consulted")):
            assert may_receive_storage_credentials(_request(_user(None, service=True), "api_key"), T)

    def test_service_account_oauth_token_unchanged(self, mode, policies_on):
        with _shield(error=AssertionError("Shield must not be consulted")):
            assert may_receive_storage_credentials(_request(_user(None, service=True)), T)

    def test_personal_key_still_metadata_only(self, mode, policies_on):
        with _shield():
            assert not may_receive_storage_credentials(_request(_user(), "api_key"), T)


CREDS = {"s3.endpoint": "http://minio:9000", "s3.access-key-id": "AKIA-TEST", "s3.secret-access-key": "SECRET-TEST"}
TABLE = {"metadata-location": "s3://b/t/m.json", "metadata": {"location": "s3://b/t"}, "config": dict(CREDS)}


def _client_as(user):
    from fastapi import FastAPI
    from starlette.testclient import TestClient

    app = FastAPI()

    @app.middleware("http")
    async def as_caller(request, call_next):
        request.state.user = user
        request.state.authenticated_via = None
        return await call_next(request)

    app.include_router(iceberg_rest.router)
    app.dependency_overrides[iceberg_rest.verify_iceberg_auth] = lambda: None
    return TestClient(app)


@pytest.mark.parametrize("masked,expect_keys", [(False, True), (True, False)])
def test_load_table_route_evaluates_the_requested_table(mode, policies_on, masked, expect_keys):
    adapter = MagicMock()
    adapter.load_table_as_dict.return_value = dict(TABLE)
    iceberg_rest.set_adapter(adapter)
    seen = {}

    def evaluate(**kwargs):
        seen["tables"] = kwargs["table_identifiers"]
        mask = [MaskingDirective(table=T, column="c", function="redact", config={}, matched_policy="p")]
        return ([SimpleNamespace(table=T, allowed=True, denial_reason=None)], mask if masked else [], [])

    client = MagicMock()
    client.evaluate_with_masking.side_effect = evaluate
    try:
        with patch("api.routes.iceberg_rest._get_cached_table", return_value=None), \
             patch("api.routes.iceberg_rest._cache_table"), \
             patch("core.data_policies.client.get_shield_client", return_value=client):
            resp = _client_as(_user()).get("/v1/catalyst/namespaces/cat.ns/tables/t")
    finally:
        iceberg_rest.set_adapter(None)
    assert resp.status_code == 200, resp.text
    assert seen["tables"] == [T]
    assert ("SECRET-TEST" in resp.text) is expect_keys
    assert "s3.endpoint" in resp.text
