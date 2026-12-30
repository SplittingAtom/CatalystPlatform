"""MCP sign-in end to end, in the isolated stack (CAT-361).

One test (or a small group) per acceptance criterion of the spec
(docs/specs/mcp-sign-in.md, section 6), named for it. Everything is real: the
two Go MCP servers, the API as authorization server, compute, the deployed
Flight server, GoTrue, the console in a browser, and the cluster's ingress in
front with https and the production path rules.

Three independent clients connect:

* an outbound MCP OAuth client, ``mcp_oauth_client.py`` beside this file,
  written before this feature so that agents could connect *to* other people's
  MCP servers, and kept as a test client when they were removed (CAT-388);
* Kaiju's connector OAuth client, its own code read in place from a Kaiju
  checkout (tests/e2e/sso/kaiju_client);
* Claude Code, the installed ``claude`` command.

Needs ``stack.sh edge`` and ``local_stack.py start``: the clients refuse plain
http and loopback addresses, as they should. See tests/e2e/sso/README.md.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import os
import pty
import re
import secrets
import select
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from tests.e2e.sso.test_oauth_consent_browser import (  # noqa: F401  (fixtures)
    CLIENT, CONSENT, MICROSOFT, PASSWORD, REDIRECT, _sign_in_with_password, page,
)
from tests.e2e.sso.test_sso_flow import (  # noqa: F401  (fixtures)
    API, E, _create_password_user, _persona, _reset_rate_limits, _sql, admin, provider,
)

HERE = Path(__file__).resolve().parent
RUN = HERE / ".run"
CATALYST = os.environ.get("SSO_E2E_CATALYST_MCP", "")
FOUNDRY = os.environ.get("SSO_E2E_FOUNDRY_MCP", "")
UI = os.environ.get("SSO_E2E_UI", "")
KAIJU = os.environ.get("SSO_E2E_KAIJU", "")
LOCAL_API = f"http://127.0.0.1:{os.environ.get('SSO_E2E_API_PORT', '8000')}"
LOCAL_COMPUTE = f"http://127.0.0.1:{os.environ.get('SSO_E2E_COMPUTE_PORT', '8001')}"
FLIGHT = f"http://127.0.0.1:{os.environ.get('SSO_E2E_FLIGHT_HTTP_PORT', '18817')}"
ALLOWED = [urlsplit(u).hostname for u in (CATALYST, FOUNDRY) if u]   # what an operator lists for a private network
ROLE = "E2E MCP member"

pytestmark = [
    pytest.mark.skipif(os.environ.get("SSO_E2E") != "1", reason="needs the SSO E2E stack (SSO_E2E=1)"),
    pytest.mark.skipif(not CATALYST.startswith("https://"),
                       reason="needs `stack.sh edge`: real MCP clients refuse plain http and loopback"),
]

# Every code, verifier and token a test handled. The last test looks for them
# in every log and audit row.
HANDLED: list[str] = []


# -- an MCP client's side of the wire -------------------------------------------------------------

def rpc(url: str, method: str, params: dict | None = None, *, token: str | None = None, key: str | None = None,
        timeout: float = 30) -> httpx.Response:
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "Mcp-Protocol-Version": "2025-11-25"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if key:
        headers["X-API-Key"] = key
    return httpx.post(url, headers=headers, timeout=timeout,
                      json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def call(url: str, tool: str, arguments: dict | None = None, **credential) -> httpx.Response:
    return rpc(url, "tools/call", {"name": tool, "arguments": arguments or {}}, **credential)


def result(response: httpx.Response) -> dict:
    """The tool result of a 200 answer, whether it came as JSON or as an event stream."""
    assert response.status_code == 200, f"{response.status_code} {response.text[:300]}"
    body = response.text
    if "text/event-stream" in response.headers.get("content-type", ""):
        body = [line[5:].strip() for line in body.splitlines() if line.startswith("data:")][-1]
    message = json.loads(body)
    assert "error" not in message, message
    return message["result"]


def worked(response: httpx.Response) -> dict:
    """A tool call that did what it was asked: the tool's own structured answer."""
    answer = result(response)
    assert not answer.get("isError"), answer
    return answer.get("structuredContent") or {}


def challenge(response: httpx.Response) -> dict[str, str]:
    header = response.headers.get("www-authenticate", "")
    assert header.lower().startswith("bearer "), header
    return dict(re.findall(r'(\w+)="([^"]*)"', header))


def refused_within(seconds: float, attempt) -> float:
    """Poll until the call is refused with 401; return how long it took."""
    started = time.monotonic()
    while (response := attempt()).status_code != 401:
        assert response.status_code == 200, f"{response.status_code} {response.text[:200]}"
        assert time.monotonic() - started < seconds, f"still served {seconds:.0f} s later"
        time.sleep(1)
    assert 'error="invalid_token"' in response.headers["www-authenticate"]
    return time.monotonic() - started


# -- the stack ----------------------------------------------------------------------------------

