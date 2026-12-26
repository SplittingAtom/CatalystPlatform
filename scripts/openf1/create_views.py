#!/usr/bin/env python
"""Create or update the gold analysis views f1.openf1.<name> from views/*.sql.

Usage: create_views.py

Each views/<name>.sql becomes view f1.openf1.<name>; its first `--` comment
line is the description. Re-running updates the SQL of views that exist.
Views read the bronze tables in f1.openf1_raw, so they work across seasons
only once a `season` filter is added — the 2026 load is the only season today.

Env: CATALYST_EMAIL / CATALYST_PASSWORD, optional CATALYST_API.
"""
import sys
from pathlib import Path

import requests

from ingest import API, log, login

CATALOG, NAMESPACE = "f1", "openf1"
VIEWS_DIR = Path(__file__).parent / "views"
TAGS = ["f1", "openf1"]


def existing_views(headers: dict) -> dict[str, str]:
    r = requests.get(
        f"{API}/views",
        params={"catalog": CATALOG, "namespace": NAMESPACE, "limit": 1000},
        headers=headers, timeout=60,
    )
    r.raise_for_status()
    body = r.json()
    items = body.get("views", body.get("items", body)) if isinstance(body, dict) else body
    return {v["name"]: v["id"] for v in items}


def main() -> int:
    headers = {"Authorization": f"Bearer {login()}"}
    current = existing_views(headers)
    failures = 0
    for path in sorted(VIEWS_DIR.glob("*.sql")):
        text = path.read_text()
        first = text.splitlines()[0]
        description = first.lstrip("- ").strip() if first.startswith("--") else None
        name = path.stem
        if name in current:
            r = requests.put(
                f"{API}/views/{current[name]}",
                json={"sql": text, "description": description, "tags": TAGS,
                      "change_reason": "create_views.py refresh"},
                headers=headers, timeout=60,
            )
        else:
            r = requests.post(
                f"{API}/views",
                json={"name": name, "catalog": CATALOG, "namespace": NAMESPACE, "sql": text,
                      "description": description, "visibility": "public", "tags": TAGS},
                headers=headers, timeout=60,
            )
        if r.status_code >= 400:
            failures += 1
            log(f"FAILED {name}: HTTP {r.status_code} {r.text[:300]}")
        else:
            log(f"{'updated' if name in current else 'created'} {CATALOG}.{NAMESPACE}.{name}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
