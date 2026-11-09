#!/usr/bin/env python3
"""Foundry MCP end-to-end: deploy a Python application the way an agent would.

The flow the Foundry deploy skill prescribes, checked against what the app
actually serves (not only against Runtime status):

  list_workspaces / get_quota / list_containers  (pre-flight)
  create_workspace -> create_project -> write_project_files (v1: Flask app +
  requirements.txt) -> create_runtime type=application -> wait ready ->
  get_app_url -> GET the app: version 1 -> logs show the dependency install ->
  write_project_files (v2) -> app still serves v1 (commits are not live until
  deployed) -> deploy_runtime ref=main -> ready -> GET: version 2 ->
  list_deploys -> rollback_runtime -> GET: version 1 -> deploy of a bogus ref
  is refused and the app keeps serving -> delete_runtime confirm=true.

Runs inside the cluster (ship via scripts/mcp/foundry-e2e-deploy.sh):
  FOUNDRY_MCP_URL (default in-cluster foundry-mcp), API_URL (default http://api:8000),
  FOUNDRY_LOGIN_EMAIL/PASSWORD or FOUNDRY_API_KEY, E2E_SUFFIX (default utc stamp
  with seconds), E2E_CONTAINER (default python-app), E2E_READY_TIMEOUT (s, default
  480), E2E_SERVE_TIMEOUT (s, default 150), E2E_KEEP=1 keeps the Runtime.

Prints one `SUMMARY {json}` line last. Exit 0 = all steps passed, 1 = a step
failed (a transport failure mid-run counts as a failed step), 3 = no credential
or the MCP session could not be opened.
"""

from __future__ import annotations

import json
import os
import ssl
import sys
import time
from typing import Any, Callable

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from foundry_mcp_client import (DEFAULT_MCP_URL, Config, MCPError, Outcome, call, http,  # noqa: E402
                                list_tool_names, login, open_session)

APP_PORT = 8501
APP_TEMPLATE = '''import os

from flask import Flask, jsonify

VERSION = {version}
app = Flask(__name__)


@app.get("/")
def index():
    return jsonify(app="pyapp", version=VERSION)


@app.get("/healthz")
def healthz():
    return "ok", 200


if __name__ == "__main__":
    print(f"pyapp starting version={{VERSION}}", flush=True)
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "{port}")))
'''
REQUIREMENTS = "flask==3.0.3\n"
README = "# pyapp\n\nCreated by the Foundry MCP deploy end-to-end.\n"
NEEDED_TOOLS = ("list_workspaces", "get_quota", "list_containers", "create_workspace", "create_project",
                "write_project_files", "create_runtime", "get_runtime", "get_app_url", "get_runtime_logs",
                "deploy_runtime", "list_deploys", "rollback_runtime", "delete_runtime")
FINAL_STATES = ("ready", "running", "error", "failed")


class StepFailed(Exception):
    pass


def app_source(version: int) -> str:
    return APP_TEMPLATE.format(version=version, port=APP_PORT)


class Run:
    """Records PASS/FAIL steps; `must` aborts the run on a failed tool call."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.results: list[tuple[str, bool, str]] = []

    def step(self, name: str, ok: bool, detail: str = "") -> bool:
        self.results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)
        return ok

    def must(self, name: str, tool: str, args: dict, check: Callable[[Any], str | None] | None = None) -> Any:
        out = call(self.cfg, tool, args)
        if out.is_error:
            self.step(name, False, out.text[:400])
            raise StepFailed(f"{tool} failed")
        problem = check(out.structured) if check else None
        if problem:
            self.step(name, False, problem)
            raise StepFailed(f"{tool}: {problem}")
        self.step(name, True)
        return out.structured

    def failed(self) -> list[str]:
        return [n for n, ok, _ in self.results if not ok]


# ── helpers ─────────────────────────────────────────────────────────────────

def runtime_status(cfg: Config, ws: str, rid: str) -> tuple[str, dict]:
    out = call(cfg, "get_runtime", {"workspace_ref": ws, "runtime_id": rid})
    rt = ((out.structured or {}).get("runtime") or {}) if not out.is_error else {}
    return rt.get("status") or "", out.structured or {}


def wait_ready(cfg: Config, ws: str, rid: str, timeout: float, initial: str = "") -> str:
    """Poll get_runtime until a final state. A roll passes through starting/provisioning first."""
    time.sleep(15)
    deadline, status = time.time() + timeout, initial
    while time.time() < deadline:
        status, _ = runtime_status(cfg, ws, rid)
        print(f"    ... status {status or '?'}", flush=True)
        if status in FINAL_STATES:
            break
        time.sleep(10)
    return status or "unknown"


def fetch_app(url: str, bearer: str, timeout: float = 20) -> tuple[int, str]:
    """GET the app through its public URL with the caller's session (forward-auth accepts a Bearer)."""
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE  # cert coverage is not what this test checks
    try:
        return http("GET", url, {"Authorization": f"Bearer {bearer}", "Accept": "application/json"}, None, timeout, ctx)[::2]
    except Exception as exc:  # noqa: BLE001 — connection-level failure is a result here
        return 0, f"{type(exc).__name__}: {exc}"


