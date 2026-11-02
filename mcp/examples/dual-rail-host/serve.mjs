#!/usr/bin/env node
// Serves the sample host (:8090) and the sandbox proxy (:8091), and proxies
// /mcp to the Catalyst MCP server adding the credential, so the browser never
// holds the key and the server needs no CORS.
//   MCP_KEY=pk_live_… [MCP_URL=https://catalyst-api.atom.splittingatom.io/mcp] node serve.mjs
import http from "node:http";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const HOST_PORT = Number(process.env.HOST_PORT ?? 8090);
const SANDBOX_PORT = HOST_PORT + 1;
const MCP_URL = new URL(process.env.MCP_URL ?? "http://127.0.0.1:8819/mcp");
const MCP_KEY = process.env.MCP_KEY;
if (!MCP_KEY) { console.error("MCP_KEY is required (a pk_live_ or sk_live_ key)"); process.exit(1); }

const page = (name) => readFileSync(join(here, "dist", name));
const html = (res, body) => { res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" }); res.end(body); };

function proxy(req, res) {
  const chunks = [];
  req.on("data", (c) => chunks.push(c));
  req.on("end", () => {
    const headers = { ...req.headers, host: MCP_URL.host, "x-api-key": MCP_KEY };
    delete headers.authorization; delete headers.cookie; delete headers.origin; delete headers.referer;
    const lib = MCP_URL.protocol === "https:" ? import("node:https") : Promise.resolve(http);
    lib.then((mod) => {
      const up = mod.request(MCP_URL, { method: req.method, headers }, (r) => { res.writeHead(r.statusCode, r.headers); r.pipe(res); });
      up.on("error", (e) => { res.writeHead(502); res.end(String(e)); });
      up.end(Buffer.concat(chunks));
    });
  });
}

http.createServer((req, res) => {
  const url = new URL(req.url, `http://localhost:${HOST_PORT}`);
  if (url.pathname === "/mcp" || url.pathname === "/mcp/") return proxy(req, res);
  if (url.pathname === "/" || url.pathname === "/index.html") return html(res, page("index.html"));
  res.writeHead(404); res.end("not found");
}).listen(HOST_PORT, "127.0.0.1", () => console.log(`host     http://localhost:${HOST_PORT}/  (→ ${MCP_URL.href})`));

http.createServer((req, res) => {
  const url = new URL(req.url, `http://localhost:${SANDBOX_PORT}`);
  if (url.pathname === "/sandbox.html") {
    // Restrictive default CSP for the app: no network, no frames, inline scripts/styles only.
    res.setHeader("content-security-policy", "default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval'; style-src 'unsafe-inline'; img-src data:; font-src data:; connect-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'");
    return html(res, page("sandbox.html"));
  }
  res.writeHead(404); res.end("not found");
}).listen(SANDBOX_PORT, "127.0.0.1", () => console.log(`sandbox  http://localhost:${SANDBOX_PORT}/sandbox.html`));
