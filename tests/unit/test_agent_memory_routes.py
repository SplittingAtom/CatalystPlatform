"""Memory routes (acdd983d, D11): list/put with the index cap as a clear 422, path rules, tenancy, remember_note."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from core.compute import agent_memory as mem
from models.agents import MemoryFile, Principal, Scope
from services.compute import agent_memory_routes as routes

NOW = datetime.now(timezone.utc)


class _Record:
    def __init__(self): self.rows = {}
    def _k(self, scope, path): return (scope.workspace_ref, str(scope.principal.id), path)
    def upsert_memory_file(self, scope, *, path, body_ref, size_bytes=None, updated_by="user"):
        prev = self.rows.get(self._k(scope, path))
        row = MemoryFile(id=prev.id if prev else uuid4(), workspace_ref=scope.workspace_ref, path=path, body_ref=body_ref,
                         version=(prev.version + 1) if prev else 1, size_bytes=size_bytes, updated_by=updated_by, created_at=NOW, updated_at=NOW)
        self.rows[self._k(scope, path)] = row; return row
    def list_memory_files(self, scope):
        return sorted([r for (ws, uid, _), r in self.rows.items() if ws == scope.workspace_ref and uid == str(scope.principal.id)], key=lambda r: r.path)
    def get_memory_file(self, scope, path): return self.rows.get(self._k(scope, path))


class _Store:
    def __init__(self): self.objects = {}
    def put(self, key, body, *, content_type="application/json"): self.objects[key] = body; return f"agents-memory/{key}"
    def get(self, ref): return self.objects[ref.split("/", 1)[1]]


@pytest.fixture
def harness(monkeypatch):
    record, store = _Record(), _Store()
    async def member(workspace_ref, user):
        if workspace_ref != "acme": raise HTTPException(status_code=403, detail="not a member of this Workspace")
    monkeypatch.setattr(routes, "_require_member", member)
    monkeypatch.setattr(routes, "_record", lambda: record)
    monkeypatch.setattr(routes, "get_memory_store", lambda: store)
    pushes = []
    async def push(record_, store_, scope, tag): pushes.append(scope.principal.id); return True
    monkeypatch.setattr(routes, "push_memory_to_pod", push)
    app = FastAPI(); app.include_router(routes.router)
    users = {n: SimpleNamespace(id=uuid4(), email=f"{n}@example.com", is_super_admin=False) for n in ("alice", "bob")}
    current = {"u": users["alice"]}
    app.dependency_overrides[get_current_user] = lambda: current["u"]
    app.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None
    return SimpleNamespace(client=TestClient(app), record=record, store=store, users=users, as_user=lambda n: current.__setitem__("u", users[n]), pushes=pushes)


def test_list_put_and_cap(harness):
    c = harness.client
    empty = c.get("/agents/memory?workspace_ref=acme").json()
    assert empty["files"] == [] and empty["max_index_lines"] == 200 and empty["index_path"] == "MEMORY.md"
    r = c.put("/agents/memory/MEMORY.md?workspace_ref=acme", json={"content": "# Memory\n\n- a\n"})
    assert r.status_code == 200 and r.json()["version"] == 1 and r.json()["updated_by"] == "user" and r.json()["pushed_to_pod"] is True
    assert harness.pushes == [harness.users["alice"].id]
    r2 = c.put("/agents/memory/MEMORY.md?workspace_ref=acme", json={"content": "\n".join(f"- {i}" for i in range(201)) + "\n"})
    assert r2.status_code == 422 and "201 lines" in r2.json()["detail"] and "capped at 200" in r2.json()["detail"]
    assert c.put("/agents/memory/notes.md?workspace_ref=acme", json={"content": "x"}).status_code == 422
    assert c.put("/agents/memory/topics/../x.md?workspace_ref=acme", json={"content": "x"}).status_code in (404, 422)
    assert c.put("/agents/memory/topics/project-x.md?workspace_ref=acme", json={"content": "body\n"}).status_code == 200
    listed = c.get("/agents/memory?workspace_ref=acme").json()["files"]
    assert [f["path"] for f in listed] == ["MEMORY.md", "topics/project-x.md"] and listed[0]["content"] == "# Memory\n\n- a\n"
    assert c.get("/agents/memory?workspace_ref=other").status_code == 403
    harness.as_user("bob")
    assert c.get("/agents/memory?workspace_ref=acme").json()["files"] == []  # tenancy: bob never sees alice's memory


def test_remember_note_appends_index_and_topic_and_enforces_the_cap(harness):
    scope = Scope(workspace_ref="acme", principal=Principal(user_id=harness.users["alice"].id))
    idx, topic = routes.remember_note(harness.record, harness.store, scope, "project", "Lake perf", "p95 1 s")
    assert idx.path == "MEMORY.md" and idx.updated_by == "agent" and topic.path == "topics/project-lake-perf.md"
    files = {f.path: f.content for f in routes.load_memory(harness.record, harness.store, scope)}
    assert "- [Lake perf](topics/project-lake-perf.md) — p95 1 s" in files["MEMORY.md"] and files[topic.path].startswith("---\ntype: project")
    routes.remember_note(harness.record, harness.store, scope, "project", "Lake perf", "now 0.8 s")
    files = {f.path: f.content for f in routes.load_memory(harness.record, harness.store, scope)}
    assert files["MEMORY.md"].count("Lake perf") == 1 and "now 0.8 s" in files[topic.path]
    routes.write_memory_file(harness.record, harness.store, scope, "MEMORY.md", "\n".join(f"- [n{i}](topics/user-n{i}.md) — x" for i in range(200)) + "\n", updated_by="user")
    with pytest.raises(mem.MemoryValidationError, match="capped at 200"):
        routes.remember_note(harness.record, harness.store, scope, "user", "One more", "body")
