# S3 Gateway Proxy Specification

## Overview

Add a dedicated S3 gateway proxy service that sits between all Catalyst data consumers (Python API, Rust Flight, PyIceberg) and MinIO/S3 storage. The gateway enforces per-user, per-namespace access control at the S3 object level, integrating with Catalyst's existing GBAC (Group-Based Access Control) system. No raw S3 credentials are ever distributed to clients.

---

## Motivation

Today, the Python API distributes raw S3 bucket credentials to any service that calls the Iceberg REST Catalog `LoadTable` endpoint. Once a service has those credentials, it has full read/write access to the entire bucket — there is no namespace-level or table-level scoping.

This creates several security gaps:

- **Lateral access**: A user with access to `baseball.mlb.batting` receives credentials that also unlock every other table in the Gold bucket
- **Credential leakage**: Long-lived credentials returned in API responses can be logged, cached, or exfiltrated
- **No audit trail**: There is no record of which user accessed which S3 object
- **No revocation**: Revoking access requires rotating the entire bucket's credentials, affecting all users
- **External tool risk**: Tools like Trino or Spark that consume the REST Catalog get unrestricted bucket access

The S3 gateway eliminates these gaps by becoming the single point of S3 access, enforcing GBAC policies on every object operation.

---

## Architecture

```
┌──────────────────────────────────────────────────────────────────────────┐
│                            CLIENTS                                       │
│     Python API (boto3)  │  Rust Flight (object_store)  │  PyIceberg     │
└─────────────┬───────────┴──────────────┬───────────────┴────────────────┘
              │                          │
              │  S3 API (GetObject, PutObject, ListObjects, etc.)
              │  + X-Gateway-Token header (short-lived, scoped)
              ▼                          ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                        S3 GATEWAY PROXY                                  │
│                        Port: 9100 (internal)                             │
│                                                                          │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │  1. TOKEN VALIDATION                                               │  │
│  │     - Verify X-Gateway-Token (JWT, short-lived)                    │  │
│  │     - Extract: user_id, allowed_paths[], permissions (r/w/rw)      │  │
│  │     - Reject expired or malformed tokens                           │  │
│  └────────────────────────────────────────────────────────────────────┘  │
│                                                                          │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │  2. PATH-BASED ACCESS CONTROL                                      │  │
│  │     - Match request path against allowed_paths[] in token          │  │
│  │     - Enforce read vs write permission per path prefix             │  │
│  │     - Example: s3://catalystbronze/warehouse/mlb_raw/* → read-only │  │
│  └────────────────────────────────────────────────────────────────────┘  │
│                                                                          │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │  3. AUDIT LOGGING                                                  │  │
│  │     - Log: user_id, operation, bucket, key, timestamp, status      │  │
│  │     - Structured JSON logs (parseable by Grafana/Loki)             │  │
│  │     - Emit Prometheus metrics (requests, bytes, latency)           │  │
│  └────────────────────────────────────────────────────────────────────┘  │
│                                                                          │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │  4. REQUEST FORWARDING                                             │  │
│  │     - Re-sign request with real bucket credentials (from config)   │  │
│  │     - Forward to MinIO using service account credentials           │  │
│  │     - Stream response back to client (no buffering for large obj)  │  │
│  └────────────────────────────────────────────────────────────────────┘  │
│                                                                          │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │  5. RATE LIMITING                                                  │  │
│  │     - Per-user request rate limits                                 │  │
│  │     - Per-user bandwidth limits (optional)                         │  │
│  │     - Global circuit breaker for MinIO health                      │  │
│  └────────────────────────────────────────────────────────────────────┘  │
└──────────────────────┬───────────────────────────────────────────────────┘
                       │  Authenticated with per-bucket service credentials
                       ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                           MinIO / S3                                      │
│                        192.168.1.5:9000                                   │
│                                                                          │
│   catalystbronze  │  catalystsilver  │  catalyst  │  sandbox             │
└──────────────────────────────────────────────────────────────────────────┘
```

