# Environment Variable Mapping

How environment variables changed from Docker Compose to Kubernetes.

## Docker Compose → k8s Service DNS

| Variable | Docker Compose Value | k8s Value |
|----------|---------------------|-----------|
| CATALOG_PG_HOST | localhost / postgres | postgres |
| CATALOG_PG_PORT | 5432 | 5432 |
| APP_DB_HOST | localhost / supabase-db | supabase-db |
| APP_DB_PORT | 5433 (host) → 5432 (container) | 5432 |
| VALKEY_HOST | localhost / valkey | valkey |
| VALKEY_PORT | 6379 | 6379 |
| S3_ENDPOINT | http://minio:9000 | http://192.168.1.5:9000 |
| ICEBERG_REST_URI | http://api:8000/v1/catalyst | http://api:8000/v1/catalyst |
| SHIELD_URL | http://localhost:8818 | http://shield:8818 |
| CORS_ALLOWED_ORIGINS | http://192.168.1.18:3000 | https://catalyst.atom.splittingatom.io |
| PLATFORM_URL | 192.168.1.18 | catalyst-api.atom.splittingatom.io |
| SUPABASE_URL | http://192.168.1.18:9999 | http://supabase-auth:9999 |
| GOTRUE_SITE_URL | http://192.168.1.18:3000 | https://catalyst.atom.splittingatom.io |
| API_EXTERNAL_URL | http://192.168.1.18:9999 | http://supabase-auth:9999 |

## Key Differences

### APP_DB_PORT
In Docker Compose, the Supabase DB was exposed on host port 5433 (mapped to container port 5432). In k8s, the service exposes port 5432 directly. The API deployment uses `APP_DB_PORT=5432`.

### S3_ENDPOINT
MinIO remains external at 192.168.1.5. Pods in k3s with flannel networking can reach LAN addresses directly — no `extra_hosts` needed.

### FLIGHT_RUST_* Variables
**Critical:** Kubernetes auto-injects env vars for every Service in the namespace. The `flight-rust` service generates `FLIGHT_RUST_PORT=tcp://...` which collides with the app expecting an integer. The API and scheduler-worker deployments explicitly set `FLIGHT_RUST_PORT=8816` to override.

## Secrets (via secretKeyRef)

These values are stored in the `catalyst-secrets` Kubernetes Secret and injected via `valueFrom.secretKeyRef`:

| Secret Key | Used In |
|------------|---------|
| POSTGRES_PASSWORD | api, postgres-exporter-catalog |
| SUPABASE_DB_PASSWORD | api, scheduler-worker, supabase-auth, shield, postgres-exporter-app |
| SUPABASE_JWT_SECRET | api, supabase-auth, flight-rust |
| SUPABASE_ANON_KEY | api |
| SUPABASE_SERVICE_KEY | api |
| S3_ACCESS_KEY | api |
| S3_SECRET_KEY | api |

## Build-time Variables (UI)

These are compiled into the Next.js client bundle during `docker build`:

| Variable | Value |
|----------|-------|
| NEXT_PUBLIC_API_URL | https://catalyst-api.atom.splittingatom.io |
| NEXT_PUBLIC_RUST_API_URL | https://catalyst-flight.atom.splittingatom.io |
| NEXT_PUBLIC_SUPABASE_URL | https://catalyst-api.atom.splittingatom.io |
| NEXT_PUBLIC_SUPABASE_ANON_KEY | (from secrets) |

Changing these requires rebuilding the UI image.
