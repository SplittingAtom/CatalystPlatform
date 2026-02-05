# Catalyst Terminal Environment

You are running inside the Catalyst Data Platform terminal container.
You have access to the Catalyst REST API and can help users manage their data lake.

## API Access

- **REST API**: $CATALYST_API_URL (default: http://api:8000)
- **Rust Data Plane**: $CATALYST_RUST_URL (default: http://catalyst-flight-rust:8817)
- **Auth Token**: $CATALYST_TOKEN (JWT for authenticated requests)
- **API Docs**: $CATALYST_API_URL/docs

## Authentication

All API requests should include the auth header:
```bash
-H "Authorization: Bearer $CATALYST_TOKEN"
```

## Common Operations

### Execute a SQL query
```bash
curl -s "$CATALYST_API_URL/query/sql" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $CATALYST_TOKEN" \
  -d '{"query": "SELECT * FROM baseball.mlb.batting LIMIT 5"}' | jq
```

### List the full catalog tree
```bash
curl -s "$CATALYST_API_URL/catalog/tree" \
  -H "Authorization: Bearer $CATALYST_TOKEN" | jq
```

### List namespaces in a catalog
```bash
curl -s "$CATALYST_API_URL/catalog/namespaces" \
  -H "Authorization: Bearer $CATALYST_TOKEN" | jq
```

### Get table schema
```bash
curl -s "$CATALYST_API_URL/catalog/table/{catalog}/{namespace}/{table}" \
  -H "Authorization: Bearer $CATALYST_TOKEN" | jq
```

### Ingest a CSV file
```bash
curl -s "$CATALYST_API_URL/ingestion/upload" \
  -H "Authorization: Bearer $CATALYST_TOKEN" \
  -F "file=@/home/catalyst/terminal/data.csv" \
  -F "catalog=sandbox" \
  -F "namespace=test" \
  -F "table=my_table"
```

### Check API health
```bash
curl -s "$CATALYST_API_URL/health" | jq
```

### List storage buckets
```bash
curl -s "$CATALYST_API_URL/storage/buckets" \
  -H "Authorization: Bearer $CATALYST_TOKEN" | jq
```

## Shell Aliases

These aliases are pre-configured:
- `cquery "SQL"` - Execute a SQL query
- `ctables` - Show the full catalog tree
- `cnamespaces` - List all namespaces
- `chealth` - Check API health

## Data Model

Tables use three-level notation: `catalog.namespace.table`

Example: `baseball.mlb.batting`

Namespace tiers determine storage:
- Bronze (`_raw` suffix) - Raw data
- Silver (`_cleaned` suffix) - Validated data
- Gold (no suffix) - Business-ready data

## File System

- `/home/catalyst/terminal/` - Working directory (mounted from host, persists across restarts)
- `/home/catalyst/terminal/scripts/` - Helper scripts
- `/home/catalyst/terminal/workspace/` - User working area

## Response Format

API data endpoints return JSON with columnar data:
```json
{
  "schema": [{"name": "player_id", "type": "string"}],
  "data": {"player_id": ["abc", "def"], "year": [2020, 2021]},
  "row_count": 2,
  "total_count": 5000
}
```
