# Deployment Guide

Step-by-step instructions for deploying Catalyst to the k3s cluster from scratch.

## Prerequisites

- SSH access to all cluster nodes as `claude` user (with sudo)
- Docker installed on compute5, the build host (compute1, the control plane, is not used for builds: its root disk is too small)
- k3s cluster running with Longhorn, Traefik, and cert-manager
- Wildcard TLS cert for `*.atom.splittingatom.io` in `kube-system` namespace
- DNS records pointing `catalyst*.atom.splittingatom.io` to a cluster node IP

## Directory Structure

All Kubernetes manifests live in `k8s/` at the project root:

```
k8s/
├── namespace.yaml           # Namespace definition
├── Makefile                 # Build and deploy automation
├── registry/                # In-cluster container registry
├── secrets/                 # Secret templates
├── configmaps/              # Prometheus, Alertmanager configs
├── data/                    # postgres, valkey, flight-rust
├── system/                  # supabase-db, supabase-auth, api, shield, terminal, scheduler-worker
├── frontend/                # ui
├── observability/           # prometheus, alertmanager, node-exporter, pg-exporters
└── ingress/                 # Traefik ingress rules
```

## Phase 0: Cluster Preparation

### 1. Create Namespace and Registry

```bash
cd k8s
make namespace
make registry
```

### 2. Configure Registry Trust on All Nodes

Create `/etc/rancher/k3s/registries.yaml` on **every node** (server and agents):

```yaml
mirrors:
  "registry.catalyst.local:30500":
    endpoint:
      - "http://registry.catalyst.local:30500"
  "localhost:30500":
    endpoint:
      - "http://localhost:30500"
```

Then restart k3s:
```bash
# On compute1 (server)
sudo systemctl restart k3s

# On compute2-4 (agents)
sudo systemctl restart k3s-agent
```

### 3. Copy TLS Secret

```bash
make copy-tls
```

### 4. Create Secrets

```bash
cp secrets/catalyst-secrets.yaml.template secrets/catalyst-secrets.yaml
# Edit secrets/catalyst-secrets.yaml with real values
make secrets
```

**To generate a JWT secret:** `openssl rand -base64 32`

**To generate Supabase keys from the JWT secret:**
```bash
JWT_SECRET="your-secret-here"
HEADER=$(echo -n '{"alg":"HS256","typ":"JWT"}' | base64 | tr -d '=' | tr '+/' '-_')

# Anon key
ANON_PAYLOAD=$(echo -n '{"role":"anon","iss":"supabase","iat":1700000000,"exp":1900000000}' | base64 | tr -d '=' | tr '+/' '-_')
ANON_SIG=$(echo -n "${HEADER}.${ANON_PAYLOAD}" | openssl dgst -sha256 -hmac "${JWT_SECRET}" -binary | base64 | tr -d '=' | tr '+/' '-_')
echo "ANON_KEY: ${HEADER}.${ANON_PAYLOAD}.${ANON_SIG}"

# Service key
SERVICE_PAYLOAD=$(echo -n '{"role":"service_role","iss":"supabase","iat":1700000000,"exp":1900000000}' | base64 | tr -d '=' | tr '+/' '-_')
SERVICE_SIG=$(echo -n "${HEADER}.${SERVICE_PAYLOAD}" | openssl dgst -sha256 -hmac "${JWT_SECRET}" -binary | base64 | tr -d '=' | tr '+/' '-_')
echo "SERVICE_KEY: ${HEADER}.${SERVICE_PAYLOAD}.${SERVICE_SIG}"
```

### 5. Create ConfigMaps

```bash
make configmaps
```

This creates ConfigMaps from:
- `docker/postgres/init/` → `postgres-init` (3 SQL files)
- `docker/supabase/init/` → `supabase-init` (20 SQL files)
- `k8s/configmaps/prometheus-config.yaml` → `prometheus-config`
- `k8s/configmaps/alertmanager-config.yaml` → `alertmanager-config`

## Phase 1: Databases

```bash
make phase1
```

