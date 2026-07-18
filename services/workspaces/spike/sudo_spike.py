#!/usr/bin/env python3
"""Sudo impersonation spike — validates the headless-Forgejo BFF pattern.

One admin token + per-request `Sudo: <username>` impersonation, with Forgejo
as the permission-enforcement point. Exercises every endpoint the v1 portal
needs as an impersonated NON-admin user and prints a PASS/FAIL matrix.

Run (from a host that can reach the in-cluster service):
    FORGEJO_URL=http://<forgejo-http-cluster-ip>:3000 \
    FORGEJO_ADMIN_TOKEN=<admin PAT, scope all> \
    python3 sudo_spike.py

The /api/v1 surface is intentionally NOT exposed on git.atom — the BFF talks
to the cluster service, exactly like this script does.

Findings from the run are written up in FINDINGS.md (committed next to this).
"""

import json
import os
import sys
import time

import requests

BASE = os.environ["FORGEJO_URL"].rstrip("/") + "/api/v1"
ADMIN_TOKEN = os.environ["FORGEJO_ADMIN_TOKEN"]
SUFFIX = os.environ.get("SPIKE_SUFFIX", str(int(time.time()))[-6:])

ALICE = f"ws-alice-{SUFFIX}"
BOB = f"ws-bob-{SUFFIX}"
ORG = f"ws-org-{SUFFIX}"
REPO = "spike-repo"

RESULTS = []


def call(method, path, sudo=None, expect=(200, 201, 204), label=None, **kwargs):
    """Fire one API call, record PASS/FAIL against expected status codes."""
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"token {ADMIN_TOKEN}"
    if sudo:
        headers["Sudo"] = sudo
    resp = requests.request(method, BASE + path, headers=headers, timeout=30, **kwargs)
    ok = resp.status_code in expect
    RESULTS.append((ok, label or f"{method} {path}", sudo or "-", resp.status_code, expect))
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {method:6s} {path}  sudo={sudo or '-':<18s} -> {resp.status_code} (want {expect})")
    return resp


def section(title):
    print(f"\n=== {title} ===")


def main():
    section("setup: users (admin API, no sudo)")
    for user in (ALICE, BOB):
        call("POST", "/admin/users", label=f"create {user}", json={
            "username": user, "email": f"{user}@spike.local",
            "password": "Spike-Passw0rd-123", "must_change_password": False,
        })

    section("ac-1: org/repo CRUD as impersonated alice")
    call("POST", "/orgs", sudo=ALICE, json={"username": ORG})
    call("GET", f"/orgs/{ORG}", sudo=ALICE)
    call("PATCH", f"/orgs/{ORG}", sudo=ALICE, json={"description": "spike org"})
    call("POST", f"/orgs/{ORG}/repos", sudo=ALICE, json={
        "name": REPO, "auto_init": True, "private": True, "default_branch": "main",
    })
    call("GET", f"/repos/{ORG}/{REPO}", sudo=ALICE)
    call("PATCH", f"/repos/{ORG}/{REPO}", sudo=ALICE, json={"description": "spike repo"})

    section("ac-1: contents / trees / raw as alice")
    call("POST", f"/repos/{ORG}/{REPO}/contents/hello.txt", sudo=ALICE, json={
        "content": "aGVsbG8gd29ybGQK", "message": "add hello.txt",
    })
    call("PUT", f"/repos/{ORG}/{REPO}/contents/hello.txt", sudo=ALICE, json={
        "content": "aGVsbG8gYWdhaW4K", "message": "update hello.txt",
        "sha": sha_of(ALICE, "hello.txt"),
    })
    call("GET", f"/repos/{ORG}/{REPO}/contents/hello.txt", sudo=ALICE)
    main_sha = branch_sha(ALICE, "main")
    call("GET", f"/repos/{ORG}/{REPO}/git/trees/{main_sha}", sudo=ALICE, params={"recursive": "true"})
    call("GET", f"/repos/{ORG}/{REPO}/raw/hello.txt", sudo=ALICE)

    section("ac-1: commits / diffs as alice")
    call("GET", f"/repos/{ORG}/{REPO}/commits", sudo=ALICE)
    call("GET", f"/repos/{ORG}/{REPO}/git/commits/{main_sha}.diff", sudo=ALICE,
         label="commit diff (.diff)")

    section("ac-1: branches / tags / releases as alice")
    call("POST", f"/repos/{ORG}/{REPO}/branches", sudo=ALICE, json={
        "new_branch_name": "feature", "old_ref_name": "main",
    })
    call("GET", f"/repos/{ORG}/{REPO}/branches", sudo=ALICE)
    call("POST", f"/repos/{ORG}/{REPO}/tags", sudo=ALICE, json={
        "tag_name": "v0.1.0", "target": "main", "message": "spike tag",
    })
    call("GET", f"/repos/{ORG}/{REPO}/tags", sudo=ALICE)
    call("POST", f"/repos/{ORG}/{REPO}/releases", sudo=ALICE, json={
        "tag_name": "v0.1.0", "name": "spike release", "body": "notes",
    })
    call("GET", f"/repos/{ORG}/{REPO}/releases", sudo=ALICE)

    section("ac-2: PR create/list/diff/merge as alice")
    call("POST", f"/repos/{ORG}/{REPO}/contents/feature.txt", sudo=ALICE, json={
        "content": "ZmVhdHVyZQo=", "message": "feature work", "branch": "feature",
    })
    pr = call("POST", f"/repos/{ORG}/{REPO}/pulls", sudo=ALICE, json={
        "head": "feature", "base": "main", "title": "spike PR",
    }).json()
    num = pr.get("number")
    call("GET", f"/repos/{ORG}/{REPO}/pulls", sudo=ALICE)
    call("GET", f"/repos/{ORG}/{REPO}/pulls/{num}.diff", sudo=ALICE, label="PR diff (.diff)")
    call("POST", f"/repos/{ORG}/{REPO}/pulls/{num}/merge", sudo=ALICE, json={"Do": "merge"})

    section("ac-3: Actions endpoints as alice")
    call("GET", f"/repos/{ORG}/{REPO}/actions/tasks", sudo=ALICE)
    # runs/jobs/logs — availability probed; a live runner exercises real logs
    call("GET", f"/repos/{ORG}/{REPO}/actions/runs", sudo=ALICE, expect=(200, 404),
         label="actions runs list (probe)")
    if os.environ.get("SPIKE_WITH_RUNNER"):
        actions_with_runner()

    section("ac-4: permission enforcement — alice must NOT see bob's private repo")
    call("POST", "/user/repos", sudo=BOB, json={
        "name": "bob-private", "auto_init": True, "private": True,
    })
    call("GET", f"/repos/{BOB}/bob-private", sudo=ALICE, expect=(404,),
         label="alice reads bob's private repo (expect 404)")
    call("GET", f"/repos/{BOB}/bob-private/contents/README.md", sudo=ALICE, expect=(404,),
         label="alice reads bob's private file (expect 404)")

    section("bonus: token/key provisioning paths (feeds the identity ticket)")
    call("POST", f"/users/{ALICE}/tokens", expect=(201, 403, 422),
         label="admin TOKEN creates alice PAT (probe)", json={
             "name": f"spike-{SUFFIX}", "scopes": ["read:repository"],
         })
    call("POST", f"/admin/users/{ALICE}/keys", label="admin adds SSH key for alice", json={
        "title": "spike-key",
        "key": os.environ.get("SPIKE_PUBKEY", "").strip() or DUMMY_KEY,
    })

    if os.environ.get("SPIKE_KEEP"):
        print("\nSPIKE_KEEP set — leaving spike users/org in place")
    else:
        cleanup()

    failed = [r for r in RESULTS if not r[0]]
    print(f"\n==== {len(RESULTS) - len(failed)}/{len(RESULTS)} passed ====")
    for _, label, sudo, status, expect in failed:
        print(f"  FAIL: {label} (sudo={sudo}) -> {status}, wanted {expect}")
    sys.exit(1 if failed else 0)