@pytest.fixture(scope="module", autouse=True)
def stack(admin):
    """The servers must be up, each registered as a resource with its own service account."""
    resources = {r["slug"]: r for r in admin.get("/oauth/admin/resources").json()["resources"]}
    for slug, address in (("catalyst-mcp", CATALYST), ("foundry-mcp", FOUNDRY)):
        assert resources.get(slug, {}).get("resource") == address, "run local_stack.py start (after stack.sh edge)"
        assert resources[slug]["service_account_id"], f"{slug} has no service account: run local_stack.py start"
    assert rpc(CATALYST, "tools/list").status_code == 401 and rpc(FOUNDRY, "tools/list").status_code == 401
    settings = admin.put("/oauth/admin/settings", json={
        "enabled": True, "dynamic_registration": False, "refresh_days": 30, "max_days": 90})
    assert settings.status_code == 200, settings.text
    yield
    admin.put("/oauth/admin/settings", json={
        "enabled": True, "dynamic_registration": False, "refresh_days": 30, "max_days": 90})


@pytest.fixture(scope="module")
def role():
    """A role an ordinary person could hold: may read the catalog and post agent messages."""
    existing = _sql("SELECT id::text FROM public.roles WHERE name = %s", (ROLE,))
    if existing:
        return existing[0][0]
    (role_id,) = _sql("INSERT INTO public.roles (name, description) VALUES (%s, 'MCP sign-in E2E') RETURNING id::text",
                      (ROLE,))[0]
    for module, access in (("agents", "contributor"), ("catalog", "reader"), ("compute", "reader")):
        _sql("INSERT INTO public.role_permissions (role_id, module, access) VALUES (%s, %s, %s::public.access_level)",
             (role_id, module, access))
    return role_id


@pytest.fixture()
def person(admin, role):
    email = f"mcp-{uuid.uuid4().hex[:8]}@ssoe2e.example.com"
    _create_password_user(admin, email)
    _sql("UPDATE public.users SET role_id = %s WHERE email = %s", (role, email))
    return email


def user_id(email: str) -> str:
    return _sql("SELECT id::text FROM public.users WHERE email = %s", (email,))[0][0]


def session(email: str, password: str = PASSWORD) -> str:
    r = httpx.post(f"{API}/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


# -- client 1: the outbound client in mcp_oauth_client.py ------------------------

@dataclass
class Connection:
    mcp: str
    client_id: str
    discovery: object
    access: str
    refresh: str
    scope: str
    history: list[str] = field(default_factory=list)


class OwnClient:
    """An MCP client that starts with nothing but the server's address."""

    def __init__(self, mcp: str, client_id: str | None = None):
        self.mcp = mcp
        self.client_id = client_id or f"{CLIENT}/apps/app-{uuid.uuid4().hex[:10]}.json"

    def _run(self, coroutine_factory):
        async def go():
            async with httpx.AsyncClient(follow_redirects=False) as http:
                return await coroutine_factory(http)
        # In a thread of its own: the browser (sync Playwright) already runs a loop in this one.
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, go()).result()

    def begin(self, scope: str | None = None) -> str:
        """From the 401 to the address the person is sent to."""
        from tests.e2e.sso import mcp_oauth_client as mcp_oauth

        unauthenticated = rpc(self.mcp, "tools/list")
        assert unauthenticated.status_code == 401
        hint = challenge(unauthenticated)
        self.discovery = d = self._run(lambda http: mcp_oauth.discover(
            self.mcp, http=http, resource_metadata_url=hint["resource_metadata"], allowed_hosts=ALLOWED))
        assert d.resource == self.mcp and d.cimd_supported and d.registration_endpoint is None
        registration = self._run(lambda http: mcp_oauth.register_client(
            d, http=http, redirect_uri=REDIRECT, client_metadata_url=self.client_id))
        assert registration.client_id == self.client_id and registration.auth_method == "none"
        self.pkce = mcp_oauth.new_pkce()
        self.state = secrets.token_urlsafe(24)
        HANDLED.append(self.pkce.code_verifier)
        return mcp_oauth.authorize_url(d, client_id=self.client_id, redirect_uri=REDIRECT, state=self.state,
                                       pkce=self.pkce, scope=scope or hint.get("scope"))

    def finish(self, callback_url: str) -> Connection:
        from tests.e2e.sso import mcp_oauth_client as mcp_oauth

        query = parse_qs(urlsplit(callback_url).query)
        assert query.get("state") == [self.state], query
        code = query["code"][0]
        HANDLED.append(code)
        d = self.discovery
        tokens = self._run(lambda http: mcp_oauth.exchange_code(
            token_endpoint=d.token_endpoint, issuer=d.issuer, http=http, code=code,
            code_verifier=self.pkce.code_verifier, redirect_uri=REDIRECT, resource=d.resource,
            client_id=self.client_id, client_secret=None, auth_method="none",
            returned_iss=(query.get("iss") or [None])[0], iss_required=d.metadata["iss_required"]))
        HANDLED.extend([tokens.access_token, tokens.refresh_token])
        return Connection(mcp=self.mcp, client_id=self.client_id, discovery=d, access=tokens.access_token,
                          refresh=tokens.refresh_token, scope=tokens.scope or "")

    def refresh(self, connection: Connection, refresh_token: str | None = None):
        from tests.e2e.sso import mcp_oauth_client as mcp_oauth

        d = connection.discovery
        tokens = self._run(lambda http: mcp_oauth.refresh_token(
            token_endpoint=d.token_endpoint, http=http, refresh_token=refresh_token or connection.refresh,
            resource=d.resource, client_id=connection.client_id, client_secret=None, auth_method="none"))
        HANDLED.extend([tokens.access_token, tokens.refresh_token])
        return tokens


