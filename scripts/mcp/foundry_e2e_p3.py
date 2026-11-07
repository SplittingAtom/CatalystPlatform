#!/usr/bin/env python3
"""Foundry MCP Phase 3 live end-to-end: an external agent's full flow.

create_workspace -> create_project -> write_project_files (create, then update +
delete) -> create_runtime type=application -> wait until ready -> logs, plus one
negative (create_project in a workspace the caller is not a member of).

Runs inside the cluster like foundry_probe.py (ship via stdin):

  scripts/mcp/foundry-probe.sh is for suites; for this script use
  ssh compute1 'sudo kubectl exec -i -n catalyst deploy/api -- env FOUNDRY_LOGIN_EMAIL=.. \
      FOUNDRY_LOGIN_PASSWORD=.. python3 -' < scripts/mcp/foundry_e2e_p3.py

Environment: FOUNDRY_MCP_URL, API_URL, FOUNDRY_LOGIN_EMAIL/PASSWORD or FOUNDRY_API_KEY,
E2E_SUFFIX (default: utc stamp), E2E_CONTAINER (Container name to match, default python-app),
E2E_NONMEMBER_WS (default ml-lab), E2E_KEEP=1 to skip deleting the Runtime,
E2E_READY_TIMEOUT (seconds, default 480). E2E_PHASE4=1 adds the workload lifecycle
tools (deploy_runtime, list_deploys, rollback_runtime, update_runtime, upgrade_runtime,
delete_runtime); E2E_FOREIGN_WS + E2E_FOREIGN_RID name a teammate's Runtime for the
non-owner refusal checks.

Prints one JSON summary line at the end (prefixed SUMMARY ) with the ids the operator
needs for Forgejo cleanup (org + repo are NOT deleted here: no tool deletes them).
Exit 0 = every step passed, 1 = a step failed, 3 = transport/usage.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, replace
from typing import Any

DEFAULT_URL = "http://foundry-mcp.catalyst.svc.cluster.local:8820/mcp"
PROTOCOL = "2025-11-25"
APP_PORT = 8501

APP_V1 = '''from http.server import BaseHTTPRequestHandler, HTTPServer
import os

BODY = b"hello from the Foundry MCP e2e v1\\n"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(BODY)

    def log_message(self, *args):
        pass


HTTPServer(("0.0.0.0", int(os.environ.get("PORT", "%d"))), Handler).serve_forever()
''' % APP_PORT

APP_V2 = APP_V1.replace("e2e v1", "e2e v2")
README = "# hello-app\n\nCreated by the Foundry MCP Phase 3 end-to-end.\n"


class E2EError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    url: str
    auth: dict
    timeout: float
    session_id: str | None = None


@dataclass(frozen=True)
class Outcome:
    is_error: bool
    text: str
    structured: Any


def http(method: str, url: str, headers: dict, body: dict | None, timeout: float):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode("utf-8", "replace")


def login(api_url: str, email: str, password: str, timeout: float) -> str:
    status, _, text = http("POST", f"{api_url.rstrip('/')}/auth/login",
                           {"Content-Type": "application/json"}, {"email": email, "password": password}, timeout)
    try:
        return json.loads(text)["access_token"]
    except (json.JSONDecodeError, KeyError, TypeError):
        raise E2EError(f"login failed ({status}): {text[:300]!r}") from None


def parse_sse(text: str) -> list:
    msgs = []
    for block in text.split("\n\n"):
        data = "\n".join(line[5:].lstrip() for line in block.splitlines() if line.startswith("data:"))
        if data:
            try:
                msgs.append(json.loads(data))
            except json.JSONDecodeError:
                pass
    return msgs


def rpc(cfg: Config, method: str, params: dict, notify: bool = False):
    req_id = uuid.uuid4().hex[:12]
    body = {"jsonrpc": "2.0", "method": method, "params": params, **({} if notify else {"id": req_id})}
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "MCP-Protocol-Version": PROTOCOL, **cfg.auth}
    if cfg.session_id:
        headers["Mcp-Session-Id"] = cfg.session_id
    status, hdrs, text = http("POST", cfg.url, headers, body, cfg.timeout)
    if notify:
        return None, hdrs
    if status >= 400 and not text.strip():
        raise E2EError(f"{method}: HTTP {status}")
    try:
        msgs = [json.loads(text)] if text.lstrip().startswith("{") else parse_sse(text)
    except json.JSONDecodeError:
        raise E2EError(f"{method}: unparseable response ({status}): {text[:300]!r}") from None
    for m in msgs:
        if m.get("id") == req_id:
            return m, hdrs
    raise E2EError(f"{method}: no response for request ({status}): {text[:300]!r}")


def open_session(cfg: Config) -> Config:
    init = {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "foundry-e2e-p3", "version": "1"}}
    msg, hdrs = rpc(cfg, "initialize", init)
    if "error" in msg:
        raise E2EError(f"initialize failed: {json.dumps(msg['error'])[:300]}")
    sess = replace(cfg, session_id=hdrs.get("mcp-session-id") or hdrs.get("Mcp-Session-Id"))
    rpc(sess, "notifications/initialized", {}, notify=True)
    return sess


def list_tool_names(cfg: Config) -> list[str]:
    msg, _ = rpc(cfg, "tools/list", {})
    if "error" in msg:
        raise E2EError(f"tools/list failed: {json.dumps(msg['error'])[:300]}")
    return sorted(t["name"] for t in msg["result"].get("tools", []))


def call(cfg: Config, name: str, args: dict) -> Outcome:
    msg, _ = rpc(cfg, "tools/call", {"name": name, "arguments": args})
    if "error" in msg:
        return Outcome(True, json.dumps(msg["error"]), None)
    res = msg.get("result", {})
    texts = [b.get("text", "") for b in res.get("content", []) if isinstance(b, dict) and b.get("type") == "text"]
    return Outcome(bool(res.get("isError")), "\n".join(texts), res.get("structuredContent"))


# ── steps ───────────────────────────────────────────────────────────────────

class Run:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.results: list[tuple[str, bool, str]] = []

    def step(self, name: str, ok: bool, detail: str = "") -> bool:
        self.results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)
        return ok

    def must(self, name: str, tool: str, args: dict, check=None) -> Any:
        out = call(self.cfg, tool, args)
        if out.is_error:
            self.step(name, False, out.text[:400])
            raise E2EError(f"{tool} failed")
        problem = check(out.structured) if check else None
        if problem:
            self.step(name, False, problem)
            raise E2EError(f"{tool}: {problem}")
        self.step(name, True)
        return out.structured

    def refused(self, name: str, tool: str, args: dict, status: int) -> None:
        out = call(self.cfg, tool, args)
        ok = out.is_error and (f'"status_code": {status}' in out.text or f"status {status}" in out.text
                               or f" {status} " in out.text or f"{status}" in out.text)
        self.step(name, ok, out.text[:300] if not ok else f"refused with {status}")


def find_container(containers: list[dict], want: str) -> dict | None:
    """The ready Container whose slug or name contains ``want`` and supports applications."""
    for c in containers:
        label = f"{c.get('slug') or ''} {c.get('name') or ''}".lower()
        types = c.get("supported_types") or []
        if want in label and "application" in types and c.get("status", "ready") == "ready":
            return c
    return None


def wait_ready(cfg: Config, ws: str, rid: str, timeout: float) -> str:
    """Poll get_runtime until ready (a roll passes through starting/provisioning)."""
    time.sleep(15)
    deadline, status = time.time() + timeout, ""
    while time.time() < deadline:
        out = call(cfg, "get_runtime", {"workspace_ref": ws, "runtime_id": rid})
        status = ((out.structured or {}).get("runtime") or {}).get("status") if not out.is_error else status
        if status in ("ready", "running", "error", "failed"):
            break
        time.sleep(10)
    return status or "unknown"


def _same_commit(short: str, full: str) -> bool:
    return bool(short) and bool(full) and (full.startswith(short) or short.startswith(full))


def phase4(run: "Run", cfg: Config, ws: str, rid: str, sha_v1: str, sha_v2: str, summary: dict) -> None:
    """Workload lifecycle: deploy, history, rollback, update, upgrade, delete."""
    env = os.environ.get
    base = {"workspace_ref": ws, "runtime_id": rid}
    ready_timeout = float(env("E2E_READY_TIMEOUT", "480"))
    d1 = run.must("deploy_runtime ref=main (picks up the v2 commit)", "deploy_runtime", {**base, "ref": "main"},
                  lambda s: None if _same_commit((s or {}).get("commit_sha", ""), sha_v2) else f"sha {s}")
    run.step("Runtime ready again after the deploy roll", wait_ready(cfg, ws, rid, ready_timeout) in ("ready", "running"))
    run.must("deploy_runtime ref=<v1 sha>", "deploy_runtime", {**base, "ref": sha_v1[:12]},
             lambda s: None if _same_commit((s or {}).get("commit_sha", ""), sha_v1) else f"sha {s}")
    run.must("list_deploys shows 2 deploys", "list_deploys", base,
             lambda s: None if (s or {}).get("count") == 2 else f"count {s}")
    run.must("rollback_runtime (defaults to the previous deploy = v2)", "rollback_runtime", base,
             lambda s: None if _same_commit((s or {}).get("commit_sha", ""), sha_v2) else f"sha {s}")
    run.must("list_deploys shows 3 deploys, newest a rollback", "list_deploys", base,
             lambda s: None if (s or {}).get("count") == 3 and (s["deploys"][0].get("note") == "rollback") else f"{s}")
    run.step("Runtime ready again after rollback", wait_ready(cfg, ws, rid, ready_timeout) in ("ready", "running"))
    out = call(cfg, "delete_runtime", base)
    run.step("delete_runtime without confirm is refused locally", out.is_error and "confirm" in out.text, out.text[:200])
    run.must("update_runtime (port 8502, new command, memory 1024)", "update_runtime",
             {**base, "app_command": "foundry-app-run -- env PORT=8502 python app.py", "app_port": 8502,
              "app_health_path": "/", "memory_mb": 1024},
             lambda s: None if (s or {}).get("rolled") is True else f"rolled {s}")
    run.step("Runtime ready again after update", wait_ready(cfg, ws, rid, ready_timeout) in ("ready", "running"))
    up = call(cfg, "upgrade_runtime", base)
    run.step("upgrade_runtime (active Container version, or 409 when none exists)",
             (not up.is_error) or "no Container version" in up.text, up.text[:200])
    if env("E2E_FOREIGN_WS") and env("E2E_FOREIGN_RID"):
        foreign = {"workspace_ref": env("E2E_FOREIGN_WS"), "runtime_id": env("E2E_FOREIGN_RID")}
        # Compute's own 403 ("not your runtime"), not the MCP gate's 404. No
        # non-owner delete attempt: compute's DELETE also honours share admins.
        for tool, args in (("deploy_runtime", {**foreign, "ref": "main"}),
                           ("update_runtime", {**foreign, "memory_mb": 1024})):
            out = call(cfg, tool, args)
            run.step(f"non-owner {tool} is refused by compute (403)",
                     out.is_error and '"status_code": 403' in out.text, out.text[:160])
    run.must("delete_runtime confirm=true", "delete_runtime", {**base, "confirm": True},
             lambda s: None if (s or {}).get("deleted") is True else f"{s}")
    gone = call(cfg, "get_runtime", base)
    run.step("get_runtime after delete is not found", gone.is_error and "404" in gone.text, gone.text[:160])
    summary["runtime_id"] = None  # already deleted; skip the compute cleanup


def main() -> int:
    env = os.environ.get
    timeout = float(env("E2E_TIMEOUT", "60"))
    api_url = env("API_URL", "http://api:8000")
    if env("FOUNDRY_API_KEY"):
        auth = {"X-API-Key": env("FOUNDRY_API_KEY")}
    elif env("FOUNDRY_LOGIN_EMAIL") and env("FOUNDRY_LOGIN_PASSWORD"):
        auth = {"Authorization": f"Bearer {login(api_url, env('FOUNDRY_LOGIN_EMAIL'), env('FOUNDRY_LOGIN_PASSWORD'), timeout)}"}
    else:
        print("no credential (FOUNDRY_API_KEY or FOUNDRY_LOGIN_EMAIL/PASSWORD)", file=sys.stderr)
        return 3
    cfg = open_session(Config(env("FOUNDRY_MCP_URL", DEFAULT_URL), auth, timeout))
    suffix = env("E2E_SUFFIX") or time.strftime("%m%d%H%M")
    ws = f"mcp-e2e-{suffix}"
    project = "hello-app"
    nonmember = env("E2E_NONMEMBER_WS", "ml-lab")
    run = Run(cfg)
    summary: dict[str, Any] = {"workspace": ws, "project": project, "runtime_id": None, "status": None}
    try:
        names = list_tool_names(cfg)
        missing = [t for t in ("create_workspace", "create_project", "write_project_files", "create_runtime") if t not in names]
        run.step(f"tools/list has the Phase 3 tools ({len(names)} tools)", not missing, ", ".join(missing))
        if missing:
            raise E2EError("tools missing")

        run.must("create_workspace", "create_workspace", {"name": ws},
                 lambda s: None if (s or {}).get("workspace", {}).get("ref") == ws else f"unexpected {s}")
        run.must("list_workspaces shows the new workspace", "list_workspaces", {},
                 lambda s: None if any(w.get("ref") == ws for w in (s or {}).get("workspaces", [])) else "absent")
        run.must("create_project", "create_project",
                 {"workspace_ref": ws, "name": project, "description": "Foundry MCP e2e"},
                 lambda s: None if (s or {}).get("project", {}).get("ref") == project else f"unexpected {s}")
        run.refused("create_project in a non-member workspace is refused", "create_project",
                    {"workspace_ref": nonmember, "name": f"e2e-{suffix}"}, 403)
        w1 = run.must("write_project_files (create app.py + README.md)", "write_project_files",
                 {"workspace_ref": ws, "project_ref": project,
                  "files": [{"path": "app.py", "content": APP_V1}, {"path": "README.md", "content": README}],
                  "message": "e2e: initial app"},
                 # auto_init seeds README.md, so that one is an update
                 lambda s: None if {(f["path"], f["operation"]) for f in (s or {}).get("files", [])}
                 == {("app.py", "created"), ("README.md", "updated")} else f"ops {s}")
        w2 = run.must("write_project_files (update app.py, delete README.md)", "write_project_files",
                 {"workspace_ref": ws, "project_ref": project,
                  "files": [{"path": "app.py", "content": APP_V2},
                            {"path": "README.md", "operation": "delete"}],
                  "message": "e2e: v2 + drop readme"},
                 lambda s: None if {(f["path"], f["operation"]) for f in (s or {}).get("files", [])}
                 == {("app.py", "updated"), ("README.md", "deleted")} else f"ops {s}")
        run.refused("write_project_files into a non-member workspace is refused", "write_project_files",
                    {"workspace_ref": nonmember, "project_ref": "x", "files": [{"path": "a.txt", "content": "a"}]}, 403)

        containers = run.must("list_containers", "list_containers", {"workspace_ref": ws})
        rows = (containers or {}).get("containers") or containers or []
        c = find_container(rows if isinstance(rows, list) else [], env("E2E_CONTAINER", "python-app"))
        run.step("python-app Container found", c is not None, "" if c else json.dumps(rows)[:300])
        if c is None:
            raise E2EError("no container")
        created = run.must("create_runtime type=application from the project", "create_runtime",
                           {"workspace_ref": ws, "project_ref": project, "name": "hello", "label": "app",
                            "type": "application", "container_id": c["id"], "subdomain": ws,
                            "app_command": "foundry-app-run -- python app.py", "app_port": APP_PORT,
                            "app_health_path": "/"},
                           lambda s: None if (s or {}).get("runtime", {}).get("id") else f"unexpected {s}")
        rid = created["runtime"]["id"]
        summary["runtime_id"] = rid
        deadline = time.time() + float(env("E2E_READY_TIMEOUT", "480"))
        status = created["runtime"].get("status")
        while time.time() < deadline and status not in ("ready", "running", "error", "failed"):
            time.sleep(10)
            out = call(cfg, "get_runtime", {"workspace_ref": ws, "runtime_id": rid})
            status = ((out.structured or {}).get("runtime") or {}).get("status") if not out.is_error else status
            print(f"    ... status {status}", flush=True)
        summary["status"] = status
        run.step("Runtime becomes ready", status in ("ready", "running"), f"final status {status}")
        run.must("get_app_url names the app's URL (verified once ready)", "get_app_url", {"workspace_ref": ws, "runtime_id": rid},
                 lambda s: None if (s or {}).get("url", "").startswith(f"https://{ws}.") and (s or {}).get("verified") is True
                 else f"url {s}")
        logs = call(cfg, "get_runtime_logs", {"workspace_ref": ws, "runtime_id": rid, "tail": 50})
        text = json.dumps(logs.structured)[:600] if logs.structured else logs.text[:600]
        run.step("get_runtime_logs answers", not logs.is_error, text)
        if env("E2E_PHASE4") == "1":
            phase4(run, cfg, ws, rid, w1.get("commit_sha") or "", w2.get("commit_sha") or "", summary)
    except E2EError as exc:
        print(f"ABORT: {exc}", file=sys.stderr)
    finally:
        if summary["runtime_id"] and env("E2E_KEEP") != "1":
            status, _, text = http("DELETE", f"http://compute:8000/runtimes/{summary['runtime_id']}", auth, None, timeout)
            run.step("cleanup: compute DELETE /runtimes/{id}", status in (200, 204), f"HTTP {status} {text[:120]}")
        failed = [n for n, ok, _ in run.results if not ok]
        print("SUMMARY " + json.dumps({**summary, "passed": len(run.results) - len(failed), "failed": failed}))
    return 1 if any(not ok for _, ok, _ in run.results) else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except E2EError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(3)
