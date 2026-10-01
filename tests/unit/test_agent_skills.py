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
    for bad in ({"scripts/x.sh": "echo"}, {"SKILL.md": MD, "../x": "y"}, {"SKILL.md": MD, "scripts/../x": "y"},
                {"SKILL.md": MD, "bin/x": "y"}, {"SKILL.md": MD, "scripts/x.sh": b"bytes"}, {"SKILL.md": MD, "scripts/big": "z" * (sk.MAX_FILE_BYTES + 1)},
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
