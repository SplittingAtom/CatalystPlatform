// TEST ONLY. Kaiju's connector OAuth client, driven from the command line.
//
// Every OAuth decision below is made by Kaiju's own code, imported in place
// from a Kaiju checkout: discovery from the 401, the choice of client
// registration, the scopes to ask for, the authorization URL, the code
// exchange and the refresh, all through Kaiju's own outbound HTTP client with
// Kaiju's address policy. This file only supplies what Kaiju's server gets
// from its settings and its database: a public origin, the address policy
// values, somewhere to keep the grant between steps, and the two checks of
// the callback (state, iss) that Kaiju does in flow.ts next to database calls.
//
//   serve <port>                     Kaiju's public origin: its Client ID Metadata Document and callback
//   authorize <mcpUrl> <file> [stepUpScope]
//   exchange  <file> <code> <state> <iss>
//   refresh   <file>
//
// Settings: KAIJU_PUBLIC_URL, KAIJU_MCP_ALLOWED_INTERNAL_CIDRS (as in Kaiju).
import { randomBytes } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import http from "node:http";
import process from "node:process";

import {
  CALLBACK_PATH,
  CLIENT_METADATA_PATH,
  authorizationUrl,
  clientMetadataDocument,
  exchangeCode,
  kaijuOrigin,
  obtainClient,
  scopesToRequest,
  usesCimd,
} from "@kaiju-oauth/client.js";
import { discoverAuthServer } from "@kaiju-oauth/discovery.js";
import { DEFAULT_TIMEOUT_MS, type OauthIo } from "@kaiju-oauth/http.js";
import { newVerifier } from "@kaiju-oauth/pkce.js";
import { refreshAccessToken } from "@kaiju-oauth/refresh.js";
import { DEFAULT_ALLOWED_PORTS, resolveConnectorHost } from "@kaiju-oauth/../url-policy.js";

const kaiju = kaijuOrigin(process.env.KAIJU_PUBLIC_URL ?? "");
const io: OauthIo = {
  policy: {
    allowHttp: false, // Kaiju's default; the dev-only switch stays off
    allowedPorts: DEFAULT_ALLOWED_PORTS,
    allowedInternalCidrs: (process.env.KAIJU_MCP_ALLOWED_INTERNAL_CIDRS ?? "").split(",").filter(Boolean),
    deniedCidrs: [],
    resolve: resolveConnectorHost,
  },
  timeoutMs: DEFAULT_TIMEOUT_MS,
};

const load = (file: string) => JSON.parse(readFileSync(file, "utf8"));
const save = (file: string, value: unknown) => writeFileSync(file, JSON.stringify(value), { mode: 0o600 });
const say = (value: unknown) => process.stdout.write(JSON.stringify(value) + "\n");

async function main(): Promise<void> {
  const [command, ...args] = process.argv.slice(2);
  if (command === "serve") {
    http
      .createServer((req, res) => {
        const url = new URL(req.url ?? "/", kaiju.origin);
        if (url.pathname === CLIENT_METADATA_PATH) {
          res.writeHead(200, { "content-type": "application/json", "cache-control": "no-store" });
          res.end(JSON.stringify(clientMetadataDocument(kaiju)));
        } else if (url.pathname === CALLBACK_PATH) {
          res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
          res.end("<!doctype html><title>Kaiju (test)</title><p id=done>Callback received.</p>");
        } else {
          res.writeHead(404).end();
        }
      })
      .listen(Number(args[0]), process.env.KAIJU_BIND ?? "127.0.0.1");
    return;
  }
  if (command === "authorize") {
    const [mcpUrl, file, stepUpScope] = args;
    const info = await discoverAuthServer(io, mcpUrl);
    const client = await obtainClient(io, info, kaiju);
    let previous;
    try {
      const earlier = load(file);
      previous = { issuer: earlier.bundle.issuer, scope: earlier.bundle.scope, stepUpScope };
    } catch {
      previous = undefined; // first connection
    }
    const scopes = scopesToRequest(info, previous);
    const verifier = newVerifier();
    const state = randomBytes(24).toString("base64url");
    const url = authorizationUrl({ info, scopes, client, redirectUri: kaiju.redirectUri, state, verifier, allowHttp: false });
    save(file, { ...(previous ? load(file) : {}), pending: { info, client, verifier, state } });
    say({ url, scopes, usesCimd: usesCimd(info, kaiju), clientId: client.clientId, issuer: info.issuer,
          resource: info.resource, registrationEndpoint: (info as { registrationEndpoint?: string }).registrationEndpoint ?? null });
    return;
  }
  if (command === "exchange") {
    const [file, code, state, iss] = args;
    const { pending } = load(file);
    if (state !== pending.state) throw new Error("invalid_state");
    if (iss !== pending.info.issuer) throw new Error("iss_mismatch");
    const now = new Date();
    const tokens = await exchangeCode(io, {
      tokenEndpoint: pending.info.tokenEndpoint, resource: pending.info.resource, client: pending.client,
      redirectUri: kaiju.redirectUri, code, verifier: pending.verifier, now });
    save(file, { bundle: { v: 1, access_token: tokens.accessToken, refresh_token: tokens.refreshToken, scope: tokens.scope,
                           client_id: pending.client.clientId, client_secret: pending.client.clientSecret,
                           token_endpoint: pending.info.tokenEndpoint, issuer: pending.info.issuer,
                           resource: pending.info.resource } });
    say({ scope: tokens.scope ?? null, hasRefreshToken: tokens.refreshToken !== undefined, expiresAt: tokens.expiresAt ?? null });
    return;
  }
  if (command === "refresh") {
    const [file] = args;
    const { bundle } = load(file);
    const tokens = await refreshAccessToken(io, bundle, new Date());
    save(file, { bundle: { ...bundle, access_token: tokens.accessToken, refresh_token: tokens.refreshToken ?? bundle.refresh_token,
                           scope: tokens.scope ?? bundle.scope } });
    say({ rotated: tokens.refreshToken !== undefined && tokens.refreshToken !== bundle.refresh_token, scope: tokens.scope ?? null });
    return;
  }
  throw new Error("usage: serve|authorize|exchange|refresh");
}

main().catch((error: unknown) => {
  // Kaiju's errors carry a code and never a token; print only that.
  say({ error: error instanceof Error ? ((error as { code?: string }).code ?? error.message) : "failed" });
  process.exit(1);
});
