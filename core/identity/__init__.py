"""Identity provider seam (CAT-196): auth code depends on this package only.

``get_identity_provider()`` returns the configured ``IdentityProvider``
(``IDENTITY_PROVIDER``, default ``supabase``). Provider implementations live in
submodules and are never imported by the auth middleware or routes directly.
"""

from core.identity.compat import validate_token_with
from core.identity.factory import (
    DEFAULT_IDENTITY_PROVIDER,
    available_identity_providers,
    create_identity_provider,
    get_identity_provider,
    reset_identity_provider,
    set_identity_provider,
)
from core.identity.provider import IdentityProvider
from core.identity.types import (
    ExternalIdentity,
    IdentityProviderError,
    IdentityProviderUnavailableError,
    OperationResult,
    ProviderHealth,
    SessionResult,
    TokenStatus,
    TokenValidation,
    UnknownIdentityProviderError,
)
from core.identity.webhooks import (
    WEBHOOK_SIGNATURE_HEADER,
    compute_hmac_signature,
    verify_hmac_signature,
)

__all__ = [
    "DEFAULT_IDENTITY_PROVIDER",
    "ExternalIdentity",
    "IdentityProvider",
    "IdentityProviderError",
    "IdentityProviderUnavailableError",
    "OperationResult",
    "ProviderHealth",
    "SessionResult",
    "TokenStatus",
    "TokenValidation",
    "UnknownIdentityProviderError",
    "WEBHOOK_SIGNATURE_HEADER",
    "available_identity_providers",
    "compute_hmac_signature",
    "create_identity_provider",
    "get_identity_provider",
    "reset_identity_provider",
    "set_identity_provider",
    "validate_token_with",
    "verify_hmac_signature",
]
