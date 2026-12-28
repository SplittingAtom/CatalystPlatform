"""Who an MCP sign-in token speaks for (CAT-357, CAT-358).

One place builds the principal for both kinds of token, so introspection and
the request middleware cannot disagree:

* a **sign-in access token** (``cmcp_at_``) is only ever introspected, by the
  MCP server it was issued for;
* an **internal token** (``cmcp_it_``) is what that server calls Catalyst with
  after exchanging the sign-in token. The API, compute and Flight accept it.

Both carry the person's rights narrowed by scope, never super admin and never
user management. Token liveness is read on every call and never cached, so a
revocation is seen at once. Blocking: call from a worker thread.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from core.oauth import tokens
from core.oauth.models import TokenInfo
from core.oauth.principal import may_write, narrow_to_scope
from models.auth import CurrentUser


@dataclass(frozen=True)
class SignInPrincipal:
    user: CurrentUser
    token: TokenInfo

    @property
    def read_only(self) -> bool:
        return not may_write(self.token.scope)


def _oauth_repository():
    from config.settings import get_app_db_uri
    from core.oauth.repository import OAuthRepository

    uri = get_app_db_uri()
    return OAuthRepository(uri) if uri else None


def _restricted_user(user_id: str) -> Optional[CurrentUser]:
    """The person as a personal key would see them: never super admin, never
    user management. None when they do not exist or are deactivated."""
    from config.settings import get_app_db_uri
    from core.user_api_keys_repository import UserApiKeysRepository

    return UserApiKeysRepository(get_app_db_uri()).restricted_user_context(user_id)


def _sign_in_enabled() -> bool:
    from core.oauth.settings import get_settings

    return get_settings().enabled


def resolve(token: str, kind: str) -> Optional[SignInPrincipal]:
    """The live token and the narrowed principal, else None: unknown, expired,
    revoked, ended connection, blocked application, deactivated person,
    disabled MCP server, or sign-in switched off."""
    if kind not in (tokens.ACCESS, tokens.INTERNAL) or not _sign_in_enabled():
        return None
    repository = _oauth_repository()
    if repository is None:
        return None
    info = repository.resolve_token(token, kind)
    if info is None:
        return None
    registered = repository.get_resource(info.resource)
    if registered is None or not registered.enabled:
        return None
    person = _restricted_user(info.user_id)
    if person is None:
        return None
    return SignInPrincipal(user=narrow_to_scope(person, info.scope), token=info)


def resolve_internal(token: str) -> Optional[SignInPrincipal]:
    return resolve(token, tokens.INTERNAL)
