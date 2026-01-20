#!/bin/bash
#
# Create the initial Super Admin user for Catalyst
#
# This script creates a user in Supabase GoTrue and syncs them to the
# Catalyst database as a super admin. Run this during initial deployment.
#
# Usage:
#   ./create-admin-user.sh
#   ./create-admin-user.sh admin@example.com MySecurePassword123
#
# Environment variables (can also be passed as arguments):
#   ADMIN_EMAIL    - Email for the admin user
#   ADMIN_PASSWORD - Password for the admin user
#
# Required environment variables (from .env):
#   SUPABASE_URL        - Supabase GoTrue URL
#   SUPABASE_SERVICE_KEY - Supabase service role key
#

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Load .env file if it exists
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

if [ -f "$PROJECT_ROOT/.env" ]; then
    echo -e "${YELLOW}Loading configuration from .env...${NC}"
    set -a
    source "$PROJECT_ROOT/.env"
    set +a
fi

# Get admin credentials from arguments or prompt
ADMIN_EMAIL="${1:-$ADMIN_EMAIL}"
ADMIN_PASSWORD="${2:-$ADMIN_PASSWORD}"

if [ -z "$ADMIN_EMAIL" ]; then
    read -p "Enter admin email: " ADMIN_EMAIL
fi

if [ -z "$ADMIN_PASSWORD" ]; then
    read -s -p "Enter admin password: " ADMIN_PASSWORD
    echo
fi

# Validate inputs
if [ -z "$ADMIN_EMAIL" ] || [ -z "$ADMIN_PASSWORD" ]; then
    echo -e "${RED}Error: Email and password are required${NC}"
    exit 1
fi

