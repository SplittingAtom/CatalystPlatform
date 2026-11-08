"""Forgejo cleanup for the Foundry MCP end-to-end runs: delete the e2e repo, then the org.

Runs inside the workspaces-bff pod (it has FORGEJO_URL + FORGEJO_ADMIN_TOKEN):
    python3 foundry_e2e_cleanup.py <org> [<repo> ...]
No MCP tool deletes a workspace or Project, so the runner calls this after a run.
Exit 0 when everything is gone (404 counts as gone), 1 otherwise.
"""

from __future__ import annotations

import os
import sys
import urllib.error
import urllib.request


def delete(base: str, token: str, path: str) -> int:
    req = urllib.request.Request(f"{base}/api/v1{path}", method="DELETE",
                                 headers={"Authorization": f"token {token}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    base, token = os.environ.get("FORGEJO_URL", "").rstrip("/"), os.environ.get("FORGEJO_ADMIN_TOKEN", "")
    if not base or not token:
        print("FORGEJO_URL / FORGEJO_ADMIN_TOKEN missing", file=sys.stderr)
        return 2
    org, repos = argv[1], argv[2:]
    ok = True
    for repo in repos:
        status = delete(base, token, f"/repos/{org}/{repo}")
        ok &= status in (204, 404)
        print(f"DELETE /repos/{org}/{repo} -> {status}")
    status = delete(base, token, f"/orgs/{org}")
    ok &= status in (204, 404)
    print(f"DELETE /orgs/{org} -> {status}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
