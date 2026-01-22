# BI Module + Gists Integration Specification

> **Status**: Phase 1 Complete ✓
> **Last Updated**: 2026-01-21

## Overview

Enhance the BI module with a drag-and-drop interface that allows users to build charts by:
1. Dragging visualization components onto a canvas
2. Dropping saved SQL statements (from Gists) onto visualizations
3. Configuring chart options to render the final visualization

This creates a visual, no-code chart building experience leveraging existing saved queries.

## Implementation Status

### Phase 1 - Complete ✓

| Feature | Status | Notes |
|---------|--------|-------|
| Left sidebar with two collapsible palettes | ✓ | Viz palette + SQL palette |
| Visualization palette (bar, line) | ✓ | Draggable chart type cards |
| SQL palette with gists | ✓ | Fetches SQL gists, search/filter |
| Canvas drop zone | ✓ | Grid-based layout |
| Chart widget states (empty/pending/configured/error) | ✓ | Visual feedback for each state |
| Properties panel | ✓ | Axes mapping, appearance options |
| Attach gist endpoint | ✓ | `/bi/charts/{id}/attach-gist` |
| Schema endpoint | ✓ | `/bi/charts/{id}/schema` |
| Auto-configuration on gist drop | ✓ | **New**: Auto-populates chart name, X/Y axes |
| Auto-execute after drop | ✓ | **New**: Chart renders immediately |

### Auto-Configuration Feature

When a SQL gist is dropped onto a chart, the system automatically:
1. **Sets chart name** to the gist title
2. **Configures X-axis** to the first column in query results
3. **Configures Y-axis** to the first numeric column (or second column)
4. **Executes the chart** immediately to render the visualization

This allows users to see a chart with a single drag-and-drop action.

## Architecture

```
┌──────────────────────────────────────────────────────────────────────────┐
│                         BI Dashboard Editor                               │
├─────────────────┬────────────────────────────────────────┬───────────────┤
│   Left Sidebar  │           Canvas                       │  Properties   │
│   (Collapsible) │                                        │    Panel      │
│                 │                                        │               │
│ ┌─────────────┐ │  ┌──────────────────────────────────┐  │ ┌───────────┐ │
│ │ Viz Palette │ │  │                                  │  │ │ Chart     │ │
│ │ ▼ Charts    │ │  │     ┌─────────────────────┐     │  │ │ Config    │ │
│ │  [Line]     │ │  │     │   Bar Chart         │     │  │ │           │ │
│ │  [Bar]      │◀──drag──▶│   (Drop SQL Here)   │     │  │ │ X-Axis:   │ │
│ │  [Pie]      │ │  │     │                     │     │  │ │ Y-Axis:   │ │
│ │  [Area]     │ │  │     └─────────────────────┘     │  │ │ Color:    │ │
│ │             │ │  │                                  │  │ │ Title:    │ │
│ ├─────────────┤ │  │     ┌─────────────────────┐     │  │ │           │ │
│ │ SQL Palette │ │  │     │   Line Chart        │     │  │ └───────────┘ │
│ │ ▼ Saved SQL │ │  │     │   SQL: Sales Data   │     │  │               │
│ │  [Sales Q1] │◀──drag──▶│   ✓ Configured      │     │  │               │
│ │  [Revenue]  │ │  │     └─────────────────────┘     │  │               │
│ │  [Monthly]  │ │  │                                  │  │               │
│ │  [Users]    │ │  │                                  │  │               │
│ └─────────────┘ │  └──────────────────────────────────┘  │               │
└─────────────────┴────────────────────────────────────────┴───────────────┘
```

## Data Flow

```
1. User drags [Bar Chart] from Viz Palette → Canvas
   └── Creates empty ChartWidget with type="bar"

2. User drags [Sales Q1] gist from SQL Palette → ChartWidget
   └── Executes SQL query
   └── Returns schema + sample data
   └── Auto-detects compatible columns

3. User configures in Properties Panel:
   └── X-Axis: Select column (category/time)
   └── Y-Axis: Select column(s) (numeric)
   └── Options: Title, colors, legend

4. Chart renders with live data
   └── Updates on config changes
   └── Cached for performance
```

