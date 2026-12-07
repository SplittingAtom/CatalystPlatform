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
- **Click Fields**: In SQL mode, clicking a column name inserts it into the SELECT clause (see below)
- **Double-Click**: In SQL mode, generates a full SELECT query; in Visual mode, adds table to canvas
- **Right-Click Context Menu**: Opens SQL query templates menu (see below)
- **Hover Tooltips**: Hover over tables to see row count, column count, and schema preview

**Database Icon Colors by Quality Tier:**
- **Bronze**: Amber/orange color
- **Silver**: Slate/gray color
- **Gold**: Yellow color

### Click-to-Insert Fields

When you expand a table in the tree to reveal its columns, each column becomes clickable. If your cursor is positioned inside a SELECT clause in the SQL editor, clicking a column name inserts it at the cursor position with smart formatting:

| Scenario | Before Click | After Clicking `year_id` |
|----------|-------------|--------------------------|
| After SELECT keyword | `SELECT \|` | `SELECT year_id\|` |
| After existing field | `SELECT player_id\|` | `SELECT player_id, year_id\|` |
| After a comma | `SELECT player_id, \|` | `SELECT player_id, year_id\|` |
| SELECT * (replaces) | `SELECT *\|` | `SELECT year_id\|` |
| Multi-line | `SELECT\n  player_id,\n  \|` | `SELECT\n  player_id,\n  year_id\|` |

**Rules:**
- Only works when the cursor is between `SELECT` (or `SELECT DISTINCT`) and `FROM` in the current statement
- If the SELECT list is just `*`, clicking a field replaces the `*`
- Adds a comma separator automatically when there is an existing field before the cursor
- Correctly handles subqueries, string literals, and comments (keywords inside them are ignored)
- The editor is focused after insertion so you can continue typing
- If the cursor is not in a SELECT clause, clicking a field has no effect

**Workflow Example:**
1. Double-click a table to generate `SELECT * FROM catalog.ns.table LIMIT 1000`
2. Expand the same table in the tree to see its columns
3. Place your cursor on the `*`
4. Click `player_id` — the `*` is replaced with `player_id`
5. Click `year_id` — it becomes `player_id, year_id`
6. Click `team_id` — it becomes `player_id, year_id, team_id`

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

Direct SQL editor with full syntax highlighting and multi-statement support:

**Features:**
- Syntax highlighting with CodeMirror
- **Multi-statement support**: Write multiple queries separated by `;`
- Autocomplete for SQL keywords and table names (Ctrl+Space)
- Column picker (Ctrl+Shift+.) for inserting column names after a table reference
- Real-time SQL syntax validation with inline error markers
- Format SQL (Ctrl+Shift+F)
- Execute query (Ctrl+Enter or F5)
- Copy SQL to clipboard
- Explain plan viewer
- API hint button showing the equivalent `curl` command
- Query History and Saved Queries buttons in header

**Multi-Statement Execution:**

The editor supports writing multiple SQL statements separated by semicolons. When executing:

1. **Selected text**: If text is highlighted, only the selected text is executed (regardless of cursor position or semicolons)
2. **Cursor position**: If no text is selected, the statement under the cursor is executed. The editor identifies statement boundaries by `;` while respecting string literals, comments, and escaped quotes
3. **Single query**: If there is only one statement (no `;`), it executes normally

```sql
-- Example: three statements in one editor
SELECT * FROM baseball.bronze.batting LIMIT 10;
SELECT COUNT(*) FROM baseball.bronze.people;
SELECT AVG(salary) FROM baseball.silver.salaries
```

Place the cursor on any line and press Execute (or Ctrl+Enter / F5) to run just that statement. Or highlight a portion of text to execute only the selection.

The statement parser correctly handles:
- Single-quoted strings: `'don''t split; here'`
- Double-quoted identifiers: `"column;name"`
- Backslash escapes: `'it\'s fine'`
- Line comments: `-- semicolons; in comments`
- Block comments: `/* ignored; semicolons */`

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
| **Single Click (Table)** | Inserts table reference at cursor | No action |
| **Single Click (Field)** | Inserts field into SELECT clause at cursor | No action |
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

### Bidirectional Mode Sync (SQL ↔ Visual)

