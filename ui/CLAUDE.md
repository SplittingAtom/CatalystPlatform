# UI Frontend

Next.js 15 + React 19 frontend for the Catalyst Data Platform.

## Structure

```
ui/src/
├── app/                     # Next.js app router
│   ├── layout.tsx           # Root layout with providers
│   ├── page.tsx             # Main dashboard with tabs
│   ├── globals.css          # Global styles
│   ├── login/page.tsx       # Authentication page
│   ├── configurations/page.tsx  # System settings
│   ├── user-management/page.tsx # Users & roles
│   ├── gists/page.tsx       # Code snippets
│   └── settings/page.tsx    # Personal preferences
├── components/
│   ├── app-menu.tsx         # Navigation dropdown
│   ├── auth/                # Authentication
│   │   ├── auth-provider.tsx    # AuthContext + useAuth hook
│   │   └── permission-gate.tsx  # Conditional rendering by permission
│   ├── catalog/             # Catalog browser
│   ├── ingestion/           # Data ingestion
│   │   ├── ingestion-tab.tsx    # Main ingestion with Single/Bulk tabs
│   │   ├── bulk-upload.tsx      # Multi-file upload with merge support
│   │   └── table-selector.tsx   # Catalog tree for selecting tables and views
│   ├── wrangling/           # Data transformation
│   ├── query/               # Query builder
│   │   ├── query-tab.tsx    # Main query interface with multi-tab orchestration
│   │   ├── query-tabs-bar.tsx   # Draggable tab strip (DnD reorder, rename, context menu)
│   │   ├── query-tab-types.ts   # Tab state types, MAX_TABS, title derivation
│   │   ├── use-query-tabs.ts    # Tab state hook with localStorage persistence
│   │   ├── table-tree.tsx   # Hierarchical table browser with click-to-insert fields
│   │   ├── sql-editor.tsx   # CodeMirror SQL editor with backend toggle (Python/Rust), exposes SqlEditorHandle ref
│   │   ├── tokyo-night-theme.ts # Custom CodeMirror theme
│   │   ├── results-panel.tsx    # Query results display
│   │   ├── create-table-dialog.tsx  # Create Table from query (CTAS)
│   │   ├── create-view-dialog.tsx   # Create View from query
│   │   ├── saved-queries.tsx    # Saved queries (Gists integration)
│   │   ├── save-query-dialog.tsx # Save dialog with visibility/tags
│   │   ├── migration-dialog.tsx  # localStorage migration prompt
│   │   ├── migration-utils.ts    # Migration utilities
│   │   └── visual-builder/  # Visual query builder module
│   ├── bi/                  # Insights dashboards
│   │   ├── bi-tab.tsx       # Main Insights tab
│   │   ├── dashboard-*.tsx  # Dashboard components
│   │   ├── editor/          # Drag-and-drop dashboard editor
│   │   │   ├── dashboard-editor-view.tsx   # Main editor with DnD context
│   │   │   ├── dashboard-editor-context.tsx # State management
│   │   │   ├── sidebar/     # Left sidebar palettes
│   │   │   │   ├── bi-sidebar.tsx    # Sidebar container
│   │   │   │   ├── viz-palette.tsx   # Draggable chart types
│   │   │   │   └── sql-palette.tsx   # Draggable SQL gists
│   │   │   ├── canvas/      # Canvas drop zone
│   │   │   │   ├── bi-canvas.tsx     # Grid layout
│   │   │   │   └── editor-chart-widget.tsx # Chart with drop handling
│   │   │   └── properties/  # Right properties panel
│   │   │       └── chart-properties.tsx # Axes mapping, appearance
│   │   ├── charts/          # Chart rendering (ECharts)
│   │   │   ├── chart-renderer.tsx    # ECharts wrapper
│   │   │   └── option-builders/      # Chart option generators
│   │   │       ├── bar-option.ts     # Bar chart options
│   │   │       └── line-option.ts    # Line chart options
│   │   └── filters/         # Global filters
│   │       ├── filter-panel.tsx      # Main filter bar
│   │       ├── select-filter.tsx     # Single select dropdown
│   │       ├── multi-select-filter.tsx # Multi-select with checkboxes
│   │       ├── range-filter.tsx      # Number range inputs
│   │       ├── date-filter.tsx       # Date range picker
│   │       ├── filter-config-dialog.tsx # Admin config dialog
│   │       └── index.ts              # Public exports
│   ├── functions/           # Python functions
│   │   ├── functions-tab.tsx     # Main tab with list + editor/playground
│   │   ├── function-playground.tsx # Playground mode for testing code
│   │   ├── function-editor.tsx   # Code editor for saved functions
│   │   ├── function-list.tsx     # Function list sidebar
│   │   ├── function-tester.tsx   # Parameter form for testing
│   │   └── function-result-dialog.tsx # Execution results dialog
│   ├── gists/               # Code snippets
│   ├── logs/                # Log viewer
│   ├── shared/              # Shared reusable components
│   │   ├── catalog-picker-popover.tsx  # Table/view browser popover
│   │   ├── partition-config-panel.tsx  # Partition configuration UI
│   │   └── api-hint/        # API Hint button (curl preview)
│   │       ├── api-hint-button.tsx  # Popover with curl command
│   │       ├── generate-curl.ts     # Pure curl string generator
│   │       └── index.ts            # Barrel export
│   ├── terminal/            # Browser-based terminal
│   │   ├── terminal-provider.tsx  # Context for terminal state (open/close/minimize)
│   │   ├── terminal-panel.tsx     # Resizable slide-up panel with xterm.js
│   │   ├── terminal-button.tsx    # Header button with connection status dot
│   │   ├── terminal-themes.ts     # Light/Dark/Tokyo Night terminal palettes
│   │   ├── use-terminal.ts        # WebSocket connection + xterm.js lifecycle
│   │   └── index.ts               # Barrel exports
│   ├── theme-provider.tsx   # Theme management
│   └── ui/                  # shadcn/ui components
├── lib/
│   ├── api.ts               # Typed API client with auth
│   ├── utils.ts             # Utility functions
│   ├── bi-api.ts            # Insights API client
│   ├── bi-session.ts        # Anonymous session management
│   ├── functions-api.ts     # Functions API client
│   ├── gists-api.ts         # Gists API client
│   ├── views-api.ts         # Views API client
│   ├── supabase/client.ts   # Supabase client singleton
│   └── echarts/             # ECharts configuration
│       ├── index.ts         # Tree-shaken setup
│       └── themes.ts        # Light/Dark/Tokyo Night
└── types/
    ├── index.ts             # TypeScript types
    ├── auth.ts              # Auth and permission types
    ├── bi.ts                # Insights module types
    ├── functions.ts         # Functions module types
    ├── gists.ts             # Gists types + FOLDER_TAG_PREFIX constant
    ├── views.ts             # Views module types
    └── api-hint.ts          # ApiHintRequest interface, ApiServer type
```

