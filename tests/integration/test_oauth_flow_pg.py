"""The authorization server end to end, over HTTP, on a real Postgres (CAT-355).

The routes in api/routes/oauth.py and oauth_admin.py run in a small app with
the real repository; only the edges are substituted: who is signed in (a test
middleware in place of GoTrue), the clock, the pending-request store (memory
instead of Valkey) and the fetch of client metadata documents.

Runs only when ``AUTH_TEST_DATABASE_URL`` is set (see oauth_support.py).
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import socket
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from api.middleware.rate_limit import SlidingWindowRateLimiter
from api.routes import oauth, oauth_admin
from api.routes import oauth_common as common
from core.oauth import client_metadata, tokens
from core.oauth.client_metadata import ClientDocument, MetadataError
from core.oauth.pending import PendingStore
from core.oauth.repository import OAuthRepository
from core.oauth.server import AuthorizationServer
from core.oauth.settings import Deployment, OAuthSettings
from core.permissions import ANONYMOUS_USER
from core.sso.one_time import MemoryKeyValue
from tests.integration.oauth_support import DB, Clock, _connect, fresh_database

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")

ISSUER = "https://api.example.test"
UI = "https://ui.example.test"
RESOURCE = "https://api.example.test/mcp"
FOUNDRY = "https://mcp.foundry.example.test/mcp"
CLIENT_ID = "https://kaiju.example.test/v1/oauth/client-metadata.json"
REDIRECT = "https://kaiju.example.test/v1/connector-grants/oauth/callback"
DAY = 86400


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


class World:
    """Everything a test can turn: settings, clock, documents, who is signed in."""

    def __init__(self, database: str) -> None:
        self.database = database
        self.clock = Clock()
        self.settings = OAuthSettings(enabled=True, dynamic_registration=False)
        self.deployment = Deployment(issuer=ISSUER, ui_base_url=UI, allowed_hosts=(), test_insecure_origins=())
        self.kv_clock = [0.0]
        self.pending = PendingStore(MemoryKeyValue(clock=lambda: self.kv_clock[0]))
        self.documents: dict[str, dict] = {}
        self.fetches: list[str] = []
        self.fetcher = self._fetch
        self.limiters: dict[str, SlidingWindowRateLimiter] = {}
        self.sessions: dict[str, object] = {}
        self.secrets_seen: list[str] = []  # every code, token and verifier a test handled

    def repo(self) -> OAuthRepository:
        return OAuthRepository(self.database, clock=self.clock, use_pool=False)

    def server(self) -> AuthorizationServer:
        return AuthorizationServer(repository=self.repo(), settings=lambda: self.settings,
                                   deployment=self.deployment, pending=lambda: self.pending,
                                   fetcher=lambda cid, dep: self.fetcher(cid, dep), clock=self.clock)

    async def _fetch(self, client_id: str, deployment: Deployment) -> ClientDocument:
        self.fetches.append(client_id)
        if client_id not in self.documents:
            raise MetadataError("bad_status")
        return client_metadata.validate_document(client_id, self.documents[client_id])

    def publish(self, client_id: str = CLIENT_ID, **overrides) -> str:
        self.documents[client_id] = {
            "client_id": client_id, "client_name": "Kaiju", "client_uri": "https://kaiju.example.test",
            "redirect_uris": [REDIRECT], "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": "none", **overrides}
        return client_id


@pytest.fixture(scope="module")
def database():
    with fresh_database("oauth_f") as url:
        yield url


@pytest.fixture
def sql(database):
    conn = _connect(database)
    yield conn.cursor()
    conn.close()


@pytest.fixture
def world(database, monkeypatch):
    w = World(database)
    monkeypatch.setattr("core.oauth.repository_base.record_audit_event", lambda *a, **k: None)
    monkeypatch.setattr(common, "get_server", w.server)
    monkeypatch.setattr(common, "get_repo", w.repo)
    monkeypatch.setattr(common, "_limiter", lambda per_minute: w.limiters.setdefault(
        str(per_minute), SlidingWindowRateLimiter(requests_per_minute=per_minute, requests_per_hour=per_minute * 30)))
    monkeypatch.setattr("api.middleware.permissions.is_auth_enabled", lambda: True)
    w.repo().save_resource(slug="catalyst-mcp", resource=RESOURCE, display_name="Catalyst")
    w.repo().save_resource(slug="foundry-mcp", resource=FOUNDRY, display_name="Foundry")
    w.publish()
    return w


@pytest.fixture
def http(world):
    app = FastAPI()

    @app.middleware("http")
    async def fake_sign_in(request: Request, call_next):
        # Stands in for the auth middleware: a session token names a person.
        header = request.headers.get("Authorization", "")
        request.state.user = world.sessions.get(header.removeprefix("Bearer ")) if header else None
        if request.headers.get("X-API-Key"):
            request.state.user = world.sessions.get(request.headers["X-API-Key"])
            request.state.authenticated_via = "api_key"
        return await call_next(request)

    app.include_router(oauth.router)
    app.include_router(oauth_admin.router)
    with TestClient(app, follow_redirects=False) as client:
        yield client


@pytest.fixture
def person(world, sql):
    def make(*, super_admin: bool = False, service_account: bool = False) -> dict:
        supabase_id = uuid4()
        sql.execute("INSERT INTO public.users (email, display_name, supabase_id, is_super_admin) "
                    "VALUES (%s, 'P', %s, %s) RETURNING id",
                    (f"p-{uuid4().hex[:10]}@example.test", str(supabase_id), super_admin))
        user_id = sql.fetchone()[0]
        session = f"session-{uuid4().hex}"
        world.sessions[session] = ANONYMOUS_USER.model_copy(update={
            "id": UUID(str(user_id)), "supabase_id": None if service_account else supabase_id,
            "email": "p@example.test", "is_super_admin": super_admin, "is_service_account": service_account})
        return {"id": str(user_id), "headers": {"Authorization": f"Bearer {session}"}, "session": session}
    return make


class Flow:
    """One client's walk through the endpoints, the way a real client makes it."""

    def __init__(self, http, world, person, *, client_id=CLIENT_ID, redirect_uri=REDIRECT, resource=RESOURCE,
                 scope="read write"):
        self.http, self.world, self.person = http, world, person
        self.client_id, self.redirect_uri, self.resource, self.scope = client_id, redirect_uri, resource, scope
        self.verifier, self.challenge = pkce()
        self.state = "st-" + secrets.token_urlsafe(24)
        world.secrets_seen.append(self.verifier)

    def params(self, **overrides) -> dict:
        params = {"response_type": "code", "client_id": self.client_id, "redirect_uri": self.redirect_uri,
                  "state": self.state, "code_challenge": self.challenge, "code_challenge_method": "S256",
                  "resource": self.resource, "scope": self.scope}
        params.update(overrides)
        return {k: v for k, v in params.items() if v is not None}

    def authorize(self, **overrides):
        return self.http.get("/oauth/authorize", params=self.params(**overrides))

    def request_id(self, **overrides) -> str:
        response = self.authorize(**overrides)
        assert response.status_code == 302, response.text
        location = urlsplit(response.headers["location"])
        assert f"{location.scheme}://{location.netloc}{location.path}" == f"{UI}/oauth/consent"
        return parse_qs(location.query)["request"][0]

    def decide(self, request_id: str, decision: str = "approve", headers=None):
        return self.http.post(f"/oauth/consent/{request_id}", json={"decision": decision},
                              headers=headers or self.person["headers"])

    def code(self, decision: str = "approve", **overrides) -> str:
        response = self.decide(self.request_id(**overrides), decision)
        assert response.status_code == 200, response.text
        back = urlsplit(response.json()["redirect_to"])
        query = parse_qs(back.query)
        assert response.json()["redirect_to"].startswith(self.redirect_uri)
        assert query["state"] == [self.state] and query["iss"] == [ISSUER]
        self.world.secrets_seen.append(query["code"][0])
        return query["code"][0]

    def token_form(self, code_value: str, **overrides) -> dict:
        form = {"grant_type": "authorization_code", "code": code_value, "redirect_uri": self.redirect_uri,
                "client_id": self.client_id, "code_verifier": self.verifier, "resource": self.resource}
        form.update(overrides)
        return {k: v for k, v in form.items() if v is not None}

    def exchange(self, code: str, **overrides):
        response = self.http.post("/oauth/token", data=self.token_form(code, **overrides))
        self._remember(response)
        return response

    def refresh(self, refresh_token: str, **overrides):
        form = {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": self.client_id,
                "resource": self.resource}
        form.update(overrides)
        response = self.http.post("/oauth/token", data={k: v for k, v in form.items() if v is not None})
        self._remember(response)
        return response

    def connect(self) -> dict:
        response = self.exchange(self.code())
        assert response.status_code == 200, response.text
        return response.json()

    def _remember(self, response) -> None:
        if response.status_code == 200:
            body = response.json()
            self.world.secrets_seen += [body["access_token"], body["refresh_token"]]