if [ ${#ADMIN_PASSWORD} -lt 8 ]; then
    echo -e "${RED}Error: Password must be at least 8 characters${NC}"
    exit 1
fi

# Check required environment variables
SUPABASE_URL="${SUPABASE_URL:-http://localhost:9999}"
SUPABASE_SERVICE_KEY="${SUPABASE_SERVICE_KEY}"

if [ -z "$SUPABASE_SERVICE_KEY" ]; then
    echo -e "${RED}Error: SUPABASE_SERVICE_KEY is not set${NC}"
    echo "Set it in .env or export it before running this script"
    exit 1
fi

echo ""
echo "=== Catalyst Admin User Setup ==="
echo ""
echo "Supabase URL: $SUPABASE_URL"
echo "Admin Email:  $ADMIN_EMAIL"
echo ""

# Check if Supabase is accessible
echo -e "${YELLOW}Checking Supabase connectivity...${NC}"
HEALTH_RESPONSE=$(curl -s -o /dev/null -w "%{http_code}" "$SUPABASE_URL/health" 2>/dev/null || echo "000")

if [ "$HEALTH_RESPONSE" != "200" ]; then
    echo -e "${RED}Error: Cannot connect to Supabase at $SUPABASE_URL${NC}"
    echo "Make sure Supabase is running: docker compose up -d supabase-auth"
    exit 1
fi
echo -e "${GREEN}Supabase is accessible${NC}"

# Create user in Supabase using admin API
echo ""
echo -e "${YELLOW}Creating user in Supabase...${NC}"

CREATE_RESPONSE=$(curl -s -X POST "$SUPABASE_URL/admin/users" \
    -H "Authorization: Bearer $SUPABASE_SERVICE_KEY" \
    -H "Content-Type: application/json" \
    -d "{
        \"email\": \"$ADMIN_EMAIL\",
        \"password\": \"$ADMIN_PASSWORD\",
        \"email_confirm\": true,
        \"user_metadata\": {
            \"is_initial_admin\": true
        }
    }")

# Check for errors
if echo "$CREATE_RESPONSE" | grep -q '"error"'; then
    ERROR_MSG=$(echo "$CREATE_RESPONSE" | grep -o '"msg":"[^"]*"' | cut -d'"' -f4)
    if echo "$ERROR_MSG" | grep -q -i "already registered"; then
        echo -e "${YELLOW}User already exists in Supabase${NC}"
    else
        echo -e "${RED}Error creating user: $ERROR_MSG${NC}"
        echo "Full response: $CREATE_RESPONSE"
        exit 1
    fi
else
    SUPABASE_USER_ID=$(echo "$CREATE_RESPONSE" | grep -o '"id":"[^"]*"' | head -1 | cut -d'"' -f4)
    echo -e "${GREEN}User created in Supabase with ID: $SUPABASE_USER_ID${NC}"
fi

# Get the user ID if we didn't just create them
if [ -z "$SUPABASE_USER_ID" ]; then
    echo -e "${YELLOW}Looking up existing user...${NC}"
    LIST_RESPONSE=$(curl -s -X GET "$SUPABASE_URL/admin/users" \
        -H "Authorization: Bearer $SUPABASE_SERVICE_KEY")

    SUPABASE_USER_ID=$(echo "$LIST_RESPONSE" | grep -o "\"id\":\"[^\"]*\",\"aud\":\"authenticated\",\"role\":\"[^\"]*\",\"email\":\"$ADMIN_EMAIL\"" | head -1 | grep -o '"id":"[^"]*"' | cut -d'"' -f4)

    if [ -z "$SUPABASE_USER_ID" ]; then
        echo -e "${RED}Error: Could not find user ID${NC}"
        exit 1
    fi
    echo -e "${GREEN}Found user ID: $SUPABASE_USER_ID${NC}"
fi

# Now sync the user to Catalyst database and make them super admin
echo ""
echo -e "${YELLOW}Syncing user to Catalyst database...${NC}"

# First, log in to get a token
LOGIN_RESPONSE=$(curl -s -X POST "$SUPABASE_URL/token?grant_type=password" \
    -H "Content-Type: application/json" \
    -d "{
        \"email\": \"$ADMIN_EMAIL\",
        \"password\": \"$ADMIN_PASSWORD\"
    }")

ACCESS_TOKEN=$(echo "$LOGIN_RESPONSE" | grep -o '"access_token":"[^"]*"' | cut -d'"' -f4)

if [ -z "$ACCESS_TOKEN" ]; then
    echo -e "${RED}Error: Could not log in to get access token${NC}"
    echo "Response: $LOGIN_RESPONSE"
    exit 1
fi

# Sync user via API (this creates them in Catalyst DB)
API_URL="${NEXT_PUBLIC_API_URL:-http://localhost:8000}"
SYNC_RESPONSE=$(curl -s -X POST "$API_URL/auth/sync" \
    -H "Authorization: Bearer $ACCESS_TOKEN" \
    -H "Content-Type: application/json")

if echo "$SYNC_RESPONSE" | grep -q '"error"'; then
    echo -e "${YELLOW}Note: User sync returned: $SYNC_RESPONSE${NC}"
else
    echo -e "${GREEN}User synced to Catalyst database${NC}"
fi

# Verify the user is a super admin in Catalyst DB
echo ""
echo -e "${YELLOW}Verifying super admin status...${NC}"

# Check directly in the database
ADMIN_CHECK=$(docker exec catalyst-postgres psql -U catalyst -d iceberg_catalog -t -c \
    "SELECT is_super_admin FROM users WHERE email = '$ADMIN_EMAIL';" 2>/dev/null | tr -d ' \n')

if [ "$ADMIN_CHECK" = "t" ]; then
    echo -e "${GREEN}User is confirmed as Super Admin${NC}"
else
    echo -e "${YELLOW}Making user a Super Admin...${NC}"
    docker exec catalyst-postgres psql -U catalyst -d iceberg_catalog -c \
        "UPDATE users SET is_super_admin = true WHERE email = '$ADMIN_EMAIL';"
    echo -e "${GREEN}User promoted to Super Admin${NC}"
fi

echo ""
echo "=== Setup Complete ==="
echo ""
echo -e "${GREEN}Admin user created successfully!${NC}"
echo ""
echo "Email:    $ADMIN_EMAIL"
echo "Login at: ${CATALYST_UI_URL:-http://localhost:3000}"
echo ""
echo "This user has full Super Admin privileges and can:"
echo "  - Manage all users and roles"
echo "  - Access all platform features"
echo "  - Create additional admin accounts"
echo ""