## Header Bar

```
┌──────────────────────────────────────────────────────────────────────────────────────────────┐
│ [Menu] │ Ingestion │ Wrangling │ Query │ Insights │ │ Catalog │ Logs │ 💾 │ ● │ >_ │ ☀ │
│        └────────────────────────────────────────────┘ └────────────┘ └──┘└──┘└──┘ └──┘
│                       Workload Bar                       System Bar   Storage API Term Theme
└──────────────────────────────────────────────────────────────────────────────────────────────┘
```

- **Catalyst Logo**: Click to return to Home page
- **Workload Bar**: Ingestion, Wrangling, Query, Insights
- **System Bar**: Catalog, Logs, Scheduler
- **Storage**: Total storage across all buckets (clickable to view breakdown)
- **API Status**: API connection (green=online, red=offline, yellow=checking)
- **Terminal**: Toggle terminal panel (Ctrl+` shortcut). Status dot: green=connected, yellow=connecting
- **User Menu**: My Gists, Settings, Configurations (admin), User Management (admin), Sign out
- **Theme**: Cycles Light (☀) → Dark (☽) → Tokyo Night (✦)

### Storage Breakdown Dialog

Click the storage indicator to view a detailed breakdown by bucket. The dialog shows:
- Total storage size and object count across all buckets
- Individual bucket details (name, S3 bucket, tiers, size, object count)
- Storage mode (single-bucket vs multi-bucket)
- Sorted by size (largest first)
- **Browse button** on each bucket row to open the S3 File Browser

Component: `components/storage/storage-breakdown-dialog.tsx`

### S3 File Browser (`components/storage/s3-file-browser/`)

Browse S3 bucket contents directly from the UI. Accessible via the "Browse" button in the Storage Breakdown Dialog.

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  Browse: Production Data Lake                                         [X]  │
│  Explore files and folders in catalyst-prod-data                           │
├─────────────────────────────────────────────────────────────────────────────┤
│  ┌───────────────────────────────────────────────────────────────────────┐  │
│  │ Total Size: 1.23 GB  |  Objects: 1,234  |  Tiers: bronze, silver     │  │
│  └───────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
│  [<] [^] [Home] [Refresh]  │  catalyst-prod-data > bronze > customers >    │
├─────────────────────────────────────────────────────────────────────────────┤
│  Name                              │  Size      │  Modified      │  Type   │
│ ─────────────────────────────────────────────────────────────────────────── │
│  [Folder] 2024/                    │     —      │      —         │ Folder  │
│  [Folder] 2023/                    │     —      │      —         │ Folder  │
│  [Parquet] data-001.parquet        │  45.2 MB   │ Jan 15, 2026   │ Parquet │
│  [Parquet] data-002.parquet        │  42.8 MB   │ Jan 14, 2026   │ Parquet │
├─────────────────────────────────────────────────────────────────────────────┤
│  4 folders, 12 files (more available)                    [Load More]       │
└─────────────────────────────────────────────────────────────────────────────┘
```

**Features:**
- Hierarchical folder navigation
- Breadcrumb path with clickable segments
- Navigation buttons: Back, Up, Home, Refresh
- File type icons based on extension
- File size and modification date
- Loading skeletons during navigation
- Pagination with "Load More"
- Contextual error messages (access denied, not found, credentials, timeout)

**Key Components:**

| File | Purpose |
|------|---------|
| `s3-browser-dialog.tsx` | Main dialog with error handling and layout |
| `breadcrumb-nav.tsx` | Path navigation with Back/Up/Home/Refresh buttons |
| `bucket-metrics-card.tsx` | Displays total size, object count, tiers |
| `file-list-table.tsx` | File/folder table with loading skeletons |
| `file-icon.tsx` | File type icons (folder, parquet, csv, json, etc.) |
| `use-s3-browser.ts` | State management hook with navigation history |
| `index.tsx` | Public exports |

**State Management (`use-s3-browser.ts`):**

```typescript
interface UseS3BrowserState {
  data: BrowseBucketResponse | null;
  isLoading: boolean;
  error: string | null;
  currentPrefix: string;
  history: string[]; // Stack for back navigation
}

// Navigation methods
navigateTo(prefix)   // Navigate to specific folder
navigateUp()         // Go up one level
navigateHome()       // Return to root
navigateBack()       // Go to previous location
refresh()            // Reload current view
loadMore()           // Load next page
```

**Error Handling:**

The dialog displays contextual error alerts based on error type:
- Access Denied (403) - Permission issues
- Not Found (404) - Bucket doesn't exist
- Invalid Credentials - Authentication failure
- Connection Error - Network/endpoint issues

## Terminal (`components/terminal/`)

Browser-based terminal connecting to a Docker container with Claude CLI. Opens as a resizable slide-up panel at the bottom of the viewport (similar to VS Code's integrated terminal).

### Architecture

```
UI (xterm.js) → WebSocket → Python API proxy → WebSocket → ttyd (Docker container)
```

### Key Components

| File | Purpose |
|------|---------|
| `terminal-provider.tsx` | React context managing open/close/minimize state, panel height (persisted to localStorage), connection status, keyboard shortcut (Ctrl+`) |
| `terminal-panel.tsx` | Resizable panel with drag handle, minimize/close controls, connection status indicator |
| `terminal-button.tsx` | Ghost button in header with Terminal icon and connection status dot overlay |
| `terminal-themes.ts` | Terminal color palettes for Light, Dark, and Tokyo Night themes |
| `use-terminal.ts` | xterm.js lifecycle, WebSocket connection with first-message JWT auth, ttyd binary protocol, reconnection with exponential backoff |

### WebSocket Protocol

Uses ttyd binary protocol with ASCII command byte prefix:
- `'0'` (0x30): Input (client → server) / Output (server → client)
- `'1'` (0x31): Resize (client → server, JSON `{columns, rows}`) / Window title (server → client)
- `'2'` (0x32): Auth token (client → server) / Options (server → client)

Auth: JWT sent as first WebSocket frame (`{"token": "<jwt>"}`) — not in URL query params.

### Panel Features

- **Resizable**: Drag handle, min 150px, max 70% viewport
- **Minimize/Maximize**: Collapse to thin bar or restore
- **Close**: Disconnect WebSocket and hide
- **Height persistence**: Saved to localStorage (`catalyst-terminal-height`)
- **Keyboard shortcut**: Ctrl+` toggles panel

### Dependencies

- `@xterm/xterm` — Terminal emulator
- `@xterm/addon-fit` — Auto-resize to container
- `@xterm/addon-web-links` — Clickable URLs in terminal output

## Themes

| Theme | Icon | Description |
|-------|------|-------------|
| Light | Sun | White backgrounds |
| Dark | Moon | Gray backgrounds |
| Tokyo Night | Sparkles | Dark blue theme |

**Tokyo Night Color Palette**:
- Background: `#1a1b26` (dark navy)
- Foreground: `#a9b1d6` (light lavender)
- Primary: `#7aa2f7` (blue)
- Accents: cyan (`#7dcfff`), green (`#9ece6a`), purple (`#bb9af7`), orange (`#ff9e64`)

Custom CodeMirror theme in `query/tokyo-night-theme.ts`.

## Multi-Tab Query Editor (`components/query/`)

The Query module supports multiple concurrent query tabs, allowing users to work on several SQL queries or visual builders simultaneously.

### Tab Strip Layout

```
┌──────────────────────────────────────────────────────────────────────┐
│  [batting] [pitching] [New Query]  [+]                              │
│   active     inactive                                                │
└──────────────────────────────────────────────────────────────────────┘
│  ┌────────────────────────────────────────────────────────────────┐  │
│  │  SQL Editor / Visual Builder (per-tab content)                │  │
│  └────────────────────────────────────────────────────────────────┘  │
```

- **Tab bar**: `bg-background` (matches page background)
- **Active tab**: `bg-card` with border (matches query pane Card background)
- **Inactive tabs**: `bg-muted` with border (matches inactive navigation items)

### Key Components

| File | Purpose |
|------|---------|
| `query-tab.tsx` | Main orchestrator: manages tab lifecycle, keyboard shortcuts, mode switching, drag-and-drop, and snapshot/restore of tab state on switch |
| `query-tabs-bar.tsx` | Tab strip with drag-to-reorder (`@dnd-kit/sortable`), inline rename on double-click, right-click context menu (Duplicate, Close, Close Others, Close All) |
| `query-tab-types.ts` | `QueryTabState` interface, `MAX_TABS` (10), `createDefaultTab()`, `deriveTabTitle()` |
| `use-query-tabs.ts` | State hook: create, close, switch, rename, reorder, duplicate tabs with debounced localStorage persistence |

### Per-Tab State

Each tab independently persists:

```typescript
interface QueryTabState {
  id: string;
  title: string;
  titleManuallySet: boolean;
  sql: string;
  mode: QueryMode;              // "sql" | "visual"
  queryBackend: "rest" | "rust";
  visualState?: VisualQueryState;
  cursorPosition?: { head: number; from: number; to: number };
  editorHeight?: number;
  createdAt: number;
}
```

### Auto-Derived Tab Titles

When the user has not manually renamed a tab, the title updates automatically from the SQL content:
1. Extracts the table name from the first `FROM` clause (e.g., `baseball.mlb.batting` → `batting`)
2. Falls back to the first 30 characters of the SQL
3. Shows "New Query" for empty tabs

### Keyboard Shortcuts

| Shortcut | Action |
|----------|--------|
| `Ctrl+T` | New tab |
| `Ctrl+W` | Close active tab |
| `Ctrl+Tab` | Next tab |
| `Ctrl+Shift+Tab` | Previous tab |

### Persistence

- Tab state persisted to `localStorage` with 500ms debounce
- Flushes synchronously on `beforeunload` to prevent data loss
- Migrates legacy `query-mode` key on first load
- Storage key: `STORAGE_KEYS.QUERY_TABS`

### Tab Switching State Snapshot

Before switching tabs, `query-tab.tsx` snapshots the active tab's live state from child component refs:
- Cursor position from `SqlEditorHandle.getCursorPosition()`
- Editor height from `SqlEditorHandle.getEditorHeight()`
- Visual builder state from `VisualBuilderRef.getState()`
- Generated SQL from `VisualBuilderRef.getGeneratedSql()`

This ensures no data is lost when toggling between tabs.

### External SQL Navigation

When navigating to Query from another module (e.g., catalog preview "Query this table"):
- If the active tab is empty, the SQL loads into it
- If the active tab has content, a new tab is created with the SQL

## Visual Query Builder (`components/query/visual-builder/`)

Drag-and-drop interface for constructing SQL queries.

### Architecture
Uses `@dnd-kit/core` for drag-and-drop with canvas-based approach:
- Tables draggable from tree panel onto canvas or SQL editor
- Drop on SQL editor inserts `SELECT * FROM table LIMIT 1000`
- Drop on canvas adds table card
- Columns within cards are draggable/droppable for creating joins

### Join Detection (`join-detection.ts`)
Auto-suggests joins based on column patterns:
- **High confidence**: Matching ID columns (`id`, `_id`, `_key`, `_pk`) or FK patterns
- **Medium confidence**: Matching columns ending in `_id`, `_key`, or exact matches
- **Auto-join**: High-confidence joins created automatically when adding tables

### Join Interaction (`join-line.tsx`)
- Visualized as colored boxes between table cards
- **Left-click**: Opens join config dialog
- **Right-click**: Cycles join types (INNER → LEFT → RIGHT → FULL)
- Colors: INNER (blue), LEFT (green), RIGHT (amber), FULL (purple)

### SQL Generation (`sql-generator.ts`)
- Builds SELECT from selected columns (or `*` if none)
- Constructs JOIN graph using BFS traversal
- Handles connected components (warns about unjoined tables)
- Sanitizes identifiers to prevent SQL injection
- Auto-adds `LIMIT 1000` for safety

### SQL-to-Visual Parsing (`sql-to-visual.ts`)
Reverse of `sql-generator.ts`. Parses SQL into `ParsedVisualQuery` using `node-sql-parser` (PostgreSQL mode).

**Key function:** `parseSqlToVisual(sql: string): ParsedVisualQuery`

**Architecture:**
- Pure parsing logic (no React). Returns an intermediate `ParsedVisualQuery` representation
- `visual-builder.tsx` exposes `loadFromSql(sql)` via `useImperativeHandle` which calls `parseSqlToVisual`, fetches table schemas in parallel, then builds and sets `VisualQueryState`

**AST column handling:** `node-sql-parser` v5 produces nested `binary_expr` trees with `.` operators for 4-part column refs (`catalog.namespace.table.column`). The recursive `flattenDotExpr()` helper walks these trees to extract leaf values.

**Bidirectional sync in `query-tab.tsx`:**
- Visual→SQL: reads `visualBuilderRef.current.getGeneratedSql()` and sets it in the SQL editor
- SQL→Visual: stores SQL in `pendingSqlForVisualRef`, then a `useEffect` calls `visualBuilderRef.current.loadFromSql()` after the Visual tab mounts (with `requestAnimationFrame` fallback for Radix Tabs remount timing)

**Supported:** SELECT, FROM, JOIN (INNER/LEFT/RIGHT/FULL), WHERE, GROUP BY, ORDER BY, LIMIT, aggregate functions (COUNT/SUM/AVG/MIN/MAX/COUNT DISTINCT), table aliases
**Skipped with warning:** Subqueries, HAVING, CTEs, window functions, CROSS JOIN, UNION/INTERSECT

### State Management
```typescript
interface VisualQueryState {
  tables: CanvasTable[];           // Tables on canvas with positions
  joins: JoinConfig[];             // Join configurations
  selectedColumns: SelectedColumn[]; // Columns to SELECT
  filters: FilterGroup;            // WHERE conditions
  sorts: SortConfig[];             // ORDER BY columns
  aggregation: AggregationConfig;  // GROUP BY and aggregates
}
```

## Visual Pipeline Builder (`components/wrangling/visual-pipeline/`)

Interactive data transformation interface with 50+ operations for building Polars/Pandas pipelines.

### Architecture

```
┌─────────────────┬────────────────────────┬────────────────────┐
│  Operations     │      Pipeline          │  Properties &      │
│   Palette       │       Canvas           │    Preview         │
│   (256px)       │                        │   (450px)          │
├─────────────────┼────────────────────────┼────────────────────┤
│ Engine Toggle   │  Table Selector        │  Properties Panel  │
│ [Polars/Pandas] │  [Select Table ▼]      │  (resizable ↕)     │
│                 │                        │  ┌──────────────┐  │
│ Search Ops      │  ┌─────────────────┐   │  │  Filter      │  │
│ [___________]   │  │   Source Table  │   │  │  Config      │  │
│                 │  └─────────────────┘   │  └──────────────┘  │
│ Datalake Ops    │         ↓              │  ══ drag bar ══    │
│ ├ Save Existing │  ┌─────────────────┐   │  Preview Panel     │
│ └ Save New      │  │   Filter Row    │   │  ┌──────────────┐  │
│                 │  └─────────────────┘   │  │ 10 rows  [↗] │  │
│ Selection (7)   │         ↓              │  │ [data...]    │  │
│ ├ Filter        │  ┌─────────────────┐   │  └──────────────┘  │
│ ├ Select        │  │   Group By      │   │                    │
│ ├ Head/Tail     │  └─────────────────┘   │                    │
│ └ ...           │                        │                    │
│                 │                        │                    │
│ Columns (5)     │                        │                    │
│ String Ops (8)  │                        │                    │
│ DateTime (3)    │                        │                    │
│ Expressions (4) │                        │                    │
└─────────────────┴────────────────────────┴────────────────────┘
```

### Panel Features

- **Properties Panel**: Vertically resizable via drag handle (150px - 500px range)
- **Preview Panel**: Click [↗] icon to open in a new browser window (popout)
- **Right Column**: 450px wide for better data visibility

### Operation Categories (50+ operations)

Operations are organized into collapsible categories:

1. **Datalake Operations** (2) - Save to Iceberg tables
2. **Selection & Filtering** (7) - Filter, select, head, tail, slice, sample, unique
3. **Column Operations** (5) - Rename, drop, cast, add column, reorder
4. **Sorting** (2) - Sort, top K
5. **Aggregation** (3) - Group by, pivot, unpivot
6. **Joins** (2) - Join, concat
7. **String Operations** (8) - Lower, upper, strip, replace, extract, split, contains, concat
8. **DateTime Operations** (3) - Extract, truncate, offset
9. **Null Handling** (2) - Fill null, drop nulls
10. **Expressions** (4) - When/then, window, rolling, arithmetic
11. **Nested Data** (2) - Explode, flatten

### Key Files

| File | Purpose |
|------|---------|
| `visual-pipeline.tsx` | Main container with DnD context, resizable panels. Source selector shows tables and views in grouped `<optgroup>` dropdown. |
| `pipeline-toolbar.tsx` | Toolbar with Preview, Code, Save buttons |
| `pipeline-context.tsx` | State management (session, nodes, preview) |
| `state/pipeline-reducer.ts` | State reducer with session recovery |
| `operation-palette.tsx` | Left sidebar with draggable operations |
| `pipeline-canvas.tsx` | Center drop zone for operations |
| `properties-panel.tsx` | Resizable right panel with configuration forms |
| `preview-panel.tsx` | Data preview with popout support |
| `save-as-gist-dialog.tsx` | Save pipeline code as Python gist |
| `operation-forms/*.tsx` | 30+ configuration forms for operations |
| `types.ts` | TypeScript definitions for all operations |
| `utils/operation-registry.ts` | Operation metadata registry |

### Drag-and-Drop Flow

Uses `@dnd-kit/core`:

1. **Drag operation** from palette
2. **Drop on canvas** (or specific node to insert after)
3. **Node added** to pipeline with default config
4. **Click node** to configure in properties panel
5. **Preview updates** automatically
6. **Apply or save** to Iceberg table

### State Management (`pipeline-context.tsx`)

```typescript
interface PipelineState {
  sourceTable: string | null;
  sessionId: string | null;
  engine: WranglingEngine;       // "polars" | "pandas"
  nodes: PipelineNode[];
  selectedNodeId: string | null;
  sourceSchema: ColumnInfo[];
  previewData: Record<string, unknown[]> | null;
  previewRowCount: number;
  loading: boolean;
  error: string | null;
}

interface PipelineNode {
  id: string;
  type: OperationType;           // e.g., "filter", "group_by"
  config: Record<string, unknown>;
  enabled: boolean;
  position: { x: number; y: number };
}
```

### Session Recovery

The pipeline context handles session expiry gracefully:

1. **Detection**: Checks for "Session not found" errors from API
2. **Recovery**: Automatically creates new session with same source table
3. **Preservation**: Uses `RECOVER_SESSION` action to update session without clearing nodes
4. **Retry**: Re-executes the failed operation with new session

```typescript
// Reducer actions
type PipelineAction =
  | { type: "SET_SOURCE"; payload: {...} }      // Clears nodes (new table)
  | { type: "RECOVER_SESSION"; payload: {...} } // Preserves nodes (session recovery)
  | ...
```

### Save as Gist

Pipeline code can be saved as a Python gist:

1. Click **Code** button in toolbar
2. Click **Save as Gist** button
3. Dialog auto-fills:
   - Title from source table name
   - Tags: `wrangling`, `generated`, `polars`/`pandas`
   - Visibility: Private (default)
4. Code is generated in function format with docstring
5. Saved via Gists API (`createGist()`)

### Configuration Forms (`operation-forms/`)

Each operation type has a dedicated form component:

**Phase 1 Forms (11):**
- `filter-form.tsx` - Column, operator, value selection
- `select-form.tsx` - Multi-column checkbox list
- `sort-form.tsx` - Column order with asc/desc
- `group-by-form.tsx` - Group columns + aggregations
- `rename-form.tsx` - Old → new column mapping
- `drop-form.tsx` - Column selection to remove
- `cast-form.tsx` - Column + target data type
- `fill-null-form.tsx` - Strategy + value
- `head-tail-form.tsx` - Number of rows
- `unique-form.tsx` - Columns + keep strategy
- `save-to-existing-form.tsx`, `save-to-new-form.tsx` - Table/view + mode (with CatalogPickerPopover)

**Phase 2 Forms (19):**
- `slice-form.tsx` - Offset + length
- `sample-form.tsx` - Count/fraction + seed
- `with-column-form.tsx` - Name + Polars expression
- `reorder-form.tsx` - Drag columns to reorder
- `top-k-form.tsx` - K + column + descending
- `pivot-form.tsx` - On/index/values + aggregate
- `unpivot-form.tsx` - Columns + variable/value names
- `join-form.tsx` - Right table/view + join keys + type (with CatalogPickerPopover)
- `concat-form.tsx` - Tables/views + mode (vertical/horizontal) (with CatalogPickerPopover)
- `string-transform-form.tsx` - Shared for lower/upper/strip
- `string-pattern-form.tsx` - Shared for replace/extract/contains
- `string-split-form.tsx` - Separator
- `string-concat-form.tsx` - Columns + separator
- `datetime-form.tsx` - Shared for extract/truncate/offset
- `drop-nulls-form.tsx` - Columns (optional)
- `explode-form.tsx` - List column
- `flatten-form.tsx` - Struct column
- `arithmetic-form.tsx` - Expression + output column
- `window-form.tsx` - Function + partition/order by
- `rolling-form.tsx` - Function + window size
- `when-then-form.tsx` - Cases + otherwise

### Form Design Patterns

**Shared Forms:**
Multiple operation types share forms when they have similar config:
- `string-transform-form.tsx` handles `str_lower`, `str_upper`, `str_strip`
- `string-pattern-form.tsx` handles `str_replace`, `str_extract`, `str_contains`
- `datetime-form.tsx` handles `dt_extract`, `dt_truncate`, `dt_offset`

**Common Props:**
```typescript
interface FormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
  operationType?: OperationType; // For shared forms
}
```

### Operation Registry (`utils/operation-registry.ts`)

Central registry defining all operations:

```typescript
export const OPERATION_REGISTRY: Record<OperationType, OperationMeta> = {
  filter: {
    type: "filter",
    label: "Filter",
    description: "Filter rows by condition",
    icon: "Filter",
    category: "selection",
    phase: 1,
    defaultConfig: { column: "", operator: "eq", value: "" },
    transformsSchema: false,
    requiresColumns: true,
  },
  // ... 50+ more operations
};
```

**Helper Functions:**
- `getOperationMeta(type)` - Get metadata for operation type
- `getOperationsGroupedByCategory()` - Get operations by category
- `getPhase1Operations()` - Get only Phase 1 operations
- `CATEGORY_LABELS` - Human-readable category names

### Session API Integration

**Start Session:**
```typescript
const { sessionId, schema, rowCount, data } = await startSession(
  sourceTable,
  engine
);
```

**Execute Preview:**
```typescript
const result = await executeOperations(sessionId, {
  operations: nodes.map(n => ({
    type: n.type,
    config: n.config,
    enabled: n.enabled
  })),
  preview: true,
  limit: 1000
});
```

**Save to Table:**
```typescript
await saveToTable(sessionId, targetTable, mode);
```

### Icons (Lucide)

Operations use Lucide icons:
- Filter → `Filter`
- Select → `Columns`
- Sort → `ArrowUpDown`
- Group By → `Group`
- Join → `Merge`
- DateTime → `CalendarDays`
- Save → `Database`, `DatabaseZap`

Icons mapped in `operation-palette.tsx`.

### Engine Toggle

Switch between Polars and Pandas:
- Located in palette header
- Maintains session when switching
- Polars: Fast, memory-efficient
- Pandas: Traditional, familiar API

### Preview Panel

Shows transformed data:
- Default: 100 rows
- Displays schema (column names + types)
- Shows row count
- Updates automatically on config change
- Scrollable table view

### Properties Panel

Configuration UI:
- Appears when node selected
- Form based on operation type
- Live validation
- Help text and examples
- Close button to deselect

### Best Practices

**Performance:**
- Use Polars for large datasets
- Filter early in pipeline
- Limit preview rows
- Drop unnecessary columns

**UX:**
- Provide default configs
- Show column types
- Validate inputs
- Display helpful examples
- Clear error messages

**Development:**
- Shared forms reduce code duplication
- Registry pattern makes adding operations easy
- Immutable state updates
- TypeScript for type safety

## BI Dashboard Editor (`components/bi/editor/`)

Drag-and-drop dashboard builder for creating charts from saved SQL queries.

### Architecture

```
┌─────────────────┬────────────────────────────┬──────────────────┐
│   Left Sidebar  │         Canvas             │ Properties Panel │
│                 │                            │                  │
│ [Visualizations]│    ┌──────────────────┐    │ Chart Config     │
│   Bar Chart     │    │   Your Chart     │    │                  │
│   Line Chart    │    │                  │    │ X-Axis: [field]  │
│                 │    └──────────────────┘    │ Y-Axis: [field]  │
│ [Saved Queries] │                            │                  │
│   Query 1       │                            │ [Apply Changes]  │
└─────────────────┴────────────────────────────┴──────────────────┘
```

### Drag-and-Drop Flow

Uses `@dnd-kit/core` for drag-and-drop:

1. **Drag chart type** from Viz Palette → Canvas creates empty chart
2. **Drag SQL gist** from SQL Palette → Chart attaches data source
3. **Auto-configuration**: Backend sets chart name, X/Y axes from query schema
4. **Auto-execute**: Chart renders immediately after gist drop

### State Management (`dashboard-editor-context.tsx`)

```typescript
interface DashboardEditorState {
  dashboard: Dashboard | null;
  charts: Chart[];
  selectedChartId: string | null;
  draggedItem: DraggedItem | null;
  chartData: Record<string, ChartExecuteResponse>;
  chartSchemas: Record<string, ChartSchemaResponse>;
  executingCharts: Set<string>;
  chartErrors: Record<string, string>;
  // Global filters
  filterValues: Record<string, unknown>;
  isFiltersExpanded: boolean;
}

type DraggedItem =
  | { type: "visualization"; chartType: ChartType }
  | { type: "gist"; gistId: string; gistTitle: string };
```

### Global Filters (`components/bi/filters/`)

Filter panel for dashboard-wide data filtering.

```
┌─────────────────────────────────────────────────────────────────┐
│ [Filter] Filters (2)                          [Clear] [─/+]    │
├─────────────────────────────────────────────────────────────────┤
│ Region: [Select ▼]   Year: [2020 ▼]   Amount: [100] - [1000]  │
└─────────────────────────────────────────────────────────────────┘
```

**Filter Components:**

| Component | Purpose |
|-----------|---------|
| `filter-panel.tsx` | Main filter bar with collapse/expand |
| `select-filter.tsx` | Single-select dropdown |
| `multi-select-filter.tsx` | Multi-select with checkboxes |
| `range-filter.tsx` | Min/max number inputs |
| `date-filter.tsx` | Date range picker |
| `filter-config-dialog.tsx` | Admin dialog to configure filters |
| `index.ts` | Public exports |

**Filter Types:**

| Type | UI Control | Filter Value |
|------|------------|--------------|
| `select` | Dropdown | `"value"` |
| `multi-select` | Checkbox popover | `["a", "b"]` |
| `range` | Two number inputs | `{min: 0, max: 100}` |
| `date` | Two date inputs | `{start: "2024-01-01", end: "2024-12-31"}` |

**Filter Flow:**
1. User changes filter value
2. Context dispatches `SET_FILTER_VALUE`
3. Debounced (300ms) re-execution of all charts
4. Backend applies filter clauses to SQL queries

### Chart Widget States

| State | Description | UI |
|-------|-------------|-----|
| `empty` | No data source attached | Drop zone with dashed border |
| `pending` | Has data source, needs config | Settings icon, "Configure axes" |
| `configured` | Ready to render | Chart visualization |
| `error` | Query failed | Error message |

## Functions Module (`components/functions/`)

Python function editor with playground mode for testing code without saving.

### Architecture

```
┌─────────────────┬──────────────────────────────────────┬─────────────────┐
│  Function List  │              Editor                  │  Gists Palette  │
│                 │                                      │                 │
│  [+ New]        │  ┌─────────────────────────────────┐ │  [Tables]       │
│                 │  │ Code Editor (CodeMirror)        │ │  [Python Gists] │
│  my_function    │  │                                 │ │                 │
│  get_stats      │  └─────────────────────────────────┘ │                 │
│                 │  ┌─────────────────────────────────┐ │                 │
│                 │  │ API Reference │ Test Parameters │ │                 │
│                 │  └─────────────────────────────────┘ │                 │
└─────────────────┴──────────────────────────────────────┴─────────────────┘
```

### Playground Mode

When no function is selected, the editor shows a playground with:
- Sample function pre-loaded
- Auto-parsed parameters from function signature
- API endpoint documentation
- Test button for immediate execution

### Key Components

| Component | Purpose |
|-----------|---------|
| `functions-tab.tsx` | Main container with list, editor/playground, gists palette |
| `function-playground.tsx` | Playground mode with sample code, API docs, param inputs |
| `function-editor.tsx` | Code editor for saved functions with save button |
| `function-list.tsx` | Left sidebar with function list and search |
| `function-tester.tsx` | Parameter form for testing saved functions |
| `function-result-dialog.tsx` | Dialog showing execution results |
| `gists-palette.tsx` | Right sidebar with tables and Python gists |
| `create-function-dialog.tsx` | Dialog for creating new functions |

### State Management

```typescript
// Playground mode (no function selected)
const [code, setCode] = useState(SAMPLE_FUNCTION);
const [functionName, setFunctionName] = useState<string | null>("hello");
const [parameters, setParameters] = useState<PlaygroundParameter[]>([...]);
const [paramValues, setParamValues] = useState<Record<string, unknown>>({});

// Saved function mode
const [selectedFunction, setSelectedFunction] = useState<Function | null>(null);
const [hasUnsavedChanges, setHasUnsavedChanges] = useState(false);
```

### Auto-Parse Parameters

The playground parses function signatures to auto-generate parameter inputs:

1. Code change triggers debounced (500ms) parse request
2. Backend extracts function name, parameters, types, defaults
3. UI generates appropriate input controls (text, number, boolean switch)
4. Parameter values pre-filled from defaults

### API Integration

```typescript
// Parse code to extract signature
const result = await parsePlaygroundCode(code);
// { function_name: "hello", parameters: [...], valid: true }

// Execute playground code
const result = await executePlaygroundCode(code, parameters);
// { success: true, result_type: "value", data: {...} }
```

### Drag-and-Drop

Tables can be dragged from the Gists Palette onto the editor:
- Uses `@dnd-kit/core` for DnD
- Inserts `load_table("table.path")` into code
- Works in both playground and saved function modes

## API Hints (`components/shared/api-hint/`)

Reusable `<ApiHintButton>` that shows a `</>` icon button. Clicking it opens a Popover with a preview curl command and a copy button, helping users understand the underlying API calls.

### Usage

```tsx
import { ApiHintButton } from "@/components/shared/api-hint";

// Static request
<ApiHintButton
  request={{
    method: "POST",
    path: "/scheduler/jobs/123/trigger",
    description: "Trigger job run",
  }}
/>

// Lazy evaluation (captures current form state on open)
<ApiHintButton
  request={() => ({
    method: "POST",
    path: "/query/sql",
    server: "python",
    body: { sql: sqlValue },
    description: "Execute SQL query",
  })}
/>
```

### ApiHintRequest Interface

```typescript
interface ApiHintRequest {
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  path: string;                          // e.g. "/query/sql"
  server?: "python" | "rust";            // defaults to "python"
  body?: Record<string, unknown> | null;
  headers?: Record<string, string>;
  queryParams?: Record<string, string>;
  description?: string;                  // shown above curl in popover
}
```

### Key Design Decisions

- **Token placeholder**: Always shows `<YOUR_TOKEN>` — never exposes real JWT
- **Lazy evaluation**: `request` prop accepts a function, evaluated only when popover opens
- **Base URLs**: Resolved from `NEXT_PUBLIC_API_URL` (Python) or `NEXT_PUBLIC_RUST_API_URL` (Rust)
- **Copy feedback**: Copy button transitions to Check icon for 2 seconds

### Integration Points

| Component | Location | API Endpoint |
|-----------|----------|-------------|
| `query/sql-editor.tsx` | Before Execute button | `POST /query/sql` or `/query` |
| `functions/create-function-dialog.tsx` | Left side of DialogFooter | `POST /functions` |
| `functions/function-tester.tsx` | Before Test button | `POST /functions/{id}/invoke` |
| `reactors/workload-list.tsx` | Before Actions dropdown | `POST /reactors/workloads/{id}/dispatch` |
| `scheduler/create-job-dialog.tsx` | Left side of DialogFooter | `POST /scheduler/jobs` |
| `scheduler/job-card.tsx` | Before JobStatusBadge | `POST /scheduler/jobs/{id}/trigger` |

## Saved Queries (Gists Integration)

The Query module's saved queries feature is integrated with the Gists system, storing queries as SQL Gists in PostgreSQL rather than localStorage.

### Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                     saved-queries.tsx                           │
│  - Fetches SQL gists via listSqlGists()                        │
│  - Displays queries grouped by folder (extracted from tags)    │
│  - Scope filter: My / Starred / Group / Public                 │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                     gists-api.ts                                │
│  listSqlGists() → listGists({ language: "sql" })               │
│  createGist(), updateGist(), deleteGist()                      │
│  starGist(), unstarGist()                                      │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                     /gists API (Backend)                        │
│  PostgreSQL storage with versioning, tags, stars               │
└─────────────────────────────────────────────────────────────────┘
```

### Folder-to-Tag Mapping

Folders are stored as tags with the `folder-` prefix:

```typescript
// types/gists.ts
export const FOLDER_TAG_PREFIX = "folder-";

// Example: folder "Analytics" → tag "folder-analytics"
// Example: folder "Team Reports" → tag "folder-team-reports"
```

### Key Components

| Component | Purpose |
|-----------|---------|
| `saved-queries.tsx` | Main panel showing SQL gists grouped by folder |
| `save-query-dialog.tsx` | Dialog for creating/editing queries with visibility, tags |
| `migration-dialog.tsx` | One-time migration prompt for localStorage queries |
| `migration-utils.ts` | Detection and migration of legacy localStorage queries |

### Migration Flow

When users first load the Saved Queries panel:

1. `hasLegacyQueries()` checks for `catalyst-saved-queries` in localStorage
2. If found, `MigrationDialog` prompts user to migrate
3. `migrateLegacyQueries()` creates Gists for each localStorage query
4. Adds `migrated-from-local` tag for tracking
5. Clears localStorage after successful migration

## Authentication Integration

### AuthProvider (`components/auth/auth-provider.tsx`)
- Checks `/auth/status` on mount
- Manages Supabase session
- Syncs user to backend on login
- Provides `useAuth()` hook

### Global Auth Token (`lib/api.ts`)
```typescript
let globalAuthToken: string | null = null;

export function setAuthToken(token: string | null) {
  globalAuthToken = token;
}

// All API requests automatically include Authorization header
```

### PermissionGate (`components/auth/permission-gate.tsx`)
Conditional rendering based on permissions:
```tsx
<PermissionGate module="user_management" level="contributor">
  <AdminPanel />
</PermissionGate>
```

## Key Patterns

### API Client (`lib/api.ts`)
Typed fetch wrapper with auth:
```typescript
const { data, loading, error } = useTableData('baseball.bronze.batting')
```

### ECharts Integration (`lib/echarts/`)
Tree-shaken ECharts with custom themes for Light/Dark/Tokyo Night.

### Schema Quality Tiers
Database icons colored by quality tier:
- `bronze` - amber
- `silver` - slate
- `gold` - yellow

## Running

```bash
cd /home/ansible/projects/catalyst/ui
npm run dev
```

Access at http://192.168.1.18:3000

## Environment Variables (`ui/.env.local`)

```bash
NEXT_PUBLIC_API_URL=http://192.168.1.18:8000
NEXT_PUBLIC_RUST_API_URL=http://192.168.1.18:8817
NEXT_PUBLIC_SUPABASE_URL=http://192.168.1.18:9999
NEXT_PUBLIC_SUPABASE_ANON_KEY=your-anon-key
```

## Query Backend Toggle

The SQL Editor includes a backend toggle allowing users to switch between:

| Backend | Icon | Engine | Best For |
|---------|------|--------|----------|
| **DuckDB** | Cpu | DuckDB | Complex SQL, aggregations, CTAS, Views |
| **DataFusion** | Zap | DataFusion | Large datasets, streaming results (tables only) |

The toggle is located in the SQL Editor card header, before the Execute button.

**DataFusion Limitations:**
- Only SELECT queries on **tables** (Views not supported)
- DDL/DML statements are blocked
