# Wrangling Visual Pipeline Builder

## Overview

Transform the current Wrangling module from a form-based interface into a visual drag-and-drop pipeline builder. Data engineers will construct data transformation pipelines by dragging operation nodes onto a canvas and connecting them to form a visual workflow. The system generates executable Python/Polars code that can be run ad-hoc or saved as reusable jobs.

## Goals

1. **Visual Pipeline Design**: Drag-and-drop interface for building data transformation workflows
2. **Code Generation**: Produce clean, executable Python code using Polars
3. **Ad-hoc Execution**: Run pipelines immediately with live data preview
4. **Pipeline Persistence**: Save pipelines as reusable jobs with metadata
5. **Scheduler Integration**: Expose saved pipelines to the Workload Scheduler (Phase 2)

## Current State

The existing Wrangling module provides:
- Session-based state management with undo/redo (`core/polars_wrangling/session.py`)
- 50+ Polars operations organized by category (`models/wrangling.py`)
- Python code generation (`core/polars_wrangling/codegen.py`)
- Operation executor (`core/polars_wrangling/executor.py`)
- Basic form-based UI (`ui/src/components/wrangling/wrangling-tab.tsx`)

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                        Visual Pipeline Builder UI                           │
│  ┌─────────────────┐  ┌────────────────────────────────────┐  ┌──────────┐ │
│  │  Operation      │  │           Pipeline Canvas           │  │ Preview  │ │
│  │  Palette        │  │  ┌─────┐    ┌─────┐    ┌─────┐     │  │ Panel    │ │
│  │                 │  │  │ Src │───▶│ Op1 │───▶│ Op2 │───▶ │  │          │ │
│  │  ○ Filter       │  │  └─────┘    └─────┘    └─────┘     │  │ Schema   │ │
│  │  ○ Group By     │  │                                     │  │ Data     │ │
│  │  ○ Join         │  │                                     │  │ Stats    │ │
│  │  ○ Sort         │  │                                     │  │          │ │
│  │  ...            │  │                                     │  │          │ │
│  └─────────────────┘  └────────────────────────────────────┘  └──────────┘ │
│  ┌─────────────────────────────────────────────────────────────────────────┐ │
│  │                    Generated Code / Properties Panel                     │ │
│  └─────────────────────────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────────────────┘
```

## UI Components

### 1. Operation Palette (Left Panel)

Draggable operation nodes organized by category:

| Category | Operations |
|----------|------------|
| **Data Sources** | Source Table, Secondary Table (for joins) |
| **Selection & Filtering** | Filter, Select Columns, Head, Tail, Slice, Sample, Unique |
| **Column Operations** | Rename, Drop, Cast, Add Column, Reorder |
| **Sorting** | Sort, Top K |
| **Aggregations** | Group By, Pivot, Unpivot |
| **Joins** | Join (Inner/Left/Right/Outer/Semi/Anti), Concat |
| **String Operations** | Lower, Upper, Strip, Replace, Extract, Split, Contains, Concat |
| **DateTime** | Extract Component, Truncate, Offset |
| **Null Handling** | Fill Null, Drop Nulls |
| **Expressions** | When/Then (CASE), Window Function, Rolling, Arithmetic |
| **Output** | Save to Table, Export CSV |

### 2. Pipeline Canvas (Center Panel)

Interactive canvas for building pipelines:

- **Drag-and-Drop**: Drag operations from palette onto canvas
- **Node Connections**: Connect nodes via ports (output → input)
- **Node Types**:
  - **Source Node** (green): Starting point, table selection
  - **Operation Node** (blue): Transformation operations
  - **Join Node** (purple): Dual input for joining tables
  - **Output Node** (orange): Save/export destination
- **Node Configuration**: Click node to configure in properties panel
- **Visual Feedback**:
  - Node border color indicates state (valid/error/running)
  - Connection lines show data flow direction
  - Node badges show row count after execution

**Canvas Controls**:
- Zoom in/out (mouse wheel or toolbar)
- Pan (drag background)
- Auto-arrange (snap to grid)
- Mini-map for large pipelines
- Undo/Redo (Ctrl+Z, Ctrl+Y)

### 3. Preview Panel (Right Panel)

Live data preview showing:

- **Schema View**: Column names, types, nullable
- **Data Preview**: First N rows of current selection
- **Statistics**: Row count, null counts, unique values
- **Column Profiling**: Min/max/mean for numeric, cardinality for strings

Preview updates automatically when:
- Source table is selected
- Node configuration changes (with debounce)
- User clicks a node in the pipeline

### 4. Properties/Code Panel (Bottom Panel)

Tabs for:

1. **Properties**: Configuration form for selected node
2. **Generated Code**: Live Python code preview
3. **Validation**: Pipeline errors and warnings
4. **Execution Log**: Runtime output and timing

## Data Model

### Pipeline Definition

```typescript
interface Pipeline {
  id: string;
  name: string;
  description?: string;
  created_at: string;
  updated_at: string;
  created_by?: string;

