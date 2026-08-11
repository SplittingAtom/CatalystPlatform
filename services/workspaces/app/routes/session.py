"""Foundry session routes — keep a user signed in without a datalake tab.

POST /auth/session — establish: trade a currently-valid GoTrue token for an
                     httpOnly session cookie (host-only, Path=/). Rejects
                     BFF-minted tokens so a leaked 1-hour access token can
                     never be upgraded into a persistent session.
POST /auth/refresh — mint a fresh access token from the session cookie and
                     re-sync the shared-domain catalyst_token cookie; the
                     session cookie slides forward (capped at an absolute
                     lifetime). Requires the X-Foundry-Session header — a
                     custom header forces a CORS preflight (which the BFF
                     never grants), so same-site pages on sibling subdomains
                     cannot trigger a cookie re-issue (CSRF hardening).
POST /auth/logout  — revoke the session (Valkey denylist keyed by jti) and
                     clear both cookies. No header requirement: the datalake
                     logout fires a no-cors POST here so platform sign-out
                     terminates the Foundry session too.

Rationale and key separation are documented in ../session_tokens.py.
"""

import logging
import time

import jwt as pyjwt
from fastapi import APIRouter, HTTPException, Request, Response

from ..auth import decode_token
from ..session_tokens import (
    ISSUER,
    create_session_token,
    derive_session_key,
    mint_access_token,
    verify_session_token,
)

logger = logging.getLogger(__name__)
router = APIRouter()

_REVOKED_KEY_PREFIX = "foundry:session:revoked:"
CSRF_HEADER = "X-Foundry-Session"


def _set_session_cookie(response: Response, settings, value: str) -> None:
    response.set_cookie(
        settings.session_cookie_name, value,
        max_age=settings.session_ttl_seconds,
        httponly=True, secure=settings.cookie_secure, samesite="lax", path="/",
    )


def _set_access_cookie(response: Response, settings, token: str) -> None:
    # Mirrors the datalake UI's syncSessionCookie: JS-readable (the app sends
    # it as a bearer / WS first frame) and domain-wide (forward-auth on
    # sibling hosts reads it). Max-Age matches the token's actual lifetime.
    response.set_cookie(
        settings.auth_cookie_name, token,
        max_age=settings.access_ttl_seconds,
        domain=settings.cookie_domain or None,
        secure=settings.cookie_secure, samesite="lax", path="/",
    )


async def _is_revoked(request: Request, jti: str | None) -> bool:
    """Denylist check; fail-open on Valkey outage (availability over the rare
    revoked-session window — the JWT expiry still bounds it)."""
    if not jti:
        return False
    try:
        return bool(await request.app.state.valkey.get(_REVOKED_KEY_PREFIX + jti))
    except Exception as e:
        logger.warning("session revocation check unavailable: %s", e)
        return False


@router.post("/auth/session")
async def establish_session(request: Request, response: Response):
    """Requires a currently-valid GoTrue JWT — the session is an extension
    of an authenticated login, never a way to create one."""
    settings = request.app.state.settings
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    try:
        payload = decode_token(header.removeprefix("Bearer "), settings.supabase_jwt_secret)
    except pyjwt.PyJWTError:
        raise HTTPException(status_code=401, detail="invalid or expired token")
    if not payload.get("sub") or not payload.get("email"):
        raise HTTPException(status_code=401, detail="token missing required claims")
    if payload.get("iss") == ISSUER:
        # Minted tokens refresh sessions; they must not create them.
        raise HTTPException(status_code=401, detail="minted token cannot establish a session")

    session_key = derive_session_key(settings.supabase_jwt_secret)
    cookie = create_session_token(
        payload, session_key, settings.session_ttl_seconds,
        settings.session_max_lifetime_seconds)
    _set_session_cookie(response, settings, cookie)
    logger.info("foundry session established for %s", payload.get("email"))
    return {"session_ttl_seconds": settings.session_ttl_seconds}


@router.post("/auth/refresh")
async def refresh_access_token(request: Request, response: Response):
    if not request.headers.get(CSRF_HEADER):
        raise HTTPException(status_code=403, detail="missing session header")
    settings = request.app.state.settings
    cookie = request.cookies.get(settings.session_cookie_name, "")
    if not cookie:
        raise HTTPException(status_code=401, detail="no foundry session")
    session_key = derive_session_key(settings.supabase_jwt_secret)
    try:
        claims = verify_session_token(cookie, session_key)
    except pyjwt.PyJWTError:
        raise HTTPException(status_code=401, detail="invalid or expired session")
    if await _is_revoked(request, claims.get("jti")):
        raise HTTPException(status_code=401, detail="session revoked")

    token, expires_at = mint_access_token(
        claims, settings.supabase_jwt_secret, settings.access_ttl_seconds)
    _set_access_cookie(response, settings, token)
    # Sliding window (capped in create_session_token at the absolute
    # lifetime): an active Foundry user never gets logged out mid-work.
    renewed = create_session_token(
        claims, session_key, settings.session_ttl_seconds,
        settings.session_max_lifetime_seconds)
    _set_session_cookie(response, settings, renewed)
    logger.info("foundry access token refreshed for %s", claims.get("email"))
    return {
        "access_token": token,
        "expires_at": expires_at,
        "email": claims.get("email", ""),
    }


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, response: Response):
    settings = request.app.state.settings
    cookie = request.cookies.get(settings.session_cookie_name, "")
    if cookie:
        session_key = derive_session_key(settings.supabase_jwt_secret)
        try:
            claims = verify_session_token(cookie, session_key)
            jti = claims.get("jti")
            remaining = int(claims.get("exp", 0)) - int(time.time())
            if jti and remaining > 0:
                await request.app.state.valkey.setex(
                    _REVOKED_KEY_PREFIX + jti, remaining, "1")
        except pyjwt.PyJWTError:
            pass  # already invalid — nothing to revoke
        except Exception as e:
            # Cookie clearing still proceeds; only the denylist write failed.
            logger.warning("session revocation write failed: %s", e)

    response.delete_cookie(settings.session_cookie_name, path="/")
    # The datalake UI writes catalyst_token both host-only and domain-wide
    # depending on environment — clear both variants.
    response.delete_cookie(settings.auth_cookie_name, path="/")
    if settings.cookie_domain:
        response.delete_cookie(
            settings.auth_cookie_name, path="/", domain=settings.cookie_domain)
