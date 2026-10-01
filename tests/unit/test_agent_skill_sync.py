"""Pod-authored skills → the record: new personal skills (enabled for the owner), new versions of
the owner's own skills, and skipped catalog/shared slugs."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from core.compute import agent_sessions as sess
from core.compute import agent_skills as sk
from models.agents import AgentSettings, Principal, Scope, Skill, SkillScope
from services.compute import agent_skill_sync as sync
from services.compute import agent_skills_routes as routes
from tests.unit.test_agent_skills_routes import _Record, _Store

NOW = datetime.now(timezone.utc)
MD = "---\nname: Profile table\ndescription: d\n---\nProfile it.\n"
MD2 = MD + "More.\n"
USER = uuid4()
SCOPE = Scope(workspace_ref="acme", principal=Principal(user_id=USER))


class _Settings:
    def __init__(self): self.settings_rows = {}
    def get_user_settings(self, uid, ws): return self.settings_rows.get((uid, ws))
    def upsert_user_settings(self, uid, ws, s): self.settings_rows[(uid, ws)] = s; return s


class _Rec(_Record, _Settings):
    def __init__(self): _Record.__init__(self); _Settings.__init__(self)


def _pod(skills: dict[str, dict[str, str]], managed: set[str] = frozenset()):
    """A fake pod: GET /skills/authored lists, GET /skills/authored/<slug> returns files."""
    calls = []
    async def pod_request(client, method, url, *, json_body=None):
        calls.append(url)
        if url.endswith("/skills/authored"):
            return {"skills": [{"slug": s, "managed": s in managed, "digest": sk.bundle_digest(f), "files": len(f)} for s, f in skills.items()]
                    + [{"slug": "broken", "managed": False, "invalid": "skill 'broken' has no SKILL.md"}]}
        slug = url.rsplit("/", 1)[1]
        if slug not in skills:
            raise sess.PodError(404, "no skill directory")
        return {"slug": slug, "digest": sk.bundle_digest(skills[slug]), "files": skills[slug]}
    return pod_request, calls


@pytest.fixture
def env(monkeypatch):
    record, store = _Rec(), _Store()
    monkeypatch.setattr(routes, "get_skill_store", lambda: store)
    return SimpleNamespace(record=record, store=store, monkeypatch=monkeypatch)


async def test_new_pod_skill_becomes_a_personal_skill_enabled_for_the_owner(env):
    pod, calls = _pod({"profile-table": {"SKILL.md": MD, "scripts/go.sh": "#!/bin/sh"}})
    env.monkeypatch.setattr(sess, "pod_request", pod)
    report = await sync.sync_pod_skills(env.record, env.store, SCOPE, USER, object(), "http://pod")
    assert report.created == ("profile-table",) and report.updated == () and ("broken", "skill 'broken' has no SKILL.md") in report.skipped
    row = next(r for r in env.record.rows.values() if r.slug == "profile-table")
    assert row.scope == SkillScope.PERSONAL and row.owner_ref == str(USER) and row.source == "agent" and row.version == 1
    assert row.frontmatter["digest"] == sk.bundle_digest({"SKILL.md": MD, "scripts/go.sh": "#!/bin/sh"}) and row.bundle_ref
    assert env.record.rows[row.id].bundle_ref and sk.unpack_bundle(env.store.objects[f"{row.id}/v1.tar.gz"])["scripts/go.sh"] == "#!/bin/sh"
    assert env.record.get_user_settings(USER, None).enabled_skills == [row.id]
    assert "saved to your skills: profile-table" in report.notice()
    # a second sync with the same content changes nothing (digest match, files never fetched again)
    before = len(calls)
    again = await sync.sync_pod_skills(env.record, env.store, SCOPE, USER, object(), "http://pod")
    assert not again.changed and calls[before:] == ["http://pod/skills/authored"]


async def test_an_edited_personal_skill_becomes_a_new_version(env):
    pod, _ = _pod({"profile-table": {"SKILL.md": MD}})
    env.monkeypatch.setattr(sess, "pod_request", pod)
    await sync.sync_pod_skills(env.record, env.store, SCOPE, USER, object(), "http://pod")
    pod2, _ = _pod({"profile-table": {"SKILL.md": MD2}}, managed={"profile-table"})
    env.monkeypatch.setattr(sess, "pod_request", pod2)
    report = await sync.sync_pod_skills(env.record, env.store, SCOPE, USER, object(), "http://pod")
    assert report.updated == ("profile-table",) and report.created == ()
    versions = sorted(r.version for r in env.record.rows.values() if r.slug == "profile-table")
    assert versions == [1, 2] and "new version of your skill: profile-table" in report.notice()
    assert len(env.record.get_user_settings(USER, None).enabled_skills) == 1  # enabling happened once, at v1


async def test_catalog_and_shared_slugs_are_never_overwritten(env):
    cat = Scope(workspace_ref="catalog", principal=Principal(user_id=UUID(int=0)))
    env.record.create_skill(cat, skill_scope=SkillScope.CATALOG, slug="lake-recipes", frontmatter={"name": "Lake", "digest": sk.bundle_digest({"SKILL.md": MD})}, bundle_ref="r", source="seed")
    env.record.create_skill(SCOPE, skill_scope=SkillScope.WORKSPACE, slug="shared", frontmatter={"name": "S", "digest": "x"}, bundle_ref="r")
    # the managed, untouched catalog copy is silent; an edited catalog copy and an edited shared copy are skipped with a reason
    pod, _ = _pod({"lake-recipes": {"SKILL.md": MD2}, "shared": {"SKILL.md": MD}, "untouched": {"SKILL.md": MD}}, managed={"shared"})
    env.monkeypatch.setattr(sess, "pod_request", pod)
    report = await sync.sync_pod_skills(env.record, env.store, SCOPE, USER, object(), "http://pod")
    assert report.created == ("untouched",)
    reasons = dict(report.skipped)
    assert "catalog skill" in reasons["lake-recipes"] and "workspace skill" in reasons["shared"]
    assert not any(r.slug in ("lake-recipes", "shared") and r.scope == SkillScope.PERSONAL for r in env.record.rows.values())


async def test_unreachable_pod_raises_and_missing_store_skips(env):
    async def down(client, method, url, *, json_body=None): raise sess.PodError(502, "agent pod unreachable")
    env.monkeypatch.setattr(sess, "pod_request", down)
    with pytest.raises(sess.PodError):
        await sync.sync_pod_skills(env.record, env.store, SCOPE, USER, object(), "http://pod")
    pod, _ = _pod({"x": {"SKILL.md": MD}})
    env.monkeypatch.setattr(sess, "pod_request", pod)
    report = await sync.sync_pod_skills(env.record, None, SCOPE, USER, object(), "http://pod")
    assert report.created == () and dict(report.skipped)["x"] == "skill bundle store is not configured"
    assert sync.SyncReport().notice() is None and sync.SyncReport(created=("a",)).as_dict()["created"] == ["a"]


async def test_a_slug_whose_family_was_deprecated_is_recreated_as_the_next_version(env):
    pod, _ = _pod({"row-counter": {"SKILL.md": MD}})
    env.monkeypatch.setattr(sess, "pod_request", pod)
    await sync.sync_pod_skills(env.record, env.store, SCOPE, USER, object(), "http://pod")
    v1 = next(r for r in env.record.rows.values() if r.slug == "row-counter")
    env.record.deprecate_skill(SCOPE, v1.id)
    report = await sync.sync_pod_skills(env.record, env.store, SCOPE, USER, object(), "http://pod")
    assert report.created == ("row-counter",)
    live = [r for r in env.record.rows.values() if r.slug == "row-counter" and r.deprecated_at is None]
    assert [r.version for r in live] == [2]

