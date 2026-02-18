# Platform Installer - Implementation Plan

## Overview

Create a unified installer script that automates Catalyst AI Datalake setup, including secret generation, database initialization, and service configuration.

## Goals

1. Single command to bootstrap a new Catalyst installation
2. Generate all required secrets securely
3. Configure databases and services
4. Create initial admin user
5. Validate the installation

---

## Phase 1: Secret Generation

### TODO: Create `scripts/generate-secrets.sh`

Generate all required authentication secrets:

- [ ] **JWT Secret** (SUPABASE_JWT_SECRET)
  - Generate with `openssl rand -base64 32`
  - Minimum 32 characters
  - Used by both GoTrue and API for token signing/validation

- [ ] **Supabase Anon Key** (SUPABASE_ANON_KEY)
  - JWT with `role: anon` claim
  - Signed with JWT secret
  - Used for unauthenticated client requests

- [ ] **Supabase Service Key** (SUPABASE_SERVICE_KEY)
  - JWT with `role: service_role` claim
  - Signed with JWT secret
  - Used for admin operations (user creation, etc.)

- [ ] **Database Passwords**
  - POSTGRES_PASSWORD (Iceberg catalog)
  - SUPABASE_DB_PASSWORD (Application database)
  - Generate secure random passwords

### Key Generation Logic

```bash
#!/bin/bash
# Generate JWT secret
JWT_SECRET=$(openssl rand -base64 32)

# Generate anon key (JWT with anon role)
ANON_KEY=$(python3 -c "
import jwt
import time
payload = {
    'role': 'anon',
    'iss': 'supabase',
    'iat': int(time.time()),
    'exp': int(time.time()) + 315360000  # 10 years
}
print(jwt.encode(payload, '$JWT_SECRET', algorithm='HS256'))
")

# Generate service key (JWT with service_role)
SERVICE_KEY=$(python3 -c "
import jwt
import time
payload = {
    'role': 'service_role',
    'iss': 'supabase',
    'iat': int(time.time()),
    'exp': int(time.time()) + 315360000  # 10 years
}
print(jwt.encode(payload, '$JWT_SECRET', algorithm='HS256'))
")
```

---

## Phase 2: Environment Configuration

### TODO: Create `scripts/setup-env.sh`

- [ ] Check for existing `.env` file (backup if exists)
- [ ] Copy `.env.example` to `.env`
- [ ] Inject generated secrets into `.env`
- [ ] Prompt for required configuration:
  - PLATFORM_URL (IP or hostname)
  - S3_ENDPOINT (MinIO or S3 URL)
  - S3 credentials (or use defaults for local MinIO)
- [ ] Validate all required variables are set

### Configuration Prompts

```bash
# Interactive prompts with defaults
read -p "Platform URL [192.168.1.18]: " PLATFORM_URL
PLATFORM_URL=${PLATFORM_URL:-192.168.1.18}

read -p "S3 Endpoint [http://localhost:9000]: " S3_ENDPOINT
S3_ENDPOINT=${S3_ENDPOINT:-http://localhost:9000}
```

---

## Phase 3: Infrastructure Setup

### TODO: Create `scripts/setup-infrastructure.sh`

- [ ] Check Docker and Docker Compose are installed
- [ ] Pull required Docker images
- [ ] Start databases first (wait for health)
  - PostgreSQL (Iceberg catalog)
  - Supabase PostgreSQL (Application data)
- [ ] Run database migrations/init scripts
- [ ] Start remaining services
  - Supabase Auth (GoTrue)
  - Prometheus
  - Grafana
  - Node Exporter

### Health Check Logic

```bash
# Wait for PostgreSQL to be ready
wait_for_postgres() {
    local host=$1
    local port=$2
    local max_attempts=30
    local attempt=1

    while [ $attempt -le $max_attempts ]; do
        if pg_isready -h $host -p $port > /dev/null 2>&1; then
            echo "PostgreSQL is ready"
            return 0
        fi
        echo "Waiting for PostgreSQL... ($attempt/$max_attempts)"
        sleep 2
        ((attempt++))
    done

    echo "PostgreSQL failed to start"
    return 1
}
```

---

## Phase 4: Storage Configuration

### TODO: Create `scripts/setup-storage.sh`

- [ ] Check if MinIO is being used (local) or external S3
- [ ] For MinIO: Create default bucket
- [ ] Insert default storage bucket into `storage_buckets` table
- [ ] Validate S3 connectivity

### Storage Bucket Setup

```bash
# Create MinIO bucket
mc alias set catalyst $S3_ENDPOINT $S3_ACCESS_KEY $S3_SECRET_KEY
mc mb catalyst/$S3_BUCKET --ignore-existing

# Insert into database
psql -h localhost -p 5433 -U supabase -d supabase -c "
INSERT INTO storage_buckets (name, bucket_name, endpoint, access_key_id, tiers, is_default)
VALUES ('Default', '$S3_BUCKET', '$S3_ENDPOINT', '$S3_ACCESS_KEY', ARRAY['bronze','silver','gold']::storage_tier[], true)
ON CONFLICT DO NOTHING;
"
```

---

## Phase 5: Admin User Creation

### TODO: Update `scripts/create-admin-user.sh`

- [ ] Fix database references (use Supabase DB, not Iceberg catalog)
- [ ] Add option to run non-interactively with env vars
- [ ] Add validation of created user
- [ ] Return credentials summary