DUMMY_KEY = ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA5pR8sy5rlq9VmXTGYWuGVoh0hx7oHc"
             "F1qkzHAyU9pW spike-dummy")


def sha_of(sudo, path):
    resp = requests.get(f"{BASE}/repos/{ORG}/{REPO}/contents/{path}",
                        headers={"Authorization": f"token {ADMIN_TOKEN}", "Sudo": sudo}, timeout=30)
    return resp.json().get("sha", "")


def branch_sha(sudo, branch):
    resp = requests.get(f"{BASE}/repos/{ORG}/{REPO}/branches/{branch}",
                        headers={"Authorization": f"token {ADMIN_TOKEN}", "Sudo": sudo}, timeout=30)
    return resp.json().get("commit", {}).get("id", "")


def actions_with_runner():
    """Push a workflow, wait for the (externally registered) runner to run it,
    then retrieve logs through the API as the impersonated user."""
    call("POST", f"/repos/{ORG}/{REPO}/contents/.forgejo/workflows/smoke.yml", sudo=ALICE,
         label="push workflow file", json={
             "content": WORKFLOW_B64, "message": "add smoke workflow",
         })
    task = None
    for _ in range(36):
        time.sleep(5)
        resp = requests.get(f"{BASE}/repos/{ORG}/{REPO}/actions/tasks",
                            headers={"Authorization": f"token {ADMIN_TOKEN}", "Sudo": ALICE}, timeout=30)
        entries = resp.json().get("workflow_runs", []) if resp.ok else []
        done = [t for t in entries if t.get("status") in ("success", "failure")]
        if done:
            task = done[0]
            break
    ok = bool(task) and task.get("status") == "success"
    RESULTS.append((ok, "workflow executed by runner", ALICE, task.get("status") if task else "timeout", ("success",)))
    print(f"[{'PASS' if ok else 'FAIL'}] workflow run status: {task.get('status') if task else 'timeout'}")
    if task:
        run_id = task.get("id")
        call("GET", f"/repos/{ORG}/{REPO}/actions/runs/{run_id}/jobs", sudo=ALICE,
             expect=(200, 404), label="run jobs (probe)")
        call("GET", f"/repos/{ORG}/{REPO}/actions/jobs/{run_id}/logs", sudo=ALICE,
             expect=(200, 404), label="job logs (probe)")


import base64  # noqa: E402

WORKFLOW_B64 = base64.b64encode(b"""on: [push]
jobs:
  smoke:
    runs-on: docker
    steps:
      - run: echo spike-ok
""").decode()


def cleanup():
    section("cleanup")
    call("DELETE", f"/repos/{ORG}/{REPO}", sudo=ALICE, expect=(204,))
    call("DELETE", f"/orgs/{ORG}", sudo=ALICE, expect=(204,))
    call("DELETE", f"/repos/{BOB}/bob-private", sudo=BOB, expect=(204,))
    for user in (ALICE, BOB):
        call("DELETE", f"/admin/users/{user}", expect=(204,), params={"purge": "true"},
             label=f"delete {user}")


if __name__ == "__main__":
    main()
