# Data Wrangling

The Wrangling tab provides interactive data transformation capabilities through a visual pipeline builder with 50+ operations.

## Overview

The wrangling module uses a **session-based** approach:

1. **Start Session** - Load a source table into memory
2. **Build Pipeline** - Drag and drop operations onto the canvas
3. **Configure** - Click operations to configure parameters
4. **Preview** - See results in real-time
5. **Save** - Write transformed data to Iceberg tables

### Supported Engines

- **Polars** (default) - Fast, memory-efficient DataFrame library
- **Pandas** - Traditional Python data manipulation

Toggle between engines using the switch in the left palette.

## Architecture

```
┌─────────────────┬────────────────────────┬────────────────────────┐
│   Operations    │       Pipeline         │   Properties & Preview │
│    Palette      │        Canvas          │       (450px)          │
│    (256px)      │                        │                        │
│                 │                        │  ┌──────────────────┐  │
│ [Datalake Ops]  │  Source Table          │  │   Properties     │  │
│ [Selection]     │    ↓                   │  │   Panel          │  │
│ [Columns]       │  [Filter]              │  │  (resizable ↕)   │  │
│ [Sorting]       │    ↓                   │  ├──────────────────┤  │
│ [Aggregation]   │  [Group By]            │  │ ═══ drag bar ═══ │  │
│ [Joins]         │    ↓                   │  ├──────────────────┤  │
│ [String Ops]    │  [Sort]                │  │   Data Preview   │  │
│ [DateTime]      │                        │  │   [↗ popout]     │  │
│ [Null]          │                        │  └──────────────────┘  │
│ [Expressions]   │                        │                        │
│ [Nested Data]   │                        │                        │
└─────────────────┴────────────────────────┴────────────────────────┘
```

### Panel Features

- **Properties Panel**: Vertically resizable (drag the bar between panels). Range: 150px - 500px
- **Data Preview**: Click the popout icon (↗) to open preview in a new window for larger view
- **Right Column**: 450px wide for better visibility of data and configuration

## Operation Categories

### Datalake Operations

| Operation | Description | Phase |
|-----------|-------------|-------|
| **Save to Existing Table** | Write dataframe to existing Iceberg table | 1 |
| **Save to New Table** | Create new Iceberg table with dataframe | 1 |

**Configuration:**
- `target_table` - Full table identifier (catalog.namespace.table)
- `mode` - "append" or "overwrite" (for existing tables only)

### Selection & Filtering

| Operation | Description | Phase |
|-----------|-------------|-------|
| **Filter** | Filter rows by condition | 1 |
| **Select** | Select specific columns | 1 |
| **Head** | Get first N rows | 1 |
| **Tail** | Get last N rows | 1 |
| **Slice** | Get rows by offset and length | 2 |
| **Sample** | Random sample of rows | 2 |
| **Unique** | Remove duplicate rows | 1 |

**Filter Operators:**
- Comparison: `eq`, `ne`, `gt`, `gte`, `lt`, `lte`
- Set: `in`, `not_in`
- String: `contains`, `not_contains`, `starts_with`, `ends_with`, `regex`
- Null: `is_null`, `is_not_null`
- Range: `between`

**Sample Modes:**
- Count: Sample N rows
- Fraction: Sample percentage (0.0-1.0)
- Seed: Optional seed for reproducibility

### Column Operations

| Operation | Description | Phase |
|-----------|-------------|-------|
| **Rename** | Rename columns | 1 |
| **Drop** | Drop columns | 1 |
| **Cast** | Change column data type | 1 |
| **Add Column** | Add/modify column with expression | 2 |
| **Reorder** | Reorder columns | 2 |

**Supported Data Types:**
- `string`, `int32`, `int64`, `float32`, `float64`, `boolean`, `date`, `datetime`

**Add Column Expression Examples:**
```python
pl.col("price") * 1.1
pl.col("first_name") + " " + pl.col("last_name")
pl.when(pl.col("age") > 18).then(pl.lit("adult")).otherwise(pl.lit("minor"))
```

### Sorting

| Operation | Description | Phase |
|-----------|-------------|-------|
| **Sort** | Sort by columns | 1 |
| **Top K** | Get top K rows by column | 2 |

**Sort Options:**
- Multiple columns
- Ascending/descending per column
- Null handling (first/last)

### Aggregation

| Operation | Description | Phase |
|-----------|-------------|-------|
| **Group By** | Group and aggregate | 1 |
| **Pivot** | Pivot table (long to wide) | 2 |
| **Unpivot** | Unpivot/melt (wide to long) | 2 |

