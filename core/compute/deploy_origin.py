"""Where a deploy came from (CAT-400, spec MGT-2): the client, and the agent
and conversation when the caller gives them.

``client``, ``agent`` and ``conversation`` are what the caller SAID, in three
request headers. Anyone who may deploy can write anything there, so they are
stored bounded, shown as reported, and never used for a decision.
``connection`` is what the platform knows from the credential itself. The
person is not here: it is the authenticated user, recorded with the deploy.
"""

from __future__ import annotations

import unicodedata
from typing import Any, Optional

CLIENT_HEADER = "X-Foundry-Client"
AGENT_HEADER = "X-Foundry-Agent"
CONVERSATION_HEADER = "X-Foundry-Conversation"

FIELDS = ("client", "agent", "conversation", "connection")
MAX_CHARS = {"client": 100, "agent": 200, "conversation": 200, "connection": 300}


def _clean(value: Any, limit: int) -> Optional[str]:
    """One line of printable text of at most ``limit`` characters, or None."""
    text = str(value or "")
    try:  # header values arrive decoded as latin-1
        text = text.encode("latin-1").decode("utf-8")
    except UnicodeError:
        pass
    text = "".join(" " if c.isspace() else c for c in text
                   if c.isspace() or unicodedata.category(c)[0] != "C")
    return " ".join(text.split())[:limit].strip() or None


def bounded(origin: Optional[dict[str, Any]]) -> dict[str, Optional[str]]:
    """Exactly the four fields, each cleaned and cut to its limit."""
    return {f: _clean((origin or {}).get(f), MAX_CHARS[f]) for f in FIELDS}


def _connection(request: Any) -> str:
    """How the caller signed in, from what the auth middleware established."""
    via = getattr(request.state, "authenticated_via", None)
    if via == "mcp_internal":
        return f"mcp:{getattr(request.state, 'oauth_client_id', '') or ''}"
    return via or "session"


def origin_of(request: Any) -> dict[str, Optional[str]]:
    """The origin of a deploy request; all None without a request. A client that
    does not name itself is known by the product in its User-Agent, which is
    a claim of the same kind."""
    if request is None:
        return bounded(None)
    headers = request.headers
    agent_product = (headers.get("User-Agent") or "").split(" ", 1)[0]
    return bounded({
        "client": headers.get(CLIENT_HEADER) or agent_product,
        "agent": headers.get(AGENT_HEADER),
        "conversation": headers.get(CONVERSATION_HEADER),
        "connection": _connection(request),
    })
