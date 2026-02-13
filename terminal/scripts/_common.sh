#!/usr/bin/env bash
# Shared constants and helpers for Catalyst terminal scripts.

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

API_URL="${CATALYST_API_URL:-http://api:8000}"

_require_token() {
    if [ -z "${CATALYST_TOKEN:-}" ]; then
        if [ -f "$HOME/.catalyst_token" ]; then
            # shellcheck disable=SC1091
            source "$HOME/.catalyst_token"
        fi
    fi
    if [ -z "${CATALYST_TOKEN:-}" ]; then
        echo -e "${RED}Not authenticated.${NC} Run: ${CYAN}login.sh${NC}" >&2
        return 1
    fi
}

# Validate a name segment (catalog, namespace, table)
# Must be lowercase, start with letter, only contain letters/numbers/underscores
validate_name() {
    local name="$1"
    local label="${2:-name}"
    if ! [[ "$name" =~ ^[a-z][a-z0-9_]*$ ]]; then
        echo -e "${RED}Invalid ${label}: ${name}${NC}" >&2
        echo "Names must be lowercase, start with a letter, and contain only letters, numbers, and underscores." >&2
        return 1
    fi
}

# Validate a dotted namespace (catalog.namespace)
validate_namespace() {
    local ns="$1"
    if ! [[ "$ns" =~ ^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$ ]]; then
        echo -e "${RED}Invalid namespace: ${ns}${NC}" >&2
        echo "Format: catalog.namespace (e.g., baseball.mlb_raw)" >&2
        return 1
    fi
}
