"""Wake-time materializer (spec fc2ee8af, ticket 45224610): the control plane pushes the
effective agent set + settings; the adapter writes them under the PV's .pi/ tree,
idempotently, and reports keys only (never values)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from foundry_agent_adapter.materialize import (AGENTS_SUBDIR, SETTINGS_SUBPATH, MaterializeError,
                                               materialize, parse_request)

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
    materialize(tmp_path, _req(), ENV)
    (tmp_path / AGENTS_SUBDIR / "notes.txt").write_text("mine")
    report = materialize(tmp_path, parse_request({"agents": [{"slug": "steward", "content": AGENT_B}], "settings": {}}), ENV)
    assert report.agents_removed == ("lake-analyst",) and report.agents_unchanged == ("steward",)
    assert not (tmp_path / AGENTS_SUBDIR / "lake-analyst.md").exists()
    assert (tmp_path / AGENTS_SUBDIR / "notes.txt").read_text() == "mine"
    assert report.settings == "written" and json.loads((tmp_path / SETTINGS_SUBPATH).read_text()) == {}


def test_materialize_rewrites_changed_content(tmp_path: Path):
    materialize(tmp_path, _req(), ENV)
    changed = parse_request({"agents": [{"slug": "steward", "content": AGENT_B + "\nMore.\n"}], "settings": {}})
    report = materialize(tmp_path, changed, ENV)
    assert report.agents_written == ("steward",) and (tmp_path / AGENTS_SUBDIR / "steward.md").read_text().endswith("More.\n")


@pytest.mark.parametrize("body, msg", [
    ({"agents": [{"slug": "../x", "content": "a"}], "settings": {}}, "slug"),
    ({"agents": [{"slug": "Bad Slug", "content": "a"}], "settings": {}}, "slug"),
    ({"agents": [{"slug": "a", "content": "x" * 70_000}], "settings": {}}, "bytes"),
    ({"agents": [{"slug": "a", "content": "x"}, {"slug": "a", "content": "y"}], "settings": {}}, "duplicate"),
    ({"agents": [], "settings": {"api_key": "nope"}}, "settings key"),
    ({"agents": [], "settings": []}, "settings must be"),
    ({"agents": "nope", "settings": {}}, "agents must be"),
])
def test_parse_request_rejects_bad_input(body, msg):
    with pytest.raises(MaterializeError, match=msg):
        parse_request(body)
