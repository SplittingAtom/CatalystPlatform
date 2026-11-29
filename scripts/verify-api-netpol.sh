#!/usr/bin/env bash
# CAT-285 canary verification for k8s/system/api-networkpolicy.yaml.
# Run on compute1 (or anywhere with `sudo kubectl`) AFTER applying the policy.
# Creates short-lived probe pods (labelled to impersonate each legitimate
# caller) and DELETES them on exit. Read-only HTTP GET /health only.
#
#   WORKLOAD_EXPECT=allowed|denied   default allowed (policy ships with the
#                                    workload-lake-access rule; use denied
#                                    after that block has been removed)
set -uo pipefail
K="${KUBECTL:-sudo kubectl}"
NS=catalyst
WORKLOAD_EXPECT="${WORKLOAD_EXPECT:-allowed}"
IMAGE="${IMAGE:-$($K get deploy api -n $NS -o jsonpath='{.spec.template.spec.containers[0].image}')}"
TARGET="http://api.catalyst.svc.cluster.local:8000/health"
PROBE_NS="np-probe-$RANDOM"
fail=0

cleanup() { $K delete ns "$PROBE_NS" --wait=false >/dev/null 2>&1;
            for p in $PODS; do $K delete pod "$p" -n $NS --wait=false >/dev/null 2>&1; done; }
PODS=""
trap cleanup EXIT

# k3s's network-policy controller only adds a NEW pod to its rules a few
# seconds after start, and it REJECTS denied traffic (connection refused)
# rather than dropping it. So each probe retries for PROBE_WINDOW seconds:
# any success = OK; refused/timeout for the whole window = BLOCKED.
PROBE_WINDOW="${PROBE_WINDOW:-25}"
PY_RETRY="def classify(attempt):
    end = time.time() + $PROBE_WINDOW
    last = ''
    while time.time() < end:
        try:
            attempt(); return 'OK'
        except Exception as e:
            last = str(e)
        time.sleep(2)
    low = last.lower()
    return 'BLOCKED' if ('refused' in low or 'timed out' in low or 'timeout' in low) else 'ERR ' + last"

# probe <name> <namespace> <label-args...>  -> prints OK / BLOCKED
probe() {
  local name=$1 ns=$2; shift 2
  [ "$ns" = "$NS" ] && PODS="$PODS $name"
  $K run "$name" -n "$ns" --restart=Never --rm -i --quiet --image="$IMAGE" \
    --image-pull-policy=IfNotPresent "$@" --command -- python -c \
    "import urllib.request,time
$PY_RETRY
def attempt(): urllib.request.urlopen('$TARGET', timeout=5)
print(classify(attempt))" \
    2>/dev/null | tail -1
}

expect() { # <label> <want OK|BLOCKED> <got>
  if [ "$3" = "$2" ]; then echo "PASS  $1 -> $3"; else echo "FAIL  $1 -> $3 (want $2)"; fail=1; fi
}

echo "== policy present"; $K get netpol api -n $NS || { echo "policy not applied"; exit 2; }

echo "== allowed callers (impersonated by label, namespace catalyst)"
for app in prometheus flight-rust mcp foundry-mcp terminal workspaces-app api; do
  expect "$app" OK "$(probe "np-$app" $NS --labels="app.kubernetes.io/name=$app")"
done
expect "workspaces-bff" OK "$(probe np-bff $NS --labels=app=workspaces-bff)"
expect "reactions-demo" OK "$(probe np-demo $NS --labels=app.kubernetes.io/part-of=catalyst-demos,catalyst.io/demo=1)"

echo "== denied: unlabelled pod in catalyst namespace (e.g. compromised misc pod)"
expect "catalyst/unlabelled" BLOCKED "$(probe np-stranger $NS)"

echo "== denied: plain non-workspace namespace"
$K create ns "$PROBE_NS" >/dev/null
expect "$PROBE_NS/stranger" BLOCKED "$(probe np-stranger-ns "$PROBE_NS")"

echo "== denied: spoofed caller label from OUTSIDE catalyst (selectors are ns-scoped)"
expect "$PROBE_NS/label-spoof(prometheus)" BLOCKED \
  "$(probe np-spoof "$PROBE_NS" --labels=app.kubernetes.io/name=prometheus)"

echo "== namespace with ONLY component=workspace (M3: must be denied)"
$K label ns "$PROBE_NS" app.kubernetes.io/component=workspace --overwrite >/dev/null
expect "component-only-ns" BLOCKED "$(probe np-wl-half "$PROBE_NS")"

echo "== Foundry workload namespace (component=workspace AND managed-by=catalyst-compute)"
$K label ns "$PROBE_NS" app.kubernetes.io/managed-by=catalyst-compute --overwrite >/dev/null
want=OK; [ "$WORKLOAD_EXPECT" = denied ] && want=BLOCKED
expect "workload-ns (WORKLOAD_EXPECT=$WORKLOAD_EXPECT)" $want "$(probe np-wl "$PROBE_NS")"

echo "== valkey:6379 (k8s/data/valkey-networkpolicy.yaml, M1)"
vprobe() { # <name> <namespace> <label-args...> -> OK / BLOCKED
  local name=$1 ns=$2; shift 2
  [ "$ns" = "$NS" ] && PODS="$PODS $name"
  $K run "$name" -n "$ns" --restart=Never --rm -i --quiet --image="$IMAGE" \
    --image-pull-policy=IfNotPresent "$@" --command -- python -c \
    "import socket,time
$PY_RETRY
def attempt(): socket.create_connection(('valkey.catalyst.svc.cluster.local',6379),timeout=5).close()
print(classify(attempt))" 2>/dev/null | tail -1
}
expect "valkey<-flight-rust" OK "$(vprobe np-v-flight $NS --labels=app.kubernetes.io/name=flight-rust)"
expect "valkey<-catalyst/unlabelled" BLOCKED "$(vprobe np-v-stranger $NS)"
expect "valkey<-workload-ns" BLOCKED "$(vprobe np-v-wl "$PROBE_NS")"

echo "== end-to-end through Traefik"
code=$(curl -s -o /dev/null -w '%{http_code}' https://catalyst-api.atom.splittingatom.io/health)
expect "traefik public /health" 200 "$code"

echo "== kubelet probes / api health"
$K get pods -n $NS -l app.kubernetes.io/name=api
$K rollout status deploy/api -n $NS --timeout=30s

echo "== real callers still healthy (no new errors expected)"
$K logs deploy/flight-rust -n $NS --tail=20 | grep -ciE "connection refused|timed out" || true
exit $fail
