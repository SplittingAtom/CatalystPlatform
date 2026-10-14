"""Agent definitions (2d1c96e0): markdown/frontmatter, catalog validation, repo source, routes, pinning."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from core.compute import agent_definitions as ad
from models.agents import AgentDefinition, DefinitionScope, Principal, Scope
from services.compute import agent_definitions_routes as routes

NOW = datetime.now(timezone.utc)
MD = "---\nname: Lake Helper\ndescription: helps\nmodel: catalyst/code\nskills: [sql-basics]\nmcp_servers: [catalyst]\ntools:\n  allow: [read]\n  deny: [bash]\napproval: ask-all\n---\nYou help with the lake.\n"


# ---------------------------------------------------------------- module
def test_parse_and_render_round_trip():
    fm, body = ad.parse_markdown(MD)
    assert fm["name"] == "Lake Helper" and body == "You help with the lake."
    again = ad.parse_markdown(ad.render_markdown(fm, body))
    assert again == (fm, body)


@pytest.mark.parametrize("bad", ["no frontmatter", "---\n: : bad yaml [\n---\nx", "---\n- a list\n---\nx"])
def test_parse_rejects_bad_documents(bad):
    with pytest.raises(ad.DefinitionError):
        ad.parse_markdown(bad)


def test_skills_mode_exclusive_is_the_only_accepted_mode():
    from core.compute.agent_definitions import DefinitionError, validate_frontmatter
    assert validate_frontmatter({"name": "x", "skills": ["a"], "skills_mode": "exclusive"}).skills_mode == "exclusive"
    assert validate_frontmatter({"name": "x"}).skills_mode is None
    import pytest as _pt
    with _pt.raises(DefinitionError):
        validate_frontmatter({"name": "x", "skills_mode": "union"})


def test_validate_frontmatter_shape():
    fm = ad.validate_frontmatter(ad.parse_markdown(MD)[0])
    assert fm.approval.value == "ask-all" and fm.tools.deny == ["bash"] and fm.model == "catalyst/code"
    with pytest.raises(ad.DefinitionError, match="name"):
        ad.validate_frontmatter({})
    with pytest.raises(ad.DefinitionError, match="approval"):
        ad.validate_frontmatter({"name": "x", "approval": "bypass"})
    with pytest.raises(ad.DefinitionError, match="(?i)extra"):
        ad.validate_frontmatter({"name": "x", "bogus": 1})
    with pytest.raises(ad.DefinitionError, match="invalid reference"):
        ad.validate_frontmatter({"name": "x", "skills": ["bad slug!"]})


def test_validate_model_alias_names_live_catalog():
    ad.validate_model_alias("catalyst/code", ["catalyst/code", "catalyst/fast"])
    with pytest.raises(ad.DefinitionError) as ei:
        ad.validate_model_alias("catalyst/nope", ["catalyst/code", "catalyst/fast"])
    assert "catalyst/code, catalyst/fast" in str(ei.value) and "catalyst/nope" in str(ei.value)


async def test_model_catalog_reads_available_aliases_and_caches(monkeypatch):
    calls = []

    def handler(req):
        calls.append(req.headers.get("authorization"))
        return httpx.Response(200, json={"aliases": [{"alias": "catalyst/code", "available": True}, {"alias": "catalyst/embed", "available": False}]})
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    cat = ad.ModelCatalog("http://models:8000")
    assert await cat.aliases("Bearer t") == ["catalyst/code"]
    assert await cat.aliases("Bearer t") == ["catalyst/code"] and calls == ["Bearer t"]  # cached
    with pytest.raises(ad.CatalogUnavailable, match="not configured"):
        await ad.ModelCatalog("").aliases("Bearer t")


async def test_model_catalog_unavailable_is_explicit(monkeypatch):
    def handler(req):
        raise httpx.ConnectError("down")
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    with pytest.raises(ad.CatalogUnavailable, match="unavailable"):
        await ad.ModelCatalog("http://models:8000").aliases("Bearer t")


class _Forgejo:
    enabled = True

    def __init__(self, files, status=200):
        self.files, self.status, self.calls = files, status, []

    async def _get_json(self, path, sudo=None):
        self.calls.append((path, sudo))
        if path.endswith("/contents/.catalyst/agents"):
            if self.status != 200:
                return self.status, None
            return 200, [{"name": n, "type": "file"} for n in self.files] + [{"name": "notes", "type": "dir"}]
        name = path.rsplit("/", 1)[-1]
        return 200, {"encoding": "base64", "content": base64.b64encode(self.files[name].encode()).decode(), "sha": "sha-" + name}

    async def is_org_owner(self, org, username):
        return False


async def test_load_repo_definitions_reads_as_user_and_skips_invalid():
    fj = _Forgejo({"Analyst.md": MD, "broken.md": "no frontmatter", "bad slug!.md": MD})
    found = await ad.load_repo_definitions(fj, "acme", "proj", "alice")
    assert [d.slug for d in found] == ["analyst"] and found[0].sha == "sha-Analyst.md" and found[0].path.endswith("Analyst.md")
    assert all(sudo == "alice" for _, sudo in fj.calls)
    assert await ad.load_repo_definitions(_Forgejo({}, status=404), "acme", "proj", "alice") == []
    with pytest.raises(ad.DefinitionError):
        await ad.load_repo_definitions(_Forgejo({}, status=403), "acme", "proj", "alice")


# ---------------------------------------------------------------- routes
class _Record:
    def __init__(self):
        self.rows: dict[UUID, AgentDefinition] = {}

    def _mk(self, scope, definition_scope, slug, frontmatter, system_prompt, version, source, created_by, owner_ref):
        gallery = definition_scope == DefinitionScope.GALLERY
        if owner_ref is None:
            owner_ref = None if gallery else (f"{scope.workspace_ref}/{scope.principal.id}" if definition_scope == DefinitionScope.PERSONAL else scope.workspace_ref)
        row = AgentDefinition(id=uuid4(), scope=definition_scope, owner_ref=owner_ref, workspace_ref=None if gallery else scope.workspace_ref,
                              user_id=None if gallery else scope.principal.user_id, service_account_id=None, slug=slug, version=version,
                              frontmatter=frontmatter, system_prompt=system_prompt, source=source, created_by=created_by, created_at=NOW, deprecated_at=None)
        self.rows[row.id] = row
        return row

    def create_definition(self, scope, *, definition_scope, slug, frontmatter, system_prompt, version=1, source="db", created_by=None, owner_ref=None):
        return self._mk(scope, definition_scope, slug, frontmatter, system_prompt, version, source, created_by, owner_ref)

    def _visible(self, scope, d):
        return d.scope == DefinitionScope.GALLERY or (d.scope == DefinitionScope.WORKSPACE and d.workspace_ref == scope.workspace_ref) or \
            (d.scope == DefinitionScope.PERSONAL and d.workspace_ref == scope.workspace_ref and d.user_id == scope.principal.user_id)

    def list_definitions(self, scope, *, include_deprecated=False):
        return [d for d in self.rows.values() if self._visible(scope, d) and (include_deprecated or d.deprecated_at is None)]

    def get_definition(self, scope, did):
        d = self.rows.get(did); return d if d and self._visible(scope, d) else None

    def latest_definition(self, definition_scope, owner_ref, slug):
        rows = [d for d in self.rows.values() if d.scope == definition_scope and (d.owner_ref or "") == (owner_ref or "") and d.slug == slug]
        return max(rows, key=lambda d: d.version) if rows else None

    def get_definition_version(self, scope, did, version):
        base = self.get_definition(scope, did)
        if base is None: return None
        return next((d for d in self.rows.values() if d.scope == base.scope and d.owner_ref == base.owner_ref and d.slug == base.slug and d.version == version), None)

    def deprecate_definition(self, scope, did):
        d = self.get_definition(scope, did)
        if d is None or d.scope == DefinitionScope.GALLERY or d.source != "db": return None
        d = d.model_copy(update={"deprecated_at": NOW}); self.rows[did] = d; return d


@pytest.fixture
def harness(monkeypatch):
    record = _Record()
    cat = SimpleNamespace(aliases=None)

    async def aliases(bearer):
        return ["catalyst/code", "catalyst/fast"]
    cat.aliases = aliases
    fj = _Forgejo({"Repo-Agent.md": MD})
    members = {"acme": {"alice", "bob"}}

    async def is_owner(org, username):
        return False
    fj.is_org_owner = is_owner
    orig = fj._get_json

    async def get_json(path, sudo=None):
        if "/members/" in path:
            org, username = path.split("/orgs/")[1].split("/members/")
            return (204 if username in members.get(org, set()) else 404), None
        return await orig(path, sudo)
    fj._get_json = get_json
    monkeypatch.setattr(routes, "get_catalog", lambda: cat)
    monkeypatch.setattr(routes, "get_forgejo", lambda: fj)
    monkeypatch.setattr(routes, "_record", lambda: record)
    app = FastAPI(); app.include_router(routes.router)
    alice = SimpleNamespace(id=uuid4(), email="alice@example.com", is_super_admin=False)
    bob = SimpleNamespace(id=uuid4(), email="bob@example.com", is_super_admin=False)
    app.dependency_overrides[get_current_user] = lambda: alice
    app.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None
    return SimpleNamespace(client=TestClient(app), record=record, app=app, alice=alice, bob=bob, members=members)


def test_create_publish_use_flow(harness):
    c = harness.client
    r = c.post("/agents/definitions", json={"workspace_ref": "acme", "slug": "lake-helper", "markdown": MD})
    assert r.status_code == 201, r.text
    d = r.json(); assert d["scope"] == "personal" and d["version"] == 1 and d["markdown"].startswith("---\nname: Lake Helper")
    # duplicate slug → 409, new version via PUT
    assert c.post("/agents/definitions", json={"workspace_ref": "acme", "slug": "lake-helper", "markdown": MD}).status_code == 409
    # publish to the workspace (alice is a member)
    p = c.post(f"/agents/definitions/{d['id']}/publish", json={"workspace_ref": "acme"})
    assert p.status_code == 201 and p.json()["scope"] == "workspace" and p.json()["lineage"]["published_from"] == d["id"]
    assert "_published_from" not in p.json()["frontmatter"] and "_published_from" not in p.json()["markdown"]
    # bob (another member, no personal copy) sees the published agent, not alice's personal one
    harness.app.dependency_overrides[get_current_user] = lambda: harness.bob
    lst = c.get("/agents/definitions", params={"workspace_ref": "acme"}).json()["definitions"]
    assert [(x["scope"], x["slug"]) for x in lst] == [("workspace", "lake-helper")]
    # bob cannot edit alice's personal agent or publish it
    assert c.put(f"/agents/definitions/{d['id']}", params={"workspace_ref": "acme"}, json={"frontmatter": {"name": "X"}}).status_code == 404


def test_edit_creates_new_version_and_old_version_stays_readable(harness):
    c = harness.client
    d = c.post("/agents/definitions", json={"workspace_ref": "acme", "slug": "a", "markdown": MD}).json()
    v2 = c.put(f"/agents/definitions/{d['id']}", params={"workspace_ref": "acme"}, json={"frontmatter": {"name": "A v2", "model": "catalyst/fast"}, "system_prompt": "new"})
    assert v2.status_code == 200 and v2.json()["version"] == 2 and v2.json()["id"] != d["id"]
    v1 = c.get(f"/agents/definitions/{v2.json()['id']}", params={"workspace_ref": "acme", "version": 1}).json()
    assert v1["version"] == 1 and v1["system_prompt"] == "You help with the lake."
    assert c.get(f"/agents/definitions/{d['id']}", params={"workspace_ref": "acme", "version": 9}).status_code == 404


def test_invalid_model_alias_is_422_naming_catalog(harness):
    r = harness.client.post("/agents/definitions", json={"workspace_ref": "acme", "slug": "x", "frontmatter": {"name": "X", "model": "catalyst/nope"}})
    assert r.status_code == 422 and "catalyst/code, catalyst/fast" in r.json()["detail"] and "catalyst/nope" in r.json()["detail"]
    assert harness.client.post("/agents/definitions", json={"workspace_ref": "acme", "slug": "x", "markdown": "garbage"}).status_code == 422
    assert harness.client.post("/agents/definitions", json={"workspace_ref": "acme", "slug": "x"}).status_code == 422


def test_workspace_scope_requires_membership_and_gallery_is_read_only(harness):
    c = harness.client
    carol = SimpleNamespace(id=uuid4(), email="carol@example.com", is_super_admin=False)
    harness.app.dependency_overrides[get_current_user] = lambda: carol  # not a member
    assert c.post("/agents/definitions", json={"workspace_ref": "acme", "scope": "workspace", "slug": "w", "markdown": MD}).status_code == 403
    assert c.get("/agents/definitions", params={"workspace_ref": "acme"}).status_code == 403  # reads are gated too
    assert c.get(f"/agents/definitions/{uuid4()}", params={"workspace_ref": "acme"}).status_code == 403
    harness.app.dependency_overrides[get_current_user] = lambda: harness.bob
    assert c.post("/agents/definitions", json={"workspace_ref": "acme", "scope": "gallery", "slug": "g", "markdown": MD}).status_code == 403
    scope = Scope(workspace_ref="acme", principal=Principal(user_id=harness.alice.id))
    g = harness.record.create_definition(scope, definition_scope=DefinitionScope.GALLERY, slug="lake-analyst", frontmatter={"name": "Lake Analyst", "model": "catalyst/code"}, system_prompt="x", source="seed")
    assert c.put(f"/agents/definitions/{g.id}", params={"workspace_ref": "acme"}, json={"frontmatter": {"name": "Y"}}).status_code == 409
    assert c.post(f"/agents/definitions/{g.id}/deprecate", json={"workspace_ref": "acme"}).status_code == 409
    assert c.post(f"/agents/definitions/{g.id}/publish", json={"workspace_ref": "acme"}).status_code == 409


def test_repo_source_materializes_read_only_versions(harness):
    c = harness.client
    lst = c.get("/agents/definitions", params={"workspace_ref": "acme", "project_ref": "acme/proj"}).json()["definitions"]
    repo_rows = [x for x in lst if x["source"] == "repo"]
    assert len(repo_rows) == 1 and repo_rows[0]["slug"] == "repo-agent" and repo_rows[0]["owner_ref"] == "acme/proj" and repo_rows[0]["version"] == 1
    # unchanged file → no new version; edits are rejected
    again = [x for x in c.get("/agents/definitions", params={"workspace_ref": "acme", "project_ref": "acme/proj"}).json()["definitions"] if x["source"] == "repo"]
    assert len(again) == 1
    assert c.put(f"/agents/definitions/{repo_rows[0]['id']}", params={"workspace_ref": "acme"}, json={"frontmatter": {"name": "Y"}}).status_code == 409
    assert c.get("/agents/definitions", params={"workspace_ref": "acme", "project_ref": "other/proj"}).status_code == 422


def test_deprecate_personal(harness):
    c = harness.client
    d = c.post("/agents/definitions", json={"workspace_ref": "acme", "slug": "d", "markdown": MD}).json()
    r = c.post(f"/agents/definitions/{d['id']}/deprecate", json={"workspace_ref": "acme"})
    assert r.status_code == 200 and r.json()["deprecated_at"]
    assert c.get("/agents/definitions", params={"workspace_ref": "acme"}).json()["definitions"] == []
    assert len(c.get("/agents/definitions", params={"workspace_ref": "acme", "include_deprecated": "true"}).json()["definitions"]) == 1


def test_personal_families_are_per_workspace(harness):
    c = harness.client
    harness.members["beta"] = {"alice"}
    assert c.post("/agents/definitions", json={"workspace_ref": "acme", "slug": "same", "markdown": MD}).status_code == 201
    r = c.post("/agents/definitions", json={"workspace_ref": "beta", "slug": "same", "markdown": MD})
    assert r.status_code == 201 and r.json()["version"] == 1 and r.json()["owner_ref"].startswith("beta/")


def test_version_race_is_409_and_catalog_outage_is_503(harness, monkeypatch):
    from core.compute.agents_repository import VersionConflict
    from core.compute.agent_definitions import CatalogUnavailable
    c = harness.client
    d = c.post("/agents/definitions", json={"workspace_ref": "acme", "slug": "r", "markdown": MD}).json()
    orig = harness.record.create_definition
    def boom(*a, **k):
        raise VersionConflict("personal agent 'r' v2 already exists")
    harness.record.create_definition = boom
    assert c.put(f"/agents/definitions/{d['id']}", params={"workspace_ref": "acme"}, json={"frontmatter": {"name": "R2"}}).status_code == 409
    harness.record.create_definition = orig

    async def down(bearer):
        raise CatalogUnavailable("model catalog unavailable: down")
    monkeypatch.setattr(routes, "get_catalog", lambda: SimpleNamespace(aliases=down))
    assert c.post("/agents/definitions", json={"workspace_ref": "acme", "slug": "z", "markdown": MD}).status_code == 503


async def test_model_catalog_cache_is_per_credential(monkeypatch):
    seen = []
    def handler(req):
        seen.append(req.headers.get("authorization"))
        return httpx.Response(200, json={"aliases": [{"alias": "catalyst/code", "available": True}]})
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    cat = ad.ModelCatalog("http://models:8000")
    await cat.aliases("Bearer a"); await cat.aliases("Bearer b"); await cat.aliases("Bearer a")
    assert seen == ["Bearer a", "Bearer b"]


def test_internal_keys_are_ignored_on_validation_and_oversize_rejected():
    fm = ad.validate_frontmatter({"name": "x", "_sha": "abc", "_published_from": "id"})
    assert fm.name == "x"
    with pytest.raises(ad.DefinitionError, match="exceeds"):
        ad.parse_markdown("---\nname: x\n---\n" + "y" * (ad.MAX_DEFINITION_BYTES + 1))
