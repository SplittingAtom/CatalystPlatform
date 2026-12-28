"""Sign-in for the MCP servers: the OAuth 2.1 authorization server endpoints.

Spec ``docs/specs/mcp-sign-in.md`` section 4.2 (CAT-355). Catalyst's API is the
issuer; the MCP servers are the resources.

    GET  /.well-known/oauth-authorization-server   RFC 8414 metadata
    GET  /oauth/authorize                          start: validate, then to the consent page
    GET  /oauth/consent/{request}                  what the consent page shows   (session)
    POST /oauth/consent/{request}                  approve | deny | continue     (session)
    POST /oauth/token                              authorization_code, refresh_token; and token
                                                   exchange for the MCP servers (CAT-358)
    POST /oauth/revoke                             RFC 7009
    POST /oauth/register                           RFC 7591, only while the switch is on

Every endpoint is rate limited per client address. Responses that carry a code
or a token are ``no-store``. Error text is fixed: nothing a caller sent is
echoed back, so no token, code or verifier can end up in a body or a log.
"""

from __future__ import annotations

import asyncio
import html
import logging
from typing import Any, Mapping

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from api.routes import oauth_common as common
from core.oauth.errors import AuthorizeRefused, OAuthError
from core.oauth.server import GRANT_TOKEN_EXCHANGE, ConsentError

logger = logging.getLogger(__name__)

router = APIRouter(tags=["MCP sign-in (OAuth 2.1)"])

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
MAX_FORM_BYTES = 16 * 1024
MAX_JSON_BYTES = 16 * 1024


def _oauth_error(error: str, description: str, status: int = 400, **headers: str) -> JSONResponse:
    return JSONResponse({"error": error, "error_description": description}, status_code=status,
                        headers={**NO_STORE, **headers})


def _server_error(exc: Exception) -> JSONResponse:
    # Only the exception's type: its text may quote what the caller sent.
    logger.error("OAuth endpoint failed: %s", type(exc).__name__)
    return _oauth_error("server_error", "The request could not be completed. Try again shortly.", 500)


def _too_many(seconds: int) -> JSONResponse:
    return _oauth_error("temporarily_unavailable", "Too many requests. Try again shortly.", 429,
                        **{"Retry-After": str(seconds)})


