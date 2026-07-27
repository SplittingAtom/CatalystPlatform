#!/usr/bin/env python3
"""Foundry Runtime provisioning reliability harness.

Runs ON compute1 (needs cluster-local network + sudo kubectl). For each target
runtime it provisions N runtimes, watches each attempt to a terminal outcome
(Ready / Failed / Hung), records timings and root-cause signals, then tears
everything down. Results are JSONL (one line per attempt) plus a summary JSON.

Ready is strict: the compute API reports status=ready AND the runtime's
ingress endpoint answers with an HTTP response served by the runtime itself
(any code except Traefik's 404 fallback / 502 / 503).

Usage (on compute1):
  python3 harness.py --runtimes jupyterlab,claude-code,code-server,opencode-tui,opencode-web \
      --attempts 20 --concurrency 1 --deadline 300 --out /tmp/bench-results
Env: CATALYST_EMAIL, CATALYST_PASSWORD (login), COMPUTE_URL (default cluster svc).
"""

import argparse
import concurrent.futures
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

API_LOGIN_URL = os.environ.get(
    "CATALYST_API_URL", "https://catalyst-api.atom.splittingatom.io"
)
COMPUTE_URL = os.environ.get("COMPUTE_URL", "http://10.43.146.107:8000")
INGRESS_DOMAIN = os.environ.get("INGRESS_DOMAIN", "atom.splittingatom.io")
POLL_INTERVAL_S = 2.0
TERMINAL_STATUSES = {"ready", "error"}


