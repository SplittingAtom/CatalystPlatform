"""Errors the authorization server reports.

``OAuthError`` is an RFC 6749 error for the client (token, revocation and
registration endpoints: a JSON body; authorization endpoint: a redirect back to
the client). ``AuthorizeRefused`` is an authorization request that must NOT be
redirected, because the client or its redirect address could not be trusted:
the person is shown the reason instead (RFC 6749 section 4.1.2.1).

Descriptions are fixed strings. They never echo a token, a code or a secret.
"""

from __future__ import annotations


class OAuthError(Exception):
    def __init__(self, error: str, description: str, status: int = 400) -> None:
        super().__init__(error)
        self.error = error
        self.description = description
        self.status = status


class AuthorizeRefused(Exception):
    """code: disabled | invalid_client | client_blocked | invalid_redirect_uri |
    client_metadata_unavailable | invalid_request | unavailable"""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.status = status


def invalid_request(description: str) -> OAuthError:
    return OAuthError("invalid_request", description)


def invalid_grant(description: str = "The grant is invalid, expired or revoked.") -> OAuthError:
    return OAuthError("invalid_grant", description)


def invalid_client(description: str = "Unknown client.") -> OAuthError:
    return OAuthError("invalid_client", description, 401)


def invalid_target(description: str = "The resource is unknown or does not match.") -> OAuthError:
    return OAuthError("invalid_target", description)  # RFC 8707


def invalid_scope(description: str = "The scope is unknown or exceeds what was granted.") -> OAuthError:
    return OAuthError("invalid_scope", description)