The Query Tool supports bidirectional synchronization between SQL and Visual modes:

**Visual → SQL** (switching from Visual to SQL mode):
- The generated SQL from the Visual Builder is placed into the SQL editor
- Only applied if the generated SQL is valid (not a comment/placeholder)

**SQL → Visual** (switching from SQL to Visual mode):
- The SQL in the editor is parsed and the Visual Builder canvas is populated with tables, joins, columns, filters, sorts, and aggregation
- Table schemas are fetched in parallel to populate the canvas cards
- A loading overlay ("Loading from SQL...") appears during parsing and schema loading

**Supported SQL clauses:**

| SQL Clause | Visual Builder Component |
|---|---|
| `FROM table` | Table card on canvas |
| `JOIN ... ON` | Join boxes between tables |
| `SELECT columns` | Selected column checkboxes |
| `SELECT AGG(col)` | Aggregation panel (COUNT, SUM, AVG, MIN, MAX, COUNT DISTINCT) |
| `WHERE conditions` | Filter builder |
| `GROUP BY columns` | Aggregation group-by columns |
| `ORDER BY columns` | Sort builder |
| `LIMIT n` | Stored but not displayed (Visual Builder auto-adds LIMIT 1000) |

**Limitations and edge cases:**

| Scenario | Behavior |
|---|---|
| Empty/whitespace SQL | No-op, keeps current visual state |
| Parse error | Toast error, keeps current visual state |
| Non-SELECT (INSERT, CREATE, etc.) | Toast: "Only SELECT statements can be visualized" |
| UNION / INTERSECT | Toast error |
| Subqueries in FROM | Skipped with warning |
| HAVING / window functions / CTEs | Skipped with warning |
| CROSS JOIN | Skipped (no ON clause) with warning |
| `SELECT *` | All columns remain unchecked (Visual Builder treats this as "select all") |
| `COUNT(*)` | Mapped to COUNT on first column, with warning |
| Mixed AND/OR in WHERE | Uses outermost operator, warns about mixed logic |
| Table aliases | Resolved via alias map built from FROM entries |
| Table schema fetch failure | Table excluded from canvas with toast warning |

**Column reference format:** SQL using 4-part references (`catalog.namespace.table.column`) is fully supported. The parser handles both dotted notation and aliases.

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

### Backend Comparison

| Feature | DuckDB | DataFusion |
|---------|--------|------------|
| **Engine** | DuckDB (embedded) | Apache DataFusion (Rust) |
| **Port** | 8000 (Python API) | 8817 (Rust HTTP) / 8816 (gRPC) |
| **Data access** | PyIceberg → Arrow → DuckDB | REST Catalog → S3 Parquet → DataFusion |
| **SELECT queries** | Yes | Yes |
| **Views** | Yes (auto-expanded to CTEs) | No |
| **CTAS** | Yes | No |
| **DDL/DML** | Yes | No |
| **Data policies** | No (Shield not integrated) | Yes (Shield column masking + row filters) |
| **Max query size** | No hard limit | 100KB |
| **Best for** | Complex SQL, full feature support | Large datasets, streaming, policy enforcement |

### Backend Selection

The toggle appears in the SQL Editor card header:

