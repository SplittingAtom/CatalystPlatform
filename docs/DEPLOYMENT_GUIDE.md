# Catalyst Data Platform - Deployment Guide

**Version:** 1.0
**Last Updated:** 2026-01-20
**Maintainer:** Platform Team

---

## Table of Contents

1. [Quick Start](#1-quick-start)
2. [Prerequisites](#2-prerequisites)
3. [Architecture Overview](#3-architecture-overview)
4. [Infrastructure Setup](#4-infrastructure-setup)
5. [Service Configuration](#5-service-configuration)
6. [Environment Configuration](#6-environment-configuration)
7. [Application Deployment](#7-application-deployment)
8. [Post-Installation](#8-post-installation)
9. [Security Hardening](#9-security-hardening)
10. [Scaling Considerations](#10-scaling-considerations)
11. [Backup and Recovery](#11-backup-and-recovery)
12. [Troubleshooting](#12-troubleshooting)
13. [Appendices](#appendices)

---

## 1. Quick Start

For experienced users who want to get Catalyst running quickly:

```bash
# Clone repository
cd /home/$USER/projects
git clone https://github.com/your-org/catalyst.git
cd catalyst

# Configure environment
cp .env.example .env
# Edit .env with your S3 credentials and generate secrets

# Start infrastructure
docker compose up -d

# Wait for services
sleep 30

# Install Python dependencies
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt

# Start API server
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2 &

# Start UI
cd ui && npm install && npm run dev &

# Access
# UI: http://localhost:3000
# API: http://localhost:8000
# Docs: http://localhost:8000/docs
```

---

## 2. Prerequisites

### 2.1 Hardware Requirements

| Component | Minimum | Recommended |
|-----------|---------|-------------|
| CPU | 4 cores | 8+ cores |
| RAM | 8 GB | 16+ GB |
| Storage | 50 GB SSD | 200+ GB SSD |
| Network | 100 Mbps | 1 Gbps |

### 2.2 Software Dependencies

**Host System:**
- Linux (Ubuntu 22.04 LTS recommended, Debian 12+ supported)
- Docker Engine 24.0+ with Docker Compose v2
- Git 2.40+
- Python 3.11+
- Node.js 20+

### 2.3 Network Requirements

| Service | Port | Protocol | Description |
|---------|------|----------|-------------|
| UI | 3000 | HTTP | Next.js frontend |
| API | 8000 | HTTP | FastAPI backend |
| PostgreSQL | 5432 | TCP | Catalyst database |
| Supabase DB | 5433 | TCP | Authentication database |
| Supabase Auth | 9999 | HTTP | GoTrue authentication |
| Prometheus | 9090 | HTTP | Metrics collection |
| Node Exporter | 9100 | HTTP | Host metrics |
| Grafana | 3001 | HTTP | Dashboards |
| MinIO/S3 | 9000 | HTTP | Object storage |

### 2.4 External Services

**S3-Compatible Object Storage (Required):**
- MinIO (self-hosted) or AWS S3, DigitalOcean Spaces, etc.
- Pre-created bucket for data storage
- Access credentials with read/write permissions

---

## 3. Architecture Overview

### 3.1 High-Level System Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                         Frontend (UI)                           │
│         Next.js 15 + React 19 + shadcn/ui + Tailwind           │
│                    http://HOST:3000                             │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                        Backend (API)                            │
│            FastAPI + PyIceberg + DuckDB + Polars               │
│                    http://HOST:8000                             │
│                      /metrics (Prometheus)                      │
└─────────────────────────────────────────────────────────────────┘
                              │
        ┌─────────────────────┼─────────────────────┐
        ▼                     ▼                     ▼
┌───────────────┐     ┌───────────────┐     ┌───────────────┐
│ PostgreSQL    │     │ MinIO S3      │     │ Supabase      │
│ Iceberg       │     │ Data Files    │     │ PostgreSQL    │
│ Catalog Only  │     │ (Parquet)     │     │ + GoTrue Auth │
│ (5432)        │     │               │     │ (5433 + 9999) │
└───────────────┘     └───────────────┘     └───────────────┘
     ▲                                              ▲
     │                                              │
  User-provided                              All app data:
  OR deployed                                - Config & Flags
  by Catalyst                                - Users & Roles
                                             - BI Dashboards
                                             - Gists
```

### 3.2 Component Responsibilities

| Component | Technology | Responsibility |
|-----------|------------|----------------|
| **Frontend** | Next.js 15, React 19 | User interface, data visualization |
| **API Server** | FastAPI, Python 3.11 | REST API, business logic |
| **Query Engine** | DuckDB | SQL query execution |
| **DataFrame Engine** | Polars | Data wrangling operations |
| **Catalog Manager** | PyIceberg | Iceberg table management |
| **Catalog Database** | PostgreSQL 16 | Iceberg metadata only (user-provided or Catalyst-deployed) |
| **Application Database** | Supabase PostgreSQL | Config, users, roles, BI, gists |
| **Auth Service** | Supabase GoTrue | JWT authentication |
| **Object Storage** | MinIO | Iceberg data files |
| **Metrics** | Prometheus + Grafana | Monitoring |

### 3.3 Database Architecture

Catalyst uses two separate PostgreSQL databases:

| Database | Port | Purpose | Deployment |
|----------|------|---------|------------|
| **Iceberg Catalog** | 5432 | PyIceberg table metadata only | User-provided OR Catalyst docker-compose |
| **Supabase (App DB)** | 5433 | All application data | Catalyst docker-compose (required) |

**Iceberg Catalog Database** stores:
- PyIceberg catalog metadata (tables, schemas, snapshots)

**Supabase Application Database** stores:
- Configuration: `app_config`, `feature_flags`, `config_history`, `audit_log`
- Authentication: `users`, `roles`, `groups`, `role_permissions`, `group_permissions`, `user_groups`
- Service Accounts: `service_accounts`, `service_account_permissions`, `auth_audit_log`
- BI/Insights: `bi_dashboards`, `bi_charts`, `bi_templates`, `bi_dashboard_versions`
- Gists: `gists`, `gist_tags`, `gist_tag_associations`, `gist_versions`, `gist_stars`, `gist_group_access`

### 3.4 Data Flow

```
Ingestion:
  User Upload → API /ingest → PyIceberg → MinIO (Parquet) + Catalog DB (metadata)

Query:
  SQL Query → API /query → DuckDB → Load from MinIO → Return JSON

Authentication:
  Login → API /auth/login → Supabase GoTrue → JWT Token → API Middleware

Configuration:
  Config Update → API /config/v2 → Supabase App DB → Audit Log

BI Dashboard:
  Create Chart → API /bi → Supabase App DB (dashboard/chart data)
```

---

## 4. Infrastructure Setup

### 4.1 Install Docker and Docker Compose

```bash
# Ubuntu/Debian
sudo apt update && sudo apt upgrade -y
sudo apt install -y ca-certificates curl gnupg lsb-release

# Add Docker GPG key
sudo mkdir -p /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg

# Add Docker repository
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(lsb_release -cs) stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

# Install Docker
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin

# Add current user to docker group
sudo usermod -aG docker $USER
newgrp docker

# Verify
docker --version
docker compose version
```

### 4.2 Clone Repository

```bash
cd /home/$USER/projects
git clone https://github.com/your-org/catalyst.git
cd catalyst
export CATALYST_HOME=$(pwd)
```

### 4.3 Directory Structure

```
/home/ansible/projects/catalyst/
├── api/                    # FastAPI backend
├── core/                   # Business logic
├── models/                 # Pydantic models
├── config/                 # Configuration
├── ui/                     # Next.js frontend
├── docker/                 # Docker infrastructure
│   ├── postgres/init/      # PostgreSQL init scripts
│   ├── supabase/init/      # Supabase init scripts
│   ├── prometheus/         # Prometheus config
│   └── grafana/            # Grafana provisioning
├── tests/                  # Test suite
├── docs/                   # Documentation
├── .env                    # Environment variables (create from .env.example)
├── .env.example            # Template
├── docker-compose.yml      # Container orchestration
└── requirements.txt        # Python dependencies
```

---

## 5. Service Configuration

### 5.1 Iceberg Catalog Database (PostgreSQL)

The Iceberg catalog database stores **only** PyIceberg metadata. You have two options:

**Option A: Use Catalyst-deployed PostgreSQL (default)**
- Deployed via `docker-compose.yml` as `catalyst-postgres`
- Port 5432
- Automatically initialized with PyIceberg catalog schema

**Option B: Use your own PostgreSQL**
- Provide your own PostgreSQL 14+ instance
- Configure connection via environment variables
- PyIceberg will create required tables on first run

**Environment variables:**
```bash
CATALOG_PG_HOST=localhost        # Or your PostgreSQL host
CATALOG_PG_PORT=5432
CATALOG_PG_DATABASE=iceberg_catalog
CATALOG_PG_USER=catalyst
CATALOG_PG_PASSWORD=your_password
```

### 5.2 Supabase (Application Database + Auth)

Supabase provides both the application database and authentication service.

**Supabase PostgreSQL (port 5433)** stores all application data:
- Configuration and feature flags
- Users, roles, groups, and permissions
- BI dashboards and charts
- Code snippets (gists)

**Supabase GoTrue (port 9999)** provides:
- User authentication
- JWT token issuance
- Refresh token management

**Init scripts executed in order:**
1. `00-create-auth-schema.sql` - GoTrue auth schema
2. `01-catalyst-app-schema.sql` - All application tables (config, auth, BI, gists)

**Key environment variables:**
```bash
# Application Database (Supabase PostgreSQL)
APP_DB_HOST=localhost
APP_DB_PORT=5433
APP_DB_DATABASE=postgres
APP_DB_USER=supabase
APP_DB_PASSWORD=supabase_secret

# Authentication
SUPABASE_URL=http://YOUR_HOST_IP:9999
SUPABASE_JWT_SECRET=your-super-secret-jwt-key-at-least-32-characters-long
SUPABASE_ANON_KEY=your_anon_key
SUPABASE_SERVICE_KEY=your_service_key
```

### 5.3 MinIO/S3 (Object Storage)

If using external MinIO:
1. Create a bucket (e.g., `data`)
2. Create access credentials
3. Note endpoint URL

If deploying MinIO locally, add to docker-compose.yml:
```yaml
minio:
  image: minio/minio:latest
  command: server /data --console-address ":9001"
  environment:
    MINIO_ROOT_USER: ${MINIO_ACCESS_KEY:-minioadmin}
    MINIO_ROOT_PASSWORD: ${MINIO_SECRET_KEY:-minioadmin}
  volumes:
    - minio_data:/data
  ports:
    - "9000:9000"
    - "9001:9001"
```

### 5.4 Prometheus/Grafana (Monitoring)

Prometheus scrapes metrics from:
- API server (`/metrics`)
- Node Exporter (host metrics)

Update `docker/prometheus/prometheus.yml` with your host IP:
```yaml
scrape_configs:
  - job_name: 'catalyst-api'
    static_configs:
      - targets: ['YOUR_HOST_IP:8000']
```

---

## 6. Environment Configuration

### 6.1 Create Environment File

```bash
cp .env.example .env
nano .env
```

### 6.2 Complete Environment Variables

```bash
# =============================================================================
# S3 Storage Configuration
# =============================================================================
S3_ENDPOINT=http://192.168.1.5:9000
S3_ACCESS_KEY=your_access_key_here
S3_SECRET_KEY=your_secret_key_here
S3_BUCKET=data
S3_REGION=us-east-1

# =============================================================================
# Iceberg Catalog Database (PyIceberg metadata only)
# =============================================================================
# Option A: Use Catalyst-deployed PostgreSQL (default)
# Option B: Provide your own PostgreSQL and update these settings
CATALOG_NAME=catalyst
CATALOG_PG_HOST=localhost
CATALOG_PG_PORT=5432
CATALOG_PG_DATABASE=iceberg_catalog
CATALOG_PG_USER=catalyst
CATALOG_PG_PASSWORD=your_strong_password_here

# =============================================================================
# Application Database (Supabase PostgreSQL - all app data)
# =============================================================================
# Stores: config, users, roles, BI dashboards, gists
APP_DB_HOST=localhost
APP_DB_PORT=5433
APP_DB_DATABASE=postgres
APP_DB_USER=supabase
APP_DB_PASSWORD=supabase_secret

# =============================================================================
# Container Passwords (CHANGE THESE!)
# =============================================================================
POSTGRES_PASSWORD=your_strong_password_here
SUPABASE_DB_PASSWORD=supabase_secret
GRAFANA_PASSWORD=grafana_admin_password

# =============================================================================
# Supabase Authentication
# =============================================================================
SUPABASE_URL=http://YOUR_HOST_IP:9999
CATALYST_UI_URL=http://YOUR_HOST_IP:3000
SUPABASE_JWT_SECRET=your-super-secret-jwt-key-at-least-32-characters-long
SUPABASE_ANON_KEY=your_anon_key_here
SUPABASE_SERVICE_KEY=your_service_key_here

# =============================================================================
# Runtime Configuration
# =============================================================================
POLARS_RTCOMPAT=1
ENVIRONMENT=production

# =============================================================================
# CORS Configuration
# =============================================================================
# Comma-separated list of allowed origins for cross-origin requests
# Set to your UI URL(s) - do NOT use "*" in production with credentials
CORS_ALLOWED_ORIGINS=http://YOUR_HOST_IP:3000,http://localhost:3000

# Allow credentials (cookies, authorization headers) in CORS requests
CORS_ALLOW_CREDENTIALS=true
```

### 6.3 Generate Secrets

**JWT Secret:**
```bash
openssl rand -base64 32
```

**Supabase Keys** (Python script):
```python
#!/usr/bin/env python3
import jwt, datetime

JWT_SECRET = "your-super-secret-jwt-key-at-least-32-characters-long"

def generate_key(role):
    now = datetime.datetime.now(datetime.UTC)
    payload = {
        "role": role,
        "iss": "supabase",
        "iat": int(now.timestamp()),
        "exp": int((now + datetime.timedelta(days=3650)).timestamp()),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")

print("SUPABASE_ANON_KEY=" + generate_key("anon"))
print("SUPABASE_SERVICE_KEY=" + generate_key("service_role"))
```

**Database Passwords:**
```bash
openssl rand -base64 24  # For POSTGRES_PASSWORD
openssl rand -base64 24  # For SUPABASE_DB_PASSWORD
```

### 6.4 UI Environment

Create `ui/.env.local`:
```bash
NEXT_PUBLIC_API_URL=http://YOUR_HOST_IP:8000
NEXT_PUBLIC_SUPABASE_URL=http://YOUR_HOST_IP:9999
NEXT_PUBLIC_SUPABASE_ANON_KEY=your_anon_key_here
```

### 6.5 Update Host IPs

```bash
HOST_IP=$(hostname -I | awk '{print $1}')
sed -i "s/YOUR_HOST_IP/${HOST_IP}/g" .env
sed -i "s/YOUR_HOST_IP/${HOST_IP}/g" ui/.env.local
sed -i "s/192.168.1.18/${HOST_IP}/g" docker/prometheus/prometheus.yml
```

---

## 7. Application Deployment

### 7.1 Start Docker Services

```bash
cd $CATALYST_HOME

# Start all services
docker compose up -d

# Verify containers
docker compose ps

# Wait for PostgreSQL
until docker exec catalyst-postgres pg_isready -U catalyst -d iceberg_catalog; do
  sleep 2
done
echo "PostgreSQL ready!"

# Wait for Supabase Auth
until curl -s http://localhost:9999/health > /dev/null; do
  sleep 2
done
echo "Supabase Auth ready!"
```

### 7.2 Install Python Dependencies

```bash
cd $CATALYST_HOME

# Create virtual environment
python3 -m venv venv
source venv/bin/activate

# Install dependencies
pip install --upgrade pip
pip install -r requirements.txt
```

### 7.3 Start API Server

**Development:**
```bash
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app \
  --host 0.0.0.0 --port 8000 --workers 2 > /tmp/api.log 2>&1 &

echo $! > /tmp/api.pid
```

**Production (systemd):**
```bash
sudo tee /etc/systemd/system/catalyst-api.service > /dev/null << 'EOF'
[Unit]
Description=Catalyst Data Platform API
After=network.target docker.service

[Service]
Type=simple
User=ansible
WorkingDirectory=/home/ansible/projects/catalyst
Environment="POLARS_RTCOMPAT=1"
Environment="PATH=/home/ansible/projects/catalyst/venv/bin:/usr/local/bin:/usr/bin"
ExecStart=/home/ansible/projects/catalyst/venv/bin/uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable catalyst-api
sudo systemctl start catalyst-api
```

### 7.4 Start UI Server

**Development:**
```bash
cd $CATALYST_HOME/ui
npm install
npm run dev > /tmp/ui.log 2>&1 &
```

**Production:**
```bash
cd $CATALYST_HOME/ui
npm run build
npm run start > /tmp/ui.log 2>&1 &
```

### 7.5 Verification

```bash
# API health
curl http://localhost:8000/health
# Expected: {"status":"healthy"}

# API info
curl http://localhost:8000/info

# Auth status
curl http://localhost:8000/auth/status

# Supabase health
curl http://localhost:9999/health

# Prometheus
curl http://localhost:9090/-/healthy

# Grafana
curl http://localhost:3001/api/health

# UI
echo "Open: http://$(hostname -I | awk '{print $1}'):3000"
```

---

## 8. Post-Installation

### 8.1 Enable Authentication

**Via API:**
```bash
curl -X POST http://localhost:8000/config/v2/flags/auth_enabled/toggle
```

**Via SQL (Supabase database):**
```bash
docker exec -it catalyst-supabase-db psql -U supabase -d postgres -c \
  "UPDATE feature_flags SET enabled = true WHERE flag_key = 'auth_enabled';"
```

### 8.2 Create Initial Admin User

Self-service registration is disabled by default. Use the setup script to create the initial Super Admin:

**Option 1: Interactive Script**
```bash
cd /home/ansible/projects/catalyst
./docker/scripts/create-admin-user.sh
# Follow prompts for email and password
```

**Option 2: Non-Interactive (for automation)**
```bash
./docker/scripts/create-admin-user.sh admin@example.com "SecurePassword123!"
```

**Option 3: Environment Variables**
```bash
export ADMIN_EMAIL=admin@example.com
export ADMIN_PASSWORD="SecurePassword123!"
./docker/scripts/create-admin-user.sh
```

The script will:
1. Create the user in Supabase GoTrue
2. Sync the user to the Catalyst database
3. Grant Super Admin privileges

**Manual Method (via Supabase Admin API):**
```bash
# Create user via admin API (requires SUPABASE_SERVICE_KEY)
curl -X POST http://localhost:9999/admin/users \
  -H "Authorization: Bearer $SUPABASE_SERVICE_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "email": "admin@example.com",
    "password": "SecurePassword123!",
    "email_confirm": true
  }'
```

**Note:** Self-service signup is disabled by default (`SUPABASE_DISABLE_SIGNUP=true`). To enable it temporarily, set `SUPABASE_DISABLE_SIGNUP=false` and restart Supabase.

### 8.3 Feature Flags

| Flag | Default | Description |
|------|---------|-------------|
| `auth_enabled` | false | Enable authentication |
| `dark_mode` | true | Enable dark mode UI |
| `maintenance_mode` | false | Put app in maintenance mode |
| `api_rate_limiting` | true | Enable rate limiting |

**Manage flags:**
```bash
# List all
curl http://localhost:8000/config/v2/flags | jq

# Toggle
curl -X POST http://localhost:8000/config/v2/flags/auth_enabled/toggle
```

### 8.4 Create Sample Data

```bash
# Create namespace
curl -X POST http://localhost:8000/namespaces \
  -H "Content-Type: application/json" \
  -d '{"namespace": "test.bronze"}'

# Create table
curl -X POST http://localhost:8000/tables \
  -H "Content-Type: application/json" \
  -d '{
    "namespace": "test.bronze",
    "name": "sample",
    "schema": [
      {"name": "id", "type": "long"},
      {"name": "name", "type": "string"}
    ]
  }'
```

---

## 9. Security Hardening

### 9.1 Production Checklist

- [ ] Change all default passwords
- [ ] Generate unique JWT secrets (32+ chars)
- [ ] Enable authentication
- [ ] Restrict CORS origins
- [ ] Enable HTTPS/TLS
- [ ] Configure firewall rules
- [ ] Remove debug logging
- [ ] Enable audit logging

### 9.2 TLS/HTTPS with Nginx

```bash
sudo apt install -y nginx certbot python3-certbot-nginx

sudo tee /etc/nginx/sites-available/catalyst > /dev/null << 'EOF'
server {
    listen 80;
    server_name catalyst.example.com;

    location / {
        proxy_pass http://localhost:3000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
    }

    location /api/ {
        rewrite ^/api/(.*) /$1 break;
        proxy_pass http://localhost:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
EOF

sudo ln -s /etc/nginx/sites-available/catalyst /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d catalyst.example.com
```

### 9.3 Firewall (UFW)

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow 22/tcp    # SSH
sudo ufw allow 80/tcp    # HTTP
sudo ufw allow 443/tcp   # HTTPS
sudo ufw enable
```

### 9.4 Environment File Security

```bash
chmod 600 .env
grep -q "^\.env$" .gitignore || echo ".env" >> .gitignore
```

### 9.5 CORS Configuration

CORS (Cross-Origin Resource Sharing) controls which domains can access the API from browsers.

**Development (permissive):**
```bash
CORS_ALLOWED_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
CORS_ALLOW_CREDENTIALS=true
```

**Production (restrictive):**
```bash
# Single origin
CORS_ALLOWED_ORIGINS=https://catalyst.example.com

# Multiple origins (comma-separated)
CORS_ALLOWED_ORIGINS=https://catalyst.example.com,https://app.catalyst.example.com
```

**Verify CORS headers:**
```bash
curl -s -I -X OPTIONS http://localhost:8000/health \
  -H "Origin: http://localhost:3000" \
  -H "Access-Control-Request-Method: GET" | grep -i "access-control"
```

Expected output:
```
access-control-allow-origin: http://localhost:3000
access-control-allow-credentials: true
access-control-allow-methods: GET, POST, PUT, DELETE, OPTIONS, PATCH
access-control-allow-headers: Content-Type, Authorization, X-API-Key, X-Session-ID
```

**Authentication and CORS:**

The UI proxies all Supabase auth requests through the API to avoid CORS issues:

```
Browser                    API                      GoTrue
   │                        │                          │
   │ POST /auth/login ────▶│                          │
   │                        │ POST /token ───────────▶│
   │                        │◀──────── JWT token ─────│
   │◀──── JWT token ────────│                          │
```

This pattern eliminates the need to configure CORS on the GoTrue server.

---

## 10. Scaling Considerations

### 10.1 Resource Requirements

| Scale | Users | API Servers | CPU/RAM | PostgreSQL |
|-------|-------|-------------|---------|------------|
| Small | <100 | 1 | 2 CPU / 4 GB | 2 CPU / 4 GB |
| Medium | 100-1K | 2-4 | 4 CPU / 8 GB | 4 CPU / 16 GB |
| Large | 1K-10K | 4-8 | 8 CPU / 16 GB | 8 CPU / 32 GB |

### 10.2 Horizontal Scaling

API servers are stateless and can scale horizontally:
- Deploy multiple replicas behind a load balancer
- Each server needs `--workers 2` minimum

### 10.3 Known Limitations

| Limitation | Mitigation |
|------------|------------|
| In-memory wrangling sessions | Add Redis for session storage |
| DuckDB memory-bound queries | Limit result sets, add timeouts |
| No query result caching | Add Redis cache layer |

---

## 11. Backup and Recovery

### 11.1 What to Backup

| Component | Priority | Frequency | Content |
|-----------|----------|-----------|---------|
| Supabase PostgreSQL | Critical | Daily | App config, users, BI, gists |
| Iceberg Catalog DB | Critical | Daily | Table metadata |
| MinIO S3 data | Critical | Daily incremental | Parquet data files |
| .env files | High | After changes | Configuration |

### 11.2 Database Backups

**Supabase Application Database (primary - all app data):**
```bash
# Backup all application data
docker exec catalyst-supabase-db pg_dump -U supabase -Fc postgres > supabase_backup.dump

# Restore
docker exec -i catalyst-supabase-db pg_restore -U supabase -d postgres --clean < supabase_backup.dump
```

**Iceberg Catalog Database (metadata only):**
```bash
# Backup catalog metadata
docker exec catalyst-postgres pg_dump -U catalyst -Fc iceberg_catalog > catalog_backup.dump

# Restore
docker exec -i catalyst-postgres pg_restore -U catalyst -d iceberg_catalog --clean < catalog_backup.dump
```

### 11.3 MinIO Backup

```bash
# Install mc (MinIO client)
wget https://dl.min.io/client/mc/release/linux-amd64/mc
chmod +x mc && sudo mv mc /usr/local/bin/

# Configure
mc alias set catalyst http://192.168.1.5:9000 ACCESS_KEY SECRET_KEY

# Backup
mc mirror catalyst/data /var/backups/catalyst/minio/
```

### 11.4 Disaster Recovery

```bash
# 1. Restore infrastructure
docker compose down -v
docker compose up -d postgres supabase-db
sleep 30

# 2. Restore databases
gunzip -c backup.dump.gz | docker exec -i catalyst-postgres pg_restore -U catalyst -d iceberg_catalog --clean

# 3. Start services
docker compose up -d
POLARS_RTCOMPAT=1 uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2 &

# 4. Verify
curl http://localhost:8000/health
```

---

## 12. Troubleshooting

### 12.1 Common Issues

**API won't start:**
```bash
# Check if port in use
sudo lsof -i :8000

# Check logs
tail -100 /tmp/api.log
```

**Database connection failed:**
```bash
# Verify PostgreSQL running
docker ps | grep catalyst-postgres

# Test connection
docker exec -it catalyst-postgres psql -U catalyst -d iceberg_catalog -c "SELECT 1"
```

**S3 connection failed:**
```bash
# Test S3 credentials
aws s3 ls --endpoint-url $S3_ENDPOINT s3://$S3_BUCKET/
```

**Authentication not working:**
```bash
# Check auth status
curl http://localhost:8000/auth/status

# Check Supabase
curl http://localhost:9999/health

# View Supabase logs
docker logs catalyst-supabase-auth --tail 50
```

### 12.2 Log Locations

| Component | Location |
|-----------|----------|
| API Server | `/tmp/api.log` |
| UI Server | `/tmp/ui.log` |
| PostgreSQL | `docker logs catalyst-postgres` |
| Supabase Auth | `docker logs catalyst-supabase-auth` |

### 12.3 Health Check Script

```bash
#!/bin/bash
echo "=== Catalyst Health Check ==="
echo "Docker: $(docker compose ps --format 'table {{.Name}}\t{{.Status}}')"
echo "API: $(curl -s http://localhost:8000/health)"
echo "Auth: $(curl -s http://localhost:8000/auth/status)"
echo "Supabase: $(curl -s http://localhost:9999/health | jq -r '.name')"
echo "PostgreSQL: $(docker exec catalyst-postgres pg_isready -U catalyst -d iceberg_catalog)"
```

---

## Appendices

### A. Service URLs

| Service | URL | Credentials |
|---------|-----|-------------|
| UI | http://HOST:3000 | Supabase login (if auth enabled) |
| API | http://HOST:8000 | JWT token (if auth enabled) |
| API Docs | http://HOST:8000/docs | - |
| Grafana | http://HOST:3001 | admin / GRAFANA_PASSWORD |
| Prometheus | http://HOST:9090 | - |

### B. Common Commands

```bash
# Docker
docker compose up -d              # Start all
docker compose down               # Stop all
docker compose logs -f            # View logs
docker compose restart postgres   # Restart service

# API
POLARS_RTCOMPAT=1 uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2

# UI
cd ui && npm run dev              # Development
cd ui && npm run build && npm start  # Production

# Databases
# Iceberg catalog (metadata only)
docker exec -it catalyst-postgres psql -U catalyst -d iceberg_catalog

# Application database (config, users, BI, gists)
docker exec -it catalyst-supabase-db psql -U supabase -d postgres

# Feature flags
curl -X POST http://localhost:8000/config/v2/flags/auth_enabled/toggle
```

### C. Port Reference

| Port | Service | Protocol | Purpose |
|------|---------|----------|---------|
| 3000 | UI (Next.js) | HTTP | Frontend application |
| 3001 | Grafana | HTTP | Metrics dashboards |
| 5432 | PostgreSQL (Catalog) | TCP | Iceberg metadata only |
| 5433 | PostgreSQL (Supabase) | TCP | All application data |
| 8000 | API (FastAPI) | HTTP | Backend API |
| 9000 | MinIO S3 | HTTP | Object storage |
| 9090 | Prometheus | HTTP | Metrics collection |
| 9100 | Node Exporter | HTTP | Host metrics |
| 9999 | Supabase GoTrue | HTTP | Authentication |

### D. Environment Variable Reference

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| **S3 Storage** ||||
| `S3_ENDPOINT` | Yes | - | S3-compatible endpoint URL |
| `S3_ACCESS_KEY` | Yes | - | S3 access key |
| `S3_SECRET_KEY` | Yes | - | S3 secret key |
| `S3_BUCKET` | Yes | `data` | S3 bucket name |
| `S3_REGION` | No | `us-east-1` | S3 region |
| **Iceberg Catalog Database** ||||
| `CATALOG_NAME` | No | `catalyst` | Iceberg catalog name |
| `CATALOG_PG_HOST` | Yes | `localhost` | Catalog PostgreSQL host |
| `CATALOG_PG_PORT` | No | `5432` | Catalog PostgreSQL port |
| `CATALOG_PG_DATABASE` | No | `iceberg_catalog` | Catalog PostgreSQL database |
| `CATALOG_PG_USER` | No | `catalyst` | Catalog PostgreSQL user |
| `CATALOG_PG_PASSWORD` | Yes | - | Catalog PostgreSQL password |
| **Application Database (Supabase)** ||||
| `APP_DB_HOST` | No | `localhost` | Application database host |
| `APP_DB_PORT` | No | `5433` | Application database port |
| `APP_DB_DATABASE` | No | `postgres` | Application database name |
| `APP_DB_USER` | No | `supabase` | Application database user |
| `APP_DB_PASSWORD` | Yes | - | Application database password |
| **Authentication** ||||
| `SUPABASE_URL` | If auth | - | Supabase GoTrue URL |
| `SUPABASE_ANON_KEY` | If auth | - | Supabase anonymous key |
| `SUPABASE_SERVICE_KEY` | If auth | - | Supabase service role key |
| `SUPABASE_JWT_SECRET` | If auth | - | JWT signing secret (32+ chars) |
| **CORS** ||||
| `CORS_ALLOWED_ORIGINS` | No | `localhost:3000` | Comma-separated allowed origins |
| `CORS_ALLOW_CREDENTIALS` | No | `true` | Allow credentials in CORS |
| **Runtime** ||||
| `POLARS_RTCOMPAT` | No | - | Set to `1` for CPU compatibility |
| `ENVIRONMENT` | No | `production` | Environment name |

---

**End of Deployment Guide**
