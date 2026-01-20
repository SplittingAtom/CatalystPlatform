# Interactive Notebook Module Specification

## Overview

The Interactive Notebook Module extends the Catalyst Data Platform with a Python notebook interface, enabling users to write and execute Python code interactively with direct access to Iceberg tables. It serves as a bridge between visual tools (Wrangling, Query, BI) and code-first workflows.

### Goals

1. **Interactive Code Execution**: Execute Python code in an interactive notebook environment
2. **Data Platform Integration**: Direct access to Iceberg tables via Polars and DuckDB
3. **Module Integration**: Receive code from Wrangling, Query, and BI modules
4. **Persistent Storage**: Save notebooks in container volumes for durability
5. **Code Generation Bridge**: Test and iterate on generated code from visual tools

### Non-Goals

- Full Jupyter compatibility (simplified notebook format)
- Multi-user collaboration features (single-user for Phase 1)
- Remote kernel execution (local container only)
- GPU/CUDA support (CPU-only for initial release)
- Package management UI (use pre-installed packages)

---

## User Stories

### Notebook Creator

| ID | Story | Priority |
|----|-------|----------|
| UN-1 | As a data engineer, I want to create a new notebook to explore data with Python code | Must Have |
| UN-2 | As a data engineer, I want to execute code cells and see output inline | Must Have |
| UN-3 | As a data engineer, I want to save and load notebooks from persistent storage | Must Have |
| UN-4 | As a data engineer, I want to import Iceberg tables directly into my notebook | Must Have |
| UN-5 | As a data engineer, I want markdown cells for documentation | Should Have |
| UN-6 | As a data engineer, I want to interrupt long-running cells | Should Have |
| UN-7 | As a data engineer, I want autocomplete for Python code | Should Have |
| UN-8 | As a data engineer, I want to export my notebook as a Python script | Could Have |

### Integration User

| ID | Story | Priority |
|----|-------|----------|
| UI-1 | As a wrangling user, I want to send generated Polars code to a notebook for testing | Must Have |
| UI-2 | As a query user, I want to open SQL results in a notebook for further analysis | Should Have |
| UI-3 | As a BI user, I want to explore chart data in a notebook | Should Have |
| UI-4 | As a user, I want notebooks to auto-populate with the source table context | Must Have |

---

## Architecture

### System Context

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              Catalyst Platform                               │
├─────────────────────────────────────────────────────────────────────────────┤
│  ┌─────────┐ ┌───────────┐ ┌───────────┐ ┌─────────┐ ┌────────┐ ┌────────┐ │
│  │ Catalog │ │ Ingestion │ │ Wrangling │ │  Query  │ │   BI   │ │Notebook│ │
│  └─────────┘ └───────────┘ └─────┬─────┘ └────┬────┘ └───┬────┘ └────────┘ │
│                                  │            │          │           ▲      │
│                                  └────────────┴──────────┴───────────┘      │
│                                         "Send to Notebook"                   │
│                                                                              │
│  ┌───────────────────────────────────────────────────────────────────────┐  │
│  │                         IPython Kernel Container                       │  │
│  │              (Polars, DuckDB, PyArrow, Matplotlib, etc.)              │  │
│  └───────────────────────────────────────────────────────────────────────┘  │
│                                      │                                      │
│  ┌───────────────────────────────────┴───────────────────────────────────┐  │
│  │                    Data Layer (Iceberg + S3)                          │  │
│  └───────────────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Component Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         Notebook Module (Frontend)                           │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  ┌──────────────────┐    ┌──────────────────┐    ┌──────────────────┐      │
│  │  Notebook List   │    │  Notebook Editor │    │  Output Display  │      │
│  │                  │    │                  │    │                  │      │
│  │  - File browser  │    │  - Cell list     │    │  - Text/HTML     │      │
│  │  - New/Delete    │    │  - Code editor   │    │  - Tables        │      │
│  │  - Folders       │    │  - Markdown      │    │  - Charts        │      │
│  └──────────────────┘    └──────────────────┘    └──────────────────┘      │
│           │                       │                       │                 │
│           └───────────────────────┼───────────────────────┘                 │
│                                   │                                         │
│  ┌────────────────────────────────┴────────────────────────────────────┐   │
│  │                         Cell Components                              │   │
│  │  ┌─────────┐ ┌─────────┐ ┌─────────┐ ┌─────────┐ ┌─────────┐       │   │
│  │  │  Code   │ │Markdown │ │  Table  │ │  Chart  │ │  Error  │  ...  │   │
│  │  │  Cell   │ │  Cell   │ │ Output  │ │ Output  │ │ Output  │       │   │
│  │  └─────────┘ └─────────┘ └─────────┘ └─────────┘ └─────────┘       │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                   │                                         │
│  ┌────────────────────────────────┴────────────────────────────────────┐   │
│  │                      Toolbar & Actions                               │   │
│  │  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐     │   │
│  │  │  Run / Stop     │  │  Add Cell       │  │  Kernel Status  │     │   │
│  │  └─────────────────┘  └─────────────────┘  └─────────────────┘     │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                              │
└─────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      ▼ WebSocket
┌─────────────────────────────────────────────────────────────────────────────┐
│                         Notebook Module (Backend)                            │
├─────────────────────────────────────────────────────────────────────────────┤
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐             │
│  │  File API       │  │  Kernel API     │  │ Integration API │             │
│  │                 │  │                 │  │                 │             │
│  │  CRUD notebooks │  │  Execute code   │  │  Send to NB     │             │
│  │  List/Search    │  │  Interrupt      │  │  Create from    │             │
│  │  Folders        │  │  Restart        │  │  template       │             │
│  └─────────────────┘  └─────────────────┘  └─────────────────┘             │
│           │                    │                    │                       │
│           └────────────────────┼────────────────────┘                       │
│                                ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                  Jupyter Kernel Manager (jupyter_client)             │   │
│  │  ┌─────────────────────────────────────────────────────────────┐    │   │
│  │  │                    ZMQ Channels                              │    │   │
│  │  │  ┌─────────┐ ┌─────────┐ ┌─────────┐ ┌─────────┐           │    │   │
│  │  │  │  Shell  │ │  IOPub  │ │  Stdin  │ │ Control │           │    │   │
│  │  │  │(execute)│ │(outputs)│ │ (input) │ │(signals)│           │    │   │
│  │  │  └─────────┘ └─────────┘ └─────────┘ └─────────┘           │    │   │
│  │  └─────────────────────────────────────────────────────────────┘    │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                │                                            │
│                                ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                    ipykernel (Python subprocess)                     │   │
│  │      polars • duckdb • pyarrow • matplotlib • pandas • numpy        │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                │                                            │
│                                ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                    Container Volume (/data/notebooks)                │   │
│  │  notebooks/                                                          │   │
│  │  ├── wrangling/                                                      │   │
│  │  │   └── batting_analysis.ipynb                                      │   │
│  │  ├── analysis/                                                       │   │
│  │  │   └── sales_report.ipynb                                          │   │
│  │  └── exploration/                                                    │   │
│  │      └── new_dataset.ipynb                                           │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Frontend Component Hierarchy

