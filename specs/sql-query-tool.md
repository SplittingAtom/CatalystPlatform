# SQL Query Tool Specification

## Overview

The SQL Query Tool provides an intuitive interface for building and executing SQL queries against the Catalyst data catalog. Designed for both technical and non-technical users, it offers two complementary modes: **SQL Mode** for direct query editing and **Visual Mode** for drag-and-drop query building.

## Goals

1. **Accessibility**: Enable non-coders to build complex queries without writing SQL
2. **Efficiency**: Provide power users with direct SQL access and keyboard shortcuts
3. **Intuitive UX**: Modern drag-and-drop interactions with visual feedback
4. **Seamless Switching**: Allow users to switch between modes while preserving query state
5. **Error Prevention**: Guide users toward valid queries with smart defaults and validation

---

## Layout

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  [SQL Mode] [Visual Mode]                              [Run Query] [Export] │
├─────────────────┬───────────────────────────────────────────────────────────┤
│                 │                                                           │
│   DATA TREE     │                    QUERY CANVAS                           │
│                 │                                                           │
│ ▼ sales         │   ┌─────────────┐      ┌─────────────┐                   │
│   ▼ bronze      │   │  customers  │──────│   orders    │                   │
│     customers   │   │ ☑ id        │      │ ☑ id        │                   │
│     orders      │   │ ☑ name      │      │ ☐ customer_ │                   │
│     products    │   │ ☐ email     │      │ ☑ total     │                   │
│   ▼ silver      │   │ ☐ created   │      │ ☑ date      │                   │
│     ...         │   └─────────────┘      └─────────────┘                   │
│                 │                                                           │
│                 ├───────────────────────────────────────────────────────────┤
│                 │  Generated SQL / SQL Editor                               │
│                 │  SELECT customers.id, customers.name, orders.id, ...      │
│                 ├───────────────────────────────────────────────────────────┤
│                 │  Results                                                  │
│                 │  ┌────────┬────────┬────────┬────────┐                   │
│                 │  │ id     │ name   │ total  │ date   │                   │
│                 │  ├────────┼────────┼────────┼────────┤                   │
│                 │  │ 1      │ Acme   │ 500.00 │ 2024.. │                   │
└─────────────────┴──┴────────┴────────┴────────┴────────┴───────────────────┘
```

---

## Components

### 1. Data Tree Panel (Left Sidebar)

A hierarchical tree view of the data catalog following the Domain → Database → Table → Fields structure.

#### Features

| Feature | Description |
|---------|-------------|
| **Collapsible Hierarchy** | Click chevrons to expand/collapse domains, databases, tables |
| **Search/Filter** | Quick filter input at top to find tables by name |
| **Table Info Tooltip** | Hover on table to see row count, last updated, description |
| **Field Type Icons** | Visual indicators for field types (string, number, date, boolean) |
| **Drag Handle** | Tables are draggable to the canvas |
| **Quality Tier Badge** | Bronze/Silver/Gold indicator on database level |

#### Interactions

- **Single Click (Table)**: Expands/collapses to show fields
- **Double Click (Table)**: Adds table to canvas (alternative to drag)
- **Drag (Table)**: Drag to canvas to add table
- **Click (Field)**: In Visual Mode, toggles field selection if table is on canvas

### 2. Mode Toggle

Prominent tab-style toggle between SQL Mode and Visual Mode.

```
┌──────────────┬──────────────┐
│   SQL Mode   │ Visual Mode  │  ← Active mode is highlighted
└──────────────┴──────────────┘
```

**Behavior on Mode Switch:**
- **Visual → SQL**: Generated SQL from the Visual Builder populates the SQL editor
- **SQL → Visual**: SQL is parsed via `node-sql-parser` (PostgreSQL mode) and the Visual Builder canvas is populated with tables, joins, selected columns, filters, sorts, and aggregation. Table schemas are fetched in parallel. A loading overlay is shown during parsing.
- If SQL is too complex to visualize (subqueries, HAVING, CTEs, UNION), a toast warning is shown and the unsupported clauses are skipped
- Non-SELECT statements show a toast: "Only SELECT statements can be visualized"
- Parse errors show a toast and leave the visual state unchanged

**SQL-to-Visual Parser Details (`sql-to-visual.ts`):**

The parser uses `node-sql-parser` with `{ database: "PostgreSQL" }` to produce an AST, then maps each clause:

| SQL Clause | AST Location | Visual State |
|---|---|---|
| `FROM table` | `ast.from[0]` (no `join` field) | `tables[0]` |
| `JOIN ... ON` | `ast.from[1..n]` with `join` field | `joins[]` |
| `SELECT cols` | `ast.columns` array | `selectedColumns[]` |
| `SELECT AGG()` | `ast.columns` with `aggr_func` type | `aggregation.aggregates[]` |
| `WHERE` | `ast.where` recursive binary tree | `filters` (flattened) |
| `GROUP BY` | `ast.groupby` | `aggregation.groupByColumns[]` |
| `ORDER BY` | `ast.orderby` | `sorts[]` |
| `LIMIT` | `ast.limit` | Stored but not rendered |

**AST Column Reference Handling:**

`node-sql-parser` v5 in PostgreSQL mode produces nested `binary_expr` trees with `"."` operators for multi-part column references (e.g., `catalog.namespace.table.column`). The parser uses a recursive `flattenDotExpr()` helper to walk these trees and extract parts as `[catalog, namespace, table, column]`.

**WHERE Operator Mapping:**

| AST Operator | Filter Operator | Notes |
|---|---|---|
| `=` | `eq` | |
| `!=`, `<>` | `ne` | |
| `>`, `>=`, `<`, `<=` | `gt`, `gte`, `lt`, `lte` | |
| `LIKE '%x%'` | `contains` | Strips `%` wildcards |
| `LIKE 'x%'` | `starts_with` | |
| `LIKE '%x'` | `ends_with` | |
| `NOT LIKE` | `not_contains` | |
| `IS NULL` | `is_null` | |
| `IS NOT NULL` | `is_not_null` | |
| `IN (...)` | `in` | Values joined with `,` |
| `NOT IN (...)` | `not_in` | |
| `BETWEEN x AND y` | `between` | `value` + `value2` |

---

## SQL Mode

### Description

Direct SQL editing with drag-and-drop table insertion and intelligent autocomplete.

### Canvas Area (SQL Editor)

A full-featured SQL editor with:

| Feature | Description |
|---------|-------------|
| **Syntax Highlighting** | SQL keywords, strings, numbers, comments |
| **Line Numbers** | Numbered lines with current line highlight |
| **Auto-Indent** | Smart indentation for SQL blocks |
| **Autocomplete** | Table names, field names, SQL keywords (triggered by typing or Ctrl+Space) |
| **Error Highlighting** | Red underline for syntax errors with hover tooltip |
| **Format Query** | Button/shortcut to auto-format SQL |

### Drag-and-Drop Behavior

When a table is dragged from the Data Tree and dropped onto the SQL editor:

1. **Empty Editor**: Insert starter query
   ```sql
   SELECT *
   FROM domain.database.table_name
   LIMIT 1000
   ```

2. **Existing Query - Drop at Cursor**: Insert table reference at cursor position
   ```sql
   -- If dropped in FROM clause area, insert table name
   -- If dropped elsewhere, insert fully qualified name
   ```

3. **Existing Query - Drop on FROM Clause**: Append with comma or JOIN
   ```sql
   -- Before: SELECT * FROM customers
   -- After:  SELECT * FROM customers, orders
   -- Or suggest JOIN dialog
   ```

### Keyboard Shortcuts

| Shortcut | Action |
|----------|--------|
| `Ctrl+Enter` / `Cmd+Enter` | Execute query |
| `Ctrl+Shift+Enter` | Execute selected text only |
| `Ctrl+Space` | Trigger autocomplete |
| `Ctrl+Shift+F` | Format SQL |
| `Ctrl+/` | Comment/uncomment line |
| `F5` | Execute query |

### Smart Assistance

- **Table Alias Suggestions**: When adding multiple tables, suggest aliases (e.g., `c` for `customers`)
- **Join Suggestions**: When multiple tables present, suggest likely join conditions based on column names
- **Query Validation**: Real-time validation showing errors before execution

---

## Visual Mode

### Description

A visual canvas for building queries through drag-and-drop without writing SQL. Tables appear as cards with selectable fields, and joins are created by connecting fields between tables.

### Table Cards

When a table is dropped on the canvas, it appears as a card:

```
┌─────────────────────────────┐
│ 📋 customers          [×]   │  ← Header with table name, remove button
├─────────────────────────────┤
│ [☑ Select All]              │  ← Toggle all fields
├─────────────────────────────┤
│ ● ☑ id         (integer)    │  ← Join handle, checkbox, name, type
│ ○ ☑ name       (string)     │
│ ○ ☐ email      (string)     │
│ ○ ☐ created_at (timestamp)  │
│ ○ ☐ status     (string)     │
├─────────────────────────────┤
│ 1,234,567 rows              │  ← Row count footer
└─────────────────────────────┘
```

#### Card Features

| Element | Description |
|---------|-------------|
| **Header** | Table name (domain.database.table abbreviated if needed) |
| **Remove Button (×)** | Remove table from canvas |
| **Select All Toggle** | Check/uncheck all fields at once |
| **Field Rows** | Each field with checkbox, join handle, name, and type |
| **Join Handle (●/○)** | Filled circle if field is part of a join, empty otherwise |
| **Field Checkbox** | Include field in SELECT clause |
| **Type Badge** | Data type indicator (int, str, date, bool, etc.) |
| **Row Count** | Total rows in table (helps users understand data volume) |

#### Card Interactions

| Action | Behavior |
|--------|----------|
| **Drag Card Header** | Move card around canvas |
| **Click Checkbox** | Toggle field in SELECT |
| **Click Select All** | Toggle all fields |
| **Drag Join Handle** | Start creating a join connection |
| **Drop on Join Handle** | Complete join connection |
| **Click Remove (×)** | Remove table (with confirmation if joins exist) |
| **Double-click Header** | Collapse/expand card to show only header |

### Join Creation

Joins are created by connecting fields between tables through drag-and-drop.

#### Creating a Join

1. **Start Drag**: Click and hold on a field's join handle (○)
2. **Visual Feedback**:
   - Dragged field highlights
   - Compatible target fields glow/highlight
   - A connection line follows the cursor
3. **Drop on Target**: Release on a compatible field in another table
4. **Join Dialog Opens**: Configure join type and conditions

#### Join Dialog

```
┌────────────────────────────────────────────────┐
│              Configure Join                     │
├────────────────────────────────────────────────┤
│                                                │
│  customers.id  ══════  orders.customer_id      │
│                                                │
│  Join Type:                                    │
│  ┌─────────────────────────────────────────┐  │
│  │ ○ INNER JOIN  - Only matching rows      │  │
│  │ ● LEFT JOIN   - All from customers      │  │
│  │ ○ RIGHT JOIN  - All from orders         │  │
│  │ ○ FULL JOIN   - All from both tables    │  │
│  └─────────────────────────────────────────┘  │
│                                                │
│  Additional Conditions (optional):             │
│  ┌─────────────────────────────────────────┐  │
│  │ AND orders.status = 'active'            │  │
│  └─────────────────────────────────────────┘  │
│                                                │
│            [Cancel]  [Apply Join]              │
└────────────────────────────────────────────────┘
```

#### Join Visualization

Active joins are shown as lines connecting tables:

```
┌──────────┐                    ┌──────────┐
│customers │                    │  orders  │
│          │                    │          │
│ ● id ────┼────────────────────┼─● cust_id│
│ ○ name   │   INNER JOIN       │ ○ total  │
└──────────┘                    └──────────┘
```

| Join Type | Line Style |
|-----------|------------|
| INNER | Solid blue line |
| LEFT | Solid green line with arrow pointing right |
| RIGHT | Solid amber line with arrow pointing left |
| FULL | Dashed purple line |

#### Join Interactions

| Action | Behavior |
|--------|----------|
| **Click Join Line** | Select join, show edit/delete options |
| **Double-click Line** | Open Join Dialog to edit |
| **Right-click Line** | Context menu: Edit, Delete, Change Type |
| **Delete Key** | Remove selected join |

### Smart Join Detection

When a table is dropped near another table, the system automatically suggests likely joins:

1. **Column Name Matching**:
   - `id` in Table A → `table_a_id` or `a_id` in Table B
   - `customer_id` in both tables
   - Common FK patterns: `*_id`, `*_key`, `*_pk`

2. **Type Compatibility**: Only suggest joins between compatible types

3. **Suggestion UI**:
   ```
   ┌────────────────────────────────────────┐
   │ 💡 Suggested Join                      │
   │                                        │
   │ customers.id → orders.customer_id      │
   │                                        │
   │      [Ignore]  [Create INNER JOIN]     │
   └────────────────────────────────────────┘
   ```

### Field Selection Panel

Below the canvas, a summary panel shows selected fields:

```
┌──────────────────────────────────────────────────────────────────┐
│ Selected Fields (6)                              [Clear All]     │
├──────────────────────────────────────────────────────────────────┤
│ customers.id │ customers.name │ orders.id │ orders.total │ ...  │
│     [×]      │      [×]       │    [×]    │     [×]      │      │
└──────────────────────────────────────────────────────────────────┘
```

- Click [×] to remove field from selection
- Drag to reorder fields in SELECT clause
- If no fields selected, query will use `SELECT *`

### Generated SQL Preview

A collapsible panel showing the SQL being generated:

```
┌──────────────────────────────────────────────────────────────────┐
│ Generated SQL                                    [Copy] [Edit]   │
├──────────────────────────────────────────────────────────────────┤
│ SELECT                                                           │
│   customers.id,                                                  │
│   customers.name,                                                │
│   orders.id AS order_id,                                         │
│   orders.total,                                                  │
│   orders.order_date                                              │
│ FROM sales.bronze.customers AS customers                         │
│ INNER JOIN sales.bronze.orders AS orders                         │
│   ON customers.id = orders.customer_id                           │
│ LIMIT 1000                                                       │
└──────────────────────────────────────────────────────────────────┘
```

- **Copy Button**: Copy SQL to clipboard
- **Edit Button**: Switch to SQL Mode with this query

### Canvas Controls

Toolbar above the canvas:

```
┌────────────────────────────────────────────────────────────────────────┐
│ [Zoom -] 100% [Zoom +]  │  [Fit All]  [Reset]  │  [Auto-Layout]  │  ⚙  │
└────────────────────────────────────────────────────────────────────────┘
```

| Control | Description |
|---------|-------------|
| **Zoom** | Zoom in/out of canvas (50% - 200%) |
| **Fit All** | Zoom to fit all tables in view |
| **Reset** | Clear canvas (with confirmation) |
| **Auto-Layout** | Automatically arrange tables |
| **Settings (⚙)** | Canvas preferences (grid snap, etc.) |

---

## Query Execution & Results

### Query Execution

| Element | Description |
|---------|-------------|
| **Run Button** | Primary action button, always visible |
| **Run Selection** | In SQL Mode, run only highlighted text |
| **Cancel** | Stop long-running queries |
| **Progress Indicator** | Spinner with elapsed time during execution |
| **Row Limit** | Default LIMIT 1000, configurable |

### Results Panel

```
┌──────────────────────────────────────────────────────────────────────────┐
│ Results: 1,000 of 45,678 rows (0.234s)        [Export ▼] [Copy] [Clear] │
├──────────┬──────────┬──────────┬──────────┬──────────┬──────────────────┤
│ id ▼     │ name     │ email    │ total ▲  │ date     │ status           │
├──────────┼──────────┼──────────┼──────────┼──────────┼──────────────────┤
│ 1        │ Acme Co  │ a@a.com  │ 1,500.00 │ 2024-01  │ active           │
│ 2        │ Beta LLC │ b@b.com  │ 2,300.00 │ 2024-01  │ active           │
│ ...      │ ...      │ ...      │ ...      │ ...      │ ...              │
├──────────┴──────────┴──────────┴──────────┴──────────┴──────────────────┤
│ ◀ Previous │ Page 1 of 46 │ Next ▶ │ Show: [25 ▼] rows                  │
└──────────────────────────────────────────────────────────────────────────┘
```

#### Results Features

| Feature | Description |
|---------|-------------|
| **Sticky Headers** | Column headers stay visible when scrolling |
| **Column Sort** | Click header to sort (▲ asc, ▼ desc) |
| **Column Resize** | Drag column borders to resize |
| **Column Reorder** | Drag headers to reorder |
| **Pagination** | Navigate through large result sets |
| **Cell Actions** | Right-click for copy, filter by value |
| **NULL Display** | Show NULL values distinctly (italic gray) |
| **Type Formatting** | Dates, numbers formatted for readability |

#### Export Options

Dropdown with export formats:
- **CSV** - Comma-separated values
- **JSON** - JSON array format
- **Excel** - XLSX format
- **Copy All** - Copy entire result to clipboard

---

## WHERE Clause Builder (Visual Mode)

For filtering data without writing SQL:

```
┌──────────────────────────────────────────────────────────────────────────┐
│ Filters                                                      [+ Add]    │
├──────────────────────────────────────────────────────────────────────────┤
│ ┌────────────────┬────────────┬─────────────────────┬────┐              │
│ │ customers.name │ contains ▼ │ [Acme            ]  │ [×]│              │
│ └────────────────┴────────────┴─────────────────────┴────┘              │
│         AND                                                              │
│ ┌────────────────┬────────────┬─────────────────────┬────┐              │
│ │ orders.total   │ greater >  │ [1000             ] │ [×]│              │
│ └────────────────┴────────────┴─────────────────────┴────┘              │
│                                                                          │
│ [+ Add Filter]   [+ Add Group]   Logic: (AND ▼)                         │
└──────────────────────────────────────────────────────────────────────────┘
```

### Filter Operators by Type

| Type | Operators |
|------|-----------|
| **String** | equals, not equals, contains, starts with, ends with, is empty, is not empty |
| **Number** | =, ≠, >, ≥, <, ≤, between, is null |
| **Date** | =, before, after, between, last N days, this week/month/year |
| **Boolean** | is true, is false, is null |

### Filter Groups

Support for complex conditions with AND/OR groups:
```
(customers.status = 'active' AND orders.total > 1000)
OR
(customers.tier = 'premium')
```

---

## ORDER BY Builder (Visual Mode)

```
┌──────────────────────────────────────────────────────────────────────────┐
│ Sort Order                                                   [+ Add]    │
├──────────────────────────────────────────────────────────────────────────┤
│ ⠿ 1. orders.order_date    [Descending ▼]                          [×]  │
│ ⠿ 2. customers.name       [Ascending ▼]                           [×]  │
└──────────────────────────────────────────────────────────────────────────┘
```

- Drag handle (⠿) to reorder sort priority
- Select ascending/descending
- Remove with × button

---

## Aggregations (Visual Mode)

For GROUP BY queries:

```
┌──────────────────────────────────────────────────────────────────────────┐
│ Aggregations                                            [Enable ☑]      │
├──────────────────────────────────────────────────────────────────────────┤
│ Group By:                                                                │
│ ┌───────────────────┐ ┌───────────────────┐                             │
│ │ customers.region  │ │ orders.status     │  [+ Add]                    │
│ └───────────────────┘ └───────────────────┘                             │
│                                                                          │
│ Measures:                                                                │
│ ┌───────────────────┬───────────┬────────────────┬───┐                  │
│ │ orders.total      │ SUM ▼     │ total_revenue  │ × │                  │
│ └───────────────────┴───────────┴────────────────┴───┘                  │
│ ┌───────────────────┬───────────┬────────────────┬───┐                  │
│ │ orders.id         │ COUNT ▼   │ order_count    │ × │                  │
│ └───────────────────┴───────────┴────────────────┴───┘                  │
│ [+ Add Measure]                                                          │
└──────────────────────────────────────────────────────────────────────────┘
```

### Aggregation Functions

| Function | Description |
|----------|-------------|
| COUNT | Count rows |
| COUNT DISTINCT | Count unique values |
| SUM | Sum of values |
| AVG | Average value |
| MIN | Minimum value |
| MAX | Maximum value |
| FIRST | First value |
| LAST | Last value |

---

## Query History

Sidebar or modal showing recent queries:

```
┌──────────────────────────────────────────────────────────────────────────┐
│ Query History                                    [Search] [Clear All]    │
├──────────────────────────────────────────────────────────────────────────┤
│ ⏱ 2 min ago                                                             │
│ SELECT customers.*, orders.total FROM ...                                │
│ 1,234 rows • 0.45s                                    [Load] [Delete]   │
├──────────────────────────────────────────────────────────────────────────┤
│ ⏱ 15 min ago                                                            │
│ SELECT * FROM sales.bronze.products WHERE ...                            │
│ 567 rows • 0.12s                                      [Load] [Delete]   │
├──────────────────────────────────────────────────────────────────────────┤
│ ...                                                                      │
└──────────────────────────────────────────────────────────────────────────┘
```

### History Features

- **Auto-save**: All executed queries saved automatically
- **Search**: Filter history by SQL content
- **Load**: Restore query to editor/canvas
- **Delete**: Remove from history
- **Favorite**: Star queries for quick access
- **Persistence**: History stored in localStorage, persists across sessions

---

## Saved Queries

For named, reusable queries:

```
┌──────────────────────────────────────────────────────────────────────────┐
│ Saved Queries                                    [+ Save Current]        │
├──────────────────────────────────────────────────────────────────────────┤
│ 📁 My Queries                                                            │
│    📄 Monthly Sales Report                            [Load] [Edit] [×] │
│    📄 Active Customers                                [Load] [Edit] [×] │
│ 📁 Team Queries                                                          │
│    📄 Product Inventory Check                         [Load] [Edit] [×] │
└──────────────────────────────────────────────────────────────────────────┘
```

### Save Dialog

```
┌────────────────────────────────────────────────┐
│              Save Query                         │
├────────────────────────────────────────────────┤
│ Name:                                          │
│ ┌──────────────────────────────────────────┐  │
│ │ Monthly Sales Report                      │  │
│ └──────────────────────────────────────────┘  │
│                                                │
│ Description (optional):                        │
│ ┌──────────────────────────────────────────┐  │
│ │ Shows total sales by region for current  │  │
│ │ month. Used in monthly review meetings.  │  │
│ └──────────────────────────────────────────┘  │
│                                                │
│ Folder:                                        │
│ ┌──────────────────────────────────────────┐  │
│ │ My Queries                          ▼    │  │
│ └──────────────────────────────────────────┘  │
│                                                │
│            [Cancel]  [Save]                    │
└────────────────────────────────────────────────┘
```

---

## Error Handling

### Query Errors

```
┌──────────────────────────────────────────────────────────────────────────┐
│ ⚠ Query Error                                                            │
├──────────────────────────────────────────────────────────────────────────┤
│ Column "customer_name" not found in table "orders"                       │
│                                                                          │
│ Line 3: SELECT orders.customer_name                                      │
│                       ^^^^^^^^^^^^^^                                      │
│                                                                          │
│ Did you mean: customers.name or orders.customer_id?                      │
│                                                                          │
│ [Copy Error] [View Full Error]                                           │
└──────────────────────────────────────────────────────────────────────────┘
```

### Validation Errors (Before Execution)

| Error Type | Message Example |
|------------|-----------------|
| No tables | "Add at least one table to run a query" |
| Unjoined tables | "Tables 'products' and 'customers' are not joined. Results may be incorrect." |
| Invalid join | "Cannot join 'id' (integer) with 'name' (string)" |
| Syntax error | "Unexpected token at line 5, column 12" |

---

## Accessibility

### Keyboard Navigation

| Key | Action |
|-----|--------|
| `Tab` | Navigate between panels |
| `Arrow Keys` | Navigate tree/results |
| `Enter` | Select/expand item |
| `Space` | Toggle checkbox |
| `Delete` | Remove selected item |
| `Escape` | Close dialogs/cancel |
| `Ctrl+Enter` | Execute query |

### Screen Reader Support

- All interactive elements have ARIA labels
- Live regions announce query execution status
- Focus management in dialogs

### Visual Accessibility

- High contrast mode support
- Colorblind-friendly join line colors
- Focus indicators on all interactive elements
- Minimum touch target sizes (44px)

---

## Performance Considerations

### Large Catalogs

- Virtualized tree for 1000+ tables
- Lazy loading of table fields
- Debounced search filtering

### Large Results

- Virtual scrolling for result tables
- Pagination with server-side support
- Progressive loading indicator

### Canvas Performance

- Maximum 20 tables on canvas (warning at 15)
- Efficient SVG rendering for join lines
- Debounced SQL generation

---

## Future Enhancements (Out of Scope for v1)

1. **Query Parameters**: Define reusable queries with placeholders
2. **Scheduled Queries**: Run queries on a schedule
3. **Query Sharing**: Share queries with team members via URL
4. **AI Assistance**: Natural language to SQL conversion
5. **Query Optimization**: Suggestions for improving query performance
6. **Subqueries**: Visual support for nested queries
7. **CTEs**: Common Table Expression builder
8. **Query Diff**: Compare results of two queries

---

## Technical Implementation Notes

### State Management

Query state should be serializable for:
- Undo/redo support
- URL sharing
- Local storage persistence

```typescript
interface QueryState {
  mode: 'sql' | 'visual';
  sql: string;
  visualState: {
    tables: CanvasTable[];
    joins: JoinConfig[];
    selectedColumns: SelectedColumn[];
    filters: FilterConfig[];
    sorts: SortConfig[];
    aggregations: AggregationConfig | null;
  };
  results: QueryResults | null;
}
```

### Component Hierarchy

```
QueryTool
├── ModeToggle
├── DataTreePanel
│   ├── SearchInput
│   └── TreeView (virtualized)
├── QueryCanvas
│   ├── SQLEditor (SQL Mode)
│   │   └── Monaco Editor
│   └── VisualCanvas (Visual Mode)
│       ├── CanvasToolbar
│       ├── TableCardList
│       │   └── TableCard (draggable)
│       ├── JoinLines (SVG)
│       ├── FilterBuilder
│       ├── SortBuilder
│       └── AggregationBuilder
├── SQLPreview (Visual Mode)
├── ExecutionControls
└── ResultsPanel
    ├── ResultsTable (virtualized)
    ├── Pagination
    └── ExportMenu
