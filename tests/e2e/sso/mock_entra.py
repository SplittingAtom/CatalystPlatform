"""Mock Microsoft Entra ID OIDC provider for Catalyst SSO end-to-end tests (CAT-303).

Ported in spirit from Kobe's e2e/sso/mock-entra.mjs. Test-only: never point a live
deployment's SSO_ENTRA_AUTHORITY at it.

    MOCK_TENANT=<guid> MOCK_CLIENT_ID=<id> MOCK_CLIENT_SECRET=<s> python tests/e2e/sso/mock_entra.py [port]

Authority = http://127.0.0.1:<port>; issuer = <authority>/<tenant>/v2.0.

Endpoints (Entra-shaped):
  GET  /<tid>/v2.0/.well-known/openid-configuration
  GET  /<tid>/discovery/v2.0/keys
  GET  /<tid>/oauth2/v2.0/authorize   auto-approves the current persona
  POST /<tid>/oauth2/v2.0/token       authorization_code + PKCE S256 + client_secret_post
Control:
  POST /mock/persona  JSON {claims..., "mode": "<bad-token mode>"}  sets the next sign-in
  GET  /mock/last     the last authorize request's params (for assertions)

Bad-token modes: wrong_aud, wrong_iss, wrong_tid, expired, wrong_nonce, alg_none, hs256,
bad_signature, auth_time_old, overage, missing_oid.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

TENANT = os.environ.get("MOCK_TENANT", "11111111-2222-3333-4444-555555555555").lower()
CLIENT_ID = os.environ.get("MOCK_CLIENT_ID", "catalyst-e2e-client")
CLIENT_SECRET = os.environ.get("MOCK_CLIENT_SECRET", "catalyst-e2e-secret")
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("MOCK_PORT", "9900"))
AUTHORITY = os.environ.get("MOCK_AUTHORITY", f"http://127.0.0.1:{PORT}")
ISSUER = f"{AUTHORITY}/{TENANT}/v2.0"
KID = "mock-key-1"

_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)

DEFAULT_PERSONA: dict[str, Any] = {
    "oid": "aaaaaaaa-0000-0000-0000-000000000001",
    "name": "Ada Analyst",
    "upn": "ada@ssoe2e.example.com",
    "preferred_username": "ada@ssoe2e.example.com",
    "email": "ada@ssoe2e.example.com",
    "xms_edov": True,
    "roles": ["Catalyst.Viewer"],
}

_state: dict[str, Any] = {"persona": dict(DEFAULT_PERSONA), "mode": None, "codes": {}, "last": None}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _jwks() -> dict[str, Any]:
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(_KEY.public_key()))
    jwk.update({"kid": KID, "use": "sig", "alg": "RS256"})
    return {"keys": [jwk]}


def _discovery() -> dict[str, Any]:
    base = f"{AUTHORITY}/{TENANT}"
    return {
        "issuer": ISSUER,
        "authorization_endpoint": f"{base}/oauth2/v2.0/authorize",
        "token_endpoint": f"{base}/oauth2/v2.0/token",
        "jwks_uri": f"{base}/discovery/v2.0/keys",
        "response_types_supported": ["code", "id_token", "code id_token"],
        "subject_types_supported": ["pairwise"],
        "id_token_signing_alg_values_supported": ["RS256"],
        "scopes_supported": ["openid", "profile", "email", "offline_access"],
        "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic"],
    }


def _id_token(nonce: str, persona: dict[str, Any], mode: str | None) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": ISSUER, "aud": CLIENT_ID, "tid": TENANT, "nonce": nonce,
        "iat": now, "nbf": now, "exp": now + 3600, "auth_time": now, "ver": "2.0",
        "sub": "pairwise-" + persona.get("oid", "none"),
        **{k: v for k, v in persona.items() if v is not None},
    }
    if mode == "wrong_aud":
        claims["aud"] = "someone-else"
    elif mode == "wrong_iss":
        claims["iss"] = f"{AUTHORITY}/{uuid.uuid4()}/v2.0"
    elif mode == "wrong_tid":
        claims["tid"] = str(uuid.uuid4())
    elif mode == "expired":
        claims.update(iat=now - 7200, nbf=now - 7200, exp=now - 3600)
    elif mode == "wrong_nonce":
        claims["nonce"] = "not-the-nonce"
    elif mode == "auth_time_old":
        claims["auth_time"] = now - 3600
    elif mode == "overage":
        claims.pop("groups", None)
        claims["_claim_names"] = {"groups": "src1"}
        claims["hasgroups"] = True
    elif mode == "missing_oid":
        claims.pop("oid", None)
    headers = {"kid": KID}
    if mode == "alg_none":
        header = _b64url(json.dumps({"alg": "none", "typ": "JWT", "kid": KID}).encode())
        return f"{header}.{_b64url(json.dumps(claims).encode())}."
    if mode == "hs256":
        return jwt.encode(claims, CLIENT_SECRET, algorithm="HS256", headers=headers)
    key = _OTHER_KEY if mode == "bad_signature" else _KEY
    return jwt.encode(claims, key, algorithm="RS256", headers=headers)


class Handler(BaseHTTPRequestHandler):
    server_version = "MockEntra/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # quiet, but keep request lines
        sys.stderr.write("mock-entra: " + (fmt % args) + "\n")

    def _json(self, status: int, body: Any) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def do_GET(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        path, qs = url.path, {k: v[0] for k, v in parse_qs(url.query).items()}
        if path == f"/{TENANT}/v2.0/.well-known/openid-configuration":
            return self._json(200, _discovery())
        if path == f"/{TENANT}/discovery/v2.0/keys":
            return self._json(200, _jwks())
        if path == "/mock/last":
            return self._json(200, _state["last"] or {})
        if path == f"/{TENANT}/oauth2/v2.0/authorize":
            return self._authorize(qs)
        return self._json(404, {"error": "not_found"})

    def _authorize(self, qs: dict[str, str]) -> None:
        _state["last"] = qs
        required = ("client_id", "redirect_uri", "state", "nonce", "code_challenge")
        if any(not qs.get(k) for k in required) or qs.get("code_challenge_method") != "S256":
            return self._json(400, {"error": "invalid_request", "missing": [k for k in required if not qs.get(k)]})
        if qs["client_id"] != CLIENT_ID:
            return self._json(400, {"error": "unauthorized_client"})
        code = secrets.token_urlsafe(24)
        _state["codes"][code] = {
            "nonce": qs["nonce"], "challenge": qs["code_challenge"], "redirect_uri": qs["redirect_uri"],
            "persona": dict(_state["persona"]), "mode": _state["mode"], "exp": time.time() + 120,
        }
        params = {"code": code, "state": qs["state"], "iss": ISSUER}
        self.send_response(302)
        self.send_header("Location", f"{qs['redirect_uri']}?{urlencode(params)}")
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/mock/persona":
            body = json.loads(self._body() or b"{}")
            mode = body.pop("mode", None)
            _state["persona"] = {**DEFAULT_PERSONA, **body}
            _state["mode"] = mode
            return self._json(200, {"persona": _state["persona"], "mode": mode})
        if path == f"/{TENANT}/oauth2/v2.0/token":
            return self._token({k: v[0] for k, v in parse_qs(self._body().decode()).items()})
        return self._json(404, {"error": "not_found"})

    def _token(self, form: dict[str, str]) -> None:
        if form.get("client_id") != CLIENT_ID or form.get("client_secret") != CLIENT_SECRET:
            return self._json(401, {"error": "invalid_client"})
        grant = _state["codes"].pop(form.get("code", ""), None)
        if form.get("grant_type") != "authorization_code" or grant is None or grant["exp"] < time.time():
            return self._json(400, {"error": "invalid_grant"})
        if form.get("redirect_uri") != grant["redirect_uri"]:
            return self._json(400, {"error": "invalid_grant", "error_description": "redirect_uri mismatch"})
        verifier = form.get("code_verifier", "")
        if _b64url(hashlib.sha256(verifier.encode()).digest()) != grant["challenge"]:
            return self._json(400, {"error": "invalid_grant", "error_description": "PKCE mismatch"})
        return self._json(200, {
            "token_type": "Bearer", "expires_in": 3600, "scope": "openid profile email",
            "access_token": "mock-access-token-not-a-jwt",
            "id_token": _id_token(grant["nonce"], grant["persona"], grant["mode"]),
        })


def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    sys.stderr.write(f"mock-entra: listening on {AUTHORITY} issuer={ISSUER} client_id={CLIENT_ID}\n")
    server.serve_forever()


if __name__ == "__main__":
    main()