```
notebook-tab.tsx (Main Notebook Tab)
├── notebook-sidebar.tsx (File browser)
│   ├── folder-tree.tsx (Folder navigation)
│   ├── notebook-list.tsx (Notebook cards)
│   └── new-notebook-dialog.tsx (Create notebook modal)
│
├── notebook-editor.tsx (Main editor area)
│   ├── notebook-toolbar.tsx (Run, Stop, Add Cell, Kernel status)
│   ├── cell-list.tsx (Sortable cell container)
│   │   ├── code-cell.tsx (Python code cell)
│   │   │   ├── cell-toolbar.tsx (Run, Delete, Move up/down)
│   │   │   ├── code-editor.tsx (CodeMirror with Python)
│   │   │   └── cell-output.tsx (Output renderer)
│   │   │       ├── text-output.tsx
│   │   │       ├── table-output.tsx (DataFrames)
│   │   │       ├── chart-output.tsx (Matplotlib/ECharts)
│   │   │       ├── html-output.tsx (Rich HTML)
│   │   │       └── error-output.tsx (Tracebacks)
│   │   └── markdown-cell.tsx (Documentation cell)
│   │       ├── markdown-editor.tsx (Edit mode)
│   │       └── markdown-preview.tsx (Rendered view)
│   └── add-cell-button.tsx (+ Code / + Markdown)
│
└── kernel-status.tsx (Connection indicator)
```

---

## UI/UX Design

### Header Integration

The Notebook tab will be added to the Workload Bar:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ [Menu] │ Catalog │ Ingestion │ Wrangling │ Query │ BI │ Notebook │ │ Logs │ ● │ ☀ │
│        └─────────────────────────────────────────────────────────┘ └──────┘ └───┘└───┘
│                           Workload Bar                             System  Status Theme
└─────────────────────────────────────────────────────────────────────────────┘
```

### Notebook List View

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  Notebooks                                              [+ New Notebook]    │
├─────────────────┬───────────────────────────────────────────────────────────┤
│  📁 Folders     │                                                           │
│  ├── wrangling  │  ┌─────────────────────────────────────────────────────┐  │
│  ├── analysis   │  │  📓 batting_analysis.ipynb                          │  │
│  └── exploration│  │  Last modified: 2h ago  │  12 cells  │  5.2 KB      │  │
│                 │  └─────────────────────────────────────────────────────┘  │
│  ─────────────  │                                                           │
│  Recent         │  ┌─────────────────────────────────────────────────────┐  │
│                 │  │  📓 sales_exploration.ipynb                         │  │
│  batting_ana... │  │  Last modified: 1d ago  │  8 cells   │  3.1 KB      │  │
│  sales_explo... │  └─────────────────────────────────────────────────────┘  │
│                 │                                                           │
└─────────────────┴───────────────────────────────────────────────────────────┘
```

### Notebook Editor

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  ← Back │ batting_analysis.ipynb        [▶ Run All] [⏹ Stop] [↻ Restart]   │
│         │                                            Kernel: ● Connected    │
├─────────────────────────────────────────────────────────────────────────────┤
│  [+ Code] [+ Markdown]                                                      │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  ┌─ In [1]: ─────────────────────────────────────────────────────────────┐  │
│  │  import polars as pl                                                   │  │
│  │  from catalyst import load_table                                       │  │
│  │                                                                        │  │
│  │  df = load_table("baseball.bronze.batting")                            │  │
│  │  df.head()                                                             │  │
│  └────────────────────────────────────────────────────────────────────────┘  │
│                                                                              │
│  ┌─ Out [1]: ────────────────────────────────────────────────────────────┐  │
│  │  ┌─────────────┬──────────┬─────────┬─────────┬─────────────────────┐ │  │
│  │  │ player_id   │ year_id  │ team_id │ games   │ at_bats            │ │  │
│  │  ├─────────────┼──────────┼─────────┼─────────┼─────────────────────┤ │  │
│  │  │ abercda01   │ 1871     │ TRO     │ 1       │ 4                  │ │  │
│  │  │ addybo01    │ 1871     │ RC1     │ 25      │ 118                │ │  │
│  │  │ allisar01   │ 1871     │ CL1     │ 29      │ 137                │ │  │
│  │  └─────────────┴──────────┴─────────┴─────────┴─────────────────────┘ │  │
│  │  shape: (5, 22)                                                        │  │
│  └────────────────────────────────────────────────────────────────────────┘  │
│                                                                              │
│  ┌─ In [2]: ─────────────────────────────────────────────────────────────┐  │
│  │  # Filter to modern era and calculate statistics                       │  │
│  │  modern = df.filter(pl.col("year_id") >= 2000)                         │  │
│  │  modern.group_by("team_id").agg([                                      │  │
│  │      pl.col("home_runs").sum().alias("total_hr"),                      │  │
│  │      pl.col("games").sum().alias("total_games")                        │  │
│  │  ]).sort("total_hr", descending=True).head(10)                         │  │
│  └────────────────────────────────────────────────────────────────────────┘  │
│                                                                              │
│  ┌─ Out [2]: ────────────────────────────────────────────────────────────┐  │
│  │  ┌──────────┬──────────┬─────────────┐                                │  │
│  │  │ team_id  │ total_hr │ total_games │                                │  │
│  │  ├──────────┼──────────┼─────────────┤                                │  │
│  │  │ NYA      │ 4521     │ 28934       │                                │  │
│  │  │ BOS      │ 4312     │ 28521       │                                │  │
│  │  │ ...      │ ...      │ ...         │                                │  │
│  │  └──────────┴──────────┴─────────────┘                                │  │
│  └────────────────────────────────────────────────────────────────────────┘  │
│                                                                              │
│  ┌─ Markdown ────────────────────────────────────────────────────────────┐  │
│  │  ## Analysis Summary                                                   │  │
│  │  The New York Yankees lead in total home runs since 2000...           │  │
│  └────────────────────────────────────────────────────────────────────────┘  │
│                                                                              │
│  [+ Code] [+ Markdown]                                                      │
│                                                                              │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Module Integration - "Send to Notebook" Flow

