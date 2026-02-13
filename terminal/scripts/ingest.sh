#!/usr/bin/env bash
set -euo pipefail

# ingest.sh — Upload data files into Catalyst Iceberg tables.
#
# Usage:
#   ingest.sh data.csv catalog.namespace table_name
#   ingest.sh data.json catalog.namespace table_name
#   ingest.sh data.parquet catalog.namespace table_name

# shellcheck disable=SC1091
source "$(dirname "$0")/_common.sh"

usage() {
    echo "Usage: ingest.sh FILE NAMESPACE TABLE"
    echo ""
    echo "Upload a data file into a Catalyst Iceberg table."
    echo ""
    echo "Arguments:"
    echo "  FILE        Path to data file (.csv, .json, or .parquet)"
    echo "  NAMESPACE   Target namespace (catalog.namespace format)"
    echo "  TABLE       Target table name"
    echo ""
    echo "Supported formats: CSV, JSON, Parquet"
    echo ""
    echo "Examples:"
    echo "  ingest.sh data.csv baseball.mlb_raw batting"
    echo "  ingest.sh records.json sales.raw orders"
    echo "  ingest.sh export.parquet analytics.silver metrics"
}

if [ "${1:-}" = "--help" ] || [ "${1:-}" = "-h" ]; then
    usage
    exit 0
fi

if [ $# -lt 3 ]; then
    echo -e "${RED}Missing arguments.${NC}" >&2
    usage >&2
    exit 1
fi

file_path="$1"
namespace="$2"
table_name="$3"

# Validate inputs
validate_namespace "$namespace" || exit 1
validate_name "$table_name" "table" || exit 1

# Validate file exists
if [ ! -f "$file_path" ]; then
    echo -e "${RED}File not found: $file_path${NC}" >&2
    exit 1
fi

# Detect format from extension
extension="${file_path##*.}"
extension=$(echo "$extension" | tr '[:upper:]' '[:lower:]')

case "$extension" in
    csv)  format="csv" ;;
    json) format="json" ;;
    parquet|pq) format="parquet" ;;
    *)
        echo -e "${RED}Unsupported file format: .$extension${NC}" >&2
        echo "Supported: .csv, .json, .parquet" >&2
        exit 1
        ;;
esac

_require_token

echo -e "${CYAN}Uploading ${file_path} as ${format} to ${namespace}.${table_name}...${NC}"

response=$(curl -s -w "\n%{http_code}" \
    "$API_URL/ingest/${namespace}/${table_name}/${format}" \
    -H "Authorization: Bearer $CATALYST_TOKEN" \
    -F "file=@${file_path}" 2>/dev/null) || {
    echo -e "${RED}Failed to connect to API at $API_URL${NC}" >&2
    exit 1
}

body=$(echo "$response" | head -n -1)
status_code=$(echo "$response" | tail -n 1)

if [ "$status_code" = "200" ] || [ "$status_code" = "201" ]; then
    rows=$(echo "$body" | jq -r '.rows_ingested // .row_count // "unknown"' 2>/dev/null)
    echo -e "${GREEN}Ingested ${rows} rows into ${namespace}.${table_name}${NC}"
    echo "$body" | jq '.' 2>/dev/null || echo "$body"
else
    echo -e "${RED}Ingestion failed (HTTP $status_code).${NC}" >&2
    echo "$body" | jq '.detail // .error // .message // .' >&2 2>/dev/null || echo "$body" >&2
    exit 1
fi