@pytest.fixture
def flow(http, world, person):
    def make(**kwargs) -> Flow:
        who = kwargs.pop("who", None) or person()
        return Flow(http, world, who, **kwargs)
    return make


def oauth_error(response, error: str, status: int = 400) -> None:
    assert response.status_code == status, response.text
    assert response.json()["error"] == error and set(response.json()) == {"error", "error_description"}
    assert response.headers["cache-control"] == "no-store"


def refused(response, code: str, status: int = 400) -> None:
    """A refusal page: shown to the person, never a redirect to the client."""
    assert response.status_code == status, response.text
    assert "location" not in response.headers and response.headers["content-type"].startswith("text/html")
    assert f"<code>{code}</code>" in response.text and "default-src 'none'" in response.headers[
        "content-security-policy"]


def client_error(response, error: str, flow_: Flow) -> None:
    """An error sent back to the client's own redirect address, with state and iss."""
    assert response.status_code == 302, response.text
    assert response.headers["location"].startswith(flow_.redirect_uri + "?")
    query = parse_qs(urlsplit(response.headers["location"]).query)
    assert query["error"] == [error] and query["state"] == [flow_.state] and query["iss"] == [ISSUER]
    assert "code" not in query


# -- ac-1: metadata ----------------------------------------------------------------

def test_metadata_is_valid_rfc8414_and_carries_what_mcp_requires(http, world):
    response = http.get("/.well-known/oauth-authorization-server")
    assert response.status_code == 200 and response.headers["content-type"] == "application/json"
    doc = response.json()
    # RFC 8414 section 2: required, and response_types_supported.
    assert doc["issuer"] == ISSUER
    assert doc["authorization_endpoint"] == f"{ISSUER}/oauth/authorize"
    assert doc["token_endpoint"] == f"{ISSUER}/oauth/token"
    assert doc["response_types_supported"] == ["code"]
    # RFC 8414 section 3.3 / MCP: the issuer is the origin the document is served from, no path.
    assert urlsplit(doc["issuer"]).path == "" and not doc["issuer"].endswith("/")
    # MCP 2026-07-28 authorization pages.
    assert doc["code_challenge_methods_supported"] == ["S256"]                # PKCE; "plain" is not offered
    assert doc["client_id_metadata_document_supported"] is True              # the recommended registration
    assert doc["authorization_response_iss_parameter_supported"] is True     # RFC 9207
    assert doc["grant_types_supported"] == ["authorization_code", "refresh_token"]
    assert doc["token_endpoint_auth_methods_supported"] == ["none"]
    assert doc["scopes_supported"] == ["read", "write"]                      # D5
    assert doc["revocation_endpoint"] == f"{ISSUER}/oauth/revoke"
    assert "registration_endpoint" not in doc                                # D3: off by default
    assert "offline_access" not in doc["scopes_supported"]
    # What Kaiju's client insists on: no null anywhere, no query string in any endpoint, https.
    assert None not in doc.values()
    for key, value in doc.items():
        if key.endswith("_endpoint"):
            parts = urlsplit(value)
            assert parts.scheme == "https" and not parts.query and not parts.fragment
            assert value.startswith(ISSUER + "/")


def test_metadata_advertises_registration_only_while_the_switch_is_on(http, world):
    world.settings = replace(world.settings, dynamic_registration=True)
    assert http.get("/.well-known/oauth-authorization-server").json()["registration_endpoint"] == \
        f"{ISSUER}/oauth/register"


# -- ac-2: authorization code with PKCE ----------------------------------------------