```
┌─ Wrangling Tab ─────────────────────────────────────────────────────────────┐
│                                                                              │
│  Code Generation Panel                                                       │
│  ┌────────────────────────────────────────────────────────────────────────┐ │
│  │  import polars as pl                                                    │ │
│  │  df = load_table("baseball.bronze.batting")                             │ │
│  │  df = df.filter(pl.col("year_id") >= 2000)                              │ │
│  │  df = df.group_by("team_id").agg(pl.col("home_runs").sum())             │ │
│  └────────────────────────────────────────────────────────────────────────┘ │
│                                                                              │
│  [📋 Copy]  [📓 Send to Notebook]  [💾 Save]                                │
│                                                                              │
└─────────────────────────────────────────────────────────────────────────────┘
                    │
                    ▼ Click "Send to Notebook"
┌─ Dialog ────────────────────────────────────────────────────────────────────┐
│                                                                              │
│  Send Code to Notebook                                                       │
│  ─────────────────────                                                       │
│                                                                              │
│  ○ Create new notebook                                                       │
│    Name: [batting_analysis____________]                                      │
│    Folder: [wrangling ▾]                                                     │
│                                                                              │
│  ○ Add to existing notebook                                                  │
│    Select: [sales_exploration.ipynb ▾]                                       │
│                                                                              │
│  ☑ Include table context (auto-import)                                       │
│  ☑ Open notebook after sending                                               │
│                                                                              │
│                                        [Cancel]  [Send to Notebook]          │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## Data Model

### Notebook File Format

Notebooks are stored as JSON files (`.ipynb`) with a simplified structure:

```json
{
  "version": "1.0",
  "metadata": {
    "name": "batting_analysis",
    "created_at": "2026-01-19T10:00:00Z",
    "updated_at": "2026-01-19T12:30:00Z",
    "source_module": "wrangling",
    "source_table": "baseball.bronze.batting"
  },
  "cells": [
    {
      "id": "cell-001",
      "type": "code",
      "source": "import polars as pl\nfrom catalyst import load_table\n\ndf = load_table(\"baseball.bronze.batting\")",
      "execution_count": 1,
      "outputs": [
        {
          "type": "execute_result",
          "data": {
            "text/plain": "shape: (5, 22)"
          }
        }
      ]
    },
    {
      "id": "cell-002",
      "type": "markdown",
      "source": "## Analysis\n\nThis notebook explores batting statistics..."
    }
  ]
}
```

### TypeScript Interfaces

```typescript
// types/notebook.ts

export interface Notebook {
  version: string;
  metadata: NotebookMetadata;
  cells: Cell[];
}

export interface NotebookMetadata {
  name: string;
  createdAt: string;
  updatedAt: string;
  sourceModule?: 'wrangling' | 'query' | 'bi';
  sourceTable?: string;
  tags?: string[];
}

export interface Cell {
  id: string;
  type: 'code' | 'markdown';
  source: string;
  executionCount?: number;
  outputs?: CellOutput[];
}

export type CellOutput =
  | ExecuteResultOutput
  | StreamOutput
  | ErrorOutput
  | DisplayDataOutput;

export interface ExecuteResultOutput {
  type: 'execute_result';
  executionCount: number;
  data: OutputData;
}

export interface StreamOutput {
  type: 'stream';
  name: 'stdout' | 'stderr';
  text: string;
}

export interface ErrorOutput {
  type: 'error';
  ename: string;
  evalue: string;
  traceback: string[];
}

export interface DisplayDataOutput {
  type: 'display_data';
  data: OutputData;
}

export interface OutputData {
  'text/plain'?: string;
  'text/html'?: string;
  'application/json'?: unknown;
  'image/png'?: string;  // base64 encoded
  'image/svg+xml'?: string;
}

// File listing types
export interface NotebookFile {
  path: string;
  name: string;
  size: number;
  modifiedAt: string;
  cellCount: number;
}

export interface NotebookFolder {
  path: string;
  name: string;
  children: (NotebookFile | NotebookFolder)[];
}

// Kernel types
export interface KernelStatus {
  state: 'idle' | 'busy' | 'starting' | 'error' | 'disconnected';
  executionCount: number;
  lastActivity: string;
}

export interface ExecuteRequest {
  cellId: string;
  code: string;
}

export interface ExecuteResponse {
  cellId: string;
  executionCount: number;
  outputs: CellOutput[];
  status: 'ok' | 'error';
  duration: number;
}

// Integration types
export interface SendToNotebookRequest {
  code: string;
  sourceModule: 'wrangling' | 'query' | 'bi';
  sourceTable?: string;
  notebookPath?: string;  // If adding to existing
  newNotebook?: {
    name: string;
    folder: string;
  };
  includeContext?: boolean;
  openAfter?: boolean;
}
```

### Pydantic Models (Backend)

```python
# models/notebook.py
from pydantic import BaseModel, Field
from typing import Optional, Literal
from datetime import datetime

class NotebookMetadata(BaseModel):
    name: str
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    source_module: Optional[Literal["wrangling", "query", "bi"]] = None
    source_table: Optional[str] = None
    tags: list[str] = []