def approve(page, authorization_url: str, email: str | None, *, expect_question: bool = True) -> str:  # noqa: F811
    """What the person does: follow the address, sign in if asked, approve. Returns where they land."""
    page.goto(authorization_url)
    if email is not None:
        _sign_in_with_password(page, email)
    if expect_question:
        page.wait_for_url(CONSENT)
        page.get_by_test_id("consent-approve").click()
    page.wait_for_url(re.compile(re.escape(REDIRECT) + r"\?"))
    return page.url


def connect(page, mcp: str, email: str, scope: str | None = None) -> Connection:  # noqa: F811
    client = OwnClient(mcp)
    return client.finish(approve(page, client.begin(scope), email))


def connect_quickly(mcp: str, email: str, scope: str = "read") -> Connection:
    """The same connection without a browser, for tests about what happens afterwards:
    the person's own console session answers the consent question."""
    client = OwnClient(mcp)
    parked = httpx.get(client.begin(scope), follow_redirects=False)
    assert parked.status_code == 302, parked.text
    request_id = parse_qs(urlsplit(parked.headers["location"]).query)["request"][0]
    decided = httpx.post(f"{API}/oauth/consent/{request_id}", json={"decision": "approve"},
                         headers={"Authorization": f"Bearer {session(email)}"})
    assert decided.status_code == 200, decided.text
    return client.finish(decided.json()["redirect_to"])


# == ac-1: from an MCP client with no credential to a working tool call ==========================

def test_ac1_password_user_reaches_a_working_tool_call_on_both_servers(page, person):  # noqa: F811
    catalyst = connect(page, CATALYST, person)
    assert catalyst.scope == "read" and catalyst.access.startswith("cmcp_at_")
    streams = worked(call(CATALYST, "list_streams", token=catalyst.access))
    assert "agents:messages" in streams["streams"]

    # Already signed in: the second server asks only its own consent question.
    client = OwnClient(FOUNDRY)
    foundry = client.finish(approve(page, client.begin(), None))
    listed = worked(call(FOUNDRY, "list_workspaces", token=foundry.access))
    assert listed["count"] == 0 and "workspaces" in listed

    # The servers were told who it is by the API, not by the client.
    whoami = httpx.post(f"{API}/auth/introspect", json={"resource": CATALYST},
                        headers={"Authorization": f"Bearer {catalyst.access}"}).json()
    assert whoami["active"] is True and whoami["email"] == person and whoami["aud"] == CATALYST


def test_ac1_entra_user_reaches_a_working_tool_call(page, provider, role):  # noqa: F811
    email = f"mcp-sso-{uuid.uuid4().hex[:8]}@ssoe2e.example.com"
    _persona(oid=str(uuid.uuid4()), upn=email, name="Mcp Sso", roles=["Catalyst.DataScientist"])
    client = OwnClient(CATALYST)
    page.goto(client.begin())
    page.wait_for_url(re.compile(r"/login\?returnTo="))
    page.get_by_role("link", name=MICROSOFT).or_(page.get_by_role("button", name=MICROSOFT)).first.click()
    page.wait_for_url(CONSENT, timeout=45_000)
    assert page.get_by_test_id("consent-user").inner_text() == email
    page.get_by_test_id("consent-approve").click()
    page.wait_for_url(re.compile(re.escape(REDIRECT) + r"\?"))
    connection = client.finish(page.url)
    assert "agents:messages" in worked(call(CATALYST, "list_streams", token=connection.access))["streams"]
    assert _sql("SELECT is_idp_managed FROM public.users WHERE email = %s", (email,)) == [(True,)]


# == ac-2: Kaiju's client and Claude Code, client ID metadata documents, registration off ========

def test_ac2_dynamic_registration_is_off(admin):
    assert admin.get("/oauth/admin/settings").json()["dynamic_registration"] is False
    metadata = httpx.get(f"{API}/.well-known/oauth-authorization-server").json()
    assert "registration_endpoint" not in metadata and metadata["client_id_metadata_document_supported"] is True
    registration = httpx.post(f"{API}/oauth/register", json={
        "client_name": "x", "redirect_uris": ["http://127.0.0.1/cb"], "token_endpoint_auth_method": "none"})
    assert registration.status_code == 404


def kaiju(*args: str, check: bool = True) -> dict:
    harness = RUN / "kaiju-harness.mjs"
    env = {**os.environ, "KAIJU_PUBLIC_URL": KAIJU,
           "KAIJU_MCP_ALLOWED_INTERNAL_CIDRS": os.environ["SSO_E2E_CLUSTER_CIDR"]}
    done = subprocess.run(["node", str(harness), *args], env=env, capture_output=True, text=True, timeout=60)
    answer = json.loads(done.stdout.strip().splitlines()[-1])
    if check:
        assert done.returncode == 0, answer
    return answer


