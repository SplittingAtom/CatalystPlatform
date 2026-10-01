"""BFF ``/agents/*`` — thin proxy to the compute invocation path (fc2ee8af D3).

No business logic: the user's JWT is forwarded, JSON bodies and status codes
(with 4xx ``detail``) are relayed verbatim, and turn streams are piped through
as ``text/event-stream``. Compute owns authz, wake, run recording and budgets.
"""

from __future__ import annotations

import os
import re
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from ..auth import CatalystUser, require_user
from ..http_client import get_client

COMPUTE_SERVICE_URL = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")
JSON_TIMEOUT_S = float(os.getenv("AGENTS_PROXY_TIMEOUT_SECONDS", "120"))
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}

router = APIRouter(prefix="/agents", tags=["agents"])


async def _forward(request: Request, method: str, path: str, body: Any = None) -> Any:
    token = request.headers.get("Authorization", "")
    try:
        resp = await get_client().request(method, f"{COMPUTE_SERVICE_URL}{path}",
                                          headers={"Authorization": token}, json=body, timeout=JSON_TIMEOUT_S)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"compute service unavailable: {e.__class__.__name__}")
    if resp.status_code >= 400:
        detail = f"compute returned {resp.status_code}"
        try:
            detail = resp.json().get("detail", detail)
        except ValueError:
            pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    try:
        return resp.json()
    except ValueError:
        raise HTTPException(status_code=502, detail="compute returned a non-JSON body")


async def _json_body(request: Request) -> Any:
    raw = await request.body()
    if not raw:
        return {}
    try:
        return await request.json()
    except ValueError:
        raise HTTPException(status_code=422, detail="body must be JSON")


# ── Agent definitions (D5): pure proxy, compute owns validation + authz ───────

@router.get("/definitions")
async def list_definitions(request: Request, user: CatalystUser = Depends(require_user)):
    qs = f"?{request.url.query}" if request.url.query else ""
    return await _forward(request, "GET", f"/agents/definitions{qs}")


@router.post("/definitions", status_code=201)
async def create_definition(request: Request, user: CatalystUser = Depends(require_user)):
    return await _forward(request, "POST", "/agents/definitions", await _json_body(request))


