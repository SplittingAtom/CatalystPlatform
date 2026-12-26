"""Foundry session tokens — lets Foundry stay signed in without a datalake tab.

The datalake UI writes a 1-hour GoTrue access token into the shared-domain
`catalyst_token` cookie, but the refresh token never leaves the datalake
origin. Instead of sharing GoTrue's rotating refresh token (two independent
refreshers would trip GoTrue's reuse detection and revoke the whole family),
the BFF issues its own session credential: an httpOnly cookie holding a JWT
signed with a key DERIVED from the Supabase secret. From that session it can
mint fresh access tokens that validate everywhere the platform already
validates GoTrue JWTs (shared HS256 secret, local verification).

Key separation: session cookies are signed with HMAC(secret, context), not the
secret itself, and carry aud="foundry-session" — so a session cookie can never
be replayed as an access token, and an access token can never be replayed as a
session cookie.
"""

import hashlib
import hmac
import time
import uuid

import jwt

SESSION_AUDIENCE = "foundry-session"
ACCESS_AUDIENCE = "authenticated"
ISSUER = "foundry-bff"

# Claims carried from the original GoTrue token into the session and re-emitted
# on minted access tokens. user_metadata keeps display names working in the
# forward-auth headers; role keeps the GoTrue-conventional "authenticated".
_CARRIED_CLAIMS = ("sub", "email", "role", "user_metadata", "app_metadata")


def derive_session_key(supabase_jwt_secret: str) -> str:
    return hmac.new(
        supabase_jwt_secret.encode(), b"foundry-session-v1", hashlib.sha256
    ).hexdigest()


def carried_claims(payload: dict) -> dict:
    return {
        key: payload[key]
        for key in _CARRIED_CLAIMS
        if payload.get(key) is not None
    }


def gotrue_session_id(payload: dict) -> str | None:
    """GoTrue ``session_id`` of a GoTrue token, or the ``gsid`` a session carries."""
    value = payload.get("gsid") or payload.get("session_id")
    return str(value) if value else None


def create_session_token(
    payload: dict, session_key: str, ttl_seconds: int,
    max_lifetime_seconds: int, now: int | None = None,
) -> str:
    """Session JWT stored in the httpOnly cookie. `payload` is either a
    verified GoTrue token's claims (establish: fresh jti + auth_at) or a
    verified session's claims (renewal: jti + auth_at carried forward, so
    logout revokes the whole chain and the absolute lifetime cap holds).
    The sliding exp is capped at auth_at + max_lifetime — once past the cap
    a renewal is already expired at issue, ending the session."""
    now = int(time.time()) if now is None else now
    auth_at = int(payload.get("auth_at") or now)
    claims = {
        **carried_claims(payload),
        # The GoTrue session this BFF session extends (SSO cap / revocation
        # checks at refresh). Kept in the session cookie only, never re-emitted
        # on minted access tokens.
        **({"gsid": gsid} if (gsid := gotrue_session_id(payload)) else {}),
        "aud": SESSION_AUDIENCE,
        "iss": ISSUER,
        "jti": payload.get("jti") or uuid.uuid4().hex,
        "auth_at": auth_at,
        "iat": now,
        "exp": min(now + ttl_seconds, auth_at + max_lifetime_seconds),
    }
    return jwt.encode(claims, session_key, algorithm="HS256")


def verify_session_token(token: str, session_key: str) -> dict:
    """Raises jwt.PyJWTError on any invalid/expired/foreign token."""
    return jwt.decode(
        token, session_key, algorithms=["HS256"], audience=SESSION_AUDIENCE
    )


def mint_access_token(
    session_claims: dict, supabase_jwt_secret: str, ttl_seconds: int,
    now: int | None = None,
) -> tuple[str, int]:
    """Mint a platform access token from a verified session. Returns
    (token, expires_at_epoch). iss marks it auditable as BFF-minted."""
    now = int(time.time()) if now is None else now
    expires_at = now + ttl_seconds
    claims = {
        "role": "authenticated",
        **carried_claims(session_claims),
        "aud": ACCESS_AUDIENCE,
        "iss": ISSUER,
        "iat": now,
        "exp": expires_at,
    }
    return jwt.encode(claims, supabase_jwt_secret, algorithm="HS256"), expires_at
