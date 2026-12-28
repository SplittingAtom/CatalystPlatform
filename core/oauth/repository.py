"""All OAuth SQL. Every name is schema-qualified: supabase-db's search_path is
``auth, public`` and GoTrue owns tables with similar names.

``OAuthRepository`` combines three focused query mixins:

* ``repository_clients``: clients and resources
* ``repository_grants``:  grants (consent) and authorization codes
* ``repository_tokens``:  access and refresh tokens
"""

from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional

from core.oauth.repository_base import utcnow
from core.oauth.repository_clients import ClientQueries
from core.oauth.repository_grants import GrantQueries
from core.oauth.repository_tokens import TokenQueries


class OAuthRepository(TokenQueries, GrantQueries, ClientQueries):
    """The one object the authorization server talks to."""

    def __init__(self, connection_string: str, *, clock: Optional[Callable[[], datetime]] = None,
                 **kwargs) -> None:
        super().__init__(connection_string, **kwargs)
        self._clock = clock or utcnow