  // Visual state
  canvas: {
    nodes: PipelineNode[];
    edges: PipelineEdge[];
    viewport: { x: number; y: number; zoom: number };
  };

  // Execution metadata
  source_tables: string[];         // Tables used in pipeline
  estimated_operations: number;    // Operation count
  last_run_at?: string;
  last_run_status?: 'success' | 'error' | 'running';
  last_run_duration_ms?: number;

  // Scheduler metadata (Phase 2)
  schedule_enabled?: boolean;
  schedule_cron?: string;
  schedule_next_run?: string;
}

interface PipelineNode {
  id: string;
  type: 'source' | 'operation' | 'join' | 'output';
  operation_type?: OperationType;  // From existing models/wrangling.py
  config: Record<string, any>;
  position: { x: number; y: number };

  // Visual state
  label?: string;
  collapsed?: boolean;
  validation_errors?: string[];
}

interface PipelineEdge {
  id: string;
  source_node_id: string;
  source_port: 'output' | 'output_left' | 'output_right';
  target_node_id: string;
  target_port: 'input' | 'input_left' | 'input_right';
}
```

### Database Schema (New Tables)

```sql
-- Saved pipelines
CREATE TABLE pipelines (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    description TEXT,
    canvas_json JSONB NOT NULL,
    source_tables TEXT[] NOT NULL,

    -- Metadata
    created_by VARCHAR(255),
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),

    -- Execution stats
    last_run_at TIMESTAMP,
    last_run_status VARCHAR(20),
    last_run_duration_ms INTEGER,
    total_runs INTEGER DEFAULT 0,
    successful_runs INTEGER DEFAULT 0,

    -- Scheduler (Phase 2)
    schedule_enabled BOOLEAN DEFAULT FALSE,
    schedule_cron VARCHAR(100),
    schedule_next_run TIMESTAMP
);

CREATE INDEX idx_pipelines_name ON pipelines(name);
CREATE INDEX idx_pipelines_created_by ON pipelines(created_by);
CREATE INDEX idx_pipelines_schedule ON pipelines(schedule_enabled, schedule_next_run);

-- Pipeline execution history
CREATE TABLE pipeline_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    pipeline_id UUID REFERENCES pipelines(id) ON DELETE CASCADE,
    started_at TIMESTAMP NOT NULL,
    completed_at TIMESTAMP,
    status VARCHAR(20) NOT NULL,  -- 'running', 'success', 'error', 'cancelled'
    triggered_by VARCHAR(50),      -- 'manual', 'scheduler', 'api'

    -- Results
    rows_processed INTEGER,
    rows_output INTEGER,
    output_table VARCHAR(255),
    error_message TEXT,

    -- Execution details
    execution_log TEXT,
    duration_ms INTEGER
);