---

## Token Model

### Gateway Token (JWT)

The Python API mints short-lived gateway tokens instead of distributing raw S3 credentials. Tokens are scoped to specific paths and permissions.

```json
{
  "sub": "user-uuid-1234",
  "iss": "catalyst-api",
  "iat": 1706140800,
  "exp": 1706141700,
  "scope": "s3-gateway",
  "grants": [
    {
      "bucket": "catalyst",
      "prefix": "warehouse/mlb/batting/",
      "permissions": ["s3:GetObject", "s3:ListBucket"]
    },
    {
      "bucket": "catalyst",
      "prefix": "warehouse/mlb/pitching/",
      "permissions": ["s3:GetObject", "s3:ListBucket"]
    }
  ]
}
```

| Field | Description |
|-------|-------------|
| `sub` | Catalyst user ID (from JWT or API key identity) |
| `exp` | Expiry — 15 minutes default, configurable |
| `grants[].bucket` | Target S3 bucket |
| `grants[].prefix` | Allowed key prefix (namespace + table path) |
| `grants[].permissions` | S3 actions: `GetObject`, `PutObject`, `ListBucket`, `DeleteObject` |

### Token Lifecycle

```
1. Client authenticates with Catalyst (JWT or API key)
2. Client calls LoadTable via Iceberg REST Catalog
3. Python API resolves GBAC permissions for user + namespace
4. Python API mints gateway token scoped to allowed paths
5. LoadTable response returns:
   - s3.endpoint = http://s3-gateway:9100  (gateway, NOT MinIO)
   - s3.access-key-id = <gateway-token>
   - s3.secret-access-key = <gateway-signing-secret>
   (These map to standard S3 auth headers — the gateway interprets them)
6. Client uses standard S3 SDK to read data via gateway
7. Gateway validates token, checks path ACL, proxies to MinIO
8. Token expires after 15 minutes — client must re-call LoadTable for fresh token
```

### Credential Mapping

The S3 protocol requires `access_key_id` and `secret_access_key`. The gateway repurposes these fields:

| S3 Field | Gateway Usage |
|----------|---------------|
| `access_key_id` | Gateway JWT token (base64url-encoded) |
| `secret_access_key` | HMAC signing key (derived from gateway shared secret + token ID) |

This allows standard S3 clients (boto3, `object_store` crate, AWS CLI) to work with the gateway without modification — they just point at a different endpoint.

---

## GBAC Integration

### Permission Mapping

The gateway bridges Catalyst's module-level GBAC permissions to S3 path-level ACLs:

| GBAC Permission | S3 Gateway Effect |
|-----------------|-------------------|
| `catalog:reader` | `GetObject`, `ListBucket` on namespaces the user can read |
| `catalog:contributor` | Above + `PutObject` on namespaces the user can write |
| `ingestion:contributor` | `PutObject`, `DeleteObject` on Bronze/Silver namespace paths |
| `query:reader` | `GetObject`, `ListBucket` on all namespaces (read-only query) |
| `super_admin` | Full access to all buckets and paths |

### Namespace → Path Resolution

```
GBAC says user can read namespace "mlb" in catalog "baseball"
  → Namespace "mlb" has tier = Gold → bucket = "catalyst"
  → Table paths: s3://catalyst/warehouse/mlb/*
  → Gateway token grants: GetObject + ListBucket on catalyst/warehouse/mlb/*
```

For users with access to multiple namespaces, the token contains multiple grants:

```json
{
  "grants": [
    {"bucket": "catalyst", "prefix": "warehouse/mlb/", "permissions": ["s3:GetObject", "s3:ListBucket"]},
    {"bucket": "catalystbronze", "prefix": "warehouse/mlb_raw/", "permissions": ["s3:GetObject", "s3:PutObject"]}
  ]
}
```

### Auth-Disabled Mode