@pytest.mark.skipif(not (KAIJU and shutil.which("node") and (RUN / "kaiju-harness.mjs").exists()),
                    reason="Kaiju client not built: start local_stack.py with KAIJU_REPO set")
def test_ac2_kaijus_connector_client_connects_reads_steps_up_and_refreshes(page, person, tmp_path):  # noqa: F811
    grant = tmp_path / "kaiju-grant.json"
    callback = re.compile(re.escape(KAIJU) + r"/v1/connector-grants/oauth/callback\?")

    def land(url: str, email: str | None) -> dict:
        page.goto(url)
        if email:
            _sign_in_with_password(page, email)
        page.wait_for_url(CONSENT)
        page.get_by_test_id("consent-approve").click()
        page.wait_for_url(callback)
        query = parse_qs(urlsplit(page.url).query)
        HANDLED.append(query["code"][0])
        return {k: v[0] for k, v in query.items()}

    def bundle() -> dict:
        saved = json.loads(grant.read_text())["bundle"]
        HANDLED.extend(v for v in (saved["access_token"], saved.get("refresh_token")) if v)
        return saved

    # Kaiju's discovery, registration choice, scopes and authorization URL.
    started = kaiju("authorize", CATALYST, str(grant))
    assert started["usesCimd"] is True and started["registrationEndpoint"] is None
    assert started["clientId"] == f"{KAIJU}/v1/oauth/client-metadata.json"
    assert started["issuer"] == API and started["resource"] == CATALYST and started["scopes"] == ["read"]
    HANDLED.append(json.loads(grant.read_text())["pending"]["verifier"])

    # The consent page names Kaiju by the address its document was fetched from.
    page.goto(started["url"])
    _sign_in_with_password(page, person)
    page.wait_for_url(CONSENT)
    identity = page.get_by_test_id("consent-client")
    assert identity.get_attribute("data-verified") == "true"
    assert page.get_by_test_id("consent-client-identity").inner_text() == urlsplit(KAIJU).hostname
    page.get_by_test_id("consent-approve").click()
    page.wait_for_url(callback)
    back = {k: v[0] for k, v in parse_qs(urlsplit(page.url).query).items()}
    HANDLED.append(back["code"])

    exchanged = kaiju("exchange", str(grant), back["code"], back["state"], back["iss"])
    assert exchanged["scope"] == "read" and exchanged["hasRefreshToken"] is True
    first = bundle()
    assert "agents:messages" in worked(call(CATALYST, "list_streams", token=first["access_token"]))["streams"]

    # A tool that changes something: 403 naming the scope, which Kaiju then asks for.
    denied = call(CATALYST, "publish_message", {"topic": "e2e.kaiju", "data": {"n": 1}}, token=first["access_token"])
    assert denied.status_code == 403
    step_up = kaiju("authorize", CATALYST, str(grant), challenge(denied)["scope"])
    assert step_up["scopes"] == ["read", "write"]
    HANDLED.append(json.loads(grant.read_text())["pending"]["verifier"])
    back = land(step_up["url"], None)
    assert kaiju("exchange", str(grant), back["code"], back["state"], back["iss"])["scope"] == "read write"
    second = bundle()
    worked(call(CATALYST, "publish_message", {"topic": "e2e.kaiju", "data": {"n": 2}}, token=second["access_token"]))

    # Kaiju's refresh: the refresh token rotates and the new access token works.
    assert kaiju("refresh", str(grant)) == {"rotated": True, "scope": "read write"}
    third = bundle()
    assert third["refresh_token"] != second["refresh_token"] and third["access_token"] != second["access_token"]
    worked(call(CATALYST, "list_streams", token=third["access_token"]))


def _read_until(fd: int, pattern: re.Pattern, seconds: float) -> tuple[str, re.Match | None]:
    text, deadline = "", time.monotonic() + seconds
    while time.monotonic() < deadline:
        ready, _, _ = select.select([fd], [], [], 0.5)
        if ready:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            text += chunk.decode(errors="replace")
            if (match := pattern.search(text)) is not None:
                return text, match
    return text, None


