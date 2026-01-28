# Functions Module

The Functions module allows you to create, manage, and execute Python functions that can query data from the Catalyst data lake. Functions provide a way to encapsulate reusable data transformations and computations.

## Prerequisites

### Feature Flag

The Functions module requires the `functions_enabled` feature flag to be enabled. Without this flag, all Functions endpoints return 404.

**Enable via API:**
```bash
curl -X POST http://localhost:8000/config/v2/flags \
  -H "Content-Type: application/json" \
  -d '{"flag_key": "functions_enabled", "enabled": true, "description": "Enable Functions module"}'
```

**Enable via SQL:**
```sql
INSERT INTO public.feature_flags (flag_key, enabled, description)
VALUES ('functions_enabled', true, 'Enable Functions module with playground, saved functions, and code execution')
ON CONFLICT (flag_key) DO UPDATE SET enabled = true;
```

**Check status:**
```bash
curl http://localhost:8000/functions/health
# Returns: {"status": "healthy", "database": "connected", "feature_enabled": true}
```

### Authentication

All Functions endpoints require authentication. Ensure you have a valid JWT token or API key.

## Overview

Functions are Python code snippets that can:
- Load data from Iceberg tables using `load_table()`
- Execute SQL queries using `query()`
- Return scalar values or DataFrames
- Accept typed parameters with defaults

## Playground Mode

The playground provides an interactive environment for writing and testing code without saving it first.

### Features

- **Sample Function**: Editor pre-populated with a sample function to get started
- **Auto-Parse Parameters**: Function signature is parsed to generate parameter input forms
- **Live Testing**: Execute code immediately with custom parameters
- **API Documentation**: Built-in REST API reference panel

### Sample Function

```python
def hello(name: str = "World"):
    """
    A sample function that greets the user.

    Args:
        name: The name to greet (default: "World")

    Returns:
        A greeting message
    """
    return {"message": f"Hello, {name}!"}
```

## Helper Functions

Functions have access to these built-in helpers:

### load_table(table_path)

Load an Iceberg table as a Polars DataFrame.

```python
def get_batting_stats():
    df = load_table("baseball.bronze.batting")
    return df.filter(pl.col("year") > 2020)
```

**Parameters:**
- `table_path` (str): Full table path in format `catalog.namespace.table`

**Returns:** `polars.DataFrame`

### query(sql)

Execute a SQL query and return results as a Polars DataFrame.

```python
def top_hitters(year: int = 2023):
    sql = f"""
        SELECT player_id, hits, at_bats
        FROM baseball.bronze.batting
        WHERE year = {year}
        ORDER BY hits DESC
        LIMIT 10
    """
    return query(sql)
```

**Parameters:**
- `sql` (str): SQL query string

**Returns:** `polars.DataFrame`

## Allowed Imports

Functions can use these safe modules for data processing:

| Category | Modules |
|----------|---------|
| **Data Processing** | `polars`, `pandas`, `numpy` |
| **Math & Stats** | `math`, `statistics`, `decimal`, `fractions` |
| **Date/Time** | `datetime`, `time`, `calendar` |
| **Utilities** | `json`, `re`, `collections`, `itertools`, `functools` |
| **Data Structures** | `dataclasses`, `enum`, `typing` |
| **Text** | `string`, `textwrap` |
| **IDs** | `uuid` |

## Blocked Operations

For security, these operations are blocked:

- File system access (`open`, `pathlib`, `shutil`)
- Code execution (`exec`, `eval`, `compile`)
- System access (`os`, `sys`, `subprocess`)
- Network access (`socket`, `urllib`, `requests`, `http`)
- Object introspection (`getattr`, `setattr`, `globals`, `locals`)
- Dunder attributes (`__class__`, `__mro__`, `__subclasses__`, etc.)

## Parameter Types

Functions support these parameter types:

| Type | Python Hint | Example |
|------|-------------|---------|
| String | `str` | `name: str = "default"` |
| Integer | `int` | `year: int = 2023` |
| Float | `float` | `threshold: float = 0.5` |
| Boolean | `bool` | `include_nulls: bool = False` |
| List | `list` | `columns: list = []` |
| Dict | `dict` | `options: dict = {}` |

## Return Types

Functions can return:

### Scalar Values

```python
def count_records(table: str):
    df = load_table(table)
    return len(df)  # Returns integer
```

### Dictionaries

```python
def get_stats(player_id: str):
    df = query(f"SELECT * FROM batting WHERE player = '{player_id}'")
    return {
        "total_hits": df["hits"].sum(),
        "average": df["avg"].mean()
    }
```

