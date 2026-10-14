"""Self-contained MCP test server for Catalyst's MCP-connection E2E.

One Starlette app on ``PORT`` (default 8080):

* ``/mcp``        OAuth-protected Streamable HTTP MCP server. This app is also
                  the authorization server (issuer = ``PUBLIC_URL``): DCR at
                  ``/register``, consent page at ``/authorize``, ``/token``,
                  ``/revoke``, RFC 8414 + RFC 9728 metadata.
* ``/mcp-key``    Same tools behind a static ``API_KEY``.
* ``/admin/*``    ``X-Admin-Key`` protected hooks to mutate tool descriptions.
* ``/healthz``

Run: ``PUBLIC_URL=... API_KEY=... ADMIN_KEY=... python server.py``.
"""

from __future__ import annotations

import contextlib
import hmac
import html
import logging
import os
from dataclasses import dataclass
from typing import AsyncIterator, Final
from urllib.parse import urlparse

from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route

from gates import ApiKeyGate, ToolScopeGate
from oauth_provider import DEFAULT_SCOPES, VALID_SCOPES, InMemoryOAuthProvider, PendingAuthorization
from tools import (
    TOOL_DESCRIPTIONS,
    TOOL_REQUIRED_SCOPES,
    NoteStore,
    register_tools,
    reset_tool_descriptions,
    set_tool_description,
)

logger = logging.getLogger("mcp-test-server")

DEFAULT_PORT: Final = 8080
OAUTH_MOUNT: Final = "/mcp"
KEY_MOUNT: Final = "/mcp-key"
PRM_PATH: Final = "/.well-known/oauth-protected-resource"
MAX_DESCRIPTION_LENGTH: Final = 2000


@dataclass(frozen=True)
class Settings:
    public_url: str
    api_key: str
    admin_key: str
    port: int = DEFAULT_PORT

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        missing = [name for name in ("PUBLIC_URL", "API_KEY", "ADMIN_KEY") if not source.get(name)]
        if missing:
            raise RuntimeError(f"missing required environment variable(s): {', '.join(missing)}")
        return cls(
            public_url=source["PUBLIC_URL"].rstrip("/"),
            api_key=source["API_KEY"],
            admin_key=source["ADMIN_KEY"],
            port=int(source.get("PORT", str(DEFAULT_PORT))),
        )

    @property
    def resource_url(self) -> str:
        return f"{self.public_url}{OAUTH_MOUNT}"

    @property
    def resource_metadata_url(self) -> str:
        return f"{self.public_url}{PRM_PATH}{OAUTH_MOUNT}"


def transport_security(settings: Settings) -> TransportSecuritySettings:
    """Host-header allowlist: the public host, loopback and the in-cluster Service names."""
    public_host = urlparse(settings.public_url).netloc
    service_hosts = ("mcp-test-server", "mcp-test-server.catalyst", "mcp-test-server.catalyst.svc.cluster.local")
    allowed = [public_host, f"{public_host}:*", "localhost:*", "127.0.0.1:*", "[::1]:*"]
    allowed += [h for s in service_hosts for h in (s, f"{s}:*")]
    return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=allowed)


# -- consent page --------------------------------------------------------------

_CONSENT_HTML: Final = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>MCP test server – approve access</title></head>
<body style="font-family: system-ui, sans-serif; max-width: 32rem; margin: 3rem auto;">
<h1>Approve access?</h1>
<p><strong>{client}</strong> wants scopes: <code>{scopes}</code></p>
<form method="post" action="/authorize">
  <input type="hidden" name="txn" value="{txn}">
  <button type="submit" id="approve" name="action" value="approve">Approve</button>
  <button type="submit" id="deny" name="action" value="deny" hidden>Deny</button>
</form>
</body></html>
"""


def render_consent(pending: PendingAuthorization) -> HTMLResponse:
    return HTMLResponse(
        _CONSENT_HTML.format(
            client=html.escape(pending.client_name or pending.client_id),
            scopes=html.escape(" ".join(pending.params.scopes or DEFAULT_SCOPES)),
            txn=html.escape(pending.txn),
        ),
        headers={"Cache-Control": "no-store"},
    )


def consent_error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": "invalid_request", "error_description": message}, status_code=status)


def build_authorize_routes(provider: InMemoryOAuthProvider) -> list[Route]:
    """``/authorize`` renders the consent page in place of the SDK's redirect."""
    sdk_handler = AuthorizationHandler(provider)

    async def decide(txn: str, action: str | None) -> Response:
        target = provider.approve(txn) if action == "approve" else provider.deny(txn)
        if target is None:
            return consent_error("unknown or expired consent transaction")
        return RedirectResponse(target, status_code=302, headers={"Cache-Control": "no-store"})

    async def authorize(request: Request) -> Response:
        if request.method == "POST":
            form = await request.form()
            txn, action = form.get("txn"), form.get("action")
            if isinstance(txn, str):
                return await decide(txn, action if isinstance(action, str) else None)
        response = await sdk_handler.handle(request)
        txn = provider.txn_from_consent_url(response.headers.get("location", ""))
        if txn is None:
            return response  # validation error: SDK's JSON or redirect-with-error
        pending = provider.get_pending(txn)
        return render_consent(pending) if pending else consent_error("consent transaction vanished")

    async def consent(request: Request) -> Response:
        pending = provider.get_pending(request.query_params.get("txn", ""))
        return render_consent(pending) if pending else consent_error("unknown or expired consent transaction", 404)

    return [
        Route("/authorize", authorize, methods=["GET", "POST"]),
        Route("/authorize/consent", consent, methods=["GET"]),
    ]


