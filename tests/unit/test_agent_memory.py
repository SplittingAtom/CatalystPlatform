"""D11 memory files: path rules, the 200-line index cap with a clear error, and the remember transformation."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from core.compute import agent_memory as mem

NOW = datetime(2026, 10, 1, tzinfo=timezone.utc)


def test_paths_are_index_or_topic_files_only():
    assert mem.validate_path("MEMORY.md") == "MEMORY.md" and mem.validate_path("topics/project-x.md") == "topics/project-x.md"
    for bad in ("", "notes.md", "topics/../x.md", "topics/x.txt", "/MEMORY.md", "topics/sub/x.md", "topics/.hidden.md"):
        with pytest.raises(mem.MemoryValidationError):
            mem.validate_path(bad)


def test_index_cap_is_enforced_with_a_clear_message():
    ok = "\n".join(f"- line {i}" for i in range(200)) + "\n"
    assert mem.validate_content("MEMORY.md", ok) == ok and mem.index_line_count(ok) == 200
    too_many = ok + "- line 200\n"
    with pytest.raises(mem.MemoryValidationError) as ei:
        mem.validate_content("MEMORY.md", too_many)
    assert "201 lines" in str(ei.value) and "capped at 200" in str(ei.value) and "topic file" in str(ei.value)
    # topic files have the byte limit only
    mem.validate_content("topics/t.md", "x\n" * 1000)
    with pytest.raises(mem.MemoryValidationError, match="bytes"):
        mem.validate_content("topics/t.md", "x" * (mem.MAX_FILE_BYTES + 1))
    with pytest.raises(mem.MemoryValidationError, match="NUL"):
        mem.validate_content("MEMORY.md", "a\x00b")


def test_remember_appends_an_index_line_and_writes_a_typed_topic():
    index, topic = mem.remember("", "project", "Lake perf run", "p95 is 1 s after the metrics fix.", now=NOW)
    assert index.path == "MEMORY.md" and index.content == "# Memory\n\n- [Lake perf run](topics/project-lake-perf-run.md) — p95 is 1 s after the metrics fix.\n"
    assert topic.path == "topics/project-lake-perf-run.md"
    assert topic.content.startswith("---\ntype: project\ntitle: Lake perf run\ncreated: 2026-10-01\n---\n\np95 is 1 s")
    # same title again: index unchanged, topic gets a dated section
    index2, topic2 = mem.remember(index.content, "project", "Lake perf run", "Now 0.8 s.", now=NOW, existing_topic=topic.content)
    assert index2.content == index.content and topic2.content.endswith("\n## 2026-10-01\n\nNow 0.8 s.\n")
    with pytest.raises(mem.MemoryValidationError, match="type must be"):
        mem.remember("", "secret", "t", "b")
    with pytest.raises(mem.MemoryValidationError, match="title"):
        mem.remember("", "user", "", "b")


def test_remember_refuses_when_the_index_is_full():
    full = "\n".join(f"- [n{i}](topics/user-n{i}.md) — x" for i in range(200)) + "\n"
    with pytest.raises(mem.MemoryValidationError, match="capped at 200"):
        mem.remember(full, "user", "One more", "body")


def test_bounded_drops_bad_paths_and_puts_the_index_first():
    out = mem.bounded([mem.MemoryEntry("topics/z.md", "z"), mem.MemoryEntry("../evil", "e"), mem.MemoryEntry("MEMORY.md", "i")])
    assert [e.path for e in out] == ["MEMORY.md", "topics/z.md"]


def test_review_fixes_line_separators_title_control_chars_escaping_and_slug_collisions():
    # every separator counts as a line (a CR-only index cannot dodge the cap)
    assert mem.index_line_count("a\rb\rc") == 3 and mem.index_line_count("a\u2028b") == 2
    with pytest.raises(mem.MemoryValidationError, match="capped at 200"):
        mem.validate_content("MEMORY.md", "x\r" * 201)
    # titles are single lines; brackets cannot forge index entries
    with pytest.raises(mem.MemoryValidationError, match="single line"):
        mem.validate_note("user", "a\n---\ntype: x", "b")
    idx, _ = mem.remember("", "user", "x](evil) [y", "b")
    assert "- [x\\](evil) \\[y](topics/user-x-evil-y.md)" in idx.content
    # non-Latin titles do not all collapse onto one topic file
    assert mem.topic_path("user", "日本語") != mem.topic_path("user", "中文") and mem.topic_path("user", "日本語").startswith("topics/user-note-")
