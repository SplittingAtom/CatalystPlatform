#!/usr/bin/env python3
"""Which MCP server answers a public /mcp? (CAT-233 cutover verification)

    MCP_KEY_FILE=path/to/key python3 -I scripts/mcp/cutover_check.py \
        [--base https://catalyst-api.atom.splittingatom.io]

Both servers call themselves "catalyst", so the check tells them apart by
behaviour: the Go server refuses anonymous requests (401, Bearer realm
"catalyst"), lists 23 tools including open_lakehouse_explorer, answers
server/discover, and reports its git sha as serverInfo.version. Python's
mount is auth-exempt and lists 18 tools.

Exit 0 only when every check says Go, on both /mcp and /mcp/. The key is read
from MCP_KEY_FILE (or MCP_KEY) and never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request

GO_TOOL_COUNT = 23
PYTHON_TOOL_COUNT = 18
UI_TOOL = "open_lakehouse_explorer"
LEGACY = "2025-11-25"
STATELESS = "2026-07-28"
TIMEOUT_S = 20


def load_key() -> str:
    path = os.environ.get("MCP_KEY_FILE")
    if path:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    key = os.environ.get("MCP_KEY", "").strip()
    if not key:
        sys.exit("set MCP_KEY_FILE (preferred) or MCP_KEY")
    return key


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: urllib would copy the Authorization header to
    whatever host a 301/302/303 names. A redirect is reported as its status."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401, ANN001
        return None


_OPENER = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()))
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def check_base(base: str) -> None:
    """The key is only ever sent over https, or plain http to a local port-forward."""
    parsed = urllib.parse.urlsplit(base)
    if parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in LOCAL_HOSTS):
        return
    sys.exit(f"refusing to send the key to {base}: use https, or http://127.0.0.1 for a port-forward")


def post(url: str, body: dict, headers: dict[str, str]) -> tuple[int, dict[str, str], dict | None]:
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        **headers,
    })
    try:
        with _OPENER.open(req, timeout=TIMEOUT_S) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, parse(resp.read().decode())
    except urllib.error.HTTPError as err:
        return err.code, {k.lower(): v for k, v in err.headers.items()}, parse(err.read().decode(errors="replace"))


def parse(text: str) -> dict | None:
    """A JSON-RPC message from a JSON or SSE body (last data: line wins)."""
    payload = text.strip()
    if "data:" in text:
        lines = [ln[5:].strip() for ln in text.splitlines() if ln.startswith("data:")]
        payload = lines[-1] if lines else ""
    try:
        return json.loads(payload)
    except ValueError:
        return None


def initialize_body() -> dict:
    return {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": LEGACY, "capabilities": {},
        "clientInfo": {"name": "cutover-check", "version": "1"}}}


def check_path(base: str, path: str, key: str) -> list[tuple[str, bool, str]]:
    url = base.rstrip("/") + path
    results: list[tuple[str, bool, str]] = []

    status, headers, _ = post(url, initialize_body(), {"Mcp-Protocol-Version": LEGACY})
    challenge = headers.get("www-authenticate", "")
    results.append(("anonymous → 401 Bearer realm=catalyst",
                    status == 401 and 'realm="catalyst"' in challenge, f"HTTP {status}"))

    auth = {"Authorization": f"Bearer {key}", "Mcp-Protocol-Version": LEGACY}
    status, headers, init = post(url, initialize_body(), auth)
    info = ((init or {}).get("result") or {}).get("serverInfo") or {}
    results.append(("initialize ok", status == 200 and info.get("name") == "catalyst",
                    f"HTTP {status}, serverInfo {info.get('name')}@{info.get('version')}"))
    version = str(info.get("version", ""))
    results.append(("serverInfo.version is a git sha (Go build)",
                    len(version) == 40 and all(c in "0123456789abcdef" for c in version), version or "-"))

    session = {"Mcp-Session-Id": headers["mcp-session-id"]} if "mcp-session-id" in headers else {}
    _, _, listed = post(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, {**auth, **session})
    names = [t.get("name") for t in ((listed or {}).get("result") or {}).get("tools", [])]
    verdict = "Go" if len(names) == GO_TOOL_COUNT else "Python" if len(names) == PYTHON_TOOL_COUNT else "unknown"
    results.append((f"tools/list = {GO_TOOL_COUNT} incl. {UI_TOOL}",
                    len(names) == GO_TOOL_COUNT and UI_TOOL in names, f"{len(names)} tools ({verdict})"))

    meta = {"io.modelcontextprotocol/protocolVersion": STATELESS,
            "io.modelcontextprotocol/clientCapabilities": {},
            "io.modelcontextprotocol/clientInfo": {"name": "cutover-check", "version": "1"}}
    status, _, disc = post(url, {"jsonrpc": "2.0", "id": 3, "method": "server/discover", "params": {"_meta": meta}},
                           {"Authorization": f"Bearer {key}", "Mcp-Protocol-Version": STATELESS,
                            "Mcp-Method": "server/discover"})
    versions = ((disc or {}).get("result") or {}).get("supportedVersions") or []
    results.append(("server/discover lists 2026-07-28", STATELESS in versions, f"HTTP {status}, {versions}"))
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default="https://catalyst-api.atom.splittingatom.io")
    args = ap.parse_args()
    check_base(args.base)
    key = load_key()
    ok = True
    for path in ("/mcp", "/mcp/"):
        print(f"{args.base}{path}")
        for name, passed, detail in check_path(args.base, path, key):
            ok = ok and passed
            print(f"  [{'PASS' if passed else 'FAIL'}] {name}: {detail}")
    print("RESULT: Go MCP server answers" if ok else "RESULT: NOT the Go server (see FAIL lines)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