def served_version(url: str, bearer: str) -> tuple[int | None, str]:
    status, body = fetch_app(url, bearer)
    if status != 200:
        return None, f"HTTP {status} {body[:160]}"
    try:
        return int(json.loads(body).get("version")), body[:120]
    except (ValueError, TypeError, AttributeError):
        return None, f"HTTP 200 but not the app's JSON: {body[:160]}"


def wait_served(url: str, bearer: str, want: int, timeout: float) -> tuple[bool, str]:
    """Poll the app until it serves `want` (a roll can briefly keep answering from the old pod)."""
    deadline, last = time.time() + timeout, ""
    while time.time() < deadline:
        got, last = served_version(url, bearer)
        if got == want:
            return True, last
        time.sleep(5)
    return False, last


def same_commit(short: str, full: str) -> bool:
    return bool(short) and bool(full) and (full.startswith(short) or short.startswith(full))


def pick_container(rows: list[dict], want: str) -> dict | None:
    for c in rows:
        label = f"{c.get('slug') or ''} {c.get('name') or ''}".lower()
        if want in label and "application" in (c.get("supported_types") or []) and c.get("status", "ready") == "ready":
            return c
    return None


def crash_detail(cfg: Config, ws: str, rid: str) -> str:
    _, detail = runtime_status(cfg, ws, rid)
    health = detail.get("health") or {}
    logs = call(cfg, "get_runtime_logs", {"workspace_ref": ws, "runtime_id": rid, "tail": 40})
    tail = (logs.structured or {}).get("logs", "") if not logs.is_error else logs.text
    return json.dumps({"status_message": (detail.get("runtime") or {}).get("status_message"),
                       "health": health, "log_tail": tail[-800:]})[:1200]


# ── the flow ────────────────────────────────────────────────────────────────

def preflight(run: Run, cfg: Config, ws_slug: str) -> None:
    names = list_tool_names(cfg)
    missing = [t for t in NEEDED_TOOLS if t not in names]
    run.step(f"tools/list has the deploy tools ({len(names)} tools)", not missing, ", ".join(missing))
    if missing:
        raise StepFailed("tools missing")
    run.must("list_workspaces answers (caller has a Foundry identity)", "list_workspaces", {},
             lambda s: None if isinstance((s or {}).get("workspaces"), list) else f"unexpected {s}")
    quota = run.must("get_quota answers", "get_quota", {"workspace_ref": ws_slug},
                     lambda s: None if isinstance(s, dict) else "no quota")
    app_quota = (quota.get("quota") or quota).get("application") if isinstance(quota, dict) else None
    remaining = (app_quota or {}).get("remaining") if isinstance(app_quota, dict) else None
    run.step("application quota has room", remaining is None or remaining > 0, json.dumps(app_quota)[:200])


def create_project_with_app(run: Run, ws: str, project: str) -> str:
    run.must("create_workspace", "create_workspace", {"name": ws},
             lambda s: None if (s or {}).get("workspace", {}).get("ref") == ws else f"unexpected {s}")
    run.must("create_project", "create_project",
             {"workspace_ref": ws, "name": project, "description": "Foundry MCP deploy e2e"},
             lambda s: None if (s or {}).get("project", {}).get("ref") == project else f"unexpected {s}")
    w1 = run.must("write_project_files v1 (app.py, requirements.txt, README.md) = one commit", "write_project_files",
                  {"workspace_ref": ws, "project_ref": project, "message": "e2e: pyapp v1",
                   "files": [{"path": "app.py", "content": app_source(1)},
                             {"path": "requirements.txt", "content": REQUIREMENTS},
                             {"path": "README.md", "content": README}]},
                  lambda s: None if (s or {}).get("commit_sha") and len((s or {}).get("files", [])) == 3 else f"{s}")
    return w1["commit_sha"]