When `auth_enabled = false` (default development mode):
- Gateway still runs but accepts a static development token
- All paths allowed with full permissions
- Audit logging still active (records operations as "anonymous")
- This preserves the security posture for production while not blocking development

---

## Gateway Implementation

### Technology Choice: Rust

The gateway is implemented in Rust for:
- **Performance**: Zero-copy proxying of large Parquet files (multi-GB)
- **Consistency**: Same language as the Rust Flight server
- **Memory safety**: No GC pauses during streaming transfers
- **Ecosystem**: `hyper` for HTTP, `aws-sdk-s3` for signing, `jsonwebtoken` for JWT

### Service Configuration

```toml
# s3-gateway/config.toml (or environment variables)

[server]
listen_addr = "0.0.0.0:9100"
max_connections = 1000

[auth]
jwt_secret = "${S3_GATEWAY_JWT_SECRET}"       # shared with Python API
token_ttl_seconds = 900                        # 15 minutes
clock_skew_seconds = 30

[backends]
# Loaded from storage_buckets table via Python API at startup
# Refreshed every 60 seconds
config_refresh_url = "http://api:8000/storage/buckets"
config_refresh_interval_seconds = 60

[rate_limit]
requests_per_second_per_user = 100
burst_size = 200
bandwidth_mbps_per_user = 500                  # optional

[logging]
format = "json"
level = "info"
audit_enabled = true

[metrics]
prometheus_endpoint = "/metrics"
```

### S3 Operations Supported

| Operation | Supported | Notes |
|-----------|-----------|-------|
| `GetObject` | Yes | Primary read path (Parquet files) |
| `HeadObject` | Yes | Metadata checks |
| `ListObjectsV2` | Yes | Directory listing, prefix scoped |
| `PutObject` | Yes | Ingestion, materialized view writes |
| `DeleteObject` | Yes | Table drops, maintenance |
| `CreateMultipartUpload` | Yes | Large file ingestion |
| `UploadPart` | Yes | Multipart continuation |
| `CompleteMultipartUpload` | Yes | Multipart finalization |
| `AbortMultipartUpload` | Yes | Cleanup |
| `CopyObject` | Phase 2 | Table compaction |
| `GetBucketLocation` | Yes | Required by some S3 clients |

### Request Flow (Detail)

```
Client                    Gateway                         MinIO
  │                         │                               │
  │  GET /catalyst/warehouse/mlb/batting/data/00001.parquet │
  │  Authorization: AWS4-HMAC-SHA256 (using gateway token)  │
  │ ───────────────────────►│                               │
  │                         │                               │
  │                    1. Extract token from AWS auth header │
  │                    2. Verify JWT signature + expiry      │
  │                    3. Check: does grants[] allow         │
  │                       bucket=catalyst,                   │
  │                       prefix=warehouse/mlb/batting/?     │
  │                    4. Check: is GetObject in permissions?│
  │                         │                               │
  │                    [If denied → 403 Forbidden]          │
  │                         │                               │
  │                    5. Look up real credentials for       │
  │                       bucket "catalyst" from config      │
  │                    6. Re-sign request with real creds    │
  │                         │                               │
  │                         │  GET /catalyst/warehouse/...   │
  │                         │  Authorization: AWS4-HMAC-SHA256│
  │                         │  (using real MinIO credentials)│
  │                         │ ─────────────────────────────► │
  │                         │                               │
  │                         │  200 OK + Parquet data stream  │
  │                         │ ◄───────────────────────────── │
  │                         │                               │
  │                    7. Stream response to client          │
  │                    8. Log audit entry                    │
  │                    9. Update metrics                     │
  │                         │                               │
  │  200 OK + Parquet data  │                               │
  │ ◄───────────────────────│                               │
```

---

## Changes to Existing Components

### Python API (`api/routes/iceberg_rest.py`)

**LoadTable response changes:**

Before (raw credentials):
```json
{
  "config": {
    "s3.endpoint": "http://minio:9000",
    "s3.access-key-id": "minio-admin-key",
    "s3.secret-access-key": "minio-admin-secret"
  }
}
```