def test_authorization_code_flow_end_to_end(flow, world, http):
    f = flow()
    request_id = f.request_id()

    view = http.get(f"/oauth/consent/{request_id}", headers=f.person["headers"])
    assert view.status_code == 200 and view.headers["cache-control"] == "no-store"
    assert view.json() == {
        "client": {"name": "Kaiju", "kind": "metadata_document", "client_id": CLIENT_ID,
                   "verified_host": "kaiju.example.test", "client_uri": "https://kaiju.example.test",
                   "first_seen_at": view.json()["client"]["first_seen_at"]},
        "redirect_uri": REDIRECT, "redirect_host": "kaiju.example.test", "redirect_is_loopback": False,
        "resource": {"name": "Catalyst", "address": RESOURCE},
        "scope": ["read", "write"], "already_granted": [], "consent_required": True}

    approved = f.decide(request_id)
    assert approved.status_code == 200 and approved.headers["cache-control"] == "no-store"
    back = parse_qs(urlsplit(approved.json()["redirect_to"]).query)
    assert set(back) == {"code", "state", "iss"} and back["state"] == [f.state] and back["iss"] == [ISSUER]
    assert tokens.is_kind(back["code"][0], tokens.CODE)

    response = f.exchange(back["code"][0])
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store" and response.headers["pragma"] == "no-cache"
    body = response.json()
    assert set(body) == {"access_token", "token_type", "expires_in", "refresh_token", "scope"}
    assert body["token_type"] == "Bearer" and body["expires_in"] == 3600 and body["scope"] == "read write"
    assert isinstance(body["expires_in"], int) and None not in body.values()  # Kaiju refuses "3600" and null
    assert tokens.is_kind(body["access_token"], tokens.ACCESS)
    assert tokens.is_kind(body["refresh_token"], tokens.REFRESH)

    info = world.repo().resolve_token(body["access_token"])
    assert (info.user_id, info.client_id, info.resource, info.scope) == (
        f.person["id"], CLIENT_ID, RESOURCE, ("read", "write"))  # bound to person, client and resource


def test_wrong_verifier_is_refused_and_the_code_is_spent(flow):
    f = flow()
    code = f.code()
    other_verifier, _ = pkce()
    oauth_error(f.exchange(code, code_verifier=other_verifier), "invalid_grant")
    oauth_error(f.exchange(code), "invalid_grant")  # the right verifier gets no second try


def test_reused_code_is_refused_and_ends_the_tokens_it_produced(flow, world):
    f = flow()
    code = f.code()
    first = f.exchange(code)
    assert first.status_code == 200
    oauth_error(f.exchange(code), "invalid_grant")
    assert world.repo().resolve_token(first.json()["access_token"]) is None
    oauth_error(f.refresh(first.json()["refresh_token"]), "invalid_grant")


@pytest.mark.parametrize("redirect_uri", [
    "https://evil.example.test/callback", REDIRECT + "/", REDIRECT + "?x=1", REDIRECT.replace("https", "http"),
    REDIRECT.replace("kaiju", "KAIJU"), "https://kaiju.example.test.evil.test/v1/connector-grants/oauth/callback",
    "https://kaiju.example.test:8443/v1/connector-grants/oauth/callback", None, "",
])
def test_redirect_mismatch_at_authorize_is_never_redirected(flow, redirect_uri):
    refused(flow().authorize(redirect_uri=redirect_uri), "invalid_redirect_uri")


def test_redirect_mismatch_at_the_token_endpoint(flow):
    f = flow()
    oauth_error(f.exchange(f.code(), redirect_uri="https://evil.example.test/callback"), "invalid_grant")


@pytest.mark.parametrize("resource", [
    None, "", "https://unknown.example.test/mcp", RESOURCE + "/", RESOURCE.upper(), RESOURCE + "#x",
    "https://api.example.test", "not a url",
])
def test_missing_or_unknown_resource_at_authorize(flow, resource):
    f = flow()
    client_error(f.authorize(resource=resource), "invalid_target", f)


def test_disabled_resource_is_unknown(flow, world):
    world.repo().save_resource(slug="foundry-mcp", resource=FOUNDRY, display_name="Foundry", enabled=False)
    try:
        f = flow(resource=FOUNDRY)
        client_error(f.authorize(), "invalid_target", f)
    finally:
        world.repo().save_resource(slug="foundry-mcp", resource=FOUNDRY, display_name="Foundry")


def test_resource_is_required_and_bound_at_the_token_endpoint(flow, world):
    f = flow()
    oauth_error(f.exchange(f.code(), resource=None), "invalid_target")
    # A code for the Catalyst server cannot be redeemed for the Foundry server.
    oauth_error(f.exchange(f.code(), resource=FOUNDRY), "invalid_target")
    body = f.connect()
    assert world.repo().resolve_token(body["access_token"]).resource == RESOURCE


def test_a_code_belongs_to_the_client_it_was_issued_to(flow, world):
    world.publish("https://other.example.test/client.json", redirect_uris=[REDIRECT])
    f = flow()
    oauth_error(f.exchange(f.code(), client_id="https://other.example.test/client.json"), "invalid_grant")


def test_code_expires_after_sixty_seconds(flow, world):
    f = flow()
    code = f.code()
    world.clock.advance(61)
    oauth_error(f.exchange(code), "invalid_grant")


@pytest.mark.parametrize("overrides,error", [
    ({"code_challenge": None}, "invalid_request"),
    ({"code_challenge": "too-short"}, "invalid_request"),
    ({"code_challenge_method": "plain"}, "invalid_request"),
    ({"code_challenge_method": None}, "invalid_request"),       # the OAuth default would be "plain"
    ({"response_type": "token"}, "unsupported_response_type"),
    ({"response_type": None}, "unsupported_response_type"),
    ({"scope": "read admin"}, "invalid_scope"),
    ({"scope": "offline_access"}, "invalid_scope"),
    ({"scope": "read  write"}, "invalid_scope"),
])
def test_invalid_requests_go_back_to_the_client_with_state_and_iss(flow, overrides, error):
    f = flow()
    client_error(f.authorize(**overrides), error, f)


def test_a_parameter_sent_twice_is_refused_without_redirect(flow, http):
    f = flow()
    query = list(f.params().items()) + [("redirect_uri", "https://evil.example.test/cb")]
    refused(http.get("/oauth/authorize", params=query), "invalid_request")


def test_token_endpoint_requires_every_parameter_once_and_form_encoding(flow, http):
    f = flow()
    code = f.code()
    for missing in ("client_id", "code", "redirect_uri", "code_verifier"):
        oauth_error(http.post("/oauth/token", data=f.token_form(code, **{missing: None})), "invalid_request")
    oauth_error(http.post("/oauth/token", json=f.token_form(code)), "invalid_request")
    doubled = "&".join(f"{k}={v}" for k, v in f.token_form(code).items()) + "&client_id=x"
    oauth_error(http.post("/oauth/token", content=doubled,
                          headers={"content-type": "application/x-www-form-urlencoded"}), "invalid_request")
    oauth_error(http.post("/oauth/token", data={"grant_type": "password", "username": "a", "password": "b"}),
                "unsupported_grant_type")
    oauth_error(http.post("/oauth/token", data={"grant_type": "client_credentials"}), "unsupported_grant_type")
    assert f.exchange(code).status_code == 200  # none of the malformed requests spent the code


