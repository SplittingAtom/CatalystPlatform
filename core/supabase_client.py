"""Deprecated compatibility shim (CAT-196).

The GoTrue client moved to ``core.identity.supabase_provider``. This module
re-exports it so callers outside the auth surface keep working (users,
terminal, compute WS, flight auth, iceberg OAuth). New code should depend on
``core.identity.get_identity_provider()`` instead.
"""

from core.identity.supabase_provider import (  # noqa: F401
    SupabaseClient,
    extract_user_id_from_token,
    get_supabase_client,
)

__all__ = ["SupabaseClient", "extract_user_id_from_token", "get_supabase_client"]
