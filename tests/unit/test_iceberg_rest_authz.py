"""CAT-217: /v1/catalyst authorizes every route and gates credential vending.

Before, verify_iceberg_auth only authenticated, so any principal could drop
tables or receive bucket-wide S3 credentials from loadTable.
"""

from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute

from api.routes import iceberg_rest
from api.routes.iceberg_rest import (
    CATALOG_MANAGE,
    CATALOG_READ,
    CATALOG_WRITE,
    iceberg_permission,
    may_receive_storage_credentials,
)
from models.auth import AccessLevel, CurrentUser, PermissionMatrix

# Iceberg REST POSTs that only read (scan planning and metrics reporting).
READ_ONLY_POSTS = {"report_metrics", "plan_table_scan", "fetch_scan_tasks"}


def _user(level: AccessLevel | None = None, *, super_admin=False, service=False) -> CurrentUser:
    perms = {"catalog": level} if level else {}
    return CurrentUser(
        id=uuid4(),
        email="u@example.com",
        is_super_admin=super_admin,
        effective_permissions=PermissionMatrix(perms),
        is_service_account=service,
    )


def _request(user=None, via=None):
    return SimpleNamespace(
        method="GET",
        url=SimpleNamespace(path="/v1/catalyst/namespaces"),
        state=SimpleNamespace(user=user, authenticated_via=via),
    )


@pytest.fixture
def auth_on():
    with patch("api.routes.iceberg_rest.is_auth_enabled", return_value=True):
        yield


def _guard_of(route: APIRoute):
    guards = {CATALOG_READ, CATALOG_WRITE, CATALOG_MANAGE}
    found = [d.call for d in route.dependant.dependencies if d.call in guards]
    return found[0] if len(found) == 1 else None


class TestRoutePermissions:
    def test_every_authenticated_route_declares_one_catalog_permission(self):
        routes = [r for r in iceberg_rest.router.routes if isinstance(r, APIRoute)]
        unguarded = [
            r.name for r in routes if r.path != "/v1/config" and _guard_of(r) is None
        ]
        assert unguarded == []

    def test_permission_matches_the_operation(self):
        for route in iceberg_rest.router.routes:
            if not isinstance(route, APIRoute) or route.path == "/v1/config":
                continue
            methods = route.methods
            guard = _guard_of(route)
            if "DELETE" in methods:
                expected = CATALOG_MANAGE
            elif methods & {"GET", "HEAD"} or route.name in READ_ONLY_POSTS:
                expected = CATALOG_READ
            else:
                expected = CATALOG_WRITE
            assert guard is expected, f"{route.name} {methods}"


@pytest.mark.anyio
class TestIcebergPermission:
    async def test_reader_may_read(self, auth_on):
        await CATALOG_READ(_request(_user(AccessLevel.READER)), None)

    async def test_no_catalog_grant_is_forbidden(self, auth_on):
        with pytest.raises(HTTPException) as exc:
            await CATALOG_READ(_request(_user(None)), None)
        assert exc.value.status_code == 403
        assert exc.value.detail["error"]["type"] == "ForbiddenException"

    async def test_reader_may_not_write_or_drop(self, auth_on):
        for guard in (CATALOG_WRITE, CATALOG_MANAGE):
            with pytest.raises(HTTPException) as exc:
                await guard(_request(_user(AccessLevel.READER)), None)
            assert exc.value.status_code == 403

    async def test_contributor_may_write_but_not_drop(self, auth_on):
        await CATALOG_WRITE(_request(_user(AccessLevel.CONTRIBUTOR)), None)
        with pytest.raises(HTTPException):
            await CATALOG_MANAGE(_request(_user(AccessLevel.CONTRIBUTOR)), None)

    async def test_admin_and_super_admin_may_drop(self, auth_on):
        await CATALOG_MANAGE(_request(_user(AccessLevel.ADMIN)), None)
        await CATALOG_MANAGE(_request(_user(None, super_admin=True)), None)

    async def test_missing_user_is_forbidden(self, auth_on):
        with pytest.raises(HTTPException) as exc:
            await CATALOG_READ(_request(None), None)
        assert exc.value.status_code == 403

    async def test_auth_disabled_allows(self):
        with patch("api.routes.iceberg_rest.is_auth_enabled", return_value=False):
            await CATALOG_MANAGE(_request(None), None)

    def test_malformed_permission_is_a_programming_error(self):
        with pytest.raises(Exception):
            iceberg_permission("not-a-permission")


