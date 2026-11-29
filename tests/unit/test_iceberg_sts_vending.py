"""CAT-287: Iceberg REST routes vend STS-scoped credentials behind ICEBERG_STS_ENABLED.

Off (default): responses are byte-for-byte what the static-key path returns.
On: external callers get short-lived creds scoped to the table prefix and the
route's access mode; listed service accounts keep static keys; a mint failure
fails closed (503 on reads, metadata only on already-applied writes).
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from api import iceberg_sts_vending as vending
from api.routes import iceberg_rest
from core import sts_credentials
from core.sts_credentials import StsCredentials, StsCredentialVendor, StsSettings
from core.sts_session_policy import AccessMode
from models.auth import AccessLevel, CurrentUser, PermissionMatrix

LOC = "s3://catalyst/warehouse/mlb/batting"
STATIC = {"s3.endpoint": "http://minio:9000", "s3.region": "us-east-1",
          "s3.access-key-id": "STATICKEY", "s3.secret-access-key": "STATICSECRET"}


def _load_payload():
    return {"metadata-location": LOC + "/metadata/00002-x.metadata.json",
            "metadata": {"location": LOC, "format-version": 2}, "config": dict(STATIC)}


def _plan_payload():
    return {"status": "completed", "file-scan-tasks": [], "storage-credentials": [dict(STATIC)]}


class FakeSts:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def assume_role(self, **kw):
        self.calls.append({**kw, "policy": json.loads(kw["policy_json"])})
        if self.error:
            raise self.error
        return StsCredentials("STSAK", "STSSECRET", "STSTOKEN", 4_102_444_800_000)


FLIGHT_ID = "a947cfa9-dc92-4148-9de4-89c8dcabbe61"


def _user(service=False, name="someone", catalog=AccessLevel.READER, user_id=None):
    return CurrentUser(id=user_id or uuid4(), email="u@x.io", display_name=name, is_super_admin=False,
                       effective_permissions=PermissionMatrix({"catalog": catalog,
                                                               "query": AccessLevel.READER}),
                       is_service_account=service)


def _request(user, via=None):
    return SimpleNamespace(method="GET", url=SimpleNamespace(path="/v1/catalyst/x"),
                           state=SimpleNamespace(user=user, authenticated_via=via))


@pytest.fixture
def sts(request):
    enabled = getattr(request, "param", True)
    fake = FakeSts()
    settings = StsSettings(enabled=enabled, access_key="sts-user", secret_key="sts-secret",
                           endpoint=None, region="us-east-1", duration_seconds=3600,
                           static_service_account_ids=frozenset({FLIGHT_ID}))
    sts_credentials.reset_sts_vendor(StsCredentialVendor(settings, fake))
    yield fake
    sts_credentials.reset_sts_vendor(None)


@pytest.fixture(autouse=True)
def auth_on():
    with patch("api.routes.iceberg_rest.is_auth_enabled", return_value=True), \
         patch("api.iceberg_sts_vending.is_auth_enabled", return_value=True):
        yield


@pytest.fixture
def allowed():
    with patch("api.routes.iceberg_rest.may_receive_storage_credentials", return_value=True):
        yield


def _vend(user, payload, mode=AccessMode.READ, resolver=None, via=None):
    return iceberg_rest.vend_storage_credentials(
        _request(user, via), payload, "cat.ns.t", mode, location_resolver=resolver)


class TestSwitchOff:
    @pytest.mark.parametrize("sts", [False], indirect=True)
    def test_off_returns_static_payload_unchanged(self, sts, allowed):
        payload = _load_payload()
        assert _vend(_user(), payload) == _load_payload()
        assert sts.calls == []

    @pytest.mark.parametrize("sts", [False], indirect=True)
    def test_off_still_scrubs_for_disallowed(self, sts):
        with patch("api.routes.iceberg_rest.may_receive_storage_credentials", return_value=False):
            out = _vend(_user(), _load_payload())
        assert "s3.access-key-id" not in out["config"] and sts.calls == []


class TestSwitchOn:
    def test_load_gets_session_creds_not_static(self, sts, allowed):
        out = _vend(_user(), _load_payload())
        cfg = out["config"]
        assert cfg["s3.access-key-id"] == "STSAK"
        assert cfg["s3.session-token"] == "STSTOKEN"
        assert cfg["s3.session-token-expires-at-ms"] == "4102444800000"
        assert cfg["s3.endpoint"] == "http://minio:9000"
        assert "STATIC" not in json.dumps(out)
        assert out["storage-credentials"] == [{"prefix": LOC, "config": cfg}]

    def test_input_not_mutated(self, sts, allowed):
        payload = _load_payload()
        _vend(_user(), payload)
        assert payload == _load_payload()

    def test_read_route_policy_has_no_put(self, sts, allowed):
        _vend(_user(), _load_payload())
        actions = {a for st in sts.calls[0]["policy"]["Statement"] for a in st["Action"]}
        assert "s3:PutObject" not in actions
        assert sts.calls[0]["policy"]["Statement"][0]["Resource"] == [
            "arn:aws:s3:::catalyst/warehouse/mlb/batting/*"]

    def test_write_route_policy_has_put(self, sts, allowed):
        _vend(_user(), _load_payload(), mode=AccessMode.WRITE)
        actions = {a for st in sts.calls[0]["policy"]["Statement"] for a in st["Action"]}
        assert "s3:PutObject" in actions

    def test_plan_uses_resolver_and_spec_shape(self, sts, allowed):
        out = _vend(_user(), _plan_payload(), resolver=lambda: LOC)
        [entry] = out["storage-credentials"]
        assert entry["prefix"] == LOC and entry["config"]["s3.session-token"] == "STSTOKEN"
        assert "config" not in out

    def test_static_service_account_keeps_static(self, sts, allowed):
        user = _user(service=True, name="flight-rust-catalog", user_id=FLIGHT_ID)
        out = _vend(user, _load_payload(), via="api_key")
        assert out == _load_payload() and sts.calls == []

    def test_exemption_is_by_id_not_display_name(self, sts, allowed):
        """L3: a renamed/new account called flight-rust-catalog is not exempt."""
        out = _vend(_user(service=True, name="flight-rust-catalog"), _load_payload(), via="api_key")
        assert out["config"]["s3.session-token"] == "STSTOKEN"
        assert "STATIC" not in json.dumps(out)

    def test_keyless_config_still_strips_static_storage_credentials(self, sts, allowed):
        """L2: static keys hiding in storage-credentials never pass through."""
        payload = {**_load_payload(), "config": {"s3.endpoint": "http://minio:9000"},
                   "storage-credentials": [{"prefix": LOC, "config": dict(STATIC)}]}
        out = _vend(_user(), payload)
        assert "STATIC" not in json.dumps(out)

    def test_no_base_config_strips_everything(self, sts, allowed):
        payload = {**_load_payload(), "config": None,
                   "storage-credentials": [{"prefix": LOC, "config": {"token": "STATICTOKEN"}}]}
        out = _vend(_user(), payload)
        assert "STATIC" not in json.dumps(out)

    def test_scope_must_match_stored_location(self, sts, allowed):
        """H1(d): metadata pointing elsewhere than the catalog's location is refused."""
        with pytest.raises(HTTPException) as exc:
            _vend(_user(), _load_payload(), resolver=lambda: "s3://catalyst/warehouse/mlb/other")
        assert exc.value.status_code == 503 and sts.calls == []

    def test_scope_matching_stored_location_mints(self, sts, allowed):
        out = _vend(_user(), _load_payload(), resolver=lambda: LOC + "/")
        assert out["config"]["s3.session-token"] == "STSTOKEN"

    def test_other_service_account_gets_sts(self, sts, allowed):
        out = _vend(_user(service=True, name="foundry-agent-x"), _load_payload(), via="api_key")
        assert out["config"]["s3.session-token"] == "STSTOKEN"

    def test_user_named_like_service_account_not_exempt(self, sts, allowed):
        out = _vend(_user(service=False, name="flight-rust-catalog"), _load_payload())
        assert out["config"]["s3.session-token"] == "STSTOKEN"

    def test_auth_disabled_has_no_exemption(self, sts, allowed):
        with patch("api.iceberg_sts_vending.is_auth_enabled", return_value=False):
            out = _vend(_user(service=True, name="flight-rust-catalog", user_id=FLIGHT_ID),
                        _load_payload())
        assert out["config"]["s3.session-token"] == "STSTOKEN"

    def test_disallowed_caller_gets_nothing_and_no_mint(self, sts):
        with patch("api.routes.iceberg_rest.may_receive_storage_credentials", return_value=False):
            out = _vend(_user(), _load_payload())
        assert "s3.access-key-id" not in out["config"] and sts.calls == []