```
[Format] [Copy] | [DuckDB ▪] [DataFusion] | [Explain] [</>] [Execute]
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
- Queries that require data policy enforcement (Shield masking/row filters)

> **Note:** DataFusion does not support Views. If you query a View with DataFusion, you will get an error. Use DuckDB for any queries involving Views.

### DataFusion Query Path

When using the DataFusion backend, queries follow this execution path:

```
1. SQL received via HTTP (:8817) or gRPC Flight (:8816)
2. Parse SQL to extract catalog.namespace.table references
3. [If Shield enabled] Evaluate data policies (access, masking, row filters)
4. [If row filters] Inject WHERE subqueries into SQL
5. Transform dot-notation to DataFusion-compatible names
6. Fetch table metadata + S3 credentials from Iceberg REST Catalog
7. Register Parquet data sources from S3
8. Execute query via DataFusion
9. [If masking directives] Apply column masking to result batches
10. Stream results back to client
```

See [Architecture - Rust Flight Data Plane](architecture.md#rust-flight-data-plane) for implementation details.

### DataFusion Limitations

The DataFusion backend has the following limitations:
- **Tables only** - Views are not supported (use DuckDB for Views)
- **Only SELECT queries** are allowed
- DDL statements (CREATE, DROP, ALTER) are blocked
- DML statements (INSERT, UPDATE, DELETE) are blocked
- Maximum query length: 100KB

## Time Limits and Long-Running Queries (notebooks, workspaces, n8n)

### Limits by layer

| Layer | Limit | Setting | What the client sees |
|-------|-------|---------|----------------------|
| API request (`/query/sql`, `/query/...`) | **120 s** | `QUERY_TIMEOUT` (api timeout middleware); other routes default to 30 s (`REQUEST_TIMEOUT`) | HTTP 504, JSON, `error_code: "TIMEOUT"` |
| API to DuckDB worker | 130 s | `DUCKDB_QUERY_TIMEOUT` | surfaced through the API limit above |
| API to DataFusion (auto/explicit routing) | 125 s | `DATAFUSION_ROUTE_TIMEOUT` | HTTP 504, JSON, `error_code: "TIMEOUT"` |
| Flight server (HTTP `:8817` and gRPC `:8816`) | **110 s** | `FLIGHT_QUERY_TIMEOUT_SECONDS` | HTTP 504, JSON `{"error": "..."}` (no `error_code`) |
| Traefik ingress | no custom read/write timeout is configured (Traefik defaults apply); the server limits above fire first | n/a | n/a |

Plan for **about 2 minutes at most** per query on any path. The Flight limit is
deliberately below the API limit so the engine cancels the query before the
caller's connection times out. Queue waits (HTTP 429 `Retry-After`) happen
before execution starts and do not count toward these limits.

### Timeout responses

A query that hits an API-side limit returns structured JSON, never an empty body (the `detail` wording is illustrative; `error_code` is the stable field):

```json
{"detail": "Query exceeded the 120s time limit. Narrow the query, or use engine=datafusion / the Flight endpoint for large tables.",
 "error_code": "TIMEOUT"}
```

`detail` is always a string; branch on `error_code` (other codes: `SYNTAX_ERROR`,
`BINDER_ERROR`, `CATALOG_ERROR`, `POLICY_ERROR`, `POLICY_DENIED`, `FORBIDDEN_STATEMENT`,
`RATE_LIMITED`, `ENGINE_BUSY`, `RESOURCE_LIMIT`, `INTERNAL_ERROR`). Retrying the same
query on the same engine will time out again; change the query or the engine.

### Large tables: engine routing

`POST /query/sql` accepts `"engine": "duckdb" | "datafusion" | "auto"`.

- `datafusion` runs the query on the Rust data plane (parallel Parquet scans,
  tables only, SELECT only, Shield policies applied) and is the right choice for
  scans and aggregates over tens of millions of rows.
- `auto` routes to DataFusion when the referenced tables are large
  (`QUERY_ROUTE_DATAFUSION_MIN_BYTES`, default 64 MiB, or `QUERY_ROUTE_DATAFUSION_MIN_ROWS`,
  default 10M rows) and keeps small queries on DuckDB. When the
  `query_auto_routing` flag is on, omitting `engine` behaves like `auto`.
  The response reports the choice in `engine` and `routed_reason`.
- Views are DuckDB-only.

```bash
curl -s -X POST "$CATALYST_API_URL/query/sql" \
  -H "X-API-Key: $CATALYST_API_KEY" -H "Content-Type: application/json" \
  -d '{"sql": "SELECT vendor_id, COUNT(*) FROM nyc.tlc_raw.yellow_trips GROUP BY 1", "engine": "datafusion"}'
```

### Direct DataFusion HTTP path with an API key

For long or heavy queries you can bypass the API and call the Flight server's
HTTP endpoint directly (`https://catalyst-flight.atom.splittingatom.io/query`).
It accepts the same credentials as the API (`X-API-Key: pk_live_...` / `sk_live_...`,
or `Authorization: Bearer <jwt|key>`), validated through the API's
`/auth/introspect`. Shield row filters and masking are applied for the caller, and
the per-request limit is the Flight 110 s deadline. This is a synchronous call
(there is no async submit/poll endpoint); its response is the same columnar JSON
envelope as `/query/sql`. A request may pass `max_rows` to cap the result; the
response sets `truncated` when rows were dropped.