CREATE INDEX idx_pipeline_runs_pipeline ON pipeline_runs(pipeline_id);
CREATE INDEX idx_pipeline_runs_status ON pipeline_runs(status);
```

## API Endpoints

### Pipeline Management

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/pipelines` | List all saved pipelines |
| `GET` | `/pipelines/{id}` | Get pipeline by ID |
| `POST` | `/pipelines` | Create new pipeline |
| `PUT` | `/pipelines/{id}` | Update pipeline |
| `DELETE` | `/pipelines/{id}` | Delete pipeline |
| `POST` | `/pipelines/{id}/clone` | Clone a pipeline |

### Pipeline Execution

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/pipelines/preview` | Preview pipeline execution (returns sample data) |
| `POST` | `/pipelines/validate` | Validate pipeline without executing |
| `POST` | `/pipelines/generate-code` | Generate Python code from pipeline |
| `POST` | `/pipelines/{id}/run` | Execute saved pipeline |
| `GET` | `/pipelines/{id}/runs` | Get execution history |
| `GET` | `/pipelines/{id}/runs/{run_id}` | Get specific run details |
| `POST` | `/pipelines/{id}/runs/{run_id}/cancel` | Cancel running execution |

### Request/Response Examples

**Create Pipeline**:
```json
POST /pipelines
{
  "name": "Clean Customer Data",
  "description": "Filter invalid records, normalize names",
  "canvas": {
    "nodes": [
      {
        "id": "source-1",
        "type": "source",
        "config": { "table": "sales.bronze.customers" },
        "position": { "x": 100, "y": 100 }
      },
      {
        "id": "filter-1",
        "type": "operation",
        "operation_type": "filter",
        "config": {
          "column": "email",
          "operator": "is_not_null"
        },
        "position": { "x": 300, "y": 100 }
      },
      {
        "id": "output-1",
        "type": "output",
        "config": {
          "table": "sales.silver.customers_clean",
          "mode": "overwrite"
        },
        "position": { "x": 500, "y": 100 }
      }
    ],
    "edges": [
      { "id": "e1", "source_node_id": "source-1", "source_port": "output", "target_node_id": "filter-1", "target_port": "input" },
      { "id": "e2", "source_node_id": "filter-1", "source_port": "output", "target_node_id": "output-1", "target_port": "input" }
    ],
    "viewport": { "x": 0, "y": 0, "zoom": 1 }
  }
}
```

**Preview Pipeline**:
```json
POST /pipelines/preview
{
  "canvas": { ... },
  "preview_node_id": "filter-1",  // Show output of this node
  "limit": 100
}

Response:
{
  "schema": [{"name": "email", "dtype": "string"}, ...],
  "data": { "email": [...], ... },
  "row_count": 1543,
  "execution_time_ms": 245,
  "node_stats": {
    "source-1": { "rows": 2000 },
    "filter-1": { "rows": 1543, "filtered": 457 }
  }
}
```

**Generate Code**:
```json
POST /pipelines/generate-code
{
  "canvas": { ... },
  "include_imports": true,
  "include_comments": true
}

