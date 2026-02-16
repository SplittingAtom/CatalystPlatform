# Feature Spec: Inline Chart Builder for Query Results

**Issue**: #108
**Status**: Draft
**Author**: Claude
**Date**: 2026-02-16

---

## Summary

Add a Table/Chart toggle to the Query results pane. The current results table remains the default "Table" view. A new "Chart" view renders interactive ECharts visualizations (Line, Bar, Pie) with a right-side options panel for configuring axes, series, and appearance. Reuses the existing BI chart rendering infrastructure (`ChartRenderer`, option builders, themes).

---

## Motivation

Today, visualizing query results requires navigating to the BI/Insights module, creating a dashboard, configuring a chart, and wiring up the SQL. This breaks the exploratory workflow. An inline chart builder lets users toggle between tabular and visual representations without leaving the Query tool.

---

## UX Design

### Results Pane Layout

```
┌──────────────────────────────────────────────────────────────────────────┐
│  Results  (1,234 rows · 42ms)    [Table] [Chart]    [▼ Export] [─]      │
├──────────────────────────────────────────────────────────────────────────┤
│                                                                          │
│  ┌──────────────────────────────────────────┬──────────────────────────┐ │
│  │                                          │                          │ │
│  │                                          │  Chart Type              │ │
│  │                                          │  ○ Bar  ○ Line  ○ Pie   │ │
│  │                                          │                          │ │
│  │            CHART AREA                    │  X-Axis                  │ │
│  │          (fills remaining                │  [year         ▼]       │ │
│  │           available space)               │                          │ │
│  │                                          │  Y-Axis                  │ │
│  │                                          │  [home_runs    ▼]       │ │
│  │                                          │  [batting_avg  ▼] [x]   │ │
│  │                                          │  [+ Add Series]         │ │
│  │                                          │                          │ │
│  │                                          │  ── Appearance ──       │ │
│  │                                          │  ☑ Show Legend           │ │
│  │                                          │  ☑ Smooth Lines         │ │
│  │                                          │  ☐ Stacked              │ │
│  │                                          │                          │ │
│  └──────────────────────────────────────────┴──────────────────────────┘ │
└──────────────────────────────────────────────────────────────────────────┘
```

### Key UX Decisions

1. **Toggle location**: `Table | Chart` segmented control in the `ResultsPanel` card header, next to the existing row count / query time badges. Uses the same button style as the DuckDB/DataFusion backend toggle in the SQL editor.

2. **Default view**: Table. The toggle remembers the user's last selection per query tab (stored in `QueryTabState`).

3. **Options panel width**: Fixed 260px right sidebar within the results pane. Appears only in Chart view. Not separately resizable (the entire results pane already has a resize handle).

4. **Auto-suggestion**: When the user first switches to Chart view, the system inspects the result schema and applies heuristics:
   - If there is a date/timestamp column and a numeric column → **Line** chart, date on X, first numeric on Y.
   - If there are categorical (string) and numeric columns → **Bar** chart, first string on X, first numeric on Y.
   - If there is one string column and one numeric column with few distinct values (< 20) → **Pie** chart.
   - Fallback → **Bar** chart, first column on X, second column on Y.

5. **Large result sets**: If row count > 5,000, display a warning badge and aggregate client-side (take first 5,000 rows). A tooltip explains the limit.

6. **Chart interactions**: Tooltip on hover, zoom/pan via ECharts toolbox (for Line/Bar), legend toggle for multi-series.

7. **Export**: The existing Export dropdown gains a "PNG" option when in Chart view (uses `echarts.getDataURL()`).

---

## Component Architecture

### New Files

```
ui/src/components/query/
├── results-panel.tsx              # Modified: add Table/Chart toggle
├── chart-view.tsx                 # NEW: chart + options panel layout
├── chart-options-panel.tsx        # NEW: right sidebar with chart config
└── hooks/
    └── use-chart-config.ts        # NEW: chart config state + auto-suggest
```

### Component Hierarchy (Chart View active)

