# Hybrid Rust + Python Architecture Implementation

**Date**: 2026-01-30
**Status**: Complete (Phase 1-3)

## Overview

This document summarizes the implementation of the hybrid Rust + Python architecture for Catalyst, adding a high-performance Rust Flight server that connects to the Python API via Iceberg REST Catalog protocol.

## Architecture

```
┌───────────────────────────────┐   ┌─────────────────────────────────────────┐
│     PYTHON CONTROL PLANE      │   │         RUST DATA PLANE                 │
│         FastAPI :8000         │   │      Arrow Flight :8816                 │
│                               │   │                                         │
│  • REST API (existing)        │   │  • DataFusion query engine              │
│  • Auth (JWT, API keys)       │   │  • iceberg-rust catalog client          │
│  • Config management          │   │  • Direct S3 Parquet reads              │
│  • UI backend                 │   │  • Streaming query execution            │
│  • Iceberg REST Catalog API   │◄──┤  • JWT validation                       │
│    (/v1/catalyst/*)           │   │                                         │
│  • Python Flight :8815        │   │                                         │
└───────────────────────────────┘   └─────────────────────────────────────────┘
```

## Files Created

### Phase 1: Iceberg REST Catalog API (Python)

| File | Description |
|------|-------------|
| `models/iceberg_rest.py` | Pydantic models for Iceberg REST spec |
| `core/iceberg_rest_adapter.py` | Adapter wrapping PyIceberg with REST-compatible methods |
| `api/routes/iceberg_rest.py` | FastAPI router at `/v1/{prefix}/*` |

### Phase 2: Rust Flight Server

| File | Description |
|------|-------------|
| `rust-flight/Cargo.toml` | Rust dependencies (Arrow Flight, DataFusion, iceberg-rust) |
| `rust-flight/src/main.rs` | Entry point with logging setup |
| `rust-flight/src/config.rs` | Environment configuration |
| `rust-flight/src/catalog/mod.rs` | Module declaration |
| `rust-flight/src/catalog/rest.rs` | REST Catalog client for table metadata + S3 credentials |
| `rust-flight/src/flight/mod.rs` | Module declaration |
| `rust-flight/src/flight/server.rs` | Arrow Flight service implementation |
| `rust-flight/src/flight/auth.rs` | JWT validation using shared SUPABASE_JWT_SECRET |
| `rust-flight/src/flight/handlers.rs` | Request handlers and SQL parsing |
| `rust-flight/src/query/mod.rs` | Module declaration |
| `rust-flight/src/query/executor.rs` | DataFusion query execution |
| `rust-flight/src/storage/mod.rs` | S3 object store configuration |
| `rust-flight/Dockerfile` | Multi-stage build for production |

### Phase 3: Integration

| File | Changes |
|------|---------|
| `docker-compose.yml` | Added `catalyst-flight-rust` service on port 8816 |
| `config/settings.py` | Added `RustFlightConfig` dataclass |
| `api/main.py` | Registered `iceberg_rest` router |
| `api/middleware/auth.py` | Added `validate_jwt_token()` helper |
| `CLAUDE.md` | Updated with hybrid architecture documentation |

## Service Ports

| Service | Port | Description |
|---------|------|-------------|
| Python API | 8000 | REST API + Iceberg REST Catalog |
| Python Flight | 8815 | Arrow Flight (Python, backward compat) |
| **Rust Flight** | **8816** | Arrow Flight (Rust, high-performance) |

## Key Iceberg REST Endpoints

| Endpoint | Description |
|----------|-------------|
| `GET /v1/config` | Catalog configuration |
| `GET /v1/catalyst/namespaces` | List namespaces |
| `GET /v1/catalyst/namespaces/{ns}/tables` | List tables |
| `GET /v1/catalyst/namespaces/{ns}/tables/{table}` | **Load table metadata + S3 credentials** |

## Critical: S3 Credentials in Table Load Response

The `GET .../tables/{table}` endpoint returns S3 credentials in the `config` field:

```json
{
  "metadata-location": "s3://bucket/warehouse/ns/table/metadata/v2.metadata.json",
  "metadata": { /* full Iceberg TableMetadata */ },
  "config": {
    "s3.endpoint": "http://minio:9000",
    "s3.region": "us-east-1",
    "s3.access-key-id": "resolved-from-storage_buckets",
    "s3.secret-access-key": "decrypted-credential"
  }
}
```

## Environment Variables (Rust Flight)

| Variable | Default | Description |
|----------|---------|-------------|
| `FLIGHT_RUST_HOST` | `0.0.0.0` | Host to bind to |
| `FLIGHT_RUST_PORT` | `8816` | gRPC port |
| `ICEBERG_REST_URI` | `http://localhost:8000/v1/catalyst` | Python API catalog endpoint |
| `SUPABASE_JWT_SECRET` | (required) | Shared JWT secret for auth |
| `FLIGHT_REQUIRE_AUTH` | `true` | Enable JWT authentication |
| `S3_ENDPOINT` | `http://localhost:9000` | Fallback S3 endpoint |

## Security Notes

1. All Iceberg REST endpoints require authentication when `auth_enabled=true`
2. JWT validation uses shared `SUPABASE_JWT_SECRET` with Python API
3. JWT library: `jsonwebtoken` v10.3+ with `aws_lc_rs` crypto backend (upgraded from v9 to fix CVE-2026-25537 type confusion in `exp`/`nbf` claim validation)
4. Namespace input validated (lowercase, starts with letter, alphanumeric + underscore)
5. S3 credentials resolved per-table based on namespace tier
6. Thread-safe singleton pattern for adapter

## Next Steps

1. **Build and test Rust server**: `cd rust-flight && cargo build --release`
2. **Start with Docker**: `docker compose up catalyst-flight-rust`
3. **Test with Python client**:
   ```python
   import pyarrow.flight as flight
   client = flight.connect("grpc://localhost:8816")
   info = client.get_flight_info(flight.Ticket(b"sql:SELECT * FROM baseball.mlb.batting LIMIT 10"))
   ```

## Migration Path

1. **Shadow Mode**: Mirror queries to Rust, compare results
2. **Gradual Rollout**: Route large table scans to Rust
3. **Full Migration**: Default all SQL queries to Rust :8816
