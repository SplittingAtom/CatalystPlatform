# Query Tool

The Query tab provides a powerful interface for querying Iceberg tables with both SQL and Visual query building modes.

## Interface Layout

The Query interface consists of three main areas:

```
┌─────────────────┬─────────────────────────────────────┬─────────────────┐
│                 │                                     │                 │
│   Table Tree    │       SQL / Visual Editor           │  History/Saved  │
│   (Left Panel)  │       (Center Panel)                │  (Right Panel)  │
│                 │                                     │                 │
│  - SQL/Visual   │  SQL: Code editor with syntax       │  Query History  │
│    mode toggle  │       highlighting                  │  or Saved       │
│  - Search       │                                     │  Queries        │
│  - Hierarchical │  Visual: Drag-and-drop canvas       │                 │
│    tree view    │         with table cards            │                 │
│                 │                                     │                 │
└─────────────────┴─────────────────────────────────────┴─────────────────┘
                  │                                     │
                  │          Results Panel              │
                  │    (Below editor, both modes)       │
                  └─────────────────────────────────────┘
```

### Left Panel - Table Tree

Hierarchical tree view of all tables in the catalog:

```
Domain (folder icon - blue)
└── Database (database icon - colored by tier)
    └── Table (table icon - draggable)
        ├── column1 (type icon)
        ├── column2 (type icon)
        └── ...
```

**Features:**
- **SQL/Visual Mode Toggle**: Switch between modes using the tabs in the panel header
- **Search**: Filter tables by name using the search input
- **Expand/Collapse**: Click chevrons to expand or collapse nodes
- **Drag Tables**: All tables are draggable in both SQL and Visual modes
- **Click Tables**: In SQL mode, clicking a table inserts a reference
- **Double-Click**: In SQL mode, generates a full SELECT query; in Visual mode, adds table to canvas
- **Right-Click Context Menu**: Opens SQL query templates menu (see below)
- **Hover Tooltips**: Hover over tables to see row count, column count, and schema preview

**Database Icon Colors by Quality Tier:**
- **Bronze**: Amber/orange color
- **Silver**: Slate/gray color
- **Gold**: Yellow color

### Table Context Menu

Right-click on any table in the tree to open a context menu with SQL query templates:

| Menu Option | Generated SQL |
|-------------|---------------|
| **SELECT * FROM table** | `SELECT *`<br>`FROM domain_database_table`<br>`LIMIT 1000` |
| **SELECT COUNT(*) FROM table** | `SELECT COUNT(*)`<br>`FROM domain_database_table` |
| **SELECT with WHERE template** | `SELECT`<br>`  *`<br>`FROM domain_database_table`<br>`WHERE 1=1`<br>`LIMIT 1000` |
| **SELECT with GROUP BY template** | `SELECT`<br>`  column1,`<br>`  column2`<br>`FROM domain_database_table`<br>`GROUP BY column1`<br>`ORDER BY column1` |

**Behavior:**
- Selecting any option inserts the SQL into the editor
- If in Visual mode, automatically switches to SQL mode
- Table names use underscore format (e.g., `baseball_bronze_batting`)
- Templates provide starting points to modify

**Use Cases:**
- Quickly preview table data with `SELECT *`
- Check table size with `SELECT COUNT(*)`
- Start building filtered queries with WHERE template
- Begin aggregation queries with GROUP BY template

### Center Panel - Editor

The center panel shows either the SQL Editor or Visual Builder based on the selected mode.

#### SQL Mode

Direct SQL editor with full syntax highlighting:

**Features:**
- Syntax highlighting with CodeMirror
- Autocomplete for SQL keywords and table names (Ctrl+Space)
- Format SQL (Ctrl+Shift+F)
- Execute query (Ctrl+Enter or F5)
- Copy SQL to clipboard
- Query History and Saved Queries buttons in header

**Drag-and-Drop:**
- Drag a table from the tree onto the SQL editor
- Automatically inserts: `SELECT * FROM table_name LIMIT 1000`
- The editor highlights when a table is being dragged over it

#### Visual Mode (Visual Query Builder)

Drag-and-drop query builder with a visual canvas:

**Features:**
- Drag tables from the tree onto the canvas
- Auto-join detection creates joins automatically for high-confidence matches
- Visual join boxes show join type and columns
- Select columns to include via checkboxes
- Filter, Sort, and Aggregation builders
- View and copy generated SQL
- Query History and Saved Queries buttons in header

