#!/usr/bin/env bash
set -euo pipefail

# catalog.sh — Progressive catalog browser for the Catalyst data lake.
#
# Usage:
#   catalog.sh                              # full tree
#   catalog.sh baseball                     # namespaces in catalog
#   catalog.sh baseball mlb                 # tables in namespace
#   catalog.sh baseball mlb batting         # table schema/metadata

# shellcheck disable=SC1091
source "$(dirname "$0")/_common.sh"

usage() {
    echo "Usage: catalog.sh [catalog] [namespace] [table]"
    echo ""
    echo "Browse the Catalyst Neutron catalog progressively."
    echo ""
    echo "Arguments:"
    echo "  (none)                     Show full catalog tree"
    echo "  catalog                    Show namespaces in a catalog"
    echo "  catalog namespace          Show tables in a namespace"
    echo "  catalog namespace table    Show table schema and metadata"
    echo ""
    echo "Examples:"
    echo "  catalog.sh"
    echo "  catalog.sh baseball"
    echo "  catalog.sh baseball mlb"
    echo "  catalog.sh baseball mlb batting"
}

api_get() {
    local path="$1"
    local response status_code body

    response=$(curl -s -w "\n%{http_code}" \
        "$API_URL$path" \
        -H "Authorization: Bearer $CATALYST_TOKEN" 2>/dev/null) || {
        echo -e "${RED}Failed to connect to API at $API_URL${NC}" >&2
        return 1
    }

    body=$(echo "$response" | head -n -1)
    status_code=$(echo "$response" | tail -n 1)

    if [ "$status_code" != "200" ]; then
        echo -e "${RED}Request failed (HTTP $status_code).${NC}" >&2
        echo "$body" | jq '.detail // .error // .message // .' >&2 2>/dev/null || echo "$body" >&2
        return 1
    fi

    echo "$body" | jq '.'
}

if [ "${1:-}" = "--help" ] || [ "${1:-}" = "-h" ]; then
    usage
    exit 0
fi

_require_token

case $# in
    0)
        echo -e "${CYAN}Catalog Tree${NC}"
        api_get "/catalog/tree"
        ;;
    1)
        validate_name "$1" "catalog" || exit 1
        echo -e "${CYAN}Catalog: $1${NC}"
        api_get "/catalog/domain/$1"
        ;;
    2)
        validate_name "$1" "catalog" || exit 1
        validate_name "$2" "namespace" || exit 1
        echo -e "${CYAN}Namespace: $1.$2${NC}"
        api_get "/catalog/database/$1/$2"
        ;;
    3)
        validate_name "$1" "catalog" || exit 1
        validate_name "$2" "namespace" || exit 1
        validate_name "$3" "table" || exit 1
        echo -e "${CYAN}Table: $1.$2.$3${NC}"
        api_get "/catalog/table/$1/$2/$3"
        ;;
    *)
        echo -e "${RED}Too many arguments.${NC}" >&2
        usage >&2
        exit 1
        ;;
esac