class TestCredentialVending:
    def test_jwt_caller_without_a_table_gets_metadata_only(self, auth_on):
        """H1: a JWT user is vended keys only for a specific, cleared table."""
        assert not may_receive_storage_credentials(_request(_user(AccessLevel.READER), via=None))

    def test_personal_api_key_gets_metadata_only(self, auth_on):
        assert not may_receive_storage_credentials(
            _request(_user(AccessLevel.ADMIN), via="api_key")
        )

    def test_personal_key_super_admin_still_metadata_only(self, auth_on):
        assert not may_receive_storage_credentials(
            _request(_user(None, super_admin=True), via="api_key")
        )

    def test_service_account_key_receives_credentials(self, auth_on):
        assert may_receive_storage_credentials(
            _request(_user(AccessLevel.READER, service=True), via="api_key")
        )

    def test_auth_disabled_vends(self):
        with patch("api.routes.iceberg_rest.is_auth_enabled", return_value=False):
            assert may_receive_storage_credentials(_request(None, via="api_key"))


CREDS = {
    "s3.endpoint": "http://minio:9000",
    "s3.region": "us-east-1",
    "s3.access-key-id": "AKIA-TEST",
    "s3.secret-access-key": "SECRET-TEST",
}
TABLE = {"metadata-location": "s3://b/t/metadata/v1.json", "metadata": {"location": "s3://b/t"}, "config": dict(CREDS)}
PLAN = {"status": "completed", "file-scan-tasks": [], "storage-credentials": [dict(CREDS)]}


class TestScrubStorageCredentials:
    def test_personal_key_loses_keys_but_keeps_endpoint(self, auth_on):
        from api.routes.iceberg_rest import scrub_storage_credentials

        req = _request(_user(AccessLevel.ADMIN), via="api_key")
        out = scrub_storage_credentials(req, {**TABLE, **PLAN})
        assert out["config"] == {"s3.endpoint": "http://minio:9000", "s3.region": "us-east-1"}
        assert "storage-credentials" not in out
        assert TABLE["config"]["s3.secret-access-key"] == "SECRET-TEST"  # input untouched

    def test_service_account_keeps_everything(self, auth_on):
        from api.routes.iceberg_rest import scrub_storage_credentials

        req = _request(_user(AccessLevel.READER, service=True), via="api_key")
        payload = {**TABLE, **PLAN}
        assert scrub_storage_credentials(req, payload) is payload


def _app_as(user, via):
    """The Iceberg router behind a stub 'middleware' that sets the caller."""
    from fastapi import FastAPI

    app = FastAPI()

    @app.middleware("http")
    async def as_caller(request, call_next):
        request.state.user = user
        request.state.authenticated_via = via
        return await call_next(request)

    app.include_router(iceberg_rest.router)
    app.dependency_overrides[iceberg_rest.verify_iceberg_auth] = lambda: None
    return app


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("get", "/v1/catalyst/namespaces/ns/tables/t", None),
        ("post", "/v1/catalyst/namespaces/ns/tables/t/plan", {}),
        ("post", "/v1/catalyst/namespaces/ns/tables", {"name": "t", "schema": {"type": "struct", "schema-id": 0, "fields": []}}),
        ("post", "/v1/catalyst/namespaces/ns/register", {"name": "t", "metadata-location": "s3://b/t/m.json"}),
        ("post", "/v1/catalyst/namespaces/ns/tables/t", {"requirements": [], "updates": []}),
    ],
)
def test_no_table_route_vends_keys_to_a_personal_key(auth_on, method, path, body):
    from unittest.mock import MagicMock

    from starlette.testclient import TestClient

    adapter = MagicMock()
    for fn in ("load_table_as_dict", "create_table", "register_table", "commit_table"):
        getattr(adapter, fn).return_value = dict(TABLE)
    adapter.plan_table_scan.return_value = {**PLAN, "storage-credentials": [dict(CREDS)]}
    adapter.resolve_s3_credentials.return_value = dict(CREDS)
    iceberg_rest.set_adapter(adapter)
    try:
        with patch("api.routes.iceberg_rest._get_cached_table", return_value=None), patch(
            "api.routes.iceberg_rest._cache_table"
        ), patch("api.routes.iceberg_rest._invalidate_table_cache", create=True):
            personal = TestClient(_app_as(_user(AccessLevel.ADMIN), "api_key"))
            resp = getattr(personal, method)(path, **({"json": body} if body is not None else {}))
            assert resp.status_code == 200, resp.text
            assert "SECRET-TEST" not in resp.text and "AKIA-TEST" not in resp.text

            service = TestClient(_app_as(_user(AccessLevel.ADMIN, service=True), "api_key"))
            resp = getattr(service, method)(path, **({"json": body} if body is not None else {}))
            assert resp.status_code == 200 and "SECRET-TEST" in resp.text
    finally:
        iceberg_rest.set_adapter(None)