After (gateway token):
```json
{
  "config": {
    "s3.endpoint": "http://s3-gateway:9100",
    "s3.access-key-id": "eyJhbGciOiJIUzI1NiIs...",
    "s3.secret-access-key": "hmac-derived-signing-key"
  }
}
```

**New internal module** `core/s3_gateway_tokens.py`:
- `mint_gateway_token(user_id, namespace, tier, permissions)` → JWT string
- `derive_signing_key(token_id, shared_secret)` → HMAC key
- Uses same `JWT_SECRET` signing approach as auth system (but separate secret)

### Rust Flight Server (`rust-flight/src/`)

**No code changes required** for basic operation:
- Already reads `s3.endpoint`, `s3.access-key-id`, `s3.secret-access-key` from LoadTable response
- Gateway is transparent — it speaks standard S3 protocol
- Token refresh happens naturally: each query calls LoadTable → gets fresh token

**Optional enhancement** (Phase 2):
- Cache gateway tokens per namespace with TTL-aware refresh
- Retry with fresh token on 401/403 from gateway

### Storage Repository (`core/storage_repository.py`)

- Real bucket credentials are no longer returned to external callers
- New method: `get_bucket_credentials_internal()` — used only by gateway config endpoint
- Existing `resolve_bucket()` returns gateway endpoint + token instead of raw creds
- S3 file browser route (`/storage/buckets/{id}/browse`) updated to go through gateway

### Docker Compose

New service:
```yaml
s3-gateway:
  build: ./s3-gateway
  container_name: catalyst-s3-gateway
  ports: []                              # No host port — internal only
  networks:
    - catalyst-network
  environment:
    S3_GATEWAY_JWT_SECRET: ${S3_GATEWAY_JWT_SECRET}
    CONFIG_API_URL: http://api:8000
    LOG_LEVEL: info
  extra_hosts:
    - "minio:192.168.1.5"
  deploy:
    resources:
      limits:
        memory: 512M
        cpus: '2'
  security_opt:
    - no-new-privileges:true
  cap_drop:
    - ALL
```

### Configuration

New environment variables in `.env`:

| Variable | Description | Default |
|----------|-------------|---------|
| `S3_GATEWAY_ENABLED` | Enable gateway (false = direct MinIO access) | `false` |
| `S3_GATEWAY_JWT_SECRET` | Shared secret for gateway token signing | (required when enabled) |
| `S3_GATEWAY_URL` | Internal URL of gateway | `http://s3-gateway:9100` |
| `S3_GATEWAY_TOKEN_TTL` | Token expiry in seconds | `900` |

New feature flag: `s3_gateway_enabled` — allows gradual rollout

---

## Observability

### Prometheus Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `s3gw_requests_total` | Counter | `method`, `bucket`, `status` | Total requests processed |
| `s3gw_request_duration_seconds` | Histogram | `method`, `bucket` | End-to-end latency |
| `s3gw_bytes_transferred_total` | Counter | `direction` (in/out), `bucket` | Data transfer volume |
| `s3gw_auth_failures_total` | Counter | `reason` (expired/invalid/denied) | Auth rejection count |
| `s3gw_active_connections` | Gauge | — | Current open connections |
| `s3gw_rate_limited_total` | Counter | `user_id` | Rate limit hits |

### Audit Log Format

```json
{
  "timestamp": "2026-02-05T14:30:00Z",
  "user_id": "uuid-1234",
  "operation": "GetObject",
  "bucket": "catalyst",
  "key": "warehouse/mlb/batting/data/00001.parquet",
  "status": 200,
  "bytes_transferred": 4194304,
  "duration_ms": 45,
  "source_ip": "172.18.0.5",
  "token_id": "tok_abc123"
}
```

### Grafana Dashboard

Pre-built dashboard with panels:
- Request rate by bucket and operation
- P50/P95/P99 latency
- Bytes transferred over time
- Auth failure rate and reasons
- Top users by request volume
- Rate limit hit frequency

