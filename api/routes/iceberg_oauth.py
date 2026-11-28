"""OAuth2 client_credentials shim for the Iceberg REST Catalog.

Engines configured with `credential=` bootstrap here: client credentials
map to existing service-account API keys (sk_live_), and a short-lived
internal bearer token is minted (decision Q4: 1h HS256, validated by
verify_iceberg_auth — no Supabase session involved).

The Iceberg spec has deprecated this endpoint in favor of external IdPs;
it exists because engines still call it. Errors use the OAuth2 error shape
({"error", "error_description"}), not the catalog error envelope.
"""

import logging
import time
from typing import Optional

import jwt
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["Iceberg REST Catalog"])

TOKEN_TTL_SECONDS = 3600  # decision Q4: 1 hour
TOKEN_ISSUER = "catalyst-iceberg-oauth"


def _jwt_secret() -> Optional[str]:
    """The HS256 signing secret (same one verify_iceberg_auth validates with)."""
    from core.supabase_client import get_supabase_client

    try:
        return get_supabase_client().jwt_secret or None
    except Exception as e:
        logger.error(f"JWT secret unavailable for OAuth shim: {e}")
        return None


def _oauth_error(status_code: int, error: str, description: str) -> JSONResponse:
    """OAuth2 token-endpoint error (RFC 6749 / Iceberg OAuthTokenError shape)."""
    return JSONResponse(
        status_code=status_code,
        content={"error": error, "error_description": description},
    )


def validate_client_credentials(
    client_id: Optional[str], client_secret: str
) -> Optional[str]:
    """Map client credentials to a service-account API key.

    The client_secret must be a valid sk_live_ service-account key;
    client_id is informational. Returns the subject for the minted token,
    or None when invalid.
    """
    if not client_secret.startswith("sk_live_"):
        return None

    from config.settings import get_app_db_uri
    from core.auth_repository import AuthRepository

    conn_string = get_app_db_uri()
    if not conn_string:
        logger.warning("OAuth shim: app DB unavailable for credential validation")
        return None

    try:
        user = AuthRepository(conn_string).validate_api_key(client_secret)
    except Exception as e:
        logger.error(f"OAuth shim: API key validation error: {e}")
        return None

    if user is None:
        return None
    return str(user.id)


def mint_token(subject: str, secret: str, key_prefix: Optional[str] = None) -> str:
    """Mint the internal short-lived bearer accepted by verify_iceberg_auth.

    ``key_prefix`` (the minting service-account key's prefix) is embedded as
    ``kp`` so the token stops resolving once that key is rotated (L4).
    """
    now = int(time.time())
    payload = {
        "sub": subject,
        "aud": "authenticated",
        "iss": TOKEN_ISSUER,
        "iat": now,
        "exp": now + TOKEN_TTL_SECONDS,
        "token_use": "iceberg_rest",
    }
    if key_prefix:
        payload["kp"] = key_prefix
    return jwt.encode(payload, secret, algorithm="HS256")


@router.post("/oauth/tokens", deprecated=True)
async def issue_oauth_token(request: Request):
    """OAuth2 token endpoint (grant_type=client_credentials only).

    Deprecated by the Iceberg REST spec in favor of external IdPs, but
    still required for engines that bootstrap with `credential=`.
    """
    try:
        form = await request.form()
    except Exception:
        return _oauth_error(
            400, "invalid_request", "Body must be form-encoded per OAuth2"
        )

    grant_type = form.get("grant_type")
    if grant_type != "client_credentials":
        return _oauth_error(
            400,
            "unsupported_grant_type",
            "Only grant_type=client_credentials is supported",
        )

    client_id = form.get("client_id")
    client_secret = form.get("client_secret")
    if not client_secret:
        return _oauth_error(400, "invalid_request", "client_secret is required")

    subject = validate_client_credentials(client_id, client_secret)
    if subject is None:
        return _oauth_error(
            401,
            "invalid_client",
            "Invalid client credentials — expected a service-account "
            "API key (sk_live_) as the client secret",
        )

    secret = _jwt_secret()
    if not secret:
        return _oauth_error(
            500, "server_error", "Token signing is not configured"
        )

    from core.api_keys import extract_key_prefix

    token = mint_token(subject, secret, key_prefix=extract_key_prefix(client_secret))
    logger.info(f"OAuth shim issued 1h token for service account {subject}")
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": TOKEN_TTL_SECONDS,
    }