@pytest.mark.skipif(not shutil.which("claude"), reason="Claude Code is not installed")
@pytest.mark.parametrize("server", ["catalyst", "foundry"])
def test_ac2_claude_code_connects(page, person, tmp_path, server):  # noqa: F811
    """The installed `claude` command, with a configuration directory of its own
    so that nothing of the developer's Claude Code is read or changed."""
    mcp = CATALYST if server == "catalyst" else FOUNDRY
    name = f"{server}-e2e"
    project = tmp_path / "project"
    project.mkdir()
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(tmp_path / "claude-config")}

    def claude(*args: str) -> str:
        done = subprocess.run(["claude", *args], cwd=project, env=env, capture_output=True, text=True, timeout=90)
        return done.stdout + done.stderr

    assert "Added HTTP MCP server" in claude("mcp", "add", "--scope", "local", "--transport", "http", name, mcp)
    assert "Needs authentication" in claude("mcp", "get", name)

    pid, fd = pty.fork()
    if pid == 0:  # the child: Claude Code's own login, which prints the address and waits for the callback
        os.chdir(project)
        os.execvpe("claude", ["claude", "mcp", "login", "--no-browser", name], env)
    try:
        printed, found = _read_until(fd, re.compile(r"https://[^\s\x07\x1b]+/oauth/authorize\?[^\s\x07\x1b]+"), 60)
        assert found, f"Claude Code printed no authorization address: {printed[-400:]}"
        url = found.group(0)
        query = parse_qs(urlsplit(url).query)
        assert query["client_id"] == ["https://claude.ai/oauth/claude-code-client-metadata"]
        assert query["resource"] == [mcp] and query["code_challenge_method"] == ["S256"]
        assert re.fullmatch(r"http://(localhost|127\.0\.0\.1):\d+/callback", query["redirect_uri"][0])

        page.goto(url)
        _sign_in_with_password(page, person)
        page.wait_for_url(CONSENT)
        assert page.get_by_test_id("consent-client").get_attribute("data-verified") == "true"
        assert page.get_by_test_id("consent-client-identity").inner_text() == "claude.ai"
        page.get_by_test_id("consent-approve").click()
        page.wait_for_url(re.compile(r"http://(localhost|127\.0\.0\.1):\d+/callback\?"))
        HANDLED.append(parse_qs(urlsplit(page.url).query)["code"][0])
        said, done = _read_until(fd, re.compile(r'Authenticated with "' + re.escape(name) + '"'), 60)
        assert done, f"Claude Code did not report a finished sign-in: {page.url.split('?')[0]} {said[-300:]!r}"
    finally:
        try:
            os.kill(pid, 15)
        except OSError:
            pass
        os.waitpid(pid, 0)
        os.close(fd)

    assert "Connected" in claude("mcp", "get", name)           # Claude Code's own health check, with its token
    (grants,) = _sql(
        "SELECT count(*) FROM public.oauth_grants g JOIN public.oauth_clients c ON c.id = g.oauth_client_id "
        "JOIN public.users u ON u.id = g.user_id WHERE u.email = %s AND g.resource = %s AND g.revoked_at IS NULL "
        "AND c.client_id = 'https://claude.ai/oauth/claude-code-client-metadata' AND c.kind = 'metadata_document'",
        (person, mcp))[0]
    assert grants == 1
    claude("mcp", "logout", name)
    claude("mcp", "remove", name, "-s", "local")


# == ac-3: a token for one server is refused everywhere else =====================================

def test_ac3_a_catalyst_token_is_refused_by_foundry_the_api_compute_and_flight(person):
    connection = connect_quickly(CATALYST, person, scope="read write")
    bearer = {"Authorization": f"Bearer {connection.access}"}
    worked(call(CATALYST, "list_streams", token=connection.access))               # it is a good token

    other_server = call(FOUNDRY, "list_workspaces", token=connection.access)
    assert other_server.status_code == 401 and 'error="invalid_token"' in other_server.headers["www-authenticate"]

    for path in ("/auth/me", "/event-hub/streams", "/api-keys", "/oauth/connections"):
        for base in (API, LOCAL_API):                                             # through the ingress and behind it
            assert httpx.get(f"{base}{path}", headers=bearer).status_code == 401, path
    assert httpx.post(f"{API}/event-hub/publish", headers=bearer, json={
        "stream": "agents:messages", "event_type": "agent.message.posted", "source": "x", "data": {}}).status_code == 401

    for path in ("/foundry/workspaces", "/runtimes"):
        assert httpx.get(f"{LOCAL_COMPUTE}{path}", headers=bearer).status_code == 401, path

    flight = httpx.post(f"{FLIGHT}/query", headers=bearer, json={"sql": "SELECT 1"}, timeout=30)
    assert flight.status_code == 401, flight.text[:200]
    # ...while the same Flight server accepts the same person's ordinary session.
    with_session = httpx.post(f"{FLIGHT}/query", json={"sql": "SELECT 1"}, timeout=60,
                              headers={"Authorization": f"Bearer {session(person)}"})
    assert with_session.status_code != 401, with_session.text[:200]

    # Its refresh token and the client's code are not credentials anywhere either.
    for presented in (connection.refresh,):
        assert call(CATALYST, "list_streams", token=presented).status_code == 401
        assert httpx.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {presented}"}).status_code == 401


# == ac-4: read-only tokens cannot change anything; write tokens can =============================

