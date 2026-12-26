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

## Mock IdP

`mock_entra.py` serves Entra-shaped discovery, JWKS, authorize (auto-approve) and token endpoints for one tenant.
`POST /mock/persona` sets the claims for the next sign-in. It takes optional `mode` values:

- `wrong_aud`, `wrong_iss`, `wrong_tid`
- `expired`, `wrong_nonce`, `auth_time_old`
- `alg_none`, `hs256`, `bad_signature`
- `overage`, `missing_oid`

`GET /mock/last` returns the last authorize request.