**Aggregation Functions:**
- `sum`, `mean`, `min`, `max`, `count`
- `first`, `last`, `std`, `var`
- `n_unique`, `list`, `median`

**Pivot Example:**
```
Input:  | date     | metric  | value |
        | 2024-01  | sales   | 100   |
        | 2024-01  | profit  | 20    |

Output: | date     | sales | profit |
        | 2024-01  | 100   | 20     |
```

### Joins

| Operation | Description | Phase |
|-----------|-------------|-------|
| **Join** | Join with another table | 2 |
| **Concat** | Concatenate tables | 2 |

**Join Types:**
- `inner` - Only matching rows
- `left` - All left + matching right
- `right` - All right + matching left
- `outer` - All rows from both
- `semi` - Left rows with match
- `anti` - Left rows without match

**Concat Modes:**
- `vertical` - Stack rows (union)
- `horizontal` - Add columns (cbind)
- `diagonal` - Stack with different schemas

### String Operations

| Operation | Description | Phase |
|-----------|-------------|-------|
| **Lowercase** | Convert to lowercase | 2 |
| **Uppercase** | Convert to uppercase | 2 |
| **Strip** | Strip whitespace | 2 |
| **Replace** | Replace pattern | 2 |
| **Extract** | Extract with regex | 2 |
| **Split** | Split by separator | 2 |
| **Contains** | Check if contains pattern | 2 |
| **Concat Strings** | Concatenate columns | 2 |

**Pattern Options:**
- `literal` - Treat as plain text (true/false)
- `output_column` - Optional new column name

**Examples:**
```python
# Replace: "hello world" → "hello universe"
pattern: "world", replacement: "universe"

# Extract: "user@example.com" → "example.com"
pattern: "@(.+)", group_index: 1

# Split: "a,b,c" → ["a", "b", "c"]
separator: ","
```

### DateTime Operations

| Operation | Description | Phase |
|-----------|-------------|-------|
| **Extract** | Extract date component | 2 |
| **Truncate** | Truncate to interval | 2 |
| **Offset** | Add/subtract duration | 2 |

**Date Components:**
- `year`, `month`, `day`, `hour`, `minute`, `second`
- `weekday`, `week`, `day_of_year`, `quarter`

**Truncate/Offset Examples:**
```
"1d"   - Day
"1h"   - Hour
"1w"   - Week
"1mo"  - Month
"-1d"  - Subtract 1 day (offset only)
```

### Null Handling

| Operation | Description | Phase |
|-----------|-------------|-------|
| **Fill Null** | Fill null values | 1 |
| **Drop Nulls** | Drop rows with nulls | 2 |

**Fill Strategies:**
- `value` - Use specific value
- `forward` - Forward fill
- `backward` - Backward fill
- `mean`, `min`, `max`, `zero` - Statistical fills

### Expressions

| Operation | Description | Phase |
|-----------|-------------|-------|
| **When/Then** | Conditional logic (CASE WHEN) | 2 |
| **Window** | Window function | 2 |
| **Rolling** | Rolling calculation | 2 |
| **Arithmetic** | Arithmetic expression | 2 |

**Window Functions:**
- Aggregates: `sum`, `mean`, `min`, `max`, `count`
- Ranking: `rank`, `dense_rank`, `row_number`
- Options: `partition_by`, `order_by`, `descending`

**Rolling Functions:**
- `sum`, `mean`, `min`, `max`, `std`, `var`
- `window_size` - Number of rows in window
- `center` - Center window on current row

**When/Then Example:**
```python
When: pl.col("score") >= 90
Then: "A"
When: pl.col("score") >= 80
Then: "B"
Otherwise: "C"
```

### Nested Data

| Operation | Description | Phase |
|-----------|-------------|-------|
| **Explode** | Explode list column to rows | 2 |
| **Flatten** | Flatten struct column | 2 |

**Explode Example:**
```
Input:  | tags           |
        | ["a", "b"]     |

Output: | tags |
        | "a"  |
        | "b"  |
```

**Flatten Example:**
```
Input:  | user                    |
        | {name: "John", age: 30} |

Output: | user.name | user.age |
        | "John"    | 30       |
```

## API Endpoints