### DataFrames

```python
def filter_data(min_year: int = 2000):
    df = load_table("baseball.bronze.batting")
    return df.filter(pl.col("year") >= min_year)
```

## REST API

### POST /functions/playground/parse

Parse function code to extract function name and parameters.

**Request:**
```json
{
  "code": "def hello(name: str = \"World\"):\n    return {\"message\": f\"Hello, {name}!\"}"
}
```

**Response:**
```json
{
  "function_name": "hello",
  "parameters": [
    {
      "name": "name",
      "type": "str",
      "required": false,
      "default": "World"
    }
  ],
  "docstring": null,
  "valid": true,
  "error": null
}
```

### POST /functions/playground/execute

Execute arbitrary code without saving (playground mode).

**Request:**
```json
{
  "code": "def hello(name: str = \"World\"):\n    return {\"message\": f\"Hello, {name}!\"}",
  "parameters": {
    "name": "Claude"
  }
}
```

**Response:**
```json
{
  "success": true,
  "result_type": "value",
  "data": {
    "message": "Hello, Claude!"
  },
  "execution_time_ms": 42
}
```

### POST /functions/validate

Validate function code without saving.

**Request:**
```json
{
  "code": "def my_function():\n    return 42"
}
```

**Response:**
```json
{
  "valid": true,
  "error": null,
  "warnings": []
}
```

### POST /functions

Create a new function.

**Request:**
```json
{
  "name": "get_top_players",
  "description": "Get top N players by hits",
  "code": "def get_top_players(n: int = 10):\n    return query(f'SELECT * FROM batting ORDER BY hits DESC LIMIT {n}')",
  "parameters": [
    {
      "name": "n",
      "type": "integer",
      "required": false,
      "default": 10,
      "description": "Number of players to return"
    }
  ],
  "return_type": "dataframe",
  "visibility": "private"
}
```

### POST /functions/{id}/invoke

Invoke a saved function.

**Request:**
```json
{
  "parameters": {
    "n": 5
  }
}
```

**Response:**
```json
{
  "success": true,
  "result_type": "dataframe",
  "schema": [
    {"name": "player_id", "type": "String"},
    {"name": "hits", "type": "Int64"}
  ],
  "data": {
    "player_id": ["player1", "player2", "player3", "player4", "player5"],
    "hits": [250, 245, 240, 235, 230]
  },
  "row_count": 5,
  "execution_time_ms": 156
}
```

### POST /functions/{id}/test

Test a saved function (no execution logging).

Same request/response as `/invoke`.

## Visibility Levels

| Level | Description |
|-------|-------------|
| `private` | Only visible to the owner |
| `group` | Visible to specified groups |
| `public` | Visible to all users |

## Version History

Functions maintain version history for all code changes. You can:
- View version history: `GET /functions/{id}/versions`
- Restore a previous version: `POST /functions/{id}/versions/{version}/restore`

## Execution Limits

| Limit | Value |
|-------|-------|
| Timeout | 30 seconds |
| Code size | 100 KB |
| Parameters | 20 max |

## Example Functions

### Data Aggregation

```python
import polars as pl

def yearly_totals(start_year: int = 2000, end_year: int = 2023):
    """Calculate yearly batting totals."""
    df = load_table("baseball.bronze.batting")
    return (
        df.filter(
            (pl.col("year") >= start_year) &
            (pl.col("year") <= end_year)
        )
        .group_by("year")
        .agg([
            pl.col("hits").sum().alias("total_hits"),
            pl.col("home_runs").sum().alias("total_hr"),
            pl.count().alias("player_count")
        ])
        .sort("year")
    )
```

### Data Validation

```python
def check_data_quality(table: str):
    """Check for null values in a table."""
    df = load_table(table)

    null_counts = {}
    for col in df.columns:
        null_count = df[col].null_count()
        if null_count > 0:
            null_counts[col] = null_count

    return {
        "table": table,
        "total_rows": len(df),
        "columns_with_nulls": null_counts,
        "is_clean": len(null_counts) == 0
    }
```

### Parameterized Query

```python
def search_players(
    name_pattern: str = "%",
    min_hits: int = 0,
    team: str = None
):
    """Search for players matching criteria."""
    sql = f"""
        SELECT player_id, name, team, hits, year
        FROM baseball.bronze.batting
        WHERE name LIKE '{name_pattern}'
          AND hits >= {min_hits}
    """
    if team:
        sql += f" AND team = '{team}'"

    sql += " ORDER BY hits DESC LIMIT 100"
    return query(sql)
```
