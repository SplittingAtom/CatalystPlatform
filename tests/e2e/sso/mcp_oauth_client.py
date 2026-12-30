"""A standalone OAuth client for MCP servers, used by the sign-in e2e only.

It was compute's client for third-party MCP servers (``core/compute/mcp_oauth.py``)
until the agents were removed (CAT-388). It stays here because it is an
independent implementation to test Catalyst's own MCP sign-in against.

* :func:`discover` — RFC 9728 protected-resource metadata (from the 401's
  ``resource_metadata`` hint or the well-known paths), then the authorization
  server's metadata; the metadata issuer must match. Every fetched URL passes
  the D7 SSRF filter.
* :func:`register_client` — CIMD (URL-based ``client_id`` pointing at our
  published client-metadata document) when the server supports it, else
  dynamic client registration (RFC 7591) yielding a confidential client.
* :func:`authorize_url` — PKCE S256, ``state``, RFC 8707 ``resource``, scope.
* :func:`exchange_code` / :func:`refresh_token` — token requests with the
  verifier and ``resource``; RFC 9207 ``iss`` is validated when the server
  returns it; 403 ``insufficient_scope`` is handled by the caller via
  :func:`scope_union`.

This module never persists or logs a token; callers encrypt before storing.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional
from urllib.parse import urlencode

import httpx

from core.compute.mcp_ssrf import SsrfError, validate_mcp_url

STATE_RANDOM_BYTES = 24
STATE_MAC_BYTES = 16
DISCOVERY_TIMEOUT_S = 15.0
DEFAULT_GRANT_TYPES = ["authorization_code", "refresh_token"]


class OAuthError(Exception):
    """Discovery, registration or token exchange failed (message is safe to show)."""


@dataclass(frozen=True)
class Discovery:
    resource: str
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: Optional[str]
    scopes_supported: list[str]
    cimd_supported: bool
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ClientRegistration:
    client_id: str
    client_secret: Optional[str]
    auth_method: str  # none | client_secret_post | client_secret_basic
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Pkce:
    code_verifier: str
    code_challenge: str


@dataclass(frozen=True)
class TokenSet:
    access_token: str
    refresh_token: Optional[str]
    expires_in: Optional[int]
    scope: Optional[str]
    token_type: str = "Bearer"


def new_pkce() -> Pkce:
    from mcp.client.auth import PKCEParameters

    p = PKCEParameters.generate()
    return Pkce(code_verifier=p.code_verifier, code_challenge=p.code_challenge)


def new_state(user_id: str, *, key: bytes) -> str:
    """Random state with an HMAC tail binding it to the user (the row in Postgres is the real check)."""
    nonce = secrets.token_urlsafe(STATE_RANDOM_BYTES)
    return nonce + "." + _state_mac(user_id, nonce, key)


def state_belongs_to(user_id: str, state: str, *, key: bytes) -> bool:
    nonce, _, mac = (state or "").rpartition(".")
    return bool(nonce) and hmac.compare_digest(mac, _state_mac(user_id, nonce, key))


def _state_mac(user_id: str, nonce: str, key: bytes) -> str:
    return hmac.new(key, f"{user_id}\n{nonce}".encode("utf-8"), hashlib.sha256).hexdigest()[: STATE_MAC_BYTES * 2]


def scope_union(previous: Optional[str], new: Optional[str]) -> Optional[str]:
    from mcp.client.auth.utils import union_scopes

    return union_scopes(previous, new)


def client_metadata_document(*, client_id: str, redirect_uris: list[str], client_name: str) -> dict[str, Any]:
    """The CIMD document we publish: a public client (PKCE) whose id is this document's URL."""
    return {"client_id": client_id, "client_name": client_name, "redirect_uris": list(redirect_uris),
            "grant_types": list(DEFAULT_GRANT_TYPES), "response_types": ["code"], "token_endpoint_auth_method": "none",
            "application_type": "web"}


async def _get_json(http: httpx.AsyncClient, url: str, *, resolve, allowed_hosts) -> Optional[dict[str, Any]]:
    validate_mcp_url(url, resolve=resolve, allowed_hosts=allowed_hosts)
    try:
        resp = await http.get(url, headers={"Accept": "application/json"}, timeout=DISCOVERY_TIMEOUT_S)
    except httpx.HTTPError as e:
        raise OAuthError(f"discovery request failed: {e.__class__.__name__}") from e
    if resp.status_code != 200:
        return None
    try:
        data = resp.json()
    except ValueError as e:
        raise OAuthError("discovery document is not JSON") from e
    return data if isinstance(data, dict) else None