## Phase 1: Core Implementation

### 1.1 Left Sidebar Component

**File**: `ui/src/components/bi/sidebar/bi-sidebar.tsx`

```typescript
interface BiSidebarProps {
  onVisualizationDrag: (type: ChartType) => void;
  onGistDrag: (gist: Gist) => void;
}

// Two collapsible sections using shadcn/ui Collapsible
- Visualization Palette (expanded by default)
- Saved SQL Palette (expanded by default)
```

**Features**:
- Collapsible sections with smooth animation
- Persistent collapse state in localStorage
- Drag handles with visual feedback
- Tooltips showing chart type descriptions

### 1.2 Visualization Palette

**File**: `ui/src/components/bi/sidebar/viz-palette.tsx`

```typescript
interface VizPaletteProps {
  onDragStart: (type: ChartType) => void;
  onDragEnd: () => void;
}

const VISUALIZATION_TYPES = [
  { type: 'bar', label: 'Bar Chart', icon: BarChart3, description: 'Compare values across categories' },
  { type: 'line', label: 'Line Chart', icon: LineChart, description: 'Show trends over time' },
  // Phase 2: pie, area, kpi, table, scatter, gauge
];
```

**Drag Implementation** (using @dnd-kit):
```typescript
<DndContext sensors={sensors} collisionDetection={closestCenter}>
  {VISUALIZATION_TYPES.map(viz => (
    <Draggable key={viz.type} id={`viz-${viz.type}`} data={viz}>
      <VizCard type={viz.type} icon={viz.icon} label={viz.label} />
    </Draggable>
  ))}
</DndContext>
```

### 1.3 Saved SQL Palette

**File**: `ui/src/components/bi/sidebar/sql-palette.tsx`

```typescript
interface SqlPaletteProps {
  onDragStart: (gist: Gist) => void;
  onDragEnd: () => void;
}
```

**Features**:
- Fetches gists with `language: "sql"` filter
- Search/filter input at top
- Shows gist title, description preview
- Tag badges for categorization
- Scope indicator (private/group/public icons)
- Last updated timestamp

**API Integration**:
```typescript
// Fetch SQL gists
const { data: sqlGists } = useSWR(
  '/api/gists?language=sql&visibility=all',
  fetcher
);
```

### 1.4 Canvas Drop Zone

**File**: `ui/src/components/bi/canvas/bi-canvas.tsx`

```typescript
interface BiCanvasProps {
  dashboard: Dashboard;
  charts: Chart[];
  onChartAdd: (type: ChartType, position: Position) => void;
  onChartUpdate: (chartId: string, updates: Partial<Chart>) => void;
  onChartSelect: (chartId: string | null) => void;
}
```

**Drop Handling**:
```typescript
// Two drop types:
// 1. Visualization dropped on canvas → Create new chart
// 2. SQL gist dropped on existing chart → Attach data source

const handleDrop = (event: DragEndEvent) => {
  const { active, over } = event;

  if (active.data.current?.type === 'visualization') {
    // Create new chart at drop position
    onChartAdd(active.data.current.chartType, calculatePosition(over));
  } else if (active.data.current?.type === 'gist') {
    // Attach gist to chart if dropped on one
    const targetChart = findChartAtPosition(over);
    if (targetChart) {
      attachGistToChart(targetChart.id, active.data.current.gist);
    }
  }
};
```

### 1.5 Chart Widget (Enhanced)

**File**: `ui/src/components/bi/charts/chart-widget.tsx`

```typescript
interface ChartWidgetProps {
  chart: Chart;
  isSelected: boolean;
  onSelect: () => void;
  onUpdate: (updates: Partial<Chart>) => void;
  onDelete: () => void;
}

// States:
// 1. Empty: Just created, no SQL attached
// 2. Pending: SQL attached, needs column mapping
// 3. Configured: Ready to render
// 4. Error: Query failed or invalid config
```

