#!/usr/bin/env python
"""Run pipeline for every spec in specs.json; continue on failure; write ledger."""
import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import pipeline

SCRATCH = Path(__file__).parent
LEDGER = SCRATCH / "ledger.json"


def main() -> None:
    specs = json.loads((SCRATCH / "specs.json").read_text())
    ledger = json.loads(LEDGER.read_text()) if LEDGER.exists() else {}
    for spec in specs:
        t = spec["table"]
        if ledger.get(t, {}).get("status") == "ok":
            print(f"=== SKIP {t} (already done) ===", flush=True)
            continue
        print(f"=== RUN {t} ({spec['slug']}) ===", flush=True)
        try:
            pipeline.run(spec)
            ledger[t] = {"status": "ok", "slug": spec["slug"], "entity": spec["entity"]}
        except Exception as e:
            traceback.print_exc()
            ledger[t] = {"status": "fail", "slug": spec["slug"], "error": str(e)[:500]}
        LEDGER.write_text(json.dumps(ledger, indent=2))
    ok = sum(1 for v in ledger.values() if v["status"] == "ok")
    print(f"=== DONE: {ok} ok / {len(ledger)} attempted ===", flush=True)


if __name__ == "__main__":
    main()
