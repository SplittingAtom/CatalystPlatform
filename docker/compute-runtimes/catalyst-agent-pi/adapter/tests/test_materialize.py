"""Wake-time materializer (spec fc2ee8af, ticket 45224610): the control plane pushes the
effective agent set + settings; the adapter writes them under the PV's .pi/ tree,
idempotently, and reports keys only (never values)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from foundry_agent_adapter.materialize import (AGENTS_SUBDIR, MANIFEST_SUBPATH, SETTINGS_SUBPATH, SKILLS_MANIFEST_SUBPATH, SKILLS_SUBDIR,
                                               MaterializeError, materialize, parse_request)

AGENT_A = "---\nname: Lake Analyst\nmodel: catalyst/code\n---\nYou analyse the lake.\n"
AGENT_B = "---\nname: Steward\n---\nRead-only.\n"
ENV = {"OPENAI_API_KEY": "sk-x", "OPENAI_BASE_URL": "http://gw", "CATALYST_API_KEY": "", "HOME": "/home/workspace"}


def _req(**kw):
    body = {"agents": [{"slug": "lake-analyst", "content": AGENT_A}, {"slug": "steward", "content": AGENT_B}],
            "settings": {"default_model": "catalyst/code", "approval_mode": "ask-on-write"}}
    return parse_request({**body, **kw})


def test_materialize_writes_agents_and_settings_then_is_idempotent(tmp_path: Path):
    first = materialize(tmp_path, _req(), ENV)
    assert (tmp_path / AGENTS_SUBDIR / "lake-analyst.md").read_text() == AGENT_A
    assert (tmp_path / AGENTS_SUBDIR / "steward.md").read_text() == AGENT_B
    assert json.loads((tmp_path / SETTINGS_SUBPATH).read_text()) == {"default_model": "catalyst/code", "approval_mode": "ask-on-write"}
    assert first.agents_written == ("lake-analyst", "steward") and first.agents_unchanged == () and first.agents_removed == ()
    assert first.settings == "written"
    # names only, and only the ones actually present (CATALYST_API_KEY is blank, HOME is not system)
    assert first.env == ("OPENAI_BASE_URL", "OPENAI_API_KEY")
    second = materialize(tmp_path, _req(), ENV)
    assert second.agents_written == () and second.agents_unchanged == ("lake-analyst", "steward") and second.settings == "unchanged"
    assert second.as_dict() == {**second.as_dict(), "agents": {"written": [], "unchanged": ["lake-analyst", "steward"], "removed": []}}


def test_materialize_removes_agents_no_longer_in_the_set_but_leaves_foreign_files(tmp_path: Path):
    # files the user (or Pi) put in the agents dir before we ever ran are never ours to delete,
    # even when their names look like slugs
    (tmp_path / AGENTS_SUBDIR).mkdir(parents=True)
    (tmp_path / AGENTS_SUBDIR / "scratch.md").write_text("hand-made")
    materialize(tmp_path, _req(), ENV)
    (tmp_path / AGENTS_SUBDIR / "notes.txt").write_text("mine")
    manifest = json.loads((tmp_path / MANIFEST_SUBPATH).read_text())
    assert manifest["agents"] == ["lake-analyst", "steward"]
    report = materialize(tmp_path, parse_request({"agents": [{"slug": "steward", "content": AGENT_B}], "settings": {}}), ENV)
    assert report.agents_removed == ("lake-analyst",) and report.agents_unchanged == ("steward",)
    assert not (tmp_path / AGENTS_SUBDIR / "lake-analyst.md").exists()
    assert (tmp_path / AGENTS_SUBDIR / "notes.txt").read_text() == "mine"
    assert (tmp_path / AGENTS_SUBDIR / "scratch.md").read_text() == "hand-made"
    assert report.settings == "written" and json.loads((tmp_path / SETTINGS_SUBPATH).read_text()) == {}
    assert json.loads((tmp_path / MANIFEST_SUBPATH).read_text())["agents"] == ["steward"]


def test_materialize_survives_a_corrupt_manifest_and_a_user_deleted_file(tmp_path: Path):
    materialize(tmp_path, _req(), ENV)
    (tmp_path / MANIFEST_SUBPATH).write_text("{not json")
    (tmp_path / AGENTS_SUBDIR / "steward.md").unlink()  # the user removed it by hand: rewritten, not an error
    report = materialize(tmp_path, _req(), ENV)
    assert report.agents_written == ("steward",) and report.agents_unchanged == ("lake-analyst",) and report.agents_removed == ()


def test_slug_rule_matches_the_control_plane(tmp_path: Path):
    """The platform allows [a-z0-9][a-z0-9_-]{0,127}: a trailing dash or a 128-char slug must not
    make the pod reject the whole push (that would block every agent and the settings)."""
    long_slug = "a" * 128
    req = parse_request({"agents": [{"slug": "my-agent-", "content": "x"}, {"slug": long_slug, "content": "y"}], "settings": {}})
    report = materialize(tmp_path, req, ENV)
    assert report.agents_written == ("my-agent-", long_slug)


def test_concurrent_pushes_do_not_collide(tmp_path: Path):
    import threading
    errors = []

    def run():
        try:
            for _ in range(20):
                materialize(tmp_path, _req(), ENV)
        except Exception as e:  # pragma: no cover - failure path
            errors.append(e)

    threads = [threading.Thread(target=run) for _ in range(4)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert errors == []
    assert (tmp_path / AGENTS_SUBDIR / "lake-analyst.md").read_text() == AGENT_A
    assert not list((tmp_path / AGENTS_SUBDIR).glob("*.tmp*"))


def test_materialize_rewrites_changed_content(tmp_path: Path):
    materialize(tmp_path, _req(), ENV)
    changed = parse_request({"agents": [{"slug": "steward", "content": AGENT_B + "\nMore.\n"}], "settings": {}})
    report = materialize(tmp_path, changed, ENV)
    assert report.agents_written == ("steward",) and (tmp_path / AGENTS_SUBDIR / "steward.md").read_text().endswith("More.\n")


@pytest.mark.parametrize("body, msg", [
    ({"agents": [{"slug": "../x", "content": "a"}], "settings": {}}, "slug"),
    ({"agents": [{"slug": "Bad Slug", "content": "a"}], "settings": {}}, "slug"),
    ({"agents": [{"slug": "a" * 129, "content": "a"}], "settings": {}}, "slug"),
    ({"agents": [{"slug": "a/b", "content": "a"}], "settings": {}}, "slug"),
    ({"agents": [{"slug": "a", "content": "x" * 70_000}], "settings": {}}, "bytes"),
    ({"agents": [{"slug": "a", "content": "x"}, {"slug": "a", "content": "y"}], "settings": {}}, "duplicate"),
    ({"agents": [], "settings": {"api_key": "nope"}}, "settings key"),
    ({"agents": [], "settings": []}, "settings must be"),
    ({"agents": "nope", "settings": {}}, "agents must be"),
])
def test_parse_request_rejects_bad_input(body, msg):
    with pytest.raises(MaterializeError, match=msg):
        parse_request(body)


SKILL_MD = "---\nname: Lake SQL\ndescription: d\n---\nUse scripts/row_count.sh\n"


def test_materialize_writes_skill_bundles_with_executable_scripts_and_removes_dropped_ones(tmp_path: Path):
    req = parse_request({"agents": [], "settings": {}, "skills": [
        {"slug": "lake-sql", "files": {"SKILL.md": SKILL_MD, "scripts/row_count.sh": "#!/bin/sh\necho 42\n", "resources/notes.md": "n"}},
        {"slug": "other", "files": {"SKILL.md": SKILL_MD}},
    ]})
    first = materialize(tmp_path, req, ENV)
    root = tmp_path / SKILLS_SUBDIR
    assert (root / "lake-sql" / "SKILL.md").read_text() == SKILL_MD
    assert (root / "lake-sql" / "scripts" / "row_count.sh").stat().st_mode & 0o111  # executable
    assert first.skills_written == ("lake-sql", "other") and first.skills_removed == ()
    assert json.loads((tmp_path / SKILLS_MANIFEST_SUBPATH).read_text())["skills"] == ["lake-sql", "other"]
    # a user's hand-made skill survives; a dropped one we wrote is removed; a changed file is rewritten
    (root / "mine").mkdir(); (root / "mine" / "SKILL.md").write_text(SKILL_MD)
    second = materialize(tmp_path, parse_request({"agents": [], "settings": {}, "skills": [
        {"slug": "lake-sql", "files": {"SKILL.md": SKILL_MD, "scripts/row_count.sh": "#!/bin/sh\necho 43\n"}}]}), ENV)
    assert second.skills_written == ("lake-sql",) and second.skills_removed == ("other",)
    assert not (root / "other").exists() and (root / "mine" / "SKILL.md").exists()
    assert not (root / "lake-sql" / "resources").exists()  # files that left the bundle are gone too
    third = materialize(tmp_path, parse_request({"agents": [], "settings": {}, "skills": [
        {"slug": "lake-sql", "files": {"SKILL.md": SKILL_MD, "scripts/row_count.sh": "#!/bin/sh\necho 43\n"}}]}), ENV)
    assert third.skills_written == () and third.skills_unchanged == ("lake-sql",)


@pytest.mark.parametrize("body, msg", [
    ({"agents": [], "settings": {}, "skills": [{"slug": "../x", "files": {"SKILL.md": "x"}}]}, "slug"),
    ({"agents": [], "settings": {}, "skills": [{"slug": "ok", "files": {"SKILL.md": "x", "../evil.md": "x"}}]}, "path"),
    ({"agents": [], "settings": {}, "skills": [{"slug": "ok", "files": {"SKILL.md": "x", "scripts/../x": "x"}}]}, "path"),
    ({"agents": [], "settings": {}, "skills": [{"slug": "ok", "files": {}}]}, "SKILL.md"),
    ({"agents": [], "settings": {}, "skills": [{"slug": "ok", "files": {"SKILL.md": 1}}]}, "text"),
    ({"agents": [], "settings": {}, "skills": "nope"}, "skills must be"),
])
def test_parse_request_rejects_bad_skill_bundles(body, msg):
    with pytest.raises(MaterializeError, match=msg):
        parse_request(body)


# ---- D7: third-party MCP servers (570fa7aa) -------------------------------------------------
MCP_OK = {"notes": {"url": "https://mcp.example.com/mcp", "headers": {"Authorization": "Bearer ${CATALYST_MCP_TOKEN_AB12CD34}"},
                    "exposure": "hidden", "toolExposure": {"echo_read": "direct"}, "enabled": True, "description": "Notes"}}


def test_mcp_servers_parse_only_env_referenced_headers():
    req = _req(mcp=MCP_OK)
    assert req.mcp == {"notes": {"url": "https://mcp.example.com/mcp", "exposure": "hidden", "toolExposure": {"echo_read": "direct"},
                                 "enabled": True, "headers": {"Authorization": "Bearer ${CATALYST_MCP_TOKEN_AB12CD34}"}, "description": "Notes"}}
    assert _req().mcp is None and _req(mcp={}).mcp == {}
    for bad in ({"notes": {**MCP_OK["notes"], "headers": {"Authorization": "Bearer sk-literal-secret"}}},
                {"notes": {**MCP_OK["notes"], "url": "http://plain/mcp"}},
                {"bad name!": MCP_OK["notes"]},
                {"notes": {**MCP_OK["notes"], "exposure": "everything"}},
                {"notes": {**MCP_OK["notes"], "toolExposure": {"x": "nope"}}},
                ["list"]):
        with pytest.raises(MaterializeError):
            _req(mcp=bad)


def test_report_carries_mcp_names_only_when_written(tmp_path: Path):
    r = materialize(tmp_path, _req(), ENV)
    assert r.as_dict()["mcp"] is None


# ---- D11: memory files (acdd983d) --------------------------------------------------------------
from foundry_agent_adapter.materialize import MEMORY_MANIFEST_SUBPATH, MEMORY_SUBDIR, materialize_memory, parse_memory


def test_memory_entries_parse_with_path_rules():
    assert parse_memory(None) is None and parse_memory([]) == ()
    ok = parse_memory([{"path": "MEMORY.md", "content": "# m\n"}, {"path": "topics/project-x.md", "content": "x"}])
    assert [e.path for e in ok] == ["MEMORY.md", "topics/project-x.md"]
    for bad in ([{"path": "notes.md", "content": "x"}], [{"path": "topics/../x.md", "content": "x"}], [{"path": "topics/x.txt", "content": "x"}],
                [{"path": "MEMORY.md", "content": 1}], [{"path": "MEMORY.md", "content": "a"}, {"path": "MEMORY.md", "content": "b"}], {"path": "x"}):
        with pytest.raises(MaterializeError):
            parse_memory(bad)


def test_materialize_memory_writes_prunes_and_reports(tmp_path: Path):
    w, u, r = materialize_memory(tmp_path, parse_memory([{"path": "MEMORY.md", "content": "# m\n"}, {"path": "topics/a.md", "content": "a"}]))
    assert (w, u, r) == (["MEMORY.md", "topics/a.md"], [], [])
    assert (tmp_path / MEMORY_SUBDIR / "topics/a.md").read_text() == "a" and json.loads((tmp_path / MEMORY_MANIFEST_SUBPATH).read_text())["files"] == ["MEMORY.md", "topics/a.md"]
    (tmp_path / MEMORY_SUBDIR / "topics/mine.md").write_text("not ours")
    w, u, r = materialize_memory(tmp_path, parse_memory([{"path": "MEMORY.md", "content": "# m\n"}]))
    assert (w, u, r) == ([], ["MEMORY.md"], ["topics/a.md"]) and (tmp_path / MEMORY_SUBDIR / "topics/mine.md").exists()
    # the full materialize carries memory too, and leaves it alone when absent
    rep = materialize(tmp_path, _req(memory=[{"path": "topics/b.md", "content": "b"}]), ENV)
    assert rep.as_dict()["memory"] == {"written": ["topics/b.md"], "unchanged": [], "removed": ["MEMORY.md"]}
    rep2 = materialize(tmp_path, _req(), ENV)
    assert rep2.as_dict()["memory"] == {"written": [], "unchanged": [], "removed": []} and (tmp_path / MEMORY_SUBDIR / "topics/b.md").exists()


def test_materialize_memory_refuses_symlinked_targets(tmp_path: Path):
    import os
    root = tmp_path / MEMORY_SUBDIR; (root / "topics").mkdir(parents=True)
    outside = tmp_path.parent / "outside.md"; outside.write_text("x")
    os.symlink(outside, root / "MEMORY.md")
    with pytest.raises(OSError, match="escapes"):
        materialize_memory(tmp_path, parse_memory([{"path": "MEMORY.md", "content": "# m\n"}]))
    assert outside.read_text() == "x"


def test_materialize_accepts_anthropic_skill_layout_and_rejects_unsafe_paths(tmp_path: Path):
    req = parse_request({"agents": [], "settings": {}, "skills": [
        {"slug": "skill-creator", "files": {"SKILL.md": SKILL_MD, "LICENSE.txt": "Apache", "references/schemas.md": "#",
                                            "eval-viewer/viewer.html": "<p>", "scripts/__init__.py": ""}}]})
    materialize(tmp_path, req, ENV)
    root = tmp_path / SKILLS_SUBDIR / "skill-creator"
    assert (root / "references" / "schemas.md").read_text() == "#" and (root / "LICENSE.txt").exists() and (root / "scripts" / "__init__.py").exists()
    for bad in (".hidden/x", "../x", "a/b/c/d/e/f/g/h", "/abs"):
        with pytest.raises(MaterializeError):
            parse_request({"agents": [], "settings": {}, "skills": [{"slug": "s", "files": {"SKILL.md": SKILL_MD, bad: "x"}}]})


def test_scan_and_read_pod_authored_skills(tmp_path: Path):
    from foundry_agent_adapter.materialize import read_skill_dir, scan_skill_dirs, skill_digest
    materialize(tmp_path, parse_request({"agents": [], "settings": {}, "skills": [{"slug": "lake-sql", "files": {"SKILL.md": SKILL_MD}}]}), ENV)
    root = tmp_path / SKILLS_SUBDIR
    (root / "profile-table" / "scripts").mkdir(parents=True)
    (root / "profile-table" / "SKILL.md").write_text(SKILL_MD); (root / "profile-table" / "scripts" / "go.sh").write_text("#!/bin/sh")
    (root / "profile-table" / ".hidden").write_text("x")  # ignored
    (root / "broken").mkdir(); (root / "broken" / "notes.md").write_text("no SKILL.md")
    (root / "Bad Name").mkdir()
    listing = {e["slug"]: e for e in scan_skill_dirs(tmp_path)}
    assert listing["lake-sql"]["managed"] is True and listing["profile-table"]["managed"] is False
    assert listing["profile-table"]["files"] == 2 and listing["profile-table"]["digest"] == skill_digest({"SKILL.md": SKILL_MD, "scripts/go.sh": "#!/bin/sh"})
    assert "invalid" in listing["broken"] and "invalid skill slug" in listing["Bad Name"]["invalid"]
    assert read_skill_dir(tmp_path, "profile-table") == {"SKILL.md": SKILL_MD, "scripts/go.sh": "#!/bin/sh"}
    for bad in ("missing", "broken", "../x"):
        with pytest.raises(MaterializeError):
            read_skill_dir(tmp_path, bad)
    # the digest matches the control plane's bundle_digest contract (sha256 over sorted path\0content\0)
    import hashlib
    h = hashlib.sha256(); h.update(b"SKILL.md\0" + SKILL_MD.encode() + b"\0" + b"scripts/go.sh\0#!/bin/sh\0")
    assert skill_digest({"scripts/go.sh": "#!/bin/sh", "SKILL.md": SKILL_MD}) == h.hexdigest()


def test_an_unwritable_skill_dir_is_reported_not_fatal(tmp_path: Path):
    import os, stat
    if os.geteuid() == 0:
        pytest.skip("root ignores directory permissions")
    root = tmp_path / SKILLS_SUBDIR / "locked"
    root.mkdir(parents=True); (root / "SKILL.md").write_text("old")
    root.chmod(stat.S_IRUSR | stat.S_IXUSR)  # no write bit: the adapter cannot replace SKILL.md
    try:
        rep = materialize(tmp_path, parse_request({"agents": [], "settings": {}, "skills": [
            {"slug": "locked", "files": {"SKILL.md": SKILL_MD}}, {"slug": "fine", "files": {"SKILL.md": SKILL_MD}}]}), ENV)
    finally:
        root.chmod(stat.S_IRWXU)
    assert rep.skills_failed == ("locked",) and rep.skills_written == ("fine",)
    assert rep.as_dict()["skills"]["failed"] == ["locked"]