### Integration with Installer

```bash
# Called from main installer
./docker/scripts/create-admin-user.sh "$ADMIN_EMAIL" "$ADMIN_PASSWORD"
```

---

## Phase 6: Validation

### TODO: Create `scripts/validate-installation.sh`

- [ ] Check all services are running
- [ ] Validate database connectivity (both databases)
- [ ] Test API health endpoint
- [ ] Test authentication flow
- [ ] Test S3 connectivity
- [ ] Generate installation report

### Validation Checks

```bash
validate_installation() {
    echo "=== Catalyst Installation Validation ==="

    # Check services
    check_service "catalyst-postgres" 5432
    check_service "catalyst-supabase-db" 5433
    check_service "catalyst-supabase-auth" 9999

    # Check API
    curl -s http://$PLATFORM_URL:8000/health | jq .

    # Check auth
    curl -s http://$PLATFORM_URL:8000/auth/status | jq .

    # Check S3
    curl -s http://$PLATFORM_URL:8000/config | jq .s3
}
```

---

## Phase 7: Main Installer Script

### TODO: Create `install.sh`

Master script that orchestrates all phases:

```bash
#!/bin/bash
set -e

echo "╔═══════════════════════════════════════════╗"
echo "║     Catalyst AI Datalake Installer         ║"
echo "╚═══════════════════════════════════════════╝"

# Parse arguments
INTERACTIVE=true
SKIP_SECRETS=false
ADMIN_EMAIL=""
ADMIN_PASSWORD=""

while [[ $# -gt 0 ]]; do
    case $1 in
        --non-interactive) INTERACTIVE=false ;;
        --skip-secrets) SKIP_SECRETS=false ;;
        --admin-email) ADMIN_EMAIL="$2"; shift ;;
        --admin-password) ADMIN_PASSWORD="$2"; shift ;;
        *) echo "Unknown option: $1"; exit 1 ;;
    esac
    shift
done

# Phase 1: Generate secrets
if [ "$SKIP_SECRETS" = false ]; then
    ./scripts/generate-secrets.sh
fi

# Phase 2: Configure environment
./scripts/setup-env.sh

# Phase 3: Start infrastructure
./scripts/setup-infrastructure.sh

# Phase 4: Configure storage
./scripts/setup-storage.sh

# Phase 5: Create admin user
if [ -n "$ADMIN_EMAIL" ]; then
    ./docker/scripts/create-admin-user.sh "$ADMIN_EMAIL" "$ADMIN_PASSWORD"
fi

# Phase 6: Validate installation
./scripts/validate-installation.sh

echo ""
echo "=== Installation Complete ==="
echo ""
echo "Access Points:"
echo "  UI:       http://$PLATFORM_URL:3000"
echo "  API:      http://$PLATFORM_URL:8000"
echo "  API Docs: http://$PLATFORM_URL:8000/docs"
echo ""
```

---

## File Structure

```
/home/ansible/projects/catalyst/
├── install.sh                      # Main installer entry point
├── scripts/
│   ├── generate-secrets.sh         # Phase 1: Secret generation
│   ├── setup-env.sh                # Phase 2: Environment configuration
│   ├── setup-infrastructure.sh     # Phase 3: Docker services
│   ├── setup-storage.sh            # Phase 4: S3 bucket configuration
│   └── validate-installation.sh    # Phase 6: Installation validation
├── docker/
│   └── scripts/
│       └── create-admin-user.sh    # Phase 5: Admin user (existing, needs fixes)
└── .env.example                    # Template (existing)
```

---

## Usage Examples

### Interactive Installation (New Setup)

```bash
./install.sh
```

Prompts for:
- Platform URL
- S3 configuration
- Admin email/password

### Non-Interactive Installation (Automation)

```bash
./install.sh \
    --non-interactive \
    --admin-email admin@example.com \
    --admin-password "SecurePass123!"
```

Uses defaults or environment variables for configuration.

### Upgrade Existing Installation

```bash
./install.sh --skip-secrets
```

Skips secret generation, updates services only.

---

## Dependencies

Scripts require:
- bash 4.0+
- Docker & Docker Compose
- curl
- jq
- openssl
- Python 3 with PyJWT (`pip install pyjwt`)
- PostgreSQL client (psql, pg_isready)
- MinIO client (mc) - optional, for local MinIO setup

---

## Security Considerations

- [ ] Secrets are generated with cryptographically secure random
- [ ] `.env` file permissions set to 600 (owner read/write only)
- [ ] Passwords meet minimum complexity requirements
- [ ] Service keys have long expiration (10 years) but can be rotated
- [ ] No secrets logged or echoed to terminal
- [ ] Backup existing `.env` before overwriting

---

## Error Handling

- [ ] Check for required dependencies before starting
- [ ] Validate each phase before proceeding to next
- [ ] Provide clear error messages with remediation steps
- [ ] Support `--verbose` flag for debugging
- [ ] Create installation log file

---

## Future Enhancements

- [ ] Support for Kubernetes deployment (Helm chart)
- [ ] Cloud-specific installers (AWS, GCP, Azure)
- [ ] TLS/HTTPS configuration
- [ ] Backup and restore scripts
- [ ] Upgrade/migration scripts
- [ ] Health monitoring setup (alerts)
