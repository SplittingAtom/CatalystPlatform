"""CAT-197: POST /auth/introspect (RFC 7662-shaped token introspection).

Drives the real AuthMiddleware and the real /auth router with a fake identity
provider and fake repositories. Covers every credential type in every
accepted position, every inactive reason (which must all look identical),
caller authorization for third-party introspection, rate limiting, and the
single shared resolution cache.
"""

from datetime import datetime
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.middleware.auth as authmod
import api.routes.auth as auth_routes
import api.routes.auth_introspect as introspect_routes
from api.middleware.rate_limit import SlidingWindowRateLimiter
from core.identity import reset_identity_provider, set_identity_provider
from core.introspection import CONTRACT_VERSION, MAX_CREDENTIAL_LENGTH
from models.auth import AccessLevel, CurrentUser, GroupSummary, PermissionMatrix, User
from tests.unit.identity_fakes import FakeIdentityProvider

_TS = datetime(2026, 1, 1)
SK = "sk_live_" + "a" * 40
PK = "pk_live_" + "b" * 40
INACTIVE = {"active": False}


def _db_user(external_id, email, *, active=True, super_admin=False, perms=None, groups=()):
    return User(
        email=email, display_name="Ada", id=uuid4(), supabase_id=UUID(external_id),
        role_id=None, role=None, is_active=active, is_super_admin=super_admin,
        last_login_at=None, groups=list(groups),
        effective_permissions=PermissionMatrix(perms or {}),
        created_at=_TS, updated_at=_TS,
    )


def _principal(*, service=False, perms=None, super_admin=False, email="svc@x.test"):
    return CurrentUser(
        id=uuid4(), supabase_id=None, email=email, display_name="svc", role=None,
        groups=[], is_super_admin=super_admin,
        effective_permissions=PermissionMatrix(perms or {}), is_service_account=service,
    )


class FakeAuthRepo:
    """Users by external id + service account keys; counts lookups."""

    def __init__(self):
        self.users = {}
        self.service_keys = {}
        self.calls = {"user": 0, "sk": 0}

    def get_user_by_supabase_id(self, external_id):
        self.calls["user"] += 1
        return self.users.get(external_id)

    def sync_external_identity(self, external_id, email, display_name=None):
        return None  # unknown users are never auto-provisioned in these tests

    def update_last_login(self, user_id):
        pass

    def validate_api_key(self, key):
        self.calls["sk"] += 1
        return self.service_keys.get(key)


class FakeUserKeysRepo:
    def __init__(self):
        self.keys = {}
        self.calls = 0

    def validate_personal_key(self, key):
        self.calls += 1
        return self.keys.get(key)