```
ResultsPanel
├── CardHeader (existing, modified)
│   ├── row count / query time badges
│   ├── [Table | Chart] toggle          ← NEW
│   └── Export dropdown (gains PNG)
│
├── [viewMode === "table"]
│   └── <table> ... (existing, unchanged)
│
└── [viewMode === "chart"]
    └── <ChartView>                      ← NEW
        ├── <ChartRenderer />            ← REUSED from bi/charts
        │     (type, data, schema, config)
        └── <ChartOptionsPanel />        ← NEW
              ├── Chart type selector (Bar / Line / Pie)
              ├── X-Axis field dropdown
              ├── Y-Axis field dropdown(s) + add series
              └── Appearance toggles
```

### Reused BI Components

| Component | From | Purpose |
|-----------|------|---------|
| `ChartRenderer` | `components/bi/charts/chart-renderer.tsx` | ECharts rendering engine |
| `buildChartOptions` | `components/bi/charts/option-builders/index.ts` | Option builder registry |
| `buildBarOption` | `option-builders/bar-option.ts` | Bar chart config |
| `buildLineOption` | `option-builders/line-option.ts` | Line/Area chart config |
| `buildPieOption` | `option-builders/pie-option.ts` | Pie/Donut chart config |
| `getThemeOptions` | `lib/echarts/themes.ts` | Theme-aware colors |

No modifications to any BI components. The Query chart view is a consumer only.

---

## Data Flow

```
1. User executes SQL query
   └── result: { schema, data, row_count }   (existing, unchanged)

2. User clicks "Chart" toggle
   └── useChartConfig(result.schema, result.data)
       ├── classifyColumns(schema) → { numeric[], categorical[], date[] }
       ├── suggestDefaults(classified) → { chartType, xAxis, yAxis[] }
       └── returns { config, setChartType, setXAxis, addYSeries, ... }

3. ChartView receives config + data
   ├── Converts config → ChartConfig (bi.ts interface)
   ├── Passes to ChartRenderer
   └── ChartRenderer calls buildChartOptions → ECharts renders

4. User changes options in ChartOptionsPanel
   └── Updates config via useChartConfig setters → ChartRenderer re-renders
```

### Column Classification

```typescript
interface ClassifiedColumns {
  numeric: string[];     // long, int, float, double, decimal
  categorical: string[]; // string, boolean
  date: string[];        // date, timestamp, timestamptz
}
```

The schema from the query result already provides `{ name, type }` for each column.

---

## State Management

### Per-Tab Persistence

Add to `QueryTabState` in `query-tab-types.ts`:

```typescript
interface QueryTabState {
  // ... existing fields ...
  chartConfig?: {
    viewMode: "table" | "chart";
    chartType: "bar" | "line" | "pie";
    xAxis: string | null;
    yAxis: string[];
    showLegend: boolean;
    smooth: boolean;
    stacked: boolean;
  };
}
```

This persists the user's chart configuration when switching tabs. The `viewMode` also persists so the user returns to Chart view if that's what they had open.

### Hook: `useChartConfig`

```typescript
function useChartConfig(
  schema: Array<{ name: string; type: string }>,
  data: Record<string, unknown[]>,
  savedConfig?: QueryTabState["chartConfig"]
): {
  config: ChartConfig;           // Ready for ChartRenderer
  chartType: "bar" | "line" | "pie";
  xAxis: string | null;
  yAxis: string[];
  showLegend: boolean;
  smooth: boolean;
  stacked: boolean;
  classified: ClassifiedColumns;
  setChartType: (type: "bar" | "line" | "pie") => void;
  setXAxis: (field: string) => void;
  addYSeries: (field: string) => void;
  removeYSeries: (field: string) => void;
  setShowLegend: (v: boolean) => void;
  setSmooth: (v: boolean) => void;
  setStacked: (v: boolean) => void;
  toSerializable: () => QueryTabState["chartConfig"];
}
```

---

## Chart Type Behavior