def test_ac4_a_read_token_is_refused_on_a_changing_tool_and_a_write_token_succeeds(page, person):  # noqa: F811
    read = connect(page, CATALYST, person)                                        # the server's default: read
    message = {"topic": "e2e.ac4", "data": {"text": "hello"}}
    denied = call(CATALYST, "publish_message", message, token=read.access)
    assert denied.status_code == 403
    told = challenge(denied)
    assert told["error"] == "insufficient_scope" and told["scope"] == "write"
    assert told["resource_metadata"].endswith("/.well-known/oauth-protected-resource/mcp")
    worked(call(CATALYST, "list_streams", token=read.access))                     # reading still works

    # Step-up: the client asks again for what the 403 named. The person is
    # already signed in and is asked only about the new access.
    client = OwnClient(CATALYST, client_id=read.client_id)
    page.goto(client.begin("read write"))
    page.wait_for_url(CONSENT)
    page.get_by_test_id("consent-approve").wait_for()
    assert [li.get_attribute("data-scope") for li in page.get_by_test_id("consent-scope").locator("li").all()] == [
        "read", "write"]
    page.get_by_test_id("consent-approve").click()
    page.wait_for_url(re.compile(re.escape(REDIRECT) + r"\?"))
    write = client.finish(page.url)
    assert write.scope == "read write"
    published = worked(call(CATALYST, "publish_message", message, token=write.access))
    assert published, published
    logged = _sql("SELECT count(*) FROM public.auth_audit_log WHERE event_type = 'oauth_consent_granted' "
                  "AND user_id = %s", (user_id(person),))[0][0]
    assert logged == 2


def test_ac4_the_same_rule_on_the_foundry_server(person):
    read = connect_quickly(FOUNDRY, person, scope="read")
    denied = call(FOUNDRY, "create_workspace", {"name": "e2e-ac4"}, token=read.access)
    assert denied.status_code == 403 and challenge(denied)["scope"] == "write"
    worked(call(FOUNDRY, "get_capacity", token=read.access))
    write = connect_quickly(FOUNDRY, person, scope="read write")
    # Past the gate. The stack has no Forgejo, so compute itself declines to
    # create a workspace; what matters here is that the answer is compute's.
    answer = result(call(FOUNDRY, "create_workspace", {"name": "e2e-ac4"}, token=write.access))
    assert answer.get("isError") is True and "Workspace directory is unavailable" in json.dumps(answer)


# == ac-5: refresh rotation, reuse detection, the two lifetimes ==================================

def test_ac5_refresh_rotates_and_reuse_of_an_old_token_ends_the_grant(person):
    connection = connect_quickly(CATALYST, person)
    client = OwnClient(CATALYST, client_id=connection.client_id)
    second = client.refresh(connection)
    assert second.refresh_token != connection.refresh and second.access_token != connection.access
    worked(call(CATALYST, "list_streams", token=second.access_token))

    from tests.e2e.sso.mcp_oauth_client import OAuthError

    with pytest.raises(OAuthError, match="invalid_grant"):                        # the old one, a second time
        client.refresh(connection, connection.refresh)
    with pytest.raises(OAuthError, match="invalid_grant"):                        # and the grant went with it
        client.refresh(connection, second.refresh_token)
    assert _sql("SELECT revoked_reason FROM public.oauth_grants WHERE user_id = %s", (user_id(person),)) == [
        ("refresh_reuse",)]
    took = refused_within(30, lambda: call(CATALYST, "list_streams", token=second.access_token))
    print(f"reuse detected: access ended at the MCP server after {took:.0f} s")


def test_ac5_both_lifetimes_are_administrator_settings_and_hold(person, admin):
    try:
        changed = admin.put("/oauth/admin/settings", json={"refresh_days": 2, "max_days": 5})
        assert changed.status_code == 200, changed.text
        time.sleep(11)                                                            # the API re-reads within 10 s
        connection = connect_quickly(CATALYST, person)
        client = OwnClient(CATALYST, client_id=connection.client_id)
        (grant_id, grant_days) = _sql(
            "SELECT id::text, round(extract(epoch FROM expires_at - now()) / 86400) FROM public.oauth_grants "
            "WHERE user_id = %s AND revoked_at IS NULL", (user_id(person),))[0]
        (refresh_days,) = _sql(
            "SELECT round(extract(epoch FROM expires_at - now()) / 86400) FROM public.oauth_tokens "
            "WHERE grant_id = %s AND kind = 'refresh' AND consumed_at IS NULL AND revoked_at IS NULL", (grant_id,))[0]
        assert (int(refresh_days), int(grant_days)) == (2, 5)

        # Used every day, the connection slides forward but never past the overall limit.
        for day in range(1, 5):
            _sql("UPDATE public.oauth_grants SET consented_at = consented_at - interval '1 day', "
                 "expires_at = expires_at - interval '1 day' WHERE id = %s", (grant_id,))
            _sql("UPDATE public.oauth_tokens SET created_at = created_at - interval '1 day', "
                 "expires_at = expires_at - interval '1 day' WHERE grant_id = %s", (grant_id,))
            tokens = client.refresh(connection)
            connection.refresh, connection.access = tokens.refresh_token, tokens.access_token
        (left,) = _sql("SELECT extract(epoch FROM max(expires_at) - now()) / 86400 FROM public.oauth_tokens "
                       "WHERE grant_id = %s AND kind = 'refresh' AND consumed_at IS NULL", (grant_id,))[0]
        assert 0 < float(left) <= 1.01, "a refresh token must not outlive the overall limit"
        _sql("UPDATE public.oauth_grants SET expires_at = expires_at - interval '1 day 1 minute' WHERE id = %s",
             (grant_id,))
        from tests.e2e.sso.mcp_oauth_client import OAuthError

        with pytest.raises(OAuthError, match="invalid_grant"):                    # day five: approve again
            client.refresh(connection)

        # Left unused past the idle limit, a connection ends on its own.
        idle = connect_quickly(FOUNDRY, person)
        _sql("UPDATE public.oauth_tokens SET expires_at = expires_at - interval '2 days 1 minute' "
             "WHERE kind = 'refresh' AND grant_id = (SELECT id FROM public.oauth_grants WHERE user_id = %s "
             "AND resource = %s AND revoked_at IS NULL)", (user_id(person), FOUNDRY))
        with pytest.raises(OAuthError, match="invalid_grant"):
            OwnClient(FOUNDRY, client_id=idle.client_id).refresh(idle)
    finally:
        assert admin.put("/oauth/admin/settings", json={"refresh_days": 30, "max_days": 90}).status_code == 200
        time.sleep(11)


