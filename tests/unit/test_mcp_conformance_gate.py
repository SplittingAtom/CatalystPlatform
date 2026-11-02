"""CAT-223: the check-level conformance gate (scripts/mcp/conformance_gate.py)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "mcp"))
import conformance_gate  # noqa: E402

REV = "2026-07-28"


def _results(root: Path, scenarios: dict[str, list[dict]]) -> Path:
    for name, checks in scenarios.items():
        d = root / "results" / f"server-{name}-2026-10-18T20-51-52-270Z"
        d.mkdir(parents=True)
        (d / "checks.json").write_text(json.dumps(checks))
    return root / "results"


def _requirements(root: Path, server: list[str]) -> Path:
    d = root / "requirements"
    d.mkdir()
    (d / f"{REV}.yaml").write_text(yaml.safe_dump({"server": server, "client": [], "not_scored": []}))
    return d


def _baseline(root: Path, entries: list[dict], enforce: list[str] | None = None) -> Path:
    p = root / "baseline.yaml"
    p.write_text(yaml.safe_dump({"enforce": {REV: enforce or []}, REV: entries}))
    return p


def _run(tmp_path, scenarios, required, entries, enforce=None, capsys=None):
    rc = conformance_gate.main([
        "--revision", REV,
        "--results", str(_results(tmp_path, scenarios)),
        "--requirements", str(_requirements(tmp_path, required)),
        "--baseline", str(_baseline(tmp_path, entries, enforce)),
    ])
    return rc, (capsys.readouterr().out if capsys else "")


OK = {"id": "a", "status": "SUCCESS"}
FIXTURE_FAIL = {"id": "t", "status": "FAILURE", "errorMessage": 'Failed: unknown tool "test_simple_text"'}


def test_all_passing_is_green(tmp_path, capsys):
    rc, out = _run(tmp_path, {"tools-list": [OK]}, ["tools-list"], [], capsys=capsys)
    assert rc == 0 and "PASS" in out


def test_unlisted_failure_fails(tmp_path, capsys):
    rc, out = _run(tmp_path, {"tools-list": [OK, {"id": "b", "status": "FAILURE"}]}, ["tools-list"], [], capsys=capsys)
    assert rc == 1 and "UNEXPECTED failure: tools-list / b" in out


def test_skipped_required_check_fails_unless_listed(tmp_path, capsys):
    rc, out = _run(tmp_path, {"caching": [{"id": "s", "status": "SKIPPED"}]}, ["caching"], [], capsys=capsys)
    assert rc == 1 and "caching / s" in out


def test_listed_failure_passes_and_stale_entry_fails(tmp_path, capsys):
    entry = {"scenario": "prompts-list", "check": "p", "category": "design", "reason": "no prompts"}
    rc, _ = _run(tmp_path / "a", {"prompts-list": [{"id": "p", "status": "FAILURE"}]}, ["prompts-list"], [entry])
    assert rc == 0
    rc, out = _run(tmp_path / "b", {"prompts-list": [{"id": "p", "status": "SUCCESS"}]}, ["prompts-list"], [entry], capsys=capsys)
    assert rc == 1 and "STALE" in out


def test_unknown_baseline_entry_fails(tmp_path, capsys):
    entry = {"scenario": "tools-list", "check": "typo", "category": "design", "reason": "x"}
    rc, out = _run(tmp_path, {"tools-list": [OK]}, ["tools-list"], [entry], capsys=capsys)
    assert rc == 1 and "UNKNOWN baseline entry" in out and "tools-list / typo" in out


def test_fixture_entry_must_still_be_a_missing_fixture(tmp_path, capsys):
    entry = {"scenario": "tools-call-simple-text", "check": "t", "category": "fixture", "reason": "needs test tool"}
    rc, _ = _run(tmp_path / "a", {"tools-call-simple-text": [FIXTURE_FAIL]}, ["tools-call-simple-text"], [entry])
    assert rc == 0
    real = {"id": "t", "status": "FAILURE", "errorMessage": "wrong content type"}
    rc, out = _run(tmp_path / "b", {"tools-call-simple-text": [real]}, ["tools-call-simple-text"], [entry], capsys=capsys)
    assert rc == 1 and "not a missing fixture" in out


def test_missing_or_empty_required_scenario_fails(tmp_path, capsys):
    rc, out = _run(tmp_path / "a", {"tools-list": [OK]}, ["tools-list", "ping"], [], capsys=capsys)
    assert rc == 1 and "MISSING required scenario: ping" in out
    rc, out = _run(tmp_path / "b", {"tools-list": [OK], "ping": []}, ["tools-list", "ping"], [], capsys=capsys)
    assert rc == 1 and "ping (no checks recorded)" in out


def test_enforce_gates_a_scenario_outside_the_requirement_set(tmp_path, capsys):
    scenarios = {"http-header-validation": [{"id": "h", "status": "FAILURE"}]}
    rc, _ = _run(tmp_path / "a", scenarios, [], [])
    assert rc == 0  # informational without enforce
    rc, out = _run(tmp_path / "b", scenarios, [], [], enforce=["http-header-validation"], capsys=capsys)
    assert rc == 1 and "http-header-validation / h" in out


def test_duplicate_results_for_one_scenario_are_rejected(tmp_path):
    root = tmp_path / "results"
    for stamp in ("2026-10-18T20-51-52-270Z", "2026-10-18T21-00-00-000Z"):
        d = root / f"server-ping-{stamp}"
        d.mkdir(parents=True)
        (d / "checks.json").write_text(json.dumps([OK]))
    with pytest.raises(SystemExit, match="duplicate"):
        conformance_gate.load_results(root)


def test_committed_baseline_is_well_formed():
    doc = yaml.safe_load(conformance_gate.BASELINE.read_text())
    for rev in ("2026-07-28", "2025-11-25"):
        assert doc["enforce"][rev]
        for e in doc[rev]:
            assert e["category"] in ("fixture", "design"), e
            assert e["reason"] and e["reason"] != "?", e