class OutputData(BaseModel):
    text_plain: Optional[str] = Field(None, alias="text/plain")
    text_html: Optional[str] = Field(None, alias="text/html")
    application_json: Optional[dict] = Field(None, alias="application/json")
    image_png: Optional[str] = Field(None, alias="image/png")
    image_svg: Optional[str] = Field(None, alias="image/svg+xml")

class CellOutput(BaseModel):
    type: Literal["execute_result", "stream", "error", "display_data"]
    execution_count: Optional[int] = None
    name: Optional[Literal["stdout", "stderr"]] = None
    text: Optional[str] = None
    ename: Optional[str] = None
    evalue: Optional[str] = None
    traceback: Optional[list[str]] = None
    data: Optional[OutputData] = None

class Cell(BaseModel):
    id: str
    type: Literal["code", "markdown"]
    source: str
    execution_count: Optional[int] = None
    outputs: list[CellOutput] = []

class Notebook(BaseModel):
    version: str = "1.0"
    metadata: NotebookMetadata
    cells: list[Cell] = []

class ExecuteRequest(BaseModel):
    cell_id: str
    code: str

class SendToNotebookRequest(BaseModel):
    code: str
    source_module: Literal["wrangling", "query", "bi"]
    source_table: Optional[str] = None
    notebook_path: Optional[str] = None
    new_notebook: Optional[dict] = None  # {name, folder}
    include_context: bool = True
    open_after: bool = True
```

---

## API Endpoints

### File Management

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/notebook/files` | List all notebooks and folders |
| GET | `/notebook/files/{path}` | Get notebook content |
| POST | `/notebook/files` | Create new notebook |
| PUT | `/notebook/files/{path}` | Save notebook |
| DELETE | `/notebook/files/{path}` | Delete notebook |
| POST | `/notebook/files/{path}/rename` | Rename notebook |
| POST | `/notebook/folders` | Create folder |

### Kernel Operations

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/notebook/kernel/status` | Get kernel status |
| POST | `/notebook/kernel/execute` | Execute code cell |
| POST | `/notebook/kernel/interrupt` | Interrupt execution |
| POST | `/notebook/kernel/restart` | Restart kernel |
| GET | `/notebook/kernel/complete` | Get code completions |
| WebSocket | `/notebook/kernel/ws` | Real-time execution stream |

### Module Integration

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/notebook/send` | Send code from another module |
| GET | `/notebook/templates` | List code templates |
| GET | `/notebook/templates/{name}` | Get template content |

---

## Integration Points

### Wrangling Module Integration

The Wrangling module's code generation panel will add a "Send to Notebook" button:

```typescript
// In wrangling-tab.tsx or code-gen-panel.tsx
import { sendToNotebook } from '@/lib/notebook-api';

const handleSendToNotebook = async () => {
  const result = await sendToNotebook({
    code: generatedCode,
    sourceModule: 'wrangling',
    sourceTable: sourceTable,
    includeContext: true,
    openAfter: true,
  });

  if (result.notebookPath) {
    // Switch to Notebook tab with this notebook open
    setActiveTab('notebook');
    setOpenNotebook(result.notebookPath);
  }
};
```

### Query Module Integration

The Query results panel can send data to notebook for further analysis:

```typescript
// In results-panel.tsx
const handleOpenInNotebook = async () => {
  const code = `
# Query result from Catalyst
sql = """
${currentQuery}
"""

import polars as pl
from catalyst import query_sql

df = query_sql(sql)
df.head(20)
`;

  await sendToNotebook({
    code,
    sourceModule: 'query',
    includeContext: false,
    openAfter: true,
  });
};
```

### Context Templates

When `includeContext: true`, prepend standard imports:

```python
# Auto-generated context for Catalyst notebooks
import polars as pl
import pyarrow as pa
from catalyst import load_table, query_sql, save_table

# Source: wrangling module
# Table: baseball.bronze.batting

df = load_table("baseball.bronze.batting")

# --- Your code below ---
```

---

## Docker Configuration

### Container Setup

```yaml
# docker/docker-compose.yml (addition)
services:
  # ... existing services ...

  notebook-kernel:
    build:
      context: .
      dockerfile: docker/notebook/Dockerfile
    container_name: catalyst-notebook-kernel
    volumes:
      - notebook-data:/data/notebooks
      - ./api:/app/api:ro  # Read-only access to catalyst module
    environment:
      - CATALYST_S3_ENDPOINT=${S3_ENDPOINT}
      - CATALYST_S3_ACCESS_KEY=${S3_ACCESS_KEY}
      - CATALYST_S3_SECRET_KEY=${S3_SECRET_KEY}
      - CATALYST_S3_BUCKET=${S3_BUCKET}
      - CATALYST_CATALOG_NAME=${CATALOG_NAME}
    ports:
      - "8888:8888"  # Kernel ZMQ port
    networks:
      - catalyst-network
    restart: unless-stopped
    deploy:
      resources:
        limits:
          memory: 4G
          cpus: '2.0'

volumes:
  notebook-data:
    driver: local
```

### Notebook Kernel Dockerfile

```dockerfile
# docker/notebook/Dockerfile
FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Install Python packages
COPY docker/notebook/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy kernel manager
COPY api/notebook/ /app/notebook/

# Create notebooks directory
RUN mkdir -p /data/notebooks

# Expose ZMQ ports
EXPOSE 8888

# Start kernel manager
CMD ["python", "-m", "notebook.kernel_manager"]
```

### Kernel Requirements

```text
# docker/notebook/requirements.txt

# Jupyter kernel infrastructure
jupyter_client>=8.6.0
ipykernel>=6.29.0
pyzmq>=25.1.0

# Data processing (matching Catalyst API versions)
polars>=0.20.0
duckdb>=0.10.0
pyarrow>=15.0.0
pyiceberg>=0.6.0
pandas>=2.2.0
numpy>=1.26.0

# Visualization
matplotlib>=3.8.0
seaborn>=0.13.0
plotly>=5.18.0

# Utilities
requests>=2.31.0
httpx>=0.26.0

# Optional: Jupyter widgets support (Phase 2)
# ipywidgets>=8.1.0
```

### Volume Persistence

The notebook volume persists across container restarts:

