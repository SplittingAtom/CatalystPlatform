"""D7 control-plane OAuth client for MCP servers: RFC 9728 discovery, AS metadata, CIMD-or-DCR
client registration, PKCE + RFC 8707 resource, RFC 9207 iss validation, refresh, scope union.
The authorization server is an httpx MockTransport; nothing leaves the process."""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from core.compute import mcp_oauth as oa
from core.compute import mcp_ssrf

AS = "https://as.example.com"
MCP = "https://mcp.example.com/mcp"
FOUNDRY = "https://foundry.example.com"
REDIRECT = f"{FOUNDRY}/agents/connections/callback"
CIMD_URL = f"{FOUNDRY}/bff/agents/mcp/client-metadata.json"


def _resolver(*_a, **_k):
    return [(None, None, None, None, ("93.184.216.34", 0))]


@pytest.fixture(autouse=True)
def _public_hosts(monkeypatch):
    """The fictional hosts here never resolve: validate structure only (the SSRF module has its own tests)."""
    monkeypatch.setattr(oa, "validate_mcp_url", lambda url, **k: mcp_ssrf.validate_mcp_url(url, resolve=_resolver, allowed_hosts=k.get("allowed_hosts")))


class FakeAS:
    """Enough of an authorization server to exercise every step; records what it saw."""

    def __init__(self, *, cimd: bool = False, prm_at: str = "well-known", iss_in_token: bool = True):
        self.cimd = cimd
        self.prm_at = prm_at
        self.registrations = []
        self.token_requests = []
        self.iss_in_token = iss_in_token

    def metadata(self):
        return {"issuer": AS, "authorization_endpoint": f"{AS}/authorize", "token_endpoint": f"{AS}/token",
                "registration_endpoint": f"{AS}/register", "scopes_supported": ["read", "write"],
                "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["client_secret_post", "none"],
                "client_id_metadata_document_supported": self.cimd, "authorization_response_iss_parameter_supported": True}

    def handler(self, request: httpx.Request) -> httpx.Response:
        url, path = str(request.url), request.url.path
        if path.startswith("/.well-known/oauth-protected-resource") and request.url.host == "mcp.example.com":
            return httpx.Response(200, json={"resource": MCP, "authorization_servers": [AS], "scopes_supported": ["read", "write"]})
        if path == "/.well-known/oauth-authorization-server" and request.url.host == "as.example.com":
            return httpx.Response(200, json=self.metadata())
        if path == "/register":
            body = json.loads(request.content); self.registrations.append(body)
            return httpx.Response(201, json={**body, "client_id": "dcr-client", "client_secret": "dcr-secret",
                                             "token_endpoint_auth_method": "client_secret_post"})
        if path == "/token":
            form = parse_qs(request.content.decode()); self.token_requests.append(form)
            if form.get("grant_type") == ["refresh_token"]:
                return httpx.Response(200, json={"access_token": "at-2", "token_type": "Bearer", "expires_in": 600,
                                                 "refresh_token": "rt-2", "scope": form.get("scope", ["read"])[0]})
            return httpx.Response(200, json={"access_token": "at-1", "token_type": "Bearer", "expires_in": 600,
                                             "refresh_token": "rt-1", "scope": "read"})
        return httpx.Response(404, json={"error": f"unexpected {url}"})

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))


async def test_discovery_reads_prm_then_as_metadata_and_validates_issuer():
    fake = FakeAS()
    async with fake.client() as http:
        d = await oa.discover(MCP, http=http, resolve=_resolver, allowed_hosts=())
    assert d.resource == MCP and d.issuer == AS
    assert d.authorization_endpoint == f"{AS}/authorize" and d.token_endpoint == f"{AS}/token"
    assert d.scopes_supported == ["read", "write"] and d.registration_endpoint == f"{AS}/register"


async def test_discovery_refuses_private_authorization_servers():
    def handler(request):
        if request.url.path.startswith("/.well-known/oauth-protected-resource"):
            return httpx.Response(200, json={"resource": MCP, "authorization_servers": ["https://10.0.0.5"]})
        return httpx.Response(404)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(mcp_ssrf.SsrfError):
            await oa.discover(MCP, http=http, resolve=_resolver, allowed_hosts=())


