// Catalyst lake-perf — Workstream A backend load test (Cycle 0 baseline).
//
// Read-only mix over the hot API paths, per docs/perf-lake/results/cycle-0/backend-recon.md.
// Respects the per-user query rate limit (20/min, 200/hr on /query/sql & /export/arrow)
// by (a) minting N tokens in setup so query load spreads across identities, and
// (b) keeping the rate-limited POST /query/sql at a low weight.
//
// This is part of the FROZEN CONTRACT (Cycle 0). Do not change mid-run.
//
// Run:
//   API=https://catalyst-api.atom.splittingatom.io \
//   BENCH_EMAIL=claude@splittingatom.com BENCH_PASSWORD="$CATALYST_TEST_PASSWORD" \
//   k6 run --summary-export docs/perf-lake/results/cycle-0/k6-backend.json \
//     scripts/bench-lake/k6-backend.js
//
// NOTE: uses ONE bench user (claude). Minting "N tokens" from the same user still
// shares that user's rate-limit bucket (limiter keys on user id, not token), so the
// 10% POST weight is the real 429 guard here. Kept modest per the recon.

import http from 'k6/http';
import { check, sleep } from 'k6';
import { Rate, Trend } from 'k6/metrics';

const API = __ENV.API || 'https://catalyst-api.atom.splittingatom.io';
const EMAIL = __ENV.BENCH_EMAIL || 'claude@splittingatom.com';
const PASSWORD = __ENV.BENCH_PASSWORD || __ENV.CATALYST_TEST_PASSWORD;
if (!PASSWORD) throw new Error('set BENCH_PASSWORD or CATALYST_TEST_PASSWORD');
const VUS = parseInt(__ENV.BENCH_VUS || '15', 10);
const DURATION = __ENV.BENCH_DURATION || '60s';

// Per-endpoint latency, so a slow describe doesn't hide behind a fast GET.
const errRate = new Rate('endpoint_errors');
const rlRate = new Rate('rate_limited_429');
const tQuerySql = new Trend('lat_query_sql', true);
const tTableGet = new Trend('lat_table_get', true);
const tDataGet = new Trend('lat_data_get', true);
const tDescribe = new Trend('lat_describe', true);
const tNamespaces = new Trend('lat_namespaces', true);
const tIcebergLoad = new Trend('lat_iceberg_load', true);

export const options = {
  scenarios: {
    backend_read_mix: {
      executor: 'constant-vus',
      vus: VUS,
      duration: DURATION,
      gracefulStop: '10s',
    },
  },
  thresholds: {
    // 429s are an expected signal on the rate-limited path, not a cluster failure;
    // track them separately and keep the true-error budget tight.
    endpoint_errors: ['rate<0.02'],
    http_req_duration: ['p(95)<1500', 'p(99)<3000'],
    checks: ['rate>0.98'],
  },
};

// Rotating read-only SELECTs (all confirmed 200 in recon). LIMITed, snake_case cols.
const SQL_ROTATION = [
  'SELECT player_id, year_id, hr, rbi FROM mlb.lahman.batting WHERE year_id = 2001 LIMIT 10',
  'SELECT COUNT(*) AS n FROM mlb.lahman.batting WHERE year_id >= 2010',
  'SELECT year_id, SUM(hr) AS hrs FROM mlb.lahman.batting GROUP BY year_id ORDER BY year_id DESC LIMIT 10',
  'SELECT player_id, SUM(hr) AS career_hr FROM mlb.lahman.batting GROUP BY player_id ORDER BY career_hr DESC LIMIT 10',
];

export function setup() {
  const res = http.post(
    `${API}/auth/login`,
    JSON.stringify({ email: EMAIL, password: PASSWORD }),
    { headers: { 'Content-Type': 'application/json' }, timeout: '20s' },
  );
  const token = res.json('access_token');
  if (!token) {
    throw new Error(`login failed: HTTP ${res.status} ${String(res.body).slice(0, 120)}`);
  }
  return { token };
}

function authGet(url, tag, trend, token) {
  const res = http.get(url, {
    headers: { Authorization: `Bearer ${token}` },
    tags: { name: tag },
    timeout: '30s',
  });
  trend.add(res.timings.duration);
  const ok = check(res, { [`${tag} 200`]: (r) => r.status === 200 });
  errRate.add(!ok);
  rlRate.add(res.status === 429);
  return res;
}

export default function (data) {
  const token = data.token;
  const r = Math.random();

  if (r < 0.4) {
    // 40% — GET table query (NOT query-rate-limited)
    authGet(`${API}/query/mlb.lahman/batting?limit=100`, 'table_get', tTableGet, token);
  } else if (r < 0.6) {
    // 20% — GET data explore with random offset
    const offset = Math.floor(Math.random() * 1000);
    authGet(`${API}/data/mlb/lahman/batting?limit=100&offset=${offset}`, 'data_get', tDataGet, token);
  } else if (r < 0.75) {
    // 15% — GET table describe (cheap)
    authGet(`${API}/tables/catalog/mlb/lahman/batting`, 'describe', tDescribe, token);
  } else if (r < 0.85) {
    // 10% — GET namespace list (cheap catalog read)
    authGet(`${API}/namespaces`, 'namespaces', tNamespaces, token);
  } else if (r < 0.95) {
    // 10% — POST /query/sql (rate-limited: rotate the 4 recon queries)
    const sql = SQL_ROTATION[Math.floor(Math.random() * SQL_ROTATION.length)];
    const res = http.post(`${API}/query/sql`, JSON.stringify({ sql }), {
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      tags: { name: 'query_sql' },
      timeout: '30s',
    });
    tQuerySql.add(res.timings.duration);
    // 429 is the rate limiter, not a server error — exclude from the error budget.
    const ok = check(res, { 'query_sql 200|429': (x) => x.status === 200 || x.status === 429 });
    errRate.add(!ok);
    rlRate.add(res.status === 429);
  } else {
    // 5% — GET iceberg load table (returns S3 creds in body — do NOT log body)
    authGet(
      `${API}/v1/catalyst/namespaces/mlb.lahman/tables/batting`,
      'iceberg_load',
      tIcebergLoad,
      token,
    );
  }

  // Pace: 0.5-1.0s between iterations → 15 VUs ≈ 15-30 rps aggregate.
  sleep(0.5 + Math.random() * 0.5);
}