**Empty State UI**:
```
┌─────────────────────────────┐
│      📊 Bar Chart           │
│                             │
│   ┌───────────────────┐     │
│   │  Drop a saved SQL │     │
│   │  query here       │     │
│   │       ↓           │     │
│   └───────────────────┘     │
│                             │
└─────────────────────────────┘
```

**Pending State UI** (SQL attached, needs config):
```
┌─────────────────────────────┐
│  📊 Bar Chart               │
│  SQL: Monthly Sales         │
│                             │
│  ⚠️ Configure chart axes    │
│  in the properties panel    │
│                             │
└─────────────────────────────┘
```

### 1.6 Properties Panel

**File**: `ui/src/components/bi/properties/chart-properties.tsx`

```typescript
interface ChartPropertiesProps {
  chart: Chart | null;
  schema: ColumnSchema[] | null;  // From executed SQL
  onUpdate: (updates: Partial<ChartConfig>) => void;
}
```

**Configuration Sections**:

```
┌─────────────────────────────┐
│ Chart Properties            │
├─────────────────────────────┤
│ DATA SOURCE                 │
│ ┌─────────────────────────┐ │
│ │ Monthly Sales Query     │ │
│ │ 📄 View SQL             │ │
│ │ 🔄 Refresh Data         │ │
│ └─────────────────────────┘ │
├─────────────────────────────┤
│ AXES MAPPING                │
│                             │
│ X-Axis (Category)           │
│ ┌─────────────────────────┐ │
│ │ month            ▼      │ │
│ └─────────────────────────┘ │
│                             │
│ Y-Axis (Values)             │
│ ┌─────────────────────────┐ │
│ │ ☑ revenue               │ │
│ │ ☑ cost                  │ │
│ │ ☐ profit                │ │
│ └─────────────────────────┘ │
├─────────────────────────────┤
│ APPEARANCE                  │
│                             │
│ Title                       │
│ ┌─────────────────────────┐ │
│ │ Monthly Revenue         │ │
│ └─────────────────────────┘ │
│                             │
│ Show Legend  [✓]            │
│ Show Grid    [✓]            │
│ Stacked      [ ]            │
├─────────────────────────────┤
│ COLORS                      │
│ 🎨 revenue: [#3B82F6]       │
│ 🎨 cost:    [#EF4444]       │
└─────────────────────────────┘
```

## Phase 1 Chart Types

### Bar Chart Configuration

```typescript
interface BarChartConfig {
  type: 'bar';
  dataSource: {
    gistId: string;
    sql: string;  // Cached from gist
  };
  mapping: {
    xAxis: string;           // Column name for categories
    yAxis: string[];         // Column names for values (multi-series)
    groupBy?: string;        // Optional grouping column
  };
  options: {
    title: string;
    orientation: 'vertical' | 'horizontal';
    stacked: boolean;
    showLegend: boolean;
    showGrid: boolean;
    colors: Record<string, string>;  // Series name → color
    xAxisLabel?: string;
    yAxisLabel?: string;
  };
}
```

**ECharts Option Builder**:
```typescript
// ui/src/components/bi/charts/option-builders/bar-options.ts
export function buildBarOptions(data: QueryResult, config: BarChartConfig): EChartsOption {
  const categories = data.data[config.mapping.xAxis];
  const series = config.mapping.yAxis.map(col => ({
    name: col,
    type: 'bar',
    data: data.data[col],
    stack: config.options.stacked ? 'total' : undefined,
    itemStyle: {
      color: config.options.colors[col] || getDefaultColor(col)
    }
  }));

  return {
    title: { text: config.options.title },
    tooltip: { trigger: 'axis' },
    legend: config.options.showLegend ? { show: true } : undefined,
    grid: config.options.showGrid ? { show: true } : undefined,
    xAxis: {
      type: 'category',
      data: categories,
      name: config.options.xAxisLabel
    },
    yAxis: {
      type: 'value',
      name: config.options.yAxisLabel
    },
    series
  };
}
```