# -- protected resource metadata (RFC 9728) ---------------------------------------


def build_prm_routes(settings: Settings) -> list[Route]:
    document = {
        "resource": settings.resource_url,
        "authorization_servers": [settings.public_url],
        "scopes_supported": list(VALID_SCOPES),
        "bearer_methods_supported": ["header"],
        "resource_name": "Catalyst MCP test server",
    }

    async def prm(_: Request) -> Response:
        return JSONResponse(document, headers={"Access-Control-Allow-Origin": "*"})

    return [Route(PRM_PATH, prm, methods=["GET"]), Route(f"{PRM_PATH}{OAUTH_MOUNT}", prm, methods=["GET"])]


# -- admin ----------------------------------------------------------------------


def build_admin_routes(settings: Settings, servers: list[MCPServer], notes: NoteStore) -> list[Route]:
    def unauthorized() -> JSONResponse:
        return JSONResponse({"error": "unauthorized", "error_description": "missing or invalid admin key"}, 401)

    def authorized(request: Request) -> bool:
        presented = request.headers.get("x-admin-key", "")
        return hmac.compare_digest(presented.encode(), settings.admin_key.encode())

    def state_payload() -> dict[str, object]:
        return {"descriptions": dict(TOOL_DESCRIPTIONS), "note_count": len(notes)}

    async def state(request: Request) -> Response:
        if not authorized(request):
            return unauthorized()
        return JSONResponse(state_payload())

    async def set_description(request: Request) -> Response:
        if not authorized(request):
            return unauthorized()
        try:
            body = await request.json()
        except ValueError:
            return JSONResponse({"error": "invalid_json"}, 400)
        description = body.get("description") if isinstance(body, dict) else None
        if not isinstance(description, str) or not description.strip() or len(description) > MAX_DESCRIPTION_LENGTH:
            return JSONResponse({"error": "invalid_description", "error_description": "non-empty string required"}, 400)
        name = request.path_params["name"]
        if not set_tool_description(servers, name, description):
            return JSONResponse({"error": "unknown_tool", "tool": name}, 404)
        logger.info("tool %r description changed via admin API", name)
        return JSONResponse({"ok": True, "name": name, "description": description})

    async def reset(request: Request) -> Response:
        if not authorized(request):
            return unauthorized()
        reset_tool_descriptions(servers)
        notes.clear()
        return JSONResponse({"ok": True, **state_payload()})

    return [
        Route("/admin/state", state, methods=["GET"]),
        Route("/admin/tools/{name}/description", set_description, methods=["POST"]),
        Route("/admin/reset", reset, methods=["POST"]),
    ]


# -- app factory ----------------------------------------------------------------


def build_oauth_server(settings: Settings, provider: InMemoryOAuthProvider) -> MCPServer:
    auth = AuthSettings(
        issuer_url=AnyHttpUrl(settings.public_url),
        resource_server_url=AnyHttpUrl(settings.resource_url),
        client_registration_options=ClientRegistrationOptions(
            enabled=True, valid_scopes=list(VALID_SCOPES), default_scopes=list(DEFAULT_SCOPES)
        ),
        revocation_options=RevocationOptions(enabled=True),
        required_scopes=None,  # per-tool scopes are enforced by ToolScopeGate + the tool itself
        validate_token_resource=False,  # clients may omit the RFC 8707 resource indicator
    )
    return MCPServer("mcp-test-oauth", instructions="Catalyst MCP E2E test server (OAuth)", auth_server_provider=provider, auth=auth)


def create_app(settings: Settings) -> Starlette:
    provider = InMemoryOAuthProvider(settings.public_url)
    notes = NoteStore()
    security = transport_security(settings)

    oauth_server = build_oauth_server(settings, provider)
    register_tools(oauth_server, notes, enforce_scopes=True)
    oauth_app = oauth_server.streamable_http_app(
        streamable_http_path=OAUTH_MOUNT, stateless_http=True, transport_security=security
    )

    key_server = MCPServer("mcp-test-key", instructions="Catalyst MCP E2E test server (API key)")
    register_tools(key_server, notes, enforce_scopes=False)
    key_app = key_server.streamable_http_app(
        streamable_http_path=KEY_MOUNT, stateless_http=True, transport_security=security
    )

    async def healthz(_: Request) -> Response:
        return JSONResponse({"ok": True})

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        async with oauth_server.session_manager.run(), key_server.session_manager.run():
            logger.info("mcp-test-server ready: issuer=%s resource=%s", settings.public_url, settings.resource_url)
            yield

    routes = [
        Route("/healthz", healthz, methods=["GET"]),
        *build_prm_routes(settings),
        *build_authorize_routes(provider),
        *build_admin_routes(settings, [oauth_server, key_server], notes),
        Route(OAUTH_MOUNT, endpoint=ToolScopeGate(oauth_app, provider, TOOL_REQUIRED_SCOPES, settings.resource_metadata_url)),
        Route(KEY_MOUNT, endpoint=ApiKeyGate(key_app, settings.api_key)),
        Mount("/", app=oauth_app),  # /.well-known/oauth-authorization-server, /register, /token, /revoke
    ]
    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.provider = provider
    app.state.notes = notes
    app.state.servers = (oauth_server, key_server)
    return app


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()
    uvicorn.run(create_app(settings), host="0.0.0.0", port=settings.port, proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":  # pragma: no cover
    main()
