#!/usr/bin/env bash
set -euo pipefail

# query.sh — Execute SQL queries against the Catalyst API.
#
# Usage:
#   query.sh "SELECT * FROM baseball.mlb.batting LIMIT 5"
#   query.sh -f analysis.sql
#   query.sh "SELECT count(*) FROM t" --csv

# shellcheck disable=SC1091
source "$(dirname "$0")/_common.sh"

usage() {
    echo "Usage: query.sh [OPTIONS] \"SQL\""
    echo ""
    echo "Execute SQL queries against the Catalyst API."
    echo ""
    echo "Options:"
    echo "  -f FILE    Read SQL from file"
    echo "  --csv      Output as CSV instead of JSON"
    echo "  --help     Show this help message"
    echo ""
    echo "Examples:"
    echo "  query.sh \"SELECT * FROM baseball.mlb.batting LIMIT 5\""
    echo "  query.sh -f my_query.sql"
    echo "  query.sh \"SELECT count(*) FROM baseball.mlb.batting\" --csv"
}

json_to_csv() {
    # Convert columnar JSON response to CSV rows
    jq -r '
        .schema as $schema |
        .data as $data |
        ($schema | map(.name)) as $cols |
        ($cols | join(",")),
        (
            ($data[$cols[0]] | length) as $len |
            range($len) |
            . as $i |
            [$cols[] as $c | $data[$c][$i] // ""] |
            map(tostring) |
            join(",")
        )
    ' 2>/dev/null
}

# Parse arguments
sql=""
from_file=""
output_csv=false

while [ $# -gt 0 ]; do
    case "$1" in
        --help|-h)
            usage
            exit 0
            ;;
        -f)
            shift
            from_file="${1:-}"
            if [ -z "$from_file" ]; then
                echo -e "${RED}Missing filename after -f${NC}" >&2
                exit 1
            fi
            ;;
        --csv)
            output_csv=true
            ;;
        *)
            sql="$1"
            ;;
    esac
    shift
done

# Read SQL from file if specified
if [ -n "$from_file" ]; then
    if [ ! -f "$from_file" ]; then
        echo -e "${RED}File not found: $from_file${NC}" >&2
        exit 1
    fi
    sql=$(cat "$from_file")
fi

if [ -z "$sql" ]; then
    echo -e "${RED}No SQL query provided.${NC}" >&2
    usage >&2
    exit 1
fi

_require_token

# Execute query
response=$(curl -s -w "\n%{http_code}" \
    "$API_URL/query/sql" \
    -H "Content-Type: application/json" \
    -H "Authorization: Bearer $CATALYST_TOKEN" \
    -d "{\"sql\": $(echo "$sql" | jq -Rs '.')}" 2>/dev/null) || {
    echo -e "${RED}Failed to connect to API at $API_URL${NC}" >&2
    exit 1
}

body=$(echo "$response" | head -n -1)
status_code=$(echo "$response" | tail -n 1)

if [ "$status_code" != "200" ]; then
    echo -e "${RED}Query failed (HTTP $status_code).${NC}" >&2
    echo "$body" | jq '.detail // .error // .message // .' >&2 2>/dev/null || echo "$body" >&2
    exit 1
fi

if [ "$output_csv" = true ]; then
    echo "$body" | json_to_csv
else
    echo "$body" | jq '.'
fi