```python
import os
import requests

FLIGHT_URL = "https://catalyst-flight.atom.splittingatom.io"

resp = requests.post(
    f"{FLIGHT_URL}/query",
    headers={"X-API-Key": os.environ["CATALYST_API_KEY"]},
    json={
        "sql": "SELECT vendor_id, COUNT(*) AS n FROM nyc.tlc_raw.yellow_trips GROUP BY 1",
        "max_rows": 100_000,
    },
    timeout=130,  # slightly above the 110 s server deadline
)
if resp.status_code == 504:
    raise TimeoutError(resp.json()["error"])   # server-side deadline; narrow the query
resp.raise_for_status()
body = resp.json()   # {"schema": [...], "data": {col: [...]}, "row_count": N, ...}
```

The gRPC Arrow Flight server (`:8816`, in-cluster) accepts the key as `x-api-key`
call metadata for streaming large results; it is not exposed through the ingress.

## SQL Execution

Only one statement is executed at a time. When the editor contains multiple statements separated by `;`, the editor determines which single statement to execute based on selection or cursor position (see Multi-Statement Execution above). The selected statement is sent to the backend:


### DuckDB Backend

1. Referenced Iceberg tables are identified from the SQL
2. For each table, **column pruning** selects only the columns the query needs from Parquet files
3. **Predicate pushdown** passes WHERE filters to PyIceberg so partition-pruned files are skipped
4. Pruned data is loaded into Arrow format and registered with DuckDB
5. **Views are automatically expanded** to CTEs (Common Table Expressions)
6. DuckDB executes the full SQL and returns results as JSON

#### Query Optimizations

The DuckDB backend applies two optimizations when loading Iceberg tables to reduce I/O and memory usage. Both are automatic and require no changes to your SQL.

**Column Pruning** — When a query selects specific columns (not `SELECT *`), only those columns are read from Parquet files on S3. Parquet is a columnar format, so skipping unneeded columns avoids reading their data entirely. For a 50-column table where your query references 3 columns, this reduces I/O by ~94%.

Column pruning activates when:
- The query uses explicit column names (`SELECT player_id, year ...`)
- All column references can be confidently identified (SELECT, WHERE, GROUP BY, ORDER BY, JOIN ON)

Column pruning does **not** activate for `SELECT *` or `COUNT(*)` queries — these load all columns as before.

**Predicate Pushdown** — WHERE clause filters are passed down to PyIceberg's scan layer before any data is read. For partitioned tables, this means entire Parquet files are skipped when the partition value doesn't match the predicate. For example, `WHERE year = 2020` on a table partitioned by `year` reads only the 2020 partition files.

Predicate pushdown works best with:
- Simple comparisons against partition columns (`year = 2020`, `region >= 'US'`)
- AND/OR combinations of simple predicates
- Timestamp/date range filters on partition columns

Predicate pushdown falls back to timestamp-only filtering (or no filtering) when:
- The WHERE clause uses `LIKE`, subqueries, or function calls
- The query joins multiple tables and the WHERE references columns from different tables
- PyIceberg's expression parser cannot handle the predicate

Both optimizations degrade gracefully — if extraction is ambiguous, the query runs with no pruning, exactly as before.

#### Scan Planning API

The Iceberg REST Catalog exposes a scan planning endpoint at `POST /v1/{prefix}/namespaces/{namespace}/tables/{table}/plan` that returns the list of Parquet files a client would need to read for a given scan, without reading any data. This is the same file-pruning logic that powers predicate pushdown, exposed as a REST API for external clients.

