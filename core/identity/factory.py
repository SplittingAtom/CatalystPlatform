"""Config-selected identity provider factory (CAT-196).

``IDENTITY_PROVIDER`` (``AuthConfig.identity_provider``, default ``supabase``)
picks the implementation. Unknown names raise ``UnknownIdentityProviderError``
instead of silently falling back, so a typo can't route auth somewhere
unexpected. One provider instance is cached per process.
"""

from __future__ import annotations

import threading
from types import MappingProxyType
from typing import Callable, Mapping, Optional

from config.settings import get_auth_config
from core.identity.provider import IdentityProvider
from core.identity.types import UnknownIdentityProviderError

DEFAULT_IDENTITY_PROVIDER = "supabase"


def _build_supabase() -> IdentityProvider:
    from core.identity.supabase_provider import SupabaseIdentityProvider

    return SupabaseIdentityProvider()


_REGISTRY: Mapping[str, Callable[[], IdentityProvider]] = MappingProxyType(
    {"supabase": _build_supabase}
)

_lock = threading.Lock()
_provider: Optional[IdentityProvider] = None


def available_identity_providers() -> tuple[str, ...]:
    return tuple(sorted(_REGISTRY))


def _configured_name() -> str:
    name = getattr(get_auth_config(), "identity_provider", DEFAULT_IDENTITY_PROVIDER)
    if not isinstance(name, str) or not name.strip():
        return DEFAULT_IDENTITY_PROVIDER
    return name.strip().lower()


def create_identity_provider(name: str) -> IdentityProvider:
    """Build a new provider instance by registry name."""
    builder = _REGISTRY.get(name)
    if builder is None:
        raise UnknownIdentityProviderError(
            f"Unknown identity provider {name!r} (IDENTITY_PROVIDER). "
            f"Available: {', '.join(available_identity_providers())}"
        )
    return builder()


def get_identity_provider() -> IdentityProvider:
    """Return the process-wide provider, building it from config on first use."""
    global _provider
    current = _provider
    if current is not None:
        return current
    with _lock:
        if _provider is None:
            _provider = create_identity_provider(_configured_name())
        return _provider


def set_identity_provider(provider: IdentityProvider) -> None:
    """Install a specific provider (tests, embedding). Use reset to undo."""
    if not isinstance(provider, IdentityProvider):
        raise TypeError("provider must be an IdentityProvider")
    global _provider
    with _lock:
        _provider = provider


def reset_identity_provider() -> None:
    """Drop the cached/overridden provider; the next call rebuilds from config."""
    global _provider
    with _lock:
        _provider = None
