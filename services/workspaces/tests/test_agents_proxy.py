"""BFF /agents/* proxy (Catalyst Agents fc2ee8af, ticket cc1ee5af).

The BFF forwards the user's JWT and relays compute's JSON, status codes with
detail, and the turn SSE stream byte-for-byte. No business logic.
"""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import http_client
from app.routes import agents as agents_routes

RID = "0f7830f4-b26b-41fe-9363-00d2daa3d52c"


@pytest.fixture
def compute(monkeypatch):
    """A fake compute behind the shared pooled client."""
    calls = []
    state = {"status": 200, "turn_status": 200}

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append({"method": request.method, "path": request.url.path,
                      "auth": request.headers.get("authorization"),
                      "json": json.loads(request.content) if request.content else None})
        if request.url.path.endswith("/blob"):
            return httpx.Response(200, content=b"<html>hi</html>", headers={"content-type": "text/plain; charset=utf-8", "x-content-type-options": "nosniff"})
        if request.url.path.endswith("/turns"):
            if state["turn_status"] != 200:
                return httpx.Response(state["turn_status"], json={"detail": "agent queue full"})
            body = (b"event: runtime.waking\ndata: {\"status\": \"stopped\"}\n\n"
                    b"event: text.delta\ndata: {\"delta\": \"hi\"}\n\n"
                    b"event: turn.end\ndata: {\"status\": \"completed\"}\n\n")
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)
        if state["status"] != 200:
            return httpx.Response(state["status"], json={"detail": "nope"})
        return httpx.Response(200, json={"ok": True, "path": request.url.path, "echo": calls[-1]["json"]})

    monkeypatch.setattr(http_client, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    return {"calls": calls, "state": state}


def test_requires_auth(app):
    c = TestClient(app)
    assert c.post(f"/agents/{RID}/sessions", json={}).status_code == 401


def test_json_routes_forward_jwt_and_body(app, auth_headers, compute):
    c = TestClient(app)
    r = c.post(f"/agents/{RID}/sessions", json={"agent": {"name": "x"}}, headers=auth_headers)
    assert r.status_code == 201 and r.json()["ok"] is True
    call = compute["calls"][-1]
    assert call["path"] == f"/agents/{RID}/sessions" and call["auth"] == auth_headers["Authorization"]
    assert call["json"] == {"agent": {"name": "x"}}
    assert c.get(f"/agents/{RID}/sessions/s1", headers=auth_headers).json()["path"] == f"/agents/{RID}/sessions/s1"
    assert c.post(f"/agents/{RID}/sessions/s1/responses", json={"type": "abort"}, headers=auth_headers).status_code == 200
    assert compute["calls"][-1]["json"] == {"type": "abort"}
    assert c.post(f"/agents/{RID}/sessions/s1/fork", headers=auth_headers).status_code == 201
    assert c.post(f"/agents/{RID}/skills/sync", headers=auth_headers).status_code == 200
    assert compute["calls"][-1]["path"] == f"/agents/{RID}/skills/sync"
    assert c.post("/agents/ensure", json={"workspace_ref": "acme"}, headers=auth_headers).json()["echo"] == {"workspace_ref": "acme"}
    looked = c.get("/agents/lookup?workspace_ref=acme", headers=auth_headers)
    assert looked.status_code == 200 and looked.json()["path"] == "/agents/lookup"


def test_compute_errors_are_relayed_with_detail(app, auth_headers, compute):
    compute["state"]["status"] = 409
    r = TestClient(app).post(f"/agents/{RID}/sessions/s1/responses", json={"type": "abort"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["detail"] == "nope"


def test_compute_unreachable_is_502(app, auth_headers, monkeypatch):
    def boom(request):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(http_client, "_client", httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    c = TestClient(app)
    assert c.post(f"/agents/{RID}/sessions", json={}, headers=auth_headers).status_code == 502
    assert c.post(f"/agents/{RID}/sessions/s1/turns", json={"message": "hi"}, headers=auth_headers).status_code == 502


def test_turn_stream_is_relayed_verbatim(app, auth_headers, compute):
    c = TestClient(app)
    with c.stream("POST", f"/agents/{RID}/sessions/s1/turns", json={"message": "hello"}, headers=auth_headers) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        body = b"".join(r.iter_bytes())
    assert body.startswith(b"event: runtime.waking\n") and b"event: turn.end" in body
    call = compute["calls"][-1]
    assert call["path"].endswith("/sessions/s1/turns") and call["json"] == {"message": "hello"}
    assert call["auth"] == auth_headers["Authorization"]


def test_turn_non_200_from_compute_is_not_a_stream(app, auth_headers, compute):
    compute["state"]["turn_status"] = 429
    r = TestClient(app).post(f"/agents/{RID}/sessions/s1/turns", json={"message": "hello"}, headers=auth_headers)
    assert r.status_code == 429 and r.json()["detail"] == "agent queue full"


def test_bad_json_body_is_422(app, auth_headers, compute):
    r = TestClient(app).post(f"/agents/{RID}/sessions", content=b"{not json", headers={**auth_headers, "Content-Type": "application/json"})
    assert r.status_code == 422


def test_list_and_search_forward_query_strings(app, auth_headers, compute):
    c = TestClient(app)
    r = c.get(f"/agents/{RID}/sessions?limit=5", headers=auth_headers)
    assert r.status_code == 200 and r.json()["path"] == f"/agents/{RID}/sessions"
    assert compute["calls"][-1]["path"] == f"/agents/{RID}/sessions"
    r = c.get(f"/agents/{RID}/sessions/search?q=walrus&limit=3", headers=auth_headers)
    assert r.status_code == 200 and compute["calls"][-1]["path"] == f"/agents/{RID}/sessions/search"


def test_definition_routes_forward(app, auth_headers, compute):
    c = TestClient(app)
    assert c.get("/agents/definitions?workspace_ref=acme", headers=auth_headers).json()["path"] == "/agents/definitions"
    r = c.post("/agents/definitions", json={"workspace_ref": "acme", "slug": "x", "markdown": "---\nname: X\n---\nhi"}, headers=auth_headers)
    assert r.status_code == 201 and compute["calls"][-1]["json"]["slug"] == "x"
    assert c.get("/agents/definitions/abc?workspace_ref=acme", headers=auth_headers).json()["path"] == "/agents/definitions/abc"
    assert c.put("/agents/definitions/abc?workspace_ref=acme", json={"frontmatter": {"name": "Y"}}, headers=auth_headers).status_code == 200
    assert compute["calls"][-1]["method"] == "PUT"
    assert c.post("/agents/definitions/abc/publish", json={"workspace_ref": "acme"}, headers=auth_headers).status_code == 201
    assert c.post("/agents/definitions/abc/deprecate", json={"workspace_ref": "acme"}, headers=auth_headers).status_code == 200


def test_artifacts_list_and_blob_are_relayed_with_safe_headers(app, auth_headers, compute):
    c = TestClient(app)
    lst = c.get("/agents/r1/sessions/s1/artifacts", headers=auth_headers)
    assert lst.status_code == 200 and lst.json()["path"] == "/agents/r1/sessions/s1/artifacts"
    blob = c.get("/agents/r1/sessions/s1/messages/m1/blob", headers=auth_headers)
    assert blob.status_code == 200 and blob.content == b"<html>hi</html>"
    assert blob.headers["content-type"].startswith("text/plain") and blob.headers["x-content-type-options"] == "nosniff"
    assert c.get("/agents/r1/sessions/s1/messages/m1/blob").status_code == 401


def test_skills_routes_are_relayed(app, auth_headers, compute):
    c = TestClient(app)
    assert c.get("/agents/skills?workspace_ref=acme", headers=auth_headers).json()["path"] == "/agents/skills"
    r = c.post("/agents/skills", json={"workspace_ref": "acme", "slug": "s", "files": {"SKILL.md": "x"}}, headers=auth_headers)
    assert r.status_code == 201 and r.json()["echo"]["slug"] == "s"
    assert c.get("/agents/skills/abc?workspace_ref=acme", headers=auth_headers).json()["path"] == "/agents/skills/abc"
    assert c.put("/agents/skills/abc?workspace_ref=acme", json={"files": {}}, headers=auth_headers).json()["path"] == "/agents/skills/abc"
    assert c.post("/agents/skills/abc/deprecate", json={"workspace_ref": "acme"}, headers=auth_headers).json()["path"] == "/agents/skills/abc/deprecate"
    assert c.get("/agents/skills?workspace_ref=acme").status_code == 401


def test_memory_routes_forward(app, auth_headers, compute):
    c = TestClient(app)
    assert c.get("/agents/memory?workspace_ref=acme").status_code == 401
    assert c.get("/agents/memory?workspace_ref=acme", headers=auth_headers).json()["path"] == "/agents/memory"
    r = c.put("/agents/memory/MEMORY.md?workspace_ref=acme", json={"content": "# m\n"}, headers=auth_headers)
    assert r.status_code == 200 and compute["calls"][-1]["path"] == "/agents/memory/MEMORY.md" and compute["calls"][-1]["json"] == {"content": "# m\n"}
    assert c.put("/agents/memory/topics/project-x.md?workspace_ref=acme", json={"content": "x"}, headers=auth_headers).status_code == 200
    assert c.put("/agents/memory/other.md?workspace_ref=acme", json={"content": "x"}, headers=auth_headers).status_code == 404
    assert c.put("/agents/memory/topics/../x.md?workspace_ref=acme", json={"content": "x"}, headers=auth_headers).status_code == 404


def test_mcp_routes_forward_and_client_metadata_is_public(app, auth_headers, compute):
    c = TestClient(app)
    # public CIMD document: no session needed
    assert c.get("/agents/mcp/client-metadata.json").status_code == 200
    assert compute["calls"][-1]["path"] == "/agents/mcp/client-metadata.json" and compute["calls"][-1]["auth"] is None
    assert c.get("/agents/mcp/registrations?workspace_ref=acme").status_code == 401
    r = c.post("/agents/mcp/registrations", json={"workspace_ref": "acme", "name": "n", "url": "https://x/mcp"}, headers=auth_headers)
    assert r.status_code == 201 and compute["calls"][-1]["json"]["name"] == "n"
    assert c.get("/agents/mcp/registrations?workspace_ref=acme", headers=auth_headers).json()["path"] == "/agents/mcp/registrations"
    assert c.post("/agents/mcp/registrations/r1/connect/api-key", json={"workspace_ref": "acme", "api_key": "k"}, headers=auth_headers).status_code == 200
    assert compute["calls"][-1]["path"] == "/agents/mcp/registrations/r1/connect/api-key"
    assert c.post("/agents/mcp/registrations/r1/connect/oauth/start", json={"workspace_ref": "acme"}, headers=auth_headers).status_code == 200
    assert c.post("/agents/mcp/registrations/r1/connect/oauth/callback", json={"workspace_ref": "acme", "state": "s", "code": "c"}, headers=auth_headers).status_code == 200
    assert c.post("/agents/mcp/registrations/r1/connect/nope", json={}, headers=auth_headers).status_code == 404
    assert c.get("/agents/mcp/connections?workspace_ref=acme", headers=auth_headers).json()["path"] == "/agents/mcp/connections"
    assert c.post("/agents/mcp/connections/c1/consent", json={"workspace_ref": "acme", "tools_hash": "h"}, headers=auth_headers).status_code == 200
    assert c.post("/agents/mcp/connections/c1/recheck", json={"workspace_ref": "acme"}, headers=auth_headers).status_code == 200
    assert c.post("/agents/mcp/connections/c1/other", json={}, headers=auth_headers).status_code == 404
    assert c.request("DELETE", "/agents/mcp/connections/c1", json={"workspace_ref": "acme"}, headers=auth_headers).status_code == 204
    assert compute["calls"][-1]["method"] == "DELETE" and compute["calls"][-1]["json"] == {"workspace_ref": "acme"}
    assert c.request("DELETE", "/agents/mcp/registrations/r1", json={"workspace_ref": "acme"}, headers=auth_headers).status_code == 204
    compute["state"]["status"] = 409
    r = c.request("DELETE", "/agents/mcp/connections/c1", json={"workspace_ref": "acme"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["detail"] == "nope"
