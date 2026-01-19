# Notebook

The Notebook tab provides an interactive Python environment using JupyterLab for data exploration.

## JupyterLab Overview

JupyterLab is the next-generation web-based interactive development environment for notebooks, code, and data.

## Features

- **Interactive Python** - Full Python environment with rich output
- **PyIceberg integration** - Direct access to the data catalog
- **Pre-loaded utilities** - Helper functions for common operations
- **Visualization support** - Matplotlib, Plotly, and other libraries

## Starting the Notebook

1. Navigate to the Notebook tab
2. Click "Start Notebook"
3. Wait for the server to initialize
4. Click "Open JupyterLab" to open in a new tab

The notebook runs at: `http://192.168.1.18:8888`

## Pre-loaded Variables

The notebook (`data_platform.ipynb`) comes with these pre-loaded:

```python
# PyIceberg catalog
catalog = load_catalog("data_platform", **{
    "type": "sql",
    "uri": f"sqlite:///{catalog_path}",
    "warehouse": warehouse_path,
    ...
})

# Helper functions
def list_tables():
    """List all tables in the catalog."""
    ...

def query_table(table_name, limit=100):
    """Query a table and return a pandas DataFrame."""
    ...

# Common imports
import pandas as pd
import pyarrow as pa
```

## Example Usage

```python
# List all tables
list_tables()

# Query a table
df = query_table("baseball.imported.batting", limit=1000)

# Work with the data
df.groupby("team_id").agg({"hr": "sum"}).sort_values("hr", ascending=False)

# Direct catalog access
table = catalog.load_table("baseball.imported.batting")
arrow_table = table.scan().to_arrow()
```

## API Endpoints

### Get JupyterLab Status
```
GET /jupyter/status
```

Response:
```json
{
  "running": true,
  "url": "http://192.168.1.18:8888"
}
```

### Start JupyterLab Server
```
POST /jupyter/start
```

Starts the JupyterLab server with:
- No token/password for easy access
- Host bound to server IP (not localhost)
- Port 8888

### Stop JupyterLab Server
```
POST /jupyter/stop
```

## Notebook File

The notebook is stored at:
```
/home/ansible/projects/explorer/notebooks/data_platform.ipynb
```

This is a standard Jupyter notebook file that can be edited directly.

## UI Components

- `ui/components/notebook/notebook-tab.tsx` - Notebook controls and status

## Notes

- Server runs without token/password for passwordless access
- Uses actual server IP instead of localhost for network accessibility
- Notebook state persists across restarts
- Multiple users can access the same notebook
- Opens in a new browser tab (not embedded)