**Canvas Toolbar:**
- Zoom controls (zoom in, zoom out, fit all)
- Auto-layout button to arrange tables in a grid
- Reset canvas to clear all tables
- Table and join count display

### Right Panel - History & Saved Queries

Toggle the right panel using the History or Bookmark buttons in the editor header:

- **Query History**: Recent queries with execution status, row count, and duration (stored in localStorage)
- **Saved Queries**: Queries saved as SQL Gists with sharing, versioning, and organization features (stored in PostgreSQL)

Click any query in either panel to load it into the SQL editor.

#### Saved Queries (Gists Integration)

Saved queries are stored as Gists with `language: sql`, providing:

| Feature | Description |
|---------|-------------|
| **Visibility** | Private (only you), Group (team members), or Public (organization-wide) |
| **Folders** | Organize queries into folders (stored as `folder-*` tags) |
| **Tags** | Add custom tags for organization and search |
| **Stars** | Star frequently used queries for quick access |
| **Versioning** | Full version history with restore capability |
| **Scope Filter** | View My Queries, Starred, Shared with Groups, or Public |

**Saving a Query:**
1. Write or execute a SQL query in the editor
2. Click the **+** button in the Saved panel header
3. Fill in:
   - **Visibility**: Choose Private, Group, or Public
   - **Name**: Descriptive name for the query
   - **Description**: Optional explanation of what the query does
   - **Folder**: Organize into existing or new folder
   - **Tags**: Add searchable tags
4. Click **Save**

**Loading a Query:**
- Click any saved query to load its SQL into the editor
- Use the scope dropdown to filter by My Queries, Starred, Group, or Public
- Search by name, description, or tags

**Managing Queries:**
- **Star**: Click the star icon to bookmark frequently used queries
- **Edit**: Click the edit icon to modify name, description, visibility, or tags
- **Delete**: Click the trash icon to remove a query (cannot be undone)
- **Right-click**: Context menu with Load, Star, Edit, and Delete options

## Table Interactions

Tables support multiple interaction methods in the tree panel:

### Click Behavior

| Action | SQL Mode | Visual Mode |
|--------|----------|-------------|
| **Single Click** | Inserts table reference at cursor | No action |
| **Double Click** | Generates `SELECT * FROM table LIMIT 1000` | Adds table to canvas |
| **Right Click** | Opens context menu with SQL templates | Opens context menu (switches to SQL mode) |

### Drag-and-Drop Behavior

Tables are **always draggable** in both SQL and Visual modes. The drop behavior depends on the target:

| Drop Target | Action |
|-------------|--------|
| SQL Editor | Inserts `SELECT * FROM table_name LIMIT 1000` and switches to SQL mode |
| Visual Canvas | Adds table card to canvas and switches to Visual mode |

## Visual Query Builder

### Adding Tables

1. **Drag from Tree**: Drag a table from the left panel onto the canvas
2. **Double-Click**: Double-click a table in the tree to add it to the canvas

Tables appear as cards showing the table name and columns with checkboxes.

### Creating Joins

There are multiple ways to create joins:

#### 1. Auto-Join Detection (Automatic)

When you add a table to the canvas, the system automatically detects potential joins:

- **High Confidence**: Matching ID columns (`id`, `_id`, `_key`, `_pk`) or foreign key patterns (`table_id` to `id`)
- **Medium Confidence**: Matching column names ending in `_id`, `_key`, or exact name matches

**High-confidence joins are automatically created** when you add a table. For example, if you add a `people` table with a `player_id` column to a canvas that already has a `batting` table with `player_id`, an INNER JOIN is automatically created.

#### 2. Drag Column to Column (Manual)

1. Drag a column from one table card
2. Drop it onto a column in another table card
3. A join is created between those columns

#### 3. Link Button (Manual)

1. Click the link icon on a table card (only visible when multiple tables are on canvas)
2. Opens the join dialog to configure the join

#### 4. Click Existing Join Box (Edit)

Click on a join box between tables to open the join configuration dialog.

### Join Types

Joins are visualized with colored boxes between table cards:

