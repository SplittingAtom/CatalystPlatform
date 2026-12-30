// Catalyst query scale-out — concurrency ladder (CAT-263).
//
// Closed-model ladder: STEPS virtual users (default 1,4,8,16,32), each step held
// for STEP_DURATION, every VU looping one query at a time (no think time). One
// engine × one mix per run so results stay comparable across QS tickets.
//
//   ENGINE  duckdb      → POST $API/query/sql            (in-process DuckDB in the api)
//           datafusion  → POST $FLIGHT_HTTP/query        (rust-flight / DataFusion)
//   MIX     light       → small Lahman queries (interactive)
//           heavy       → TPC-DS sf1 scans/joins over store_sales (2.9M rows)
//
// Auth stays ON: setup() logs in as BENCH_EMAIL. The DuckDB path is rate limited per
// user (20/min default) — the bench principal needs a QUERY_RATE_LIMIT_OVERRIDES entry
// (see docs/query-scale-out/contract.md), otherwise every step past the first is 429s.
//
// Run (writes a per-step JSON summary):
//   ENGINE=duckdb MIX=light k6 run -e OUT=docs/query-scale-out/results/baseline/duckdb-light.json \
//     scripts/bench-lake/k6-concurrency.js
//
// NOT part of the frozen lake-perf contract (docs/perf-lake/contract.md); this has its own
// contract in docs/query-scale-out/contract.md.

import http from 'k6/http';
import { Counter, Rate, Trend } from 'k6/metrics';
import exec from 'k6/execution';

const API = __ENV.API || 'https://catalyst-api.atom.splittingatom.io';
const FLIGHT_HTTP = __ENV.FLIGHT_HTTP || 'https://catalyst-flight.atom.splittingatom.io';
const EMAIL = __ENV.BENCH_EMAIL || 'claude@splittingatom.com';
const PASSWORD = __ENV.BENCH_PASSWORD || __ENV.CATALYST_TEST_PASSWORD;
if (!PASSWORD) throw new Error('set BENCH_PASSWORD or CATALYST_TEST_PASSWORD');
const ENGINE = (__ENV.ENGINE || 'duckdb').toLowerCase();
const MIX = (__ENV.MIX || 'light').toLowerCase();
const STEPS = (__ENV.STEPS || '1,4,8,16,32').split(',').map((s) => parseInt(s, 10));
const STEP_SECONDS = parseInt(__ENV.STEP_SECONDS || '180', 10);
const GAP_SECONDS = parseInt(__ENV.GAP_SECONDS || '15', 10);
const REQ_TIMEOUT = __ENV.REQ_TIMEOUT || '120s';
const OUT = __ENV.OUT || `k6-concurrency-${ENGINE}-${MIX}.json`;

if (!['duckdb', 'datafusion'].includes(ENGINE)) throw new Error(`bad ENGINE ${ENGINE}`);
if (!['light', 'heavy'].includes(MIX)) throw new Error(`bad MIX ${MIX}`);

const QUERIES = {
  light: [
    'SELECT player_id, year_id, hr, rbi FROM mlb.lahman.batting WHERE year_id = 2001 ORDER BY hr DESC LIMIT 10',
    'SELECT team_id, sum(hr) AS hr FROM mlb.lahman.batting WHERE year_id BETWEEN 1990 AND 2000 GROUP BY team_id ORDER BY hr DESC LIMIT 10',
    'SELECT year_id, count(*) AS n FROM mlb.lahman.batting GROUP BY year_id ORDER BY year_id DESC LIMIT 20',
    'SELECT player_id, sum(h) AS hits FROM mlb.lahman.batting GROUP BY player_id ORDER BY hits DESC LIMIT 10',
  ],
  heavy: [
    'SELECT ss_store_sk, count(*) AS n, sum(ss_net_paid) AS paid FROM tpcds.sf1.store_sales GROUP BY ss_store_sk ORDER BY paid DESC LIMIT 20',
    'SELECT d.d_year, sum(ss.ss_ext_sales_price) AS sales FROM tpcds.sf1.store_sales ss JOIN tpcds.sf1.date_dim d ON ss.ss_sold_date_sk = d.d_date_sk GROUP BY d.d_year ORDER BY d.d_year',
    'SELECT i.i_category, sum(ss.ss_net_profit) AS profit FROM tpcds.sf1.store_sales ss JOIN tpcds.sf1.item i ON ss.ss_item_sk = i.i_item_sk GROUP BY i.i_category ORDER BY profit DESC',
    'SELECT ss_customer_sk, sum(ss_quantity) AS qty FROM tpcds.sf1.store_sales WHERE ss_customer_sk IS NOT NULL GROUP BY ss_customer_sk ORDER BY qty DESC LIMIT 25',
  ],
};

const lat = new Trend('q_latency', true);
const ok = new Counter('q_ok');
const failed = new Rate('q_failed');
const err429 = new Counter('q_err_429');
const err5xx = new Counter('q_err_5xx');
const errTimeout = new Counter('q_err_timeout');
const errOther = new Counter('q_err_other');