```bash
# View notebook files
docker exec catalyst-notebook-kernel ls -la /data/notebooks

# Backup notebooks
docker cp catalyst-notebook-kernel:/data/notebooks ./notebook-backup

# Restore notebooks
docker cp ./notebook-backup/* catalyst-notebook-kernel:/data/notebooks/
```

---

## Kernel Implementation

### Jupyter Kernel Manager

```python
# api/notebook/kernel_manager.py
import asyncio
import uuid
from datetime import datetime
from typing import Optional, Callable
from jupyter_client import KernelManager
from jupyter_client.session import Session
import queue

class CatalystKernelManager:
    """
    Manages Jupyter kernel lifecycle using jupyter_client.

    Uses ipykernel subprocess with ZMQ communication channels:
    - Shell: Execute requests (code execution)
    - IOPub: Outputs (stdout, stderr, results, display_data)
    - Stdin: Input requests (not used in Phase 1)
    - Control: Interrupt, shutdown
    """

    def __init__(self):
        self.km: Optional[KernelManager] = None
        self.kc = None  # KernelClient
        self.state = "disconnected"
        self.execution_count = 0
        self._output_handlers: dict[str, Callable] = {}

    async def start(self):
        """Start the Jupyter kernel."""
        self.state = "starting"

        # Create kernel manager with ipykernel
        self.km = KernelManager(kernel_name='python3')

        # Start kernel process
        self.km.start_kernel(extra_arguments=[
            '--IPKernelApp.matplotlib=inline'  # Enable inline matplotlib
        ])

        # Connect client to kernel
        self.kc = self.km.client()
        self.kc.start_channels()

        # Wait for kernel to be ready
        self.kc.wait_for_ready(timeout=30)

        # Initialize Catalyst environment
        await self._setup_catalyst_environment()

        self.state = "idle"

    async def _setup_catalyst_environment(self):
        """Pre-load Catalyst utilities into kernel namespace."""
        setup_code = '''
# Catalyst Notebook Environment
import polars as pl
import pyarrow as pa
import duckdb
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

# Configure matplotlib for inline display
%matplotlib inline
plt.style.use('dark_background')  # Works well with Tokyo Night theme

# Catalyst data access helpers
def load_table(table_id: str) -> pl.DataFrame:
    """
    Load an Iceberg table as a Polars DataFrame.

    Args:
        table_id: Table identifier (e.g., 'baseball.bronze.batting')

    Returns:
        Polars DataFrame with table data
    """
    from pyiceberg.catalog import load_catalog
    import os

    catalog = load_catalog("catalyst", **{
        "type": "sql",
        "uri": f"sqlite:///{os.environ.get('CATALOG_DB_PATH', '/data/catalog.db')}",
        "s3.endpoint": os.environ.get("CATALYST_S3_ENDPOINT"),
        "s3.access-key-id": os.environ.get("CATALYST_S3_ACCESS_KEY"),
        "s3.secret-access-key": os.environ.get("CATALYST_S3_SECRET_KEY"),
    })

    table = catalog.load_table(table_id)
    return pl.from_arrow(table.scan().to_arrow())


def query_sql(sql: str) -> pl.DataFrame:
    """
    Execute SQL query via DuckDB and return as Polars DataFrame.

    Args:
        sql: SQL query string

    Returns:
        Polars DataFrame with query results
    """
    import requests
    response = requests.post(
        "http://catalyst-api:8000/query/sql",
        json={"sql": sql},
        timeout=60
    )
    response.raise_for_status()
    data = response.json()
    return pl.DataFrame(data["data"])


def save_table(df: pl.DataFrame, table_id: str, mode: str = "overwrite") -> dict:
    """
    Save a Polars DataFrame to an Iceberg table.

    Args:
        df: Polars DataFrame to save
        table_id: Target table identifier
        mode: 'overwrite' or 'append'

    Returns:
        API response with row count
    """
    import requests
    response = requests.post(
        f"http://catalyst-api:8000/notebook/save-table",
        json={
            "table_id": table_id,
            "data": df.to_dict(as_series=False),
            "mode": mode
        },
        timeout=120
    )
    response.raise_for_status()
    return response.json()


def list_tables() -> pl.DataFrame:
    """List all available tables in the catalog."""
    import requests
    response = requests.get("http://catalyst-api:8000/tables")
    response.raise_for_status()
    return pl.DataFrame(response.json())


print("✓ Catalyst environment loaded")
print("  Available: load_table(), query_sql(), save_table(), list_tables()")
print("  Libraries: polars (pl), pandas (pd), numpy (np), matplotlib (plt)")
'''
        # Execute silently (don't show output)
        await self.execute(setup_code, silent=True)

    async def execute(
        self,
        code: str,
        silent: bool = False,
        output_callback: Optional[Callable] = None
    ) -> dict:
        """
        Execute code in the kernel.

        Args:
            code: Python code to execute
            silent: If True, don't increment execution count or store history
            output_callback: Optional callback for streaming outputs

        Returns:
            dict with status, execution_count, and outputs
        """
        if self.state == "disconnected":
            raise RuntimeError("Kernel not started")

        self.state = "busy"
        msg_id = self.kc.execute(code, silent=silent)
        outputs = []

        # Collect outputs from IOPub channel
        while True:
            try:
                msg = self.kc.get_iopub_msg(timeout=30)
            except queue.Empty:
                break

            msg_type = msg['header']['msg_type']
            content = msg['content']

            # Skip messages not for our request
            if msg['parent_header'].get('msg_id') != msg_id:
                continue

            if msg_type == 'status':
                if content['execution_state'] == 'idle':
                    break

            elif msg_type == 'stream':
                output = {
                    "type": "stream",
                    "name": content['name'],
                    "text": content['text']
                }
                outputs.append(output)
                if output_callback:
                    output_callback(output)

            elif msg_type == 'execute_result':
                if not silent:
                    self.execution_count = content['execution_count']
                output = {
                    "type": "execute_result",
                    "execution_count": content['execution_count'],
                    "data": content['data']
                }
                outputs.append(output)
                if output_callback:
                    output_callback(output)

            elif msg_type == 'display_data':
                output = {
                    "type": "display_data",
                    "data": content['data']
                }
                outputs.append(output)
                if output_callback:
                    output_callback(output)

            elif msg_type == 'error':
                output = {
                    "type": "error",
                    "ename": content['ename'],
                    "evalue": content['evalue'],
                    "traceback": content['traceback']
                }
                outputs.append(output)
                if output_callback:
                    output_callback(output)

        # Get execute reply for status
        reply = self.kc.get_shell_msg(timeout=30)
        status = reply['content']['status']

        self.state = "idle"

        return {
            "status": status,
            "execution_count": self.execution_count,
            "outputs": outputs
        }

    async def interrupt(self):
        """Interrupt the currently running code."""
        if self.km:
            self.km.interrupt_kernel()
            self.state = "idle"

    async def restart(self):
        """Restart the kernel and reinitialize environment."""
        if self.km:
            self.km.restart_kernel(now=True)
            self.kc.wait_for_ready(timeout=30)
            await self._setup_catalyst_environment()
            self.execution_count = 0
            self.state = "idle"

    async def shutdown(self):
        """Shutdown the kernel."""
        if self.kc:
            self.kc.stop_channels()
        if self.km:
            self.km.shutdown_kernel(now=True)
        self.state = "disconnected"

    async def complete(self, code: str, cursor_pos: int) -> list[str]:
        """Get code completions at cursor position."""
        if not self.kc:
            return []

        msg_id = self.kc.complete(code, cursor_pos)
        reply = self.kc.get_shell_msg(timeout=5)

        if reply['content']['status'] == 'ok':
            return reply['content']['matches']
        return []

    async def inspect(self, code: str, cursor_pos: int) -> Optional[dict]:
        """Get inspection/documentation at cursor position."""
        if not self.kc:
            return None

        msg_id = self.kc.inspect(code, cursor_pos)
        reply = self.kc.get_shell_msg(timeout=5)

        if reply['content']['status'] == 'ok' and reply['content']['found']:
            return reply['content']['data']
        return None

    def get_status(self) -> dict:
        """Get current kernel status."""
        return {
            "state": self.state,
            "execution_count": self.execution_count,
            "kernel_alive": self.km.is_alive() if self.km else False
        }


# Singleton kernel instance
_kernel: Optional[CatalystKernelManager] = None


async def get_kernel() -> CatalystKernelManager:
    """Get or create the kernel singleton."""
    global _kernel
    if _kernel is None:
        _kernel = CatalystKernelManager()
        await _kernel.start()
    return _kernel
```