# == ac-6: four ways a connection ends, each within 30 seconds at the MCP server ================

def _disconnect_in_settings(page, email, admin):  # noqa: F811
    page.goto(f"{UI}/login")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name=re.compile(r"^Sign in$")).click()
    page.wait_for_url(lambda url: "/login" not in url)
    page.goto(f"{UI}/settings")
    page.get_by_test_id("connection-disconnect").click()
    page.get_by_test_id("connection-disconnect-confirm").click()
    page.get_by_test_id("connections-empty").wait_for()


def _deactivate(page, email, admin):  # noqa: F811
    assert admin.delete(f"/users/{user_id(email)}").status_code == 200


def _change_password(page, email, admin):  # noqa: F811
    changed = httpx.post(f"{API}/auth/change-password", headers={"Authorization": f"Bearer {session(email)}"},
                         json={"current_password": PASSWORD, "new_password": "Another-Pw-987654!"})
    assert changed.status_code == 200, changed.text


def _administrator_revokes(page, email, admin):  # noqa: F811
    (grant_id,) = _sql("SELECT id::text FROM public.oauth_grants WHERE user_id = %s AND revoked_at IS NULL",
                       (user_id(email),))[0]
    assert admin.delete(f"/oauth/admin/connections/{grant_id}").status_code == 200


@pytest.mark.parametrize("end", [_disconnect_in_settings, _deactivate, _change_password, _administrator_revokes],
                         ids=lambda f: f.__name__.strip("_"))
def test_ac6_ended_access_stops_at_the_mcp_server_within_thirty_seconds(page, person, admin, end):  # noqa: F811
    connection = connect_quickly(CATALYST, person, scope="read write")
    bystander_email = f"mcp-{uuid.uuid4().hex[:8]}@ssoe2e.example.com"
    _create_password_user(admin, bystander_email)
    bystander = connect_quickly(CATALYST, bystander_email)
    for _ in range(2):                                                            # warm the server's caches
        worked(call(CATALYST, "list_streams", token=connection.access))
    end(page, person, admin)
    took = refused_within(30, lambda: call(CATALYST, "list_streams", token=connection.access))
    print(f"{end.__name__.strip('_')}: refused after {took:.0f} s")
    assert call(CATALYST, "publish_message", {"topic": "t", "data": {}}, token=connection.access).status_code == 401
    assert httpx.post(f"{API}/oauth/token", data={
        "grant_type": "refresh_token", "refresh_token": connection.refresh, "client_id": connection.client_id,
        "resource": CATALYST}).json()["error"] == "invalid_grant"
    worked(call(CATALYST, "list_streams", token=bystander.access))                # nobody else is affected


# == ac-7: keys and session tokens through both servers, as before ==============================

def test_ac7_keys_and_session_tokens_work_through_both_servers_as_before(person):
    token = session(person)
    created = httpx.post(f"{API}/api-keys", headers={"Authorization": f"Bearer {token}"},
                         json={"name": "e2e", "expires_in_days": 1})
    assert created.status_code == 201, created.text
    key = created.json()["api_key"]
    for credential in ({"key": key}, {"token": token}):
        assert "agents:messages" in worked(call(CATALYST, "list_streams", **credential))["streams"]
        worked(call(CATALYST, "publish_message", {"topic": "e2e.ac7", "data": {"k": 1}}, **credential))
        assert worked(call(FOUNDRY, "list_workspaces", **credential))["count"] == 0
        listed = result(rpc(CATALYST, "tools/list", **credential))
        assert {"publish_message", "query_sql", "list_streams"} <= {tool["name"] for tool in listed["tools"]}
    for server in (CATALYST, FOUNDRY):
        assert call(server, "list_streams", key="pk_live_" + "0" * 40).status_code == 401
        assert call(server, "list_streams", token="not-a-token").status_code == 401
        assert rpc(server, "tools/list").status_code == 401


# == ac-8: the off switch =======================================================================