### Line Chart Configuration

```typescript
interface LineChartConfig {
  type: 'line';
  dataSource: {
    gistId: string;
    sql: string;
  };
  mapping: {
    xAxis: string;           // Usually time/date column
    yAxis: string[];         // Value columns
  };
  options: {
    title: string;
    smooth: boolean;         // Curved lines
    area: boolean;           // Fill area under line
    showPoints: boolean;     // Show data points
    showLegend: boolean;
    showGrid: boolean;
    colors: Record<string, string>;
    xAxisLabel?: string;
    yAxisLabel?: string;
  };
}
```

## Data Model Changes

### Chart Model Update

```typescript
// models/bi.py - Add gist reference
class Chart(BaseModel):
    id: str
    dashboard_id: str
    type: ChartType  # 'bar' | 'line' | ...

    # Data source - now supports gist reference
    data_source: DataSource

    # Configuration
    config: ChartConfig

    # Cached execution results
    cached_data: Optional[QueryResult]
    cached_at: Optional[datetime]

class DataSource(BaseModel):
    type: Literal['sql', 'gist', 'visual']

    # For type='sql' (legacy)
    query: Optional[str]

    # For type='gist' (new)
    gist_id: Optional[str]
    gist_version: Optional[int]  # Pin to specific version

    # Resolved SQL (populated from gist content)
    resolved_sql: Optional[str]
```

### API Updates

**New Endpoint**: Attach gist to chart
```
POST /bi/charts/{chart_id}/attach-gist
Body: { "gist_id": "uuid", "version": null }  # null = latest
Response: {
  "chart_id": "...",
  "gist_id": "...",
  "schema": [...],  # Columns from executed query
  "sample_data": {...}  # First 100 rows for preview
}
```

**Updated Endpoint**: Execute chart
```
POST /bi/charts/{chart_id}/execute
Response: {
  "data": {...},  # Query results
  "row_count": 1000,
  "gist_version": 3,  # Version of gist used
  "executed_at": "..."
}
```

## State Management

### Dashboard Editor State

```typescript
// ui/src/components/bi/context/dashboard-context.tsx

interface DashboardEditorState {
  // Dashboard data
  dashboard: Dashboard | null;
  charts: Chart[];

  // Selection
  selectedChartId: string | null;

  // Drag state
  draggedItem: DraggedItem | null;
  dropTarget: DropTarget | null;

  // UI state
  sidebarCollapsed: boolean;
  propertiesPanelWidth: number;

  // Execution state
  executingCharts: Set<string>;
  chartErrors: Map<string, string>;
}

type DraggedItem =
  | { type: 'visualization'; chartType: ChartType }
  | { type: 'gist'; gist: Gist };

type DropTarget =
  | { type: 'canvas'; position: Position }
  | { type: 'chart'; chartId: string };
```

### Reducer Actions

```typescript
type DashboardAction =
  | { type: 'LOAD_DASHBOARD'; payload: Dashboard }
  | { type: 'ADD_CHART'; payload: { chartType: ChartType; position: Position } }
  | { type: 'ATTACH_GIST'; payload: { chartId: string; gist: Gist } }
  | { type: 'UPDATE_CHART_CONFIG'; payload: { chartId: string; config: Partial<ChartConfig> } }
  | { type: 'DELETE_CHART'; payload: { chartId: string } }
  | { type: 'SELECT_CHART'; payload: { chartId: string | null } }
  | { type: 'SET_DRAG_STATE'; payload: DraggedItem | null }
  | { type: 'SET_CHART_DATA'; payload: { chartId: string; data: QueryResult } }
  | { type: 'SET_CHART_ERROR'; payload: { chartId: string; error: string } };
```

## Component Hierarchy