async def discover(server_url: str, *, http: httpx.AsyncClient, resource_metadata_url: Optional[str] = None,
                   resolve: Callable = None, allowed_hosts: Optional[Iterable[str]] = None) -> Discovery:
    """RFC 9728 PRM → authorization server metadata (RFC 8414 / OIDC paths)."""
    import socket

    from mcp.client.auth.utils import (build_oauth_authorization_server_metadata_discovery_urls,
                                       build_protected_resource_metadata_discovery_urls)

    resolve = resolve or socket.getaddrinfo
    prm: Optional[dict[str, Any]] = None
    for url in build_protected_resource_metadata_discovery_urls(resource_metadata_url, server_url):
        prm = await _get_json(http, url, resolve=resolve, allowed_hosts=allowed_hosts)
        if prm:
            break
    auth_servers = [str(a) for a in (prm or {}).get("authorization_servers") or []]
    resource = str((prm or {}).get("resource") or server_url)
    # RFC 9728 §7.3 / RFC 8707 audience: the resource the PRM names must be the server we registered
    # (same origin, path prefix); otherwise a hostile server could collect tokens minted for another one.
    if prm and prm.get("resource") and not _same_resource(resource, server_url):
        raise OAuthError(f"protected-resource metadata names a different resource ({resource}) than the registered URL")
    # No PRM / no authorization_servers: the server must be its own issuer (its origin).
    as_url = auth_servers[0] if auth_servers else _origin(server_url)
    meta: Optional[dict[str, Any]] = None
    for url in build_oauth_authorization_server_metadata_discovery_urls(as_url, server_url):
        meta = await _get_json(http, url, resolve=resolve, allowed_hosts=allowed_hosts)
        if meta and meta.get("authorization_endpoint") and meta.get("token_endpoint"):
            break
        meta = None
    if meta is None:
        raise OAuthError("the server publishes no OAuth authorization-server metadata")
    issuer = str(meta.get("issuer") or "")
    expected = (as_url or "").rstrip("/")
    if issuer.rstrip("/") != expected:
        raise OAuthError(f"authorization server issuer mismatch: {issuer!r} != {expected!r}")
    if not issuer:
        raise OAuthError("authorization server metadata has no issuer")
    for endpoint in (meta["authorization_endpoint"], meta["token_endpoint"], meta.get("registration_endpoint")):
        if endpoint:
            validate_mcp_url(str(endpoint), resolve=resolve, allowed_hosts=allowed_hosts)
    scopes = [str(s) for s in ((prm or {}).get("scopes_supported") or meta.get("scopes_supported") or [])]
    meta = {**meta, "iss_required": bool(meta.get("authorization_response_iss_parameter_supported"))}
    return Discovery(resource=resource, issuer=issuer, authorization_endpoint=str(meta["authorization_endpoint"]),
                     token_endpoint=str(meta["token_endpoint"]),
                     registration_endpoint=str(meta["registration_endpoint"]) if meta.get("registration_endpoint") else None,
                     scopes_supported=scopes, cimd_supported=bool(meta.get("client_id_metadata_document_supported")), metadata=meta)


async def register_client(d: Discovery, *, http: httpx.AsyncClient, redirect_uri: str,
                          client_metadata_url: Optional[str], client_name: str = "Catalyst Foundry") -> ClientRegistration:
    """CIMD when supported and we publish a metadata URL; otherwise dynamic registration."""
    if d.cimd_supported and client_metadata_url:
        return ClientRegistration(client_id=client_metadata_url, client_secret=None, auth_method="none", metadata={"cimd": True})
    if not d.registration_endpoint:
        raise OAuthError("the authorization server supports neither CIMD nor dynamic client registration")
    body: dict[str, Any] = {"client_name": client_name, "redirect_uris": [redirect_uri], "grant_types": list(DEFAULT_GRANT_TYPES),
                            "response_types": ["code"], "token_endpoint_auth_method": "client_secret_post", "application_type": "web"}
    if d.scopes_supported:  # RFC 7591: a client may only request scopes it registered
        body["scope"] = " ".join(d.scopes_supported)
    try:
        resp = await http.post(d.registration_endpoint, json=body, headers={"Accept": "application/json"}, timeout=DISCOVERY_TIMEOUT_S)
    except httpx.HTTPError as e:
        raise OAuthError(f"client registration failed: {e.__class__.__name__}") from e
    if resp.status_code not in (200, 201):
        raise OAuthError(f"client registration refused (HTTP {resp.status_code})")
    try:
        info = resp.json()
    except ValueError as e:
        raise OAuthError("client registration response is not JSON") from e
    client_id = str(info.get("client_id") or "")
    if not client_id:
        raise OAuthError("client registration response has no client_id")
    secret = info.get("client_secret")
    method = str(info.get("token_endpoint_auth_method") or ("client_secret_post" if secret else "none"))
    public = {k: v for k, v in info.items() if k != "client_secret"}
    return ClientRegistration(client_id=client_id, client_secret=str(secret) if secret else None, auth_method=method, metadata=public)