class TestFailClosed:
    def test_read_mint_failure_is_503_without_static(self, sts, allowed):
        sts.error = RuntimeError("down")
        with pytest.raises(HTTPException) as exc:
            _vend(_user(), _load_payload())
        assert exc.value.status_code == 503
        assert exc.value.detail["error"]["type"] == "ServiceUnavailableException"
        assert "STATIC" not in json.dumps(exc.value.detail)

    def test_write_mint_failure_returns_metadata_only(self, sts, allowed):
        sts.error = RuntimeError("down")
        out = _vend(_user(), _load_payload(), mode=AccessMode.WRITE)
        assert out["metadata"]["location"] == LOC
        assert "s3.access-key-id" not in out["config"]
        assert "storage-credentials" not in out

    def test_bucket_root_location_fails_closed(self, sts, allowed):
        payload = {**_load_payload(), "metadata": {"location": "s3://catalyst"}}
        with pytest.raises(HTTPException) as exc:
            _vend(_user(), payload)
        assert exc.value.status_code == 503 and sts.calls == []

    def test_missing_location_fails_closed(self, sts, allowed):
        with pytest.raises(HTTPException) as exc:
            _vend(_user(), _plan_payload())
        assert exc.value.status_code == 503

    def test_unconfigured_signer_fails_closed(self, allowed):
        settings = StsSettings(enabled=True, access_key=None, secret_key=None, endpoint=None,
                               region="us-east-1", duration_seconds=3600,
                               static_service_account_ids=frozenset())
        sts_credentials.reset_sts_vendor(StsCredentialVendor(settings, FakeSts()))
        try:
            with pytest.raises(HTTPException) as exc:
                _vend(_user(), _load_payload())
            assert exc.value.status_code == 503
        finally:
            sts_credentials.reset_sts_vendor(None)


