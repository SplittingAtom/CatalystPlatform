"""Check-level gate over MCP conformance results (CAT-223).

The conformance CLI's own --expected-failures works per scenario, which would
hide regressions in a scenario's other checks (server-stateless has ~30). This
gate reads every scenario's checks.json and:

  * scores the scenarios the revision requires (requirements/<revision>.yaml
    shipped with the pinned CLI) plus the ones this server holds itself to
    anyway (`enforce:` in the baseline, e.g. header validation, which upstream
    marks pending only because the reference fixture cannot pass it);
  * fails on any failing check not listed in mcp/conformance/expected-failures.yaml;
  * fails on a listed check that now passes (stale baseline: remove it);
  * reports not-scored scenarios (extensions, pending) without failing.

    python3 scripts/mcp/conformance_gate.py --revision 2026-07-28 \
        --results /tmp/conf-2026-07-28 --requirements <cli>/requirements \
        [--write-baseline]   # regenerate the revision's entries from these results (review the diff!)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "mcp" / "conformance" / "expected-failures.yaml"
# SKIPPED is not passing: a required check that silently skips must be baselined.
PASSING = {"SUCCESS", "INFO"}
TIMESTAMP = re.compile(r"-\d{4}-\d{2}-\d{2}T[\d-]+Z$")
# A `fixture` entry is only honoured while the failure still says the fixture
# is missing, so a blanket reason can never hide a real defect.
FIXTURE_MESSAGE = re.compile(r'unknown tool "test_|Not testable|Resource not found|Tool \'json_schema_2020_12_tool\' not found')


def scenario_of(result_dir: Path) -> str:
    """'server-server-stateless-2026-10-18T20-51-52-270Z' -> 'server-stateless'."""
    name = TIMESTAMP.sub("", result_dir.name)
    return name.removeprefix("server-")


def load_results(results: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for checks_file in sorted(results.glob("*/checks.json")):
        scenario = scenario_of(checks_file.parent)
        if scenario in out:
            raise SystemExit(f"duplicate results for scenario {scenario} under {results}")
        out[scenario] = json.loads(checks_file.read_text())
    if not out:
        raise SystemExit(f"no checks.json under {results}")
    return out


def failures(checks: list[dict]) -> set[str]:
    return {c["id"] for c in checks if c.get("status") not in PASSING}


def fixture_failure_proven(checks: list[dict], check_id: str) -> bool:
    return all(FIXTURE_MESSAGE.search(c.get("errorMessage") or "")
               for c in checks if c["id"] == check_id and c.get("status") not in PASSING)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--revision", required=True)
    parser.add_argument("--results", required=True, type=Path)
    parser.add_argument("--requirements", required=True, type=Path)
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args(argv)

    required = yaml.safe_load((args.requirements / f"{args.revision}.yaml").read_text())
    baseline_doc = (yaml.safe_load(args.baseline.read_text()) if args.baseline.exists() else {}) or {}
    scored = set(required["server"]) | set((baseline_doc.get("enforce") or {}).get(args.revision, []))
    results = load_results(args.results)
    allowed = {(e["scenario"], e["check"]): e for e in baseline_doc.get(args.revision, [])}

    missing = sorted(scored - set(results))
    missing += sorted(f"{s} (no checks recorded)" for s in scored & set(results) if not results[s])
    unknown = sorted(f"{s} / {c}" for (s, c) in allowed
                     if s not in results or c not in {chk["id"] for chk in results[s]})
    unexpected, stale, expected, not_scored = [], [], 0, []
    for scenario, checks in sorted(results.items()):
        failed = failures(checks)
        if scenario not in scored:
            if failed:
                not_scored.append(f"{scenario}: {len(failed)} failing (not scored)")
            continue
        for check in sorted(failed):
            entry = allowed.get((scenario, check))
            if entry is None:
                unexpected.append(f"{scenario} / {check}")
            elif entry["category"] == "fixture" and not fixture_failure_proven(checks, check):
                unexpected.append(f"{scenario} / {check} (baselined as fixture, but the failure is not a missing fixture)")
            else:
                expected += 1
        ids = {c["id"] for c in checks}
        for (s, check) in allowed:
            if s == scenario and check in ids and check not in failed:
                stale.append(f"{scenario} / {check}")

    if args.write_baseline:
        print("--write-baseline: listing current failures; add category/reason by hand", file=sys.stderr)
        for scenario, checks in sorted(results.items()):
            if scenario in scored:
                for check in sorted(failures(checks)):
                    print(f"  - {{scenario: {scenario}, check: {check}, category: ?, reason: ?}}")
        return 0

    passed_checks = sum(1 for s, cs in results.items() if s in scored for c in cs if c.get("status") in PASSING)
    print(f"[{args.revision}] gated scenarios: {len(scored)} (required + enforce), {len(scored) - len(missing)} run; "
          f"passing checks: {passed_checks}; expected failures: {expected}")
    for line in not_scored:
        print(f"  info: {line}")
    ok = True
    for label, items in (("MISSING required scenario", missing), ("UNEXPECTED failure", unexpected),
                         ("STALE baseline entry (now passes; remove it)", stale),
                         ("UNKNOWN baseline entry (no such scenario/check in the results)", unknown)):
        for item in items:
            print(f"  {label}: {item}")
            ok = False
    print("  result:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
