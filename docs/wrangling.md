# Data Wrangling

The Wrangling tab provides data transformation capabilities through a visual pipeline builder.

## Available Operations

### Filter
Filter rows based on conditions.

```json
{
  "table": "domain.database.table",
  "column": "column_name",
  "operator": "=",
  "value": "filter_value"
}
```

Supported operators: `=`, `!=`, `>`, `<`, `>=`, `<=`, `LIKE`, `IN`

### Select
Select specific columns from a table.

```json
{
  "table": "domain.database.table",
  "columns": ["col1", "col2", "col3"]
}
```

### Sort
Sort data by one or more columns.

```json
{
  "table": "domain.database.table",
  "columns": ["col1", "col2"],
  "ascending": [true, false]
}
```

### Rename
Rename columns.

```json
{
  "table": "domain.database.table",
  "renames": {
    "old_name": "new_name"
  }
}
```

### Drop
Remove columns from the result.

```json
{
  "table": "domain.database.table",
  "columns": ["col_to_drop1", "col_to_drop2"]
}
```

### Deduplicate
Remove duplicate rows.

```json
{
  "table": "domain.database.table",
  "columns": ["col1", "col2"]
}
```

## Pipeline Execution

Chain multiple operations together:

```json
POST /wrangle/pipeline
{
  "table": "domain.database.table",
  "operations": [
    {"type": "filter", "column": "status", "operator": "=", "value": "active"},
    {"type": "select", "columns": ["id", "name", "created_at"]},
    {"type": "sort", "columns": ["created_at"], "ascending": [false]}
  ]
}
```

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/wrangle/filter` | POST | Filter rows |
| `/wrangle/select` | POST | Select columns |
| `/wrangle/sort` | POST | Sort data |
| `/wrangle/rename` | POST | Rename columns |
| `/wrangle/drop` | POST | Drop columns |
| `/wrangle/deduplicate` | POST | Remove duplicates |
| `/wrangle/pipeline` | POST | Execute pipeline |

## UI Components

- `ui/components/wrangling/wrangling-tab.tsx` - Main wrangling interface
- `ui/components/wrangling/draggable-operation.tsx` - Draggable operation cards

## Notes

- Operations are executed in order
- Preview transformations before applying
- Results can be saved to a new table