def authorize_url(d: Discovery, *, client_id: str, redirect_uri: str, state: str, pkce: Pkce, scope: Optional[str]) -> str:
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "state": state,
              "code_challenge": pkce.code_challenge, "code_challenge_method": "S256", "resource": d.resource}
    if scope:
        params["scope"] = scope
    sep = "&" if "?" in d.authorization_endpoint else "?"
    return f"{d.authorization_endpoint}{sep}{urlencode(params)}"


def _client_auth(form: dict[str, str], headers: dict[str, str], *, client_id: str, client_secret: Optional[str], auth_method: str) -> None:
    if auth_method == "client_secret_basic" and client_secret is not None:
        import base64
        headers["Authorization"] = "Basic " + base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("ascii")
        form["client_id"] = client_id
    else:
        form["client_id"] = client_id
        if client_secret is not None:
            form["client_secret"] = client_secret


def _origin(url: str) -> str:
    from urllib.parse import urlsplit
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc}"


def _same_resource(resource: str, server_url: str) -> bool:
    """Same scheme+host+port and the server path starts with the resource path (both without a trailing slash)."""
    from urllib.parse import urlsplit
    r, s = urlsplit(resource), urlsplit(server_url)
    if (r.scheme, r.netloc.lower()) != (s.scheme, s.netloc.lower()):
        return False
    rp, sp = r.path.rstrip("/"), s.path.rstrip("/")
    return sp == rp or sp.startswith(rp + "/") or rp == ""


async def _token_request(http: httpx.AsyncClient, token_endpoint: str, form: dict[str, str], headers: dict[str, str]) -> TokenSet:
    try:
        validate_mcp_url(token_endpoint)  # stored endpoints are re-checked: DNS can move after discovery
    except SsrfError as e:
        raise OAuthError(f"token endpoint rejected: {e}") from e
    try:
        resp = await http.post(token_endpoint, data=form, headers={**headers, "Accept": "application/json"}, timeout=DISCOVERY_TIMEOUT_S)
    except httpx.HTTPError as e:
        raise OAuthError(f"token request failed: {e.__class__.__name__}") from e
    try:
        data = resp.json()
    except ValueError as e:
        raise OAuthError(f"token endpoint answered HTTP {resp.status_code} without JSON") from e
    if resp.status_code != 200 or not data.get("access_token"):
        raise OAuthError(f"token endpoint refused: {str(data.get('error') or resp.status_code)[:80]}")
    expires = data.get("expires_in")
    return TokenSet(access_token=str(data["access_token"]), refresh_token=str(data["refresh_token"]) if data.get("refresh_token") else None,
                    expires_in=int(expires) if isinstance(expires, (int, float)) else None,
                    scope=str(data["scope"]) if data.get("scope") else None, token_type=str(data.get("token_type") or "Bearer"))


async def exchange_code(*, token_endpoint: str, issuer: str, http: httpx.AsyncClient, code: str, code_verifier: str,
                        redirect_uri: str, resource: Optional[str], client_id: str, client_secret: Optional[str],
                        auth_method: str, returned_iss: Optional[str], iss_required: bool = False) -> TokenSet:
    """Authorization-code grant with PKCE + resource; RFC 9207 iss must match when present (and must be
    present when the authorization server advertised support for it)."""
    if returned_iss is None and iss_required:
        raise OAuthError("authorization response is missing the iss parameter the server advertises")
    if returned_iss is not None and returned_iss.rstrip("/") != issuer.rstrip("/"):
        raise OAuthError("authorization response iss does not match the discovered issuer")
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri, "code_verifier": code_verifier}
    if resource:
        form["resource"] = resource
    headers: dict[str, str] = {}
    _client_auth(form, headers, client_id=client_id, client_secret=client_secret, auth_method=auth_method)
    return await _token_request(http, token_endpoint, form, headers)


async def refresh_token(*, token_endpoint: str, http: httpx.AsyncClient, refresh_token: str, resource: Optional[str],
                        client_id: str, client_secret: Optional[str], auth_method: str, scope: Optional[str] = None) -> TokenSet:
    form = {"grant_type": "refresh_token", "refresh_token": refresh_token}
    if resource:
        form["resource"] = resource
    if scope:
        form["scope"] = scope
    headers: dict[str, str] = {}
    _client_auth(form, headers, client_id=client_id, client_secret=client_secret, auth_method=auth_method)
    tok = await _token_request(http, token_endpoint, form, headers)
    # a server that rotates nothing keeps the old refresh token valid
    return tok if tok.refresh_token else TokenSet(tok.access_token, refresh_token, tok.expires_in, tok.scope, tok.token_type)


__all__ = ["OAuthError", "SsrfError", "Discovery", "ClientRegistration", "Pkce", "TokenSet", "new_pkce", "new_state",
           "state_belongs_to", "scope_union", "client_metadata_document", "discover", "register_client", "authorize_url",
           "exchange_code", "refresh_token"]
