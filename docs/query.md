# Query Tool

The Query tab provides a powerful SQL interface for querying Iceberg tables.

## Interface Layout

### Left Panel - Table Browser
Hierarchical tree view of all tables:
```
Domain
└── Database
    └── Table
        ├── column1 (type)
        ├── column2 (type)
        └── ...
```

- Click to expand/collapse nodes
- Drag tables to the Visual Builder
- Search to filter tables

### Right Panel - Query Tabs

#### Visual Tab
Drag-and-drop query builder:
- Drag tables from the browser onto the canvas
- Drag columns between tables to create joins
- Check/uncheck columns to include in SELECT
- Configure join types (INNER, LEFT, RIGHT, FULL)
- Auto-generates SQL

#### SQL Tab
Direct SQL editor:
- Syntax highlighting
- Ctrl+Enter to execute
- Shows generated SQL from Visual Builder
- Copy to clipboard

#### Results Tab
Query results display:
- Row count and column count
- Execution time
- Horizontal scroll slider for wide tables
- Export to CSV

## SQL Execution

Queries are executed using DuckDB against Iceberg tables:

1. All Iceberg tables are loaded and converted to Arrow format
2. Tables are registered as DuckDB views
3. Table names are converted: `domain.database.table` → `domain_database_table`
4. SQL is preprocessed to handle both formats
5. Results are returned as JSON

### Table Name Formats

Both formats work in SQL:
```sql
-- Dotted format (auto-converted)
SELECT * FROM baseball.imported.batting

-- Underscore format
SELECT * FROM baseball_imported_batting
```

## API Endpoints

### Execute SQL
```
POST /query/sql
Content-Type: application/json

{
  "sql": "SELECT * FROM baseball_imported_batting LIMIT 10"
}
```

Response:
```json
{
  "schema": [
    {"name": "player_id", "type": "object"},
    {"name": "year_id", "type": "int64"}
  ],
  "data": {
    "player_id": ["player1", "player2"],
    "year_id": [2020, 2021]
  },
  "row_count": 2
}
```

### Query with Filters
```
POST /query
Content-Type: application/json

{
  "table": "domain.database.table",
  "columns": ["col1", "col2"],
  "filters": [
    {"column": "status", "operator": "=", "value": "active"}
  ],
  "limit": 100
}
```

### Get Table Data
```
GET /query/{namespace}/{table_name}?limit=100
```

### Get Row Count
```
GET /query/{namespace}/{table_name}/count
```

## Visual Query Builder

### Creating Joins

1. Drag first table to canvas
2. Drag second table to canvas
3. Drag a column from one table to a column on another
4. A join is created between those columns
5. Select join type from dropdown

### Generated SQL Example

```sql
SELECT t0.player_id, t0.year_id, t1.first_name, t1.last_name
FROM baseball.imported.batting AS t0
INNER JOIN baseball.imported.people AS t1
  ON t0.player_id = t1.player_id
LIMIT 100
```

## UI Components

- `ui/components/query/query-tab.tsx` - Main query interface
- `ui/components/query/table-browser.tsx` - Hierarchical table tree
- `ui/components/query/visual-query-builder.tsx` - Drag-and-drop builder
- `ui/components/query/sql-editor.tsx` - SQL text editor
- `ui/components/query/results-viewer.tsx` - Results display with slider

## Notes

- NaN and Infinity values are converted to null in results
- Maximum 10,000 rows returned by default
- Use LIMIT clause for large tables
- Results can be exported to CSV
