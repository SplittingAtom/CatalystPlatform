"""Shared fixtures for the SSO unit tests: a local RSA key minting Entra-like ID
tokens, an httpx.MockTransport mock of Entra (discovery, JWKS, token), an
in-memory SSO store and a fake GoTrue bridge."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Optional

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.fernet import Fernet

from core.sso.config import SsoConfig, load_sso_config
from core.sso.discovery import DiscoveryCache
from core.sso.errors import SsoFlowError
from core.sso.models import Provider, SessionRow, SsoUser

TENANT = "11111111-2222-4333-8444-555555555555"
OTHER_TENANT = "99999999-2222-4333-8444-555555555555"
CLIENT_ID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
CLIENT_SECRET = "s3cr3t-client-value"
AUTHORITY = "https://login.microsoftonline.com"
ISSUER = f"{AUTHORITY}/{TENANT}/v2.0"
PROVIDER_ID = "0f0f0f0f-0000-4000-8000-000000000001"
KID = "test-kid-1"
FERNET_KEY = Fernet.generate_key().decode()

PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwks_doc(key=PRIVATE_KEY, kid: str = KID) -> dict:
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    return {"keys": [{**jwk, "kid": kid, "use": "sig", "alg": "RS256"}]}


def discovery_doc(issuer: str = ISSUER, tenant: str = TENANT) -> dict:
    base = f"{AUTHORITY}/{tenant}"
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{base}/oauth2/v2.0/authorize",
        "token_endpoint": f"{base}/oauth2/v2.0/token",
        "jwks_uri": f"{base}/discovery/v2.0/keys",
        "response_types_supported": ["code", "id_token"],
        "id_token_signing_alg_values_supported": ["RS256"],
    }


def base_claims(nonce: str = "nonce-1", **overrides: Any) -> dict:
    now = int(time.time())
    claims = {
        "iss": ISSUER, "aud": CLIENT_ID, "tid": TENANT, "oid": "oid-alice",
        "sub": "pairwise-sub", "nonce": nonce, "iat": now, "nbf": now, "exp": now + 3600,
        "auth_time": now - 5, "name": "Alice Example", "upn": "alice@contoso.com",
        "preferred_username": "alice@contoso.com", "roles": ["Catalyst.DataEngineer"], "ver": "2.0",
    }
    claims.update(overrides)
    return {k: v for k, v in claims.items() if v is not None}


def mint(claims: dict, *, key=PRIVATE_KEY, kid: str = KID, alg: str = "RS256") -> str:
    return jwt.encode(claims, key, algorithm=alg, headers={"kid": kid})


def unsigned_token(claims: dict) -> str:
    """An ``alg: none`` token."""
    return jwt.encode(claims, None, algorithm="none", headers={"kid": KID})


class MockEntra:
    """httpx.MockTransport handler; ``id_token`` is what the token endpoint returns."""

    def __init__(self) -> None:
        self.discovery = discovery_doc()
        self.jwks = jwks_doc()
        self.id_token: Optional[str] = None
        self.token_status = 200
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(200, json=self.discovery)
        if path.endswith("/discovery/v2.0/keys"):
            return httpx.Response(200, json=self.jwks)
        if path.endswith("/oauth2/v2.0/token"):
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"id_token": self.id_token, "access_token": "entra-at",
                                             "token_type": "Bearer"})
        return httpx.Response(404)

    def cache(self) -> DiscoveryCache:
        transport = httpx.MockTransport(self.handler)
        return DiscoveryCache(client_factory=lambda: httpx.AsyncClient(transport=transport))


def make_provider(**overrides: Any) -> Provider:
    provider = Provider(id=PROVIDER_ID, slug="entra", display_name="Microsoft", tenant_id=TENANT,
                        client_id=CLIENT_ID, allowed_email_domains=("contoso.com",),
                        client_secret_enc=None, managed_by="secret")
    return replace(provider, **overrides)


def make_config(**env: str) -> SsoConfig:
    base = {"SSO_ENCRYPTION_KEY": FERNET_KEY, "SSO_PROVIDERS_FROM_SECRET": "entra",
            "SSO_ENTRA_TENANT_ID": TENANT, "SSO_ENTRA_CLIENT_ID": CLIENT_ID,
            "SSO_ENTRA_CLIENT_SECRET": CLIENT_SECRET}
    base.update(env)
    return load_sso_config(base)


def make_user(**overrides: Any) -> SsoUser:
    user = SsoUser(id=str(uuid.uuid4()), email="alice@contoso.com", display_name="Alice", is_active=True,
                   is_super_admin=False, setup_super_admin=False, is_idp_managed=False, role_id=None,
                   supabase_id=str(uuid.uuid4()))
    return replace(user, **overrides)


class FakeStore:
    """In-memory stand-in for SsoRepository (same method names)."""

    def __init__(self, provider: Optional[Provider] = None) -> None:
        self.providers: dict[str, Provider] = {}
        if provider:
            self.providers[provider.id] = provider
        self.users: dict[str, SsoUser] = {}
        self.passwords: set[str] = set()          # supabase ids with a password
        self.identities: dict[tuple[str, str], dict] = {}
        self.expected: set[tuple[str, str]] = set()
        self.mappings: list[tuple[str, str, str]] = []  # (provider, claim, group)
        self.escalating: set[str] = set()
        self.memberships: dict[tuple[str, str], Optional[str]] = {}  # (user, group) -> added_via
        self.sessions: dict[str, SessionRow] = {}
        self.audits: list[tuple[str, dict]] = []
        self.purged: list[tuple[str, dict]] = []
        self.groups_by_name: dict[str, str] = {}
        self.gotrue_users: dict[str, dict] = {}  # email -> {id, has_password, app_user_id}

    # providers / mappings
    def get_provider(self, provider_id):
        return self.providers.get(provider_id)

    def get_provider_by_slug(self, slug):
        return next((p for p in self.providers.values() if p.slug == slug), None)

    def list_providers(self, enabled_only=False):
        return [p for p in self.providers.values() if p.enabled or not enabled_only]

    def count_providers(self):
        return len(self.providers)

    def count_identities(self, provider_id):
        return sum(1 for (p, _) in self.identities if p == provider_id)

    def identity_counts(self):
        return {p.id: self.count_identities(p.id) for p in self.providers.values()}

    def group_exists(self, group_id):
        return True

    def is_idp_managed(self, user_id):
        user = self.users.get(user_id)
        return bool(user and user.is_idp_managed)

    def mapped_group_ids(self, provider_id, values):
        values = set(values)
        return {g for p, c, g in self.mappings if p == provider_id and c in values}

    def escalating_group_ids(self, group_ids):
        return set(group_ids) & self.escalating

    def group_ids_by_name(self, names):
        return {n: self.groups_by_name[n] for n in names if n in self.groups_by_name}

    def create_mapping(self, provider_id, claim_value, group_id, actor_id):
        key = (provider_id, claim_value, group_id)
        if key in self.mappings:
            return None
        self.mappings.append(key)
        return {"id": str(uuid.uuid4()), "provider_id": provider_id, "claim_value": claim_value,
                "group_id": group_id}

    # users / identities
    def add_user(self, user: SsoUser, *, password: bool = True) -> SsoUser:
        self.users[user.id] = user
        if password and user.supabase_id:
            self.passwords.add(user.supabase_id)
        return user

    def get_sso_user(self, user_id):
        return self.users.get(user_id)

    def get_sso_user_by_external_id(self, supabase_id):
        return next((u for u in self.users.values() if u.supabase_id == supabase_id), None)

    def find_user_by_email(self, email):
        return next((u for u in self.users.values() if u.email.lower() == email.lower()), None)

    def gotrue_user_by_email(self, email):
        """GoTrue users are those the test registered in ``gotrue_users`` (email -> record)."""
        return self.gotrue_users.get(email.lower())

    def has_password(self, supabase_id):
        return supabase_id in self.passwords

    def find_identity_user_id(self, provider_id, subject):
        row = self.identities.get((provider_id, subject))
        return row["user_id"] if row else None

    def create_identity(self, *, provider_id, subject, tenant_id, user_id, linked_via, email, actor_id=None):
        if (provider_id, subject) in self.identities or any(
                r["user_id"] == user_id and p == provider_id for (p, _), r in self.identities.items()):
            return False
        self.identities[(provider_id, subject)] = {"user_id": user_id, "linked_via": linked_via}
        return True

    def consume_expected_link(self, provider_id, user_id):
        if (provider_id, user_id) in self.expected:
            self.expected.discard((provider_id, user_id))
            return True
        return False

    def create_jit_user(self, *, email, display_name, subject):
        user = make_user(email=email, display_name=display_name, is_idp_managed=True, supabase_id=None)
        self.users[user.id] = user
        return user.id

    def set_supabase_id(self, user_id, supabase_id):
        self.users[user_id] = replace(self.users[user_id], supabase_id=supabase_id)

    def user_has_access(self, user_id):
        user = self.users[user_id]
        return user.is_super_admin or bool(user.role_id) or any(u == user_id for u, _ in self.memberships)

    def touch_sign_in(self, provider_id, subject, user_id):
        pass

    # memberships
    def managed_group_ids(self, user_id, provider_id):
        return {g for (u, g), via in self.memberships.items() if u == user_id and via == f"idp:{provider_id}"}

    def add_managed_memberships(self, user_id, provider_id, group_ids):
        added = set()
        for g in group_ids:
            if (user_id, g) not in self.memberships:
                self.memberships[(user_id, g)] = f"idp:{provider_id}"
                added.add(g)
        return added

    def remove_managed_memberships(self, user_id, provider_id, group_ids):
        removed = set()
        for g in group_ids:
            if self.memberships.get((user_id, g)) == f"idp:{provider_id}":
                del self.memberships[(user_id, g)]
                removed.add(g)
        return removed

    # sessions / audit
    def insert_session(self, *, session_id, provider_id, user_id, mfa_satisfied, acrs, amr, auth_time, expires_at):
        self.sessions[session_id] = SessionRow(session_id, provider_id, user_id, expires_at, True)

    def get_session(self, session_id):
        return self.sessions.get(session_id)

    def purge_sessions(self, scope, **kwargs):
        self.purged.append((scope, kwargs))
        if scope == "session":
            return 1 if self.sessions.pop(kwargs["session_id"], None) else 0
        count = len(self.sessions)
        if scope == "all":
            self.sessions.clear()
        return count

    def audit(self, event_type, **kwargs):
        self.audits.append((event_type.value, kwargs.get("details") or {}))


class FakeBridge:
    """GoTrue bridge double: users by email, sessions with a session_id claim."""

    JWT_SECRET = "bridge-test-secret-which-is-long-enough-42"

    def __init__(self) -> None:
        self.users: dict[str, dict] = {}   # id -> record
        self.created: list[str] = []
        self.sessions_for: list[str] = []

    def add(self, email: str, gotrue_id: Optional[str] = None) -> str:
        gotrue_id = gotrue_id or str(uuid.uuid4())
        self.users[gotrue_id] = {"id": gotrue_id, "email": email}
        return gotrue_id

    async def get_user(self, gotrue_id):
        return self.users.get(gotrue_id)

    async def find_user_by_email(self, email):
        return next((u for u in self.users.values() if u["email"].lower() == email.lower()), None)

    async def create_user(self, email, display_name):
        gotrue_id = self.add(email)
        self.created.append(email)
        return gotrue_id

    async def update_email(self, gotrue_id, email):
        self.users[gotrue_id] = {**self.users[gotrue_id], "email": email}

    async def create_session(self, email):
        record = await self.find_user_by_email(email)
        if record is None:
            raise SsoFlowError("sign_in_failed")
        self.sessions_for.append(email)
        session_id = str(uuid.uuid4())
        token = jwt.encode({"sub": record["id"], "session_id": session_id, "email": email,
                            "exp": int(time.time()) + 3600}, self.JWT_SECRET, algorithm="HS256")
        return {"access_token": token, "refresh_token": "rt-" + session_id, "expires_in": 3600,
                "token_type": "bearer", "user": {"id": record["id"]}}

    @classmethod
    def decode(cls, token: str):
        try:
            return jwt.decode(token, cls.JWT_SECRET, algorithms=["HS256"])
        except jwt.PyJWTError:
            return None


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
