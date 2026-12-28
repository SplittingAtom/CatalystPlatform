"""The local half of the isolated stack (CAT-361). TEST ONLY.

`stack.sh up` gives the throwaway namespace its database, GoTrue and Valkey.
Everything under test runs on this machine, from this checkout:

    mock-entra, mock-client   the stand-in identity provider and client application
    kaiju                     Kaiju's public origin, served by Kaiju's own code (needs KAIJU_REPO)
    api                       api.main (the authorization server)
    compute                   services.compute.main (what the Foundry MCP server proxies to)
    ui                        the console
    catalyst-mcp, foundry-mcp the two Go MCP servers, built from mcp/
    flight                    the deployed Flight server image, when it is present locally

Run from the repo root, with the tunnel up and the break-glass admin seeded:

    python tests/e2e/sso/local_stack.py start      # builds, provisions, starts; waits until each answers
    python tests/e2e/sso/local_stack.py status
    python tests/e2e/sso/local_stack.py stop

Logs and pid files are in tests/e2e/sso/.run/ (gitignored). `start` registers
each MCP server as a resource with a service account of its own, the way the
rollout does, and keeps the two keys in .run/mcp.json (mode 600).
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RUN = HERE / ".run"
ENV_FILE = HERE / ".env.e2e"
FLIGHT_IMAGE = os.environ.get("SSO_E2E_FLIGHT_IMAGE", "")
FLIGHT_CONTAINER = "sso-e2e-flight"
ORDER = ["mock-entra", "mock-client", "kaiju", "api", "compute", "ui", "catalyst-mcp", "foundry-mcp", "flight"]
KAIJU_REPO = os.environ.get("KAIJU_REPO", "")


def load_env() -> dict[str, str]:
    """os.environ with .env.e2e on top: the file is what `stack.sh` last wrote."""
    env = dict(os.environ)
    if not ENV_FILE.exists():
        sys.exit(f"{ENV_FILE} is missing: run tests/e2e/sso/stack.sh up first")
    for line in ENV_FILE.read_text().splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            env[key] = value
    return env


class Stack:
    def __init__(self) -> None:
        self.env = e = load_env()
        self.bind = e.get("SSO_E2E_BIND", "127.0.0.1")
        self.api = e["SSO_E2E_API"]                       # public addresses (what clients use)
        self.ui = e["SSO_E2E_UI"]
        self.catalyst_mcp = e.get("SSO_E2E_CATALYST_MCP", "http://127.0.0.1:18819/mcp")
        self.foundry_mcp = e.get("SSO_E2E_FOUNDRY_MCP", "http://127.0.0.1:18820/mcp")
        self.api_port = int(e.get("SSO_E2E_API_PORT", urlsplit(e["SSO_PUBLIC_API_URL"]).port or 8000))
        self.ui_port = int(e.get("SSO_E2E_UI_PORT", urlsplit(self.ui).port or 3000))
        self.compute_port = int(e.get("SSO_E2E_COMPUTE_PORT", 8001))
        self.catalyst_port = int(e.get("SSO_E2E_CATALYST_MCP_PORT", 18819))
        self.foundry_port = int(e.get("SSO_E2E_FOUNDRY_MCP_PORT", 18820))
        self.flight_http_port = int(e.get("SSO_E2E_FLIGHT_HTTP_PORT", 18817))
        self.flight_grpc_port = int(e.get("SSO_E2E_FLIGHT_GRPC_PORT", 18816))
        self.local_api = f"http://127.0.0.1:{self.api_port}"
        self.local_compute = f"http://127.0.0.1:{self.compute_port}"
        self.python = e.get("PY", sys.executable)

    # -- processes ---------------------------------------------------------------------------
    def _spawn(self, name: str, argv: list[str], env: dict[str, str], cwd: Path = ROOT) -> None:
        RUN.mkdir(exist_ok=True)
        if self.alive(name):
            return
        log = (RUN / f"{name}.log").open("w")
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True)
        (RUN / f"{name}.pid").write_text(str(proc.pid))

    def alive(self, name: str) -> bool:
        if name == "flight":
            out = subprocess.run(["docker", "ps", "-q", "-f", f"name=^{FLIGHT_CONTAINER}$"],
                                 capture_output=True, text=True)
            return bool(out.stdout.strip())
        pid_file = RUN / f"{name}.pid"
        if not pid_file.exists():
            return False
        try:
            os.kill(int(pid_file.read_text()), 0)
            return True
        except (OSError, ValueError):
            return False

    def stop(self, name: str) -> None:
        if name == "flight":
            subprocess.run(["docker", "rm", "-f", FLIGHT_CONTAINER], capture_output=True)
            return
        pid_file = RUN / f"{name}.pid"
        if not pid_file.exists():
            return
        try:
            os.killpg(int(pid_file.read_text()), signal.SIGTERM)   # the whole group: npx and uvicorn fork
        except (OSError, ValueError):
            pass
        pid_file.unlink(missing_ok=True)

    @staticmethod
    def wait(url: str, what: str, *, ok=(200,), seconds: int = 120) -> None:
        deadline = time.monotonic() + seconds
        last = "no answer"
        while time.monotonic() < deadline:
            try:
                status = httpx.get(url, timeout=5).status_code
                if status in ok:
                    return
                last = f"HTTP {status}"
            except httpx.HTTPError as exc:
                last = type(exc).__name__
            time.sleep(1)
        sys.exit(f"{what} did not come up at {url} ({last}); see {RUN}/")

    # -- the parts ----------------------------------------------------------------------------
    def start_mocks(self) -> None:
        mock_port = self.env.get("MOCK_PORT", "9900")
        client_port = str(urlsplit(self.env["SSO_E2E_CLIENT"]).port)
        self._spawn("mock-entra", [self.python, "tests/e2e/sso/mock_entra.py", mock_port], self.env)
        self._spawn("mock-client", [self.python, "tests/e2e/sso/mock_client.py", client_port], self.env)

    def start_kaiju(self) -> None:
        """Kaiju's public origin (its client metadata document and callback), served
        by Kaiju's own code. Needs a Kaiju checkout (KAIJU_REPO) and the edge."""
        public = self.env.get("SSO_E2E_KAIJU")
        if not (KAIJU_REPO and public and shutil.which("node")):
            print("kaiju: skipped (needs KAIJU_REPO, node, and `stack.sh edge`)")
            return
        client = HERE / "kaiju_client"
        if not (client / "node_modules").exists():
            subprocess.run(["npm", "install", "--no-audit", "--no-fund", "--ignore-scripts"], cwd=client, check=True,
                           capture_output=True)
        RUN.mkdir(exist_ok=True)
        subprocess.run(["node", str(client / "build.mjs"), str(RUN / "kaiju-harness.mjs")], check=True,
                       env={**os.environ, "KAIJU_REPO": KAIJU_REPO})
        self._spawn("kaiju", ["node", str(RUN / "kaiju-harness.mjs"), "serve", self.env.get("SSO_E2E_KAIJU_PORT", "9920")],
                    {**os.environ, "KAIJU_PUBLIC_URL": public, "KAIJU_BIND": self.bind})

    def start_api(self) -> None:
        env = {**self.env, "POLARS_RTCOMPAT": "1"}
        self._spawn("api", [self.python, "-m", "uvicorn", "api.main:app", "--host", self.bind,
                            "--port", str(self.api_port)], env)
        self._spawn("compute", [self.python, "-m", "uvicorn", "services.compute.main:app", "--host", "127.0.0.1",
                                "--port", str(self.compute_port)], env)
        self.wait(f"{self.local_api}/.well-known/oauth-authorization-server", "the API")
        self.wait(f"{self.local_compute}/foundry/workspaces", "compute", ok=(401,))

    def start_ui(self) -> None:
        env = {**self.env, "NEXT_PUBLIC_API_URL": self.api, "NEXT_PUBLIC_SUPABASE_URL": self.api,
               "NEXT_PUBLIC_SUPABASE_ANON_KEY": self.env["SUPABASE_ANON_KEY"]}
        ui = ROOT / "ui"
        if self.bind == "127.0.0.1":
            argv = ["npx", "next", "dev", "-p", str(self.ui_port)]
        else:
            # Behind the ingress the console is another origin than its dev server
            # expects, so serve a production build. The API address is baked in.
            stamp = RUN / "ui-built-for"
            head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout
            dirty = subprocess.run(["git", "status", "--porcelain", "ui"], cwd=ROOT, capture_output=True, text=True)
            want = f"{self.api} {head.strip()}"
            if not stamp.exists() or stamp.read_text() != want or dirty.stdout.strip():
                print("building the console for", self.api)
                subprocess.run(["npx", "next", "build"], cwd=ui, env=env, check=True, capture_output=True)
                RUN.mkdir(exist_ok=True)
                stamp.write_text(want)
            argv = ["npx", "next", "start", "-p", str(self.ui_port), "-H", self.bind]
        self._spawn("ui", argv, env, cwd=ui)
        self.wait(f"http://127.0.0.1:{self.ui_port}/login", "the console", seconds=180)

    def provision(self) -> dict[str, str]:
        """A service account per MCP server, set on its resource row. Idempotent."""
        store = RUN / "mcp.json"
        saved = json.loads(store.read_text()) if store.exists() else {}
        login = httpx.post(f"{self.local_api}/auth/login", timeout=20, json={
            "email": self.env["E2E_ADMIN_EMAIL"], "password": self.env["E2E_ADMIN_PASSWORD"]})
        login.raise_for_status()
        admin = httpx.Client(base_url=self.local_api, timeout=20,
                             headers={"Authorization": f"Bearer {login.json()['access_token']}"})
        existing = {a["name"]: a["id"] for a in admin.get("/service-accounts").json().get("accounts", [])}
        for slug, address, name in (("catalyst-mcp", self.catalyst_mcp, "Catalyst (E2E)"),
                                    ("foundry-mcp", self.foundry_mcp, "Foundry (E2E)")):
            account = f"e2e-{slug}"
            if account not in existing or slug not in saved:
                if account in existing:
                    rotated = admin.post(f"/service-accounts/{existing[account]}/rotate")
                    rotated.raise_for_status()
                    saved[slug] = {"id": existing[account], "key": rotated.json()["api_key"]}
                else:
                    created = admin.post("/service-accounts", json={
                        "name": account, "description": "MCP sign-in: token exchange for this server (test)"})
                    created.raise_for_status()
                    saved[slug] = {"id": created.json()["id"], "key": created.json()["api_key"]}
            put = admin.put(f"/oauth/admin/resources/{slug}", json={
                "resource": address, "display_name": name, "service_account_id": saved[slug]["id"]})
            put.raise_for_status()
        RUN.mkdir(exist_ok=True)
        store.touch(mode=0o600)
        store.write_text(json.dumps(saved))
        return {slug: entry["key"] for slug, entry in saved.items()}

    def start_mcp(self) -> None:
        go = shutil.which("go") or sys.exit("no Go toolchain on PATH")
        bin_dir = RUN / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run([go, "build", "-o", str(bin_dir) + os.sep, "./cmd/catalyst-mcp", "./cmd/foundry-mcp"],
                       cwd=ROOT / "mcp", check=True)
        keys = self.provision()
        base = {"PATH": os.environ.get("PATH", ""), "MCP_HOST": self.bind,
                "MCP_INTROSPECT_URL": f"{self.local_api}/auth/introspect", "MCP_OAUTH_ISSUER": self.api}

        def hosts(public: str, port: int) -> str:
            return ",".join(dict.fromkeys([urlsplit(public).netloc, f"127.0.0.1:{port}", f"localhost:{port}"]))

        self._spawn("catalyst-mcp", [str(bin_dir / "catalyst-mcp")], {
            **base, "MCP_PORT": str(self.catalyst_port), "MCP_PROXY_BASE_URL": self.local_api,
            "MCP_FLIGHT_BASE_URL": f"http://127.0.0.1:{self.flight_http_port}",
            "MCP_OAUTH_RESOURCE": self.catalyst_mcp, "MCP_OAUTH_SERVICE_KEY": keys["catalyst-mcp"],
            "MCP_ALLOWED_HOSTS": hosts(self.catalyst_mcp, self.catalyst_port)})
        self._spawn("foundry-mcp", [str(bin_dir / "foundry-mcp")], {
            **base, "MCP_PORT": str(self.foundry_port), "MCP_PROXY_BASE_URL": self.local_compute,
            "MCP_FOUNDRY_ENABLE_MUTATIONS": "true",
            "MCP_OAUTH_RESOURCE": self.foundry_mcp, "MCP_OAUTH_SERVICE_KEY": keys["foundry-mcp"],
            "MCP_ALLOWED_HOSTS": hosts(self.foundry_mcp, self.foundry_port)})
        for port, name in ((self.catalyst_port, "catalyst-mcp"), (self.foundry_port, "foundry-mcp")):
            self.wait(f"http://127.0.0.1:{port}/healthz", name)

    def start_flight(self) -> None:
        """The deployed Flight server, unchanged, pointed at the local API. Skipped
        when its image is not on this machine (see the README for fetching it)."""
        if not FLIGHT_IMAGE or not shutil.which("docker"):
            print("flight: skipped (set SSO_E2E_FLIGHT_IMAGE to a local image of the Flight server)")
            return
        if self.alive("flight"):
            return
        subprocess.run(["docker", "rm", "-f", FLIGHT_CONTAINER], capture_output=True)
        subprocess.run([
            "docker", "run", "-d", "--name", FLIGHT_CONTAINER, "--network", "host",
            "-e", "FLIGHT_REQUIRE_AUTH=true", "-e", "FLIGHT_AUTH_MODE=introspection",
            "-e", f"PYTHON_API_URL={self.local_api}", "-e", f"ICEBERG_REST_URI={self.local_api}/v1/catalyst",
            "-e", "ICEBERG_CATALOG_PREFIX=catalyst", "-e", "SHIELD_ENABLED=false",
            "-e", f"FLIGHT_RUST_PORT={self.flight_grpc_port}", "-e", f"FLIGHT_HTTP_PORT={self.flight_http_port}",
            "-e", "INTROSPECTION_CACHE_TTL_SECONDS=30", FLIGHT_IMAGE], check=True, capture_output=True)

    # -- commands -----------------------------------------------------------------------------
    def start(self) -> None:
        self.start_mocks()
        self.start_kaiju()
        self.start_api()
        self.start_ui()
        self.start_mcp()
        self.start_flight()
        self.status()

    def stop_all(self) -> None:
        for name in reversed(ORDER):
            self.stop(name)

    def status(self) -> None:
        for name in ORDER:
            print(f"{name:13} {'up' if self.alive(name) else 'down'}")
        print(f"API          {self.api}\nconsole      {self.ui}\nCatalyst MCP {self.catalyst_mcp}\n"
              f"Foundry MCP  {self.foundry_mcp}\nlogs         {RUN}/")


def main() -> None:
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    stack = Stack()
    if command == "start":
        stack.start()
    elif command == "stop":
        stack.stop_all()
    elif command == "restart":
        stack.stop_all()
        time.sleep(2)
        Stack().start()
    elif command == "status":
        stack.status()
    else:
        sys.exit("usage: local_stack.py start|stop|restart|status")


if __name__ == "__main__":
    main()