def test_state_survives_untouched_including_a_long_one(flow):
    f = flow()
    f.state = "k" * 700 + "+/= &%"  # Kaiju's sealed state is about 660 characters
    f.code()
    too_long = flow()
    response = too_long.authorize(state="s" * 4097)
    assert response.status_code == 302 and "state=" not in response.headers["location"]
    assert "error=invalid_request" in response.headers["location"]


def test_no_scope_asks_for_read_only(flow, world):
    f = flow(scope=None)
    assert f.connect()["scope"] == "read"


# -- ac-3: client metadata documents ---------------------------------------------------

def test_metadata_document_client_is_fetched_once_and_cached(flow, world, sql):
    client_id = world.publish(f"https://app-{uuid4().hex[:8]}.example.test/client.json")
    flow(client_id=client_id).connect()
    flow(client_id=client_id).connect()
    assert world.fetches.count(client_id) == 1
    sql.execute("SELECT kind, client_name, redirect_uris, metadata FROM public.oauth_clients WHERE client_id = %s",
                (client_id,))
    kind, name, redirects, metadata = sql.fetchone()
    assert (kind, name, redirects) == ("metadata_document", "Kaiju", [REDIRECT])
    assert metadata["client_name"] == "Kaiju"
    sql.execute("SELECT count(*) FROM public.auth_audit_log WHERE event_type = 'oauth_client_registered' "
                "AND details->>'oauth_client_id' = (SELECT id::text FROM public.oauth_clients WHERE client_id = %s)",
                (client_id,))
    assert sql.fetchone()[0] == 1  # the first connection by a new client is audited, once


def test_stale_document_is_refetched_and_a_removed_redirect_stops_working(flow, world):
    client_id = world.publish(f"https://app-{uuid4().hex[:8]}.example.test/client.json")
    flow(client_id=client_id).connect()
    world.publish(client_id, redirect_uris=["https://kaiju.example.test/new-callback"])
    flow(client_id=client_id).connect()                     # still cached
    world.clock.advance(3601)
    refused(flow(client_id=client_id).authorize(), "invalid_redirect_uri")
    assert world.fetches.count(client_id) == 2
    flow(client_id=client_id, redirect_uri="https://kaiju.example.test/new-callback").connect()


def test_unfetchable_document_aborts_and_is_not_cached(flow, world, sql):
    client_id = f"https://gone-{uuid4().hex[:8]}.example.test/client.json"
    refused(flow(client_id=client_id).authorize(), "client_metadata_unavailable")
    refused(flow(client_id=client_id).authorize(), "client_metadata_unavailable")
    assert world.fetches.count(client_id) == 2  # an error is never cached
    sql.execute("SELECT count(*) FROM public.oauth_clients WHERE client_id = %s", (client_id,))
    assert sql.fetchone()[0] == 0


def _real_fetcher(address: str, document: dict, seen: list):
    def resolve(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json=document)

    async def fetch(client_id, deployment):
        return await client_metadata.fetch_client_document(
            client_id, deployment, resolve=resolve, transport=httpx.MockTransport(handler))
    return fetch


@pytest.mark.parametrize("address", ["10.42.0.17", "192.168.1.80", "127.0.0.1", "169.254.169.254", "100.64.0.1"])
def test_document_on_a_private_address_is_refused_without_a_request(flow, world, sql, address):
    client_id = f"https://internal-{uuid4().hex[:8]}.example.test/client.json"
    seen: list = []
    world.fetcher = _real_fetcher(address, {"client_id": client_id, "client_name": "x",
                                            "redirect_uris": [REDIRECT]}, seen)
    refused(flow(client_id=client_id).authorize(), "client_metadata_unavailable")
    assert seen == []
    sql.execute("SELECT details->>'reason' FROM public.auth_audit_log WHERE event_type = 'oauth_request_refused' "
                "ORDER BY id DESC LIMIT 1")
    assert sql.fetchone()[0] == "client_metadata_blocked_address"


def test_document_with_a_mismatched_client_id_is_refused(flow, world, sql):
    client_id = f"https://honest-{uuid4().hex[:8]}.example.test/client.json"
    seen: list = []
    world.fetcher = _real_fetcher("93.184.216.34", {"client_id": CLIENT_ID, "client_name": "Kaiju",
                                                    "redirect_uris": [REDIRECT]}, seen)
    refused(flow(client_id=client_id).authorize(), "client_metadata_unavailable")
    assert len(seen) == 1
    sql.execute("SELECT details->>'reason' FROM public.auth_audit_log WHERE event_type = 'oauth_request_refused' "
                "ORDER BY id DESC LIMIT 1")
    assert sql.fetchone()[0] == "client_metadata_client_id_mismatch"
    sql.execute("SELECT count(*) FROM public.oauth_clients WHERE client_id = %s", (client_id,))
    assert sql.fetchone()[0] == 0


@pytest.mark.parametrize("client_id", [
    "http://kaiju.example.test/client.json", "https://kaiju.example.test", "https://kaiju.example.test/c?x=1",
    "https://kaiju.example.test/c#f", "https://u:p@kaiju.example.test/c", "ftp://kaiju.example.test/c",
    "cmcp_client_unknown", "", None,
])
def test_client_ids_that_are_not_ours_or_documents_are_refused_without_a_fetch(flow, world, client_id):
    before = len(world.fetches)
    refused(flow(client_id=client_id).authorize(), "invalid_client")
    assert len(world.fetches) == before


def test_blocked_client_is_refused_before_any_fetch_and_cannot_finish_a_pending_request(flow, world, http):
    client_id = world.publish(f"https://bad-{uuid4().hex[:8]}.example.test/client.json")
    f = flow(client_id=client_id)
    body = f.connect()
    pending_request = f.request_id()
    row = world.repo().get_client(client_id)
    world.repo().set_client_blocked(row.id, True)
    before = len(world.fetches)
    world.clock.advance(7200)  # even a stale cache does not trigger a fetch for a blocked client
    refused(flow(client_id=client_id).authorize(), "client_blocked", 403)
    assert len(world.fetches) == before
    for call in (http.get(f"/oauth/consent/{pending_request}", headers=f.person["headers"]),
                 f.decide(pending_request)):
        assert call.status_code == 403 and call.json()["detail"]["code"] == "client_blocked"
    oauth_error(f.refresh(body["refresh_token"]), "invalid_grant")
    assert world.repo().resolve_token(body["access_token"]) is None