The response includes file paths, sizes, record counts, partition values, column statistics (min/max bounds), and S3 credentials. This enables clients like the Rust Flight server to read only the necessary files instead of listing all files in a directory.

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
| Ctrl+Enter | Execute selected text or statement at cursor |
| F5 | Execute selected text or statement at cursor |
| Ctrl+Shift+F | Format SQL |
| Ctrl+Space | Autocomplete (keywords, tables, columns) |
| Ctrl+Shift+. | Column picker (when cursor is after a table name) |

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
| `sql-editor.tsx` | `ui/components/query/` | SQL code editor with multi-statement support |
| `sql-split.ts` | `ui/lib/` | SQL statement tokenizer (split by `;`, cursor-to-statement lookup) |
| `sql-linter.ts` | `ui/lib/` | Real-time SQL syntax validation per statement |
| `visual-builder.tsx` | `ui/components/query/visual-builder/` | Visual query builder |
| `table-card.tsx` | `ui/components/query/visual-builder/` | Draggable table card |
| `join-line.tsx` | `ui/components/query/visual-builder/` | SVG join visualization |
| `join-dialog.tsx` | `ui/components/query/visual-builder/` | Join configuration dialog |
| `join-detection.ts` | `ui/components/query/visual-builder/` | Auto-join suggestion algorithm |
| `sql-generator.ts` | `ui/components/query/visual-builder/` | Generates SQL from visual state |
| `sql-to-visual.ts` | `ui/components/query/visual-builder/` | Parses SQL into visual state (reverse of sql-generator) |
| `results-panel.tsx` | `ui/components/query/` | Query results display |
| `query-history.tsx` | `ui/components/query/` | Query history panel |
| `saved-queries.tsx` | `ui/components/query/` | Saved queries panel (Gists integration) |
| `save-query-dialog.tsx` | `ui/components/query/` | Save query dialog with visibility/tags |
| `create-table-dialog.tsx` | `ui/components/query/` | CTAS dialog for saving results as tables |
| `create-view-dialog.tsx` | `ui/components/query/` | Create View from query results |
| `explain-dialog.tsx` | `ui/components/query/` | Execution plan viewer |
| `migration-dialog.tsx` | `ui/components/query/` | localStorage to Gists migration prompt |
| `migration-utils.ts` | `ui/components/query/` | Migration detection and execution utilities |

## Query History

Query history is tracked in two layers: server-side (persistent) and client-side (legacy).

### Server-Side History

When authenticated, all executed queries are automatically recorded to the server-side query history stored in PostgreSQL. This provides persistent, cross-device query history with rich filtering and analytics.

**API Endpoints:**

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET /query-history` | List history with filters and pagination |
| `GET /query-history/analytics` | Analytics summary (top tables, avg duration) |
| `GET /query-history/export` | Export as CSV or JSON |
| `GET /query-history/{id}` | Get single entry |
| `DELETE /query-history/{id}` | Delete single entry |
| `DELETE /query-history?confirm=true` | Clear all history |
| `POST /query-history/bulk` | Bulk import (for localStorage migration) |

**Filter Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `search` | string | Search in SQL text |
| `status` | string | Filter by status: `success`, `error` |
| `dateFrom` / `dateTo` | ISO date | Date range |
| `minDurationMs` / `maxDurationMs` | int | Duration range |
| `tableFilter` | string | Filter by referenced table |
| `backend` | string | Filter by backend: `duckdb`, `datafusion` |
| `sortBy` | string | Sort field (default: `executed_at`) |
| `sortOrder` | string | `asc` or `desc` (default: `desc`) |
| `page` / `limit` | int | Pagination (default: page 1, limit 50, max 200) |

**Privacy:** Users can only see their own query history. There is no admin view of other users' queries.

### Browser localStorage (Legacy)

The UI also stores the 100 most recent queries in browser localStorage for offline access. When server-side history is available, a migration prompt offers to bulk-import localStorage entries to the server. After migration, server-side history is used as the primary source.

## Notes

- NaN and Infinity values are converted to null in results
- Maximum 10,000 rows returned by default
- Use LIMIT clause for large tables
- Results can be exported to CSV
- Query history is stored in browser localStorage
- **Saved queries are stored as SQL Gists** in the database (not localStorage)
- Visual builder state is not persisted between sessions
- Legacy localStorage queries are automatically detected with a migration prompt
- Multi-statement editor executes one statement at a time (selected text or statement at cursor)
- SQL syntax validation runs per-statement with inline error markers and gutter icons
- The Explain dialog and API hint button reflect the current executable statement (selection or cursor)