| Join Type | Color | Description |
|-----------|-------|-------------|
| **INNER** | Blue | Returns only matching rows from both tables |
| **LEFT** | Green | Returns all rows from left table, matched rows from right |
| **RIGHT** | Amber | Returns all rows from right table, matched rows from left |
| **FULL** | Purple | Returns all rows from both tables |

### Changing Join Type

**Right-Click on Join Box**: Cycles through join types in order:
```
INNER → LEFT → RIGHT → FULL → INNER
```

**Click on Join Box**: Opens the join configuration dialog to:
- Change join type via dropdown
- Change the join columns
- Delete the join

### Selecting Columns

- Check/uncheck columns in table cards to include them in the SELECT clause
- If no columns are selected, `SELECT *` is used
- The Field Selection panel below the canvas shows all selected columns
- Click X on a column chip to remove it, or "Clear All" to deselect all

### Query Modifiers

Below the canvas are three collapsible panels:

1. **Filters**: Add WHERE conditions with column, operator, and value
2. **Sort**: Add ORDER BY with column and direction (ASC/DESC)
3. **Aggregation**: Enable GROUP BY with aggregate functions (COUNT, SUM, AVG, MIN, MAX)

### Generated SQL

Click "View SQL" to see the generated SQL query. The SQL generator:

- Builds SELECT clause from selected columns
- Constructs JOIN graph using BFS traversal
- Handles multiple join paths correctly
- Warns about unjoined tables (Cartesian product)
- Auto-adds `LIMIT 1000` for safety
- Sanitizes identifiers to prevent SQL injection

### Example Generated SQL

```sql
SELECT
  t0.player_id,
  t0.year_id,
  t0.h AS hits,
  t1.first_name,
  t1.last_name
FROM baseball_imported_batting AS t0
INNER JOIN baseball_imported_people AS t1
  ON t0.player_id = t1.player_id
WHERE t0.year_id > 2000
ORDER BY t0.h DESC
LIMIT 1000
```

## Query Backend Toggle

The SQL Editor includes a **backend toggle** in the toolbar that allows switching between two query execution engines:

| Backend | Icon | Engine | Port | Best For |
|---------|------|--------|------|----------|
| **DuckDB** | Cpu | DuckDB | 8000 | Complex SQL, aggregations, CTAS, Views |
| **DataFusion** | Zap | DataFusion | 8817 | Large datasets, streaming results (tables only) |

### Backend Selection

The toggle appears in the SQL Editor card header, between the Copy button and Execute button:

```
[Format] [Copy] | [DuckDB ▪] [DataFusion] | [Execute]
```

- **DuckDB (default)**: Uses the Python API with DuckDB. Supports all features including CTAS (Create Table As Select), Views, and complex SQL.
- **DataFusion**: Uses the Rust Flight HTTP endpoint with DataFusion. Optimized for large datasets and high-performance queries. Only supports SELECT queries on tables (Views and DDL/DML are not supported).

### When to Use Each Backend

**Use DuckDB for:**
- Creating tables from queries (CTAS)
- Creating and querying Views
- Complex aggregations and window functions
- Queries with many JOINs
- Full SQL feature support

**Use DataFusion for:**
- Large datasets (millions of rows)
- Simple SELECT queries on **tables only**
- Performance-critical queries
- Streaming query results

> **Note:** DataFusion does not support Views. If you query a View with DataFusion, you will get an error. Use DuckDB for any queries involving Views.

### DataFusion Limitations

The DataFusion backend has the following limitations:
- **Tables only** - Views are not supported (use DuckDB for Views)
- **Only SELECT queries** are allowed
- DDL statements (CREATE, DROP, ALTER) are blocked
- DML statements (INSERT, UPDATE, DELETE) are blocked
- Maximum query length: 100KB

## SQL Execution

Queries are executed using DuckDB or DataFusion against Iceberg tables:

### DuckDB Backend

1. All Iceberg tables are loaded and converted to Arrow format
2. Tables are registered as DuckDB views
3. **Views are automatically expanded** to CTEs (Common Table Expressions)
4. Table names are converted: `catalog.namespace.table` → `catalog_namespace_table`
5. SQL is preprocessed to handle both formats
6. Results are returned as JSON

### DataFusion Backend

1. SQL is parsed to extract table references
2. Table metadata and S3 credentials are fetched from the Iceberg REST Catalog
3. Parquet files are read directly from S3 using object_store
4. Query is executed using DataFusion
5. Results are converted to columnar JSON

