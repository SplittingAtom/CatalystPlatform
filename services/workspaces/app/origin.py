"""Tell compute and serving that a deploy came from the portal (CAT-400).

Paired with core/compute/deploy_origin.py: three headers in which a caller says
which client, agent and conversation a deploy is for. A caller of this backend
that says so itself keeps its words; otherwise it is the portal.
"""

from starlette.requests import Request

CLIENT_HEADER = "X-Foundry-Client"
_HEADERS = (CLIENT_HEADER, "X-Foundry-Agent", "X-Foundry-Conversation")
PORTAL = "Foundry portal"


def origin_headers(request: Request) -> dict[str, str]:
    said = {h: request.headers[h] for h in _HEADERS if request.headers.get(h)}
    return {CLIENT_HEADER: PORTAL, **said}
