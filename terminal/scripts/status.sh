#!/usr/bin/env bash
set -euo pipefail

# status.sh — Quick health check for all Catalyst services.
#
# Usage:
#   status.sh          # colored status display
#   status.sh --json   # machine-readable JSON output

# shellcheck disable=SC1091
source "$(dirname "$0")/_common.sh"

RUST_URL="${CATALYST_RUST_URL:-http://catalyst-flight-rust:8817}"
TIMEOUT=3

usage() {
    echo "Usage: status.sh [OPTIONS]"
    echo ""
    echo "Check health of Catalyst platform services."
    echo ""
    echo "Options:"
    echo "  --json    Output JSON instead of colored text"
    echo "  --help    Show this help message"
}

check_service() {
    local url="$1"
    local endpoint="${2:-/health}"

    local response status_code
    response=$(curl -s -w "\n%{http_code}" --connect-timeout "$TIMEOUT" \
        "${url}${endpoint}" 2>/dev/null) || {
        echo "offline"
        return
    }

    status_code=$(echo "$response" | tail -n 1)
    if [ "$status_code" = "200" ]; then
        echo "online"
    else
        echo "degraded"
    fi
}

if [ "${1:-}" = "--help" ] || [ "${1:-}" = "-h" ]; then
    usage
    exit 0
fi

python_status=$(check_service "$API_URL" "/health")
rust_status=$(check_service "$RUST_URL" "/health")

if [ "${1:-}" = "--json" ]; then
    jq -n \
        --arg py_url "$API_URL" --arg py_status "$python_status" \
        --arg rs_url "$RUST_URL" --arg rs_status "$rust_status" \
        '{services: {python_api: {url: $py_url, status: $py_status}, rust_api: {url: $rs_url, status: $rs_status}}}'
    exit 0
fi

echo ""
echo -e "  ${CYAN}Catalyst Services${NC}"
echo ""

# Python API
printf "  %-35s" "Python API ($API_URL):"
case "$python_status" in
    online)   echo -e "${GREEN}online${NC}" ;;
    degraded) echo -e "${YELLOW}degraded${NC}" ;;
    *)        echo -e "${RED}offline${NC}" ;;
esac

# Rust API
printf "  %-35s" "Rust API ($RUST_URL):"
case "$rust_status" in
    online)   echo -e "${GREEN}online${NC}" ;;
    degraded) echo -e "${YELLOW}degraded${NC}" ;;
    *)        echo -e "${RED}offline${NC}" ;;
esac

echo ""