### Session Management

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/polars/session/start` | POST | Start wrangling session |
| `/polars/session/{id}/execute` | POST | Execute operations |
| `/polars/session/{id}/save` | POST | Save to Iceberg table |
| `/polars/session/{id}/code` | GET | Generate Python code |

### Start Session

```bash
POST /polars/session/start
{
  "source_table": "baseball.bronze.batting",
  "engine": "polars"  # or "pandas"
}
```

**Response:**
```json
{
  "session_id": "abc123",
  "schema": [
    {"name": "player_id", "dtype": "string"},
    {"name": "year", "dtype": "int64"}
  ],
  "row_count": 100000,
  "data": { ... }
}
```

### Execute Operations

```bash
POST /polars/session/{session_id}/execute
{
  "operations": [
    {
      "type": "filter",
      "config": {
        "column": "year",
        "operator": "gt",
        "value": 2000
      },
      "enabled": true
    },
    {
      "type": "group_by",
      "config": {
        "group_columns": ["team"],
        "aggregations": [
          {"column": "runs", "function": "sum", "alias": "total_runs"}
        ]
      },
      "enabled": true
    }
  ],
  "preview": true,
  "limit": 1000
}
```

**Response:**
```json
{
  "schema": [...],
  "row_count": 30,
  "data": { ... },
  "applied": false,
  "error": null
}
```

### Save to Table

```bash
POST /polars/session/{session_id}/save
{
  "target_table": "baseball.gold.team_stats",
  "mode": "overwrite"  # or "append"
}
```

### Generate Code

```bash
POST /polars/session/{session_id}/code
{
  "operations": [...],
  "format": "inline",       // or "function"
  "function_name": "transform_data"  // optional, for "function" format
}
```

**Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `operations` | array | required | List of operations to generate code for |
| `format` | string | `"inline"` | Code format: `"inline"` or `"function"` |
| `function_name` | string | `"transform_data"` | Function name (only for `"function"` format) |

**Response:**
```json
{
  "code": "import polars as pl\nfrom pyiceberg.catalog import load_catalog\n\n\ndef transform() -> pl.DataFrame:\n    ..."
}
```

## UI Components

| Component | Path | Description |
|-----------|------|-------------|
| Main Tab | `ui/components/wrangling/wrangling-tab.tsx` | Entry point |
| Visual Pipeline | `ui/components/wrangling/visual-pipeline/` | Pipeline builder (source selector shows tables and views) |
| Operation Palette | `visual-pipeline/operation-palette.tsx` | Draggable operations |
| Pipeline Canvas | `visual-pipeline/pipeline-canvas.tsx` | Drop zone |
| Properties Panel | `visual-pipeline/properties-panel.tsx` | Configuration forms (resizable) |
| Preview Panel | `visual-pipeline/preview-panel.tsx` | Data preview (with popout) |
| Pipeline Toolbar | `visual-pipeline/pipeline-toolbar.tsx` | Actions: Preview, Code, Save |
| Save as Gist Dialog | `visual-pipeline/save-as-gist-dialog.tsx` | Save pipeline to Gists |
| Catalog Picker | `shared/catalog-picker-popover.tsx` | Shared table/view browser popover |
| Operation Forms | `visual-pipeline/operation-forms/` | 30+ configuration forms |
| Pipeline Context | `visual-pipeline/context/pipeline-context.tsx` | State management |
| Pipeline Reducer | `visual-pipeline/state/pipeline-reducer.ts` | State reducer with session recovery |

## Session Lifecycle

1. **Start** - User selects source table or view, engine chosen
2. **Active** - Operations added, configured, previewed
3. **TTL** - 30 minutes of inactivity
4. **Cleanup** - Automatic session cleanup on timeout

### Session Auto-Recovery

If a session expires while the UI is still open:
- The system automatically detects "Session not found" errors
- A new session is created with the same source table
- **Pipeline operations are preserved** - your work is not lost
- The preview is re-executed with the recovered session

This means you can leave the Wrangling tab open and return later without losing your pipeline configuration.

## Code Generation

Each session can generate executable Python code. The generated code is wrapped in a `transform()` function that returns a DataFrame:

```python
import polars as pl
from pyiceberg.catalog import load_catalog


def transform() -> pl.DataFrame:
    """Load and transform data, returning a Polars DataFrame."""
    catalog = load_catalog('catalyst')
    table = catalog.load_table('baseball.bronze.batting')
    df = pl.from_arrow(table.scan().to_arrow())

    # Filter
    df = df.filter(pl.col("year") > 2000)

    # Group by
    df = df.group_by("team").agg([
        pl.col("runs").sum().alias("total_runs")
    ])

    # Sort
    df = df.sort("total_runs", descending=True)

    return df