> **Important:** DataFusion only supports tables. Views are not resolved - querying a View will result in an error.

### Table Name Formats

Both formats work in SQL:
```sql
-- Dotted format (auto-converted internally)
SELECT * FROM baseball.imported.batting

-- Underscore format (direct)
SELECT * FROM baseball_imported_batting
```

### Results Panel

Query results display below the editor:

- Row count and column count
- Execution time in milliseconds
- Horizontally scrollable table with sticky headers
- Export to CSV button
- **Create Table** button to save results as an Iceberg table

### Create Table from Query (CTAS)

After executing a SQL query, you can save the results as a new Iceberg table using the **Create Table** button in the results panel.

**Workflow:**
1. Execute a SQL query that returns results
2. Click the **Create Table** button (appears next to Export)
3. Choose a mode in the dialog:
   - **Create New**: Specify domain, database, and table name for a new table
   - **Replace Existing**: Select an existing table to overwrite completely
   - **Append to Existing**: Select an existing table to add rows to
4. Click **Create Table** to execute

**Create New Mode:**
- Enter domain, database (schema), and table name
- Names must be lowercase, start with a letter, contain only letters, numbers, and underscores
- Example: `analytics.silver.top_players`
- Fails if the table already exists

**Replace Mode:**
- Select an existing table from the dropdown
- The existing table is dropped and recreated with the query results
- Schema is derived from the query result

**Append Mode:**
- Select an existing table from the dropdown
- Query results are appended to the existing table
- Schema must be compatible with the existing table

**Example Use Cases:**
```sql
-- Create a summary table
SELECT player_id, year_id, SUM(hr) as total_hr
FROM baseball.bronze.batting
GROUP BY player_id, year_id
ORDER BY total_hr DESC
LIMIT 100

-- Save as: analytics.silver.player_hr_summary (Create New)
```

```sql
-- Refresh a materialized view
SELECT team_id, COUNT(*) as player_count, AVG(salary) as avg_salary
FROM baseball.silver.salaries
WHERE year_id = 2023
GROUP BY team_id

-- Save as: analytics.gold.team_salary_stats (Replace Existing)
```

## Keyboard Shortcuts

| Shortcut | Action |
|----------|--------|
| Ctrl+Enter | Execute query |
| F5 | Execute query |
| Ctrl+Shift+F | Format SQL |
| Ctrl+Space | Autocomplete |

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
  "table": "catalog.namespace.table",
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

## UI Components

| Component | Location | Purpose |
|-----------|----------|---------|
| `query-tab.tsx` | `ui/components/query/` | Main query interface container |
| `table-tree.tsx` | `ui/components/query/` | Hierarchical table browser with context menu |
| `sql-editor.tsx` | `ui/components/query/` | SQL code editor |
| `visual-builder.tsx` | `ui/components/query/visual-builder/` | Visual query builder |
| `table-card.tsx` | `ui/components/query/visual-builder/` | Draggable table card |
| `join-line.tsx` | `ui/components/query/visual-builder/` | SVG join visualization |
| `join-dialog.tsx` | `ui/components/query/visual-builder/` | Join configuration dialog |
| `join-detection.ts` | `ui/components/query/visual-builder/` | Auto-join suggestion algorithm |
| `sql-generator.ts` | `ui/components/query/visual-builder/` | Generates SQL from visual state |
| `results-panel.tsx` | `ui/components/query/` | Query results display |
| `query-history.tsx` | `ui/components/query/` | Query history panel |
| `saved-queries.tsx` | `ui/components/query/` | Saved queries panel (Gists integration) |
| `save-query-dialog.tsx` | `ui/components/query/` | Save query dialog with visibility/tags |
| `create-table-dialog.tsx` | `ui/components/query/` | CTAS dialog for saving results as tables |
| `migration-dialog.tsx` | `ui/components/query/` | localStorage to Gists migration prompt |
| `migration-utils.ts` | `ui/components/query/` | Migration detection and execution utilities |

## Notes

- NaN and Infinity values are converted to null in results
- Maximum 10,000 rows returned by default
- Use LIMIT clause for large tables
- Results can be exported to CSV
- Query history is stored in browser localStorage
- **Saved queries are stored as SQL Gists** in the database (not localStorage)
- Visual builder state is not persisted between sessions
- Legacy localStorage queries are automatically detected with a migration prompt