@router.get("/definitions/{definition_id}")
async def get_definition(definition_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    qs = f"?{request.url.query}" if request.url.query else ""
    return await _forward(request, "GET", f"/agents/definitions/{definition_id}{qs}")


@router.put("/definitions/{definition_id}")
async def new_definition_version(definition_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    qs = f"?{request.url.query}" if request.url.query else ""
    return await _forward(request, "PUT", f"/agents/definitions/{definition_id}{qs}", await _json_body(request))


@router.post("/definitions/{definition_id}/publish", status_code=201)
async def publish_definition(definition_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    return await _forward(request, "POST", f"/agents/definitions/{definition_id}/publish", await _json_body(request))


@router.post("/definitions/{definition_id}/deprecate")
async def deprecate_definition(definition_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    return await _forward(request, "POST", f"/agents/definitions/{definition_id}/deprecate", await _json_body(request))


# ── Skills (D6): pure proxy, compute owns validation + bundles ───────────────

@router.get("/skills")
async def list_skills(request: Request, user: CatalystUser = Depends(require_user)):
    qs = f"?{request.url.query}" if request.url.query else ""
    return await _forward(request, "GET", f"/agents/skills{qs}")


@router.post("/skills", status_code=201)
async def create_skill(request: Request, user: CatalystUser = Depends(require_user)):
    return await _forward(request, "POST", "/agents/skills", await _json_body(request))


@router.get("/skills/{skill_id}")
async def get_skill(skill_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    qs = f"?{request.url.query}" if request.url.query else ""
    return await _forward(request, "GET", f"/agents/skills/{skill_id}{qs}")


@router.put("/skills/{skill_id}")
async def new_skill_version(skill_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    qs = f"?{request.url.query}" if request.url.query else ""
    return await _forward(request, "PUT", f"/agents/skills/{skill_id}{qs}", await _json_body(request))


@router.post("/skills/{skill_id}/deprecate")
async def deprecate_skill(skill_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    return await _forward(request, "POST", f"/agents/skills/{skill_id}/deprecate", await _json_body(request))


# ── MCP connections (D7): pure proxy; compute owns SSRF, OAuth, consent, crypto ──
# The client-metadata document (CIMD) must be fetchable by third-party authorization
# servers WITHOUT a Catalyst session, so it is the one unauthenticated route here.

@router.get("/mcp/client-metadata.json")
async def mcp_client_metadata(request: Request):
    try:
        resp = await get_client().get(f"{COMPUTE_SERVICE_URL}/agents/mcp/client-metadata.json", timeout=JSON_TIMEOUT_S)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"compute service unavailable: {e.__class__.__name__}")
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail="client metadata unavailable")
    return resp.json()


@router.get("/mcp/registrations")
async def mcp_list_registrations(request: Request, user: CatalystUser = Depends(require_user)):
    qs = f"?{request.url.query}" if request.url.query else ""
    return await _forward(request, "GET", f"/agents/mcp/registrations{qs}")


@router.post("/mcp/registrations", status_code=201)
async def mcp_create_registration(request: Request, user: CatalystUser = Depends(require_user)):
    return await _forward(request, "POST", "/agents/mcp/registrations", await _json_body(request))


@router.delete("/mcp/registrations/{registration_id}", status_code=204)
async def mcp_delete_registration(registration_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    await _forward_no_content(request, "DELETE", f"/agents/mcp/registrations/{registration_id}", await _json_body(request))
    return None


@router.post("/mcp/registrations/{registration_id}/connect/{flow:path}")
async def mcp_connect(registration_id: str, flow: str, request: Request, user: CatalystUser = Depends(require_user)):
    if flow not in ("api-key", "oauth/start", "oauth/callback"):
        raise HTTPException(status_code=404, detail="unknown connect flow")
    return await _forward(request, "POST", f"/agents/mcp/registrations/{registration_id}/connect/{flow}", await _json_body(request))


@router.get("/mcp/connections")
async def mcp_list_connections(request: Request, user: CatalystUser = Depends(require_user)):
    qs = f"?{request.url.query}" if request.url.query else ""
    return await _forward(request, "GET", f"/agents/mcp/connections{qs}")


@router.post("/mcp/connections/{connection_id}/{action}")
async def mcp_connection_action(connection_id: str, action: str, request: Request, user: CatalystUser = Depends(require_user)):
    if action not in ("consent", "recheck"):
        raise HTTPException(status_code=404, detail="unknown connection action")
    return await _forward(request, "POST", f"/agents/mcp/connections/{connection_id}/{action}", await _json_body(request))


@router.delete("/mcp/connections/{connection_id}", status_code=204)
async def mcp_revoke_connection(connection_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    await _forward_no_content(request, "DELETE", f"/agents/mcp/connections/{connection_id}", await _json_body(request))
    return None


async def _forward_no_content(request: Request, method: str, path: str, body: Any = None) -> None:
    """Like _forward for 204 replies (no JSON to relay)."""
    token = request.headers.get("Authorization", "")
    try:
        resp = await get_client().request(method, f"{COMPUTE_SERVICE_URL}{path}", headers={"Authorization": token}, json=body, timeout=JSON_TIMEOUT_S)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"compute service unavailable: {e.__class__.__name__}")
    if resp.status_code >= 400:
        detail = f"compute returned {resp.status_code}"
        try:
            detail = resp.json().get("detail", detail)
        except ValueError:
            pass
        raise HTTPException(status_code=resp.status_code, detail=detail)


# ── Memory files (D11): pure proxy ──────────────────────────────────────────

@router.get("/memory")
async def memory_list(request: Request, user: CatalystUser = Depends(require_user)):
    qs = f"?{request.url.query}" if request.url.query else ""
    return await _forward(request, "GET", f"/agents/memory{qs}")


@router.put("/memory/{path:path}")
async def memory_put(path: str, request: Request, user: CatalystUser = Depends(require_user)):
    if not re.fullmatch(r"(MEMORY\.md|topics/[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.md)", path) or ".." in path:
        raise HTTPException(status_code=404, detail="unknown memory path")
    qs = f"?{request.url.query}" if request.url.query else ""
    return await _forward(request, "PUT", f"/agents/memory/{path}{qs}", await _json_body(request))


# ── Agent settings (D8): pure proxy ─────────────────────────────────────────

_SETTINGS_PATH = re.compile(r"^(user|effective|workspace/[a-z0-9][a-z0-9._-]{0,511})$")


def _settings_path(path: str) -> str:
    if not _SETTINGS_PATH.match(path):
        raise HTTPException(status_code=404, detail="unknown settings path")
    return path


@router.get("/settings/{path:path}")
async def get_settings(path: str, request: Request, user: CatalystUser = Depends(require_user)):
    qs = f"?{request.url.query}" if request.url.query else ""
    return await _forward(request, "GET", f"/agents/settings/{_settings_path(path)}{qs}")


@router.put("/settings/{path:path}")
async def put_settings(path: str, request: Request, user: CatalystUser = Depends(require_user)):
    qs = f"?{request.url.query}" if request.url.query else ""
    return await _forward(request, "PUT", f"/agents/settings/{_settings_path(path)}{qs}", await _json_body(request))


@router.get("/lookup")
async def lookup(request: Request, user: CatalystUser = Depends(require_user)):
    qs = f"?{request.url.query}" if request.url.query else ""
    return await _forward(request, "GET", f"/agents/lookup{qs}")


@router.post("/ensure")
async def ensure(request: Request, user: CatalystUser = Depends(require_user)):
    return await _forward(request, "POST", "/agents/ensure", await _json_body(request))


@router.post("/{runtime_id}/sessions", status_code=201)
async def create_session(runtime_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    return await _forward(request, "POST", f"/agents/{runtime_id}/sessions", await _json_body(request))


@router.get("/{runtime_id}/sessions")
async def list_sessions(runtime_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    qs = f"?{request.url.query}" if request.url.query else ""
    return await _forward(request, "GET", f"/agents/{runtime_id}/sessions{qs}")


@router.get("/{runtime_id}/sessions/search")
async def search_sessions(runtime_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    qs = f"?{request.url.query}" if request.url.query else ""
    return await _forward(request, "GET", f"/agents/{runtime_id}/sessions/search{qs}")


@router.get("/{runtime_id}/sessions/{session_id}")
async def get_session(runtime_id: str, session_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    return await _forward(request, "GET", f"/agents/{runtime_id}/sessions/{session_id}")


@router.get("/{runtime_id}/sessions/{session_id}/artifacts")
async def list_artifacts(runtime_id: str, session_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    return await _forward(request, "GET", f"/agents/{runtime_id}/sessions/{session_id}/artifacts")


@router.get("/{runtime_id}/sessions/{session_id}/messages/{message_id}/blob")
async def message_blob(runtime_id: str, session_id: str, message_id: str, request: Request,
                       user: CatalystUser = Depends(require_user)):
    """An artifact body / offloaded payload, relayed byte-for-byte. Compute serves
    artifacts as text/plain with nosniff; those headers are kept."""
    token = request.headers.get("Authorization", "")
    url = f"{COMPUTE_SERVICE_URL}/agents/{runtime_id}/sessions/{session_id}/messages/{message_id}/blob"
    try:
        resp = await get_client().get(url, headers={"Authorization": token}, timeout=JSON_TIMEOUT_S)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"compute service unavailable: {e.__class__.__name__}")
    if resp.status_code >= 400:
        detail = f"compute returned {resp.status_code}"
        try:
            detail = resp.json().get("detail", detail)
        except ValueError:
            pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    from fastapi.responses import Response
    headers = {k: v for k, v in resp.headers.items() if k.lower() in ("x-content-type-options", "content-disposition")}
    return Response(content=resp.content, media_type=resp.headers.get("content-type", "text/plain; charset=utf-8"), headers=headers)


@router.post("/{runtime_id}/sessions/{session_id}/responses")
async def respond(runtime_id: str, session_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    return await _forward(request, "POST", f"/agents/{runtime_id}/sessions/{session_id}/responses", await _json_body(request))


@router.post("/{runtime_id}/skills/sync")
async def sync_skills(runtime_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    return await _forward(request, "POST", f"/agents/{runtime_id}/skills/sync")


@router.post("/{runtime_id}/sessions/{session_id}/fork", status_code=201)
async def fork(runtime_id: str, session_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    return await _forward(request, "POST", f"/agents/{runtime_id}/sessions/{session_id}/fork", await _json_body(request))


@router.post("/{runtime_id}/sessions/{session_id}/turns")
async def turn(runtime_id: str, session_id: str, request: Request, user: CatalystUser = Depends(require_user)):
    """Relay the compute SSE stream for one turn. A non-200 from compute is
    returned as that status with its detail (the stream never starts)."""
    body = await _json_body(request)
    token = request.headers.get("Authorization", "")
    url = f"{COMPUTE_SERVICE_URL}/agents/{runtime_id}/sessions/{session_id}/turns"
    try:
        cm = get_client().stream("POST", url, headers={"Authorization": token}, json=body, timeout=None)
        upstream = await cm.__aenter__()
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"compute service unavailable: {e.__class__.__name__}")
    if upstream.status_code != 200:
        raw = (await upstream.aread()).decode("utf-8", "ignore")
        await cm.__aexit__(None, None, None)
        detail = f"compute returned {upstream.status_code}"
        try:
            import json
            detail = json.loads(raw).get("detail", detail)
        except ValueError:
            pass
        raise HTTPException(status_code=upstream.status_code, detail=detail)

    async def gen():
        try:
            async for chunk in upstream.aiter_bytes():
                if await request.is_disconnected():
                    break
                yield chunk
        except httpx.HTTPError as e:
            yield f"event: error\ndata: {{\"message\": \"stream interrupted: {e.__class__.__name__}\"}}\n\n".encode()
        finally:
            await cm.__aexit__(None, None, None)

    return StreamingResponse(gen(), media_type="text/event-stream", headers=SSE_HEADERS)