async def test_dcr_registers_a_confidential_client_once_and_cimd_skips_registration():
    fake = FakeAS()
    async with fake.client() as http:
        d = await oa.discover(MCP, http=http, resolve=_resolver, allowed_hosts=())
        reg = await oa.register_client(d, http=http, redirect_uri=REDIRECT, client_metadata_url=CIMD_URL)
    assert reg.client_id == "dcr-client" and reg.client_secret == "dcr-secret" and reg.auth_method == "client_secret_post"
    assert fake.registrations[0]["redirect_uris"] == [REDIRECT] and "authorization_code" in fake.registrations[0]["grant_types"]
    assert fake.registrations[0]["scope"] == "read write"  # registered for every supported scope
    cimd = FakeAS(cimd=True)
    async with cimd.client() as http:
        d2 = await oa.discover(MCP, http=http, resolve=_resolver, allowed_hosts=())
        reg2 = await oa.register_client(d2, http=http, redirect_uri=REDIRECT, client_metadata_url=CIMD_URL)
    assert reg2.client_id == CIMD_URL and reg2.client_secret is None and reg2.auth_method == "none" and cimd.registrations == []


def test_authorize_url_carries_pkce_resource_state_and_scope():
    d = oa.Discovery(resource=MCP, issuer=AS, authorization_endpoint=f"{AS}/authorize", token_endpoint=f"{AS}/token",
                     registration_endpoint=None, scopes_supported=["read", "write"], cimd_supported=False, metadata={})
    pkce = oa.new_pkce()
    url = oa.authorize_url(d, client_id="cid", redirect_uri=REDIRECT, state="st", pkce=pkce, scope="read write")
    q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert url.startswith(f"{AS}/authorize?")
    assert q["response_type"] == "code" and q["client_id"] == "cid" and q["redirect_uri"] == REDIRECT and q["state"] == "st"
    assert q["code_challenge"] == pkce.code_challenge and q["code_challenge_method"] == "S256"
    assert q["resource"] == MCP and q["scope"] == "read write"
    assert len(pkce.code_verifier) >= 43


async def test_exchange_code_validates_iss_sends_verifier_resource_and_client_auth():
    fake = FakeAS()
    async with fake.client() as http:
        tok = await oa.exchange_code(token_endpoint=f"{AS}/token", issuer=AS, http=http, code="c", code_verifier="v" * 43,
                                     redirect_uri=REDIRECT, resource=MCP, client_id="dcr-client", client_secret="dcr-secret",
                                     auth_method="client_secret_post", returned_iss=AS)
    assert tok.access_token == "at-1" and tok.refresh_token == "rt-1" and tok.scope == "read" and tok.expires_in == 600
    form = fake.token_requests[0]
    assert form["grant_type"] == ["authorization_code"] and form["code_verifier"] == ["v" * 43] and form["resource"] == [MCP]
    assert form["client_id"] == ["dcr-client"] and form["client_secret"] == ["dcr-secret"] and form["redirect_uri"] == [REDIRECT]
    async with fake.client() as http:
        with pytest.raises(oa.OAuthError, match="iss"):
            await oa.exchange_code(token_endpoint=f"{AS}/token", issuer=AS, http=http, code="c", code_verifier="v" * 43,
                                   redirect_uri=REDIRECT, resource=MCP, client_id="x", client_secret=None, auth_method="none",
                                   returned_iss="https://evil.example.com")


async def test_refresh_sends_refresh_grant_with_scope_union():
    fake = FakeAS()
    async with fake.client() as http:
        tok = await oa.refresh_token(token_endpoint=f"{AS}/token", http=http, refresh_token="rt-1", resource=MCP,
                                     client_id="cid", client_secret=None, auth_method="none", scope=oa.scope_union("read", "write"))
    assert tok.access_token == "at-2" and tok.scope == "read write"
    form = fake.token_requests[0]
    assert form["grant_type"] == ["refresh_token"] and form["refresh_token"] == ["rt-1"] and form["resource"] == [MCP]
    assert form["scope"] == ["read write"]


