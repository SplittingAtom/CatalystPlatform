"""Skills routes (D6): create/list/get/version/deprecate with membership gating and a MinIO-backed bundle."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from core.compute import agent_skills as sk
from models.agents import Skill, SkillScope
from services.compute import agent_definitions_routes as defs
from services.compute import agent_skills_routes as routes

NOW = datetime.now(timezone.utc)
MD = "---\nname: Lake SQL recipes\ndescription: Reusable SQL\n---\nUse scripts/row_count.sh.\n"
FILES = {"SKILL.md": MD, "scripts/row_count.sh": "#!/bin/sh\necho 42\n"}


class _Record:
    def __init__(self):
        self.rows: dict[UUID, Skill] = {}

    def create_skill(self, scope, *, skill_scope, slug, frontmatter, bundle_ref, version=1, source="db", created_by=None):
        catalog = skill_scope == SkillScope.CATALOG
        owner_ref = None if catalog else (str(scope.principal.id) if skill_scope == SkillScope.PERSONAL else scope.workspace_ref)
        row = Skill(id=uuid4(), scope=skill_scope, owner_ref=owner_ref, workspace_ref=None if catalog else scope.workspace_ref, slug=slug,
                    version=version, frontmatter=frontmatter, bundle_ref=bundle_ref, source=source, created_at=NOW, deprecated_at=None)
        self.rows[row.id] = row; return row

    def set_skill_bundle(self, skill_id, bundle_ref):
        self.rows[skill_id] = self.rows[skill_id].model_copy(update={"bundle_ref": bundle_ref}); return self.rows[skill_id]

    def _visible(self, scope, r):
        return r.scope == SkillScope.CATALOG or (r.scope == SkillScope.WORKSPACE and r.workspace_ref == scope.workspace_ref) or \
            (r.scope == SkillScope.PERSONAL and r.workspace_ref == scope.workspace_ref and r.owner_ref == str(scope.principal.id))

    def list_skills(self, scope):
        return [r for r in self.rows.values() if self._visible(scope, r) and r.deprecated_at is None]

    def get_skill(self, scope, sid):
        r = self.rows.get(sid); return r if r and self._visible(scope, r) else None

    def latest_skill(self, skill_scope, owner_ref, slug):
        rows = [r for r in self.rows.values() if r.scope == skill_scope and (r.owner_ref or "") == (owner_ref or "") and r.slug == slug]
        return max(rows, key=lambda r: r.version) if rows else None

    def deprecate_skill(self, scope, sid):
        base = self.get_skill(scope, sid)
        if base is None or base.scope == SkillScope.CATALOG: return None
        for k, r in list(self.rows.items()):
            if r.scope == base.scope and r.owner_ref == base.owner_ref and r.slug == base.slug:
                self.rows[k] = r.model_copy(update={"deprecated_at": NOW})
        return self.rows[sid]


class _Store:
    def __init__(self): self.objects = {}
    def put(self, key, body, *, content_type="application/json"):
        self.objects[key] = body; return f"agents-skills/{key}"
    def get(self, ref):
        return self.objects[ref.split("/", 1)[1]]


@pytest.fixture
def harness(monkeypatch):
    record, store = _Record(), _Store()
    members = {"acme": {"alice", "bob"}}
    async def member(workspace_ref, user):
        if user.email.split("@")[0] not in members.get(workspace_ref, set()):
            from fastapi import HTTPException
            raise HTTPException(status_code=403, detail="not a member of this Workspace")
    monkeypatch.setattr(routes, "_require_member", member)
    monkeypatch.setattr(routes, "_record", lambda: record)
    monkeypatch.setattr(routes, "get_skill_store", lambda: store)
    app = FastAPI(); app.include_router(routes.router)
    alice = SimpleNamespace(id=uuid4(), email="alice@example.com", is_super_admin=False)
    app.dependency_overrides[get_current_user] = lambda: alice
    app.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None
    return SimpleNamespace(client=TestClient(app), record=record, store=store, app=app, alice=alice)


def test_create_list_get_version_deprecate(harness):
    c = harness.client
    r = c.post("/agents/skills", json={"workspace_ref": "acme", "slug": "lake-sql", "files": FILES})
    assert r.status_code == 201, r.text
    row = r.json()
    assert row["name"] == "Lake SQL recipes" and row["version"] == 1 and row["bundle_ref"].startswith("agents-skills/")
    assert row["frontmatter"]["files"] == ["SKILL.md", "scripts/row_count.sh"]
    # the bundle is a real tar.gz in the store
    assert sk.unpack_bundle(harness.store.objects[f"{row['id']}/v1.tar.gz"]) == FILES
    assert [s["slug"] for s in c.get("/agents/skills?workspace_ref=acme").json()["skills"]] == ["lake-sql"]
    got = c.get(f"/agents/skills/{row['id']}?workspace_ref=acme").json()
    assert got["files"]["scripts/row_count.sh"].startswith("#!/bin/sh")
    # same slug again → 409; new version via PUT
    assert c.post("/agents/skills", json={"workspace_ref": "acme", "slug": "lake-sql", "files": FILES}).status_code == 409
    v2 = c.put(f"/agents/skills/{row['id']}?workspace_ref=acme", json={"files": {**FILES, "resources/notes.md": "# v2"}}).json()
    assert v2["version"] == 2 and v2["id"] != row["id"]
    # deprecate the family
    assert c.post(f"/agents/skills/{row['id']}/deprecate", json={"workspace_ref": "acme"}).status_code == 200
    assert c.get("/agents/skills?workspace_ref=acme").json()["skills"] == []


def test_validation_membership_and_read_only_scopes(harness):
    c = harness.client
    assert c.post("/agents/skills", json={"workspace_ref": "acme", "slug": "x", "files": {"scripts/a.sh": "echo"}}).status_code == 422
    assert c.post("/agents/skills", json={"workspace_ref": "acme", "slug": "x", "files": {"SKILL.md": MD, "../evil": "x"}}).status_code == 422
    assert c.post("/agents/skills", json={"workspace_ref": "acme", "slug": "x", "scope": "catalog", "files": FILES}).status_code == 403
    assert c.post("/agents/skills", json={"workspace_ref": "other", "slug": "x", "files": FILES}).status_code == 403
    assert c.get("/agents/skills?workspace_ref=other").status_code == 403
    # catalog rows are visible but read-only
    from models.agents import Principal, Scope
    cat = harness.record.create_skill(Scope(workspace_ref="acme", principal=Principal(user_id=harness.alice.id)), skill_scope=SkillScope.CATALOG,
                                      slug="catalog-skill", frontmatter={"name": "Cat", "description": "d"}, bundle_ref="agents-skills/c/v1.tar.gz", source="seed")
    harness.store.objects["c/v1.tar.gz"] = sk.pack_bundle(FILES)
    assert c.get(f"/agents/skills/{cat.id}?workspace_ref=acme").json()["files"] == FILES
    assert c.put(f"/agents/skills/{cat.id}?workspace_ref=acme", json={"files": FILES}).status_code == 403
    assert c.post(f"/agents/skills/{cat.id}/deprecate", json={"workspace_ref": "acme"}).status_code == 404


def test_no_store_is_503(harness, monkeypatch):
    monkeypatch.setattr(routes, "get_skill_store", lambda: None)
    assert harness.client.post("/agents/skills", json={"workspace_ref": "acme", "slug": "x", "files": FILES}).status_code == 503


def test_catalog_seed_is_idempotent_and_uses_the_shipped_bundle(harness, tmp_path):
    root = tmp_path / "catalog-skills"
    (root / "lake-recipes" / "scripts").mkdir(parents=True)
    (root / "lake-recipes" / "SKILL.md").write_text(MD)
    (root / "lake-recipes" / "scripts" / "lake_hello.sh").write_text("#!/bin/sh\necho LAKE-SKILL-OK\n")
    (root / "broken").mkdir(); (root / "broken" / "SKILL.md").write_text("no frontmatter")
    counts = routes.seed_catalog_skills(harness.record, harness.store, root)
    assert counts == {"seeded": 1, "skipped": 0, "invalid": 1}
    row = next(r for r in harness.record.rows.values() if r.slug == "lake-recipes")
    assert row.scope == SkillScope.CATALOG and row.source == "seed" and row.bundle_ref.endswith("/v1.tar.gz")
    assert sk.unpack_bundle(harness.store.objects[f"{row.id}/v1.tar.gz"])["scripts/lake_hello.sh"].startswith("#!/bin/sh")
    assert routes.seed_catalog_skills(harness.record, harness.store, root) == {"seeded": 0, "skipped": 1, "invalid": 1}
    assert routes.seed_catalog_skills(harness.record, None, root) == {"seeded": 0, "skipped": 0, "invalid": 0}


def test_shipped_catalog_skills_are_valid_bundles():
    dirs = routes.read_catalog_skill_dirs()
    assert "lake-recipes" in dirs
    meta, files = sk.validate_bundle(dirs["lake-recipes"])
    assert meta.name == "Lake recipes" and "scripts/lake_hello.sh" in files