def provision(run: Run, cfg: Config, ws: str, project: str, summary: dict) -> str:
    containers = run.must("list_containers", "list_containers", {"workspace_ref": ws})
    rows = (containers or {}).get("containers") or []
    c = pick_container(rows, os.environ.get("E2E_CONTAINER", "python-app"))
    run.step("a ready application Container matches E2E_CONTAINER", c is not None, "" if c else json.dumps(rows)[:300])
    if c is None:
        raise StepFailed("no container")
    created = run.must("create_runtime type=application", "create_runtime",
                       {"workspace_ref": ws, "project_ref": project, "name": "pyapp", "label": "web",
                        "type": "application", "container_id": c["id"], "subdomain": ws,
                        "app_command": "foundry-app-run -- python app.py", "app_port": APP_PORT,
                        "app_health_path": "/healthz"},
                       lambda s: None if (s or {}).get("runtime", {}).get("id") else f"unexpected {s}")
    rid = created["runtime"]["id"]
    summary["runtime_id"] = rid
    ready_timeout = float(os.environ.get("E2E_READY_TIMEOUT", "480"))
    status = wait_ready(cfg, ws, rid, ready_timeout, created["runtime"].get("status") or "")
    summary["status"] = status
    ok = run.step("Runtime becomes ready (first start installs requirements.txt)", status in ("ready", "running"),
                  f"final status {status}" if status in ("ready", "running") else crash_detail(cfg, ws, rid))
    if not ok:
        raise StepFailed("runtime not ready")
    return rid


def verify_v1(run: Run, cfg: Config, ws: str, rid: str, bearer: str, serve_timeout: float) -> str:
    app = run.must("get_app_url (verified once ready)", "get_app_url", {"workspace_ref": ws, "runtime_id": rid},
                   lambda s: None if (s or {}).get("url", "").startswith(f"https://{ws}.") and (s or {}).get("verified") is True
                   else f"url {s}")
    url = app["url"]
    ok, detail = wait_served(url, bearer, 1, serve_timeout)
    run.step("app URL serves version 1 (through Traefik + forward-auth with the caller's session)", ok, detail)
    logs = call(cfg, "get_runtime_logs", {"workspace_ref": ws, "runtime_id": rid, "tail": 200})
    text = (logs.structured or {}).get("logs", "") if not logs.is_error else ""
    run.step("logs show the dependency install and the app start",
             (not logs.is_error) and "requirements.txt" in text and "version=1" in text,
             logs.text[:200] if logs.is_error else text[-300:].replace("\n", " | "))
    return url


def update_and_redeploy(run: Run, cfg: Config, ws: str, project: str, rid: str, url: str, bearer: str,
                        sha_v1: str, serve_timeout: float, ready_timeout: float) -> None:
    base = {"workspace_ref": ws, "runtime_id": rid}
    w2 = run.must("write_project_files v2 (app.py updated)", "write_project_files",
                  {"workspace_ref": ws, "project_ref": project, "message": "e2e: pyapp v2",
                   "files": [{"path": "app.py", "content": app_source(2)}]},
                  lambda s: None if (s or {}).get("commit_sha") else f"{s}")
    sha_v2 = w2["commit_sha"]
    got, detail = served_version(url, bearer)
    run.step("a committed change is NOT live until deployed (still version 1)", got == 1, detail)

    run.must("deploy_runtime ref=main reports the v2 commit", "deploy_runtime", {**base, "ref": "main"},
             lambda s: None if same_commit((s or {}).get("commit_sha", ""), sha_v2) else f"sha {s}")
    status = wait_ready(cfg, ws, rid, ready_timeout)
    run.step("Runtime ready after the deploy roll", status in ("ready", "running"),
             f"status {status}" if status in ("ready", "running") else crash_detail(cfg, ws, rid))
    ok, detail = wait_served(url, bearer, 2, serve_timeout)
    run.step("app URL serves version 2 after redeploy", ok, detail)
    run.must("list_deploys: newest = v2, with the provisioned commit as baseline (note provision)", "list_deploys", base,
             lambda s: None if (s or {}).get("deploys") and same_commit(s["deploys"][0].get("sha", ""), sha_v2)
             and any(d.get("note") == "provision" and same_commit(d.get("sha", ""), sha_v1) for d in s["deploys"])
             else f"{s}")

    run.must("rollback_runtime restores v1", "rollback_runtime", base,
             lambda s: None if same_commit((s or {}).get("commit_sha", ""), sha_v1) else f"sha {s}")
    status = wait_ready(cfg, ws, rid, ready_timeout)
    run.step("Runtime ready after rollback", status in ("ready", "running"),
             f"status {status}" if status in ("ready", "running") else crash_detail(cfg, ws, rid))
    ok, detail = wait_served(url, bearer, 1, serve_timeout)
    run.step("app URL serves version 1 after rollback", ok, detail)

    bogus = call(cfg, "deploy_runtime", {**base, "ref": "no-such-branch"})
    run.step("deploy_runtime of a missing ref is refused with compute's message", bogus.is_error, bogus.text[:200])
    time.sleep(10)
    status, _ = runtime_status(cfg, ws, rid)
    got, detail = served_version(url, bearer)
    run.step("a refused deploy leaves the app running v1", status in ("ready", "running") and got == 1,
             f"status {status}; {detail}")