Response:
{
  "code": "import polars as pl\n\n# Load source table\ndf = load_table('sales.bronze.customers')\n\n# Filter: Remove null emails\ndf = df.filter(pl.col('email').is_not_null())\n\n# Save to target table\nsave_table(df, 'sales.silver.customers_clean', mode='overwrite')\n"
}
```

## Implementation Phases

### Phase 1: Visual Canvas & Core Operations (Week 1-2)

1. **Canvas Infrastructure**
   - Integrate ReactFlow or similar library for node-based editor
   - Implement drag-and-drop from palette to canvas
   - Node connection logic with port validation
   - Canvas controls (zoom, pan, auto-layout)

2. **Operation Palette**
   - Categorized operation list with search
   - Drag handle for each operation type
   - Operation icons and descriptions

3. **Basic Nodes**
   - Source node (table selector)
   - Operation nodes for top 10 most-used operations:
     - Filter, Select, Sort, Group By, Rename, Drop, Cast, Fill Null, Head/Tail, Unique
   - Output node (save to table)

4. **Preview Integration**
   - Connect to existing `/polars/session/*` endpoints
   - Live preview on node click
   - Schema display in right panel

### Phase 2: Advanced Operations & Properties (Week 3)

1. **Remaining Operations**
   - Join nodes with dual inputs
   - String operations
   - DateTime operations
   - Window functions
   - Arithmetic expressions

2. **Properties Panel**
   - Dynamic form generation based on operation type
   - Validation with error messages
   - Column autocomplete from upstream schema

3. **Code Generation Panel**
   - Real-time code preview
   - Syntax highlighting
   - Copy to clipboard

### Phase 3: Persistence & Execution (Week 4)

1. **Pipeline CRUD**
   - Save/load pipelines to database
   - Pipeline list view with search
   - Clone and delete operations

2. **Execution Engine**
   - Execute full pipeline
   - Progress tracking
   - Error handling and reporting
   - Execution history

3. **Run History**
   - Execution logs
   - Duration and row counts
   - Error details

### Phase 4: Polish & Scheduler Integration (Week 5)

1. **UX Improvements**
   - Keyboard shortcuts
   - Undo/redo for canvas changes
   - Mini-map for large pipelines
   - Node grouping/collapsing

2. **Scheduler Hooks** (See `workload-scheduler.md`)
   - Enable scheduling for saved pipelines
   - Cron expression builder
   - Next run preview

## UI/UX Guidelines

### Node Design

```
┌──────────────────────────────┐
│ ⊕ Filter              ✕     │  <- Header with icon, name, close button
├──────────────────────────────┤
│ Column: email                │  <- Brief config summary
│ Operator: is not null        │
├──────────────────────────────┤
│ ○─────────────────────────○  │  <- Input port (left), Output port (right)
│ 1,543 rows                   │  <- Row count badge after execution
└──────────────────────────────┘
```

### Color Scheme

| Node Type | Color | Description |
|-----------|-------|-------------|
| Source | Green (#22c55e) | Data input nodes |
| Operation | Blue (#3b82f6) | Transformation nodes |
| Join | Purple (#8b5cf6) | Multi-input nodes |
| Output | Orange (#f97316) | Data output nodes |
| Error | Red (#ef4444) | Nodes with validation errors |

### Keyboard Shortcuts

| Shortcut | Action |
|----------|--------|
| `Ctrl+S` | Save pipeline |
| `Ctrl+Z` | Undo |
| `Ctrl+Y` | Redo |
| `Ctrl+Enter` | Run pipeline |
| `Delete` | Delete selected node |
| `Ctrl+D` | Duplicate selected node |
| `Ctrl+A` | Select all nodes |
| `Escape` | Deselect all |

## Dependencies

### Frontend

```json
{
  "@xyflow/react": "^12.0.0",    // ReactFlow for node-based editor
  "@radix-ui/react-context-menu": "^2.1.0",  // Right-click menus
  "prism-react-renderer": "^2.3.0",  // Code syntax highlighting
  "cron-parser": "^4.9.0"        // Cron expression parsing (Phase 4)
}
```

### Backend

No new Python dependencies required - existing Polars wrangling infrastructure is sufficient.

## Migration Path

The existing Wrangling UI continues to work during development. The visual pipeline builder will be:

1. Initially available via feature flag
2. Accessible from a "Visual Builder" toggle in the Wrangling tab
3. Eventually becomes the default view once stable

Existing session-based operations remain available for programmatic use.

## Success Metrics

1. **Adoption**: 50%+ of wrangling sessions use visual builder within 30 days
2. **Pipeline Complexity**: Average pipeline has 4+ operations
3. **Execution Success**: 95%+ pipeline executions complete without error
4. **Code Quality**: Generated code passes linting and runs without modification

## Open Questions

1. Should pipelines support branching (one source → multiple outputs)?
2. Should we support sub-pipelines (reusable pipeline fragments)?
3. How should we handle very large tables in preview (sampling strategy)?
4. Should generated code use functions or be flat script style?

## Related Documents

- `workload-scheduler.md` - Scheduler integration for running saved pipelines
- `CLAUDE.md` - Platform architecture overview
