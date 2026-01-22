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
│   ├── wrangling/           # Data transformation
│   ├── query/               # Query builder
│   │   ├── query-tab.tsx    # Main query interface
│   │   ├── table-tree.tsx   # Hierarchical table browser
│   │   ├── sql-editor.tsx   # CodeMirror SQL editor
│   │   ├── tokyo-night-theme.ts # Custom CodeMirror theme
│   │   ├── results-panel.tsx    # Query results display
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
│   ├── notebook/            # Jupyter notebook
│   ├── gists/               # Code snippets
│   ├── logs/                # Log viewer
│   ├── theme-provider.tsx   # Theme management
│   └── ui/                  # shadcn/ui components
├── lib/
│   ├── api.ts               # Typed API client with auth
│   ├── utils.ts             # Utility functions
│   ├── bi-api.ts            # Insights API client
│   ├── bi-session.ts        # Anonymous session management
│   ├── notebook-api.ts      # Notebook API client
│   ├── gists-api.ts         # Gists API client
│   ├── supabase/client.ts   # Supabase client singleton
│   └── echarts/             # ECharts configuration
│       ├── index.ts         # Tree-shaken setup
│       └── themes.ts        # Light/Dark/Tokyo Night
└── types/
    ├── index.ts             # TypeScript types
    ├── auth.ts              # Auth and permission types
    ├── bi.ts                # Insights module types
    └── gists.ts             # Gists types + FOLDER_TAG_PREFIX constant
```

## Header Bar

```
┌───────────────────────────────────────────────────────────────────────────────┐
│ [Menu] │ Catalog │ Ingestion │ Wrangling │ Query │ Insights │ Notebook │ │ Logs │ ● │ ☀ │
│        └──────────────────────────────────────────────────────────┘ └────┘ └───┘└───┘
│                          Workload Bar                               System Status Theme
└───────────────────────────────────────────────────────────────────────────────────────┘
```

- **App Menu**: Navigation to Dashboard, Configurations, User Management, Gists, Settings
- **Workload Bar**: Catalog, Ingestion, Wrangling, Query, Insights, Notebook
- **System Bar**: Logs, Scheduler (coming soon)
- **Status**: API connection (green=online, red=offline, yellow=checking)
- **Theme**: Cycles Light (☀) → Dark (☽) → Tokyo Night (✦)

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
}

type DraggedItem =
  | { type: "visualization"; chartType: ChartType }
  | { type: "gist"; gistId: string; gistTitle: string };
```

### Chart Widget States

| State | Description | UI |
|-------|-------------|-----|
| `empty` | No data source attached | Drop zone with dashed border |
| `pending` | Has data source, needs config | Settings icon, "Configure axes" |
| `configured` | Ready to render | Chart visualization |
| `error` | Query failed | Error message |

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
NEXT_PUBLIC_SUPABASE_URL=http://192.168.1.18:9999
NEXT_PUBLIC_SUPABASE_ANON_KEY=your-anon-key
```