def _refusal_page(exc: AuthorizeRefused) -> HTMLResponse:
    """Shown in the person's browser when a request cannot be sent back to the
    application, because the application or its return address is not trusted."""
    body = (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>Sign-in could not continue</title>"
        "<style>body{font:16px/1.5 system-ui,sans-serif;margin:12vh auto;max-width:34rem;padding:0 1.5rem;"
        "color:#1f2933}h1{font-size:1.25rem}code{background:#f1f3f5;padding:.1rem .35rem;border-radius:4px}"
        "</style></head><body><h1>Sign-in could not continue</h1>"
        f"<p>{html.escape(exc.message)}</p>"
        "<p>Nothing was shared with the application. You can close this page.</p>"
        f"<p><code>{html.escape(exc.code)}</code></p></body></html>"
    )
    return HTMLResponse(body, status_code=exc.status, headers={
        **NO_STORE, "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                               "frame-ancestors 'none'"})


async def _form(request: Request) -> Mapping[str, str] | None:
    """A form-encoded body as plain strings, or None when it is not one.
    A parameter sent twice is refused (RFC 6749 section 3.2)."""
    if "application/x-www-form-urlencoded" not in request.headers.get("content-type", "").lower():
        return None
    try:
        if len(await request.body()) > MAX_FORM_BYTES:
            return None
        form = await request.form()
    except Exception:
        return None
    out: dict[str, str] = {}
    for key, value in form.multi_items():
        if key in out or not isinstance(value, str):
            return None
        out[key] = value
    return out


# -- discovery -----------------------------------------------------------------

@router.get("/.well-known/oauth-authorization-server", include_in_schema=False)
async def authorization_server_metadata(request: Request) -> Response:
    if (wait := common.rate_limited(request, "metadata")) is not None:
        return _too_many(wait)
    try:
        document = await asyncio.to_thread(common.get_server().metadata)
    except Exception as exc:
        return _server_error(exc)
    if document is None:  # switched off: there is no authorization server here
        return JSONResponse({"error": "not_found"}, status_code=404, headers=NO_STORE)
    return JSONResponse(document, headers={"Cache-Control": "public, max-age=60"})


# -- authorization endpoint ------------------------------------------------------

@router.get("/oauth/authorize", include_in_schema=False)
async def authorize(request: Request) -> Response:
    if common.rate_limited(request, "authorize") is not None:
        return _refusal_page(AuthorizeRefused("rate_limited", "Too many sign-in attempts. Please wait a "
                                                              "minute and try again.", 429))
    params = {key: request.query_params.getlist(key) for key in request.query_params.keys()}
    try:
        location = await common.get_server().start_authorization(params, common.caller_of(request))
    except AuthorizeRefused as exc:
        return _refusal_page(exc)
    except Exception as exc:
        logger.error("authorization request failed: %s", type(exc).__name__)
        return _refusal_page(AuthorizeRefused("server_error", "Sign-in is unavailable right now. "
                                                              "Please try again.", 503))
    return RedirectResponse(location, status_code=302, headers={**NO_STORE, "Referrer-Policy": "no-referrer"})


# -- consent (called by the console's consent page) ------------------------------

class Decision(BaseModel):
    decision: str = Field(..., pattern=r"^(approve|deny|continue)$")


def _consent_error(exc: ConsentError) -> JSONResponse:
    return JSONResponse({"detail": {"code": exc.code, "message": exc.message}}, status_code=exc.status,
                        headers=NO_STORE)


def _unavailable(exc: AuthorizeRefused) -> JSONResponse:
    return JSONResponse({"detail": {"code": exc.code, "message": exc.message}}, status_code=exc.status,
                        headers=NO_STORE)


@router.get("/oauth/consent/{request_id}")
async def describe_consent(request_id: str, request: Request) -> Response:
    """What the application asks for. Does not spend the request."""
    user = common.require_session_user(request)
    if (wait := common.rate_limited(request, "consent")) is not None:
        return _too_many(wait)
    try:
        view = await asyncio.to_thread(common.get_server().describe_request, request_id, str(user.id))
    except ConsentError as exc:
        return _consent_error(exc)
    except AuthorizeRefused as exc:
        return _unavailable(exc)
    except Exception as exc:
        logger.error("consent request failed: %s", type(exc).__name__)
        return JSONResponse({"detail": {"code": "server_error", "message": "Sign-in is unavailable right "
                                                                           "now. Please try again."}},
                            status_code=503, headers=NO_STORE)
    return JSONResponse(view, headers=NO_STORE)


@router.post("/oauth/consent/{request_id}")
async def decide_consent(request_id: str, body: Decision, request: Request) -> Response:
    """Approve, decline, or continue on consent given earlier. Answers with the
    address to send the browser to; the request is spent."""
    user = common.require_session_user(request)
    if (wait := common.rate_limited(request, "consent")) is not None:
        return _too_many(wait)
    try:
        location = await asyncio.to_thread(common.get_server().decide, request_id, str(user.id),
                                           body.decision, common.caller_of(request))
    except ConsentError as exc:
        return _consent_error(exc)
    except AuthorizeRefused as exc:
        return _unavailable(exc)
    except Exception as exc:
        logger.error("consent request failed: %s", type(exc).__name__)
        return JSONResponse({"detail": {"code": "server_error", "message": "Sign-in is unavailable right "
                                                                           "now. Please try again."}},
                            status_code=503, headers=NO_STORE)
    return JSONResponse({"redirect_to": location}, headers=NO_STORE)


# -- connected applications (the person's own; CAT-360) --------------------------

@router.get("/oauth/connections")
async def my_connections(request: Request) -> Response:
    """The applications the signed-in person has connected."""
    user = common.require_session_user(request)
    if (wait := common.rate_limited(request, "consent")) is not None:
        return _too_many(wait)
    try:
        connections = await asyncio.to_thread(common.list_connections, user_id=str(user.id))
    except Exception as exc:
        logger.error("connections request failed: %s", type(exc).__name__)
        return JSONResponse({"detail": {"code": "server_error", "message": "Connected applications are "
                                                                           "unavailable right now."}},
                            status_code=503, headers=NO_STORE)
    return JSONResponse({"connections": connections}, headers=NO_STORE)


@router.delete("/oauth/connections/{grant_id}")
async def disconnect(grant_id: str, request: Request) -> Response:
    """Disconnect one application. Only the person's own connection matches;
    another person's id answers exactly like one that does not exist."""
    from core.oauth.hooks import REASON_USER

    user = common.require_session_user(request)
    if (wait := common.rate_limited(request, "consent")) is not None:
        return _too_many(wait)
    not_found = JSONResponse({"detail": {"code": "not_found", "message": "No such connection."}},
                             status_code=404, headers=NO_STORE)
    if (grant := common.uuid_or_none(grant_id)) is None:
        return not_found
    try:
        ended = await asyncio.to_thread(lambda: common.get_repo().revoke_grant(
            grant, reason=REASON_USER, actor_id=str(user.id), owner_id=str(user.id)))
    except Exception as exc:
        logger.error("disconnect failed: %s", type(exc).__name__)
        return JSONResponse({"detail": {"code": "server_error", "message": "The application could not be "
                                                                           "disconnected. Please try again."}},
                            status_code=503, headers=NO_STORE)
    if ended is None:
        return not_found
    return JSONResponse({"disconnected": True}, headers=NO_STORE)


# -- token endpoint --------------------------------------------------------------

@router.post("/oauth/token", include_in_schema=False)
async def token(request: Request) -> Response:
    if (wait := common.rate_limited(request, "token")) is not None:
        return _too_many(wait)
    form = await _form(request)
    if form is None:
        return _oauth_error("invalid_request", "The body must be form-encoded, each parameter once.")
    try:
        service_account_id = None
        if form.get("grant_type") == GRANT_TOKEN_EXCHANGE:
            service_account_id = await common.calling_service_account(request)
        result = await asyncio.to_thread(common.get_server().token, form, common.caller_of(request),
                                         service_account_id)
    except OAuthError as exc:
        return _oauth_error(exc.error, exc.description, exc.status)
    except Exception as exc:
        return _server_error(exc)
    return JSONResponse(result, headers=NO_STORE)


@router.post("/oauth/revoke", include_in_schema=False)
async def revoke(request: Request) -> Response:
    if (wait := common.rate_limited(request, "revoke")) is not None:
        return _too_many(wait)
    form = await _form(request)
    if form is None:
        return _oauth_error("invalid_request", "The body must be form-encoded, each parameter once.")
    try:
        await asyncio.to_thread(common.get_server().revoke, form, common.caller_of(request))
    except OAuthError as exc:
        return _oauth_error(exc.error, exc.description, exc.status)
    except Exception as exc:
        return _server_error(exc)
    return Response(status_code=200, headers=NO_STORE)


# -- dynamic client registration (D3: off unless an administrator turns it on) ----

@router.post("/oauth/register", include_in_schema=False)
async def register(request: Request) -> Response:
    if (wait := common.rate_limited(request, "register")) is not None:
        return _too_many(wait)
    body: Any = None
    try:
        raw = await request.body()
        if len(raw) <= MAX_JSON_BYTES:
            body = await request.json()
    except Exception:
        body = None
    try:
        result = await asyncio.to_thread(common.get_server().register, body, common.caller_of(request))
    except OAuthError as exc:
        return _oauth_error(exc.error, exc.description, exc.status)
    except Exception as exc:
        return _server_error(exc)
    if result is None:
        return JSONResponse({"error": "not_found"}, status_code=404, headers=NO_STORE)
    return JSONResponse(result, status_code=201, headers=NO_STORE)