// One scenario per ladder step, run back to back with a short gap.
const scenarios = {};
const thresholds = {
  // Abort a run that is clearly melting the cluster (e.g. api OOM loop).
  q_failed: [{ threshold: 'rate<0.5', abortOnFail: true, delayAbortEval: '60s' }],
};
STEPS.forEach((vus, i) => {
  const name = `step_${String(vus).padStart(2, '0')}`;
  scenarios[name] = {
    executor: 'constant-vus',
    vus,
    duration: `${STEP_SECONDS}s`,
    startTime: `${i * (STEP_SECONDS + GAP_SECONDS)}s`,
    gracefulStop: REQ_TIMEOUT,
    tags: { step: String(vus) },
  };
  // Referencing tagged sub-metrics makes k6 report them per step in the summary.
  thresholds[`q_latency{step:${vus}}`] = ['p(95)>=0'];
  thresholds[`q_ok{step:${vus}}`] = ['count>=0'];
  thresholds[`q_failed{step:${vus}}`] = ['rate>=0'];
  thresholds[`q_err_429{step:${vus}}`] = ['count>=0'];
  thresholds[`q_err_5xx{step:${vus}}`] = ['count>=0'];
  thresholds[`q_err_timeout{step:${vus}}`] = ['count>=0'];
  thresholds[`q_err_other{step:${vus}}`] = ['count>=0'];
});

export const options = {
  scenarios,
  thresholds,
  summaryTrendStats: ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max', 'count'],
  setupTimeout: '60s',
};

export function setup() {
  const res = http.post(`${API}/auth/login`, JSON.stringify({ email: EMAIL, password: PASSWORD }), {
    headers: { 'Content-Type': 'application/json' },
  });
  const token = res.status === 200 ? res.json('access_token') : null;
  if (!token) throw new Error(`login failed: ${res.status} ${res.body}`);
  return { token, startedAt: new Date().toISOString() };
}

export default function (data) {
  const queries = QUERIES[MIX];
  const sql = queries[(exec.vu.idInTest + exec.vu.iterationInScenario) % queries.length];
  const url = ENGINE === 'duckdb' ? `${API}/query/sql` : `${FLIGHT_HTTP}/query`;
  const res = http.post(url, JSON.stringify({ sql }), {
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${data.token}` },
    timeout: REQ_TIMEOUT,
    tags: { name: `${ENGINE}_${MIX}` },
  });
  const step = { step: exec.scenario.name.replace('step_', '').replace(/^0/, '') };
  if (res.status === 200) {
    ok.add(1, step);
    lat.add(res.timings.duration, step);
    failed.add(false, step);
    return;
  }
  failed.add(true, step);
  if (res.status === 429) err429.add(1, step);
  else if (res.status >= 500) err5xx.add(1, step);
  else if (res.status === 0) errTimeout.add(1, step);
  else errOther.add(1, step);
}

function pick(metrics, name, vus, field) {
  const m = metrics[`${name}{step:${vus}}`];
  return m && m.values ? m.values[field] : undefined;
}

export function handleSummary(data) {
  const rows = STEPS.map((vus) => {
    const okCount = pick(data.metrics, 'q_ok', vus, 'count') || 0;
    return {
      vus,
      ok: okCount,
      req_per_s: +(okCount / STEP_SECONDS).toFixed(3),
      p50_ms: pick(data.metrics, 'q_latency', vus, 'med'),
      p95_ms: pick(data.metrics, 'q_latency', vus, 'p(95)'),
      p99_ms: pick(data.metrics, 'q_latency', vus, 'p(99)'),
      failed_rate: pick(data.metrics, 'q_failed', vus, 'rate'),
      err_429: pick(data.metrics, 'q_err_429', vus, 'count') || 0,
      err_5xx: pick(data.metrics, 'q_err_5xx', vus, 'count') || 0,
      err_timeout: pick(data.metrics, 'q_err_timeout', vus, 'count') || 0,
      err_other: pick(data.metrics, 'q_err_other', vus, 'count') || 0,
    };
  });
  const report = {
    engine: ENGINE, mix: MIX, step_seconds: STEP_SECONDS, steps: STEPS,
    started_at: data.setup_data ? data.setup_data.startedAt : null,
    finished_at: new Date().toISOString(), rows,
  };
  const lines = rows.map((r) =>
    `${String(r.vus).padStart(3)} VU  ${String(r.req_per_s).padStart(8)} req/s  p50 ${fmt(r.p50_ms)}  p95 ${fmt(r.p95_ms)}  p99 ${fmt(r.p99_ms)}  fail ${(100 * (r.failed_rate || 0)).toFixed(1)}%  (429 ${r.err_429} 5xx ${r.err_5xx} timeout ${r.err_timeout} other ${r.err_other})`);
  return {
    [OUT]: JSON.stringify(report, null, 2),
    stdout: `\n${ENGINE}/${MIX}\n${lines.join('\n')}\n`,
  };
}

function fmt(ms) {
  return ms === undefined ? '     -' : `${Math.round(ms)}ms`.padStart(8);
}