# -- ac-4: dynamic registration ---------------------------------------------------------

REGISTRATION = {"client_name": "Cursor", "redirect_uris": ["http://127.0.0.1/callback"],
                "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                "token_endpoint_auth_method": "client_secret_basic", "application_type": "native"}


def test_dynamic_registration_answers_404_while_the_switch_is_off(http, world, sql):
    sql.execute("SELECT count(*) FROM public.oauth_clients")
    before = sql.fetchone()[0]
    response = http.post("/oauth/register", json=REGISTRATION)
    assert response.status_code == 404 and response.json() == {"error": "not_found"}
    assert http.post("/oauth/register", content=b"junk").status_code == 404  # nothing is even parsed
    sql.execute("SELECT count(*) FROM public.oauth_clients")
    assert sql.fetchone()[0] == before


def test_dynamic_registration_works_when_on_and_the_client_can_connect(http, world, flow):
    world.settings = replace(world.settings, dynamic_registration=True)
    response = http.post("/oauth/register", json=REGISTRATION)
    assert response.status_code == 201 and response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["client_id"].startswith("cmcp_client_") and isinstance(body["client_id_issued_at"], int)
    assert body["token_endpoint_auth_method"] == "none"   # no secret is ever issued
    assert "client_secret" not in body and None not in body.values()
    assert body["redirect_uris"] == ["http://127.0.0.1/callback"] and body["application_type"] == "native"
    assert world.repo().get_client(body["client_id"]).kind == "dynamic"
    # Loopback: the port is the client's to choose at run time (RFC 8252).
    f = flow(client_id=body["client_id"], redirect_uri="http://127.0.0.1:53124/callback")
    assert f.connect()["scope"] == "read write"
    world.settings = replace(world.settings, dynamic_registration=False)
    assert http.post("/oauth/register", json=REGISTRATION).status_code == 404
    flow(client_id=body["client_id"], redirect_uri="http://127.0.0.1:53124/callback").connect()  # still known


@pytest.mark.parametrize("change,error", [
    ({"redirect_uris": []}, "invalid_redirect_uri"),
    ({"redirect_uris": ["http://app.example.test/cb"]}, "invalid_redirect_uri"),
    ({"redirect_uris": ["cursor://cb"]}, "invalid_redirect_uri"),
    ({"redirect_uris": None}, "invalid_redirect_uri"),
    ({"grant_types": ["client_credentials"]}, "invalid_client_metadata"),
    ({"grant_types": ["authorization_code", "implicit"]}, "invalid_client_metadata"),
    ({"response_types": ["token"]}, "invalid_client_metadata"),
])
def test_dynamic_registration_refuses_bad_metadata(http, world, change, error):
    world.settings = replace(world.settings, dynamic_registration=True)
    oauth_error(http.post("/oauth/register", json={**REGISTRATION, **change}), error)
    oauth_error(http.post("/oauth/register", content=b"not json",
                          headers={"content-type": "application/json"}), "invalid_client_metadata")


# -- ac-5: refresh, reuse detection, lifetimes --------------------------------------------

def test_refresh_rotates_and_the_old_token_then_ends_the_grant(flow, world, sql):
    f = flow()
    first = f.connect()
    response = f.refresh(first["refresh_token"])
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    second = response.json()
    assert second["refresh_token"] != first["refresh_token"] and second["access_token"] != first["access_token"]
    assert second["token_type"] == "Bearer" and second["expires_in"] == 3600 and second["scope"] == "read write"
    assert world.repo().resolve_token(second["access_token"]) is not None

    oauth_error(f.refresh(first["refresh_token"]), "invalid_grant")   # reuse of the spent token
    assert world.repo().resolve_token(second["access_token"]) is None  # ended everything
    oauth_error(f.refresh(second["refresh_token"]), "invalid_grant")
    sql.execute("SELECT revoked_reason FROM public.oauth_grants WHERE user_id = %s", (f.person["id"],))
    assert sql.fetchall() == [("refresh_reuse",)]


def test_refresh_as_kaiju_sends_it_without_scope_and_as_others_without_resource(flow):
    f = flow()
    body = f.connect()
    again = f.refresh(body["refresh_token"], scope=None)      # Kaiju: resource and client_id, no scope
    assert again.status_code == 200 and again.json()["scope"] == "read write"
    third = f.refresh(again.json()["refresh_token"], resource=None)
    assert third.status_code == 200


def test_refresh_refusals_spend_nothing(flow, world):
    world.publish("https://other.example.test/client.json")
    f = flow(scope="read")
    body = f.connect()
    oauth_error(f.refresh(body["refresh_token"], scope="read write"), "invalid_scope")   # never widens
    oauth_error(f.refresh(body["refresh_token"], resource=FOUNDRY), "invalid_target")    # never re-targets
    oauth_error(f.refresh(body["refresh_token"], client_id="https://other.example.test/client.json"),
                "invalid_grant")
    oauth_error(f.refresh(body["refresh_token"], client_id=None), "invalid_request")
    oauth_error(f.refresh(None), "invalid_request")
    oauth_error(f.refresh(body["access_token"]), "invalid_grant")       # an access token is not a refresh token
    oauth_error(f.refresh(tokens.generate(tokens.REFRESH)), "invalid_grant")
    assert f.refresh(body["refresh_token"]).status_code == 200


def test_thirty_day_slide_and_ninety_day_limit(flow, world):
    f = flow()
    token = f.connect()["refresh_token"]
    for _ in range(3):                      # days 29, 58, 87: alive only because each use slides it
        world.clock.advance(29 * DAY)
        response = f.refresh(token)
        assert response.status_code == 200
        token = response.json()["refresh_token"]
    world.clock.advance(3 * DAY - 120)      # two minutes before day 90
    last = f.refresh(token)
    assert last.status_code == 200 and last.json()["expires_in"] == 120   # the access token is clamped too
    world.clock.advance(121)
    assert world.repo().resolve_token(last.json()["access_token"]) is None
    oauth_error(f.refresh(last.json()["refresh_token"]), "invalid_grant")

    idle = flow()
    token = idle.connect()["refresh_token"]
    world.clock.advance(30 * DAY + 1)
    oauth_error(idle.refresh(token), "invalid_grant")


def test_both_limits_are_settings_and_a_lowered_one_reaches_existing_connections(flow, world):
    world.settings = replace(world.settings, refresh_days=7, max_days=14)
    short = flow()
    token = short.connect()["refresh_token"]
    world.clock.advance(7 * DAY + 1)
    oauth_error(short.refresh(token), "invalid_grant")

    world.settings = replace(world.settings, refresh_days=30, max_days=90)
    f = flow()
    token = f.connect()["refresh_token"]
    world.clock.advance(10 * DAY)
    world.settings = replace(world.settings, refresh_days=30, max_days=5)   # the administrator tightens it
    oauth_error(f.refresh(token), "invalid_grant")


# -- consent endpoint rules -----------------------------------------------------------------

def test_consent_needs_a_signed_in_person_not_a_key(flow, world, http, person):
    f = flow()
    request_id = f.request_id()
    assert http.get(f"/oauth/consent/{request_id}").status_code == 401
    assert http.post(f"/oauth/consent/{request_id}", json={"decision": "approve"}).status_code == 401
    key_headers = {"X-API-Key": f.person["session"]}              # same person, but by key
    service = person(service_account=True)["headers"]
    for headers in (key_headers, service):
        got = http.post(f"/oauth/consent/{request_id}", json={"decision": "approve"}, headers=headers)
        assert got.status_code == 403 and got.json()["detail"]["code"] == "session_required"
    assert f.decide(request_id).status_code == 200  # the refused attempts spent nothing


def test_a_request_is_decided_once(flow):
    f = flow()
    request_id = f.request_id()
    assert f.decide(request_id).status_code == 200
    again = f.decide(request_id)
    assert again.status_code == 410 and again.json()["detail"]["code"] == "request_expired"


def test_a_request_expires_after_ten_minutes(flow, world, http):
    f = flow()
    request_id = f.request_id()
    world.kv_clock[0] += 601
    assert f.decide(request_id).status_code == 410
    assert http.get(f"/oauth/consent/{'x' * 43}", headers=f.person["headers"]).status_code == 410
    assert http.get("/oauth/consent/short", headers=f.person["headers"]).status_code == 410


def test_declining_returns_access_denied_and_is_audited(flow, sql):
    f = flow()
    response = f.decide(f.request_id(), "deny")
    assert response.status_code == 200
    query = parse_qs(urlsplit(response.json()["redirect_to"]).query)
    assert query["error"] == ["access_denied"] and query["state"] == [f.state] and query["iss"] == [ISSUER]
    assert "code" not in query
    sql.execute("SELECT count(*) FROM public.oauth_grants WHERE user_id = %s", (f.person["id"],))
    assert sql.fetchone()[0] == 0
    sql.execute("SELECT count(*) FROM public.auth_audit_log WHERE event_type = 'oauth_consent_denied' "
                "AND user_id = %s", (f.person["id"],))
    assert sql.fetchone()[0] == 1


def test_remembered_consent_continues_and_a_wider_scope_asks_again(flow, person, http):
    who = person()
    flow(who=who, scope="read").connect()

    again = flow(who=who, scope="read")
    request_id = again.request_id()
    view = http.get(f"/oauth/consent/{request_id}", headers=who["headers"]).json()
    assert view["consent_required"] is False and view["already_granted"] == ["read"]
    assert again.decide(request_id, "continue").status_code == 200

    wider = flow(who=who, scope="read write")
    request_id = wider.request_id()
    view = http.get(f"/oauth/consent/{request_id}", headers=who["headers"]).json()
    assert view["consent_required"] is True and view["already_granted"] == ["read"]
    refused_continue = wider.decide(request_id, "continue")
    assert refused_continue.status_code == 409 and refused_continue.json()["detail"]["code"] == "consent_required"
    assert wider.decide(request_id, "approve").status_code == 200   # "continue" did not spend the request

    someone_else = flow(scope="read")                               # consent is per person
    assert someone_else.decide(someone_else.request_id(), "continue").status_code == 409
    other_server = flow(who=who, scope="read", resource=FOUNDRY)    # and per resource
    assert other_server.decide(other_server.request_id(), "continue").status_code == 409


def test_unknown_decision_is_rejected(flow, http):
    f = flow()
    request_id = f.request_id()
    assert http.post(f"/oauth/consent/{request_id}", json={"decision": "yes"},
                     headers=f.person["headers"]).status_code == 422
    assert f.decide(request_id).status_code == 200


# -- revocation, the off switch, rate limits --------------------------------------------------

def test_revocation_endpoint(flow, world, http):
    f = flow()
    body = f.connect()
    assert http.post("/oauth/revoke", data={"token": "garbage"}).status_code == 200      # RFC 7009: always 200
    assert http.post("/oauth/revoke", data={"token": body["refresh_token"],
                                            "client_id": "https://other.example.test/c.json"}).status_code == 200
    assert world.repo().resolve_token(body["access_token"]) is not None                  # not theirs to revoke
    ok = http.post("/oauth/revoke", data={"token": body["refresh_token"], "client_id": CLIENT_ID,
                                          "token_type_hint": "refresh_token"})
    assert ok.status_code == 200 and ok.content == b"" and ok.headers["cache-control"] == "no-store"
    assert world.repo().resolve_token(body["access_token"]) is None
    oauth_error(f.refresh(body["refresh_token"]), "invalid_grant")
    oauth_error(http.post("/oauth/revoke", data={"client_id": CLIENT_ID}), "invalid_request")


def test_switched_off_everything_refuses_and_connections_are_kept_for_later(flow, world, http):
    f = flow()
    body = f.connect()
    request_id = f.request_id()
    world.settings = replace(world.settings, enabled=False)
    assert http.get("/.well-known/oauth-authorization-server").status_code == 404
    refused(f.authorize(), "disabled", 404)
    for call in (http.get(f"/oauth/consent/{request_id}", headers=f.person["headers"]), f.decide(request_id)):
        assert call.status_code == 404 and call.json()["detail"]["code"] == "disabled"
    # Not invalid_grant: a client must not discard its connection over a pause.
    oauth_error(f.refresh(body["refresh_token"]), "temporarily_unavailable", 503)
    assert http.post("/oauth/register", json=REGISTRATION).status_code == 404
    world.settings = replace(world.settings, enabled=True)
    assert f.refresh(body["refresh_token"]).status_code == 200


DESK = "https://desk.example.test"       # a web application, such as Hadron


@pytest.mark.parametrize("off,on", [("mcp", "web"), ("web", "mcp")])
def test_each_switch_stops_its_own_kind_and_leaves_the_other_working(flow, world, http, off, on):
    world.repo().save_resource(slug="desk", resource=DESK, display_name="Desk", kind="web")
    world.settings = replace(world.settings, enabled=True, web_enabled=True)
    flows = {"mcp": flow(), "web": flow(resource=DESK)}
    bodies = {kind: f.connect() for kind, f in flows.items()}
    parked = {kind: f.request_id() for kind, f in flows.items()}
    code = flows[off].code()
    world.settings = replace(world.settings, enabled=off != "mcp", web_enabled=off != "web")

    stopped, working = flows[off], flows[on]
    refused(stopped.authorize(), "disabled", 404)
    for call in (http.get(f"/oauth/consent/{parked[off]}", headers=stopped.person["headers"]),
                 stopped.decide(parked[off])):
        assert call.status_code == 404 and call.json()["detail"]["code"] == "disabled"
    oauth_error(stopped.exchange(code), "temporarily_unavailable", 503)
    oauth_error(stopped.refresh(bodies[off]["refresh_token"]), "temporarily_unavailable", 503)

    assert http.get("/.well-known/oauth-authorization-server").status_code == 200
    assert working.decide(parked[on]).status_code == 200
    assert working.refresh(bodies[on]["refresh_token"]).status_code == 200
    assert "access_token" in flow(resource=working.resource).connect()

    # Nothing was used up while it was off.
    world.settings = replace(world.settings, enabled=True, web_enabled=True)
    assert stopped.exchange(code).status_code == 200
    assert stopped.refresh(bodies[off]["refresh_token"]).status_code == 200


def test_with_mcp_off_an_unknown_server_is_refused_without_fetching_the_client(flow, world):
    world.settings = replace(world.settings, enabled=False, web_enabled=True)
    before = list(world.fetches)
    for resource in (RESOURCE, "https://nowhere.example.test/mcp", None):
        refused(flow(client_id="https://new.example.test/client.json").authorize(resource=resource), "disabled", 404)
    assert world.fetches == before


def test_a_web_resource_named_for_an_mcp_token_does_not_get_past_the_mcp_switch(flow, world):
    world.repo().save_resource(slug="desk", resource=DESK, display_name="Desk", kind="web")
    f = flow()
    body, code = f.connect(), f.code()
    world.settings = replace(world.settings, enabled=False, web_enabled=True)
    oauth_error(f.exchange(code, resource=DESK), "temporarily_unavailable", 503)
    oauth_error(f.refresh(body["refresh_token"], resource=DESK), "temporarily_unavailable", 503)


def test_isotope_signs_people_in_at_its_registered_address_and_no_other(flow, world, http, person):
    """The guide's registration (CAT-352): the console asks to read, an agent may ask to write."""
    world.settings = replace(world.settings, web_enabled=True)
    admin = person(super_admin=True)["headers"]
    address, callback = "https://isotope.example.test", "https://isotope.example.test/auth/callback"
    assert http.put("/oauth/admin/resources/isotope", headers=admin, json={
        "resource": address, "display_name": "Isotope", "scopes": ["read", "write"], "kind": "web"}).status_code == 200
    made = http.post("/oauth/admin/clients", headers=admin,
                     json={"client_name": "Isotope", "redirect_uris": [callback]})
    assert made.status_code == 201
    client_id = made.json()["client_id"]
    console = flow(client_id=client_id, redirect_uri=callback, resource=address, scope="read")
    assert console.connect()["scope"] == "read"
    for elsewhere in ("https://isotope.evil.test/auth/callback", callback + "/more", callback + "?next=/",
                      "http://isotope.example.test/auth/callback"):
        refused(flow(client_id=client_id, redirect_uri=elsewhere, resource=address, scope="read").authorize(),
                "invalid_redirect_uri")
    assert "write" in flow(resource=address, scope="read write").connect()["scope"]


def test_every_endpoint_is_rate_limited(flow, world, http, monkeypatch):
    monkeypatch.setattr(common, "LIMITS", {name: 2 for name in common.LIMITS})
    f = flow()
    request_id = f.request_id()  # authorize 1

    def third(call):
        results = [call() for _ in range(3)]
        return results[-1]

    refused(third(lambda: f.authorize(resource=None)), "rate_limited", 429)  # 2 and 3: the third is refused
    for call in (lambda: http.get("/.well-known/oauth-authorization-server"),
                 lambda: http.post("/oauth/token", data={"grant_type": "refresh_token"}),
                 lambda: http.post("/oauth/revoke", data={"token": "x"}),
                 lambda: http.post("/oauth/register", json={}),
                 lambda: http.get(f"/oauth/consent/{request_id}", headers=f.person["headers"])):
        world.limiters.clear()
        limited = third(call)
        assert limited.status_code == 429 and limited.json()["error"] == "temporarily_unavailable"
        assert int(limited.headers["retry-after"]) >= 1


# -- administration: resources and pre-registered clients ---------------------------------------

def test_administration_needs_a_super_admin(http, person):
    plain = person()["headers"]
    for call in (lambda h: http.get("/oauth/admin/resources", headers=h),
                 lambda h: http.get("/oauth/admin/clients", headers=h),
                 lambda h: http.put("/oauth/admin/resources/x-mcp", headers=h,
                                    json={"resource": "https://x.example.test/mcp", "display_name": "X"}),
                 lambda h: http.post("/oauth/admin/clients", headers=h,
                                     json={"client_name": "x", "redirect_uris": ["http://127.0.0.1/cb"]})):
        assert call(plain).status_code == 403
        assert call({}).status_code == 401


def test_admin_registers_a_resource_and_a_token_can_then_be_issued_for_it(http, person, flow, world):
    admin = person(super_admin=True)["headers"]
    slug = f"iso-{uuid4().hex[:8]}"
    address = f"https://{slug}.example.test/mcp"
    f = flow(resource=address, scope="read")
    client_error(f.authorize(), "invalid_target", f)   # unknown until an administrator registers it

    created = http.put(f"/oauth/admin/resources/{slug}", headers=admin,
                       json={"resource": address, "display_name": "Isotope", "scopes": ["read"]})
    assert created.status_code == 200 and created.json()["scopes"] == ["read"]
    assert slug in [r["slug"] for r in http.get("/oauth/admin/resources", headers=admin).json()["resources"]]
    assert world.repo().resolve_token(flow(resource=address, scope="read").connect()["access_token"]).resource == address
    f2 = flow(resource=address, scope="write")         # the resource does not offer write
    client_error(f2.authorize(), "invalid_scope", f2)

    taken = http.put(f"/oauth/admin/resources/other-{slug}", headers=admin,
                     json={"resource": address, "display_name": "Dup"})
    assert taken.status_code == 409 and taken.json()["detail"]["code"] == "resource_address_in_use"
    unknown_account = http.put(f"/oauth/admin/resources/{slug}", headers=admin,
                               json={"resource": address, "display_name": "I", "service_account_id": str(uuid4())})
    assert unknown_account.status_code == 422
    for bad in ({"resource": "mcp.example.test", "display_name": "x"},
                {"resource": address + "#f", "display_name": "x"},
                {"resource": address + "?x=1", "display_name": "x"},
                {"resource": address, "display_name": "x", "scopes": ["admin"]},
                {"resource": address, "display_name": "x", "scopes": []}):
        assert http.put(f"/oauth/admin/resources/{slug}", headers=admin, json=bad).status_code == 422
    assert http.put("/oauth/admin/resources/Bad_Slug", headers=admin,
                    json={"resource": address, "display_name": "x"}).status_code == 422


def test_admin_pre_registers_a_client_which_can_then_connect(http, person, flow, sql):
    admin = person(super_admin=True)
    created = http.post("/oauth/admin/clients", headers=admin["headers"], json={
        "client_name": "Desk tool", "redirect_uris": ["http://localhost/callback", "https://desk.example.test/cb"]})
    assert created.status_code == 201
    body = created.json()
    assert body["kind"] == "pre_registered" and body["client_id"].startswith("cmcp_client_")
    assert "secret" not in json.dumps(body)
    assert body["client_id"] in [c["client_id"] for c in
                                 http.get("/oauth/admin/clients", headers=admin["headers"]).json()["clients"]]
    flow(client_id=body["client_id"], redirect_uri="http://localhost:40123/callback").connect()
    flow(client_id=body["client_id"], redirect_uri="https://desk.example.test/cb").connect()
    refused(flow(client_id=body["client_id"], redirect_uri="https://desk.example.test:8443/cb").authorize(),
            "invalid_redirect_uri")
    sql.execute("SELECT user_id::text FROM public.auth_audit_log WHERE event_type = 'oauth_client_registered' "
                "AND details->>'oauth_client_id' = %s", (body["id"],))
    assert sql.fetchone()[0] == admin["id"]
    for bad in ({"client_name": "x", "redirect_uris": ["http://desk.example.test/cb"]},
                {"client_name": "x", "redirect_uris": []},
                {"client_name": "", "redirect_uris": ["http://localhost/cb"]},
                {"client_name": "x", "redirect_uris": ["http://localhost/cb"], "client_uri": "javascript:alert(1)"}):
        assert http.post("/oauth/admin/clients", headers=admin["headers"], json=bad).status_code == 422


# -- nothing secret leaves ------------------------------------------------------------------------

def test_no_token_code_or_verifier_in_logs_audit_rows_or_error_bodies(flow, world, http, sql, caplog):
    caplog.set_level(logging.DEBUG)
    bodies: list[str] = []
    f = flow()
    code = f.code()
    wrong_verifier, _ = pkce()
    world.secrets_seen.append(wrong_verifier)
    for response in (f.exchange(code, code_verifier=wrong_verifier), f.exchange(code)):
        bodies.append(response.text)
    g = flow()
    first = g.connect()
    second = g.refresh(first["refresh_token"]).json()
    for response in (g.refresh(first["refresh_token"]),                    # reuse
                     g.refresh(second["refresh_token"]),                   # after the grant ended
                     g.exchange(g.code(), redirect_uri="https://evil.example.test/cb"),
                     http.post("/oauth/revoke", data={"token": second["access_token"], "client_id": "x"}),
                     g.authorize(redirect_uri="https://evil.example.test/" + first["access_token"]),
                     g.authorize(client_id="https://x.example.test/" + first["refresh_token"]),
                     http.get(f"/oauth/consent/{first['access_token'][:43]}", headers=g.person["headers"])):
        bodies.append(response.text + json.dumps(dict(response.headers)))

    # The database goes away while real codes and tokens are being presented.
    h = flow()
    live = h.connect()
    pending_code, pending_request = h.code(), h.request_id()
    good_database, world.database = world.database, "postgresql://nobody:wrong@127.0.0.1:9/none"
    try:
        down = [h.exchange(pending_code), h.refresh(live["refresh_token"]),
                http.post("/oauth/revoke", data={"token": live["access_token"]})]
        for response in down:
            oauth_error(response, "server_error", 500)
        refused(h.authorize(), "server_error", 503)
        assert h.decide(pending_request).status_code == 503
        bodies += [response.text for response in down]
    finally:
        world.database = good_database
    assert h.refresh(live["refresh_token"]).status_code == 200   # the outage spent nothing

    # A failure whose own text quotes what the caller sent (drivers do this).
    class Quoting:
        def __getattr__(self, name):
            def fail(form, *args, **kwargs):
                raise RuntimeError(f"cannot process {dict(form)!r}")
            return fail

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(common, "get_server", lambda: Quoting())
        quoted = [http.post("/oauth/token", data={"grant_type": "refresh_token", "client_id": CLIENT_ID,
                                                  "refresh_token": live["refresh_token"]}),
                  http.post("/oauth/revoke", data={"token": live["access_token"]})]
    for response in quoted:
        oauth_error(response, "server_error", 500)
    bodies += [response.text for response in quoted]

    handled = set(world.secrets_seen)
    assert len(handled) >= 13 and all(len(value) >= 43 for value in handled)
    sql.execute("SELECT coalesce(string_agg(row_to_json(a)::text, ' '), '') FROM public.auth_audit_log a")
    audit = sql.fetchone()[0]
    # Everything the server side logged. The "httpx*" logger is this test's own
    # HTTP client announcing the URLs the test built, two of which carry a token
    # on purpose; it is not part of the server.
    server_records = [record for record in caplog.records if not record.name.startswith("httpx")]
    assert len(server_records) < len(caplog.records)
    assert any("OAuth endpoint failed" in record.getMessage() for record in server_records)
    logged = "\n".join(record.getMessage() + repr(record.args) for record in server_records)
    assert "oauth_request_refused" in audit
    for value in handled:
        for name, haystack in (("audit", audit), ("log", logged), ("bodies", "".join(bodies))):
            assert value not in haystack, f"a secret reached the {name}"
            assert value[-20:] not in haystack, f"part of a secret reached the {name}"