def test_ac8_the_off_switch_stops_sign_in_and_leaves_keys_working(person, admin):
    connection = connect_quickly(CATALYST, person)
    created = httpx.post(f"{API}/api-keys", headers={"Authorization": f"Bearer {session(person)}"},
                         json={"name": "e2e-off", "expires_in_days": 1})
    key = created.json()["api_key"]
    worked(call(CATALYST, "list_streams", token=connection.access))
    try:
        assert admin.put("/oauth/admin/settings", json={"enabled": False}).status_code == 200
        took = refused_within(30, lambda: call(CATALYST, "list_streams", token=connection.access))
        print(f"off switch: sign-in token refused after {took:.0f} s")
        # Still there for web applications, whose switch is a separate one.
        assert httpx.get(f"{API}/.well-known/oauth-authorization-server").status_code == 200
        assert httpx.get(OwnClient(CATALYST).client_id).status_code == 200       # (the client itself is fine)
        refused = httpx.get(f"{API}/oauth/authorize", params={"client_id": connection.client_id},
                            follow_redirects=False)
        assert refused.status_code == 404 and "location" not in refused.headers
        paused = httpx.post(f"{API}/oauth/token", data={
            "grant_type": "refresh_token", "refresh_token": connection.refresh, "client_id": connection.client_id,
            "resource": CATALYST})
        assert paused.status_code == 503 and paused.json()["error"] == "temporarily_unavailable"
        for server, tool in ((CATALYST, "list_streams"), (FOUNDRY, "list_workspaces")):
            worked(call(server, tool, key=key))
            worked(call(server, tool, token=session(person)))
    finally:
        assert admin.put("/oauth/admin/settings", json={"enabled": True}).status_code == 200
    started = time.monotonic()                                                    # back on: nothing was lost
    while call(CATALYST, "list_streams", token=connection.access).status_code != 200:
        assert time.monotonic() - started < 30
        time.sleep(1)
    worked(call(CATALYST, "list_streams", key=key))


# == ac-9: no token, code or secret in logs, audit entries or error bodies ======================

def test_ac9_no_token_code_or_secret_in_any_log_audit_entry_or_error_body(person):
    connection = connect_quickly(CATALYST, person)
    bodies = []
    for response in (
            call(FOUNDRY, "list_workspaces", token=connection.access),            # wrong server
            call(CATALYST, "publish_message", {"topic": "t", "data": {}}, token=connection.access),   # wrong scope
            call(CATALYST, "list_streams", token=connection.refresh),             # not an access token
            httpx.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {connection.access}"}),
            httpx.post(f"{FLIGHT}/query", json={"sql": "SELECT 1"},
                       headers={"Authorization": f"Bearer {connection.access}"}),
            httpx.post(f"{API}/oauth/token", data={"grant_type": "refresh_token", "client_id": "x",
                                                   "refresh_token": connection.refresh, "resource": CATALYST}),
            httpx.post(f"{API}/oauth/token", data={"grant_type": "authorization_code", "code": connection.access,
                                                   "client_id": connection.client_id, "redirect_uri": REDIRECT,
                                                   "code_verifier": "v" * 43, "resource": CATALYST}),
            httpx.delete(f"{API}/oauth/connections/{connection.access}",
                         headers={"Authorization": f"Bearer {session(person)}"})):
        assert response.status_code >= 400, response.text[:200]
        bodies.append(response.text + json.dumps(dict(response.headers)))

    handled = {value for value in HANDLED if value}
    assert len(handled) >= 20 and all(len(value) >= 43 for value in handled), len(handled)
    keys = [entry["key"] for entry in json.loads((RUN / "mcp.json").read_text()).values()]
    secrets_ = handled | set(keys) | {E["SUPABASE_JWT_SECRET"], E["SUPABASE_SERVICE_KEY"], E["E2E_ADMIN_PASSWORD"]}

    logs = {path.name: path.read_text(errors="replace") for path in RUN.glob("*.log")}
    assert {"api.log", "compute.log", "catalyst-mcp.log", "foundry-mcp.log"} <= set(logs)
    assert all(len(logs[name]) > 200 for name in ("api.log", "catalyst-mcp.log", "foundry-mcp.log"))
    flight = subprocess.run(["docker", "logs", "sso-e2e-flight"], capture_output=True, text=True)
    logs["flight"] = flight.stdout + flight.stderr
    assert len(logs["flight"]) > 200
    audit = " ".join(row[0] for row in _sql("SELECT row_to_json(a)::text FROM public.auth_audit_log a"))
    config_audit = " ".join(row[0] for row in _sql("SELECT row_to_json(a)::text FROM public.audit_log a"))
    assert "oauth_token_issued" in audit and "oauth_access_revoked" in audit

    places = {**logs, "auth audit log": audit, "configuration audit log": config_audit,
              "error bodies": " ".join(bodies)}
    found = [(name, secret[:12]) for name, text in places.items() for secret in secrets_ if secret in text]
    assert found == [], f"a credential reached: {found}"
    # Not even the distinctive part of a token: the prefix may be logged, the rest never.
    tails = [(name, value[:8]) for name, text in places.items() for value in handled if value[-24:] in text]
    assert tails == [], f"part of a credential reached: {tails}"