---

## Implementation Plan

### Phase 1: Core Gateway (MVP)

Build the gateway service and integrate with LoadTable.

#### 1.1 Gateway Service Scaffold
- Rust project: `s3-gateway/` with `Cargo.toml`, `Dockerfile`
- HTTP server using `hyper` + `tokio`
- S3 request parsing (extract bucket, key, operation from path + headers)
- Health check endpoint (`GET /health`)

#### 1.2 Token Validation
- JWT verification with shared secret
- Extract grants from token claims
- Path-prefix matching against request path
- Permission check (read vs write operations)

#### 1.3 Request Proxying
- Load bucket credentials from Python API config endpoint
- Re-sign requests using AWS Signature V4
- Stream responses without buffering (critical for large Parquet files)
- Handle standard S3 operations: `GetObject`, `HeadObject`, `ListObjectsV2`, `PutObject`, `DeleteObject`

#### 1.4 Python API Token Minting
- New module `core/s3_gateway_tokens.py`
- GBAC → path grant resolution
- Integration into `IcebergRestAdapter._resolve_s3_credentials()`
- Feature flag: `s3_gateway_enabled` to toggle between gateway and direct mode

#### 1.5 Docker Integration
- New service in `docker-compose.yml`
- Internal network only (no host port binding)
- Container security hardening (no-new-privileges, cap_drop ALL)

#### 1.6 Audit Logging
- Structured JSON logs for every request
- Include user, operation, path, status, bytes, duration

### Phase 2: Observability & Hardening

#### 2.1 Prometheus Metrics
- Request counters, latency histograms, bytes transferred
- Auth failure counters with reason labels
- `/metrics` endpoint for Prometheus scraping

#### 2.2 Rate Limiting
- Per-user request rate limiting (token bucket algorithm)
- Per-user bandwidth limiting (optional)
- Configurable limits via environment variables

#### 2.3 Grafana Dashboard
- Pre-built JSON dashboard for S3 gateway metrics
- Alert rules for high auth failure rates and latency spikes

#### 2.4 Multipart Upload Support
- `CreateMultipartUpload`, `UploadPart`, `CompleteMultipartUpload`, `AbortMultipartUpload`
- Required for large file ingestion through the gateway

### Phase 3: Advanced Security

#### 3.1 Token Revocation
- Revocation list (in-memory + Valkey backed)
- Revoke all tokens for a user on permission change or account disable
- Short TTL (15 min) limits blast radius even without revocation

#### 3.2 Encryption Gateway
- Optional per-namespace client-side encryption
- Gateway encrypts on write, decrypts on read
- Key management via dedicated secret store

#### 3.3 Cross-Bucket Access Control
- Single token can span multiple buckets (already in token model)
- Enforce that ingestion tokens only write to Bronze/Silver
- Enforce that BI tokens only read from Gold

#### 3.4 External Tool Integration
- Documentation for configuring Trino/Spark to use gateway endpoint
- Token refresh adapter for long-running Spark jobs

---

## Edge Cases

| Scenario | Handling |
|----------|----------|
| Token expires mid-transfer | Gateway allows in-flight requests to complete; client retries with fresh token |
| Gateway service unavailable | Clients get connection refused; Rust Flight returns query error with retry hint |
| MinIO unavailable | Gateway returns 502 Bad Gateway; circuit breaker prevents thundering herd |
| Bucket credential rotation | Gateway refreshes config every 60s; no client impact |
| User permissions changed mid-session | Existing tokens valid until expiry (max 15 min); new tokens reflect updated GBAC |
| Very large file (multi-GB Parquet) | Streaming proxy with no buffering; backpressure from client propagated to MinIO |
| ListObjects across namespace boundary | Token prefix matching blocks listing outside allowed prefixes |
| Auth disabled globally | Gateway accepts static dev token; all paths allowed; audit still logged |
| Multiple concurrent gateways | Stateless design — can run multiple instances behind load balancer |
| Token with zero grants | 403 on every request (user has no storage permissions) |