```
DashboardPage
└── DashboardEditorProvider (context)
    └── DndContext (drag-and-drop)
        ├── BiSidebar
        │   ├── VizPalette
        │   │   └── VizCard[] (draggable)
        │   └── SqlPalette
        │       ├── SearchInput
        │       └── GistCard[] (draggable)
        │
        ├── BiCanvas (droppable)
        │   ├── GridLayout
        │   │   └── ChartWidget[] (droppable for gists)
        │   │       ├── ChartEmptyState
        │   │       ├── ChartPendingState
        │   │       ├── ChartErrorState
        │   │       └── ChartRenderer
        │   │           └── EChartsComponent
        │   └── DragOverlay
        │
        └── PropertiesPanel
            ├── DataSourceSection
            ├── AxesMappingSection
            ├── AppearanceSection
            └── ColorsSection
```

## File Structure

```
ui/src/components/bi/
├── index.ts                    # Public exports
├── dashboard-page.tsx          # Main page component
├── context/
│   └── dashboard-context.tsx   # State management
├── sidebar/
│   ├── bi-sidebar.tsx          # Sidebar container
│   ├── viz-palette.tsx         # Chart type palette
│   ├── viz-card.tsx            # Draggable viz card
│   ├── sql-palette.tsx         # Gists palette
│   └── gist-card.tsx           # Draggable gist card
├── canvas/
│   ├── bi-canvas.tsx           # Main canvas area
│   ├── drag-overlay.tsx        # Visual during drag
│   └── drop-indicator.tsx      # Drop zone highlighting
├── charts/
│   ├── chart-widget.tsx        # Chart container
│   ├── chart-empty-state.tsx   # No SQL attached
│   ├── chart-pending-state.tsx # Needs configuration
│   ├── chart-error-state.tsx   # Error display
│   ├── chart-renderer.tsx      # ECharts wrapper
│   └── option-builders/
│       ├── index.ts
│       ├── bar-options.ts
│       └── line-options.ts
├── properties/
│   ├── chart-properties.tsx    # Properties panel
│   ├── data-source-section.tsx
│   ├── axes-mapping-section.tsx
│   ├── appearance-section.tsx
│   └── colors-section.tsx
└── hooks/
    ├── use-gists.ts            # Fetch SQL gists
    ├── use-chart-execution.ts  # Execute chart queries
    └── use-drag-drop.ts        # DnD utilities
```

## UI/UX Details

### Drag Visual Feedback

**Dragging from Viz Palette**:
- Card lifts with shadow
- Ghost preview follows cursor
- Canvas shows grid snap points
- Valid drop zones highlight blue

**Dragging from SQL Palette**:
- Gist card shows SQL icon
- Charts highlight when hoverable
- Invalid targets (configured charts) show red border
- Drop shows "Replace SQL?" tooltip if chart has SQL

### Keyboard Shortcuts

| Shortcut | Action |
|----------|--------|
| `Del` / `Backspace` | Delete selected chart |
| `Escape` | Deselect chart / Cancel drag |
| `Ctrl+D` | Duplicate selected chart |
| `Ctrl+Z` | Undo |
| `Ctrl+Shift+Z` | Redo |

### Responsive Layout

```
Desktop (>1200px):
[Sidebar 240px] [Canvas flex-1] [Properties 300px]

Tablet (768-1200px):
[Sidebar collapsed icon] [Canvas flex-1] [Properties as slide-over]

Mobile (<768px):
Not supported - show "Use desktop for BI editor" message
```

## API Endpoints Summary

### Existing (No Changes)
- `GET /bi/dashboards` - List dashboards
- `POST /bi/dashboards` - Create dashboard
- `GET /bi/dashboards/{id}` - Get dashboard with charts
- `PUT /bi/dashboards/{id}` - Update dashboard
- `DELETE /bi/dashboards/{id}` - Delete dashboard

### Modified
- `POST /bi/charts` - Create chart (add gist_id support)
- `PUT /bi/charts/{id}` - Update chart (add gist attachment)
- `POST /bi/charts/{id}/execute` - Execute (resolve gist SQL)