### WebSocket Communication

```python
# api/routes/notebook.py
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.responses import JSONResponse
from ..notebook.kernel_manager import get_kernel, CatalystKernelManager
import json
import asyncio

router = APIRouter(prefix="/notebook", tags=["notebook"])


@router.websocket("/kernel/ws")
async def kernel_websocket(websocket: WebSocket):
    """
    WebSocket for real-time code execution with streaming outputs.

    Message Types (Client → Server):
    - execute: {type: "execute", cell_id: string, code: string}
    - interrupt: {type: "interrupt"}
    - restart: {type: "restart"}
    - complete: {type: "complete", code: string, cursor_pos: number}
    - status: {type: "status"}

    Message Types (Server → Client):
    - execute_input: {type: "execute_input", cell_id, execution_count}
    - stream: {type: "stream", cell_id, name, text}
    - execute_result: {type: "execute_result", cell_id, execution_count, data}
    - display_data: {type: "display_data", cell_id, data}
    - error: {type: "error", cell_id, ename, evalue, traceback}
    - execute_reply: {type: "execute_reply", cell_id, status}
    - status: {type: "status", state, execution_count, kernel_alive}
    - complete_reply: {type: "complete_reply", matches}
    """
    await websocket.accept()
    kernel = await get_kernel()

    try:
        # Send initial status
        await websocket.send_json({
            "type": "status",
            **kernel.get_status()
        })

        while True:
            message = await websocket.receive_json()
            msg_type = message.get("type")

            if msg_type == "execute":
                cell_id = message["cell_id"]
                code = message["code"]

                # Send execution started
                await websocket.send_json({
                    "type": "execute_input",
                    "cell_id": cell_id,
                    "execution_count": kernel.execution_count + 1
                })

                # Stream outputs as they arrive
                async def output_callback(output):
                    await websocket.send_json({
                        **output,
                        "cell_id": cell_id
                    })

                # Execute with streaming
                result = await kernel.execute(
                    code,
                    output_callback=output_callback
                )

                # Send final reply
                await websocket.send_json({
                    "type": "execute_reply",
                    "cell_id": cell_id,
                    "status": result["status"],
                    "execution_count": result["execution_count"]
                })

            elif msg_type == "interrupt":
                await kernel.interrupt()
                await websocket.send_json({"type": "interrupt_reply"})

            elif msg_type == "restart":
                await kernel.restart()
                await websocket.send_json({
                    "type": "restart_reply",
                    **kernel.get_status()
                })

            elif msg_type == "complete":
                matches = await kernel.complete(
                    message["code"],
                    message["cursor_pos"]
                )
                await websocket.send_json({
                    "type": "complete_reply",
                    "matches": matches
                })

            elif msg_type == "status":
                await websocket.send_json({
                    "type": "status",
                    **kernel.get_status()
                })

    except WebSocketDisconnect:
        pass
    except Exception as e:
        await websocket.send_json({
            "type": "error",
            "ename": type(e).__name__,
            "evalue": str(e),
            "traceback": []
        })


@router.get("/kernel/status")
async def get_kernel_status():
    """Get current kernel status (REST endpoint)."""
    kernel = await get_kernel()
    return kernel.get_status()


@router.post("/kernel/restart")
async def restart_kernel():
    """Restart the kernel (REST endpoint)."""
    kernel = await get_kernel()
    await kernel.restart()
    return {"status": "ok", **kernel.get_status()}


@router.post("/kernel/interrupt")
async def interrupt_kernel():
    """Interrupt current execution (REST endpoint)."""
    kernel = await get_kernel()
    await kernel.interrupt()
    return {"status": "ok"}
```

---

## Security Considerations

### Code Execution Sandboxing