class TestCredentialsEndpoint:
    def _call(self, user, payload_location=LOC):
        adapter = SimpleNamespace(
            table_location=lambda ns, t: payload_location,
            resolve_s3_credentials=lambda ns, loc: dict(STATIC),
        )
        with patch("api.routes.iceberg_rest.get_adapter", return_value=adapter):
            return asyncio.run(iceberg_rest.load_table_credentials(
                _request(user), prefix="catalyst", namespace="cat.ns", table="t"))

    def test_on_returns_spec_storage_credentials(self, sts, allowed):
        body = json.loads(self._call(_user()).body)
        [entry] = body["storage-credentials"]
        assert entry["prefix"] == LOC and entry["config"]["s3.session-token"] == "STSTOKEN"

    @pytest.mark.parametrize("sts", [False], indirect=True)
    def test_off_is_501(self, sts, allowed):
        with pytest.raises(HTTPException) as exc:
            self._call(_user())
        assert exc.value.status_code == 501

    def test_disallowed_caller_gets_empty_list(self, sts):
        with patch("api.routes.iceberg_rest.may_receive_storage_credentials", return_value=False):
            body = json.loads(self._call(_user()).body)
        assert body == {"storage-credentials": []} and sts.calls == []


ROUTES = [
    # M4: the caller holds catalog:write, so loadTable vends write scope
    ("get", "/v1/catalyst/namespaces/ns/tables/t", None, True),
    ("post", "/v1/catalyst/namespaces/ns/tables/t/plan", {}, False),
    ("post", "/v1/catalyst/namespaces/ns/tables",
     {"name": "t", "schema": {"type": "struct", "schema-id": 0, "fields": []}}, True),
    ("post", "/v1/catalyst/namespaces/ns/register",
     {"name": "t", "metadata-location": LOC + "/metadata/m.json"}, True),
    ("post", "/v1/catalyst/namespaces/ns/tables/t", {"requirements": [], "updates": []}, True),
]


