"""Model Serving surface — thin proxy to the serving control plane
(services/serving).

No business logic and no authorization decisions here (models-proxy
precedent): the serving service owns all authz, so MCP/CLI consumers inherit
identical enforcement. The user's Catalyst JWT is forwarded verbatim.

The catch-all forwards any method under /serving/* and STREAMS the request
body upstream — model artifact uploads run to 1 GB and must never be
buffered in the BFF.
"""

import os

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from ..http_client import get_client
from ..origin import forwardable, origin_headers

router = APIRouter(prefix="/serving")

SERVING_SERVICE_URL = os.getenv("SERVING_SERVICE_URL", "http://serving:8000").rstrip("/")

# Hop-by-hop / origin-specific headers that must not be forwarded either way.
_SKIP_REQUEST_HEADERS = {"host", "content-length", "connection", "accept-encoding"}
_SKIP_RESPONSE_HEADERS = {"content-length", "content-encoding", "transfer-encoding",
                          "connection"}


@router.api_route("/{path:path}",
                  methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def proxy(request: Request, path: str) -> Response:
    if path.startswith("internal"):
        # The internal surface is service-to-service only, never browser-reachable.
        raise HTTPException(status_code=404, detail="not found")

    url = f"{SERVING_SERVICE_URL}/{path}"
    if request.url.query:
        url = f"{url}?{request.url.query}"
    headers = {
        k: forwardable(v) for k, v in request.headers.items()
        if k.lower() not in _SKIP_REQUEST_HEADERS
    }

    for name, value in origin_headers(request).items():
        headers.setdefault(name.lower(), value)

    try:
        upstream = await get_client().request(
            request.method, url, headers=headers,
            content=request.stream(),
            timeout=httpx.Timeout(300.0, connect=10.0),
        )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="serving service unavailable")

    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers={k: v for k, v in upstream.headers.items()
                 if k.lower() not in _SKIP_RESPONSE_HEADERS},
        media_type=upstream.headers.get("content-type"),
    )
