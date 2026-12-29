"""A stand-in MCP client application for the sign-in tests (CAT-356). TEST ONLY.

Serves what a real client publishes and receives:

    GET  /apps/<slug>.json   its Client ID Metadata Document; the address of
                             this document is its client_id
    GET  /callback           where the authorization server sends the person
                             back to; the query is recorded
    GET  /mock/last          the last callback query, as JSON
    POST /mock/name          {"slug": ..., "name": ...}: what an application
                             calls itself (any text: the name is only a claim)

Run:  python tests/e2e/sso/mock_client.py [port]      (default 9910)

The API fetches these documents over plain http on loopback only because the
test stack sets OAUTH_TEST_INSECURE_CLIENT_ORIGINS to this server's origin.
"""

from __future__ import annotations

import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 9910
ORIGIN = f"http://127.0.0.1:{PORT}"
NAMES: dict[str, str] = {}
LAST: dict[str, list[str]] = {}
SLUG = re.compile(r"^/apps/([a-z0-9-]{1,40})\.json$")


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: bytes, content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        global LAST
        parts = urlsplit(self.path)
        match = SLUG.match(parts.path)
        if match:
            slug = match.group(1)
            self._send(200, json.dumps({
                "client_id": f"{ORIGIN}/apps/{slug}.json",
                "client_name": NAMES.get(slug, "Example App"),
                "client_uri": f"{ORIGIN}/",
                "redirect_uris": [f"{ORIGIN}/callback"],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            }).encode())
        elif parts.path == "/callback":
            LAST = parse_qs(parts.query)
            self._send(200, b"<!doctype html><title>Mock client</title><p id=done>Callback received.</p>",
                       "text/html; charset=utf-8")
        elif parts.path == "/mock/last":
            self._send(200, json.dumps(LAST).encode())
        else:
            self._send(404, b"{}")

    def do_POST(self) -> None:  # noqa: N802
        global LAST
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/mock/name":
            NAMES[str(body["slug"])] = str(body["name"])
            self._send(200, b"{}")
        elif self.path == "/mock/reset":
            LAST = {}
            self._send(200, b"{}")
        else:
            self._send(404, b"{}")

    def log_message(self, *args) -> None:  # the query carries codes: keep it out of the log
        pass


if __name__ == "__main__":
    print(f"mock client on {ORIGIN}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
