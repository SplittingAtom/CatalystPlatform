"""Entra SSO sign-in routes (spec §5; CAT-299). Public (no Catalyst session yet).

GET  /auth/sso/providers           sign-in buttons
GET  /auth/sso/start/{slug}        302 to Entra authorize (sealed state cookie)
GET  /auth/sso/callback/{slug}     302 to the UI: /login/sso?code=, /login?sso_link=1, /login?sso_error=
POST /auth/sso/exchange {code}     one-time code (+ browser-binding cookie) -> /auth/login JSON + return_to
GET  /auth/sso/link-intent         the pending link (cookie) -> {provider_name, email}
DELETE /auth/sso/link-intent       discard the pending link

Browser binding (review M1/M2): the exchange code only works together with the
``catalyst-sso-x`` cookie set at callback, and the link token never appears in
a URL: it lives in the ``catalyst-sso-link`` cookie (both HttpOnly, SameSite=Lax,
``__Host-`` prefixed on https, on the API host).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
from typing import Optional
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel

from api.routes import sso_common as common
from config.settings import is_auth_enabled
from core.sso.claims import identity_from_claims
from core.sso.config import (
    EXCHANGE_CODE_TTL_SECONDS, LINK_TOKEN_TTL_SECONDS, STATE_TTL_SECONDS, SsoConfig,
)
from core.sso.errors import SsoConfigError, SsoFlowError
from core.sso.issuer import build_issuer
from core.sso.linking import LINK_TOKEN_KIND
from core.sso.models import Provider
from core.sso.oidc import authorization_url, exchange_code, validate_id_token
from core.sso.providers import client_secret_for
from core.sso.return_to import safe_return_to
from core.sso.sealing import constant_time_equal, pkce_challenge, sealer_from_key, state_for_cookie
from core.sso.sign_in import SignInFlow
from models.auth import AuditEventType

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/sso", tags=["Single sign-on"])

SECURE_COOKIE = "__Host-catalyst-sso"
PLAIN_COOKIE = "catalyst-sso"
CODE_KIND = "code"
STATE_KIND = "state"


def _cookie_name(config: SsoConfig) -> str:
    return common.cookie_name(common.STATE_COOKIE, config)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _redirect(config: SsoConfig, path: str, **params: str) -> RedirectResponse:
    query = f"?{urlencode(params)}" if params else ""
    response = RedirectResponse(f"{config.ui_base_url}{path}{query}", status_code=302)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def _error_redirect(config: SsoConfig, code: str) -> RedirectResponse:
    return _redirect(config, "/login", sso_error=code)


def _clear_state_cookie(response: RedirectResponse, config: SsoConfig) -> RedirectResponse:
    common.clear_bound_cookie(response, common.STATE_COOKIE)
    return response


def _sso_available() -> bool:
    return is_auth_enabled() and common.get_config().enabled


async def _enabled_provider(repo, config: SsoConfig, slug: str) -> tuple[Provider, str]:
    provider = await asyncio.to_thread(repo.get_provider_by_slug, slug)
    if provider is None or not provider.enabled:
        raise SsoFlowError("provider_unavailable")
    secret = client_secret_for(provider, config)
    if not secret:
        raise SsoFlowError("provider_unavailable")
    return provider, secret


def _audit_failure(repo, request: Request, reason: str, provider_id: Optional[str],
                   detail: Optional[str] = None, diagnostics: Optional[dict] = None) -> None:
    details = {"method": "sso", "reason": reason}
    if provider_id:
        details["provider_id"] = provider_id
    if detail:
        details["detail"] = detail
    if diagnostics:
        details["diagnostics"] = diagnostics
    repo.audit(AuditEventType.LOGIN_FAILURE, details=details, **common.client_meta(request))


# ---------------------------------------------------------------------------
@router.get("/providers")
async def list_sign_in_providers():
    if not _sso_available():
        return {"providers": []}
    config = common.get_config()
    try:
        providers = await asyncio.to_thread(common.get_repo().list_providers, True)
    except Exception as exc:  # the login page must render even if SSO tables are missing
        logger.error("SSO provider listing failed: %s", type(exc).__name__)
        return {"providers": []}
    return {"providers": [{"slug": p.slug, "display_name": p.display_name}
                          for p in providers if client_secret_for(p, config)]}


@router.get("/start/{slug}")
async def start(slug: str, request: Request, returnTo: Optional[str] = None):  # noqa: N803 (wire name)
    config = common.get_config()
    if not _sso_available():
        return _error_redirect(config, "sso_disabled")
    common.check_rate_limit(request, "start")
    try:
        sealer = sealer_from_key(config.encryption_key)
    except SsoConfigError:
        raise common.http_error(503, "encryption_key_missing", "Single sign-on is not configured.")
    try:
        provider, _ = await _enabled_provider(common.get_repo(), config, slug)
        issuer = build_issuer(config.authority, provider.tenant_id)
        metadata = await common.get_cache().metadata_for_flow(issuer, config.allow_test_http)
    except (SsoFlowError, SsoConfigError):
        return _error_redirect(config, "provider_unavailable")
    verifier, nonce = secrets.token_urlsafe(48), secrets.token_urlsafe(24)
    cookie = sealer.seal({"s": slug, "v": verifier, "n": nonce, "r": safe_return_to(returnTo, config),
                          "j": secrets.token_urlsafe(8)})
    url = authorization_url(metadata, provider, redirect_uri=config.redirect_uri(slug),
                            state=state_for_cookie(cookie), nonce=nonce,
                            code_challenge=pkce_challenge(verifier))
    response = RedirectResponse(url, status_code=302)
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(_cookie_name(config), cookie, max_age=STATE_TTL_SECONDS, path="/",
                        secure=config.secure, httponly=True, samesite="lax")
    return response


def _open_state(request: Request, config: SsoConfig, slug: str) -> dict:
    cookie = request.cookies.get(_cookie_name(config)) or ""
    try:
        sealer = sealer_from_key(config.encryption_key)
    except SsoConfigError:
        raise SsoFlowError("provider_unavailable") from None
    payload = sealer.open(cookie, STATE_TTL_SECONDS)
    if payload is None or payload.get("s") != slug:
        raise SsoFlowError("state_invalid")
    if not constant_time_equal(request.query_params.get("state"), state_for_cookie(cookie)):
        raise SsoFlowError("state_invalid")
    store = common.get_one_time_store(config)
    if not store.spend(STATE_KIND, state_for_cookie(cookie), STATE_TTL_SECONDS):
        raise SsoFlowError("state_invalid")  # replayed callback
    return payload


async def _run_callback(request: Request, config: SsoConfig, slug: str, repo) -> tuple[RedirectResponse, Optional[str]]:
    params = request.query_params
    state = _open_state(request, config, slug)
    provider, secret = await _enabled_provider(repo, config, slug)
    if params.get("error"):
        raise SsoFlowError("idp_access_denied" if params.get("error") == "access_denied" else "idp_error")
    issuer = build_issuer(config.authority, provider.tenant_id)
    if params.get("iss") is not None and params.get("iss") != issuer:  # RFC 9207
        raise SsoFlowError("tenant_mismatch")
    code = params.get("code")
    if not code:
        raise SsoFlowError("token_invalid")
    cache = common.get_cache()
    metadata = await cache.metadata_for_flow(issuer, config.allow_test_http)
    id_token = await exchange_code(cache, metadata, provider, client_secret=secret, code=code,
                                   verifier=state["v"], redirect_uri=config.redirect_uri(slug))
    claims = await validate_id_token(cache, metadata, provider, id_token, issuer=issuer,
                                     expected_nonce=state["n"])
    identity = identity_from_claims(claims, provider)
    outcome = await SignInFlow(repo, common.get_bridge()).complete(provider, identity)
    store = common.get_one_time_store(config)
    if outcome.kind == "link_required":
        _audit_failure(repo, request, "link_required", provider.id)
        token = store.put(LINK_TOKEN_KIND, dict(outcome.link_payload or {}), LINK_TOKEN_TTL_SECONDS)
        response = _redirect(config, "/login", sso_link="1")
        common.set_bound_cookie(response, common.LINK_COOKIE, token, LINK_TOKEN_TTL_SECONDS, config)
        return response, provider.id
    binding = secrets.token_urlsafe(32)
    exchange = store.put(CODE_KIND, {"session": dict(outcome.session or {}), "return_to": state["r"],
                                     "b": _sha256(binding)}, EXCHANGE_CODE_TTL_SECONDS)
    repo.audit(AuditEventType.LOGIN_SUCCESS, user_id=outcome.user_id,
               details={"method": "sso", "provider_id": provider.id}, **common.client_meta(request))
    response = _redirect(config, "/login/sso", code=exchange)
    common.set_bound_cookie(response, common.EXCHANGE_COOKIE, binding, common.EXCHANGE_COOKIE_TTL_SECONDS,
                            config)
    return response, provider.id


@router.get("/callback/{slug}")
async def callback(slug: str, request: Request):
    config = common.get_config()
    if not _sso_available():
        return _clear_state_cookie(_error_redirect(config, "sso_disabled"), config)
    common.check_rate_limit(request, "callback")
    repo = common.get_repo()
    try:
        response, _ = await _run_callback(request, config, slug, repo)
    except SsoFlowError as exc:
        provider = None
        try:
            provider = await asyncio.to_thread(repo.get_provider_by_slug, slug)
        except Exception:
            pass
        _audit_failure(repo, request, exc.reason, provider.id if provider else None,
                       detail=exc.detail, diagnostics=exc.diagnostics)
        response = _error_redirect(config, exc.code)
    except SsoConfigError:
        response = _error_redirect(config, "provider_unavailable")
    except Exception as exc:  # DB errors, races: never a 500 with the state cookie left behind
        logger.error("SSO callback failed: %s", type(exc).__name__)
        _audit_failure(repo, request, "sign_in_failed", None)
        response = _error_redirect(config, "provider_unavailable")
    return _clear_state_cookie(response, config)


class ExchangeRequest(BaseModel):
    code: str


@router.post("/exchange")
async def exchange(payload: ExchangeRequest, request: Request):
    config = common.get_config()
    if not _sso_available():
        raise HTTPException(status_code=404, detail="Not Found")
    common.check_rate_limit(request, "exchange")
    binding = common.read_bound_cookie(request, common.EXCHANGE_COOKIE, config)
    try:
        data = common.get_one_time_store(config).take(CODE_KIND, payload.code, EXCHANGE_CODE_TTL_SECONDS)
    except (SsoConfigError, SsoFlowError):
        data = None
    # The code is consumed either way: a code redeemed from another browser
    # (login CSRF / leaked URL) is dead for everyone.
    bound = bool(data and binding and constant_time_equal(_sha256(binding), data.get("b")))
    if not bound or not isinstance(data.get("session"), dict):
        response = JSONResponse(status_code=400, content={"detail": {
            "code": "invalid_code", "message": "This sign-in link has expired. Please sign in again."}})
        common.clear_bound_cookie(response, common.EXCHANGE_COOKIE)
        return response
    body = {**data["session"], "return_to": safe_return_to(data.get("return_to"), config)}
    response = JSONResponse(content=body, headers={"Cache-Control": "no-store"})
    common.clear_bound_cookie(response, common.EXCHANGE_COOKIE)
    return response


def _link_store_and_token(request: Request, config: SsoConfig):
    token = common.read_bound_cookie(request, common.LINK_COOKIE, config)
    if not token:
        return None, None
    try:
        return common.get_one_time_store(config), token
    except (SsoConfigError, SsoFlowError):
        return None, None


@router.get("/link-intent")
async def link_intent(request: Request):
    """The pending link this browser carries: which Microsoft account would be linked."""
    config = common.get_config()
    if not _sso_available():
        raise HTTPException(status_code=404, detail="Not Found")
    common.check_rate_limit(request, "link_intent")
    store, token = _link_store_and_token(request, config)
    payload = store.peek(LINK_TOKEN_KIND, token, LINK_TOKEN_TTL_SECONDS) if store else None
    if not payload:
        response = JSONResponse(status_code=404, content={"detail": {
            "code": "no_link_intent", "message": "There is no pending account link."}})
        common.clear_bound_cookie(response, common.LINK_COOKIE)
        return response
    return JSONResponse(content={"provider_name": payload.get("provider_name") or "Microsoft",
                                 "email": payload.get("email")},
                        headers={"Cache-Control": "no-store"})


@router.delete("/link-intent")
async def discard_link_intent(request: Request):
    config = common.get_config()
    store, token = _link_store_and_token(request, config)
    if store:
        store.discard(LINK_TOKEN_KIND, token)
    response = JSONResponse(content={"success": True})
    common.clear_bound_cookie(response, common.LINK_COOKIE)
    return response
