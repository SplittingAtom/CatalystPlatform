# Operations Runbook

## Accessing the Cluster

```bash
# SSH to control plane
ssh claude@compute1.atom.splittingatom.io

# All kubectl commands require sudo
sudo kubectl get pods -n catalyst
```

## Common Operations

### Restart a Service

```bash
sudo kubectl rollout restart deployment/<name> -n catalyst
# Names: api, ui, flight-rust, shield, terminal, scheduler-worker,
#        supabase-auth, alertmanager, registry
#        postgres-exporter-catalog, postgres-exporter-app
```

### View Logs

```bash
# Follow logs
sudo kubectl logs -f deployment/<name> -n catalyst

# Last 100 lines
sudo kubectl logs deployment/<name> -n catalyst --tail=100

# Previous crashed container
sudo kubectl logs <pod-name> -n catalyst --previous
```

### Scale a Deployment

```bash
sudo kubectl scale deployment/<name> -n catalyst --replicas=2
```

### Exec into a Pod

```bash
sudo kubectl exec -it deployment/api -n catalyst -- /bin/bash
sudo kubectl exec -it postgres-0 -n catalyst -- psql -U catalyst -d iceberg_catalog
sudo kubectl exec -it supabase-db-0 -n catalyst -- psql -U supabase -d supabase
```

## Rebuilding Images

When code changes are pushed:

```bash
# rsync the source from the dev machine to compute7 (the build host), then
# build and push ON COMPUTE7; run the kubectl lines ON COMPUTE1.
ssh claude@compute7.atom.splittingatom.io
cd ~/catalyst-src

sudo docker build -t localhost:30500/catalyst/api:latest -f Dockerfile .
sudo docker push localhost:30500/catalyst/api:latest

# ⚠️ api and scheduler-worker are pinned to an image DIGEST, so a plain
# `rollout restart` redeploys the OLD image. Set the digest printed by
# `docker push` explicitly (container names: "api" and "worker"):
NEW=localhost:30500/catalyst/api@sha256:<digest-from-push-output>
sudo kubectl set image deployment/api api=$NEW -n catalyst
sudo kubectl set image deployment/scheduler-worker worker=$NEW -n catalyst
sudo kubectl rollout status deployment/api -n catalyst

# For UI changes (requires rebuild with build args; ui uses :latest, so a
# rollout restart is sufficient). Context is the REPO ROOT (monorepo
# workspaces: ui + packages/*), NOT ui/:
sudo docker build \
  --build-arg NEXT_PUBLIC_API_URL=https://catalyst-api.atom.splittingatom.io \
  --build-arg NEXT_PUBLIC_RUST_API_URL=https://catalyst-flight.atom.splittingatom.io \
  --build-arg NEXT_PUBLIC_SUPABASE_URL=https://catalyst-api.atom.splittingatom.io \
  --build-arg NEXT_PUBLIC_SUPABASE_ANON_KEY="$ANON_KEY" \
  -f ui/Dockerfile -t localhost:30500/catalyst/ui:latest .
sudo docker push localhost:30500/catalyst/ui:latest
sudo kubectl rollout restart deployment/ui -n catalyst
```

### Build host setup (compute7)