### New
- `POST /bi/charts/{id}/attach-gist` - Attach gist to chart
- `GET /bi/charts/{id}/schema` - Get column schema for mapping
- `POST /bi/charts/{id}/preview` - Preview with sample data

## Migration Path

### Existing BI Charts
- Charts with `data_source.type = 'sql'` continue to work unchanged
- Users can optionally "Convert to Gist" which:
  1. Creates a new gist from the embedded SQL
  2. Updates chart to reference the gist
  3. Removes inline SQL

### Feature Flag
```python
# config/settings.py
BI_GISTS_INTEGRATION_ENABLED = True  # Enable new drag-drop UI
```

## Phase 2 (Future)

### Additional Chart Types
- Pie Chart
- Area Chart
- KPI Card
- Data Table
- Scatter Plot
- Gauge

### Advanced Features
- Chart templates (pre-configured chart + SQL combos)
- Gist version pinning UI
- Live SQL editing in properties panel
- Chart duplication with same SQL
- Bulk operations (delete multiple, rearrange)

### Dashboard Features
- Global filters (apply to all charts using same column)
- Auto-refresh intervals
- Dashboard templates
- Export to PDF/PNG

## Implementation Checklist

### Phase 1 - Core ✓ Complete

**Backend**:
- [x] Update Chart model with gist reference (`GistDataSource`)
- [x] Add `attach-gist` endpoint with auto-configuration
- [x] Add `schema` endpoint with column categorization
- [x] Update execute endpoint for gist resolution
- [x] Auto-populate chart name from gist title
- [x] Auto-configure axes from query schema

**Frontend - Structure**:
- [x] Create sidebar components (`bi-sidebar.tsx`)
- [x] Create canvas with drop zones (`bi-canvas.tsx`)
- [x] Create properties panel sections (`chart-properties.tsx`)
- [x] Set up DnD context and providers (`dashboard-editor-context.tsx`)

**Frontend - Viz Palette**:
- [x] VizCard component with drag (`viz-palette.tsx`)
- [x] Bar chart card
- [x] Line chart card
- [x] Drag overlay for visualizations

**Frontend - SQL Palette**:
- [x] GistCard component with drag (`sql-palette.tsx`)
- [x] Search/filter functionality
- [x] Gist loading via API
- [x] Tag display

**Frontend - Chart Widget**:
- [x] Empty state (drop zone)
- [x] Pending state (needs config)
- [x] Configured state (rendering)
- [x] Error state
- [x] Gist drop handling with auto-execute

**Frontend - Properties Panel**:
- [x] Data source section
- [x] Axes mapping with column dropdowns
- [x] Appearance options (title, legend, stacked, smooth)
- [ ] Color pickers (Phase 2)

**Frontend - Chart Rendering**:
- [x] Bar chart option builder (`bar-option.ts`)
- [x] Line chart option builder (`line-option.ts`)
- [x] ECharts integration

### Phase 1 - Polish (Partial)

- [ ] Keyboard shortcuts
- [ ] Undo/redo support
- [x] Error handling and toasts
- [x] Loading states
- [ ] Responsive sidebar collapse
- [ ] Persist sidebar state
- [ ] Chart resize handles
- [ ] Accessibility (ARIA labels)

## Dependencies

### New npm Packages
```json
{
  "@dnd-kit/core": "^6.1.0",      // Already installed
  "@dnd-kit/sortable": "^8.0.0",  // Already installed
  "echarts": "^5.5.0",            // Already installed
  "echarts-for-react": "^3.0.2"   // Already installed
}
```

### Existing Reusable Components
- `Collapsible` from shadcn/ui
- `ScrollArea` for palettes
- `Input` for search
- `Badge` for tags
- `Tooltip` for hints
- `DropdownMenu` for chart actions

## Success Metrics

1. **Usability**: User can create a chart in < 60 seconds
2. **Discoverability**: SQL gists are easy to find and filter
3. **Performance**: Chart renders in < 500ms after config
4. **Reliability**: Zero data loss during drag operations
5. **Adoption**: 50% of new charts use gist integration