### Bar Chart
- X-Axis: categorical or date field (dropdown shows all columns, categoricals first)
- Y-Axis: one or more numeric fields (multi-series grouped bars)
- Options: Stacked toggle, Show Legend toggle
- Uses `buildBarOption` from BI

### Line Chart
- X-Axis: date or categorical field (dates sorted automatically)
- Y-Axis: one or more numeric fields (multi-series lines)
- Options: Smooth Lines toggle, Stacked (area fill) toggle, Show Legend toggle
- Uses `buildLineOption` from BI (with `isArea=true` when stacked)

### Pie Chart
- X-Axis label mapped to the "name" field (categorical)
- Y-Axis value mapped to the "value" field (single numeric)
- Multi-series not applicable (Y-Axis limited to 1)
- Options: Show Legend toggle
- Uses `buildPieOption` from BI

---

## Options Panel Design

The `ChartOptionsPanel` is a 260px-wide scrollable sidebar with sections:

### 1. Chart Type (always visible)

Three icon buttons in a row (radio-style):
- `BarChart3` icon → Bar
- `LineChart` icon → Line
- `PieChart` icon → Pie

Active type has `bg-primary text-primary-foreground`. Inactive has `bg-muted`.

### 2. Data Mapping (always visible)

**X-Axis** (all chart types):
- Label: "X-Axis" (or "Category" for Pie)
- Dropdown with all columns, grouped by type (Date, Categorical, Numeric)
- Selected column shown with its type badge

**Y-Axis** (Bar, Line):
- Label: "Y-Axis"
- List of selected numeric fields, each with an `[x]` remove button
- `[+ Add Series]` button opens a dropdown of unselected numeric columns
- At least one Y-axis field required

**Value** (Pie only):
- Label: "Value"
- Single dropdown of numeric columns

### 3. Appearance (collapsible, open by default)

| Option | Chart Types | Control |
|--------|------------|---------|
| Show Legend | All | Switch |
| Smooth Lines | Line | Switch |
| Stacked | Bar, Line | Switch |

---

## Phase 1 Scope (This Implementation)

- Table/Chart toggle in results header
- Chart types: Bar, Line, Pie
- Options panel with data mapping + appearance
- Auto-suggestion on first switch
- Per-tab config persistence via `QueryTabState`
- PNG export via ECharts
- Works with both DuckDB and DataFusion results
- 5,000-row client-side limit with warning

## Phase 2: Future Enhancements

### Additional Chart Types
- Scatter, Area, Donut, Heatmap (already have BI builders)
- Funnel, Radar, Waterfall (already have BI builders)

### Chart Gists (New Gist Type)

Save a chart configuration + its SQL query as a reusable YAML gist.

**New gist language**: `chart` (YAML content)

#### YAML Schema

```yaml
# chart gist schema v1
version: 1
name: "Home Runs by Year"
description: "Annual home run totals for the MLB"

query:
  sql: |
    SELECT year, SUM(home_runs) as total_hr, AVG(batting_avg) as avg_ba
    FROM baseball.mlb.batting
    GROUP BY year
    ORDER BY year
  backend: rest          # "rest" (DuckDB) or "rust" (DataFusion)

chart:
  type: bar              # bar | line | pie (future: scatter, area, etc.)
  x_axis: year
  y_axis:
    - total_hr
    - avg_ba
  show_legend: true
  stacked: false
  smooth: false
```

#### Implementation Requirements

**Backend changes**:
1. Add `chart` to `gist_language` enum (`ALTER TYPE gist_language ADD VALUE 'chart'`)
2. Add `chart` to `GistLanguage` Python enum in `models/gists.py`

**Frontend changes**:
1. Add `"chart"` to `GistLanguage` type and `LANGUAGE_LABELS` in `ui/src/types/gists.ts`
2. Add YAML language extension for `chart` gists in `gist-code-editor.tsx`
3. Add "Save as Chart Gist" button in `ChartOptionsPanel` footer
4. Add `SaveChartGistDialog` component (pre-fills YAML from current SQL + chart config)
5. Add a Chart Gists palette in the Query right panel (alongside History / Saved Queries)
   - Clicking a chart gist loads the SQL into the editor AND applies the chart config