compute7 also runs pods, so builds there go through a BuildKit container limited
to 7 of the 12 CPUs and 8 GB of memory. To recreate it (Docker 29.4 from
Docker's apt repository is already installed):

```bash
sudo docker buildx create --name capped --driver docker-container \
  --driver-opt network=host,cpu-period=100000,cpu-quota=700000,memory=8g,default-load=true \
  --use --bootstrap
sudo docker buildx install   # without this, plain `docker build` ignores the limited builder
```

Check it: the first line of a build must read `building with "capped" instance`.
A cgroup parent in `daemon.json` does not limit builds. The limited builder keeps
its own cache: clear it with `sudo docker buildx prune -af`.

## Database Operations

### Who may connect

Only the services listed in `k8s/data/postgres-networkpolicy.yaml` and
`k8s/system/supabase-db-networkpolicy.yaml` reach the two databases (CAT-372). Everything else,
Foundry workspaces included, is refused. A new client needs a line there, and must retry its first
connection: k3s lets a new pod through about half a second after it starts. After a change, run
`scripts/verify-db-netpol.sh` on compute1. `kubectl exec` into the database pods always works.

### Backup

A CronJob backs up every database nightly: `docs/operations/database-backups.md`. By hand:

```bash
# Iceberg catalog DB
sudo kubectl exec postgres-0 -n catalyst -- pg_dump -U catalyst iceberg_catalog > iceberg_backup.sql

# App DB
sudo kubectl exec supabase-db-0 -n catalyst -- pg_dump -U supabase supabase > supabase_backup.sql
```

### Restore

```bash
cat iceberg_backup.sql | sudo kubectl exec -i postgres-0 -n catalyst -- psql -U catalyst -d iceberg_catalog
cat supabase_backup.sql | sudo kubectl exec -i supabase-db-0 -n catalyst -- psql -U supabase -d supabase
```

### Create a New User

```bash
# Get service key
SERVICE_KEY=$(sudo kubectl get secret catalyst-secrets -n catalyst \
  -o jsonpath='{.data.SUPABASE_SERVICE_KEY}' | base64 -d)

# Create in GoTrue
RESULT=$(sudo kubectl exec deployment/api -n catalyst -- curl -s -X POST \
  http://supabase-auth:9999/admin/users \
  -H "Authorization: Bearer $SERVICE_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"email": "user@example.com", "password": "SecurePass123", "email_confirm": true}')

# Extract user ID
USER_ID=$(echo $RESULT | python3 -c 'import sys,json; print(json.load(sys.stdin)["id"])')

# Register in Catalyst (set is_super_admin=true for admin users)
sudo kubectl exec supabase-db-0 -n catalyst -- psql -U supabase -d supabase -c "
INSERT INTO public.users (supabase_id, email, display_name, is_super_admin)
VALUES ('$USER_ID', 'user@example.com', 'Display Name', false);
"
```

## Secret Rotation

Change one entry of `catalyst-secrets` with a patch. Re-creating the whole secret with
`create secret ... | apply` removes every entry you leave out.

A service reads its secrets when it starts, so restart everything that uses the entry. To list
what uses `POSTGRES_PASSWORD`:

```bash
sudo kubectl get deploy,sts -n catalyst -o json | jq -r '.items[]
  | select([.spec.template.spec.containers[].env[]?.valueFrom.secretKeyRef.key] | index("POSTGRES_PASSWORD"))
  | "\(.kind)/\(.metadata.name)"'
```

### The key of the Runtime tokens

`COMPUTE_TOKEN_ENCRYPTION_KEY` encrypts the access token of each Runtime in
`compute.compute_workspaces.access_token_enc`. Without it the tokens are stored readable, and api and
compute log a warning.

To set it on an installation that has none, in this order, so that no pod ever meets a token it
cannot read:

1. Back up: `sudo kubectl create job --from=cronjob/db-backup db-backup-token-key -n catalyst`.
2. Add the key. The value goes from one command to the next and is not shown:

   ```bash
   python3 -c "import base64,os,json; k=base64.urlsafe_b64encode(os.urandom(32)).decode(); print(json.dumps({'stringData':{'COMPUTE_TOKEN_ENCRYPTION_KEY':k}}))" \
     | sudo kubectl patch secret catalyst-secrets -n catalyst --type merge --patch-file /dev/stdin
   ```

3. Restart `api` and `compute` and wait for both rollouts. Both read old tokens as well.
4. Encrypt the stored tokens. The first command only counts:

   ```bash
   sudo kubectl exec deploy/compute -n catalyst -- python -m core.compute.encrypt_tokens
   sudo kubectl exec deploy/compute -n catalyst -- python -m core.compute.encrypt_tokens --apply
   ```

5. Open a JupyterLab Runtime from the portal: it must open without asking for a token.

Keep a copy of the key with the backups' passphrase. If it is lost, a Runtime gets a new token when it
is started again; until then JupyterLab asks for a token.

### Catalog database logins

| Login | Key in `catalyst-secrets` | Used by |
|---|---|---|
| `catalog_app` | `CATALOG_APP_PASSWORD` | api, compute, duckdb-query, scheduler-worker, serving. Owns `iceberg_catalog`, cannot open Forgejo's database |
| `catalog_monitor` | `CATALOG_MONITOR_PASSWORD` | postgres-exporter-catalog. Statistics only |
| `catalyst` (superuser) | `POSTGRES_PASSWORD` | the nightly backup and administrators. No running service |

`scripts/db/catalog-roles.sh` creates the first two, makes a password for each key that is missing or
empty, and sets owners and rights. It can be run again at any time and restarts nothing. It needs
`catalog-roles.sql` next to it and runs on compute1. Run it on a new installation before the
services start, and after restoring the server.

**Change the services' password** (the same for `CATALOG_MONITOR_PASSWORD` and its exporter):

```bash
sudo kubectl patch secret catalyst-secrets -n catalyst --type merge -p '{"data":{"CATALOG_APP_PASSWORD":""}}'
./catalog-roles.sh
sudo kubectl rollout restart -n catalyst deployment/api deployment/scheduler-worker \
  deployment/compute deployment/duckdb-query deployment/serving
```

Until the restarts are done, open connections keep working and new ones fail.

**Change the superuser's password.** Postgres takes `POSTGRES_PASSWORD` from the environment only when
it creates its data directory, so it has to be changed in Postgres too. Nothing restarts:

```bash
NEW=$(openssl rand -base64 64 | tr -dc 'A-Za-z0-9' | head -c 32)

printf '{"data":{"POSTGRES_PASSWORD":"%s"}}' "$(printf %s "$NEW" | base64 -w0)" |
  sudo kubectl patch secret catalyst-secrets -n catalyst --type merge --patch-file /dev/stdin

printf "SET log_min_error_statement=panic; ALTER ROLE catalyst PASSWORD '%s';\n" "$NEW" |
  sudo kubectl exec -i postgres-0 -n catalyst -- psql -v ON_ERROR_STOP=1 -U catalyst -d iceberg_catalog -q
unset NEW
```

If it goes wrong, set the password again: Postgres accepts local connections inside its pod without one.

The secret's `kubectl.kubernetes.io/last-applied-configuration` annotation keeps the old value until
it is updated as well.

## Updating the TLS Certificate

The wildcard cert auto-renews via cert-manager. If it needs to be re-copied:

```bash
sudo kubectl get secret wildcard-atom-splittingatom-io-tls -n kube-system -o yaml \
  | sed 's/namespace: kube-system/namespace: catalyst/' \
  | sed 's/name: wildcard-atom-splittingatom-io-tls/name: wildcard-atom-tls/' \
  | grep -v 'resourceVersion\|uid\|creationTimestamp\|kubectl.kubernetes.io' \
  | sudo kubectl apply -f -
```

Foundry Runtimes hold copies of `wildcard-atom-tls` and `app-foundry-wildcard-tls` in their own
namespaces. The compute reconciler updates them within about a minute when the original in `catalyst`
changes; no restart is needed (CAT-407). The metric `catalyst_compute_tls_copy_expiry_timestamp_seconds`
shows the first copy to expire, and `RuntimeCertificateExpiring` fires at 14 days.

## Ingress Client IP (Traefik)

Traefik is customized through a `HelmChartConfig`
([k8s/ingress/traefik-helmchartconfig.yaml](../k8s/ingress/traefik-helmchartconfig.yaml)).
It sets `externalTrafficPolicy: Local` so the API sees the real client IP in
`X-Forwarded-For`. With the k3s default (`Cluster`) every external request
arrived as the node CNI address (`10.42.0.1`) and the per-IP login rate limiter
throttled all users as one client.

```bash
sudo kubectl apply -f k8s/ingress/traefik-helmchartconfig.yaml
sudo kubectl get svc traefik -n kube-system -o jsonpath='{.spec.externalTrafficPolicy}'
# the API-side view: login limiter keys carry the client IP
sudo kubectl exec valkey-0 -n catalyst -- valkey-cli --scan --pattern 'ratelimit:*login:ip:*'
```

Only nodes running a traefik pod accept traffic under `Local`; the DNS target
(compute1) does. Do not set k3s `node-external-ip` on any node.

## Monitoring

### Prometheus

The API runs `uvicorn --workers 2` with prometheus_client in multiprocess mode
(`PROMETHEUS_MULTIPROC_DIR`, set in the Dockerfile). `/metrics` merges every
worker's values, so `rate()`/`increase()` on `catalyst_*` counters are reliable.
Before 2026-10-31 each worker exposed its own registry and scrapes alternated
between them, which Prometheus read as constant counter resets.


- **URL:** http://192.168.1.80:30090
- **Retention:** 15 days
- **Scrape targets:** API, node exporters, postgres exporters, alertmanager, self

### Prometheus Targets Status

```bash
curl -s http://192.168.1.80:30090/api/v1/targets | python3 -c "
import sys, json
for t in json.load(sys.stdin)['data']['activeTargets']:
    print(f\"{t['labels']['job']:25s} {t['health']:6s} {t['scrapeUrl']}\")"
```

### External Grafana Integration

Point Grafana's Prometheus datasource to: `http://192.168.1.80:30090`

## Updating ConfigMaps

### Database Init Scripts

If init scripts change (only affects fresh databases):
```bash
sudo kubectl create configmap supabase-init -n catalyst \
  --from-file=/path/to/docker/supabase/init/ \
  --dry-run=client -o yaml | sudo kubectl apply -f -
```

### Applying Database Migrations

Init scripts run only when a database initializes an empty data directory —
updating the `supabase-init` ConfigMap never changes a running database.
Schema changes for the deployed cluster live in `docker/supabase/migrations/`
(every file is idempotent and safe to re-run) and are applied by hand:

```bash
sudo kubectl exec -i supabase-db-0 -n catalyst -- \
  psql -U supabase -d supabase < docker/supabase/migrations/<file>.sql
```

Apply the migration **before** rolling out an API image that depends on the
new schema. For example, `add_module_registry.sql` (creates `public.modules`
and converts the permission tables' module columns from the `module_type`
ENUM to TEXT) must be applied before deploying the module-registry API image,
or `POST /modules` and grants on dynamically registered modules will fail.

### Prometheus Config

Edit `k8s/configmaps/prometheus-config.yaml`, then:
```bash
sudo kubectl apply -f k8s/configmaps/prometheus-config.yaml
# Prometheus auto-reloads via --web.enable-lifecycle, or:
curl -X POST http://192.168.1.80:30090/-/reload
```

## Full Teardown

```bash
# WARNING: Destroys everything including persistent data
sudo kubectl delete namespace catalyst
sudo kubectl delete clusterrole catalyst-prometheus
sudo kubectl delete clusterrolebinding catalyst-prometheus
```

## Registry Maintenance

```bash
# List images in registry
curl -s http://localhost:30500/v2/_catalog

# List tags for an image
curl -s http://localhost:30500/v2/catalyst/api/tags/list

# Check registry disk usage
sudo kubectl exec deployment/registry -n catalyst -- du -sh /var/lib/registry
```
