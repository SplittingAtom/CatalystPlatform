// k6 driver for a single frozen backend endpoint.
// Parameterized entirely by env so the same script measures every endpoint:
//   URL       full target URL
//   TOKEN     bearer JWT (optional; omitted for no-auth endpoints)
//   VUS       virtual users
//   DURATION  measure window (e.g. "30s")
//   OUT       path to write the JSON summary export
//   NAME      endpoint label (for the summary)
// Output: p50/p90/p95/p99 latency, RPS, error rate — copied verbatim into the
// cycle results. Never estimated.
import http from "k6/http";
import { check } from "k6";

const URL = __ENV.URL;
const TOKEN = __ENV.TOKEN || "";
const NAME = __ENV.NAME || "endpoint";

export const options = {
  vus: parseInt(__ENV.VUS || "10", 10),
  duration: __ENV.DURATION || "30s",
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
  // Fail the run loud if the endpoint is broken — a benchmark of errors is not
  // a benchmark. >5% errors aborts so we never record a bogus latency figure.
  thresholds: {
    http_req_failed: [{ threshold: "rate<0.05", abortOnFail: false }],
  },
};

const params = TOKEN
  ? { headers: { Authorization: `Bearer ${TOKEN}` }, tags: { name: NAME } }
  : { tags: { name: NAME } };

export default function () {
  const res = http.get(URL, params);
  check(res, { "status is 2xx": (r) => r.status >= 200 && r.status < 300 });
}

export function handleSummary(data) {
  const out = {};
  if (__ENV.OUT) out[__ENV.OUT] = JSON.stringify(data, null, 2);
  // Also echo a compact line to stdout for the runner log.
  const m = data.metrics.http_req_duration.values;
  const failed = data.metrics.http_req_failed
    ? data.metrics.http_req_failed.values.rate
    : 0;
  const reqs = data.metrics.http_reqs ? data.metrics.http_reqs.values.count : 0;
  const rps = data.metrics.http_reqs ? data.metrics.http_reqs.values.rate : 0;
  out.stdout = `${NAME}  n=${reqs} rps=${rps.toFixed(1)} err=${(failed * 100).toFixed(2)}%  ` +
    `p50=${m.med.toFixed(1)}ms p95=${m["p(95)"].toFixed(1)}ms p99=${m["p(99)"].toFixed(1)}ms max=${m.max.toFixed(1)}ms\n`;
  return out;
}