Phase 1 implements basic sandboxing:

```python
# api/notebook/sandbox.py
import resource
import signal

class ExecutionSandbox:
    """Basic sandboxing for code execution."""

    # Resource limits
    MAX_MEMORY = 2 * 1024 * 1024 * 1024  # 2GB
    MAX_CPU_TIME = 30  # seconds
    MAX_OUTPUT_SIZE = 10 * 1024 * 1024  # 10MB

    # Forbidden imports
    FORBIDDEN_MODULES = {
        'os', 'subprocess', 'socket', 'shutil',
        'sys.exit', 'eval', 'exec', '__import__'
    }

    def __init__(self):
        self._setup_limits()

    def _setup_limits(self):
        """Set resource limits for the process."""
        # Memory limit
        resource.setrlimit(
            resource.RLIMIT_AS,
            (self.MAX_MEMORY, self.MAX_MEMORY)
        )

        # CPU time limit
        resource.setrlimit(
            resource.RLIMIT_CPU,
            (self.MAX_CPU_TIME, self.MAX_CPU_TIME)
        )

    def validate_code(self, code: str) -> tuple[bool, str]:
        """Check code for forbidden patterns."""
        import ast

        try:
            tree = ast.parse(code)
        except SyntaxError as e:
            return False, f"Syntax error: {e}"

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split('.')[0] in self.FORBIDDEN_MODULES:
                        return False, f"Import of '{alias.name}' is not allowed"

            elif isinstance(node, ast.ImportFrom):
                if node.module and node.module.split('.')[0] in self.FORBIDDEN_MODULES:
                    return False, f"Import from '{node.module}' is not allowed"

        return True, ""
```

### Path Validation

```python
# api/notebook/file_manager.py
import os
from pathlib import Path

NOTEBOOKS_ROOT = Path("/data/notebooks")

def validate_path(path: str) -> Path:
    """Validate and normalize notebook path."""
    # Resolve the path
    resolved = (NOTEBOOKS_ROOT / path).resolve()

    # Ensure it's within the notebooks root
    if not str(resolved).startswith(str(NOTEBOOKS_ROOT)):
        raise ValueError("Path traversal attempt detected")

    return resolved

def safe_read(path: str) -> str:
    """Safely read a notebook file."""
    safe_path = validate_path(path)

    if not safe_path.exists():
        raise FileNotFoundError(f"Notebook not found: {path}")

    if not safe_path.suffix == '.ipynb':
        raise ValueError("Invalid file type")

    return safe_path.read_text()
```

### Security Roadmap

| Phase | Feature | Description |
|-------|---------|-------------|
| 1 | Basic limits | Memory, CPU time, output size limits |
| 1 | Import filtering | Block dangerous imports |
| 1 | Path validation | Prevent directory traversal |
| 2 | Container isolation | Run kernels in separate containers |
| 2 | Network isolation | Restrict network access |
| 3 | User namespacing | Per-user kernel instances |

---

## Implementation Phases

### Phase 1: Foundation (Week 1-2)

**Backend:**
- Notebook file management API (CRUD)
- Basic IPython kernel integration
- WebSocket execution endpoint
- Simple output capture (text, tables)

**Frontend:**
- Notebook tab in workload bar
- File browser sidebar
- Basic notebook editor
- Code cells with CodeMirror
- Text output display

**Infrastructure:**
- Docker volume setup
- Kernel container configuration

### Phase 2: Rich Output (Week 3-4)

**Backend:**
- DataFrame HTML rendering
- Matplotlib image capture
- Error traceback formatting
- Markdown cell support

**Frontend:**
- Table output component (DataFrame display)
- Image output component (charts)
- Error output component (styled tracebacks)
- Markdown cell editor and preview

### Phase 3: Module Integration (Week 5)

**Backend:**
- `/notebook/send` endpoint
- Code templates system
- Context generation

**Frontend:**
- "Send to Notebook" buttons in Wrangling, Query, BI
- Send dialog with options
- Auto-navigate to new notebook

### Phase 4: Advanced Features (Week 6-7)

**Backend:**
- Code completion endpoint
- Interrupt handling
- Kernel restart

**Frontend:**
- Autocomplete dropdown
- Kernel status indicator
- Interrupt/Restart buttons
- Cell reordering (drag-and-drop)

### Phase 5: Polish & Export (Week 8)

**Backend:**
- Export to Python script
- Notebook search API

**Frontend:**
- Export functionality
- Search notebooks
- Keyboard shortcuts
- Performance optimization

---

## Technical Decisions

### Kernel Backend: Jupyter Kernel (jupyter_client + ipykernel)

**Decision:** Use `jupyter_client` with `ipykernel` for kernel management.

**Rationale:**
- Full Jupyter protocol support (IOPub, Shell, Stdin channels)
- Battle-tested execution model used by Jupyter, VS Code, JetBrains
- Proper kernel lifecycle management (start, stop, restart, interrupt)
- Rich output handling built-in (HTML, images, widgets)
- Full `.ipynb` format compatibility
- Future extensibility to other kernels (R, Julia, SQL)

**Architecture:**
```
Frontend (WebSocket) ←→ API Server ←→ jupyter_client ←→ ipykernel (subprocess)
                                            │
                                    ZMQ Channels:
                                    - Shell (execute requests)
                                    - IOPub (outputs, status)
                                    - Stdin (input prompts)
                                    - Control (interrupt, shutdown)
```

**Alternatives Considered:**
- Custom IPython subprocess: Rejected - would reimplement Jupyter protocol poorly
- Full Jupyter Server: Rejected - adds HTTP layer we don't need
- JupyterHub: Rejected - multi-user complexity not needed for Phase 1
- PyScript/Pyodide: Rejected - browser-only, limited library support

### Future Kernel Extensibility

Using `jupyter_client` enables future support for additional kernels:

| Kernel | Package | Use Case |
|--------|---------|----------|
| Python 3 | `ipykernel` | Primary data analysis (Phase 1) |
| SQL | `sql-kernel` | Direct SQL notebook cells (Phase 2+) |
| R | `IRkernel` | Statistical analysis (Future) |
| Julia | `IJulia` | High-performance computing (Future) |
| Spark | `sparkmagic` | Distributed processing (Future) |