---

## Security Considerations

- **No raw credentials leave the Python API** — gateway tokens replace bucket credentials in all responses
- **Short-lived tokens** — 15-minute default TTL limits damage from token leakage
- **Path-scoped grants** — even a valid token only works for authorized namespace paths
- **Audit trail** — every S3 operation logged with user identity
- **Network isolation** — gateway only accessible on internal Docker network
- **No privilege escalation** — container runs with `no-new-privileges`, `cap_drop: ALL`
- **Separate signing secret** — gateway JWT secret independent from auth JWT secret
- **Defense in depth** — even if gateway bypassed, MinIO credentials are only in gateway config (not in client responses)

---

## Testing Plan

- [ ] Unit: JWT token minting and validation
- [ ] Unit: Path-prefix matching logic (exact, wildcard, nested)
- [ ] Unit: GBAC permission → S3 grant resolution
- [ ] Unit: AWS Signature V4 re-signing
- [ ] Integration: Gateway proxies GetObject to MinIO and returns correct data
- [ ] Integration: Gateway rejects expired token with 401
- [ ] Integration: Gateway rejects path outside token grants with 403
- [ ] Integration: Gateway streams large files without buffering (memory stays flat)
- [ ] Integration: LoadTable response returns gateway endpoint and token
- [ ] Integration: Rust Flight queries table through gateway successfully
- [ ] Integration: Python API file browser works through gateway
- [ ] Integration: Ingestion writes through gateway with write-scoped token
- [ ] E2E: User with `catalog:reader` can query tables but cannot write
- [ ] E2E: User with `ingestion:contributor` can ingest to Bronze but not read Gold
- [ ] E2E: Token expiry forces re-authentication (fresh LoadTable call)
- [ ] E2E: Audit logs capture user identity for all operations
- [ ] E2E: Rate limiting triggers on rapid requests
- [ ] Load: Gateway handles 1000 concurrent GetObject requests
- [ ] Load: Gateway proxies 10GB file without memory spike

---

## Files to Create/Modify

| File | Action | Description |
|------|--------|-------------|
| `s3-gateway/` | Create | New Rust project directory |
| `s3-gateway/Cargo.toml` | Create | Dependencies: hyper, tokio, jsonwebtoken, aws-sigv4, tracing |
| `s3-gateway/Dockerfile` | Create | Multi-stage Rust build |
| `s3-gateway/src/main.rs` | Create | Entry point, HTTP server setup |
| `s3-gateway/src/auth.rs` | Create | JWT validation, grant extraction |
| `s3-gateway/src/proxy.rs` | Create | S3 request proxying, re-signing |
| `s3-gateway/src/acl.rs` | Create | Path-prefix matching, permission checks |
| `s3-gateway/src/config.rs` | Create | Bucket credential loading, refresh |
| `s3-gateway/src/metrics.rs` | Create | Prometheus metrics |
| `s3-gateway/src/audit.rs` | Create | Structured audit logging |
| `core/s3_gateway_tokens.py` | Create | Token minting, GBAC → grant resolution |
| `core/iceberg_rest_adapter.py` | Modify | Return gateway endpoint + token instead of raw creds |
| `core/storage_repository.py` | Modify | Separate internal vs external credential methods |
| `api/routes/iceberg_rest.py` | Modify | Feature-flagged gateway mode |
| `api/routes/storage.py` | Modify | File browser through gateway |
| `docker-compose.yml` | Modify | Add s3-gateway service |
| `.env.example` | Modify | Add gateway environment variables |
| `docker/supabase/init/XX-s3-gateway-config.sql` | Create | Feature flag, config entries |
| `docs/s3-gateway-spec.md` | Create | This specification |
| `docs/datalake-storage.md` | Modify | Reference gateway architecture |
| `docs/authentication.md` | Modify | Document S3 access control via GBAC |