def teardown(run: Run, cfg: Config, ws: str, rid: str, summary: dict) -> None:
    base = {"workspace_ref": ws, "runtime_id": rid}
    run.must("delete_runtime confirm=true", "delete_runtime", {**base, "confirm": True},
             lambda s: None if (s or {}).get("deleted") is True else f"{s}")
    gone = call(cfg, "get_runtime", base)
    run.step("get_runtime after delete is not found", gone.is_error and "404" in gone.text, gone.text[:160])
    summary["runtime_id"] = None


def main() -> int:
    env = os.environ.get
    timeout = float(env("E2E_TIMEOUT", "90"))
    api_url = env("API_URL", "http://api:8000")
    bearer = ""
    if env("FOUNDRY_API_KEY"):
        auth = {"X-API-Key": env("FOUNDRY_API_KEY")}
        bearer = env("FOUNDRY_API_KEY")
    elif env("FOUNDRY_LOGIN_EMAIL") and env("FOUNDRY_LOGIN_PASSWORD"):
        bearer = login(api_url, env("FOUNDRY_LOGIN_EMAIL"), env("FOUNDRY_LOGIN_PASSWORD"), timeout)
        auth = {"Authorization": f"Bearer {bearer}"}
    else:
        print("no credential (FOUNDRY_API_KEY or FOUNDRY_LOGIN_EMAIL/PASSWORD)", file=sys.stderr)
        return 3
    cfg = open_session(Config(env("FOUNDRY_MCP_URL", DEFAULT_MCP_URL), auth, timeout, client_name="foundry-e2e-deploy"))
    suffix = env("E2E_SUFFIX") or time.strftime("%d%H%M%S", time.gmtime())
    ws, project = f"mcp-e2e-{suffix}", "pyapp"
    ready_timeout, serve_timeout = float(env("E2E_READY_TIMEOUT", "480")), float(env("E2E_SERVE_TIMEOUT", "150"))
    run = Run(cfg)
    summary: dict[str, Any] = {"workspace": ws, "project": project, "runtime_id": None, "status": None}
    try:
        preflight(run, cfg, ws)
        sha_v1 = create_project_with_app(run, ws, project)
        rid = provision(run, cfg, ws, project, summary)
        url = verify_v1(run, cfg, ws, rid, bearer, serve_timeout)
        summary["url"] = url
        update_and_redeploy(run, cfg, ws, project, rid, url, bearer, sha_v1, serve_timeout, ready_timeout)
        if env("E2E_KEEP") != "1":
            teardown(run, cfg, ws, rid, summary)
    except StepFailed as exc:
        print(f"ABORT: {exc}", file=sys.stderr)
    except MCPError as exc:
        print(f"TRANSPORT: {exc}", file=sys.stderr)
        run.step("transport", False, str(exc)[:300])
    finally:
        if summary["runtime_id"] and env("E2E_KEEP") != "1":
            out = call(cfg, "delete_runtime", {"workspace_ref": ws, "runtime_id": summary["runtime_id"], "confirm": True})
            run.step("cleanup: delete_runtime", not out.is_error, out.text[:160])
        failed = run.failed()
        print("SUMMARY " + json.dumps({**summary, "passed": len(run.results) - len(failed), "failed": failed}), flush=True)
    return 1 if run.failed() else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except MCPError as exc:
        print(f"TRANSPORT: {exc}", file=sys.stderr)
        sys.exit(3)