The kernel manager can be extended to support multiple kernels per notebook:

```python
# Future: Multi-kernel support
class MultiKernelManager:
    def __init__(self):
        self.kernels = {
            "python3": CatalystKernelManager(kernel_name="python3"),
            "sql": CatalystKernelManager(kernel_name="sql"),
        }

    async def execute(self, code: str, kernel: str = "python3"):
        return await self.kernels[kernel].execute(code)
```

### Storage: Container Volume

**Decision:** Use Docker volume mounted at `/data/notebooks`.

**Rationale:**
- Simple persistence model
- Fast local file access
- Easy backup/restore
- No database overhead
- Standard notebook format (.ipynb)

**Alternatives Considered:**
- PostgreSQL storage: Rejected - overkill for file-based notebooks
- S3 storage: Rejected - adds latency, complexity for small files
- SQLite: Rejected - notebooks are naturally file-based

### Code Editor: CodeMirror 6

**Decision:** Use CodeMirror 6 (same as Query module).

**Rationale:**
- Already in use for SQL editor
- Excellent Python support
- Works with Tokyo Night theme
- Good autocomplete integration
- Consistent UX across modules

### Output Rendering

**Decision:** Use native HTML for table outputs, base64 PNG for charts.

**Rationale:**
- Polars DataFrames have excellent `_repr_html_`
- Base64 images avoid CORS and file serving complexity
- Matplotlib generates high-quality PNGs
- No additional charting library needed

---

## Risk Assessment

| Risk | Likelihood | Impact | Mitigation | Status |
|------|------------|--------|------------|--------|
| Kernel crashes affect all users | Medium | High | Auto-restart, per-user kernels (Phase 3) | Mitigated |
| Code injection attacks | Medium | Critical | Input validation, sandboxing, container isolation | Mitigated |
| Memory exhaustion | Medium | High | Resource limits, monitoring | Mitigated |
| Large notebook files | Low | Medium | Size limits, lazy loading | Accepted |
| Long-running cells block UI | Medium | Medium | WebSocket async, interrupt support | Mitigated |
| Data loss on container restart | Low | High | Volume persistence, auto-save | Mitigated |

---

## Success Metrics

| Metric | Target |
|--------|--------|
| Cell execution time (simple) | < 500ms |
| Notebook load time | < 1s for 50 cells |
| Integration usage | 30% of wrangling sessions |
| Kernel uptime | 99.5% |
| Error rate | < 1% of executions |

---

## Pre-Implementation Checklist

- [ ] **IPython kernel proof-of-concept** (2 days)
  - Execute code and capture outputs
  - Test DataFrame HTML rendering
  - Verify Matplotlib image capture

- [ ] **Docker volume setup** (0.5 days)
  - Create volume configuration
  - Test persistence across restarts
  - Verify file permissions

- [ ] **WebSocket communication test** (1 day)
  - ZMQ to WebSocket bridge
  - Async execution handling
  - Interrupt signal propagation

- [ ] **CodeMirror Python mode** (0.5 days)
  - Python syntax highlighting
  - Basic autocomplete
  - Tokyo Night theme compatibility

**Total Pre-Implementation Time:** 4 days

---

## Frontend Dependencies

Add to `ui/package.json`:

```json
{
  "dependencies": {
    "@codemirror/lang-python": "^6.1.0",
    "@dnd-kit/sortable": "^8.0.0",
    "react-markdown": "^9.0.0",
    "remark-gfm": "^4.0.0"
  }
}
```

| Package | Version | Size (gzipped) | Purpose |
|---------|---------|----------------|---------|
| `@codemirror/lang-python` | ^6.1.0 | ~15KB | Python syntax highlighting |
| `@dnd-kit/sortable` | ^8.0.0 | ~8KB | Cell reordering |
| `react-markdown` | ^9.0.0 | ~12KB | Markdown rendering |
| `remark-gfm` | ^4.0.0 | ~5KB | GitHub-flavored markdown |

---

## Appendix: File Structure

```
ui/src/
├── components/
│   └── notebook/
│       ├── index.ts
│       ├── notebook-tab.tsx           # Main notebook module tab
│       ├── notebook-sidebar.tsx       # File browser panel
│       ├── notebook-list.tsx          # Notebook cards
│       ├── folder-tree.tsx            # Folder navigation
│       ├── new-notebook-dialog.tsx    # Create dialog
│       ├── notebook-editor.tsx        # Main editor
│       ├── notebook-toolbar.tsx       # Actions toolbar
│       ├── cell-list.tsx              # Sortable cells container
│       ├── code-cell.tsx              # Python code cell
│       ├── markdown-cell.tsx          # Documentation cell
│       ├── cell-toolbar.tsx           # Per-cell actions
│       ├── code-editor.tsx            # CodeMirror wrapper
│       ├── cell-output/
│       │   ├── index.ts
│       │   ├── output-renderer.tsx    # Output type router
│       │   ├── text-output.tsx
│       │   ├── table-output.tsx       # DataFrame display
│       │   ├── chart-output.tsx       # Image display
│       │   ├── html-output.tsx        # Rich HTML
│       │   └── error-output.tsx       # Traceback display
│       ├── kernel-status.tsx          # Connection indicator
│       └── send-to-notebook-dialog.tsx # Integration dialog
├── lib/
│   └── notebook-api.ts                # Notebook API client
└── types/
    └── notebook.ts                    # Type definitions

api/
├── routes/
│   └── notebook.py                    # Notebook API endpoints
├── notebook/
│   ├── __init__.py
│   ├── kernel_manager.py              # IPython kernel wrapper
│   ├── file_manager.py                # File operations
│   ├── sandbox.py                     # Security sandbox
│   └── templates.py                   # Code templates
└── models/
    └── notebook.py                    # Pydantic models

docker/
├── notebook/
│   ├── Dockerfile                     # Kernel container
│   └── requirements.txt               # Python dependencies
└── docker-compose.yml                 # Updated with notebook service
```

---

*Specification Version: 1.0*
*Last Updated: 2026-01-19*
*Status: Draft*