@pytest.fixture
def env(monkeypatch):
    provider = FakeIdentityProvider()
    set_identity_provider(provider)
    repo, keys = FakeAuthRepo(), FakeUserKeysRepo()
    monkeypatch.setattr(authmod, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(authmod, "is_dev_super_admin_bypass", lambda: False)
    monkeypatch.setattr(authmod.AuthMiddleware, "_get_auth_repository", lambda self: repo)
    monkeypatch.setattr(authmod.AuthMiddleware, "_get_user_api_keys_repository", lambda self: keys)

    async def no_mode(self, module):
        return None

    monkeypatch.setattr(authmod.AuthMiddleware, "_get_module_auth_mode", no_mode)
    monkeypatch.setattr(introspect_routes, "_introspect_rate_limiter", SlidingWindowRateLimiter(
        requests_per_minute=1000, requests_per_hour=10000))
    monkeypatch.setattr(introspect_routes, "_introspect_failure_limiter", SlidingWindowRateLimiter(
        requests_per_minute=1000, requests_per_hour=10000))
    authmod.reset_auth_enabled_cache()

    app = FastAPI()
    app.add_middleware(authmod.AuthMiddleware)
    app.include_router(auth_routes.router)
    app.include_router(introspect_routes.router)
    client = TestClient(app)
    yield client, provider, repo, keys
    reset_identity_provider()
    authmod.reset_auth_enabled_cache()


def _add_jwt_user(provider, repo, **kw):
    account = provider.add_account("ada@x.test", "pw-123456789012")
    user = _db_user(account.external_id, account.email, **kw)
    repo.users[UUID(account.external_id)] = user
    return provider.token_for(account), user


def _introspect(client, *, headers=None, json=None, data=None):
    return client.post("/auth/introspect", headers=headers or {}, json=json, data=data)


# --------------------------------------------------------------------------
# Active credentials, every type, every position
# --------------------------------------------------------------------------


class TestActiveJwt:
    def test_bearer_header(self, env):
        client, provider, repo, _ = env
        token, user = _add_jwt_user(provider, repo, perms={"catalog": AccessLevel.CONTRIBUTOR})

        r = _introspect(client, headers={"Authorization": f"Bearer {token}"})

        assert r.status_code == 200
        body = r.json()
        assert body["active"] is True
        assert body["ver"] == CONTRACT_VERSION
        assert body["token_type"] == "jwt"
        assert body["sub"] == str(user.id)
        assert body["principal_type"] == "user"
        assert body["email"] == "ada@x.test"
        assert body["is_super_admin"] is False
        assert body["permissions"] == {"catalog": "contributor"}
        assert body["exp"] == 4_102_444_800
        assert set(body["scope"].split()) == {"catalog:read", "catalog:write"}
        assert r.headers["cache-control"] == "no-store"

    def test_json_token_param(self, env):
        client, provider, repo, _ = env
        token, user = _add_jwt_user(provider, repo)
        body = _introspect(client, json={"token": token}).json()
        assert body["active"] is True and body["sub"] == str(user.id)

    def test_form_token_param(self, env):
        client, provider, repo, _ = env
        token, user = _add_jwt_user(provider, repo)
        body = _introspect(client, data={"token": token, "token_type_hint": "access_token"}).json()
        assert body["active"] is True and body["sub"] == str(user.id)

    def test_groups_and_super_admin(self, env):
        client, provider, repo, _ = env
        group = GroupSummary(id=uuid4(), name="analysts", created_at=_TS)
        token, _ = _add_jwt_user(provider, repo, super_admin=True, groups=[group])
        body = _introspect(client, headers={"Authorization": f"Bearer {token}"}).json()
        assert body["is_super_admin"] is True
        assert body["groups"] == [{"id": str(group.id), "name": "analysts"}]
        # Super admin holds every declared action of every registered module.
        assert "user_management:manage" in body["scope"].split()


class TestActiveApiKeys:
    @pytest.mark.parametrize("headers", [{"X-API-Key": SK}, {"Authorization": f"Bearer {SK}"}])
    def test_service_key_both_header_forms(self, env, headers):
        client, _, repo, _ = env
        svc = _principal(service=True, perms={"query": AccessLevel.READER})
        repo.service_keys[SK] = svc

        body = _introspect(client, headers=headers).json()

        assert body["active"] is True
        assert body["token_type"] == "service_key"
        assert body["principal_type"] == "service_account"
        assert body["sub"] == str(svc.id)
        assert body["scope"] == "query:read"
        assert "exp" not in body

    @pytest.mark.parametrize("headers", [{"X-API-Key": PK}, {"Authorization": f"Bearer {PK}"}])
    def test_personal_key_both_header_forms(self, env, headers):
        client, _, _, keys = env
        owner = _principal(email="ada@x.test")
        keys.keys[PK] = owner

        body = _introspect(client, headers=headers).json()

        assert body["active"] is True
        assert body["token_type"] == "personal_key"
        assert body["principal_type"] == "user"
        assert body["sub"] == str(owner.id)

    def test_key_as_body_param(self, env):
        client, _, repo, _ = env
        repo.service_keys[SK] = _principal(service=True)
        assert _introspect(client, json={"token": SK}).json()["active"] is True


# --------------------------------------------------------------------------
# Inactive: every reason gives byte-identical {"active": false}
# --------------------------------------------------------------------------


class TestInactive:
    def test_expired_jwt(self, env):
        client, provider, repo, _ = env
        token, _ = _add_jwt_user(provider, repo)
        provider.expired_tokens = frozenset({token})
        r = _introspect(client, headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200 and r.json() == INACTIVE

    def test_malformed_jwt(self, env):
        client, *_ = env
        assert _introspect(client, json={"token": "not-a-jwt"}).json() == INACTIVE

    def test_unknown_subject_jwt(self, env):
        client, provider, _, _ = env
        account = provider.add_account("ghost@x.test", "pw-123456789012")  # no DB row, sync refuses
        token = provider.token_for(account)
        assert _introspect(client, json={"token": token}).json() == INACTIVE

    def test_deactivated_user(self, env):
        client, provider, repo, _ = env
        token, _ = _add_jwt_user(provider, repo, active=False)
        assert _introspect(client, json={"token": token}).json() == INACTIVE

    @pytest.mark.parametrize("key", [SK, PK])
    def test_revoked_or_unknown_key(self, env, key):
        client, *_ = env
        assert _introspect(client, headers={"X-API-Key": key}).json() == INACTIVE

    def test_oversized_credential_never_looked_up(self, env):
        client, _, repo, _ = env
        huge = "sk_live_" + "x" * MAX_CREDENTIAL_LENGTH
        assert _introspect(client, json={"token": huge}).json() == INACTIVE
        assert repo.calls["sk"] == 0

    def test_all_inactive_reasons_are_indistinguishable(self, env):
        client, provider, repo, _ = env
        expired, _ = _add_jwt_user(provider, repo)
        provider.expired_tokens = frozenset({expired})
        bodies = {
            _introspect(client, json={"token": t}).content
            for t in (expired, "garbage", SK, PK, "fake-token:" + str(uuid4()))
        }
        assert bodies == {b'{"active":false}'}

    def test_repository_failure_is_inactive(self, env, monkeypatch):
        client, _, repo, _ = env

        def boom(key):
            raise RuntimeError("db down: postgres://user:secret@host")

        monkeypatch.setattr(repo, "validate_api_key", boom)
        r = _introspect(client, headers={"X-API-Key": SK})
        assert r.json() == INACTIVE
        assert "secret" not in r.text


# --------------------------------------------------------------------------
# Request validation and caller authorization
# --------------------------------------------------------------------------


class TestCallerAuthorization:
    def test_no_credential_is_invalid_request(self, env):
        client, *_ = env
        r = _introspect(client)
        assert r.status_code == 400
        assert r.json() == {"error": "invalid_request"}

    def test_same_credential_in_header_and_body_is_self(self, env):
        client, _, repo, _ = env
        repo.service_keys[SK] = _principal(service=True)
        r = _introspect(client, headers={"X-API-Key": SK}, json={"token": SK})
        assert r.json()["active"] is True

    def test_third_party_requires_user_management_read(self, env):
        client, provider, repo, _ = env
        token, _ = _add_jwt_user(provider, repo)
        repo.service_keys[SK] = _principal(service=True, perms={"query": AccessLevel.READER})
        r = _introspect(client, headers={"X-API-Key": SK}, json={"token": token})
        assert r.status_code == 403
        assert r.json() == {"error": "insufficient_scope"}

    def test_third_party_allowed_with_user_management_read(self, env):
        client, provider, repo, _ = env
        token, user = _add_jwt_user(provider, repo)
        repo.service_keys[SK] = _principal(
            service=True, perms={"user_management": AccessLevel.READER})
        body = _introspect(client, headers={"X-API-Key": SK}, json={"token": token}).json()
        assert body["active"] is True and body["sub"] == str(user.id)

    def test_third_party_inactive_subject_still_generic(self, env):
        client, _, repo, _ = env
        repo.service_keys[SK] = _principal(service=True, super_admin=True)
        r = _introspect(client, headers={"X-API-Key": SK}, json={"token": "garbage"})
        assert r.status_code == 200 and r.json() == INACTIVE

    def test_third_party_with_invalid_caller_is_401(self, env):
        client, provider, repo, _ = env
        token, _ = _add_jwt_user(provider, repo)
        r = _introspect(client, headers={"X-API-Key": SK}, json={"token": token})
        assert r.status_code == 401
        assert r.json() == {"error": "invalid_client"}

    def test_validates_even_when_auth_flag_disabled(self, env, monkeypatch):
        """Introspection answers 'is this credential valid', not 'is auth enforced'."""
        client, provider, repo, _ = env
        monkeypatch.setattr(authmod, "is_auth_enabled", lambda: False)
        authmod.reset_auth_enabled_cache()
        assert _introspect(client, json={"token": "garbage"}).json() == INACTIVE
        token, _ = _add_jwt_user(provider, repo)
        assert _introspect(client, json={"token": token}).json()["active"] is True


# --------------------------------------------------------------------------
# Rate limiting
# --------------------------------------------------------------------------


class TestRateLimit:
    def test_general_limit_returns_429(self, env, monkeypatch):
        client, _, repo, _ = env
        repo.service_keys[SK] = _principal(service=True)
        monkeypatch.setattr(introspect_routes, "_introspect_rate_limiter",
                            SlidingWindowRateLimiter(requests_per_minute=2, requests_per_hour=100))
        codes = [_introspect(client, headers={"X-API-Key": SK}).status_code for _ in range(3)]
        assert codes == [200, 200, 429]

    def test_failure_limit_counts_only_inactive(self, env, monkeypatch):
        client, _, repo, _ = env
        repo.service_keys[SK] = _principal(service=True)
        monkeypatch.setattr(introspect_routes, "_introspect_failure_limiter",
                            SlidingWindowRateLimiter(requests_per_minute=2, requests_per_hour=100))
        # Active results never consume the failure budget.
        for _ in range(5):
            assert _introspect(client, headers={"X-API-Key": SK}).status_code == 200
        codes = [_introspect(client, json={"token": "garbage"}).status_code for _ in range(3)]
        assert codes == [200, 200, 429]
        # Once the failure budget is spent, the IP is throttled for everything.
        assert _introspect(client, headers={"X-API-Key": SK}).status_code == 429


# --------------------------------------------------------------------------
# One shared cache with the auth middleware (no third cache)
# --------------------------------------------------------------------------


class TestSharedCache:
    def _resolver(self):
        resolver = authmod.get_credential_resolver()
        assert isinstance(resolver, authmod.AuthMiddleware)
        return resolver

    def test_cache_hit_skips_key_lookup(self, env):
        client, _, repo, _ = env
        repo.service_keys[SK] = _principal(service=True)
        for _ in range(3):
            assert _introspect(client, headers={"X-API-Key": SK}).json()["active"] is True
        assert repo.calls["sk"] == 1

    def test_introspection_and_middleware_share_one_cache(self, env):
        client, _, repo, _ = env
        repo.service_keys[SK] = _principal(service=True, perms={"user_management": AccessLevel.READER})
        assert _introspect(client, headers={"X-API-Key": SK}).json()["active"] is True
        # An ordinary authenticated request with the same key is a cache hit.
        assert client.get("/auth/me", headers={"X-API-Key": SK}).status_code == 200
        assert repo.calls["sk"] == 1

    def test_cache_expiry_then_revocation_takes_effect(self, env):
        client, _, repo, _ = env
        repo.service_keys[SK] = _principal(service=True)
        assert _introspect(client, headers={"X-API-Key": SK}).json()["active"] is True
        del repo.service_keys[SK]  # revoked
        # Within the TTL the cached resolution still answers (documented latency).
        assert _introspect(client, headers={"X-API-Key": SK}).json()["active"] is True
        self._resolver()._auth_cache_advance_for_test(3600)
        assert _introspect(client, headers={"X-API-Key": SK}).json() == INACTIVE
        assert repo.calls["sk"] == 2

    def test_expired_jwt_never_served_from_cache(self, env):
        client, provider, repo, _ = env
        token, _ = _add_jwt_user(provider, repo)
        assert _introspect(client, json={"token": token}).json()["active"] is True
        provider.expired_tokens = frozenset({token})
        assert _introspect(client, json={"token": token}).json() == INACTIVE


# --------------------------------------------------------------------------
# Contract doc stays in sync with the code
# --------------------------------------------------------------------------


class TestContractDoc:
    DOC = __import__("pathlib").Path(__file__).resolve().parents[2] / "docs/external-integration/auth-introspection.md"

    def test_doc_declares_current_contract_version(self):
        assert f"**Contract version: {CONTRACT_VERSION}**" in self.DOC.read_text()

    def test_doc_lists_every_active_response_field(self, env):
        client, provider, repo, _ = env
        token, _ = _add_jwt_user(provider, repo)
        body = _introspect(client, json={"token": token}).json()
        doc = self.DOC.read_text()
        missing = [f for f in body if f"| `{f}` |" not in doc]
        assert not missing, f"undocumented response fields: {missing}"

    def test_api_guide_links_the_contract(self):
        guide = self.DOC.parent / "CATALYST_API_GUIDE.md"
        assert "auth-introspection.md" in guide.read_text()