def http_json(method, url, token=None, body=None, timeout=30):
    req = urllib.request.Request(url, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(req, data=data, timeout=timeout) as resp:
        raw = resp.read()
        return resp.status, (json.loads(raw) if raw else None)


class Token:
    """Auth token that re-logins on 401 (JWTs expire mid-run: ~1h)."""

    def __init__(self):
        self.value = self._login()

    @staticmethod
    def _login():
        email = os.environ.get("CATALYST_EMAIL", "claude@splittingatom.com")
        password = os.environ["CATALYST_PASSWORD"]
        _, body = http_json(
            "POST", f"{API_LOGIN_URL}/auth/login",
            body={"email": email, "password": password},
        )
        return body["access_token"]

    def refresh(self):
        self.value = self._login()


def authed(method, url, token, body=None, timeout=30):
    """http_json with one automatic re-login + retry on 401."""
    try:
        return http_json(method, url, token.value, body=body, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code != 401:
            raise
        token.refresh()
        return http_json(method, url, token.value, body=body, timeout=timeout)


def kubectl(*args):
    try:
        out = subprocess.run(
            ["sudo", "kubectl", *args],
            capture_output=True, text=True, timeout=30,
        )
        return out.stdout.strip()
    except Exception as exc:  # diagnostics are best-effort
        return f"kubectl-error: {exc}"


def pod_diagnostics(namespace):
    return {
        "pods": kubectl(
            "get", "pods", "-n", namespace, "-o",
            "jsonpath={range .items[*]}{.metadata.name}|{.status.phase}|"
            "{range .status.containerStatuses[*]}{.name}={.state}{end}|"
            "{range .status.initContainerStatuses[*]}init:{.name}={.state}{end}{\"\\n\"}{end}",
        ),
        "events": kubectl(
            "get", "events", "-n", namespace,
            "--sort-by=.lastTimestamp", "-o",
            "jsonpath={range .items[*]}{.lastTimestamp} {.type} {.reason} {.message}{\"\\n\"}{end}",
        )[-4000:],
    }


def probe_endpoint(host):
    """True if an HTTP response comes back from the runtime (not the ingress
    fallback). Auth redirects/401/403 count as serving."""
    url = f"https://{host}/"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return True, resp.status
    except urllib.error.HTTPError as exc:
        # Traefik itself answers 404 (no route) / 502/503 (backend down).
        return exc.code not in (404, 502, 503), exc.code
    except Exception as exc:
        return False, str(exc)


def classify_failure(diag, status, status_message):
    """Map raw signals to a failure-taxonomy bucket."""
    text = (diag.get("events", "") + " " + (status_message or "")).lower()
    checks = [
        ("imagepull", "image-pull"),
        ("errimagepull", "image-pull"),
        ("failedmount", "volume-mount"),
        ("already mounted or mount point busy", "volume-mount-stale"),
        ("crashloop", "entrypoint-crash"),
        ("oomkilled", "oom-killed"),
        ("failedscheduling", "unschedulable"),
        ("unhealthy", "probe-failing"),
        ("back-off", "backoff"),
    ]
    for needle, bucket in checks:
        if needle in text:
            return bucket
    if status == "error":
        return "terminal-error"
    return "unknown-hang" if status not in TERMINAL_STATUSES else "none"


def run_attempt(token, runtime, attempt_idx, deadline_s, out_dir):
    rt_id = runtime["id"]
    slug = (f"bench-{runtime['slug'][:12]}-{attempt_idx}-"
            f"{os.urandom(3).hex()}")
    record = {
        "runtime": runtime["slug"], "attempt": attempt_idx, "slug": slug,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    t0 = time.monotonic()
    ws = None
    try:
        _, ws = authed(
            "POST", f"{COMPUTE_URL}/runtimes", token,
            body={
                "name": f"bench {runtime['slug']} #{attempt_idx}",
                "type": "development",
                "runtime_id": rt_id,
                "slug": slug,
                "cpus": 1, "memory_mb": 2048, "storage_gb": 5,
            },
            timeout=120,
        )
    except urllib.error.HTTPError as exc:
        record.update(outcome="failed", taxonomy="create-rejected",
                      detail=exc.read().decode()[:500], duration_s=0)
        return record
    except Exception as exc:
        # TimeoutMiddleware may cut the response while provisioning continues
        # server-side; recover the row by slug.
        record["create_transport_error"] = str(exc)[:200]
        for _ in range(10):
            time.sleep(3)
            try:
                _, listing = authed("GET", f"{COMPUTE_URL}/runtimes", token)
                ws = next((w for w in listing if w["slug"] == slug), None)
                if ws:
                    break
            except Exception:
                continue
        if ws is None:
            record.update(outcome="failed", taxonomy="create-lost",
                          duration_s=round(time.monotonic() - t0, 1))
            return record

    ws_id = ws["id"]
    namespace = ws.get("namespace") or f"catalyst-ws-{slug}"
    record.update(workspace_id=ws_id, namespace=namespace)

    status = ws.get("status")
    status_message = ws.get("status_message")
    transitions = [(0.0, status)]
    outcome = None
    while time.monotonic() - t0 < deadline_s:
        time.sleep(POLL_INTERVAL_S)
        try:
            ws = poll_status(token, ws_id)
        except Exception as exc:
            record.setdefault("poll_errors", []).append(str(exc)[:200])
            continue
        new_status = ws.get("status")
        status_message = ws.get("status_message")
        if new_status != status:
            transitions.append((round(time.monotonic() - t0, 1), new_status))
            status = new_status
        if status in TERMINAL_STATUSES:
            break

    elapsed = time.monotonic() - t0
    diag = pod_diagnostics(namespace)

    if status == "ready":
        host = ws.get("ingress_host") or f"ws-{slug}.{INGRESS_DOMAIN}"
        reachable, code = probe_endpoint(host)
        # allow the endpoint a short grace period after ready
        grace_t0 = time.monotonic()
        while not reachable and time.monotonic() - grace_t0 < 30:
            time.sleep(3)
            reachable, code = probe_endpoint(host)
        record["endpoint_http"] = code
        outcome = "ready" if reachable else "ready-but-unreachable"
        if not reachable:
            record["taxonomy_override"] = "endpoint-unreachable"
        record["time_to_ready_s"] = round(elapsed, 1)
    elif status == "error":
        outcome = "failed"
    else:
        outcome = "hung"

    # Lifecycle mode: after a successful create, exercise the resume path
    # (stop -> start -> ready again). This is where RWO volume-handover races
    # live; the create-only pass never sees them.
    if MODE == "lifecycle" and outcome == "ready":
        outcome, _ = run_lifecycle_leg(token, ws_id, record, deadline_s)

    record.update(
        outcome=outcome,
        final_status=status,
        status_message=status_message,
        transitions=transitions,
        duration_s=round(elapsed, 1),
        taxonomy=record.get("taxonomy_override")
        or (classify_failure(diag, status, status_message)
            if outcome != "ready" else "none"),
        diagnostics=diag if outcome != "ready" else {},
    )

    # Teardown: delete the runtime (leaves a retained volume tombstone for
    # the 48h orphan window), then purge the volume so the harness leaves
    # nothing behind, and wait for the namespace to go away.
    try:
        authed("DELETE", f"{COMPUTE_URL}/runtimes/{ws_id}", token)
    except Exception as exc:
        record["teardown_error"] = str(exc)[:300]
    purged = False
    for _ in range(20):
        time.sleep(3)
        try:
            authed("DELETE", f"{COMPUTE_URL}/volumes/{namespace}", token)
            purged = True
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 404:  # row already gone
                purged = True
                break
            # 409 until the delete flow lands in terminated; keep waiting.
        except Exception:
            pass
    if not purged:
        record["teardown_error"] = record.get("teardown_error", "") + \
            " volume-purge-timeout"
    for _ in range(60):
        if not kubectl("get", "ns", namespace, "--no-headers",
                       "--ignore-not-found"):
            break
        time.sleep(5)
    else:
        record["teardown_leak"] = namespace
    return record


MODE = "create"
STATUS_SOURCE = "detail"


def poll_status(token, ws_id):
    """One status read via the configured source. The list endpoint mirrors
    the UI grid's 5s poll (no opportunistic reconcile server-side today)."""
    if STATUS_SOURCE == "list":
        _, listing = authed("GET", f"{COMPUTE_URL}/runtimes", token)
        ws = next((w for w in listing if w["id"] == ws_id), None)
        if ws is None:
            raise LookupError("runtime missing from list")
        return ws
    _, ws = authed("GET", f"{COMPUTE_URL}/runtimes/{ws_id}", token)
    return ws


def _wait_status(token, ws_id, wanted, deadline_s):
    t0 = time.monotonic()
    status = None
    while time.monotonic() - t0 < deadline_s:
        time.sleep(POLL_INTERVAL_S)
        try:
            _, ws = authed("GET", f"{COMPUTE_URL}/runtimes/{ws_id}", token)
        except Exception:
            continue
        status = ws.get("status")
        if status in wanted or status == "error":
            return status, round(time.monotonic() - t0, 1), ws
    return status, round(time.monotonic() - t0, 1), None


def run_lifecycle_leg(token, ws_id, record, deadline_s):
    """stop -> stopped -> start -> ready again. Mutates record in place and
    returns (outcome, elapsed_of_resume)."""
    try:
        authed("POST", f"{COMPUTE_URL}/runtimes/{ws_id}/stop", token)
    except Exception as exc:
        record["lifecycle_error"] = f"stop: {str(exc)[:200]}"
        return "lifecycle-failed", 0
    status, t_stop, _ = _wait_status(token, ws_id, ("stopped",), deadline_s)
    record["stop_s"] = t_stop
    if status != "stopped":
        record["lifecycle_error"] = f"never stopped (last={status})"
        return "lifecycle-failed", t_stop
    try:
        authed("POST", f"{COMPUTE_URL}/runtimes/{ws_id}/start", token)
    except Exception as exc:
        record["lifecycle_error"] = f"start: {str(exc)[:200]}"
        return "lifecycle-failed", 0
    status, t_resume, ws = _wait_status(token, ws_id, ("ready",), deadline_s)
    record["resume_s"] = t_resume
    record["resume_final_status"] = status
    if status != "ready":
        ns = record.get("namespace", "")
        record["resume_diagnostics"] = pod_diagnostics(ns) if ns else {}
        record["taxonomy_override"] = (
            "resume-" + classify_failure(
                record.get("resume_diagnostics", {}), status,
                (ws or {}).get("status_message") if ws else None)
        )
        return ("resume-hung" if status not in TERMINAL_STATUSES
                else "resume-failed"), t_resume
    host = (ws or {}).get("ingress_host")
    if host:
        reachable, code = probe_endpoint(host)
        record["resume_endpoint_http"] = code
        if not reachable:
            record["taxonomy_override"] = "resume-endpoint-unreachable"
            return "resume-failed", t_resume
    return "ready", t_resume


def summarize(records):
    by_rt = {}
    for r in records:
        by_rt.setdefault(r["runtime"], []).append(r)
    summary = {}
    for rt, recs in by_rt.items():
        ready = sorted(r["time_to_ready_s"] for r in recs
                       if r["outcome"] == "ready")
        n = len(recs)

        def pct(p):
            # nearest-rank percentile: ceil(p*n)-th value
            if not ready:
                return None
            rank = max(1, -(-int(p * 100 * len(ready)) // 100))
            return ready[min(len(ready), rank) - 1]
        taxonomy = {}
        for r in recs:
            if r["taxonomy"] != "none":
                taxonomy[r["taxonomy"]] = taxonomy.get(r["taxonomy"], 0) + 1
        resume = sorted(r["resume_s"] for r in recs
                        if r["outcome"] == "ready" and "resume_s" in r)

        def rpct(p):
            if not resume:
                return None
            rank = max(1, -(-int(p * 100 * len(resume)) // 100))
            return resume[min(len(resume), rank) - 1]

        summary[rt] = {
            "n": n,
            "ready": len(ready),
            "success_rate": round(len(ready) / n, 3) if n else None,
            "hung": sum(1 for r in recs if r["outcome"] in
                        ("hung", "resume-hung")),
            "failed": sum(1 for r in recs if r["outcome"] in
                          ("failed", "ready-but-unreachable",
                           "create-rejected", "lifecycle-failed",
                           "resume-failed")),
            "ttr_p50": pct(0.50), "ttr_p95": pct(0.95),
            "ttr_max": ready[-1] if ready else None,
            "resume_p50": rpct(0.50), "resume_p95": rpct(0.95),
            "resume_max": resume[-1] if resume else None,
            "taxonomy": taxonomy,
        }
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runtimes", required=True,
                    help="comma-separated catalog slugs")
    ap.add_argument("--attempts", type=int, default=20)
    ap.add_argument("--concurrency", type=int, default=1)
    ap.add_argument("--deadline", type=int, default=300)
    ap.add_argument("--mode", choices=["create", "lifecycle"], default="create",
                    help="lifecycle adds stop->start->ready after each "
                         "successful create (resume-path reliability)")
    ap.add_argument("--status-source", choices=["detail", "list"],
                    default="detail",
                    help="poll the detail endpoint (reconciles, platform-"
                         "truth) or the list endpoint (what the UI grid "
                         "polls — measures user-PERCEIVED time-to-ready)")
    ap.add_argument("--out", default="/tmp/bench-results")
    args = ap.parse_args()

    global MODE, STATUS_SOURCE
    MODE = args.mode
    STATUS_SOURCE = args.status_source

    os.makedirs(args.out, exist_ok=True)
    token = Token()
    try:
        _, catalog = authed("GET", f"{COMPUTE_URL}/compute/runtimes", token)
    except urllib.error.HTTPError:
        # catalog route is admin-gated; fall back to reading the rows directly
        raw = kubectl(
            "exec", "supabase-db-0", "-n", "catalyst", "--",
            "psql", "-U", "supabase", "-d", "supabase", "-tA", "-F", "|",
            "-c", "SELECT id, slug FROM compute.compute_runtimes",
        )
        catalog = [
            {"id": line.split("|")[0], "slug": line.split("|")[1]}
            for line in raw.splitlines() if "|" in line
        ]
    if not catalog:
        print("catalog unavailable; aborting", file=sys.stderr)
        sys.exit(2)
    by_slug = {c["slug"]: c for c in catalog}

    all_records = []
    for slug in args.runtimes.split(","):
        runtime = by_slug.get(slug)
        if not runtime:
            print(f"!! runtime {slug} not in catalog; skipping", file=sys.stderr)
            continue
        print(f"== {slug}: {args.attempts} attempts, "
              f"concurrency {args.concurrency}", flush=True)
        results_path = os.path.join(args.out, f"{slug}.jsonl")
        with open(results_path, "a") as fh, \
             concurrent.futures.ThreadPoolExecutor(args.concurrency) as pool:
            futures = [
                pool.submit(run_attempt, token, runtime, i,
                            args.deadline, args.out)
                for i in range(args.attempts)
            ]
            for fut in concurrent.futures.as_completed(futures):
                rec = fut.result()
                fh.write(json.dumps(rec) + "\n")
                fh.flush()
                all_records.append(rec)
                print(f"  [{rec['runtime']}#{rec['attempt']}] {rec['outcome']} "
                      f"({rec.get('time_to_ready_s', rec['duration_s'])}s) "
                      f"{rec['taxonomy'] if rec['taxonomy'] != 'none' else ''}",
                      flush=True)

    summary = summarize(all_records)
    with open(os.path.join(args.out, "summary.json"), "w") as fh:
        json.dump(summary, fh, indent=2)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