```

### Dependencies

- `@dnd-kit/core` - Drag and drop
- `monaco-editor` or `codemirror` - SQL editor
- `@tanstack/react-table` - Results table
- `@tanstack/react-virtual` - Virtualization

---

## Acceptance Criteria

### SQL Mode

- [ ] User can drag table from tree to editor
- [ ] Dropping table generates starter SELECT query
- [ ] Syntax highlighting works correctly
- [ ] Autocomplete suggests tables and fields
- [ ] Query executes with Ctrl+Enter
- [ ] Errors display with line numbers

### Visual Mode

- [ ] User can drag tables onto canvas
- [ ] Table cards show all fields with checkboxes
- [ ] User can select/deselect fields
- [ ] User can drag field to another table to create join
- [ ] Join dialog allows configuring join type
- [ ] Join lines display with correct styling
- [ ] Generated SQL updates in real-time
- [ ] SQL can be copied to clipboard
- [ ] "Edit SQL" switches to SQL mode with query

### Query Execution

- [ ] Results display in paginated table
- [ ] Columns can be sorted and resized
- [ ] Results can be exported to CSV/JSON
- [ ] Query history is saved automatically
- [ ] Queries can be saved with names

### Cross-Mode

- [x] Switching from Visual to SQL populates the SQL editor with generated SQL
- [x] Switching from SQL to Visual parses SQL and populates canvas with tables, joins, columns, filters, sorts, aggregation
- [x] Warning shown when SQL too complex for visual mode (subqueries, HAVING, CTEs, UNION)
- [x] Non-SELECT statements show "Only SELECT statements can be visualized" toast
- [x] Parse errors show toast and leave visual state unchanged
- [x] Table schemas fetched in parallel with loading overlay
- [x] Table aliases resolved correctly
- [x] 4-part column references (`catalog.namespace.table.column`) handled via recursive AST flattening
- [ ] Mode state persists on page refresh

---

## Appendix: Mockup Reference

See accompanying Figma/design files for visual mockups:
- `query-tool-sql-mode.fig`
- `query-tool-visual-mode.fig`
- `query-tool-mobile.fig`
