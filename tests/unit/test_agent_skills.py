"""Skills (D6): SKILL.md parsing, bundle validation/packing, effective-set resolution."""

import pytest

from core.compute import agent_skills as sk

MD = "---\nname: Lake SQL recipes\ndescription: Reusable SQL for the lake\n---\nUse scripts/row_count.sh <table>.\n"


def test_parse_skill_md_requires_name_description_and_body():
    meta, body = sk.parse_skill_md(MD)
    assert meta.name == "Lake SQL recipes" and meta.description.startswith("Reusable") and body.startswith("Use scripts")
    for bad in ("no frontmatter", "---\nname: x\n---\n", "---\ndescription: d\n---\nbody", "---\nname: [\n---\nbody", "---\n- a\n---\nbody"):
        with pytest.raises(sk.SkillError):
            sk.parse_skill_md(bad)


def test_validate_bundle_paths_sizes_and_text_only():
    meta, files = sk.validate_bundle({"SKILL.md": MD, "scripts/row_count.sh": "#!/bin/sh\necho 42\n", "resources/notes.md": "# notes"})
    assert meta.name == "Lake SQL recipes" and sorted(files) == ["SKILL.md", "resources/notes.md", "scripts/row_count.sh"]
    # Anthropic's layout: any plain-named directory (references/, assets/, agents/…) and root files like LICENSE.txt
    _, anthropic = sk.validate_bundle({"SKILL.md": MD, "LICENSE.txt": "Apache", "references/schemas.md": "#", "assets/eval.html": "<p>",
                                       "agents/grader.md": "g", "eval-viewer/viewer.html": "<p>", "scripts/__init__.py": ""})
    assert "references/schemas.md" in anthropic and "LICENSE.txt" in anthropic
    for bad in ({"scripts/x.sh": "echo"}, {"SKILL.md": MD, "../x": "y"}, {"SKILL.md": MD, "scripts/../x": "y"},
                {"SKILL.md": MD, ".git/x": "y"}, {"SKILL.md": MD, "/etc/x": "y"}, {"SKILL.md": MD, "a/b/c/d/e/f/g/h": "y"},
                {"SKILL.md": MD, "scripts/x.sh": b"bytes"}, {"SKILL.md": MD, "scripts/big": "z" * (sk.MAX_FILE_BYTES + 1)},
                {}, {"SKILL.md": MD, **{f"scripts/f{i}": "x" for i in range(60)}}):
        with pytest.raises(sk.SkillError):
            sk.validate_bundle(bad)


def test_pack_and_unpack_round_trip_is_deterministic_and_marks_scripts_executable():
    files = {"SKILL.md": MD, "scripts/row_count.sh": "#!/bin/sh\necho 42\n"}
    blob = sk.pack_bundle(files)
    assert blob == sk.pack_bundle(dict(reversed(list(files.items()))))
    assert sk.unpack_bundle(blob) == files
    import io, tarfile
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        modes = {m.name: m.mode & 0o777 for m in tar.getmembers()}
    assert modes["scripts/row_count.sh"] == 0o755 and modes["SKILL.md"] == 0o644
    with pytest.raises(sk.SkillError):
        sk.unpack_bundle(b"not a tar")


def test_effective_skill_slugs_union_unless_exclusive():
    assert sk.effective_skill_slugs({"skills": ["b", "a"]}, ["c", "a"]) == ["a", "b", "c"]
    assert sk.effective_skill_slugs({"skills": ["b", "a"], "skills_mode": "exclusive"}, ["c"]) == ["a", "b"]
    assert sk.effective_skill_slugs(None, ["c", "Bad Slug", 7]) == ["c"]
    assert sk.effective_skill_slugs({"skills": "nope"}, []) == []


def test_default_enabled_flag_comes_from_catalyst_metadata():
    md = "---\nname: skill-creator\ndescription: d\nmetadata:\n  catalyst:\n    default_enabled: true\n---\nbody\n"
    assert sk.parse_skill_md(md)[0].default_enabled is True
    assert sk.parse_skill_md("---\nname: x\ndescription: d\ndefault-enabled: true\n---\nbody\n")[0].default_enabled is True
    assert sk.parse_skill_md(MD)[0].default_enabled is False
    assert sk.parse_skill_md("---\nname: x\ndescription: d\nmetadata:\n  catalyst:\n    default_enabled: yes-ish\n---\nbody\n")[0].default_enabled is False


def test_enabled_skill_slugs_unions_explicit_and_default_on_minus_opt_outs():
    from types import SimpleNamespace as R
    rows = [R(id="c1", scope="catalog", owner_ref=None, slug="skill-creator", frontmatter={"default_enabled": True}),
            R(id="c2", scope="catalog", owner_ref=None, slug="skill-creator", frontmatter={"default_enabled": True}),
            R(id="l1", scope="catalog", owner_ref=None, slug="lake-recipes", frontmatter={}),
            R(id="p1", scope="personal", owner_ref="u1", slug="mine", frontmatter={"default_enabled": False})]
    assert sk.enabled_skill_slugs(rows, [], []) == ["skill-creator"]          # default-on without any choice
    assert sk.enabled_skill_slugs(rows, ["l1"], None) == ["lake-recipes", "skill-creator"]
    assert sk.enabled_skill_slugs(rows, ["l1"], ["c1"]) == ["lake-recipes"]   # any version id of the family opts out
    assert sk.enabled_skill_slugs(rows, ["c2"], ["c1"]) == ["skill-creator"]  # an explicit enable wins over an opt-out
    assert sk.enabled_skill_slugs([], ["x"], ["y"]) == []


def test_bundle_digest_is_content_identity_independent_of_order():
    a = {"SKILL.md": MD, "scripts/x.sh": "echo"}
    b = {"scripts/x.sh": "echo", "SKILL.md": MD}
    assert sk.bundle_digest(a) == sk.bundle_digest(b) and len(sk.bundle_digest(a)) == 64
    assert sk.bundle_digest({**a, "scripts/x.sh": "echo 2"}) != sk.bundle_digest(a)
    assert sk.bundle_digest({"a": "bc"}) != sk.bundle_digest({"ab": "c"})  # path/content boundary is part of the identity

