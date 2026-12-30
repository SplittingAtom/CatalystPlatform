import re
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, Request


@dataclass(frozen=True)
class CatalystUser:
    sub: str
    email: str
    forgejo_username: str


# Forgejo rejects these as usernames; shadow users get a suffix instead.
RESERVED_FORGE_NAMES = {
    "admin", "api", "assets", "attachments", "avatar", "avatars", "captcha",
    "devtest", "explore", "ghost", "issues", "login", "manifest.json",
    "metrics", "milestones", "new", "notifications", "org", "pulls", "repo",
    "repo-avatars", "robots.txt", "search", "ssh_info", "swagger.v1.json",
    "user", "v2",
}


def forgejo_username_for(email: str) -> str:
    """Derive the shadow Forgejo username for a Catalyst user.

    Interim rule (email localpart, normalized, reserved names suffixed)
    until the identity-sync mapping table lands in Catalyst.
    """
    localpart = email.split("@", 1)[0].lower()
    normalized = re.sub(r"[^a-z0-9-]", "-", localpart).strip("-")
    if not normalized:
        raise HTTPException(status_code=403, detail="cannot derive forge username")
    if normalized in RESERVED_FORGE_NAMES:
        normalized = f"{normalized}-cat"
    return normalized


def decode_token(token: str, secret: str) -> dict:
    try:
        return jwt.decode(token, secret, algorithms=["HS256"], audience="authenticated")
    except jwt.MissingRequiredClaimError as exc:
        # Only a token with NO aud falls back to signature + expiry (CAT-202);
        # a present-but-wrong aud is rejected (InvalidAudienceError propagates).
        if getattr(exc, "claim", None) != "aud":
            raise
        # A present-but-empty aud ("", [], null) is not absent (L1).
        if "aud" in jwt.decode(token, options={"verify_signature": False}):
            raise jwt.InvalidAudienceError("Invalid audience") from exc
        return jwt.decode(token, secret, algorithms=["HS256"], options={"verify_aud": False})


def require_user(request: Request) -> CatalystUser:
    """FastAPI dependency: validate the Catalyst (GoTrue) JWT."""
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    secret = request.app.state.settings.supabase_jwt_secret
    try:
        payload = decode_token(header.removeprefix("Bearer "), secret)
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="invalid or expired token")
    sub = payload.get("sub")
    email = payload.get("email", "")
    if not sub or not email:
        raise HTTPException(status_code=401, detail="token missing required claims")
    return CatalystUser(sub=sub, email=email, forgejo_username=forgejo_username_for(email))


async def require_git_user(request: Request,
                           user: CatalystUser = Depends(require_user)) -> CatalystUser:
    """The caller, for routes that act as their git account (Sudo). Refused
    when the account under the derived name is somebody else's (CAT-421)."""
    await request.app.state.sync.own_account(user.email)
    return user