6. Add chart gist rendering in `gist-detail.tsx` (parse YAML, render a preview chart)

#### Chart Gist UX Flow

```
1. User writes and runs a SQL query
2. Switches to Chart view, configures axes
3. Clicks "Save as Chart" in the options panel
4. Dialog appears:
   ├── Title (pre-filled from tab name)
   ├── Description (optional)
   ├── Tags (pre-filled: "chart", folder tag if applicable)
   ├── Visibility (Private/Group/Public)
   └── YAML preview (read-only, generated from current state)
5. Saves as a gist with language="chart"

Loading a chart gist:
1. User opens Saved Queries panel → "Charts" tab
2. Clicks a chart gist
3. SQL loads into editor, auto-executes
4. Chart view activates with saved configuration
```

### Other Future Enhancements
- Aggregation controls (SUM, AVG, COUNT, MIN, MAX) with GROUP BY
- Color-by / group-by column
- Sort order and Top N limit
- Fullscreen chart mode
- Click-to-filter (click bar → filter table view)
- "Send to Insights" button (creates a BI dashboard chart from current config)

---

## Technical Notes

### ECharts Bundle

The tree-shaken ECharts setup in `lib/echarts/index.ts` already registers `BarChart`, `LineChart`, and `PieChart` components. No additional chart registrations needed for Phase 1.

### Data Format Compatibility

Both the Query results and the BI `ChartRenderer` use the same columnar format:

```typescript
// Query result
{ schema: [{ name, type }], data: Record<string, unknown[]> }

// ChartRenderer props
{ schema: Array<{ name, type }>, data: Record<string, unknown[]> }
```

This means query results can be passed directly to `ChartRenderer` with zero transformation.

### Theme Consistency

`ChartRenderer` already calls `getThemeOptions(resolvedTheme)` internally, so charts in the Query pane automatically match the app's Light/Dark/Tokyo Night theme.

### Performance

- `ChartRenderer` uses `ResizeObserver` for responsive sizing — works within the resizable results pane.
- ECharts is initialized once per mount; option updates use `setOption` with merge.
- The 5,000-row limit prevents browser lag with large datasets.

---

## Files Changed (Phase 1)

| File | Change |
|------|--------|
| `ui/src/components/query/results-panel.tsx` | Add Table/Chart toggle, conditional rendering |
| `ui/src/components/query/chart-view.tsx` | **New** — chart + options panel layout |
| `ui/src/components/query/chart-options-panel.tsx` | **New** — right sidebar config UI |
| `ui/src/components/query/hooks/use-chart-config.ts` | **New** — chart config state + auto-suggest |
| `ui/src/components/query/query-tab-types.ts` | Add `chartConfig` to `QueryTabState` |
| `ui/src/components/query/sql-editor.tsx` | Pass chart config to/from ResultsPanel, snapshot on tab switch |

No changes to any BI module files. No backend changes for Phase 1.

---

## Test Plan

- [ ] Toggle between Table and Chart view preserves data
- [ ] Auto-suggestion selects reasonable defaults for various schemas
- [ ] Bar chart renders with single and multiple Y-axis series
- [ ] Line chart renders with smooth/stacked options
- [ ] Pie chart renders with categorical + numeric columns
- [ ] Changing chart type resets incompatible options (e.g., Pie clears multi-series)
- [ ] Options panel dropdowns show correct columns by type
- [ ] Chart re-renders on option changes without flicker
- [ ] PNG export captures the current chart
- [ ] Config persists across tab switches (stored in QueryTabState)
- [ ] New query results reset chart config (auto-suggest re-runs)
- [ ] Results with > 5,000 rows show truncation warning
- [ ] Works with DuckDB and DataFusion backends
- [ ] Light, Dark, and Tokyo Night themes render correctly
- [ ] Collapsed results pane hides both Table and Chart views
- [ ] Empty results show appropriate message in Chart view