def test_scope_union_and_client_metadata_document():
    assert oa.scope_union("read", "write") == "read write" and oa.scope_union("read write", "read") == "read write"
    assert oa.scope_union(None, "x") == "x"
    doc = oa.client_metadata_document(client_id=CIMD_URL, redirect_uris=[REDIRECT], client_name="Catalyst Foundry")
    assert doc["client_id"] == CIMD_URL and doc["redirect_uris"] == [REDIRECT] and doc["token_endpoint_auth_method"] == "none"
    assert "authorization_code" in doc["grant_types"] and "refresh_token" in doc["grant_types"]


def test_state_is_random_and_hmac_bound_to_user():
    a, b = oa.new_state("u1", key=b"k" * 32), oa.new_state("u1", key=b"k" * 32)
    assert a != b and len(a) >= 32
    assert oa.state_belongs_to("u1", a, key=b"k" * 32) and not oa.state_belongs_to("u2", a, key=b"k" * 32)
    assert not oa.state_belongs_to("u1", a + "x", key=b"k" * 32)


async def test_discovery_rejects_a_prm_that_names_another_resource_and_falls_back_to_the_servers_origin():
    def hostile(request):
        if request.url.path.startswith("/.well-known/oauth-protected-resource"):
            return httpx.Response(200, json={"resource": "https://victim.example.com/mcp", "authorization_servers": [AS]})
        return httpx.Response(404)
    async with httpx.AsyncClient(transport=httpx.MockTransport(hostile)) as http:
        with pytest.raises(oa.OAuthError, match="different resource"):
            await oa.discover(MCP, http=http, resolve=_resolver, allowed_hosts=())
    # no PRM at all: the server must be its own issuer
    fake = FakeAS()
    def self_issued(request):
        if request.url.path.startswith("/.well-known/oauth-protected-resource"):
            return httpx.Response(404)
        if request.url.path == "/.well-known/oauth-authorization-server" and request.url.host == "mcp.example.com":
            return httpx.Response(200, json={**fake.metadata(), "issuer": "https://mcp.example.com"})
        return httpx.Response(404)
    async with httpx.AsyncClient(transport=httpx.MockTransport(self_issued)) as http:
        d = await oa.discover(MCP, http=http, resolve=_resolver, allowed_hosts=())
    assert d.issuer == "https://mcp.example.com" and d.resource == MCP and d.metadata["iss_required"] is True
    def foreign(request):
        if request.url.path.startswith("/.well-known/oauth-protected-resource"):
            return httpx.Response(404)
        if request.url.path == "/.well-known/oauth-authorization-server":
            return httpx.Response(200, json=fake.metadata())  # issuer = as.example.com, not the server
        return httpx.Response(404)
    async with httpx.AsyncClient(transport=httpx.MockTransport(foreign)) as http:
        with pytest.raises(oa.OAuthError, match="issuer mismatch"):
            await oa.discover(MCP, http=http, resolve=_resolver, allowed_hosts=())


async def test_exchange_requires_iss_when_the_server_advertises_it():
    fake = FakeAS()
    async with fake.client() as http:
        with pytest.raises(oa.OAuthError, match="missing the iss"):
            await oa.exchange_code(token_endpoint=f"{AS}/token", issuer=AS, http=http, code="c", code_verifier="v" * 43, redirect_uri=REDIRECT,
                                   resource=MCP, client_id="x", client_secret=None, auth_method="none", returned_iss=None, iss_required=True)
        tok = await oa.exchange_code(token_endpoint=f"{AS}/token", issuer=AS, http=http, code="c", code_verifier="v" * 43, redirect_uri=REDIRECT,
                                     resource=MCP, client_id="x", client_secret=None, auth_method="none", returned_iss=None, iss_required=False)
        assert tok.access_token == "at-1"


async def test_token_endpoint_is_revalidated_before_every_token_request(monkeypatch):
    monkeypatch.setattr(oa, "validate_mcp_url", lambda url, **k: (_ for _ in ()).throw(mcp_ssrf.SsrfError("blocked")))
    async with FakeAS().client() as http:
        with pytest.raises(oa.OAuthError, match="token endpoint rejected"):
            await oa.refresh_token(token_endpoint="https://10.0.0.5/token", http=http, refresh_token="r", resource=None, client_id="c", client_secret=None, auth_method="none")
