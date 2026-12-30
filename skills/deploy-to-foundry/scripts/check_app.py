"""Start a Foundry application the way Foundry will, before you push it.

    python check_app.py <project folder> [--page '/?day=2027-01-15'] [--port 18080]

Run it with the Python of a virtual environment that has the project's
requirements.txt installed. It reads foundry.yaml, checks it, starts the
command on the port it names, waits for the health path to answer 200, requests
one page, and stops the application. The model and the lake are replaced by a
local stand-in, so nothing outside this machine is called and no key is needed.

Exit code 0 means: it starts, the health check passes and the page answers.
It does not prove that the real model accepts the application's records: that
is what test_model is for.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TABLE = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){2}$")
MODEL_LIBRARIES = ("xgboost", "mlflow", "scikit-learn", "lightgbm", "torch", "tensorflow")


def read_app(path: Path) -> dict:
    """The app mapping of foundry.yaml."""
    text = path.read_text(encoding="utf-8")
    try:
        import yaml
    except ImportError:
        return _read_app_plain(text)
    data = yaml.safe_load(text) or {}
    app = data.get("app") if isinstance(data, dict) else None
    return app if isinstance(app, dict) else {}


def _read_app_plain(text: str) -> dict:
    """Enough YAML for the app mapping when PyYAML is not installed: one level
    of `key: value` under `app:`, and lake_tables as [] / [a, b] / a block list."""
    app: dict = {}
    inside, list_key = False, None
    for raw in text.splitlines():
        line = re.sub(r"\s+#.*$", "", raw).rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith((" ", "\t")):
            inside, list_key = line.strip() == "app:", None
            continue
        if not inside:
            continue
        item = line.strip()
        if item.startswith("- ") and list_key:
            app[list_key].append(item[2:].strip().strip("'\""))
            continue
        key, _, value = item.partition(":")
        key, value = key.strip(), value.strip()
        list_key = None
        if value == "":
            app[key], list_key = [], key
        elif value.startswith("["):
            app[key] = [v.strip().strip("'\"") for v in value.strip("[]").split(",") if v.strip()]
        elif re.fullmatch(r"\d+", value):
            app[key] = int(value)
        else:
            app[key] = value.strip("'\"")
    return app


def problems_in(app: dict, project: Path) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    command = app.get("command")
    port = app.get("port")
    health = app.get("health_path") or app.get("health")
    if not isinstance(command, str) or not command.strip():
        errors.append("foundry.yaml: app.command is missing")
    elif not command.startswith("foundry-app-run ") or " -- " not in command:
        errors.append("foundry.yaml: app.command should be 'foundry-app-run -- <command>', "
                      "so that requirements.txt is installed before the application starts")
    if not isinstance(port, int) or not 1024 <= port <= 65535:
        errors.append("foundry.yaml: app.port must be a number from 1024 to 65535")
    elif isinstance(command, str) and str(port) not in command:
        errors.append(f"foundry.yaml: app.port is {port} but the command does not bind it")
    if isinstance(command, str) and re.search(r"127\.0\.0\.1|localhost", command):
        errors.append("foundry.yaml: the command binds the loopback address; bind 0.0.0.0")
    if not isinstance(health, str) or not health.startswith("/"):
        errors.append("foundry.yaml: app.health_path is missing or does not start with '/'")
    tables = app.get("lake_tables") or []
    if not isinstance(tables, list):
        errors.append("foundry.yaml: app.lake_tables must be a list")
    else:
        for table in tables:
            if not isinstance(table, str) or not TABLE.match(table.strip().lower()):
                errors.append(f"foundry.yaml: {table!r} in app.lake_tables is not catalog.namespace.table")
        if len(tables) > 50:
            errors.append("foundry.yaml: app.lake_tables may list at most 50 tables")
    requirements = project / "requirements.txt"
    if not requirements.is_file():
        errors.append("requirements.txt is missing from the project's root")
    else:
        names = {re.split(r"[=<>!~\[; ]", line.strip(), maxsplit=1)[0].lower()
                 for line in requirements.read_text(encoding="utf-8").splitlines()
                 if line.strip() and not line.lstrip().startswith(("#", "-"))}
        heavy = sorted(names & set(MODEL_LIBRARIES))
        if heavy:
            warnings.append(f"requirements.txt installs {', '.join(heavy)}: the application calls the model over "
                            "HTTP and does not need them; a first start has five minutes in all")
    return errors, warnings


class _StandIn(BaseHTTPRequestHandler):
    """Answers as Foundry's model endpoint and the lake's SQL endpoint would."""

    calls: list[dict] = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"null")
        except ValueError:
            body = None
        has_key = bool(self.headers.get("X-API-Key"))
        if self.path.endswith("/infer") and isinstance(body, list):
            columns = sorted(body[0]) if body and isinstance(body[0], dict) else []
            _StandIn.calls.append({"kind": "model", "path": self.path, "records": len(body),
                                   "columns": columns, "sent_key": has_key})
            answer = {"predictions": [12345.0] * len(body), "model_version": "v1", "request_id": "local"}
        elif self.path == "/query/sql" and isinstance(body, dict):
            _StandIn.calls.append({"kind": "lake", "sql": str(body.get("sql"))[:200], "sent_key": has_key})
            answer = {"schema": [{"name": "day", "type": "date"}, {"name": "value", "type": "long"}],
                      "data": {"day": ["2027-01-01", "2027-01-02"], "value": [1, 2]}, "row_count": 2}
        else:
            self.send_error(404)
            return
        payload = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


def port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("0.0.0.0", port))
        except OSError:
            return False
    return True


def fetch(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.status, response.read(4000).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read(2000).decode("utf-8", "replace")
    except (urllib.error.URLError, OSError):
        return 0, ""


def main() -> int:
    parser = argparse.ArgumentParser(description="Start a Foundry application locally and check that it is healthy.")
    parser.add_argument("project", type=Path, help="the project folder (holds foundry.yaml)")
    parser.add_argument("--page", default="/", help="a page to request once it is healthy (default /)")
    parser.add_argument("--port", type=int, help="for this check only, bind this port in place of app.port "
                                                 "(when that port is taken on this machine)")
    parser.add_argument("--timeout", type=int, default=60, help="seconds to wait for the health check (default 60)")
    args = parser.parse_args()
    project = args.project.resolve()

    config = next((project / n for n in ("foundry.yaml", "foundry.yml") if (project / n).is_file()), None)
    if config is None:
        print(f"FAIL: no foundry.yaml in {project}")
        return 1
    app = read_app(config)
    errors, warnings = problems_in(app, project)
    for warning in warnings:
        print(f"WARN: {warning}")
    if errors:
        for error in errors:
            print(f"FAIL: {error}")
        return 1
    health = app.get("health_path") or app.get("health")
    # Foundry runs: sh -c "foundry-app-run [--ensure pkg]... -- <command>" in the
    # repository root. Here the requirements are already installed, so run <command>.
    command = app["command"].split(" -- ", 1)[1]
    port = app["port"]
    if args.port and args.port != port:
        command = re.sub(rf"(?<!\d){port}(?!\d)", str(args.port), command)
        port = args.port
    if not port_is_free(port):
        print(f"FAIL: port {port} is in use on this machine, so the application cannot be started here. "
              "Run the check again with --port and a free port; foundry.yaml stays as it is.")
        return 1

    stand_in = ThreadingHTTPServer(("127.0.0.1", 0), _StandIn)
    threading.Thread(target=stand_in.serve_forever, daemon=True).start()
    stand_in_url = f"http://127.0.0.1:{stand_in.server_address[1]}"

    env = dict(os.environ)
    env["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{env.get('PATH', '')}"
    env.update({"CATALYST_SERVING_URL": stand_in_url, "CATALYST_SERVING_TOKEN": "local-check"})
    if app.get("lake_tables"):
        env.update({"CATALYST_API_URL": stand_in_url, "CATALYST_API_KEY": "local-check"})
    else:
        env.pop("CATALYST_API_URL", None)
        env.pop("CATALYST_API_KEY", None)
    print(f"starting: {command}")
    process = subprocess.Popen(shlex.split(command), cwd=project, env=env, start_new_session=True,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    output: list[str] = []
    threading.Thread(target=lambda: output.extend(process.stdout), daemon=True).start()

    ok = False
    try:
        deadline = time.monotonic() + args.timeout
        status = 0
        while time.monotonic() < deadline and process.poll() is None:
            status, _ = fetch(f"http://127.0.0.1:{port}{health}")
            if status == 200:
                break
            time.sleep(0.5)
        if process.poll() is not None:
            print(f"FAIL: the application exited with code {process.returncode} before it was healthy")
        elif status != 200:
            print(f"FAIL: {health} did not answer 200 within {args.timeout} seconds (last status {status})")
        else:
            print(f"ok: {health} answered 200")
            page_status, body = fetch(f"http://127.0.0.1:{port}{args.page}")
            if page_status == 200:
                print(f"ok: {args.page} answered 200 ({len(body)} characters read)")
                ok = True
            else:
                print(f"FAIL: {args.page} answered {page_status}")
            for call in _StandIn.calls:
                print(f"the application called the stand-in: {json.dumps(call)}")
            if any(not call["sent_key"] for call in _StandIn.calls):
                print("FAIL: a call was sent without the X-API-Key header")
                ok = False
    finally:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=10)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        stand_in.shutdown()
    if not ok:
        print("---- the application's last lines ----")
        print("".join(output[-40:]).rstrip())
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