def _route_call(method, path, body, catalog=AccessLevel.ADMIN):
    from unittest.mock import MagicMock

    from fastapi import FastAPI
    from starlette.testclient import TestClient

    adapter = MagicMock()
    for fn in ("load_table_as_dict", "create_table", "register_table", "commit_table"):
        getattr(adapter, fn).return_value = _load_payload()
    adapter.plan_table_scan.return_value = _plan_payload()
    adapter.table_location.return_value = LOC
    adapter.resolve_s3_credentials.return_value = dict(STATIC)
    app = FastAPI()

    @app.middleware("http")
    async def as_caller(request, call_next):
        request.state.user = _user(service=True, name="foundry-agent-x", catalog=catalog)
        request.state.authenticated_via = "api_key"
        return await call_next(request)

    app.include_router(iceberg_rest.router)
    app.dependency_overrides[iceberg_rest.verify_iceberg_auth] = lambda: None
    iceberg_rest.set_adapter(adapter)
    try:
        with patch("api.routes.iceberg_rest._get_cached_table", return_value=None), \
             patch("api.routes.iceberg_rest._cache_table"), \
             patch("api.routes.iceberg_rest._invalidate_table_cache"):
            resp = getattr(TestClient(app), method)(path, **({"json": body} if body is not None else {}))
    finally:
        iceberg_rest.set_adapter(None)
    return resp


def _put_granted(sts) -> bool:
    actions = {a for st in sts.calls[0]["policy"]["Statement"] for a in st["Action"]}
    return "s3:PutObject" in actions


@pytest.mark.parametrize("method,path,body,writes", ROUTES)
def test_routes_vend_sts_in_their_access_mode(sts, method, path, body, writes):
    """End to end through the router: every table route mints in its mode."""
    resp = _route_call(method, path, body)
    assert resp.status_code == 200, resp.text
    assert "STATICSECRET" not in resp.text and "STSTOKEN" in resp.text
    assert _put_granted(sts) is writes


@pytest.mark.parametrize("catalog,writes", [
    (AccessLevel.READER, False), (AccessLevel.CONTRIBUTOR, True), (AccessLevel.ADMIN, True)])
def test_load_table_mode_follows_catalog_write(sts, catalog, writes):
    """M4: appenders (loadTable, write files, commit) need write scope up front;
    readers keep read-only creds."""
    resp = _route_call("get", "/v1/catalyst/namespaces/ns/tables/t", None, catalog=catalog)
    assert resp.status_code == 200, resp.text
    assert _put_granted(sts) is writes


@pytest.mark.parametrize("catalog,writes", [(AccessLevel.READER, False), (AccessLevel.CONTRIBUTOR, True)])
def test_credentials_endpoint_mode_follows_catalog_write(sts, catalog, writes):
    resp = _route_call("get", "/v1/catalyst/namespaces/ns/tables/t/credentials", None,
                       catalog=catalog)
    assert resp.status_code == 200, resp.text
    assert _put_granted(sts) is writes
