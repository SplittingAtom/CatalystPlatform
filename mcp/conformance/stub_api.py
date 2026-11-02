"""Stub Catalyst API for the conformance run (scripts/mcp/conformance.sh).

The conformance suite only exercises protocol behaviour; every proxied tool
call just needs an HTTP answer. GET /health (api) and GET /healthz (compute) make /readyz green.
POST /auth/introspect answers contract v1: active only for the CI credential
the auth proxy injects ($CONFORMANCE_KEY), inactive for anything else.
"""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def _reply(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        if self.path == "/auth/introspect":
            active = self.headers.get("X-API-Key") == os.environ.get("CONFORMANCE_KEY")
            body = json.dumps({"active": True, "ver": "1", "sub": "conformance-ci", "principal_type": "service_account",
                               "token_type": "service_key"} if active else {"active": False}).encode()
        else:
            body = json.dumps({"status": "healthy"} if self.path in ("/health", "/healthz") else {"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _reply

    def log_message(self, *args) -> None:  # quiet
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("STUB_PORT", "18000"))), Handler).serve_forever()
