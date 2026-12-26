"""Authorization request, code exchange and ID token validation (spec §5.2-5.3).

* Authorize: ``response_type=code``, ``scope=openid profile email``,
  ``prompt=select_account``, PKCE S256, ``state``, ``nonce`` and (when MFA is
  required) the ``claims`` parameter asking for the ``acrs`` context.
* Exchange: ``client_secret_post`` with the PKCE verifier.
* ID token: RS256 only (never ``none`` or HS*), exact issuer, ``aud`` =
  client id, ``tid`` = tenant, ``nonce``, exp/nbf/iat with 60 s leeway,
  ``auth_time`` recorded (not a freshness check: Entra reports the last
  credential entry), ``oid`` required.
"""

from __future__ import annotations

import json
import time
from typing import Any, Mapping, Optional
from urllib.parse import urlencode

import httpx
import jwt

from core.sso.discovery import DiscoveryCache, ProviderMetadata
from core.sso.errors import SsoFlowError
from core.sso.models import Provider
from core.sso.sealing import constant_time_equal

SCOPE = "openid profile email"
ALLOWED_ALGORITHMS = ("RS256",)
LEEWAY_SECONDS = 60
_MAX_SUBJECT = 255


def acrs_claims_parameter(provider: Provider) -> Optional[str]:
    if not provider.require_mfa or not provider.acrs_value:
        return None
    return json.dumps({"id_token": {"acrs": {"essential": True, "value": provider.acrs_value}}},
                      separators=(",", ":"))


def authorization_url(metadata: ProviderMetadata, provider: Provider, *, redirect_uri: str,
                      state: str, nonce: str, code_challenge: str) -> str:
    params = {
        "client_id": provider.client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": SCOPE,
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
        "response_mode": "query",
    }
    claims = acrs_claims_parameter(provider)
    if claims is not None:
        params["claims"] = claims
    separator = "&" if "?" in metadata.authorization_endpoint else "?"
    return f"{metadata.authorization_endpoint}{separator}{urlencode(params)}"


async def exchange_code(cache: DiscoveryCache, metadata: ProviderMetadata, provider: Provider, *,
                        client_secret: str, code: str, verifier: str, redirect_uri: str) -> str:
    """The raw ID token from the token endpoint. Other tokens are discarded."""
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": provider.client_id,
        "client_secret": client_secret,
        "code_verifier": verifier,
        "scope": SCOPE,
    }
    try:
        async with cache.client_factory() as client:
            response = await client.post(metadata.token_endpoint, data=form,
                                         headers={"Accept": "application/json"})
    except httpx.HTTPError:
        raise SsoFlowError("idp_unreachable") from None
    if response.status_code != 200:
        raise SsoFlowError("token_invalid" if response.status_code < 500 else "idp_unreachable")
    try:
        body = response.json()
    except ValueError:
        raise SsoFlowError("token_invalid") from None
    id_token = body.get("id_token") if isinstance(body, dict) else None
    if not isinstance(id_token, str) or not id_token:
        raise SsoFlowError("token_invalid")
    return id_token


def _check_auth_time(claims: Mapping[str, Any], now: float) -> None:
    """``auth_time`` is recorded, not used for freshness.

    Entra sets it to the user's last credential entry, which can be days old
    with an existing Entra session; freshness is bound by ``nonce`` + iat/exp.
    Only a malformed or future value is refused.
    """
    auth_time = claims.get("auth_time")
    if auth_time is None:
        return
    if not isinstance(auth_time, (int, float)) or isinstance(auth_time, bool):
        raise SsoFlowError("token_invalid")
    if auth_time - LEEWAY_SECONDS > now:
        raise SsoFlowError("token_invalid")


def check_claims(claims: Mapping[str, Any], provider: Provider, issuer: str,
                 expected_nonce: str, now: float) -> None:
    """Catalyst's own checks after signature verification (repeated deliberately)."""
    if claims.get("iss") != issuer:
        raise SsoFlowError("tenant_mismatch")
    tid = claims.get("tid")
    if not isinstance(tid, str) or tid.lower() != provider.tenant_id.lower():
        raise SsoFlowError("tenant_mismatch")
    aud = claims.get("aud")
    audiences = [aud] if isinstance(aud, str) else (aud if isinstance(aud, list) else [])
    if provider.client_id not in audiences:
        raise SsoFlowError("token_invalid")
    azp = claims.get("azp")
    if (azp is not None or len(audiences) > 1) and azp != provider.client_id:
        raise SsoFlowError("token_invalid")
    if not constant_time_equal(claims.get("nonce"), expected_nonce):
        raise SsoFlowError("token_invalid")
    _check_auth_time(claims, now)
    oid = claims.get("oid")
    if not isinstance(oid, str) or not oid or len(oid) > _MAX_SUBJECT:
        raise SsoFlowError("token_invalid")


async def validate_id_token(cache: DiscoveryCache, metadata: ProviderMetadata, provider: Provider,
                            id_token: str, *, issuer: str, expected_nonce: str,
                            now: Optional[float] = None) -> dict[str, Any]:
    """Verified claims, or ``SsoFlowError`` (``token_invalid`` / ``tenant_mismatch``)."""
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.PyJWTError:
        raise SsoFlowError("token_invalid") from None
    if header.get("alg") not in ALLOWED_ALGORITHMS:
        raise SsoFlowError("token_invalid")
    key = await cache.signing_key(metadata.jwks_uri, header.get("kid"))
    try:
        claims = jwt.decode(
            id_token, key.key, algorithms=list(ALLOWED_ALGORITHMS),
            audience=provider.client_id, leeway=LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud"], "verify_iss": False},
        )
    except jwt.ExpiredSignatureError:
        raise SsoFlowError("token_invalid") from None
    except jwt.PyJWTError:
        raise SsoFlowError("token_invalid") from None
    check_claims(claims, provider, issuer, expected_nonce, time.time() if now is None else now)
    return claims
