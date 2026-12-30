# Entra SSO end-to-end harness (CAT-303)

This harness drives the real flow over HTTP:

> API `/auth/sso/start` → mock Entra authorize → API callback → `/auth/sso/exchange` → GoTrue session

It also covers the attack cases: forged tokens, CSRF, open redirect, linking, break-glass, the session cap and the
mapping ceiling.

The live `catalyst` namespace is **never** pointed at the mock IdP. The API under test runs locally, against a
throwaway namespace `sso-e2e` on the cluster. That namespace has its own Postgres, GoTrue v2.143.0 and Valkey, with
test-only secrets.

## Run

```bash
tests/e2e/sso/stack.sh up            # creates ns sso-e2e, clones the live *public schema only* (+ roles/groups/
                                     #   permissions/flags), applies add_entra_sso.sql, writes .env.e2e (gitignored)
tests/e2e/sso/stack.sh tunnel &      # localhost 55432 db, 59999 GoTrue, 56379 Valkey
tests/e2e/sso/stack.sh seed-admin    # break-glass super admin (setup_super_admin) with a password

set -a; . tests/e2e/sso/.env.e2e; set +a
python tests/e2e/sso/mock_entra.py 9900 &
POLARS_RTCOMPAT=1 python -m uvicorn api.main:app --host 127.0.0.1 --port 8000 &

SSO_E2E=1 python -m pytest tests/e2e/sso/test_sso_flow.py -v
tests/e2e/sso/stack.sh down          # deletes the namespace
```

Use Python 3.11 with `requirements.txt` installed; that matches the API image. The tests reset the throwaway
Valkey before each test, so the per-IP sign-in rate limit (20 per minute) doesn't trip across the suite.
`test_start_is_rate_limited_per_ip` checks that the limit still works.

The file `.env.e2e` that `stack.sh up` writes holds everything the API, the mock IdP and the tests need
(test-only secrets, the mock tenant, the API's test overrides). If a local port is taken, set it before `up` and
`tunnel`: `SSO_E2E_DB_PORT`, `SSO_E2E_AUTH_PORT`, `SSO_E2E_VALKEY_PORT`, `SSO_E2E_API_PORT`, `SSO_E2E_UI_PORT`,
`SSO_E2E_MOCK_PORT`, `SSO_E2E_CLIENT_PORT`.

## MCP sign-in (CAT-356)

`stack.sh up` also applies `add_mcp_sign_in.sql`, so the migration runs against a clone of the live schema.
The consent page is tested in a browser with a stand-in client application:

```bash
python tests/e2e/sso/mock_client.py 9910 &          # serves client metadata documents and the callback
cd ui && NEXT_PUBLIC_API_URL=$SSO_E2E_API NEXT_PUBLIC_SUPABASE_URL=$SSO_E2E_API \
  NEXT_PUBLIC_SUPABASE_ANON_KEY=$SUPABASE_ANON_KEY npx next dev -p ${SSO_E2E_UI##*:} &
SSO_E2E=1 python -m pytest tests/e2e/sso/test_oauth_consent_browser.py tests/e2e/sso/test_oauth_admin_browser.py -v
```

`test_oauth_admin_browser.py` covers Settings, Connected applications, the MCP sign-in tab under User
Management, and the revocations that go through GoTrue (password change, password reset, deactivation). It
turns sign-in for MCP off and on again and changes the two lifetimes, and puts both back when it is done.

`python -m playwright install chromium` once, if the browser is missing. The API fetches the mock client's
documents over plain http on loopback only because `.env.e2e` sets `OAUTH_TEST_INSECURE_CLIENT_ORIGINS` to that
one origin; the API logs a warning at start-up while it is set, and it is never set outside this stack.

## MCP sign-in end to end (CAT-361)

`test_mcp_sign_in_e2e.py` proves the spec's nine acceptance criteria through the two real MCP servers, with
three independent clients: an outbound client kept for this test (`mcp_oauth_client.py`), Kaiju's connector
OAuth code, and the installed `claude` command. Those clients refuse plain http and loopback addresses, as
they should, so the stack is published through the cluster's ingress under test hostnames:

```bash
tests/e2e/sso/stack.sh edge          # after `up`: adds e2e-catalyst-api., e2e-catalyst., e2e-mcp-foundry. and
                                     #   e2e-kaiju.<domain> in namespace sso-e2e, pointing at this machine, with
                                     #   the production path rules; rewrites the addresses in .env.e2e
KAIJU_REPO=<kaiju checkout> SSO_E2E_FLIGHT_IMAGE=<local image of the Flight server> \
  python tests/e2e/sso/local_stack.py start        # also: stop | restart | status
set -a; . tests/e2e/sso/.env.e2e; set +a
SSO_E2E=1 python -m pytest tests/e2e/sso/test_mcp_sign_in_e2e.py tests/e2e/sso/test_oauth_consent_browser.py \
  tests/e2e/sso/test_oauth_admin_browser.py -v
```

`local_stack.py` starts everything that runs on this machine: the two mocks, the API, compute, the console
(a production build in edge mode), both Go MCP servers with sign-in configured, Kaiju's public origin, and the
Flight server from a local image. It creates a service account for each MCP server and enters it on the
server's resource. Logs and process ids go to `tests/e2e/sso/.run/` (gitignored); the last test reads those
logs to show that no token, code or secret reached them.

- The test hostnames live only in namespace `sso-e2e` and go away with `stack.sh down`. They never route to
  the `catalyst` namespace. The routes work only while this machine is reachable from the cluster.
- **Kaiju's client** is Kaiju's own code, bundled in place from the checkout named by `KAIJU_REPO`
  (`kaiju_client/`); nothing is copied into this repo and nothing is written to Kaiju's. Its address policy
  runs with Kaiju's defaults (https, port 443, no loopback) plus the one private address of the cluster's
  ingress, the setting an operator on a private network makes. Without `KAIJU_REPO` that test is skipped.
- **Claude Code** runs with a configuration directory of its own in the test's temporary folder, so the
  developer's own Claude Code settings are neither read nor changed. Skipped when `claude` is not installed.
- **Flight** is the deployed image, copied from the build host (`docker save | docker load`), run with
  `FLIGHT_AUTH_MODE=introspection` against the API under test. Without it the Flight assertions fail: the
  criterion is not proven without the real server.
- `test_sso_flow.py` and `test_sso_browser.py` assert the `localhost` addresses of the plain mode. Run them
  in the plain mode: before `stack.sh edge`, or after `stack.sh plain` and `local_stack.py restart`.

## Mock IdP

`mock_entra.py` serves Entra-shaped discovery, JWKS, authorize (auto-approve) and token endpoints for one tenant.
`POST /mock/persona` sets the claims for the next sign-in. It takes optional `mode` values:

- `wrong_aud`, `wrong_iss`, `wrong_tid`
- `expired`, `wrong_nonce`, `auth_time_old`
- `alg_none`, `hs256`, `bad_signature`
- `overage`, `missing_oid`

`GET /mock/last` returns the last authorize request.