This deploys postgres, supabase-db, and valkey StatefulSets and waits for all to be ready. Init scripts run automatically on first boot (PostgreSQL only executes them when the data directory is empty).

## Phase 2: Auth and Supporting Services

```bash
make phase2
```

Deploys supabase-auth, shield, and postgres exporters.

## Phase 3: Build and Push Images

Sync the source code to compute5 (the build host) and build there. `make` and
`kubectl` steps in the other phases still run on compute1, so sync the source
there as well:

```bash
# From your development machine
rsync -avz --exclude='node_modules' --exclude='.next' --exclude='.git' \
  --exclude='__pycache__' --exclude='.env' \
  /path/to/CatalystPlatform/ claude@compute5.atom.splittingatom.io:~/catalyst-src/

# On compute5
cd ~/catalyst-src

# Build all images
sudo docker build -t localhost:30500/catalyst/api:latest -f Dockerfile .
sudo docker build -t localhost:30500/catalyst/shield:latest ./shield
sudo docker build -t localhost:30500/catalyst/flight-rust:latest -f rust-flight/Dockerfile ./rust-flight
sudo docker build -t localhost:30500/catalyst/terminal:latest -f docker/terminal/Dockerfile ./docker/terminal

# UI requires build args (NEXT_PUBLIC_* vars baked at build time).
# Context is the REPO ROOT (monorepo workspaces: ui + packages/*);
# ui/Dockerfile.dockerignore scopes what enters the context.
sudo docker build \
  --build-arg NEXT_PUBLIC_API_URL=https://catalyst-api.atom.splittingatom.io \
  --build-arg NEXT_PUBLIC_RUST_API_URL=https://catalyst-flight.atom.splittingatom.io \
  --build-arg NEXT_PUBLIC_SUPABASE_URL=https://catalyst-api.atom.splittingatom.io \
  --build-arg NEXT_PUBLIC_SUPABASE_ANON_KEY="$ANON_KEY" \
  -f ui/Dockerfile -t localhost:30500/catalyst/ui:latest .

# Push all
for img in api shield flight-rust terminal ui; do
  sudo docker push localhost:30500/catalyst/$img:latest
done
```

## Phase 4: Application Tier

```bash
make phase4
```

Deploys api, scheduler-worker, flight-rust, terminal, and ui.

## Phase 5: Observability

```bash
make phase5
```

Deploys alertmanager, prometheus (with NodePort 30090), and node-exporter DaemonSet.

## Phase 6: Ingress

```bash
make phase6
```

Creates the Traefik Ingress with 3 host rules and TLS.

## Phase 7: Create Admin User

```bash
# Get the service key
SERVICE_KEY=$(sudo kubectl get secret catalyst-secrets -n catalyst \
  -o jsonpath='{.data.SUPABASE_SERVICE_KEY}' | base64 -d)

# Create user in GoTrue
sudo kubectl exec deployment/api -n catalyst -- curl -s -X POST \
  http://supabase-auth:9999/admin/users \
  -H "Authorization: Bearer $SERVICE_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"email": "admin@splittingatom.com", "password": "<choose-a-strong-password>", "email_confirm": true}'

# Note the user ID from the response, then register in Catalyst
sudo kubectl exec supabase-db-0 -n catalyst -- psql -U supabase -d supabase -c "
INSERT INTO public.users (supabase_id, email, display_name, is_super_admin)
VALUES ('<user-id>', 'admin@splittingatom.com', 'Admin', true);
"
```

## Verification

```bash
# All pods running
kubectl get pods -n catalyst

# Health checks
curl -sk https://catalyst.atom.splittingatom.io/          # UI (200)
curl -sk https://catalyst-api.atom.splittingatom.io/health # API health
curl -sk https://catalyst-flight.atom.splittingatom.io/health # Flight (OK)
curl -s http://192.168.1.80:30090/-/ready                 # Prometheus

# Prometheus targets
curl -s http://192.168.1.80:30090/api/v1/targets | python3 -c "
import sys, json
for t in json.load(sys.stdin)['data']['activeTargets']:
    print(f\"{t['labels']['job']:25s} {t['health']}\")"
```