# Execute and get result
df = transform()
```

### Code Generation Formats

The API supports two formats via the `format` parameter:

| Format | Description | Use Case |
|--------|-------------|----------|
| `inline` (default) | Wrapped in `transform()` function | Interactive use, scripts |
| `function` | Parameterized function with docstring | Saving as gist, reusable code |

**Function format** (used by "Save as Gist"):
```python
import polars as pl


def transform_data(catalog=None) -> pl.DataFrame:
    """
    Transform data from baseball.bronze.batting.

    Generated by Catalyst Wrangling on 2025-01-22.

    Args:
        catalog: Optional PyIceberg catalog. If not provided, loads default.

    Returns:
        Transformed Polars DataFrame.
    """
    if catalog is None:
        from pyiceberg.catalog import load_catalog
        catalog = load_catalog('catalyst')

    table = catalog.load_table('baseball.bronze.batting')
    df = pl.from_arrow(table.scan().to_arrow())

    # ... operations ...

    return df
```

### Save as Gist

From the Code dialog, you can save your pipeline as a Python gist:

1. Click **Code** in the toolbar to view generated code
2. Click **Save as Gist** button
3. Configure:
   - **Title**: Auto-generated from source table (e.g., "Transform batting")
   - **Description**: What the transformation does
   - **Visibility**: Private, Group, or Public
   - **Tags**: Auto-includes `wrangling`, `generated`, and engine name (`polars`/`pandas`)
4. Click **Save Gist**

The gist is saved to the Gists module and can be found under the `wrangling` and `generated` tags.

## Best Practices

### Performance

- Use **filter early** to reduce data volume
- Use **select** to drop unnecessary columns
- Use **Polars** for large datasets (faster than Pandas)
- Preview with `limit` to avoid loading full results

### Data Quality

- Check **null handling** before aggregations
- Use **unique** to deduplicate before joins
- Use **cast** to ensure correct data types
- Validate with **preview** before saving

### Pipeline Design

- Keep pipelines **simple** (5-10 operations max)
- Use **descriptive operation names** (via output columns)
- Save **intermediate results** for complex workflows
- Generate **code** for reproducibility

### Saving Results

- Use **append** for incremental loads
- Use **overwrite** for full refreshes
- Name tables by quality tier: `bronze`, `silver`, `gold`
- Follow naming convention: `catalog.namespace.table`

## Error Handling

Common errors and solutions:

| Error | Solution |
|-------|----------|
| Session not found | Auto-recovered; if persists, reselect source table |
| Column not found | Check column names in schema |
| Type mismatch | Use cast operation |
| Invalid expression | Check Polars expression syntax |
| Table not found | Verify table identifier |

### Automatic Error Recovery

The UI automatically handles certain errors:

- **Session expiry**: Automatically recreates session and preserves pipeline
- **Network errors**: Displays error message with retry option
- **Invalid operations**: Highlighted in red on the canvas

## Limitations

- Max session duration: 30 minutes
- Preview limit: 1000 rows default
- Expression complexity: Depends on operation
- Join size: Limited by available memory

## Examples

### Example 1: Data Cleaning

```json
{
  "operations": [
    {"type": "drop_nulls", "config": {"columns": ["id", "name"]}},
    {"type": "unique", "config": {"columns": null, "keep": "first"}},
    {"type": "cast", "config": {"column": "created_at", "dtype": "datetime"}},
    {"type": "str_strip", "config": {"column": "email", "output_column": null}}
  ]
}
```

### Example 2: Aggregation Report

```json
{
  "operations": [
    {"type": "filter", "config": {"column": "status", "operator": "eq", "value": "active"}},
    {"type": "group_by", "config": {
      "group_columns": ["department"],
      "aggregations": [
        {"column": "salary", "function": "mean", "alias": "avg_salary"},
        {"column": "id", "function": "count", "alias": "employee_count"}
      ]
    }},
    {"type": "sort", "config": {"columns": ["avg_salary"], "descending": true}}
  ]
}
```

### Example 3: Time Series Analysis

```json
{
  "operations": [
    {"type": "dt_truncate", "config": {"column": "timestamp", "every": "1d", "output_column": "date"}},
    {"type": "group_by", "config": {
      "group_columns": ["date"],
      "aggregations": [
        {"column": "value", "function": "sum", "alias": "daily_total"}
      ]
    }},
    {"type": "rolling", "config": {
      "column": "daily_total",
      "function": "mean",
      "window_size": 7,
      "output_column": "7day_avg"
    }}
  ]
}
```

## Additional Resources

- [Polars Documentation](https://pola-rs.github.io/polars/)
- [Pandas Documentation](https://pandas.pydata.org/)
- [Apache Iceberg](https://iceberg.apache.org/)
